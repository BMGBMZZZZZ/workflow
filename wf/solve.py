"""Stage S3c: power flow and short circuit per section with perunit (my-project).

潮流：每个代表点按 fsm-mg 记录的开关实位、在线源和注入功率重建网络。并网（G）时外部电网为平衡节点；
孤网（I/B）时在参考源所接母线放置 V/f 参考（以 ext_grid 表示），参考源原元件退出，其有功即平衡结果。
其余在线电源一律按 PQ 注入（cosφ 取自绑定，发电机惯例 q = p·tanφ）。

短路：IEC 60909-0:2016 等效电压源法，调用 perunit.calc_sc（与 pandapower 3.5.6 对拍过）。
孤网只有全功率变流器（PCS/光伏逆变器）时，等效电压源法没有电压源可用——perunit 拒算、pandapower
除零——此时报告 ``iec60909_not_applicable``，另给出“变流器限流估算”（非标准方法，k·I_r 线性叠加），
仅用于提示保护灵敏度风险，不能替代厂家故障电流特性或电磁暂态仿真。
"""

from __future__ import annotations

import copy
import math
import warnings
from typing import Any

import networkx as nx

from .binding import Bound
from .descriptor import _actual_online, _outaged, energized_buses, network_graph, switch_states
from .util import finite

SQ3 = math.sqrt(3.0)


# ---------------------------------------------------------------- engines
class _Spy:
    """Read-only proxy around perunit's native module to capture the iteration count.

    perunit.runpp() discards the ``iterations`` the native solver returns; fsm-mg's
    powerFlowResult needs it. The proxy only records it, it changes nothing.
    """

    def __init__(self, real):
        self._real, self.captured = real, {}

    def __getattr__(self, name):
        return getattr(self._real, name)

    def run_network(self, *a, **k):
        out = self._real.run_network(*a, **k)
        self.captured["iterations"] = out.get("iterations")
        self.captured["mismatch_pu"] = out.get("mismatch_pu")
        return out


def _quiet():
    warnings.filterwarnings("ignore")
    import logging

    logging.getLogger("pandapower").setLevel(logging.ERROR)


def engine_info(engine: str) -> dict:
    _quiet()
    if engine == "perunit":
        import perunit

        return {"name": "perunit", "version": perunit.__version__}
    import pandapower

    return {"name": "pandapower", "version": pandapower.__version__}


def run_pf(net, engine: str) -> dict:
    _quiet()
    if engine == "perunit":
        import perunit
        import perunit._network as pnw

        real = pnw._native
        spy = _Spy(real)
        pnw._native = spy
        try:
            perunit.runpp(net, init="dc")
            return {"converged": True, "iterations": spy.captured.get("iterations")}
        except perunit.PowerFlowNotConverged as ex:
            return {"converged": False, "iterations": spy.captured.get("iterations"), "error": str(ex)}
        except Exception as ex:  # NetworkError and friends: the case itself is not solvable as built
            return {"converged": False, "iterations": None, "error": f"{type(ex).__name__}: {ex}"}
        finally:
            pnw._native = real
    import pandapower as pp

    try:
        pp.runpp(net, init="dc")
        return {"converged": True, "iterations": int(net._ppc["iterations"])}
    except Exception as ex:
        it = None
        try:
            it = int(net._ppc["iterations"])
        except Exception:
            pass
        return {"converged": False, "iterations": it, "error": f"{type(ex).__name__}: {ex}"}


def run_sc(net, engine: str, case: str, opts: dict) -> dict:
    _quiet()
    kw = dict(case=case, ip=True, ith=True, tk_s=float(opts.get("tkS", 1.0)),
              lv_tol_percent=int(opts.get("lvTolPercent", 10)))
    try:
        if engine == "perunit":
            import perunit

            perunit.calc_sc(net, **kw)
        else:
            import pandapower.shortcircuit as sc

            sc.calc_sc(net, **kw)
        return {"status": "ok"}
    except Exception as ex:
        msg = f"{type(ex).__name__}: {ex}"
        if "nothing feeds a fault" in msg or isinstance(ex, ZeroDivisionError):
            return {"status": "iec60909_not_applicable", "error": msg}
        return {"status": "error", "error": msg}


# ---------------------------------------------------------------- builders
def _load_rows(b: Bound, gid: str) -> list[tuple[int, float]]:
    spec = b.loads[gid]
    els = spec.get("elements") or [{**spec["element"], "share": 1.0}]
    return [(b.index(e.get("table", "load"), e["name"]), float(e.get("share", 1.0))) for e in els]


def _source_power(b: Bound, sid: str, inj: dict, online: dict) -> float:
    s = b.sources[sid]
    if sid in inj["storage"]:
        return inj["storage"][sid]
    if sid in inj["renewables"]:
        return inj["renewables"][sid]
    if sid in inj["units"]:
        return inj["units"][sid]
    if s["kind"] == "pv" and "__pv_total__" in inj["renewables"]:
        pv = [k for k, v in b.sources.items() if v["kind"] == "pv" and online.get(k)]
        cap = sum(float(b.sources[k].get("capacityMW", 1.0)) for k in pv) or 1.0
        return inj["renewables"]["__pv_total__"] * float(s.get("capacityMW", 1.0)) / cap
    return 0.0


def _tan(cos_phi: float) -> float:
    cos_phi = max(min(float(cos_phi), 1.0), 1e-6)
    return math.tan(math.acos(cos_phi))


def build_pf_variant(b: Bound, point: dict, blackstart_ref: str | None = None):
    """Network for one operating state with one set of injections: returns (net, meta)."""
    net, meta = build_pf_state(b, point["actual"], point["mode"], blackstart_ref)
    apply_injections(b, net, meta, point["injections"])
    return net, meta


def build_pf_state(b: Bound, actual: dict, mode: str, blackstart_ref: str | None = None):
    """结构部分：开关位置、在线电源、平衡节点。功率由 apply_injections 另行写入，
    同一运行状态的多个时刻可以复用这张网络（全年逐段潮流靠这一点省掉重复建网）。

    孤网中非参考的构网型电源（``gridForming``）：绑定设 ``islandGridFormingAsPV`` 时按 PV 节点
    （定有功、定电压）处理，无功由各构网源分担；否则按 PQ 注入，无功缺额全部落在参考源上。
    """
    import pandapower as pp

    net = b.fresh_net()
    sw = switch_states(b, actual)
    for idx, closed in sw.items():
        net.switch.at[idx, "closed"] = closed
    online, outaged = _actual_online(actual), _outaged(actual)
    for sid, s in b.sources.items():
        tab = s["element"]["table"]
        net[tab].at[b.index(tab, s["element"]["name"]), "in_service"] = False
    for pid, p in b.pccs.items():
        net.ext_grid.at[b.index("ext_grid", p["extGrid"]), "in_service"] = b.pcc_closed(p, sw)
    meta: dict[str, Any] = {"slack": None, "expectedSlackMW": None, "pq": {}, "online": online, "mode": mode,
                            "_el": {}}
    vref = float(b.binding.get("referenceVoltagePu", 1.0))
    if mode == "G":
        meta["slack"] = "grid"
    else:
        ref = (actual.get("reference") or {}).get("id") or blackstart_ref
        if ref not in b.sources:
            raise ValueError(f"孤网参考源 {ref!r} 未在绑定中定义")
        pp.create_ext_grid(net, b.bus_index(b.sources[ref]["bus"]), vm_pu=vref, name=f"REF:{ref}")
        meta["slack"] = ref
    as_pv = mode != "G" and bool(b.binding.get("islandGridFormingAsPV"))
    for sid, s in b.sources.items():
        if sid == meta["slack"] or not online.get(sid) or sid in outaged:
            continue
        bus = b.bus_index(s["bus"])
        if as_pv and s.get("gridForming"):
            meta["_el"][sid] = ("gen", pp.create_gen(net, bus, p_mw=0.0, vm_pu=vref, name=f"PV:{sid}"))
        else:
            meta["_el"][sid] = ("sgen", pp.create_sgen(net, bus, p_mw=0.0, q_mvar=0.0, name=f"PQ:{sid}"))
    return net, meta


def apply_injections(b: Bound, net, meta: dict, inj: dict) -> None:
    online = meta["online"]
    if meta["slack"] == "grid":
        meta["expectedSlackMW"] = inj["gridMW"]
    else:
        meta["expectedSlackMW"] = _source_power(b, meta["slack"], inj, online)
    meta["pq"] = {}
    for sid, (tab, idx) in meta["_el"].items():
        p = _source_power(b, sid, inj, online)
        net[tab].at[idx, "p_mw"] = p
        if tab == "sgen":
            q = p * _tan(b.sources[sid].get("pf", {}).get("cosPhi", 1.0))
            net.sgen.at[idx, "q_mvar"] = q
            meta["pq"][sid] = {"pMW": p, "qMVar": q}
        else:
            meta["pq"][sid] = {"pMW": p, "qMVar": None, "gen": idx}
    for gid, g in b.loads.items():
        served = inj["loads"].get(gid, 0.0)
        tan = _tan(g.get("cosPhi", 1.0))
        for idx, share in _load_rows(b, gid):
            net.load.at[idx, "p_mw"] = served * share
            net.load.at[idx, "q_mvar"] = served * share * tan
            net.load.at[idx, "in_service"] = served > 0
            if "scaling" in net.load.columns:
                net.load.at[idx, "scaling"] = 1.0


def build_sc_variant(b: Bound, actual: dict):
    net = b.fresh_net()
    sw = switch_states(b, actual)
    for idx, closed in sw.items():
        net.switch.at[idx, "closed"] = closed
    online, outaged = _actual_online(actual), _outaged(actual)
    for sid, s in b.sources.items():
        tab = s["element"]["table"]
        net[tab].at[b.index(tab, s["element"]["name"]), "in_service"] = bool(online.get(sid)) and sid not in outaged
    for pid, p in b.pccs.items():
        net.ext_grid.at[b.index("ext_grid", p["extGrid"]), "in_service"] = b.pcc_closed(p, sw)
    # 电动机随所属负荷组投退（fsm-mg 的短路签名按同一口径只计供电中的负荷组的电动机）；
    # 实况里缺该负荷组时按投入计，最大方式偏保守
    served = {g["id"]: bool(g.get("served")) for g in actual.get("loads") or []}
    for mid, mo in b.motors.items():
        e = mo.get("element")
        if e:
            net.motor.at[b.index("motor", e["name"]), "in_service"] = served.get(mo["loadId"], True)
    return net


def motor_z_ohm(row) -> float:
    """IEC 60909-0:2016 异步电动机短路阻抗 Z_M = U_rM²/(I_LR/I_rM · S_rM)，S_rM = P_rM/(η_r·cosφ_r)，Ω。"""
    srm = float(row["pn_mech_mw"]) / (float(row["efficiency_n_percent"]) / 100.0 * float(row["cos_phi_n"]))
    return float(row["vn_kv"]) ** 2 / (float(row["lrc_pu"]) * srm)


def kappa_rx(rx: float) -> float:
    """IEC 60909-0:2016 峰值系数 κ = 1.02 + 0.98·e^(−3R/X)。"""
    return 1.02 + 0.98 * math.exp(-3.0 * float(rx))


def thermal_m(kappa: float | None, f_hz: float, tk_s: float) -> float:
    """IEC 60909-0:2016 热等效电流 I_th = I″k·√(m + n) 中的直流分量热效应系数（式号与所在章节、附录未核对）：
    m = [e^(4·f·T_k·ln(κ−1)) − 1] / (2·f·T_k·ln(κ−1))。

    ``kappa`` 为 None（没有电压源支路，只有变流器）时没有直流分量，m = 0。κ→2 时取极限 m→2
    （直流分量不衰减）。perunit 和 pandapower 3.5.6 在 κ > 1.99 时令 m = 0，偏小；κ ≤ 1.99 时与本函数一致。"""
    if kappa is None or kappa <= 1.0:
        return 0.0
    if kappa >= 2.0:
        return 2.0
    x = 2.0 * f_hz * tk_s * math.log(kappa - 1.0)
    return 2.0 if x == 0.0 else (math.exp(2.0 * x) - 1.0) / x


def allowed_ith_ka(thermal_ka: float, thermal_s: float, tk_s: float) -> float:
    """IEC 60865-1:2011 第 7 章（条款号未逐条核对）：T_k ≤ T_kr 时 I_th ≤ I_thr；T_k > T_kr 时 I_th ≤ I_thr·√(T_kr/T_k)。

    T_k ≤ T_kr 时不按时间折算放宽（I²t 等效只在 T_k > T_kr 时用）；DL/T 5222 按热效应 Q_k ≤ I_t²·t 校核，
    T_k < T_kr 时比本式宽松，结果里另给出 ``jouleKA2s`` 与 ``ratedJouleKA2s`` 供对照。"""
    return thermal_ka if tk_s <= thermal_s else thermal_ka * math.sqrt(thermal_s / tk_s)


# ---------------------------------------------------------------- switch currents
# 母线-母线开关（母联、分段、并网点进线开关）在潮流里是零阻抗短接，求解器不给出其电流。
# 这里按基尔霍夫电流定律求：开关一侧“母线组”（经其余闭合母线开关相连的母线）上全部元件的功率之和，
# 就是经该开关流入这一侧的功率。线路、变压器取所接端的端口功率，负荷、并联电容按消耗计，电源按发出计。
_CONSUME = (("line", "from_bus", "p_from_mw", "q_from_mvar"), ("line", "to_bus", "p_to_mw", "q_to_mvar"),
            ("trafo", "hv_bus", "p_hv_mw", "q_hv_mvar"), ("trafo", "lv_bus", "p_lv_mw", "q_lv_mvar"),
            ("trafo3w", "hv_bus", "p_hv_mw", "q_hv_mvar"), ("trafo3w", "mv_bus", "p_mv_mw", "q_mv_mvar"),
            ("trafo3w", "lv_bus", "p_lv_mw", "q_lv_mvar"), ("impedance", "from_bus", "p_from_mw", "q_from_mvar"),
            ("impedance", "to_bus", "p_to_mw", "q_to_mvar"), ("load", "bus", "p_mw", "q_mvar"),
            ("shunt", "bus", "p_mw", "q_mvar"), ("storage", "bus", "p_mw", "q_mvar"), ("ward", "bus", "p_mw", "q_mvar"))
_SUPPLY = (("sgen", "bus", "p_mw", "q_mvar"), ("gen", "bus", "p_mw", "q_mvar"), ("ext_grid", "bus", "p_mw", "q_mvar"))


def switch_rating_ka(b: Bound, sid: str) -> float | None:
    """开关额定电流（kA）：网络 ``switch.in_ka`` 优先，其次绑定 ``elements.switches[].ratedKA``。"""
    spec = b.switches[sid]
    i = b.index("switch", spec["switch"])
    v = finite(b.net.switch.at[i, "in_ka"]) if "in_ka" in b.net.switch.columns else None
    return v if v else spec.get("ratedKA")


def switch_flow_index(b: Bound, net) -> list[dict]:
    """绑定里列出的、当前闭合的母线-母线开关的电流计算索引。网络结构不变时可复用。"""
    import networkx as nx

    sw = net.switch
    bb = sw[(sw["et"] == "b") & sw["closed"].astype(bool)]
    out = []
    for sid, spec in b.switches.items():
        i = b.index("switch", spec["switch"])
        if sw.at[i, "et"] != "b" or not bool(sw.at[i, "closed"]):
            continue
        a, c = int(sw.at[i, "bus"]), int(sw.at[i, "element"])
        g = nx.Graph()
        g.add_nodes_from((a, c))
        g.add_edges_from((int(r["bus"]), int(r["element"])) for j, r in bb.iterrows() if j != i)
        side_a, side_c = nx.node_connected_component(g, a), nx.node_connected_component(g, c)
        if c in side_a:       # 母线开关自身成环：一侧求和不再等于该开关的电流
            continue
        grp = min(side_a, side_c, key=len)
        terms = []
        for sign, rows in ((1.0, _CONSUME), (-1.0, _SUPPLY)):
            for tab, col, pc, qc in rows:
                df = net[tab] if tab in net else None
                if df is None or not len(df):
                    continue
                # 不按 in_service 筛：负荷逐段投退，退出元件的结果为 0 或空，求和时按 0 计
                idx = [int(k) for k in df.index[df[col].isin(grp)]]
                if idx:
                    terms.append((tab, idx, pc, qc, sign))
        bus = next(iter(grp))
        out.append({"id": sid, "bus": bus, "vnKv": float(net.bus.at[bus, "vn_kv"]), "terms": terms,
                    "ratedKA": switch_rating_ka(b, sid)})
    return out


def switch_currents(net, index: list[dict]) -> dict[str, float]:
    """各闭合母线开关的电流（kA），键为 ``switch:<id>``。"""
    out = {}
    for t in index:
        p = q = 0.0
        for tab, idx, pc, qc, sign in t["terms"]:
            res = net[f"res_{tab}"]
            p += sign * float(res.loc[idx, pc].fillna(0.0).sum())
            q += sign * float(res.loc[idx, qc].fillna(0.0).sum())
        vm = finite(net.res_bus.at[t["bus"], "vm_pu"])
        if vm:
            out[f"switch:{t['id']}"] = math.hypot(p, q) / (SQ3 * vm * t["vnKv"])
    return out


# ---------------------------------------------------------------- checks
def _band(b: Bound, vn_kv: float) -> dict | None:
    for band in b.binding.get("limits", {}).get("voltagePu", []):
        if band["vnKvMin"] <= vn_kv <= band["vnKvMax"]:
            return band
    return None


def pf_checks(b: Bound, net, energized: list[str], meta: dict, switch_index: list[dict] | None = None) -> dict:
    """越限检查。给出 ``switch_index``（:func:`switch_flow_index`）时，有额定电流的母线开关也按
    ``limits.loadingPct.switch``（缺省 100）校核负载率。"""
    lim = b.binding.get("limits", {})
    load_lim = lim.get("loadingPct", {})
    viol, vm = [], {}
    for name in energized:
        i = b.bus_index(name)
        v = finite(net.res_bus.at[i, "vm_pu"])
        vm[name] = v
        band = _band(b, float(net.bus.at[i, "vn_kv"]))
        if v is None or band is None:
            continue
        if v < band["min"]:
            viol.append({"element": f"bus:{name}", "quantity": "voltage_pu", "value": v, "limit": band["min"]})
        elif v > band["max"]:
            viol.append({"element": f"bus:{name}", "quantity": "voltage_pu", "value": v, "limit": band["max"]})
    loading = {}
    for table, key in (("line", "line"), ("trafo", "trafo")):
        res = net[f"res_{table}"]
        for i, r in net[table].iterrows():
            x = finite(res.at[i, "loading_percent"]) if i in res.index else None
            if x is None:
                continue
            loading[f"{table}:{r['name']}"] = x
            if key in load_lim and x > load_lim[key]:
                viol.append({"element": f"{table}:{r['name']}", "quantity": "loading_pct", "value": x, "limit": load_lim[key]})
    if switch_index:
        cur = switch_currents(net, switch_index)
        lim_sw = float(load_lim.get("switch", 100.0))
        for t in switch_index:
            el = f"switch:{t['id']}"
            if t["ratedKA"] and el in cur:
                x = 100.0 * cur[el] / t["ratedKA"]
                loading[el] = x
                if x > lim_sw:
                    viol.append({"element": el, "quantity": "loading_pct", "value": x, "limit": lim_sw})
    # 电源视在功率：孤网参考源承担全部无功缺额，有功未越限时视在功率仍可能越限。
    src_loading = {}
    slack_rows = net.ext_grid[net.ext_grid["name"].astype(str).str.startswith("REF:")]
    for i, r in slack_rows.iterrows():
        sid = str(r["name"])[4:]
        s = b.sources[sid]
        sn = float(b.net[s["element"]["table"]].at[b.index(s["element"]["table"], s["element"]["name"]), "sn_mva"])
        p, q = float(net.res_ext_grid.at[i, "p_mw"]), float(net.res_ext_grid.at[i, "q_mvar"])
        src_loading[sid] = 100.0 * math.hypot(p, q) / sn
    for sid, pq in meta["pq"].items():
        s = b.sources[sid]
        sn = float(b.net[s["element"]["table"]].at[b.index(s["element"]["table"], s["element"]["name"]), "sn_mva"])
        q = pq["qMVar"] if pq["qMVar"] is not None else float(net.res_gen.at[pq["gen"], "q_mvar"])  # PV 节点取潮流解
        src_loading[sid] = 100.0 * math.hypot(pq["pMW"], q) / sn
    if "source" in load_lim:
        for sid, x in src_loading.items():
            if x > load_lim["source"]:
                viol.append({"element": f"source:{sid}", "quantity": "loading_pct", "value": x, "limit": load_lim["source"]})
    slack = {"source": meta["slack"], "expectedPMW": meta["expectedSlackMW"]}
    active = net.ext_grid[net.ext_grid["in_service"]]
    if len(active):
        i = active.index[0]
        slack |= {"pMW": finite(net.res_ext_grid.at[i, "p_mw"]), "qMVar": finite(net.res_ext_grid.at[i, "q_mvar"])}
        if slack["pMW"] is not None and meta["expectedSlackMW"] is not None:
            slack["gapMW"] = slack["pMW"] - meta["expectedSlackMW"]
    loss = sum(float(net[f"res_{t}"]["pl_mw"].sum()) for t in ("line", "trafo") if len(net[f"res_{t}"]))
    vals = [v for v in vm.values() if v is not None]
    return {"vm": vm, "vmMin": min(vals) if vals else None, "vmMax": max(vals) if vals else None,
            "loadingPct": loading, "sourceLoadingPct": src_loading, "lossMW": loss, "slack": slack,
            "violations": viol}


def converter_estimate(b: Bound, net, energized: list[str], which: str) -> dict:
    """k·I_r of online full converters referred to each bus, summed in phase (upper bound).

    Not IEC 60909. ``which`` = "max" uses sgen.k, "min" uses binding converterMinK.
    "max" also adds the bound asynchronous motors in service on an energized bus: I″_kM = c·U_n/(√3·Z_M)
    (IEC 60909-0 motor impedance, network impedance between motor and fault neglected, so again an upper bound);
    "min" leaves motors out, as IEC 60909-0 does for minimum short-circuit currents.
    "max" gives the peak current too, in perunit's convention (converters carry no decaying DC component,
    so their part is not multiplied by κ): i_p = √2·(Σ k·I_r + Σ κ_M·I″_kM), κ_M from the motor's own R/X;
    ``motorKappa`` is the largest κ_M, for the factor m of the thermal current.
    """
    kmin = b.binding.get("shortCircuit", {}).get("converterMinK", {})
    contrib = []
    for sid, s in b.sources.items():
        if s["element"]["table"] != "sgen":
            continue
        i = b.index("sgen", s["element"]["name"])
        if not bool(net.sgen.at[i, "in_service"]):
            continue
        if str(net.sgen.at[i, "generator_type"]) != "current_source":
            continue
        k = float(net.sgen.at[i, "k"]) if which == "max" else kmin.get(sid)
        if k is None:
            return {"status": "missing_parameter", "detail": f"shortCircuit.converterMinK.{sid} 未给出"}
        if k == 0:
            continue  # converterMinK = 0：最小方式不计该源（例如夜间光伏、非黑启动储能）
        vn = float(net.bus.at[int(net.sgen.at[i, "bus"]), "vn_kv"])
        contrib.append((sid, k * float(net.sgen.at[i, "sn_mva"]) / (SQ3 * vn), vn, k))
    motors = []
    if which == "max" and "motor" in net:
        lv_tol = int(b.binding.get("shortCircuit", {}).get("lvTolPercent", 10))
        for mid, mo in b.motors.items():
            e = mo.get("element")
            if not e:
                continue
            i = b.index("motor", e["name"])
            bus = int(net.motor.at[i, "bus"])
            if not bool(net.motor.at[i, "in_service"]) or b.bus_name(bus) not in energized:
                continue
            vn = float(net.bus.at[bus, "vn_kv"])
            c = 1.1 if vn > 1.0 else (1.05 if lv_tol == 6 else 1.1)   # IEC 60909-0 c_max
            motors.append((mid, c * vn / (SQ3 * motor_z_ohm(net.motor.loc[i])), vn, mo["loadId"],
                           kappa_rx(float(net.motor.at[i, "rx"]))))
    buses = {}
    for name in energized:
        vn_f = float(net.bus.at[b.bus_index(name), "vn_kv"])
        conv = sum(ika * vn / vn_f for _, ika, vn, _ in contrib)
        mot = sum(ika * vn / vn_f for _, ika, vn, _, _ in motors)
        buses[name] = {"ikssKA": conv + mot}
        if which == "max":
            buses[name]["ipKA"] = math.sqrt(2.0) * (conv + sum(kap * ika * vn / vn_f for _, ika, vn, _, kap in motors))
    method = "converter current limit k·Ir, in-phase sum (not IEC 60909-0)"
    if motors:
        method = "converter current limit k·Ir + asynchronous motors c·Un/(√3·Z_M), in-phase sum (not IEC 60909-0)"
    out = {"status": "estimate", "method": method,
           "sources": [{"id": sid, "k": k, "irKA": ika / k, "vnKv": vn} for sid, ika, vn, k in contrib],
           "buses": buses}
    if motors:
        out["motors"] = [{"id": mid, "loadId": lid, "ikssKA": ika, "vnKv": vn, "kappa": kap}
                         for mid, ika, vn, lid, kap in motors]
        out["motorKappa"] = max(kap for *_, kap in motors)
    return out


def converter_relay_estimate(b: Bound, net, actual: dict, energized: list[str], which: str, opts: dict) -> dict:
    """只有变流器的断面：保护安装处电流的限流估算（与 IEC 断面的 ``relay_currents`` 同一口径，非 IEC 60909）。

    在保护所在支路处把网络切开：故障点所在一侧以外、经该支路向故障点馈流的在线变流器，其 k·I_r 同相相加，
    就是保护安装处流过的电流（忽略负荷分流）。故障点一侧的变流器（例如保护背后就是故障点的电源本身）不经过
    该支路。切开后故障点与某个变流器仍然连通（环网或并联回路），该变流器经本支路的分流无法按拓扑确定，
    按 0 计（偏保守），``meshed`` 置真。k 的取法与 ``converter_estimate`` 相同（min 用 converterMinK）。
    """
    import networkx as nx

    rows = [p for p in opts.get("protection", []) if p.get("branch") and p["faultBus"] in energized]
    if not rows:
        return {}
    kmin = b.binding.get("shortCircuit", {}).get("converterMinK", {})
    conv = []
    for sid, s in b.sources.items():
        if s["element"]["table"] != "sgen":
            continue
        i = b.index("sgen", s["element"]["name"])
        if not bool(net.sgen.at[i, "in_service"]) or str(net.sgen.at[i, "generator_type"]) != "current_source":
            continue
        k = float(net.sgen.at[i, "k"]) if which == "max" else kmin.get(sid)
        if k is None:
            return {p["id"]: {"branch": p["branch"], "faultBus": p["faultBus"], "status": "missing_parameter",
                              "ikssKA": None, "detail": f"shortCircuit.converterMinK.{sid} 未给出"} for p in rows}
        if k == 0:
            continue  # converterMinK = 0：最小方式不计该源
        bus = int(net.sgen.at[i, "bus"])
        conv.append((sid, bus, k * float(net.sgen.at[i, "sn_mva"]) / (SQ3 * float(net.bus.at[bus, "vn_kv"])),
                     float(net.bus.at[bus, "vn_kv"])))
    sw = switch_states(b, actual)
    g = network_graph(b, sw)
    # 线路、变压器开关断开即该支路断开；同一对母线之间的并联支路按元件逐个判断（network_graph 是简单图，会把并联支路并成一条边）。
    open_el = {("line" if r["et"] == "l" else "trafo", int(r["element"])) for i, r in net.switch.iterrows()
               if r["et"] in ("l", "t") and not sw.get(int(i), bool(r["closed"]))}
    ends_of = {"line": ("from_bus", "to_bus"), "trafo": ("hv_bus", "lv_bus")}
    out = {}
    for p in rows:
        tab, name, *side = p["branch"].split(":")
        idx = b.index(tab, name)
        a, c = ends_of[tab]
        ends = (int(net[tab].at[idx, a]), int(net[tab].at[idx, c]))
        vn_at = float(net.bus.at[ends[0] if tab == "line" or side[0] == "hv" else ends[1], "vn_kv"])
        fb = b.bus_index(p["faultBus"])
        rec = {"branch": p["branch"], "faultBus": p["faultBus"], "status": "estimate", "meshed": False, "sources": []}
        here = [(t, int(i)) for t, (x, y) in ends_of.items() for i, r in net[t].iterrows()
                if r["in_service"] and {int(r[x]), int(r[y])} == set(ends) and (t, int(i)) not in open_el]
        if (tab, idx) not in here:
            rec["ikssKA"] = 0.0  # 支路断开（开关分或退出）：不流过故障电流
            out[p["id"]] = rec
            continue
        cut = g.copy()
        if cut.has_edge(*ends):
            cut.remove_edge(*ends)
        fault_side = nx.node_connected_component(cut, fb)
        if len(here) > 1 or (ends[0] in fault_side and ends[1] in fault_side):
            rec |= {"ikssKA": 0.0, "meshed": True}
            out[p["id"]] = rec
            continue
        far = ends[1] if ends[0] in fault_side else ends[0]
        feed = nx.node_connected_component(cut, far)
        total = 0.0
        for sid, bus, ika, vn in conv:
            if bus in feed:
                total += ika * vn / vn_at
                rec["sources"].append(sid)
        rec["ikssKA"] = total
        out[p["id"]] = rec
    return out


def run_sc_at(net, engine: str, case: str, opts: dict, bus: int) -> dict:
    """单点故障，写出各支路流过的电流（res_line_sc / res_trafo_sc），用于保护安装处电流。"""
    _quiet()
    kw = dict(case=case, lv_tol_percent=int(opts.get("lvTolPercent", 10)), branch_results=True)
    try:
        if engine == "perunit":
            import perunit

            perunit.calc_sc(net, bus, **kw)
        else:
            import pandapower.shortcircuit as sc

            sc.calc_sc(net, bus=bus, **kw)
        return {"status": "ok"}
    except Exception as ex:
        return {"status": "error", "error": f"{type(ex).__name__}: {ex}"}


def branch_ikss(net, ref: str) -> float | None:
    """``line:<名称>`` 或 ``trafo:<名称>:hv|lv`` 在本次单点故障中流过的 I″k（kA）。"""
    tab, name, *side = ref.split(":")
    res = net[f"res_{tab}_sc"] if f"res_{tab}_sc" in net else None
    if res is None or not len(res):
        return None
    idx = net[tab].index[net[tab].name == name]
    col = "ikss_ka" if tab == "line" else f"ikss_{side[0]}_ka"
    if len(idx) != 1 or idx[0] not in res.index or col not in res.columns:
        return None
    return finite(res.at[idx[0], col])


def relay_currents(b: Bound, actual: dict, energized: list[str], which: str, opts: dict,
                   engine: str, cross_check: str | None) -> dict:
    """给出 branch 的保护：在其校核点单独设故障，取保护所在支路流过的电流。

    母线总短路电流只在故障电流全部经过保护安装处时才等于保护感受到的电流；校核点还有其它馈入
    （对侧电源、并联通道）时，用母线电流会高估灵敏系数。"""
    rows = [p for p in opts.get("protection", []) if p.get("branch") and p["faultBus"] in energized]
    by_bus: dict[str, list[dict]] = {}
    for p in rows:
        by_bus.setdefault(p["faultBus"], []).append(p)
    out = {}
    for fb, ps in by_bus.items():
        net = build_sc_variant(b, actual)
        twin = copy.deepcopy(net) if cross_check else None
        run = run_sc_at(net, engine, which, opts, b.bus_index(fb))
        other = run_sc_at(twin, cross_check, which, opts, b.bus_index(fb)) if twin is not None else None
        for p in ps:
            rec = {"branch": p["branch"], "faultBus": fb, "status": run["status"],
                   "ikssKA": branch_ikss(net, p["branch"]) if run["status"] == "ok" else None}
            if run["status"] != "ok":
                rec["error"] = run.get("error")
            if other is not None:
                rec["crossCheckIkssKA"] = branch_ikss(twin, p["branch"]) if other["status"] == "ok" else None
            out[p["id"]] = rec
    return out


def thermal_at_clearing(b: Bound, actual: dict, energized: list[str], engine: str, opts: dict) -> list[dict]:
    """设备热稳定校核用的 I_th：按 ``shortCircuit.equipment[].clearingS``（故障持续时间 T_k）分组，
    每组用该 T_k 重算一次最大方式（同一求解器、同一断面），取组内母线的 ``ith_ka``。

    结果表 ``buses[].ithKA`` 按全局 ``tkS`` 算，各母线 T_k 不同时不能直接用于校核，所以另算。"""
    groups: dict[float, list[str]] = {}
    for eq in opts.get("equipment", []):
        if eq.get("thermalKA") is None or eq["bus"] not in energized:
            continue
        groups.setdefault(float(eq["clearingS"]), []).append(eq["bus"])
    out = []
    for tk, buses in sorted(groups.items()):
        net = build_sc_variant(b, actual)
        run = run_sc(net, engine, "max", {**opts, "tkS": tk})
        rec = {"tkS": tk, "status": run["status"], "buses": {}}
        if run["status"] == "ok":
            tab = _sc_table(b, net, buses)
            rec["buses"] = {n: tab[n].get("ithKA") for n in buses if n in tab}
        else:
            rec["error"] = run.get("error")
        out.append(rec)
    return out


# ---------------------------------------------------------------- equipment: all modes
# 设备校核的方式包络（决定 2(a)）：调度轨迹只经过少数几种方式，设备额定值要按全部可能出现的方式校核。
ENVELOPE_ALLOWED = frozenset({"DEAD_BUS"})


def mode_label(pos: dict) -> str:
    """开关组合的短名：合位记 +，分位记 −，按绑定 ``elements.switches`` 的顺序。"""
    return " ".join(f"{k}{'+' if v else '-'}" for k, v in pos.items())


def mode_envelope(b: Bound, engine: str, opts: dict, cross_check: str | None = None) -> dict | None:
    """全部合法方式加 N-1 后继方式的最大方式短路，供设备校核取最大值。

    取方式枚举（``wf.modes.enumerate_modes``）里合法的组合，加上只因“有岛内母线不带电”（DEAD_BUS）而不合法的
    组合：检修方式和 N-1 后继方式（例如失去主变后断开空充的进线）都属此类。合环（LOOP）、非计划孤岛、
    多岛和没有构网电源的组合不计，它们不是可持续运行的方式；转供时短时并列的短路水平也不在这里。
    只靠元件退出（不动开关）的 N-1 一般只减小短路电流（无源网络的单调性；变流器电流的分流可能例外，未严格证明），不另算。

    每个组合按最大方式取电源和电动机：与外网或构网电源连通的电源全部在线，不连通的（跟网电源失去电压参考）
    按脱网计；电动机全部投入（所在母线不带电的不影响带电部分）。IEC 60909 适用时算 I″k、i_p，并按各母线的
    T_k 重算 I_th（``thermal_at_clearing``）；只有变流器和电动机时取限流估算（``converter_estimate``，上界）。

    绑定 ``shortCircuit.equipmentCoverage = "trajectory"`` 时不算（回到 v0.10 只校核轨迹断面）；没有方式表或
    没有设备时返回 None。"""
    topo = b.binding.get("topology") or {}
    if not topo.get("modes") or not opts.get("equipment") or opts.get("equipmentCoverage", "all") == "trajectory":
        return None
    from .modes import enumerate_modes

    en = enumerate_modes(b)
    el = b.binding["elements"]
    idx = {s["id"]: b.index("switch", s["switch"]) for s in el["switches"]}
    grid_buses = {int(b.net.ext_grid.at[b.index("ext_grid", p["extGrid"]), "bus"]) for p in el["pcc"]}
    forming = {b.bus_index(s["bus"]) for s in el["sources"] if s.get("gridForming")}
    out = []
    for r in en["rows"]:
        if not set(r["violations"]) <= ENVELOPE_ALLOWED:
            continue
        pos = r["switches"]
        g = network_graph(b, {idx[k]: v for k, v in pos.items()})
        live = set().union(*[c for c in nx.connected_components(g) if c & (grid_buses | forming)] or [set()])
        actual = {"switches": [{"id": k, "closed": bool(v)} for k, v in pos.items()],
                  "sources": [{"id": sid, "online": b.bus_index(src["bus"]) in live} for sid, src in b.sources.items()],
                  "outages": {}}
        fsm_mode = "G" if r["kind"] == "grid" else "I"
        energized, _ = energized_buses(b, actual, fsm_mode)
        rec = {"mode": mode_label(pos), "switches": pos, "kind": r["kind"], "violations": r["violations"],
               "declaredAs": r["declaredAs"], "energizedBuses": energized}
        if not energized:
            out.append(rec | {"status": "dead"})
            continue
        net = build_sc_variant(b, actual)
        twin = copy.deepcopy(net) if cross_check else None
        run = run_sc(net, engine, "max", opts)
        rec["status"] = run["status"]
        if run["status"] == "ok":
            rec["buses"] = _sc_table(b, net, energized)
            ith = thermal_at_clearing(b, actual, energized, engine, opts)
            if ith:
                rec["ithAtClearing"] = ith
        elif run["status"] == "iec60909_not_applicable":
            rec["converterEstimate"] = converter_estimate(b, net, energized, "max")
        else:
            rec["error"] = run.get("error")
        if twin is not None and run["status"] == "ok":
            other = run_sc(twin, cross_check, "max", opts)
            cc = {"engine": cross_check, "status": other["status"]}
            if other["status"] == "ok":
                rel = []
                for n in energized:
                    i = b.bus_index(n)
                    a_, c_ = float(net.res_bus_sc.at[i, "ikss_ka"]), float(twin.res_bus_sc.at[i, "ikss_ka"])
                    if math.isfinite(a_) and math.isfinite(c_) and c_ != 0:
                        rel.append(abs(a_ - c_) / abs(c_))
                cc["maxRelDiffIkss"] = max(rel) if rel else 0.0
            else:
                cc["error"] = other.get("error")
            rec["crossCheck"] = cc
        out.append(rec)
    return {"rule": "legal modes + modes illegal only by DEAD_BUS (maintenance, N-1 successors); "
                    "all connected sources online, all motors in service; max case",
            "combinations": en["combinations"], "counted": len(out), "modes": out}


def _sc_table(b: Bound, net, energized: list[str]) -> dict:
    out = {}
    res = net.res_bus_sc
    for name in energized:
        i = b.bus_index(name)
        if i not in res.index:
            continue
        row = {"ikssKA": finite(res.at[i, "ikss_ka"])}
        for col, key in (("ip_ka", "ipKA"), ("ith_ka", "ithKA"), ("skss_mw", "skssMVA")):
            if col in res.columns:
                row[key] = finite(res.at[i, col])
        out[name] = row
    return out


# ---------------------------------------------------------------- driver
def solve_sections(b: Bound, points: list[dict], cases: list[dict], *, engine: str = "perunit",
                   cross_check: str | None = "pandapower", blackstart_ref: str | None = None,
                   solver_label: str | None = None) -> dict:
    sc_opts = b.binding.get("shortCircuit", {})
    label = solver_label or f"{engine} {engine_info(engine)['version']}"
    pf_out = []
    for pt in points:
        energized, _ = energized_buses(b, pt["actual"], pt["mode"])
        row = {k: pt[k] for k in ("signature", "criteria", "mode", "sourceMode", "timeMin", "endMin", "eventId", "groupHours")}
        row["reference"] = pt.get("reference")
        row["injections"] = {k: pt["injections"][k] for k in ("loadMW", "renewableMW", "storageMW", "unitsMW", "gridMW")}
        try:
            net, meta = build_pf_variant(b, pt, blackstart_ref)
        except ValueError as ex:
            row |= {"converged": False, "iterations": None, "error": str(ex), "violations": []}
            pf_out.append(row)
            continue
        twin = copy.deepcopy(net) if cross_check else None
        run = run_pf(net, engine)
        row |= {"solver": label, **run}
        if run["converged"]:
            row |= pf_checks(b, net, energized, meta)
        else:
            row["violations"] = []
        if twin is not None:
            other = run_pf(twin, cross_check)
            cc = {"engine": cross_check, "converged": other["converged"]}
            if other["converged"] and run["converged"]:
                dv = [abs(float(net.res_bus.at[b.bus_index(n), "vm_pu"]) - float(twin.res_bus.at[b.bus_index(n), "vm_pu"]))
                      for n in energized]
                cc["maxAbsDvmPu"] = max(dv) if dv else 0.0
            pf_out.append(row | {"crossCheck": cc})
        else:
            pf_out.append(row)

    sc_out = []
    for case in cases:
        row = {k: case[k] for k in ("signature", "mode", "hours", "occurrences", "firstMin", "eventDerived")}
        row["inventory"] = case["key"].get("inventory")
        row["pccs"] = case["key"].get("pccs")
        if case["key"].get("motors"):
            row["motors"] = case["key"]["motors"]
        row["protectionProfile"] = case["key"].get("protectionProfile")
        if case["actual"] is None:
            row["status"] = "no_state_record"
            sc_out.append(row)
            continue
        energized, _ = energized_buses(b, case["actual"], case["mode"])
        row["energizedBuses"] = energized
        row["results"] = {}
        for which in sc_opts.get("cases", ["max", "min"]):
            net = build_sc_variant(b, case["actual"])
            twin = copy.deepcopy(net) if cross_check else None
            run = run_sc(net, engine, which, sc_opts)
            res = {"solver": label, **run}
            if run["status"] == "ok":
                res["buses"] = _sc_table(b, net, energized)
                if which == "min":
                    rc = relay_currents(b, case["actual"], energized, which, sc_opts, engine, cross_check)
                    if rc:
                        res["relayCurrents"] = rc
            if run["status"] == "ok" and which == "max":
                ith = thermal_at_clearing(b, case["actual"], energized, engine, sc_opts)
                if ith:
                    res["ithAtClearing"] = ith
            res["converterEstimate"] = converter_estimate(b, net, energized, which)
            if run["status"] != "ok" and which == "min":
                re_ = converter_relay_estimate(b, net, case["actual"], energized, which, sc_opts)
                if re_:
                    res["relayEstimate"] = re_
            if twin is not None:
                other = run_sc(twin, cross_check, which, sc_opts)
                cc = {"engine": cross_check, "status": other["status"]}
                if other["status"] == "ok" and run["status"] == "ok":
                    rel = []
                    for n in energized:
                        i = b.bus_index(n)
                        a, c = float(net.res_bus_sc.at[i, "ikss_ka"]), float(twin.res_bus_sc.at[i, "ikss_ka"])
                        if math.isfinite(a) and math.isfinite(c) and c != 0:
                            rel.append(abs(a - c) / abs(c))
                    cc["maxRelDiffIkss"] = max(rel) if rel else 0.0
                elif other["status"] != "ok":
                    cc["error"] = other.get("error")
                res["crossCheck"] = cc
            row["results"][which] = res
        sc_out.append(row)

    envelope = mode_envelope(b, engine, sc_opts, cross_check)
    out = {"pf": pf_out, "sc": sc_out, "equipment": equipment_check(b, sc_out, envelope),
           "protection": protection_check(b, sc_out), "modeEnvelope": envelope}
    # 【v8】不对称故障的保护复核（绑定 shortCircuit.faultStudy；wf/faults.py，perunit.fault_study）
    from . import faults

    asym = faults.run(b, cases, sc_out)
    if asym is not None:
        out["protectionAsym"] = asym
    return out


class _Worst:
    """最大值及其所在（断面签名或开关组合）、取值方法。"""

    def __init__(self):
        self.v, self.where, self.how = None, {}, None

    def add(self, v, where, how):
        if v is not None and math.isfinite(v) and (self.v is None or v > self.v):
            self.v, self.where, self.how = float(v), where, how

    def merge(self, other: "_Worst") -> "_Worst":
        out = _Worst()
        for w in (self, other):
            out.add(w.v, w.where, w.how)
        return out

    def at(self) -> dict:
        return {"atSignature": self.where.get("signature"), "atMode": self.where.get("mode")}


def _collect_max(r: dict, where: dict, bus: str, tk: float | None, f_hz: float, brk: _Worst, pk: _Worst, th: _Worst) -> None:
    """一个最大方式结果（断面的 ``results.max`` 或方式包络的一行）里该母线的 I″k、i_p、I_th。"""
    iec = (r.get("buses") or {}).get(bus) or {}
    if iec.get("ikssKA") is not None:
        brk.add(iec["ikssKA"], where, "IEC 60909-0")
        pk.add(iec.get("ipKA"), where, "IEC 60909-0")
        for grp in r.get("ithAtClearing") or []:
            if tk is not None and grp["tkS"] == tk:
                th.add(grp["buses"].get(bus), where, "IEC 60909-0")
    elif r.get("status") == "iec60909_not_applicable":
        est = r.get("converterEstimate") or {}
        e = (est.get("buses") or {}).get(bus) if est.get("status") == "estimate" else None
        if e and e.get("ikssKA") is not None:
            how = "estimate: " + est["method"]
            brk.add(e["ikssKA"], where, how)
            pk.add(e.get("ipKA"), where, how)
            if tk is not None:
                th.add(e["ikssKA"] * math.sqrt(thermal_m(est.get("motorKappa"), f_hz, tk) + 1.0), where, how)


def equipment_check(b: Bound, sc_rows: list[dict], envelope: dict | None = None) -> list[dict]:
    """设备短路校核，取各断面最大方式和【v0.11】方式包络（``mode_envelope``）里的最大值：

    * 开断：I″k 对 ``ratingKA``（额定短路开断电流）。顶层 ``maxIkssKA``、``marginKA``、``status`` 只指开断。
    * 峰值耐受与关合（``peakKA`` 给出时，结果在 ``peak``）：i_p 对额定峰值耐受电流。IEC 断面取求解器的 i_p
      （perunit 口径：i_p = √2·(κ·I″k,电压源 + I″k,变流器)，变流器部分不乘 κ）；估算断面取
      √2·(Σk·I_r + Σκ_M·I″kM)。
    * 短时耐受（``thermalKA``、``thermalS``、``clearingS`` 给出时，结果在 ``thermal``）：I_th = I″k·√(m + n)，
      n = 1（远离发电机），T_k = ``clearingS``；按 IEC 60865-1 的判据（见 ``allowed_ith_ka``）。IEC 断面取按
      T_k 重算的 ``ithAtClearing``；估算断面 m 取电动机 κ_M（只有变流器时 m = 0）。

    最大值所在：轨迹断面记 ``atSignature``，包络里的开关组合记 ``atMode``（另一个为 None），``maxFrom`` 为
    ``sections`` 或 ``modes``；``coverage`` 分列两者各自的最大 I″k。

    IEC 60909 不适用的断面（只有变流器和电动机，没有外网和同步机）取限流估算（同相相加，上界）；
    IEC 计算失败（status = error）的断面不取估算，估算漏掉外网馈入、会偏小。按 I″k 校核开断偏保守：
    电动机反馈在开断时刻已衰减（IEC 60909-0 的 μ、q 系数），这里不计衰减；I_th 取 n = 1 对电动机同样偏保守。"""
    f_hz = float(getattr(b.net, "f_hz", 50.0) or 50.0)
    out = []
    for eq in b.binding.get("shortCircuit", {}).get("equipment", []):
        bus = eq["bus"]
        tk = float(eq["clearingS"]) if eq.get("thermalKA") is not None else None
        sec = [_Worst(), _Worst(), _Worst()]
        for row in sc_rows:
            _collect_max(row.get("results", {}).get("max", {}), {"signature": row.get("signature")}, bus, tk, f_hz, *sec)
        env = [_Worst(), _Worst(), _Worst()]
        for m in (envelope or {}).get("modes", []):
            _collect_max(m, {"mode": m["mode"]}, bus, tk, f_hz, *env)
        brk, pk, th = (a.merge(c) for a, c in zip(sec, env))
        rec = {**eq, "maxIkssKA": brk.v, **brk.at(),
               "maxFrom": None if brk.v is None else ("modes" if brk.where.get("mode") else "sections"),
               "marginKA": None if brk.v is None else eq["ratingKA"] - brk.v, "method": brk.how,
               "status": "unknown" if brk.v is None else ("ok" if brk.v <= eq["ratingKA"] else "violated")}
        if envelope is not None:
            rec["coverage"] = {"sections": {"maxIkssKA": sec[0].v, "atSignature": sec[0].where.get("signature")},
                               "modes": {"maxIkssKA": env[0].v, "atMode": env[0].where.get("mode"),
                                         "counted": envelope["counted"]}}
        if eq.get("peakKA") is not None:
            lim = float(eq["peakKA"])
            rec["peak"] = {"ratedKA": lim, "maxIpKA": pk.v, **pk.at(), "method": pk.how,
                           "marginKA": None if pk.v is None else lim - pk.v,
                           "status": "unknown" if pk.v is None else ("ok" if pk.v <= lim else "violated")}
        if tk is not None:
            ithr, tkr = float(eq["thermalKA"]), float(eq["thermalS"])
            lim = allowed_ith_ka(ithr, tkr, tk)
            rec["thermal"] = {"ratedKA": ithr, "ratedS": tkr, "tkS": tk, "maxIthKA": th.v, "allowedKA": lim,
                              "jouleKA2s": None if th.v is None else th.v ** 2 * tk, "ratedJouleKA2s": ithr ** 2 * tkr,
                              "criterion": "IEC 60865-1: I_th <= I_thr (T_k <= T_kr); I_th <= I_thr*sqrt(T_kr/T_k) (T_k > T_kr)",
                              **th.at(), "method": th.how,
                              "marginKA": None if th.v is None else lim - th.v,
                              "status": "unknown" if th.v is None else ("ok" if th.v <= lim else "violated")}
        out.append(rec)
    return out


def protection_check(b: Bound, sc_rows: list[dict]) -> list[dict]:
    """Sensitivity of phase overcurrent elements at the end of their zone, per sc section.

    IEC 结果按两相短路近似 I_k2 = (√3/2)·I_k3（远离发电机、Z2≈Z1）。只有变流器的孤网断面 IEC 60909 不适用，
    改用限流估算，同样取 I_k2 ≈ (√3/2)·Σk·I_r：变流器限的是正序电流、负序被抑制时，两相短路电流约为三相限流值的
    √3/2（tr4 的序网迭代模型在本例给出的正是这个比值）；若变流器按相限流或注入负序，实际值更大，所以这一取法
    偏保守。估算值只用于提示风险，不能替代厂家故障电流特性或电磁暂态仿真。

    给出 ``branch`` 的保护取校核点故障时该支路流过的电流（保护安装处电流）；不给时取故障母线总电流，
    校核点还有其它馈入时会高估灵敏系数，method 中注明。IEC 60909 最小方式不计变流器，背后只有变流器的
    保护在最小方式下电流为 0。
    """
    out = []
    for pr in b.binding.get("shortCircuit", {}).get("protection", []):
        per = []
        for row in sc_rows:
            if pr["faultBus"] not in (row.get("energizedBuses") or []):
                continue
            r = row.get("results", {}).get("min", {})
            v = (r.get("buses") or {}).get(pr["faultBus"], {}).get("ikssKA")
            rc = (r.get("relayCurrents") or {}).get(pr["id"]) or {}
            if r.get("status") == "ok" and pr.get("branch") and rc.get("ikssKA") is not None:
                i2 = rc["ikssKA"] * SQ3 / 2
                method = f"IEC 60909-0 min, Ik2 = √3/2·Ik3, current in {pr['branch']}"
                if rc["ikssKA"] == 0:
                    method += " (nothing but converters behind the relay; IEC 60909 min leaves them out)"
            elif r.get("status") == "ok" and v is not None:
                i2 = v * SQ3 / 2
                method = "IEC 60909-0 min, Ik2 = √3/2·Ik3, bus total" + (
                    "" if pr.get("branch") else " (no branch given: overestimates if the fault bus has other infeeds)")
            else:
                est = (r.get("converterEstimate") or {})
                v = (est.get("buses") or {}).get(pr["faultBus"], {}).get("ikssKA")
                rc = (r.get("relayEstimate") or {}).get(pr["id"]) or {}
                if pr.get("branch") and rc.get("ikssKA") is not None:
                    i3 = rc["ikssKA"]
                    method = (f"converter current-limit estimate (not IEC 60909-0), Ik2 ≈ √3/2·Σk·Ir, current in {pr['branch']}"
                              + (" (meshed or parallel path: share through this branch not determined, counted 0)"
                                 if rc.get("meshed") else "")
                              + (" (no min-case source feeds the fault through this branch)"
                                 if i3 == 0 and not rc.get("meshed") else ""))
                else:
                    i3 = v
                    method = None if v is None else (
                        "converter current-limit estimate (not IEC 60909-0), Ik2 ≈ √3/2·Σk·Ir, bus total"
                        + ("" if pr.get("branch") else " (no branch given: overestimates if the fault bus has other infeeds)"))
                i2 = None if i3 is None else i3 * SQ3 / 2
            k = None if i2 is None else i2 * 1000.0 / pr["pickupA"]
            per.append({"signature": row["signature"], "mode": row["mode"], "hours": row["hours"], "ik2MinKA": i2,
                        "busIk3MinKA": (r.get("buses") or {}).get(pr["faultBus"], {}).get("ikssKA"),
                        "relayIk3MinKA": rc.get("ikssKA"), "kSen": k, "method": method,
                        "status": "unknown" if k is None else ("ok" if k >= pr["kSenMin"] else "insufficient")})
        worst = min((p for p in per if p["kSen"] is not None), key=lambda p: p["kSen"], default=None)
        out.append({**pr, "sections": per, "worstKSen": worst["kSen"] if worst else None,
                    "status": "unknown" if worst is None else ("ok" if worst["kSen"] >= pr["kSenMin"] else "insufficient")})
    return out

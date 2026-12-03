"""电动机自启动静态快照：备自投转供后，失电段电动机按堵转阻抗重新接入时的母线电压。

用途：判断“备自投 + 电动机自启动”的电压跌落要不要做动态（RMS/EMT）验证。它不是动态仿真的替代。

方法（同一转供后网络上的两次潮流）。转供后网络：失去的元件（``--open`` 的开关）断开，母联（``--close``）合上，
联切的负荷组切除（默认取 binding ``contingencyResponse.shedOnTransfer``）。
  1. running：电动机照常运行（负荷组功率里已含其运行功率），即自启动成功后的稳态；
  2. locked：``--restart`` 的电动机改为堵转：从所属负荷组扣除其额定运行功率 P = P_rM/η_r、Q = P·tanφ_r，在所接母线
     并入恒阻抗 Z_LR = U_rM²/(I_LR/I_rM·S_rM)、R/X = rx（IEC 60909-0:2016 的异步电动机阻抗；pandapower ``shunt``，
     p、q 为 1 pu 电压下的值，随 U² 变化）。
两次之差是自启动造成的附加压降。并网时在外网等值源后串入系统阻抗 Z_Q = U_n²/S″k（c 取 1；``--grid-sk``，默认取最小
短路容量、R/X 取 ``rx_min``）。不串的话 ext_grid 是理想电压源，并网点母线不跌，压降偏小。
Z_Q 后的等值电势 E（``--source-emf``）：
  * ``pre-event``（默认）：在事故前方式（``--mode``，同一小时、全部负荷组供电、电容器全部在投、光伏和储能同上）里
    求 E，使并网点母线（ext_grid 原来所在的母线）电压等于网络文件的 ``vm_pu``，即全年潮流和 N-1 用的外网设定值；
    事故、转供和自启动只有数秒，上级有载调压来不及动作，E 保持不变；
  * ``setpoint``：E 直接取 ``vm_pu``。负荷电流在 Z_Q 上的压降使转供前并网点就低于设定值，偏严，只作敏感性对照。

输入：workflow 算例目录（``binding.json``、``network.json``、``dispatch-case.json`` 及其 ``profiles`` 文件和 ``modifiers``）。
输出：JSON。两次潮流的各母线电压、自启动电动机端电压、最低母线电压及所在母线、对各电压门槛的判定、
      主变负载率与高低压侧电流（kA）、转供开关电流（kA）、平衡源与各电源出力。孤网时另给出电源视在功率合计与构网电源限流能力 Σk·S_r 的比较。

假设与适用范围：
  * 堵转阻抗是自启动电流的上界：假定电动机在转供空白时间内已停转。未停转时电流更小、电压更高。
  * 只给启动瞬间的电压，不给加速时间、热累积，也不给低电压保护、接触器释放的时间配合。结果离门槛越近，越需要动态验证。
  * 有载调压在数秒内不动作，分接头保持网络文件中的位置。
  * 光伏、储能按 ``--pv-mw``、``--ess-mw`` 以 PQ 注入，cosφ 取自绑定。默认 0：夜间、储能不出力，全部负荷经主变。
    不计低电压穿越时的无功支撑，偏保守。
  * 孤网时参考源按理想电压源，不计构网变流器的限流和虚拟阻抗。电源视在功率合计超过构网电源 Σk·S_r 时
    （k 取网络 ``sgen.k``，即最大方式限流倍数，偏乐观；跟网型光伏不计入），静态结果无效（``converterLimitExceeded``），
    须做计及限流的动态仿真。
  * 其余负荷按恒功率。
  * 电压门槛 ``--u-min`` 只作提示，条款未核对：GB 50055-2011 第 2.2.2 条对电动机启动时配电母线电压的要求。
    接有照明等电压敏感负荷、不频繁启动时不宜低于 85%；未接时不应低于 80%。
验算：tests/test_motor_restart.py 用“电源—系统阻抗—主变—电动机”单回路的手算（恒阻抗分压）对照，相对差 < 1e-6。

    python tools/motor_restart.py --case cases/tr4-typical/S3-stress --open T1 --close BC10 --restart M1 --cap-out VC1
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import sys
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from wf import binding as BD  # noqa: E402
from wf import solve as S  # noqa: E402
from wf.descriptor import energized_buses  # noqa: E402
from wf.util import finite  # noqa: E402

THRESHOLDS = (0.85, 0.80)


def _rel(path: Path) -> str:
    """仓库内的路径写成相对仓库根的 POSIX 形式，便于结果入库后复现；仓库外的照写。"""
    try:
        return Path(path).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


# ---------------------------------------------------------------- 元件模型
def running_pq(row) -> tuple[float, float]:
    """电动机额定运行时的电功率：P = P_rM/η_r（MW），Q = P·tanφ_r（Mvar）。"""
    p = float(row["pn_mech_mw"]) / (float(row["efficiency_n_percent"]) / 100.0)
    return p, p * math.tan(math.acos(float(row["cos_phi_n"])))


def locked_rotor_pq(row, vn_bus_kv: float) -> tuple[float, float]:
    """堵转阻抗在母线额定电压下吸收的有功、无功（MW、Mvar）：|Z_LR| 取 ``motor_z_ohm``，R/X = rx。"""
    z = S.motor_z_ohm(row)
    rx = float(row["rx"])
    s = vn_bus_kv ** 2 / z
    cos = rx / math.hypot(rx, 1.0)
    return s * cos, s * math.sqrt(1.0 - cos * cos)


def add_source_impedance(net, eg_idx: int, sk_mva: float, rx: float) -> int:
    """把 ext_grid 移到一条新母线上，新母线与原母线之间串入 Z_Q = U_n²/S″k（c = 1，R/X = rx）。返回新母线号。"""
    import pandapower as pp

    old = int(net.ext_grid.at[eg_idx, "bus"])
    vn = float(net.bus.at[old, "vn_kv"])
    new = pp.create_bus(net, vn_kv=vn, name=f"SRC:{net.ext_grid.at[eg_idx, 'name']}")
    net.ext_grid.at[eg_idx, "bus"] = new
    z = float(net.sn_mva) / float(sk_mva)
    x = z / math.hypot(rx, 1.0)
    pp.create_impedance(net, new, old, rft_pu=rx * x, xft_pu=x, sn_mva=float(net.sn_mva), name="Z_Q")
    return new


def hold_bus_voltage(net, targets: dict, engine: str, tol: float = 1e-10, max_iter: int = 50) -> dict:
    """调 ext_grid 的 ``vm_pu``（Z_Q 后的等值电势），使 ``targets``（{ext_grid 序号: (母线序号, 电压 p.u.)}）中各母线
    电压等于给定值。不动点迭代 E ← E·U_set/U，每步一次潮流。返回最后一次潮流结果；求得的电势留在 ``net.ext_grid``。"""
    run = {"converged": False, "iterations": None}
    for _ in range(max_iter):
        run = S.run_pf(net, engine)
        if not run["converged"]:
            return run
        err = [abs(float(net.res_bus.at[bus, "vm_pu"]) - u) for bus, u in targets.values()]
        if max(err, default=0.0) < tol:
            return run
        for i, (bus, u) in targets.items():
            net.ext_grid.at[i, "vm_pu"] = float(net.ext_grid.at[i, "vm_pu"]) * u / float(net.res_bus.at[bus, "vm_pu"])
    return {**run, "converged": False, "error": f"等值电势 {max_iter} 次迭代未收敛"}


# ---------------------------------------------------------------- 负荷曲线
def demand_at(case_dir: Path, b, hour: int | None, kept: list[str]) -> tuple[int, dict]:
    """负荷组在某小时的有功（MW，已乘 ``modifiers``）。``hour`` 为 None 时取 ``kept`` 各组同时视在功率最大的小时。"""
    disp = json.loads((case_dir / "dispatch-case.json").read_text(encoding="utf-8"))
    prof = pd.read_csv(case_dir / disp["profiles"]["file"])
    mods = disp["profiles"].get("modifiers") or []
    cols = {g: (prof[g].to_numpy(dtype=float).copy() if g in prof.columns else None) for g in b.loads}
    for m in mods:
        for g, f in (m.get("factors") or {}).items():
            if cols.get(g) is not None:
                cols[g][int(m["startHour"]):int(m["endHour"])] *= float(f)
    if hour is None:
        p = sum(cols[g] for g in kept if cols[g] is not None)
        q = sum(cols[g] * S._tan(b.loads[g].get("cosPhi", 1.0)) for g in kept if cols[g] is not None)
        hour = int((p ** 2 + q ** 2).argmax())
    return hour, {g: (float(c[hour]) if c is not None else 0.0) for g, c in cols.items()}


# ---------------------------------------------------------------- 快照
def snapshot(case_dir, *, open_sw: list[str], close_sw: list[str], restart: list[str], mode_id: str | None = None,
             shed: list[str] | None = None, hour: int | None = None, cap_out: tuple = (), grid_sk="min",
             pv_mw: float = 0.0, ess_mw: float = 0.0, reference: str | None = None, engine: str = "perunit",
             cross_check: str | None = "pandapower", thresholds=THRESHOLDS, source_emf: str = "pre-event",
             motor_pq: dict | None = None, which: tuple = ("running", "locked"), sweep: list | None = None) -> dict:
    """``motor_pq``（{电动机: (P MW, Q Mvar)}，母线额定电压下的恒阻抗功率）给出时，"locked" 一次里该电动机按这一阻抗
    接入，而不是堵转阻抗。``which`` 选算哪几次潮流。``sweep`` 是这种字典的列表：在同一转供后网络上逐个求潮流，
    结果按序放在 ``out["sweep"]``（``tools/motor_accel.py`` 用它按转差逐点求网络）；开交叉校核时只对首尾两点对拍，
    记在 ``out["sweepCrossCheck"]``。三者都不给时输出与原来相同。"""
    import pandapower as pp

    case_dir = Path(case_dir)
    b = BD.load(case_dir / "binding.json")
    bd = b.binding
    topo = bd["topology"]
    mode_id = mode_id or topo["byFsmMode"].get("G") or topo["byFsmMode"]["I"]
    letter = "G" if topo["byFsmMode"].get("G") == mode_id else "I"
    if source_emf not in ("pre-event", "setpoint"):
        raise SystemExit(f"--source-emf 只能取 pre-event 或 setpoint，收到 {source_emf}")
    sw0 = {k: bool(v) for k, v in topo["modes"][mode_id].items()}     # 事故前
    for s in list(open_sw) + list(close_sw):
        if s not in b.switches:
            raise SystemExit(f"开关 {s} 不在绑定的 elements.switches 中")
    sw = sw0 | {s: False for s in open_sw} | {s: True for s in close_sw}
    if shed is None:
        st = (bd.get("contingencyResponse") or {}).get("shedOnTransfer") or {}
        shed = sorted({g for s in close_sw for g in st.get(s, [])})
    for mid in restart:
        if mid not in b.motors or not b.motors[mid].get("element"):
            raise SystemExit(f"电动机 {mid} 未在绑定 elements.motors 中给出 element")
        if b.motors[mid]["loadId"] in shed:
            raise SystemExit(f"电动机 {mid} 所属负荷组 {b.motors[mid]['loadId']} 被联切，不会自启动")
    kept = [g for g in b.loads if g not in shed]
    hour, dem = demand_at(case_dir, b, hour, kept)

    actual = {"mode": letter, "switches": [{"id": k, "closed": v} for k, v in sw.items()],
              "sources": [{"id": s, "kind": v["kind"], "online": True} for s, v in b.sources.items()],
              "units": [], "outages": {}, "loads": [{"id": g, "served": g not in shed} for g in b.loads]}
    if letter != "G":
        ref = reference or (bd.get("aggregates", {}).get("ESS") or {}).get("reference") \
            or next(s for s, v in b.sources.items() if v.get("gridForming"))
        actual["reference"] = {"kind": b.sources[ref]["kind"], "id": ref}
    energized, _ = energized_buses(b, actual, letter)
    lost = sorted({g for g in kept for j, _ in S._load_rows(b, g) if b.bus_name(int(b.net.load.at[j, "bus"])) not in energized})
    if lost:
        raise SystemExit(f"转供后负荷组 {lost} 仍未带电：检查 --open/--close")
    ess = [s for s, v in b.sources.items() if v["kind"] == "ess"]
    inj = {"storage": {s: ess_mw / len(ess) for s in ess}, "renewables": {"__pv_total__": float(pv_mw)}, "units": {},
           "gridMW": None, "loads": {g: (0.0 if g in shed else dem[g]) for g in b.loads}}

    eg_sk = {}
    motors = {}
    emf = {}       # ext_grid 名 → Z_Q 后的等值电势（p.u.）

    def add_grid_impedance(net) -> dict:
        """各在运 ext_grid 后串 Z_Q；返回 {ext_grid 序号: (原母线序号, 设定电压)}，供求等值电势。"""
        held = {}
        for i in [int(i) for i in net.ext_grid.index if bool(net.ext_grid.at[i, "in_service"])]:
            if isinstance(grid_sk, str):
                sk, rx = float(net.ext_grid.at[i, f"s_sc_{grid_sk}_mva"]), float(net.ext_grid.at[i, f"rx_{grid_sk}"])
            else:
                sk, rx = float(grid_sk), float(net.ext_grid.at[i, "rx_min"])
            name, old, u_set = str(net.ext_grid.at[i, "name"]), int(net.ext_grid.at[i, "bus"]), float(net.ext_grid.at[i, "vm_pu"])
            add_source_impedance(net, i, sk, rx)
            held[i] = (old, u_set)
            eg_sk.setdefault(name, {"skMVA": sk, "rx": rx,
                                    "basis": f"s_sc_{grid_sk}_mva" if isinstance(grid_sk, str) else "--grid-sk",
                                    "holdBus": b.bus_name(old), "holdVmPu": u_set})
            if name in emf:
                net.ext_grid.at[i, "vm_pu"] = emf[name]
        return held

    pre_event = None
    if letter == "G":
        if source_emf == "pre-event":
            actual0 = {**actual, "switches": [{"id": k, "closed": v} for k, v in sw0.items()],
                       "loads": [{"id": g, "served": True} for g in b.loads]}
            net0, meta0 = S.build_pf_state(b, actual0, letter)
            S.apply_injections(b, net0, meta0, {**inj, "loads": dict(dem)})
            held = add_grid_impedance(net0)
            run0 = hold_bus_voltage(net0, held, engine)
            if not run0["converged"]:
                raise SystemExit(f"事故前方式 {mode_id} 求等值电势失败：{run0.get('error')}")
            for i in held:
                emf[str(net0.ext_grid.at[i, "name"])] = float(net0.ext_grid.at[i, "vm_pu"])
            en0, _ = energized_buses(b, actual0, letter)
            vm0 = {n: float(net0.res_bus.at[b.bus_index(n), "vm_pu"]) for n in en0}
            low0 = min(vm0, key=vm0.get)
            pre_event = {"modeId": mode_id, "loadsMW": dict(dem), "minBus": low0, "minVmPu": vm0[low0],
                         "trafoLoadingPct": {str(net0.trafo.at[i, "name"]): finite(net0.res_trafo.at[i, "loading_percent"])
                                             for i in net0.trafo.index if bool(net0.trafo.at[i, "in_service"])},
                         "solver": engine, "lastPfIterations": run0.get("iterations")}

    def build(locked: bool, override: dict | None = None):
        """``override`` 为 None 时按 ``motor_pq`` 或堵转阻抗，并记下电动机参数；给出时（``sweep`` 的一点）只用它。"""
        net, meta = S.build_pf_state(b, actual, letter)
        S.apply_injections(b, net, meta, inj)
        for name in cap_out:
            net.shunt.at[b.index("shunt", name), "in_service"] = False
        if letter == "G":
            add_grid_impedance(net)
        for mid in restart:
            mo = b.motors[mid]
            i = b.index("motor", mo["element"]["name"])
            row = net.motor.loc[i]
            bus = int(row["bus"])
            p_run, q_run = running_pq(row)
            lr = locked_rotor_pq(row, float(net.bus.at[bus, "vn_kv"]))
            table = override if override is not None else (motor_pq or {})
            p_lr, q_lr = table.get(mid, lr)
            rows = S._load_rows(b, mo["loadId"])
            group_p = sum(float(net.load.at[j, "p_mw"]) for j, _ in rows)
            motors.setdefault(mid, {"bus": b.bus_name(bus), "loadId": mo["loadId"], "runningMW": p_run, "runningMvar": q_run,
                                    "lockedRotorMW": lr[0], "lockedRotorMvar": lr[1], "groupMW": group_p,
                                    "groupBelowMotor": group_p < p_run})
            if locked:
                for j, share in rows:
                    net.load.at[j, "p_mw"] = max(0.0, float(net.load.at[j, "p_mw"]) - p_run * share)
                    net.load.at[j, "q_mvar"] = max(0.0, float(net.load.at[j, "q_mvar"]) - q_run * share)
                pp.create_shunt(net, bus, q_mvar=q_lr, p_mw=p_lr, name=f"LR:{mid}")
        return net, meta

    def summarize(net, meta, run) -> dict:
        out = {"solver": engine, **run}
        if not run["converged"]:
            return out
        vm = {n: float(net.res_bus.at[b.bus_index(n), "vm_pu"]) for n in energized}
        low = min(vm, key=vm.get)
        out |= {"vmPu": vm, "minBus": low, "minVmPu": vm[low],
                "verdict": {f"{u:g}": ("ok" if vm[low] >= u else "below") for u in thresholds}}
        out["motorTerminalPu"] = {mid: vm.get(m["bus"]) for mid, m in motors.items()}
        tr = {}
        for i in net.trafo.index:
            ld, ilv = finite(net.res_trafo.at[i, "loading_percent"]), finite(net.res_trafo.at[i, "i_lv_ka"])
            if ld and ld > 1e-6:
                tr[str(net.trafo.at[i, "name"])] = {"loadingPct": ld, "iLvKA": ilv,
                                                    "iHvKA": finite(net.res_trafo.at[i, "i_hv_ka"]),
                                                    "hvBus": b.bus_name(int(net.trafo.at[i, "hv_bus"])),
                                                    "lvBus": b.bus_name(int(net.trafo.at[i, "lv_bus"]))}
        out["trafos"] = tr
        out["switches"] = S.switch_currents(net, S.switch_flow_index(b, net))
        src = {}
        for i in net.ext_grid.index:
            if bool(net.ext_grid.at[i, "in_service"]):
                p, q = float(net.res_ext_grid.at[i, "p_mw"]), float(net.res_ext_grid.at[i, "q_mvar"])
                src[str(net.ext_grid.at[i, "name"])] = {"pMW": p, "qMvar": q, "sMVA": math.hypot(p, q)}
        for sid, (tab, idx) in meta["_el"].items():
            p, q = float(net[f"res_{tab}"].at[idx, "p_mw"]), float(net[f"res_{tab}"].at[idx, "q_mvar"])
            src[sid] = {"pMW": p, "qMvar": q, "sMVA": math.hypot(p, q)}
        out["sources"] = src
        if letter != "G":
            gfm = [s for s, v in b.sources.items() if v.get("gridForming") and v["element"]["table"] == "sgen"]
            lim = sum(float(b.net.sgen.at[b.index("sgen", b.sources[s]["element"]["name"]), "k"])
                      * float(b.net.sgen.at[b.index("sgen", b.sources[s]["element"]["name"]), "sn_mva"]) for s in gfm)
            tot = sum(x["sMVA"] for x in src.values())
            out["island"] = {"sourceMVA": tot, "gridFormingLimitMVA": lim, "gridFormingSources": gfm,
                             "converterLimitExceeded": tot > lim}
        return out

    res = {}
    for key, locked in (("running", False), ("locked", True)):
        if key not in which:
            continue
        net, meta = build(locked)
        twin = copy.deepcopy(net) if cross_check else None
        res[key] = summarize(net, meta, S.run_pf(net, engine))
        if twin is not None and res[key]["converged"]:
            other = S.run_pf(twin, cross_check)
            cc = {"engine": cross_check, "converged": other["converged"]}
            if other["converged"]:
                cc["maxAbsDvmPu"] = max(abs(float(net.res_bus.at[b.bus_index(n), "vm_pu"])
                                            - float(twin.res_bus.at[b.bus_index(n), "vm_pu"])) for n in energized)
            res[key]["crossCheck"] = cc
    swept, sweep_cc = [], []
    for k, pq in enumerate(sweep or []):
        net, meta = build(True, override=pq)
        twin = copy.deepcopy(net) if cross_check and k in (0, len(sweep) - 1) else None
        swept.append(summarize(net, meta, S.run_pf(net, engine)))
        if twin is not None and swept[-1]["converged"]:
            other = S.run_pf(twin, cross_check)
            sweep_cc.append({"point": k, "engine": cross_check, "converged": other["converged"],
                             "maxAbsDvmPu": (max(abs(float(net.res_bus.at[b.bus_index(n), "vm_pu"])
                                                     - float(twin.res_bus.at[b.bus_index(n), "vm_pu"])) for n in energized)
                                             if other["converged"] else None)})
    for name, rec in eg_sk.items():
        rec["emfPu"] = emf.get(name, rec["holdVmPu"])
        rec["emfBasis"] = (f"事故前方式 {mode_id}、第 {hour} h、全部负荷组供电时 {rec['holdBus']} 母线电压 = "
                           f"{rec['holdVmPu']:g} p.u." if name in emf else "取外网设定电压（setpoint，偏严）")
    out = {"case": _rel(case_dir), "modeId": mode_id, "fsmMode": letter, "hour": hour, "open": list(open_sw),
           "close": list(close_sw), "shed": shed, "restart": list(restart), "capOut": list(cap_out),
           "grid": eg_sk, "sourceEmf": source_emf if letter == "G" else None, "preEvent": pre_event,
           "pvMW": pv_mw, "essMW": ess_mw, "demandMW": {g: (0.0 if g in shed else v) for g, v in dem.items()},
           "motors": motors, **res}
    if motor_pq:
        out["motorPq"] = {k: list(v) for k, v in motor_pq.items()}
    if sweep is not None:
        out["sweep"] = swept
        out["sweepCrossCheck"] = sweep_cc
    if res.get("running", {}).get("converged") and res.get("locked", {}).get("converged"):
        out["dipPu"] = {n: res["running"]["vmPu"][n] - res["locked"]["vmPu"][n] for n in energized}
        ratio = {}
        for name, t in res["locked"]["trafos"].items():
            r0 = res["running"]["trafos"].get(name)
            if r0 and r0["iLvKA"]:
                ratio[f"trafo:{name}"] = t["iLvKA"] / r0["iLvKA"]
        for name, i in res["locked"]["switches"].items():
            i0 = res["running"]["switches"].get(name)
            if i0:
                ratio[name] = i / i0
        out["currentRatioLockedToRunning"] = ratio
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--case", type=Path, required=True)
    ap.add_argument("--open", required=True, help="失去的元件对应的开关，逗号分隔")
    ap.add_argument("--close", default="", help="转供合上的开关，逗号分隔")
    ap.add_argument("--restart", required=True, help="自启动（按堵转）的电动机，逗号分隔")
    ap.add_argument("--mode", default=None, help="起始拓扑方式（binding topology.modes 的键），默认并网方式，否则孤网方式")
    ap.add_argument("--shed", default=None, help="联切的负荷组，逗号分隔；none 表示不切；默认取 shedOnTransfer")
    ap.add_argument("--hour", type=int, default=None, help="取负荷的小时，默认保留负荷同时视在功率最大的小时")
    ap.add_argument("--cap-out", default="", help="失压期间被低电压保护切除、转供后未投回的电容器（shunt 名），逗号分隔")
    ap.add_argument("--grid-sk", default="min", help="外网短路容量：min、max 或 MVA 数值")
    ap.add_argument("--source-emf", default="pre-event", choices=["pre-event", "setpoint"],
                    help="Z_Q 后的等值电势：按事故前方式使并网点保持设定电压（默认），或直接取设定电压（偏严）")
    ap.add_argument("--pv-mw", type=float, default=0.0)
    ap.add_argument("--ess-mw", type=float, default=0.0)
    ap.add_argument("--reference", default=None, help="孤网参考源，默认 aggregates.ESS.reference")
    ap.add_argument("--engine", default="perunit", choices=["perunit", "pandapower"])
    ap.add_argument("--no-cross-check", action="store_true")
    ap.add_argument("--u-min", default=",".join(f"{u:g}" for u in THRESHOLDS))
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    split = lambda s: [x for x in (s or "").split(",") if x]  # noqa: E731
    gsk = a.grid_sk if a.grid_sk in ("min", "max") else float(a.grid_sk)
    res = snapshot(a.case, open_sw=split(a.open), close_sw=split(a.close), restart=split(a.restart), mode_id=a.mode,
                   shed=None if a.shed is None else ([] if a.shed == "none" else split(a.shed)), hour=a.hour,
                   cap_out=tuple(split(a.cap_out)), grid_sk=gsk, pv_mw=a.pv_mw, ess_mw=a.ess_mw, reference=a.reference,
                   engine=a.engine, cross_check=None if a.no_cross_check else ("pandapower" if a.engine == "perunit" else None),
                   thresholds=tuple(float(u) for u in split(a.u_min)), source_emf=a.source_emf)
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

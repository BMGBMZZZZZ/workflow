"""Stage S3c（续）：不对称故障的保护复核（绑定 ``shortCircuit.faultStudy``）。

求解器：perunit.fault_study（my-project S2，ADR-0009）。各电源在自身内电势后：电动机在堵转阻抗后；全功率变流器
按控制与限流——构网型为虚拟阻抗后电势、限流后保持相角削幅，跟网型按端电压注入无功电流（低于门槛时
``gain·(门槛 − |V1|)``）并保留有功；负序按“抑制”或“导纳（电流上限为限流值的 share 倍，正序让出裕度）”。
负荷按额定电压下的功率折成恒导纳进正、负序。零序网络：线路 (r0 + j·x0) 与 π 型对地电容 c0，主变按联结组，
接地点按本模块建的接地变（小电阻：YNd 接地变 + 中性点电阻；消弧线圈：按所在片对地电容调谐）。
不做故障前潮流：内电势取空载电压（c 与网络空载相角）。

对每个短路断面（开关位置、在线电源、供电中的负荷组），逐个样本（``samples``，参数区间端点）、逐类故障
（三相、两相、两相接地、单相接地）在全部带电母线上各设一次故障，取各保护安装处的量：

* 保护所在母线的负序电压 V2、零序电压 3U0（相电压标幺）、最低线电压（线电压标幺）；
* 保护所在支路流过的零序电流 3I0（A）；
* 故障母线的故障电流（各相最大，kA）与入地电流 3I0（A）；单相接地时各零序片的电容电流、消弧线圈电流和残流。

整定窗口 [L, U] 的公式与 tr4 mgflow/protection.py windows_for_mode 相同（见 ``FORMULAS``）；系数取绑定
``factors``。多个断面时下限取各断面最大、上限取各断面最小。适用范围：辐射或单环网络、变流器全功率；
变流器参数无厂家资料时，结果只能当区间用（样本覆盖的是区间端点，不是概率分布）。

【v9】处置方案的复核（remedy 闭环用），都由绑定字段打开，不写时与 v8 相同：

* 负序过流 ``I-2``（V-2 的替代之一，tr4 没有此功能，公式是本模块的假设，见 ``FORMULAS``）：保护所在支路流过的
  负序电流 I2。母联（母线—母线开关）上有电流型功能时，按 100 MVA 基准下 1e5 p.u. 导纳的短支路算其电流
  （同 tr4 mgflow/sc.py 对母联的处理），只在需要时替换，其余窗口的变化在 1e-5 量级；
* 保护的 ``vtBuses``：电压元件取多组 PT 的“或”逻辑（低电压取各 PT 中最低、负序与零序过压取最高），
  例如主变高压侧复压元件并取低压侧 PT；
* 保护的 ``directional``：列出的功能带方向元件，下限不再躲区外（反方向）故障电流（目前只用于 I-2；零序过流
  按 tr4 的口径躲本线电容电流，不设方向）；
* 保护的 ``activeWithGrounds``：功能 → 接地点列表，只在这些接地点之一投入的断面投入（定值区随接地点切换），
  其余断面记 ``inactive``；
* 接地点的 ``params``：对全部样本生效的参数（替代方案的接地设备不必逐样本写）；``withGround``：与另一接地点
  同投同退（例如消弧线圈并联的中电阻）；
* ``study_section`` 的 ``r_fault_ohm``、``faults``：过渡电阻扫描用。
"""

from __future__ import annotations

import math
from typing import Any

import networkx as nx

from .binding import Bound
from .descriptor import _actual_online, _outaged, network_graph, switch_states
from .util import finite

FAULTS = ("3ph", "2ph", "2phg", "1ph")
SQ3 = math.sqrt(3.0)
DUMMY_KV = 0.4      # 接地变二次侧（站用电）哑母线电压，只用于建模，不带负荷
EARTHING_MVA = 1.0  # 接地变额定容量，只用于把零序电抗换成百分数；正序侧只连哑母线，不流电流

# 功能号 → (函数名, 单位, 下限依据, 上限依据)
FORMULAS = {
    "V-1": ("低电压（电压型后备）", "p.u.", "k_sen27 × 区末故障（三相、两相、两相接地）保护处最高残压",
            "最低运行电压 / k_rel27"),
    "V-2": ("负序过压（电压型后备）", "p.u.", "躲正常不平衡 u2Block", "区末两相故障保护处负序电压最小 / k_sen47"),
    "F-5": ("零序过流", "A", "k_rel0 × 区外单相接地流过本保护的 3I0 最大", "末端单相接地 3I0 最小 / k_sen0"),
    "C-5": ("零序过流", "A", "k_rel0 × 区外单相接地流过本保护的 3I0 最大", "末端单相接地 3I0 最小 / k_sen0"),
    "L35-7": ("零序过流", "A", "k_rel0 × 区外单相接地流过本保护的 3I0 最大", "末端单相接地 3I0 最小 / k_sen0"),
    "F-6": ("零序过压", "p.u.(3U0/U_ph)", "3 × u0Block（开口三角 15%）", "末端单相接地保护处 3U0 最小 / k_sen59N"),
    "GS-3": ("中性点零序过流", "A", "k_relGs3 × 下级零序过流下限的最大值", "母线单相接地 3I0 最小 / k_senGs3"),
    "GS-4": ("零序过压（接地告警）", "p.u.(3U0/U_ph)", "3 × u0Block", "母线单相接地 3U0 最小 / k_sen59N"),
    "BUS-1": ("母线差动", "A", "diffPickupCtFrac × 母线上最大 CT 一次额定", "母线两相短路电流最小 / k_sen87"),
    # 【v9】tr4 没有此功能：下限、上限的取法是 workflow 的假设（同 V-2、零序过流的思路），定值须由整定人员确认
    "I-2": ("负序过流（V-2 的替代）", "A",
            "max(k_rel46 × max(正常不平衡 i2UnbFrac × I_L.max，区外故障流过本保护的 I2 最大（带方向时不计）)，"
            "装置最小整定 i2MinCtFrac × CT 一次额定)",
            "区末两相短路（含两相接地）流过本保护的 I2 最小 / k_sen46"),
}
ZERO_OC = ("F-5", "C-5", "L35-7")
CURRENT_FUNCS = ("I-2",) + ZERO_OC      # 要取支路电流的功能（母联上有这些功能时按短支路计算）
DIRECTIONAL_FUNCS = ("I-2",)            # 可带方向元件的功能（下限不计区外反向故障）
TIE_Y_PU, TIE_S_BASE_MVA = 1e5, 100.0   # 母联短支路：tr4 mgflow/sc.py 的 yt = 1e5 p.u.（SB = 100 MVA，纯电导）
GROUND_PARAMS = {"ngr": ("rOhm", "x0Ohm"), "coil": ("detuning", "damping")}


class FaultStudyError(ValueError):
    pass


def spec_of(b: Bound) -> dict | None:
    return (b.binding.get("shortCircuit") or {}).get("faultStudy")


def validate(b: Bound, spec: dict) -> None:
    """绑定里的接地点、保护点、样本与网络对得上；不对就报错（不静默跳过）。"""
    names = set(b.net.bus.name)
    gids = {g["id"] for g in spec.get("grounding", [])}
    for g in spec.get("grounding", []):
        if g["bus"] not in names or g["kind"] not in GROUND_PARAMS:
            raise FaultStudyError(f"faultStudy.grounding {g['id']}：母线 {g['bus']} 不在网络中或接地方式 {g['kind']} 不认识")
        if g.get("params") is not None and set(GROUND_PARAMS[g["kind"]]) - set(g["params"]):
            raise FaultStudyError(f"faultStudy.grounding {g['id']}：params 须给出 {GROUND_PARAMS[g['kind']]}")
        if g.get("withGround") is not None and (g["withGround"] not in gids or g["withGround"] == g["id"]):
            raise FaultStudyError(f"faultStudy.grounding {g['id']}：withGround {g['withGround']} 不是另一个接地点")
    for r in spec.get("relays", []):
        for f in r.get("functions", []):
            if f not in FORMULAS:
                raise FaultStudyError(f"faultStudy.relays {r['id']}：功能 {f} 不认识（可用 {sorted(FORMULAS)}）")
        if "I-2" in r.get("functions", []) and r.get("iLmaxA") is None:
            raise FaultStudyError(f"faultStudy.relays {r['id']}：I-2 须给出最大负荷电流 iLmaxA")
        if r.get("branch"):
            kind, name, *side = r["branch"].split(":")
            if kind not in ("line", "trafo", "switch"):
                raise FaultStudyError(f"faultStudy.relays {r['id']}：支路 {r['branch']} 的类型不认识")
            b.index(kind, name)
        bad = [n for n in r.get("vtBuses") or [] if n not in names]
        if bad:
            raise FaultStudyError(f"faultStudy.relays {r['id']}：vtBuses {bad} 不在网络中")
        bad = [f for f in r.get("directional") or [] if f not in DIRECTIONAL_FUNCS]
        if bad:
            raise FaultStudyError(f"faultStudy.relays {r['id']}：directional 只用于 {DIRECTIONAL_FUNCS}，不认识 {bad}")
        for f, gs in (r.get("activeWithGrounds") or {}).items():
            if f not in FORMULAS or set(gs) - gids:
                raise FaultStudyError(f"faultStudy.relays {r['id']}：activeWithGrounds {f} → {gs} 的功能或接地点不认识")
    for s in spec.get("samples", []):
        missing = [sid for sid, src in b.sources.items() if src["element"]["table"] == "sgen" and sid not in s["converters"]]
        if missing:
            raise FaultStudyError(f"faultStudy.samples {s['name']}：变流器 {missing} 没有模型（不在线写 null）")
        if set(s.get("grounding", {})) - gids:
            raise FaultStudyError(f"faultStudy.samples {s['name']}：接地点 {sorted(set(s['grounding']) - gids)} 未在 grounding 中定义")
        missing = [g["id"] for g in spec.get("grounding", []) if g["id"] not in s.get("grounding", {}) and g.get("params") is None]
        if missing:
            raise FaultStudyError(f"faultStudy.samples {s['name']}：接地点 {missing} 没有参数")
        if s.get("lineTemperature", "max") not in ("max", "min"):
            raise FaultStudyError(f"faultStudy.samples {s['name']}：lineTemperature 只能是 max 或 min")
        unknown = set(s.get("loadsMW", {})) - set(b.loads)
        if unknown:
            raise FaultStudyError(f"faultStudy.samples {s['name']}：负荷组 {sorted(unknown)} 不在绑定中")
    seen: set[str] = set()
    for g in spec.get("negativeSweep") or []:
        bad = [sid for sid in g["sources"] if sid not in b.sources or sid in seen]
        if bad:
            raise FaultStudyError(f"faultStudy.negativeSweep {g['id']}：电源 {bad} 不在绑定中或已属另一组")
        seen.update(g["sources"])
        if not g.get("options") or set(g["options"]) - set(NEGATIVE_OPTIONS):
            raise FaultStudyError(f"faultStudy.negativeSweep {g['id']}：选项 {sorted(g.get('options') or [])} 只能取 {NEGATIVE_OPTIONS}")
        if g.get("required") not in (None, *g["options"]):
            raise FaultStudyError(f"faultStudy.negativeSweep {g['id']}：required {g['required']} 不在选项中")


# ---------------------------------------------------------------- network for one section and sample
def _galvanic(b: Bound, sw: dict[int, bool]) -> nx.Graph:
    """不经变压器相连的母线片（零序网络的分片，tr4 mgflow/modes.py R4、R5 同口径）。"""
    g = network_graph(b, sw)
    h = nx.Graph()
    h.add_nodes_from(g.nodes)
    h.add_edges_from((u, v) for u, v, d in g.edges(data=True) if d.get("kind", ("",))[0] != "trafo")
    return h


def grounds_in_service(b: Bound, spec: dict, sw: dict[int, bool], energized: set[int], points: list[str]) -> list[dict]:
    """每个带电片每种接地方式恰投一处：方式的 groundingPoints 优先，其次按 ``grounding`` 表顺序。
    带 ``withGround`` 的接地点不参与选择，与所跟的接地点同投同退（例如消弧线圈并联的中电阻）。"""
    h = _galvanic(b, sw)
    out = []
    devices = [g for g in spec.get("grounding", []) if b.bus_index(g["bus"]) in energized]
    followers = [g for g in devices if g.get("withGround")]
    devices = [g for g in devices if not g.get("withGround")]
    for kind in dict.fromkeys(g["kind"] for g in devices):
        mine = [g for g in devices if g["kind"] == kind]
        seen: set[frozenset] = set()
        for g in mine:
            part = frozenset(nx.node_connected_component(h, b.bus_index(g["bus"])))
            if part in seen:
                continue
            seen.add(part)
            here = [x for x in mine if b.bus_index(x["bus"]) in part]
            out.append(next((x for x in here if x["id"] in points), here[0]))
    chosen = {g["id"] for g in out}
    return out + [g for g in followers if g["withGround"] in chosen]


def _model(d: dict):
    import perunit

    neg = d.get("negative")
    negative = perunit.Suppressed() if neg is None else perunit.NegativeAdmittance(complex(*neg["admittance"]), float(neg["share"]))
    kind = d["model"]
    if kind == "gridForming":
        return perunit.GridForming(impedance=complex(*d["impedance"]), limit=float(d["limit"]), negative=negative)
    if kind == "gridFollowing":
        act = d.get("active")
        return perunit.GridFollowing(limit=float(d["limit"]), gain=float(d["gain"]), threshold=float(d["threshold"]),
                                     active=None if act is None else float(act), negative=negative)
    if kind == "currentSource":
        return perunit.CurrentSource(current=float(d["current"]), angle_degree=float(d["angleDegree"]), negative=negative)
    raise FaultStudyError(f"变流器模型 {kind!r} 不认识（gridForming、gridFollowing、currentSource）")


def fault_network(b: Bound, actual: dict, sample: dict, grounds: list[dict], energized: set[int] | None = None):
    """一个断面、一个样本的故障计算网络：返回 (net, converters, coils, capacitances)。"""
    import pandapower as pp
    import perunit

    from .solve import _load_rows, _tan, build_sc_variant

    net = build_sc_variant(b, actual)
    ln = sample.get("lines") or {}
    if ln:
        net.line["r0_ohm_per_km"] = net.line["r_ohm_per_km"] * float(ln["r0OverR1"])
        net.line["x0_ohm_per_km"] = net.line["x_ohm_per_km"] * float(ln["x0OverX1"])
        net.line["c0_nf_per_km"] = net.line["c_nf_per_km"] * float(ln["c0OverC1"])
    # 负荷：样本给的功率（MW，按组）在供电中的负荷组上折成额定电压下的恒导纳
    served = {g["id"]: bool(g.get("served")) for g in actual.get("loads") or []}
    loads_mw = sample.get("loadsMW") or {}
    for gid, g in b.loads.items():
        p = float(loads_mw.get(gid, 0.0))
        tan = _tan(g.get("cosPhi", 1.0))
        on = served.get(gid, True) and p > 0
        for idx, share in _load_rows(b, gid):
            net.load.at[idx, "p_mw"] = p * share
            net.load.at[idx, "q_mvar"] = p * share * tan
            net.load.at[idx, "in_service"] = on
            net.load.at[idx, "scaling"] = 1.0
    if not sample.get("motors", True) and len(net.motor):
        net.motor["in_service"] = False
    # 变流器：断面在线且样本给了模型的才计入
    converters = {}
    for sid, s in b.sources.items():
        if s["element"]["table"] != "sgen":
            continue
        i = b.index("sgen", s["element"]["name"])
        if not bool(net.sgen.at[i, "in_service"]):
            continue
        m = sample["converters"][sid]
        if m is None:
            net.sgen.at[i, "in_service"] = False
            continue
        converters[i] = _model(m)
    # 接地点：接地变（YNd）+ 二次侧哑母线；小电阻接地的零序阻抗 = j·X0（接地变）+ 3R，消弧线圈按所在片调谐
    coils, pars = {}, sample.get("grounding") or {}
    for g in grounds:
        hv = b.bus_index(g["bus"])
        vn = float(net.bus.at[hv, "vn_kv"])
        lv = pp.create_bus(net, vn_kv=DUMMY_KV, name=f"{g['id']}:N")
        par = g["params"] if g.get("params") is not None else pars[g["id"]]   # 接地点自带的参数对全部样本生效
        if set(GROUND_PARAMS[g["kind"]]) - set(par):
            raise FaultStudyError(f"接地点 {g['id']}（{g['kind']}）的参数须有 {GROUND_PARAMS[g['kind']]}，样本 {sample['name']} 给的是 {sorted(par)}")
        if g["kind"] == "ngr":
            vk0 = max(100.0 * float(par["x0Ohm"]) * EARTHING_MVA / vn ** 2, 1e-6)
            t = pp.create_transformer_from_parameters(
                net, hv, lv, sn_mva=EARTHING_MVA, vn_hv_kv=vn, vn_lv_kv=DUMMY_KV, vkr_percent=1.0, vk_percent=4.0,
                pfe_kw=0.0, i0_percent=0.0, shift_degree=0.0, vector_group="YNd", vk0_percent=vk0, vkr0_percent=0.0,
                mag0_percent=100.0, mag0_rx=0.0, si0_hv_partial=0.5, name=g["id"])
            net.trafo.at[t, "rn_ohm"] = float(par["rOhm"])
            net.trafo.at[t, "xn_ohm"] = 0.0
        else:
            t = pp.create_transformer_from_parameters(
                net, hv, lv, sn_mva=EARTHING_MVA, vn_hv_kv=vn, vn_lv_kv=DUMMY_KV, vkr_percent=1.0, vk_percent=4.0,
                pfe_kw=0.0, i0_percent=0.0, shift_degree=0.0, vector_group="YNd", vk0_percent=4.0, vkr0_percent=1.0,
                mag0_percent=100.0, mag0_rx=0.0, si0_hv_partial=0.5, name=g["id"])
            coils[int(t)] = perunit.Coil(detuning=float(par["detuning"]), damping=float(par["damping"]))
    caps = {b.bus_index(n): float(nf) for n, nf in (sample.get("earthCapacitanceNf") or {}).items()
            if energized is None or b.bus_index(n) in energized}
    return net, converters, coils, caps


def tie_lines(net, switches) -> dict[int, int]:
    """合上的母线—母线开关换成 1e5 p.u. 导纳（100 MVA 基准，纯电导，三序相同）的短支路，返回 开关 → 线路。

    perunit 把合上的母线开关并成一个节点，读不出开关电流；tr4 mgflow/sc.py 对母联也是这样按导纳处理的。"""
    import pandapower as pp

    out = {}
    for i in sorted(switches):
        if net.switch.at[i, "et"] != "b" or not bool(net.switch.at[i, "closed"]):
            continue
        a, c = int(net.switch.at[i, "bus"]), int(net.switch.at[i, "element"])
        r = float(net.bus.at[a, "vn_kv"]) ** 2 / TIE_S_BASE_MVA / TIE_Y_PU
        net.switch.at[i, "closed"] = False
        li = pp.create_line_from_parameters(net, a, c, length_km=1.0, r_ohm_per_km=r, x_ohm_per_km=0.0, c_nf_per_km=0.0,
                                            max_i_ka=99.0, r0_ohm_per_km=r, x0_ohm_per_km=0.0, c0_nf_per_km=0.0,
                                            name=f"{net.switch.at[i, 'name']}~tie")
        if "endtemp_degree" in net.line.columns:
            net.line.at[li, "endtemp_degree"] = 20.0
        out[int(i)] = int(li)
    return out


# ---------------------------------------------------------------- relays in one section
def _relay_geometry(b: Bound, spec: dict, sw: dict[int, bool], energized: set[int], grounds: list[dict]) -> dict:
    """在本断面投入的保护：所在母线、末端母线、量测支路，以及“正向”母线（被保护元件一侧）。"""
    net = b.net
    g = network_graph(b, sw)
    g = g.subgraph(energized).copy()
    on_ground = {x["id"] for x in grounds}
    out = {}
    for r in spec.get("relays", []):
        rec = {"id": r["id"], "bus": b.bus_index(r["bus"]), "end": b.bus_index(r["end"]) if r.get("end") else None,
               "branch": r.get("branch"), "ctA": float(r["ctA"]), "functions": list(r.get("functions", []))}
        if rec["bus"] not in energized:
            continue
        # 电压元件的 PT：本母线，以及 vtBuses 里带电的（“或”逻辑）
        rec["vt"] = list(dict.fromkeys([rec["bus"]] + [b.bus_index(n) for n in r.get("vtBuses") or []
                                                        if b.bus_index(n) in energized]))
        if not r.get("branch"):
            if r.get("ground") and r["ground"] not in on_ground:
                continue
            out[r["id"]] = rec
            continue
        kind, name, *side = r["branch"].split(":")
        idx = b.index(kind, name)
        if kind == "switch":
            ends = (int(net.switch.at[idx, "bus"]), int(net.switch.at[idx, "element"]))
            closed = sw.get(idx, bool(net.switch.at[idx, "closed"]))
        else:
            a, c = ("from_bus", "to_bus") if kind == "line" else ("hv_bus", "lv_bus")
            ends = (int(net[kind].at[idx, a]), int(net[kind].at[idx, c]))
            closed = bool(net[kind].at[idx, "in_service"]) and all(
                sw.get(int(i), bool(s["closed"])) for i, s in net.switch.iterrows()
                if s["et"] == ("l" if kind == "line" else "t") and int(s["element"]) == idx)
        if not closed or not all(e in energized for e in ends) or rec["bus"] not in ends:
            continue
        at = {"from": ends[0], "to": ends[1], "hv": ends[0], "lv": ends[1]}.get(side[0]) if side else rec["bus"]
        if kind != "switch" and at != rec["bus"]:
            raise FaultStudyError(f"保护 {r['id']} 的所在母线 {r['bus']} 不是量测端 {r['branch']}")
        far = ends[1] if ends[0] == rec["bus"] else ends[0]
        cut = g.copy()
        if cut.has_edge(*ends):
            cut.remove_edge(*ends)
        rec["forward"] = set(nx.node_connected_component(cut, far)) - {rec["bus"]}
        if kind == "switch":   # 短支路的 from 端是开关的 bus
            side = ["from" if rec["bus"] == ends[0] else "to"]
        rec["kind"], rec["index"], rec["side"] = kind, idx, (side[0] if side else None)
        out[r["id"]] = rec
    return out


def _number(x) -> float | None:
    """有限数或 None（结果表里的 NaN、pandas NA 都算缺值：例如小电阻接地片没有残流）。"""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _relay_current_a(res: dict, rec: dict, fb: int, seq: str = "0", ties: dict | None = None) -> float | None:
    """保护所在支路的序电流（A）：seq "0" 返回 3I0，"2" 返回 I2。母联只有换成短支路（``ties``）时才有。"""
    kind, idx = rec.get("kind"), rec.get("index")
    if kind == "switch":
        if not ties or idx not in ties:
            return None
        kind, idx = "line", ties[idx]
    if kind == "line":
        t = res["res_line_fault"]
    elif kind == "trafo":
        t = res["res_trafo_fault"]
    else:
        return None
    key = (fb, idx)
    if key not in t.index:
        return None
    k = 3000.0 if seq == "0" else 1000.0
    return finite(k * float(t.at[key, f"i{seq}_{rec['side']}_ka"]))


def _relay_i0x3_a(res: dict, rec: dict, fb: int, ties: dict | None = None) -> float | None:
    return _relay_current_a(res, rec, fb, "0", ties)


# ---------------------------------------------------------------- one section
def study_section(b: Bound, spec: dict, actual: dict, energized_names: list[str], mode: str,
                  tolerance: float = 1e-9, max_iterations: int = 2000, *, r_fault_ohm: float = 0.0,
                  faults: tuple = FAULTS) -> dict:
    """一个断面、全部样本与故障类型：返回保护处的量（每个保护每个量取各样本的极值及所在样本）。

    ``r_fault_ohm``：各故障相的过渡电阻（过渡电阻扫描用，缺省金属性故障）；``faults``：只算其中几类故障。"""
    import perunit

    sw = switch_states(b, actual)
    energized = {b.bus_index(n) for n in energized_names}
    prof = (b.binding.get("modeProfiles") or {}).get(mode) or {}
    grounds = grounds_in_service(b, spec, sw, energized, prof.get("groundingPoints") or [])
    relays = _relay_geometry(b, spec, sw, energized, grounds)
    need_ties = {rec["index"] for rec in relays.values()
                 if rec.get("kind") == "switch" and set(rec["functions"]) & set(CURRENT_FUNCS)}
    buses = sorted(energized)
    q: dict[str, dict] = {rid: {} for rid in relays}
    bus_q: dict[int, dict] = {i: {} for i in buses}
    earth: dict[str, dict] = {}
    # 逐样本极值：报告与对拍用（例如消弧线圈电容电流与 tr4 base 样本逐项比）
    by_rel: dict[str, dict] = {rid: {} for rid in relays}
    by_bus: dict[int, dict] = {i: {} for i in buses}
    by_earth: dict[str, dict] = {}
    errors, unsolved = [], []

    def keep(store: dict, key: str, value, how: str, where: str, want: str, per: dict | None = None) -> None:
        if value is None or not math.isfinite(value):
            return
        cur = store.get(key)
        if cur is None or (value < cur["value"] if want == "min" else value > cur["value"]):
            store[key] = {"value": value, "sample": how, "faultBus": where}
        if per is not None:
            d = per.setdefault(key, {})
            if how not in d or (value < d[how] if want == "min" else value > d[how]):
                d[how] = value

    for s in spec.get("samples", []):
        net, conv, coils, caps = fault_network(b, actual, s, grounds, energized)
        ties = tie_lines(net, need_ties) if need_ties else {}
        for ft in faults:
            try:
                res = perunit.fault_study(net, bus=buses, fault=ft, case=s.get("lineTemperature", "max"), c=float(s["c"]),
                                          loads=True, converters=conv, earth_capacitance_nf=caps, coils=coils,
                                          r_fault_ohm=float(r_fault_ohm), tolerance=tolerance, max_iterations=max_iterations)
            except Exception as ex:  # noqa: BLE001 —— 记下并继续：一个样本失败不应吞掉其余样本
                errors.append({"sample": s["name"], "fault": ft, "error": f"{type(ex).__name__}: {ex}"})
                continue
            rf, rb = res["res_fault"], res["res_bus_fault"]
            for fb in buses:
                if not bool(rf.at[fb, "converged"]):
                    # 变流器电流没有不动点（例如跟网单元端电压全由自身电流的压降构成、锁相跟着自己转）：
                    # 同 tr4 mgflow/sc.py，该点不计入极值，逐条列出
                    unsolved.append({"sample": s["name"], "fault": ft, "faultBus": b.bus_name(fb),
                                     "residual": finite(float(rf.at[fb, "residual"]))})
                    continue
                fname = b.bus_name(fb)
                if ft == "2ph":
                    keep(bus_q[fb], "ik2MinKA", finite(float(rf.at[fb, "ikss_ka"])), s["name"], fname, "min", by_bus[fb])
                if ft == "1ph":
                    keep(bus_q[fb], "i0x3MinA", finite(float(rf.at[fb, "i0x3_a"])), s["name"], fname, "min", by_bus[fb])
                    keep(bus_q[fb], "i0x3MaxA", finite(float(rf.at[fb, "i0x3_a"])), s["name"], fname, "max", by_bus[fb])
                for rid, rec in relays.items():
                    if (fb, rec["bus"]) not in rb.index:
                        continue  # 另一个电气岛
                    v = rb.loc[(fb, rec["bus"])]
                    vts = [rb.loc[(fb, i)] for i in rec["vt"] if (fb, i) in rb.index]   # PT “或”逻辑
                    qq, per = q[rid], by_rel[rid]
                    i2 = "I-2" in rec["functions"]
                    if rec["end"] is not None and fb == rec["end"]:
                        if ft in ("3ph", "2ph", "2phg"):
                            vpp = min(min(float(x["vmab_pu"]), float(x["vmbc_pu"]), float(x["vmca_pu"])) for x in vts)
                            keep(qq, "vppEndMaxPu", finite(vpp), s["name"], fname, "max", per)
                        if ft == "2ph":
                            keep(qq, "v2EndMinPu", finite(max(float(x["vm2_pu"]) for x in vts)), s["name"], fname, "min", per)
                        if ft in ("2ph", "2phg") and i2:
                            keep(qq, "i2EndMinA", _relay_current_a(res, rec, fb, "2", ties), s["name"], f"{fname}（{ft}）",
                                 "min", per)
                        if ft == "1ph":
                            keep(qq, "v0x3EndMinPu", finite(3.0 * max(float(x["vm0_pu"]) for x in vts)), s["name"], fname,
                                 "min", per)
                            keep(qq, "i0x3EndMinA", _relay_i0x3_a(res, rec, fb, ties), s["name"], fname, "min", per)
                    if ft == "1ph" and "forward" in rec and fb not in rec["forward"]:
                        keep(qq, "i0x3RevMaxA", _relay_i0x3_a(res, rec, fb, ties), s["name"], fname, "max", per)
                    if i2 and ft != "3ph" and "forward" in rec and fb not in rec["forward"]:
                        keep(qq, "i2RevMaxA", _relay_current_a(res, rec, fb, "2", ties), s["name"], f"{fname}（{ft}）",
                             "max", per)
                    if ft == "1ph" and fb == rec["bus"] and rec["branch"] is None:
                        keep(qq, "v0x3BusMinPu", finite(3.0 * float(v["vm0_pu"])), s["name"], fname, "min", per)
                        keep(qq, "i0x3BusMinA", finite(float(rf.at[fb, "i0x3_a"])), s["name"], fname, "min", per)
            if ft == "1ph" and "res_bus_earth" in res:
                for g in grounds:
                    i = b.bus_index(g["bus"])
                    if i not in res["res_bus_earth"].index:
                        continue
                    e = res["res_bus_earth"].loc[i]
                    st = earth.setdefault(g["id"], {"bus": g["bus"], "kind": g["kind"]})
                    per = by_earth.setdefault(g["id"], {})[s["name"]] = {}
                    for col, key in (("ic_a", "icA"), ("il_a", "ilA"), ("ires_a", "iresA")):
                        x = _number(e.get(col))
                        keep(st, key + "Min", x, s["name"], g["bus"], "min")
                        keep(st, key + "Max", x, s["name"], g["bus"], "max")
                        per[key] = x
    online, outaged = _actual_online(actual), _outaged(actual)
    part = {n: k for k, cc in enumerate(nx.connected_components(_galvanic(b, sw))) for n in cc}   # 零序网络分片
    return {"online": sorted(sid for sid in b.sources if online.get(sid) and sid not in outaged),
            "grounds": [g["id"] for g in grounds], "relays": {rid: {"quantities": q[rid], "ctA": relays[rid]["ctA"],
                                                                     "functions": relays[rid]["functions"],
                                                                     "part": part.get(relays[rid]["bus"])}
                                                              for rid in relays},
            "buses": {b.bus_name(i): v for i, v in bus_q.items()}, "earth": earth,
            "bySample": {"relays": by_rel, "buses": {b.bus_name(i): v for i, v in by_bus.items()}, "earth": by_earth},
            "samples": len(spec.get("samples", [])), "faults": len(spec.get("samples", [])) * len(faults) * len(buses),
            "unsolved": unsolved, "errors": errors}


NEGATIVE_OPTIONS = ("suppressed", "admittance")
NEGATIVE_TEXT = {"suppressed": "抑制", "admittance": "导纳"}


def negative_combos(spec: dict) -> list[dict]:
    """``negativeSweep`` 各组（例如光伏逆变器、储能变流器）负序选项的正交组合。

    每个组合：``label``（``PV=admittance,ESS=suppressed``）、``choice``（组 → 选项）、``text``（中文）、
    ``overrides``（电源 → 负序模型，None 为抑制）、``meetsRequirement``（每组选项满足该组 ``required``）。"""
    groups = spec.get("negativeSweep") or []
    combos: list[dict] = [{"choice": {}, "overrides": {}, "ok": True}]
    for g in groups:
        nxt = []
        for c in combos:
            for opt, neg in g["options"].items():
                nxt.append({"choice": {**c["choice"], g["id"]: opt},
                            "overrides": {**c["overrides"], **{sid: neg for sid in g["sources"]}},
                            "ok": c["ok"] and (g.get("required") in (None, opt))})
        combos = nxt
    names = {g["id"]: g.get("name", g["id"]) for g in groups}
    return [{"label": ",".join(f"{k}={v}" for k, v in c["choice"].items()), "choice": c["choice"],
             "text": "、".join(f"{names[k]}{NEGATIVE_TEXT.get(v, v)}" for k, v in c["choice"].items()),
             "overrides": c["overrides"], "meetsRequirement": c["ok"]} for c in combos] if groups else []


def with_negative(spec: dict, overrides: dict) -> dict:
    """样本的变流器负序模型按 ``overrides`` 替换（只换在运的变流器），替换后相同的样本只留第一个。"""
    import copy
    import json

    out, seen = [], set()
    for s in spec.get("samples", []):
        t = copy.deepcopy(s)
        for sid, neg in overrides.items():
            c = t["converters"].get(sid)
            if c:
                c["negative"] = copy.deepcopy(neg)
        key = json.dumps({k: v for k, v in t.items() if k != "name"}, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(t)
    return dict(spec, samples=out)


def sweep_negative(b: Bound, spec: dict, actual: dict, energized_names: list[str], mode: str, **opts) -> tuple[dict, dict]:
    """负序策略正交扫描：每个组合用全部样本（负序模型替换后）重算本断面，返回 (组合 → 窗口, 组合 → 摘要)。"""
    windows, info = {}, {}
    for c in negative_combos(spec):
        sp = with_negative(spec, c["overrides"])
        sec = study_section(b, sp, actual, energized_names, mode, **opts)
        windows[c["label"]] = incomplete(windows_for_section(sp, sec), sec["errors"])
        info[c["label"]] = {"choice": c["choice"], "text": c["text"], "meetsRequirement": c["meetsRequirement"],
                            "samples": len(sp["samples"]), "faults": sec["faults"], "unsolved": len(sec["unsolved"]),
                            "errors": sec["errors"][:3]}
    return windows, info


# ---------------------------------------------------------------- windows
def _val(qty: dict, key: str) -> float | None:
    x = qty.get(key)
    return None if x is None else x["value"]


def windows_for_section(spec: dict, sec: dict) -> list[dict]:
    """一个断面的整定窗口，公式同 tr4 mgflow/protection.py windows_for_mode。"""
    f = spec.get("factors", {})
    rows = []

    def add(rid: str, fid: str, lo, hi, basis_lo: str, basis_hi: str, via: dict | None = None) -> None:
        name, unit, *_ = FORMULAS[fid]
        ok = lo is not None and hi is not None and lo <= hi
        rows.append({"relay": rid, "formula": fid, "function": name, "unit": unit, "lo": lo, "hi": hi,
                     "feasible": bool(ok), "status": "unknown" if lo is None or hi is None else ("ok" if ok else "infeasible"),
                     "basisLo": basis_lo, "basisHi": basis_hi, "governing": via or {}})

    relays = sec["relays"]
    rspec = {r["id"]: r for r in spec.get("relays", [])}
    on = set(sec.get("grounds") or [])
    gated: dict[str, set] = {}
    for rid, r in relays.items():
        qy = r["quantities"]
        rs = rspec.get(rid, {})
        gates = rs.get("activeWithGrounds") or {}
        for fid in r["functions"]:
            if fid in gates and not on & set(gates[fid]):
                name, unit, *_ = FORMULAS[fid]
                rows.append({"relay": rid, "formula": fid, "function": name, "unit": unit, "lo": None, "hi": None,
                             "feasible": None, "status": "inactive",
                             "basisLo": f"接地点 {'、'.join(gates[fid])} 均未投入，本功能退出（定值区随接地点切换）",
                             "basisHi": "", "governing": {}})
                gated.setdefault(rid, set()).add(fid)
                continue
            if fid == "V-1":
                v = _val(qy, "vppEndMaxPu")
                add(rid, fid, None if v is None else f["kSen27"] * v, f["uMinOperatePu"] / f["kRel27"],
                    f"区末故障保护处最高残压 {v:.3f}" if v is not None else "区末故障无结果", "最低运行电压 / k_rel27",
                    {"lo": qy.get("vppEndMaxPu")})
            elif fid == "V-2":
                v = _val(qy, "v2EndMinPu")
                add(rid, fid, f["u2BlockPu"], None if v is None else v / f["kSen47"], f"{f['u2BlockPu']:g} U_n",
                    f"区末两相故障负序电压最小 {v:.3f} / {f['kSen47']:g}" if v is not None else "区末两相故障无结果",
                    {"hi": qy.get("v2EndMinPu")})
            elif fid in ZERO_OC:
                rev, end = _val(qy, "i0x3RevMaxA"), _val(qy, "i0x3EndMinA")
                rev = 0.0 if rev is None else rev
                add(rid, fid, f["kRel0"] * rev, None if end is None else end / f["kSen0"],
                    f"区外单相接地流过本保护的 3I0 最大 {rev:.2f} A",
                    f"末端单相接地 3I0 最小 {end:.2f} A / {f['kSen0']:g}" if end is not None else "末端单相接地无结果",
                    {"lo": qy.get("i0x3RevMaxA"), "hi": qy.get("i0x3EndMinA")})
            elif fid == "F-6":
                v = _val(qy, "v0x3EndMinPu")
                add(rid, fid, 3 * f["u0BlockPu"], None if v is None else v / f["kSen59N"], f"3 × {f['u0BlockPu']:g} U_n",
                    f"末端单相接地 3U0 最小 {v:.2f} / {f['kSen59N']:g}" if v is not None else "末端单相接地无结果",
                    {"hi": qy.get("v0x3EndMinPu")})
            elif fid == "I-2":
                end, rev = _val(qy, "i2EndMinA"), _val(qy, "i2RevMaxA")
                dirn = "I-2" in (rs.get("directional") or [])
                unb = f["i2UnbFrac"] * float(rs["iLmaxA"])
                terms = {"正常不平衡": f["kRel46"] * unb, "装置最小整定": f["i2MinCtFrac"] * float(r["ctA"])}
                if not dirn and rev is not None:
                    terms["区外故障"] = f["kRel46"] * rev
                key = max(terms, key=terms.get)
                text = {"正常不平衡": f"{f['kRel46']:g} × {f['i2UnbFrac']:g} × I_L.max {float(rs['iLmaxA']):.1f} A",
                        "装置最小整定": f"{f['i2MinCtFrac']:g} × CT {float(r['ctA']):g} A",
                        "区外故障": f"{f['kRel46']:g} × 区外故障流过本保护的 I2 最大 {rev or 0.0:.1f} A"}[key]
                add(rid, fid, terms[key], None if end is None else end / f["kSen46"],
                    text + ("（带方向，不躲区外故障）" if dirn else ""),
                    f"区末两相（含接地）I2 最小 {end:.1f} A / {f['kSen46']:g}" if end is not None else "区末两相短路无结果",
                    {"lo": qy.get("i2RevMaxA") if key == "区外故障" else None, "hi": qy.get("i2EndMinA"),
                     "loTerms": terms, "directional": dirn, "i2RevMaxA": rev})
            elif fid == "GS-4":
                v = _val(qy, "v0x3BusMinPu")
                add(rid, fid, 3 * f["u0BlockPu"], None if v is None else v / f["kSen59N"], f"3 × {f['u0BlockPu']:g} U_n",
                    f"母线单相接地 3U0 最小 {v:.2f} / {f['kSen59N']:g}" if v is not None else "母线单相接地无结果",
                    {"hi": qy.get("v0x3BusMinPu")})
    # GS-3 的下限取本断面零序过流（有解者）下限的最大值，放在零序过流之后算。【v9】只取同一零序网络片（不经变压器
    # 相连）内的零序过流：tr4 取全部，tr4 方案只有 35 kV 小电阻接地，两者结果相同；10 kV 也改小电阻时须分片
    for rid, r in relays.items():
        if "GS-3" in r["functions"] and not (rid in gated and "GS-3" in gated[rid]):
            dn = [w["lo"] for w in rows if w["formula"] in ZERO_OC and w["feasible"]
                  and relays[w["relay"]].get("part") == r.get("part")]
            v = _val(r["quantities"], "i0x3BusMinA")
            add(rid, "GS-3", f["kRelGs3"] * max(dn) if dn else None, None if v is None else v / f["kSenGs3"],
                f"{f['kRelGs3']:g} × 下级零序过流下限的最大值" + ("" if dn else "（无有解的下级零序过流）"),
                f"母线单相接地 3I0 最小 {v:.1f} A / {f['kSenGs3']:g}" if v is not None else "母线单相接地无结果",
                {"hi": r["quantities"].get("i0x3BusMinA")})
    for bd in spec.get("busDifferential", []):
        cts = [relays[x]["ctA"] for x in bd["relays"] if x in relays]
        bq = sec["buses"].get(bd["bus"])
        if not cts or bq is None:
            continue
        ik2 = _val(bq, "ik2MinKA")
        add(f"BUS_{bd['bus']}", "BUS-1", f["diffPickupCtFrac"] * max(cts), None if ik2 is None else 1000 * ik2 / f["kSen87"],
            f"{f['diffPickupCtFrac']:g} × 母线上最大 CT 一次 {max(cts):g} A",
            f"母线两相最小 {1000 * ik2:.0f} A / {f['kSen87']:g}" if ik2 is not None else "母线两相短路无结果",
            {"hi": bq.get("ik2MinKA")})
    return rows


def incomplete(windows: list[dict], errors: list) -> list[dict]:
    """有样本或故障类型计算失败时，“有解”不能确认（补上失败的样本只会使下限变大、上限变小），改记 unknown；
    “无解”保持（GS-3 的下限取有解的下级零序过流，补样本后可能变小，是唯一的例外，按 unknown 处理）。"""
    if errors:
        for w in windows:
            if w["status"] == "ok" or (w["formula"] == "GS-3" and w["status"] == "infeasible"):
                w.update(status="unknown", feasible=False, note=f"{len(errors)} 个样本、故障类型计算失败，结论不能确认")
    return windows


def protection_asym(spec: dict, sections: list[dict]) -> list[dict]:
    """各断面窗口合并：下限取最大、上限取最小；同时列出每个断面的窗口。"""
    merged: dict[tuple[str, str], dict] = {}
    relays = {r["id"]: r for r in spec.get("relays", [])}
    for sec in sections:
        fs = sec.get("faultStudy")
        if not fs or fs.get("status") != "ok":
            continue
        for w in fs["windows"]:
            key = (w["relay"], w["formula"])
            r = relays.get(w["relay"], {})
            m = merged.setdefault(key, {"relay": w["relay"], "bay": r.get("bay", f"{w['relay'][4:]} 母线"),
                                        "cls": r.get("cls", "母线"), "formula": w["formula"], "function": w["function"],
                                        "unit": w["unit"], "lo": None, "hi": None, "sections": []})
            m["sections"].append({"signature": sec["signature"], "mode": sec["mode"], "hours": sec.get("hours"),
                                  "lo": w["lo"], "hi": w["hi"], "status": w["status"], "basisLo": w["basisLo"],
                                  "basisHi": w["basisHi"], "governing": w["governing"]})
            if w["status"] != "inactive":
                _merge(m, w)
        # 按负序策略分组的窗口：同样下限取各断面最大、上限取最小
        for label, rows in (fs.get("windowsByNegative") or {}).items():
            meta = (fs.get("negativeSweep") or {}).get(label, {})
            for w in rows:
                m = merged.get((w["relay"], w["formula"]))
                if m is not None and w["status"] != "inactive":
                    g = m.setdefault("byNegative", {}).setdefault(label, {
                        "text": meta.get("text", label), "meetsRequirement": meta.get("meetsRequirement", True),
                        "lo": None, "hi": None, "unknown": False})
                    _merge(g, w)
    out = []
    for m in merged.values():
        active = [s for s in m["sections"] if s["status"] != "inactive"]
        if not active:     # 各断面都按接地点退出
            m["feasible"], m["status"] = None, "inactive"
            out.append(m)
            continue
        unknown = m["lo"] is None or m["hi"] is None or any(s["status"] == "unknown" for s in active)
        m["feasible"] = (not unknown) and m["lo"] <= m["hi"]
        m["status"] = "unknown" if unknown else ("ok" if m["feasible"] else "infeasible")
        for g in (m.get("byNegative") or {}).values():
            unk = g.pop("unknown") or g["lo"] is None or g["hi"] is None
            g["status"] = "unknown" if unk else ("ok" if g["lo"] <= g["hi"] else "infeasible")
        out.append(m)
    return out


def _merge(m: dict, w: dict) -> None:
    if w["lo"] is not None:
        m["lo"] = w["lo"] if m["lo"] is None else max(m["lo"], w["lo"])
    if w["hi"] is not None:
        m["hi"] = w["hi"] if m["hi"] is None else min(m["hi"], w["hi"])
    if "unknown" in m and w["status"] == "unknown":
        m["unknown"] = True


def run(b: Bound, cases: list[dict], sc_out: list[dict]) -> list[dict] | None:
    """对 ``solve_sections`` 的每个短路断面做不对称故障计算，结果写进断面行的 ``faultStudy``，返回合并后的窗口。"""
    spec = spec_of(b)
    if not spec:
        return None
    validate(b, spec)
    opts = spec.get("solverOptions") or {}
    by_sig = {c["signature"]: c for c in cases}
    for row in sc_out:
        case = by_sig.get(row["signature"])
        if case is None or case.get("actual") is None or not row.get("energizedBuses"):
            row["faultStudy"] = {"status": "skipped", "reason": "no_state_record" if case is None or case.get("actual") is None
                                 else "no_energized_bus"}
            continue
        try:
            sec = study_section(b, spec, case["actual"], row["energizedBuses"], row["mode"],
                                tolerance=float(opts.get("tolerance", 1e-9)), max_iterations=int(opts.get("maxIterations", 2000)))
        except FaultStudyError:
            raise
        except Exception as ex:  # noqa: BLE001
            row["faultStudy"] = {"status": "error", "error": f"{type(ex).__name__}: {ex}"}
            continue
        sec["status"] = "ok"
        sec["windows"] = incomplete(windows_for_section(spec, sec), sec["errors"])
        if spec.get("negativeSweep"):
            sec["windowsByNegative"], sec["negativeSweep"] = sweep_negative(
                b, spec, case["actual"], row["energizedBuses"], row["mode"],
                tolerance=float(opts.get("tolerance", 1e-9)), max_iterations=int(opts.get("maxIterations", 2000)))
        row["faultStudy"] = sec
    return protection_asym(spec, sc_out)


def _summary_counts(rows: list[dict]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for r in rows:
        d = out.setdefault(r["formula"], {"ok": 0, "infeasible": 0, "unknown": 0})
        d[r["status"]] = d.get(r["status"], 0) + 1
    return out

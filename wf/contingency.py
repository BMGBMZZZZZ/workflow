"""N-1 叠加：在全年逐段潮流的各运行状态上逐个退出一个元件，计算事故后稳态。

输入：fsm-mg 回放结果的区间、网络绑定、拓扑映射、全年逐段潮流的逐段表（用于筛选时刻）。
输出：``n1-report.v1``，含各（方式 × 事故）的结论、转供动作、越限、分支路的事故后最大电流，
      以及与正常方式最大电流合并后的“整定用负荷电流基础值”。

事故集（自动生成，可用 ``classes`` 选择）：

* ``infeed``  一回进线退出（并网点的每台开关）；最后一回进线失去（转供后仍无进线）记为 ISLANDING
              （属失网事件，由能量层回放，不在这里算潮流）；
* ``branch``  岛内一条线路或一台变压器退出；
* ``tie``     一台闭合的母联/分段开关误跳（绑定里两端都在岛内的母线-母线开关，进线开关除外）；
* ``source``  一台电源退出；成组的可调度电源（储能、柴发、水电）的功率由同组其余在线成员按比例分担，
              光伏、风电不分担（最大功率跟踪运行，不能多发）。

转供（备自投、母联转供），在事故后、算潮流之前处理：

* ``topology.transfers``：声明式。方式名 → 事故号（如 ``line:TL1``、``tie:BC35``；旧写法用进线开关号）→
  转入的方式名，或动作 ``{"close": [...], "open": [...]}``；
* ``topology.autoTransfer``：自动搜索，模拟分段/进线备自投。事故后有带负荷或电源的母线失电时，按 ``close``
  列出的顺序逐个试合一台断开的开关，取第一台能恢复全部失电负荷母线（其次是电源母线）且不合环的开关；
  ``isolateIdle``（缺省 true）随后断开因转供而空充的串联元件（例如进线退出、合 10 kV 母联后，同回主变从低压侧
  反充高压母线），与“每个闭合开关都在供电路径上”的规则一致；``reconnectSources``（缺省 true）决定恢复供电的
  母线上的电源是否重新并网。
  转供后的潮流、越限（含母联开关额定电流）照常校核；转供动作期间短时失电的负荷记入 ``interruptedLoadMaxMW``。

事故后的响应都是稳态假设：

* 负荷组在 ``elements`` 里分摊到多个负荷元件时，失电元件的份额按 ``onElementLoss`` 处理：
  ``redistribute``（双路供电，转移到其余元件）或 ``shed``（默认，失去）；
* 并网时功率缺额由电网平衡，定功率运行的电源分担后超过额定容量的部分按限幅处理（记入 curtailedMaxMW）；
  孤网时有功缺额由全部在线构网源按额定容量比例分担（下垂的稳态近似），网损由参考源承担；
* 绑定给出 ``contingencyResponse.shedOnSourceLoss`` 时，孤网失去电源后联切所列负荷组（快速减载）；参考源退出时改由其余在线构网源担任，没有则记为 COLLAPSE；
* 绑定给出 ``contingencyResponse.shedOnTransfer`` 时，转供动作联切所列负荷组（备自投联切，用于剩余主变容量不足的接线）。
  给数组时任何转供都联切；给对象（开关号 → 负荷组）时只在转供合上该开关时联切，例如 10 kV 分段备自投合母联
  时联切三级负荷，35 kV 侧转供不改变主变台数、不联切。联切是无条件的（不看转供后是否真的过载），
  按过负荷分轮联切的装置在轻载时段切得更少，这里的失负荷是上限；
* 与主网断开的电源一律按跳闸处理，不形成第二个岛。

不含：事故后的暂态（电压/频率跌落、备自投动作时间与闭锁逻辑、电动机自启动冲击）、母线故障（母线故障时备自投
应闭锁，这里的事故只是元件退出）、N-1-1、检修方式下的短路水平变化。

``sample``：``screen`` 只算每个运行状态里按极值筛出的时刻（负荷、购售电、各类电源出力、正常方式下的
最大负载率和最低/最高电压，各取 ``topK`` 个）；``all`` 算全部区间。筛选是启发式的，结论以 ``all`` 为准。
"""

from __future__ import annotations

import copy
import math
import time
from collections import defaultdict

import networkx as nx
import numpy as np

from . import sections
from .binding import Bound
from .descriptor import _actual_online, _outaged, network_graph, switch_states
from .solve import _load_rows, apply_injections, build_pf_state, run_pf, switch_currents, switch_flow_index
from .util import canonical

CLASSES = ("infeed", "branch", "tie", "source")


def _pcc_switch_ids(b: Bound) -> set[str]:
    """并网点进线开关在绑定里的 id（``elements.pcc`` 里写的是 pandapower 开关名）。"""
    names = {n for p in b.binding["elements"]["pcc"] for n in (p.get("switches") or [p.get("switch")]) if n}
    return {sid for sid, spec in b.switches.items() if spec["switch"] in names}


def tie_switches(b: Bound) -> list[str]:
    """母联类开关：绑定 ``elements.switches`` 里两端都在岛内的母线-母线开关，并网点进线开关除外。"""
    island = {b.bus_index(n) for n in b.binding["islandBuses"]}
    pcc = _pcc_switch_ids(b)
    out = []
    for sid, spec in b.switches.items():
        r = b.net.switch.loc[b.index("switch", spec["switch"])]
        if sid not in pcc and r["et"] == "b" and int(r["bus"]) in island and int(r["element"]) in island:
            out.append(sid)
    return out


def _branch_switch(b: Bound, table: str, idx: int) -> str | None:
    """装在该线路或变压器上的绑定开关；没有则 None。"""
    et = {"line": "l", "trafo": "t"}[table]
    for sid, spec in b.switches.items():
        r = b.net.switch.loc[b.index("switch", spec["switch"])]
        if r["et"] == et and int(r["element"]) == idx:
            return sid
    return None


def contingencies(b: Bound, classes=CLASSES) -> list[dict]:
    """由网络和绑定自动生成事故集。"""
    out = []
    net = b.net
    if "infeed" in classes:
        by_name = {spec["switch"]: sid for sid, spec in b.switches.items()}
        for p in b.binding["elements"]["pcc"]:
            for name in p.get("switches") or ([p["switch"]] if p.get("switch") else []):
                out.append({"id": f"infeed:{name}", "kind": "infeed", "switch": by_name.get(name, name)})
    if "branch" in classes:
        island = {b.bus_index(n) for n in b.binding["islandBuses"]}
        for i, r in net.line.iterrows():
            if int(r["from_bus"]) in island and int(r["to_bus"]) in island:
                out.append({"id": f"line:{r['name']}", "kind": "branch", "table": "line", "name": r["name"]})
        for i, r in net.trafo.iterrows():
            if int(r["hv_bus"]) in island and int(r["lv_bus"]) in island:
                out.append({"id": f"trafo:{r['name']}", "kind": "branch", "table": "trafo", "name": r["name"]})
    if "tie" in classes:
        for sid in tie_switches(b):
            out.append({"id": f"tie:{sid}", "kind": "tie", "switch": sid})
    if "source" in classes:
        for sid in b.sources:
            out.append({"id": f"source:{sid}", "kind": "source", "source": sid})
    return out


class _Plan:
    """某个运行状态叠加某个事故后的结构结果，同一状态的各时刻复用。"""
    __slots__ = ("status", "detail", "net", "meta", "src_factor", "load_factor", "lost_share", "energized",
                 "arrays", "transfer", "cap", "shed", "action", "switches", "interrupt_share", "sw_index",
                 "dropped", "lost_disp", "re_live")


def _group_of(mapper, sid: str, fsm_mode: str) -> tuple[str | None, dict[str, float]]:
    for gid, spec in (mapper.agg or {}).items():
        if sid in spec["members"]:
            return gid, dict(mapper._members(gid, fsm_mode))
    return None, {sid: 1.0}


def _declared(topo: dict, tmode: str, ctg: dict):
    """绑定声明的转供：先按事故号，再按开关号（旧写法，只用于进线）。"""
    row = (topo.get("transfers") or {}).get(tmode) or {}
    if ctg["id"] in row:
        return row[ctg["id"]]
    if ctg["kind"] == "infeed" and ctg["switch"] in row:
        return row[ctg["switch"]]
    return None


def _plan(b: Bound, mapper, pt: dict, ctg: dict, blackstart_ref: str | None, limits: dict) -> _Plan:
    pl = _Plan()
    pl.status, pl.detail, pl.transfer, pl.shed, pl.cap = "ok", None, None, [], {}
    pl.action, pl.switches, pl.interrupt_share = None, None, {}
    pl.dropped, pl.lost_disp, pl.re_live = [], [], []
    actual = copy.deepcopy(pt["actual"])
    mode = pt["mode"]
    topo = b.binding.get("topology") or {}
    auto = topo.get("autoTransfer") or {}
    given = {s["id"]: bool(s.get("closed")) for s in actual.get("switches", [])}
    sw_rows = {sid: given.get(sid, bool(b.net.switch.at[b.index("switch", spec["switch"]), "closed"]))
               for sid, spec in b.switches.items()} | {k: v for k, v in given.items() if k not in b.switches}
    pre_rows = dict(sw_rows)
    online = _actual_online(actual)
    for sid in _outaged(actual):
        online[sid] = False
    dropped: set[str] = set()
    branch, own, ends = None, None, ()

    if ctg["kind"] in ("infeed", "tie"):
        own = ctg["switch"]
        if not sw_rows.get(own, False):
            pl.status = "notApplicable"
            return pl
        sw_rows[own] = False
        r = b.net.switch.loc[b.index("switch", b.switches[own]["switch"])] if own in b.switches else None
        ends = (int(r["bus"]), int(r["element"])) if r is not None else ()
    elif ctg["kind"] == "branch":
        branch = (ctg["table"], b.index(ctg["table"], ctg["name"]))
        el = b.net[branch[0]].loc[branch[1]]
        ends = (int(el["from_bus"]), int(el["to_bus"])) if branch[0] == "line" else (int(el["hv_bus"]), int(el["lv_bus"]))
        own = _branch_switch(b, *branch)
        if own is not None and sw_rows.get(own):
            sw_rows[own] = False          # 支路退出连同其开关（只影响转供后开关位置的报告）
    else:
        if not online.get(ctg["source"]):
            pl.status = "notApplicable"
            return pl
        dropped.add(ctg["source"])

    island = {b.bus_index(n) for n in b.binding["islandBuses"]}
    ref0 = (actual.get("reference") or {}).get("id") or blackstart_ref

    def reach(rows: dict, drop: set, cut: bool = True):
        """给定开关位置：（参考源，主网母线集合，母线图）。主网：并网时是外网所在的连通片，
        孤网时是参考源所在的连通片；参考源被切到主网之外时，取能带到最多岛内母线的构网源。"""
        a2 = dict(actual, switches=[{"id": k, "closed": v} for k, v in rows.items()])
        g = network_graph(b, switch_states(b, a2))
        if cut and branch and g.has_edge(*ends):
            g.remove_edge(*ends)

        def comp(bus: int) -> set[int]:
            return set(nx.node_connected_component(g, bus)) if bus in g else set()

        if mode == "G":
            p = b.binding["elements"]["pcc"][0]
            return None, comp(int(b.net.ext_grid.at[b.index("ext_grid", p["extGrid"]), "bus"])), g
        cands = [ref0] + [s for s, spec in b.sources.items() if s != ref0 and spec.get("gridForming")]
        cands = [s for s in cands if s in b.sources and online.get(s) and s not in drop]
        best = None
        for s in cands:
            c = comp(b.bus_index(b.sources[s]["bus"]))
            if best is None or len(c & island) > len(best[1] & island):
                best = (s, c)
            if s == ref0 and len(c & island) >= len(island) - 4:
                break
        return (best[0], best[1], g) if best else (None, set(), g)

    _, main_pre, g_pre = reach(pre_rows, set(), cut=False)
    if branch and not g_pre.has_edge(*ends):
        pl.status = "notApplicable"
        return pl
    _, main1, g1 = reach(sw_rows, dropped)

    # 需要保供的母线：事故前带电、接有负荷或在线电源的岛内母线
    load_bus = {int(b.net.load.at[i, "bus"]) for gid in b.loads for i, s in _load_rows(b, gid) if s > 0}
    src_bus = {b.bus_index(s["bus"]) for sid, s in b.sources.items() if online.get(sid) and sid not in dropped}
    need_l, need_s = load_bus & main_pre & island, src_bus & main_pre & island

    def score(m: set) -> tuple[int, int]:
        return len(need_l - m), len(need_s - m)

    # 转供（备自投、母联转供）：绑定声明的优先；否则按 autoTransfer 的候选开关顺序逐个试合
    chosen = None
    decl = _declared(topo, pt.get("topologyMode") or "", ctg)
    if decl is not None:
        if isinstance(decl, str):
            rows = dict(sw_rows) | {k: bool(v) for k, v in topo["modes"][decl].items()}
        else:
            rows = dict(sw_rows) | {k: True for k in decl.get("close", [])} | {k: False for k in decl.get("open", [])}
        if own is not None:
            rows[own] = False             # 故障元件不随转供恢复
        chosen = ("declared", rows)
    elif auto.get("close") and score(main1) != (0, 0):
        allow_loop = bool(topo.get("allowLoop"))
        base_cyc = len(nx.cycle_basis(g1.subgraph(main1)))
        best_sc = score(main1)
        for c in auto["close"]:
            if c == own or c not in sw_rows or sw_rows[c]:
                continue
            trial = dict(sw_rows, **{c: True})
            _, m2, g2 = reach(trial, dropped)
            if not allow_loop and len(nx.cycle_basis(g2.subgraph(m2))) > base_cyc:
                continue                  # 合环：备自投不并列两个电源
            sc = score(m2)
            if sc < best_sc:
                best_sc, chosen = sc, ("auto", trial)
                if sc == (0, 0):
                    break
    if chosen is not None:
        by, rows = chosen
        _, m2, _ = reach(rows, dropped)
        if by == "auto" and auto.get("isolateIdle", True):
            # 转供后空充的串联元件随之断开（例如进线退出、合 10 kV 母联后，同回主变从低压侧反充高压母线）
            keep = (load_bus | src_bus) & m2
            touched = (main_pre - main1) | set(ends)
            pcc_ids = _pcc_switch_ids(b)
            for _ in range(3):
                changed = False
                for sid in b.switches:
                    if not rows.get(sid) or sid in pcc_ids:
                        continue
                    t2 = dict(rows, **{sid: False})
                    _, m3, _ = reach(t2, dropped)
                    cut_off = m2 - m3
                    if cut_off and keep <= m3 and cut_off & touched:
                        rows, m2, changed = t2, m3, True
                if not changed:
                    break
        sw_rows = rows
        pl.action = {"by": by,
                     "close": sorted(k for k, v in rows.items() if v and not pre_rows.get(k)),
                     "open": sorted(k for k, v in rows.items() if not v and pre_rows.get(k) and k != own)}
        pl.switches = {k: sw_rows[k] for k in b.switches}
        pl.transfer = decl if isinstance(decl, str) else next(
            (n for n, pos in (topo.get("modes") or {}).items()
             if set(pos) == set(b.switches) and all(bool(pos[k]) == sw_rows[k] for k in pos)), None)

    if ctg["kind"] == "infeed":
        pcc_left = any(sw_rows.get(s, False) for s in _pcc_switch_ids(b))
        if not pcc_left:
            pl.status, pl.detail = "ISLANDING", "失去最后一回进线：属失网事件，由能量层按失网回放"
            return pl
    actual["switches"] = [{"id": k, "closed": v} for k, v in sw_rows.items()]
    ref, main, _ = reach(sw_rows, dropped)
    if mode == "G" and not (main & island):
        pl.status, pl.detail = "ISLANDING", "事故后岛内母线与外网全部断开：属失网事件，由能量层按失网回放"
        return pl
    if mode != "G":
        if ref is None:
            pl.status, pl.detail = "COLLAPSE", "孤网失去全部构网型电源"
            return pl
        actual["reference"] = {**(actual.get("reference") or {}), "id": ref}
    restored = (main_pre - main1) & main          # 由转供恢复供电的母线：转供动作期间短时失电
    if pl.action is not None and not auto.get("reconnectSources", True):
        dropped |= {sid for sid, s in b.sources.items() if online.get(sid) and b.bus_index(s["bus"]) in restored}
    for sid, s in b.sources.items():
        if online.get(sid) and b.bus_index(s["bus"]) not in main:
            dropped.add(sid)
    for key in ("sources", "units"):
        for r in actual.get(key, []):
            if r["id"] in dropped:
                r["online"] = False
    if mode != "G" and not any(online.get(s) and s not in dropped and b.sources[s].get("gridForming") for s in b.sources):
        pl.status, pl.detail = "COLLAPSE", "孤网失去全部构网型电源"
        return pl

    net, meta = build_pf_state(b, actual, mode, blackstart_ref)
    if branch:
        net[branch[0]].at[branch[1], "in_service"] = False
    dead = set(int(i) for i in net.bus.index) - main
    island_dead = dead & island
    for i in island_dead:   # 失电母线及其上的元件显式退出，不依赖求解器的孤立节点处理
        net.bus.at[i, "in_service"] = False
    for tab, cols in (("line", ("from_bus", "to_bus")), ("trafo", ("hv_bus", "lv_bus"))):
        for i, r in net[tab].iterrows():
            if int(r[cols[0]]) in island_dead or int(r[cols[1]]) in island_dead:
                net[tab].at[i, "in_service"] = False
    for tab in ("sgen", "gen", "load"):
        for i, r in net[tab].iterrows():
            if int(r["bus"]) in island_dead:
                net[tab].at[i, "in_service"] = False

    # 成组电源：退出成员的份额由同组其余在线的可调度成员按比例分担。光伏、风电按最大功率跟踪运行，
    # 不能替退出的成员多发，退出成员的出力随之失去（并网由电网、孤网由构网源平衡）；
    # 不计弃光时段电站控制器放开其余成员限发的情形
    pl.src_factor = {}
    for sid in b.sources:
        if not online.get(sid):
            continue
        gid, shares = _group_of(mapper, sid, mode)
        if sid in dropped:
            pl.src_factor[sid] = 0.0
            continue
        if b.sources[sid]["kind"] in ("pv", "wind"):
            pl.src_factor[sid] = 1.0
            continue
        alive = sum(v for m, v in shares.items() if online.get(m) and m not in dropped)
        total = sum(v for m, v in shares.items() if online.get(m))
        pl.src_factor[sid] = total / alive if alive > 0 else 0.0
    # 孤网失去可调度电源（储能、机组）：缺额或富余由其余在线构网源按额定容量比例承担。逐时刻判断见 _over_frequency
    pl.dropped = sorted(s for s in dropped if online.get(s))
    if mode != "G":
        pl.lost_disp = [s for s in pl.dropped if b.sources[s]["kind"] not in ("pv", "wind")]
        pl.re_live = [s for s, spec in b.sources.items()
                      if online.get(s) and s not in dropped and spec["kind"] in ("pv", "wind")]
    # 并网时定功率电源按额定容量限幅
    pl.cap = {}
    if mode == "G":
        for sid, k in pl.src_factor.items():
            if k > 1.0:
                spec = b.sources[sid]["element"]
                pl.cap[sid] = float(b.net[spec["table"]].at[b.index(spec["table"], spec["name"]), "sn_mva"])
    # 负荷组：失电元件的份额转移或失去；孤网失源时、转供动作时联切指定负荷组
    resp = b.binding.get("contingencyResponse") or {}
    shed = set(resp.get("shedOnSourceLoss") or []) if (mode != "G" and dropped) else set()
    if pl.action is not None:
        sot = resp.get("shedOnTransfer") or []
        if isinstance(sot, dict):         # 按转供合上的开关（备自投装置）给出联切负荷组
            for sw in pl.action["close"]:
                shed |= set(sot.get(sw) or [])
        else:
            shed |= set(sot)
    pl.shed = sorted(shed & set(b.loads))
    pl.load_factor, pl.lost_share = {}, {}
    for gid, spec in b.loads.items():
        rows = _load_rows(b, gid)
        bus_of = {i: int(net.load.at[i, "bus"]) for i, _ in rows}
        policy = spec.get("onElementLoss", "shed")
        if gid in shed:
            for i, _ in rows:
                pl.load_factor[i] = 0.0
            pl.lost_share[gid] = 1.0
            continue
        alive = [(i, s) for i, s in rows if bus_of[i] not in island_dead]
        a = sum(s for _, s in alive)
        k = (1.0 / a) if (policy == "redistribute" and a > 0) else 1.0
        for i, s in rows:
            pl.load_factor[i] = k if (i, s) in alive else 0.0
        pl.lost_share[gid] = 0.0 if (policy == "redistribute" and a > 0) else 1.0 - a
        # 转供动作期间（备自投死区）短时失电的份额：双路供电且另一路始终带电的负荷不计
        on_restored = sum(s for i, s in rows if bus_of[i] in restored)
        rides = policy == "redistribute" and sum(s for i, s in rows if bus_of[i] in main1) > 0
        if on_restored > 0 and not rides:
            pl.interrupt_share[gid] = on_restored
    pl.net, pl.meta = net, meta
    pl.energized = sorted(b.bus_name(i) for i in main & island)
    pl.arrays = _arrays(b, net, pl.energized, limits)
    pl.sw_index = switch_flow_index(b, net)
    return pl


def _arrays(b: Bound, net, energized: list[str], limits: dict) -> dict:
    idx = np.array([b.bus_index(n) for n in energized], dtype=int)
    lo, hi = np.full(len(idx), -np.inf), np.full(len(idx), np.inf)
    for k, i in enumerate(idx):
        vn = float(net.bus.at[i, "vn_kv"])
        for band in limits.get("voltagePu", []):
            if band["vnKvMin"] <= vn <= band["vnKvMax"]:
                lo[k], hi[k] = band["min"], band["max"]
                break
    return {"bus": idx, "lo": lo, "hi": hi, "names": energized,
            "line": [str(n) for n in net.line["name"]], "trafo": [str(n) for n in net.trafo["name"]]}


def _over_frequency(pl: _Plan, inj: dict, tol: float = 1e-6) -> bool:
    """孤网失去的可调度电源原在充电、且光伏或风电有出力：事故后功率富余、频率升高，光伏、风电本应按过频降功率
    （P-f droop）减出力，这里不建模，剩余构网源的负载率因此是上界。"""
    if not pl.lost_disp or not pl.re_live:
        return False
    lost = sum(inj.get(k, {}).get(s, 0.0) for s in pl.lost_disp for k in ("storage", "units"))
    re_p = sum(inj.get("renewables", {}).get(s, 0.0) for s in pl.re_live)
    return lost < -tol and re_p > tol


def _inject(b: Bound, pl: _Plan, inj: dict) -> tuple[float, float, float]:
    """按事故后的分担系数写入功率，返回（失去的负荷，电源限幅量，转供期间短时失电的负荷），单位 MW。"""
    adj = dict(inj)
    curtailed = 0.0
    for key in ("storage", "units", "renewables"):
        adj[key] = {}
        for sid, p in inj.get(key, {}).items():
            q = p * pl.src_factor.get(sid, 1.0)
            cap = pl.cap.get(sid)
            if cap is not None and abs(q) > cap:
                curtailed += abs(q) - cap
                q = math.copysign(cap, q)
            adj[key][sid] = q
    apply_injections(b, pl.net, pl.meta, adj)
    net = pl.net
    for i, k in pl.load_factor.items():
        if k == 0.0:
            net.load.at[i, "in_service"] = False
        elif k != 1.0:
            net.load.at[i, "p_mw"] *= k
            net.load.at[i, "q_mvar"] *= k
    if pl.meta["slack"] != "grid":
        _share_by_rating(b, pl)
    lost = sum(inj["loads"].get(gid, 0.0) * share for gid, share in pl.lost_share.items())
    interrupted = sum(inj["loads"].get(gid, 0.0) * share for gid, share in pl.interrupt_share.items())
    return lost, curtailed, interrupted


def _share_by_rating(b: Bound, pl: _Plan) -> None:
    """孤网事故后：有功缺额由全部在线构网源按额定容量比例分担（一次调频/下垂的稳态近似），
    不再沿用事故前的调度出力，否则缺额会全部落在参考源一台上。网损仍由参考源承担。"""
    net, meta = pl.net, pl.meta

    def sn(sid: str) -> float:
        spec = b.sources[sid]["element"]
        return float(b.net[spec["table"]].at[b.index(spec["table"], spec["name"]), "sn_mva"])

    gf = [sid for sid in meta["_el"] if b.sources[sid].get("gridForming")]
    other = sum(float(net[tab].at[idx, "p_mw"]) for sid, (tab, idx) in meta["_el"].items() if sid not in gf)
    load = float(net.load.loc[net.load["in_service"], "p_mw"].sum())
    total_sn = sn(meta["slack"]) + sum(sn(s) for s in gf)
    need = load - other
    for sid in gf:
        tab, idx = meta["_el"][sid]
        p = need * sn(sid) / total_sn
        net[tab].at[idx, "p_mw"] = p
        meta["pq"][sid]["pMW"] = p
        if tab == "sgen":
            q = p * math.tan(math.acos(max(min(float(b.sources[sid].get("pf", {}).get("cosPhi", 1.0)), 1.0), 1e-6)))
            net.sgen.at[idx, "q_mvar"] = q
            meta["pq"][sid]["qMVar"] = q


def _check(b: Bound, pl: _Plan, limits: dict) -> dict:
    """事故后越限与支路电流（数组运算，避免逐行访问）。"""
    net, a = pl.net, pl.arrays
    viol, cur = [], {}
    vm = net.res_bus["vm_pu"].to_numpy()[a["bus"]] if len(a["bus"]) else np.array([])
    for k in np.flatnonzero((vm < a["lo"]) | (vm > a["hi"])):
        viol.append({"element": f"bus:{a['names'][k]}", "quantity": "voltage_pu", "value": float(vm[k]),
                     "limit": float(a["lo"][k] if vm[k] < a["lo"][k] else a["hi"][k])})
    ll = limits.get("loadingPct", {})
    worst = (None, -1.0)
    for tab, sides in (("line", (("i_ka", ""),)), ("trafo", (("i_hv_ka", ":hv"), ("i_lv_ka", ":lv")))):
        res = net[f"res_{tab}"]
        ld = res["loading_percent"].to_numpy()
        for k, name in enumerate(a[tab]):
            x = ld[k]
            if not math.isfinite(x):
                continue
            if x > worst[1]:
                worst = (f"{tab}:{name}", float(x))
            if tab in ll and x > ll[tab]:
                viol.append({"element": f"{tab}:{name}", "quantity": "loading_pct", "value": float(x), "limit": ll[tab]})
        for col, suffix in sides:
            arr = res[col].to_numpy()
            for k, name in enumerate(a[tab]):
                if math.isfinite(arr[k]):
                    cur[f"{tab}:{name}{suffix}"] = float(arr[k])
    # 母线开关（母联、分段、进线开关）：有额定电流时校核负载率
    sw_cur = switch_currents(net, pl.sw_index)
    cur.update(sw_cur)
    lim_sw = float(ll.get("switch", 100.0))
    for t in pl.sw_index:
        el = f"switch:{t['id']}"
        if t["ratedKA"] and el in sw_cur:
            x = 100.0 * sw_cur[el] / t["ratedKA"]
            if x > worst[1]:
                worst = (el, x)
            if x > lim_sw:
                viol.append({"element": el, "quantity": "loading_pct", "value": x, "limit": lim_sw})
    # 电源视在功率
    src = {}
    eg = net.ext_grid
    for i in eg.index[eg["in_service"] & eg["name"].astype(str).str.startswith("REF:")]:
        sid = str(eg.at[i, "name"])[4:]
        src[sid] = math.hypot(float(net.res_ext_grid.at[i, "p_mw"]), float(net.res_ext_grid.at[i, "q_mvar"]))
    for sid, pq in pl.meta["pq"].items():
        q = pq["qMVar"] if pq["qMVar"] is not None else float(net.res_gen.at[pq["gen"], "q_mvar"])
        src[sid] = math.hypot(pq["pMW"], q)
    for sid, s_mva in src.items():
        spec = b.sources[sid]["element"]
        sn = float(b.net[spec["table"]].at[b.index(spec["table"], spec["name"]), "sn_mva"])
        x = 100.0 * s_mva / sn
        if x > worst[1]:
            worst = (f"source:{sid}", x)
        if "source" in ll and x > ll["source"]:
            viol.append({"element": f"source:{sid}", "quantity": "loading_pct", "value": x, "limit": ll["source"]})
    return {"violations": viol, "currents": cur, "worstLoading": worst,
            "vmMin": float(vm.min()) if len(vm) else None, "vmMax": float(vm.max()) if len(vm) else None}


def _select(items: list[dict], rows_by_start: dict, top_k: int) -> list[dict]:
    """同一运行状态内按极值筛选时刻。"""
    def metrics(it):
        inj, row = it["pt"]["injections"], rows_by_start.get(it["iv"]["startMin"], {})
        m = {"load": inj["loadMW"], "import": inj["gridMW"], "export": -inj["gridMW"], "ren": inj["renewableMW"],
             "dis": inj["storageMW"], "chg": -inj["storageMW"], "units": inj["unitsMW"],
             "loading": row.get("maxLoadingPct"), "vmLow": None if row.get("vmMin") is None else -row["vmMin"],
             "vmHigh": row.get("vmMax")}
        return {k: v for k, v in m.items() if v is not None}
    keep: dict[int, dict] = {}
    scored = [(metrics(it), it) for it in items]
    for name in ("load", "import", "export", "ren", "dis", "chg", "units", "loading", "vmLow", "vmHigh"):
        ranked = sorted((s for s in scored if name in s[0]), key=lambda s: -s[0][name])
        for _, it in ranked[:top_k]:
            keep[it["iv"]["startMin"]] = it
    return [keep[k] for k in sorted(keep)]


def run(b: Bound, result: dict, mapper, *, engine: str = "perunit", blackstart_ref: str | None = None,
        qsts_rows: list[dict] | None = None, qsts_report: dict | None = None, config: dict | None = None) -> dict:
    cfg = config or {}
    t0 = time.time()
    classes = tuple(cfg.get("classes") or CLASSES)
    sample, top_k = cfg.get("sample", "screen"), int(cfg.get("topK", 24))
    k_ss = float(cfg.get("selfStartFactor", 1.0))
    limits = {**(b.binding.get("limits") or {}), **(b.binding.get("limits", {}).get("n1") or {})}
    ctgs = contingencies(b, classes)
    rows_by_start = {r["startMin"]: r for r in (qsts_rows or [])}

    # 按运行状态分组
    groups: dict[str, list[dict]] = defaultdict(list)
    hours_by_mode: dict[str, float] = defaultdict(float)
    intervals = [iv for iv in result.get("intervals", []) if iv["endMin"] > iv["startMin"] and iv["mode"] != "D"]
    if cfg.get("maxIntervals"):
        intervals = intervals[:int(cfg["maxIntervals"])]
    for iv in intervals:
        pt = mapper.point({"actual": iv["actual"], "mode": iv["mode"], "timeMin": iv["startMin"],
                           "injections": sections.injections(iv)})
        key = canonical([pt["mode"], pt["actual"].get("switches"), pt["actual"].get("sources"),
                         [(u["id"], u.get("online")) for u in pt["actual"].get("units", [])],
                         pt["actual"].get("outages"), pt["actual"].get("reference")])
        groups[key].append({"iv": iv, "pt": pt})
        hours_by_mode[pt.get("topologyMode") or iv["mode"]] += (iv["endMin"] - iv["startMin"]) / 60.0

    outcomes: dict[tuple, dict] = {}
    viol: dict[tuple, dict] = {}
    i_max: dict[str, dict] = {}
    solves, nonconv, selected = 0, [], 0
    for key, items in groups.items():
        chosen = items if sample == "all" else _select(items, rows_by_start, top_k)
        selected += len(chosen)
        first = items[0]["pt"]
        name = first.get("topologyMode") or first["mode"]
        for ctg in ctgs:
            try:
                pl = _plan(b, mapper, first, ctg, blackstart_ref, limits)
            except ValueError as ex:
                pl = _Plan()
                pl.status, pl.detail, pl.transfer, pl.shed = "ERROR", str(ex), None, []
                pl.action, pl.switches, pl.dropped, pl.lost_disp, pl.re_live = None, None, [], [], []
            okey = (name, ctg["id"])
            oc = outcomes.setdefault(okey, {"topologyMode": name, "contingency": ctg["id"], "status": pl.status,
                                            "detail": pl.detail, "transferTo": pl.transfer,
                                            "transferAction": pl.action, "transferSwitches": pl.switches, "solved": 0,
                                            "lostLoadMaxMW": 0.0, "interruptedLoadMaxMW": 0.0, "curtailedMaxMW": 0.0,
                                            "shedGroups": getattr(pl, "shed", None) or [], "worstLoadingPct": None,
                                            "worstLoadingElement": None, "worstLoadingAtMin": None,
                                            "vmMin": None, "vmMax": None, "violations": 0,
                                            "droppedSources": [], "assumptionFlags": []})
            rank = {"notApplicable": 0, "ok": 1, "ISLANDING": 2, "COLLAPSE": 3, "ERROR": 3}
            if rank[pl.status] > rank[oc["status"]]:
                oc["status"], oc["detail"], oc["transferTo"] = pl.status, pl.detail, pl.transfer
            if pl.action is not None:
                if oc["transferAction"] is None:
                    oc["transferAction"], oc["transferSwitches"], oc["transferTo"] = pl.action, pl.switches, pl.transfer
                elif pl.action != oc["transferAction"]:
                    oc["transferActionVaries"] = True   # 同一方式下不同在线电源组合的转供动作不同
                oc.setdefault("branchMaxKA", {})
            if pl.status != "ok":
                continue
            oc["droppedSources"] = sorted(set(oc["droppedSources"]) | set(pl.dropped))
            for it in chosen:
                t = it["iv"]["startMin"]
                flags_t = ["NO_PV_FREQUENCY_RESPONSE"] if _over_frequency(pl, it["pt"]["injections"]) else []
                lost, curt, intr = _inject(b, pl, it["pt"]["injections"])
                res = run_pf(pl.net, engine)
                solves += 1
                if not res["converged"]:
                    nonconv.append({"topologyMode": name, "contingency": ctg["id"], "timeMin": t, "error": res.get("error")})
                    continue
                chk = _check(b, pl, limits)
                oc["solved"] += 1
                if flags_t:
                    oc["assumptionFlags"] = sorted(set(oc["assumptionFlags"]) | set(flags_t))
                oc["lostLoadMaxMW"] = max(oc["lostLoadMaxMW"], lost)
                oc["interruptedLoadMaxMW"] = max(oc["interruptedLoadMaxMW"], intr)
                oc["curtailedMaxMW"] = max(oc["curtailedMaxMW"], curt)
                el, x = chk["worstLoading"]
                if el is not None and (oc["worstLoadingPct"] is None or x > oc["worstLoadingPct"]):
                    oc["worstLoadingPct"], oc["worstLoadingElement"], oc["worstLoadingAtMin"] = x, el, t
                if "branchMaxKA" in oc:       # 转供后的支路电流，供与其他工具逐支路对拍
                    for el2, ka in chk["currents"].items():
                        cur2 = oc["branchMaxKA"].get(el2)
                        if cur2 is None or ka > cur2["kA"]:
                            oc["branchMaxKA"][el2] = {"kA": ka, "timeMin": t}
                if chk["vmMin"] is not None:
                    oc["vmMin"] = chk["vmMin"] if oc["vmMin"] is None else min(oc["vmMin"], chk["vmMin"])
                    oc["vmMax"] = chk["vmMax"] if oc["vmMax"] is None else max(oc["vmMax"], chk["vmMax"])
                for el, ka in chk["currents"].items():
                    cur = i_max.get(el)
                    if cur is None or ka > cur["kA"]:
                        i_max[el] = {"kA": ka, "contingency": ctg["id"], "topologyMode": name, "timeMin": t}
                for v in chk["violations"]:
                    vk = (v["element"], v["quantity"], name, ctg["id"])
                    d = viol.setdefault(vk, {"element": v["element"], "quantity": v["quantity"], "topologyMode": name,
                                             "contingency": ctg["id"], "limit": v["limit"], "worst": v["value"],
                                             "worstAtMin": t, "count": 0, "assumptionFlags": flags_t})
                    d["count"] += 1
                    worse = v["value"] < d["worst"] if v["value"] < v["limit"] else v["value"] > d["worst"]
                    if worse:
                        d["worst"], d["worstAtMin"], d["assumptionFlags"] = v["value"], t, flags_t
            oc["violations"] = sum(1 for vk in viol if vk[2] == name and vk[3] == ctg["id"])
    for oc in outcomes.values():
        if oc["status"] == "ok" and oc["violations"]:
            oc["status"] = "violations"
        oc["exposureHours"] = hours_by_mode.get(oc["topologyMode"], 0.0)

    # 整定用负荷电流基础值：正常方式与 N-1 取大，再乘自启动系数
    base = {}
    for mode, d in ((qsts_report or {}).get("maxBranchCurrentKA") or {}).items():
        for el, v in d.items():
            if el not in base or v["kA"] > base[el]["kA"]:
                base[el] = {"kA": v["kA"], "topologyMode": mode, "timeMin": v["timeMin"]}
    load_current = []
    for el in sorted(set(base) | set(i_max)):
        bn, n1 = base.get(el), i_max.get(el)
        gov = max((x for x in (bn, n1) if x), key=lambda x: x["kA"])
        load_current.append({"branch": el, "normalMax": bn, "n1Max": n1, "governing": "n1" if gov is n1 and n1 else "normal",
                             "maxKA": gov["kA"], "selfStartFactor": k_ss, "settingBasisKA": gov["kA"] * k_ss})
    order = {"COLLAPSE": 0, "ERROR": 0, "violations": 1, "ISLANDING": 2, "ok": 3, "notApplicable": 4}
    return {
        "schema": "n1-report.v1", "engine": engine,
        "config": {"classes": list(classes), "sample": sample, "topK": top_k, "selfStartFactor": k_ss,
                   "autoTransfer": (b.binding.get("topology") or {}).get("autoTransfer"),
                   "declaredTransfers": bool((b.binding.get("topology") or {}).get("transfers"))},
        "assumptions": ["事故后稳态：有转供（备自投、母联转供）时取转供完成后的稳态，不含暂态过程；"
                        "转供动作期间的短时失电只报负荷量（interruptedLoadMaxMW），不计时长",
                        "转供恢复供电的母线上的电源随之重新并网、按事故前设定出力（autoTransfer.reconnectSources=false 时按跳闸）",
                        "每段内功率恒定（准稳态），平衡三相",
                        "与主网断开的电源按跳闸处理", "不含 N-1-1",
                        "孤网失去储能或机组后，缺额或富余由其余构网源按额定容量比例承担（下垂的稳态近似）。失去的电源原在充电、"
                        "光伏有出力时（事故后功率富余、频率升高），光伏、风电的过频降功率（P-f droop）不建模，剩余构网源的"
                        "负载率是上界（assumptionFlags 记 NO_PV_FREQUENCY_RESPONSE）；剩余 PCS 的过载耐受时间与光伏降功率时间"
                        "谁先到属动态问题，不在稳态范围内。失去的电源原在放电时（功率缺额）光伏帮不上，结果不是上界",
                        "自启动系数对全部支路取同一个值，是保守的统一假设，不区分负荷类别"],
        "limits": limits,
        "contingencies": ctgs,
        "coverage": {"networkStates": len(groups), "intervals": len(intervals), "intervalsSelected": selected,
                     "solves": solves, "notConverged": len(nonconv)},
        "outcomes": sorted(outcomes.values(), key=lambda o: (order[o["status"]], o["topologyMode"], o["contingency"])),
        "violations": sorted(viol.values(), key=lambda d: (d["quantity"], d["element"], d["topologyMode"])),
        "maxBranchCurrentKA": dict(sorted(i_max.items())),
        "loadCurrent": load_current,
        "notConverged": nonconv[:200],
        "elapsedS": round(time.time() - t0, 2),
    }

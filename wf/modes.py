"""运行方式枚举：按连通性和电气闭锁，从全部开关组合里筛出合法方式，并核对绑定里声明的方式表。

输入：网络、绑定（物理开关、并网点、构网型电源、岛内母线）。
输出：每个开关组合的判定（合法与否、违反的闭锁）、与 ``binding.topology.modes`` 的对照。
闭锁规则：
  并网组合（至少一台进线开关合位）
    DEAD_BUS            有岛内母线不带电
    UNINTENDED_ISLAND   有岛内母线与电网不连通（只能靠本地电源带电）
    LOOP                经由岛内母线合环（两回进线并列，或岛内电磁环网），除非 ``topology.allowLoop`` 为真
  孤网组合（进线开关全分）
    NO_GRID_FORMING     带电部分没有构网型电源
    DEAD_BUS            有岛内母线不带电
    MULTIPLE_ISLANDS    岛内母线分成多个电气岛（fsm-mg 为单岛模型）
    LOOP                带电部分合环（如两台主变经两侧母联并列），除非 ``topology.allowLoop`` 为真
适用范围：只判稳态连通性。合环电流、短时并列的短路水平、备自投配合等切换过程的校核不在这里。
开关数 n 时枚举 2^n 个组合，n 超过 16 时拒绝执行。
"""

from __future__ import annotations

import itertools

import networkx as nx

from .binding import Bound
from .descriptor import network_graph


def enumerate_modes(b: Bound) -> dict:
    el = b.binding["elements"]
    sw_ids = [s["id"] for s in el["switches"]]
    if len(sw_ids) > 16:
        raise ValueError(f"可操作开关 {len(sw_ids)} 台，枚举规模过大（上限 16）")
    idx = {s["id"]: b.index("switch", s["switch"]) for s in el["switches"]}
    incomers = {i for p in el["pcc"] for i in b.pcc_switches(p)}
    grid_buses = {int(b.net.ext_grid.at[b.index("ext_grid", p["extGrid"]), "bus"]) for p in el["pcc"]}
    island = {b.bus_index(n) for n in b.binding["islandBuses"]}
    forming = {b.bus_index(s["bus"]) for s in el["sources"] if s.get("gridForming")}
    allow_loop = bool((b.binding.get("topology") or {}).get("allowLoop"))
    declared = (b.binding.get("topology") or {}).get("modes", {})
    rows = []
    for combo in itertools.product([True, False], repeat=len(sw_ids)):
        pos = dict(zip(sw_ids, combo))
        sw = {idx[k]: v for k, v in pos.items()}
        g = network_graph(b, sw)
        comps = [c for c in nx.connected_components(g) if c & island]
        grid_tied = any(sw[i] for i in incomers)
        viol = []
        if grid_tied:
            with_grid = set().union(*[c for c in comps if c & grid_buses]) if comps else set()
            with_src = set().union(*[c for c in comps if c & (grid_buses | forming)]) if comps else set()
            if island - with_src:
                viol.append("DEAD_BUS")
            if (island & with_src) - with_grid:
                viol.append("UNINTENDED_ISLAND")
            main = g.subgraph(with_grid)
            if any(set(cyc) & island for cyc in nx.cycle_basis(main)) and not allow_loop:
                viol.append("LOOP")
        else:
            live = [c for c in comps if c & forming]
            if not live:
                viol.append("NO_GRID_FORMING")
            if island - (set().union(*live) if live else set()):
                viol.append("DEAD_BUS")
            if len(live) > 1:
                viol.append("MULTIPLE_ISLANDS")
            # 合环与是否并网无关：孤网里两台主变经两侧母联并列同样是电磁环网
            powered = g.subgraph(set().union(*live) if live else set())
            if any(set(cyc) & island for cyc in nx.cycle_basis(powered)) and not allow_loop:
                viol.append("LOOP")
        names = [n for n, p in declared.items() if p == pos]
        rows.append({"switches": pos, "kind": "grid" if grid_tied else "island", "legal": not viol,
                     "violations": viol, "declaredAs": names})
    legal = [r for r in rows if r["legal"]]
    return {
        "schema": "mode-enumeration.v1", "switches": sw_ids, "combinations": len(rows),
        "legal": len(legal), "rows": rows,
        "declaredIllegal": [{"mode": n, "violations": r["violations"]} for r in rows for n in r["declaredAs"] if not r["legal"]],
        "legalUndeclared": [r["switches"] for r in legal if not r["declaredAs"]],
        "rules": {"allowLoop": allow_loop},
    }


def table(report: dict) -> str:
    ids = report["switches"]
    lines = ["  ".join(f"{i:>8}" for i in ids) + "   类型    判定    方式名 / 违反的闭锁"]
    for r in report["rows"]:
        cells = "  ".join(f"{'合' if r['switches'][i] else '分':>7}" for i in ids)
        tail = ", ".join(r["declaredAs"]) or "（未声明）" if r["legal"] else ", ".join(r["violations"])
        lines.append(f"{cells}   {'并网' if r['kind'] == 'grid' else '孤网'}    {'合法' if r['legal'] else '禁止'}    {tail}")
    return "\n".join(lines)

"""Stage S3a: issue the ``network`` descriptor that fsm-mg needs to index pf/sc sections.

fsm-mg 自己不推断电气实况（mode_index.cjs：“只按实际带电记录形成 TS 来源”）。回放仿真算例时，
带电母线由本适配器根据第一遍回放记录的开关实位、退出原因和在线电源，在网络拓扑上追踪得到，
再以“变化才写入”的方式注入事件帧：

* 初始状态写入场景顶层 ``network``；
* 某帧之后的带电集合、保护定值区或接地点变化时，才在该帧写入 ``network``。

只在变化时写入，是因为 fsm-mg 对含机组跳闸（U10）的帧有专门处理：同帧更新 ``network`` 时
它不会自动补原始断面 S_RAW（state_machine.cjs 约 872 行）。
"""

from __future__ import annotations

import copy
from typing import Any

import networkx as nx

from .binding import Bound
from .util import canonical, short_hash


def _actual_online(actual: dict) -> dict[str, bool]:
    on = {s["id"]: bool(s.get("online")) for s in actual.get("sources", [])}
    on |= {u["id"]: bool(u.get("online")) for u in actual.get("units", [])}
    return on


def _outaged(actual: dict) -> set[str]:
    return {k for k, v in (actual.get("outages") or {}).items() if v}


def switch_states(b: Bound, actual: dict) -> dict[int, bool]:
    """pandapower switch index → closed, from fsm-mg actual switch rows and outages."""
    out = {}
    outaged = _outaged(actual)
    rows = {s["id"]: bool(s.get("closed")) for s in actual.get("switches", [])}
    for sid, spec in b.switches.items():
        idx = b.index("switch", spec["switch"])
        closed = rows.get(sid, bool(b.net.switch.at[idx, "closed"]))
        out[idx] = closed and sid not in outaged
    return out


def network_graph(b: Bound, sw: dict[int, bool]) -> nx.Graph:
    """Bus graph of the in-service network under the given switch positions."""
    net = b.net
    g = nx.Graph()
    g.add_nodes_from(int(i) for i in net.bus.index if net.bus.at[i, "in_service"])
    for i, r in net.line.iterrows():
        if r["in_service"]:
            g.add_edge(int(r["from_bus"]), int(r["to_bus"]), kind=("line", int(i)))
    for i, r in net.trafo.iterrows():
        if r["in_service"]:
            g.add_edge(int(r["hv_bus"]), int(r["lv_bus"]), kind=("trafo", int(i)))
    # 线路/变压器开关断开即断开该支路；母联开关闭合即并母线。
    for i, r in net.switch.iterrows():
        closed = sw.get(int(i), bool(r["closed"]))
        if r["et"] == "b" and closed:
            g.add_edge(int(r["bus"]), int(r["element"]), kind=("switch", int(i)))
        elif r["et"] in ("l", "t") and not closed:
            table = "line" if r["et"] == "l" else "trafo"
            el = net[table].loc[int(r["element"])]
            ends = (el["from_bus"], el["to_bus"]) if table == "line" else (el["hv_bus"], el["lv_bus"])
            if g.has_edge(int(ends[0]), int(ends[1])):
                g.remove_edge(int(ends[0]), int(ends[1]))
    return g


def energized_buses(b: Bound, actual: dict, mode: str) -> tuple[list[str], list[str]]:
    """Island buses that an online source (or the grid through a closed PCC) energizes.

    Returns (energized island bus names, warnings).
    """
    net = b.net
    warn: list[str] = []
    if mode == "D":
        return [], warn
    sw = switch_states(b, actual)
    online = _actual_online(actual)
    outaged = _outaged(actual)
    # 全年回放有近万条记录，但开关位置与在线电源的组合只有几种：按组合缓存追踪结果。
    memo = b.__dict__.setdefault("_energized_memo", {})
    key = (tuple(sorted(sw.items())), tuple(sorted(k for k, v in online.items() if v)), tuple(sorted(outaged)))
    if key in memo:
        return list(memo[key][0]), list(memo[key][1])
    g = network_graph(b, sw)
    roots = set()
    for sid, s in b.sources.items():
        if online.get(sid) and sid not in outaged:
            roots.add(b.bus_index(s["bus"]))
    for pid, p in b.pccs.items():
        if b.pcc_closed(p, sw):
            eg = b.index("ext_grid", p["extGrid"])
            roots.add(int(net.ext_grid.at[eg, "bus"]))
    island = {b.bus_index(n) for n in b.binding["islandBuses"]}
    reached: set[int] = set()
    components = 0
    for comp in nx.connected_components(g):
        if comp & roots:
            hit = comp & island
            if hit:
                components += 1
            reached |= hit
    if components > 1:
        warn.append("MULTIPLE_ENERGIZED_ISLANDS：同一时刻存在多个带电电气岛，fsm-mg 为单岛模型")
    memo[key] = (sorted(b.bus_name(i) for i in reached), warn)
    return list(memo[key][0]), list(warn)


def descriptor(b: Bound, actual: dict, mode: str, blackstart_ref: str | None) -> tuple[dict, list[str]]:
    """The fsm-mg ``network`` object for one operating state."""
    buses, warn = energized_buses(b, actual, mode)
    k = b.keys
    prof = b.binding.get("modeProfiles", {}).get(mode) or b.binding.get("modeProfiles", {}).get("I", {})
    topo_key = k["topologyKey"]
    if actual.get("_topologyMode"):   # 同一网络的不同运行方式须有不同的断面签名
        topo_key = short_hash("topo", [topo_key, actual["_topologyMode"]])
    pf = {"topologyKey": topo_key, "modelKey": k["pfModelKey"], "rolesKey": k["rolesKey"],
          "settingsKey": k["settingsKey"], "loadsAsElements": bool(b.binding.get("loadsAsElements", True))}
    if mode == "B" and blackstart_ref:
        pf["referenceId"] = blackstart_ref
    sources = []
    agg = b.binding.get("aggregates") or {}
    grouped = {m for spec in agg.values() for m in spec["members"]}
    for gid, spec in agg.items():     # fsm-mg 按自己的电源号核对清单：成组电源以组号出现
        ref = b.sources[spec.get("reference", spec["members"][0])]
        row = {"id": gid, "bus": ref["bus"],
               "modelKey": short_hash("src", [[k["sourceModelKeys"][m] for m in spec["members"]], spec.get("shares")], 12)}
        if ref["kind"] == "pv":
            row["capacityMW"] = sum(float(b.sources[m]["capacityMW"]) for m in spec["members"])
        sources.append(row)
    for sid, s in b.sources.items():
        if sid in grouped:
            continue
        row = {"id": sid, "bus": s["bus"], "modelKey": k["sourceModelKeys"][sid]}
        if s.get("breakerId"):
            row["breakerId"] = s["breakerId"]
        if s["kind"] == "pv":
            row["capacityMW"] = float(s["capacityMW"])
        sources.append(row)
    sc = {"topologyKey": topo_key, "modelKey": k["scModelKey"],
          "protectionProfile": prof.get("protectionProfile", f"PROT-{mode}"),
          "groundingPoints": list(prof.get("groundingPoints", [])),
          "sources": sources,
          "pccs": [{"id": pid, "skKey": k["skKeys"][pid]} for pid in b.pccs],
          "motors": [{"id": m["id"], "loadId": m["loadId"], "modelKey": m["modelKey"]}
                     for m in b.binding["elements"].get("motors", [])]}
    return {"energizedBuses": buses, "pf": pf, "sc": sc}, warn


def _post_state(result: dict, time_min: float, event_id: str) -> dict | None:
    """The first ledger interval after a frame (it carries the post-frame state)."""
    same = [r for r in result.get("intervals", []) if r.get("startMin") == time_min]
    for r in same:
        if r.get("eventId") == event_id:
            return r
    return same[0] if same else None


def bind(b: Bound, scenario: dict, pass1: dict, mapper=None) -> tuple[dict, dict]:
    """Return (scenario with injected descriptors, bind log).

    ``mapper``（wf.topology.Mapper）把 fsm-mg 的逻辑实况映射到物理网络；缺省为恒等。
    """
    phys = (lambda a, m, t: mapper.actual(a, m, t)) if mapper else (lambda a, m, t: a)
    out = copy.deepcopy(scenario)
    bs_ref = (out.get("config", {}).get("blackstart") or {}).get("storageId")
    log: dict[str, Any] = {"injected": [], "warnings": [], "unmatchedFrames": []}
    first = next(iter(pass1.get("intervals", [])), None)
    if first is None:
        log["warnings"].append("第一遍回放没有任何已核区间，无法生成初始网络描述")
        return out, log
    desc, warn = descriptor(b, phys(first["actual"], first["mode"], first["startMin"]), first["mode"], bs_ref)
    out["network"] = desc
    log["injected"].append({"at": "scenario", "timeMin": first["startMin"], "mode": first["mode"],
                            "energizedBuses": desc["energizedBuses"]})
    log["warnings"] += [f"t={first['startMin']}: {w}" for w in warn]
    current = canonical(desc)
    for ev in sorted(out.get("events", []), key=lambda e: e["timeMin"]):
        post = _post_state(pass1, ev["timeMin"], ev["id"])
        if post is None:
            log["unmatchedFrames"].append({"id": ev["id"], "timeMin": ev["timeMin"],
                                           "reason": "该帧之后没有已核区间（终点帧或停算之后）"})
            continue
        desc, warn = descriptor(b, phys(post["actual"], post["mode"], ev["timeMin"]), post["mode"], bs_ref)
        log["warnings"] += [f"t={ev['timeMin']} {ev['id']}: {w}" for w in warn]
        text = canonical(desc)
        if text != current:
            ev["network"] = desc
            current = text
            log["injected"].append({"at": ev["id"], "timeMin": ev["timeMin"], "mode": post["mode"],
                                    "energizedBuses": desc["energizedBuses"],
                                    "hasUnitTrip": any(a.get("rule") == "U10" for a in ev.get("actions", []))})
    return out, log


def stale_records(b: Bound, result: dict, mapper=None) -> list[dict]:
    """Records whose recorded energized buses differ from what their own switch state implies.

    Descriptors change only at frames. A derived (engine-internal) change between frames
    would leave a stale descriptor; this check makes such cases visible instead of silent.
    """
    out = []
    for kind, rows in (("INTERVAL", result.get("intervals", [])), ("SNAPSHOT", result.get("snapshots", []))):
        for r in rows:
            net = r.get("network")
            act = r.get("actual")
            if not net or not isinstance(act, dict) or "switches" not in act or r.get("mode") == "D":
                continue
            if mapper:
                act = mapper.actual(act, r["mode"], r.get("startMin", r.get("timeMin")))
            expect, _ = energized_buses(b, act, r["mode"])
            if sorted(net.get("energizedBuses", [])) != expect:
                out.append({"kind": r.get("kind", kind), "timeMin": r.get("startMin", r.get("timeMin")),
                            "eventId": r.get("eventId"), "recorded": net.get("energizedBuses"), "expected": expect})
    return out


def strip_network(scenario: dict) -> tuple[dict, int]:
    """Remove descriptors from a source scenario (the adapter issues its own)."""
    out = copy.deepcopy(scenario)
    n = 0
    if "network" in out:
        del out["network"]
        n += 1
    for ev in out.get("events", []):
        if "network" in ev:
            del ev["network"]
            n += 1
        for s in ev.get("snapshots", []) or []:
            if "network" in s:
                del s["network"]
                n += 1
    return out, n

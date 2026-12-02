"""N-1 叠加：在全年逐段潮流的各运行状态上逐个退出一个元件，计算事故后稳态。

输入：fsm-mg 回放结果的区间、网络绑定、拓扑映射、全年逐段潮流的逐段表（用于筛选时刻）。
输出：``n1-report.v1``，含各（方式 × 事故）的结论、越限、分支路的事故后最大电流，
      以及与正常方式最大电流合并后的“整定用负荷电流基础值”。

事故集（自动生成，可用 ``classes`` 选择）：

* ``infeed``  一回进线/主变退出（并网点的每台开关）；有 ``topology.transfers`` 时按声明的方式转供（备自投），
              最后一回进线失去记为 ISLANDING（属失网事件，由能量层回放，不在这里算潮流）；
* ``branch``  岛内一条线路或一台变压器退出，下游母线失电；
* ``source``  一台电源退出；成组电源的功率由同组其余在线成员按比例分担。

事故后的响应都是稳态假设：

* 负荷组在 ``elements`` 里分摊到多个负荷元件时，失电元件的份额按 ``onElementLoss`` 处理：
  ``redistribute``（双路供电，转移到其余元件）或 ``shed``（默认，失去）；
* 并网时功率缺额由电网平衡，定功率运行的电源分担后超过额定容量的部分按限幅处理（记入 curtailedMaxMW）；
  孤网时有功缺额由全部在线构网源按额定容量比例分担（下垂的稳态近似），网损由参考源承担；
* 绑定给出 ``contingencyResponse.shedOnSourceLoss`` 时，孤网失去电源后联切所列负荷组（快速减载）；参考源退出时改由其余在线构网源担任，没有则记为 COLLAPSE；
* 与主网断开的电源一律按跳闸处理，不形成第二个岛。

不含：事故后的暂态（电压/频率跌落、备自投动作过程、电动机自启动冲击）、N-1-1、检修方式下的短路水平变化。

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
from .solve import _load_rows, apply_injections, build_pf_state, run_pf
from .util import canonical

CLASSES = ("infeed", "branch", "source")


def contingencies(b: Bound, classes=CLASSES) -> list[dict]:
    """由网络和绑定自动生成事故集。"""
    out = []
    net = b.net
    if "infeed" in classes:
        for p in b.binding["elements"]["pcc"]:
            for sid in p.get("switches") or ([p["switch"]] if p.get("switch") else []):
                out.append({"id": f"infeed:{sid}", "kind": "infeed", "switch": sid})
    if "branch" in classes:
        island = {b.bus_index(n) for n in b.binding["islandBuses"]}
        for i, r in net.line.iterrows():
            if int(r["from_bus"]) in island and int(r["to_bus"]) in island:
                out.append({"id": f"line:{r['name']}", "kind": "branch", "table": "line", "name": r["name"]})
        for i, r in net.trafo.iterrows():
            if int(r["hv_bus"]) in island and int(r["lv_bus"]) in island:
                out.append({"id": f"trafo:{r['name']}", "kind": "branch", "table": "trafo", "name": r["name"]})
    if "source" in classes:
        for sid in b.sources:
            out.append({"id": f"source:{sid}", "kind": "source", "source": sid})
    return out


class _Plan:
    """某个运行状态叠加某个事故后的结构结果，同一状态的各时刻复用。"""
    __slots__ = ("status", "detail", "net", "meta", "src_factor", "load_factor", "lost_share", "energized",
                 "arrays", "transfer", "cap", "shed")


def _group_of(mapper, sid: str, fsm_mode: str) -> tuple[str | None, dict[str, float]]:
    for gid, spec in (mapper.agg or {}).items():
        if sid in spec["members"]:
            return gid, dict(mapper._members(gid, fsm_mode))
    return None, {sid: 1.0}


def _plan(b: Bound, mapper, pt: dict, ctg: dict, blackstart_ref: str | None, limits: dict) -> _Plan:
    pl = _Plan()
    pl.status, pl.detail, pl.transfer, pl.shed, pl.cap = "ok", None, None, [], {}
    actual = copy.deepcopy(pt["actual"])
    mode = pt["mode"]
    sw_rows = {s["id"]: bool(s.get("closed")) for s in actual.get("switches", [])}
    online = _actual_online(actual)
    for sid in _outaged(actual):
        online[sid] = False
    dropped: set[str] = set()
    branch = None

    if ctg["kind"] == "infeed":
        sid = ctg["switch"]
        if not sw_rows.get(sid, False):
            pl.status = "notApplicable"
            return pl
        topo = b.binding.get("topology") or {}
        target = (topo.get("transfers") or {}).get(pt.get("topologyMode") or "", {}).get(sid)
        if target:
            sw_rows = {k: bool(v) for k, v in topo["modes"][target].items()}
            pl.transfer = target
        else:
            sw_rows[sid] = False
        pcc_left = any(sw_rows.get(s, False) for p in b.binding["elements"]["pcc"]
                       for s in (p.get("switches") or [p.get("switch")]))
        if not pcc_left:
            pl.status, pl.detail = "ISLANDING", "失去最后一回进线：属失网事件，由能量层按失网回放"
            return pl
        actual["switches"] = [{"id": k, "closed": v} for k, v in sw_rows.items()]
    elif ctg["kind"] == "branch":
        branch = (ctg["table"], b.index(ctg["table"], ctg["name"]))
    else:
        if not online.get(ctg["source"]):
            pl.status = "notApplicable"
            return pl
        dropped.add(ctg["source"])

    # 事故后主网：从平衡节点出发能到达的母线
    sw = switch_states(b, actual)
    g = network_graph(b, sw)
    if branch:
        el = b.net[branch[0]].loc[branch[1]]
        ends = (el["from_bus"], el["to_bus"]) if branch[0] == "line" else (el["hv_bus"], el["lv_bus"])
        if not g.has_edge(int(ends[0]), int(ends[1])):
            pl.status = "notApplicable"
            return pl
        g.remove_edge(int(ends[0]), int(ends[1]))

    def comp_of(bus: int) -> set[int]:
        return set(nx.node_connected_component(g, bus)) if bus in g else set()

    ref = (actual.get("reference") or {}).get("id") or blackstart_ref
    if mode == "G":
        p = b.binding["elements"]["pcc"][0]
        main = comp_of(int(b.net.ext_grid.at[b.index("ext_grid", p["extGrid"]), "bus"]))
    else:
        cands = [ref] + [s for s, spec in b.sources.items() if s != ref and spec.get("gridForming")]
        cands = [s for s in cands if s in b.sources and online.get(s) and s not in dropped]
        # 支路退出把参考源切到主网之外时，取能带到最多岛内母线的构网源作新的参考
        island = {b.bus_index(n) for n in b.binding["islandBuses"]}
        best = None
        for s in cands:
            c = comp_of(b.bus_index(b.sources[s]["bus"]))
            if best is None or len(c & island) > len(best[1] & island):
                best = (s, c)
            if s == ref and len(c & island) >= len(island) - 4:
                break
        if best is None:
            pl.status, pl.detail = "COLLAPSE", "孤网失去全部构网型电源"
            return pl
        ref, main = best
        actual["reference"] = {**(actual.get("reference") or {}), "id": ref}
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
    island_dead = dead & {b.bus_index(n) for n in b.binding["islandBuses"]}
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

    # 成组电源：退出成员的份额由同组其余在线成员按比例分担
    pl.src_factor = {}
    for sid in b.sources:
        if not online.get(sid):
            continue
        gid, shares = _group_of(mapper, sid, mode)
        if sid in dropped:
            pl.src_factor[sid] = 0.0
            continue
        alive = sum(v for m, v in shares.items() if online.get(m) and m not in dropped)
        total = sum(v for m, v in shares.items() if online.get(m))
        pl.src_factor[sid] = total / alive if alive > 0 else 0.0
    # 并网时定功率电源按额定容量限幅
    pl.cap = {}
    if mode == "G":
        for sid, k in pl.src_factor.items():
            if k > 1.0:
                spec = b.sources[sid]["element"]
                pl.cap[sid] = float(b.net[spec["table"]].at[b.index(spec["table"], spec["name"]), "sn_mva"])
    # 负荷组：失电元件的份额转移或失去；孤网失源时联切指定负荷组
    shed = set((b.binding.get("contingencyResponse") or {}).get("shedOnSourceLoss") or []) if (mode != "G" and dropped) else set()
    pl.shed = sorted(shed & set(b.loads))
    pl.load_factor, pl.lost_share = {}, {}
    for gid, spec in b.loads.items():
        rows = _load_rows(b, gid)
        if gid in shed:
            for i, _ in rows:
                pl.load_factor[i] = 0.0
            pl.lost_share[gid] = 1.0
            continue
        alive = [(i, s) for i, s in rows if int(net.load.at[i, "bus"]) not in island_dead]
        a = sum(s for _, s in alive)
        policy = spec.get("onElementLoss", "shed")
        k = (1.0 / a) if (policy == "redistribute" and a > 0) else 1.0
        for i, s in rows:
            pl.load_factor[i] = k if (i, s) in alive else 0.0
        pl.lost_share[gid] = 0.0 if (policy == "redistribute" and a > 0) else 1.0 - a
    pl.net, pl.meta = net, meta
    pl.energized = sorted(b.bus_name(i) for i in main & {b.bus_index(n) for n in b.binding["islandBuses"]})
    pl.arrays = _arrays(b, net, pl.energized, limits)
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


def _inject(b: Bound, pl: _Plan, inj: dict) -> tuple[float, float]:
    """按事故后的分担系数写入功率，返回（失去的负荷，电源限幅量），单位 MW。"""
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
    return sum(inj["loads"].get(gid, 0.0) * share for gid, share in pl.lost_share.items()), curtailed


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
            okey = (name, ctg["id"])
            oc = outcomes.setdefault(okey, {"topologyMode": name, "contingency": ctg["id"], "status": pl.status,
                                            "detail": pl.detail, "transferTo": pl.transfer, "solved": 0,
                                            "lostLoadMaxMW": 0.0, "curtailedMaxMW": 0.0,
                                            "shedGroups": getattr(pl, "shed", None) or [], "worstLoadingPct": None, "worstLoadingElement": None,
                                            "vmMin": None, "vmMax": None, "violations": 0})
            rank = {"notApplicable": 0, "ok": 1, "ISLANDING": 2, "COLLAPSE": 3, "ERROR": 3}
            if rank[pl.status] > rank[oc["status"]]:
                oc["status"], oc["detail"], oc["transferTo"] = pl.status, pl.detail, pl.transfer
            if pl.status != "ok":
                continue
            for it in chosen:
                t = it["iv"]["startMin"]
                lost, curt = _inject(b, pl, it["pt"]["injections"])
                res = run_pf(pl.net, engine)
                solves += 1
                if not res["converged"]:
                    nonconv.append({"topologyMode": name, "contingency": ctg["id"], "timeMin": t, "error": res.get("error")})
                    continue
                chk = _check(b, pl, limits)
                oc["solved"] += 1
                oc["lostLoadMaxMW"] = max(oc["lostLoadMaxMW"], lost)
                oc["curtailedMaxMW"] = max(oc["curtailedMaxMW"], curt)
                el, x = chk["worstLoading"]
                if el is not None and (oc["worstLoadingPct"] is None or x > oc["worstLoadingPct"]):
                    oc["worstLoadingPct"], oc["worstLoadingElement"] = x, el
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
                                             "worstAtMin": t, "count": 0})
                    d["count"] += 1
                    worse = v["value"] < d["worst"] if v["value"] < v["limit"] else v["value"] > d["worst"]
                    if worse:
                        d["worst"], d["worstAtMin"] = v["value"], t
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
        "config": {"classes": list(classes), "sample": sample, "topK": top_k, "selfStartFactor": k_ss},
        "assumptions": ["事故后稳态，不含暂态过程和备自投动作过程", "每段内功率恒定（准稳态），平衡三相",
                        "与主网断开的电源按跳闸处理", "不含 N-1-1",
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

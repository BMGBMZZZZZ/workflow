"""全年逐段交流潮流（QSTS）：对 fsm-mg 的每个已核区间算一次潮流，汇总越限时数、网损和各支路最大电流。

输入：fsm-mg 回放结果的 ``intervals``（每段的运行实况和功率分配）、网络绑定、拓扑映射。
输出：``qsts-report.v1``（汇总）和逐段表（CSV 行）。
假设：每段内功率恒定（准稳态）；平衡三相；并网以外部电网为平衡节点，孤网以参考电源为 V/f 节点；
      失电（D）区间不算。电流是段内均值对应的稳态值，不含小时内峰值、电动机自启动和 N-1 转供。
      闭合的母线开关（母联、分段、并网点进线开关）按开关一侧母线组的功率之和求电流，有额定电流时校核负载率。
"""

from __future__ import annotations

import math
import time
from collections import defaultdict

from . import sections
from .binding import Bound
from .descriptor import energized_buses
from .solve import apply_injections, build_pf_state, pf_checks, run_pf, switch_currents, switch_flow_index
from .util import canonical


def _branch_currents(net) -> dict[str, float]:
    """各支路电流（kA）：线路取两端较大值，变压器分别给高、低压侧。母线开关的电流另由
    :func:`wf.solve.switch_currents` 给出（键 ``switch:<id>``）。"""
    out = {}
    for i, r in net.line.iterrows():
        v = net.res_line.at[i, "i_ka"] if i in net.res_line.index else float("nan")
        if math.isfinite(v):
            out[f"line:{r['name']}"] = float(v)
    for i, r in net.trafo.iterrows():
        if i not in net.res_trafo.index:
            continue
        for side in ("hv", "lv"):
            v = net.res_trafo.at[i, f"i_{side}_ka"]
            if math.isfinite(v):
                out[f"trafo:{r['name']}:{side}"] = float(v)
    return out


def run(b: Bound, result: dict, mapper, *, engine: str = "perunit", blackstart_ref: str | None = None,
        max_intervals: int | None = None) -> tuple[dict, list[dict]]:
    t0 = time.time()
    rows: list[dict] = []
    hours_by_mode: dict[str, float] = defaultdict(float)
    viol_hours: dict[tuple, dict] = {}
    i_max: dict[str, dict[str, dict]] = defaultdict(dict)
    load_max: dict[str, dict] = {}
    loss_mwh, gap_max, nonconv, skipped = 0.0, 0.0, [], 0
    vmin = {"value": None}
    vmax = {"value": None}
    states: dict[str, tuple] = {}
    intervals = [iv for iv in result.get("intervals", []) if iv["endMin"] > iv["startMin"]]
    if max_intervals:
        intervals = intervals[:max_intervals]
    for iv in intervals:
        h = (iv["endMin"] - iv["startMin"]) / 60.0
        if iv["mode"] == "D":
            skipped += 1
            hours_by_mode["(失电)"] += h
            continue
        pt = mapper.point({"actual": iv["actual"], "mode": iv["mode"], "timeMin": iv["startMin"],
                           "injections": sections.injections(iv)})
        name = pt.get("topologyMode") or iv["mode"]
        hours_by_mode[name] += h
        row = {"startMin": iv["startMin"], "endMin": iv["endMin"], "fsmMode": iv["mode"], "topologyMode": name}
        try:
            # 同一运行状态（开关、在线电源、参考源）只建一次网，逐段只改功率
            key = canonical([pt["mode"], pt["actual"].get("switches"), pt["actual"].get("sources"),
                             [(u["id"], u.get("online")) for u in pt["actual"].get("units", [])],
                             pt["actual"].get("outages"), pt["actual"].get("reference")])
            if key not in states:
                net, meta = build_pf_state(b, pt["actual"], pt["mode"], blackstart_ref)
                states[key] = (net, meta, switch_flow_index(b, net))
            net, meta, sw_index = states[key]
            apply_injections(b, net, meta, pt["injections"])
            res = run_pf(net, engine)
        except ValueError as ex:
            res = {"converged": False, "error": str(ex)}
        if not res["converged"]:
            nonconv.append({"startMin": iv["startMin"], "endMin": iv["endMin"], "topologyMode": name,
                            "error": res.get("error")})
            rows.append(row | {"converged": False})
            continue
        energized, _ = energized_buses(b, pt["actual"], pt["mode"])
        chk = pf_checks(b, net, energized, meta, sw_index)
        loss_mwh += chk["lossMW"] * h
        gap = chk["slack"].get("gapMW")
        if gap is not None:
            gap_max = max(gap_max, abs(gap))
        for bus, v in chk["vm"].items():
            if v is None:
                continue
            if vmin["value"] is None or v < vmin["value"]:
                vmin = {"value": v, "bus": bus, "timeMin": iv["startMin"], "topologyMode": name}
            if vmax["value"] is None or v > vmax["value"]:
                vmax = {"value": v, "bus": bus, "timeMin": iv["startMin"], "topologyMode": name}
        for el, x in chk["loadingPct"].items():
            if el not in load_max or x > load_max[el]["value"]:
                load_max[el] = {"value": x, "timeMin": iv["startMin"], "topologyMode": name}
        for el, ka in (_branch_currents(net) | switch_currents(net, sw_index)).items():
            cur = i_max[name].get(el)
            if cur is None or ka > cur["kA"]:
                i_max[name][el] = {"kA": ka, "timeMin": iv["startMin"]}
        for v in chk["violations"]:
            key = (v["element"], v["quantity"], name)
            d = viol_hours.setdefault(key, {"element": v["element"], "quantity": v["quantity"], "topologyMode": name,
                                            "limit": v["limit"], "hours": 0.0, "worst": v["value"], "worstAtMin": iv["startMin"]})
            d["hours"] += h
            worse = v["value"] < d["worst"] if v["value"] < v["limit"] else v["value"] > d["worst"]
            if worse:
                d["worst"], d["worstAtMin"] = v["value"], iv["startMin"]
        lp = chk["loadingPct"]
        top = max(lp, key=lp.get) if lp else None
        branch = [x for k, x in lp.items() if k.startswith(("line:", "trafo:"))]
        rows.append(row | {"converged": True, "vmMin": chk["vmMin"], "vmMax": chk["vmMax"], "lossMW": chk["lossMW"],
                           "maxLoadingPct": lp[top] if top else None, "maxLoadingElement": top,
                           # 只计线路和主变（不含开关间隔、电源）：与只统计支路的工具对拍时用
                           "maxBranchLoadingPct": max(branch, default=None),
                           "slackMW": chk["slack"].get("pMW"), "violations": len(chk["violations"])})
    solved = sum(1 for r in rows if r["converged"])
    report = {
        "schema": "qsts-report.v1", "engine": engine,
        "assumptions": ["每段内功率恒定（准稳态）", "平衡三相", "不含 N-1 转供、小时内峰值和电动机自启动"],
        "coverage": {"intervals": len(intervals), "networkStates": len(states), "solved": solved, "notConverged": len(nonconv), "deadSkipped": skipped,
                     "hours": sum(hours_by_mode.values())},
        "hoursByTopologyMode": dict(sorted(hours_by_mode.items())),
        "lossMWh": loss_mwh, "maxSlackGapMW": gap_max,
        "voltage": {"min": vmin, "max": vmax},
        "violations": sorted(viol_hours.values(), key=lambda d: -d["hours"]),
        "violationHours": sum((r["endMin"] - r["startMin"]) / 60.0 for r in rows if r.get("violations")),
        "maxLoadingPct": dict(sorted(load_max.items())),
        "maxBranchCurrentKA": {m: dict(sorted(v.items())) for m, v in sorted(i_max.items())},
        "notConverged": nonconv[:200],
        "elapsedS": round(time.time() - t0, 2),
    }
    return report, rows


def write_csv(rows: list[dict], path) -> None:
    import csv

    cols = ["startMin", "endMin", "fsmMode", "topologyMode", "converged", "vmMin", "vmMax", "maxLoadingPct",
            "lossMW", "slackMW", "violations", "maxLoadingElement", "maxBranchLoadingPct"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

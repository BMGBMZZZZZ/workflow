"""Stage S1 (reference for el-banlance-mg): power & energy balance from the fsm-mg ledger.

el-banlance-mg 目前为空。本模块按 balance-report.v1 契约给出电量平衡核账的参考实现，
el-banlance-mg 完成后可在 pipeline.json 中替换（stages[].external）。

口径：
* 区间功率在区间内恒定（fsm-mg 能量账本的定义），跨整点的区间按时长比例分摊到各小时；
* 功率符号沿用 fsm-mg：PCC 正为购电，储能正为放电，负荷为实际已供功率；
* fsm-mg 账本的 lossMW 为输入量，不含网络损耗。网络损耗由潮流代表点单独给出（network-report.v1
  的 lossMW 与 slack.gapMW），此处不混入，避免两套口径相加。
"""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

SCHEMA = "balance-report.v1"
FIELDS = ["demandMWh", "servedMWh", "unservedMWh", "gridImportMWh", "gridExportMWh", "renewableMWh",
          "renewableAvailableMWh", "curtailedMWh", "renewableOfflineMWh", "storageDischargeMWh",
          "storageChargeMWh", "dieselMWh", "lossMWh", "acAuxMWh"]


def _powers(iv: dict) -> dict[str, float]:
    loads = iv.get("loads", [])
    demand = sum(float(g.get("demandMW", 0.0)) for g in loads)
    served = sum(float(g.get("servedMW", 0.0)) for g in loads)
    ren = iv.get("renewables") or {}
    if ren:
        r_act = sum(float(v.get("actualMW", 0.0)) for v in ren.values())
        r_av = sum(float(v.get("resourceMW", 0.0)) for v in ren.values())
        r_cur = sum(float(v.get("curtailedMW", 0.0)) for v in ren.values())
        r_off = sum(float(v.get("offlineMW", 0.0)) for v in ren.values())
    else:
        r_act = float(iv.get("pvMW", 0.0)) + float(iv.get("windMW", 0.0)) + float(iv.get("hydroMW", 0.0))
        r_av, r_cur, r_off = r_act, 0.0, 0.0
    st = [float(s.get("acMW", 0.0)) for s in iv.get("storage", [])]
    grid = float(iv.get("gridMW", 0.0))
    return {
        "demandMWh": demand, "servedMWh": served, "unservedMWh": max(demand - served, 0.0),
        "gridImportMWh": max(grid, 0.0), "gridExportMWh": max(-grid, 0.0),
        "renewableMWh": r_act, "renewableAvailableMWh": r_av, "curtailedMWh": r_cur, "renewableOfflineMWh": r_off,
        "storageDischargeMWh": sum(max(x, 0.0) for x in st), "storageChargeMWh": sum(max(-x, 0.0) for x in st),
        "dieselMWh": float(iv.get("dieselMW", 0.0)), "lossMWh": float(iv.get("lossMW", 0.0)),
        "acAuxMWh": float(iv.get("acAuxMW", 0.0)),
    }


def account(result: dict, scenario: dict, resolution_min: int = 60) -> dict[str, Any]:
    intervals = result.get("intervals", [])
    end = float(result.get("throughMin") or 0.0)
    nbins = max(1, math.ceil(end / resolution_min - 1e-12))
    bins = [{"startMin": i * resolution_min, "endMin": min((i + 1) * resolution_min, end), **{f: 0.0 for f in FIELDS},
             "islandMin": 0.0, "blackoutMin": 0.0, "blackstartMin": 0.0, "peakImportMW": 0.0, "peakExportMW": 0.0,
             "dieselRunMin": 0.0} for i in range(nbins)]
    peak_imp = peak_exp = 0.0
    diesel_run = 0.0
    for iv in intervals:
        s, e = float(iv["startMin"]), float(iv["endMin"])
        if e <= s:
            continue
        p = _powers(iv)
        peak_imp, peak_exp = max(peak_imp, p["gridImportMWh"]), max(peak_exp, p["gridExportMWh"])
        if p["dieselMWh"] > 1e-9:
            diesel_run += (e - s) / 60
        first, last = int(s // resolution_min), min(nbins - 1, int(math.ceil(e / resolution_min)) - 1)
        for h in range(first, last + 1):
            lo, hi = max(s, h * resolution_min), min(e, (h + 1) * resolution_min)
            if hi <= lo:
                continue
            w = (hi - lo) / 60.0
            row = bins[h]
            for f in FIELDS:
                row[f] += p[f] * w
            mode = iv.get("mode")
            row["islandMin"] += (hi - lo) if mode == "I" else 0.0
            row["blackoutMin"] += (hi - lo) if mode == "D" else 0.0
            row["blackstartMin"] += (hi - lo) if mode == "B" else 0.0
            row["peakImportMW"] = max(row["peakImportMW"], p["gridImportMWh"])
            row["peakExportMW"] = max(row["peakExportMW"], p["gridExportMWh"])
            if p["dieselMWh"] > 1e-9:
                row["dieselRunMin"] += hi - lo
    tot = {f: sum(r[f] for r in bins) for f in FIELDS}
    storage = scenario.get("config", {}).get("storage", [])
    usable = sum(float(s.get("maxMWh", 0.0)) - float(s.get("minMWh", 0.0)) for s in storage)
    ft = result.get("totals", {})
    served = tot["servedMWh"]
    kpis = {
        **tot,
        "physicalENSMWh": ft.get("physicalENSMWh"), "assessedENSMWh": ft.get("assessedENSMWh"),
        "peakImportMW": peak_imp, "peakExportMW": peak_exp,
        "selfSufficiency": None if served <= 0 else max(0.0, 1.0 - tot["gridImportMWh"] / served),
        "renewableShareOfServed": None if served <= 0 else tot["renewableMWh"] / served,
        "curtailmentRate": None if tot["renewableAvailableMWh"] <= 0 else tot["curtailedMWh"] / tot["renewableAvailableMWh"],
        "dieselRunHours": diesel_run,
        "storageEquivalentCycles": None if usable <= 0 else tot["storageDischargeMWh"] / usable,
        "modeHours": result.get("modeHours"), "sourceModeHours": result.get("sourceModeHours"),
        "periodHours": end / 60.0,
    }
    # 与 fsm-mg 自身汇总逐项核对：本模块只做重分箱，总量必须一致。
    pairs = [("gridMWh", tot["gridImportMWh"] - tot["gridExportMWh"]), ("dieselMWh", tot["dieselMWh"]),
             ("storageDischargeMWh", tot["storageDischargeMWh"]), ("storageChargeMWh", tot["storageChargeMWh"]),
             ("demandMWh", tot["demandMWh"]), ("servedMWh", tot["servedMWh"])]
    checks = []
    for key, mine in pairs:
        if key in ft:
            d = mine - float(ft[key])
            checks.append({"quantity": key, "fsm": ft[key], "rebinned": mine, "diff": d, "ok": abs(d) <= 1e-6})
    if "pvMWh" in ft:
        ren = sum(float(ft.get(k, 0.0)) for k in ("pvMWh", "windMWh", "hydroMWh"))
        d = tot["renewableMWh"] - ren
        checks.append({"quantity": "pvMWh+windMWh+hydroMWh", "fsm": ren, "rebinned": tot["renewableMWh"], "diff": d,
                       "ok": abs(d) <= 1e-6})
    return {"schema": SCHEMA, "islandId": result.get("islandId"), "status": result.get("status"),
            "resolutionMin": resolution_min, "period": {"startMin": 0.0, "endMin": end},
            "kpis": kpis, "hourly": bins, "pccExchange": result.get("pccExchange"), "checks": checks,
            "basis": {"source": "fsm-mg ledger intervals", "losses": "network losses not included (see network-report.v1)"}}


def write_csv(report: dict, path: Path) -> Path:
    cols = ["startMin", "endMin", *FIELDS, "islandMin", "blackoutMin", "blackstartMin", "peakImportMW", "peakExportMW", "dieselRunMin"]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in report["hourly"]:
            w.writerow([f"{r[c]:.9g}" if isinstance(r[c], float) else r[c] for c in cols])
    return path

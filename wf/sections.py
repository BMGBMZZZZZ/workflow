"""Stage S3b: turn fsm-mg's modeIndex into a calculation list.

fsm-mg 的潮流签名（pf）只含拓扑、在线源、参考源和已供负荷组等“运行方式”信息，不含负荷与出力大小；
同一签名覆盖的多个区间功率各不相同。因此每个潮流签名按判据挑选代表点（最大负荷、最小负荷、
最大购电、最大上网……），每个代表点取对应区间的实际注入功率计算。短路签名本身已覆盖短路计算所需的
全部信息（负荷大小、SOC、瞬时出力不影响签名），每个签名算一次 max/min 即可。
"""

from __future__ import annotations

from typing import Any

CRITERIA = {
    # 判据名: (取值函数, 取最大还是最小, 仅限的模式)
    "maxLoad": (lambda p: p["loadMW"], max, None),
    "minLoad": (lambda p: p["loadMW"], min, None),
    "maxImport": (lambda p: p["gridMW"], max, ("G",)),
    "maxExport": (lambda p: -p["gridMW"], max, ("G",)),
    "maxRenewable": (lambda p: p["renewableMW"], max, None),
    "maxStorageDischarge": (lambda p: p["storageMW"], max, None),
    "maxStorageCharge": (lambda p: -p["storageMW"], max, None),
}
DEFAULT_CRITERIA = ["maxLoad", "minLoad", "maxImport", "maxExport", "maxRenewable", "maxStorageCharge"]


def injections(interval: dict) -> dict[str, Any]:
    """Active powers of one ledger interval, in MW (generator convention for sources)."""
    loads = {g["id"]: float(g.get("servedMW", 0.0)) for g in interval.get("loads", [])}
    ren = dict(interval.get("renewableMW") or {})
    if not ren and interval.get("pvMW"):
        ren = {"__pv_total__": float(interval["pvMW"])}
    storage = {s["id"]: float(s.get("acMW", 0.0)) for s in interval.get("storage", [])}
    units = {k: float(v) for k, v in (interval.get("unitMW") or {}).items()}
    return {
        "loads": loads, "renewables": {k: float(v) for k, v in ren.items()}, "storage": storage, "units": units,
        "gridMW": float(interval.get("gridMW", 0.0)),
        "loadMW": sum(loads.values()), "renewableMW": sum(float(v) for v in ren.values()),
        "storageMW": sum(storage.values()), "unitsMW": sum(units.values()),
        "lossMW": float(interval.get("lossMW", 0.0)), "acAuxMW": float(interval.get("acAuxMW", 0.0)),
    }


def _key(p: dict) -> tuple:
    r = lambda d: tuple(sorted((k, round(v, 6)) for k, v in d.items()))  # noqa: E731
    return (r(p["loads"]), r(p["renewables"]), r(p["storage"]), r(p["units"]), round(p["gridMW"], 6))


def pf_points(result: dict, criteria: list[str] | None = None) -> list[dict]:
    """Representative points per pf signature."""
    criteria = criteria or DEFAULT_CRITERIA
    unknown = [c for c in criteria if c not in CRITERIA]
    if unknown:
        raise ValueError(f"未知的代表点判据：{unknown}；可选 {sorted(CRITERIA)}")
    by_start = {}
    for iv in result.get("intervals", []):
        by_start.setdefault((iv["startMin"], iv.get("eventId")), iv)
    out = []
    for gi, group in enumerate(result.get("modeIndex", {}).get("pf", [])):
        cands = []
        for occ in group["occurrences"]:
            if occ.get("kind") != "INTERVAL":
                continue
            iv = by_start.get((occ["timeMin"], occ.get("eventId")))
            if iv is None:
                continue
            p = injections(iv)
            cands.append({"interval": iv, "inj": p})
        if not cands:
            continue
        mode = cands[0]["interval"]["mode"]
        chosen: dict[tuple, dict] = {}
        for name in criteria:
            fn, pick, modes = CRITERIA[name]
            if modes and mode not in modes:
                continue
            best = pick(cands, key=lambda c: fn(c["inj"]))
            k = _key(best["inj"])
            entry = chosen.setdefault(k, {"cand": best, "criteria": []})
            entry["criteria"].append(name)
        for k, entry in chosen.items():
            iv = entry["cand"]["interval"]
            out.append({
                "signature": group["signature"], "groupIndex": gi, "groupHours": group["hours"],
                "criteria": entry["criteria"], "mode": iv["mode"], "sourceMode": iv.get("sourceMode"),
                "timeMin": iv["startMin"], "endMin": iv["endMin"], "eventId": iv.get("eventId"),
                "reference": iv["actual"].get("reference"), "actual": iv["actual"],
                "injections": entry["cand"]["inj"],
            })
    return out


def sc_cases(result: dict) -> list[dict]:
    """One case per sc signature, with a concrete record to rebuild the state from."""
    rows = {}
    for iv in result.get("intervals", []):
        rows.setdefault(("INTERVAL", iv["startMin"], iv.get("eventId")), iv)
    for s in result.get("snapshots", []):
        rows.setdefault((s.get("kind"), s.get("timeMin"), s.get("eventId")), s)
    out = []
    for gi, group in enumerate(result.get("modeIndex", {}).get("sc", [])):
        rec = None
        for occ in group["occurrences"]:
            rec = rows.get((occ.get("kind"), occ["timeMin"], occ.get("eventId")))
            if rec is not None and isinstance(rec.get("actual"), dict) and "switches" in rec["actual"]:
                break
            rec = None
        out.append({"signature": group["signature"], "groupIndex": gi, "hours": group["hours"],
                    "eventDerived": group.get("eventDerived", False), "key": group["key"],
                    "occurrences": len(group["occurrences"]),
                    "firstMin": group["firstMin"],
                    "mode": rec["mode"] if rec else None,
                    "actual": rec["actual"] if rec else None})
    return out

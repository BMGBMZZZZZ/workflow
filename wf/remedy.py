"""越限处置闭环：按“控制 → 运行方式 → 一次设备”的顺序逐项试用处置措施，直到没有越限或措施用尽。

输入：算例目录（``case.json`` 的 ``remedy.measures`` 给出候选措施表）。
输出：``remedy-report.v1``——基线越限、每项措施的试用结果（采纳/否决/跳过及理由）、最终结论，
      以及采纳措施后的算例目录 ``final-case/``（可直接用 ``python -m wf run --case`` 复算）。

越限的来源（每次试用都重跑完整流水线后汇总）：

=====================  ========  =====================================================
类别                    严重度     来源
=====================  ========  =====================================================
voltage / loading       hard      全年逐段潮流（正常方式）
n1.voltage / n1.loading hard      N-1 事故后稳态
n1.collapse             hard      N-1 后孤网失去全部构网源，或事故后状态无法建立
notConverged            hard      潮流不收敛
sc.rating               hard      最大短路电流 I″k 超过设备额定开断电流
sc.peak                 hard      最大峰值电流 i_p 超过额定峰值耐受（关合）电流（binding 给出 peakKA 时）
sc.thermal              hard      热等效短路电流 I_th 超过短时耐受允许值（binding 给出 thermalKA 时）
sc.margin               margin    上面三项超过各自允许值的 marginWarnPct（默认 90%）
protection.sensitivity  hard      保护灵敏系数低于门槛
protection.window       hard      不对称故障的整定窗口无解或不能确认（binding shortCircuit.faultStudy，wf/faults.py）
pipeline                hard      流水线不变量不成立，或算例在该措施下跑不通
=====================  ========  =====================================================

措施：``{id, tier, title, targets, changes}``。``tier`` 1 控制、2 运行方式、3 一次设备；``targets`` 是该措施
针对的越限类别前缀（如 ``protection.window``），也可以是越限键的前缀（【v9】如 ``protection.window|ESS2|V-2``，
只针对某一项），当前没有对应越限时跳过；``changes`` 是对算例文件的参数修改：

* ``{"file": "binding"|"case"|"dispatch", "path": "a.b[k=v].c", "value": ...}``，或用 ``"append": ...`` 往列表末尾加一项
* ``{"file": "network", "table": "trafo", "names": [...] 或 "pattern": 正则, "set": {列: 值}}``
* ``{"file": "network", "replaceWith": "算例目录内的另一个网络文件"}``：增减元件这类改接线的措施，换用预先生成的网络；
  不论措施顺序，替换总是先于按表改参数

【v9】措施表可按方案分组：``remedy.plans`` = {方案号: {title, measures}}，命令行 ``--plan`` 选一个方案
（不给时用 ``remedy.measures``）。只改保护的措施（全部修改都在 binding ``shortCircuit.faultStudy`` 下）不影响潮流、
N-1 与对称短路：这类试用沿用基线的流水线产物（41-network.sc-cases.json、50-network.report.json），只重算不对称故障
（``fault_study_assess``），其余越限照搬基线；含其他修改的措施仍跑完整流水线。

采纳规则：试用后越限项数减少（先比 hard 数，再比 margin 数），且没有引入新的 hard 越限，才采纳；否则否决并恢复。
只让越限量略有下降、没有消除任何一项的措施不采纳，避免为顺带的微小改善采纳代价高的措施。每项措施只试一次，措施表有限，所以闭环必然终止。
结论：``FEASIBLE``（无越限）、``FEASIBLE_WITH_MARGIN``（只剩裕度类）、``INFEASIBLE``（措施用尽仍有 hard 越限，
即不可行出口，须回到一次方案）。采纳了 tier 3 措施时 ``requiresDesignChange`` 为真，须设计确认。

假设与范围：措施是人工给出的候选表，本模块只负责试用和取舍，不自动生成措施；按固定顺序贪心试用，
不保证措施组合最少或成本最低；不比较措施的经济性。
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import time
from collections import Counter
from pathlib import Path
from typing import Callable

from .util import read_json, write_json

FILES = {"binding": None, "case": "case.json", "dispatch": None}
TIERS = {1: "控制", 2: "运行方式", 3: "一次设备"}


# ---------------------------------------------------------------- 越限汇总
def _excess(value: float, limit: float) -> float:
    return abs(value - limit) / abs(limit) if limit else abs(value - limit)


def collect(out_dir: Path) -> list[dict]:
    """从一次流水线运行的产物里汇总越限。"""
    out_dir = Path(out_dir)
    v: list[dict] = []
    man = read_json(out_dir / "run-manifest.json")
    for name, inv in man["invariants"].items():
        if not inv["ok"] and not inv.get("expectedDivergence"):
            v.append({"kind": "pipeline", "severity": "hard", "key": f"pipeline|{name}", "detail": f"不变量 {name} 不成立",
                      "excess": 1.0})
    q = out_dir / "55-network.qsts.json"
    if q.is_file():
        rep = read_json(q)
        for x in rep["violations"]:
            kind = "voltage" if x["quantity"] == "voltage_pu" else "loading"
            v.append({"kind": kind, "severity": "hard", "key": f"{kind}|{x['element']}|{x['topologyMode']}",
                      "value": x["worst"], "limit": x["limit"], "hours": x["hours"], "excess": _excess(x["worst"], x["limit"])})
        for x in rep["notConverged"]:
            v.append({"kind": "notConverged", "severity": "hard", "key": f"notConverged|{x['topologyMode']}|{x['startMin']}",
                      "excess": 1.0})
    n = out_dir / "56-network.n1.json"
    if n.is_file():
        rep = read_json(n)
        for x in rep["violations"]:
            kind = "n1.voltage" if x["quantity"] == "voltage_pu" else "n1.loading"
            v.append({"kind": kind, "severity": "hard",
                      "key": f"{kind}|{x['element']}|{x['topologyMode']}|{x['contingency']}",
                      "value": x["worst"], "limit": x["limit"], "excess": _excess(x["worst"], x["limit"])})
        for o in rep["outcomes"]:
            if o["status"] in ("COLLAPSE", "ERROR"):
                v.append({"kind": "n1.collapse", "severity": "hard",
                          "key": f"n1.collapse|{o['topologyMode']}|{o['contingency']}", "detail": o.get("detail"), "excess": 1.0})
        for x in rep["notConverged"]:
            v.append({"kind": "notConverged", "severity": "hard",
                      "key": f"notConverged|{x['topologyMode']}|{x['contingency']}|{x['timeMin']}", "excess": 1.0})
    rep = read_json(out_dir / "50-network.report.json")
    warn = float(rep.get("equipmentMarginWarnPct", 90.0))
    for e in rep.get("equipment", []):
        if e.get("maxIkssKA") is None:
            continue
        pct = 100.0 * e["maxIkssKA"] / e["ratingKA"]
        if pct > 100.0:
            v.append({"kind": "sc.rating", "severity": "hard", "key": f"sc.rating|{e['bus']}", "value": e["maxIkssKA"],
                      "limit": e["ratingKA"], "excess": pct / 100.0 - 1.0})
        elif pct > warn:
            v.append({"kind": "sc.margin", "severity": "margin", "key": f"sc.margin|{e['bus']}", "value": e["maxIkssKA"],
                      "limit": e["ratingKA"] * warn / 100.0, "excess": (pct - warn) / 100.0})
    for e in rep.get("equipment", []):
        for key, val, lim in (("peak", "maxIpKA", "ratedKA"), ("thermal", "maxIthKA", "allowedKA")):
            x = e.get(key)
            if not x or x.get(val) is None:
                continue
            pct = 100.0 * x[val] / x[lim]
            if pct > 100.0:
                v.append({"kind": f"sc.{key}", "severity": "hard", "key": f"sc.{key}|{e['bus']}", "value": x[val],
                          "limit": x[lim], "excess": pct / 100.0 - 1.0})
            elif pct > warn:
                v.append({"kind": "sc.margin", "severity": "margin", "key": f"sc.margin|{e['bus']}|{key}", "value": x[val],
                          "limit": x[lim] * warn / 100.0, "excess": (pct - warn) / 100.0})
    for p in rep.get("protection", []):
        if p.get("status") == "insufficient":
            v.append({"kind": "protection.sensitivity", "severity": "hard", "key": f"protection.sensitivity|{p['id']}",
                      "value": p["worstKSen"], "limit": p["kSenMin"], "excess": _excess(p["worstKSen"], p["kSenMin"])})
    v += window_violations(rep.get("protectionAsym") or [])
    return v


def window_violations(windows: list[dict]) -> list[dict]:
    """不对称故障的整定窗口：无解或不能确认的记 hard（下限超过上限的相对量为越限量，不能确认记 1）。"""
    out = []
    for w in windows:
        if w.get("status") not in ("infeasible", "unknown"):
            continue
        lo, hi = w.get("lo"), w.get("hi")
        ex = _excess(lo, hi) if (w["status"] == "infeasible" and lo is not None and hi is not None) else 1.0
        out.append({"kind": "protection.window", "severity": "hard", "key": f"protection.window|{w['relay']}|{w['formula']}",
                    "value": lo, "limit": hi, "detail": f"{w.get('bay', w['relay'])} {w['formula']} {w.get('function', '')}：{w['status']}",
                    "excess": ex})
    return out


def score(v: list[dict]) -> tuple[int, int, float]:
    return (sum(1 for x in v if x["severity"] == "hard"), sum(1 for x in v if x["severity"] == "margin"),
            round(sum(x.get("excess", 0.0) for x in v), 9))


def _summary(v: list[dict]) -> dict:
    s = score(v)
    return {"hard": s[0], "margin": s[1], "excessSum": s[2], "byKind": dict(sorted(Counter(x["kind"] for x in v).items()))}


# ---------------------------------------------------------------- 措施
_TOKEN = re.compile(r"([^.\[\]]+)(?:\[([^=\]]+)=([^\]]+)\])?")


def set_path(doc: dict, path: str, value) -> None:
    """按 ``a.b[k=v].c`` 写入：``[k=v]`` 在列表里选出字段 k 等于 v 的那一项；缺失的中间字典会新建。"""
    parts = [m.groups() for m in _TOKEN.finditer(path)]
    cur = doc
    for n, (key, sk, sv) in enumerate(parts):
        last = n == len(parts) - 1
        if sk is None:
            if last:
                cur[key] = value
                return
            cur = cur.setdefault(key, {})
        else:
            rows = [r for r in cur.get(key, []) if str(r.get(sk)) == sv]
            if len(rows) != 1:
                raise ValueError(f"路径 {path!r}：{key}[{sk}={sv}] 匹配到 {len(rows)} 项，须恰好 1 项")
            if last:
                raise ValueError(f"路径 {path!r} 不能以选择器结尾")
            cur = rows[0]


def _find_parent(doc, probe):
    """找到含 ``__probe__`` 标记的字典并取下标记。"""
    stack = [doc]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if cur.get("__probe__") is probe:
                del cur["__probe__"]
                return cur
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    raise ValueError("内部错误：未找到父节点")


def materialize(src: Path, dst: Path, measures: list[dict]) -> None:
    """把算例目录复制到 dst 并应用措施的参数修改。"""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "out"))
    case = read_json(dst / "case.json")
    paths = {"case": dst / "case.json", "binding": dst / case["binding"]}
    if "dispatchCase" in case["scenario"]:
        paths["dispatch"] = dst / case["scenario"]["dispatchCase"]
    docs = {k: read_json(p) for k, p in paths.items()}
    net = None
    net_path = dst / docs["binding"]["network"]["file"]
    swaps = [(m, ch) for m in measures for ch in m["changes"] if ch["file"] == "network" and "replaceWith" in ch]
    if len(swaps) > 1:
        raise ValueError(f"多项措施都要替换网络文件，无法叠加：{[m['id'] for m, _ in swaps]}")
    for m, ch in swaps:
        if not (dst / ch["replaceWith"]).is_file():
            raise ValueError(f"措施 {m['id']}：找不到网络文件 {ch['replaceWith']}")
        shutil.copyfile(dst / ch["replaceWith"], net_path)
    for m in measures:
        for ch in m["changes"]:
            if ch["file"] == "network" and "replaceWith" in ch:
                continue
            if ch["file"] == "network":
                import pandapower as pp

                net = net if net is not None else pp.from_json(str(net_path))
                df = net[ch["table"]]
                mask = df["name"].astype(str).isin(ch["names"]) if "names" in ch else df["name"].astype(str).str.fullmatch(ch["pattern"])
                if not mask.any():
                    raise ValueError(f"措施 {m['id']}：{ch['table']} 中没有匹配的元件")
                for col, val in ch["set"].items():
                    if col not in df.columns:
                        raise ValueError(f"措施 {m['id']}：{ch['table']} 没有列 {col!r}")
                    df.loc[mask, col] = val
            elif ch["file"] in docs and "append" in ch:
                parent, leaf = ch["path"].rpartition(".")[0], ch["path"].rpartition(".")[2]
                box = docs[ch["file"]]
                if parent:
                    probe = {"v": None}
                    set_path(box, parent + ".__probe__", probe)     # 借写入定位父节点
                    box = _find_parent(box, probe)
                box.setdefault(leaf, [])
                if not isinstance(box[leaf], list):
                    raise ValueError(f"措施 {m['id']}：{ch['path']} 不是列表，不能 append")
                box[leaf].append(copy.deepcopy(ch["append"]))
            elif ch["file"] in docs:
                set_path(docs[ch["file"]], ch["path"], copy.deepcopy(ch["value"]))
            else:
                raise ValueError(f"措施 {m['id']}：算例里没有文件 {ch['file']!r}")
    docs["case"].pop("remedy", None)
    for k, p in paths.items():
        p.write_text(json.dumps(docs[k], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if net is not None:
        import pandapower as pp

        pp.to_json(net, str(dst / docs["binding"]["network"]["file"]))


def _prune(d: Path, keep_mb: float = 5.0) -> None:
    for p in d.rglob("*"):
        if p.is_file() and p.stat().st_size > keep_mb * 1e6:
            p.unlink()


def pipeline_assess(repos_dir: Path) -> Callable[[Path, Path], list[dict]]:
    def assess(case_dir: Path, out_dir: Path) -> list[dict]:
        from . import pipeline

        try:
            pipeline.run(case_dir, repos_dir, out_dir, cross_check=None)
        except (pipeline.PipelineError, ValueError) as ex:
            out_dir.mkdir(parents=True, exist_ok=True)
            return [{"kind": "pipeline", "severity": "hard", "key": "pipeline|run", "detail": str(ex)[:500], "excess": 1.0}]
        v = collect(out_dir)
        _prune(out_dir)
        return v
    return assess


PROTECTION_SCOPE = "shortCircuit.faultStudy"


def protection_only(measures: list[dict]) -> bool:
    """措施的全部修改都在 binding shortCircuit.faultStudy 下（只影响不对称故障的保护复核）。"""
    return all(ch["file"] == "binding" and ch.get("path", "").split("[")[0].startswith(PROTECTION_SCOPE)
               for m in measures for ch in m["changes"])


def fault_study_assess(base_run: Path) -> Callable[[Path, Path], list[dict]]:
    """只改保护的措施：基线流水线的断面状态 + 措施后的绑定，重算不对称故障（wf/faults.run）；其余越限照搬基线。"""
    base_run = Path(base_run)

    def assess(case_dir: Path, out_dir: Path) -> list[dict]:
        from . import binding as BD
        from . import faults

        out_dir.mkdir(parents=True, exist_ok=True)
        others = [x for x in collect(base_run) if x["kind"] != "protection.window"]
        try:
            case = read_json(case_dir / "case.json")
            b = BD.load(case_dir / case["binding"])
            cases = read_json(base_run / "41-network.sc-cases.json")["cases"]
            rep = read_json(base_run / "50-network.report.json")
            sc_out = [{k: r.get(k) for k in ("signature", "mode", "hours", "energizedBuses")} for r in rep["sc"]]
            asym = faults.run(b, cases, sc_out) or []
        except (ValueError, KeyError, OSError) as ex:
            return others + [{"kind": "pipeline", "severity": "hard", "key": "pipeline|faultStudy", "detail": str(ex)[:500],
                              "excess": 1.0}]
        write_json(out_dir / "protection-asym.json", {"note": "只重算不对称故障（其余产物沿用基线）", "baseRun": str(base_run),
                                                      "protectionAsym": asym,
                                                      "sections": [{k: r.get(k) for k in ("signature", "mode", "faultStudy")}
                                                                   for r in sc_out]})
        return others + window_violations(asym)
    return assess


# ---------------------------------------------------------------- 闭环
def _targeted(current: list[dict], m: dict) -> bool:
    """当前越限里有措施针对的：targets 的每一项与越限类别或越限键做前缀匹配。"""
    labels = {x["kind"] for x in current} | {x.get("key", "") for x in current}
    return any(lab.startswith(t) for lab in labels for t in m["targets"])


def measures_of(cfg: dict, plan: str | None) -> list[dict]:
    if plan is None:
        return list(cfg.get("measures", []))
    plans = cfg.get("plans") or {}
    if plan not in plans:
        raise ValueError(f"remedy.plans 里没有方案 {plan!r}（有 {sorted(plans)}）")
    return list(plans[plan]["measures"])


def run(case_dir: Path, out_dir: Path, assess: Callable[[Path, Path], list[dict]], *, log=print, plan: str | None = None,
        fast_protection: bool = True) -> dict:
    t0 = time.time()
    case_dir, out_dir = Path(case_dir).resolve(), Path(out_dir).resolve()
    case = read_json(case_dir / "case.json")
    cfg = case.get("remedy") or {}
    measures = sorted(measures_of(cfg, plan), key=lambda m: m["tier"])   # 稳定排序：同一层内保持给定顺序
    ids = [m["id"] for m in measures]
    if len(set(ids)) != len(ids):
        raise ValueError("remedy.measures 的 id 重复")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    fast: dict = {}

    def trial(tag: str, chosen: list[dict]) -> list[dict]:
        materialize(case_dir, out_dir / tag / "case", chosen)
        if chosen and fast.get("assess") and protection_only(chosen):
            fast["used"] = fast.get("used", 0) + 1
            return fast["assess"](out_dir / tag / "case", out_dir / tag / "run")
        return assess(out_dir / tag / "case", out_dir / tag / "run")

    current = trial("00-baseline", [])
    base_run = out_dir / "00-baseline" / "run"
    if fast_protection and (base_run / "41-network.sc-cases.json").is_file() and (base_run / "50-network.report.json").is_file():
        fast["assess"] = fault_study_assess(base_run)
    baseline = _summary(current)
    log(f"基线：{baseline}")
    accepted: list[dict] = []
    steps: list[dict] = []
    pending = list(measures)
    n = 0
    progress = True
    while pending and current and progress:
        progress = False
        for m in list(pending):
            if not current:
                break
            if not _targeted(current, m):
                continue                      # 眼下没有它针对的越限，留到后面再看
            pending.remove(m)
            n += 1
            tag = f"{n:02d}-{m['id']}"
            try:
                after = trial(tag, accepted + [m])
            except ValueError as ex:
                after = [{"kind": "pipeline", "severity": "hard", "key": "pipeline|measure", "detail": str(ex), "excess": 1.0}]
            before_keys = {x["key"] for x in current}
            new_hard = sorted(x["key"] for x in after if x["severity"] == "hard" and x["key"] not in before_keys)
            better = score(after)[:2] < score(current)[:2]      # 须有越限项被消除；只是越限量略减不算
            ok = better and not new_hard
            step = {"measure": m["id"], "tier": m["tier"], "tierName": TIERS.get(m["tier"]), "title": m.get("title"),
                    "decision": "accepted" if ok else "rejected", "before": _summary(current), "after": _summary(after),
                    "resolved": sorted(before_keys - {x["key"] for x in after})[:40],
                    "resolvedCount": len(before_keys - {x["key"] for x in after}),
                    "introducedHard": new_hard[:40], "trialDir": tag,
                    "reason": ("越限减少且未引入新的越限" if ok else
                               ("引入新的越限：" + "；".join(new_hard[:3]) if new_hard else "没有消除任何一项越限"))}
            pipe = [x for x in after if x["kind"] == "pipeline"]
            if pipe and not ok:
                step["reason"] += "；" + (pipe[0].get("detail") or "")[:200]
            steps.append(step)
            log(f"[{TIERS.get(m['tier'])}] {m['id']}: {step['decision']}，{step['before']['hard']}/{step['before']['margin']} → "
                f"{step['after']['hard']}/{step['after']['margin']}（{step['reason']}）")
            if ok:
                accepted.append(m)
                current = after
                progress = True
    for m in pending:
        steps.append({"measure": m["id"], "tier": m["tier"], "tierName": TIERS.get(m["tier"]), "title": m.get("title"),
                      "decision": "skipped", "reason": "没有它针对的越限" if not _targeted(current, m) else "闭环已终止"})
    s = score(current)
    status = "FEASIBLE" if not current else ("FEASIBLE_WITH_MARGIN" if s[0] == 0 else "INFEASIBLE")
    materialize(case_dir, out_dir / "final-case", accepted)
    report = {
        "schema": "remedy-report.v1", "caseId": case["id"], "status": status,
        **({"plan": plan, "planTitle": (cfg.get("plans") or {}).get(plan, {}).get("title")} if plan else {}),
        "fastProtectionTrials": fast.get("used", 0),
        "requiresDesignChange": any(m["tier"] >= 3 for m in accepted),
        "baseline": baseline, "final": _summary(current),
        "acceptedMeasures": [{"id": m["id"], "tier": m["tier"], "title": m.get("title"), "changes": m["changes"]} for m in accepted],
        "steps": steps,
        "residual": sorted(current, key=lambda x: (x["severity"] != "hard", -x.get("excess", 0.0)))[:100],
        "residualCount": len(current),
        "finalCaseDir": "final-case", "trials": n + 1, "elapsedS": round(time.time() - t0, 1),
        "notes": ["措施是人工给出的候选表，按 控制 → 运行方式 → 一次设备 的顺序贪心试用，不保证组合最优",
                  "INFEASIBLE 表示措施用尽仍有越限，须回到一次方案"],
    }
    write_json(out_dir / "remedy-report.json", report)
    return report


def table(report: dict) -> str:
    rows = ["| 序 | 层级 | 措施 | 结论 | 越限（硬/裕度）前→后 | 理由 |", "|---|---|---|---|---|---|"]
    for i, s in enumerate(report["steps"], 1):
        chg = f"{s['before']['hard']}/{s['before']['margin']} → {s['after']['hard']}/{s['after']['margin']}" if "before" in s else "—"
        rows.append(f"| {i} | {s['tierName']} | {s['measure']}：{s.get('title') or ''} | {s['decision']} | {chg} | {s['reason']} |")
    return "\n".join(rows)

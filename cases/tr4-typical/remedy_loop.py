"""tr4-typical：纯离网方案保护处置闭环（wf remedy --plan A|B）的结果汇总（v9）。

问题：remedy_scan.py 给出处置参数，build_case.py 把方案 A、B 写进 case.json 的 remedy.plans，wf remedy 逐项试用、
按“越限减少且不引入新的 hard 越限”取舍。本脚本把 8 个纯离网算例 × 2 个方案的闭环结果汇成一张表，并列出处置后的窗口。

输入：--runs workflow 产物根目录（默认 out）：读 <runs>/<算例>-remedy-<方案>/remedy-report.json，以及最后一个被采纳措施的
      试用目录下 run/protection-asym.json（保护快速路径的产物，即全部采纳措施之后的窗口）；
      --cases 算例（默认 S2、S4、S6、S8 的 base、stress）；--plans 方案（默认 A,B）。
输出：--out 目录下 loop.json、loop.md：逐算例、逐方案的越限变化（保护窗口与其余越限分开计）、采纳 / 否决 / 跳过的措施
      及否决理由、剩余越限按类别计数、处置后的窗口（被改动的功能与原先无解的窗口）。
假设与适用范围：只汇总，不重算；越限的类别与采纳规则见 wf/remedy.py；其余越限（N-1 过载等）不在两个方案的措施范围内，
      原样保留。没有采纳措施时窗口取基线（00-baseline/run/50-network.report.json）。
验算：loop.md 每行“保护窗口：基线 → 处置后”与 remedy-report 的 byKind 一致；采纳 + 否决 + 跳过 = 方案措施数。

    python cases/tr4-typical/remedy_loop.py --runs out --out cases/tr4-typical/remedy
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))

from wf.util import read_json  # noqa: E402

DEFAULT_CASES = tuple(f"{s}-{sc}" for s in ("S2", "S4", "S6", "S8") for sc in ("base", "stress"))
WINDOW = "protection.window"
PER_RELAY = ("I2", "NOV2", "LVPT", "GATE", "CT")      # 逐个保护的措施前缀（COIL-R、LOW-R 是整体措施）


def _n(x, d=4) -> str:
    if x is None:
        return "—"
    return f"{x:.{d}g}"


def _w(r: dict | None) -> str:
    if r is None:
        return "—"
    tag = {"ok": "有解", "infeasible": "**无解**", "unknown": "未知", "inactive": "退出"}.get(r["status"], r["status"])
    if r["status"] == "inactive":
        return tag
    return f"[{_n(r['lo'])}, {_n(r['hi'])}] {tag}"


def final_windows(run_dir: Path, rep: dict) -> list[dict]:
    """全部采纳措施之后的合并窗口：最后一个被采纳的试用目录；没有采纳时取基线。"""
    acc = [s for s in rep["steps"] if s["decision"] == "accepted"]
    if acc:
        p = run_dir / acc[-1]["trialDir"] / "run" / "protection-asym.json"
        if p.is_file():
            return read_json(p)["protectionAsym"]
        p = run_dir / acc[-1]["trialDir"] / "run" / "50-network.report.json"
    else:
        p = run_dir / "00-baseline" / "run" / "50-network.report.json"
    return read_json(p).get("protectionAsym") or []


def one(case: str, plan: str, runs: Path) -> dict | None:
    run_dir = runs / f"{case}-remedy-{plan}"
    p = run_dir / "remedy-report.json"
    if not p.is_file():
        return None
    rep = read_json(p)
    base_w = read_json(run_dir / "00-baseline" / "run" / "50-network.report.json").get("protectionAsym") or []
    fin_w = final_windows(run_dir, rep)
    b0 = {(w["relay"], w["formula"]): w for w in base_w}
    f1 = {(w["relay"], w["formula"]): w for w in fin_w}
    changed = []
    for key in sorted(set(b0) | set(f1)):
        a, b = b0.get(key), f1.get(key)
        if a is None or b is None or a["status"] != b["status"] or a["status"] != "ok":
            changed.append({"relay": key[0], "formula": key[1],
                            "before": None if a is None else {k: a[k] for k in ("lo", "hi", "status")},
                            "after": None if b is None else {k: b[k] for k in ("lo", "hi", "status")}})
    steps = rep["steps"]
    # 剩余越限按类别计数取 final.byKind：remedy-report 的 residual 列表只保留越限量最大的 100 条（residualCount 是总数）
    resid = dict(rep["final"]["byKind"])
    return {
        "case": case, "plan": plan, "planTitle": rep.get("planTitle"), "status": rep["status"],
        "requiresDesignChange": rep["requiresDesignChange"], "fastProtectionTrials": rep.get("fastProtectionTrials"),
        "elapsedS": rep.get("elapsedS"),
        "windowHard": [rep["baseline"]["byKind"].get(WINDOW, 0), rep["final"]["byKind"].get(WINDOW, 0)],
        "otherHard": [rep["baseline"]["hard"] - rep["baseline"]["byKind"].get(WINDOW, 0),
                      rep["final"]["hard"] - rep["final"]["byKind"].get(WINDOW, 0)],
        "accepted": [s["measure"] for s in steps if s["decision"] == "accepted"],
        "rejected": [{"measure": s["measure"], "reason": s.get("reason"), "introduced": s.get("introducedHard", [])}
                     for s in steps if s["decision"] == "rejected"],
        "skipped": [s["measure"] for s in steps if s["decision"] == "skipped"],
        "residualByKind": resid,
        "windows": changed,
    }


def _group(ids: list[str]) -> str:
    """措施 id 按前缀归并：I2-PV1、I2-PV2 → I2 ×2（PV1、PV2）。"""
    out: dict[str, list[str]] = {}
    for m in ids:
        pre, _, rest = m.partition("-")
        if pre in PER_RELAY:
            out.setdefault(pre, []).append(rest)
        else:
            out.setdefault(m, [])
    return "；".join(f"{p} ×{len(v)}（{'、'.join(v)}）" if v else p for p, v in out.items())


def markdown(rows: list[dict]) -> str:
    L = ["# 纯离网方案保护处置闭环结果（v9）", "",
         "由 `cases/tr4-typical/remedy_loop.py` 汇总 `wf remedy --plan A|B` 的产物。保护窗口越限（`protection.window`）与其余 hard 越限"
         "（N-1 过载等，两个方案都不处理）分开计。措施前缀：LVPT 主变高压侧低电压并取低压侧 PT；GATE 零序过流随接地点投退；"
         "I2 负序过压换带方向的负序过流；NOV2 停用负序过压；COIL-R 消弧线圈并联中电阻；LOW-R 小电阻接地；CT 母线上的 CT 改小变比。", "",
         "| 算例 | 方案 | 结论 | 保护窗口：基线 → 处置后 | 其余 hard（不处理） | 采纳 | 否决 | 一次设备 | 快速试用 | 用时 s |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        prim = [m for m in r["accepted"] if m in ("COIL-R", "LOW-R") or m.startswith("CT-")]
        L.append(f"| {r['case']} | {r['plan']} | {r['status']} | {r['windowHard'][0]} → {r['windowHard'][1]} | "
                 f"{r['otherHard'][0]} → {r['otherHard'][1]}（{'、'.join(f'{k} {v}' for k, v in r['residualByKind'].items() if k != WINDOW) or '无'}） | "
                 f"{len(r['accepted'])} | {len(r['rejected'])} | {'、'.join(prim) or '—'} | {r['fastProtectionTrials']} | {_n(r['elapsedS'])} |")
    L.append("")
    for r in rows:
        L += [f"## {r['case']} 方案 {r['plan']}", "",
              f"- 采纳：{_group(r['accepted']) or '无'}",
              f"- 否决：{'；'.join(x['measure'] + '（新增 ' + '、'.join(x['introduced']) + '）' for x in r['rejected']) or '无'}",
              f"- 跳过（没有它针对的越限）：{len(r['skipped'])} 项", ""]
        if r["windows"]:
            L += ["| 保护 | 功能 | 基线 | 处置后 |", "|---|---|---|---|"]
            for w in r["windows"]:
                L.append(f"| {w['relay']} | {w['formula']} | {_w(w['before'])} | {_w(w['after'])} |")
            L.append("")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--runs", type=Path, default=ROOT / "out")
    ap.add_argument("--cases", default=",".join(DEFAULT_CASES))
    ap.add_argument("--plans", default="A,B")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    rows = [x for c in a.cases.split(",") if c for p in a.plans.split(",") if p
            for x in [one(c, p, a.runs)] if x is not None]
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "loop.json").write_text(json.dumps({"rows": rows}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (a.out / "loop.md").write_text(markdown(rows), encoding="utf-8")
    print(f"{len(rows)} 个闭环结果 → {a.out / 'loop.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

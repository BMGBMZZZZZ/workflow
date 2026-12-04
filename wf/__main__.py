"""Command line: ``python -m wf run --case cases/demo-ems-day --repos-dir repos --out out/demo-ems-day``."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import pipeline


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m wf", description="微电网工作流编排")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="运行一个算例的完整流水线")
    r.add_argument("--case", required=True, type=Path, help="算例目录（含 case.json）")
    r.add_argument("--repos-dir", type=Path, default=Path(os.environ.get("WF_REPOS_DIR", "repos")),
                   help="四个仓库检出所在目录（默认 ./repos 或环境变量 WF_REPOS_DIR）")
    r.add_argument("--out", type=Path, help="输出目录（默认 out/<case id>）")
    r.add_argument("--strict-pins", action="store_true", help="仓库提交与 pipeline.json 不一致时报错")
    r.add_argument("--engine", choices=["perunit", "pandapower"], help="覆盖 case.json 的求解器")
    r.add_argument("--no-cross-check", action="store_true", help="不做第二引擎对拍")
    c = sub.add_parser("repos", help="列出各仓库检出提交与固定提交")
    c.add_argument("--repos-dir", type=Path, default=Path(os.environ.get("WF_REPOS_DIR", "repos")))
    f = sub.add_parser("fetch", help="克隆四个仓库并检出 pipeline.json 固定的提交")
    f.add_argument("--repos-dir", type=Path, default=Path(os.environ.get("WF_REPOS_DIR", "repos")))
    f.add_argument("--ref", action="append", default=[], metavar="NAME=REF",
                   help="临时改用别的提交或分支，例如 --ref fsm-mg=main（可重复）")
    mo = sub.add_parser("modes", help="枚举合法运行方式并核对绑定里的方式表")
    mo.add_argument("--case", required=True, type=Path)
    rm = sub.add_parser("remedy", help="越限处置闭环：按 控制 → 运行方式 → 一次设备 逐项试用 case.json 的 remedy.measures")
    rm.add_argument("--case", required=True, type=Path)
    rm.add_argument("--repos-dir", type=Path, default=Path(os.environ.get("WF_REPOS_DIR", "repos")))
    rm.add_argument("--out", type=Path, help="输出目录（默认 out/<case id>-remedy[-<方案>]）")
    rm.add_argument("--plan", default=None, help="用 case.json remedy.plans 里的某个方案（不给时用 remedy.measures）")
    rm.add_argument("--full-pipeline", action="store_true",
                    help="只改保护的措施也跑完整流水线（缺省只重算不对称故障，其余产物沿用基线）")
    a = ap.parse_args(argv)
    if a.cmd == "remedy":
        from . import remedy

        out = a.out or Path("out") / (f"{a.case.name}-remedy" + (f"-{a.plan}" if a.plan else ""))
        try:
            rep = remedy.run(a.case, out, remedy.pipeline_assess(a.repos_dir.resolve()), plan=a.plan,
                             fast_protection=not a.full_pipeline)
        except ValueError as ex:
            print(f"error: {ex}", file=sys.stderr)
            return 1
        print()
        print(remedy.table(rep))
        print(f"\n结论 {rep['status']}：越限（硬/裕度）{rep['baseline']['hard']}/{rep['baseline']['margin']} → "
              f"{rep['final']['hard']}/{rep['final']['margin']}，采纳 {len(rep['acceptedMeasures'])} 项措施"
              f"{'（含一次设备变更，须设计确认）' if rep['requiresDesignChange'] else ''}；报告 {out / 'remedy-report.json'}")
        return 0 if rep["status"] != "INFEASIBLE" else 3
    if a.cmd == "modes":
        from . import binding, modes

        try:
            b = binding.load(a.case / pipeline.read_json(a.case / "case.json")["binding"])
        except binding.BindingError as ex:
            print(f"error: {ex}", file=sys.stderr)
            return 1
        rep = modes.enumerate_modes(b)
        print(modes.table(rep))
        print(f"\n{rep['combinations']} 个组合，合法 {rep['legal']} 个；声明但不合法 {len(rep['declaredIllegal'])} 个，"
              f"合法但未声明 {len(rep['legalUndeclared'])} 个")
        return 3 if rep["declaredIllegal"] else 0
    if a.cmd in ("repos", "fetch"):
        pl = pipeline.read_json(pipeline.ROOT / "pipeline.json")
        if a.cmd == "fetch":
            bad = [r for r in a.ref if "=" not in r]
            if bad:
                ap.error(f"--ref 须为 NAME=REF：{bad}")
            try:
                pipeline.fetch_repos(pl, a.repos_dir, dict(r.split("=", 1) for r in a.ref))
            except pipeline.PipelineError as ex:
                print(f"error: {ex}", file=sys.stderr)
                return 1
        pipeline.main_json(pipeline.resolve_repos(pl, a.repos_dir, strict=False))
        return 0
    out = a.out or Path("out") / a.case.name
    try:
        manifest = pipeline.run(a.case, a.repos_dir, out, strict_pins=a.strict_pins, engine=a.engine,
                                cross_check=None if a.no_cross_check else "__case__")
    except pipeline.PipelineError as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 1
    print(pipeline.summary_text(manifest, out))
    bad = [k for k, v in manifest["invariants"].items() if not v["ok"] and not v.get("expectedDivergence")]
    return 3 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

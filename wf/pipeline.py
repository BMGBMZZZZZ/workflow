"""Orchestrator: fsm-mg → perunit → fsm-mg (closed loop) → balance (el-banlance-mg) → front (front-mg).

每个阶段的产物按编号写入输出目录，run-manifest.json 记录各仓库提交号、输入文件哈希、工具版本、
阶段耗时与不变量核对结果，便于复算与追溯。
"""

from __future__ import annotations

import collections
import csv
import json
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import contingency, balance, binding, contracts, descriptor, feedback, front, fsm, modes, qsts, sections, solve, topology
from .util import read_json, sha256_file, write_json

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = ("fsm-mg",)  # my-project 只在用到 perunit 时必需，见 run()


class PipelineError(RuntimeError):
    pass


def git_sha(path: Path) -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True)
        return out.stdout.strip() or None
    except OSError:
        return None


def resolve_repos(pipeline: dict, repos_dir: Path, strict: bool) -> dict[str, dict]:
    out = {}
    for name, spec in pipeline["repos"].items():
        path = (Path(repos_dir) / name).resolve()
        present = path.is_dir()
        sha = git_sha(path) if present else None
        row = {"path": str(path), "present": present, "sha": sha, "pinned": spec["ref"],
               "matchesPin": sha == spec["ref"] if sha else None, "url": spec["url"]}
        if name in REQUIRED and not present:
            raise PipelineError(f"缺少必需仓库 {name}：{path}")
        if strict and present and sha != spec["ref"]:
            raise PipelineError(f"{name} 的提交 {sha} 与 pipeline.json 固定的 {spec['ref']} 不一致（--strict-pins）")
        out[name] = row
    return out


def _git(cwd: Path | None, *args: str) -> None:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise PipelineError(f"git {' '.join(args)} 失败：{proc.stderr.strip()[:1000]}")


def fetch_repos(pipeline: dict, repos_dir: Path, overrides: dict[str, str] | None = None) -> dict[str, str | None]:
    """Clone each repo into ``repos_dir/<name>`` if absent and check out its pinned commit (or an override).

    检出为分离头指针（detached HEAD）；目录里有未提交改动时 git 会拒绝切换，这里不强制覆盖。
    """
    overrides = overrides or {}
    unknown = set(overrides) - set(pipeline["repos"])
    if unknown:
        raise PipelineError(f"pipeline.json 里没有这些仓库：{sorted(unknown)}")
    out = {}
    for name, spec in pipeline["repos"].items():
        path = Path(repos_dir) / name
        if not (path / ".git").exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            _git(None, "clone", "--quiet", "--no-checkout", "--filter=blob:none", spec["url"], str(path))
        _git(path, "fetch", "--quiet", "origin", overrides.get(name) or spec["ref"])
        _git(path, "checkout", "--quiet", "--detach", "FETCH_HEAD")
        out[name] = git_sha(path)
    return out


def _external(cmd: list[str], repo: dict, inp: Path, outp: Path, **extra: Path) -> None:
    """Run an external stage. Placeholders: {repo} {in} {out} plus ``extra`` (e.g. {scenario})."""
    if not repo.get("present"):
        raise PipelineError(f"外部阶段需要仓库检出：{repo['path']}")
    fields = {"repo": repo["path"], "in": str(inp), "out": str(outp), **{k: str(v) for k, v in extra.items()}}
    args = [c.format(**fields) for c in cmd]
    proc = subprocess.run(args, capture_output=True, text=True)
    if proc.returncode != 0:
        raise PipelineError(f"外部阶段命令失败（{' '.join(args)}）：{proc.stderr.strip()[:2000]}")


def _compile_dispatch(repo: dict, case_file: Path, out: Path) -> dict:
    """调用 el-banlance-mg 的调度宿主：python -m elbalance compile <case> --out <dir>。"""
    if not repo["present"] or not (Path(repo["path"]) / "elbalance").is_dir():
        raise PipelineError(f"scenario.dispatchCase 需要 el-banlance-mg 检出（含 elbalance 包）：{repo['path']}")
    proc = subprocess.run([sys.executable, "-m", "elbalance", "compile", str(case_file), "--out", str(out)],
                          cwd=repo["path"], capture_output=True, text=True)
    if proc.returncode != 0:
        raise PipelineError(f"el-banlance-mg 编译调度算例失败：{proc.stderr.strip()[-1000:]}")
    return read_json(out / "dispatch.report.json")


def _dispatch_findings(report: dict, case: dict, seg_csv: Path) -> list[dict]:
    """调度宿主（el-banlance-mg）的处置结果和标志转成 findings。

    v0.2 起宿主会处置容量不足：并网时购电上限默认是硬约束，先动用孤岛备用 SOC，再按 fsm-mg 的负荷级别整组切负荷；
    孤网按 SOC_shed 和放电下限分级切负荷，条件恢复后复电。切负荷、动用备用 SOC 是处置结果而不是越限，
    但若不在这里列出，汇总会显示“无告警”，缺供电量和失网桥接裕度的下降只留在 05-dispatch 里。
    IMPORT_LIMIT_EXCEEDED、ISLAND_*_SHORT 在 v0.2 只在已无可切负荷组（或购电上限设为软约束）时出现，场景按越限功率回放。
    """
    out: list[dict] = []
    flags = set(report.get("flags") or [])
    tot = report.get("totals") or {}
    pol = case.get("policy") or {}
    hard = ((pol.get("pcc") or {}).get("importLimit") or "hard") == "hard"
    if "IMPORT_LIMIT_EXCEEDED" in flags:
        cap = (pol.get("pcc") or {}).get("maxImportMW")
        pmax, excess = None, 0.0
        if seg_csv.is_file() and cap is not None:
            with open(seg_csv, newline="", encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    if "IMPORT_LIMIT_EXCEEDED" in (r.get("flags") or "").split("|"):
                        g = float(r["gridMW"])
                        pmax = g if pmax is None else max(pmax, g)
                        excess += (g - float(cap)) * (float(r["endMin"]) - float(r["startMin"])) / 60.0
        detail = f"（最大 {pmax:.3f} MW，超限电量 {excess:.1f} MWh）" if pmax is not None else ""
        why = ("购电上限为硬约束，但备用 SOC 已放到下限、且已无可切负荷组（只剩不可切的组）" if hard
               else "policy.pcc.importLimit 为 soft，宿主只记录不处置")
        out.append({"severity": "warning", "code": "DISPATCH_IMPORT_LIMIT_EXCEEDED",
                    "message": f"调度宿主有 {tot.get('importLimitExceededHours', '?')} h 购电超过 policy.pcc.maxImportMW "
                               f"{cap} MW{detail}；{why}，场景按越限功率回放",
                    "hours": tot.get("importLimitExceededHours"), "limitMW": cap, "maxImportMW": pmax,
                    "excessMWh": excess if pmax is not None else None, "importLimit": "hard" if hard else "soft"})
    shed = float(tot.get("shedMWh") or 0.0)
    if shed > 1e-6:
        loads = tot.get("loads") or {}
        pct = {g: 100.0 * v["servedMWh"] / v["demandMWh"] for g, v in loads.items() if v.get("demandMWh")}
        acts = report.get("actions") or []
        n_shed = sum(1 for x in acts if x.get("kind") in ("SHED", "SOC_SHED"))
        n_rest = sum(1 for x in acts if x.get("kind") == "LOAD_RESTORE")
        served = tot.get("servedPct")
        out.append({"severity": "warning", "code": "DISPATCH_LOAD_SHED",
                    "message": f"调度宿主切负荷 {n_shed} 次、复电 {n_rest} 次：切除 {tot.get('shedHours', 0):g} h，缺供 {shed:.1f} MWh"
                               + (f"，供电率 {served:.3f}%" if served is not None else "")
                               + (f"（{'，'.join(f'{g} {v:.3f}%' for g, v in pct.items())}）" if pct else "")
                               + "；按 fsm-mg 负荷级别整组切除，缺额小于组负荷时切掉的电量多于缺额",
                    "shedMWh": shed, "shedHours": tot.get("shedHours"), "servedPct": served,
                    "servedPctByGroup": pct, "sheds": n_shed, "restores": n_rest})
    rs = (report.get("derived") or {}).get("reserve")
    if rs:   # el-banlance-mg v0.3：孤网给一二级负荷留储能备用
        acts = report.get("actions") or []
        n_res = sum(1 for x in acts if x.get("kind") == "SHED" and x.get("reason") == "reserve")
        loads = tot.get("loads") or {}

        def pct_of(gs):
            dem = sum(loads[g]["demandMWh"] for g in gs if g in loads)
            return 100.0 * sum(loads[g]["servedMWh"] for g in gs if g in loads) / dem if dem else None

        prot = [g for g in rs["protect"] if g in loads]
        rest = [g for g in loads if g not in rs["protect"]]
        p_prot, p_rest = pct_of(prot), pct_of(rest)
        how = {"peak": f"按保护组峰值 {rs['protectedMW']:.3f} MW", "loadMW": f"按给定 {rs['protectedMW']:g} MW",
               "forecast": f"按未来 {rs['hours']:g} h 保护组需求的积分（完全预测）"}.get(rs.get("basis"), str(rs.get("basis")))
        rng = rs.get("socRange")
        level = f"SOC {rng[0]:.4f}～{rng[1]:.4f}" if rng else f"SOC {rs['soc']:.4f}"
        msg = (f"孤网给 {'、'.join(rs['protect'])} 留 {rs['hours']:g} h 储能备用（{how}，备用点 {level}，"
               f"在 SOC {rs['levelSoc']:.4f} 之上）；非保护组复电门槛高出备用点 {rs['hysteresisSoc']:g}。")
        if rs.get("shedAtReserve", True):
            msg += f"放电到备用点切非保护组 {n_res} 次"
        else:
            msg += "只设复电门槛、备用点不切负荷（shedAtReserve = false），夜间备用守不住"
        if p_prot is not None and p_rest is not None:
            msg += f"；保护组供电率 {p_prot:.3f}%，其余 {p_rest:.3f}%"
        out.append({"severity": "info", "code": "DISPATCH_PROTECTED_RESERVE", "message": msg,
                    "reserve": rs, "reserveSheds": n_res, "protectedServedPct": p_prot, "otherServedPct": p_rest,
                    "restoreWithinStep": (report.get("derived") or {}).get("restoreWithinStep")})
    if "RESERVE_USED" in flags:
        res = (pol.get("storage") or {}).get("gridReserveSoc")
        soc = tot.get("minSoc")
        out.append({"severity": "info", "code": "DISPATCH_RESERVE_USED",
                    "message": f"购电达上限 {tot.get('importCapBindingHours', '?'):g} h，其中 {tot.get('reserveUsedHours', '?'):g} h "
                               f"动用孤岛备用 SOC（放到 gridReserveSoc {res} 以下）"
                               + (f"，全年最低 SOC {soc:.3f}" if soc is not None else "")
                               + "；这些时段若失网，储能可用于桥接的能量低于设计预留",
                    "hours": tot.get("reserveUsedHours"), "capBindingHours": tot.get("importCapBindingHours"),
                    "minSoc": soc, "reserveSoc": res})
    if "SOC_SHED_EDGE_UNACTED" in flags:
        out.append({"severity": "warning", "code": "DISPATCH_SOC_SHED_UNACTED",
                    "message": "孤网 SOC 降到 soc.shed 时没有自动切负荷（fsm-mg config.autoShedPermitted 未开）；"
                               "储能继续放电，到放电下限才切负荷，SOC_shed 预留的能量不起作用"})
    short = sorted(flags & {"ISLAND_POWER_SHORT", "ISLAND_ENERGY_SHORT"})
    if short:
        out.append({"severity": "warning", "code": "DISPATCH_ISLAND_SHORT",
                    "message": f"调度宿主孤网有 {tot.get('islandShortHours', '?')} h 标记 {', '.join(short)}（储能放电超额定或放空），"
                               f"且已无可切负荷组；场景按标记前的功率编译，fsm-mg 按自身规则失电或停算", "flags": short,
                    "hours": tot.get("islandShortHours")})
    return out


def _study_findings(qsts_report: dict | None, n1_report: dict | None) -> list[dict]:
    """全年逐段潮流（55）与 N-1（56）的越限转成 findings。

    处置闭环直接读 55/56；若不在这里汇总，run 的摘要和前端只看得到代表断面，全年越限和事故后越限会被漏看。
    N-1 越限按（方式, 元件, 物理量）合并成一条，取越限最重的事故；基态全年潮流已越限的元件注明，
    以便区分“事故引起”与“基态带入”。最重时刻是孤网失去储能、光伏有富余出力的（NO_PV_FREQUENCY_RESPONSE），
    注明结果是上界，并给出动态侧的风险和措施。"""
    out: list[dict] = []
    base = set()
    if qsts_report is not None:
        for x in qsts_report.get("violations") or []:
            base.add((x["topologyMode"], x["element"], x["quantity"]))
            out.append({"severity": "warning", "code": "QSTS_LIMIT_VIOLATION", "topologyMode": x["topologyMode"],
                        "element": x["element"], "quantity": x["quantity"], "worst": x["worst"], "limit": x["limit"],
                        "hours": x["hours"], "worstAtMin": x.get("worstAtMin"),
                        "message": f"全年逐段潮流（{x['topologyMode']}）{x['element']} {x['quantity']} 最重 {x['worst']:.4g}，"
                                   f"限值 {x['limit']:g}，越限 {x['hours']:g} h（t={x.get('worstAtMin')} min）"})
        nc = qsts_report.get("notConverged") or []
        if nc:
            out.append({"severity": "warning", "code": "QSTS_NOT_CONVERGED", "count": len(nc),
                        "message": f"全年逐段潮流有 {len(nc)} 个区间不收敛，见 55-network.qsts.json"})
    if n1_report is not None:
        grp: dict[tuple, list] = {}
        for x in n1_report.get("violations") or []:
            grp.setdefault((x["topologyMode"], x["element"], x["quantity"]), []).append(x)
        acts = {(o["topologyMode"], o["contingency"]): o.get("transferAction") for o in n1_report.get("outcomes") or []}
        for (mode, el, qty), xs in grp.items():
            w = max(xs, key=lambda x: abs(x["worst"] - x["limit"]) / (abs(x["limit"]) or 1.0))
            pre = (mode, el, qty) in base
            act = acts.get((mode, w["contingency"]))
            how = ""
            if act:
                ops = [f"合 {'、'.join(act['close'])}"] if act["close"] else []
                ops += [f"断 {'、'.join(act['open'])}"] if act["open"] else []
                how = f"，转供（{'，'.join(ops) or '按声明方式'}）后"
            bound = "NO_PV_FREQUENCY_RESPONSE" in (w.get("assumptionFlags") or [])
            f = {"severity": "warning", "code": "N1_LIMIT_VIOLATION", "topologyMode": mode, "element": el,
                 "quantity": qty, "worst": w["worst"], "limit": w["limit"], "worstContingency": w["contingency"],
                 "worstAtMin": w.get("worstAtMin"), "contingencies": sorted({x["contingency"] for x in xs}),
                 "baseCaseViolated": pre, "afterTransfer": act,
                 "message": f"N-1（{mode}）{len({x['contingency'] for x in xs})} 个事故后 {el} {qty} 越限，最重 "
                            f"{w['worst']:.4g}（{w['contingency']}{how}，t={w.get('worstAtMin')} min），限值 {w['limit']:g}"
                            + ("；基态全年潮流已越限" if pre else "")}
            if bound:
                f |= {"upperBound": True, "assumptionFlags": ["NO_PV_FREQUENCY_RESPONSE"],
                      "mitigation": ["储能跳闸联切光伏或快速限发", "按 N-1 配置储能容量（其余储能能吸收全部富余功率）"]}
                f["message"] += ("；孤网失去储能时光伏有富余出力，稳态未计光伏过频降功率（P-f droop），结果是上界。"
                                 "若剩余 PCS 的过载耐受时间（以厂家数据为准）短于光伏降功率时间，剩余 PCS 会过流脱扣、全岛失电；"
                                 "措施：储能跳闸联切光伏或快速限发，或按 N-1 配置储能容量")
            out.append(f)
        bad = [o for o in n1_report.get("outcomes") or [] if o.get("status") in ("COLLAPSE", "ERROR")]
        for o in bad:
            out.append({"severity": "warning", "code": "N1_COLLAPSE", "topologyMode": o["topologyMode"],
                        "contingency": o["contingency"],
                        "message": f"N-1（{o['topologyMode']}）{o['contingency']} 后 {o['status']}：{o.get('detail')}"})
        nc = n1_report.get("notConverged") or []
        if nc:
            out.append({"severity": "warning", "code": "N1_NOT_CONVERGED", "count": len(nc),
                        "message": f"N-1 有 {len(nc)} 个事故后状态不收敛，见 56-network.n1.json"})
    return out


def _dispatch_vs_ledger(report: dict, result: dict, tol: float = 1e-6) -> dict:
    """调度宿主的电量汇总与 fsm-mg 账本逐项比较（MWh）。v0.2 的报告另有实际供电和分组供电，一并核对。"""
    t, f = report["totals"], result["totals"]
    pairs = {
        "demandMWh": (t["demandMWh"], f["demandMWh"]),
        "renewableMWh": (t["renewableMWh"], f["pvMWh"] + f.get("windMWh", 0) + f.get("hydroMWh", 0)),
        "gridNetMWh": (t["gridImportMWh"] - t["gridExportMWh"], f["gridMWh"]),
        "storageDischargeMWh": (t["storageDischargeMWh"], f["storageDischargeMWh"]),
        "storageChargeMWh": (t["storageChargeMWh"], f["storageChargeMWh"]),
        "dieselMWh": (t["dieselMWh"], f["dieselMWh"]),
    }
    if "servedMWh" in t:
        pairs["servedMWh"] = (t["servedMWh"], f["servedMWh"])
        pairs["physicalENSMWh"] = (t["shedMWh"], f["physicalENSMWh"])
        for g, row in (t.get("loads") or {}).items():
            pairs[f"servedMWh[{g}]"] = (row["servedMWh"], (result.get("loadTotals") or {}).get(g, {}).get("servedMWh", float("nan")))
    rows = {k: {"host": a, "fsm": c, "diff": a - c, "ok": abs(a - c) <= tol} for k, (a, c) in pairs.items()}
    done = result["status"] == "completed" and abs(result["throughMin"] - report["horizon"]["hours"] * 60) < 1e-6
    return {"rows": rows, "completed": done, "ok": done and all(r["ok"] for r in rows.values())}


def _findings(report: dict, mi_missing: list, stale: list, fb_log: dict) -> list[dict]:
    f: list[dict] = []
    add = lambda sev, code, msg, **kw: f.append({"severity": sev, "code": code, "message": msg, **kw})  # noqa: E731
    for p in report["pf"]:
        if not p.get("converged"):
            add("error", "PF_NOT_CONVERGED", f"t={p['timeMin']:g} min（{p['mode']}）潮流未收敛：{p.get('error', '')[:200]}",
                timeMin=p["timeMin"], signature=p["signature"])
        for v in p.get("violations", []):
            add("warning", "PF_LIMIT_VIOLATION", f"t={p['timeMin']:g} min（{p['mode']}）{v['element']} {v['quantity']}="
                f"{v['value']:.4g}，限值 {v['limit']:.4g}", timeMin=p["timeMin"], signature=p["signature"])
        gap = (p.get("slack") or {}).get("gapMW")
        load = (p.get("injections") or {}).get("loadMW") or 0.0
        if gap is not None and load > 0 and abs(gap) > 0.01 * load:
            add("info", "LEDGER_LOSS_GAP", f"t={p['timeMin']:g} min（{p['mode']}）平衡源有功比 fsm-mg 账本多 {gap * 1000:.1f} kW"
                f"（负荷的 {100 * gap / load:.1f}%）：账本 lossMW 不含网络损耗", timeMin=p["timeMin"])
        cc = p.get("crossCheck") or {}
        if cc.get("maxAbsDvmPu") is not None and cc["maxAbsDvmPu"] > 1e-6:
            add("warning", "CROSS_CHECK_MISMATCH", f"t={p['timeMin']:g} min 潮流电压与 {cc['engine']} 相差 {cc['maxAbsDvmPu']:.2e} p.u.")
    by_bus: dict[str, dict[str, Any]] = collections.defaultdict(dict)
    for c in report["sc"]:
        for which, r in (c.get("results") or {}).items():
            if r.get("status") == "iec60909_not_applicable":
                # 有电动机时：IEC 60909 本身可把电动机阻抗计入戴维南阻抗，但求解器只认外网和同步机为馈入，同样算不了
                mot = (r.get("converterEstimate") or {}).get("motors")
                what = ("全功率变流器和异步电动机（求解器不把电动机计为馈入源）" if mot else "全功率变流器")
                add("warning", "SC_IEC60909_NOT_APPLICABLE",
                    f"{c['mode']} 断面（{c['hours']:.3f} h，在线源 {[i[1] + ':' + str(i[0]) for i in c.get('inventory') or []]}）"
                    f"只有{what}，IEC 60909 等效电压源法不适用（{which}），改用限流估算；须用厂家故障电流特性或 EMT 校核",
                    signature=c["signature"], case=which)
            elif r.get("status") == "error":
                add("error", "SC_ERROR", f"{c['mode']} 断面短路计算失败（{which}）：{r.get('error', '')[:200]}", signature=c["signature"])
            cc = r.get("crossCheck") or {}
            if cc.get("maxRelDiffIkss") is not None and cc["maxRelDiffIkss"] > 1e-6:
                add("warning", "CROSS_CHECK_MISMATCH", f"{c['mode']} 断面 Ik″ 与 {cc['engine']} 相对差 {cc['maxRelDiffIkss']:.2e}")
            if which == "max":
                # IEC 60909 可算的断面用计算值；只有变流器的孤网断面用限流估算，否则最弱的孤网断面会被漏掉。
                ok = r.get("status") == "ok"
                rows = r.get("buses") if ok else (r.get("converterEstimate") or {}).get("buses")
                for bus, row in (rows or {}).items():
                    v = row.get("ikssKA")
                    if v is None:
                        continue
                    slot = by_bus[bus]
                    if ok:
                        slot[c["mode"]] = max(slot.get(c["mode"], 0.0), v)
                    if v < slot.get(c["mode"] + "_min", (float("inf"),))[0]:
                        slot[c["mode"] + "_min"] = (v, ok)
    for bus, d in sorted(by_bus.items()):
        if "G" in d and "I_min" in d and d["I_min"][0] > 0:
            low, iec = d["I_min"]
            ratio = d["G"] / low
            if ratio >= 3:
                how = "" if iec else "（仅变流器断面，限流估算，非 IEC 60909）"
                add("warning", "ISLAND_FAULT_LEVEL_DROP", f"{bus}：Ik″max 并网 {d['G']:.3f} kA，孤网最低 {low:.3f} kA{how}，"
                    f"相差 {ratio:.1f} 倍；按并网方式整定的过流保护在孤网可能拒动", bus=bus, islandMinMethod=
                    "IEC 60909-0" if iec else "converter current-limit estimate")
    warn_pct = float(report.get("equipmentMarginWarnPct", 90.0))
    for e in report["equipment"]:
        if e["status"] == "violated":
            add("error", "EQUIPMENT_RATING_EXCEEDED", f"{e['bus']} Ik″max {e['maxIkssKA']:.3f} kA 超过 {e['ratingKA']} kA")
        elif e["status"] == "ok" and e["maxIkssKA"] >= warn_pct / 100 * e["ratingKA"]:
            add("warning", "EQUIPMENT_MARGIN_LOW", f"{e['bus']} Ik″max {e['maxIkssKA']:.3f} kA 已达额定开断 {e['ratingKA']} kA 的 "
                f"{100 * e['maxIkssKA'] / e['ratingKA']:.1f}%（提示门槛 {warn_pct:g}%）；上级短路容量增大或扩容并机后可能越限")
        # 峰值耐受（关合）与短时耐受：binding 给出 peakKA / thermalKA 时才有
        for key, code, what, val, lim in (("peak", "PEAK", "i_p", "maxIpKA", "ratedKA"),
                                          ("thermal", "THERMAL", "I_th", "maxIthKA", "allowedKA")):
            x = e.get(key)
            if not x or x.get(val) is None:
                continue
            tk = f"（T_k {x['tkS']:g} s，额定 {x['ratedKA']:g} kA/{x['ratedS']:g} s）" if key == "thermal" else ""
            if x["status"] == "violated":
                add("error", f"EQUIPMENT_{code}_EXCEEDED", f"{e['bus']} {what} {x[val]:.3f} kA 超过允许值 {x[lim]:.3f} kA{tk}")
            elif x[val] >= warn_pct / 100 * x[lim]:
                add("warning", f"EQUIPMENT_{code}_MARGIN_LOW", f"{e['bus']} {what} {x[val]:.3f} kA 已达允许值 {x[lim]:.3f} kA 的 "
                    f"{100 * x[val] / x[lim]:.1f}%{tk}（提示门槛 {warn_pct:g}%）")
    # 【v0.11】方式包络（全部合法方式 + N-1 后继方式）：对拍、失败和轨迹外方式给出的最大值
    env = report.get("modeEnvelope")
    if env:
        for m in env["modes"]:
            cc = m.get("crossCheck") or {}
            if cc.get("maxRelDiffIkss") is not None and cc["maxRelDiffIkss"] > 1e-6:
                add("warning", "CROSS_CHECK_MISMATCH", f"方式包络 {m['mode']} Ik″ 与 {cc['engine']} 相对差 {cc['maxRelDiffIkss']:.2e}")
            if m.get("status") == "error":
                add("error", "SC_ERROR", f"方式包络 {m['mode']} 短路计算失败：{(m.get('error') or '')[:200]}")
        off = [e for e in report["equipment"] if e.get("maxFrom") == "modes"
               and (e.get("coverage") or {}).get("sections", {}).get("maxIkssKA")]
        if off:
            w = max(off, key=lambda e: e["maxIkssKA"] / e["coverage"]["sections"]["maxIkssKA"])
            add("info", "EQUIPMENT_MODE_ENVELOPE",
                f"{len(off)} 处设备的最大 Ik″ 出自调度轨迹之外的方式（方式包络共 {env['counted']} 个开关组合）；相差最大的是 "
                f"{w['bus']}：{w['maxIkssKA']:.3f} kA（{w['atMode']}），轨迹断面最大 {w['coverage']['sections']['maxIkssKA']:.3f} kA",
                buses=[e["bus"] for e in off])
    for pr in report["protection"]:
        bad = [s for s in pr["sections"] if s["status"] == "insufficient"]
        if bad:
            w = min(bad, key=lambda s: s["kSen"])
            add("warning", "PROTECTION_SENSITIVITY_INSUFFICIENT",
                f"{pr['id']}（{pr['faultBus']}，动作值 {pr['pickupA']:g} A）在 {len(bad)} 个断面灵敏系数低于 {pr['kSenMin']}，"
                f"最低 {pr['worstKSen']:.2f}（{', '.join(sorted({s['mode'] for s in bad}))} 方式；{w['method']}）", id=pr["id"])
    # 【v8】不对称故障的保护复核：整定窗口无解、个别故障点无解（变流器电流无不动点）、计算失败
    for w in report.get("protectionAsym") or []:
        if w["status"] == "infeasible":
            sec = min((s for s in w["sections"] if s["status"] == "infeasible"),
                      key=lambda s: (s["hi"] or 0) - (s["lo"] or 0), default=None)
            neg = w.get("byNegative") or {}
            okc = [g["text"] for g in neg.values() if g["status"] == "ok" and g.get("meetsRequirement", True)]
            hint = ("；负序策略为“" + "”或“".join(okc) + "”时有解，需向厂家确认") if okc else (
                "；满足采购要求的各负序策略组合下均无解" if neg else "")
            add("warning", "PROTECTION_WINDOW_INFEASIBLE",
                f"{w['bay']} {w['formula']} {w['function']}：下限 {w['lo']:.4g} > 上限 {w['hi']:.4g} {w['unit']}"
                + (f"（{sec['basisLo']}；{sec['basisHi']}）" if sec else "") + hint, id=f"{w['relay']}|{w['formula']}")
    asym_rows = [r for r in report.get("sc") or [] if r.get("faultStudy")]
    uns = [u for r in asym_rows for u in (r["faultStudy"].get("unsolved") or [])]
    if uns:
        cnt = collections.Counter((u["sample"], u["fault"]) for u in uns)
        add("info", "FAULT_STUDY_UNSOLVED",
            f"不对称故障计算有 {len(uns)} 个故障点变流器电流无不动点（同 tr4 口径不计入极值）：" +
            "、".join(f"{s} {f} ×{n}" for (s, f), n in cnt.most_common(6)), samples=uns[:5])
    sweep_err = collections.defaultdict(lambda: [0, True, ""])
    for r in asym_rows:
        for lab, v in (r["faultStudy"].get("negativeSweep") or {}).items():
            if v.get("errors"):
                e = sweep_err[v.get("text", lab)]
                e[0] += len(v["errors"])
                e[1] = v.get("meetsRequirement", True)
                e[2] = e[2] or v["errors"][0]["error"]
    if sweep_err:
        add("warning" if any(v[1] for v in sweep_err.values()) else "info", "FAULT_STUDY_SWEEP_INCOMPLETE",
            "负序策略扫描有组合部分计算失败，这些组合下“有解”的窗口改记未知：" +
            "；".join(f"{t}{'' if ok else '（不满足采购要求）'} ×{n}" for t, (n, ok, _) in sweep_err.items()),
            samples=[{"combination": t, "meetsRequirement": ok, "error": e} for t, (n, ok, e) in list(sweep_err.items())[:5]])
    errs = [(r["signature"], r["faultStudy"]) for r in asym_rows
            if r["faultStudy"].get("status") == "error" or r["faultStudy"].get("errors")]
    if errs:
        add("error", "FAULT_STUDY_ERROR", f"{len(errs)} 个断面的不对称故障计算失败或部分失败",
            samples=[{"signature": s, "error": fs.get("error") or fs.get("errors", [])[:2]} for s, fs in errs[:5]])
    if mi_missing:
        cnt = collections.Counter(m["type"] for m in mi_missing)
        add("info", "SECTION_COVERAGE_GAP", f"fsm-mg modeIndex.missing 共 {len(mi_missing)} 项（{dict(cnt)}），这些断面未计算",
            samples=mi_missing[:5])
    if stale:
        add("warning", "ENERGIZED_BUSES_STALE", f"{len(stale)} 条记录的带电母线与其自身开关状态不符（帧间派生变化）", samples=stale[:5])
    if fb_log.get("skipped"):
        add("info", "FEEDBACK_SKIPPED", f"{len(fb_log['skipped'])} 个潮流代表点未回传 fsm-mg", samples=fb_log["skipped"][:5])
    f.sort(key=lambda x: {"error": 0, "warning": 1, "info": 2}[x["severity"]])  # 稳定排序：同级保持生成顺序
    return f


def run(case_dir: Path, repos_dir: Path, out_dir: Path, *, strict_pins: bool = False,
        engine: str | None = None, cross_check: str | None = "__case__",
        pipeline_file: Path | None = None) -> dict[str, Any]:
    t0 = time.time()
    timings: dict[str, float] = {}

    def lap(name: str, start: float) -> None:
        timings[name] = round(time.time() - start, 3)

    case_dir, out_dir = Path(case_dir).resolve(), Path(out_dir).resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    pipeline = read_json(pipeline_file or ROOT / "pipeline.json")
    case = read_json(case_dir / "case.json")
    try:
        contracts.require(case, "case.v1", str(case_dir / "case.json"))
        contracts.require(read_json(case_dir / case["binding"]), "network-binding.v1", str(case_dir / case["binding"]))
    except ValueError as ex:
        raise PipelineError(str(ex)) from None
    stages = {s["id"]: s for s in pipeline["stages"]}

    # ---- prepare ---------------------------------------------------------
    s = time.time()
    repos = resolve_repos(pipeline, repos_dir, strict_pins)
    src = case["scenario"]
    dispatch_report = None
    if "dispatchCase" in src:   # 由 el-banlance-mg 的调度宿主从源荷曲线编译出场景
        scen_path = case_dir / src["dispatchCase"]
        dispatch_report = _compile_dispatch(repos["el-banlance-mg"], scen_path, out_dir / "05-dispatch")
        scenario, stripped = descriptor.strip_network(read_json(out_dir / "05-dispatch" / "scenario.json"))
    else:
        scen_path = (Path(repos[src["repo"]]["path"]) / src["path"]) if "repo" in src else case_dir / src["path"]
        scenario, stripped = descriptor.strip_network(read_json(scen_path))
    write_json(out_dir / "10-scenario.source.json", scenario)
    b = binding.load(case_dir / case["binding"])
    if b.binding["islandId"] != scenario["islandId"]:
        raise PipelineError(f"绑定的 islandId {b.binding['islandId']} 与场景 {scenario['islandId']} 不一致")
    try:
        mapper = topology.Mapper(b, case.get("topologyWindows"))
    except binding.BindingError as ex:
        raise PipelineError(str(ex)) from None
    if b.binding.get("topology"):
        mode_rep = modes.enumerate_modes(b)
        write_json(out_dir / "32-network.modes.json", mode_rep)
        if mode_rep["declaredIllegal"]:
            raise PipelineError(f"绑定的方式表里有违反闭锁的方式：{mode_rep['declaredIllegal']}")
    gaps = mapper.frame_gaps(scenario)
    if gaps:
        raise PipelineError(f"topologyWindows 的起止时刻须落在场景帧上（网络描述只在帧上更新）：{gaps[:4]}")
    engine = engine or case.get("solver", {}).get("engine", "perunit")
    if cross_check == "__case__":
        cross_check = case.get("solver", {}).get("crossCheck")
    if "perunit" in (engine, cross_check) and not repos["my-project"]["present"]:
        raise PipelineError(f"求解或对拍用到 perunit，但缺少仓库 my-project：{repos['my-project']['path']}")
    lap("prepare", s)

    # ---- fsm pass 1：不带网络描述，取得开关实位与运行轨迹 -------------------------
    s = time.time()
    fsm_repo = Path(repos["fsm-mg"]["path"])
    r1 = fsm.replay(fsm_repo, scenario, out_dir / "20-fsm.pass1.scenario.json", out_dir / "20-fsm.pass1.result.json")
    lap("fsm.pass1", s)

    # ---- bind：签发网络描述并注入 ---------------------------------------------
    s = time.time()
    bound_scen, bind_log = descriptor.bind(b, scenario, r1, mapper)
    bind_log["strippedFromSource"] = stripped
    write_json(out_dir / "30-scenario.bound.json", bound_scen)
    lap("network.bind", s)

    # ---- fsm pass 2：带网络描述，得到 modeIndex ----------------------------------
    s = time.time()
    r2 = fsm.replay(fsm_repo, bound_scen, out_dir / "40-fsm.pass2.scenario.json", out_dir / "40-fsm.pass2.result.json")
    inv12 = fsm.compare_trajectories(r1, r2)
    stale = descriptor.stale_records(b, r2, mapper)
    bind_log["staleRecords"] = stale
    write_json(out_dir / "31-network.bind-log.json", bind_log)
    lap("fsm.pass2", s)

    # ---- solve：逐断面潮流与短路 ------------------------------------------------
    s = time.time()
    bs_ref = (scenario.get("config", {}).get("blackstart") or {}).get("storageId")
    points = [mapper.point(p) for p in sections.pf_points(r2, b.binding.get("representativePoints"))]
    cases = sections.sc_cases(r2)
    for c in cases:
        if c["actual"] is not None:
            c["actual"] = mapper.actual(c["actual"], c["mode"], c["firstMin"])
    # 【v9】短路断面的运行状态：remedy 的措施只改保护（binding shortCircuit.faultStudy）时，据此只重算不对称故障
    write_json(out_dir / "41-network.sc-cases.json", {
        "note": "短路断面的运行状态（wf/remedy.py 的保护类措施快速评估用；内部文件，无契约）",
        "cases": [{k: c.get(k) for k in ("signature", "mode", "hours", "occurrences", "firstMin", "eventDerived", "actual")}
                  for c in cases]})
    info = solve.engine_info(engine)
    label = f"{info['name']} {info['version']}" + (
        f" (my-project@{(repos['my-project']['sha'] or '?')[:7]})" if engine == "perunit" else "")
    solved = solve.solve_sections(b, points, cases, engine=engine, cross_check=cross_check,
                                  blackstart_ref=bs_ref, solver_label=label)
    lap("network.solve", s)

    # ---- qsts：全年逐段潮流（可选）-----------------------------------------------
    qsts_report = None
    if case.get("qsts", {}).get("enabled"):
        s = time.time()
        qsts_report, qsts_rows = qsts.run(b, r2, mapper, engine=engine, blackstart_ref=bs_ref,
                                          max_intervals=case["qsts"].get("maxIntervals"))
        qsts_report |= {"caseId": case["id"], "islandId": scenario["islandId"], "solver": label,
                        "limits": b.binding.get("limits")}
        write_json(out_dir / "55-network.qsts.json", qsts_report)
        qsts.write_csv(qsts_rows, out_dir / "55-network.qsts.csv")
        lap("network.qsts", s)

    # ---- n1：在各运行状态上叠加单一元件退出（可选）--------------------------------
    n1_report = None
    if case.get("n1", {}).get("enabled"):
        s = time.time()
        n1_report = contingency.run(b, r2, mapper, engine=engine, blackstart_ref=bs_ref,
                                    qsts_rows=qsts_rows if qsts_report is not None else None,
                                    qsts_report=qsts_report, config=case["n1"])
        n1_report |= {"caseId": case["id"], "islandId": scenario["islandId"], "solver": label}
        write_json(out_dir / "56-network.n1.json", n1_report)
        lap("network.n1", s)

    # ---- feedback + fsm pass 3：闭环 --------------------------------------------
    s = time.time()
    if case.get("feedback", True):
        fb_scen, fb_log = feedback.inject(bound_scen, solved["pf"])
    else:
        fb_scen, fb_log = bound_scen, {"attached": [], "added": [], "skipped": [], "disabled": True}
    write_json(out_dir / "60-scenario.feedback.json", fb_scen)
    r3 = fsm.replay(fsm_repo, fb_scen, out_dir / "70-fsm.pass3.scenario.json", out_dir / "70-fsm.pass3.result.json")
    inv13 = fsm.compare_trajectories(r1, r3)
    nonconv = any((p.get("feedback") or {}).get("status") in ("attached", "added") and not p.get("converged")
                  for p in solved["pf"])
    lap("fsm.pass3", s)

    report = {
        "schema": "network-report.v1", "caseId": case["id"], "islandId": scenario["islandId"],
        "engine": {**info, "label": label, "repo": "my-project", "repoSha": repos["my-project"]["sha"],
                   "crossCheck": cross_check},
        "network": {"file": str(b.network_file.relative_to(ROOT)) if b.network_file.is_relative_to(ROOT) else str(b.network_file),
                    "sha256": b.network_sha256, "keys": b.keys, "dataClass": b.binding["network"].get("dataClass")},
        "limits": b.binding.get("limits"),
        "coverage": {"pfGroups": len(r2["modeIndex"]["pf"]), "scGroups": len(r2["modeIndex"]["sc"]),
                     "pfPoints": len(points), "missing": dict(collections.Counter(m["type"] for m in r2["modeIndex"]["missing"])),
                     "staleRecords": len(stale)},
        "pf": solved["pf"], "sc": solved["sc"], "equipment": solved["equipment"], "protection": solved["protection"],
        **({"protectionAsym": solved["protectionAsym"]} if solved.get("protectionAsym") is not None else {}),
        "modeEnvelope": solved.get("modeEnvelope"),
        "equipmentMarginWarnPct": float(b.binding.get("shortCircuit", {}).get("marginWarnPct", 90.0)),
        "feedback": fb_log,
        "networkCompliance": r3.get("networkCompliance"),
    }
    extra = _study_findings(qsts_report, n1_report)
    if dispatch_report is not None:
        extra = _dispatch_findings(dispatch_report, read_json(scen_path),
                                   out_dir / "05-dispatch" / "dispatch.segments.csv") + extra
    report["findings"] = sorted(extra + _findings(report, r2["modeIndex"]["missing"], stale, fb_log),
                                key=lambda x: {"error": 0, "warning": 1, "info": 2}[x["severity"]])
    write_json(out_dir / "50-network.report.json", report)

    # ---- balance（el-banlance-mg 参考实现或外部命令）------------------------------
    s = time.time()
    st = stages["balance"]
    if st.get("external"):
        _external(st["external"], repos["el-banlance-mg"], out_dir / "70-fsm.pass3.result.json",
                  out_dir / "80-balance.report.json", scenario=out_dir / "60-scenario.feedback.json")
        bal = read_json(out_dir / "80-balance.report.json")
        try:  # 外部实现不合契约就在这里停下，不让前端阶段拿着残缺数据继续
            contracts.require(bal, "balance-report.v1", "el-banlance-mg 输出 80-balance.report.json")
        except ValueError as ex:
            raise PipelineError(str(ex)) from None
    else:
        bal = balance.account(r3, fb_scen, int(case.get("balance", {}).get("resolutionMin", 60)))
        write_json(out_dir / "80-balance.report.json", bal)
        balance.write_csv(bal, out_dir / "80-balance.hourly.csv")
    lap("balance", s)

    invariants = {
        "pass1_vs_pass2": {"ok": not inv12, "diffs": inv12,
                           "meaning": "注入网络描述不改变运行轨迹、转换与电量"},
        "pass1_vs_pass3": {"ok": not inv13, "diffs": inv13, "expectedDivergence": nonconv,
                           "meaning": "回传潮流结果不改变运行轨迹（回传未收敛点时 fsm-mg 按设计停算，属预期差异）"},
        "balance_rebinning": {"ok": all(c["ok"] for c in bal.get("checks", [])), "checks": bal.get("checks", [])},
    }
    if dispatch_report is not None:
        dv = _dispatch_vs_ledger(dispatch_report, r1)
        invariants["dispatch_vs_ledger"] = {"ok": dv["ok"], "rows": dv["rows"], "completed": dv["completed"],
                                            "meaning": "调度宿主的电量汇总与 fsm-mg 账本逐项一致，且回放跑完全程"}

    manifest = {
        "schema": "run-manifest.v1", "caseId": case["id"], "title": case.get("title"), "dataClass": case.get("dataClass"),
        "createdUnix": int(t0), "repos": repos, "workflowSha": git_sha(ROOT),
        "inputs": {"scenario": {"path": str(scen_path), "sha256": sha256_file(scen_path), "strippedNetworkDescriptors": stripped},
                   "binding": {"path": str(case_dir / case["binding"]), "sha256": sha256_file(case_dir / case["binding"])},
                   "network": {"path": str(b.network_file), "sha256": b.network_sha256}},
        "tools": {"python": platform.python_version(), "node": fsm.node_version(), "solver": info,
                  "crossCheck": solve.engine_info(cross_check) if cross_check else None},
        "fsm": {"pass1": {"status": r1["status"], "throughMin": r1["throughMin"], "exitCode": r1["_exitCode"]},
                "pass2": {"status": r2["status"], "throughMin": r2["throughMin"], "exitCode": r2["_exitCode"]},
                "pass3": {"status": r3["status"], "throughMin": r3["throughMin"], "exitCode": r3["_exitCode"],
                          "stop": r3.get("stop"), "networkCompliance": (r3.get("networkCompliance") or {}).get("status")}},
        "invariants": invariants, "timingsS": timings,
    }

    # ---- 契约校验：网络报告与平衡报告须在交给前端之前通过 --------------------------
    checked = {"50-network.report.json": "network-report.v1", "80-balance.report.json": "balance-report.v1"}
    if qsts_report is not None:
        checked["55-network.qsts.json"] = "qsts-report.v1"
    if n1_report is not None:
        checked["56-network.n1.json"] = "n1-report.v1"
    manifest["contracts"] = {f: {"schema": n, "errors": contracts.errors(read_json(out_dir / f), n)} for f, n in checked.items()}

    # ---- front（front-mg 参考实现或外部命令）-----------------------------------
    s = time.time()
    manifest["invariants"]["contracts"] = {"ok": all(not v["errors"] for v in manifest["contracts"].values()),
                                           "meaning": "各阶段交接物符合 contracts/*.schema.json"}
    bundle = front.bundle(case, manifest, r3, report, bal)
    write_json(out_dir / "90-front.bundle.json", bundle)
    manifest["contracts"]["90-front.bundle.json"] = {"schema": "front-bundle.v1",
                                                     "errors": contracts.errors(bundle, "front-bundle.v1")}
    for v in manifest["contracts"].values():
        v["ok"] = not v["errors"]
    manifest["invariants"]["contracts"]["ok"] = all(v["ok"] for v in manifest["contracts"].values())
    st = stages["front"]
    if st.get("external"):
        _external(st["external"], repos["front-mg"], out_dir / "90-front.bundle.json", out_dir,
                  network=out_dir / "50-network.report.json", balance=out_dir / "80-balance.report.json")
    else:
        front.write_html(bundle, out_dir / "90-front.index.html")
    lap("front", s)
    manifest["timingsS"] = timings
    manifest["outputs"] = sorted(p.name for p in out_dir.iterdir() if p.is_file())
    write_json(out_dir / "run-manifest.json", manifest)
    return manifest


def summary_text(manifest: dict, out_dir: Path) -> str:
    rep = read_json(Path(out_dir) / "50-network.report.json")
    bal = read_json(Path(out_dir) / "80-balance.report.json")
    lines = [f"case {manifest['caseId']}: fsm pass3 {manifest['fsm']['pass3']['status']} "
             f"(through {manifest['fsm']['pass3']['throughMin']} min), networkCompliance="
             f"{manifest['fsm']['pass3']['networkCompliance']}"]
    lines.append(f"sections: pf groups {rep['coverage']['pfGroups']} / points {rep['coverage']['pfPoints']}, "
                 f"sc groups {rep['coverage']['scGroups']}, missing {rep['coverage']['missing']}")
    for k, v in manifest["invariants"].items():
        lines.append(f"invariant {k}: {'ok' if v['ok'] else 'DIFF'}")
    k = bal["kpis"]
    lines.append(f"balance: served {k['servedMWh']:.3f} MWh, import {k['gridImportMWh']:.3f}, renewable {k['renewableMWh']:.3f}, "
                 f"diesel {k['dieselMWh']:.3f}, ENS {k['unservedMWh']:.3f}")
    sev = collections.Counter(f["severity"] for f in rep["findings"])
    lines.append(f"findings: {dict(sev)}")
    for f in rep["findings"]:
        if f["severity"] in ("error", "warning"):
            lines.append(f"  [{f['severity']}] {f['code']}: {f['message']}")
    return "\n".join(lines)


def main_json(obj: Any) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=1) + "\n")

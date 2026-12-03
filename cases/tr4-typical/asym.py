"""tr4-typical：纯离网方案的不对称故障保护复核与 tr4 对拍（v8，决定 1(a)）。

workflow 侧：``python -m wf run`` 的 out/<算例>/50-network.report.json 里 ``protectionAsym``（各短路断面的窗口及合并窗口，
wf/faults.py，perunit.fault_study）。对照两份 tr4 结果：

  (1) tr4 自己的 I01 单方式窗口：只读调用 tr4 mgflow/sc.py ``scan_mode``（I01，第二层全部样本）与 mgflow/protection.py
      ``windows_for_mode``。与 workflow 全部电源在线的断面同口径，逐项应当相等；
  (2) tr4 results/<S>/07_settings.csv 里含 I01 的保护区那一行：tr4 按保护区合并多个方式（例如 S2 的 I01、I05、I09），
      窗口比 I01 单方式更紧或相同；
  (3) 消弧线圈（小电阻）所在片的电容电流：workflow 全在线断面 base 样本 vs tr4 SeqNet base 样本的 ground_info。
另外汇总 workflow 的变流器负序策略正交扫描（negativeSweep，光伏 × 储能各选项组合）下各功能的有解、无解计数；
base 算例另做“跟网闭锁”检查：workflow 与 tr4 一样把变流器电流无不动点的故障点剔除（跟网单元锁相没有不动点），
这里把全部样本的跟网单元改为闭锁（电流 0）再算一遍、与原样本取并集重算窗口，看剔除这些点会不会改变结论。

输入：
    --source  tr4-typical 目录（BMGBMZZZZZ/cases 分支 claude/serene-franklin-cyl51a，projects/tr4-typical，只读）
    --runs    workflow 产物根目录（默认 out），其下 <算例>/50-network.report.json
    --cases   算例目录名，逗号分隔（默认全部纯离网算例）
    --out     输出目录：summary.json（全部对照数据）、summary.md（结论与逐项表）、tr4-<方案>-I01.json（tr4 单方式窗口缓存）
口径：
    功能只比 wf/faults.py 覆盖的 V-1、V-2、F-5、C-5、L35-7、F-6、GS-3、GS-4、BUS-1；
    “全部电源在线断面”取 workflow 断面里在线电源最多的那个（全部光伏、储能在线时与 tr4 I01 同口径）；
    相对差 = |wf − tr4| / max(|tr4|, 1e-9)，下限为 0 的项按绝对差；结论一致指同为有解或同为无解。
适用范围：纯离网方案 S2、S4、S6、S8（build_case.py 只给它们写 shortCircuit.faultStudy）。

    python cases/tr4-typical/asym.py --source ../cases/projects/tr4-typical --out cases/tr4-typical/asym
"""

from __future__ import annotations

import argparse
import copy
import csv
import json
import math
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DEFAULT_CASES = ("S2-base", "S2-stress", "S4-base", "S4-stress", "S6-base", "S6-stress", "S8-base", "S8-stress")
FUNCS = ("V-1", "V-2", "F-5", "C-5", "L35-7", "F-6", "GS-3", "GS-4", "BUS-1")
REL_TOL = 2e-3     # 相对差容差：tr4 迭代收敛容差 1e-5 p.u.（变流器电流）、故障导纳 1e6 p.u.，母联按 1e5 p.u. 导纳
ABS_TOL = 1e-4     # 下限为 0 附近的项（例如母联低电压元件，母联两侧并母线时残压为 0）按绝对差
STATUS = {"有解": "ok", "无解": "infeasible"}


def tr4_modules(src: Path):
    sys.path.insert(0, str(src))
    from mgflow import model as M  # noqa: E402
    from mgflow import modes as MD  # noqa: E402
    from mgflow import protection as PR  # noqa: E402
    from mgflow import sc as SC  # noqa: E402

    return M, MD, SC, PR


def tr4_mode_windows(src: Path, scheme: str, cache: Path) -> dict:
    """tr4 I01 单方式窗口（只读调用 tr4 代码）。方案级缓存：base、stress 的样本相同。"""
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    M, MD, SC, PR = tr4_modules(src)
    cfg = M.load_scheme(scheme)
    m = M.build(cfg)
    legal, _ = MD.enumerate_modes(m)
    rec = next(x for x in legal if x["id"] == "I01")
    t0 = time.time()
    scan = SC.scan_mode(m, rec["switches"], SC.theta_samples(cfg))
    win = PR.windows_for_mode(m, scan, {}, "island")
    out = {"scheme": scheme, "mode": "I01", "switches": rec["switches"], "seconds": round(time.time() - t0, 1),
           "nonconverged": int(scan["nonconv"]),
           "windows": [{k: (None if isinstance(v, float) and not math.isfinite(v) else v) for k, v in w.items()
                        if k in ("relay", "bay", "formula", "function", "lo", "hi", "feasible", "basis_lo", "basis_hi")}
                       for w in win if w["formula"] in FUNCS],
           "groundInfo": scan.get("ground_info") or {}}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out


def tr4_zone_windows(src: Path, scheme: str) -> dict:
    """07_settings.csv 里含 I01 的保护区窗口。"""
    out = {}
    with open(src / "results" / scheme / "07_settings.csv", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if r["formula"] in FUNCS and "I01" in r["modes"].split("、"):
                out[(r["relay"], r["formula"], r["function"])] = {
                    "lo": float(r["lo"]), "hi": float(r["hi"]), "status": STATUS.get(r["status"], r["status"]),
                    "modes": r["modes"], "basisHi": r["basis_hi"]}
    return out


def _rel(a, b) -> float | None:
    if a is None or b is None:
        return None
    if abs(b) < ABS_TOL and abs(a) < ABS_TOL:
        return 0.0
    return abs(a - b) / max(abs(b), 1e-9)


def _close(a, b) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) <= max(REL_TOL * abs(b), ABS_TOL)


def compare_case(src: Path, case: str, run_dir: Path, cache_dir: Path) -> dict:
    prov = json.loads((ROOT / "cases" / "tr4-typical" / case / "provenance.json").read_text(encoding="utf-8"))
    scheme = prov["scheme"]
    rep = json.loads((run_dir / case / "50-network.report.json").read_text(encoding="utf-8"))
    pa = rep.get("protectionAsym")
    if pa is None:
        raise SystemExit(f"{case}：运行结果没有 protectionAsym（算例未按 v8 重生成或未重跑）")
    sections = [r for r in rep["sc"] if (r.get("faultStudy") or {}).get("status") == "ok"]
    full = max(sections, key=lambda r: (len(r["faultStudy"].get("online") or []), r.get("hours") or 0.0))
    wf_full = {(w["relay"], w["formula"]): w for w in full["faultStudy"]["windows"]}
    tm = tr4_mode_windows(src, scheme, cache_dir / f"tr4-{scheme}-I01.json")
    tr4_mode = {(w["relay"], w["formula"]): w for w in tm["windows"]}
    zone = tr4_zone_windows(src, scheme)
    rows = []
    for w in pa:
        key = (w["relay"], w["formula"])
        f = wf_full.get(key)
        t = tr4_mode.get(key)
        z = next((v for (r, fo, fn), v in zone.items() if (r, fo) == key), None)
        t_status = None if t is None else ("ok" if t["feasible"] else "infeasible")
        row = {"relay": w["relay"], "bay": w["bay"], "formula": w["formula"], "function": w["function"], "unit": w["unit"],
               "wf": {"lo": w["lo"], "hi": w["hi"], "status": w["status"], "sections": len(w["sections"])},
               "byNegative": w.get("byNegative") or {},
               "wfFull": None if f is None else {"lo": f["lo"], "hi": f["hi"], "status": f["status"], "basisHi": f["basisHi"]},
               "tr4Mode": None if t is None else {"lo": t["lo"], "hi": t["hi"], "status": t_status, "basisHi": t["basis_hi"]},
               "tr4Zone": z}
        if f is not None and t is not None:
            row["fullVsMode"] = {"loRel": _rel(f["lo"], t["lo"]), "hiRel": _rel(f["hi"], t["hi"]),
                                 "equal": _close(f["lo"], t["lo"]) and _close(f["hi"], t["hi"]) and f["status"] == t_status}
        if z is not None:
            row["wfVsZone"] = {"sameStatus": w["status"] == z["status"],
                               "wfWider": (w["lo"] is not None and w["hi"] is not None
                                           and w["lo"] <= z["lo"] * (1 + REL_TOL) + ABS_TOL
                                           and w["hi"] >= z["hi"] * (1 - REL_TOL) - ABS_TOL)}
        rows.append(row)
    earth = {}
    for r in sections:
        for gid, e in (r["faultStudy"].get("earth") or {}).items():
            cur = earth.setdefault(gid, {"bus": e["bus"], "kind": e["kind"]})
            for k, v in e.items():
                if isinstance(v, dict):
                    if k.endswith("Min"):
                        cur[k] = v["value"] if k not in cur else min(cur[k], v["value"])
                    else:
                        cur[k] = v["value"] if k not in cur else max(cur[k], v["value"])
    base_ic = ((full["faultStudy"].get("bySample") or {}).get("earth") or {})
    earth_check = {gid: {"wf": (base_ic.get(gid) or {}).get("base", {}).get("icA"), "tr4": gi["ic_a"],
                         "rel": _rel((base_ic.get(gid) or {}).get("base", {}).get("icA"), gi["ic_a"])}
                   for gid, gi in (tm["groundInfo"] or {}).items()}
    labels = sorted({lab for x in rows for lab in x["byNegative"]})
    neg = {}
    for lab in labels:
        g = next(x["byNegative"][lab] for x in rows if lab in x["byNegative"])
        neg[lab] = {"text": g["text"], "meetsRequirement": g["meetsRequirement"],
                    "counts": {fo: {st: sum(1 for x in rows if x["formula"] == fo and (x["byNegative"].get(lab) or {}).get("status") == st)
                                    for st in ("ok", "infeasible", "unknown")} for fo in FUNCS if any(x["formula"] == fo for x in rows)},
                    "unsolved": sum((r["faultStudy"].get("negativeSweep") or {}).get(lab, {}).get("unsolved", 0) for r in sections),
                    "faults": sum((r["faultStudy"].get("negativeSweep") or {}).get(lab, {}).get("faults", 0) for r in sections)}
    # 全在线断面单独计数：合并各断面时，储能“抑制”的组合在负荷全切、光伏不在线的样本里负序网络没有通路（求解失败，记未知），
    # 会把别的断面的有解项也降成未知；全在线断面没有这个问题，与 tr4 I01 同口径，用来看策略本身的作用
    neg_full = {}
    for lab, ws in sorted((full["faultStudy"].get("windowsByNegative") or {}).items()):
        meta = (full["faultStudy"].get("negativeSweep") or {}).get(lab) or {}
        hi = {fo: [w["hi"] for w in ws if w["formula"] == fo and w["hi"] is not None] for fo in ("V-2", "BUS-1")}
        neg_full[lab] = {"text": meta.get("text"), "meetsRequirement": meta.get("meetsRequirement"),
                         "counts": {fo: {st: sum(1 for w in ws if w["formula"] == fo and w["status"] == st)
                                         for st in ("ok", "infeasible", "unknown")} for fo in FUNCS if any(w["formula"] == fo for w in ws)},
                         "hiRange": {fo: [min(v), max(v)] for fo, v in hi.items() if v},
                         "unsolved": meta.get("unsolved"), "faults": meta.get("faults"), "failed": bool(meta.get("errors"))}
    unsolved = sum(len(r["faultStudy"].get("unsolved") or []) for r in sections)
    faults = sum(r["faultStudy"].get("faults") or 0 for r in sections)
    return {"case": case, "scheme": scheme, "scenario": prov["scenario"], "rows": rows,
            "sections": [{"signature": r["signature"], "mode": r["mode"], "hours": r.get("hours"),
                          "online": r["faultStudy"].get("online"), "grounds": r["faultStudy"].get("grounds"),
                          "unsolved": len(r["faultStudy"].get("unsolved") or []), "faults": r["faultStudy"].get("faults")}
                         for r in sections],
            "fullSection": {"signature": full["signature"], "online": full["faultStudy"].get("online"), "hours": full.get("hours")},
            "tr4": {"modeSeconds": tm["seconds"], "nonconverged": tm["nonconverged"], "groundInfo": tm["groundInfo"]},
            "earth": earth, "earthVsTr4": earth_check, "negativeSweep": neg, "negativeSweepFull": neg_full,
            "unsolved": unsolved, "faults": faults,
            "counts": {fo: {st: sum(1 for x in rows if x["formula"] == fo and x["wf"]["status"] == st)
                            for st in ("ok", "infeasible", "unknown")} for fo in FUNCS if any(x["formula"] == fo for x in rows)},
            "agreement": {"fullVsMode": [sum(1 for x in rows if (x.get("fullVsMode") or {}).get("equal")),
                                         sum(1 for x in rows if "fullVsMode" in x)],
                          "statusVsZone": [sum(1 for x in rows if (x.get("wfVsZone") or {}).get("sameStatus")),
                                           sum(1 for x in rows if "wfVsZone" in x)]}}


def gfl_blocked_check(case: str) -> dict:
    """全部电源在线（绑定缺省开关位置）的断面：原样本 vs 原样本 ∪ 跟网单元闭锁的样本，比较窗口。"""
    sys.path.insert(0, str(ROOT))
    from wf import binding, faults  # noqa: E402
    from wf.descriptor import energized_buses  # noqa: E402

    b = binding.load(ROOT / "cases" / "tr4-typical" / case / "binding.json")
    spec = faults.spec_of(b)
    sw = [{"id": s, "closed": bool(b.net.switch.at[b.index("switch", v["switch"]), "closed"])} for s, v in b.switches.items()]
    act = {"switches": sw, "sources": [{"id": s, "online": True} for s in b.sources],
           "loads": [{"id": g, "served": True} for g in b.loads], "outages": {}}
    en, _ = energized_buses(b, act, "I")
    blk = copy.deepcopy(spec)
    for smp in blk["samples"]:
        smp["name"] += "#跟网闭锁"
        smp["converters"] = {k: (None if c and c["model"] == "gridFollowing" else c) for k, c in smp["converters"].items()}
    main = faults.study_section(b, spec, act, en, "I")
    other = faults.study_section(b, blk, act, en, "I")
    both = copy.deepcopy(main)
    for src, dst in ((other["relays"], both["relays"]), (other["buses"], both["buses"])):
        for name, rec in src.items():
            q = dst[name]["quantities"] if "quantities" in rec else dst[name]
            for k, v in (rec["quantities"] if "quantities" in rec else rec).items():
                cur = q.get(k)
                if cur is None or (v["value"] < cur["value"] if "Min" in k else v["value"] > cur["value"]):
                    q[k] = v
    w0 = {(w["relay"], w["formula"]): w for w in faults.windows_for_section(spec, main)}
    w1 = {(w["relay"], w["formula"]): w for w in faults.windows_for_section(spec, both)}
    flips = [f"{k[0]} {k[1]}" for k in w0 if w0[k]["status"] != w1[k]["status"]]
    rel = {"lo": 0.0, "hi": 0.0}
    for k in w0:
        for e in rel:
            a, c = w0[k][e], w1[k][e]
            if a is not None and c is not None and abs(a) > 1e-9:
                rel[e] = max(rel[e], abs(c - a) / abs(a))
    return {"unsolved": len(main["unsolved"]), "faults": main["faults"], "blockedUnsolved": len(other["unsolved"]),
            "changed": sum(1 for k in w0 if (w0[k]["lo"], w0[k]["hi"]) != (w1[k]["lo"], w1[k]["hi"])),
            "statusFlips": flips, "maxRelChange": rel}


def _f(x, n=4) -> str:
    return "—" if x is None else f"{x:.{n}g}"


def markdown(res: list[dict]) -> str:
    st = {"ok": "有解", "infeasible": "**无解**", "unknown": "未知", None: "—"}
    out = ["# 纯离网方案不对称故障保护复核与 tr4 对拍（v8）", "",
           "workflow：perunit.fault_study（wf/faults.py），tr4 第二层全部样本，窗口公式同 tr4 mgflow/protection.py。"
           "“全在线断面”是 workflow 在线电源最多的短路断面，与 tr4 I01 单方式窗口同口径；“合并”取 workflow 全部断面"
           "（下限取大、上限取小）；“tr4 区”是 07_settings.csv 含 I01 的保护区（可能合并了多个方式）。", ""]
    out += ["## 一致性", "", "| 算例 | 全在线断面 = tr4 I01 | 结论同 tr4 区 | 断面 | 无不动点的故障点 | tr4 不收敛点 | 电容电流 base：wf / tr4 A |",
            "|---|---|---|---|---|---|---|"]
    for r in res:
        a = r["agreement"]
        ic = "；".join(f"{g} {_f(e['wf'], 6)} / {_f(e['tr4'], 6)}" for g, e in r["earthVsTr4"].items()) or "—"
        out.append(f"| {r['case']} | {a['fullVsMode'][0]}/{a['fullVsMode'][1]} | {a['statusVsZone'][0]}/{a['statusVsZone'][1]} | "
                   f"{len(r['sections'])} | {r['unsolved']}/{r['faults']} | {r['tr4']['nonconverged']} | {ic} |")
    out += ["", "## 结论计数（workflow 合并窗口）", "", "| 算例 | " + " | ".join(FUNCS) + " |", "|---|" + "---|" * len(FUNCS)]
    for r in res:
        cells = []
        for fo in FUNCS:
            c = r["counts"].get(fo)
            cells.append("—" if c is None else f"{c['ok']} 有解 / {c['infeasible']} 无解" + (f" / {c['unknown']} 未知" if c["unknown"] else ""))
        out.append(f"| {r['case']} | " + " | ".join(cells) + " |")
    out += ["", "## 剔除无不动点故障点的影响（跟网闭锁检查，全部电源在线断面）", "",
            "全部样本的跟网单元改为闭锁（电流 0）后再算一遍，与原样本取并集重算窗口。闭锁样本本身也是新的运行点（故障穿越期间闭锁），"
            "所以没有剔除点的算例窗口也会变；变化是包络扩大的上界。", "",
            "| 算例 | 剔除的故障点 | 闭锁后无不动点 | 窗口变化的项 | 结论翻转 | 下限最大相对变化 | 上限最大相对变化 |", "|---|---|---|---|---|---|---|"]
    for r in res:
        g = r.get("gflBlocked")
        if g:
            out.append(f"| {r['case']} | {g['unsolved']}/{g['faults']} | {g['blockedUnsolved']} | {g['changed']} | "
                       f"{'、'.join(g['statusFlips']) or '无'} | {g['maxRelChange']['lo']:.2%} | {g['maxRelChange']['hi']:.2%} |")
    out += ["", "## 变流器负序策略正交扫描（有解 / 无解，合并各断面）", "",
            "全部样本的光伏逆变器、储能变流器负序模型分别换成各选项后重算；“✗要求”表示该组合不满足方案对采购的要求"
            "（储能 PCS 负序导纳必需），只用来说明该要求的作用。", "",
            "| 算例 | 组合 | " + " | ".join(FUNCS) + " | 无不动点 |", "|---|---|" + "---|" * len(FUNCS) + "---|"]
    for r in res:
        for lab, g in r["negativeSweep"].items():
            cells = []
            for fo in FUNCS:
                c = g["counts"].get(fo)
                cells.append("—" if c is None else f"{c['ok']} / {c['infeasible']}" + (f" / ?{c['unknown']}" if c["unknown"] else ""))
            out.append(f"| {r['case']} | {g['text']}{'' if g['meetsRequirement'] else '（✗要求）'} | " + " | ".join(cells)
                       + f" | {g['unsolved']}/{g['faults']} |")
    out += ["", "合并各断面时，“未知”（?）来自 F 点切除断面：负荷全切、样本里光伏不在线时，储能“抑制”使负序网络没有通路，"
            "准稳态模型无解（实际由变流器电压限幅决定，超出本模型）。策略本身的作用看下表的全在线断面。", "",
            "### 全在线断面（与 tr4 I01 同口径）", "",
            "| 算例 | 组合 | " + " | ".join(FUNCS) + " | V-2 上限 p.u. | BUS-1 上限 A | 无不动点 | 求解失败 |",
            "|---|---|" + "---|" * len(FUNCS) + "---|---|---|---|"]
    for r in res:
        for lab, g in r["negativeSweepFull"].items():
            cells = []
            for fo in FUNCS:
                c = g["counts"].get(fo)
                cells.append("—" if c is None else f"{c['ok']} / {c['infeasible']}" + (f" / ?{c['unknown']}" if c["unknown"] else ""))
            rng = lambda fo: "—" if fo not in g["hiRange"] else f"{_f(g['hiRange'][fo][0])}～{_f(g['hiRange'][fo][1])}"  # noqa: E731
            out.append(f"| {r['case']} | {g['text']}{'' if g['meetsRequirement'] else '（✗要求）'} | " + " | ".join(cells)
                       + f" | {rng('V-2')} | {rng('BUS-1')} | {g['unsolved']}/{g['faults']} | {'有' if g['failed'] else '无'} |")
    out += ["", "## 消弧线圈与小电阻接地（单相接地，各样本、各断面范围）", "",
            "| 算例 | 接地点 | 母线 | 方式 | 电容电流 I_C A | 线圈电流 I_L A | 残流 A |", "|---|---|---|---|---|---|---|"]
    for r in res:
        for gid, e in r["earth"].items():
            rng = lambda k: "—" if f"{k}Min" not in e else f"{e[k + 'Min']:.1f}～{e[k + 'Max']:.1f}"  # noqa: E731
            out.append(f"| {r['case']} | {gid} | {e['bus']} | {'消弧线圈' if e['kind'] == 'coil' else '小电阻'} | "
                       f"{rng('icA')} | {rng('ilA')} | {rng('iresA')} |")
    for r in res:
        if not r["case"].endswith("base"):
            continue
        out += ["", f"## {r['scheme']} 逐项（{r['case']}）", "",
                "| 保护 | 功能 | 单位 | wf 合并 [L, U] | 结论 | wf 全在线 [L, U] | tr4 I01 [L, U] | 相对差 L / U | tr4 区 [L, U]（方式） | tr4 区结论 |",
                "|---|---|---|---|---|---|---|---|---|---|"]
        for x in r["rows"]:
            w, f, t, z, d = x["wf"], x["wfFull"] or {}, x["tr4Mode"] or {}, x["tr4Zone"] or {}, x.get("fullVsMode") or {}
            out.append(f"| {x['bay']} | {x['formula']} | {x['unit']} | [{_f(w['lo'])}, {_f(w['hi'])}] | {st[w['status']]} | "
                       f"[{_f(f.get('lo'))}, {_f(f.get('hi'))}] | [{_f(t.get('lo'))}, {_f(t.get('hi'))}] | "
                       f"{_f(d.get('loRel'), 2)} / {_f(d.get('hiRel'), 2)} | "
                       f"[{_f(z.get('lo'))}, {_f(z.get('hi'))}]（{z.get('modes', '—')}） | {st.get(z.get('status'))} |")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--runs", type=Path, default=ROOT / "out")
    ap.add_argument("--cases", default=",".join(DEFAULT_CASES))
    ap.add_argument("--out", type=Path, default=HERE / "asym")
    a = ap.parse_args(argv)
    src = a.source.resolve()
    res = [compare_case(src, c, a.runs, a.out) for c in a.cases.split(",") if c]
    for r in res:
        if r["case"].endswith("base"):
            r["gflBlocked"] = gfl_blocked_check(r["case"])
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "summary.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (a.out / "summary.md").write_text(markdown(res), encoding="utf-8")
    print(json.dumps({r["case"]: r["agreement"] for r in res}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

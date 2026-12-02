"""workflow 产物与 tr4-typical 结果对拍。

输入：
    --source  tr4-typical 目录（重跑 tr4 自己的 G01 全年时序潮流，取逐时轨迹；读 results/ 下的入库结果）
    --case    由 build_case.py 生成的算例目录（读 provenance.json 得方案、场景、静态电容器档位）
    --run     workflow 产物目录（python -m wf run 的 out/<算例目录名>）
    --out     对拍结果目录：<id>.json（全部指标）、<id>.md（本算例小结）、<id>.tr4-hourly.csv（tr4 重跑的逐时表）
口径：
    能量层逐时比较负荷、光伏、储能、购电、SOC；网络层逐时比较最低/最高电压、最大负载率、网损、平衡节点有功；
    短路比较 workflow（IEC 60909-0 等效电压源法，perunit）与 tr4 第一层线性模型（06_fault_levels.csv 的 3ph_L1_*）；
    保护比较过流Ⅲ段在 G01 的灵敏系数（workflow 用 √3/2·I_k3min，tr4 用序网两相短路 2ph_L1_min）；
    方式比较“主回路开关”空间的合法集合（tr4 去掉接地开关后去重）；N-1 比较 tr4 拓扑后继表与 workflow 稳态结果。
适用范围：并网方案、全年 G01、无失网窗口的算例。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

SQ3 = math.sqrt(3)


def tr4_modules(src: Path):
    sys.path.insert(0, str(src))
    from mgflow import energy as EN  # noqa: E402
    from mgflow import model as M  # noqa: E402
    from mgflow import modes as MD  # noqa: E402
    from mgflow import qsts as Q  # noqa: E402

    return M, EN, MD, Q


def read_csv(p: Path) -> pd.DataFrame:
    return pd.read_csv(p, encoding="utf-8-sig")


def maxabs(a, b):
    d = np.abs(np.asarray(a, float) - np.asarray(b, float))
    if not len(d) or np.all(np.isnan(d)):
        return None, None
    i = int(np.nanargmax(d))
    return float(d[i]), i


def r(x, n=6):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), n)


# ---------------------------------------------------------------- tr4 rerun
def tr4_rerun(src: Path, scheme: str, scenario: str, cache: Path):
    M, EN, MD, Q = tr4_modules(src)
    cfg = M.load_scheme(scheme)
    m = M.build(cfg)
    legal, stats = MD.enumerate_modes(m)
    rec = next(x for x in legal if x["id"] == "G01")
    shapes = M.load_shapes()
    if cache.exists():
        df = pd.read_csv(cache)
        meta = json.loads(cache.with_suffix(".json").read_text(encoding="utf-8"))
    else:
        t0 = time.time()
        df, summ, il, _ = Q.run_mode(m, rec, scenario, shapes)
        en = EN.run(cfg, "grid", scenario, shapes)
        df["pv_avail_mw"] = en.pv_avail_mw.to_numpy()
        df["curtail_mw"] = en.curtail_mw.to_numpy()
        df.to_csv(cache, index=False)
        meta = {"summary": summ, "il": il, "seconds": round(time.time() - t0, 1)}
        cache.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str),
                                              encoding="utf-8")
    return cfg, m, legal, stats, df, meta


# ---------------------------------------------------------------- comparisons
def cmp_energy(df: pd.DataFrame, run: Path, cfg: dict) -> dict:
    seg = read_csv(run / "05-dispatch" / "dispatch.segments.csv")
    if len(seg) != len(df) or not np.allclose(seg.endMin - seg.startMin, 60.0):
        return {"status": "skipped", "detail": f"调度分段不是逐时 8760 段（{len(seg)} 段）"}
    e = float(cfg["ess_mwh"])
    out = {"hours": len(df)}
    pairs = {"load_mw": ("demandMW", "load_mw"), "pv_mw": ("renewableMW", "pv_mw"),
             "ess_mw": ("storageMW", "ess_mw"), "grid_mw": ("gridMW", "grid_mw")}
    for k, (wcol, tcol) in pairs.items():
        d, i = maxabs(seg[wcol], df[tcol])
        out[k] = {"maxAbsDiff": r(d, 9), "atHour": i, "hoursOver1e-6": int((np.abs(seg[wcol] - df[tcol]) > 1e-6).sum())}
    soc_w = seg.energyEndMWh / e
    d, i = maxabs(soc_w, df.soc)
    out["soc"] = {"maxAbsDiff": r(d, 9), "atHour": i, "hoursOver1e-6": int((np.abs(soc_w - df.soc) > 1e-6).sum())}
    bad = np.abs(seg.gridMW - df.grid_mw) > 1e-6
    out["firstDivergentHour"] = int(np.argmax(bad.to_numpy())) if bad.any() else None
    flags = seg["flags"].fillna("").astype(str)
    out["elbalanceFlags"] = {f: int((flags.str.contains(f)).sum()) for f in sorted({x for s in flags for x in s.split("|") if x})}
    if "state" in df:
        out["tr4States"] = df.state.value_counts().to_dict()
    tot = {"demandMWh": (seg.demandMW.sum(), df.load_mw.sum()),
           "importMWh": (seg.gridMW.clip(lower=0).sum(), df.grid_mw.clip(lower=0).sum()),
           "pvUsedMWh": (seg.renewableMW.sum(), df.pv_mw.sum()),
           "pvAvailMWh": (seg.renewableAvailableMW.sum(), df.pv_avail_mw.sum()),
           "socMin": (soc_w.min(), df.soc.min())}
    out["totals"] = {k: {"workflow": r(a, 4), "tr4": r(b, 4), "diff": r(a - b, 6)} for k, (a, b) in tot.items()}
    return out


def cmp_qsts(df: pd.DataFrame, run: Path, meta: dict, cap_static: dict) -> dict:
    q = read_csv(run / "55-network.qsts.csv")
    q["hour"] = (q.startMin // 60).astype(int)
    if ((q.endMin - 1e-9) // 60 != q.hour).any():
        return {"status": "skipped", "detail": "有跨小时的区间"}
    w = q.groupby("hour").agg(vmMin=("vmMin", "min"), vmMax=("vmMax", "max"), maxLoadingPct=("maxLoadingPct", "max"),
                              lossMW=("lossMW", "mean"), slackMW=("slackMW", "mean"))
    # 静态电容器档位与 tr4 逐时控制不一致的时刻单列
    same = np.ones(len(df), bool)
    for cid, step in cap_static.items():
        col = f"cap_{cid}"
        if col in df:
            same &= df[col].to_numpy() == step
    for c in [c for c in df.columns if c.startswith("tap_")]:
        same &= df[c].to_numpy() == 0
    # 能量层注入也一致的小时（S1 动用备用 SOC 后两边注入不同，网络对拍只看注入相同的时刻）
    seg = read_csv(run / "05-dispatch" / "dispatch.segments.csv")
    if len(seg) == len(df):
        inj = ((np.abs(seg.demandMW.to_numpy() - df.load_mw.to_numpy()) < 1e-6)
               & (np.abs(seg.renewableMW.to_numpy() - df.pv_mw.to_numpy()) < 1e-6)
               & (np.abs(seg.storageMW.to_numpy() - df.ess_mw.to_numpy()) < 1e-6))
        same &= inj
    out = {"hours": len(df), "controlStateMatchesStatic": int(same.sum()),
           "controlOrInjectionDiffers": int((~same).sum()),
           "firstControlDiffHours": [int(h) for h in np.where(~same)[0][:10]]}
    pairs = {"vmin": ("vmMin", "vmin"), "vmax": ("vmMax", "vmax"), "loadingMax": ("maxLoadingPct", "load_max"),
             "lossMW": ("lossMW", "loss"), "slackMW": ("slackMW", "p_slack")}
    for k, (wc, tc) in pairs.items():
        a, b = w[wc].reindex(range(len(df))).to_numpy(), df[tc].to_numpy()
        d_all, i_all = maxabs(a, b)
        d_same, i_same = maxabs(a[same], b[same]) if same.any() else (None, None)
        out[k] = {"maxAbsDiffAll": r(d_all, 9), "atHour": i_all,
                  "maxAbsDiffSameControl": r(d_same, 9),
                  "atHourSameControl": int(np.where(same)[0][i_same]) if i_same is not None else None}
    s = json.loads((run / "55-network.qsts.json").read_text(encoding="utf-8"))
    summ = meta["summary"]
    out["annual"] = {
        "lossMWh": {"workflow": r(s["lossMWh"], 2), "tr4Rerun": summ["loss_mwh"]},
        "vmin": {"workflow": [r(s["voltage"]["min"]["value"], 5), s["voltage"]["min"]["bus"], s["voltage"]["min"]["timeMin"] // 60],
                 "tr4Rerun": [summ["vmin_pu"], summ["vmin_bus"], summ["vmin_hour"]]},
        "vmax": {"workflow": [r(s["voltage"]["max"]["value"], 5), s["voltage"]["max"]["bus"], s["voltage"]["max"]["timeMin"] // 60],
                 "tr4Rerun": [summ["vmax_pu"], None, summ["vmax_hour"]]},
        "loadingMax": {"workflow": max(((k, v["value"]) for k, v in s["maxLoadingPct"].items()), key=lambda x: x[1]),
                       "tr4Rerun": [summ["loading_max_branch"], summ["loading_max_pct"]]},
        "violationHours": {"workflow": s["violationHours"], "tr4PreControl": summ["pre_control_violation_h"]},
        "nonConverged": {"workflow": s["coverage"]["notConverged"], "tr4": summ["nonconverged_h"]},
    }
    # 各支路最大电流
    wmax = s["maxBranchCurrentKA"].get("G01", {})
    rows = []
    for it in meta["il"]:
        key = ("trafo:" if it["role"] == "trafo" else "line:") + it["branch"]
        if key not in wmax:
            continue
        wa = 1000 * wmax[key]["kA"]
        rows.append({"branch": it["branch"], "workflowA": r(wa, 1), "workflowHour": wmax[key]["timeMin"] // 60,
                     "tr4RerunA": it["i_lmax_a"], "tr4Hour": it["hour"], "diffA": r(wa - it["i_lmax_a"], 2)})
    out["branchMaxCurrent"] = rows
    return out


def cmp_committed(src: Path, scheme: str, scenario: str, run: Path, meta: dict, cfg: dict) -> dict:
    """入库结果（results/<方案>/01_energy.json、03_qsts_summary.csv）与 tr4 重跑、workflow 的年度指标。

    01_energy 是能量层结果（网络闭环之前），03_qsts_summary 是网络闭环之后；两者分别对 workflow 的调度与潮流。"""
    en = json.loads((src / "results" / scheme / "01_energy.json").read_text(encoding="utf-8"))["result"][f"grid/{scenario}"]
    t = json.loads((run / "05-dispatch" / "dispatch.report.json").read_text(encoding="utf-8"))["totals"]
    seg = read_csv(run / "05-dispatch" / "dispatch.segments.csv")
    soc_min = float(seg.energyEndMWh.min()) / float(cfg["ess_mwh"])
    energy = {
        "demandMWh": {"committed": en["demand_mwh"], "workflow": r(t["demandMWh"], 1)},
        "importMWh": {"committed": en["import_mwh"], "workflow": r(t["gridImportMWh"], 1)},
        "pvUsedPct": {"committed": en["pv_used_pct"],
                      "workflow": r(100 * t["renewableMWh"] / t["renewableAvailableMWh"], 2)},
        "socMin": {"committed": en["soc_min"], "workflow": r(soc_min, 3)},
        "shedMWh": {"committed": en["shed_mwh"], "workflow": 0.0},  # el-banlance-mg 并网不减载
    }
    qs = read_csv(src / "results" / scheme / "03_qsts_summary.csv")
    row = qs[(qs["mode"] == "G01") & (qs["scenario"] == scenario)].iloc[0]
    summ = meta["summary"]
    s = json.loads((run / "55-network.qsts.json").read_text(encoding="utf-8"))
    wl = max(((k, v["value"]) for k, v in s["maxLoadingPct"].items()), key=lambda x: x[1])
    qsts = {
        "lossMWh": {"committed": float(row["loss_mwh"]), "tr4Rerun": summ["loss_mwh"], "workflow": r(s["lossMWh"], 1)},
        "vminPu": {"committed": float(row["vmin_pu"]), "tr4Rerun": summ["vmin_pu"], "workflow": r(s["voltage"]["min"]["value"], 5)},
        "vmaxPu": {"committed": float(row["vmax_pu"]), "tr4Rerun": summ["vmax_pu"], "workflow": r(s["voltage"]["max"]["value"], 5)},
        "loadingMaxPct": {"committed": float(row["loading_max_pct"]), "tr4Rerun": summ["loading_max_pct"], "workflow": r(wl[1], 2)},
        "loadingMaxBranch": {"committed": row["loading_max_branch"], "tr4Rerun": summ["loading_max_branch"],
                             "workflow": wl[0].split(":", 1)[1]},
        "netPvCutMWh": {"committed": float(row["net_pv_cut_mwh"]), "tr4Rerun": summ["net_pv_cut_mwh"], "workflow": None},
        "capOps": {"committed": int(row["cap_ops"]), "tr4Rerun": summ["cap_ops"], "workflow": None},
    }
    rerun_ok = all(v["committed"] == v["tr4Rerun"] for v in qsts.values())
    return {"energy": energy, "qsts": qsts, "tr4RerunEqualsCommitted": rerun_ok}


def cmp_sc(run: Path, src: Path, scheme: str) -> dict:
    rep = json.loads((run / "50-network.report.json").read_text(encoding="utf-8"))
    rows = [x for x in rep["sc"] if x.get("mode") == "G"]
    if not rows:
        return {"status": "skipped"}
    res = rows[0]["results"]
    fl = read_csv(src / "results" / scheme / "06_fault_levels.csv")
    fl = fl[fl["mode"] == "G01"].set_index("bus")
    out = []
    for bus, v in sorted(res["max"].get("buses", {}).items()):
        if bus not in fl.index:
            continue
        t = fl.loc[bus]
        wmax, wmin = v["ikssKA"], res["min"]["buses"][bus]["ikssKA"]
        out.append({"bus": bus, "wfMaxKA": r(wmax, 3), "tr4MaxKA": float(t["3ph_L1_max_ka"]),
                    "maxRel": r(wmax / float(t["3ph_L1_max_ka"]) - 1, 4),
                    "wfMinKA": r(wmin, 3), "tr4MinKA": float(t["3ph_L1_min_ka"]),
                    "minRel": r(wmin / float(t["3ph_L1_min_ka"]) - 1, 4),
                    "wfIpKA": r(v.get("ipKA"), 3), "tr4IpKA": float(t["ip_max_ka"])})
    conv = {w: (res[w].get("converterEstimate") or {}).get("sources") for w in ("max", "min")}
    cc = {w: res[w].get("crossCheck") for w in ("max", "min")}
    eq = [{"bus": e["bus"], "wfMaxIkssKA": r(e["maxIkssKA"], 3), "ratingKA": e["ratingKA"], "status": e["status"]}
          for e in rep["equipment"]]
    return {"buses": out, "converterEstimate": conv, "crossCheck": cc, "equipment": eq}


def cmp_protection(run: Path, src: Path, scheme: str) -> list:
    """workflow 过流Ⅲ段灵敏系数（G 断面）与 tr4 的 G01 所在保护区结论。

    tr4 的灵敏系数按保护安装处电流、全部方式取最小（basis_hi 里的“末端两相最小”）；这里另列按 tr4 G01
    母线两相最小电流折算的值，仅作参考：校核点有其它馈入时它会高估。"""
    rep = json.loads((run / "50-network.report.json").read_text(encoding="utf-8"))
    fl = read_csv(src / "results" / scheme / "06_fault_levels.csv")
    fl = fl[fl["mode"] == "G01"].set_index("bus")
    st = read_csv(src / "results" / scheme / "07_settings.csv")
    st = st[(st.function == "过流Ⅲ段") & st.modes.str.split("、").apply(lambda m: "G01" in m)]
    out = []
    for p in rep["protection"]:
        relay = p["id"].removesuffix("-OC3")
        sec = next((s for s in p["sections"] if s["mode"] == "G"), None)
        t2 = float(fl.loc[p["faultBus"], "2ph_L1_min_ka"]) if p["faultBus"] in fl.index else None
        row = st[st.relay == relay]
        out.append({"relay": relay, "faultBus": p["faultBus"], "branch": p.get("branch"), "pickupA": p["pickupA"],
                    "wfRelayIk3KA": r(sec.get("relayIk3MinKA"), 4) if sec else None,
                    "wfBusIk3KA": r(sec.get("busIk3MinKA"), 4) if sec else None,
                    "wfIk2KA": r(sec["ik2MinKA"], 4) if sec else None, "wfKSen": r(sec["kSen"], 3) if sec else None,
                    "wfMethod": sec["method"] if sec else None,
                    "tr4BusIk2G01KA": t2, "tr4BusKSenG01": r(1000 * t2 / p["pickupA"], 3) if t2 else None,
                    "tr4Status": row.iloc[0]["status"] if len(row) else None,
                    "tr4InfeasibleModes": (row.iloc[0]["infeasible_modes"] if len(row) and isinstance(row.iloc[0]["infeasible_modes"], str)
                                           else None),
                    "tr4BasisHi": row.iloc[0]["basis_hi"] if len(row) else None})
    return out


def cmp_modes(run: Path, src: Path, scheme: str) -> dict:
    wm = json.loads((run / "32-network.modes.json").read_text(encoding="utf-8"))
    sw = wm["switches"]
    w_legal = {tuple(int(x["switches"][s]) for s in sw): x for x in wm["rows"] if x["legal"]}
    w_illegal = {tuple(int(x["switches"][s]) for s in sw): x["violations"] for x in wm["rows"] if not x["legal"]}
    tm = read_csv(src / "results" / scheme / "02_modes.csv")
    t_main = {}
    for _, x in tm.iterrows():
        t_main.setdefault(tuple(int(x[s]) for s in sw), []).append(x["mode"])
    only_tr4 = [{"switches": dict(zip(sw, k)), "tr4Modes": v, "workflowViolations": w_illegal.get(k)}
                for k, v in t_main.items() if k not in w_legal]
    only_wf = [{"switches": dict(zip(sw, k)), "kind": w_legal[k]["kind"]} for k in w_legal if k not in t_main]
    return {"switches": sw, "workflowCombinations": wm["combinations"], "workflowLegal": wm["legal"],
            "tr4LegalWithGrounding": len(tm), "tr4MainDistinct": len(t_main),
            "common": len(set(w_legal) & set(t_main)), "onlyTr4": only_tr4, "onlyWorkflow": only_wf}


def cmp_n1(run: Path, src: Path, scheme: str) -> dict:
    n1 = json.loads((run / "56-network.n1.json").read_text(encoding="utf-8"))
    t = read_csv(src / "results" / scheme / "02_n1.csv")
    t = t[t["mode"] == "G01"]
    wf = {o["contingency"]: o for o in n1["outcomes"] if o["topologyMode"] == "G01"}
    rows = []
    for _, x in t.iterrows():
        el = x["outage"]
        key = next((k for k in (f"infeed:{el}", f"line:{el}", f"trafo:{el}") if k in wf), None)
        o = wf.get(key) if key else None
        rows.append({"outage": el, "tr4Successor": x["successor"], "tr4Transfer": x["transfer"], "tr4Result": x["result"],
                     "wfContingency": key, "wfStatus": o["status"] if o else "不在事故集",
                     "wfLostLoadMaxMW": r(o["lostLoadMaxMW"], 3) if o else None,
                     "wfWorst": [o["worstLoadingElement"], r(o["worstLoadingPct"], 1)] if o and o["worstLoadingPct"] else None,
                     "wfViolations": o["violations"] if o else None})
    extra = [{"contingency": k, "status": o["status"], "lostLoadMaxMW": r(o["lostLoadMaxMW"], 3),
              "curtailedMaxMW": r(o["curtailedMaxMW"], 3), "violations": o["violations"],
              "worst": [o["worstLoadingElement"], r(o["worstLoadingPct"], 1)] if o["worstLoadingPct"] else None}
             for k, o in wf.items() if k not in {x["wfContingency"] for x in rows}]
    lc = [{"branch": x["branch"], "normalA": r(1000 * x["normalMax"]["kA"], 1),
           "n1A": r(1000 * x["n1Max"]["kA"], 1) if x.get("n1Max") else None,
           "n1By": (x.get("n1Max") or {}).get("contingency"), "settingBasisA": r(1000 * x["settingBasisKA"], 1)}
          for x in n1["loadCurrent"]]
    il = read_csv(src / "results" / scheme / "03_ilmax.csv")
    il = il[il["mode"] == "G01"].set_index("branch")
    for x in lc:
        b = x["branch"].split(":")[1]
        if x["branch"].startswith("trafo:") and not x["branch"].endswith(":hv"):
            continue  # tr4 主变电流按高压侧
        if b in il.index:
            x["tr4IlMaxA"] = float(il.loc[b, "i_lmax_a"])
            x["tr4IlMaxScenario"] = il.loc[b, "scenario"]
            x["tr4IlMaxInclN1A"] = float(il.loc[b, "i_lmax_incl_n1_a"])
    return {"coverage": n1["coverage"], "vsTr4": rows, "workflowOnly": extra, "loadCurrent": lc,
            "violations": len(n1["violations"])}


# ---------------------------------------------------------------- report
def md(res: dict) -> str:
    L = [f"## {res['caseId']}（{res['scheme']}，{res['scenario']}）", ""]
    L.append(f"workflow 运行：{res['run']['fsm']}；不变量 {res['run']['invariants']}；tr4 重跑 G01 用时 {res['tr4RerunSeconds']} s。")
    L.append("")
    co = res["committed"]
    L += ["### 与入库结果（results/）对照", "",
          f"tr4 重跑与入库的潮流年度指标{'完全一致' if co['tr4RerunEqualsCommitted'] else '不一致，见下表'}。", "",
          "| 指标 | 入库 | tr4 重跑 | workflow |", "|---|---|---|---|"]
    for k, v in co["energy"].items():
        L.append(f"| 能量层 {k} | {v['committed']} | — | {v['workflow']} |")
    for k, v in co["qsts"].items():
        L.append(f"| 潮流 {k} | {v['committed']} | {v['tr4Rerun']} | {v['workflow']} |")
    L.append("")
    en = res["energy"]
    if en.get("status") != "skipped":
        L += ["### 能量层（逐时 8760 h）", "", "| 量 | 最大偏差 | 发生时刻 h | 偏差 >1e-6 的小时数 |", "|---|---|---|---|"]
        for k in ("load_mw", "pv_mw", "ess_mw", "grid_mw", "soc"):
            v = en[k]
            L.append(f"| {k} | {v['maxAbsDiff']} | {v['atHour']} | {v['hoursOver1e-6']} |")
        L += ["", "| 年合计 | workflow | tr4 | 差 |", "|---|---|---|---|"]
        for k, v in en["totals"].items():
            L.append(f"| {k} | {v['workflow']} | {v['tr4']} | {v['diff']} |")
        L += ["", f"el-banlance 标志：{en['elbalanceFlags'] or '无'}；tr4 状态计数：{en.get('tr4States')}；"
                  f"首个购电偏差小时：{en['firstDivergentHour']}", ""]
    q = res["qsts"]
    L += ["### 全年潮流（逐时）", "",
          f"控制状态与静态网络一致且能量层注入相同的小时：{q['controlStateMatchesStatic']}，其余：{q['controlOrInjectionDiffers']}"
          f"（前几个：{q['firstControlDiffHours']}）", "",
          "| 量 | 全年最大偏差 | 时刻 h | 控制与注入均一致时最大偏差 | 时刻 h |", "|---|---|---|---|---|"]
    for k in ("vmin", "vmax", "loadingMax", "lossMW", "slackMW"):
        v = q[k]
        L.append(f"| {k} | {v['maxAbsDiffAll']} | {v['atHour']} | {v['maxAbsDiffSameControl']} | {v['atHourSameControl']} |")
    L += ["", "| 年度指标 | workflow | tr4 重跑 |", "|---|---|---|"]
    for k, v in q["annual"].items():
        L.append(f"| {k} | {v['workflow']} | {v.get('tr4Rerun', v.get('tr4PreControl', v.get('tr4')))} |")
    L += ["", "| 支路 | workflow 最大电流 A | 时刻 h | tr4 重跑 A | 时刻 h | 差 A |", "|---|---|---|---|---|---|"]
    for x in q["branchMaxCurrent"]:
        L.append(f"| {x['branch']} | {x['workflowA']} | {x['workflowHour']} | {x['tr4RerunA']} | {x['tr4Hour']} | {x['diffA']} |")
    sc = res["sc"]
    L += ["", "### 三相短路（G01）", "", "| 母线 | wf max kA | tr4 max kA | 相对差 | wf min kA | tr4 min kA | 相对差 |",
          "|---|---|---|---|---|---|---|"]
    for x in sc["buses"]:
        L.append(f"| {x['bus']} | {x['wfMaxKA']} | {x['tr4MaxKA']} | {x['maxRel']} | {x['wfMinKA']} | {x['tr4MinKA']} | {x['minRel']} |")
    L += ["", f"perunit 与 pandapower 交叉校核：{sc['crossCheck']}", ""]
    L += ["### 保护灵敏度（过流Ⅲ段，G01）", "",
          "workflow 按保护所在支路流过的电流（branch）；tr4 结论取 G01 所在保护区、全部方式的最小值。"
          "“母线折算”列按 tr4 G01 母线两相最小电流除以定值，校核点有其它馈入时会高估，仅作参考。", "",
          "| 保护 | 支路 | 校核点 | 定值 A | wf 支路 I_k3 kA | wf 母线 I_k3 kA | wf K_sen | tr4 母线折算 K | tr4 结论（无解方式） | tr4 依据 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for x in res["protection"]:
        L.append(f"| {x['relay']} | {x['branch']} | {x['faultBus']} | {x['pickupA']} | {x['wfRelayIk3KA']} | {x['wfBusIk3KA']} | "
                 f"{x['wfKSen']} | {x['tr4BusKSenG01']} | {x['tr4Status']}" + (f"（{x['tr4InfeasibleModes']}）" if x['tr4InfeasibleModes'] else "")
                 + f" | {x['tr4BasisHi']} |")
    mo = res["modes"]
    L += ["", "### 运行方式", "", f"workflow：{mo['workflowCombinations']} 组合 → 合法 {mo['workflowLegal']}；"
          f"tr4：含接地开关合法 {mo['tr4LegalWithGrounding']}，主回路去重 {mo['tr4MainDistinct']}；共同 {mo['common']}。", ""]
    for x in mo["onlyTr4"]:
        L.append(f"- 仅 tr4 合法：{x['switches']}（tr4 {x['tr4Modes']}；workflow 判 {x['workflowViolations']}）")
    for x in mo["onlyWorkflow"]:
        L.append(f"- 仅 workflow 合法：{x['switches']}（{x['kind']}）")
    n1 = res["n1"]
    L += ["", "### N-1（G01）", "", f"workflow 覆盖：{n1['coverage']}；事故后越限 {n1['violations']} 条。", "",
          "| 退出元件 | tr4 后继 | tr4 操作 | tr4 结论 | workflow 事故 | workflow 结论 | 最大失负荷 MW | 最重元件 |",
          "|---|---|---|---|---|---|---|---|"]
    for x in n1["vsTr4"]:
        L.append(f"| {x['outage']} | {x['tr4Successor']} | {x['tr4Transfer']} | {x['tr4Result']} | {x['wfContingency']} | "
                 f"{x['wfStatus']} | {x['wfLostLoadMaxMW']} | {x['wfWorst']} |")
    L += ["", "| 支路 | 正常最大 A | N-1 最大 A | N-1 由 | 整定基础值 A（×K_ss） | tr4 I_L.max A（场景） | tr4 含 N-1 A |",
          "|---|---|---|---|---|---|---|"]
    for x in n1["loadCurrent"]:
        L.append(f"| {x['branch']} | {x['normalA']} | {x['n1A']} | {x['n1By']} | {x['settingBasisA']} | "
                 f"{x.get('tr4IlMaxA')}（{x.get('tr4IlMaxScenario')}） | {x.get('tr4IlMaxInclN1A')} |")
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--case", type=Path, required=True)
    ap.add_argument("--run", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    src = a.source.resolve()
    prov = json.loads((a.case / "provenance.json").read_text(encoding="utf-8"))
    case = json.loads((a.case / "case.json").read_text(encoding="utf-8"))
    scheme, scenario = prov["scheme"], prov["scenario"]
    a.out.mkdir(parents=True, exist_ok=True)
    cid = case["id"]
    cfg, m, legal, stats, df, meta = tr4_rerun(src, scheme, scenario, a.out / f"{cid}.tr4-hourly.csv")
    man = json.loads((a.run / "run-manifest.json").read_text(encoding="utf-8"))
    res = {
        "caseId": cid, "scheme": scheme, "scenario": scenario, "capSteps": prov.get("capSteps"),
        "source": prov["source"], "tr4RerunSeconds": meta.get("seconds"),
        "run": {"fsm": {k: v["status"] for k, v in man["fsm"].items()},
                "invariants": {k: v["ok"] for k, v in man["invariants"].items()}},
        "energy": cmp_energy(df, a.run, cfg),
        "qsts": cmp_qsts(df, a.run, meta, prov.get("capSteps") or {c["id"]: 0 for c in m.caps}),
        "sc": cmp_sc(a.run, src, scheme),
        "protection": cmp_protection(a.run, src, scheme),
        "modes": cmp_modes(a.run, src, scheme),
        "n1": cmp_n1(a.run, src, scheme),
        "committed": cmp_committed(src, scheme, scenario, a.run, meta, cfg),
    }
    (a.out / f"{cid}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    (a.out / f"{cid}.md").write_text(md(res), encoding="utf-8")
    print(md(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

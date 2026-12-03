"""workflow 产物与 tr4-typical 结果对拍。

输入：
    --source  tr4-typical 目录（重跑 tr4 自己的 G01 或 I01 全年时序潮流，取逐时轨迹；读 results/ 下的入库结果）
    --case    由 build_case.py 生成的算例目录（读 provenance.json 得方案、场景、静态电容器档位）
    --run     workflow 产物目录（python -m wf run 的 out/<算例目录名>）
    --out     对拍结果目录：<id>.json（全部指标）、<id>.md（本算例小结）、<id>.tr4-hourly.csv（tr4 重跑的逐时表）
口径：
    能量层逐时比较需求、实际供电、切负荷、光伏、储能、购电、SOC（调度分段先按小时汇总：功率取时间加权平均，
    能量取小时末值；v0.2 的切负荷、复电和 SOC 边界会把一个小时切成几段）；
    网络层逐时比较最低/最高电压、最大负载率、网损、平衡节点有功；
    短路比较 workflow（IEC 60909-0 等效电压源法，perunit）与 tr4 第一层线性模型（06_fault_levels.csv 的 3ph_L1_*）；
    保护比较过流Ⅲ段在 G01（全年孤网为 I01）的灵敏系数（workflow 用 √3/2·I_k3min，tr4 用序网两相短路 2ph_L1_min）；
    方式比较“主回路开关”空间的合法集合（tr4 去掉接地开关后去重）；N-1 比较 tr4 拓扑后继表与 workflow 稳态结果：
    转供后的开关位置逐位对照 tr4 后继方式（02_modes.csv），并列出 tr4 对后继方式做的全年潮流（03_qsts_summary.csv）
    的网络切负荷，与 workflow 转供后的最重负载率对照。
适用范围：并网方案的全年 G01（build_case.py --regime grid）或全年孤网 I01（--regime island），无失网窗口。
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
# 逐时“相等”的容差。调度宿主 v0.2 距储能能量边界留 1 Wh（EPS_MWH = 1e-6 MWh），充满、放空的小时功率因此差约 1e-6 MW，
# 不是口径差；功率取 1e-5 MW（10 W），SOC 取 1e-6。
TOL_MW = 1e-5
TOL_SOC = 1e-6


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
def mode_of(regime: str) -> tuple[str, str]:
    """(fsm-mg 运行状态, tr4 方式号)：全年并网 G / G01，全年孤网 I / I01。"""
    return ("I", "I01") if regime == "island" else ("G", "G01")


def tr4_rerun(src: Path, scheme: str, scenario: str, cache: Path, regime: str = "grid"):
    M, EN, MD, Q = tr4_modules(src)
    cfg = M.load_scheme(scheme)
    m = M.build(cfg)
    legal, stats = MD.enumerate_modes(m)
    rec = next(x for x in legal if x["id"] == mode_of(regime)[1])
    shapes = M.load_shapes()
    if cache.exists():
        df = pd.read_csv(cache)
        meta = json.loads(cache.with_suffix(".json").read_text(encoding="utf-8"))
    else:
        t0 = time.time()
        df, summ, il, _ = Q.run_mode(m, rec, scenario, shapes)
        en = EN.run(cfg, regime, scenario, shapes)
        df["pv_avail_mw"] = en.pv_avail_mw.to_numpy()
        df["curtail_mw"] = en.curtail_mw.to_numpy()
        df.to_csv(cache, index=False)
        meta = {"summary": summ, "il": il, "seconds": round(time.time() - t0, 1)}
        cache.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str),
                                              encoding="utf-8")
    return cfg, m, legal, stats, df, meta


# ---------------------------------------------------------------- comparisons
def hourly(run: Path, n: int) -> pd.DataFrame:
    """调度分段按小时汇总：功率取时间加权平均（MW），储能能量取小时末值（MWh）。分段不跨小时（主步长 60 min）。"""
    seg = read_csv(run / "05-dispatch" / "dispatch.segments.csv")
    h = (seg.startMin // 60).astype(int)
    if ((seg.endMin - 1e-9) // 60 != h).any():
        raise ValueError("调度分段跨小时，不能按小时汇总")
    w = (seg.endMin - seg.startMin) / 60.0
    cols = ["demandMW", "servedMW", "renewableAvailableMW", "renewableMW", "storageMW", "dieselMW", "gridMW"]
    out = pd.DataFrame({c: (seg[c] * w).groupby(h).sum() for c in cols}).reindex(range(n))
    out["energyEndMWh"] = seg.groupby(h).energyEndMWh.last().reindex(range(n))
    out["segments"] = seg.groupby(h).size().reindex(range(n)).fillna(0).astype(int)
    fl = seg["flags"].fillna("").astype(str)
    out["flags"] = fl.groupby(h).agg(lambda xs: "|".join(sorted({f for x in xs for f in x.split("|") if f}))).reindex(range(n))
    out["shedMW"] = out.demandMW - out.servedMW
    # 本小时内是否切过 F 点（二级及以上）、X 点（三级）的负荷组：对应 tr4 孤网的 I_SHED_L2、I_SHED_L3
    sg = seg["shedGroups"].fillna("").astype(str) if "shedGroups" in seg else pd.Series("", index=seg.index)
    for tag in ("F", "X"):
        out[f"shed{tag}"] = sg.str.contains(f"LOAD_{tag}").groupby(h).any().reindex(range(n)).fillna(False).astype(bool)
    return out


def cmp_energy(df: pd.DataFrame, run: Path, cfg: dict) -> dict:
    hr = hourly(run, len(df))
    e = float(cfg["ess_mwh"])
    out = {"hours": len(df), "segments": int(hr.segments.sum()), "hoursSplit": int((hr.segments > 1).sum())}
    tr4_demand = df.load_mw + df.shed_mw
    pairs = {"demand_mw": (hr.demandMW, tr4_demand), "load_mw": (hr.servedMW, df.load_mw), "shed_mw": (hr.shedMW, df.shed_mw),
             "pv_mw": (hr.renewableMW, df.pv_mw), "ess_mw": (hr.storageMW, df.ess_mw), "grid_mw": (hr.gridMW, df.grid_mw)}
    for k, (a, b) in pairs.items():
        d, i = maxabs(a, b)
        out[k] = {"maxAbsDiff": r(d, 9), "atHour": i, "hoursOverTol": int((np.abs(a - b) > TOL_MW).sum())}
    soc_w = hr.energyEndMWh / e
    d, i = maxabs(soc_w, df.soc)
    out["soc"] = {"maxAbsDiff": r(d, 9), "atHour": i, "hoursOverTol": int((np.abs(soc_w - df.soc) > TOL_SOC).sum())}
    out["tolerance"] = {"MW": TOL_MW, "soc": TOL_SOC}
    bad = ((np.abs(hr.gridMW - df.grid_mw) > TOL_MW) | (np.abs(hr.storageMW - df.ess_mw) > TOL_MW)
           | (np.abs(hr.servedMW - df.load_mw) > TOL_MW))
    out["firstDivergentHour"] = int(np.argmax(bad.to_numpy())) if bad.any() else None
    out["elbalanceFlags"] = {f: int(hr["flags"].str.split("|").apply(lambda xs: f in xs).sum())
                             for f in sorted({x for v in hr["flags"] for x in v.split("|") if x})}
    if "state" in df:
        out["tr4States"] = df.state.value_counts().to_dict()
    ws, ts = hr.shedMW.to_numpy() > 1e-6, df.shed_mw.to_numpy() > 1e-6
    out["shedHours"] = {"workflow": int(ws.sum()), "tr4": int(ts.sum()), "both": int((ws & ts).sum()),
                        "onlyWorkflow": int((ws & ~ts).sum()), "onlyTr4": int((~ws & ts).sum())}
    tot = {"demandMWh": (hr.demandMW.sum(), tr4_demand.sum()),
           "servedMWh": (hr.servedMW.sum(), df.load_mw.sum()),
           "shedMWh": (hr.shedMW.sum(), df.shed_mw.sum()),
           "importMWh": (hr.gridMW.clip(lower=0).sum(), df.grid_mw.clip(lower=0).sum()),
           "pvUsedMWh": (hr.renewableMW.sum(), df.pv_mw.sum()),
           "pvAvailMWh": (hr.renewableAvailableMW.sum(), df.pv_avail_mw.sum()),
           "socMin": (soc_w.min(), df.soc.min())}
    out["totals"] = {k: {"workflow": r(a, 4), "tr4": r(b, 4), "diff": r(a - b, 6)} for k, (a, b) in tot.items()}
    return out


def cmp_qsts(df: pd.DataFrame, run: Path, meta: dict, cap_static: dict, mode_id: str = "G01") -> dict:
    q = read_csv(run / "55-network.qsts.csv")
    q["hour"] = (q.startMin // 60).astype(int)
    if ((q.endMin - 1e-9) // 60 != q.hour).any():
        return {"status": "skipped", "detail": "有跨小时的区间"}
    if "maxBranchLoadingPct" in q:   # tr4 的 load_max 只计线路和主变；workflow 的 maxLoadingPct 还含开关间隔
        q["maxLoadingPct"] = q["maxBranchLoadingPct"]
    q["dur"] = q.endMin - q.startMin
    q["lossE"], q["slackE"] = q.lossMW * q.dur, q.slackMW * q.dur
    w = q.groupby("hour").agg(vmMin=("vmMin", "min"), vmMax=("vmMax", "max"), maxLoadingPct=("maxLoadingPct", "max"),
                              lossE=("lossE", "sum"), slackE=("slackE", "sum"), dur=("dur", "sum"))
    w["lossMW"], w["slackMW"] = w.lossE / w.dur, w.slackE / w.dur   # 一个小时被切成几段时按时长加权
    # 静态电容器档位与 tr4 逐时控制不一致的时刻单列
    same = np.ones(len(df), bool)
    for cid, step in cap_static.items():
        col = f"cap_{cid}"
        if col in df:
            same &= df[col].to_numpy() == step
    for c in [c for c in df.columns if c.startswith("tap_")]:
        same &= df[c].to_numpy() == 0
    # 能量层注入也一致、且整小时只有一段的小时（切负荷的整组与连续口径不同，网络对拍只看注入相同的时刻）
    hr = hourly(run, len(df))
    inj = ((np.abs(hr.servedMW.to_numpy() - df.load_mw.to_numpy()) < TOL_MW)
           & (np.abs(hr.renewableMW.to_numpy() - df.pv_mw.to_numpy()) < TOL_MW)
           & (np.abs(hr.storageMW.to_numpy() - df.ess_mw.to_numpy()) < TOL_MW)
           & (hr.segments.to_numpy() == 1))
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
        "loadingMax": {"workflow": max(((k, v["value"]) for k, v in s["maxLoadingPct"].items()
                                        if k.startswith(("line:", "trafo:"))), key=lambda x: x[1]),
                       "tr4Rerun": [summ["loading_max_branch"], summ["loading_max_pct"]]},
        "violationHours": {"workflow": s["violationHours"], "tr4PreControl": summ["pre_control_violation_h"]},
        "nonConverged": {"workflow": s["coverage"]["notConverged"], "tr4": summ["nonconverged_h"]},
    }
    # 各支路最大电流
    wmax = s["maxBranchCurrentKA"].get(mode_id, {})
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


def cmp_committed(src: Path, scheme: str, scenario: str, run: Path, meta: dict, cfg: dict, regime: str = "grid") -> dict:
    """入库结果（results/<方案>/01_energy.json、03_qsts_summary.csv）与 tr4 重跑、workflow 的年度指标。

    01_energy 是能量层结果（网络闭环之前），03_qsts_summary 是网络闭环之后；两者分别对 workflow 的调度与潮流。"""
    en = json.loads((src / "results" / scheme / "01_energy.json").read_text(encoding="utf-8"))["result"][f"{regime}/{scenario}"]
    rep = json.loads((run / "05-dispatch" / "dispatch.report.json").read_text(encoding="utf-8"))
    t = rep["totals"]
    hr = hourly(run, 8760)
    soc_min = float(hr.energyEndMWh.min()) / float(cfg["ess_mwh"])
    st = en.get("states_triggered") or {}
    energy = {
        "demandMWh": {"committed": en["demand_mwh"], "workflow": r(t["demandMWh"], 1)},
        "servedPct": {"committed": en["served_pct"], "workflow": r(t["servedPct"], 3)},
        "shedMWh": {"committed": en["shed_mwh"], "workflow": r(t["shedMWh"], 1)},
        "shedHours": {"committed": en["shed_hours"], "workflow": int((hr.shedMW > 1e-6).sum())},
        "importMWh": {"committed": en["import_mwh"], "workflow": r(t["gridImportMWh"], 1)},
        "pvUsedPct": {"committed": en["pv_used_pct"],
                      "workflow": r(100 * t["renewableMWh"] / t["renewableAvailableMWh"], 2)},
        "socMin": {"committed": en["soc_min"], "workflow": r(soc_min, 3)},
        "curtailedHours": {"committed": st.get("G_PV_CURTAIL" if regime == "grid" else "I_PV_CURTAIL", 0),
                           "workflow": int(hr["flags"].str.contains("CURTAILED").sum())},
    }
    if regime == "grid":
        # tr4：购电达上限时为 G_RESERVE_USED，仍不够切负荷时为 G_SHED（两者都是购电达上限的小时）
        energy["importCapHours"] = {"committed": st.get("G_RESERVE_USED", 0) + st.get("G_SHED", 0),
                                    "workflow": int(hr["flags"].str.contains("IMPORT_CAP_BINDING").sum())}
    else:
        # tr4 每小时一个状态：I_SHED_L2 切到二级（F 点），I_SHED_L3 只切三级（X 点）；workflow 按小时内任一分段计
        energy["shedHoursX"] = {"committed": st.get("I_SHED_L3", 0), "workflow": int((hr.shedX & ~hr.shedF).sum())}
        energy["shedHoursF"] = {"committed": st.get("I_SHED_L2", 0), "workflow": int(hr.shedF.sum())}
    for g, v in (t.get("loads") or {}).items():
        energy[f"servedPct[{g}]"] = {"committed": None, "workflow": r(100 * v["servedMWh"] / v["demandMWh"], 3)}
    acts = rep.get("actions") or []
    energy["sheds"] = {"committed": None, "workflow": sum(1 for x in acts if x["kind"] in ("SHED", "SOC_SHED"))}
    energy["restores"] = {"committed": None, "workflow": sum(1 for x in acts if x["kind"] == "LOAD_RESTORE")}
    qs = read_csv(src / "results" / scheme / "03_qsts_summary.csv")
    row = qs[(qs["mode"] == mode_of(regime)[1]) & (qs["scenario"] == scenario)].iloc[0]
    summ = meta["summary"]
    s = json.loads((run / "55-network.qsts.json").read_text(encoding="utf-8"))
    wl = max(((k, v["value"]) for k, v in s["maxLoadingPct"].items() if k.startswith(("line:", "trafo:"))), key=lambda x: x[1])
    qsts = {
        "lossMWh": {"committed": float(row["loss_mwh"]), "tr4Rerun": summ["loss_mwh"], "workflow": r(s["lossMWh"], 1)},
        "vminPu": {"committed": float(row["vmin_pu"]), "tr4Rerun": summ["vmin_pu"], "workflow": r(s["voltage"]["min"]["value"], 5)},
        "vmaxPu": {"committed": float(row["vmax_pu"]), "tr4Rerun": summ["vmax_pu"], "workflow": r(s["voltage"]["max"]["value"], 5)},
        "loadingMaxPct": {"committed": float(row["loading_max_pct"]), "tr4Rerun": summ["loading_max_pct"], "workflow": r(wl[1], 2)},
        "loadingMaxBranch": {"committed": row["loading_max_branch"], "tr4Rerun": summ["loading_max_branch"],
                             "workflow": wl[0].split(":", 1)[1]},
        "netShedMWh": {"committed": float(row["net_shed_mwh"]), "tr4Rerun": summ["net_shed_mwh"], "workflow": None},
        "netPvCutMWh": {"committed": float(row["net_pv_cut_mwh"]), "tr4Rerun": summ["net_pv_cut_mwh"], "workflow": None},
        "capOps": {"committed": int(row["cap_ops"]), "tr4Rerun": summ["cap_ops"], "workflow": None},
    }
    rerun_ok = all(v["committed"] == v["tr4Rerun"] for v in qsts.values())
    return {"energy": energy, "qsts": qsts, "tr4RerunEqualsCommitted": rerun_ok}


def cmp_sc(run: Path, src: Path, scheme: str, mode: str = "G", mode_id: str = "G01") -> dict:
    """三相短路：workflow 的 IEC 60909-0 结果（只有变流器的孤网断面 IEC 60909 不适用，取限流估算）与 tr4 第一层模型。"""
    rep = json.loads((run / "50-network.report.json").read_text(encoding="utf-8"))
    rows = [x for x in rep["sc"] if x.get("mode") == mode]
    if not rows:
        return {"status": "skipped"}
    # v5：短路断面按供电中的电动机再分；与 tr4 G01/I01（全部电源、电动机在线）对比时取电动机最多、最早出现的断面
    rows.sort(key=lambda x: (-len(x.get("motors") or []), x.get("firstMin") or 0))
    res = rows[0]["results"]
    fl = read_csv(src / "results" / scheme / "06_fault_levels.csv")
    fl = fl[fl["mode"] == mode_id].set_index("bus")

    def buses(which):
        x = res[which]
        if x.get("status") == "ok":
            return x.get("buses") or {}, "IEC 60909-0"
        return (x.get("converterEstimate") or {}).get("buses") or {}, f"{x.get('status')}：限流估算"

    bmax, how_max = buses("max")
    bmin, how_min = buses("min")
    out = []
    for bus, v in sorted(bmax.items()):
        if bus not in fl.index or bus not in bmin:
            continue
        t = fl.loc[bus]
        wmax, wmin = v["ikssKA"], bmin[bus]["ikssKA"]
        out.append({"bus": bus, "wfMaxKA": r(wmax, 3), "tr4MaxKA": float(t["3ph_L1_max_ka"]),
                    "maxRel": r(wmax / float(t["3ph_L1_max_ka"]) - 1, 4),
                    "wfMinKA": r(wmin, 3), "tr4MinKA": float(t["3ph_L1_min_ka"]),
                    "minRel": r(wmin / float(t["3ph_L1_min_ka"]) - 1, 4),
                    "wfIpKA": r(v.get("ipKA"), 3), "tr4IpKA": float(t["ip_max_ka"])})
    conv = {w: (res[w].get("converterEstimate") or {}).get("sources") for w in ("max", "min")}
    cc = {w: res[w].get("crossCheck") for w in ("max", "min")}
    # 【v6】设备校核加峰值耐受（i_p）和短时耐受（I_th）；tr4 06_equipment_check.csv 只有 I″k 与 i_p（方法 b：1.15κ，
    # κ 乘全部电流，含变流器），取全部方式、全部样本的最大值
    te = read_csv(src / "results" / scheme / "06_equipment_check.csv").set_index("bus")
    eq = []
    for e in rep["equipment"]:
        pk, th = e.get("peak") or {}, e.get("thermal") or {}
        row = {"bus": e["bus"], "wfMaxIkssKA": r(e["maxIkssKA"], 3), "ratingKA": e["ratingKA"], "status": e["status"],
               "method": "estimate" if (e.get("method") or "").startswith("estimate") else e.get("method"),
               "wfMaxIpKA": r(pk.get("maxIpKA"), 3), "peakKA": pk.get("ratedKA"), "peakStatus": pk.get("status"),
               "wfMaxIthKA": r(th.get("maxIthKA"), 3), "tkS": th.get("tkS"), "allowedIthKA": r(th.get("allowedKA"), 3),
               "thermalStatus": th.get("status")}
        # 【v7】决定 2(a)：最大值取轨迹断面与方式包络（全部合法方式 + N-1 后继方式）中的大者
        row |= {"maxFrom": e.get("maxFrom"), "atMode": e.get("atMode"),
                "sectionsMaxKA": r(((e.get("coverage") or {}).get("sections") or {}).get("maxIkssKA"), 3)}
        if e["bus"] in te.index:
            t_ik = float(te.loc[e["bus"], "ik_max_ka"])
            row |= {"tr4IkMaxKA": t_ik, "tr4IpMaxKA": float(te.loc[e["bus"], "ip_max_ka"]),
                    "relToTr4": r(e["maxIkssKA"] / t_ik - 1, 4) if e["maxIkssKA"] and t_ik else None}
        eq.append(row)
    return {"mode": mode_id, "method": {"max": how_max, "min": how_min}, "buses": out, "converterEstimate": conv,
            "motors": [m[1] for m in rows[0].get("motors") or []],
            "motorEstimate": (res["max"].get("converterEstimate") or {}).get("motors"),
            "crossCheck": cc, "equipment": eq}


def cmp_envelope(run: Path, src: Path, scheme: str) -> dict:
    """【v7】设备校核的方式包络与 tr4 逐方式对照（决定 2(a)）。

    tr4 ``06_fault_levels.csv`` 只给短路等值的代表方式（``02_modes.csv`` 的 ``sc_equivalent_to``：接地开关不同、
    主回路相同的方式三相短路相同）。workflow 包络里主回路开关位置与 tr4 某方式相同的组合，取该方式的代表方式，
    逐母线比较三相 I″k（tr4 第一层 ``3ph_L1_max_ka``；workflow 为 IEC 60909-0，孤网为限流估算）。"""
    rep_ = json.loads((run / "50-network.report.json").read_text(encoding="utf-8"))
    env = rep_.get("modeEnvelope")
    if not env or not env.get("modes"):
        return {"status": "skipped"}
    sw = list(env["modes"][0]["switches"])
    tm = read_csv(src / "results" / scheme / "02_modes.csv")
    fl = read_csv(src / "results" / scheme / "06_fault_levels.csv")
    t_by_key: dict[tuple, set] = {}
    for _, x in tm.iterrows():
        t_by_key.setdefault(tuple(int(x[k]) for k in sw), set()).add(x["sc_equivalent_to"])
    flm = {(x["mode"], x["bus"]): float(x["3ph_L1_max_ka"]) for _, x in fl.iterrows()}
    pairs, only_wf, seen = [], [], set()
    for m in env["modes"]:
        key = tuple(int(m["switches"][k]) for k in sw)
        seen.add(key)
        if m["status"] == "ok":
            buses, how = {k: v.get("ikssKA") for k, v in (m.get("buses") or {}).items()}, "IEC 60909-0"
        elif m["status"] == "iec60909_not_applicable":
            est = m.get("converterEstimate") or {}
            buses, how = {k: v.get("ikssKA") for k, v in (est.get("buses") or {}).items()}, "estimate"
        else:
            buses, how = {}, m["status"]
        if key not in t_by_key:
            only_wf.append({"mode": m["mode"], "kind": m["kind"], "violations": m["violations"], "method": how,
                            "maxIkssKA": r(max((v for v in buses.values() if v is not None), default=None), 3)})
            continue
        for tmode in sorted(t_by_key[key]):
            rel = [(bus, v, flm[(tmode, bus)]) for bus, v in buses.items()
                   if v is not None and flm.get((tmode, bus))]
            worst = max(rel, key=lambda x: abs(x[1] / x[2] - 1), default=None)
            pairs.append({"mode": m["mode"], "violations": m["violations"], "tr4Mode": tmode, "method": how,
                          "buses": len(rel),
                          "maxAbsRel": r(max((abs(v / t - 1) for _, v, t in rel), default=None), 4),
                          "worst": None if worst is None else {"bus": worst[0], "wfKA": r(worst[1], 3), "tr4KA": worst[2]}})
    only_tr4 = [{"switches": dict(zip(sw, k)), "tr4Modes": sorted(v)} for k, v in t_by_key.items() if k not in seen]
    return {"counted": env["counted"], "combinations": env["combinations"], "pairs": pairs,
            "onlyWorkflow": only_wf, "onlyTr4": only_tr4}


def cmp_protection(run: Path, src: Path, scheme: str, mode: str = "G", mode_id: str = "G01") -> list:
    """workflow 过流Ⅲ段灵敏系数（G 或 I 断面）与 tr4 的 G01（或 I01）所在保护区结论。

    tr4 的灵敏系数按保护安装处电流、全部方式取最小（basis_hi 里的“末端两相最小”）；这里另列按 tr4 该方式
    母线两相最小电流折算的值，仅作参考：校核点有其它馈入时它会高估。"""
    rep = json.loads((run / "50-network.report.json").read_text(encoding="utf-8"))
    fl = read_csv(src / "results" / scheme / "06_fault_levels.csv")
    fl = fl[fl["mode"] == mode_id].set_index("bus")
    st = read_csv(src / "results" / scheme / "07_settings.csv")
    st = st[(st.function == "过流Ⅲ段") & st.modes.str.split("、").apply(lambda m: mode_id in m)]
    out = []
    for p in rep["protection"]:
        relay = p["id"].removesuffix("-OC3")
        sec = next((s for s in p["sections"] if s["mode"] == mode), None)
        t2 = float(fl.loc[p["faultBus"], "2ph_L1_min_ka"]) if p["faultBus"] in fl.index else None
        row = st[st.relay == relay]
        out.append({"relay": relay, "faultBus": p["faultBus"], "branch": p.get("branch"), "pickupA": p["pickupA"],
                    "wfRelayIk3KA": r(sec.get("relayIk3MinKA"), 4) if sec else None,
                    "wfBusIk3KA": r(sec.get("busIk3MinKA"), 4) if sec else None,
                    "wfIk2KA": r(sec["ik2MinKA"], 4) if sec else None, "wfKSen": r(sec["kSen"], 3) if sec else None,
                    "wfMethod": sec["method"] if sec else None,
                    "tr4BusIk2KA": t2, "tr4BusKSen": r(1000 * t2 / p["pickupA"], 3) if t2 else None,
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


def _trafo_max_pct(o: dict, rated: dict) -> list | None:
    """转供后的主变最大负载率（%，按各侧电流与额定电流之比），以及所在主变。"""
    best = None
    for el, v in (o.get("branchMaxKA") or {}).items():
        if el.startswith("trafo:") and el in rated:
            pct = 100 * v["kA"] / rated[el]
            if best is None or pct > best[1]:
                best = [el.rsplit(":", 1)[0], r(pct, 1)]
    return best


def cmp_n1(run: Path, src: Path, scheme: str, mode_id: str = "G01", scenario: str = "base", case: Path | None = None) -> dict:
    """tr4 的开关类 N-1（02_n1.csv）与 workflow 的稳态 N-1。

    tr4 的“可转供”只看拓扑：后继方式能否给全部母线供电。workflow 按转供后的开关位置重算潮流，校核另一台主变、
    母联是否过载。这里逐位核对转供后的开关位置与 tr4 后继方式（02_modes.csv），并列出 tr4 对该后继方式
    单独做的全年潮流（03_qsts_summary.csv）给出的网络切负荷：tr4 判“可转供”的方式，长期运行时可能要切负荷。"""
    n1 = json.loads((run / "56-network.n1.json").read_text(encoding="utf-8"))
    sw = json.loads((run / "32-network.modes.json").read_text(encoding="utf-8"))["switches"]
    t = read_csv(src / "results" / scheme / "02_n1.csv")
    t = t[t["mode"] == mode_id]
    tm = read_csv(src / "results" / scheme / "02_modes.csv").set_index("mode")
    qs = read_csv(src / "results" / scheme / "03_qsts_summary.csv")
    qs = qs[qs["scenario"] == scenario].set_index("mode")
    wf = {o["contingency"]: o for o in n1["outcomes"] if o["topologyMode"] == mode_id}
    rated = {}
    if case is not None:
        import pandapower as pp

        net = pp.from_json(str(case / "network.json"))
        for _, tr in net.trafo.iterrows():
            for side in ("hv", "lv"):
                rated[f"trafo:{tr['name']}:{side}"] = tr["sn_mva"] / (math.sqrt(3) * tr[f"vn_{side}_kv"])
    rows = []
    for _, x in t.iterrows():
        el = x["outage"]
        key = next((k for k in (f"infeed:{el}", f"line:{el}", f"trafo:{el}", f"tie:{el}") if k in wf), None)
        o = wf.get(key) if key else None
        succ = x["successor"] if isinstance(x["successor"], str) else None
        act = (o or {}).get("transferAction")
        tsw = (o or {}).get("transferSwitches")
        match = None
        if succ and succ in tm.index and tsw:
            match = all(int(tm.loc[succ, k]) == int(bool(tsw[k])) for k in sw if k in tsw)
        q = qs.loc[succ] if succ and succ in qs.index else None
        rows.append({"outage": el, "tr4Successor": succ, "tr4Transfer": x["transfer"] if isinstance(x["transfer"], str) else None,
                     "tr4Result": x["result"], "wfContingency": key, "wfStatus": o["status"] if o else "不在事故集",
                     "wfTransfer": ({"close": act["close"], "open": act["open"], "by": act["by"]} if act else None),
                     "wfSwitchesMatchTr4Successor": match,
                     "wfLostLoadMaxMW": r(o["lostLoadMaxMW"], 3) if o else None,
                     "wfInterruptedLoadMaxMW": r(o.get("interruptedLoadMaxMW"), 3) if o else None,
                     "wfWorst": [o["worstLoadingElement"], r(o["worstLoadingPct"], 1)] if o and o["worstLoadingPct"] else None,
                     "wfShedGroups": (o or {}).get("shedGroups") or [],
                     "wfTrafoMaxPct": _trafo_max_pct(o, rated) if o and act else None,
                     "wfViolations": o["violations"] if o else None,
                     "tr4SuccessorQsts": None if q is None else {
                         "netShedMWh": float(q["net_shed_mwh"]), "netShedHours": int(q["net_shed_h"]),
                         "loadingMaxPct": float(q["loading_max_pct"]), "loadingMaxBranch": q["loading_max_branch"],
                         "nonConvergedHours": int(q["nonconverged_h"])}})
    extra = [{"contingency": k, "status": o["status"], "lostLoadMaxMW": r(o["lostLoadMaxMW"], 3),
              "curtailedMaxMW": r(o["curtailedMaxMW"], 3), "violations": o["violations"],
              "worst": [o["worstLoadingElement"], r(o["worstLoadingPct"], 1)] if o["worstLoadingPct"] else None}
             for k, o in wf.items() if k not in {x["wfContingency"] for x in rows}]
    lc = [{"branch": x["branch"], "normalA": r(1000 * x["normalMax"]["kA"], 1) if x.get("normalMax") else None,
           "n1A": r(1000 * x["n1Max"]["kA"], 1) if x.get("n1Max") else None,
           "n1By": (x.get("n1Max") or {}).get("contingency"), "settingBasisA": r(1000 * x["settingBasisKA"], 1)}
          for x in n1["loadCurrent"]]
    il = read_csv(src / "results" / scheme / "03_ilmax.csv")
    il = il[il["mode"] == mode_id].set_index("branch")
    for x in lc:
        b = x["branch"].split(":")[1]
        if x["branch"].startswith("trafo:") and not x["branch"].endswith(":hv"):
            continue  # tr4 主变电流按高压侧
        if b in il.index:
            x["tr4IlMaxA"] = float(il.loc[b, "i_lmax_a"])
            x["tr4IlMaxScenario"] = il.loc[b, "scenario"]
            x["tr4IlMaxInclN1A"] = float(il.loc[b, "i_lmax_incl_n1_a"])
    return {"mode": mode_id, "coverage": n1["coverage"], "vsTr4": rows, "workflowOnly": extra, "loadCurrent": lc,
            "violations": len(n1["violations"])}


# ---------------------------------------------------------------- report
def md(res: dict) -> str:
    mid = res["modeId"]
    L = [f"## {res['caseId']}（{res['scheme']}，{res['regime']}，{res['scenario']}）", ""]
    L.append(f"workflow 运行：{res['run']['fsm']}；不变量 {res['run']['invariants']}；tr4 重跑 {mid} 用时 {res['tr4RerunSeconds']} s。")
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
        L += ["### 能量层（逐时 8760 h）", "",
              f"调度分段 {en['segments']} 段，其中 {en['hoursSplit']} 个小时被切负荷、复电或 SOC 边界切成几段（按小时汇总后比较）。", "",
              f"| 量 | 最大偏差 | 发生时刻 h | 偏差超过容差的小时数（功率 {TOL_MW:g} MW，SOC {TOL_SOC:g}） |", "|---|---|---|---|"]
        for k in ("demand_mw", "load_mw", "shed_mw", "pv_mw", "ess_mw", "grid_mw", "soc"):
            v = en[k]
            L.append(f"| {k} | {v['maxAbsDiff']} | {v['atHour']} | {v['hoursOverTol']} |")
        L += ["", "| 年合计 | workflow | tr4 | 差 |", "|---|---|---|---|"]
        for k, v in en["totals"].items():
            L.append(f"| {k} | {v['workflow']} | {v['tr4']} | {v['diff']} |")
        sh = en["shedHours"]
        L += ["", f"切负荷小时：workflow {sh['workflow']}，tr4 {sh['tr4']}，同时切 {sh['both']}，仅 workflow {sh['onlyWorkflow']}，"
                  f"仅 tr4 {sh['onlyTr4']}。", "",
              f"el-banlance 标志（小时数）：{en['elbalanceFlags'] or '无'}；tr4 状态计数：{en.get('tr4States')}；"
              f"首个注入偏差小时：{en['firstDivergentHour']}", ""]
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
    L += ["", f"### 三相短路（{mid}）", ""]
    if sc.get("status") == "skipped":
        L += ["workflow 没有该运行状态的短路断面。", ""]
        sc = {"buses": [], "crossCheck": None}
    else:
        L += [f"workflow 方法：最大 {sc['method']['max']}；最小 {sc['method']['min']}。"
              f"断面内供电中的电动机：{'、'.join(sc.get('motors') or []) or '无'}（只进最大方式）。", ""]
    L += ["| 母线 | wf max kA | tr4 max kA | 相对差 | wf min kA | tr4 min kA | 相对差 | wf i_p kA | tr4 i_p kA |",
          "|---|---|---|---|---|---|---|---|---|"]
    for x in sc["buses"]:
        L.append(f"| {x['bus']} | {x['wfMaxKA']} | {x['tr4MaxKA']} | {x['maxRel']} | {x['wfMinKA']} | {x['tr4MinKA']} | {x['minRel']} "
                 f"| {x.get('wfIpKA')} | {x.get('tr4IpKA')} |")
    L += ["", "i_p：workflow 为 perunit 口径（方法 C，变流器部分不乘 κ；估算断面 √2·(Σk·I_r + Σκ_M·I″kM)），tr4 为方法 b"
          "（1.15κ ≤ 2.0，κ 乘全部电流）。", ""]
    L += [f"perunit 与 pandapower 交叉校核：{sc['crossCheck']}", ""]
    if sc.get("equipment"):
        L += ["#### 设备短路耐受（【v7】轨迹断面与方式包络取大；tr4 为全部方式）", "",
              "| 母线 | I″k kA（tr4） | 相对 tr4 | 轨迹断面 I″k | 最大值所在 | 开断 31.5 | i_p kA（tr4） | 峰值耐受 | T_k s | I_th kA | 允许 I_th | 短时耐受 | 方法 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for e in sc["equipment"]:
            where = e.get("atMode") if e.get("maxFrom") == "modes" else "轨迹断面"
            L.append(f"| {e['bus']} | {e['wfMaxIkssKA']}（{e.get('tr4IkMaxKA', '—')}） | {e.get('relToTr4', '—')} "
                     f"| {e.get('sectionsMaxKA', '—')} | {where} | {e['status']} "
                     f"| {e.get('wfMaxIpKA')}（{e.get('tr4IpMaxKA', '—')}） | {e.get('peakStatus')} | {e.get('tkS')} "
                     f"| {e.get('wfMaxIthKA')} | {e.get('allowedIthKA')} | {e.get('thermalStatus')} | {e.get('method')} |")
        L.append("")
    env = res.get("envelope") or {}
    if env.get("pairs"):
        L += ["#### 【v7】方式包络与 tr4 逐方式（最大方式三相 I″k）", "",
              f"workflow 包络 {env['counted']} 个开关组合（共 {env['combinations']}）；与 tr4 主回路开关位置相同的组合取 tr4 的短路等值方式比较。", "",
              "| workflow 组合 | 不合法项 | tr4 方式 | 方法 | 母线数 | 最大相对差 | 相差最大的母线：wf / tr4 kA |",
              "|---|---|---|---|---|---|---|"]
        for p in env["pairs"]:
            w = p.get("worst") or {}
            L.append(f"| {p['mode']} | {'、'.join(p['violations']) or '—'} | {p['tr4Mode']} | {p['method']} | {p['buses']} "
                     f"| {p['maxAbsRel']} | {w.get('bus', '—')}：{w.get('wfKA', '—')} / {w.get('tr4KA', '—')} |")
        L.append("")
        if env.get("onlyTr4"):
            L += ["只在 tr4 出现的主回路组合：" + "；".join(f"{x['tr4Modes']}" for x in env["onlyTr4"]), ""]
        L += [f"只在 workflow 包络出现的组合：{len(env.get('onlyWorkflow') or [])} 个（多为 tr4 不列的检修、空充方式）。", ""]
    L += [f"### 保护灵敏度（过流Ⅲ段，{mid}）", "",
          f"workflow 按保护所在支路流过的电流（branch）；tr4 结论取 {mid} 所在保护区、全部方式的最小值。"
          f"“母线折算”列按 tr4 {mid} 母线两相最小电流除以定值，校核点有其它馈入时会高估，仅作参考。", "",
          "| 保护 | 支路 | 校核点 | 定值 A | wf 支路 I_k3 kA | wf 母线 I_k3 kA | wf K_sen | tr4 母线折算 K | tr4 结论（无解方式） | tr4 依据 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for x in res["protection"]:
        L.append(f"| {x['relay']} | {x['branch']} | {x['faultBus']} | {x['pickupA']} | {x['wfRelayIk3KA']} | {x['wfBusIk3KA']} | "
                 f"{x['wfKSen']} | {x['tr4BusKSen']} | {x['tr4Status']}" + (f"（{x['tr4InfeasibleModes']}）" if x['tr4InfeasibleModes'] else "")
                 + f" | {x['tr4BasisHi']} |")
    mo = res["modes"]
    L += ["", "### 运行方式", "", f"workflow：{mo['workflowCombinations']} 组合 → 合法 {mo['workflowLegal']}；"
          f"tr4：含接地开关合法 {mo['tr4LegalWithGrounding']}，主回路去重 {mo['tr4MainDistinct']}；共同 {mo['common']}。", ""]
    for x in mo["onlyTr4"]:
        L.append(f"- 仅 tr4 合法：{x['switches']}（tr4 {x['tr4Modes']}；workflow 判 {x['workflowViolations']}）")
    for x in mo["onlyWorkflow"]:
        L.append(f"- 仅 workflow 合法：{x['switches']}（{x['kind']}）")
    n1 = res["n1"]
    L += ["", f"### N-1（{mid}）", "", f"workflow 覆盖：{n1['coverage']}；事故后越限 {n1['violations']} 条。", "",
          "| 退出元件 | tr4 后继 | tr4 操作 | tr4 结论 | tr4 后继方式全年潮流：网络切负荷 MWh / h，最重 % | workflow 事故 | "
          "workflow 结论 | 转供操作 | 备自投联切 | 开关位置同 tr4 后继 | 失负荷 MW（转供期间短时失电） | 转供后最重元件 % | "
          "转供后主变最大负载率 % |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for x in n1["vsTr4"]:
        q = x["tr4SuccessorQsts"]
        qtxt = f"{q['netShedMWh']:g} / {q['netShedHours']}，{q['loadingMaxBranch']} {q['loadingMaxPct']:g}" if q else "—"
        if q and q["nonConvergedHours"]:
            qtxt += f"（不收敛 {q['nonConvergedHours']} h）"
        act = x["wfTransfer"]
        atxt = "—" if not act else "，".join(([f"合 {'、'.join(act['close'])}"] if act["close"] else [])
                                            + ([f"断 {'、'.join(act['open'])}"] if act["open"] else [])) or "—"
        L.append(f"| {x['outage']} | {x['tr4Successor'] or '—'} | {x['tr4Transfer'] or '—'} | {x['tr4Result']} | {qtxt} | "
                 f"{x['wfContingency']} | {x['wfStatus']} | {atxt} | {'、'.join(x['wfShedGroups']) or '—'} | "
                 f"{x['wfSwitchesMatchTr4Successor']} | {x['wfLostLoadMaxMW']}（{x['wfInterruptedLoadMaxMW']}） | {x['wfWorst']} | "
                 f"{x['wfTrafoMaxPct'] or '—'} |")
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
    scheme, scenario, regime = prov["scheme"], prov["scenario"], prov.get("regime", "grid")
    mode, mid = mode_of(regime)
    a.out.mkdir(parents=True, exist_ok=True)
    cid = case["id"]
    cfg, m, legal, stats, df, meta = tr4_rerun(src, scheme, scenario, a.out / f"{cid}.tr4-hourly.csv", regime)
    man = json.loads((a.run / "run-manifest.json").read_text(encoding="utf-8"))
    res = {
        "caseId": cid, "scheme": scheme, "scenario": scenario, "regime": regime, "modeId": mid, "capSteps": prov.get("capSteps"),
        "source": prov["source"], "tr4RerunSeconds": meta.get("seconds"),
        "run": {"fsm": {k: v["status"] for k, v in man["fsm"].items()},
                "invariants": {k: v["ok"] for k, v in man["invariants"].items()}},
        "energy": cmp_energy(df, a.run, cfg),
        "qsts": cmp_qsts(df, a.run, meta, prov.get("capSteps") or {c["id"]: 0 for c in m.caps}, mid),
        "sc": cmp_sc(a.run, src, scheme, mode, mid),
        "protection": cmp_protection(a.run, src, scheme, mode, mid),
        "modes": cmp_modes(a.run, src, scheme),
        "envelope": cmp_envelope(a.run, src, scheme),
        "n1": cmp_n1(a.run, src, scheme, mid, scenario, a.case),
        "committed": cmp_committed(src, scheme, scenario, a.run, meta, cfg, regime),
    }
    (a.out / f"{cid}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    (a.out / f"{cid}.md").write_text(md(res), encoding="utf-8")
    print(md(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

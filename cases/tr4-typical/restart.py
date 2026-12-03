"""tr4-typical：备自投转供后电动机自启动快照，与 tr4 入库的保护定值对照。

场景（每个算例相同）：主变 T1 失去（开关 T1 断开）→ 备自投合 BC10 → 联切 binding ``shedOnTransfer`` 的负荷 →
VC1 失压时被低电压保护切除、转供后未投回。两种自启动组合：
  * ``M1``：失电段（L1）的电动机按堵转自启动，另一段的 M2 由 T2 照常供电（按运行功率）。这是 T1 失去的实际工况；
  * ``M1+M2``：两段电动机同时按堵转。T1 失去时 M2 不失电，所以这不是 T1 失去的工况，而是上界，对应全站电压骤降后
    成组再加速（例如上级故障切除慢），作为“最坏情况下还剩多少裕度”的参考。
快照由 ``tools/motor_restart.py`` 的 ``snapshot()`` 计算（同一转供后网络上的两次潮流：电动机运行、堵转），
本脚本只做批量与对照。

外网等值电势（并网方案）两种都算（``EMFS``），结果分列，另给两者取不利的包络（``envelope``）：
  * ``pre-event``：事故前方式下并网点保持设定电压求出 E，事故与自启动的数秒内不变。联切卸掉大量负荷后
    并网点电压升高（S1-stress 约 1.08 p.u.），电压偏乐观、电动机电流偏大；
  * ``setpoint``：E 取设定电压 1.0。转供前负荷电流在 Z_Q 上的压降已使并网点低于设定值，电压偏严、电流偏小。
  实际在两者之间（上级调压、事故时刻的光伏出力、事故前并网点的实际电压）。包络对电流类判据取两者的大值、
  对电压类判据取小值；复压闭锁过流按每种电势各自判，任一种启动即记为启动。纯离网方案只有理想参考源，只算一次。

对照的定值（tr4 ``results/<S>/07_settings.csv``，转供后方式所在保护区）：
  * 转供后方式：tr4 ``results/<S>/02_modes.csv`` 中 T1 = 0、BC10 = 1，其余主回路开关（binding 方式表里的开关）
    与起始方式（binding ``byFsmMode``）不同之处最少的一行，同样少时取编号小的。tr4 的方式规则 R3（无空充元件）
    要求 T1 失去后把只带 T1 的进线一并断开，所以 S1 对应 G09（TL1、T1 退出）、S3 对应 G31，不是“只断 T1”；
    快照的开关位置照这一行设置（``--open`` 为由 1 变 0 的主回路开关，``--close`` 为由 0 变 1 的）；
  * 保护与测量量（``RELAYS``）：BC10 取母联电流与 L1、L2 中较低的母线电压；T2L 取 T2 低压侧电流与 L2 电压；
    T2H 取 T2 高压侧电流与 H2 电压（复压的低电压元件 tr4 无解时按其注释改取低压侧 PT，即 L2）；
  * 电流元件：功能名含“过流”、不含“零序”“过负荷”的行，定值取 ``recommended``；无解（空）记为“未整定”；
  * 复压闭锁：低电压元件取同一保护“低电压元件”行的 ``recommended``。tr4 推荐值取下限 1.3×区末残压（约 0），
    非故障时永不开放；工程上常取上限 0.7 U_n（tr4 ``u_lv_block_pu``，行业惯例）。两种都判，结果分列。
    T2L 的复压在 tr4 中没有单列低电压元件，取 ``u_lv_block_pu``；
  * 电压型后备（孤网方案）：低电压元件定值与动作时间；负序过压对称的自启动不启动，不列；
  * 过负荷：信号，列出是否启动。
判定：堵转瞬间电流大于定值（复压闭锁的还要电压低于低电压定值）记为“启动”。自启动持续时间超过该元件的 t_s 即误动跳闸；
快照不给启动时间（取决于电动机与负载的转动惯量、负载转矩，算例没有），所以本脚本给出的是“会不会启动”，
是否跳闸须做动态（RMS）仿真或取电动机实测启动时间。

输入：--source tr4-typical 目录（读 results/<S>/02_modes.csv、07_settings.csv 与 schemes/base.json）；
      --cases 算例目录名（默认 S1–S4 的 base 与 stress）。
输出：--out 目录下 summary.json（快照要点与逐元件判定，含所用定值）、summary.md（表格）与
      snapshots/<算例>-<组合>.json（事故前电势或纯离网）与 <算例>-<组合>-setpoint.json（设定值电势），
      均为 ``snapshot()`` 原样输出。

    python cases/tr4-typical/restart.py --source ../cases/projects/tr4-typical --out cases/tr4-typical/restart
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DEFAULT_CASES = ("S1-base", "S1-stress", "S2-base", "S2-stress", "S3-base", "S3-stress", "S4-base", "S4-stress")
COMBOS = (("M1", ("M1",)), ("M1+M2", ("M1", "M2")))
LOST, TIE, CAP_OUT = "T1", "BC10", ("VC1",)
EMFS = ("pre-event", "setpoint")
# 保护 → (电流测点, 电压测点母线, 低电压元件无解时改取的母线)
RELAYS = {"BC10": ("switch:BC10", ("L1", "L2"), None),
          "T2L": ("trafo_lv:T2", ("L2",), None),
          "T2H": ("trafo_hv:T2", ("H2",), ("L2",))}
U_NEVER = 0.01  # tr4 推荐的低电压定值低于此值（下限取残压）时，另按 u_lv_block_pu 判一次
MODE_META = ("mode", "regime", "category", "pf_equivalent_to", "sc_equivalent_to")


def _tool():
    spec = importlib.util.spec_from_file_location("motor_restart", ROOT / "tools" / "motor_restart.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def _num(x) -> float | None:
    try:
        v = float(str(x).strip())
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def post_transfer_mode(modes: list[dict], base: str, main: list[str], lost: str = LOST,
                       tie: str = TIE) -> tuple[str, list[str], list[str]] | None:
    """tr4 方式表中 ``lost`` = 0、``tie`` = 1、其余主回路开关 ``main`` 与 ``base`` 不同处最少（同样少取编号小）的方式。

    返回 (方式名, 由 1 变 0 的开关, 由 0 变 1 的开关)；方式表里没有 ``base`` 或没有候选时返回 None。"""
    row = next((r for r in modes if r["mode"] == base), None)
    if row is None or lost not in row or tie not in row:
        return None
    cols = [k for k in main if k in row]
    cands = [r for r in modes if r.get(lost) == "0" and r.get(tie) == "1"]
    if not cands:
        return None
    best = min(cands, key=lambda r: (sum(r[k] != row[k] for k in cols if k not in (lost, tie)), r["mode"]))
    return (best["mode"], [k for k in cols if row[k] == "1" and best[k] == "0"],
            [k for k in cols if row[k] == "0" and best[k] == "1"])


def relay_elements(settings: list[dict], relay: str, mode: str, u_block: float) -> list[dict]:
    """``mode`` 所在保护区内 ``relay`` 的相间电流元件、电压型后备与过负荷，复压闭锁附带低电压定值。"""
    rows = [r for r in settings if r["relay"] == relay and mode in r["modes"].split("、")]
    uv = next((r for r in rows if "低电压元件" in r["function"]), None)
    out = []
    for r in rows:
        fn = r["function"]
        el = {"relay": relay, "function": fn, "tS": _num(r["t_s"]), "status": r["status"], "zone": r["zone"]}
        if "零序" in fn or "差" in fn or "负序" in fn or "低电压元件" in fn or "方向" in fn:
            continue
        if "低电压（电压型后备）" in fn:
            el |= {"kind": "uv", "setPu": _num(r["recommended"])}
        elif "过负荷" in fn:
            el |= {"kind": "overload", "setA": _num(r["recommended"])}
        elif "过流" in fn:
            el |= {"kind": "oc", "setA": _num(r["recommended"])}
            if "复压" in fn and "不带复压" not in fn:
                if uv is None:
                    el["block"] = {"setPu": u_block, "basis": "tr4 未单列低电压元件，取 u_lv_block_pu"}
                else:
                    u = _num(uv["recommended"])
                    el["block"] = {"setPu": u, "hiPu": _num(uv["hi"]), "status": uv["status"],
                                   "lowSide": "改取低压侧" in (uv["note"] or ""),
                                   "basis": f"tr4 低电压元件推荐值；上限 {uv['basis_hi']}"}
        else:
            continue
        out.append(el)
    return out


def judge(el: dict, i_a: float, u_pu: float, u_low_side: float | None, u_block: float) -> dict:
    """单个元件在堵转瞬间是否启动。复压闭锁给出按 tr4 推荐值与按 ``u_block`` 两种结果。"""
    r = dict(el)
    if el["kind"] == "uv":
        r["measuredPu"] = u_pu
        r["picksUp"] = None if el["setPu"] is None else u_pu < el["setPu"]
        return r
    r["measuredA"] = i_a
    if el["setA"] is None:
        r["picksUp"] = None
        return r
    over = i_a > el["setA"]
    blk = el.get("block")
    if blk is None:
        r["picksUp"] = over
        return r
    u = u_pu
    if blk.get("setPu") is None and blk.get("lowSide") and u_low_side is not None:
        u = u_low_side  # tr4：无解时改取低压侧 PT（上限 0.7 U_n）
    r["measuredPu"] = u
    u_tr4 = blk.get("setPu") if blk.get("setPu") is not None else blk.get("hiPu")
    r["picksUpTr4"] = None if u_tr4 is None else bool(over and u < u_tr4)
    r["picksUpAtBlock"] = bool(over and u < u_block)
    r["picksUp"] = r["picksUpAtBlock"] if (u_tr4 is None or u_tr4 < U_NEVER) else r["picksUpTr4"]
    return r


def measure(snap: dict, point: str) -> float | None:
    """堵转瞬间测点电流（A）。"""
    lr = snap["locked"]
    kind, name = point.split(":", 1)
    if kind == "switch":
        v = lr["switches"].get(point)
    else:
        t = lr["trafos"].get(name) or {}
        v = t.get("iLvKA" if kind == "trafo_lv" else "iHvKA")
    return None if v is None else 1000.0 * float(v)


def _record(snap: dict, case: str, sid: str, tag: str, emf: str | None, base: str, post: str, open_sw: list[str],
            close_sw: list[str], settings: list[dict], u_block: float) -> dict:
    run, lr = snap["running"], snap["locked"]
    grid = next(iter((snap.get("grid") or {}).values()), {})
    rec = {"case": case, "scheme": sid, "combo": tag, "sourceEmf": emf, "emfPu": grid.get("emfPu"),
           "baseMode": base, "postMode": post, "open": open_sw, "close": close_sw, "hour": snap["hour"],
           "shed": snap["shed"], "converged": bool(run.get("converged") and lr.get("converged"))}
    if not rec["converged"]:
        return rec
    cc = [x.get("crossCheck", {}).get("maxAbsDvmPu") for x in (run, lr)]
    rec |= {"runningMinPu": run["minVmPu"], "runningMinBus": run["minBus"], "lockedMinPu": lr["minVmPu"],
            "lockedMinBus": lr["minBus"], "motorPu": lr["motorTerminalPu"], "verdict": lr["verdict"],
            "t2RunningPct": run["trafos"].get("T2", {}).get("loadingPct"),
            "t2LockedPct": lr["trafos"].get("T2", {}).get("loadingPct"),
            "crossCheckMaxDvmPu": max((c for c in cc if c is not None), default=None),
            "island": lr.get("island")}
    els = []
    for relay, (point, ubus, low) in RELAYS.items():
        i_a = measure(snap, point)
        u = min(lr["vmPu"][n] for n in ubus if n in lr["vmPu"])
        u_low = min(lr["vmPu"][n] for n in low if n in lr["vmPu"]) if low else None
        for el in relay_elements(settings, relay, post, u_block):
            els.append(judge(el, i_a if i_a is not None else 0.0, u, u_low, u_block))
    rec["elements"] = els
    rec["picksUp"] = [f"{e['relay']} {e['function']}" for e in els if e.get("picksUp")]
    return rec


def envelope(rows: list[dict]) -> list[dict]:
    """同一算例、同一自启动组合在各电势口径下取不利者：电压取小、电流取大、启动元件取并集（注明哪种电势下启动）。"""
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        if r["converged"]:
            groups.setdefault((r["case"], r["combo"]), []).append(r)
    out = []
    for (case, combo), rs in groups.items():
        pick: dict[str, list[str]] = {}
        for r in rs:
            for name in r["picksUp"]:
                pick.setdefault(name, []).append(r["sourceEmf"] or "island")
        cur = {}
        for r in rs:
            for e in r["elements"]:
                if e.get("measuredA") is not None:
                    k = f"{e['relay']} {e['function']}"
                    cur[k] = max(cur.get(k, 0.0), e["measuredA"])
        out.append({"case": case, "combo": combo, "postMode": rs[0]["postMode"], "emfs": [r["sourceEmf"] for r in rs],
                    "motorPuMin": min(min(r["motorPu"].values()) for r in rs),
                    "motorPuMax": max(min(r["motorPu"].values()) for r in rs),
                    "lockedMinPu": min(r["lockedMinPu"] for r in rs),
                    "t2RunningPctMax": max(r["t2RunningPct"] or 0.0 for r in rs),
                    "measuredAMax": cur, "picksUp": pick})
    return out


def check_case(mr, src: Path, case_dir: Path, u_block: float) -> tuple[list[dict], dict]:
    prov = json.loads((case_dir / "provenance.json").read_text(encoding="utf-8"))
    sid = prov["scheme"]
    modes = _csv(src / "results" / sid / "02_modes.csv")
    settings = _csv(src / "results" / sid / "07_settings.csv")
    topo = json.loads((case_dir / "binding.json").read_text(encoding="utf-8"))["topology"]
    base = topo["byFsmMode"].get("G") or topo["byFsmMode"]["I"]
    hit = post_transfer_mode(modes, base, list(topo["modes"][base]))
    if hit is None:
        raise SystemExit(f"{case_dir.name}：tr4 方式表中找不到 {LOST} 断开、{TIE} 合上的方式")
    post, open_sw, close_sw = hit
    emfs = EMFS if topo["byFsmMode"].get("G") == base else (None,)
    out, snaps = [], {}
    for tag, mots in COMBOS:
        for emf in emfs:
            snap = mr.snapshot(case_dir, mode_id=base, open_sw=open_sw, close_sw=close_sw, restart=list(mots),
                               cap_out=CAP_OUT, **({"source_emf": emf} if emf else {}))
            snaps[tag if emf in (None, EMFS[0]) else f"{tag}-{emf}"] = snap
            out.append(_record(snap, case_dir.name, sid, tag, emf, base, post, open_sw, close_sw, settings, u_block))
    return out, snaps


def _f(x, fmt="{:.3f}"):
    return "—" if x is None else fmt.format(x)


def _emf_label(r: dict) -> str:
    if r.get("sourceEmf") is None:
        return "孤网参考源"
    return f"{'事故前' if r['sourceEmf'] == 'pre-event' else '设定值'} E = {r['emfPu']:.3f}"


def markdown(rows: list[dict], u_block: float, env: list[dict]) -> str:
    lines = ["# 备自投转供后电动机自启动快照与 tr4 保护定值对照", "",
             f"T1 失去 → BC10 合（开关位置取 tr4 对应的转供后方式）→ 联切 shedOnTransfer → VC1 未投回；电动机按堵转。"
             f"复压闭锁的低电压定值另按 {u_block:g} U_n 判。“启动”不等于跳闸：自启动持续时间超过 t_s 才跳闸。", "",
             "M1：失电段电动机自启动、M2 照常运行，是 T1 失去的实际工况。M1+M2：两段同时按堵转，是上界"
             "（全站电压骤降后成组再加速），不是 T1 失去的工况。", "",
             "外网等值电势 E（Z_Q 后，并网方案）：事故前 = 事故前方式下并网点保持设定电压求出、自启动期间不变（电压偏乐观、"
             "电流偏大）；设定值 = 直接取 1.0（转供前并网点已低于设定值，电压偏严、电流偏小）。实际在两者之间。", "",
             "## 两种电势取不利者", "",
             "| 算例 | 自启动 | 转供后方式 | 电动机端电压（p.u.，两种电势） | 全网最低（p.u.） | 运行时 T2 负载率（大值） | BC10 电流（A，大值） | 启动的保护元件（在哪种电势下） |",
             "|---|---|---|---|---|---|---|---|"]
    tag = {"pre-event": "事故前", "setpoint": "设定值", "island": "孤网"}
    for e in env:
        bc = e["measuredAMax"].get("BC10 充电/过流")
        pk = "；".join(f"{k}（{'、'.join(tag[x] for x in v)}）" for k, v in e["picksUp"].items()) or "无"
        span = (f"{e['motorPuMin']:.3f}" if abs(e["motorPuMax"] - e["motorPuMin"]) < 5e-4
                else f"{e['motorPuMin']:.3f}～{e['motorPuMax']:.3f}")
        lines.append(f"| {e['case']} | {e['combo']} | {e['postMode']} | {span} | {_f(e['lockedMinPu'])} | "
                     f"{_f(e['t2RunningPctMax'], '{:.1f}%')} | {_f(bc, '{:.0f}')} | {pk} |")
    lines += ["", "## 逐算例", "",
              "| 算例 | 自启动 | 外网电势 | 转供后方式（断开 / 合上） | 小时 | 运行时全网最低（p.u.） | 运行时 T2 负载率 | 堵转时电动机端电压（p.u.） | 堵转时全网最低（p.u.） | 0.85 / 0.80 | 启动的保护元件 |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if not r["converged"]:
            lines.append(f"| {r['case']} | {r['combo']} | {_emf_label(r) if r.get('emfPu') else '—'} | {r['postMode']} | "
                         f"{r['hour']} | 潮流不收敛 | | | | | |")
            continue
        v = r["verdict"]
        mp = "、".join(f"{m} {u:.3f}" for m, u in r["motorPu"].items())
        lines.append(f"| {r['case']} | {r['combo']} | {_emf_label(r)} | {r['postMode']}（{'、'.join(r['open'])} / "
                     f"{'、'.join(r['close'])}） | {r['hour']} | {_f(r['runningMinPu'])}（{r['runningMinBus']}） | "
                     f"{_f(r['t2RunningPct'], '{:.1f}%')} | {mp} | "
                     f"{_f(r['lockedMinPu'])}（{r['lockedMinBus']}） | {v.get('0.85')} / {v.get('0.8')} | "
                     f"{'；'.join(r['picksUp']) or '无'} |")
    lines += ["", "## 逐元件", "",
              "| 算例 | 自启动 | 外网电势 | 保护 | 元件 | 定值 | t_s | 堵转电流（A） | 电压（p.u.） | 启动（tr4 推荐） | 启动（复压按惯例） |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        for e in r.get("elements", []):
            if e["kind"] == "uv":
                st = _f(e.get("setPu"), "{:.3g} p.u.")
                lines.append(f"| {r['case']} | {r['combo']} | {_emf_label(r)} | {e['relay']} | {e['function']} | {st} | {_f(e['tS'], '{:g}')} | — | "
                             f"{_f(e.get('measuredPu'))} | {'未整定' if e['picksUp'] is None else ('是' if e['picksUp'] else '否')} | — |")
                continue
            st = _f(e.get("setA"), "{:.0f} A")
            if e.get("block"):
                b = e["block"]
                if b.get("setPu") is not None:
                    st += f"，U < {b['setPu']:.3g}"
                elif b.get("hiPu") is not None:
                    st += f"，U < {b['hiPu']:.3g}（无解，{'改取低压侧 PT' if b.get('lowSide') else '取上限'}）"
            tr4 = e.get("picksUpTr4", e["picksUp"])
            lines.append(f"| {r['case']} | {r['combo']} | {_emf_label(r)} | {e['relay']} | {e['function']} | {st} | "
                         f"{_f(e['tS'], '{:g}')} | {_f(e.get('measuredA'), '{:.0f}')} | {_f(e.get('measuredPu'))} | "
                         f"{'未整定' if e.get('setA') is None else ('是' if tr4 else '否')} | "
                         f"{'—' if 'picksUpAtBlock' not in e else ('是' if e['picksUpAtBlock'] else '否')} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--cases", default=",".join(DEFAULT_CASES))
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    base = json.loads((a.source / "schemes" / "base.json").read_text(encoding="utf-8"))
    u_block = float(base["protection"]["u_lv_block_pu"])
    mr = _tool()
    rows = []
    (a.out / "snapshots").mkdir(parents=True, exist_ok=True)
    for name in [c for c in a.cases.split(",") if c]:
        recs, snaps = check_case(mr, a.source, HERE / name, u_block)
        rows += recs
        for tag, snap in snaps.items():
            (a.out / "snapshots" / f"{name}-{tag}.json").write_text(json.dumps(snap, ensure_ascii=False, indent=1) + "\n",
                                                                     encoding="utf-8")
        for r in recs:
            print(f"{r['case']:10} {r['combo']:6} {str(r['sourceEmf']):9} {r['postMode']:4} min {_f(r.get('lockedMinPu'))} "
                  f"pick: {'; '.join(r.get('picksUp') or []) or '-'}", flush=True)
    env = envelope(rows)
    summary = {"scenario": {"lost": LOST, "tie": TIE, "capOut": list(CAP_OUT), "combos": dict(COMBOS),
                            "sourceEmf": list(EMFS)},
               "uLvBlockPu": u_block, "tool": "tools/motor_restart.py", "envelope": env, "rows": rows}
    (a.out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (a.out / "summary.md").write_text(markdown(rows, u_block, env), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

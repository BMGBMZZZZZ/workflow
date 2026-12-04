"""tr4-typical：纯离网方案保护整定无解项的处置方案扫描（v9，remedy 闭环的参数依据）。

问题（REPORT §4.8，v8）：纯离网方案有五类整定窗口无解——V-2 负序过压（变流器负序特性使区末两相故障负序电压低）、
F-5/C-5 零序过流（10 kV 谐振接地，故障线零序电流小于健全线电容电流）、S8 BUS-1 母差（母联 CT 一次额定大）、
S6 TL2 L35-7（接地点在 S1，S2 母线故障时零序电流经 TL1–H1–TL2 环路反向流过 TL2）、S2/S4 T1H/T2H V-1（高压侧 PT
残压高）。本脚本对每类处置方案做参数扫描，给出窗口与可行参数范围；remedy 闭环（build_case 写入的措施表 A、B）
按这里选定的参数复核。

方案与扫描：
  V-2 替代 (a)  负序过流 I-2，无方向 / 带负序方向两种（窗口公式见 wf/faults.py FORMULAS["I-2"]，系数为假设）；
  V-2 替代 (b)  停用 V-2，由 V-1 覆盖两相故障；主变高压侧 T1H/T2H 的低电压元件并取低压侧 PT（“或”逻辑）；
  10 kV 接地 (b) 消弧线圈并联中电阻，故障后短时投入：中电阻经接地变接中性点（零序电抗同消弧线圈接地变 4.41 Ω），
                按电阻电流 I_R = U_ph/R 扫描，求每个 F-5/C-5 有解的最小 I_R（网格线性插值）；
  10 kV 接地 (c) 小电阻接地：中性点电流 I_N = U_ph/R 取 200～1000 A，接地变零序电抗 3.6 Ω（由 35 kV 接地变 40 Ω
                按电压平方折算，假设），10 kV 接地变保护由零序过压告警 GS-4 改为中性点零序过流 GS-3；
  过渡电阻       单相接地 R_f 扫描（0 与 1～10 kΩ 对数 25 点），下限取金属性故障（躲的量以金属性最大），上限随 R_f 变化，
                求各零序窗口的翻转电阻（上限降到下限）与可动作上限（灵敏系数取 1、定值取下限时末端量降到定值）；
                现状、(b)、(c) 三种接地各算一次。
  S8 BUS-1      母差下限 0.2 × 母线上最大 CT：给出 BC10 CT 的上限。
  S6 TL2 L35-7  按接地点投退：GS35_2 投入时才投（tr4 07_protection_scheme 保护区 1 未配 TL2 零序过流）。

断面：workflow 流水线产物 <runs>/<算例>/41-network.sc-cases.json 的全部短路断面（与 protectionAsym 同口径）；
窗口按断面合并（下限取大、上限取小，wf/faults.py protection_asym）。

输入：--runs workflow 产物根目录（默认 out）；--cases 算例（默认 S2、S4、S6、S8 的 base；stress 的故障样本与 base 相同，
      v8 已核对两者窗口逐项相同）；--out 输出目录（summary.json、summary.md）。
假设与适用范围：中电阻、小电阻都按接地变中性点电阻建模（perunit 两绕组 YNd 接地变 + 中性点电阻）；中电阻只在故障后
      投入，所以零序窗口按投入后的状态算（零序过压 F-6、GS-4 的 3U0 投入后更低，偏保守）；不计电阻热容量与投入时间；
      煤矿井下供电对中性点接地方式另有规定（《煤矿安全规程》，未核对条款），10 kV 改小电阻接地须先确认适用性。
验算：summary.md “手算核对”一节——(b) 末端 3I0 ≈ √(I_R² + I_res²)（I_res 为残流）；(c) 母线单相接地 3I0 ≈ U_ph/|R + jX0/3|。

    python cases/tr4-typical/remedy_scan.py --runs out --out cases/tr4-typical/remedy
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))

from wf import binding, faults as F  # noqa: E402
from wf.util import read_json  # noqa: E402

DEFAULT_CASES = ("S2-base", "S4-base", "S6-base", "S8-base")
ZERO = ("F-5", "C-5", "L35-7", "F-6", "GS-3", "GS-4")
HI_KEYS = ("i0x3EndMinA", "v0x3EndMinPu", "v0x3BusMinPu", "i0x3BusMinA")   # 零序窗口上限用的量（随 R_f 变）
X0_COIL_TX = 4.41      # Ω，消弧线圈接地变零序电抗（wf/faults.py：vk0 4 % × 10.5²/1 MVA）；中电阻共用同一接地变
X0_LOWR = 3.6          # Ω，小电阻接地变零序电抗：35 kV 接地变 40 Ω × (10.5/35)²（假设）
IR_GRID = [0.0] + [float(x) for x in range(2, 61, 2)] + [70.0, 80.0, 100.0, 150.0, 200.0]
IN_GRID = (200.0, 300.0, 400.0, 600.0, 800.0, 1000.0)
RF_GRID = [0.0] + [10 ** (k / 6) for k in range(0, 25)]          # 1 Ω～10 kΩ，每十倍 6 点
LOWR_DESIGN_A = 400.0    # 小电阻接地的中性点电流设计值（常见 200～1000 A 中取 400 A，假设）
COIL_R_RF_EXTRA_A = 50.0  # 过渡电阻扫描另算的中电阻电流（与设计值对照）


# ---------------------------------------------------------------- 断面与窗口
def load(case: str, runs: Path):
    b = binding.load(HERE / case / "binding.json")
    spec = F.spec_of(b)
    sc = read_json(runs / case / "41-network.sc-cases.json")["cases"]
    rows = {r["signature"]: r for r in read_json(runs / case / "50-network.report.json")["sc"]}
    secs = []
    for c in sc:
        r = rows.get(c["signature"])
        if c.get("actual") is None or not r or not r.get("energizedBuses"):
            continue
        secs.append({"signature": c["signature"], "mode": r["mode"], "hours": r.get("hours"), "actual": c["actual"],
                     "energized": r["energizedBuses"]})
    return b, spec, secs


def study(b, spec, secs, **kw) -> list[dict]:
    return [F.study_section(b, spec, s["actual"], s["energized"], s["mode"], **kw) for s in secs]


def merge(spec, secs, results, windows=None) -> dict:
    """各断面窗口合并（wf/faults.py protection_asym）：(保护, 功能) → 合并行。"""
    rows = []
    for k, (s, sec) in enumerate(zip(secs, results)):
        w = windows[k] if windows is not None else F.incomplete(F.windows_for_section(spec, sec), sec["errors"])
        rows.append({"signature": s["signature"], "mode": s["mode"], "hours": s["hours"],
                     "faultStudy": {"status": "ok", "windows": w}})
    return {(m["relay"], m["formula"]): m for m in F.protection_asym(spec, rows)}


def _row(m: dict | None) -> dict | None:
    if m is None:
        return None
    return {"lo": m["lo"], "hi": m["hi"], "status": m["status"],
            "basisLo": next((s["basisLo"] for s in m["sections"] if s["lo"] == m["lo"]), None),
            "basisHi": next((s["basisHi"] for s in m["sections"] if s["hi"] == m["hi"]), None)}


# ---------------------------------------------------------------- V-2 的替代
def v2_variants(spec: dict) -> dict[str, dict]:
    """(a) I-2 无方向、(a') I-2 带方向、(b) 停用 V-2 并给主变高压侧并取低压侧 PT。"""
    a, ad, bb = (copy.deepcopy(spec) for _ in range(3))
    for sp, dirn in ((a, False), (ad, True)):
        for r in sp["relays"]:
            if "V-2" in r["functions"]:
                r["functions"] = [f if f != "V-2" else "I-2" for f in r["functions"]]
                if dirn:
                    r["directional"] = ["I-2"]
    for r in bb["relays"]:
        r["functions"] = [f for f in r["functions"] if f != "V-2"]
        if r["cls"] == "主变压器" and r.get("end"):
            r["vtBuses"] = [r["end"]]          # 低压侧母线 PT
    return {"I-2": a, "I-2D": ad, "V-1LV": bb}


def scan_v2(b, spec, secs) -> dict:
    base = merge(spec, secs, study(b, spec, secs))
    out = {"relays": {}}
    var = v2_variants(spec)
    got = {k: merge(sp, secs, study(b, sp, secs)) for k, sp in var.items()}
    for r in spec["relays"]:
        if "V-2" not in r["functions"]:
            continue
        rid = r["id"]
        out["relays"][rid] = {
            "bay": r["bay"], "cls": r["cls"], "ctA": r["ctA"], "iLmaxA": r.get("iLmaxA"),
            "V-2": _row(base.get((rid, "V-2"))), "V-1": _row(base.get((rid, "V-1"))),
            "I-2": _row(got["I-2"].get((rid, "I-2"))), "I-2D": _row(got["I-2D"].get((rid, "I-2"))),
            "V-1LV": _row(got["V-1LV"].get((rid, "V-1"))),
            "i2": _i2_detail(got["I-2"].get((rid, "I-2")))}
    return out


def _i2_detail(m):
    """I-2 下限、上限的支配量（取合并窗口所在断面的 governing）。"""
    if m is None:
        return None
    s_lo = max((s for s in m["sections"] if s["lo"] is not None), key=lambda s: s["lo"], default=None)
    s_hi = min((s for s in m["sections"] if s["hi"] is not None), key=lambda s: s["hi"], default=None)
    g = (s_lo or {}).get("governing") or {}
    h = ((s_hi or {}).get("governing") or {}).get("hi") or {}
    return {"loTerms": g.get("loTerms"), "i2RevMaxA": g.get("i2RevMaxA"), "i2EndMinA": h.get("value"),
            "endSample": h.get("sample"), "endFault": h.get("faultBus")}


# ---------------------------------------------------------------- 10 kV 接地替代
def coils10(spec: dict, b) -> list[dict]:
    return [g for g in spec["grounding"] if g["kind"] == "coil" and float(b.net.bus.at[b.bus_index(g["bus"]), "vn_kv"]) < 20]


def with_coil_r(spec: dict, b, i_r: float) -> dict:
    """消弧线圈并联中电阻（与所并的消弧线圈同投同退）。i_r = 0 时不加。"""
    sp = copy.deepcopy(spec)
    if i_r <= 0:
        return sp
    for g in coils10(spec, b):
        u_ph = 1000.0 * float(b.net.bus.at[b.bus_index(g["bus"]), "vn_kv"]) / math.sqrt(3.0)
        sp["grounding"].append({"id": f"{g['id']}R", "bus": g["bus"], "kind": "ngr", "withGround": g["id"],
                                "params": {"rOhm": u_ph / i_r, "x0Ohm": X0_COIL_TX}})
    return sp


def with_low_r(spec: dict, b, i_n: float) -> dict:
    """10 kV 消弧线圈改小电阻接地；接地变保护 GS-4 → GS-3。"""
    sp = copy.deepcopy(spec)
    ids = {g["id"] for g in coils10(spec, b)}
    for g in sp["grounding"]:
        if g["id"] in ids:
            u_ph = 1000.0 * float(b.net.bus.at[b.bus_index(g["bus"]), "vn_kv"]) / math.sqrt(3.0)
            g["kind"], g["params"] = "ngr", {"rOhm": u_ph / i_n, "x0Ohm": X0_LOWR}
    for r in sp["relays"]:
        if r.get("ground") in ids:
            r["functions"] = ["GS-3"]
    return sp


def _zero_rows(m: dict) -> dict:
    return {f"{k[0]}|{k[1]}": _row(v) for k, v in m.items() if k[1] in ZERO}


def scan_coil_r(b, spec, secs) -> dict:
    """I_R 网格上各 F-5/C-5 的窗口，插值求有解的最小 I_R。"""
    grid = []
    for i_r in IR_GRID:
        sp = with_coil_r(spec, b, i_r)
        grid.append((i_r, merge(sp, secs, study(b, sp, secs, faults=("1ph",)))))
    keys = sorted({k for _, m in grid for k in m if k[1] in ("F-5", "C-5")})
    crit = {}
    for k in keys:
        f = [(i_r, None if m.get(k) is None or m[k]["lo"] is None or m[k]["hi"] is None else m[k]["hi"] - m[k]["lo"])
             for i_r, m in grid]
        crit[f"{k[0]}|{k[1]}"] = _first_crossing(f, rising=True)
    return {"grid": [{"iRA": i_r, "windows": _zero_rows(m)} for i_r, m in grid], "critical": crit}


def _first_crossing(f: list[tuple[float, float | None]], rising: bool) -> dict:
    """f(x) 在网格上首次变号的位置（rising：由负变正；否则由正变负），线性插值。"""
    sign = (lambda v: v >= 0) if rising else (lambda v: v < 0)
    prev = None
    for x, v in f:
        if v is None:
            return {"value": None, "note": "某网格点无结果"}
        if sign(v):
            if prev is None:
                return {"value": x, "note": "网格起点已满足"}
            x0, v0 = prev
            return {"value": x0 + (x - x0) * (0 - v0) / (v - v0), "note": "网格线性插值"}
        prev = (x, v)
    return {"value": None, "note": f"网格内（≤ {f[-1][0]:g}）不满足"}


def scan_low_r(b, spec, secs) -> dict:
    out = []
    for i_n in IN_GRID:
        sp = with_low_r(spec, b, i_n)
        m = merge(sp, secs, study(b, sp, secs))
        u_ph = 1000.0 * 10.5 / math.sqrt(3.0)
        out.append({"iNA": i_n, "rOhm": u_ph / i_n, "windows": {f"{k[0]}|{k[1]}": _row(v) for k, v in m.items()},
                    "infeasible": sorted(f"{k[0]} {k[1]}" for k, v in m.items() if v["status"] in ("infeasible", "unknown"))})
    return {"grid": out}


# ---------------------------------------------------------------- 过渡电阻
def rf_scan(b, spec, secs) -> dict:
    """各零序窗口的上限随 R_f 的变化（下限按金属性故障），求翻转电阻与可动作上限。"""
    f = spec["factors"]
    k_sen = {"F-5": f["kSen0"], "C-5": f["kSen0"], "L35-7": f["kSen0"], "F-6": f["kSen59N"], "GS-4": f["kSen59N"],
             "GS-3": f["kSenGs3"]}
    sec0 = study(b, spec, secs, faults=("1ph",))
    w0 = [F.incomplete(F.windows_for_section(spec, s), s["errors"]) for s in sec0]
    curves: dict[tuple, list] = {}
    m0 = merge(spec, secs, sec0, w0)
    for rf in RF_GRID:
        secr = sec0 if rf == 0 else study(b, spec, secs, faults=("1ph",), r_fault_ohm=rf)
        wins = []
        for k, (a, c) in enumerate(zip(sec0, secr)):
            mix = copy.deepcopy(a)
            for rid, rec in mix["relays"].items():
                for key in HI_KEYS:
                    rec["quantities"].pop(key, None)
                    if key in c["relays"][rid]["quantities"]:
                        rec["quantities"][key] = c["relays"][rid]["quantities"][key]
            w = F.incomplete(F.windows_for_section(spec, mix), c["errors"])
            lo_gs3 = {x["relay"]: x["lo"] for x in w0[k] if x["formula"] == "GS-3"}
            for x in w:      # GS-3 下限按金属性故障时有解的下级零序过流（不随 R_f 变）
                if x["formula"] == "GS-3":
                    x["lo"] = lo_gs3.get(x["relay"])
                    ok = x["lo"] is not None and x["hi"] is not None and x["lo"] <= x["hi"]
                    x["feasible"], x["status"] = ok, ("unknown" if x["lo"] is None or x["hi"] is None
                                                      else ("ok" if ok else "infeasible"))
            wins.append(w)
        m = merge(spec, secs, secr, wins)
        for key, row in m.items():
            if key[1] in ZERO and row["status"] != "inactive":
                curves.setdefault(key, []).append((rf, row["lo"], row["hi"]))
    out = {}
    for key, pts in curves.items():
        lo = m0[key]["lo"]
        flip = _first_crossing([(rf, None if hi is None or lo is None else hi - lo) for rf, _, hi in pts], rising=False)
        reach = _first_crossing([(rf, None if hi is None or lo is None else k_sen[key[1]] * hi - lo) for rf, _, hi in pts],
                                rising=False)
        out[f"{key[0]}|{key[1]}"] = {"lo": lo, "hi0": pts[0][2], "status0": m0[key]["status"],
                                     "flipOhm": _rf_value(flip, m0[key]["status"]), "reachOhm": _rf_value(reach, None),
                                     "curve": [{"rOhm": rf, "hi": hi} for rf, _, hi in pts]}
    return out


def _rf_value(c: dict, status0):
    if status0 is not None and status0 != "ok":
        return {"value": 0.0, "text": "金属性故障已无解"}
    v = c["value"]
    if v is None:
        return {"value": None, "text": f"> {RF_GRID[-1]:.0f} Ω" if "不满足" in c["note"] else c["note"]}
    if c["note"] == "网格起点已满足":
        return {"value": 0.0, "text": "金属性故障已越过"}
    # 对数坐标下再插一次（网格按对数等分）
    return {"value": v, "text": f"{v:.0f} Ω"}


# ---------------------------------------------------------------- 其余两项（解析）
def bus1_ct(spec: dict, base: dict) -> list[dict]:
    """母差下限 0.2 × 最大 CT：上限不变时，每段母线允许的最大 CT 一次额定。"""
    out = []
    frac = spec["factors"]["diffPickupCtFrac"]
    for (rid, fid), m in base.items():
        if fid != "BUS-1" or m["hi"] is None:
            continue
        bd = next(x for x in spec["busDifferential"] if f"BUS_{x['bus']}" == rid)
        cts = {x: next(r["ctA"] for r in spec["relays"] if r["id"] == x) for x in bd["relays"]}
        out.append({"bus": bd["bus"], "hi": m["hi"], "lo": m["lo"], "status": m["status"], "cts": cts,
                    "maxCtA": m["hi"] / frac})
    return out


# ---------------------------------------------------------------- 汇总
def design(results: dict) -> dict:
    """方案参数：(b) 中电阻电流取各算例最小 I_R 的最大值 × 1.2 后向上取整到 10 A；(c) 400 A。"""
    need = [c["value"] for r in results.values() for c in r["coilR"]["critical"].values() if c["value"] is not None]
    none = [f"{case} {k}" for case, r in results.items() for k, c in r["coilR"]["critical"].items() if c["value"] is None]
    i_r = math.ceil(1.2 * max(need) / 10.0) * 10.0 if need else None
    u_ph = 1000.0 * 10.5 / math.sqrt(3.0)
    return {"coilR": {"iRA": i_r, "rOhm": None if i_r is None else u_ph / i_r, "x0Ohm": X0_COIL_TX,
                      "basis": "各算例 F-5、C-5 有解所需最小 I_R 的最大值 × 1.2，向上取整到 10 A", "notReached": none},
            "lowR": {"iNA": LOWR_DESIGN_A, "rOhm": u_ph / LOWR_DESIGN_A, "x0Ohm": X0_LOWR,
                     "basis": "常见 200～1000 A 中取 400 A（假设），扫描见 lowR.grid"},
            "uPhV": u_ph}


def scan_case(case: str, runs: Path, log=print) -> dict:
    t0 = time.time()
    b, spec, secs = load(case, runs)
    base = merge(spec, secs, study(b, spec, secs))
    log(f"{case}：{len(secs)} 个断面，基线 {time.time() - t0:.0f} s", flush=True)
    res = {"sections": len(secs), "grounds": {g["id"]: g["kind"] for g in spec["grounding"]},
           "baseline": {f"{k[0]}|{k[1]}": _row(v) for k, v in base.items()}}
    res["v2"] = scan_v2(b, spec, secs)
    log(f"{case}：V-2 替代 {time.time() - t0:.0f} s", flush=True)
    res["coilR"] = scan_coil_r(b, spec, secs)
    log(f"{case}：中电阻扫描 {time.time() - t0:.0f} s", flush=True)
    res["lowR"] = scan_low_r(b, spec, secs)
    log(f"{case}：小电阻扫描 {time.time() - t0:.0f} s", flush=True)
    res["rf"] = {"现状": rf_scan(b, spec, secs)}
    res["bus1"] = bus1_ct(spec, base)
    gated = copy.deepcopy(spec)
    for r in gated["relays"]:
        if r["id"] == "TL2" and "L35-7" in r["functions"] and any(g["id"] == "GS35_2" for g in spec["grounding"]):
            r["activeWithGrounds"] = {"L35-7": ["GS35_2"]}
    mg = merge(gated, secs, study(b, gated, secs, faults=("1ph",)))
    res["tl2Gate"] = {f"{k[0]}|{k[1]}": _row(v) for k, v in mg.items() if k[1] in ("L35-7", "GS-3")}
    res["elapsedS"] = round(time.time() - t0, 1)
    return res


def rf_variants(des: dict) -> list[tuple[str, str, float]]:
    """过渡电阻扫描的接地方式：(标签, 种类, 电流 A)。中电阻另算 50 A，看 I_R 对翻转电阻的影响。"""
    out = []
    for i_r in dict.fromkeys(x for x in (des["coilR"]["iRA"], COIL_R_RF_EXTRA_A) if x):
        out.append((f"中电阻 {i_r:g} A", "coilR", float(i_r)))
    out.append((f"小电阻 {des['lowR']['iNA']:g} A", "lowR", float(des["lowR"]["iNA"])))
    return out


def scan_rf_variants(case: str, runs: Path, des: dict) -> dict:
    b, spec, secs = load(case, runs)
    out = {}
    for label, kind, amp in rf_variants(des):
        sp = with_coil_r(spec, b, amp) if kind == "coilR" else with_low_r(spec, b, amp)
        out[label] = rf_scan(b, sp, secs)
    return out


# ---------------------------------------------------------------- Markdown
def _n(x, d=4) -> str:
    if x is None:
        return "—"
    if isinstance(x, (int, float)) and abs(x) < 1e-6:
        return "0"
    return f"{x:.{d}g}"


def _esc(t) -> str:
    """表格单元格里的竖线（样本名如 min|k_q=3.0）转义。"""
    return str(t).replace("|", "\\|")


def _ohm(v) -> str:
    return "—" if v is None else (f"> {RF_GRID[-1]:.0f}" if math.isinf(v) else f"{v:.0f}")


def _w(r: dict | None, d=4) -> str:
    if r is None:
        return "—"
    st = {"ok": "有解", "infeasible": "**无解**", "unknown": "不确定", "inactive": "退出"}.get(r["status"], r["status"])
    if r["status"] == "inactive":
        return st
    return f"[{_n(r['lo'], d)}, {_n(r['hi'], d)}] {st}"


def relay_kv(case: str) -> dict[str, float]:
    """保护所在母线的标称电压 kV（按 10 kV、35 kV 分组用；读算例绑定，不重算）。"""
    b = binding.load(HERE / case / "binding.json")
    return {r["id"]: float(b.net.bus.at[b.bus_index(r["bus"]), "vn_kv"]) for r in F.spec_of(b)["relays"]}


RF_GROUPS = (("10 kV 馈线零序过流 F-5", ("F-5",), True), ("10 kV 集电线零序过流 C-5（S8）", ("C-5",), True),
             ("10 kV 零序过压 F-6、GS-4", ("F-6", "GS-4"), True), ("10 kV 接地变零序过流 GS-3（小电阻）", ("GS-3",), True),
             ("35 kV 线路零序过流 L35-7", ("L35-7",), False), ("35 kV 集电线零序过流 C-5", ("C-5",), False),
             ("35 kV 接地变零序过流 GS-3", ("GS-3",), False))


def _rf_group_text(C: dict, kv: dict, funcs: tuple, lv: bool, labels: list) -> str | None:
    """一组零序窗口在各接地方式下的翻转电阻范围；各接地方式相同时合并成一句。"""
    parts = []
    for lab in labels:
        vals, dead = [], 0
        for case, r in C.items():
            for k, x in r["rf"].get(lab, {}).items():
                rid, fid = k.split("|")
                if fid not in funcs or (kv[case].get(rid, 99.0) < 20.0) != lv:
                    continue
                if x["status0"] != "ok":
                    dead += 1
                elif x["flipOhm"]["value"] is not None:
                    vals.append(x["flipOhm"]["value"])
                elif "不满足" not in (x["flipOhm"]["text"] or ""):
                    vals.append(math.inf)
        if not vals and not dead:
            continue
        txt = ((f"{_ohm(min(vals))} Ω" if _ohm(min(vals)) == _ohm(max(vals)) else f"{_ohm(min(vals))}～{_ohm(max(vals))} Ω")
               if vals else "")
        if dead:
            txt += ("（另 " if vals else "") + f"{dead} 项金属性故障已无解" + ("）" if vals else "")
        parts.append((lab, txt))
    if not parts:
        return None
    if len({p[1] for p in parts}) == 1 and len(parts) == len(labels):
        return f"各接地方式相同：{parts[0][1]}"
    return "；".join(f"{lab} {txt}" for lab, txt in parts)


def markdown(s: dict, kv: dict | None = None) -> str:
    C, des = s["cases"], s["design"]
    kv = kv if kv is not None else {case: relay_kv(case) for case in C}
    L = ["# 纯离网方案保护整定无解项的处置方案扫描（v9）", "",
         "由 `cases/tr4-typical/remedy_scan.py` 生成；断面取 workflow 流水线的全部短路断面（41-network.sc-cases.json），"
         "窗口按断面合并（下限取大、上限取小）。单位：电压 p.u.（V-1 线电压、F-6/GS-4 为 3U0/U_ph），电流 A（一次值）。", ""]
    # ---- 结论
    L += ["## 结论", ""]
    tot = {"n": 0, "a": 0, "ad": 0, "b": 0, "v2": 0}
    bad_ad, idle = [], []
    for case, r in C.items():
        for rid, x in r["v2"]["relays"].items():
            if x["V-2"] is None:          # 开关常开，任何断面都不投运：没有窗口，不计
                idle.append(f"{case} {rid}")
                continue
            tot["n"] += 1
            tot["v2"] += x["V-2"]["status"] == "ok"
            tot["a"] += (x["I-2"] or {}).get("status") == "ok"
            tot["ad"] += (x["I-2D"] or {}).get("status") == "ok"
            tot["b"] += (x["V-1LV"] or {}).get("status") == "ok"
            if (x["I-2D"] or {}).get("status") != "ok":
                d = x["i2"] or {}
                bad_ad.append(f"{case} {rid}（区末 I2 最小 {_n(d.get('i2EndMinA'), 3)} A，样本 {_esc(d.get('endSample'))}）")
    L.append(f"1. **V-2 的替代**（{len(C)} 个算例共 {tot['n']} 个投运的保护配有 V-2，v8 有解 {tot['v2']}/{tot['n']}"
             + (f"；{'、'.join(idle)} 开关常开、不投运，不计" if idle else "") + "）："
             f"(a) 负序过流 I-2 无方向 {tot['a']}/{tot['n']} 有解，加负序方向元件后 {tot['ad']}/{tot['n']} 有解"
             + (f"，仍无解的是 {'；'.join(bad_ad)}——tr4 min 样本只有黑启动储能在运，且位于这些保护的前方，保护背后（母线侧）"
                "没有电源，区末故障电流不流过保护，电流型元件原理上看不到" if bad_ad else "")
             + f"；(b) 停用 V-2、由 V-1 覆盖两相故障：V-1 {tot['b']}/{tot['n']} 有解（主变高压侧并取低压侧 PT 后）。")
    need = {case: max((c["value"] for c in r["coilR"]["critical"].values() if c["value"] is not None), default=None)
            for case, r in C.items()}
    L.append("2. **消弧线圈并联中电阻**（故障后短时投入）：F-5、C-5 全部有解所需的最小电阻电流 I_R："
             + "；".join(f"{c} {_n(v, 3)} A" for c, v in need.items())
             + f"。设计值取 {_n(des['coilR']['iRA'])} A（R = {_n(des['coilR']['rOhm'])} Ω；{des['coilR']['basis']}）。"
             + (f"网格内达不到的：{'、'.join(des['coilR']['notReached'])}。" if des["coilR"]["notReached"] else ""))
    lowr = []
    for case, r in C.items():
        zero_bad = {g["iNA"]: [x for x in g["infeasible"] if x.split()[-1] in ZERO and kv[case].get(x.split()[0], 99.0) < 20.0]
                    for g in r["lowR"]["grid"]}
        ok = [i for i, v in zero_bad.items() if not v]
        lowr.append(f"{case} " + ("全部 I_N 有解" if len(ok) == len(zero_bad) else
                                   f"有解的 I_N：{'、'.join(_n(i) for i in ok) or '无'} A"))
    L.append(f"3. **10 kV 小电阻接地**（I_N 扫描 {', '.join(_n(x) for x in s['params']['iNGridA'])} A，接地变保护改 GS-3）："
             f"10 kV 零序窗口（F-5、C-5、F-6、GS-3）{'；'.join(lowr)}。设计值 I_N = {_n(des['lowR']['iNA'])} A"
             f"（R = {_n(des['lowR']['rOhm'])} Ω）。35 kV 的零序窗口与 10 kV 接地方式无关（S6 TL2 L35-7 见第 6 节）。")
    labels = list(dict.fromkeys(lab for r in C.values() for lab in r["rf"]))
    L.append("4. **过渡电阻**（单相接地；翻转电阻 = 上限降到下限时的 R_f，下限按金属性故障；> 上界表示扫描范围内不翻转）：")
    for name, funcs, lv in RF_GROUPS:
        txt = _rf_group_text(C, kv, funcs, lv, labels)
        if txt:
            L.append(f"   - {name}：{txt}")
    b1 = [f"{case} {x['bus']}（上限 {_n(x['hi'])} A → 最大 CT {_n(x['maxCtA'])} A）" for case, r in C.items()
          for x in r["bus1"] if x["status"] != "ok"]
    if b1:
        L.append(f"5. **母差 BUS-1**：下限 0.2 × 母线上最大 CT，无解的 {'；'.join(b1)}；母联 CT 改 1000 A 后下限 200 A。")
    need_gate = [case for case, r in C.items()
                 if r["tl2Gate"] and (r["baseline"].get("TL2|L35-7") or {}).get("status") not in (None, "ok")]
    tl2 = [f"{case} " + "；".join(f"{k.replace('|', ' ')} {_w(v)}" for k, v in C[case]["tl2Gate"].items()) for case in need_gate]
    if tl2:
        L.append(f"6. **TL2 零序过流按接地点投退**（GS35_2 投入才投；只用于 TL2 L35-7 原本无解的算例）：{'；'.join(tl2)}。")
    L.append("")
    # ---- 1 V-2
    L += ["## 1 V-2 的替代", "",
          "I-2 窗口：下限 = max(k_rel46 × max(i2UnbFrac × I_L.max，区外故障流过本保护的 I2 最大（带方向时不计）)，"
          "i2MinCtFrac × CT)，上限 = 区末两相（含接地）I2 最小 / k_sen46；系数 1.5、1.5、0.10、0.10 为假设。"
          "V-1（低压侧 PT）：主变高压侧保护的低电压元件并取低压侧母线 PT（“或”逻辑，取两组 PT 中较低的残压）。", "",
          "| 算例 | 保护 | V-2（v8） | I-2 无方向 | I-2 带方向 | I-2 下限的支配项 | 区末 I2 最小（样本） | V-1（v8） | V-1（并取低压侧 PT） |",
          "|---|---|---|---|---|---|---|---|---|"]
    for case, r in C.items():
        for rid, x in r["v2"]["relays"].items():
            d = x["i2"] or {}
            terms = d.get("loTerms") or {}
            gov = max(terms, key=terms.get) if terms else "—"
            L.append(f"| {case} | {rid} | {_w(x['V-2'])} | {_w(x['I-2'], 3)} | {_w(x['I-2D'], 3)} | {gov} "
                     f"{_n(terms.get(gov), 3) if terms else ''} | {_n(d.get('i2EndMinA'), 3)}（{_esc(d.get('endSample'))}，{d.get('endFault')}） | "
                     f"{_w(x['V-1'])} | {_w(x['V-1LV'])} |")
    L.append("")
    # ---- 2 coil‖R
    L += ["## 2 消弧线圈并联中电阻：有解所需最小 I_R", "",
          f"中电阻经接地变（零序电抗 {s['params']['x0CoilTxOhm']} Ω）接中性点，I_R = U_ph / R（U_ph = {_n(des['uPhV'])} V）；"
          "与所并的消弧线圈同投同退；故障后投入，窗口按投入后的状态算。最小 I_R 在网格（0～60 A 每 2 A，其后 70、80、100、150、200 A）"
          "上线性插值。手算：末端 3I0 ≈ √(I_R² + I_res²)，有解要求 3I0 ≥ k_sen0 × 下限，即 I_R* ≈ √((k_sen0·L)² − (k_sen0·U₀)²)，"
          "U₀ 为 I_R = 0 时的上限；手算把残流当作纯无功，忽略了其中的有功分量（消弧线圈阻尼、线路泄漏），所以略偏大。", "",
          "| 算例 | 保护 功能 | I_R = 0 窗口 | 最小 I_R（A） | 手算 I_R*（A） | 设计值下窗口 |", "|---|---|---|---|---|---|"]
    k0 = 1.5
    for case, r in C.items():
        g0 = r["coilR"]["grid"][0]["windows"]
        gd = next((g["windows"] for g in r["coilR"]["grid"] if g["iRA"] == des["coilR"]["iRA"]), None)
        for k, c in r["coilR"]["critical"].items():
            w0 = g0.get(k)
            hand = None
            if w0 and w0["lo"] is not None and w0["hi"] is not None:
                v = (k0 * w0["lo"]) ** 2 - (k0 * w0["hi"]) ** 2
                hand = math.sqrt(v) if v > 0 else 0.0
            L.append(f"| {case} | {k.replace('|', ' ')} | {_w(w0, 3)} | {_n(c['value'], 3)}（{c['note']}） | {_n(hand, 3)} | "
                     f"{_w((gd or {}).get(k), 3)} |")
    L.append("")
    # ---- 3 low-R
    L += ["## 3 10 kV 小电阻接地：I_N 扫描", "",
          f"接地变零序电抗 {s['params']['x0LowROhm']} Ω（假设）；10 kV 接地变保护由 GS-4 改为 GS-3（下限 1.1 × 同一零序网络片内"
          "有解的零序过流下限最大值，上限 = 母线单相接地 3I0 最小 / 2）。表中只列零序窗口；与接地无关的 V-2、BUS-1 无解项另见第 1、5 节。"
          "手算：母线单相接地 3I0 ≈ U_ph / |R + jX0/3|。", ""]
    for case, r in C.items():
        keys = sorted({k for g in r["lowR"]["grid"] for k in g["windows"] if k.split("|")[1] in ZERO})
        L += [f"**{case}**", "", "| I_N A | R Ω | 手算母线 3I0 A | " + " | ".join(k.replace("|", " ") for k in keys) + " |",
              "|---|---|---|" + "---|" * len(keys)]
        for g in r["lowR"]["grid"]:
            hand = des["uPhV"] / abs(complex(g["rOhm"], s["params"]["x0LowROhm"] / 3))
            L.append(f"| {_n(g['iNA'])} | {_n(g['rOhm'])} | {_n(hand)} | " + " | ".join(_w(g["windows"].get(k), 3) for k in keys) + " |")
        L.append("")
    # ---- 4 R_f
    labels = list(dict.fromkeys(lab for r in C.values() for lab in r["rf"]))
    L += ["## 4 过渡电阻：各零序窗口的翻转电阻", "",
          "单元格：翻转电阻（上限降到下限，灵敏系数仍满足）/ 可动作上限（灵敏系数取 1、定值取下限）。下限按金属性故障；"
          f"R_f 网格 0 与 1～{_n(s['params']['rfGridOhm'][-1])} Ω 对数 25 点，线性插值。手算（中电阻 I_R 较大或小电阻时）："
          "R_f,翻转 ≈ U_ph / (k_sen × 下限) − R。", "",
          "| 算例 | 保护 功能 | 下限（金属性） | " + " | ".join(labels) + " |", "|---|---|---|" + "---|" * len(labels)]
    for case, r in C.items():
        keys = list(dict.fromkeys(k for lab in labels for k in r["rf"].get(lab, {})))
        for k in keys:
            cells, lo_txt = [], "—"
            for lab in labels:
                x = r["rf"].get(lab, {}).get(k)
                if x is None:
                    cells.append("—")
                    continue
                lo_txt = _n(x["lo"], 3) if lab == labels[0] else lo_txt
                cells.append(f"{x['flipOhm']['text']} / {x['reachOhm']['text']}")
            L.append(f"| {case} | {k.replace('|', ' ')} | {lo_txt} | " + " | ".join(cells) + " |")
    L.append("")
    # ---- 5、6
    L += ["## 5 母差 BUS-1 与母联 CT", "", "| 算例 | 母线 | 窗口 | 母线上 CT（A） | 允许的最大 CT（A） |", "|---|---|---|---|---|"]
    for case, r in C.items():
        for x in r["bus1"]:
            L.append(f"| {case} | {x['bus']} | {_w(x, 4)} | {', '.join(f'{k} {v}' for k, v in x['cts'].items())} | {_n(x['maxCtA'])} |")
    L += ["", "## 6 TL2 零序过流按接地点投退", "",
          "TL2 的零序过流 L35-7 只在 GS35_2 投入的断面投入（定值区随接地点切换；tr4 07_protection_scheme 保护区 1 未配 TL2 零序过流）。"
          "只列 TL2 L35-7 原本无解的算例；其余算例原本有解，不投退。", ""]
    for case in need_gate:
        L.append(f"- {case}：" + "；".join(f"{k.replace('|', ' ')} {_w(v)}" for k, v in C[case]["tl2Gate"].items()))
    rest = [case for case, r in C.items() if r["tl2Gate"] and case not in need_gate]
    if rest:
        L.append(f"- {'、'.join(rest)}：TL2 L35-7 原本有解（{'；'.join(_w(C[c]['baseline'].get('TL2|L35-7')) for c in rest)}），不投退")
    L += ["", "## 说明", "",
          "- I-2、中电阻、小电阻都不是 tr4 的配置：窗口公式与系数是本仓库的假设，定值须由整定人员按装置说明书确认。",
          "- 负序方向元件在变流器电源下的可靠性（V2、I2 的最小门槛、电源负序阻抗呈阻性时的角度）未做校核，须向装置厂家确认。",
          "- 中电阻投入后单相接地电流不再被补偿，电弧不能自熄，须按投入时间校核电阻与接地变热容量、接触电压与跨步电压；"
          "小电阻接地要求单相接地即跳闸，不能带接地运行。煤矿井下供电对中性点接地方式另有规定（《煤矿安全规程》，未核对条款），"
          "改接地方式须先确认适用性。",
          "- 过渡电阻扫描只算单相接地；相间故障经过渡电阻（电弧电阻）对 V-1、I-2 的影响未扫描。", ""]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--runs", type=Path, default=ROOT / "out")
    ap.add_argument("--cases", default=",".join(DEFAULT_CASES))
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--markdown-only", action="store_true", help="只按 --out 下已有的 summary.json 重写 summary.md")
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    if a.markdown_only:
        s = json.loads((a.out / "summary.json").read_text(encoding="utf-8"))
    else:
        cases = [c for c in a.cases.split(",") if c]
        results = {c: scan_case(c, a.runs) for c in cases}
        des = design(results)
        for c in cases:
            results[c]["rf"].update(scan_rf_variants(c, a.runs, des))
            print(f"{c}：过渡电阻（三种接地）完成", flush=True)
        s = {"cases": results, "design": des,
             "params": {"x0CoilTxOhm": X0_COIL_TX, "x0LowROhm": X0_LOWR, "iRGridA": IR_GRID, "iNGridA": list(IN_GRID),
                        "rfGridOhm": RF_GRID}}
        (a.out / "summary.json").write_text(json.dumps(_clean(s), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (a.out / "summary.md").write_text(markdown(s), encoding="utf-8")
    return 0


def _clean(x):
    if isinstance(x, float):
        return None if not math.isfinite(x) else float(f"{x:.6g}")
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    return x


if __name__ == "__main__":
    raise SystemExit(main())

"""tr4-typical：备自投合闸后电动机再加速的临界惯量敏感性（Python 准稳态），与 tr4 转供后方式的保护定值对照。

场景同 ``restart.py``：主变 T1 失去 → 无压时间 t_d 后备自投合 BC10（开关位置取 tr4 的转供后方式，S1 G09、S3 G31）
→ 联切 ``shedOnTransfer`` 的负荷 → 失电段电动机再加速。计算由 ``tools/motor_accel.py`` 完成，本脚本只做批量、
取包络和对照。只算有备自投的并网方案 S1、S3（base、stress）；纯离网方案的构网储能限流不在模型内。

扫描（主表）：
  * 再加速组合：M1（T1 失去的实际工况）；M1+M2（两段同时再加速，上界，同 ``restart.py``）；
  * 外网等值电势：事故前求得值、设定值（同 ``restart.py``），按元件取两者的不利者（误动区间取并集）；
  * 负载：平方转矩（a = 0，风机、泵）、恒转矩（a = 1，输送机、破碎机），负载率 1；
  * 无压时间 t_d：0.3、0.5、0.8、1.1 s（tr4 电容器低电压保护 1.1 s 注明"躲备自投"，推断备自投在 1.1 s 内完成）；
  * 惯量 H（以电动机额定视在功率 S_rM 为基准）：0.05～20 s，对数等分 80 点，误动区间端点二分细化；
  * 电动机：典型（s_n 0.6%，T_LR/T_r 0.8，T_max/T_r 2.4），VC1 失压切除、未投回（同 ``restart.py``）。
敏感性（单因素，M1）：低启动转矩（T_LR/T_r 0.6）、高启动转矩（1.0）、额定转差 0.8%、负载率 0.8、VC1 投回。
保护元件：``restart.py`` 的 ``RELAYS`` 与 ``relay_elements``（tr4 ``07_settings.csv`` 转供后方式所在保护区）。
复压闭锁的低电压定值：tr4 推荐值低于 0.01（取下限 1.3×残压，非故障时永不开放）时按惯例 0.7 U_n，否则取 tr4 推荐值；
无解且注明改取低压侧 PT 的，电压取低压侧母线。返回系数：过流 0.95（tr4 k_re），低电压 1.05（假设）。

输出：--out 目录下 summary.json（全部结果）与 summary.md（主表、敏感性、M1+M2、加速时间、电动机拟合）。

    python cases/tr4-typical/accel.py --source ../cases/projects/tr4-typical --out cases/tr4-typical/accel
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DEFAULT_CASES = ("S1-base", "S1-stress", "S3-base", "S3-stress")
COMBOS = (("M1", ("M1",)), ("M1+M2", ("M1", "M2")))
T_D = (0.3, 0.5, 0.8, 1.1)
H_RANGE = (0.05, 20.0)
H_POINTS = (0.25, 0.5, 1.0, 2.0, 4.0, 8.0)
LOADS = {"平方转矩": {"a": 0.0, "lf": 1.0}, "恒转矩": {"a": 1.0, "lf": 1.0}}
BASE_VARIANT = "典型"
VARIANTS = {"典型": {"s_n": 0.006, "k_lr": 0.8, "k_max": 2.4},
            "低启动转矩": {"s_n": 0.006, "k_lr": 0.6, "k_max": 2.4},
            "高启动转矩": {"s_n": 0.006, "k_lr": 1.0, "k_max": 2.4},
            "额定转差 0.8%": {"s_n": 0.008, "k_lr": 0.8, "k_max": 2.4}}


def _load(name: str, path: Path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod   # dataclass 需要按模块名找到模块
    spec.loader.exec_module(mod)
    return mod


def modules():
    return _load("motor_accel", ROOT / "tools" / "motor_accel.py"), _load("tr4_restart", HERE / "restart.py")


def elements_for(R, settings: list[dict], post: str, u_block: float) -> tuple[list[dict], list[dict]]:
    """转供后方式所在保护区的相间过流、复压过流与过负荷元件（有定值的、未整定的分开）。"""
    els, unset = [], []
    for relay, (point, ubus, low) in R.RELAYS.items():
        for el in R.relay_elements(settings, relay, post, u_block):
            if el["kind"] == "uv":
                continue
            name = f"{relay} {el['function']}"
            if el.get("setA") is None:
                unset.append({"name": name, "status": el["status"]})
                continue
            e = {"name": name, "relay": relay, "function": el["function"], "kind": el["kind"], "point": point,
                 "setA": el["setA"], "tS": el["tS"], "basis": f"tr4 07_settings.csv（{post}，{el['zone']}）"}
            blk = el.get("block")
            if blk:
                u_tr4 = blk.get("setPu") if blk.get("setPu") is not None else blk.get("hiPu")
                conv = u_tr4 is None or u_tr4 < R.U_NEVER
                e["uSetPu"] = u_block if conv else u_tr4
                e["uBasis"] = (f"惯例 {u_block:g} U_n（tr4 推荐值 {u_tr4:.3g}，非故障时永不开放）" if conv and u_tr4 is not None
                               else (f"惯例 {u_block:g} U_n" if conv else "tr4 推荐值"))
                low_side = blk.get("setPu") is None and blk.get("lowSide") and low
                e["uBuses"] = list(low) if low_side else list(ubus)
            els.append(e)
    return els, unset


def _round(x, sig: int = 6):
    if isinstance(x, float):
        if not math.isfinite(x):
            return None if math.isnan(x) else "inf"
        return float(f"{x:.{sig}g}")
    if isinstance(x, dict):
        return {k: _round(v, sig) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_round(v, sig) for v in x]
    return x


def run_one(A, case_dir: Path, *, motor, combo: tuple, emf: str | None, cap_out: tuple, open_sw, close_sw, base: str,
            els: list[dict], loads: dict, t_ds=T_D) -> dict:
    """一次网络扫描（一个算例、组合、电势、电容器状态、电动机），各负载下的再加速与元件结果。"""
    motors = {mid: motor for mid in combo}
    tab = A.network_tables(case_dir, motors, points=sorted({e["point"] for e in els}), open_sw=open_sw,
                           close_sw=close_sw, cap_out=cap_out, mode_id=base,
                           **({"source_emf": emf} if emf else {}))
    out = {"network": {"slips": len(tab["slips"]), "sLo": float(min(tab["slips"])), "meta": tab["meta"],
                       "crossCheckMaxDvmPu": max((c["maxAbsDvmPu"] or 0.0) for c in tab["sweepCrossCheck"])
                       if tab["sweepCrossCheck"] else None,
                       "uMotorLockedPu": {m: float(v[0]) for m, v in tab["u"].items()},
                       "iLockedA": {p: float(v[0]) for p, v in tab["i"].items()},
                       "iRunningA": tab["running"]["i"]},
           "loads": {}}
    for lname, lp in loads.items():
        acc = A.Reacceleration(motor, A.Load(**lp), tab)
        out["loads"][lname] = {
            "load": lp, "slipPre": 1.0 - acc.w_pre,
            "elements": [A.summarize_element(acc, e, t_ds, H_POINTS, H_RANGE) for e in els],
            "acceleration": {f"{t:g}": {f"{h:g}": acc.acceleration(h, t) for h in (0.5, 1.0, 2.0, 4.0)} for t in t_ds}}
    return out


def union(intervals: list[list[dict]]) -> list[list]:
    """多组误动区间取并集：返回 [[lo, hi], …]，lo 为 None 记 0、hi 为 None 记无穷。"""
    segs = sorted(([x["hFrom"] or 0.0, x["hTo"] if x["hTo"] is not None else math.inf] for iv in intervals for x in iv))
    out = []
    for lo, hi in segs:
        if out and lo <= out[-1][1]:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return out


def fmt_iv(iv: list[list], lo_lim=H_RANGE[0], hi_lim=H_RANGE[1]) -> str:
    if not iv:
        return "不误动"
    parts = []
    for lo, hi in iv:
        a = f"≤{lo_lim:g}" if lo <= lo_lim * 1.0001 else f"{lo:.2f}"
        b = f"≥{hi_lim:g}" if (not math.isfinite(hi) or hi >= hi_lim * 0.9999) else f"{hi:.2f}"
        parts.append(f"{a}～{b}")
    return "、".join(parts)


def fmt_dur(d, t_s: float | None = None) -> str:
    """两位小数；未误动但舍入后不小于 t_s 时给三位，免得读成"最长 0.90 却不误动"。"""
    if d is None or d == "inf" or (isinstance(d, float) and not math.isfinite(d)):
        return "∞"
    if t_s is not None and d < t_s <= round(d, 2):
        return f"{d:.3f}"
    return f"{d:.2f}"


def check_case(A, R, src: Path, case_dir: Path, u_block: float, variants=VARIANTS, sens: bool = True,
               log=print) -> list[dict]:
    prov = json.loads((case_dir / "provenance.json").read_text(encoding="utf-8"))
    sid = prov["scheme"]
    modes = R._csv(src / "results" / sid / "02_modes.csv")
    settings = R._csv(src / "results" / sid / "07_settings.csv")
    topo = json.loads((case_dir / "binding.json").read_text(encoding="utf-8"))["topology"]
    base = topo["byFsmMode"].get("G") or topo["byFsmMode"]["I"]
    hit = R.post_transfer_mode(modes, base, list(topo["modes"][base]))
    if hit is None:
        raise SystemExit(f"{case_dir.name}：tr4 方式表中找不到 {R.LOST} 断开、{R.TIE} 合上的方式")
    post, open_sw, close_sw = hit
    els, unset = elements_for(R, settings, post, u_block)
    import pandapower as pp
    shunt = pp.from_json(str(case_dir / "network.json")).shunt
    cap_steps = {str(n): float(st) if bool(ins) else 0.0
                 for n, st, ins in zip(shunt["name"], shunt["step"], shunt["in_service"])}
    fitted = {k: A.motor_from_network(case_dir, "M1", **v) for k, v in variants.items()}
    runs = []
    plan = [(c, mots, BASE_VARIANT, R.CAP_OUT, LOADS, "主表") for c, mots in COMBOS]
    if sens:
        plan += [("M1", ("M1",), BASE_VARIANT, (), LOADS, "VC1 投回")]
        plan += [("M1", ("M1",), v, R.CAP_OUT, LOADS, v) for v in variants if v != BASE_VARIANT]
    for combo, mots, var, cap, loads, tag in plan:
        for emf in R.EMFS:
            res = run_one(A, case_dir, motor=fitted[var], combo=mots, emf=emf, cap_out=cap, open_sw=open_sw,
                          close_sw=close_sw, base=base, els=els,
                          loads=loads | ({"平方转矩·负载率 0.8": {"a": 0.0, "lf": 0.8},
                                          "恒转矩·负载率 0.8": {"a": 1.0, "lf": 0.8}} if tag == "主表" and combo == "M1" else {}))
            runs.append({"case": case_dir.name, "scheme": sid, "baseMode": base, "postMode": post, "open": open_sw,
                         "close": close_sw, "combo": combo, "sourceEmf": emf, "capOut": list(cap), "variant": var,
                         "tag": tag, **res})
            log(f"{case_dir.name:10} {combo:6} {emf:9} {tag:14} done", flush=True)
    return [{"case": case_dir.name, "scheme": sid, "postMode": post, "open": open_sw, "close": close_sw,
             "elements": els, "unset": unset, "capSteps": cap_steps, "capOut": list(R.CAP_OUT),
             "motors": {k: A.motor_report(m) for k, m in fitted.items()}, "runs": runs}]


def envelope(cases: list[dict]) -> list[dict]:
    """同一算例、组合、变体、电容器、负载、元件、t_d：两种电势的误动区间取并集，最长持续时间取大。"""
    out = []
    for c in cases:
        groups: dict[tuple, list] = {}
        for r in c["runs"]:
            for lname, L in r["loads"].items():
                for e in L["elements"]:
                    for row in e["byTd"]:
                        key = (r["combo"], r["tag"], lname, e["element"]["name"], row["tdS"])
                        groups.setdefault(key, []).append((r["sourceEmf"], row))
        for (combo, tag, lname, el, td), rows in groups.items():
            md = [x["maxDurationS"] for _, x in rows]
            md = [math.inf if (d == "inf" or d is None) else d for d in md]
            iv = union([x["tripIntervalsH"] for _, x in rows])
            out.append({"case": c["case"], "postMode": c["postMode"], "combo": combo, "tag": tag, "load": lname,
                        "element": el, "tdS": td, "tripIntervalsH": [[lo, (hi if math.isfinite(hi) else None)] for lo, hi in iv],
                        "maxDurationS": max(md),
                        "byEmf": {emf: {"tripIntervalsH": x["tripIntervalsH"], "maxDurationS": x["maxDurationS"],
                                        "maxAtH": x["maxAtH"]} for emf, x in rows}})
    return out


def _positive(d) -> bool:
    return d == "inf" or (isinstance(d, (int, float)) and d > 0)


def _el_meta(cases):
    return {(c["case"], e["name"]): e for c in cases for e in c["elements"]}


def markdown(cases: list[dict], env: list[dict], u_block: float) -> str:
    meta = _el_meta(cases)
    idx = {(e["case"], e["combo"], e["tag"], e["load"], e["element"], e["tdS"]): e for e in env}
    m0 = next(iter(cases[0]["motors"].values())) if cases else {}
    p_over_s = m0.get("eta", 1) * m0.get("cos_phi", 1) if m0 else 1.0
    lines = ["# 备自投合闸后电动机再加速：临界惯量敏感性（Python 准稳态）", "",
             "T1 失去 → 无压 t_d → 备自投合 BC10（开关位置取 tr4 转供后方式）→ 联切 shedOnTransfer → 失电段电动机再加速。"
             "表中\"误动区间\"是该元件会误动（启动持续时间 ≥ t_s）的惯量 H 范围，H 以电动机额定视在功率 S_rM 为基准"
             f"（以 P_rM 为基准时除以 η_r·cosφ_r = {p_over_s:.3f}）；扫描范围 {H_RANGE[0]:g}～{H_RANGE[1]:g} s。"
             "两种外网等值电势取不利者（区间取并集）。\"最长\"是扫描范围内启动持续时间的最大值，∞ 表示电动机停滞或稳态电流"
             "不返回。", "",
             f"复压闭锁的低电压定值按 tr4 推荐值，推荐值约为 0（永不开放）时按惯例 {u_block:g} U_n；返回系数：过流 0.95，低电压 1.05。", ""]
    tds = sorted({e["tdS"] for e in env})

    def table(combo, tag, loads, title, note=None):
        rows = []
        for c in cases:
            for el in [e["name"] for e in c["elements"]]:
                for lname in loads:
                    cells = [idx.get((c["case"], combo, tag, lname, el, td)) for td in tds]
                    if not any(x and _positive(x["maxDurationS"]) for x in cells):
                        continue
                    e = meta[(c["case"], el)]
                    st = f"{e['setA']:.0f} A / {e['tS']:g} s" + (f"，U < {e['uSetPu']:.2g}" if e.get("uSetPu") else "")
                    rows.append(f"| {c['case']}（{c['postMode']}） | {el} | {st} | {lname} | " + " | ".join(
                        f"{fmt_iv(x['tripIntervalsH'] and [[lo, hi if hi is not None else math.inf] for lo, hi in x['tripIntervalsH']])}；最长 {fmt_dur(x['maxDurationS'], e['tS'])}"
                        if x else "—" for x in cells) + " |")
        out = [f"## {title}", ""] + ([note, ""] if note else [])
        if not rows:
            return out + ["各元件在全部扫描条件下都不启动。", ""]
        return out + [f"| 算例（转供后方式） | 元件 | 定值 | 负载 | " + " | ".join(f"t_d = {t:g} s" for t in tds) + " |",
                      "|---|---|---|---|" + "---|" * len(tds)] + rows + [""]

    lines += table("M1", "主表", ["平方转矩", "恒转矩"], "M1 再加速（T1 失去的实际工况）：误动区间（H，s）；最长启动持续时间（s）",
                   "电动机：典型（s_n 0.6%，T_LR/T_r 0.8，T_max/T_r 2.4）；负载率 1；VC1 未投回。只列至少在一种条件下启动的元件。")
    lines += table("M1", "主表", ["平方转矩·负载率 0.8", "恒转矩·负载率 0.8"], "M1：负载率 0.8")
    idle = [c for c in cases if c["capOut"] and all(c["capSteps"].get(n, 1.0) == 0.0 for n in c["capOut"])]
    for tag in [t for t in VARIANTS if t != BASE_VARIANT] + ["VC1 投回"]:
        note = None
        if tag == "VC1 投回" and idle:
            note = "；".join(f"{c['case']}：算例中 {'、'.join(c['capOut'])} 档位为 0（tr4 该方案未投电容器）" for c in idle) + \
                "，本节与主表相同。"
        lines += table("M1", tag, ["平方转矩", "恒转矩"], f"敏感性（M1）：{tag}", note)
    lines += table("M1+M2", "主表", ["平方转矩", "恒转矩"], "M1+M2 同时再加速（上界，不是 T1 失去的工况）")
    # 加速时间
    lines += ["## 加速时间与等效堵转发热（M1，典型电动机，VC1 未投回）", "",
              "t_acc：合闸到转差降到 1.2 倍终值的时间；t_eq：∫(I/I_LR)²dt，等效堵转秒数（电动机热累积的粗略量度）。"
              "两种电势分列（事故前 / 设定值）。", "",
              "| 算例 | 负载 | t_d s | H = 0.5 | H = 1 | H = 2 | H = 4 |", "|---|---|---|---|---|---|---|"]
    for c in cases:
        runs = {r["sourceEmf"]: r for r in c["runs"] if r["combo"] == "M1" and r["tag"] == "主表"}
        for lname in ("平方转矩", "恒转矩"):
            for td in (0.5, 1.1):
                cells = []
                for h in ("0.5", "1", "2", "4"):
                    vals = []
                    for emf in ("pre-event", "setpoint"):
                        a = runs[emf]["loads"][lname]["acceleration"][f"{td:g}"][h]
                        vals.append("停滞" if a.get("tAccS") in ("inf", None) else f"{a['tAccS']:.2f}（{a['tEqLockedS']:.2f}）")
                    cells.append(" / ".join(vals))
                lines.append(f"| {c['case']} | {lname} | {td:g} | " + " | ".join(cells) + " |")
    lines += ["", "单元格：t_acc（t_eq），s。", ""]
    # 电动机拟合
    lines += ["## 电动机等值电路（双笼拟合）", "",
              "铭牌取自算例网络（P_rM 2.5 MW、η_r 91%、cosφ_r 0.82、I_LR/I_rM 6、U_rM 10.5 kV）；其余为假设。"
              "硬约束逐项复现（残差列）；T_max 在可行范围内取目标值，达不到时取最接近值（\"调整\"）。", "",
              "| 变体 | s_n | T_LR/T_r | T_max/T_r 目标 → 实现（可行范围） | 临界转差 | 堵转 R/X（端口，含 G_fe） | G_fe p.u. | 硬约束残差 |",
              "|---|---|---|---|---|---|---|---|"]
    if cases:
        for k, m in cases[0]["motors"].items():
            f = m["fit"]
            a = f["achieved"]
            lines.append(f"| {k} | {f['targets']['sN']:.1%} | {a['kLr']:.2f} | {f['targets']['kMax']:g} → {a['kMax']:.2f}"
                         f"{'（调整）' if f['kMaxAdjusted'] else ''}（{f['kMaxFeasible'][0]:.2f}～{f['kMaxFeasible'][1]:.2f}） | "
                         f"{a['sBreakdown']:.4f} | {a['rxLockedRotor']:.3f} | {a['gFe']:.4f} | {f['maxHardResidual']:.1e} |")
    lines += ["", "## 未整定的元件（tr4 无解，不参与判定）", ""]
    for c in cases:
        if c["unset"]:
            lines.append(f"- {c['case']}（{c['postMode']}）：" + "、".join(f"{u['name']}（{u['status']}）" for u in c["unset"]))
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--cases", default=",".join(DEFAULT_CASES))
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--no-sensitivity", action="store_true")
    ap.add_argument("--markdown-only", action="store_true", help="只按 --out 下已有的 summary.json 重写 summary.md")
    a = ap.parse_args(argv)
    if a.markdown_only:
        summary = json.loads((a.out / "summary.json").read_text(encoding="utf-8"))
        (a.out / "summary.md").write_text(markdown(summary["cases"], summary["envelope"], summary["uLvBlockPu"]),
                                          encoding="utf-8")
        return 0
    base = json.loads((a.source / "schemes" / "base.json").read_text(encoding="utf-8"))
    u_block = float(base["protection"]["u_lv_block_pu"])
    A, R = modules()
    cases = []
    for name in [c for c in a.cases.split(",") if c]:
        cases += check_case(A, R, a.source, HERE / name, u_block, sens=not a.no_sensitivity)
    env = envelope(cases)
    a.out.mkdir(parents=True, exist_ok=True)
    summary = {"scenario": {"lost": R.LOST, "tie": R.TIE, "combos": dict(COMBOS), "sourceEmf": list(R.EMFS),
                            "tdS": list(T_D), "hRangeS": list(H_RANGE), "hBasis": "S_rM", "loads": LOADS,
                            "variants": VARIANTS, "baseVariant": BASE_VARIANT, "kRe": A.K_RE, "kU": A.K_U},
               "uLvBlockPu": u_block, "tool": "tools/motor_accel.py", "envelope": _round(env), "cases": _round(cases)}
    (a.out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (a.out / "summary.md").write_text(markdown(_round(cases), _round(env), u_block), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

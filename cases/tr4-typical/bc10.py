"""tr4-typical：S3 备自投转供后 BC10 再加速误动的三种处置（v9），给出与惯量无关的整定条件并逐项验证。

问题（REPORT 结论 5，v7）：T1 失去 → 无压 t_d → 备自投合 BC10（tr4 转供后方式 G31）→ 失电段 L1 的电动机 M1 再加速。
BC10 充电/过流 687 A / 0.9 s 在恒转矩负载、低惯量时误跳，平方转矩负载在 t_d 1.1 s 时余量只有 0.05～0.09 s；
误动区间随惯量 H、t_d、负载类型和电动机参数变化，现阶段都没有厂家数据。决定 6（v7 默认）：三种处置都算，
(a) 复压闭锁为主，(b) 按动态合闸电流整定为备用，(c) 缩短 t_d 作为改善；决定 4(b)：处置须与惯量无关
（H 0.05～20 s、两种负载都不误动）；决定 5(c)：M1 参与再加速（电动机低电压保护 9 s，t_d ≤ 1.1 s）与不参与
（低电压保护约 0.5 s，t_d 超过它时 M1 已跳开）两种都算。

方法（网络与电动机模型同 v7 cases/tr4-typical/accel.py，计算由 tools/motor_accel.py 完成）：
  再加速全过程的电流、电压随转差单调或近似单调：合闸时转差越大，流过 BC10 的电流越大、母线电压越低，极值在堵转
  （s = 1），所以用整条转差扫描的极值整定，结果对任何 H、t_d、负载类型都成立（惰行只改变合闸转差，不会超出 s = 1）。
  (a) 复压闭锁：U_close,min = 转差扫描中 min(U_L1, U_L2) 的最小值（BC10 的 PT 取两段中较低者，同 restart.py）。
      U_set ≤ U_close,min / (K_rel27·K_u)，K_rel27 = 1.15（tr4 k_rel_27），K_u = 1.05（低电压返回系数，同 v7 假设）。
      满足时低电压元件在再加速中不开放；复合电压的负序元件对称再加速时不开放。电流元件可降到 tr4 的复压闭锁过流
      电流元件 458 A（躲负荷、不乘自启动系数）。故障侧：tr4 低电压元件下限 = 区末两相故障残压 × 1.3 ≈ 0。
  (b) 按动态合闸电流整定：I_op ≥ K_rel·I_close,max / K_re，I_close,max = 转差扫描中流过 BC10 的电流最大值，
      K_rel = 1.2（tr4 k_rel_III），K_re = 0.95（tr4 k_re）。灵敏度上限两种：tr4 保护区 3 的 hi（G05、G27 的正向故障）；
      G31 合于 L1 故障：tr4 06_fault_levels 该方式 L1 两相最小（第二层下界）/ k_sen_main。
  (c) 缩短 t_d：现定值 687 A / 0.9 s 在 t_d = 0.1、0.2、0.3、0.5、0.8、1.1 s 的误动区间（H 0.05～20 s）。
  M1 不参与（低电压保护 t_UV = 0.5 s，假设）：t_d > t_UV 时 M1 已跳开，合闸只带静负荷；BC10 电流取转供后稳态
      （电动机按正常运行计入，是静负荷电流的上界），与返回值 0.95 × 定值比较。t_d ≤ t_UV 按参与计（取不利）。
  验证：每个整定值都用 motor_accel.trip_intervals 在 H 0.05～20 s（80 点 + 端点二分）、两种负载、两种外网电势、
      全部 t_d 上复核，"不误动"须逐项成立。

输入：--source tr4-typical 目录（results/<S>/02_modes.csv、07_settings.csv、06_fault_levels.csv，schemes/base.json）；
      --cases 算例目录名（默认 S3-base、S3-stress；S1 的 BC10 在 G09 无定值（tr4 无解），--cases 加上 S1 时只给参考量）。
输出：--out 目录下 summary.json、summary.md。
假设与适用范围：同 accel.py（准稳态、双笼拟合的典型电动机 s_n 0.6%、T_LR/T_r 0.8、T_max/T_r 2.4，负载率 1，
      VC1 失压切除未投回，两种外网等值电势取不利者）；M1+M2 两段同时再加速是上界，不是 T1 失去的工况，只作参考；
      电动机低电压保护时间是假设（9 s、0.5 s 两档），不同时限的配合须按现场定值；不计合闸瞬间的直流分量与残压相位差
      （冲击电流的首个周波可能高于准稳态的堵转值，带 0.9 s 延时的元件不受影响，速断或后加速段须另核）。
验算：summary.md “手算核对”一节——堵转电流 ≈ I_LR·u + 静负荷电流（相量和取模的上界），与扫描极值对照。

    python cases/tr4-typical/bc10.py --source ../cases/projects/tr4-typical --out cases/tr4-typical/bc10
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import accel as AC  # noqa: E402

DEFAULT_CASES = ("S3-base", "S3-stress")
T_D = (0.1, 0.2, 0.3, 0.5, 0.8, 1.1)
T_UV_TRIP_S = 0.5      # M1 不参与：电动机低电压保护动作时间（决定 5(c)，假设）
T_UV_STAY_S = 9.0      # M1 参与：电动机低电压保护动作时间（决定 5(c)，假设）
LOADS = {"平方转矩": {"a": 0.0, "lf": 1.0}, "恒转矩": {"a": 1.0, "lf": 1.0}}
COMBOS = (("M1", ("M1",)), ("M1+M2", ("M1", "M2")))
POINT, UBUSES = "switch:BC10", ("L1", "L2")


def _csv(p: Path) -> list[dict]:
    with open(p, encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def tr4_bc10(src: Path, sid: str, post: str) -> dict:
    """tr4 07_settings 中转供后方式所在保护区 BC10 的充电/过流、复压闭锁过流，06_fault_levels 中该方式 L1 两相最小。"""
    rows = [r for r in _csv(src / "results" / sid / "07_settings.csv")
            if r["relay"] == "BC10" and post in r["modes"].split("、")]
    get = lambda fn: next((r for r in rows if r["function"] == fn), None)  # noqa: E731
    oc, ocv_i, ocv_u = get("充电/过流"), get("复压闭锁过流（电流元件）"), get("复压闭锁过流（低电压元件）")
    def f(r, k):
        try:
            return float(r[k]) if r and r[k] not in ("", None) else None
        except ValueError:
            return None
    fl = next((r for r in _csv(src / "results" / sid / "06_fault_levels.csv") if r["mode"] == post and r["bus"] == "L1"), None)
    ik2 = min(float(fl["2ph_L1_min_ka"]), float(fl["2ph_L2_lo_ka"])) if fl else None
    return {"zone": oc["zone"] if oc else None, "postMode": post,
            "oc": {"lo": f(oc, "lo"), "hi": f(oc, "hi"), "setA": f(oc, "recommended"), "tS": f(oc, "t_s"),
                   "status": oc and oc["status"], "infeasibleModes": oc and oc["infeasible_modes"]},
            "ocvI": {"lo": f(ocv_i, "lo"), "hi": f(ocv_i, "hi"), "setA": f(ocv_i, "recommended"), "tS": f(ocv_i, "t_s")},
            "ocvU": {"lo": f(ocv_u, "lo"), "hi": f(ocv_u, "hi"), "setPu": f(ocv_u, "recommended")},
            "ik2L1MinKA": ik2}


def extremes(tab: dict) -> dict:
    """转差扫描的极值：BC10 电流最大、BC10 PT 电压（两段较低者）最小，及其所在转差；转供后稳态（电动机运行）。"""
    import numpy as np
    i = np.asarray(tab["i"][POINT], dtype=float)
    u = np.min(np.vstack([np.asarray(tab["vm"][b], dtype=float) for b in UBUSES]), axis=0)
    ki, ku = int(np.nanargmax(i)), int(np.nanargmin(u))
    run = tab["running"]
    u_run = min(run["vmPu"][b] for b in UBUSES) if run.get("vmPu") else None
    return {"iCloseMaxA": float(i[ki]), "slipAtImax": float(tab["slips"][ki]), "uCloseMinPu": float(u[ku]),
            "slipAtUmin": float(tab["slips"][ku]), "iLockedA": float(i[0]), "uLockedPu": float(u[0]),
            "uMotorLockedPu": {m: float(v[0]) for m, v in tab["u"].items()},
            "iRunningA": (run.get("i") or {}).get(POINT), "uRunningPu": u_run}


def verify(A, acc_by_emf: dict, el: dict, t_ds) -> dict:
    """el 在全部 t_d、两种电势下的误动区间（并集）与最长启动持续时间。"""
    import numpy as np
    out = {}
    hs = np.geomspace(*AC.H_RANGE, 80)
    for td in t_ds:
        ivs, longest, pick = [], 0.0, False
        for acc in acc_by_emf.values():
            ivs.append(A.trip_intervals(acc, el, td, AC.H_RANGE))
            d = [acc.element(el, float(h), td)["durationS"] for h in hs]
            longest = max(longest, max(d))
            pick = pick or max(d) > 0
        u = AC.union(ivs)
        out[f"{td:g}"] = {"tripIntervalsH": [[lo, hi if math.isfinite(hi) else None] for lo, hi in u],
                          "maxDurationS": longest, "picksUp": pick}
    return out


def check_case(A, R, src: Path, case_dir: Path, base_json: dict, log=print) -> dict:
    prov = json.loads((case_dir / "provenance.json").read_text(encoding="utf-8"))
    sid = prov["scheme"]
    modes = R._csv(src / "results" / sid / "02_modes.csv")
    topo = json.loads((case_dir / "binding.json").read_text(encoding="utf-8"))["topology"]
    base = topo["byFsmMode"].get("G") or topo["byFsmMode"]["I"]
    hit = R.post_transfer_mode(modes, base, list(topo["modes"][base]))
    if hit is None:
        raise SystemExit(f"{case_dir.name}：tr4 方式表中找不到 {R.LOST} 断开、{R.TIE} 合上的方式")
    post, open_sw, close_sw = hit
    P = base_json["protection"]
    k_rel_oc, k_re, k_rel27, k_u = float(P["k_rel_III"]), float(P["k_re"]), float(P["k_rel_27"]), A.K_U
    k_sen = float(P["k_sen_main"])
    t4 = tr4_bc10(src, sid, post)
    motor = A.motor_from_network(case_dir, "M1", **AC.VARIANTS[AC.BASE_VARIANT])
    res = {"case": case_dir.name, "scheme": sid, "baseMode": base, "postMode": post, "open": open_sw, "close": close_sw,
           "tr4": t4, "motor": A.motor_report(motor), "combos": {}}
    for combo, mots in COMBOS:
        tabs, accs = {}, {lname: {} for lname in LOADS}
        for emf in R.EMFS:
            tab = A.network_tables(case_dir, {m: motor for m in mots}, points=[POINT], open_sw=open_sw, close_sw=close_sw,
                                   cap_out=R.CAP_OUT, mode_id=base, source_emf=emf)
            tabs[emf] = extremes(tab)
            for lname, lp in LOADS.items():
                accs[lname][emf] = A.Reacceleration(motor, A.Load(**lp), tab)
            log(f"{case_dir.name:10} {combo:6} {emf:9} 网络表完成", flush=True)
        i_max = max(t["iCloseMaxA"] for t in tabs.values())
        u_min = min(t["uCloseMinPu"] for t in tabs.values())
        i_run = max((t["iRunningA"] or 0.0) for t in tabs.values())
        u_set_max = u_min / (k_rel27 * k_u)
        i_op_min = k_rel_oc * i_max / k_re
        hi_l1 = None if t4["ik2L1MinKA"] is None else 1000.0 * t4["ik2L1MinKA"] / k_sen
        # tr4 保护区的上限来自区内有解的方式（指向 L2 的正向故障）；区内全部方式无解（S1 G09）时不作约束
        zone_hi = t4["oc"]["hi"] if t4["oc"]["status"] != "无解" else None
        his = [x for x in (zone_hi, hi_l1) if x is not None]
        # 复压闭锁的电流元件取 tr4 推荐值；tr4 无解（S1 G09）时按其下限（躲负荷）假设
        i_ocv = next(x for x in (t4["ocvI"]["setA"], t4["ocvI"]["lo"], t4["oc"]["setA"], t4["oc"]["lo"]) if x is not None)
        designs = {
            "(a) 复压闭锁（设计值）": {"point": POINT, "setA": i_ocv, "tS": t4["oc"]["tS"],
                                "uSetPu": round(math.floor(u_set_max * 100) / 100, 2), "uBuses": list(UBUSES)},
            "(a') 复压闭锁 0.7 U_n（惯例）": {"point": POINT, "setA": i_ocv,
                                         "tS": t4["oc"]["tS"], "uSetPu": float(P["u_lv_block_pu"]), "uBuses": list(UBUSES)},
            "(b) 按动态合闸电流": {"point": POINT, "setA": math.ceil(i_op_min / 10.0) * 10.0, "tS": t4["oc"]["tS"]},
        }
        if t4["oc"]["setA"] is not None:
            designs = {"现状（tr4 充电/过流）": {"point": POINT, "setA": t4["oc"]["setA"], "tS": t4["oc"]["tS"]}} | designs
        checks = {}
        for name, el in designs.items():
            checks[name] = {"element": el, "byLoad": {lname: verify(A, accs[lname], el, T_D) for lname in LOADS}}
            ok = all(not v["tripIntervalsH"] for L in checks[name]["byLoad"].values() for v in L.values())
            checks[name]["noTripAll"] = ok
            log(f"{case_dir.name:10} {combo:6} {name}：{'全部不误动' if ok else '有误动区间'}", flush=True)
        res["combos"][combo] = {
            "byEmf": tabs, "iCloseMaxA": i_max, "uCloseMinPu": u_min, "iRunningMaxA": i_run,
            "a": {"uSetMaxPu": u_set_max, "kRel27": k_rel27, "kU": k_u, "uConventionPu": float(P["u_lv_block_pu"]),
                  "conventionOk": float(P["u_lv_block_pu"]) <= u_set_max,
                  "conventionMargin": u_min / float(P["u_lv_block_pu"]),
                  "faultLoPu": t4["ocvU"]["lo"]},
            "b": {"iOpMinA": i_op_min, "kRel": k_rel_oc, "kRe": k_re, "hiTr4ZoneA": t4["oc"]["hi"],
                  "tr4ZoneStatus": t4["oc"]["status"], "hiCloseOnL1A": hi_l1,
                  "feasible": bool(his) and i_op_min <= min(his), "marginToHi": (min(his) / i_op_min) if his else None},
            "staticOnly": {"tUvS": T_UV_TRIP_S, "iRunningMaxA": i_run,
                           "resetA": None if t4["oc"]["setA"] is None else k_re * t4["oc"]["setA"],
                           "picksUp": None if t4["oc"]["setA"] is None else i_run > t4["oc"]["setA"]},
            "checks": checks}
    return res


# ---------------------------------------------------------------- 报告
def _iv(v: dict) -> str:
    if not v["tripIntervalsH"]:
        return "不误动"
    return AC.fmt_iv([[lo, hi if hi is not None else math.inf] for lo, hi in v["tripIntervalsH"]])


def _dur(d) -> str:
    return AC.fmt_dur(d)


def markdown(s: dict) -> str:
    L = ["# S3 转供后 BC10 再加速误动的处置（v9，Python 准稳态）", "",
         "T1 失去 → 无压 t_d → 备自投合 BC10（tr4 转供后方式）→ 失电段电动机再加速。整定按转差扫描的极值（堵转），"
         "所以对任何惯量 H、t_d、负载类型成立；每个整定值再用 H 0.05～20 s、两种负载、两种外网电势、全部 t_d 逐项复核。"
         "M1 是 T1 失去的实际工况；M1+M2 两段同时再加速是上界，只作参考。", ""]
    # 结论表
    L += ["## 整定条件（与惯量无关）", "",
          "| 算例（转供后） | 组合 | 堵转时 BC10 电流 I_close,max | 最低 PT 电压 U_close,min | (a) U_set 上限 = U_close,min/(1.15×1.05) | "
          "惯例 0.7 U_n 的裕度 U_close,min/0.7（须 ≥ 1.21） | (b) I_op 下限 = 1.2×I_close,max/0.95 | 灵敏度上限（tr4 区 3 / 合于 L1 故障） | (b) 可行 | 转供后稳态电流 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for c in s["cases"]:
        for combo, x in c["combos"].items():
            a, b = x["a"], x["b"]
            zh = "—" if b["hiTr4ZoneA"] is None else (f"{b['hiTr4ZoneA']:.0f} A" + (
                "（区内全部方式无解，不作约束）" if b.get("tr4ZoneStatus") == "无解" else ""))
            his = zh + " / " + ("—" if b["hiCloseOnL1A"] is None else f"{b['hiCloseOnL1A']:.0f} A")
            L.append(f"| {c['case']}（{c['postMode']}） | {combo} | {x['iCloseMaxA']:.0f} A | {x['uCloseMinPu']:.3f} | "
                     f"{a['uSetMaxPu']:.3f} | {a['conventionMargin']:.2f}（{'够' if a['conventionOk'] else '不够'}） | "
                     f"{b['iOpMinA']:.0f} A | {his} | "
                     f"{'是' if b['feasible'] else '否'}（上限 / 下限 = {b['marginToHi']:.2f}） | {x['iRunningMaxA']:.0f} A |")
    L += ["", "两种外网电势取不利者（电流取大、电压取小）。灵敏度上限：tr4 07_settings 保护区 3 的 hi（G05、G27 的正向故障），"
          "以及转供后方式（S3 G31、S1 G09）合于 L1 故障时流过 BC10 的两相最小电流 / 1.5（tr4 06_fault_levels，"
          "L1 侧没有电源，故障电流全部经 BC10）。", ""]
    # 逐项复核
    for c in s["cases"]:
        for combo, x in c["combos"].items():
            L += [f"## 复核：{c['case']}（{c['postMode']}），{combo}", "",
                  "误动区间（H，s，S_rM 基准）；括号内为扫描范围内最长启动持续时间（s），∞ 为停滞或不返回。", "",
                  "| 整定 | 负载 | " + " | ".join(f"t_d = {t:g} s" for t in T_D) + " |",
                  "|---|---|" + "---|" * len(T_D)]
            for name, ch in x["checks"].items():
                el = ch["element"]
                st = f"{el['setA']:.0f} A / {el['tS']:g} s" + (f"，U < {el['uSetPu']:.2f}" if el.get("uSetPu") else "")
                for lname, rows in ch["byLoad"].items():
                    L.append(f"| {name}：{st} | {lname} | " + " | ".join(
                        f"{_iv(rows[f'{t:g}'])}（{_dur(rows[f'{t:g}']['maxDurationS'])}）" for t in T_D) + " |")
            L.append("")
    # M1 不参与
    L += ["## M1 不参与再加速（电动机低电压保护约 0.5 s，假设）", "",
          f"t_d > {T_UV_TRIP_S:g} s 时 M1 在合闸前已被自身低电压保护切除，BC10 只带静负荷；表中电流是转供后稳态（电动机按"
          "正常运行计入，是静负荷电流的上界）。t_d ≤ 0.5 s 按参与计（同上节 M1）。", "",
          "| 算例 | 转供后稳态 BC10 电流 | 现定值 / 返回值 | 启动 | t_d 0.1～0.5 s | t_d 0.8、1.1 s |", "|---|---|---|---|---|---|"]
    for c in s["cases"]:
        x = c["combos"]["M1"]
        so = x["staticOnly"]
        if so["resetA"] is None:
            L.append(f"| {c['case']} | {so['iRunningMaxA']:.0f} A | tr4 无定值 | — | — | — |")
            continue
        cur = x["checks"].get("现状（tr4 充电/过流）")
        part = "；".join(f"{lname} " + "、".join(_iv(rows[f'{t:g}']) for t in T_D if t <= T_UV_TRIP_S)
                        for lname, rows in cur["byLoad"].items()) if cur else "—"
        L.append(f"| {c['case']} | {so['iRunningMaxA']:.0f} A | {so['resetA'] / s['kRe']:.0f} / {so['resetA']:.0f} A | "
                 f"{'是' if so['picksUp'] else '否'} | 参与：{part} | 不参与：不启动 |")
    L += ["", "代价：t_d 超过 0.5 s 时 M1 每次转供都被切除，要靠工艺顺序重启；低电压保护时间须与 t_d 的最小值配合"
          "（两者接近时谁先谁后取决于定值误差，按参与计）。", ""]
    # 手算
    L += ["## 手算核对", "",
          "合闸瞬间（堵转）流过 BC10 的电流夹在两个手算量之间：下界只计 M1 的堵转电流 I_LR·u_M（u_M 为堵转时端电压，"
          "取扫描值）；上界再同相加上转供后稳态电流（含 M1 正常运行的功率，静负荷与电动机电流实际不同相）。"
          "I_rM = P_rM/(√3·U_rM·η·cosφ)，I_LR/I_rM 取网络铭牌。", "",
          "| 算例 | 组合 | I_rM | u_M（堵转） | 下界 I_LR·u_M | 转供后稳态 | 上界 | 扫描极值 | 在区间内 |",
          "|---|---|---|---|---|---|---|---|---|"]
    for c in s["cases"]:
        m = c["motor"]
        i_rm = 1000.0 * m["p_mech_mw"] / (math.sqrt(3.0) * m["u_kv"] * m["eta"] * m["cos_phi"])
        for combo, x in c["combos"].items():
            n = 2 if combo == "M1+M2" else 1
            um = min(min(t["uMotorLockedPu"].values()) for t in x["byEmf"].values())
            lr = m["i_lr"] * i_rm * um
            stat = x["iRunningMaxA"]
            ok = lr <= x["iCloseMaxA"] <= lr + stat
            L.append(f"| {c['case']} | {combo} | {i_rm:.1f} A | {um:.3f} | {lr:.0f} A{'（只计 M1，M2 不经 BC10）' if n == 2 else ''} | "
                     f"{stat:.0f} A | {lr + stat:.0f} A | {x['iCloseMaxA']:.0f} A | {'是' if ok else '否'} |")
    L += ["", "M1+M2 时 M2 由 T2 直接供电，不经 BC10，只通过压降使 M1 的电流变小，所以 M1+M2 的 I_close,max 反而小于 M1；"
          "电压类判据（复压闭锁）以 M1+M2 更严。", ""]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--cases", default=",".join(DEFAULT_CASES))
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--markdown-only", action="store_true")
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    if a.markdown_only:
        s = json.loads((a.out / "summary.json").read_text(encoding="utf-8"))
    else:
        base_json = json.loads((a.source / "schemes" / "base.json").read_text(encoding="utf-8"))
        A, R = AC.modules()
        cases = [check_case(A, R, a.source, HERE / c, base_json) for c in a.cases.split(",") if c]
        s = {"scenario": {"tdS": list(T_D), "hRangeS": list(AC.H_RANGE), "loads": LOADS, "tUvTripS": T_UV_TRIP_S,
                          "tUvStayS": T_UV_STAY_S, "variant": AC.VARIANTS[AC.BASE_VARIANT], "capOut": list(R.CAP_OUT),
                          "sourceEmf": list(R.EMFS)},
             "kRe": float(base_json["protection"]["k_re"]), "tool": "tools/motor_accel.py", "cases": AC._round(cases)}
        (a.out / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (a.out / "summary.md").write_text(markdown(s), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""电动机再加速与临界惯量：备自投合闸后，失电段电动机再加速期间保护会不会误动（Python 准稳态敏感性）。

用途：没有厂家数据和动态仿真软件之前，把"备自投合闸后电动机再加速，合上的母联和剩余主变的过流元件会不会动作"
写成惯量 H、无压时间 t_d、负载转矩特性和电动机转矩特性的函数，给出每个元件的误动区间（临界惯量）。
它不是 RMS/EMT 仿真的替代：结果离临界值越近，越要用厂家数据做动态校核。

方法：
  1. 电动机：双笼等值电路（定子 R_s + jX_s；励磁 jX_m；启动笼 R_st/s + jX_st 与运行笼 R_run/s + jX_run 并联），
     端口并联恒定电导 G_fe，代表电路之外的铁耗、机械损耗与杂散损耗，使额定点输入功率等于 P_rM/η_r。
     标幺基准：电压 U_rM，功率 S_rM = P_rM/(η_r·cosφ_r)，转矩 S_rM/ω_s。
     拟合（``fit_motor``）：额定转差 s_n 下 |I| = 1、cosφ = cosφ_r、电磁转矩 = 额定转矩 T_r = η_r·cosφ_r/(1 − s_n)；
     堵转 |I| = I_LR/I_rM、转矩 = k_LR·T_r。闭合条件 X_s = X_st，比值 X_run/X_st 作为一维族参数，取最大转矩最接近
     k_max·T_r 的一员。I_LR/I_rM = 6 时 k_max 有下限（s_n = 0.5% 约 2.2～2.7，s_n 越大越高），达不到时取可行的
     最接近值并标注 ``kMaxAdjusted``。
  2. 网络：``tools/motor_restart.snapshot`` 的转供后网络。再加速的电动机在各转差下按等值电路的恒阻抗接入
     （``sweep``），逐点求潮流，得到电动机端电压和各保护测点的电流、电压随转差的变化（``network_tables``）。
  3. 机械方程：2H·dω/dt = T_e(s)·u² − T_L(ω)，s = 1 − ω。H 以 S_rM 为基准（IEEE 399 的写法），另给以 P_rM
     为基准的 H_P = H·S_rM/P_rM。t_d 内电动机断电，按负载转矩惰行（解析解，``Load.coast``）；合闸后再加速。
     f(ω) = T_e·u² − T_L 与 H 无关，从 ω_a 到 ω_b 的时间是 2H·∫dω/f(ω)：同一张积分表给出任意 H 的结果，
     临界惯量可直接二分（``Reacceleration``、``trip_intervals``）。
  4. 保护（``Reacceleration.element``）：合闸瞬间测点电流超过定值即启动，降到 k_re·定值以下返回（返回系数 k_re，
     tr4 取 0.95）。复压闭锁的还要电压低于低电压定值，电压升到 k_u·定值以上即返回（k_u 默认 1.05，假设）。
     启动持续时间 ≥ t_s 判误动；电动机停滞（f ≤ 0）或稳态电流仍在返回值以上时持续时间记为无穷。

输入：workflow 算例目录与转供动作（同 ``tools/motor_restart.py``），电动机铭牌（取自网络 ``motor`` 元件：P_rM、η_r、
      cosφ_r、I_LR/I_rM、U_rM）与假设（s_n、k_LR、k_max、R_s），负载（恒转矩比例 a、负载率），保护元件
      （测点、定值、t_s、低电压闭锁），t_d 与 H 的扫描范围。
输出：JSON。电动机拟合报告（目标值与实现值、最大转矩与所在转差、最小加速转矩、堵转端口 R/X（含 G_fe）、G_fe），网络表摘要，
      各 t_d 下的惰行终速、各元件的误动区间与若干 H 下的启动持续时间、加速时间与等效堵转发热时间。

假设与适用范围：
  * 准稳态：网络与电动机电气量瞬时跟随转差，不计电磁暂态、合闸瞬间的直流分量和残压相位差，不计磁路饱和
    （堵转电抗饱和会使启动电流更大）；
  * 失压期间电动机断电惰行，不计残压向同段其余负荷倒送（会加快减速，偏乐观）和电动机自身低电压保护的动作；
  * 各再加速电动机参数相同、按同一转差变化，端电压取其中最低者（偏慢）；
  * 其余负荷按恒功率，有载调压不动作，外网等值与电容器投切同 ``motor_restart``；
  * 负载转矩 T_L = 负载率·T_r·(a + (1 − a)·(ω/ω_n)²)，ω_n = 1 − s_n；a = 0 为平方转矩（风机、泵），
    a = 1 为恒转矩（输送机、破碎机）；不计静摩擦与启动阻力矩；
  * 双笼拟合只用铭牌和三个转矩比，k_LR、k_max、s_n、R_s 无厂家数据时为假设，按敏感性取值；
  * 只用于并网方案：孤网的构网变流器限流与虚拟阻抗不在本模型内（``motor_restart`` 的孤网结果只作参考）。
验算：tests/test_motor_accel.py。拟合结果逐项复现目标值；惰行解析解与数值积分对照；再加速时间按积分表计算，
      与时间步进（RK4）对照；恒加速转矩时 t = 2H·Δω/T；临界惯量处的启动持续时间等于 t_s。

    python tools/motor_accel.py --case cases/tr4-typical/S3-base --open TL1,T1 --close BC10 --restart M1 --cap-out VC1 \\
        --element "BC10 充电/过流;switch:BC10;687;0.9" --t-d 0.3,0.5,0.8,1.1
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import warnings
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from scipy.optimize import brentq, least_squares, minimize_scalar

warnings.filterwarnings("ignore")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import motor_restart as MR  # noqa: E402
from wf import binding as BD  # noqa: E402

K_RE = 0.95       # 过流元件返回系数（tr4 schemes/base.json 的 k_re，行业惯例）
K_U = 1.05        # 低电压元件返回系数（假设）
RX_FAMILY = (1.05, 30.0)


# ---------------------------------------------------------------- 电动机
@dataclass
class Motor:
    """双笼异步电动机等值电路。阻抗、导纳为标幺（电压基准 U_rM，功率基准 S_rM）；转矩以 S_rM/ω_s 为基准。"""
    name: str
    p_mech_mw: float
    eta: float
    cos_phi: float
    i_lr: float
    u_kv: float
    s_n: float
    r_s: float
    x_s: float
    x_m: float
    r_run: float
    x_run: float
    r_st: float
    x_st: float
    g_fe: float
    fit: dict = field(default_factory=dict)

    @property
    def s_base_mva(self) -> float:
        return self.p_mech_mw / (self.eta * self.cos_phi)

    @property
    def t_rated(self) -> float:
        """额定转矩（转矩基准下）：P_rM/ω_r 折算 = η_r·cosφ_r/(1 − s_n)。"""
        return self.eta * self.cos_phi / (1.0 - self.s_n)

    @property
    def p_over_s(self) -> float:
        """P_rM/S_rM：H 换算到以 P_rM 为基准时除以它。"""
        return self.eta * self.cos_phi

    def _branches(self, s):
        s = np.asarray(s, dtype=float)
        z_r = 1.0 / (1.0 / (self.r_st / s + 1j * self.x_st) + 1.0 / (self.r_run / s + 1j * self.x_run))
        z = self.r_s + 1j * self.x_s + 1.0 / (1.0 / (1j * self.x_m) + 1.0 / z_r)
        return z, z_r

    def admittance(self, s):
        """端口导纳（含 G_fe），端电压 1 p.u. 时即端口电流相量。"""
        z, _ = self._branches(s)
        return 1.0 / z + self.g_fe

    def current(self, s):
        """端电压 1 p.u. 时的电流幅值（p.u.）。"""
        return np.abs(self.admittance(s))

    def torque(self, s):
        """端电压 1 p.u. 时的电磁转矩（p.u.）= 气隙功率；端电压 u 时乘 u²。"""
        z, z_r = self._branches(s)
        i = 1.0 / z
        v = 1.0 - i * (self.r_s + 1j * self.x_s)
        return np.abs(v) ** 2 * (1.0 / z_r).real

    def breakdown(self) -> tuple[float, float]:
        """(最大转矩 p.u., 所在转差)。"""
        return _tmax(self.torque)

    def pq_at_bus(self, s: float, vn_bus_kv: float) -> tuple[float, float]:
        """转差 s 时在母线额定电压下吸收的 P（MW）、Q（Mvar）：pandapower ``shunt`` 的恒阻抗口径。"""
        y = complex(self.admittance(s))
        k = (vn_bus_kv / self.u_kv) ** 2 * self.s_base_mva
        return k * y.real, -k * y.imag


def _tmax(torque) -> tuple[float, float]:
    ss = np.logspace(-3.5, 0.0, 400)
    t = torque(ss)
    k = int(np.argmax(t))
    lo, hi = ss[max(k - 1, 0)], ss[min(k + 1, len(ss) - 1)]
    r = minimize_scalar(lambda s: -float(torque(s)), bounds=(lo, hi), method="bounded", options={"xatol": 1e-13})
    return -float(r.fun), float(r.x)


def _circuit(params: dict, rx: float, r_s: float) -> dict:
    x_st = params["x_st"]
    return {"r_s": r_s, "x_s": x_st, "x_m": params["x_m"], "r_run": params["r_run"], "x_run": rx * x_st,
            "r_st": params["r_st"], "x_st": x_st}


def fit_motor(name: str, *, p_mech_mw: float, eta: float, cos_phi: float, i_lr: float, u_kv: float,
              s_n: float = 0.006, k_lr: float = 0.8, k_max: float | None = 2.4, r_s: float = 0.005) -> Motor:
    """按铭牌和转矩比拟合双笼等值电路。

    硬约束（逐项复现到 1e-9）：额定点 Q = sinφ_r（P = cosφ_r 由 G_fe 保证，于是 |I| = 1）、T_e(s_n) = T_r；
    堵转 |I(1)| = I_LR（含 G_fe）、T_e(1) = k_LR·T_r。闭合条件 X_s = X_st；比值 X_run/X_st ∈ [1.05, 30] 为族参数，
    取最大转矩最接近 k_max·T_r 的一员（k_max 为 None 时取最大转矩最小的一员）。运行笼须 R_run < R_st。"""
    sin_phi = math.sqrt(1.0 - cos_phi ** 2)
    t_r = eta * cos_phi / (1.0 - s_n)

    def residual(th, rx):
        x_m, r_run, x_st, r_st = np.exp(th)
        m = Motor(name, p_mech_mw, eta, cos_phi, i_lr, u_kv, s_n, g_fe=0.0,
                  **_circuit({"x_m": x_m, "r_run": r_run, "x_st": x_st, "r_st": r_st}, rx, r_s))
        y_n = complex(m.admittance(s_n))
        g = cos_phi - y_n.real
        y_1 = complex(m.admittance(1.0)) + g
        return [-y_n.imag - sin_phi, float(m.torque(s_n)) / t_r - 1.0, abs(y_1) / i_lr - 1.0,
                float(m.torque(1.0)) / (k_lr * t_r) - 1.0]

    starts = [np.log(v) for v in ([2.3, 0.008, 0.09, 0.02], [2.0, 0.01, 0.12, 0.05], [3.0, 0.006, 0.07, 0.015],
                                  [2.5, 0.004, 0.10, 0.03], [1.8, 0.012, 0.08, 0.04])]

    def solve(rx, warm=None):
        best = None
        for x0 in ([warm] if warm is not None else []) + starts:
            r = least_squares(residual, x0, args=(rx,), xtol=1e-15, ftol=1e-15, gtol=1e-15, max_nfev=600)
            if best is None or r.cost < best.cost:
                best = r
            if best.cost < 1e-26:
                break
        x_m, r_run, x_st, r_st = np.exp(best.x)
        ok = best.cost < 1e-22 and r_st > r_run
        return ok, best.x, {"x_m": x_m, "r_run": r_run, "x_st": x_st, "r_st": r_st}

    def build(params, rx):
        m = Motor(name, p_mech_mw, eta, cos_phi, i_lr, u_kv, s_n, g_fe=0.0, **_circuit(params, rx, r_s))
        m.g_fe = cos_phi - complex(m.admittance(s_n)).real
        return m

    scan = []
    warm = None
    for rx in np.geomspace(*RX_FAMILY, 48):
        ok, th, params = solve(rx, warm)
        if ok:
            warm = th
            m = build(params, rx)
            scan.append((rx, m.breakdown()[0] / t_r, th, params))
    if not scan:
        raise ValueError(f"{name}：s_n = {s_n}、k_LR = {k_lr}、I_LR = {i_lr} 下找不到可行的双笼等值电路")
    kmaxes = [k for _, k, _, _ in scan]
    pick = None
    if k_max is not None:
        for (rx0, k0, th0, _), (rx1, k1, _, _) in zip(scan, scan[1:]):
            if (k0 - k_max) * (k1 - k_max) <= 0 and rx1 / rx0 < 1.5:
                def g(lrx, th0=th0):
                    ok, _, prm = solve(math.exp(lrx), th0)
                    if not ok:
                        raise ValueError("族参数区间内有不可行点")
                    return build(prm, math.exp(lrx)).breakdown()[0] / t_r - k_max
                try:
                    lrx = brentq(g, math.log(rx0), math.log(rx1), xtol=1e-12)
                except ValueError:
                    continue
                ok, th, prm = solve(math.exp(lrx), th0)
                if ok:
                    pick = (math.exp(lrx), prm)
                    break
    adjusted = False
    if pick is None:
        target = min(kmaxes) if k_max is None else k_max
        i = int(np.argmin([abs(k - target) for k in kmaxes]))
        rx, _, th, prm = scan[i]
        # 在相邻格点之间细化最接近处
        lo = scan[max(i - 1, 0)][0]
        hi = scan[min(i + 1, len(scan) - 1)][0]
        def h(lrx):
            ok, _, p2 = solve(math.exp(lrx), th)
            return abs(build(p2, math.exp(lrx)).breakdown()[0] / t_r - target) if ok else 1e9
        r = minimize_scalar(h, bounds=(math.log(lo), math.log(hi)), method="bounded", options={"xatol": 1e-6})
        ok, _, p2 = solve(math.exp(r.x), th)
        pick = (math.exp(r.x), p2) if ok else (rx, prm)
        adjusted = k_max is not None
    rx, params = pick
    m = build(params, rx)
    tmax, smax = m.breakdown()
    ss = np.logspace(math.log10(smax), 0.0, 400)
    pull_up = float(np.min(m.torque(ss)))
    y1 = complex(m.admittance(1.0))      # 端口堵转导纳（含 G_fe）：R/X = G/B
    y_n = complex(m.admittance(s_n))
    res = residual(np.log([params["x_m"], params["r_run"], params["x_st"], params["r_st"]]), rx)
    m.fit = {"targets": {"sN": s_n, "iLr": i_lr, "cosPhi": cos_phi, "eta": eta, "kLr": k_lr, "kMax": k_max, "rS": r_s},
             "achieved": {"iRated": abs(y_n), "cosPhiRated": y_n.real / abs(y_n),
                          "kRated": float(m.torque(s_n)) / t_r, "iLr": float(m.current(1.0)),
                          "kLr": float(m.torque(1.0)) / t_r, "kMax": tmax / t_r, "sBreakdown": smax,
                          "kPullUp": pull_up / t_r, "rxLockedRotor": -y1.real / y1.imag, "gFe": m.g_fe,
                          "xRunOverXSt": rx},
             "maxHardResidual": max(abs(x) for x in res), "kMaxAdjusted": adjusted,
             "kMaxFeasible": [min(kmaxes), max(kmaxes)],
             "closure": "X_s = X_st；X_run/X_st 为族参数，取最大转矩最接近目标的一员"}
    return m


def motor_from_network(case_dir, mid: str, **assume) -> Motor:
    """按算例网络里 ``motor`` 元件的铭牌拟合（``assume``：s_n、k_lr、k_max、r_s）。"""
    b = BD.load(Path(case_dir) / "binding.json")
    row = b.net.motor.loc[b.index("motor", b.motors[mid]["element"]["name"])]
    return fit_motor(mid, p_mech_mw=float(row["pn_mech_mw"]), eta=float(row["efficiency_n_percent"]) / 100.0,
                     cos_phi=float(row["cos_phi_n"]), i_lr=float(row["lrc_pu"]), u_kv=float(row["vn_kv"]), **assume)


# ---------------------------------------------------------------- 负载
@dataclass
class Load:
    """负载转矩 T_L(ω) = lf·T_r·(a + (1 − a)·(ω/ω_n)²)。a = 0 平方转矩，a = 1 恒转矩；lf 为负载率。"""
    a: float = 0.0
    lf: float = 1.0

    def torque(self, w, m: Motor):
        wn = 1.0 - m.s_n
        return self.lf * m.t_rated * (self.a + (1.0 - self.a) * (np.asarray(w, dtype=float) / wn) ** 2)

    def coast(self, w0: float, t: float, h: float, m: Motor) -> float:
        """断电惰行 t 秒后的转速：2H·dω/dt = −T_L(ω) 的解析解；停转后保持 0。"""
        t0 = self.lf * m.t_rated
        wn = 1.0 - m.s_n
        if t <= 0 or t0 <= 0:
            return w0
        if self.a <= 0.0:
            c = t0 / (2.0 * h * wn ** 2)
            return w0 / (1.0 + c * w0 * t)
        if self.a >= 1.0:
            return max(0.0, w0 - t0 * t / (2.0 * h))
        k = math.sqrt((1.0 - self.a) / self.a) / wn
        arg = math.atan(k * w0) - t0 * self.a * k * t / (2.0 * h)
        return max(0.0, math.tan(arg) / k) if arg > 0 else 0.0


# ---------------------------------------------------------------- 网络表
def measure_point(summary: dict, point: str) -> float | None:
    """潮流结果里测点电流（A）：``switch:<开关>``、``trafo_lv:<主变>``、``trafo_hv:<主变>``。"""
    kind, name = point.split(":", 1)
    if kind == "switch":
        v = summary["switches"].get(point)
    else:
        t = summary["trafos"].get(name) or {}
        v = t.get("iLvKA" if kind == "trafo_lv" else "iHvKA")
    return None if v is None else 1000.0 * float(v)


def default_slips(s_n: float, n: int = 48) -> np.ndarray:
    """1 到 0.4·s_n 按对数等分，再补 s_n 附近与 0.02～0.2 的加密点（降序）。"""
    s = np.concatenate([np.geomspace(1.0, 0.4 * s_n, n), np.geomspace(0.2, 0.02, 12), [s_n, 0.7 * s_n]])
    return np.unique(s)[::-1]


def network_tables(case_dir, motors: dict[str, Motor], *, points: list[str], slips=None, open_sw, close_sw,
                   cap_out=(), source_emf: str = "pre-event", mode_id=None, engine: str = "perunit",
                   cross_check: str | None = "pandapower", grid_sk="min", shed=None, hour=None) -> dict:
    """再加速的电动机（``motors``，同一转差）在各转差下按等值电路接入，逐点求转供后网络的潮流。

    返回 ``slips``（降序）、``u``（各电动机端电压，以 U_rM 为基准）、``vm``（各母线电压 p.u.）、``i``（各测点电流 A）
    和快照的要点（运行态、外网等值、交叉校核）。"""
    case_dir = Path(case_dir)
    b = BD.load(case_dir / "binding.json")
    vn = {}
    for mid in motors:
        row = b.net.motor.loc[b.index("motor", b.motors[mid]["element"]["name"])]
        vn[mid] = float(b.net.bus.at[int(row["bus"]), "vn_kv"])
    first = next(iter(motors.values()))
    slips = default_slips(first.s_n) if slips is None else np.asarray(slips, dtype=float)
    sweep = [{mid: m.pq_at_bus(float(s), vn[mid]) for mid, m in motors.items()} for s in slips]
    snap = MR.snapshot(case_dir, open_sw=list(open_sw), close_sw=list(close_sw), restart=list(motors),
                       cap_out=tuple(cap_out), mode_id=mode_id, engine=engine, cross_check=cross_check,
                       source_emf=source_emf, grid_sk=grid_sk, shed=shed, hour=hour, which=("running",), sweep=sweep)
    bad = [k for k, x in enumerate(snap["sweep"]) if not x.get("converged")]
    if bad:
        raise RuntimeError(f"{case_dir.name}：转差 {[float(slips[k]) for k in bad]} 处潮流不收敛")
    u = {mid: np.array([x["motorTerminalPu"][mid] * vn[mid] / motors[mid].u_kv for x in snap["sweep"]])
         for mid in motors}
    buses = list(snap["sweep"][0]["vmPu"])
    vm = {n: np.array([x["vmPu"][n] for x in snap["sweep"]]) for n in buses}
    cur = {}
    for p in points:
        vals = [measure_point(x, p) for x in snap["sweep"]]
        cur[p] = np.array([np.nan if v is None else v for v in vals])
    run = snap.get("running") or {}
    return {"case": snap["case"], "slips": slips, "u": u, "vm": vm, "i": cur,
            "running": {"converged": run.get("converged"), "minVmPu": run.get("minVmPu"),
                        "i": {p: measure_point(run, p) for p in points} if run.get("converged") else {},
                        "vmPu": run.get("vmPu")},
            "meta": {k: snap.get(k) for k in ("modeId", "hour", "open", "close", "shed", "restart", "capOut", "grid",
                                              "sourceEmf", "pvMW", "essMW")},
            "sweepCrossCheck": snap.get("sweepCrossCheck")}


# ---------------------------------------------------------------- 再加速
def cumulative_inverse(w: np.ndarray, f: np.ndarray, g: np.ndarray | None = None) -> np.ndarray:
    """∫ g/f dω 的累积（梯形）；f ≤ 0 的格点按 0 计（调用方另行判断是否跨过）。"""
    num = np.ones_like(f) if g is None else g
    inv = np.where(f > 0, num / np.where(f > 0, f, 1.0), 0.0)
    return np.concatenate([[0.0], np.cumsum(0.5 * (inv[1:] + inv[:-1]) * np.diff(w))])


class Reacceleration:
    """一台（或一组同参数）电动机在给定网络表、负载下的再加速。所有时间按 2H·∫dω/f 由同一张积分表求出。"""

    def __init__(self, motor: Motor, load: Load, tables: dict, *, n: int = 20001, u_pre: float = 1.0):
        self.m, self.load, self.tab = motor, load, tables
        s_tab = np.asarray(tables["slips"], dtype=float)
        order = np.argsort(s_tab)
        x = np.log(s_tab[order])
        self.s_lo = float(s_tab.min())
        self.w = np.linspace(0.0, 1.0 - self.s_lo, n)
        s = np.clip(1.0 - self.w, self.s_lo, 1.0)
        ls = np.log(s)
        interp = lambda arr: np.interp(ls, x, np.asarray(arr, dtype=float)[order])  # noqa: E731
        u = np.min(np.vstack([interp(v) for v in tables["u"].values()]), axis=0)
        self.u = u
        self.te = motor.torque(s)
        self.f = self.te * u ** 2 - load.torque(self.w, motor)
        self.F = cumulative_inverse(self.w, self.f)
        i_m = motor.current(s) * u
        self.G = cumulative_inverse(self.w, self.f, (i_m / motor.i_lr) ** 2)
        self.nonpos = np.concatenate([[0], np.cumsum(self.f <= 0)])   # nonpos[j] = f ≤ 0 的格点数（下标 < j）
        self.i = {p: interp(v) for p, v in tables["i"].items()}
        self.vm = {n: interp(v) for n, v in tables["vm"].items()}
        self.tmax, self.s_max = motor.breakdown()
        self.w_pre = self._pre_event_speed(u_pre)

    def _pre_event_speed(self, u: float) -> float:
        g = lambda s: float(self.m.torque(s)) * u ** 2 - float(self.load.torque(1.0 - s, self.m))  # noqa: E731
        if g(self.s_max) <= 0:
            raise ValueError("事故前电压下最大转矩小于负载转矩：电动机无法运行")
        return 1.0 - brentq(g, 1e-9, self.s_max, xtol=1e-14)

    # -- 格点上的插值工具
    def _pos(self, w: float) -> float:
        return float(np.clip(w / self.w[-1] * (len(self.w) - 1), 0, len(self.w) - 1))

    def _at(self, arr: np.ndarray, w: float) -> float:
        return float(np.interp(w, self.w, arr))

    def _first(self, mask: np.ndarray, w0: float) -> float | None:
        """ω ≥ w0 中 mask 首次为真处的转速（在前一格点与该格点之间按线性插值细化前的格点值）。"""
        j0 = int(math.ceil(self._pos(w0)))
        hit = np.nonzero(mask[j0:])[0]
        return None if len(hit) == 0 else float(self.w[j0 + int(hit[0])])

    def equilibrium(self, w0: float) -> tuple[float | None, str]:
        """合闸后的平衡转速与性质。f(w0) > 0 时向上找首个 f ≤ 0 处：转差小于临界转差为正常运行（running），
        否则停滞（stall）。f(w0) ≤ 0 时：w0 已在临界转差以内（惯量大、几乎没减速，转供后电压低于事故前），
        电动机略减速到下方最近的平衡点，仍为 running；否则加速不起来，为 stall。"""
        if self._at(self.f, w0) <= 0:
            if 1.0 - w0 >= self.s_max:
                return w0, "stall"
            j = int(math.floor(self._pos(w0)))
            pos = np.nonzero(self.f[:j + 1] > 0)[0]
            if len(pos) == 0:
                return w0, "stall"
            k = int(pos[-1])
            f0, f1 = self.f[k], self.f[k + 1]
            w = float(self.w[k] + (self.w[k + 1] - self.w[k]) * f0 / (f0 - f1))
            return w, ("running" if 1.0 - w < self.s_max else "stall")
        j0 = int(math.ceil(self._pos(w0)))
        hit = np.nonzero(self.f[j0:] <= 0)[0]
        if len(hit) == 0:
            return None, "top"
        j = j0 + int(hit[0])
        f0, f1 = self.f[j - 1], self.f[j]
        w = float(self.w[j - 1] + (self.w[j] - self.w[j - 1]) * f0 / (f0 - f1))
        return w, ("running" if 1.0 - w < self.s_max else "stall")

    def time_to(self, w0: float, w1: float, h: float, table: np.ndarray | None = None) -> float:
        """从 w0 加速到 w1 的时间 2H·∫dω/f（table 给出时为 2H·∫g/f dω）；途中 f ≤ 0 时为无穷。"""
        if w1 <= w0:
            return 0.0
        j0, j1 = int(math.floor(self._pos(w0))), int(math.ceil(self._pos(w1)))
        if self._at(self.f, w0) <= 0 or self.nonpos[j1 + 1] - self.nonpos[j0 + 1] > 0:
            return math.inf
        tab = self.F if table is None else table
        return 2.0 * h * (self._at(tab, w1) - self._at(tab, w0))

    def omega0(self, h: float, t_d: float) -> float:
        return self.load.coast(self.w_pre, t_d, h, self.m)

    def element(self, el: dict, h: float, t_d: float) -> dict:
        """保护元件在合闸后的启动持续时间。``el``：``point``、``setA``、``tS``，可选 ``uSetPu`` 与 ``uBuses``（复压闭锁）。"""
        w0 = self.omega0(h, t_d)
        cur = self.i[el["point"]]
        i0 = self._at(cur, w0)
        out = {"w0": w0, "iCloseA": i0}
        ubus = el.get("uBuses")
        u_arr = np.min(np.vstack([self.vm[n] for n in ubus]), axis=0) if ubus else None
        if u_arr is not None:
            out["uClosePu"] = self._at(u_arr, w0)
        blocked = el.get("uSetPu") is not None
        if not (i0 > el["setA"] and (not blocked or out["uClosePu"] < el["uSetPu"])):
            return out | {"picksUp": False, "durationS": 0.0, "trips": False}
        drop = cur < K_RE * el["setA"]
        if blocked:
            drop = drop | (u_arr > K_U * el["uSetPu"])
        j0 = int(math.ceil(self._pos(w0)))
        hit = np.nonzero(drop[j0:])[0]
        weq, kind = self.equilibrium(w0)
        if weq is not None and weq <= w0 and kind == "running":
            return out | {"picksUp": True, "durationS": math.inf, "trips": True, "equilibrium": kind,
                          "reason": "合闸时已在运行区、稳态电流在返回值以上"}
        if len(hit) == 0:
            return out | {"picksUp": True, "durationS": math.inf, "trips": True,
                          "reason": "转速升到网络表上限仍未返回（稳态电流在返回值以上）",
                          "equilibrium": kind}
        j = j0 + int(hit[0])
        w_drop = float(self.w[j])
        if j > j0:   # 前一格点未返回、该格点返回：按测量量线性插值细化
            a = (cur[j - 1] - K_RE * el["setA"]) / max(cur[j - 1] - cur[j], 1e-12) if cur[j] < K_RE * el["setA"] else 1.0
            if blocked and u_arr[j] > K_U * el["uSetPu"]:
                b = (K_U * el["uSetPu"] - u_arr[j - 1]) / max(u_arr[j] - u_arr[j - 1], 1e-12)
                a = min(a, b)
            w_drop = float(self.w[j - 1] + np.clip(a, 0.0, 1.0) * (self.w[j] - self.w[j - 1]))
        if weq is not None and weq <= w_drop:
            why = (f"电动机停滞在转差 {1.0 - weq:.3f}" if kind == "stall"
                   else f"稳态（转差 {1.0 - weq:.4f}）电流仍在返回值以上")
            return out | {"picksUp": True, "durationS": math.inf, "trips": True, "equilibrium": kind,
                          "slipEq": 1.0 - weq, "reason": why}
        d = self.time_to(w0, w_drop, h)
        return out | {"picksUp": True, "durationS": d, "trips": d >= el["tS"], "wDrop": w_drop,
                      "equilibrium": kind}

    def acceleration(self, h: float, t_d: float) -> dict:
        """合闸后加速到转差 1.2·s_eq 的时间与等效堵转发热时间 ∫(I/I_LR)²dt。"""
        w0 = self.omega0(h, t_d)
        weq, kind = self.equilibrium(w0)
        out = {"w0": w0, "slipClose": 1.0 - w0, "equilibrium": kind}
        if kind != "running":
            return out | {"tAccS": math.inf, "tEqLockedS": math.inf,
                          "stallSlip": None if weq is None else 1.0 - weq}
        s_eq = 1.0 - weq
        if weq <= w0:
            return out | {"slipFinal": s_eq, "uFinalPu": self._at(self.u, weq), "tAccS": 0.0, "tEqLockedS": 0.0}
        w_acc = max(w0, 1.0 - 1.2 * s_eq)
        return out | {"slipFinal": s_eq, "uFinalPu": self._at(self.u, weq), "tAccS": self.time_to(w0, w_acc, h),
                      "tEqLockedS": self.time_to(w0, w_acc, h, self.G)}


def trip_intervals(acc: Reacceleration, el: dict, t_d: float, h_range=(0.05, 20.0), n: int = 80,
                   rtol: float = 1e-4) -> list[dict]:
    """在 H ∈ h_range（对数等分 n 点）上判误动，误动的连续区间两端按 log H 二分细化。

    返回 [{"hFrom", "hTo"}]（S_rM 基准），端点为 None 表示延伸到扫描范围之外。"""
    hs = np.geomspace(*h_range, n)
    trips = [acc.element(el, float(h), t_d)["trips"] for h in hs]

    def edge(lo, hi, lo_trips):
        a, b = math.log(lo), math.log(hi)
        while b - a > rtol:
            c = 0.5 * (a + b)
            if acc.element(el, math.exp(c), t_d)["trips"] == lo_trips:
                a = c
            else:
                b = c
        return math.exp(0.5 * (a + b))

    out, inside = [], False
    for k, tr in enumerate(trips):
        if tr and not inside:
            out.append({"hFrom": None if k == 0 else edge(hs[k - 1], hs[k], False), "hTo": None})
            inside = True
        elif not tr and inside:
            out[-1]["hTo"] = edge(hs[k - 1], hs[k], True)
            inside = False
    return out


def summarize_element(acc: Reacceleration, el: dict, t_ds, h_points=(0.25, 0.5, 1.0, 2.0, 4.0, 8.0),
                      h_range=(0.05, 20.0)) -> dict:
    """一个元件在各 t_d 下的误动区间与若干 H 下的启动持续时间（H 以 S_rM 为基准，另给 P_rM 基准）。"""
    rows = []
    hs = np.geomspace(*h_range, 80)
    for t_d in t_ds:
        iv = trip_intervals(acc, el, t_d, h_range)
        pts = {f"{h:g}": acc.element(el, h, t_d) for h in h_points}
        scan = [acc.element(el, float(h), t_d)["durationS"] for h in hs]
        k = int(np.argmax(scan))
        rows.append({"tdS": t_d, "tripIntervalsH": iv,
                     "tripIntervalsHP": [{k2: (None if v is None else v / acc.m.p_over_s) for k2, v in x.items()} for x in iv],
                     "maxDurationS": scan[k], "maxAtH": float(hs[k]), "picksUpAnyH": bool(max(scan) > 0),
                     "durationS": {k2: v["durationS"] for k2, v in pts.items()},
                     "iCloseA": {k2: v["iCloseA"] for k2, v in pts.items()}})
    return {"element": {k: el.get(k) for k in ("name", "point", "setA", "tS", "uSetPu", "uBuses", "basis")},
            "byTd": rows}


def _finite(x):
    if isinstance(x, float) and not math.isfinite(x):
        return None if math.isnan(x) else ("inf" if x > 0 else "-inf")
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_finite(v) for v in x]
    if isinstance(x, np.floating):
        return _finite(float(x))
    return x


def motor_report(m: Motor) -> dict:
    d = asdict(m)
    d["sBaseMVA"] = m.s_base_mva
    d["tRated"] = m.t_rated
    return d


# ---------------------------------------------------------------- 命令行
def parse_element(text: str) -> dict:
    """``名称;测点;定值 A;t_s[;U<定值@母线+母线]``，例如 ``BC10 复压;switch:BC10;458;0.9;U<0.7@L1+L2``。"""
    parts = [p.strip() for p in text.split(";")]
    el = {"name": parts[0], "point": parts[1], "setA": float(parts[2]), "tS": float(parts[3])}
    if len(parts) > 4 and parts[4]:
        lim, buses = parts[4].removeprefix("U<").split("@")
        el["uSetPu"], el["uBuses"] = float(lim), buses.split("+")
    return el


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--case", type=Path, required=True)
    ap.add_argument("--open", required=True)
    ap.add_argument("--close", default="")
    ap.add_argument("--restart", required=True, help="再加速的电动机（同参数），逗号分隔")
    ap.add_argument("--cap-out", default="")
    ap.add_argument("--mode", default=None)
    ap.add_argument("--source-emf", default="pre-event", choices=["pre-event", "setpoint"])
    ap.add_argument("--element", action="append", required=True, help=parse_element.__doc__)
    ap.add_argument("--t-d", default="0.3,0.5,0.8,1.1", help="无压时间 t_d（s），逗号分隔")
    ap.add_argument("--load-a", type=float, default=0.0, help="恒转矩比例 a：0 平方转矩，1 恒转矩")
    ap.add_argument("--load-factor", type=float, default=1.0)
    ap.add_argument("--s-n", type=float, default=0.006)
    ap.add_argument("--k-lr", type=float, default=0.8)
    ap.add_argument("--k-max", type=float, default=2.4)
    ap.add_argument("--r-s", type=float, default=0.005)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    split = lambda s: [x for x in (s or "").split(",") if x]  # noqa: E731
    mids = split(a.restart)
    m0 = motor_from_network(a.case, mids[0], s_n=a.s_n, k_lr=a.k_lr, k_max=a.k_max, r_s=a.r_s)
    motors = {mid: m0 for mid in mids}
    els = [parse_element(t) for t in a.element]
    tab = network_tables(a.case, motors, points=sorted({e["point"] for e in els}), open_sw=split(a.open),
                         close_sw=split(a.close), cap_out=split(a.cap_out), source_emf=a.source_emf, mode_id=a.mode)
    acc = Reacceleration(m0, Load(a=a.load_a, lf=a.load_factor), tab)
    t_ds = [float(x) for x in split(a.t_d)]
    res = {"case": tab["case"], "motor": motor_report(m0), "load": asdict(acc.load), "network": tab["meta"],
           "sweepCrossCheck": tab["sweepCrossCheck"],
           "acceleration": {f"{t:g}": {f"{h:g}": acc.acceleration(h, t) for h in (0.5, 1.0, 2.0, 4.0)} for t in t_ds},
           "elements": [summarize_element(acc, e, t_ds) for e in els]}
    text = json.dumps(_finite(res), ensure_ascii=False, indent=1)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

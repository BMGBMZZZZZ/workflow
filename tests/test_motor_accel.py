"""tools/motor_accel.py：双笼拟合、惰行解析解、再加速积分表与时间步进对照、误动区间端点、网格收敛、入库结果复现。"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
TR4 = ROOT / "cases" / "tr4-typical"


def _load(name: str, path: Path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


A = _load("motor_accel", ROOT / "tools" / "motor_accel.py")
MR = sys.modules["motor_restart"]

PLATE = dict(p_mech_mw=2.5, eta=0.91, cos_phi=0.82, i_lr=6.0, u_kv=10.5)
S3 = TR4 / "S3-base"
S3_SWITCHING = dict(open_sw=["TL1", "T1"], close_sw=["BC10"], cap_out=("VC1",))
BC10 = {"name": "BC10 充电/过流", "point": "switch:BC10", "setA": 687.0, "tS": 0.9}


@pytest.fixture(scope="module")
def motor():
    return A.fit_motor("M1", s_n=0.006, k_lr=0.8, k_max=2.4, **PLATE)


@pytest.fixture(scope="module")
def tables(motor):
    return A.network_tables(S3, {"M1": motor}, points=["switch:BC10", "trafo_lv:T2"], **S3_SWITCHING)


@pytest.mark.parametrize("s_n,k_lr,k_max,adjusted", [(0.006, 0.8, 2.4, False), (0.006, 1.0, 2.8, False),
                                                     (0.008, 0.6, 2.4, True)])
def test_fit_reproduces_targets(s_n, k_lr, k_max, adjusted):
    m = A.fit_motor("M", s_n=s_n, k_lr=k_lr, k_max=k_max, **PLATE)
    a = m.fit["achieved"]
    t_r = PLATE["eta"] * PLATE["cos_phi"] / (1 - s_n)
    y = complex(m.admittance(s_n))
    assert abs(y) == pytest.approx(1.0, abs=1e-9)                       # 额定电流
    assert y.real / abs(y) == pytest.approx(PLATE["cos_phi"], abs=1e-9)  # 额定功率因数（含 G_fe）
    assert float(m.torque(s_n)) == pytest.approx(t_r, rel=1e-9)         # 额定转矩
    assert float(m.current(1.0)) == pytest.approx(PLATE["i_lr"], rel=1e-9)
    assert float(m.torque(1.0)) == pytest.approx(k_lr * t_r, rel=1e-9)
    assert m.fit["maxHardResidual"] < 1e-9
    assert m.fit["kMaxAdjusted"] is adjusted
    if not adjusted:
        assert a["kMax"] == pytest.approx(k_max, abs=1e-6)
    else:   # 达不到：取可行的最接近值，且在报告的可行范围附近
        assert a["kMax"] > k_max and a["kMax"] <= m.fit["kMaxFeasible"][0] + 1e-3
    assert m.r_st > m.r_run and m.x_run > m.x_st and m.g_fe > 0
    # 电磁转矩 = 气隙功率：额定点输入功率 = cosφ_r，等于 T_e + 定子铜耗 + G_fe
    i_s = 1.0 / complex(m._branches(s_n)[0])
    assert PLATE["cos_phi"] == pytest.approx(float(m.torque(s_n)) + abs(i_s) ** 2 * m.r_s + m.g_fe, rel=1e-9)


def test_locked_rotor_apparent_power_matches_snapshot_impedance(motor):
    """拟合电路堵转时的视在功率与快照所用 IEC 60909 堵转阻抗相同（同为 I_LR/I_rM = 6），只是 R/X 不同。"""
    p, q = motor.pq_at_bus(1.0, 10.5)
    row = {"pn_mech_mw": 2.5, "efficiency_n_percent": 91.0, "cos_phi_n": 0.82, "lrc_pu": 6.0, "vn_kv": 10.5, "rx": 0.1,
           "sn_mva": float("nan")}
    p0, q0 = MR.locked_rotor_pq(row, 10.5)
    assert math.hypot(p, q) == pytest.approx(math.hypot(p0, q0), rel=1e-9)
    assert motor.fit["achieved"]["rxLockedRotor"] == pytest.approx(p / q, rel=1e-9)


@pytest.mark.parametrize("a", [0.0, 0.35, 1.0])
def test_coast_closed_forms_match_rk4(motor, a):
    load = A.Load(a=a, lf=1.0)
    h, w0, t_end, dt = 0.8, 1.0 - motor.s_n, 0.6, 1e-4
    w = w0
    for _ in range(int(round(t_end / dt))):
        f = lambda x: -float(load.torque(max(x, 0.0), motor)) / (2 * h)  # noqa: E731
        k1 = f(w); k2 = f(w + 0.5 * dt * k1); k3 = f(w + 0.5 * dt * k2); k4 = f(w + dt * k3)
        w = max(0.0, w + dt * (k1 + 2 * k2 + 2 * k3 + k4) / 6)
    assert load.coast(w0, t_end, h, motor) == pytest.approx(w, rel=1e-8)


def test_cumulative_inverse_analytic():
    w = np.linspace(0.0, 0.9, 90001)
    F = A.cumulative_inverse(w, np.full_like(w, 0.4))
    assert F[-1] == pytest.approx(0.9 / 0.4, rel=1e-12)          # 恒加速转矩：t = 2H·Δω/T
    F = A.cumulative_inverse(w, 0.5 * (1.0 - w))                  # f = c(1 − ω)：∫ = −ln(1 − ω)/c
    assert F[-1] == pytest.approx(-math.log(0.1) / 0.5, rel=1e-6)


def test_time_to_matches_time_stepping(motor, tables):
    """积分表 2H·∫dω/f 与 RK4 时间步进（同一 f(ω)）给出的从合闸到 BC10 返回的时间相同。"""
    acc = A.Reacceleration(motor, A.Load(a=0.0), tables)
    h, t_d = 1.0, 0.8
    r = acc.element(BC10, h, t_d)
    assert r["picksUp"] and math.isfinite(r["durationS"])
    w, t, dt = r["w0"], 0.0, 2e-5
    f = lambda x: float(np.interp(x, acc.w, acc.f)) / (2 * h)  # noqa: E731
    while w < r["wDrop"]:
        k1 = f(w); k2 = f(w + 0.5 * dt * k1); k3 = f(w + 0.5 * dt * k2); k4 = f(w + dt * k3)
        w_new = w + dt * (k1 + 2 * k2 + 2 * k3 + k4) / 6
        if w_new >= r["wDrop"]:
            t += dt * (r["wDrop"] - w) / (w_new - w)
            break
        w, t = w_new, t + dt
    assert r["durationS"] == pytest.approx(t, rel=2e-4)
    assert r["durationS"] < BC10["tS"]


def test_constant_torque_load_stalls_after_stopping(motor, tables):
    """恒转矩、额定负载：惯量小、无压期间停转时，堵转转矩 T_LR·u² 小于负载转矩，再加速不起来，持续时间为无穷。"""
    acc = A.Reacceleration(motor, A.Load(a=1.0), tables)
    r = acc.element(BC10, 0.1, 0.5)
    assert r["w0"] == 0.0 and r["durationS"] == math.inf and r["trips"]
    assert float(motor.torque(1.0)) * acc.u[0] ** 2 < float(A.Load(a=1.0).torque(0.0, motor))
    big = acc.element(BC10, 20.0, 0.3)   # 惯量大、几乎不减速：合闸时电流低于定值，不启动
    assert not big["picksUp"]


def test_duration_peaks_at_intermediate_inertia(motor, tables):
    """平方转矩：H 小时减速多但加速快，H 大时几乎不减速、合闸电流低于定值；启动持续时间在中间取最大。"""
    acc = A.Reacceleration(motor, A.Load(a=0.0), tables)
    d = [acc.element(BC10, h, 1.1)["durationS"] for h in (0.1, 1.5, 15.0)]
    assert d[1] > d[0] and d[1] > d[2]


def test_trip_interval_edges(motor, tables):
    """误动区间端点两侧判定相反（端点来自启动持续时间穿过 t_s、合闸电流穿过定值或停滞的边界）。"""
    acc = A.Reacceleration(motor, A.Load(a=1.0), tables)
    for t_d in (0.5, 1.1):
        iv = A.trip_intervals(acc, BC10, t_d)
        assert iv, "恒转矩应有误动区间"
        for x in iv:
            for edge, inside in ((x["hFrom"], 1.002), (x["hTo"], 0.998)):
                if edge is None:
                    continue
                assert acc.element(BC10, edge * inside, t_d)["trips"]
                assert not acc.element(BC10, edge * (2 - inside), t_d)["trips"]


def test_slip_grid_refinement(motor, tables):
    """网络表加密一倍，启动持续时间变化 < 0.5%。"""
    dense = A.network_tables(S3, {"M1": motor}, points=["switch:BC10"], slips=A.default_slips(motor.s_n, 96),
                             **S3_SWITCHING)
    a = A.Reacceleration(motor, A.Load(a=0.0), tables)
    b = A.Reacceleration(motor, A.Load(a=0.0), dense)
    for h, t_d in ((0.5, 0.8), (1.0, 1.1), (2.0, 1.1)):
        d0, d1 = a.element(BC10, h, t_d)["durationS"], b.element(BC10, h, t_d)["durationS"]
        assert d0 > 0 and d1 == pytest.approx(d0, rel=5e-3)


def test_sweep_point_at_locked_rotor_reproduces_snapshot():
    base = MR.snapshot(S3, open_sw=["TL1", "T1"], close_sw=["BC10"], restart=["M1"], cap_out=("VC1",))
    lr = (base["motors"]["M1"]["lockedRotorMW"], base["motors"]["M1"]["lockedRotorMvar"])
    sw = MR.snapshot(S3, open_sw=["TL1", "T1"], close_sw=["BC10"], restart=["M1"], cap_out=("VC1",), which=(),
                     sweep=[{"M1": lr}])
    assert "running" not in sw and "locked" not in sw
    pt = sw["sweep"][0]
    assert max(abs(pt["vmPu"][n] - base["locked"]["vmPu"][n]) for n in pt["vmPu"]) < 1e-12
    assert pt["switches"]["switch:BC10"] == pytest.approx(base["locked"]["switches"]["switch:BC10"], rel=1e-12)
    assert sw["sweepCrossCheck"][0]["maxAbsDvmPu"] < 1e-9


def test_committed_accel_summary_reproduces():
    """入库的 accel/summary.json 中 S3-base、M1、事故前电势、主表一次扫描可由工具复现。"""
    path = TR4 / "accel" / "summary.json"
    if not path.exists():
        pytest.skip("accel/summary.json 尚未生成")
    summary = json.loads(path.read_text(encoding="utf-8"))
    case = next(c for c in summary["cases"] if c["case"] == "S3-base")
    run = next(r for r in case["runs"] if r["combo"] == "M1" and r["sourceEmf"] == "pre-event" and r["tag"] == "主表")
    var = summary["scenario"]["variants"][summary["scenario"]["baseVariant"]]
    m = A.motor_from_network(S3, "M1", **var)
    els = [e for e in case["elements"] if e["name"] == BC10["name"]]
    tab = A.network_tables(S3, {"M1": m}, points=[els[0]["point"]], open_sw=run["open"], close_sw=run["close"],
                           cap_out=tuple(run["capOut"]), mode_id=case["runs"][0]["baseMode"], source_emf="pre-event")
    for lname in ("平方转矩", "恒转矩"):
        acc = A.Reacceleration(m, A.Load(**summary["scenario"]["loads"][lname]), tab)
        got = A.summarize_element(acc, els[0], summary["scenario"]["tdS"], h_range=tuple(summary["scenario"]["hRangeS"]))
        ref = next(e for e in run["loads"][lname]["elements"] if e["element"]["name"] == BC10["name"])
        for g, r in zip(got["byTd"], ref["byTd"]):
            assert len(g["tripIntervalsH"]) == len(r["tripIntervalsH"])
            for x, y in zip(g["tripIntervalsH"], r["tripIntervalsH"]):
                for k in ("hFrom", "hTo"):
                    assert (x[k] is None) == (y[k] is None)
                    if x[k] is not None:
                        assert x[k] == pytest.approx(y[k], rel=1e-4)
            if r["maxDurationS"] == "inf":
                assert g["maxDurationS"] == math.inf
            else:
                assert g["maxDurationS"] == pytest.approx(r["maxDurationS"], rel=1e-5)

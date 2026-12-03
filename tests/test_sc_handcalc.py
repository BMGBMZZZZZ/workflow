"""验算案例：IEC 60909-0:2016 三相短路手算，对照 perunit 与 pandapower。

故障点 LOAD-10（10 kV，经 1.5 km 电缆接主母线），只有上级电网供短路电流（所有本地电源退出）：

    Z_Q  = c·U_n² / S″_kQ，R_Q/X_Q = rx                         （上级系统等值阻抗）
    Z_L  = (r'·θ 修正 + j x')·l，min 工况 r' 按 R = R20·[1 + 0.004·(θe − 20)]
    I″k  = c·U_n / (√3·|Z_Q + Z_L|)
    κ    = 1.02 + 0.98·e^(−3R/X)，i_p = κ·√2·I″k                 （辐射网，按故障点 R/X）
    m    = [e^(4·f·T_k·ln(κ−1)) − 1] / (2·f·T_k·ln(κ−1))，n = 1（远离发电机），I_th = I″k·√(m + n)

c_max = 1.10、c_min = 1.00（U_n 在 1 kV 以上至 35 kV，IEC 60909-0:2016 表 1）。f = 50 Hz，T_k = 1 s
（设备热稳定校核另按 0.5 s、2.2 s 验算，见 test_ith_at_clearing_time_matches_hand）。
"""

import math

import pytest

from conftest import require, state

require("pandapower.shortcircuit")


def hand(b, case, tk=1.0):
    net = b.net
    eg = net.ext_grid.loc[b.index("ext_grid", "GRID")]
    ln = net.line.loc[b.index("line", "L-LOAD")]
    un = 10.0
    c = 1.10 if case == "max" else 1.00
    s_sc = eg["s_sc_max_mva"] if case == "max" else eg["s_sc_min_mva"]
    rx = eg["rx_max"] if case == "max" else eg["rx_min"]
    zq = c * un**2 / s_sc
    xq = zq / math.sqrt(1 + rx**2)
    rq = rx * xq
    r20 = ln["r_ohm_per_km"] * ln["length_km"]
    rl = r20 if case == "max" else r20 * (1 + 0.004 * (ln["endtemp_degree"] - 20))
    xl = ln["x_ohm_per_km"] * ln["length_km"]
    r, x = rq + rl, xq + xl
    ik = c * un / (math.sqrt(3) * math.hypot(r, x))
    kappa = 1.02 + 0.98 * math.exp(-3 * r / x)
    f = 50.0
    lk = math.log(kappa - 1)
    m = (math.exp(4 * f * tk * lk) - 1) / (2 * f * tk * lk)
    return {"ikss": ik, "ip": kappa * math.sqrt(2) * ik, "ith": ik * math.sqrt(m + 1.0), "kappa": kappa}


@pytest.mark.parametrize("case", ["max", "min"])
@pytest.mark.parametrize("engine", ["perunit", "pandapower"])
def test_grid_only_fault_at_load_bus(demo_binding, engine, case):
    if engine == "perunit":
        require("perunit")
    from wf import solve

    b = demo_binding
    net = solve.build_sc_variant(b, state(online=()))  # 本地电源全部退出
    assert solve.run_sc(net, engine, case, {"tkS": 1.0, "lvTolPercent": 10})["status"] == "ok"
    got = net.res_bus_sc.loc[b.bus_index("LOAD-10")]
    exp = hand(b, case)
    # 实测与手算相差在 1e-16 量级；1e-9 的容差足以发现任何建模或系数取值上的差异。
    assert got["ikss_ka"] == pytest.approx(exp["ikss"], rel=1e-9)
    assert got["ip_ka"] == pytest.approx(exp["ip"], rel=1e-9)
    assert got["ith_ka"] == pytest.approx(exp["ith"], rel=1e-9)


def test_handcalc_numbers_are_the_documented_ones(demo_binding):
    """README 里写的验算数字（150/80 MVA，1.5 km NA2XS2Y 1x185）。"""
    mx, mn = hand(demo_binding, "max"), hand(demo_binding, "min")
    assert (round(mx["ikss"], 3), round(mx["ip"], 2), round(mx["ith"], 3)) == (6.627, 12.80, 6.660)
    assert (round(mn["ikss"], 3), round(mn["ip"], 2), round(mn["ith"], 3)) == (3.758, 6.92, 3.774)


def test_converter_only_island_is_refused_and_estimated(demo_binding):
    require("perunit")
    from wf import solve

    b = demo_binding
    act = state(pcc_closed=False, outage={"PCC": ["GRID_LOSS"]}, online=("ESS1",), mode="I", ref=("ess", "ESS1"))
    net = solve.build_sc_variant(b, act)
    assert solve.run_sc(net, "perunit", "max", {})["status"] == "iec60909_not_applicable"
    est = solve.converter_estimate(b, net, ["MAIN-10", "ESS-04"], "max")
    sn, k = 1.5, 1.2
    ir_lv = sn / (math.sqrt(3) * 0.4)  # kA at 0.4 kV
    assert est["buses"]["ESS-04"]["ikssKA"] == pytest.approx(k * ir_lv, rel=1e-12)
    assert est["buses"]["MAIN-10"]["ikssKA"] == pytest.approx(k * ir_lv * 0.4 / 10.0, rel=1e-12)
    est_min = solve.converter_estimate(b, net, ["MAIN-10"], "min")
    assert est_min["buses"]["MAIN-10"]["ikssKA"] == pytest.approx(1.1 * ir_lv * 0.04, rel=1e-12)


def test_perunit_matches_pandapower_with_genset_in_island(demo_binding):
    require("perunit")
    from wf import solve

    b = demo_binding
    act = state(pcc_closed=False, outage={"PCC": ["GRID_LOSS"]}, online=("ESS1",), units_online=("DG1",), mode="I",
                ref=("ess", "ESS1"))
    for case in ("max", "min"):
        a, c = solve.build_sc_variant(b, act), solve.build_sc_variant(b, act)
        assert solve.run_sc(a, "perunit", case, {})["status"] == "ok"
        assert solve.run_sc(c, "pandapower", case, {})["status"] == "ok"
        for bus in b.binding["islandBuses"]:
            i = b.bus_index(bus)
            assert a.res_bus_sc.at[i, "ikss_ka"] == pytest.approx(c.res_bus_sc.at[i, "ikss_ka"], rel=1e-9)


@pytest.mark.parametrize("engine", ["perunit", "pandapower"])
def test_ith_at_clearing_time_matches_hand(demo_binding, engine):
    """【v0.10】设备热稳定校核按各设备的故障持续时间 T_k（clearingS）重算 I_th：分组重算的结果与手算一致。

    手算（最大方式，LOAD-10）：T_k = 0.5 s 时 m 比 1 s 大，I_th 更大；T_k = 2.2 s 时更小。"""
    if engine == "perunit":
        require("perunit")
    from wf import solve

    b = demo_binding
    opts = {"tkS": 1.0, "lvTolPercent": 10, "equipment": [
        {"bus": "LOAD-10", "ratingKA": 31.5, "thermalKA": 31.5, "thermalS": 3.0, "clearingS": 0.5},
        {"bus": "MAIN-10", "ratingKA": 31.5, "thermalKA": 31.5, "thermalS": 3.0, "clearingS": 2.2},
        {"bus": "ESS-04", "ratingKA": 31.5}]}                      # 没给 thermalKA：不参与
    got = {g["tkS"]: g for g in solve.thermal_at_clearing(b, state(online=()), ["LOAD-10", "MAIN-10", "ESS-04"], engine, opts)}
    assert set(got) == {0.5, 2.2} and all(g["status"] == "ok" for g in got.values())
    assert set(got[0.5]["buses"]) == {"LOAD-10"} and set(got[2.2]["buses"]) == {"MAIN-10"}
    h05, h22, h1 = hand(b, "max", 0.5), hand(b, "max", 2.2), hand(b, "max", 1.0)
    assert got[0.5]["buses"]["LOAD-10"] == pytest.approx(h05["ith"], rel=1e-9)
    assert h05["ith"] > h1["ith"] > h22["ith"] > h1["ikss"]
    # 不带电的母线不算
    assert solve.thermal_at_clearing(b, state(online=()), ["MAIN-10"], engine, opts)[0]["buses"].keys() == {"MAIN-10"}

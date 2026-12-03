"""电动机自启动静态快照（tools/motor_restart.py）的验算。

手算（单回路恒阻抗分压，全部折算到 10.5 kV，c = 1）：
    外网 S″k,min = 180 MVA、R/X = 0.1：|Z_Q| = 10.5²/180 = 0.61250 Ω → R_Q = 0.060946，X_Q = 0.609460 Ω
    主变 12.5 MVA、u_k 8%、u_kr 0.8%：|Z_T| = 0.08·10.5²/12.5 = 0.70560 Ω → R_T = 0.070560，X_T = 0.702063 Ω
    电动机 2.5 MW、η 0.91、cosφ 0.82、I_LR/I_rM = 6、R/X = 0.1：S_rM = 3.35031 MVA，S_LR = 20.1019 MVA，
        |Z_LR| = 10.5²/20.1018 = 5.48457 Ω → R = 0.545735，X = 5.457351 Ω；1 pu 下 P = 2.0002 MW，Q = 20.0021 Mvar
    U_LV = |Z_LR| / |Z_Q + Z_T + Z_LR| = 5.48457 / |0.677241 + j6.768875| = 5.48457 / 6.80267 = 0.80624 pu
额定运行功率：P = 2.5/0.91 = 2.74725 MW，Q = P·tan(arccos 0.82) = 2.74725 × 0.69800 = 1.91759 Mvar。
等值电势（Z_Q 后，标幺，基准 1 MVA）：并网点带 P + jQ = 20 + j10、电压保持 1.0 时
    Z_Q = (1/180)·(0.1 + j1)/√1.01 = 0.000552771 + j0.00552771，E = |1 + Z_Q·(P − jQ)| = |1.066336 + j0.105032| = 1.071496。
"""

import math

import pytest

from conftest import ROOT, require

require("pandapower")


def _tool():
    import importlib.util

    spec = importlib.util.spec_from_file_location("motor_restart", ROOT / "tools" / "motor_restart.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _loop_net():
    import pandapower as pp

    net = pp.create_empty_network(sn_mva=1.0)
    hv = pp.create_bus(net, 35.0, name="HV")
    lv = pp.create_bus(net, 10.5, name="LV")
    pp.create_ext_grid(net, hv, vm_pu=1.0, s_sc_max_mva=300.0, s_sc_min_mva=180.0, rx_max=0.1, rx_min=0.1, name="GRID")
    pp.create_transformer_from_parameters(net, hv, lv, sn_mva=12.5, vn_hv_kv=35.0, vn_lv_kv=10.5, vk_percent=8.0,
                                          vkr_percent=0.8, pfe_kw=0.0, i0_percent=0.0, name="T")
    pp.create_motor(net, lv, pn_mech_mw=2.5, cos_phi=0.82, efficiency_percent=91.0, loading_percent=0.0, lrc_pu=6.0,
                    vn_kv=10.5, rx=0.1, cos_phi_n=0.82, efficiency_n_percent=91.0, name="M")
    return net


def test_element_models_hand_values():
    mr = _tool()
    net = _loop_net()
    p, q = mr.running_pq(net.motor.loc[0])
    assert (p, q) == (pytest.approx(2.74725, abs=1e-5), pytest.approx(1.91759, abs=1e-5))
    p, q = mr.locked_rotor_pq(net.motor.loc[0], 10.5)
    assert math.hypot(p, q) == pytest.approx(20.1018, abs=1e-4) and q / p == pytest.approx(10.0, rel=1e-12)
    assert (p, q) == (pytest.approx(2.0002, abs=1e-4), pytest.approx(20.0021, abs=1e-4))


@pytest.mark.parametrize("engine", ["perunit", "pandapower"])
def test_locked_rotor_voltage_matches_hand(engine):
    if engine == "perunit":
        require("perunit")
    import pandapower as pp

    from wf.solve import run_pf

    mr = _tool()
    net = _loop_net()
    mr.add_source_impedance(net, 0, 180.0, 0.1)
    p, q = mr.locked_rotor_pq(net.motor.loc[0], 10.5)
    pp.create_shunt(net, 1, q_mvar=q, p_mw=p, name="LR:M")
    assert run_pf(net, engine)["converged"]
    zq, zt = 10.5 ** 2 / 180, 0.08 * 10.5 ** 2 / 12.5
    zl = 10.5 ** 2 / (6 * 2.5 / (0.91 * 0.82))
    z = lambda m, rx: complex(rx * m / math.hypot(rx, 1), m / math.hypot(rx, 1))  # noqa: E731
    rt = 0.008 * 10.5 ** 2 / 12.5
    zt_c = complex(rt, math.sqrt(zt ** 2 - rt ** 2))
    u = abs(z(zl, 0.1)) / abs(z(zq, 0.1) + zt_c + z(zl, 0.1))
    assert u == pytest.approx(0.80624, abs=1e-5)
    assert float(net.res_bus.at[1, "vm_pu"]) == pytest.approx(u, rel=1e-6)
    # 不串系统阻抗时 35 kV 母线不跌，压降偏小
    net2 = _loop_net()
    pp.create_shunt(net2, 1, q_mvar=q, p_mw=p)
    assert run_pf(net2, engine)["converged"]
    assert float(net2.res_bus.at[1, "vm_pu"]) > u + 0.05


@pytest.mark.parametrize("engine", ["perunit", "pandapower"])
def test_source_emf_holds_pcc_voltage_hand(engine):
    """等值电势按“并网点保持设定电压”求出，与手算 E = |1 + Z_Q·(P − jQ)| 一致（见模块说明）。"""
    if engine == "perunit":
        require("perunit")
    import pandapower as pp

    mr = _tool()
    net = pp.create_empty_network(sn_mva=1.0)
    hv = pp.create_bus(net, 35.0, name="HV")
    pp.create_ext_grid(net, hv, vm_pu=1.0, name="GRID")
    pp.create_load(net, hv, p_mw=20.0, q_mvar=10.0)
    mr.add_source_impedance(net, 0, 180.0, 0.1)
    run = mr.hold_bus_voltage(net, {0: (hv, 1.0)}, engine)
    assert run["converged"]
    assert float(net.res_bus.at[hv, "vm_pu"]) == pytest.approx(1.0, abs=1e-9)
    assert float(net.ext_grid.at[0, "vm_pu"]) == pytest.approx(1.071496, abs=1e-6)


@pytest.mark.parametrize("emf, e_pu, t2_pct, u_l1, below80, i_bc10, ratio", [
    ("pre-event", 1.0372, 91.7, 0.819, "ok", 947.4, 2.86),
    ("setpoint", 1.0, 96.0, 0.786, "below", 914.3, 2.64),
])
def test_s3_stress_snapshot_after_bc10_transfer(emf, e_pu, t2_pct, u_l1, below80, i_bc10, ratio):
    """S3-stress（tr4 G01，stress 负荷系数 1.15）：T1 失去、BC10 合上、联切三级负荷后，取 F 两段同时最大的小时。

    回归数字（perunit，pandapower 交叉校核 < 1e-9 pu）。两种等值电势：
    * pre-event：事故前 G01 全部负荷、并网点 1.0 时 E = 1.037；联切后电压回升，M1 堵转时 L1 0.819（< 0.85，≥ 0.80），
      BC10 947 A；
    * setpoint：E = 1.0，运行时 T2 96.0%；L1 0.786（< 0.80），BC10 914 A。
    两种下 BC10 电流都超过 tr4 BC10 充电/过流定值 687 A：这条结论与外网口径无关，电压结论则有关。"""
    require("perunit")
    mr = _tool()
    r = mr.snapshot(ROOT / "cases" / "tr4-typical" / "S3-stress", open_sw=["T1"], close_sw=["BC10"], restart=["M1"],
                    cap_out=("VC1",), source_emf=emf)
    assert r["shed"] == ["LOAD_X1", "LOAD_X2"] and r["grid"]["GRID"]["skMVA"] == 180.0
    assert r["sourceEmf"] == emf and r["grid"]["GRID"]["emfPu"] == pytest.approx(e_pu, abs=1e-4)
    assert (r["preEvent"] is None) == (emf == "setpoint")
    run, lr = r["running"], r["locked"]
    assert run["converged"] and lr["converged"]
    assert run["crossCheck"]["maxAbsDvmPu"] < 1e-9 and lr["crossCheck"]["maxAbsDvmPu"] < 1e-9
    assert run["trafos"]["T2"]["loadingPct"] == pytest.approx(t2_pct, abs=0.1)
    assert lr["vmPu"]["L1"] == pytest.approx(u_l1, abs=1e-3) and lr["verdict"] == {"0.85": "below", "0.8": below80}
    assert lr["switches"]["switch:BC10"] * 1000 == pytest.approx(i_bc10, abs=0.5) and i_bc10 > 687.0
    assert r["currentRatioLockedToRunning"]["switch:BC10"] == pytest.approx(ratio, abs=0.01)
    assert r["motors"]["M1"]["lockedRotorMvar"] == pytest.approx(20.002, abs=1e-3)


# ---------------------------------------------------------------- cases/tr4-typical/restart.py（批量与定值对照）
def _driver():
    import importlib.util

    spec = importlib.util.spec_from_file_location("tr4_restart", ROOT / "cases" / "tr4-typical" / "restart.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MAIN = ["PCC", "BC35", "TL1", "TL2", "T1", "T2", "BC10"]


def _modes(*rows):
    cols = ["mode", "regime", "category", *MAIN, "GS10_1", "GS10_2", "pf_equivalent_to", "sc_equivalent_to"]
    return [dict(zip(cols, r.split(","))) for r in rows]


def test_driver_picks_nearest_tr4_post_transfer_mode():
    """T1 失去后 tr4 按 R3 把空充的 TL1 一并断开：取 T1 = 0、BC10 = 1 且其余主回路开关差别最少的方式，
    同样少时取编号小的；接地变列（GS*）不参与比较。"""
    d = _driver()
    modes = _modes("G01,grid,正常,1,1,1,1,1,1,0,1,1,G01,G01",
                   "G03,grid,非正常联络,1,0,1,1,1,1,1,1,0,G03,G03",   # T1 仍在，不是候选
                   "G09,grid,检修,1,1,0,1,0,1,1,1,0,G09,G09",         # 差 TL1 一处
                   "G15,grid,检修,1,0,1,1,0,1,1,1,0,G15,G15",         # 差 BC35 一处，编号大
                   "G19,grid,检修,1,1,0,0,0,1,1,1,0,G19,G19")         # 差两处
    assert d.post_transfer_mode(modes, "G01", MAIN) == ("G09", ["TL1", "T1"], ["BC10"])
    assert d.post_transfer_mode(modes, "G99", MAIN) is None
    assert d.post_transfer_mode(modes[:2], "G01", MAIN) is None


def _settings():
    head = ["zone", "relay", "bay", "cls", "formula", "function", "unit", "lo", "hi", "recommended", "margin", "status",
            "t_s", "modes", "infeasible_modes", "basis_lo", "basis_hi", "note"]
    rows = [
        ["3", "BC10", "母联", "母联分段", "B-1", "充电/过流", "A", "686", "900", "687.0", "", "部分方式无解", "0.9", "G05、G31", "", "", "", ""],
        ["3", "BC10", "母联", "母联分段", "B-2", "复压闭锁过流（电流元件）", "A", "457", "900", "458.0", "", "部分方式无解", "0.9", "G05、G31", "", "", "", ""],
        ["3", "BC10", "母联", "母联分段", "B-2", "复压闭锁过流（低电压元件）", "p.u.", "2.1e-05", "0.7", "2.14e-05", "", "有解", "", "G05、G31", "", "", "0.7 U_n", ""],
        ["3", "BC10", "母联", "母联分段", "B-3", "方向元件", "A", "", "", "投入", "", "必须投入", "", "G05、G31", "", "", "", ""],
        ["3", "BC10", "母联", "母联分段", "B-4", "零序过流", "A", "1", "2", "1.5", "", "有解", "0.9", "G05、G31", "", "", "", ""],
        ["3", "T2H", "主变", "主变压器", "T-3", "高压侧复压过流（电流元件）", "A", "260", "346", "261.0", "", "有解", "1.5", "G05、G31", "", "", "", ""],
        ["3", "T2H", "主变", "主变压器", "T-3", "高压侧复压过流（低电压元件，取高压侧 PT）", "p.u.", "1.18", "0.7", "", "", "无解", "", "G05、G31", "", "", "0.7 U_n", "无解时改取低压侧 PT"],
        ["3", "T2H", "主变", "主变压器", "T-4", "高压侧过流（不带复压）", "A", "390", "1197", "391.0", "", "部分方式无解", "1.5", "G05、G31", "", "", "", ""],
        ["3", "T2H", "主变", "主变压器", "T-5", "过负荷（信号）", "A", "228", "", "228.0", "", "有解", "9.0", "G05、G31", "", "", "", ""],
        ["3", "T2L", "主变低", "主变低压侧", "T-7", "低压侧复压过流（电流元件）", "A", "868", "876", "869.0", "", "有解", "1.2", "G05、G31", "", "", "", ""],
        ["1", "T2L", "主变低", "主变低压侧", "T-6", "低压侧过流", "A", "1302", "3032", "1310.0", "", "有解", "1.2", "G01", "", "", "", ""],
    ]
    return [dict(zip(head, r)) for r in rows]


def test_driver_relay_elements_and_judgement():
    """只取转供后方式所在区的相间元件；“不带复压”是普通过流；复压的低电压元件 tr4 推荐值约 0（永不开放）时
    另按 u_lv_block 判；无解且注明“改取低压侧 PT”的取低压侧电压与上限 0.7。"""
    d = _driver()
    s = _settings()
    bc = d.relay_elements(s, "BC10", "G31", 0.7)
    assert [e["function"] for e in bc] == ["充电/过流", "复压闭锁过流（电流元件）"]
    assert bc[1]["block"]["setPu"] == pytest.approx(2.14e-05) and bc[1]["block"]["hiPu"] == 0.7
    t2h = {e["function"]: e for e in d.relay_elements(s, "T2H", "G31", 0.7)}
    assert set(t2h) == {"高压侧复压过流（电流元件）", "高压侧过流（不带复压）", "过负荷（信号）"}
    assert "block" not in t2h["高压侧过流（不带复压）"] and t2h["高压侧复压过流（电流元件）"]["block"]["lowSide"]
    t2l = d.relay_elements(s, "T2L", "G31", 0.7)
    assert [e["function"] for e in t2l] == ["低压侧复压过流（电流元件）"] and t2l[0]["block"]["setPu"] == 0.7
    # 判定
    oc = d.judge(bc[0], 914.0, 0.785, None, 0.7)
    assert oc["picksUp"] is True
    blk = d.judge(bc[1], 914.0, 0.785, None, 0.7)
    assert (blk["picksUpTr4"], blk["picksUpAtBlock"], blk["picksUp"]) == (False, False, False)
    blk = d.judge(bc[1], 811.0, 0.678, None, 0.7)
    assert (blk["picksUpTr4"], blk["picksUpAtBlock"], blk["picksUp"]) == (False, True, True)
    assert d.judge(t2h["高压侧过流（不带复压）"], 456.0, 0.95, None, 0.7)["picksUp"] is True
    hv = t2h["高压侧复压过流（电流元件）"]
    assert d.judge(hv, 456.0, 0.95, 0.678, 0.7)["picksUp"] is True   # 改取低压侧 0.678 < 0.7
    assert d.judge(hv, 456.0, 0.65, 0.75, 0.7)["picksUp"] is False   # 低压侧 0.75 未开放
    unset = dict(bc[0], setA=None)
    assert d.judge(unset, 914.0, 0.7, None, 0.7)["picksUp"] is None


@pytest.mark.parametrize("emf", ["pre-event", "setpoint"])
def test_committed_restart_summary_reproduces(emf):
    """入库的 restart/summary.json 可复现：S3-stress 单台自启动按记录的开关位置和电势口径重算，电压与 BC10 电流一致；
    包络取两种电势的不利值，BC10 充电/过流在两种下都启动。"""
    require("perunit")
    import json

    summ = json.loads((ROOT / "cases" / "tr4-typical" / "restart" / "summary.json").read_text(encoding="utf-8"))
    row = next(r for r in summ["rows"] if r["case"] == "S3-stress" and r["combo"] == "M1" and r["sourceEmf"] == emf)
    assert row["postMode"] == "G31" and row["open"] == ["TL1", "T1"] and row["close"] == ["BC10"]
    r = _tool().snapshot(ROOT / "cases" / "tr4-typical" / "S3-stress", mode_id=row["baseMode"], open_sw=row["open"],
                         close_sw=row["close"], restart=["M1"], cap_out=tuple(summ["scenario"]["capOut"]), cross_check=None,
                         source_emf=emf)
    assert r["locked"]["minVmPu"] == pytest.approx(row["lockedMinPu"], abs=1e-9)
    assert r["grid"]["GRID"]["emfPu"] == pytest.approx(row["emfPu"], abs=1e-12)
    bc10 = next(e for e in row["elements"] if e["relay"] == "BC10" and e["function"] == "充电/过流")
    assert 1000 * r["locked"]["switches"]["switch:BC10"] == pytest.approx(bc10["measuredA"], abs=1e-6)
    assert bc10["setA"] == 687.0 and bc10["picksUp"] is True
    env = next(e for e in summ["envelope"] if e["case"] == "S3-stress" and e["combo"] == "M1")
    rows = [x for x in summ["rows"] if x["case"] == "S3-stress" and x["combo"] == "M1"]
    assert env["lockedMinPu"] == min(x["lockedMinPu"] for x in rows)
    assert env["measuredAMax"]["BC10 充电/过流"] == max(
        e["measuredA"] for x in rows for e in x["elements"] if e["relay"] == "BC10" and e["function"] == "充电/过流")
    assert sorted(env["picksUp"]["BC10 充电/过流"]) == ["pre-event", "setpoint"]

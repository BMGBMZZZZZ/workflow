"""tr4-typical 转换算例上发现的问题的回归测试：孤网合环判据、调度宿主越限标志升级为告警、
全年潮流与 N-1 越限进入 findings；调度宿主 v0.2 的切负荷、备用 SOC、分组供电核对与全年孤网算例；
孤网只有变流器时保护灵敏度按保护安装处电流估算；负荷按馈线分组；孤网失去储能的 N-1 标为上界。"""

import csv
import json

import pytest

from conftest import ROOT

CASES = ROOT / "cases" / "tr4-typical"


@pytest.fixture(scope="module")
def s1():
    from wf import binding

    return binding.load(CASES / "S1-base" / "binding.json")


def _row(rep, **pos):
    return next(r for r in rep["rows"] if all(r["switches"][k] == v for k, v in pos.items()))


def test_island_loop_is_rejected(s1):
    """两台主变经 35 kV 母联与 10 kV 母联并列：并网与孤网都是电磁环网（tr4 R2）。"""
    from wf.modes import enumerate_modes

    rep = enumerate_modes(s1)
    closed = dict(BC35=True, TL1=True, TL2=True, T1=True, T2=True, BC10=True)
    assert "LOOP" in _row(rep, PCC=True, **closed)["violations"]
    island = _row(rep, PCC=False, **closed)
    assert not island["legal"] and "LOOP" in island["violations"]
    # 声明的 G01 / I01（10 kV 母联分列）仍合法
    assert _row(rep, PCC=False, **(closed | {"BC10": False}))["declaredAs"] == ["I01"]
    assert not rep["declaredIllegal"]


def test_island_loop_allowed_when_declared(s1):
    import copy

    from wf.modes import enumerate_modes

    b = copy.copy(s1)
    b.binding = copy.deepcopy(s1.binding)
    b.binding["topology"]["allowLoop"] = True
    rep = enumerate_modes(b)
    assert _row(rep, PCC=False, BC35=True, TL1=True, TL2=True, T1=True, T2=True, BC10=True)["legal"]


def test_dispatch_import_limit_becomes_warning(tmp_path):
    from wf.pipeline import _dispatch_findings

    seg = tmp_path / "dispatch.segments.csv"
    with open(seg, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["startMin", "endMin", "mode", "gridMW", "flags"])
        w.writerow([0, 60, "G", 29.0, ""])
        w.writerow([60, 120, "G", 36.0, "IMPORT_LIMIT_EXCEEDED"])
        w.writerow([120, 150, "G", 32.0, "CURTAILED|IMPORT_LIMIT_EXCEEDED"])
    rep = {"flags": ["CURTAILED", "IMPORT_LIMIT_EXCEEDED"], "totals": {"importLimitExceededHours": 1.5}}
    out = _dispatch_findings(rep, {"policy": {"pcc": {"maxImportMW": 30.0}}}, seg)
    assert [f["code"] for f in out] == ["DISPATCH_IMPORT_LIMIT_EXCEEDED"]
    f = out[0]
    assert f["severity"] == "warning" and f["maxImportMW"] == 36.0
    assert f["excessMWh"] == pytest.approx(6.0 + 2.0 * 0.5)
    assert _dispatch_findings({"flags": ["CURTAILED"], "totals": {}}, {}, seg) == []


def test_dispatch_shedding_and_reserve_become_findings(tmp_path):
    """v0.2：切负荷是处置结果，但缺供电量须进 findings（告警）；动用备用 SOC 作为提示，注明失网桥接裕度下降。
    数字取 S1-stress 按馈线拆组后的调度结果：缺供 1262.7 MWh / 140.5 h，LOAD_X1 供电 98.103 %、LOAD_X2 99.793 %，
    一二级负荷 100 %，备用 SOC 动用 818 h。"""
    from wf.pipeline import _dispatch_findings

    rep = {"flags": ["CURTAILED", "IMPORT_CAP_BINDING", "LOAD_SHED", "RESERVE_USED"],
           "totals": {"shedMWh": 1262.70, "shedHours": 140.5, "servedPct": 99.533, "importCapBindingHours": 818.0,
                      "reserveUsedHours": 818.0, "minSoc": 0.1006,
                      "loads": {"LOAD_X1": {"demandMWh": 60019.4, "servedMWh": 58880.7},
                                "LOAD_X2": {"demandMWh": 60019.4, "servedMWh": 59895.4},
                                "LOAD_F1": {"demandMWh": 75037.8, "servedMWh": 75037.8},
                                "LOAD_F2": {"demandMWh": 75037.8, "servedMWh": 75037.8}}},
           "actions": [{"kind": "SHED"}, {"kind": "ARM"}, {"kind": "LOAD_RESTORE"}, {"kind": "SOC_SHED"}]}
    case = {"policy": {"pcc": {"maxImportMW": 30.0}, "storage": {"gridReserveSoc": 0.3}}}
    out = {f["code"]: f for f in _dispatch_findings(rep, case, tmp_path / "none.csv")}
    assert set(out) == {"DISPATCH_LOAD_SHED", "DISPATCH_RESERVE_USED"}
    shed = out["DISPATCH_LOAD_SHED"]
    assert shed["severity"] == "warning" and shed["sheds"] == 2 and shed["restores"] == 1
    by = shed["servedPctByGroup"]
    assert by["LOAD_F1"] == pytest.approx(100.0) and by["LOAD_F2"] == pytest.approx(100.0)
    assert by["LOAD_X1"] == pytest.approx(100 * 58880.7 / 60019.4)
    assert by["LOAD_X2"] == pytest.approx(100 * 59895.4 / 60019.4)
    res = out["DISPATCH_RESERVE_USED"]
    assert res["severity"] == "info" and res["hours"] == 818.0 and res["reserveSoc"] == 0.3
    # 软约束：越限只记录不处置，告警须说明原因
    rep2 = {"flags": ["IMPORT_LIMIT_EXCEEDED"], "totals": {"importLimitExceededHours": 2.0}}
    soft = _dispatch_findings(rep2, {"policy": {"pcc": {"maxImportMW": 30.0, "importLimit": "soft"}}}, tmp_path / "none.csv")
    assert soft[0]["importLimit"] == "soft" and "soft" in soft[0]["message"]
    unacted = _dispatch_findings({"flags": ["SOC_SHED_EDGE_UNACTED"], "totals": {}}, {}, tmp_path / "none.csv")
    assert [f["code"] for f in unacted] == ["DISPATCH_SOC_SHED_UNACTED"]


def test_protected_reserve_becomes_an_info_finding(tmp_path):
    """el-banlance-mg v0.3 的一二级负荷备用：派生参数、备用点切负荷次数和保护组 / 其余供电率进 findings（提示）。
    数字取 S7 全年孤网 base 的调度结果（4 h、按 F 峰值 4.00032 MW，备用点 SOC 0.32054）。"""
    from wf.pipeline import _dispatch_findings

    rs = {"protect": ["LOAD_F1", "LOAD_F2"], "hours": 4.0, "basis": "peak", "protectedMW": 4.00032, "levelSoc": 0.11,
          "energyMWh": 16.84345, "soc": 0.32054, "hysteresisSoc": 0.01, "restoreSoc": 0.33054, "shedAtReserve": True}
    rep = {"flags": ["LOAD_SHED"], "derived": {"restoreWithinStep": True, "reserve": rs},
           "totals": {"shedMWh": 10.0, "loads": {"LOAD_X1": {"demandMWh": 100.0, "servedMWh": 40.0},
                                                 "LOAD_X2": {"demandMWh": 100.0, "servedMWh": 60.0},
                                                 "LOAD_F1": {"demandMWh": 200.0, "servedMWh": 170.0},
                                                 "LOAD_F2": {"demandMWh": 200.0, "servedMWh": 170.0}}},
           "actions": [{"kind": "SHED", "reason": "reserve"}, {"kind": "SHED", "reason": "reserve"},
                       {"kind": "SHED", "reason": "capacity"}, {"kind": "SOC_SHED"}]}
    out = {f["code"]: f for f in _dispatch_findings(rep, {}, tmp_path / "none.csv")}
    f = out["DISPATCH_PROTECTED_RESERVE"]
    assert f["severity"] == "info" and f["reserveSheds"] == 2 and f["restoreWithinStep"] is True
    assert f["protectedServedPct"] == pytest.approx(85.0) and f["otherServedPct"] == pytest.approx(50.0)
    assert "SOC 0.3205" in f["message"] and "4.000 MW" in f["message"]
    rs2 = rs | {"shedAtReserve": False}
    f2 = {x["code"]: x for x in _dispatch_findings(rep | {"derived": {"reserve": rs2}}, {}, tmp_path / "none.csv")}
    assert "守不住" in f2["DISPATCH_PROTECTED_RESERVE"]["message"]


def test_dispatch_vs_ledger_checks_served_energy():
    """v0.2 的报告有实际供电、缺供和分组供电：与 fsm-mg 账本逐项核对，任一项不符即不成立。"""
    from wf.pipeline import _dispatch_vs_ledger

    rep = {"horizon": {"hours": 1}, "totals": {
        "demandMWh": 10.0, "servedMWh": 8.0, "shedMWh": 2.0, "renewableMWh": 3.0, "gridImportMWh": 5.0, "gridExportMWh": 0.0,
        "storageDischargeMWh": 0.0, "storageChargeMWh": 0.0, "dieselMWh": 0.0,
        "loads": {"F": {"demandMWh": 6.0, "servedMWh": 6.0}, "X": {"demandMWh": 4.0, "servedMWh": 2.0}}}}
    res = {"status": "completed", "throughMin": 60.0, "totals": {
        "demandMWh": 10.0, "servedMWh": 8.0, "physicalENSMWh": 2.0, "pvMWh": 3.0, "gridMWh": 5.0,
        "storageDischargeMWh": 0.0, "storageChargeMWh": 0.0, "dieselMWh": 0.0},
        "loadTotals": {"F": {"servedMWh": 6.0}, "X": {"servedMWh": 2.0}}}
    dv = _dispatch_vs_ledger(rep, res)
    assert dv["ok"] and {"servedMWh", "physicalENSMWh", "servedMWh[F]", "servedMWh[X]"} <= set(dv["rows"])
    res["loadTotals"]["X"]["servedMWh"] = 2.5
    assert not _dispatch_vs_ledger(rep, res)["ok"]


def _build_case_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("tr4_build_case", CASES / "build_case.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_tr4_dispatch_maps_load_classes_and_regimes():
    """tr4 先切 X 点（三级）、再切 F 点（二级及以上）。每条馈线一个负荷组（按馈线开关减载）：X1 1 级、X2 2 级，
    F1、F2 同为 3 级（fsm-mg 只有 1～3 级）。并网时购电上限为硬约束，fsm-mg 的 config.pcc 按同一上限自查；
    孤网从 I 起算，储能作参考源，soc.shed 严格高于 soc_min（fsm-mg 的要求）。"""
    import types

    bc = _build_case_module()
    m = types.SimpleNamespace(loads=[
        {"id": "LD_F1", "bus": "F1", "section": 1, "share": 0.5556, "pf": 0.95},
        {"id": "LD_X1", "bus": "X1", "section": 1, "share": 0.4444, "pf": 0.9},
        {"id": "LD_F2", "bus": "F2", "section": 2, "share": 0.5556, "pf": 0.95},
        {"id": "LD_X2", "bus": "X2", "section": 2, "share": 0.4444, "pf": 0.9}])
    groups = bc.feeder_groups(m)
    assert [g["id"] for g in groups] == ["LOAD_X1", "LOAD_X2", "LOAD_F1", "LOAD_F2"]
    cfg = {"name": "x", "ess_mwh": 80.0, "ess_mw": 20.0,
           "pcs": {"soc_min": 0.1, "soc_max": 1.0, "soc_island_reserve": 0.3, "soc_init": 0.5,
                   "eff_charge": 1.0, "eff_discharge": 0.95},
           "grid": {"import_cap_mw": 10.0, "export_cap_mw": 0.0}}
    g = bc.build_dispatch(cfg, "S7", "base", [], groups, "grid")
    i = bc.build_dispatch(cfg, "S7", "base", [], groups, "island")
    for d in (g, i):
        stages = {x["id"]: x["stage"] for x in d["fsm"]["config"]["loads"]}
        assert stages == {"LOAD_X1": 1, "LOAD_X2": 2, "LOAD_F1": 3, "LOAD_F2": 3}
        assert d["fsm"]["config"]["autoShedPermitted"] is True
        assert d["policy"]["storage"]["gridReserveSoc"] == 0.3 and not d["outages"]
    assert g["id"] == "tr4-S7-base" and g["fsm"]["init"]["initialMode"] == "G"
    assert g["fsm"]["config"]["pcc"] == {"maxImportMW": 10.0, "maxExportMW": 0.0}
    assert g["policy"]["pcc"]["importLimit"] == "hard" and g["policy"]["pcc"]["maxImportMW"] == 10.0
    assert i["id"] == "tr4-S7-island-base" and i["fsm"]["init"]["initialMode"] == "I"
    assert i["fsm"]["config"]["reference"] == {"kind": "ess", "id": "ESS"}
    assert i["fsm"]["config"]["switches"] == [{"id": "PCC", "closed": False}] and "pcc" not in i["fsm"]["config"]
    assert i["fsm"]["config"]["soc"]["shed"] == pytest.approx(0.11) and i["policy"]["pcc"] == {}
    # v4：孤网给一二级负荷（F 点）留 4 h 储能备用，复电可从主步内开始；并网算例不加
    assert i["policy"]["shed"] == {"restoreWithinStep": True,
                                   "reserve": {"protect": ["LOAD_F1", "LOAD_F2"], "hours": 4, "basis": "peak"}}
    assert "shed" not in g["policy"]
    # v4：纯离网方案没有并网点：off_grid 项目、不给 pccSwitchId、没有开关；fsm-mg 要求 soc_min < SOC_bs < soc.shed
    o = bc.build_dispatch(cfg | {"grid_connected": False}, "S8", "base", [], groups, "island")
    oc = o["fsm"]["config"]
    assert o["id"] == "tr4-S8-base" and o["fsm"]["init"]["projectType"] == "off_grid"
    assert "pccSwitchId" not in oc and oc["switches"] == [] and oc["reference"] == {"kind": "ess", "id": "ESS"}
    assert 0.1 < oc["soc"]["bs"] < oc["soc"]["shed"] and oc["soc"]["bs"] == pytest.approx(0.105)
    assert o["policy"]["shed"] == i["policy"]["shed"]
    # 段数超出 fsm-mg 的级别：X 点只能占 1、2 级
    m3 = types.SimpleNamespace(loads=m.loads + [{"id": "LD_X3", "bus": "X3", "section": 3, "share": 0.4444, "pf": 0.9}])
    with pytest.raises(SystemExit, match="LD_X3"):
        bc.feeder_groups(m3)
    # 入库算例：剖面列、绑定的负荷组、调度的负荷组一一对应；联切只挂在 10 kV 分段 BC10 上
    for d in ("S1-base", "S7-base"):
        b = json.loads((CASES / d / "binding.json").read_text(encoding="utf-8"))
        dc = json.loads((CASES / d / "dispatch-case.json").read_text(encoding="utf-8"))
        with open(CASES / d / "profiles.csv", encoding="utf-8") as fh:
            cols = next(csv.reader(fh))
        ids = ["LOAD_X1", "LOAD_X2", "LOAD_F1", "LOAD_F2"]
        assert [x["id"] for x in b["elements"]["loads"]] == ids and cols == ids + ["PV"]
        assert [x["id"] for x in dc["fsm"]["config"]["loads"]] == ids
        assert b["contingencyResponse"] == {"shedOnTransfer": {"BC10": ["LOAD_X1", "LOAD_X2"]}}
    # 入库的孤网算例与转换器一致
    disk = json.loads((CASES / "S7-island-base" / "dispatch-case.json").read_text(encoding="utf-8"))
    assert disk["fsm"]["init"]["initialMode"] == "I" and disk["fsm"]["config"]["soc"]["shed"] > disk["fsm"]["config"]["storage"][0]["minMWh"] / disk["fsm"]["config"]["storage"][0]["baseMWh"]


def test_study_violations_become_warnings():
    """全年潮流与 N-1 的越限要进 findings；N-1 按元件合并，并注明基态是否已越限（S5：PV2 跳闸后 TL1 111.6 %）。"""
    from wf.pipeline import _study_findings

    q = {"violations": [{"element": "source:PV1", "quantity": "loading_pct", "topologyMode": "G01", "limit": 100.0,
                         "hours": 9.0, "worst": 109.4, "worstAtMin": 90000}], "notConverged": []}
    n = {"violations": [
        {"element": "line:TL1", "quantity": "loading_pct", "topologyMode": "G01", "contingency": "line:C_PV2",
         "limit": 100.0, "worst": 111.6, "worstAtMin": 90000, "count": 24},
        {"element": "line:TL1", "quantity": "loading_pct", "topologyMode": "G01", "contingency": "source:PV2",
         "limit": 100.0, "worst": 111.5, "worstAtMin": 90000, "count": 24},
        {"element": "source:PV1", "quantity": "loading_pct", "topologyMode": "G01", "contingency": "line:FX1",
         "limit": 100.0, "worst": 109.4, "worstAtMin": 90000, "count": 4},
        {"element": "bus:X1", "quantity": "voltage_pu", "topologyMode": "G01", "contingency": "line:LF1",
         "limit": 0.93, "worst": 0.91, "worstAtMin": 600, "count": 1}],
        "outcomes": [{"topologyMode": "G01", "contingency": "trafo:T1", "status": "COLLAPSE", "detail": "无构网源"}],
        "notConverged": []}
    out = _study_findings(q, n)
    assert all(f["severity"] == "warning" for f in out)
    by = {(f["code"], f.get("element")): f for f in out}
    assert by[("QSTS_LIMIT_VIOLATION", "source:PV1")]["hours"] == 9.0
    tl1 = by[("N1_LIMIT_VIOLATION", "line:TL1")]
    assert tl1["worst"] == 111.6 and tl1["worstContingency"] == "line:C_PV2"
    assert tl1["contingencies"] == ["line:C_PV2", "source:PV2"] and not tl1["baseCaseViolated"]
    assert by[("N1_LIMIT_VIOLATION", "source:PV1")]["baseCaseViolated"]
    assert by[("N1_LIMIT_VIOLATION", "bus:X1")]["worst"] == 0.91  # 低电压按偏离限值的程度取最重
    assert ("N1_COLLAPSE", None) in by
    assert _study_findings(None, None) == [] and _study_findings({"violations": [], "notConverged": []}, None) == []


def test_protection_uses_current_at_relay():
    """S5 G01：TL1、TL2 都接 H1，TL2 背后只有 PV2、ESS2。H1 故障的电流几乎全部经 TL1 来，
    按母线总电流算 TL2 的灵敏系数是 3.5（假安全）；按 TL2 流过的电流，最小方式下为 0（tr4 也判无解）。"""
    from conftest import require

    require("perunit")
    from wf import binding
    from wf.descriptor import energized_buses
    from wf.solve import _sc_table, build_sc_variant, protection_check, relay_currents, run_sc

    b = binding.load(CASES / "S5-base" / "binding.json")
    g01 = b.binding["topology"]["modes"]["G01"]
    actual = {"mode": "G", "switches": [{"id": k, "closed": v} for k, v in g01.items()],
              "sources": [{"id": s, "online": True} for s in b.sources], "units": [], "outages": {}}
    energized, _ = energized_buses(b, actual, "G")
    opts = b.binding["shortCircuit"]
    net = build_sc_variant(b, actual)
    assert run_sc(net, "perunit", "min", opts)["status"] == "ok"
    rc = relay_currents(b, actual, energized, "min", opts, "perunit", "pandapower")
    row = {"signature": "sc_test", "mode": "G", "hours": 1.0, "energizedBuses": energized,
           "results": {"min": {"status": "ok", "buses": _sc_table(b, net, energized), "relayCurrents": rc}}}
    prot = {p["id"]: p for p in protection_check(b, [row])}
    tl1, tl2 = prot["TL1-OC3"]["sections"][0], prot["TL2-OC3"]["sections"][0]
    assert tl1["relayIk3MinKA"] == pytest.approx(tl1["busIk3MinKA"], rel=1e-12)  # H1 的电流全部经 TL1
    assert tl2["busIk3MinKA"] == pytest.approx(tl1["busIk3MinKA"], rel=1e-12)
    assert tl2["relayIk3MinKA"] == 0.0 and tl2["kSen"] == 0.0 and prot["TL2-OC3"]["status"] == "insufficient"
    assert "converters" in tl2["method"]
    # 辐射式馈线：保护安装处电流就是母线电流，结论不变
    fx1 = prot["FX1-OC3"]["sections"][0]
    assert fx1["relayIk3MinKA"] == pytest.approx(fx1["busIk3MinKA"], rel=1e-9) and prot["FX1-OC3"]["status"] == "ok"
    # perunit 与 pandapower 的支路电流一致
    assert all(abs(v["ikssKA"] - v["crossCheckIkssKA"]) <= 1e-9 * max(1.0, v["ikssKA"]) for v in rc.values())


def test_island_protection_uses_relay_current_estimate():
    """S7 全年孤网 I01 只有变流器，IEC 60909 不适用，改用限流估算（W6）。tr4 最小方式（mgflow/sc.py θ_min）
    光伏不在线、储能只有黑启动的 ESS2 在线：各母线三相 0.605 kA、两相 524 A。按保护安装处电流：ESS2 的保护
    背后就是 ESS2 本身，流过的只有负荷电流（tr4 12 A），估算为 0；PV、ESS、LF 的过流Ⅲ段灵敏系数低于 1.5，
    FX 满足，与 tr4 07_settings 的 I01 结论一致。修复前按母线总电流、计入全部变流器（2.419 kA）且不乘 √3/2，
    灵敏系数 3.5–11.3，假安全。"""
    import math

    from conftest import require

    require("perunit")
    from wf import binding
    from wf.descriptor import energized_buses
    from wf.solve import build_sc_variant, converter_estimate, converter_relay_estimate, protection_check, run_sc

    b = binding.load(CASES / "S7-island-base" / "binding.json")
    i01 = b.binding["topology"]["modes"]["I01"]
    actual = {"mode": "I", "switches": [{"id": k, "closed": v} for k, v in i01.items()],
              "sources": [{"id": s, "online": True} for s in b.sources], "units": [], "outages": {}}
    energized, _ = energized_buses(b, actual, "I")
    opts = b.binding["shortCircuit"]
    net = build_sc_variant(b, actual)
    assert run_sc(net, "perunit", "min", opts)["status"] == "iec60909_not_applicable"
    est = converter_estimate(b, net, energized, "min")
    rel = converter_relay_estimate(b, net, actual, energized, "min", opts)
    ik3 = 1.1 * 10.0 / (math.sqrt(3) * float(net.bus.at[b.bus_index("ESS2"), "vn_kv"]))  # 只有 ESS2，k_min = 1.1
    assert ik3 == pytest.approx(0.605, abs=1e-3)  # tr4 06_fault_levels：I01 最小三相
    assert all(v["ikssKA"] == pytest.approx(ik3, rel=1e-12) for v in est["buses"].values())
    assert rel["ESS2-OC3"]["ikssKA"] == 0.0 and rel["ESS2-OC3"]["sources"] == []
    assert rel["ESS1-OC3"]["sources"] == ["ESS2"] and not rel["ESS1-OC3"]["meshed"]
    row = {"signature": "sc_test", "mode": "I", "hours": 1.0, "energizedBuses": energized,
           "results": {"min": {"status": "iec60909_not_applicable", "converterEstimate": est, "relayEstimate": rel}}}
    prot = {p["id"]: p for p in protection_check(b, [row])}
    ik2_a = ik3 * math.sqrt(3) / 2 * 1000.0
    for pid in ("FX1-OC3", "LF1-OC3", "PV1-OC3", "ESS1-OC3"):
        assert prot[pid]["sections"][0]["kSen"] == pytest.approx(ik2_a / prot[pid]["pickupA"], rel=1e-9)
    assert prot["ESS2-OC3"]["worstKSen"] == 0.0 and "current in line:C_ESS2" in prot["ESS2-OC3"]["sections"][0]["method"]
    assert {pid for pid, p in prot.items() if p["status"] == "insufficient"} == {
        "LF1-OC3", "LF2-OC3", "PV1-OC3", "PV2-OC3", "ESS1-OC3", "ESS2-OC3"}
    assert prot["FX1-OC3"]["status"] == prot["FX2-OC3"]["status"] == "ok"


def test_protection_branch_is_validated(tmp_path):
    import copy

    from wf import binding

    src = json.loads((CASES / "S5-base" / "binding.json").read_text(encoding="utf-8"))
    for bad, msg in (("line:NOPE", "NOPE"), ("line:TL1:hv", "branch"), ("line:C_PV1", "端点")):
        d = copy.deepcopy(src)
        d["network"]["file"] = str((CASES / "S5-base" / d["network"]["file"]).resolve())
        d["shortCircuit"]["protection"][0]["branch"] = bad  # FX1-OC3，校核点 X1
        p = tmp_path / "binding.json"
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(binding.BindingError, match=msg):
            binding.load(p)


def test_pv_member_loss_is_not_picked_up_by_the_other_pv_member():
    """光伏按最大功率跟踪运行：同组一台退出后，另一台不能替它多发，缺额由构网储能平衡。
    S7 全年孤网（I01，10 kV 母联合）：光伏共 16 MW，两台各 8 MW（额定 10 MW）。C_PV1 退出后 PV2 仍为 8 MW；
    原先把 PV1 的份额转给 PV2，PV2 16 MW（160%），孤网又不限幅，报出不存在的电源过载。"""
    from wf import binding, contingency
    from wf.topology import Mapper

    b = binding.load(CASES / "S7-base" / "binding.json")
    a = {"mode": "I", "reference": {"kind": "ess", "id": "ESS"}, "switches": [{"id": "PCC", "closed": False}],
         "sources": [{"id": "ESS", "kind": "ess", "online": True}, {"id": "PV", "kind": "pv", "online": True}],
         "units": [], "loads": [], "outages": {}}
    iv = {"startMin": 0, "endMin": 60, "mode": "I", "actual": a,
          "loads": _feeders(F=4.0, X=3.2),
          "renewableMW": {"PV": 16.0}, "storage": [{"id": "ESS", "acMW": 7.2 - 16.0}], "gridMW": 0.0}
    rep = contingency.run(b, {"intervals": [iv]}, Mapper(b), engine="pandapower",
                          config={"sample": "all", "classes": ["branch", "source"]})
    o = next(x for x in rep["outcomes"] if x["topologyMode"] == "I01" and x["contingency"] == "line:C_PV1")
    assert o["status"] == "ok", o
    assert o["droppedSources"] == ["PV1"] and o["assumptionFlags"] == []   # 失去的是光伏，不涉及过频降功率
    assert not [v for v in rep["violations"] if v["element"].startswith("source:PV")]
    # 储能（构网）一台退出：另一台按额定容量承担全部充电功率 8.8 MW（额定 10 MW），不越限
    o = next(x for x in rep["outcomes"] if x["topologyMode"] == "I01" and x["contingency"] == "source:ESS1")
    assert o["status"] == "ok" and o["worstLoadingElement"] == "source:ESS2" and 80 < o["worstLoadingPct"] < 100
    assert o["droppedSources"] == ["ESS1"] and o["assumptionFlags"] == ["NO_PV_FREQUENCY_RESPONSE"]


def _feeders(F: float, X: float) -> list[dict]:
    """tr4 两段镜像模板：F 点、X 点负荷在两段均分，每条馈线一个负荷组。"""
    return [{"id": f"LOAD_{c}{k}", "servedMW": v / 2} for c, v in (("F", F), ("X", X)) for k in (1, 2)]


def test_island_storage_loss_is_an_upper_bound_only_when_pv_surplus():
    """孤网失去一台储能：
    * 原在充电、光伏有出力（功率富余、频率升高）：剩余储能负载率未计光伏过频降功率，是上界，findings 注明并给出措施；
    * 原在放电（功率缺额）：光伏帮不上，过载是真实的，不标上界。
    S7 孤网（两台储能各 10 MVA，参考源 ESS2 承担全岛无功）：
    * 白天光伏 19 MW、负荷 3 MW，两台储能共充约 16 MW；ESS1 退出后 ESS2 吸收全部富余，约 158%；
    * 夜间负荷 16 MW 全由储能放电；ESS1 退出后 ESS2 放电 16 MW，加上负荷无功（约 6.4 Mvar），约 174%，不是上界。"""
    from wf import binding, contingency
    from wf.pipeline import _study_findings
    from wf.topology import Mapper

    b = binding.load(CASES / "S7-base" / "binding.json")
    a = {"mode": "I", "reference": {"kind": "ess", "id": "ESS"}, "switches": [{"id": "PCC", "closed": False}],
         "sources": [{"id": "ESS", "kind": "ess", "online": True}, {"id": "PV", "kind": "pv", "online": True}],
         "units": [], "loads": [], "outages": {}}
    day = {"startMin": 0, "endMin": 60, "mode": "I", "actual": a, "loads": _feeders(F=1.5, X=1.5),
           "renewableMW": {"PV": 19.0}, "storage": [{"id": "ESS", "acMW": 3.0 - 19.0}], "gridMW": 0.0}
    night = {"startMin": 60, "endMin": 120, "mode": "I", "actual": a, "loads": _feeders(F=9.0, X=7.0),
             "renewableMW": {"PV": 0.0}, "storage": [{"id": "ESS", "acMW": 16.0}], "gridMW": 0.0}
    for iv, upper, pct in ((day, True, 158.3), (night, False, 173.6)):
        rep = contingency.run(b, {"intervals": [iv]}, Mapper(b), engine="pandapower",
                              config={"sample": "all", "classes": ["source"]})
        v = next(x for x in rep["violations"] if x["element"] == "source:ESS2" and x["contingency"] == "source:ESS1")
        assert v["worst"] == pytest.approx(pct, abs=1.0)
        assert v["assumptionFlags"] == (["NO_PV_FREQUENCY_RESPONSE"] if upper else [])
        f = next(x for x in _study_findings(None, rep) if x["code"] == "N1_LIMIT_VIOLATION"
                 and x["element"] == "source:ESS2")
        assert f.get("upperBound", False) is upper
        assert ("过频降功率" in f["message"] and "联切光伏" in f["message"]) is upper
        if upper:
            assert f["mitigation"] and f["assumptionFlags"] == ["NO_PV_FREQUENCY_RESPONSE"]


def test_off_grid_cases_have_no_pcc():
    """v4：纯离网方案（S2、S4、S6、S8）没有并网点：绑定的 pcc 为空、只有 I01 方式，网络里没有外网和 PCC 开关；
    调度为 off_grid 项目，储能作参考源、设黑启动预留 SOC_bs；没有过流Ⅲ段定值（tr4 按差动 + 电压型配保护）。"""
    import pandapower as pp

    from wf import binding

    for d in ("S2-base", "S8-stress"):
        b = binding.load(CASES / d / "binding.json")
        raw = b.binding
        assert raw["elements"]["pcc"] == [] and not b.pccs
        assert set(raw["topology"]["modes"]) == {"I01"} and raw["topology"]["byFsmMode"] == {"I": "I01", "B": "I01"}
        assert "PCC" not in {s["id"] for s in raw["elements"]["switches"]}
        assert raw["shortCircuit"].get("protection", []) == []
        net = pp.from_json(str(CASES / d / "network.json"))
        assert net.ext_grid.empty and "PCC" not in set(net.switch.name) and "GRID" not in set(net.bus.name)
        dc = json.loads((CASES / d / "dispatch-case.json").read_text(encoding="utf-8"))
        cfg = dc["fsm"]["config"]
        assert dc["fsm"]["init"] == {"projectType": "off_grid", "initialMode": "I", "approved": True}
        assert "pccSwitchId" not in cfg and cfg["switches"] == [] and cfg["reference"]["kind"] == "ess"
        smin = cfg["storage"][0]["minMWh"] / cfg["storage"][0]["baseMWh"]
        assert smin < cfg["soc"]["bs"] < cfg["soc"]["shed"]
        assert dc["policy"]["shed"]["reserve"]["protect"] == ["LOAD_F1", "LOAD_F2"]


def test_converted_cases_keep_provenance():
    """转换算例须能追到 tr4 的提交和输入文件哈希。"""
    off = [f"{s}-{sc}" for s in ("S2", "S4", "S6", "S8") for sc in ("base", "stress")]
    for d in ["S1-base", "S1-stress", "S3-base", "S5-base", "S7-base", "S7-stress", "S7-island-base", "S7-island-stress"] + off:
        p = json.loads((CASES / d / "provenance.json").read_text(encoding="utf-8"))
        assert p["source"]["repo"] == "BMGBMZZZZZ/cases" and len(p["source"]["commit"] or "") == 40
        assert "schemes/base.json" in p["inputs"]
        assert p["regime"] == ("island" if "-island-" in d or d in off else "grid")
        assert p.get("offGrid", False) == (d in off)

"""【v0.11】设备短路校核的方式包络（决定 2(a)）：全部合法方式加 N-1 后继方式各算一次最大方式短路。

验算：
* 组合数：tr4 S1 方式表 7 台开关 128 个组合，合法 12 个，只因母线不带电（DEAD_BUS）而不合法的 52 个，包络取 64 个。
* 与 tr4 全部方式最大值对照（tr4 ``results/S1/06_equipment_check.csv``，提交 db74192）：L1 的 ik_max_ka = 23.465 kA，
  出自 G03（BC35 分、BC10 合：35 kV 第二段的变流器只能经 T2、BC10 流向 L1 故障点，不再大部分流向外网）。
  workflow 包络 23.499 kA，相差 0.15%（与 tr4 第一层模型逐方式相差 ≤ 0.17%，见 compare/tr4-S1-base.md）。
"""

import math

import pytest

from conftest import ROOT, require

CASES = ROOT / "cases" / "tr4-typical"
G03 = {"PCC": True, "BC35": False, "TL1": True, "TL2": True, "T1": True, "T2": True, "BC10": True}


@pytest.fixture(scope="module")
def s1():
    from wf import binding

    return binding.load(CASES / "S1-base" / "binding.json")


@pytest.fixture(scope="module")
def env_s1(s1):
    require("perunit")
    from wf.solve import mode_envelope

    return mode_envelope(s1, "perunit", s1.binding["shortCircuit"], "pandapower")


def test_envelope_takes_legal_and_dead_bus_only_modes(s1, env_s1):
    from wf.modes import enumerate_modes

    en = enumerate_modes(s1)
    want = [r for r in en["rows"] if set(r["violations"]) <= {"DEAD_BUS"}]
    assert (en["combinations"], en["legal"], len(want)) == (128, 12, 64)
    assert env_s1["counted"] == 64 and [m["switches"] for m in env_s1["modes"]] == [r["switches"] for r in want]
    assert not any({"LOOP", "UNINTENDED_ISLAND", "MULTIPLE_ISLANDS", "NO_GRID_FORMING"} & set(m["violations"])
                   for m in env_s1["modes"])
    # 并网组合按 IEC 60909 算并与 pandapower 对拍，I_th 按带电设备各自的 T_k 分组重算；孤网组合只有变流器和电动机，取限流估算
    tk = {e["bus"]: e["clearingS"] for e in s1.binding["shortCircuit"]["equipment"]}
    for m in env_s1["modes"]:
        if m["kind"] == "grid":
            assert m["status"] == "ok" and m["crossCheck"]["maxRelDiffIkss"] < 1e-9, m["mode"]
            assert {g["tkS"] for g in m["ithAtClearing"]} == {tk[n] for n in m["energizedBuses"]}
        else:
            assert m["status"] == "iec60909_not_applicable" and m["converterEstimate"]["status"] == "estimate"


def test_envelope_dead_bus_mode_energizes_only_the_fed_part(env_s1):
    # T1、T2 都断开、BC10 合：10 kV 两段不带电（检修），只算 35 kV 部分
    m = next(x for x in env_s1["modes"] if x["switches"] == {**G03, "BC35": True, "T1": False, "T2": False})
    assert m["violations"] == ["DEAD_BUS"]
    assert not {"L1", "L2", "F1", "F2", "X1", "X2"} & set(m["energizedBuses"])
    assert {"S1", "S2", "H1", "H2"} <= set(m["buses"])


def test_envelope_closes_the_gap_to_tr4_all_mode_maximum(s1, env_s1):
    from wf.solve import equipment_check

    g03 = next(x for x in env_s1["modes"] if x["switches"] == G03)
    assert g03["buses"]["L1"]["ikssKA"] == pytest.approx(23.499, abs=2e-3)
    eq = {e["bus"]: e for e in equipment_check(s1, [], env_s1)}
    L1 = eq["L1"]
    assert L1["maxFrom"] == "modes" and L1["atMode"] == g03["mode"] and L1["atSignature"] is None
    assert L1["maxIkssKA"] / 23.465 - 1 == pytest.approx(0.0, abs=5e-3)        # tr4 06_equipment_check.csv
    assert L1["peak"]["atMode"] == g03["mode"] and L1["thermal"]["tkS"] == 1.6
    # I_th 与 I″k 同一方式：m 由该方式的 κ 决定，√(m + 1) 只略大于 1
    assert 1.0 < L1["thermal"]["maxIthKA"] / L1["maxIkssKA"] < math.sqrt(1.05)


def test_equipment_check_prefers_sections_on_ties_and_reports_coverage(s1):
    from wf.solve import equipment_check

    eq = [{"bus": "L1", "ratingKA": 31.5}]
    b = s1.__class__.__new__(s1.__class__)
    b.__dict__ = {**s1.__dict__, "binding": {**s1.binding, "shortCircuit": {**s1.binding["shortCircuit"], "equipment": eq}}}
    rows = [{"signature": "sigA", "results": {"max": {"status": "ok", "buses": {"L1": {"ikssKA": 18.0}}}}}]
    env = {"counted": 2, "modes": [{"mode": "m1", "status": "ok", "buses": {"L1": {"ikssKA": 18.0}}},
                                   {"mode": "m2", "status": "ok", "buses": {"L1": {"ikssKA": 17.0}}}]}
    e = equipment_check(b, rows, env)[0]
    assert (e["maxIkssKA"], e["maxFrom"], e["atSignature"], e["atMode"]) == (18.0, "sections", "sigA", None)
    assert e["coverage"] == {"sections": {"maxIkssKA": 18.0, "atSignature": "sigA"},
                             "modes": {"maxIkssKA": 18.0, "atMode": "m1", "counted": 2}}
    env["modes"][1]["buses"]["L1"]["ikssKA"] = 23.0
    e = equipment_check(b, rows, env)[0]
    assert (e["maxIkssKA"], e["maxFrom"], e["atSignature"], e["atMode"]) == (23.0, "modes", None, "m2")
    assert "coverage" not in equipment_check(b, rows, None)[0]               # 不算包络时同 v0.10


def test_envelope_can_be_switched_off(s1):
    from wf.solve import mode_envelope

    opts = {**s1.binding["shortCircuit"], "equipmentCoverage": "trajectory"}
    assert mode_envelope(s1, "pandapower", opts) is None

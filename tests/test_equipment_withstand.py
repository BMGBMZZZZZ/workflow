"""【v0.10】设备短路耐受校核：峰值耐受（关合）i_p 与短时耐受 I_th（决定 2(a)）。

验算（手算对照）：
* m 按 IEC 60909-0:2016 的 m 系数公式（式号未核对）：κ = 1.746（R/X = 0.1 的电动机），f = 50 Hz，T_k = 1.6 s →
  ln(κ−1) = −0.29303，x = 2·f·T_k·ln(κ−1) = −46.885，m = (e^(2x) − 1)/x = 0.021329，√(1 + m) = 1.010608。
* 允许 I_th 按 IEC 60865-1：T_k ≤ T_kr 取 I_thr；T_k = 4 s > T_kr = 3 s 时 31.5·√(3/4) = 27.280 kA。
* 估算断面 i_p = √2·(Σk·I_r + Σκ_M·I″kM)：变流器 3 kA、电动机 1.216 kA → √2·(3 + 1.746·1.216) = 7.2453 kA。
"""

import copy
import json
import math

import pytest

from conftest import require


def test_thermal_m_and_allowed_ith_hand_values():
    from wf.solve import allowed_ith_ka, kappa_rx, thermal_m

    assert kappa_rx(0.1) == pytest.approx(1.02 + 0.98 * math.exp(-0.3), rel=1e-15)
    assert kappa_rx(0.1) == pytest.approx(1.746, abs=5e-4)
    m = thermal_m(kappa_rx(0.1), 50.0, 1.6)
    assert m == pytest.approx(0.021329, abs=2e-6) and math.sqrt(1 + m) == pytest.approx(1.010608, abs=2e-6)
    assert thermal_m(None, 50.0, 1.0) == 0.0          # 只有变流器：没有直流分量
    assert thermal_m(2.0, 50.0, 1.0) == 2.0           # 直流分量不衰减的极限
    assert thermal_m(1.9999, 50.0, 1.0) == pytest.approx(2.0, abs=0.03)   # 连续地趋于 2（perunit/pandapower 在 1.99 以上取 0）
    assert thermal_m(1.8, 50.0, 0.5) > thermal_m(1.8, 50.0, 2.0)          # T_k 越长，m 越小
    assert allowed_ith_ka(31.5, 3.0, 1.6) == 31.5 and allowed_ith_ka(31.5, 3.0, 3.0) == 31.5
    assert allowed_ith_ka(31.5, 3.0, 4.0) == pytest.approx(27.280, abs=1e-3)


def _bound_with(b, equipment):
    c = copy.copy(b)
    c.binding = copy.deepcopy(b.binding)
    c.binding.setdefault("shortCircuit", {})["equipment"] = equipment
    return c


def test_equipment_check_peak_and_thermal_iec_and_estimate(demo_binding):
    from wf.solve import equipment_check, thermal_m

    eq = [{"bus": "MAIN-10", "ratingKA": 31.5, "peakKA": 80.0, "thermalKA": 31.5, "thermalS": 3.0, "clearingS": 1.6},
          {"bus": "LOAD-10", "ratingKA": 20.0, "peakKA": 40.0, "thermalKA": 20.0, "thermalS": 1.0, "clearingS": 4.0},
          {"bus": "ESS-04", "ratingKA": 31.5}]
    b = _bound_with(demo_binding, eq)
    est = {"status": "estimate", "method": "converter current limit k·Ir + asynchronous motors", "motorKappa": 1.746,
           "buses": {"MAIN-10": {"ikssKA": 3.0 + 1.216, "ipKA": math.sqrt(2) * (3.0 + 1.746 * 1.216)},
                     "LOAD-10": {"ikssKA": 3.0, "ipKA": math.sqrt(2) * 3.0}}}
    rows = [{"signature": "iec", "results": {"max": {"status": "ok",
             "buses": {"MAIN-10": {"ikssKA": 18.0, "ipKA": 45.0}, "LOAD-10": {"ikssKA": 15.0, "ipKA": 41.0}},
             "ithAtClearing": [{"tkS": 1.6, "status": "ok", "buses": {"MAIN-10": 18.3}},
                               {"tkS": 4.0, "status": "ok", "buses": {"LOAD-10": 15.1}}]}}},
            {"signature": "island", "results": {"max": {"status": "iec60909_not_applicable", "converterEstimate": est}}}]
    out = {e["bus"]: e for e in equipment_check(b, rows)}
    m = out["MAIN-10"]
    assert (m["maxIkssKA"], m["status"]) == (18.0, "ok")                       # 开断：字段与 v0.9 相同
    assert m["peak"]["maxIpKA"] == 45.0 and m["peak"]["status"] == "ok" and m["peak"]["marginKA"] == pytest.approx(35.0)
    t = m["thermal"]
    assert (t["tkS"], t["allowedKA"], t["maxIthKA"], t["atSignature"], t["status"]) == (1.6, 31.5, 18.3, "iec", "ok")
    assert t["jouleKA2s"] == pytest.approx(18.3 ** 2 * 1.6) and t["ratedJouleKA2s"] == pytest.approx(31.5 ** 2 * 3.0)
    # LOAD-10：i_p 41 > 40 越限；T_k 4 s > T_kr 1 s，允许 20·√(1/4) = 10 kA < 15.1 kA 越限
    lo = out["LOAD-10"]
    assert lo["peak"]["status"] == "violated" and lo["thermal"]["allowedKA"] == pytest.approx(10.0)
    assert lo["thermal"]["status"] == "violated" and lo["status"] == "ok"
    # 只给开断额定值的设备没有 peak / thermal
    assert "peak" not in out["ESS-04"] and "thermal" not in out["ESS-04"]
    # 估算断面：只有估算时取估算值，I_th 的 m 取电动机 κ_M
    rows_est = rows[1:]
    out = {e["bus"]: e for e in equipment_check(b, rows_est)}
    assert out["MAIN-10"]["peak"]["maxIpKA"] == pytest.approx(7.2453, abs=1e-4)
    assert out["MAIN-10"]["thermal"]["maxIthKA"] == pytest.approx(4.216 * math.sqrt(1 + thermal_m(1.746, 50.0, 1.6)), rel=1e-12)
    assert out["MAIN-10"]["thermal"]["method"].startswith("estimate")
    est2 = copy.deepcopy(est)
    del est2["motorKappa"]                                            # 没有电动机：m = 0，I_th = I″k
    out = {e["bus"]: e for e in equipment_check(b, [{"signature": "x", "results": {"max": {
        "status": "iec60909_not_applicable", "converterEstimate": est2}}}])}
    assert out["LOAD-10"]["thermal"]["maxIthKA"] == pytest.approx(3.0, rel=1e-15)


def test_converter_estimate_gives_peak_with_motor_kappa():
    """估算断面的 i_p：变流器部分不乘 κ，电动机部分乘自身 κ_M（S7 孤网 L1，两台电动机投入）。"""
    require("perunit")
    from conftest import ROOT
    from wf import binding
    from wf.descriptor import energized_buses
    from wf.solve import build_sc_variant, converter_estimate, kappa_rx

    b = binding.load(ROOT / "cases" / "tr4-typical" / "S7-island-base" / "binding.json")
    i01 = b.binding["topology"]["modes"]["I01"]
    act = {"mode": "I", "switches": [{"id": k, "closed": v} for k, v in i01.items()],
           "sources": [{"id": s, "online": True} for s in b.sources], "units": [], "outages": {},
           "loads": [{"id": g, "served": True} for g in b.loads]}
    energized, _ = energized_buses(b, act, "I")
    net = build_sc_variant(b, act)
    est = converter_estimate(b, net, energized, "max")
    conv = sum(x["k"] * x["irKA"] for x in est["sources"])
    mot = sum(x["ikssKA"] for x in est["motors"])
    kap = kappa_rx(float(net.motor["rx"].iloc[0]))
    assert est["motorKappa"] == pytest.approx(kap) and all(x["kappa"] == pytest.approx(kap) for x in est["motors"])
    assert est["buses"]["L1"]["ipKA"] == pytest.approx(math.sqrt(2) * (conv + kap * mot), rel=1e-12)
    assert "ipKA" not in converter_estimate(b, net, energized, "min")["buses"]["L1"]


@pytest.mark.parametrize("bad, msg", [
    ({"peakKA": -1}, "peakKA 须为正数"),
    ({"thermalKA": 31.5}, "须同时给出"),
    ({"thermalKA": 31.5, "thermalS": 3.0, "clearingS": 0}, "clearingS 须为正数"),
    ({"bus": "NOPE"}, "NOPE"),
])
def test_binding_rejects_bad_equipment_ratings(tmp_path, bad, msg):
    import shutil

    from conftest import DEMO
    from wf import binding

    for f in DEMO.iterdir():
        if f.is_file():
            shutil.copy(f, tmp_path / f.name)
    bd = json.loads((tmp_path / "binding.json").read_text(encoding="utf-8"))
    bd.setdefault("shortCircuit", {})["equipment"] = [{"bus": "MAIN-10", "ratingKA": 31.5, **bad}]
    (tmp_path / "binding.json").write_text(json.dumps(bd, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(binding.BindingError, match=msg):
        binding.load(tmp_path / "binding.json")


def test_remedy_collects_peak_and_thermal_violations(tmp_path):
    from wf import remedy

    (tmp_path / "run-manifest.json").write_text(json.dumps({"invariants": {}}), encoding="utf-8")
    rep = {"equipmentMarginWarnPct": 90.0, "protection": [], "equipment": [
        {"bus": "A", "ratingKA": 31.5, "maxIkssKA": 10.0,
         "peak": {"ratedKA": 80.0, "maxIpKA": 85.0}, "thermal": {"allowedKA": 31.5, "maxIthKA": 30.0}},
        {"bus": "B", "ratingKA": 31.5, "maxIkssKA": 10.0, "peak": {"ratedKA": 80.0, "maxIpKA": None}}]}
    (tmp_path / "50-network.report.json").write_text(json.dumps(rep), encoding="utf-8")
    v = {x["key"]: x for x in remedy.collect(tmp_path)}
    assert set(v) == {"sc.peak|A", "sc.margin|A|thermal"}
    assert v["sc.peak|A"]["severity"] == "hard" and v["sc.peak|A"]["excess"] == pytest.approx(85 / 80 - 1)
    assert v["sc.margin|A|thermal"]["severity"] == "margin"

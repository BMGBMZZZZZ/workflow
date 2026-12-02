"""N-1 叠加：事故集生成、事故后响应（转供、分担、限幅、联切）和手算核对。用 pandapower 求解，不依赖 perunit。"""

import copy
import math

import pytest

from conftest import ROOT
from test_topology import fsm_actual

CASE = ROOT / "cases" / "synth-dualbus"


@pytest.fixture(scope="module")
def bound():
    from wf import binding

    return binding.load(CASE / "binding.json")


def interval(t, mode="G", load=12.0, ess=0.0, dg=0.0, pv=0.0, **kw):
    a = fsm_actual(mode, dg=dg > 0, **kw)
    return {"startMin": t, "endMin": t + 60, "mode": mode, "actual": a,
            "loads": [{"id": "LOAD_CRIT", "servedMW": load / 2}, {"id": "LOAD_FLEX", "servedMW": load / 2}],
            "renewableMW": {"PV1": pv}, "storage": [{"id": "ESS", "acMW": ess}], "unitMW": {"DG": dg} if dg else {},
            "gridMW": load - ess - dg - pv if mode == "G" else 0.0}


def island_iv(t, load=12.0, ess=12.0, dg=0.0):
    return interval(t, "I", load, ess, dg, pcc=False, ref=("ess", "ESS"), outage={"PCC": ["GRID_LOSS"]})


def n1(bound, intervals, **cfg):
    from wf import contingency
    from wf.topology import Mapper

    return contingency.run(bound, {"intervals": intervals}, Mapper(bound), engine="pandapower", blackstart_ref="ESS",
                           config={"sample": "all"} | cfg)


def by(rep, mode, ctg):
    return next(o for o in rep["outcomes"] if o["topologyMode"] == mode and o["contingency"] == ctg)


def test_contingency_list_covers_infeeds_island_branches_and_sources(bound):
    from wf import contingency

    ids = [c["id"] for c in contingency.contingencies(bound)]
    assert {"infeed:QF-T1", "infeed:QF-T2"} <= set(ids)
    assert "line:L-IT-I-01" in ids and "line:L-DG" in ids and "trafo:T-ESS-I" in ids and "trafo:T-IT-II-04" in ids
    assert "trafo:T1" not in ids and "line:L-110-I" not in ids          # 进线侧元件由 infeed 类覆盖
    assert {"source:ESS-I", "source:DG8", "source:PV1"} <= set(ids)
    assert [c["id"] for c in contingency.contingencies(bound, ("infeed",))] == ["infeed:QF-T1", "infeed:QF-T2"]


def test_infeed_loss_transfers_to_the_other_transformer(bound):
    """分列运行失去 T1：备自投合母联，全站由 T2 带。手算 12 MW、cosφ 0.95 → 12.63 MVA，10.5 kV 侧约 0.69 kA。"""
    rep = n1(bound, [interval(0)], classes=["infeed"])
    o = by(rep, "split", "infeed:QF-T1")
    assert o["status"] == "ok" and o["transferTo"] == "T1-out" and o["lostLoadMaxMW"] == 0
    i = rep["maxBranchCurrentKA"]["trafo:T2:lv"]
    hand = 12.0 / 0.95 / (math.sqrt(3) * 10.5)
    assert i["contingency"] == "infeed:QF-T1" and i["kA"] == pytest.approx(hand, rel=0.08)


def test_last_infeed_loss_is_an_islanding_event_not_a_power_flow_case(bound):
    from wf.topology import Mapper
    from wf import contingency

    m = Mapper(bound, [{"id": "W", "startMin": 0, "endMin": 60, "mode": "T1-out"}])
    rep = contingency.run(bound, {"intervals": [interval(0)]}, m, engine="pandapower", config={"sample": "all", "classes": ["infeed"]})
    assert by(rep, "T1-out", "infeed:QF-T2")["status"] == "ISLANDING"
    assert by(rep, "T1-out", "infeed:QF-T1")["status"] == "notApplicable"   # 已经分开


def test_feeder_loss_moves_dual_fed_load_and_sheds_single_fed_load(bound):
    """LOAD_CRIT 分摊在 4 个元件上且 onElementLoss=redistribute：失去一路后其余三路各带 1/3；LOAD_FLEX 失去 1/4。"""
    rep = n1(bound, [interval(0, load=12.0)], classes=["branch"])
    o = by(rep, "split", "line:L-IT-I-01")           # 关键负荷馈线
    assert o["lostLoadMaxMW"] == 0
    # 每路 6/3 = 2 MW，cosφ 0.95 → 2.105 MVA，站内变 2.5 MVA：约 84%（另加变压器无功损耗）
    assert o["worstLoadingElement"].startswith("trafo:T-IT-") and o["worstLoadingPct"] == pytest.approx(84.2, abs=3.0)
    o = by(rep, "split", "line:L-IT-I-03")           # 可中断负荷馈线
    assert o["lostLoadMaxMW"] == pytest.approx(6.0 / 4)


def test_grid_connected_source_loss_is_limited_to_the_remaining_rating(bound):
    """并网失去一套储能：另一套按额定容量限幅，缺额由电网补，不算越限。"""
    rep = n1(bound, [interval(0, ess=-10.0)], classes=["source"])     # 两套各充 5 MW，PCS 8.8 MVA
    o = by(rep, "split", "source:ESS-I")
    assert o["status"] == "ok" and o["curtailedMaxMW"] == pytest.approx(10.0 - 8.8)


def test_island_source_loss_overloads_the_survivor_unless_load_is_shed(bound):
    from wf import binding as bd

    rep = n1(bound, [island_iv(0)], classes=["source"])
    o = by(rep, "island", "source:ESS-II")
    assert o["status"] == "violations" and o["worstLoadingElement"] == "source:ESS-I" and o["worstLoadingPct"] > 130
    b2 = copy.copy(bound)
    b2.binding = copy.deepcopy(bound.binding) | {"contingencyResponse": {"shedOnSourceLoss": ["LOAD_FLEX"]}}
    rep = n1(b2, [island_iv(0)], classes=["source"])
    o = by(rep, "island", "source:ESS-II")
    assert o["status"] == "ok" and o["shedGroups"] == ["LOAD_FLEX"] and o["lostLoadMaxMW"] == pytest.approx(6.0)
    assert o["worstLoadingPct"] < 100


def test_island_reference_moves_to_another_grid_forming_source(bound):
    """孤网参考源 ESS-I 退出后由其余构网源接任，仍能算出事故后稳态。"""
    rep = n1(bound, [island_iv(0, load=6.0, ess=6.0)], classes=["source"])
    assert by(rep, "island", "source:ESS-I")["status"] == "ok"
    assert by(rep, "island", "source:DG1")["status"] == "notApplicable"      # 柴发未开


def test_setting_basis_takes_the_larger_of_normal_and_n1_times_self_start_factor(bound):
    q = {"maxBranchCurrentKA": {"split": {"trafo:T2:lv": {"kA": 0.30, "timeMin": 0}, "line:L-PV": {"kA": 0.9, "timeMin": 0}}}}
    from wf import contingency
    from wf.topology import Mapper

    rep = contingency.run(bound, {"intervals": [interval(0)]}, Mapper(bound), engine="pandapower", qsts_report=q,
                          config={"sample": "all", "classes": ["infeed"], "selfStartFactor": 2.0})
    rows = {r["branch"]: r for r in rep["loadCurrent"]}
    t2 = rows["trafo:T2:lv"]
    assert t2["governing"] == "n1" and t2["maxKA"] > 0.6 and t2["settingBasisKA"] == pytest.approx(2.0 * t2["maxKA"])
    assert rows["line:L-PV"]["governing"] == "normal" and rows["line:L-PV"]["settingBasisKA"] == pytest.approx(1.8)


def test_screening_keeps_the_extreme_intervals(bound):
    ivs = [interval(60 * k, load=6.0 + 0.5 * k) for k in range(12)]
    full = n1(bound, ivs, classes=["infeed"])
    scr = n1(bound, ivs, classes=["infeed"], sample="screen", topK=1)
    assert scr["coverage"]["intervalsSelected"] < full["coverage"]["intervalsSelected"] == 12
    assert scr["maxBranchCurrentKA"]["trafo:T2:lv"]["kA"] == pytest.approx(full["maxBranchCurrentKA"]["trafo:T2:lv"]["kA"])


def test_parallel_member_limit_by_fsm_mode(bound):
    """membersByFsmMode：并网期间只留 3 台柴发并列，功率只在这 3 台间分摊；孤网仍是 8 台。"""
    from wf import topology

    b2 = copy.copy(bound)
    b2.binding = copy.deepcopy(bound.binding)
    b2.binding["aggregates"]["DG"]["membersByFsmMode"] = {"G": ["DG1", "DG2", "DG3"]}
    topology.validate(b2)
    m = topology.Mapper(b2)
    a = m.actual(fsm_actual(dg=True), "G", 0)
    assert [u["id"] for u in a["units"] if u["online"]] == ["DG1", "DG2", "DG3"] and len(a["units"]) == 8
    assert m.injections({"units": {"DG": 6.0}}, "G")["units"] == {"DG1": 2.0, "DG2": 2.0, "DG3": 2.0}
    assert len(m.injections({"units": {"DG": 8.0}}, "I")["units"]) == 8
    b2.binding["aggregates"]["DG"]["membersByFsmMode"] = {"G": ["DG9"]}
    with pytest.raises(Exception, match="membersByFsmMode"):
        topology.validate(b2)


def test_island_deficit_is_shared_by_rating_among_grid_forming_sources(bound):
    """孤网柴发带载、储能近零出力时失去柴发出线：缺额由两套储能平分，不是全落在参考源上。"""
    rep = n1(bound, [island_iv(0, load=12.0, ess=0.0, dg=12.0)], classes=["branch"])
    o = by(rep, "island", "line:L-DG")
    # 12 MW、cosφ 0.95 → 12.63 MVA，两套 PCS 共 17.6 MVA：约 72%（另加升压变无功损耗），远低于单台承担时的 144%
    assert o["status"] == "ok" and o["worstLoadingElement"].startswith("source:ESS-") and 65 < o["worstLoadingPct"] < 85

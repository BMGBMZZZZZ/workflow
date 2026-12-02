"""适配层：单岛逻辑实况 → 物理网络（多进线、母联、成组电源）的映射，以及运行方式枚举。"""

import copy
import json

import pytest

from conftest import ROOT, state

CASE = ROOT / "cases" / "synth-dualbus"


@pytest.fixture(scope="module")
def bound():
    from wf import binding

    return binding.load(CASE / "binding.json")


def fsm_actual(mode="G", dg=False, pcc=True, ref=("grid", "PCC"), outage=None):
    return {"mode": mode, "reference": {"kind": ref[0], "id": ref[1]},
            "switches": [{"id": "PCC", "closed": pcc}],
            "sources": [{"id": "ESS", "kind": "ess", "online": True}, {"id": "PV1", "kind": "pv", "online": True}],
            "units": [{"id": "DG", "online": dg}], "loads": [], "outages": outage or {}}


def test_identity_without_topology_or_aggregates(demo_binding):
    from wf.topology import Mapper

    m = Mapper(demo_binding)
    a = state()
    assert m.identity and m.actual(a, "G", 0) is a
    pt = {"actual": a, "mode": "G", "timeMin": 0, "injections": {"storage": {"ESS1": 1.0}}}
    assert m.point(pt) is pt


def test_switch_positions_follow_the_mode_table(bound):
    from wf.topology import Mapper

    m = Mapper(bound, [{"id": "T1", "startMin": 600, "endMin": 1200, "mode": "T1-out"}])
    pos = lambda a: {s["id"]: s["closed"] for s in a["switches"]}  # noqa: E731
    assert pos(m.actual(fsm_actual(), "G", 0)) == {"QF-T1": True, "QF-T2": True, "QF-TIE": False}
    assert pos(m.actual(fsm_actual(), "G", 600)) == {"QF-T1": False, "QF-T2": True, "QF-TIE": True}
    assert pos(m.actual(fsm_actual(), "G", 1200)) == {"QF-T1": True, "QF-T2": True, "QF-TIE": False}   # 窗口右端不含
    # 窗口内失网：fsm-mg 进入 I，方式按孤网，不再按检修窗口
    isl = m.actual(fsm_actual("I", pcc=False, ref=("ess", "ESS"), outage={"PCC": ["GRID_LOSS"]}), "I", 900)
    assert pos(isl) == {"QF-T1": False, "QF-T2": False, "QF-TIE": True}
    assert isl["_topologyMode"] == "island" and isl["outages"] == {}
    assert isl["reference"]["id"] == "ESS-I"


def test_aggregates_expand_sources_and_power(bound):
    from wf.topology import Mapper

    m = Mapper(bound)
    a = m.actual(fsm_actual(dg=True), "G", 0)
    assert [s["id"] for s in a["sources"]] == ["ESS-I", "ESS-II", "PV1"]
    assert [u["id"] for u in a["units"]] == [f"DG{i}" for i in range(1, 9)] and all(u["online"] for u in a["units"])
    inj = m.injections({"storage": {"ESS": -6.0}, "units": {"DG": 8.0}, "renewables": {"PV1": 3.0}, "gridMW": 1.0})
    assert inj["storage"] == {"ESS-I": -3.0, "ESS-II": -3.0}
    assert inj["units"] == {f"DG{i}": 1.0 for i in range(1, 9)}
    assert inj["renewables"] == {"PV1": 3.0} and inj["gridMW"] == 1.0


def test_pcc_is_closed_when_any_incomer_is_closed(bound):
    from wf.descriptor import energized_buses, switch_states
    from wf.topology import Mapper

    m = Mapper(bound, [{"startMin": 0, "endMin": 60, "mode": "T1-out"}])
    a = m.actual(fsm_actual(), "G", 0)
    p = bound.binding["elements"]["pcc"][0]
    assert bound.pcc_closed(p, switch_states(bound, a))
    buses, warn = energized_buses(bound, a, "G")
    assert set(buses) == set(bound.binding["islandBuses"]) and not warn
    isl = m.actual(fsm_actual("I", pcc=False, ref=("ess", "ESS")), "I", 100)
    assert not bound.pcc_closed(p, switch_states(bound, isl))
    assert set(energized_buses(bound, isl, "I")[0]) == set(bound.binding["islandBuses"])


def test_descriptor_uses_fsm_ids_and_mode_specific_topology_key(bound):
    from wf.descriptor import descriptor
    from wf.topology import Mapper

    m = Mapper(bound, [{"startMin": 0, "endMin": 60, "mode": "T1-out"}])
    d1, _ = descriptor(bound, m.actual(fsm_actual(), "G", 0), "G", None)
    d2, _ = descriptor(bound, m.actual(fsm_actual(), "G", 60), "G", None)
    assert {s["id"] for s in d1["sc"]["sources"]} == {"ESS", "DG", "PV1"}      # fsm-mg 按自己的电源号核对
    assert d1["energizedBuses"] == d2["energizedBuses"]
    assert d1["pf"]["topologyKey"] != d2["pf"]["topologyKey"]                   # 带电母线相同，方式不同


def test_windows_must_be_valid(bound):
    from wf.binding import BindingError
    from wf.topology import Mapper

    with pytest.raises(BindingError, match="未定义的方式"):
        Mapper(bound, [{"startMin": 0, "endMin": 60, "mode": "nope"}])
    with pytest.raises(BindingError, match="重叠"):
        Mapper(bound, [{"startMin": 0, "endMin": 60, "mode": "T1-out"}, {"startMin": 30, "endMin": 90, "mode": "T2-out"}])
    m = Mapper(bound, [{"id": "W", "startMin": 60, "endMin": 90, "mode": "T1-out"}])
    assert m.frame_gaps({"events": [{"timeMin": 60}, {"timeMin": 120}]}) == [{"id": "W", "timeMin": 90}]


def test_binding_validation_rejects_bad_aggregates(tmp_path):
    from wf import binding

    raw = json.loads((CASE / "binding.json").read_text(encoding="utf-8"))
    (tmp_path / "network.json").write_bytes((CASE / "network.json").read_bytes())
    for mutate, msg in [
        (lambda b: b["aggregates"]["ESS"].update(shares=[0.7, 0.7]), "合计为 1"),
        (lambda b: b["aggregates"]["ESS"].update(members=["ESS-I", "DG1"], shares=None), "类型不一致"),
        (lambda b: b["topology"]["modes"]["split"].pop("QF-TIE"), "全部物理开关"),
        (lambda b: b["elements"]["loads"][0]["elements"][0].update(share=0.9), "share 合计"),
    ]:
        b = copy.deepcopy(raw)
        mutate(b)
        (tmp_path / "binding.json").write_text(json.dumps(b), encoding="utf-8")
        with pytest.raises(binding.BindingError, match=msg):
            binding.load(tmp_path / "binding.json")


def test_mode_enumeration_matches_the_hand_list(bound):
    """手工列举：3 台开关 8 个组合，合法的只有分列、T1 停运、T2 停运、孤网四种。"""
    from wf.modes import enumerate_modes

    rep = enumerate_modes(bound)
    assert rep["combinations"] == 8 and rep["legal"] == 4
    got = {tuple(r["switches"][k] for k in ("QF-T1", "QF-T2", "QF-TIE")): (r["legal"], r["violations"], r["declaredAs"])
           for r in rep["rows"]}
    assert got == {
        (True, True, True): (False, ["LOOP"], []),
        (True, True, False): (True, [], ["split"]),
        (True, False, True): (True, [], ["T2-out"]),
        (True, False, False): (False, ["UNINTENDED_ISLAND"], []),
        (False, True, True): (True, [], ["T1-out"]),
        (False, True, False): (False, ["UNINTENDED_ISLAND"], []),
        (False, False, True): (True, [], ["island"]),
        (False, False, False): (False, ["MULTIPLE_ISLANDS"], []),
    }
    assert not rep["declaredIllegal"] and not rep["legalUndeclared"]


def test_declared_loop_mode_is_reported(bound):
    from wf.modes import enumerate_modes

    b = copy.copy(bound)
    b.binding = copy.deepcopy(bound.binding)
    b.binding["topology"]["modes"]["loop"] = {"QF-T1": True, "QF-T2": True, "QF-TIE": True}
    assert enumerate_modes(b)["declaredIllegal"] == [{"mode": "loop", "violations": ["LOOP"]}]
    b.binding["topology"]["allowLoop"] = True
    assert not enumerate_modes(b)["declaredIllegal"]

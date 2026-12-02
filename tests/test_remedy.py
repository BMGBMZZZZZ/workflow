"""越限处置闭环：采纳/否决规则、分层顺序、不可行出口和参数修改。用假的评估函数，不跑流水线。"""

import json
import shutil

import pytest

from conftest import ROOT

CASE = ROOT / "cases" / "synth-dualbus"


def viol(kind, key, severity="hard", excess=0.1):
    return {"kind": kind, "severity": severity, "key": f"{kind}|{key}", "excess": excess}


def make_case(tmp_path, measures):
    d = tmp_path / "case"
    shutil.copytree(CASE, d)
    c = json.loads((d / "case.json").read_text(encoding="utf-8"))
    c["remedy"] = {"measures": measures}
    (d / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
    return d


def measure(mid, tier, targets, path="limits.note", value=1):
    return {"id": mid, "tier": tier, "title": mid, "targets": targets,
            "changes": [{"file": "binding", "path": path, "value": value}]}


def fake_assess(table):
    """评估函数：按已应用措施的集合查表。措施是否应用从算例目录的 binding.json 里读出。"""
    def assess(case_dir, out_dir):
        b = json.loads((case_dir / "binding.json").read_text(encoding="utf-8"))
        applied = frozenset(k[2:] for k in b.get("limits", {}) if k.startswith("m_"))
        return list(table[applied])
    return assess


def test_loop_applies_tiers_in_order_and_stops_when_clean(tmp_path):
    from wf import remedy

    ms = [measure("EQUIP", 3, ["loading"], "limits.m_EQUIP"), measure("CTRL", 1, ["loading"], "limits.m_CTRL"),
          measure("MODE", 2, ["loading"], "limits.m_MODE")]
    v = [viol("loading", "a"), viol("loading", "b")]
    table = {frozenset(): v, frozenset({"CTRL"}): v[:1], frozenset({"CTRL", "MODE"}): []}
    rep = remedy.run(make_case(tmp_path, ms), tmp_path / "out", fake_assess(table), log=lambda *_: None)
    assert rep["status"] == "FEASIBLE" and not rep["requiresDesignChange"]
    assert [(s["measure"], s["decision"]) for s in rep["steps"]] == [("CTRL", "accepted"), ("MODE", "accepted"), ("EQUIP", "skipped")]
    final = json.loads((tmp_path / "out" / "final-case" / "binding.json").read_text(encoding="utf-8"))
    assert {"m_CTRL", "m_MODE"} <= set(final["limits"]) and "m_EQUIP" not in final["limits"]
    assert "remedy" not in json.loads((tmp_path / "out" / "final-case" / "case.json").read_text(encoding="utf-8"))


def test_measure_that_introduces_a_new_violation_is_rejected(tmp_path):
    """一项措施解决了负载率越限但引入短路越限：否决，换下一项。"""
    from wf import remedy

    ms = [measure("BIG-TRAFO", 3, ["loading"], "limits.m_A"), measure("BIG-TRAFO-HIGH-Z", 3, ["loading"], "limits.m_B")]
    table = {frozenset(): [viol("loading", "t"), viol("loading", "u")], frozenset({"A"}): [viol("sc.rating", "lv")],
             frozenset({"B"}): []}
    rep = remedy.run(make_case(tmp_path, ms), tmp_path / "out", fake_assess(table), log=lambda *_: None)
    s = {x["measure"]: x for x in rep["steps"]}
    assert s["BIG-TRAFO"]["decision"] == "rejected" and "sc.rating|lv" in s["BIG-TRAFO"]["introducedHard"]
    assert s["BIG-TRAFO-HIGH-Z"]["decision"] == "accepted"
    assert rep["status"] == "FEASIBLE" and rep["requiresDesignChange"]


def test_infeasible_exit_when_measures_run_out(tmp_path):
    from wf import remedy

    ms = [measure("CTRL", 1, ["n1."], "limits.m_CTRL"), measure("USELESS", 2, ["n1."], "limits.m_X")]
    v = [viol("n1.loading", "a"), viol("n1.loading", "b"), viol("sc.margin", "bus", "margin")]
    table = {frozenset(): v, frozenset({"CTRL"}): v[1:], frozenset({"CTRL", "X"}): v[1:]}
    rep = remedy.run(make_case(tmp_path, ms), tmp_path / "out", fake_assess(table), log=lambda *_: None)
    assert rep["status"] == "INFEASIBLE" and rep["final"] == {"hard": 1, "margin": 1, "excessSum": 0.2,
                                                              "byKind": {"n1.loading": 1, "sc.margin": 1}}
    assert [s["decision"] for s in rep["steps"]] == ["accepted", "rejected"]
    assert rep["residualCount"] == 2 and rep["residual"][0]["severity"] == "hard"


def test_margin_only_residual_is_reported_separately(tmp_path):
    from wf import remedy

    table = {frozenset(): [viol("sc.margin", "bus", "margin")]}
    rep = remedy.run(make_case(tmp_path, []), tmp_path / "out", fake_assess(table), log=lambda *_: None)
    assert rep["status"] == "FEASIBLE_WITH_MARGIN" and rep["trials"] == 1


def test_set_path_selects_list_items_by_field():
    from wf import remedy

    doc = {"shortCircuit": {"equipment": [{"bus": "A", "ratingKA": 31.5}, {"bus": "B", "ratingKA": 65.0}]}}
    remedy.set_path(doc, "shortCircuit.equipment[bus=B].ratingKA", 85.0)
    remedy.set_path(doc, "contingencyResponse.shedOnSourceLoss", ["L"])
    assert doc["shortCircuit"]["equipment"][1]["ratingKA"] == 85.0 and doc["contingencyResponse"] == {"shedOnSourceLoss": ["L"]}
    with pytest.raises(ValueError, match="匹配到 0 项"):
        remedy.set_path(doc, "shortCircuit.equipment[bus=Z].ratingKA", 1)


def test_network_parameter_change_is_written_to_the_copied_case_only(tmp_path):
    import pandapower as pp
    from wf import remedy

    m = {"id": "T", "tier": 3, "targets": ["loading"],
         "changes": [{"file": "network", "table": "trafo", "pattern": "^T-IT-.*", "set": {"sn_mva": 3.15, "vk_percent": 8.0}}]}
    remedy.materialize(CASE, tmp_path / "c", [m])
    net = pp.from_json(str(tmp_path / "c" / "network.json"))
    it = net.trafo[net.trafo["name"].str.startswith("T-IT-")]
    assert len(it) == 8 and set(it["sn_mva"]) == {3.15} and set(it["vk_percent"]) == {8.0}
    assert float(net.trafo.loc[net.trafo["name"] == "T1", "sn_mva"].iloc[0]) == 50.0
    assert set(pp.from_json(str(CASE / "network.json")).trafo.query("name.str.startswith('T-IT-')")["sn_mva"]) == {2.5}
    bad = {"id": "X", "tier": 3, "targets": ["loading"], "changes": [{"file": "network", "table": "trafo", "names": ["NOPE"], "set": {"sn_mva": 1}}]}
    with pytest.raises(ValueError, match="没有匹配的元件"):
        remedy.materialize(CASE, tmp_path / "d", [bad])


def test_case_contract_accepts_the_measure_table():
    from wf import contracts

    case = json.loads((CASE / "case.json").read_text(encoding="utf-8"))
    assert case["remedy"]["measures"] and not contracts.errors(case, "case.v1")
    assert not contracts.errors(json.loads((CASE / "binding.json").read_text(encoding="utf-8")), "network-binding.v1")


def test_three_ess_sets_measure_swaps_the_network_and_extends_the_binding(tmp_path):
    """改接线的措施：换用预先生成的网络并在绑定里追加电源；与按表改参数的措施可以叠加。"""
    import pandapower as pp
    from wf import binding, remedy, topology

    ms = {m["id"]: m for m in json.loads((CASE / "case.json").read_text(encoding="utf-8"))["remedy"]["measures"]}
    remedy.materialize(CASE, tmp_path / "c", [ms["TIT-3150-UK8"], ms["ESS-3SETS"], ms["ISLAND-SHED"]])
    b = binding.load(tmp_path / "c" / "binding.json")
    assert [s for s in b.sources if s.startswith("ESS")] == ["ESS-I", "ESS-II", "ESS-III"]
    assert [round(s, 6) for _, s in topology.Mapper(b)._members("ESS")] == [0.333333] * 3
    assert b.binding["contingencyResponse"] == {"shedOnSourceLoss": ["LOAD_FLEX"]}
    net = pp.from_json(str(tmp_path / "c" / "network.json"))
    assert "T-ESS-III" in set(net.trafo["name"]) and set(net.trafo[net.trafo["name"].str.startswith("T-IT-")]["sn_mva"]) == {3.15}
    assert len(json.loads((CASE / "binding.json").read_text(encoding="utf-8"))["elements"]["sources"]) == len(b.sources) - 1


def test_measure_that_only_shaves_the_excess_is_not_adopted(tmp_path):
    """越限项数不变、只是越限量略减：不采纳（否则会为顺带的微小改善采纳代价高的措施）。"""
    from wf import remedy

    table = {frozenset(): [viol("n1.loading", "t", excess=0.07)], frozenset({"A"}): [viol("n1.loading", "t", excess=0.06)]}
    rep = remedy.run(make_case(tmp_path, [measure("A", 3, ["n1."], "limits.m_A")]), tmp_path / "out", fake_assess(table),
                     log=lambda *_: None)
    assert rep["steps"][0]["decision"] == "rejected" and rep["steps"][0]["reason"] == "没有消除任何一项越限"
    assert rep["status"] == "INFEASIBLE" and not rep["acceptedMeasures"]

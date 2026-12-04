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


# ---------------------------------------------------------------- v9：保护整定处置
def test_targets_can_name_a_single_violation(tmp_path):
    """targets 可以写到越限键（protection.window|保护|功能）：前一项措施已消除该项时跳过退路措施。"""
    from wf import remedy

    k = "protection.window"
    ms = [measure("I2-A", 1, [f"{k}|A|V-2"], "limits.m_I2A"), measure("I2-B", 1, [f"{k}|B|V-2"], "limits.m_I2B"),
          measure("NOV2-A", 1, [f"{k}|A|V-2"], "limits.m_NOA"), measure("NOV2-B", 1, [f"{k}|B|V-2"], "limits.m_NOB")]
    va, vb, vb2 = viol(k, "A|V-2"), viol(k, "B|V-2"), viol(k, "B|I-2")
    table = {frozenset(): [va, vb], frozenset({"I2A"}): [vb], frozenset({"I2A", "I2B"}): [vb2],
             frozenset({"I2A", "NOB"}): []}
    rep = remedy.run(make_case(tmp_path, ms), tmp_path / "out", fake_assess(table), log=lambda *_: None)
    got = [(s["measure"], s["decision"]) for s in rep["steps"]]
    assert got == [("I2-A", "accepted"), ("I2-B", "rejected"), ("NOV2-B", "accepted"), ("NOV2-A", "skipped")]
    assert rep["steps"][1]["introducedHard"] == [f"{k}|B|I-2"] and rep["status"] == "FEASIBLE"


def test_window_violations_from_merged_windows():
    from wf import remedy

    w = [{"relay": "A", "formula": "V-2", "status": "infeasible", "lo": 0.06, "hi": 0.04, "bay": "A"},
         {"relay": "B", "formula": "F-5", "status": "unknown", "lo": 3.0, "hi": None},
         {"relay": "C", "formula": "C-5", "status": "ok", "lo": 1.0, "hi": 2.0},
         {"relay": "D", "formula": "L35-7", "status": "inactive", "lo": None, "hi": None}]
    v = {x["key"]: x for x in remedy.window_violations(w)}
    assert set(v) == {"protection.window|A|V-2", "protection.window|B|F-5"}
    assert v["protection.window|A|V-2"]["excess"] == pytest.approx(0.06 / 0.04 - 1.0)
    assert v["protection.window|B|F-5"]["excess"] == 1.0 and all(x["severity"] == "hard" for x in v.values())


def test_protection_only_measures():
    from wf import remedy

    fs = {"file": "binding", "path": "shortCircuit.faultStudy.relays[id=PV1].functions", "value": ["V-1"]}
    app = {"file": "binding", "path": "shortCircuit.faultStudy.grounding", "append": {"id": "X"}}
    assert remedy.protection_only([{"changes": [fs, app]}])
    assert not remedy.protection_only([{"changes": [fs, {"file": "binding", "path": "limits.x", "value": 1}]}])
    assert not remedy.protection_only([{"changes": [{"file": "network", "table": "trafo", "names": ["T1"], "set": {}}]}])
    assert not remedy.protection_only([{"changes": [{"file": "case", "path": "shortCircuit.faultStudy.x", "value": 1}]}])


def test_plans_and_fast_protection_path(tmp_path, monkeypatch):
    """--plan 选方案；基线产物齐全且措施只改保护时，试用走快速评估（不跑流水线）。"""
    from wf import remedy

    d = make_case(tmp_path, [])
    c = json.loads((d / "case.json").read_text(encoding="utf-8"))
    k = "protection.window"
    fs = "shortCircuit.faultStudy.relays[id=X].note"
    c["remedy"]["plans"] = {
        "A": {"title": "A", "measures": [{"id": "P1", "tier": 1, "targets": [k],
                                           "changes": [{"file": "binding", "path": fs, "value": 1}]},
                                          measure("N1", 3, [k], "limits.m_N1")]}}
    b = json.loads((d / "binding.json").read_text(encoding="utf-8"))
    b.setdefault("shortCircuit", {})["faultStudy"] = {"relays": [{"id": "X"}]}
    (d / "binding.json").write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    (d / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
    full_calls, fast_calls = [], []

    def full(case_dir, out_dir):
        full_calls.append(case_dir.parent.name)
        out_dir.mkdir(parents=True, exist_ok=True)
        for f in ("41-network.sc-cases.json", "50-network.report.json"):
            (out_dir / f).write_text("{}", encoding="utf-8")
        bb = json.loads((case_dir / "binding.json").read_text(encoding="utf-8"))
        return [] if "m_N1" in bb.get("limits", {}) else [viol(k, "X|V-2"), viol(k, "Y|V-2")]

    def fast_factory(base_run):
        def fast(case_dir, out_dir):
            fast_calls.append(case_dir.parent.name)
            return [viol(k, "Y|V-2")]
        return fast

    monkeypatch.setattr(remedy, "fault_study_assess", fast_factory)
    with pytest.raises(ValueError, match="B"):
        remedy.run(d, tmp_path / "o0", full, log=lambda *_: None, plan="B")
    rep = remedy.run(d, tmp_path / "out", full, log=lambda *_: None, plan="A")
    assert rep["plan"] == "A" and rep["status"] == "FEASIBLE"
    assert fast_calls == ["01-P1"] and full_calls == ["00-baseline", "02-N1"] and rep["fastProtectionTrials"] == 1
    rep = remedy.run(d, tmp_path / "out2", full, log=lambda *_: None, plan="A", fast_protection=False)
    assert rep["fastProtectionTrials"] == 0


def test_tr4_offgrid_plans_materialize_and_validate(tmp_path):
    """build_case 写入的方案 A、B：每项措施的路径都能落到绑定上，叠加后的绑定符合契约，faultStudy 校验通过。"""
    from wf import binding, contracts, faults, remedy

    d = ROOT / "cases" / "tr4-typical" / "S8-base"
    case = json.loads((d / "case.json").read_text(encoding="utf-8"))
    plans = (case.get("remedy") or {}).get("plans")
    if not plans:
        pytest.skip("S8-base 没有 remedy.plans（cases/tr4-typical/remedy/summary.json 未生成）")
    assert not contracts.errors(case, "case.v1")
    for pid, plan in plans.items():
        assert remedy.protection_only(plan["measures"]), pid
        dst = tmp_path / pid
        remedy.materialize(d, dst, plan["measures"])
        bd = json.loads((dst / "binding.json").read_text(encoding="utf-8"))
        assert not contracts.errors(bd, "network-binding.v1"), pid
        b = binding.load(dst / "binding.json")
        faults.validate(b, faults.spec_of(b))

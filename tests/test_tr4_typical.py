"""tr4-typical 转换算例上发现的三处问题的回归测试：孤网合环判据、调度宿主越限标志升级为告警、
全年潮流与 N-1 越限进入 findings。"""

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


def test_converted_cases_keep_provenance():
    """转换算例须能追到 tr4 的提交和输入文件哈希。"""
    for d in ("S1-base", "S3-base", "S5-base", "S7-base", "S7-stress"):
        p = json.loads((CASES / d / "provenance.json").read_text(encoding="utf-8"))
        assert p["source"]["repo"] == "BMGBMZZZZZ/cases" and len(p["source"]["commit"] or "") == 40
        assert "schemes/base.json" in p["inputs"]

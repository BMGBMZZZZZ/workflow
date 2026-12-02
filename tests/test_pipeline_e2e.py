"""End to end on the demo case: fsm-mg (node) + perunit + pandapower must all be available."""

import pytest

from conftest import DEMO, require

require("perunit")


@pytest.fixture(scope="module")
def run(repos_dir, tmp_path_factory):
    from wf import pipeline
    from wf.util import read_json

    out = tmp_path_factory.mktemp("demo")
    manifest = pipeline.run(DEMO, repos_dir, out)
    return manifest, read_json(out / "50-network.report.json"), read_json(out / "80-balance.report.json"), out


def test_closed_loop(run):
    m, rep, bal, out = run
    assert m["fsm"]["pass3"]["status"] == "completed"
    assert m["fsm"]["pass3"]["networkCompliance"] == "compliant"
    assert all(v["ok"] for v in m["invariants"].values()), m["invariants"]
    assert not rep["coverage"]["missing"]
    assert rep["coverage"]["pfGroups"] == 7 and rep["coverage"]["scGroups"] == 7
    pts = rep["networkCompliance"]["points"]
    assert len(pts) == sum(1 for p in rep["pf"] if p["feedback"]["status"] in ("attached", "added"))
    assert (out / "90-front.index.html").stat().st_size > 10_000


def test_cross_check_agrees(run):
    _, rep, _, _ = run
    assert max(p["crossCheck"]["maxAbsDvmPu"] for p in rep["pf"]) < 1e-9
    rel = [r["crossCheck"]["maxRelDiffIkss"] for c in rep["sc"] for r in c["results"].values()
           if r["status"] == "ok"]
    assert rel and max(rel) < 1e-9


def test_engineering_findings_of_the_demo(run):
    """演示算例应暴露的三个问题：孤网只有 PCS 时 IEC 60909 不适用、孤网故障水平骤降、过流保护灵敏度不足。"""
    _, rep, _, _ = run
    codes = {f["code"] for f in rep["findings"]}
    assert {"SC_IEC60909_NOT_APPLICABLE", "ISLAND_FAULT_LEVEL_DROP", "PROTECTION_SENSITIVITY_INSUFFICIENT"} <= codes
    g_only_ess = next(c for c in rep["sc"] if c["mode"] == "G" and [i[1] for i in c["inventory"]] == ["ess"])
    assert g_only_ess["results"]["max"]["buses"]["MAIN-10"]["ikssKA"] == pytest.approx(8.7642, abs=1e-4)
    assert g_only_ess["results"]["min"]["buses"]["LOAD-10"]["ikssKA"] == pytest.approx(3.7581, abs=1e-4)
    prot = rep["protection"][0]
    # 最弱的是孤网只有 PCS 的断面：限流估算 1.2·I_r（95.3 A）按两相 √3/2 折算后 82.5 A，对 200 A 为 0.41
    assert prot["status"] == "insufficient" and prot["worstKSen"] == pytest.approx(0.4125, abs=1e-3)
    # 最弱的孤网断面（只有储能 PCS）只有限流估算；倍数必须把它算进去，否则会被低估（曾报 22.7 倍）。
    drop = next(f for f in rep["findings"] if f["code"] == "ISLAND_FAULT_LEVEL_DROP" and f["bus"] == "MAIN-10")
    assert drop["islandMinMethod"] == "converter current-limit estimate"
    ir10 = 1.5 / (3**0.5 * 10.0)
    assert f"{1.2 * ir10:.3f} kA" in drop["message"]


def test_balance_matches_fsm_totals(run):
    _, _, bal, _ = run
    assert all(c["ok"] for c in bal["checks"])
    k = bal["kpis"]
    assert k["servedMWh"] == pytest.approx(28.8055, abs=1e-4)
    assert k["unservedMWh"] == pytest.approx(0.0, abs=1e-9)

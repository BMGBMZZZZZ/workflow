"""端到端：双主变算例的截短版（240 h，含一次主变检修窗口和一次全站失网）跑完整流水线。

调度宿主编译场景 → 拓扑映射 → 代表点潮流/短路 → 逐段潮流（QSTS）→ N-1 叠加。需要 fsm-mg、el-banlance-mg、perunit。
"""

import json
import shutil

import pytest

from conftest import ROOT, missing, require

require("perunit")
CASE = ROOT / "cases" / "synth-dualbus"


@pytest.fixture(scope="module")
def run(repos_dir, tmp_path_factory):
    from wf import pipeline
    from wf.util import read_json

    if not (repos_dir / "el-banlance-mg" / "elbalance").is_dir():
        missing(f"el-banlance-mg（含 elbalance 包）未检出于 {repos_dir}")
    case_dir = tmp_path_factory.mktemp("dualbus-case")
    for f in ("binding.json", "network.json", "profiles.csv"):
        shutil.copy(CASE / f, case_dir / f)
    disp = json.loads((CASE / "dispatch-case.json").read_text(encoding="utf-8"))
    disp["horizon"]["hours"] = 240
    disp["outages"] = [{"id": "W1", "startMin": 12600, "endMin": 12960}]      # 第 210 h 起失网 6 h
    (case_dir / "dispatch-case.json").write_text(json.dumps(disp, ensure_ascii=False), encoding="utf-8")
    case = json.loads((CASE / "case.json").read_text(encoding="utf-8"))
    case["topologyWindows"] = [{"id": "T1-MAINT", "startMin": 2880, "endMin": 4320, "mode": "T1-out"}]  # 第 48～72 h
    (case_dir / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
    out = tmp_path_factory.mktemp("dualbus-out")
    m = pipeline.run(case_dir, repos_dir, out)
    return m, read_json(out / "55-network.qsts.json"), read_json(out / "50-network.report.json"), out


def test_invariants_and_contracts(run):
    m, _, _, out = run
    assert m["fsm"]["pass3"]["status"] == "completed"
    assert set(m["invariants"]) >= {"pass1_vs_pass2", "pass1_vs_pass3", "balance_rebinning", "dispatch_vs_ledger", "contracts"}
    assert all(v["ok"] for v in m["invariants"].values()), m["invariants"]
    assert m["contracts"]["55-network.qsts.json"]["ok"]
    assert (out / "32-network.modes.json").is_file() and (out / "05-dispatch" / "dispatch.report.json").is_file()


def test_qsts_covers_every_interval(run):
    _, q, _, _ = run
    cov = q["coverage"]
    assert cov["solved"] == cov["intervals"] and cov["notConverged"] == 0
    assert cov["hours"] == pytest.approx(240.0)
    assert q["hoursByTopologyMode"]["T1-out"] == pytest.approx(24.0)
    assert q["hoursByTopologyMode"]["island"] == pytest.approx(6.0 + 0.5 / 60)   # 失网 6 h + 同期合闸延时 0.5 min
    assert q["hoursByTopologyMode"]["split"] == pytest.approx(240.0 - 24.0 - 6.0 - 0.5 / 60)
    assert q["violationHours"] == 0 and not q["violations"]


def test_branch_current_depends_on_the_operating_mode(run):
    """T1 停运时全站负荷由 T2 承担：T2 低压侧最大电流应明显高于分列运行，T1 为零。"""
    _, q, _, _ = run
    i = q["maxBranchCurrentKA"]
    assert i["T1-out"]["trafo:T1:lv"]["kA"] < 1e-6
    assert i["T1-out"]["trafo:T2:lv"]["kA"] > 1.5 * i["split"]["trafo:T2:lv"]["kA"]
    # 手算量级：16 MW × 0.95 负荷率上限 / 0.95 功率因数 ≈ 16 MVA，10.5 kV 侧约 0.88 kA（未计光伏、储能和损耗）
    assert 0.6 < i["T1-out"]["trafo:T2:lv"]["kA"] < 1.3
    assert i["island"]["line:L-DG"]["kA"] > 0.1                      # 孤网由柴发带载
    assert i["island"].get("trafo:T1:lv", {"kA": 0.0})["kA"] < 1e-6  # 进线开关全分


def test_grid_slack_matches_ledger_within_losses(run):
    """并网平衡节点有功与 fsm-mg 账本的差就是网损（账本不含网损），应远小于负荷。"""
    _, q, _, _ = run
    assert 0 < q["maxSlackGapMW"] < 0.6
    assert 0 < q["lossMWh"] < 0.03 * 16 * 240


def test_sections_distinguish_operating_modes(run):
    _, _, rep, _ = run
    assert rep["coverage"]["pfGroups"] >= 4 and not rep["coverage"]["missing"]
    assert not [f for f in rep["findings"] if f["severity"] == "error"]


def test_n1_overlay_runs_in_the_pipeline(run):
    from wf.util import read_json

    m, q, _, out = run
    assert m["contracts"]["56-network.n1.json"]["ok"]
    n1 = read_json(out / "56-network.n1.json")
    assert n1["coverage"]["notConverged"] == 0 and n1["coverage"]["solves"] > 100
    oc = {(o["topologyMode"], o["contingency"]): o for o in n1["outcomes"]}
    assert oc[("split", "infeed:QF-T1")]["transferTo"] == "T1-out" and oc[("split", "infeed:QF-T1")]["status"] == "ok"
    assert oc[("T1-out", "infeed:QF-T2")]["status"] == "ISLANDING"
    # 分列运行失去 T1 后 T2 带全站：事故后电流应高于分列运行的正常最大值，并决定整定用负荷电流
    row = next(r for r in n1["loadCurrent"] if r["branch"] == "trafo:T2:lv")
    assert row["governing"] == "n1" and row["n1Max"]["kA"] > 1.4 * q["maxBranchCurrentKA"]["split"]["trafo:T2:lv"]["kA"]
    assert row["settingBasisKA"] == pytest.approx(2.0 * row["maxKA"])
    # 孤网失去一套储能：算例基线没有联切，另一套过载
    assert any(v["contingency"] == "source:ESS-II" and v["element"] == "source:ESS-I" for v in n1["violations"])

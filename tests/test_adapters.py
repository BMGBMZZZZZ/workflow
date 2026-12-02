"""Unit tests of the adapters: model keys, energized buses, feedback rules, balance re-binning."""

import copy
import json
import shutil

import pytest

from conftest import DEMO, state


# ---------------------------------------------------------------- model keys
def test_keys_are_content_hashes(demo_binding, tmp_path):
    from wf import binding

    again = binding.load(DEMO / "binding.json")
    assert again.keys == demo_binding.keys
    # 改上级短路容量：短路模型键与 skKey 变，拓扑与潮流模型键不变。
    for f in ("binding.json", "network.json"):
        shutil.copy(DEMO / f, tmp_path / f)
    net = json.loads((tmp_path / "network.json").read_text(encoding="utf-8"))
    eg = json.loads(net["_object"]["ext_grid"]["_object"])
    eg["data"][0][eg["columns"].index("s_sc_max_mva")] = 200.0
    net["_object"]["ext_grid"]["_object"] = json.dumps(eg)
    (tmp_path / "network.json").write_text(json.dumps(net), encoding="utf-8")
    changed = binding.load(tmp_path / "binding.json")
    assert changed.keys["topologyKey"] == demo_binding.keys["topologyKey"]
    assert changed.keys["pfModelKey"] == demo_binding.keys["pfModelKey"]
    assert changed.keys["scModelKey"] != demo_binding.keys["scModelKey"]
    assert changed.keys["skKeys"]["PCC"] != demo_binding.keys["skKeys"]["PCC"]


def test_demo_network_is_reproducible(tmp_path):
    """network.json 必须能由 build_network.py 原样重建：参数表（README）与模型文件不会悄悄分叉。"""
    import subprocess
    import sys

    from pandapower import from_json
    from pandapower.toolbox import nets_equal

    out = tmp_path / "network.json"
    subprocess.run([sys.executable, str(DEMO / "build_network.py"), str(out)], check=True, capture_output=True)
    assert nets_equal(from_json(str(out)), from_json(str(DEMO / "network.json")), check_only_results=False)


def test_binding_rejects_unknown_element(tmp_path):
    from wf import binding

    for f in ("binding.json", "network.json"):
        shutil.copy(DEMO / f, tmp_path / f)
    bd = json.loads((tmp_path / "binding.json").read_text(encoding="utf-8"))
    bd["elements"]["sources"][0]["element"]["name"] = "NO-SUCH-PCS"
    (tmp_path / "binding.json").write_text(json.dumps(bd), encoding="utf-8")
    with pytest.raises(binding.BindingError):
        binding.load(tmp_path / "binding.json")


# ---------------------------------------------------------------- energized buses
ALL = ["DG-04", "ESS-04", "LOAD-10", "MAIN-10", "PV-04"]


def test_energized_grid_connected(demo_binding):
    from wf.descriptor import energized_buses

    assert energized_buses(demo_binding, state(online=()), "G")[0] == ALL


def test_energized_island_from_storage(demo_binding):
    from wf.descriptor import energized_buses

    act = state(pcc_closed=False, outage={"PCC": ["GRID_LOSS"]}, mode="I", ref=("ess", "ESS1"))
    assert energized_buses(demo_binding, act, "I")[0] == ALL


def test_outage_reason_opens_switch_even_if_reported_closed(demo_binding):
    from wf.descriptor import energized_buses

    # 开关报合位但仍有生效的退出原因：按断开处理；无本地电源时全岛不带电。
    act = state(pcc_closed=True, outage={"PCC": ["MAINT"]}, online=(), mode="I", ref=("ess", "ESS1"))
    assert energized_buses(demo_binding, act, "I")[0] == []


def test_dead_island(demo_binding):
    from wf.descriptor import energized_buses

    assert energized_buses(demo_binding, state(pcc_closed=False, online=()), "D")[0] == []


def test_descriptor_has_everything_mode_index_needs(demo_binding):
    from wf.descriptor import descriptor

    d, _ = descriptor(demo_binding, state(), "G", None)
    assert set(d["pf"]) >= {"topologyKey", "modelKey", "rolesKey", "settingsKey", "loadsAsElements"}
    assert set(d["sc"]) >= {"topologyKey", "modelKey", "protectionProfile", "groundingPoints", "sources", "pccs", "motors"}
    pv = next(s for s in d["sc"]["sources"] if s["id"] == "PV1")
    assert pv["capacityMW"] == 0.75


# ---------------------------------------------------------------- feedback
def _row(t, eid, mode="G", converged=True, it=3):
    return {"timeMin": t, "eventId": eid, "mode": mode, "converged": converged, "iterations": it, "solver": "x",
            "violations": [{"element": "bus:B", "quantity": "voltage_pu", "value": 0.92, "limit": 0.93}]}


def test_feedback_rules():
    from wf.feedback import inject

    scen = {"islandId": "X", "stepMin": 15, "endMin": 60,
            "events": [{"id": "E4", "timeMin": 4}, {"id": "BS", "timeMin": 8, "bsFeedback": {"stepId": "S1"}}]}
    rows = [_row(4, "E4"), _row(15, "timer@15"), _row(5.9, "timer@5.9"), _row(8, "BS"), _row(30, "timer@30", mode="B"),
            _row(45, "timer@45", it=None)]
    out, log = inject(scen, rows)
    assert [r["feedback"]["status"] for r in rows] == ["attached", "added", "skipped", "skipped", "skipped", "skipped"]
    e4 = next(e for e in out["events"] if e["id"] == "E4")
    assert e4["powerFlowResult"]["eventId"] == "E4" and e4["powerFlowResult"]["timeMin"] == 4
    added = next(e for e in out["events"] if e["id"] == "pf@15")
    assert added["powerFlowResult"]["eventId"] == "pf@15"
    assert [e["timeMin"] for e in out["events"]] == sorted(e["timeMin"] for e in out["events"])
    assert "powerFlowResult" not in scen["events"][0]  # 输入未被改写


# ---------------------------------------------------------------- balance
def _iv(s, e, grid, pv=0.0, ess=0.0, demand=1.0, mode="G"):
    return {"startMin": s, "endMin": e, "mode": mode, "gridMW": grid, "pvMW": pv, "dieselMW": 0.0,
            "loads": [{"id": "L", "demandMW": demand, "servedMW": demand}],
            "storage": [{"id": "S", "acMW": ess}], "lossMW": 0.0, "acAuxMW": 0.0}


def test_balance_rebinning_splits_intervals_across_hours():
    from wf.balance import account

    ivs = [_iv(0, 45, 1.0), _iv(45, 90, 0.5, pv=0.5), _iv(90, 120, 1.5, ess=-0.5)]
    totals = {"gridMWh": 0.75 + 0.375 + 0.75, "pvMWh": 0.375, "dieselMWh": 0.0, "storageDischargeMWh": 0.0,
              "storageChargeMWh": 0.25, "demandMWh": 2.0, "servedMWh": 2.0}
    rep = account({"islandId": "X", "status": "completed", "throughMin": 120, "intervals": ivs, "totals": totals,
                   "modeHours": {"G": 2.0}}, {"config": {"storage": [{"maxMWh": 1.0, "minMWh": 0.2}]}})
    h0, h1 = rep["hourly"]
    assert h0["gridImportMWh"] == pytest.approx(0.75 + 0.5 * 0.25)
    assert h1["gridImportMWh"] == pytest.approx(0.5 * 0.5 + 1.5 * 0.5)
    assert h0["renewableMWh"] == pytest.approx(0.5 * 0.25) and h1["renewableMWh"] == pytest.approx(0.5 * 0.5)
    assert all(c["ok"] for c in rep["checks"])
    assert rep["kpis"]["storageEquivalentCycles"] == pytest.approx(0.0)
    bad = copy.deepcopy(totals)
    bad["gridMWh"] += 0.1
    rep2 = account({"islandId": "X", "throughMin": 120, "intervals": ivs, "totals": bad}, {"config": {}})
    assert not all(c["ok"] for c in rep2["checks"])

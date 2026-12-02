"""synth-dualbus：网络文件可由参数脚本原样重建；各运行方式下潮流收敛、带电母线数符合接线。"""

import subprocess
import sys

import pandapower as pp
import pytest
from pandapower.toolbox import nets_equal

from conftest import ROOT

CASE = ROOT / "cases" / "synth-dualbus"
sys.path.insert(0, str(ROOT / "tools"))


def test_network_json_matches_builder(tmp_path):
    out = tmp_path / "network.json"
    subprocess.run([sys.executable, str(CASE / "build_network.py"), str(out)], check=True, capture_output=True)
    assert nets_equal(pp.from_json(str(out)), pp.from_json(str(CASE / "network.json")), check_only_results=False)


@pytest.mark.parametrize("mode", ["split", "T1-out", "T2-out", "loop", "island"])
def test_modes_converge(mode):
    import bench_qsts

    net = bench_qsts.load_builder().build(4)
    assert len(net.bus) == 10 + 4 * 4
    load, pv, ess = bench_qsts.profiles(24, seed=1)
    row = bench_qsts.run_mode(net, mode, load, pv, ess)
    assert row["notConverged"] == 0
    assert 0.93 <= row["vminPu"] and row["vmaxPu"] <= 1.07
    assert row["maxLoadingPct"] <= 100.0

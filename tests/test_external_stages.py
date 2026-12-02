"""外部阶段挂钩：el-banlance-mg / front-mg 将来通过 pipeline.json 的 external 命令模板接入。

用临时 pipeline.json 把两个阶段换成外部脚本，检查占位符展开、契约把关和产物落盘。
只用 pandapower（不需要 perunit），但需要 fsm-mg 检出与 node。
"""

import json
import sys

import pytest

from conftest import DEMO, ROOT

BALANCE = """
import json, sys
sys.path.insert(0, {root!r})
from wf import balance
result, scenario, out = sys.argv[1:4]
rep = balance.account(json.load(open(result, encoding="utf-8")), json.load(open(scenario, encoding="utf-8")))
if {broken}:
    del rep["hourly"]
rep["producer"] = "external-test"
json.dump(rep, open(out, "w", encoding="utf-8"))
"""

FRONT = """
import json, pathlib, sys
bundle, out, network, balance = sys.argv[1:5]
names = [json.load(open(p, encoding="utf-8"))["schema"] for p in (bundle, network, balance)]
pathlib.Path(out, "front-external.txt").write_text(" ".join(names), encoding="utf-8")
"""


def _pipeline(tmp_path, broken=False):
    pl = json.loads((ROOT / "pipeline.json").read_text(encoding="utf-8"))
    (tmp_path / "balance_ext.py").write_text(BALANCE.format(root=str(ROOT), broken=broken), encoding="utf-8")
    (tmp_path / "front_ext.py").write_text(FRONT, encoding="utf-8")
    for st in pl["stages"]:
        if st["id"] == "balance":
            st["external"] = [sys.executable, str(tmp_path / "balance_ext.py"), "{in}", "{scenario}", "{out}"]
        if st["id"] == "front":
            st["external"] = [sys.executable, str(tmp_path / "front_ext.py"), "{in}", "{out}", "{network}", "{balance}"]
    path = tmp_path / "pipeline.json"
    path.write_text(json.dumps(pl, ensure_ascii=False), encoding="utf-8")
    return path


def test_external_balance_and_front(repos_dir, tmp_path):
    from wf import pipeline

    out = tmp_path / "out"
    m = pipeline.run(DEMO, repos_dir, out, engine="pandapower", cross_check=None, pipeline_file=_pipeline(tmp_path))
    assert all(v["ok"] for v in m["invariants"].values()), m["invariants"]
    assert json.loads((out / "80-balance.report.json").read_text(encoding="utf-8"))["producer"] == "external-test"
    assert (out / "front-external.txt").read_text(encoding="utf-8") == "front-bundle.v1 network-report.v1 balance-report.v1"
    assert not (out / "90-front.index.html").exists()  # 外部前端接管后不再生成参考页面
    assert not (out / "80-balance.hourly.csv").exists()


def test_external_balance_breaking_contract_stops_the_run(repos_dir, tmp_path):
    from wf import pipeline

    with pytest.raises(pipeline.PipelineError, match="balance-report.v1"):
        pipeline.run(DEMO, repos_dir, tmp_path / "out", engine="pandapower", cross_check=None,
                     pipeline_file=_pipeline(tmp_path, broken=True))

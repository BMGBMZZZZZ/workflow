import importlib
import logging
import os
import sys
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
warnings.filterwarnings("ignore")
logging.getLogger("pandapower").setLevel(logging.ERROR)

DEMO = ROOT / "cases" / "demo-ems-day"

# CI 里设 WF_REQUIRE_E2E=1：缺仓库或 perunit 时让测试失败，而不是静默跳过。
REQUIRE_E2E = os.environ.get("WF_REQUIRE_E2E") == "1"


def missing(why: str) -> None:
    if REQUIRE_E2E:
        pytest.fail(f"{why}（WF_REQUIRE_E2E=1，不允许跳过）", pytrace=False)
    pytest.skip(why, allow_module_level=True)


def require(module: str):
    """Import a module the end-to-end tests need; skip locally, fail in CI."""
    try:
        return importlib.import_module(module)
    except ImportError as ex:
        missing(f"缺少 {module}：{ex}")


@pytest.fixture(scope="session")
def repos_dir() -> Path:
    d = Path(os.environ.get("WF_REPOS_DIR", ROOT / "repos"))
    if not (d / "fsm-mg" / "bin" / "fsm-mg.cjs").is_file():
        missing(f"fsm-mg 未检出于 {d}（先运行 python -m wf fetch，或设置 WF_REPOS_DIR）")
    return d


@pytest.fixture(scope="session")
def demo_binding():
    from wf import binding

    return binding.load(DEMO / "binding.json")


def state(pcc_closed=True, outage=None, online=("ESS1",), units_online=(), mode="G", ref=("grid", "PCC")):
    """A minimal fsm-mg ``actual`` record for the demo island."""
    return {
        "mode": mode,
        "reference": {"kind": ref[0], "id": ref[1]},
        "switches": [{"id": "PCC", "closed": pcc_closed}],
        "sources": [{"id": s, "kind": k, "online": s in online} for s, k in (("ESS1", "ess"), ("PV1", "pv"))],
        "units": [{"id": "DG1", "online": "DG1" in units_online}],
        "loads": [{"id": "LOAD_CRIT", "served": True}, {"id": "LOAD_FLEX", "served": True}],
        "outages": outage or {},
    }

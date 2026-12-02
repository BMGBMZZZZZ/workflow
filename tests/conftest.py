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


@pytest.fixture(scope="session")
def repos_dir() -> Path:
    d = Path(os.environ.get("WF_REPOS_DIR", ROOT / "repos"))
    if not (d / "fsm-mg" / "bin" / "fsm-mg.cjs").is_file():
        pytest.skip(f"fsm-mg 未检出于 {d}（设置 WF_REPOS_DIR）")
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

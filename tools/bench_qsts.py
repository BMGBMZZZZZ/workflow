"""Timing benchmark: 8760 h quasi-static time-series (QSTS) AC power flow on the synthetic dual-bus network.

用途：实测“全年逐时交流潮流”的耗时，决定工作流是直接全量扫描，还是需要先压缩成极限断面再验真。
输入：每段 IT 馈线回数（决定网络规模）、小时数、随机种子。输出：各运行方式的单次潮流耗时、收敛率、
电压与负载率极值，以及按“方式数 × N-1 数 × 场景年数”外推的总耗时。
假设：源荷曲线为合成曲线（IT 负荷 0.70～0.95 的日波动、晴空正弦光伏 × 随机云量、储能午间充电晚间放电），
只用于计时，不代表任何工程；孤网方式把负荷缩到 20%（只保关键负荷）并由柴发作平衡节点。
引擎：pandapower（牛顿法，每小时以上一小时结果为初值）或 perunit（``--engine perunit``，直流初值）。

    python tools/bench_qsts.py --feeders 4 --hours 8760
"""

from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import logging
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
logging.getLogger("pandapower").setLevel(logging.ERROR)

import numpy as np  # noqa: E402
import pandapower as pp  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MODES = {  # 名称: (QF-T1, QF-T2, QF-TIE, 并网?)
    "split": (True, True, False, True),      # 分列运行
    "T1-out": (False, True, True, True),     # T1 停运，母联合，T2 带全站
    "T2-out": (True, False, True, True),
    "loop": (True, True, True, True),        # 短时合环
    "island": (False, False, True, False),   # 孤网，柴发作平衡节点
}


def load_builder():
    spec = importlib.util.spec_from_file_location("synth_dualbus", ROOT / "cases" / "synth-dualbus" / "build_network.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def profiles(hours: int, seed: int):
    rng = np.random.default_rng(seed)
    h = np.arange(hours)
    hod = h % 24
    load = 0.825 + 0.10 * np.sin((hod - 9) / 24 * 2 * np.pi) + rng.normal(0, 0.01, hours)
    clear = np.clip(np.sin((hod - 6) / 12 * np.pi), 0, None) * (0.75 + 0.25 * np.cos((h / 24 - 172) / 365 * 2 * np.pi))
    pv = clear * rng.beta(4, 1.5, hours // 24 + 1)[h // 24]
    ess = np.where((hod >= 10) & (hod < 14), -0.8, np.where((hod >= 18) & (hod < 22), 0.8, 0.0))
    return np.clip(load, 0.70, 0.95), pv, ess


def run_mode(net0, mode: str, load, pv, ess, engine: str = "pandapower") -> dict:
    net = copy.deepcopy(net0)
    t1, t2, tie, grid = MODES[mode]
    for name, closed in (("QF-T1", t1), ("QF-T2", t2), ("QF-TIE", tie)):
        net.switch.at[net.switch.index[net.switch.name == name][0], "closed"] = closed
    scale = 1.0
    if not grid:
        net.ext_grid["in_service"] = False
        net.gen["in_service"] = True
        net.gen["slack"] = True
        scale = 0.20
    p0, q0 = net.load.p_mw.to_numpy().copy(), net.load.q_mvar.to_numpy().copy()
    is_ess, is_pv = (net.sgen.type == "ESS").to_numpy(), (net.sgen.type == "PV").to_numpy()
    cap = np.where(is_ess, 5.0, 6.0)
    vmin, vmax, lmax, fails, init = 9.0, 0.0, 0.0, 0, "auto"
    not_converged = pp.LoadflowNotConverged
    if engine == "perunit":
        import perunit
        not_converged = perunit.PowerFlowNotConverged
    t = time.perf_counter()
    for k in range(len(load)):
        net.load["p_mw"], net.load["q_mvar"] = p0 * load[k] * scale, q0 * load[k] * scale
        net.sgen["p_mw"] = np.where(is_ess, ess[k], pv[k]) * cap * (1.0 if grid else 0.2)
        try:
            if engine == "perunit":
                perunit.runpp(net, init="dc")
            else:
                pp.runpp(net, init=init, numba=False)
                init = "results"
        except not_converged:
            fails, init = fails + 1, "auto"
            continue
        live = net.res_bus.vm_pu.dropna()
        vmin, vmax = min(vmin, live.min()), max(vmax, live.max())
        lmax = max(lmax, np.nanmax(net.res_trafo.loading_percent.to_numpy()), np.nanmax(net.res_line.loading_percent.to_numpy()))
    dt = time.perf_counter() - t
    return {"mode": mode, "hours": len(load), "seconds": round(dt, 2), "msPerPf": round(1e3 * dt / len(load), 2),
            "notConverged": fails, "vminPu": round(float(vmin), 4), "vmaxPu": round(float(vmax), 4),
            "maxLoadingPct": round(float(lmax), 1)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--feeders", type=int, default=4, help="每段母线的 IT 馈线回数")
    ap.add_argument("--hours", type=int, default=8760)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--modes", nargs="*", default=list(MODES), choices=list(MODES))
    ap.add_argument("--engine", choices=["pandapower", "perunit"], default="pandapower")
    ap.add_argument("--n1", type=int, default=10, help="外推用：每个方式叠加的 N-1 数")
    ap.add_argument("--years", type=int, default=3, help="外推用：基准年 + 压力场景的年数")
    a = ap.parse_args()
    net = load_builder().build(a.feeders)
    load, pv, ess = profiles(a.hours, a.seed)
    rows = [run_mode(net, m, load, pv, ess, a.engine) for m in a.modes]
    ms = float(np.mean([r["msPerPf"] for r in rows]))
    n = 8760 * len(MODES) * (1 + a.n1) * a.years
    print(json.dumps({
        "buses": len(net.bus), "engine": a.engine if a.engine == "perunit" else f"pandapower {pp.__version__} (numba off)", "rows": rows,
        "extrapolation": {"basis": f"8760 h × {len(MODES)} 方式 × (1 + {a.n1} 个 N-1) × {a.years} 年 = {n} 次潮流",
                          "singleCoreHours": round(n * ms / 3.6e6, 2)},
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

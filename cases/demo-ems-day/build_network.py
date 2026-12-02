"""Build the synthetic pandapower network of the demo island (writes network.json).

全部参数为合成假设（synthetic），用于打通工作流和演示失效模式，不对应任何实际工程。
参数表与取值说明见同目录 README.md。改参数后重新运行本脚本，模型键（内容哈希）随之变化。

    python cases/demo-ems-day/build_network.py
"""

from __future__ import annotations

import logging
import sys
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
logging.getLogger("pandapower").setLevel(logging.ERROR)

import pandapower as pp  # noqa: E402

# ---- 参数（单位见各项注释）---------------------------------------------------
GRID = dict(s_sc_max_mva=150.0, s_sc_min_mva=80.0, rx_max=0.1, rx_min=0.1)  # PCC 上级系统短路容量，MVA
CABLE = dict(std_type="NA2XS2Y 1x185 RM/25 12/20 kV", length_km=1.5, endtemp_degree=250.0)  # 主站→负荷站电缆
TRAFO = {  # 名称: (Sn MVA, Un_hv kV, Un_lv kV, uk %, ukr %, P0 kW, i0 %)
    "T-ESS": (2.0, 10.0, 0.4, 6.0, 1.0, 2.0, 0.3),
    "T-PV": (1.0, 10.0, 0.4, 6.0, 1.0, 1.2, 0.3),
    "T-DG": (1.0, 10.0, 0.4, 6.0, 1.0, 1.2, 0.3),
}
ESS = dict(sn_mva=1.5, k=1.2)        # PCS 额定视在功率 MVA；k = 故障电流/额定电流（max 工况）
PV = dict(sn_mva=0.75, k=1.2)        # 逆变器额定视在功率 MVA
DG = dict(sn_mva=0.9375, vn_kv=0.4, xdss_pu=0.14, cos_phi=0.8)  # 0.75 MW / 0.8
DG["rdss_ohm"] = 0.15 * DG["xdss_pu"] * DG["vn_kv"] ** 2 / DG["sn_mva"]  # IEC 60909-0：U_rG≤1 kV 取 R_Gf=0.15X″d


def build():
    net = pp.create_empty_network(name="demo-ems-day synthetic island", sn_mva=1.0, f_hz=50.0)
    b = {n: pp.create_bus(net, vn, name=n) for n, vn in
         [("GRID-10", 10.0), ("MAIN-10", 10.0), ("LOAD-10", 10.0), ("ESS-04", 0.4), ("PV-04", 0.4), ("DG-04", 0.4)]}
    pp.create_ext_grid(net, b["GRID-10"], vm_pu=1.0, name="GRID", **GRID)
    pp.create_switch(net, b["GRID-10"], b["MAIN-10"], et="b", closed=True, type="CB", name="PCC")
    pp.create_line(net, b["MAIN-10"], b["LOAD-10"], CABLE["length_km"], CABLE["std_type"], name="L-LOAD")
    net.line["endtemp_degree"] = CABLE["endtemp_degree"]
    for name, (sn, uh, ul, uk, ukr, p0, i0) in TRAFO.items():
        lv = {"T-ESS": "ESS-04", "T-PV": "PV-04", "T-DG": "DG-04"}[name]
        pp.create_transformer_from_parameters(net, b["MAIN-10"], b[lv], sn, uh, ul, ukr, uk, p0, i0, name=name)
    pp.create_load(net, b["LOAD-10"], p_mw=0.78, q_mvar=0.0, name="LOAD_CRIT")
    pp.create_load(net, b["LOAD-10"], p_mw=0.42, q_mvar=0.0, name="LOAD_FLEX")
    pp.create_sgen(net, b["ESS-04"], p_mw=0.0, sn_mva=ESS["sn_mva"], name="ESS1",
                   generator_type="current_source", k=ESS["k"], type="ESS")
    pp.create_sgen(net, b["PV-04"], p_mw=0.0, sn_mva=PV["sn_mva"], name="PV1",
                   generator_type="current_source", k=PV["k"], type="PV")
    pp.create_gen(net, b["DG-04"], p_mw=0.0, vm_pu=1.0, name="DG1", **DG)
    return net


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("network.json")
    pp.to_json(build(), str(out))
    print(f"wrote {out}")

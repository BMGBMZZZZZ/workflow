"""Build the synthetic dual-transformer, sectionalised-bus network (writes network.json).

双主变 + 10 kV 单母分段 + 母联 + 储能/光伏/柴发的 AIDC 型合成网络。全部参数为合成假设（synthetic），
只用于打通工作流、做规模与耗时测试，不对应任何实际工程。参数表与取值说明见同目录 README.md。

    python cases/synth-dualbus/build_network.py [out.json] [--feeders N]

``--feeders`` 是每段母线的 IT 馈线回数（默认 4）；调大可生成更大的网络做耗时测试，
母线数 = 10 + 4 × N。提交到仓库的 network.json 对应默认值。
"""

from __future__ import annotations

import argparse
import logging
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
logging.getLogger("pandapower").setLevel(logging.ERROR)

import pandapower as pp  # noqa: E402

# ---- 参数（单位见各项注释）---------------------------------------------------
GRID = dict(s_sc_max_mva=3000.0, s_sc_min_mva=1500.0, rx_max=0.1, rx_min=0.1)  # 110 kV 系统短路容量，MVA
HV_LINE = dict(std_type="243-AL1/39-ST1A 110.0", length_km=5.0)  # 两回 110 kV 进线
MAIN_TRAFO = dict(sn_mva=50.0, vn_hv_kv=110.0, vn_lv_kv=10.5, vk_percent=10.5, vkr_percent=0.5,
                  pfe_kw=30.0, i0_percent=0.1, vector_group="YNd11",
                  tap_side="hv", tap_neutral=0, tap_min=-8, tap_max=8, tap_step_percent=1.25, tap_pos=0)
MV_CABLE = "NA2XS2Y 1x240 RM/25 12/20 kV"
IT_FEEDER = dict(length_km=0.3, sn_mva=2.5, vk_percent=6.0, vkr_percent=1.0, pfe_kw=2.5, i0_percent=0.2,
                 p_mw=2.0, cos_phi=0.95)  # 每回：电缆 + 10/0.4 kV 变压器 + IT 负荷（峰值）
ESS = dict(sn_mva=8.8, p_mw=8.0, k=1.2, trafo_mva=10.0, vn_lv_kv=0.69, vk_percent=7.0)   # 每段一套，PCS 限流倍数 k；两套合计 16 MW 可桥接全站
PV = dict(sn_mva=6.6, p_mw=6.0, k=1.1, trafo_mva=6.3, vn_lv_kv=0.8, vk_percent=7.0, length_km=1.0)  # 接 I 段
DG = dict(n=8, sn_mva=2.5, vn_kv=10.5, xdss_pu=0.16, cos_phi=0.8, length_km=0.1, parallel=4)  # 接 II 段，10.5 kV 机端；8 × 2 MW 可带全站
DG["rdss_ohm"] = 0.07 * DG["xdss_pu"] * DG["vn_kv"] ** 2 / DG["sn_mva"]  # IEC 60909-0：U_rG>1 kV、S_rG<100 MVA 取 R_Gf=0.07X″d


def _trafo(net, hv, lv, sn, vlv, vk, name, vkr=1.0, pfe=None, i0=0.2):
    return pp.create_transformer_from_parameters(
        net, hv, lv, sn, 10.0, vlv, vkr, vk, sn if pfe is None else pfe, i0, name=name)


def build(feeders: int = 4, ess_sets: int = 2):
    net = pp.create_empty_network(name=f"synth-dualbus ({feeders} IT feeders per section)", sn_mva=100.0, f_hz=50.0)
    bus = lambda n, vn: pp.create_bus(net, vn, name=n)  # noqa: E731
    grid = bus("GRID-110", 110.0)
    pp.create_ext_grid(net, grid, vm_pu=1.0, name="GRID", **GRID)
    mv = {}
    for sec in ("I", "II"):
        hv = bus(f"HV-{sec}", 110.0)
        mv[sec] = bus(f"MV-{sec}", 10.0)
        pp.create_line(net, grid, hv, HV_LINE["length_km"], HV_LINE["std_type"], name=f"L-110-{sec}")
        t = pp.create_transformer_from_parameters(net, hv, mv[sec], name=f"T{1 if sec == 'I' else 2}", **MAIN_TRAFO)
        pp.create_switch(net, mv[sec], t, et="t", closed=True, type="CB", name=f"QF-T{1 if sec == 'I' else 2}")
    pp.create_switch(net, mv["I"], mv["II"], et="b", closed=False, type="CB", name="QF-TIE")  # 母联，正常分列
    f = IT_FEEDER
    tan = (1 / f["cos_phi"] ** 2 - 1) ** 0.5
    for sec in ("I", "II"):
        for i in range(1, feeders + 1):
            tag = f"{sec}-{i:02d}"
            rmu, lv = bus(f"IT-10-{tag}", 10.0), bus(f"IT-04-{tag}", 0.4)
            pp.create_line(net, mv[sec], rmu, f["length_km"], MV_CABLE, name=f"L-IT-{tag}")
            _trafo(net, rmu, lv, f["sn_mva"], 0.4, f["vk_percent"], f"T-IT-{tag}", f["vkr_percent"], f["pfe_kw"], f["i0_percent"])
            pp.create_load(net, lv, p_mw=f["p_mw"], q_mvar=f["p_mw"] * tan, name=f"IT-{tag}")
        ess = bus(f"ESS-{sec}", ESS["vn_lv_kv"])
        _trafo(net, mv[sec], ess, ESS["trafo_mva"], ESS["vn_lv_kv"], ESS["vk_percent"], f"T-ESS-{sec}")
        pp.create_sgen(net, ess, p_mw=0.0, sn_mva=ESS["sn_mva"], name=f"ESS-{sec}",
                       generator_type="current_source", k=ESS["k"], type="ESS")
    pv10, pv = bus("PV-10", 10.0), bus("PV-08", PV["vn_lv_kv"])
    pp.create_line(net, mv["I"], pv10, PV["length_km"], MV_CABLE, name="L-PV")
    _trafo(net, pv10, pv, PV["trafo_mva"], PV["vn_lv_kv"], PV["vk_percent"], "T-PV")
    pp.create_sgen(net, pv, p_mw=0.0, sn_mva=PV["sn_mva"], name="PV1", generator_type="current_source", k=PV["k"], type="PV")
    dg = bus("DG-10", 10.0)
    pp.create_line(net, mv["II"], dg, DG["length_km"], MV_CABLE, name="L-DG", parallel=DG["parallel"])
    for i in range(1, DG["n"] + 1):
        pp.create_gen(net, dg, p_mw=0.0, vm_pu=1.0, name=f"DG{i}", sn_mva=DG["sn_mva"], vn_kv=DG["vn_kv"],
                      xdss_pu=DG["xdss_pu"], rdss_ohm=DG["rdss_ohm"], cos_phi=DG["cos_phi"], in_service=False)
    # 第三套及以后的储能（N+1 方案）：依次接在 I、II 段，放在最后以保持原有元件的编号不变
    for n in range(3, ess_sets + 1):
        tag, sec = "I" * n if n == 3 else f"{n}", ("I", "II")[(n - 3) % 2]
        ess = bus(f"ESS-{tag}", ESS["vn_lv_kv"])
        _trafo(net, mv[sec], ess, ESS["trafo_mva"], ESS["vn_lv_kv"], ESS["vk_percent"], f"T-ESS-{tag}")
        pp.create_sgen(net, ess, p_mw=0.0, sn_mva=ESS["sn_mva"], name=f"ESS-{tag}",
                       generator_type="current_source", k=ESS["k"], type="ESS")
    # 短路结束时导体温度（min 工况修正电阻用）：XLPE 电缆 250 °C，架空钢芯铝绞线 200 °C（假设）
    net.line["endtemp_degree"] = [200.0 if str(n).startswith("L-110") else 250.0 for n in net.line["name"]]
    return net


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", type=Path, default=Path(__file__).with_name("network.json"))
    ap.add_argument("--feeders", type=int, default=4)
    ap.add_argument("--ess-sets", type=int, default=2, help="储能套数（第三套起接在 I 段）")
    a = ap.parse_args()
    pp.to_json(build(a.feeders, a.ess_sets), str(a.out))
    print(f"wrote {a.out}")

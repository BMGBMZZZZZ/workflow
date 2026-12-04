"""把 tr4-typical 的一个方案转成 workflow 算例（case.v1 + network-binding.v1 + dispatch-case.v1）。

来源：BMGBMZZZZZ/cases 分支 claude/serene-franklin-cyl51a，目录 projects/tr4-typical（下称 tr4）。
网络直接调用 tr4 自己的 mgflow.model.build / to_pandapower 生成，再补 workflow 需要的并网点开关（并网方案）、
方式开关、短路参数；运行方式取 tr4 mgflow.modes.enumerate_modes 编号的 G01 / I01（纯离网方案只有 I01）；
负荷与光伏曲线按 tr4 mgflow.energy.run 的同一公式生成。

用法：
    python cases/tr4-typical/build_case.py --source <tr4-typical 目录> --scheme S7 --scenario base \
        --out cases/tr4-typical/S7-base [--cap-steps VC1=1,VC2=1] [--regime island]

输入：
    --source     tr4-typical 目录（含 mgflow/、schemes/、profiles/、results/）
    --scheme     方案号：并网方案 S1、S3、S5、S7；【v4】纯离网方案 S2、S4、S6、S8
    --scenario   base / stress（tr4 mgflow.energy.SCENARIOS）
    --regime     grid（并网方案缺省，全年并网，对应 tr4 01_energy 的 grid/<场景>）/ island（全年孤网，对应 island/<场景>；
                 纯离网方案只能是 island，缺省即是）
    --cap-steps  10 kV 电容器组的静态投入档数（缺省全部 0）。tr4 逐时控制、档位逐时继承；
                 workflow 的网络是静态的，按 tr4 全年主导档位给定（见 README“口径差”）
输出（--out 目录）：
    network.json        pandapower 网络（并网方案含并网点外侧母线 GRID、外网 ext_grid；方式开关）
    binding.json        network-binding.v1
    dispatch-case.json  el-banlance-mg 的 dispatch-case.v1（无失网窗口；全年并网，或从孤网起算、全年孤网）
    profiles.csv        逐时负荷组与光伏可用功率，MW
    case.json           case.v1
    provenance.json     来源提交、输入文件 sha256、生成参数
假设（与 tr4 的对应关系，详见 README）：
    1. 能量层（el-banlance-mg v0.2）：
       并网：tr4 策略“缺电先放电到孤岛备用 SOC、再购电；购电达上限时动用备用 SOC（放到 soc_min），仍不够再切负荷；
       富余先充电、不上网、余量弃光”映射为 dischargeHours=[[0,24]]、chargeHours=[]、gridReserveSoc=soc_island_reserve、
       maxExportMW=export_cap_mw、maxImportMW=import_cap_mw（硬约束），fsm-mg 的 config.pcc 按同一上限自查。
       孤网：从孤网起算，储能作参考源，放到 soc_min 后切负荷；fsm-mg 要求 soc.shed 严格高于 soc_min，
       取 soc_min + 0.01，SOC 降到该值时 fsm-mg 自动切当前最低一级，其余继续放到 soc_min 再按级切。
       【v4】孤网给一二级负荷（F1、F2）留 4 h 储能备用（el-banlance-mg v0.3 policy.shed.reserve，按 F 峰值，
       在 soc.shed 之上）：放电到备用点先切三级负荷（X1、X2），SOC 回到备用点 + 0.01 以上才复电；复电可从主步内开始
       （restoreWithinStep），每主步至多一级。tr4 没有这项策略，缺供结构因此与 tr4 不同（见 REPORT）。
       【v4】纯离网方案：fsm-mg 要求 projectType = off_grid 的项目设黑启动预留 soc.bs（soc_min < SOC_bs < soc.shed），
       tr4 没有这项，取 soc_min + 0.005；宿主放电下限随之为 SOC_bs，比 tr4 少放 0.005 × 容量。没有并网点，不给 PCC。
       切负荷：tr4 先切 X 点（三级）、再切 F 点（二级及以上），只切缺额（连续）；fsm-mg 只能整组切，
       每个负荷元件（每段的 F、X 馈线各一个）单独成组，按馈线开关减载：LOAD_X1 1 级、LOAD_X2 2 级、
       LOAD_F1 与 LOAD_F2 3 级（fsm-mg 只有 1～3 级，F 两段同级、一起切）。缺供电量仍大于等于 tr4（见 REPORT）。
       复电：每级恢复条件保持 restoreHoldMin = 10 min 后启动 restMs = 5 min 计时，再提交；tr4 没有复电延时。
    2. 储能、光伏按台数均分，负荷按段、按 F/X 份额分到各馈线（tr4 set_injections 同式）；SVG 不进潮流（tr4 qsts 同口径）。
    2a. N-1 转供：按 GB 50059-2011“一台主变停运时，其余主变满足全部一、二级负荷”（条款号未核对），
       连接两段负荷母线的母联（10 kV 分段，BC10）由备自投合上时可联切全部三级负荷（X1、X2）；
       35 kV 侧转供（BC35、BCH、进线开关）不改变主变台数，不联切。联切按无条件动作建模，失负荷是上限。
       【v5】是否配联切由本转换器按方案静态判断（transfer_check）：剩余一台主变带全部 10 kV 负荷的全年同时最大视在功率
       S_peak = max_t |Σ(P + jQ)|（负荷按各自功率因数计无功，不计电容器补偿和主变自身损耗，偏保守）取 base、stress
       两个场景的大者，S_peak ≤ limits.loading_max_pct % × S_rT（剩余主变额定容量，两侧取小）则不配联切，否则联切全部
       三级负荷，并复核联切后的 S_peak。备自投联切是设计配置，不随场景变，所以两个场景取同一结论。母联常闭的方案
       （S5～S8，BC10 正常合位，不经备自投合闸）不判、不配。结论写入 provenance.json transferCheck。
    3. 短路：变流器按电流源，k 取 tr4 限流倍数区间上限（与 tr4 θ_max 一致）。最小方式按 tr4 θ_min：
       光伏不在线、储能只有黑启动机组在线，所以 converterMinK 黑启动储能取 PCS 限流倍数区间下限，其余储能和光伏取 0；
       线路短路终温 70 °C（R 修正 1.2，与 tr4 θ_min 的 r_temp 一致）。
       【v5】计入电动机反馈：按 tr4 mgflow/sc.py，每段一台等值异步电动机挂在 10 kV 负荷母线（L1、L2），
       P_rM = load.motor_mw_per_section（并网方案 2.5 MW，纯离网方案 1.0 MW），I_LR/I_rM、R/X、cosφ、η 取 base.json motor；
       U_rM 取母线标称电压 10.5 kV（与 tr4 一致；电动机铭牌若为 10 kV，Z_M 小 9.3 %、反馈大约 10 %）。
       电动机计入所在段 F 点负荷内，loading_percent = 0（潮流不取功率，功率由 F 点负荷元件承担），只进 IEC 60909-0
       最大方式短路（perunit、pandapower 都只在最大方式计电动机）；绑定 elements.motors 按所属负荷组（LOAD_F1、LOAD_F2）
       投退：F 点切除时该段电动机退出。
    4. 【v9】纯离网方案的 case.json 写整改方案 remedy.plans（A、B，wf/remedy.py --plan），参数取保护处置扫描
       cases/tr4-typical/remedy/summary.json（remedy_scan.py；没有该文件时不写方案）：
       A：V-2 逐个换带方向的负序过流 I-2，I-2 无解处停用 V-2 由 V-1 覆盖；10 kV 消弧线圈并联中电阻（故障时短时投入）；
       B：V-2 无解处停用 V-2，由 V-1 与差动覆盖；10 kV 改小电阻接地；
       两方案共用：主变高压侧低电压元件并取低压侧 PT、35 kV 联络线零序过流按接地点投退（两回联络线汇于同一母线时）、
       母差下限超上限时把最大 CT 改小一档（多变比 CT 抽头，按扫描给出的上限除以 1.2 取标准变比）。
       全部措施只改 binding shortCircuit.faultStudy，remedy 走保护快速路径。
适用范围：tr4 两段镜像模板的并网方案（S1、S3、S5、S7），全年并网或全年孤网；【v4】纯离网方案（S2、S4、S6、S8），
全年孤网。不含柴发（base.json diesel.enabled=false）。纯离网方案按“差动 + 电压型”配保护，tr4 没有线路过流Ⅲ段定值，
workflow 的过流灵敏度校核对它们不适用（只比较短路电流）。
【v5】tr4 数据边界：S7（P_rM 2.5 MW）、S8（1.0 MW）的电动机额定功率大于所在段 F 点峰值负荷（2.0、0.8 MW），
tr4 把这部分 F 点恒阻抗负荷置零（mgflow/sc.py max(p − P_rM, 0)）；本转换器照 tr4 取值，短路偏大（对开断校核偏保守），
provenance.json motors[].exceedsFPeak 标出。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

SOURCE_REPO = "BMGBMZZZZZ/cases"
SOURCE_BRANCH = "claude/serene-franklin-cyl51a"
SOURCE_PATH = "projects/tr4-typical"
TIE_RATED_KA = 1.25   # tr4 mgflow/qsts.py：母联、进线间隔额定电流 1250 A
RESTORE_HOLD_MIN = 10  # 复电前恢复条件保持时间（fsm-mg restoreHoldMin）；tr4 没有复电延时，取值为假设
SOC_SHED_MARGIN = 0.01  # 孤网 soc.shed = soc_min + 0.01（fsm-mg 要求 soc.shed 严格高于放电下限）
SOC_BS_MARGIN = 0.005   # 纯离网 soc.bs = soc_min + 0.005（fsm-mg 要求 off_grid 项目 soc_min < SOC_bs < soc.shed），假设
RESERVE_HOURS = 4       # 孤网一二级负荷储能备用时长，h（2026-12 用户决定：门槛按留够一二级负荷 4 h）
F_STAGE = 3             # 二级及以上负荷（F 点）的切除级别；fsm-mg 只有 1～3 级，三级负荷（X 点）按段占 1、2 级


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def short_key(prefix: str, obj) -> str:
    return f"{prefix}-" + hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def git_head(p: Path) -> str | None:
    try:
        return subprocess.run(["git", "-C", str(p), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def parse_steps(text: str | None) -> dict:
    out = {}
    for part in (text or "").split(","):
        if part.strip():
            k, v = part.split("=")
            out[k.strip()] = int(v)
    return out


def tr4_modules(src: Path):
    sys.path.insert(0, str(src))
    from mgflow import energy as EN  # noqa: E402
    from mgflow import model as M  # noqa: E402
    from mgflow import modes as MD  # noqa: E402

    return M, EN, MD


def pick_modes(m, MD, grid: bool = True) -> dict:
    """tr4 编号的 G01 / I01（各 regime 第一个“正常”方式），去掉接地开关。纯离网方案只有 I01。"""
    legal, _ = MD.enumerate_modes(m)
    out = {}
    for x in legal:
        if x["id"] in ("G01", "I01"):
            out[x["id"]] = {"switches": {k: int(v) for k, v in x["switches"].items() if not k.startswith("GS")},
                            "category": x["category"],
                            "grounds": [k for k, v in x["switches"].items() if k.startswith("GS") and v]}
    need = "G01" if grid else "I01"
    if need not in out:
        raise SystemExit(f"该方案没有 {need} 方式")
    return out


# ---------------------------------------------------------------- network
def build_network(M, m, cfg: dict, g01: dict, cap_steps: dict):
    """g01：网络开关的基准状态（并网方案取 G01，纯离网方案取 I01）。"""
    import pandapower as pp

    grid = bool(cfg.get("grid_connected", True))
    net = M.to_pandapower(m, {**g01, **{g["sw"]: 1 for g in m.grounds}}, "grid" if grid else "island")
    del net["_idx"]
    # 方式开关：tr4 用 in_service 表示可投切支路，workflow 用 pandapower switch
    for b in m.branches:
        if b.get("sw") is None:
            continue
        closed = bool(g01.get(b["sw"], 1))
        if b["kind"] == "line":
            i = int(net.line.index[net.line.name == b["id"]][0])
            net.line.at[i, "in_service"] = True
            bus = int(net.line.at[i, "from_bus"])
            pp.create_switch(net, bus, i, et="l", closed=closed, type="CB", name=b["sw"])
        else:
            i = int(net.trafo.index[net.trafo.name == b["id"]][0])
            net.trafo.at[i, "in_service"] = True
            bus = int(net.trafo.at[i, "lv_bus"])
            pp.create_switch(net, bus, i, et="t", closed=closed, type="CB", name=b["sw"])
    # 并网点：外网母线 GRID + 进线开关 PCC（零阻抗，tr4 把外网直接挂在站端母线）。
    # 纯离网方案没有并网点；tr4 孤网的 GFM_REF（站端母线上的 ext_grid）也去掉，workflow 按储能参考源建 V/f 参考
    net.ext_grid.drop(net.ext_grid.index, inplace=True)
    if grid:
        s1 = int(net.bus.index[net.bus.name == m.sbus[1]][0])
        vn = float(net.bus.at[s1, "vn_kv"])
        gb = pp.create_bus(net, vn_kv=vn, name="GRID")
        g = cfg["grid"]
        pp.create_ext_grid(net, gb, vm_pu=cfg["station"]["vref_grid_pu"], name="GRID",
                           s_sc_max_mva=g["sk_max_mva"], s_sc_min_mva=g["sk_min_mva"], rx_max=g["rx"], rx_min=g["rx"])
        pp.create_switch(net, gb, s1, et="b", closed=True, type="CB", name="PCC")
    # 母联与进线间隔的额定电流：tr4 在 mgflow/qsts.py 里对母联、进线（IN1）统一按 1250 A 校核
    for name in [t[0] for t in m.ties] + (["PCC"] if grid else []):
        net.switch.loc[net.switch.name == name, "in_ka"] = TIE_RATED_KA
    # 变流器：全功率变流器按电流源；k 取限流倍数区间上限（tr4 θ_max）
    k_pv = M.interval(cfg["pv_inverter"]["k_limit"])[1]
    k_ess = M.interval(cfg["pcs"]["k_limit"])[1]
    for s in m.sources:
        if s["kind"] not in ("pv", "ess"):
            continue
        i = int(net.sgen.index[net.sgen.name == s["id"]][0])
        net.sgen.at[i, "type"] = s["kind"].upper()
        net.sgen.at[i, "generator_type"] = "current_source"
        net.sgen.at[i, "current_source"] = True
        net.sgen.at[i, "k"] = k_pv if s["kind"] == "pv" else k_ess
    # 短路终温：R(θe) = [1 + 0.004(θe − 20)]·R20 = 1.2·R20（tr4 θ_min 的 r_temp）
    net.line["endtemp_degree"] = 20.0 + (1.2 - 1.0) / 0.004
    for c in m.caps:
        i = int(net.shunt.index[net.shunt.name == c["id"]][0])
        net.shunt.at[i, "step"] = int(cap_steps.get(c["id"], 0))
    # 【v8】零序数据（不对称故障，决定 1(a)）。线路 r0、x0、c0 取 tr4 base.json sequence 的基准比值（tr4 mgflow/sc.py
    # 同式：z0 = r·r0/r1 + j·x·x0/x1，c0 = c·c0/c1，π 型）；各样本的比值在 binding shortCircuit.faultStudy.samples 里另给。
    # 主变：铭牌 YNd11，高压侧星点按 tr4 transformer.hv_neutral_grounded（false：不接地，零序不通，按 Yd）；
    # 零序阻抗取正序值（只在星点接地时用到）
    sq = cfg["sequence"]
    r0r1, x0x1, c0c1 = (float(M_val(sq[k])) for k in ("line_r0_over_r1", "line_x0_over_x1", "line_c0_over_c1"))
    net.line["r0_ohm_per_km"] = net.line["r_ohm_per_km"] * r0r1
    net.line["x0_ohm_per_km"] = net.line["x_ohm_per_km"] * x0x1
    net.line["c0_nf_per_km"] = net.line["c_nf_per_km"] * c0c1
    if len(net.trafo):
        net.trafo["vector_group"] = "YNd" if cfg["transformer"]["hv_neutral_grounded"] else "Yd"
        net.trafo["vk0_percent"] = net.trafo["vk_percent"]
        net.trafo["vkr0_percent"] = net.trafo["vkr_percent"]
        net.trafo["mag0_percent"] = 100.0
        net.trafo["mag0_rx"] = 0.0
        net.trafo["si0_hv_partial"] = 0.5
    # 【v5】电动机：每段一台等值异步电动机挂在 10 kV 负荷母线（tr4 mgflow/sc.py 同位置、同参数），只进最大方式短路。
    # loading_percent = 0：潮流不取功率（功率由 F 点负荷元件承担）
    for mo in motor_specs(m, cfg):
        bus = int(net.bus.index[net.bus.name == mo["bus"]][0])
        pp.create_motor(net, bus, pn_mech_mw=mo["pnMechMW"], cos_phi=mo["cosPhi"], efficiency_percent=mo["effPct"],
                        loading_percent=0.0, name=mo["id"], lrc_pu=mo["lrcPu"], rx=mo["rx"], vn_kv=mo["vnKv"],
                        cos_phi_n=mo["cosPhi"], efficiency_n_percent=mo["effPct"], scaling=1.0)
    return net


def motor_specs(m, cfg: dict) -> list[dict]:
    """【v5】tr4 的等值电动机：每段一台，挂在该段 10 kV 负荷母线（m.lbus），计入该段 F 点负荷内。

    返回参数与手算：S_rM = P_rM/(η·cosφ)，Z_M = U_rM²/(I_LR/I_rM · S_rM)，最大方式母线三相短路时的
    反馈 I″_kM = c·U_n/(√3·Z_M)（c = 1.1，U_n 取母线标称电压；IEC 60909-0:2016 异步电动机阻抗式，条款号未逐条核对）。"""
    mo = cfg["motor"]
    p = float(cfg["load"].get("motor_mw_per_section") or 0.0)
    if p <= 0:
        return []
    lrc, rx, cos, eff = (float(M_val(mo[k])) for k in ("lrc", "rx", "cos_phi", "eff"))
    out = []
    for sec, lb in sorted(m.lbus.items()):
        vn = float(m.buses[lb])
        f_load = [ld for ld in m.loads if ld["bus"][0] == "F" and int(ld["section"]) == int(sec)]
        if len(f_load) != 1:
            raise SystemExit(f"第 {sec} 段没有唯一的 F 点负荷，电动机无法归属负荷组")
        f_peak = float(cfg["load_mw_per_section"]) * float(f_load[0]["share"])
        srm = p / (eff * cos)
        z = vn * vn / (lrc * srm)
        out.append({"id": f"M{sec}", "bus": lb, "loadId": f"LOAD_{f_load[0]['bus']}", "section": int(sec),
                    "pnMechMW": p, "vnKv": vn, "lrcPu": lrc, "rx": rx, "cosPhi": cos, "effPct": eff * 100.0,
                    "srMVA": round(srm, 6), "zOhm": round(z, 6), "ikssContribKA": round(1.1 * vn / (math.sqrt(3) * z), 6),
                    "fPeakMW": round(f_peak, 6), "exceedsFPeak": p > f_peak + 1e-9})
    return out


# ---------------------------------------------------------------- load groups
def feeder_groups(m) -> list[dict]:
    """每个负荷元件（每段的 F、X 馈线各一个）单独成一个 fsm-mg 负荷组，按馈线开关减载。

    切除级别：X 点（三级）按段号占 1、2 级，F 点（二级及以上）同为 3 级；fsm-mg 只有 1～3 级（另有 never），
    所以 F 两段同级、一起切。切除从低级开始、复电从高级开始，与 tr4“先切 X、再切 F”的顺序一致。"""
    out = []
    for ld in m.loads:
        cls = ld["bus"][0]
        if cls not in ("F", "X"):
            raise SystemExit(f"负荷 {ld['id']} 不在 F、X 母线上，本转换器只处理 tr4 两段镜像模板")
        stage = F_STAGE if cls == "F" else int(ld["section"])
        if stage not in (1, 2, 3) or (cls == "X" and stage >= F_STAGE):
            raise SystemExit(f"负荷 {ld['id']} 的段号 {ld['section']} 超出 fsm-mg 的切负荷级别（X 点只能占 1、2 级）")
        out.append({"id": f"LOAD_{ld['bus']}", "element": ld["id"], "bus": ld["bus"], "cls": cls, "section": ld["section"],
                    "share": float(ld["share"]), "pf": float(ld["pf"]), "stage": stage})
    return sorted(out, key=lambda g: (g["stage"], g["id"]))


# ---------------------------------------------------------------- profiles
def profiles(M, EN, cfg: dict, scenario: str, groups: list[dict]):
    shapes = M.load_shapes()
    sc = EN.SCENARIOS[scenario]
    sec = cfg["load_mw_per_section"] * shapes["load_pu"].to_numpy()   # 每段负荷（两段相同，tr4 energy 同式）
    pv = cfg["pv_mw"] * shapes[sc["pv_shape"]].to_numpy()
    rows = [{**{g["id"]: float(sec[t] * g["share"]) for g in groups}, "PV": float(pv[t])} for t in range(len(shapes))]
    mods = []
    if sc["load_factor"] != 1.0:
        mods.append({"id": f"{scenario}-load", "startHour": 0, "endHour": len(shapes),
                     "factors": {g["id"]: sc["load_factor"] for g in groups}})
    for k, (a, b) in enumerate(sc["cloudy_weeks"], 1):
        mods.append({"id": f"{scenario}-cloudy-{k}", "startHour": a, "endHour": b, "factors": {"PV": sc["cloudy_factor"]}})
    return rows, mods


# ---------------------------------------------------------------- binding
def protection_rows(src: Path, sid: str, m, mode: str = "G01") -> list[dict]:
    """tr4 07_settings.csv 里各馈线、集电线、35 kV 线路过流Ⅲ段的定值，取 ``mode`` 所在保护区的那一行。

    校核点取本线末端母线，``branch`` 给出本线，workflow 按本线流过的电流校核。tr4 判该保护区无解（无推荐值）时
    取躲负荷电流的下限 lo 作动作值，让 workflow 在同一约束下复核，并在 basis 中注明。"""
    f = src / "results" / sid / "07_settings.csv"
    if not f.exists():
        return []
    lines = {b["id"].removeprefix("C_"): b for b in m.branches if b["kind"] == "line"}
    out = []
    with open(f, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if r["function"] != "过流Ⅲ段" or r["relay"] not in lines or mode not in r["modes"].split("、"):
                continue
            rec = r["recommended"].strip()
            pick = float(rec) if rec else float(r["lo"])
            how = "推荐定值" if rec else f"无推荐值（tr4 判{r['status']}，无解方式 {r['infeasible_modes']}），取躲负荷电流下限 lo"
            br = lines[r["relay"]]
            out.append({"id": f"{r['relay']}-OC3", "faultBus": br["t"], "branch": f"line:{br['id']}", "pickupA": pick,
                        "kSenMin": 1.5,
                        "basis": f"tr4 results/{sid}/07_settings.csv 保护区 {r['zone']}（{r['modes']}）{r['bay']} 过流Ⅲ段{how}；"
                                 f"灵敏系数门槛 1.5 取 tr4 base.json protection.k_sen_main（行业惯例，DL/T 584-2017 条款未逐条核对）"})
    return out


# 【v6】热稳定校核的故障持续时间 T_k（决定 2(a)）
PHASE_BACKUP_CLS = ("并网进线", "35 kV 联络线路", "主变压器", "主变低压侧", "光伏集电线路", "储能集电线路", "10 kV 馈线", "母联分段")
T_BREAK_S = 0.1


def _phase_backup(fn: str) -> bool:
    """相间故障的后备元件：过流各段、复压过流的电流元件、充电/过流；纯离网方案 tr4 不配相间过流，后备为电压型
    （低电压、负序过压，函数名带“电压型后备”）。零序过流（接地故障）和过负荷（信号）不算。"""
    return ("过流" in fn and "零序" not in fn and "过负荷" not in fn) or "电压型后备" in fn


def clearing_times(src: Path, sid: str, m, t_break: float = T_BREAK_S) -> dict:
    """各母线热稳定校核的故障持续时间 T_k = 后备保护动作时间 + ``t_break``。

    后备保护动作时间按母线电压等级取 tr4 ``results/<sid>/07_settings.csv`` 里相间故障后备元件（``_phase_backup``：
    并网方案为过流Ⅲ段等相间过流，纯离网方案为低电压、负序过压等电压型后备）的最长动作时间，各运行方式（保护区）一并取最大；只计进线、联络线、主变、集电线、馈线和母联的保护（``PHASE_BACKUP_CLS``），
    电容器、SVG、接地变的过流只保护本设备，不清除母线故障，不计。主变高压侧过流同时计入其低压侧电压等级，
    作低压母线故障的后备。``t_break`` 是保护装置固有动作时间与断路器全分闸时间之和，假设值。

    依据：DL/T 5222 对电器取“后备保护动作时间加相应断路器的开断时间”（版本与条款号未核对）。按电压等级取最长时间
    对热效应 Q = I_th²·T_k 偏保守；但 T_k ≤ T_kr 时 IEC 60865-1 的判据 I_th ≤ I_thr 中 m 随 T_k 增大而减小，
    T_k 取长了 I_th 略偏小（κ≈1.8 时 0.7 s 与 2.2 s 相差约 2%）。"""
    from mgflow import sc as SC  # noqa: E402  （tr4_modules 已把 tr4 目录放进 sys.path）

    f = src / "results" / sid / "07_settings.csv"
    if not f.exists():
        return {}
    rp = {r["id"]: r for r in SC.relay_points(m)}
    best: dict[float, tuple[float, str]] = {}
    with open(f, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            x = rp.get(r["relay"])
            if x is None or x["cls"] not in PHASE_BACKUP_CLS or not _phase_backup(r["function"]) or not r["t_s"].strip():
                continue
            t = float(r["t_s"])
            levels = {float(x["kv"])}
            if x["cls"] == "主变压器" and x.get("end") in m.buses:
                levels.add(float(m.buses[x["end"]]))
            for kv in levels:
                if kv not in best or t > best[kv][0]:
                    best[kv] = (t, f"{r['bay']} {r['function']} {t:g} s")
    out = {}
    for b, kv in m.buses.items():
        if float(kv) not in best:
            continue
        t, how = best[float(kv)]
        out[b] = {"tkS": round(t + t_break, 6), "backupS": t, "breakS": t_break,
                  "basis": f"T_k = 后备保护 {t:g} s + 固有动作与全分闸 {t_break:g} s（假设，待设备资料）。后备保护取 {kv:g} kV 级相间"
                           f"故障后备元件最长时间：{how}（tr4 results/{sid}/07_settings.csv，各方式取最大）。DL/T 5222 对电器取后备"
                           f"保护动作时间加断路器开断时间（版本、条款号未核对）"}
    return out


def build_binding(cfg: dict, m, modes: dict, sid: str, prot: list[dict], groups: list[dict],
                  transfer: dict | None = None, motors: list[dict] | None = None,
                  clearing: dict | None = None, fault_study: dict | None = None) -> dict:
    grid = bool(cfg.get("grid_connected", True))
    island_buses = list(m.buses)
    base = "G01" if grid else "I01"
    sw_ids = list(modes[base]["switches"])
    pv = [s for s in m.sources if s["kind"] == "pv"]
    ess = [s for s in m.sources if s["kind"] == "ess"]
    bs = [s["id"] for s in ess if s.get("blackstart")] or [ess[0]["id"]]
    kmin_ess = M_interval(cfg["pcs"]["k_limit"])[0]
    sources = [{"id": s["id"], "kind": "pv", "bus": s["bus"], "element": {"table": "sgen", "name": s["id"]},
                "capacityMW": s["sn"], "pf": {"cosPhi": 1.0}} for s in pv]
    sources += [{"id": s["id"], "kind": "ess", "bus": s["bus"], "element": {"table": "sgen", "name": s["id"]},
                 "gridForming": bool(cfg["pcs"]["gfm"]), "pf": {"cosPhi": 1.0}} for s in ess]
    # 每条馈线一个负荷组，单路供电：失去馈线即失去该组
    loads = [{"id": g["id"], "cosPhi": g["pf"], "elements": [{"table": "load", "name": g["element"], "share": 1.0}],
              "onElementLoss": "shed"} for g in groups]
    # 备自投联切：连接两段负荷母线的母联（10 kV 分段）合上时联切全部三级负荷。GB 50059-2011：一台主变停运时，
    # 其余主变满足全部一、二级负荷（条款号未核对）。35 kV 侧转供不改变主变台数，不联切。
    # 【v5】只在 transfer_check 判定剩余主变带不了全部 10 kV 负荷的母联上配（决定 1(a)）
    x_groups = [g["id"] for g in groups if g["cls"] == "X"]
    shed_ties = [t for t, d in ((transfer or {}).get("ties") or {}).items() if d["decision"] == "intertrip"]
    motor_rows = [{"id": mo["id"], "loadId": mo["loadId"], "element": {"table": "motor", "name": mo["id"]},
                   "modelKey": short_key("mot", {k: mo[k] for k in ("pnMechMW", "vnKv", "lrcPu", "rx", "cosPhi", "effPct")}),
                   "basis": f"tr4 mgflow/sc.py 等值电动机：第 {mo['section']} 段 {mo['pnMechMW']:g} MW，计入 {mo['loadId']}，"
                            f"只进最大方式短路"} for mo in (motors or [])]
    kv_hi = max(m.buses.values())
    lim = cfg["limits"]
    eq = cfg["equipment"]
    i01 = modes.get("I01")
    topo_modes, by_fsm = {}, {}
    if grid:
        topo_modes["G01"] = {k: bool(v) for k, v in modes["G01"]["switches"].items()}
        by_fsm["G"] = "G01"
    if i01:
        topo_modes["I01"] = {k: bool(v) for k, v in i01["switches"].items()}
        by_fsm |= {"I": "I01", "B": "I01"}
    pcc = [{"id": "PCC", "switches": ["PCC"], "extGrid": "GRID",
            "skLabel": f"{m.buses[m.sbus[1]]:g} kV 系统 S″k max {cfg['grid']['sk_max_mva']:g} / "
                       f"min {cfg['grid']['sk_min_mva']:g} MVA，R/X {cfg['grid']['rx']:g}"}] if grid else []
    return {
        "schema": "network-binding.v1",
        "islandId": f"TR4-{sid}",
        "network": {"file": "network.json", "format": "pandapower-json", "dataClass": "design"},
        "islandBuses": island_buses,
        "elements": {
            "pcc": pcc,   # 纯离网方案为空
            "switches": [{"id": s, "switch": s} for s in sw_ids],
            "sources": sources,
            "loads": loads,
            "motors": motor_rows,
        },
        "aggregates": {
            "ESS": {"members": [s["id"] for s in ess], "shares": [1.0 / len(ess)] * len(ess), "reference": bs[0]},
            "PV": {"members": [s["id"] for s in pv], "shares": [1.0 / len(pv)] * len(pv)},
        },
        "topology": {
            "modes": topo_modes, "byFsmMode": by_fsm,
            # tr4 mgflow/modes.py n1_table：元件退出后允许合一台母联或线路开关（kind 为 tie、line，按开关表顺序），
            # 随主元件退出的串联空充元件一并断开
            "autoTransfer": {"close": [x["id"] for x in m.switches if x["kind"] in ("tie", "line")],
                             "isolateIdle": True, "reconnectSources": True,
                             "description": "按 tr4 n1_table 的后继方式规则：合一台母联或线路开关，空充元件随之退出"},
        },
        "modeProfiles": {k: {"protectionProfile": f"PROT-{'GRID' if k == 'G' else 'ISLAND'}",
                             "groundingPoints": modes[v]["grounds"]} for k, v in by_fsm.items()},
        "referenceVoltagePu": cfg["station"]["vref_grid_pu" if grid else "vref_island_pu"],
        "loadsAsElements": True,
        "limits": {
            "voltagePu": [{"vnKvMin": 0.1, "vnKvMax": kv_hi * 1.2, "min": lim["v_min_pu"], "max": lim["v_max_pu"],
                           "basis": f"tr4 schemes/base.json limits：{lim['basis']}"}],
            "loadingPct": {"line": lim["loading_max_pct"], "trafo": lim["loading_max_pct"],
                           "source": lim["loading_max_pct"], "switch": lim["loading_max_pct"]},
        },
        "representativePoints": ["maxLoad", "minLoad", "maxImport", "maxExport", "maxRenewable", "maxStorageCharge"],
        "shortCircuit": {
            "cases": ["max", "min"],
            "lvTolPercent": 10,
            # 【v6】结果表 ithKA 的 T_k 取各母线故障持续时间的最大值；v5 及以前误取了额定短时耐受时间 T_kr（thermal_s）。
            # 设备热稳定校核按各母线自己的 clearingS 另算（wf/solve.py thermal_at_clearing）
            "tkS": max((c["tkS"] for c in (clearing or {}).values()), default=eq["thermal_s"]),
            # tr4 sc.theta_anchor("min")：pv_on=False，ess_units 只取黑启动机组（mgflow/sc.py）
            "converterMinK": {**{s["id"]: 0.0 for s in pv}, **{s["id"]: kmin_ess if s["id"] in bs else 0.0 for s in ess}},
            # 【v6】峰值耐受（关合）和短时耐受（决定 2(a)）。开关柜 31.5 kA/3 s 即额定短时耐受电流 31.5 kA、持续 3 s
            "equipment": [{"bus": b, "ratingKA": eq["breaker_ka"], "peakKA": eq["peak_ka"],
                           **({"thermalKA": eq["breaker_ka"], "thermalS": eq["thermal_s"], "clearingS": clearing[b]["tkS"],
                               "clearingBasis": clearing[b]["basis"]} if b in (clearing or {}) else {}),
                           "basis": f"tr4 schemes/base.json equipment：{eq['basis']}"} for b in island_buses],
            "protection": prot,
            # 【v8】不对称故障的保护复核（纯离网方案；决定 1(a)）
            **({"faultStudy": fault_study} if fault_study else {}),
        },
        "islandGridFormingAsPV": False,
        **({"contingencyResponse": {"shedOnTransfer": {t: x_groups for t in shed_ties}}} if shed_ties else {}),
    }


# ---------------------------------------------------------------- 【v8】不对称故障的保护复核（决定 1(a)）
# tr4 mgflow/protection.py windows_for_mode 的保护功能：保护类别 → (功能号, 函数名)。纯离网方案按“差动 + 电压型”
# 配保护（protection.philosophy = diff_voltage），线路、主变、母联配低电压和负序过压后备；接地故障按零序量
ASYM_LINE_CLS = {"35 kV 联络线路": "L35", "10 kV 馈线": "F", "光伏集电线路": "C", "储能集电线路": "C", "母联分段": "B"}
ZERO_OC = {"L35": "L35-7", "F": "F-5", "C": "C-5"}
I2_UNB_FRAC = 0.10      # 【v9】正常不平衡负序电流 / I_L.max（假设）
I2_MIN_CT_FRAC = 0.10   # 【v9】装置负序电流最小整定 / CT 一次额定（假设）
REMEDY_SUMMARY = Path(__file__).resolve().parent / "remedy" / "summary.json"   # 【v9】remedy_scan.py 的输出
CT_SERIES_A = (100, 150, 200, 300, 400, 600, 800, 1000, 1200, 1250, 1500, 1600, 2000, 2500, 3000, 4000)  # 常用一次额定
CT_DOWN_MARGIN = 1.2    # 【v9】母差 CT 改小：取不大于（扫描给出的最大允许 CT / 1.2）的标准变比（裕度为假设）


def _converter_model(s: dict, th: dict, cfg: dict, sources: list[dict]) -> dict | None:
    """tr4 mgflow/sc.py SeqNet 的变流器（第二层）：光伏跟网、储能构网；负序电流上限为限流值的一半，正序让出裕度。"""
    ess_all = [x for x in sources if x["kind"] == "ess"]
    ess_on = ess_all if th["ess_units"] == "all" else ([x for x in ess_all if x.get("blackstart")] or ess_all[:1])
    if s["kind"] == "pv":
        if not th["pv_on"]:
            return None
        pvi = cfg["pv_inverter"]
        neg = {"admittance": [float(pvi["y2_pu"]), 0.0], "share": 0.5} if th["neg"] == "y2" else None
        return {"model": "gridFollowing", "limit": th["k_pv"], "gain": th["k_q"], "threshold": pvi["v_lvrt_pu"],
                "active": 1.0, "negative": neg}
    if s not in ess_on:
        return None
    if not cfg["pcs"]["gfm"]:
        raise SystemExit("跟网型储能变流器（pcs.gfm = false）本转换器未转换")
    xv = float(cfg["pcs"]["xv_pu"])
    neg = {"admittance": [0.0, -1.0 / xv], "share": 0.5} if th.get("neg_pcs", th["neg"]) == "y2" else None
    return {"model": "gridForming", "impedance": [0.0, xv], "limit": th["k_pcs"], "negative": neg}


def fault_samples(SC, cfg: dict, m, groups: list[dict]) -> list[dict]:
    """tr4 sc.theta_samples 的第二层样本（base、max、min 两个锚点及其逐个翻转），写成 workflow 的显式参数集。"""
    out = []
    for th in SC.theta_samples(cfg):
        if th["r_temp"] not in (1.0, 1.2):
            raise SystemExit(f"样本 {th['name']} 的线路电阻温度系数 {th['r_temp']} 不是 1.0 或 1.2（70 °C）")
        if th["dg"]:
            raise SystemExit("样本含柴发，本转换器未转换")
        mo_mw = float(cfg["load"]["motor_mw_per_section"]) if th["motors"] else 0.0
        loads = {}
        for g in groups:
            p = float(cfg["load_mw_per_section"]) * g["share"] * th["load_frac"]
            loads[g["id"]] = max(p - mo_mw, 0.0) if g["bus"].startswith("F") else p
        grounding = {}
        for gnd in m.grounds:
            if gnd["kind"] == "ngr":
                grounding[gnd["id"]] = {"rOhm": th["ngr_r"], "x0Ohm": th["x0zig"]}
            else:
                grounding[gnd["id"]] = {"detuning": th["coil_v"], "damping": cfg["grounding"]["coil10"]["damping"]}
        out.append({
            "name": th["name"], "c": th["c"], "lineTemperature": "min" if th["r_temp"] > 1.0 else "max",
            "lines": {"r0OverR1": th["r0r1"], "x0OverX1": th["x0x1"], "c0OverC1": th["c0c1"]},
            "loadsMW": loads, "motors": bool(th["motors"]),
            "converters": {s["id"]: _converter_model(s, th, cfg, m.sources) for s in m.sources if s["kind"] in ("pv", "ess")},
            "grounding": grounding,
            "earthCapacitanceNf": {b: th["c_extra_nf"] for b in m.buses if b.startswith("L")},
        })
    return out


def ilmax_by_branch(src: Path, sid: str) -> dict[str, float]:
    """tr4 results/<方案>/03_ilmax.csv：各支路最大负荷电流（含 N-1 转移，``i_lmax_incl_n1_a``），各方式取最大。"""
    f = src / "results" / sid / "03_ilmax.csv"
    out: dict[str, float] = {}
    if not f.exists():
        return out
    with open(f, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            v = r.get("i_lmax_incl_n1_a")
            if v not in (None, ""):
                out[r["branch"]] = max(out.get(r["branch"], 0.0), float(v))
    return out


def fault_relays(SC, m, cfg: dict, ilmax: dict[str, float] | None = None) -> list[dict]:
    """tr4 sc.relay_points 的保护安装处，按 windows_for_mode 给出本轮复核的不对称故障功能。

    【v9】有量测支路的保护另写 ``iLmaxA``（tr4 03_ilmax.csv，负序过流 I-2 的正常不平衡下限用）。"""
    dv = cfg["protection"].get("philosophy") == "diff_voltage"
    lines = {b["id"] for b in m.branches if b["kind"] == "line"}
    trafos = {b["id"] for b in m.branches if b["kind"] == "trafo"}
    ties = {t[0] for t in m.ties}
    out = []
    for r in SC.relay_points(m):
        meas = r["meas"]
        if meas[0] == "source":
            continue  # 并网进线、柴发：纯离网方案没有
        rec = {"id": r["id"], "bay": r["bay"], "cls": r["cls"], "bus": r["bus"], "end": r.get("end"), "ctA": r["ct"],
               "branch": None, "functions": []}
        if meas[0] == "branch":
            bid, side = meas[1], meas[2]
            if bid in lines:
                rec["branch"] = f"line:{bid}:{'from' if side == 'f' else 'to'}"
            elif bid in trafos:
                rec["branch"] = f"trafo:{bid}:{'hv' if side == 'f' else 'lv'}"
            elif bid in ties:
                rec["branch"] = f"switch:{bid}"
            else:
                raise SystemExit(f"保护 {r['id']} 的量测支路 {bid} 不在网络中")
            if ilmax and bid in ilmax:
                rec["iLmaxA"] = ilmax[bid]
        pre = ASYM_LINE_CLS.get(r["cls"])
        if pre:
            rec["functions"] = (["V-1", "V-2"] if dv else []) + ([ZERO_OC[pre]] if pre in ZERO_OC else []) + (
                ["F-6"] if pre == "F" else [])
        elif r["cls"] == "主变压器":
            rec["functions"] = ["V-1", "V-2"] if dv else []
        elif r["cls"] == "接地变兼站用变":
            rec["functions"] = ["GS-3"] if r["ground"] == "ngr" else ["GS-4"]
            rec["ground"] = r["id"]
        out.append(rec)
    return out


def fault_study_spec(cfg: dict, m, groups: list[dict], src: Path | None = None, sid: str | None = None) -> dict:
    """binding shortCircuit.faultStudy：不对称故障的保护复核（wf/faults.py）。

    求解器 perunit.fault_study（各电源在自身内电势后，变流器按控制与限流，含负序、零序网络、对地电容与消弧线圈），
    口径与 tr4 mgflow/sc.py SeqNet 第二层相同（2026-12 逐样本对拍：三序电压最大差 2e-5 p.u.，tr4 收敛容差 1e-5）。"""
    from mgflow import sc as SC  # noqa: E402  （tr4_modules 已把 tr4 目录放进 sys.path）

    P = cfg["protection"]
    relays = fault_relays(SC, m, cfg, ilmax_by_branch(src, sid) if src is not None and sid else None)
    bus_diff = []
    if P.get("philosophy") == "diff_voltage":
        for b in m.buses:
            if b[0] in "SHLF":
                ids = [r["id"] for r in relays if r["branch"] and (r["bus"] == b or r["end"] == b)]
                if ids:
                    bus_diff.append({"bus": b, "relays": ids})
    return {
        "solver": "perunit.fault_study",
        "basis": "tr4 mgflow/sc.py 第二层（非线性）样本与 mgflow/protection.py windows_for_mode 的公式；参数区间端点取样，"
                 "缺厂家资料的变流器负序特性按“抑制”“导纳”两种取样，结果是区间；"
                 "另按光伏逆变器、储能变流器两组的负序选项做正交扫描（negativeSweep），给出各组合下的窗口。",
        "grounding": [{"id": g["id"], "bus": g["bus"], "kind": g["kind"]} for g in m.grounds],
        "groundingRule": "每个电气相连片（不经变压器）每种接地方式恰投一处：方式的 groundingPoints 优先，其次按本表顺序"
                         "（tr4 mgflow/modes.py R4、R5）",
        "relays": relays,
        "busDifferential": bus_diff,
        "factors": {"u2BlockPu": P["u2_block_pu"], "kSen47": P["k_sen_47"], "kRel0": P["k_rel_0"], "kSen0": P["k_sen_0"],
                    "u0BlockPu": P["u0_59n_pu"], "kSen59N": 1.5, "kSen87": P["k_sen_87"],
                    "diffPickupCtFrac": P["diff_pickup_ct_frac"], "kSen27": P["k_sen_27"],
                    "uMinOperatePu": P["u_min_operate_pu"], "kRel27": P["k_rel_27"], "kRelGs3": 1.1, "kSenGs3": 2.0,
                    # 【v9】负序过流 I-2（V-2 的替代，tr4 无此功能）：系数是 workflow 的假设
                    "kRel46": P["k_rel_0"], "kSen46": P["k_sen_47"], "i2UnbFrac": I2_UNB_FRAC, "i2MinCtFrac": I2_MIN_CT_FRAC,
                    "basisI2": f"负序过流 I-2 是 v9 处置方案（V-2 的替代），tr4 无此功能：可靠系数取零序过流的 {P['k_rel_0']:g}、"
                               f"灵敏系数取负序过压的 {P['k_sen_47']:g}；正常不平衡负序电流取 {I2_UNB_FRAC:g}×I_L.max（假设，"
                               f"GB/T 15543-2008 只限电压不平衡，负荷电流不平衡度无统一限值，须按实测确认）；装置负序电流最小整定取 "
                               f"{I2_MIN_CT_FRAC:g}×CT 一次额定（假设，常见装置 0.05～0.1 I_n，未核对）。均待整定人员确认。",
                    "basis": f"tr4 schemes/base.json protection 与 mgflow/protection.py（F-6、GS-4 的 1.5，GS-3 的 1.1、2 为"
                             f"代码内常数）：{P['basis']}"
                             "【注】引文“0.2×CT 一次额定与 1.5×电容电流的大者”是 tr4 纵联差动（F-7、L35-1、C-6）的取法，"
                             "workflow 不复核纵联差动；母线差动 BUS-1 按 tr4 mgflow/protection.py 只取 0.2×母线上最大 CT 一次额定。"},
        "samples": fault_samples(SC, cfg, m, groups),
        "negativeSweep": negative_sweep(cfg, m),
    }


def remedy_plans(fs: dict | None, net, summary: dict | None, scheme: str) -> dict | None:
    """【v9】case.json remedy.plans：纯离网方案保护整定无解项的两个整改方案（wf/remedy.py --plan A|B）。

    输入：fs 绑定 shortCircuit.faultStudy；net 网络（取接地点母线电压）；summary 保护处置扫描
    （remedy/summary.json：design 给中电阻、小电阻参数，cases[<方案>-base].bus1 给母差允许的最大 CT）。
    输出：{"A": {title, note, measures}, "B": {...}}；措施的 targets 写到越限键（protection.window|保护|功能），
    没有对应越限时闭环跳过。全部修改都在 shortCircuit.faultStudy 下（保护快速路径）。
    假设：I-2 的系数见 factors.basisI2；中电阻、小电阻的接地变零序电抗与扫描相同；CT 改小只看母差下限，
    不复核 CT 准确限值系数（多变比 CT 低抽头的拐点电压按匝数比例下降，须厂家确认）。"""
    if fs is None or summary is None:
        return None
    des = summary["design"]
    res = summary["cases"].get(f"{scheme}-base") or {}
    W, P = "protection.window", "shortCircuit.faultStudy"
    relays = fs["relays"]
    rel = {r["id"]: r for r in relays}

    def path(rid: str, field: str) -> str:
        return f"{P}.relays[id={rid}].{field}"

    def kv(bus: str) -> float:
        return float(net.bus.vn_kv[net.bus.name == bus].iloc[0])

    # 两方案共用（控制类）：主变高压侧低电压元件并取低压侧 PT；联络线零序过流按接地点投退
    common = [{"id": f"LVPT-{r['id']}", "tier": 1,
               "title": f"{r['id']} 低电压元件 V-1 并取低压侧 {r['end']} 母线 PT（“或”逻辑，二次接线）",
               "targets": [f"{W}|{r['id']}|V-1"],
               "changes": [{"file": "binding", "path": path(r["id"], "vtBuses"), "value": [r["end"]]}]}
              for r in relays if r["cls"] == "主变压器" and "V-1" in r["functions"] and r.get("end")]
    ends: dict[str, int] = {}
    for r in relays:
        if "L35-7" in r["functions"]:
            ends[r.get("end")] = ends.get(r.get("end"), 0) + 1
    ngr_at = {g["bus"]: g["id"] for g in fs["grounding"] if g["kind"] == "ngr"}
    for r in relays:
        if "L35-7" in r["functions"] and ends.get(r.get("end"), 0) > 1 and r["bus"] in ngr_at:
            g = ngr_at[r["bus"]]
            common.append({"id": f"GATE-{r['id']}", "tier": 1,
                           "title": f"{r['id']} 零序过流 L35-7 按接地点投退：本侧 {g} 投入才投（两回联络线汇于 {r['end']}，"
                                    f"接地点在另一侧时零序电流经环路反向流过本线；定值区随接地点切换）",
                           "targets": [f"{W}|{r['id']}|L35-7"],
                           "changes": [{"file": "binding", "path": path(r["id"], "activeWithGrounds"), "value": {"L35-7": [g]}}]})
    # 母差下限 0.2 × 最大 CT 超过上限：最大 CT 改小（一次设备：多变比 CT 抽头，须设计确认）
    ct_new: dict[str, tuple[float, list[str]]] = {}
    for b in res.get("bus1") or []:
        if b.get("status") != "infeasible" or not b.get("maxCtA"):
            continue
        cap = b["maxCtA"] / CT_DOWN_MARGIN
        for rid, ct in (b.get("cts") or {}).items():
            if ct > cap:
                std = max((c for c in CT_SERIES_A if c <= cap), default=None)
                if std is None or std < float(rel[rid].get("iLmaxA") or 0.0):
                    print(f"[remedy] {rid}：母差要求 CT ≤ {cap:.0f} A，低于最大负荷电流或标准变比，不生成 CT 措施")
                    continue
                prev = ct_new.get(rid)
                ct_new[rid] = (min(std, prev[0]) if prev else std, (prev[1] if prev else []) + [f"BUS_{b['bus']}"])
    ct_meas = [{"id": f"CT-{rid}", "tier": 3,
                "title": f"{rid} CT 一次额定 {rel[rid]['ctA']:g} → {std:g} A（多变比 CT 低抽头），母差下限 0.2 × 最大 CT 降到上限以内",
                "targets": [f"{W}|{x}|BUS-1" for x in buses],
                "changes": [{"file": "binding", "path": path(rid, "ctA"), "value": std}]}
               for rid, (std, buses) in ct_new.items()]
    # 10 kV 谐振接地片的零序窗口
    coils = [g for g in fs["grounding"] if g["kind"] == "coil" and kv(g["bus"]) < 20]
    zero10 = [f"{W}|{r['id']}|{f}" for r in relays for f in r["functions"]
              if f in ("F-5", "C-5", "F-6", "GS-4") and kv(r["bus"]) < 20]
    v2 = [r for r in relays if "V-2" in r["functions"]]

    plan_a = [dict(m) for m in common]
    for r in v2:
        if r.get("iLmaxA") is None:
            continue
        plan_a.append({"id": f"I2-{r['id']}", "tier": 1,
                       "title": f"{r['id']} 负序过压 V-2 换带方向的负序过流 I-2",
                       "targets": [f"{W}|{r['id']}|V-2"],
                       "changes": [{"file": "binding", "path": path(r["id"], "functions"),
                                    "value": [f if f != "V-2" else "I-2" for f in r["functions"]]},
                                   {"file": "binding", "path": path(r["id"], "directional"), "value": ["I-2"]}]})
    for r in v2:        # I-2 无解（被否决）的保护：退回停用 V-2；I-2 已采纳的，V-2 越限已消除，闭环跳过
        plan_a.append({"id": f"NOV2-{r['id']}", "tier": 1,
                       "title": f"{r['id']} 停用 V-2，由 V-1 与差动覆盖（I-2 无解时的退路）",
                       "targets": [f"{W}|{r['id']}|V-2"],
                       "changes": [{"file": "binding", "path": path(r["id"], "functions"),
                                    "value": [f for f in r["functions"] if f != "V-2"]}]})
    ir = (des.get("coilR") or {}).get("iRA")
    if coils and ir:
        plan_a.append({"id": "COIL-R", "tier": 3,
                       "title": f"10 kV 消弧线圈并联中电阻，单相接地后短时投入（I_R = {ir:g} A，R = {des['coilR']['rOhm']:.0f} Ω）",
                       "targets": zero10,
                       "changes": [{"file": "binding", "path": f"{P}.grounding",
                                    "append": {"id": f"{g['id']}R", "bus": g["bus"], "kind": "ngr", "withGround": g["id"],
                                               "params": {"rOhm": 1000.0 * kv(g["bus"]) / math.sqrt(3.0) / ir,
                                                          "x0Ohm": des["coilR"]["x0Ohm"]}}} for g in coils]})
    plan_a += [dict(m) for m in ct_meas]

    plan_b = [dict(m) for m in common]
    for r in v2:        # 只在 V-2 无解的保护上停用（有解的保留，闭环跳过）
        plan_b.append({"id": f"NOV2-{r['id']}", "tier": 1, "title": f"{r['id']} 停用 V-2，两相故障由 V-1（低电压）与差动覆盖",
                       "targets": [f"{W}|{r['id']}|V-2"],
                       "changes": [{"file": "binding", "path": path(r["id"], "functions"),
                                    "value": [f for f in r["functions"] if f != "V-2"]}]})
    lowr = des.get("lowR") or {}
    if coils and lowr.get("iNA"):
        ch = []
        for g in coils:
            ch += [{"file": "binding", "path": f"{P}.grounding[id={g['id']}].kind", "value": "ngr"},
                   {"file": "binding", "path": f"{P}.grounding[id={g['id']}].params",
                    "value": {"rOhm": 1000.0 * kv(g["bus"]) / math.sqrt(3.0) / lowr["iNA"], "x0Ohm": lowr["x0Ohm"]}}]
            ch += [{"file": "binding", "path": path(r["id"], "functions"), "value": ["GS-3"]}
                   for r in relays if r.get("ground") == g["id"]]
        plan_b.append({"id": "LOW-R", "tier": 3,
                       "title": f"10 kV 消弧线圈改小电阻接地（I_N = {lowr['iNA']:g} A），接地变保护改中性点零序过流 GS-3",
                       "targets": zero10, "changes": ch})
    plan_b += [dict(m) for m in ct_meas]
    src = "cases/tr4-typical/remedy/summary.json（remedy_scan.py）"
    return {
        "A": {"title": "方案 A：负序过流 I-2（带方向）替代 V-2 + 10 kV 消弧线圈并联中电阻",
              "note": f"I-2 系数为假设（binding factors.basisI2）；中电阻电流取 {src} design.coilR；"
                      "I-2 无解的保护退回停用 V-2（由 V-1 覆盖）", "measures": plan_a},
        "B": {"title": "方案 B：停用无解的 V-2（V-1 + 差动覆盖）+ 10 kV 小电阻接地",
              "note": f"小电阻中性点电流取 {src} design.lowR；煤矿井下供电的接地方式另有规定，改小电阻接地须先确认适用性",
              "measures": plan_b},
    }


def negative_sweep(cfg: dict, m) -> list[dict]:
    """变流器负序特性的正交扫描（无厂家资料，决定 1(a)）：光伏逆变器、储能变流器各一组。

    选项取 tr4 方案的 ``neg_seq.options``（suppressed → 抑制；y2 → 导纳：光伏 y2_pu 实数导纳，储能为虚拟电抗 1/xv），
    负序电流上限为限流值的一半（同 tr4 SeqNet）。``required`` 是方案对采购的要求（tr4 纯离网方案：储能 PCS 负序导纳必需）；
    不满足要求的组合照算，只用来说明该要求的作用。"""
    name = {"suppressed": "suppressed", "y2": "admittance"}
    pvi, pcs = cfg["pv_inverter"], cfg["pcs"]
    out = []
    for gid, text, kind, ns, adm in (
            ("PV", "光伏逆变器", "pv", pvi.get("neg_seq") or {"value": "suppressed", "options": ["suppressed", "y2"]},
             [float(pvi["y2_pu"]), 0.0]),
            ("ESS", "储能变流器", "ess", pcs["neg_seq"], [0.0, -1.0 / float(pcs["xv_pu"])])):
        ids = [s["id"] for s in m.sources if s["kind"] == kind]
        if not ids:
            continue
        opts = ns.get("options") or [ns["value"]]
        out.append({"id": gid, "name": text, "sources": ids,
                    "options": {name[o]: (None if o == "suppressed" else {"admittance": adm, "share": 0.5}) for o in opts},
                    "required": name[ns["required"]] if ns.get("required") else None, "default": name[ns["value"]]})
    return out


def M_interval(x):
    if isinstance(x, dict) and "interval" in x:
        return tuple(x["interval"])
    v = x["value"] if isinstance(x, dict) else x
    return (v, v)


def M_val(x):
    return x["value"] if isinstance(x, dict) else x


# ---------------------------------------------------------------- 【v5】备自投联切的静态判断（决定 1(a)）
def _hourly_mw(rows: list[dict], mods: list[dict], gid: str) -> list[float]:
    out = [float(r[gid]) for r in rows]
    for md in mods:
        f = (md.get("factors") or {}).get(gid)
        if f is None:
            continue
        for t in range(int(md["startHour"]), min(int(md["endHour"]), len(out))):
            out[t] *= float(f)
    return out


def _coincident_peak(scen: dict, groups: list[dict], keep: set[str]) -> dict:
    """各场景全年同时最大视在功率 max_t |Σ_g P_g·(1 + j·tanφ_g)|，只计 ``keep`` 中的负荷组。"""
    best = None
    for name, (rows, mods) in scen.items():
        p = q = None
        for g in groups:
            if g["id"] not in keep:
                continue
            h = _hourly_mw(rows, mods, g["id"])
            tan = math.tan(math.acos(g["pf"]))
            p = h if p is None else [a + b for a, b in zip(p, h)]
            q = [x * tan for x in h] if q is None else [a + b * tan for a, b in zip(q, h)]
        s = [math.hypot(a, b) for a, b in zip(p, q)]
        t = max(range(len(s)), key=s.__getitem__)
        row = {"scenario": name, "hour": t, "sMVA": round(s[t], 4), "pMW": round(p[t], 4), "qMvar": round(q[t], 4)}
        if best is None or row["sMVA"] > best["sMVA"]:
            best = row
    return best


def transfer_check(cfg: dict, m, modes: dict, groups: list[dict], scen: dict) -> dict:
    """连接两段 10 kV 负荷母线的母联：备自投合上后剩余一台主变能否带全部 10 kV 负荷（决定 1(a)）。

    scen：{场景名: (profiles 行, modifiers)}，取各场景同时最大的大者。母联常闭则不经备自投合闸，不判；
    母联一侧没有主变（电源直接接在 10 kV）时无法按主变容量判断，保守配联切。"""
    grid = bool(cfg.get("grid_connected", True))
    base = modes["G01" if grid else "I01"]["switches"]
    lim = float(cfg["limits"]["loading_max_pct"])
    kv_load = {m.buses[g["bus"]] for g in groups}
    trafos = [b for b in m.branches if b["kind"] != "line"]
    all_ids = {g["id"] for g in groups}
    keep_ids = {g["id"] for g in groups if g["cls"] != "X"}
    s_all = _coincident_peak(scen, groups, all_ids)
    s_keep = _coincident_peak(scen, groups, keep_ids)
    ties = {}
    for t, a, b in m.ties:
        if not (m.buses[a] == m.buses[b] and m.buses[a] in kv_load):
            continue
        if base.get(t, 0):
            ties[t] = {"decision": "not_applicable", "normallyClosed": True,
                       "reason": f"{t} 在 {'G01' if grid else 'I01'} 正常合位，不经备自投合闸"}
            continue
        side = {x: sum(float(tr["sn"]) for tr in trafos if tr["t"] == x) for x in (a, b)}
        if min(side.values()) <= 0:
            ties[t] = {"decision": "intertrip", "normallyClosed": False, "sides": side,
                       "reason": "母联一侧没有主变，无法按剩余主变容量判断，保守配联切"}
            continue
        s_rt = min(side.values())
        cap = lim / 100.0 * s_rt
        need = s_all["sMVA"] > cap
        row = {"decision": "intertrip" if need else "no_intertrip", "normallyClosed": False,
               "remainingTrafoMVA": s_rt, "sides": side, "loadingLimitPct": lim,
               "peakAll": s_all, "loadingAllPct": round(100 * s_all["sMVA"] / s_rt, 1)}
        if need:
            row["peakKept"] = s_keep
            row["loadingKeptPct"] = round(100 * s_keep["sMVA"] / s_rt, 1)
            row["residualOverload"] = s_keep["sMVA"] > cap
        row["reason"] = (f"剩余主变 {s_rt:g} MVA 带全部 10 kV 负荷 {row['loadingAllPct']} %"
                         + (f" > {lim:g} %，联切三级负荷后 {row['loadingKeptPct']} %" if need else f" ≤ {lim:g} %，不联切"))
        ties[t] = row
    return {"criterion": "max_t |Σ(P+jQ)| ≤ loading_max_pct × S_rT（剩余主变，两侧取小）；场景取大者；"
                         "不计电容器补偿、主变损耗",
            "scenarios": sorted(scen), "ties": ties}


# ---------------------------------------------------------------- dispatch
def build_dispatch(cfg: dict, sid: str, scenario: str, mods: list[dict], groups: list[dict], regime: str = "grid") -> dict:
    """el-banlance-mg v0.2 的调度算例（dispatch-case.v1）。

    regime="grid"：全年并网，对应 tr4 01_energy 的 grid/<场景>。购电上限为硬约束：先放到孤岛备用 SOC 再购电，
    达上限时动用备用 SOC（放到 soc_min），仍不够按级整组切负荷；fsm-mg 的 config.pcc 按同一上限自查。
    regime="island"：从孤网起算、全年孤网，对应 island/<场景>。储能作参考源，并网点开关分位（纯离网方案没有并网点）。
    【v4】孤网给一二级负荷留 RESERVE_HOURS 小时的储能备用，复电可从主步内开始（el-banlance-mg v0.3）。
    """
    pcs, g = cfg["pcs"], cfg["grid"]
    e = float(cfg["ess_mwh"])
    p = float(cfg["ess_mw"])
    island = regime == "island"
    off_grid = not cfg.get("grid_connected", True)
    prof = {"file": "profiles.csv"}
    if mods:
        prof["modifiers"] = mods
    shed_soc = round(pcs["soc_min"] + SOC_SHED_MARGIN, 6) if island else pcs["soc_island_reserve"]
    config = {
        "reference": {"kind": "ess", "id": "ESS"} if island else {"kind": "grid", "id": "PCC"},
        "pccSwitchId": "PCC",
        "switches": [{"id": "PCC", "closed": not island}],
        "sources": [{"id": "ESS", "kind": "ess", "online": True}, {"id": "PV", "kind": "pv", "online": True}],
        "storage": [{"id": "ESS", "baseMWh": e, "energyMWh": pcs["soc_init"] * e, "minMWh": pcs["soc_min"] * e,
                     "maxMWh": pcs["soc_max"] * e, "chargeEfficiency": pcs["eff_charge"],
                     "dischargeEfficiency": pcs["eff_discharge"], "chargeMaxMW": p, "dischargeMaxMW": p}],
        "soc": {"ids": ["ESS"], "bs": round(pcs["soc_min"] + SOC_BS_MARGIN, 6) if off_grid else None, "shed": shed_soc,
                "start": None, "delta": 0.01},
        "units": [],
        # tr4：先切 X 点（三级），再切 F 点（二级及以上）；按馈线成组：X1 1 级、X2 2 级、F1 与 F2 3 级
        "loads": [{"id": g["id"], "stage": g["stage"], "served": True, "restoreHoldMin": RESTORE_HOLD_MIN} for g in groups],
        "autoShedPermitted": True,
        "restMs": 300000,
    }
    if not island:
        config["pcc"] = {"maxImportMW": g["import_cap_mw"], "maxExportMW": g["export_cap_mw"]}
    if off_grid:   # 没有并网点：fsm-mg 不接受指向不存在开关的 pccSwitchId
        config.pop("pccSwitchId")
        config["switches"] = []
    shed = {}
    if island:
        shed = {"restoreWithinStep": True,
                "reserve": {"protect": [x["id"] for x in groups if x["cls"] == "F"], "hours": RESERVE_HOURS, "basis": "peak"}}
    name = cfg.get("name", "")
    title = (f"tr4-typical {sid}（{name}）{'纯离网' if off_grid else '全年孤网'} {scenario}：储能作参考源，"
             f"给一二级负荷留 {RESERVE_HOURS} h 备用，放到备用点先切三级负荷，放到 soc.shed 再切一二级负荷" if island
             else f"tr4-typical {sid}（{name}）全年并网 {scenario}：自发自用、不上网；购电达上限先动用备用 SOC，再按级切负荷")
    return {
        "schema": "dispatch-case.v1",
        "id": case_id(sid, scenario, regime, off_grid),
        "title": title,
        "dataClass": "project",
        "horizon": {"hours": 8760, "stepMin": 60},
        "profiles": prof,
        "fsm": {
            "islandId": f"TR4-{sid}",
            "init": {"projectType": "off_grid" if off_grid else "grid_tied", "initialMode": "I" if island else "G",
                     "approved": True},
            "config": config,
        },
        "policy": {
            "storage": {"chargeHours": [], "dischargeHours": [[0, 24]], "gridReserveSoc": pcs["soc_island_reserve"]},
            "pcc": {} if island else {"maxImportMW": g["import_cap_mw"], "maxExportMW": g["export_cap_mw"],
                                      "importLimit": "hard"},
            **({"shed": shed} if shed else {}),
            "island": {"resyncDelayMin": 0.5, "minGapMin": 120},
        },
        "outages": [],
    }


def case_id(sid: str, scenario: str, regime: str, off_grid: bool = False) -> str:
    """并网方案的全年孤网带 -island-；纯离网方案只有孤网，不加。"""
    return f"tr4-{sid}-island-{scenario}" if regime == "island" and not off_grid else f"tr4-{sid}-{scenario}"


def build_case(cfg: dict, sid: str, scenario: str, kss: float, regime: str = "grid") -> dict:
    off_grid = not cfg.get("grid_connected", True)
    kind = "纯离网" if off_grid else f"全年{'孤网' if regime == 'island' else '并网'}"
    return {
        "schema": "case.v1",
        "id": case_id(sid, scenario, regime, off_grid),
        "title": f"tr4-typical {sid}（{cfg.get('name', '')}）{kind} {scenario}：与 tr4 入库结果对拍",
        "dataClass": "design",
        "scenario": {"dispatchCase": "dispatch-case.json"},
        "binding": "binding.json",
        "solver": {"engine": "perunit", "crossCheck": "pandapower"},
        "feedback": True,
        "balance": {"resolutionMin": 60},
        "qsts": {"enabled": True},
        "n1": {"enabled": True, "sample": "screen", "topK": 24, "selfStartFactor": kss},
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--scheme", required=True)
    ap.add_argument("--scenario", default="base", choices=["base", "stress"])
    ap.add_argument("--cap-steps", default="")
    ap.add_argument("--regime", default=None, choices=["grid", "island"])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--t-break", type=float, default=T_BREAK_S,
                    help="热稳定校核 T_k 中保护固有动作时间与断路器全分闸时间之和，s（假设，默认 %(default)s）")
    a = ap.parse_args(argv)
    src = a.source.resolve()
    M, EN, MD = tr4_modules(src)
    import pandapower as pp

    cfg = M.load_scheme(a.scheme)
    grid = bool(cfg.get("grid_connected", True))
    if a.regime is None:
        a.regime = "grid" if grid else "island"
    if not grid and a.regime != "island":
        raise SystemExit(f"{a.scheme} 是纯离网方案，只能 --regime island")
    if a.regime == "island" and cfg["diesel"]["enabled"]:
        raise SystemExit(f"{a.scheme} 的柴发已投（diesel.enabled）：孤网的柴发本转换器未转换")
    m = M.build(cfg)
    modes = pick_modes(m, MD, grid)
    steps = parse_steps(a.cap_steps)
    unknown = set(steps) - {c["id"] for c in m.caps}
    if unknown:
        raise SystemExit(f"--cap-steps 中的电容器不存在：{sorted(unknown)}")
    out = a.out
    out.mkdir(parents=True, exist_ok=True)
    net = build_network(M, m, cfg, modes["G01" if grid else "I01"]["switches"], steps)
    pp.to_json(net, str(out / "network.json"))
    groups = feeder_groups(m)
    rows, mods = profiles(M, EN, cfg, a.scenario, groups)
    with open(out / "profiles.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[g["id"] for g in groups] + ["PV"])
        w.writeheader()
        for r in rows:
            w.writerow({k: repr(v) for k, v in r.items()})
    prot = protection_rows(src, a.scheme, m, "G01" if grid else "I01")
    # 【v5】备自投联切按方案静态判断：两个场景都算，取大者（设计配置不随场景变）
    scen = {sc: profiles(M, EN, cfg, sc, groups) for sc in EN.SCENARIOS}
    transfer = transfer_check(cfg, m, modes, groups, scen)
    motors = motor_specs(m, cfg)
    clearing = clearing_times(src, a.scheme, m, a.t_break)
    fs = None if grid else fault_study_spec(cfg, m, groups, src, a.scheme)
    binding = build_binding(cfg, m, modes, a.scheme, prot, groups, transfer, motors, clearing, fs)
    dispatch = build_dispatch(cfg, a.scheme, a.scenario, mods, groups, a.regime)
    kss = float(M.val(cfg["motor"]["kss"]))
    case = build_case(cfg, a.scheme, a.scenario, kss, a.regime)
    summary = json.loads(REMEDY_SUMMARY.read_text(encoding="utf-8")) if (fs is not None and REMEDY_SUMMARY.is_file()) else None
    plans = remedy_plans(fs, net, summary, a.scheme)
    if plans:
        case["remedy"] = {"plans": plans}
    for name, obj in (("binding.json", binding), ("dispatch-case.json", dispatch), ("case.json", case)):
        (out / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    inputs = [src / "schemes" / "base.json", src / "schemes" / f"{a.scheme}.json",
              src / "profiles" / "tr4_shapes_8760.csv"]
    for f in ("07_settings.csv", "03_ilmax.csv"):
        if (src / "results" / a.scheme / f).exists():
            inputs.append(src / "results" / a.scheme / f)
    for f in ("model.py", "energy.py", "modes.py", "sc.py", "protection.py"):
        inputs.append(src / "mgflow" / f)
    prov = {
        "source": {"repo": SOURCE_REPO, "branch": SOURCE_BRANCH, "path": SOURCE_PATH, "commit": git_head(src)},
        "scheme": a.scheme, "scenario": a.scenario, "regime": a.regime, "offGrid": not grid, "capSteps": steps,
        "modes": {k: {"switches": v["switches"], "grounds": v["grounds"], "category": v["category"]}
                  for k, v in modes.items()},
        "inputs": {str(p.relative_to(src)): sha256(p) for p in inputs},
        "generator": "cases/tr4-typical/build_case.py",
        "transferCheck": transfer,
        "motors": motors,
        "clearingTimes": clearing,
        "tBreakS": a.t_break,
        **({"remedySummary": {"path": str(REMEDY_SUMMARY.relative_to(Path(__file__).resolve().parents[2])),
                              "sha256": sha256(REMEDY_SUMMARY)}} if plans else {}),
    }
    (out / "provenance.json").write_text(json.dumps(prov, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(out), "buses": len(net.bus), "switches": list(net.switch.name),
                      "modes": {k: v["switches"] for k, v in modes.items()}, "protection": len(prot),
                      "transfer": {t: d["reason"] for t, d in transfer["ties"].items()},
                      "motors": [(mo["id"], mo["bus"], mo["pnMechMW"], mo["ikssContribKA"]) for mo in motors]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

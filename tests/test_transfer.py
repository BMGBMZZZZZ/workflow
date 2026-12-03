"""N-1 转供（备自投、母联转供）：自动搜索与 tr4 后继方式逐个对照、转供后过载、母联电流、联切与声明式转供。

期望值取自 tr4（BMGBMZZZZZ/cases@db74192 projects/tr4-typical/results/<方案>/02_n1.csv 与 02_modes.csv 的 G01 行），
直接写在这里，测试不依赖 tr4 检出。潮流用 pandapower，不依赖 perunit。
"""

import copy
import json
import math

import pytest

from conftest import ROOT

CASES = ROOT / "cases" / "tr4-typical"
SQ3 = math.sqrt(3)

# tr4 G01 的开关类 N-1：后继方式的开关位置（开关顺序同 binding.elements.switches）；None = 失去单岛供电
TR4_G01 = {
    "S1": {"line:TL1": "G09", "line:TL2": "G05", "trafo:T1": "G09", "trafo:T2": "G05", "tie:BC35": "G03"},
    "S3": {"line:TL1": "G09", "line:TL2": "G07", "trafo:T1": "G31", "trafo:T2": "G23", "tie:BC35": "G03"},
    "S5": {"line:TL1": "G09", "line:TL2": "G05", "trafo:T1": None, "tie:BC10": None},
    "S7": {"tie:BC10": None},
}
TR4_MODES = {
    "S1": {"G03": "1011111", "G05": "1110101", "G09": "1101011"},
    "S3": {"G03": "10111110", "G07": "11101110", "G09": "11011110", "G23": "11100101", "G31": "11010011"},
    "S5": {"G05": "111011", "G09": "110111"},
}
TR4_CLOSE = {("S1", c): "BC10" for c in TR4_G01["S1"]} | {
    ("S3", "line:TL1"): "BCH", ("S3", "line:TL2"): "BCH", ("S3", "tie:BC35"): "BCH",
    ("S3", "trafo:T1"): "BC10", ("S3", "trafo:T2"): "BC10", ("S5", "line:TL1"): "BC35", ("S5", "line:TL2"): "BC35"}


NO_INTERTRIP = {"shedOnTransfer": []}   # 去掉算例里配置的备自投联切，看转供本身的后果


def bound(scheme: str, **patch):
    from wf import binding

    b = binding.load(CASES / f"{scheme}-base" / "binding.json")
    if patch:
        b = copy.copy(b)
        b.binding = copy.deepcopy(b.binding)
        for k, v in patch.items():
            b.binding[k] = v if not isinstance(v, dict) else {**b.binding.get(k, {}), **v}
    return b


def interval(t=0, F=20.0, X=16.0, pv=0.0, ess=0.0):
    """tr4 两段镜像模板的一个并网区间：F 点、X 点负荷在两段均分，每条馈线一个负荷组。"""
    a = {"mode": "G", "reference": {"kind": "grid", "id": "PCC"}, "switches": [{"id": "PCC", "closed": True}],
         "sources": [{"id": "ESS", "kind": "ess", "online": True}, {"id": "PV", "kind": "pv", "online": True}],
         "units": [], "loads": [], "outages": {}}
    return {"startMin": t, "endMin": t + 60, "mode": "G", "actual": a,
            "loads": [{"id": f"LOAD_{c}{k}", "servedMW": v / 2} for c, v in (("F", F), ("X", X)) for k in (1, 2)],
            "renewableMW": {"PV": pv}, "storage": [{"id": "ESS", "acMW": ess}], "gridMW": F + X - pv - ess}


def n1(b, intervals=None, **cfg):
    from wf import contingency
    from wf.topology import Mapper

    return contingency.run(b, {"intervals": intervals or [interval()]}, Mapper(b), engine="pandapower",
                           config={"sample": "all", "classes": ["branch", "tie"]} | cfg)


def by(rep, ctg, mode="G01"):
    return next(o for o in rep["outcomes"] if o["topologyMode"] == mode and o["contingency"] == ctg)


@pytest.mark.parametrize("scheme", ["S1", "S3", "S5", "S7"])
def test_auto_transfer_reproduces_tr4_successor_modes(scheme):
    """自动搜索得到的转供后开关位置与 tr4 的后继方式逐位一致；tr4 判失去供电的，workflow 也不转供并报失负荷。
    S3 的 T1 退出：候选顺序里 BCH 在 BC10 之前，但合 BCH 恢复不了 L1，所以选 BC10，并断开空充的 TL1（G31）。
    算例按 GB 50059 配置了 10 kV 分段备自投联切三级负荷：合 BC10 的转供失去 X1、X2（共 16 MW），其余转供不切。"""
    b = bound(scheme)
    rep = n1(b)
    ids = [s["id"] for s in b.binding["elements"]["switches"]]
    for ctg, succ in TR4_G01[scheme].items():
        o = by(rep, ctg)
        if succ is None:
            assert o["transferAction"] is None and o["lostLoadMaxMW"] > 0, ctg
            continue
        bits = "".join("1" if o["transferSwitches"][k] else "0" for k in ids)
        assert bits == TR4_MODES[scheme][succ], (ctg, bits)
        assert o["transferAction"]["by"] == "auto" and o["transferAction"]["close"] == [TR4_CLOSE[(scheme, ctg)]]
        if TR4_CLOSE[(scheme, ctg)] == "BC10":
            assert o["shedGroups"] == ["LOAD_X1", "LOAD_X2"] and o["lostLoadMaxMW"] == pytest.approx(16.0), ctg
        else:
            assert o["shedGroups"] == [] and o["lostLoadMaxMW"] == 0, ctg


def test_post_transfer_overload_is_found_and_hand_checked():
    """S1：两台 25 MVA 主变各带一段，T2 退出合 BC10 后 T1 带全站 36 MW。
    手算：Q = 20·tan(acos0.95) + 16·tan(acos0.9) − 2 × 3 Mvar·U² + 主变无功损耗 ≈ 14.3 − 5.6 + 4.6 ≈ 13.3 Mvar，
    P ≈ 36 + 损耗约 1 MW → S ≈ 39.3 MVA，I_hv ≈ 39.3 / (√3 × 35) = 0.648 kA，额定 25/(√3 × 35) = 0.412 kA → 约 157%。"""
    o = by(n1(bound("S1", contingencyResponse=NO_INTERTRIP)), "trafo:T2")
    assert o["status"] == "violations" and o["worstLoadingElement"] == "trafo:T1"
    assert o["worstLoadingPct"] == pytest.approx(157.0, abs=4.0)
    assert o["branchMaxKA"]["trafo:T1:hv"]["kA"] == pytest.approx(0.648, rel=0.03)
    # 转供动作期间失电的是 2 段：F、X 各一半
    assert o["interruptedLoadMaxMW"] == pytest.approx(18.0)
    # 不转供时（没有 autoTransfer）2 段负荷失去，T1 不过载
    b = bound("S1", contingencyResponse=NO_INTERTRIP)
    b.binding["topology"].pop("autoTransfer")
    o = by(n1(b), "trafo:T2")
    assert o["transferAction"] is None and o["lostLoadMaxMW"] == pytest.approx(18.0) and o["status"] == "ok"


def test_tie_current_matches_an_impedance_switch():
    """母联电流按一侧母线组功率求和得到；与 pandapower 把开关当小阻抗算出的 res_switch 电流对照。"""
    import pandapower as pp

    from wf import contingency
    from wf.solve import run_pf, switch_currents
    from wf.topology import Mapper

    b = bound("S1", contingencyResponse=NO_INTERTRIP)
    m = Mapper(b)
    iv = interval()
    from wf import sections

    pt = m.point({"actual": iv["actual"], "mode": "G", "timeMin": 0, "injections": sections.injections(iv)})
    ctg = next(c for c in contingency.contingencies(b) if c["id"] == "trafo:T2")
    pl = contingency._plan(b, m, pt, ctg, None, b.binding["limits"])
    contingency._inject(b, pl, pt["injections"])
    assert run_pf(pl.net, "pandapower")["converged"]
    kcl = switch_currents(pl.net, pl.sw_index)
    # 手算：2 段 18 MW，Q = 10·0.3287 + 8·0.4843 − 3·U² ≈ 4.4 Mvar → |S| ≈ 18.6 MVA，U ≈ 0.96 → 1.07 kA
    assert kcl["switch:BC10"] == pytest.approx(1.07, rel=0.03)
    net = copy.deepcopy(pl.net)
    i = int(net.switch.index[net.switch.name == "BC10"][0])
    net.switch.at[i, "z_ohm"] = 1e-4
    pp.runpp(net, init="dc")
    assert net.res_switch.at[i, "i_ka"] == pytest.approx(kcl["switch:BC10"], rel=1e-4)


def test_tie_rating_is_checked_after_transfer():
    b = bound("S1", contingencyResponse=NO_INTERTRIP)
    b.net = copy.deepcopy(b.net)
    b.net.switch.loc[b.net.switch.name == "BC10", "in_ka"] = 0.8
    rep = n1(b)
    o = by(rep, "line:TL1")
    v = [x for x in rep["violations"] if x["element"] == "switch:BC10"]
    assert v and v[0]["worst"] == pytest.approx(100 * 1.099 / 0.8, rel=0.02)
    assert o["transferAction"]["close"] == ["BC10"]


def test_shed_on_transfer_keeps_the_remaining_transformer_within_rating():
    """算例配置的 10 kV 分段备自投联切三级负荷（X1、X2 共 16 MW）：T1 只带 F 负荷 20 MW
    → 约 20/0.95/25 ≈ 84%（另加损耗，减去电容补偿）。"""
    b = bound("S1")
    assert b.binding["contingencyResponse"] == {"shedOnTransfer": {"BC10": ["LOAD_X1", "LOAD_X2"]}}
    o = by(n1(b), "trafo:T2")
    assert o["status"] == "ok" and o["shedGroups"] == ["LOAD_X1", "LOAD_X2"]
    assert o["lostLoadMaxMW"] == pytest.approx(16.0)
    assert o["interruptedLoadMaxMW"] == pytest.approx(10.0)   # 2 段的 F 负荷在转供期间短时失电
    assert o["worstLoadingElement"] == "trafo:T1" and 75 < o["worstLoadingPct"] < 92


def test_shed_on_transfer_by_switch():
    """联切挂在备自投装置（合上的开关）上：S3 合 35 kV 母联 BCH 的转供不切负荷，合 10 kV 分段 BC10 的才切。
    S3 两台 12.5 MVA：T1 退出后 T2 只带 F 负荷 10 MW → 约 10/0.95/12.5 ≈ 84%。数组写法仍是任何转供都切。"""
    iv = [interval(F=10.0, X=8.0)]
    rep = n1(bound("S3"), iv)
    for ctg in ("line:TL1", "line:TL2", "tie:BC35"):
        o = by(rep, ctg)
        assert o["transferAction"]["close"] == ["BCH"] and o["shedGroups"] == [] and o["lostLoadMaxMW"] == 0, ctg
    o = by(rep, "trafo:T1")
    assert o["transferAction"]["close"] == ["BC10"] and o["shedGroups"] == ["LOAD_X1", "LOAD_X2"]
    assert o["lostLoadMaxMW"] == pytest.approx(8.0) and o["status"] == "ok"
    assert o["worstLoadingElement"] == "trafo:T2" and 75 < o["worstLoadingPct"] < 95
    # 不联切时 T2 带全部 18 MW：约 150%
    assert by(n1(bound("S3", contingencyResponse=NO_INTERTRIP), iv), "trafo:T1")["worstLoadingPct"] > 140
    # 数组写法：任何转供都联切
    o = by(n1(bound("S3", contingencyResponse={"shedOnTransfer": ["LOAD_X1"]}), iv), "line:TL1")
    assert o["shedGroups"] == ["LOAD_X1"] and o["lostLoadMaxMW"] == pytest.approx(4.0)


def test_declared_transfer_overrides_the_search():
    """声明式转供按事故号给动作：不做空充元件隔离（T1 仍合，从低压侧反充 H1）。"""
    b = bound("S1")
    b.binding["topology"]["transfers"] = {"G01": {"line:TL1": {"close": ["BC10"]}}}
    o = by(n1(b), "line:TL1")
    assert o["transferAction"] == {"by": "declared", "close": ["BC10"], "open": []}
    assert o["transferSwitches"]["T1"] and not o["transferSwitches"]["TL1"]
    assert by(n1(b), "trafo:T1")["transferAction"]["by"] == "auto"


def test_transfer_declarations_are_validated(tmp_path):
    from wf import binding

    src = json.loads((CASES / "S1-base" / "binding.json").read_text(encoding="utf-8"))
    bad = [
        (("topology", "transfers"), {"G01": {"line:NOPE": "G01"}}, "NOPE"),
        (("topology", "transfers"), {"G01": {"tie:BC35": {"close": ["XX"]}}}, "XX"),
        (("topology", "transfers"), {"G01": {"tie:BC35": "G99"}}, "G99"),
        (("topology", "autoTransfer"), {"close": ["BC10", "NOPE"]}, "NOPE"),
        (("contingencyResponse",), {"shedOnTransfer": ["LOAD_Y"]}, "LOAD_Y"),
        (("contingencyResponse",), {"shedOnTransfer": {"BC99": ["LOAD_X1"]}}, "BC99"),
        (("contingencyResponse",), {"shedOnTransfer": {"BC10": ["LOAD_Y"]}}, "LOAD_Y"),
    ]
    for path, value, msg in bad:
        d = copy.deepcopy(src)
        d["network"]["file"] = str((CASES / "S1-base" / d["network"]["file"]).resolve())
        node = d
        for k in path[:-1]:
            node = node[k]
        node[path[-1]] = value
        p = tmp_path / "binding.json"
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(binding.BindingError, match=msg):
            binding.load(p)


def test_tie_outage_is_in_the_contingency_set():
    from wf import contingency

    ids = {c["id"] for c in contingency.contingencies(bound("S3"))}
    assert {"tie:BC35", "tie:BCH", "tie:BC10"} <= ids and "tie:PCC" not in ids and "infeed:PCC" in ids
    rep = n1(bound("S3"))
    assert by(rep, "tie:BCH")["status"] == "notApplicable" and by(rep, "tie:BC10")["status"] == "notApplicable"

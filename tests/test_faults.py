"""v8：不对称故障的保护复核（wf/faults.py，perunit.fault_study）。

* 整定窗口公式（与 tr4 mgflow/protection.py windows_for_mode 同式）用手算的保护量逐项核对；
* 接地点投入规则：每个不经变压器相连的片每种接地方式恰投一处，方式的 groundingPoints 优先；
* S8（纯离网 10 kV、消弧线圈接地）全部电源在线：窗口与 tr4 results/S8/07_settings.csv（I01 保护区只含 I01
  一个方式）一致；
* 绑定校验：样本缺变流器模型时报错，不静默跳过；
* 变流器负序策略正交扫描（negativeSweep，决定 1(a) 无厂家资料）：组合、去重、合并；S8 上负序过压的上限
  有手算下界 share·k_pcs·x_v（储能负序电流饱和时母线负序电压不低于储能端口的 I2/y2）；
* 消弧线圈电容电流与 tr4 SeqNet base 样本的 ground_info 逐项一致。
"""

import copy
import csv
import math
import sys

import pytest

from conftest import ROOT

CASES = ROOT / "cases" / "tr4-typical"
TR4 = ROOT.parent / "bmgbmzzzzz" / "cases" / "projects" / "tr4-typical"
TR4_SETTINGS = TR4 / "results" / "S8" / "07_settings.csv"

FACTORS = {"u2BlockPu": 0.06, "kSen47": 1.5, "kRel0": 1.5, "kSen0": 1.5, "u0BlockPu": 0.15, "kSen59N": 1.5, "kSen87": 2.0,
           "diffPickupCtFrac": 0.2, "kSen27": 1.2, "uMinOperatePu": 0.85, "kRel27": 1.15, "kRelGs3": 1.1, "kSenGs3": 2.0}


def _q(v):
    return {"value": v, "sample": "s", "faultBus": "B"}


def test_window_formulas_by_hand():
    from wf import faults

    spec = {"factors": FACTORS, "busDifferential": [{"bus": "L1", "relays": ["F1", "T1L"]}]}
    sec = {
        "relays": {
            "F1": {"ctA": 600.0, "functions": ["V-1", "V-2", "F-5", "F-6"],
                   "quantities": {"vppEndMaxPu": _q(0.10), "v2EndMinPu": _q(0.12), "i0x3RevMaxA": _q(2.0),
                                  "i0x3EndMinA": _q(6.0), "v0x3EndMinPu": _q(2.9)}},
            "T1L": {"ctA": 2000.0, "functions": [], "quantities": {}},
            "GSN": {"ctA": 50.0, "functions": ["GS-3"], "quantities": {"i0x3BusMinA": _q(190.0)}},
            "GSC": {"ctA": 50.0, "functions": ["GS-4"], "quantities": {"v0x3BusMinPu": _q(2.97)}},
        },
        "buses": {"L1": {"ik2MinKA": _q(0.524)}},
    }
    w = {(r["relay"], r["formula"]): r for r in faults.windows_for_section(spec, sec)}
    # V-1：下限 1.2 × 0.10，上限 0.85 / 1.15
    assert w[("F1", "V-1")]["lo"] == pytest.approx(0.12)
    assert w[("F1", "V-1")]["hi"] == pytest.approx(0.85 / 1.15)
    # V-2：下限 0.06，上限 0.12 / 1.5 = 0.08
    assert (w[("F1", "V-2")]["lo"], w[("F1", "V-2")]["hi"]) == (0.06, pytest.approx(0.08))
    assert w[("F1", "V-2")]["status"] == "ok"
    # F-5：下限 1.5 × 2.0 = 3.0，上限 6.0 / 1.5 = 4.0
    assert (w[("F1", "F-5")]["lo"], w[("F1", "F-5")]["hi"]) == (pytest.approx(3.0), pytest.approx(4.0))
    # F-6：下限 3 × 0.15 = 0.45，上限 2.9 / 1.5
    assert w[("F1", "F-6")]["lo"] == pytest.approx(0.45) and w[("F1", "F-6")]["hi"] == pytest.approx(2.9 / 1.5)
    # GS-3：下限 1.1 × 本断面有解零序过流下限的最大值（F-5 的 3.0），上限 190 / 2
    assert w[("GSN", "GS-3")]["lo"] == pytest.approx(3.3) and w[("GSN", "GS-3")]["hi"] == pytest.approx(95.0)
    # GS-4：上限 2.97 / 1.5
    assert w[("GSC", "GS-4")]["hi"] == pytest.approx(1.98)
    # BUS-1：下限 0.2 × 母线上最大 CT 2000 A = 400 A，上限 524 A / 2 = 262 A → 无解
    bus = w[("BUS_L1", "BUS-1")]
    assert (bus["lo"], bus["hi"], bus["status"]) == (pytest.approx(400.0), pytest.approx(262.0), "infeasible")


def test_zero_sequence_overcurrent_lower_limit_without_reverse_fault():
    """没有区外单相接地流过本保护（例如保护背后没有对地电容）时，零序过流下限为 0，上限照常。"""
    from wf import faults

    spec = {"factors": FACTORS, "busDifferential": []}
    sec = {"relays": {"C1": {"ctA": 600.0, "functions": ["C-5"], "quantities": {"i0x3EndMinA": _q(3.0)}}}, "buses": {}}
    (w,) = faults.windows_for_section(spec, sec)
    assert (w["lo"], w["hi"], w["status"]) == (0.0, pytest.approx(2.0), "ok")


def test_unknown_window_when_quantity_is_missing():
    from wf import faults

    spec = {"factors": FACTORS, "busDifferential": []}
    sec = {"relays": {"F1": {"ctA": 600.0, "functions": ["V-2"], "quantities": {}}}, "buses": {}}
    (w,) = faults.windows_for_section(spec, sec)
    assert w["status"] == "unknown" and w["hi"] is None


def test_failed_samples_leave_feasible_windows_unconfirmed():
    """有样本、故障类型计算失败时：有解改记未知（补上失败的样本只会让窗口变窄），无解保持；GS-3 例外（下限取有解的下级）。"""
    from wf import faults

    rows = [{"relay": "F1", "formula": "V-2", "status": "ok", "feasible": True},
            {"relay": "F1", "formula": "F-5", "status": "infeasible", "feasible": False},
            {"relay": "G", "formula": "GS-3", "status": "infeasible", "feasible": False}]
    assert faults.incomplete(copy.deepcopy(rows), []) == rows
    out = faults.incomplete(copy.deepcopy(rows), [{"sample": "min", "fault": "2ph", "error": "SolverError"}])
    assert [w["status"] for w in out] == ["unknown", "infeasible", "unknown"]
    assert "1 个样本" in out[0]["note"]


def test_merged_window_takes_tightest_section():
    from wf import faults

    spec = {"relays": [{"id": "F1", "bay": "F1 馈线", "cls": "10 kV 馈线"}]}

    def sec(sig, lo, hi):
        st = "ok" if lo <= hi else "infeasible"
        return {"signature": sig, "mode": "I", "hours": 1.0, "faultStudy": {"status": "ok", "windows": [
            {"relay": "F1", "formula": "V-2", "function": "负序过压（电压型后备）", "unit": "p.u.", "lo": lo, "hi": hi,
             "status": st, "basisLo": "", "basisHi": "", "governing": {}}]}}

    (m,) = faults.protection_asym(spec, [sec("a", 0.06, 0.10), sec("b", 0.06, 0.07)])
    assert (m["lo"], m["hi"], m["status"]) == (0.06, 0.07, "ok")
    (m,) = faults.protection_asym(spec, [sec("a", 0.06, 0.10), sec("b", 0.06, 0.05)])
    assert m["status"] == "infeasible" and len(m["sections"]) == 2


@pytest.fixture(scope="module")
def s8():
    from wf import binding, faults

    b = binding.load(CASES / "S8-base" / "binding.json")
    if faults.spec_of(b) is None:
        pytest.skip("S8-base 没有 shortCircuit.faultStudy（算例未按 v8 重生成）")
    return b


def _actual(b, **closed):
    sw = [{"id": s, "closed": closed.get(s, bool(b.net.switch.at[b.index("switch", v["switch"]), "closed"]))}
          for s, v in b.switches.items()]
    return {"switches": sw, "sources": [{"id": s, "online": True} for s in b.sources],
            "loads": [{"id": g, "served": True} for g in b.loads], "outages": {}}


def test_grounding_one_per_part(s8):
    from wf import faults
    from wf.descriptor import energized_buses, switch_states

    spec = faults.spec_of(s8)
    for closed, points, want in ((True, ["GS10_1"], ["GS10_1"]), (True, ["GS10_2"], ["GS10_2"]),
                                 (True, [], ["GS10_1"]), (False, ["GS10_1"], ["GS10_1", "GS10_2"])):
        act = _actual(s8, BC10=closed)
        en, _ = energized_buses(s8, act, "I")
        got = faults.grounds_in_service(s8, spec, switch_states(s8, act), {s8.bus_index(n) for n in en}, points)
        assert sorted(g["id"] for g in got) == sorted(want), (closed, points)


def test_s8_windows_match_tr4(s8):
    """S8 I01（BC10 合、GS10_1 投），全部电源在线：窗口与 tr4 07_settings.csv 的 I01 保护区一致（tr4 该保护区只含 I01）。"""
    from wf import faults
    from wf.descriptor import energized_buses

    if not TR4_SETTINGS.exists():
        pytest.skip("没有 tr4 检出（BMGBMZZZZZ/cases）")
    spec = faults.spec_of(s8)
    act = _actual(s8)
    en, _ = energized_buses(s8, act, "I")
    sec = faults.study_section(s8, spec, act, en, "I")
    assert not sec["errors"]
    # tr4 同样在这几个点不收敛（跟网光伏端电压全由自身电流的压降构成，锁相无不动点），不计入极值
    assert {(u["sample"], u["fault"]) for u in sec["unsolved"]} <= {(s["name"], "3ph") for s in spec["samples"]}
    got = {(w["relay"], w["formula"]): w for w in faults.windows_for_section(spec, sec)}
    with open(TR4_SETTINGS, encoding="utf-8-sig") as fh:
        ref = [r for r in csv.DictReader(fh) if r["modes"] == "I01" and r["formula"] in faults.FORMULAS]
    assert len(ref) >= 20
    for r in ref:
        w = got[(r["relay"], r["formula"])]
        assert w["lo"] == pytest.approx(float(r["lo"]), rel=2e-3, abs=1e-4), (r["relay"], r["formula"], "lo")
        assert w["hi"] == pytest.approx(float(r["hi"]), rel=2e-3), (r["relay"], r["formula"], "hi")
        assert w["status"] == ("ok" if r["status"] == "有解" else "infeasible"), (r["relay"], r["formula"])
    # 消弧线圈：电容电流、过补偿 8% 的电感电流、残流 = I_C·√(v² + d²)
    e = sec["earth"]["GS10_1"]
    for k in ("Min", "Max"):
        ic, il, ires = e["icA" + k]["value"], e["ilA" + k]["value"], e["iresA" + k]["value"]
        assert il == pytest.approx(1.08 * ic) and ires == pytest.approx(ic * math.hypot(0.08, 0.03))


def test_sample_without_converter_model_is_refused(s8):
    from wf import faults

    spec = copy.deepcopy(faults.spec_of(s8))
    del spec["samples"][0]["converters"]["PV1"]
    with pytest.raises(faults.FaultStudyError, match="PV1"):
        faults.validate(s8, spec)
    spec = copy.deepcopy(faults.spec_of(s8))
    spec["relays"][0]["functions"].append("X-9")
    with pytest.raises(faults.FaultStudyError, match="X-9"):
        faults.validate(s8, spec)


# ---------------------------------------------------------------- 负序策略正交扫描
SWEEP = [
    {"id": "PV", "name": "光伏逆变器", "sources": ["PV1"], "required": None, "default": "suppressed",
     "options": {"suppressed": None, "admittance": {"admittance": [2.0, 0.0], "share": 0.5}}},
    {"id": "ESS", "name": "储能变流器", "sources": ["ESS1"], "required": "admittance", "default": "admittance",
     "options": {"suppressed": None, "admittance": {"admittance": [0.0, -10.0], "share": 0.5}}},
]


def test_negative_combos_and_overrides():
    from wf import faults

    combos = faults.negative_combos({"negativeSweep": SWEEP})
    assert [c["label"] for c in combos] == ["PV=suppressed,ESS=suppressed", "PV=suppressed,ESS=admittance",
                                            "PV=admittance,ESS=suppressed", "PV=admittance,ESS=admittance"]
    assert [c["meetsRequirement"] for c in combos] == [False, True, False, True]
    assert combos[1]["text"] == "光伏逆变器抑制、储能变流器导纳"
    assert faults.negative_combos({}) == []
    # 替换只动在运变流器；替换后相同的样本只留一个（tr4 的“翻转负序”样本与锚点重合）
    pv = {"model": "gridFollowing", "limit": 1.1, "gain": 2.0, "threshold": 0.9, "active": 1.0, "negative": None}
    spec = {"samples": [
        {"name": "max", "c": 1.1, "converters": {"PV1": dict(pv, negative=SWEEP[0]["options"]["admittance"]), "ESS1": None}},
        {"name": "max|neg=suppressed", "c": 1.1, "converters": {"PV1": dict(pv), "ESS1": None}},
        {"name": "min", "c": 1.0, "converters": {"PV1": None, "ESS1": None}},
    ]}
    out = faults.with_negative(spec, combos[0]["overrides"])
    assert [s["name"] for s in out["samples"]] == ["max", "min"]
    assert out["samples"][0]["converters"]["PV1"]["negative"] is None and out["samples"][1]["converters"]["PV1"] is None
    assert spec["samples"][0]["converters"]["PV1"]["negative"] is not None  # 原样本不变


def test_merged_window_by_negative():
    from wf import faults

    spec = {"relays": [{"id": "F1", "bay": "F1 馈线", "cls": "10 kV 馈线"}]}

    def w(lo, hi):
        return {"relay": "F1", "formula": "V-2", "function": "负序过压（电压型后备）", "unit": "p.u.", "lo": lo, "hi": hi,
                "status": "ok" if lo <= hi else "infeasible", "basisLo": "", "basisHi": "", "governing": {}}

    def sec(sig, hi_a, hi_s):
        return {"signature": sig, "mode": "I", "hours": 1.0, "faultStudy": {
            "status": "ok", "windows": [w(0.06, hi_a)],
            "windowsByNegative": {"ESS=admittance": [w(0.06, hi_a)], "ESS=suppressed": [w(0.06, hi_s)]},
            "negativeSweep": {"ESS=admittance": {"text": "储能变流器导纳", "meetsRequirement": True},
                              "ESS=suppressed": {"text": "储能变流器抑制", "meetsRequirement": False}}}}

    (m,) = faults.protection_asym(spec, [sec("a", 0.037, 0.66), sec("b", 0.040, 0.30)])
    a, s_ = m["byNegative"]["ESS=admittance"], m["byNegative"]["ESS=suppressed"]
    assert (a["hi"], a["status"], a["meetsRequirement"]) == (0.037, "infeasible", True)
    assert (s_["hi"], s_["status"], s_["meetsRequirement"], s_["text"]) == (0.30, "ok", False, "储能变流器抑制")


def test_negative_sweep_spec_is_validated(s8):
    from wf import faults

    for patch, word in ((lambda g: g[0]["sources"].append("X9"), "X9"),
                        (lambda g: g[1]["sources"].append(g[0]["sources"][0]), "已属另一组"),
                        (lambda g: g[0]["options"].update(y2={}), "选项"),
                        (lambda g: g[0].update(required="y2"), "required")):
        spec = copy.deepcopy(faults.spec_of(s8))
        patch(spec["negativeSweep"])
        with pytest.raises(faults.FaultStudyError, match=word):
            faults.validate(s8, spec)


def test_s8_negative_sweep(s8):
    """S8 全部电源在线：储能负序导纳（采购要求）时负序过压无解，与光伏策略无关；储能负序抑制时负序过压有解，
    但母线两相短路电流塌到母差上限 < 下限。负序过压的上限有手算下界：故障不在储能端口时，负序电流从故障点经保护
    所在母线流向各储能，储能负序电流饱和在 share·k_pcs，母线负序电压 ≥ 储能端口 I2/y2 = share·k_pcs·x_v。
    故障在某台储能端口时主要由该台自己吸收负序电流，其余储能未必饱和，下界不成立（S8 的 ESS2 间隔 0.0548 < 0.055）。"""
    from wf import faults
    from wf.descriptor import energized_buses

    spec = faults.spec_of(s8)
    act = _actual(s8)
    en, _ = energized_buses(s8, act, "I")
    wins, info = faults.sweep_negative(s8, spec, act, en, "I")
    assert set(wins) == {"PV=suppressed,ESS=suppressed", "PV=suppressed,ESS=admittance",
                         "PV=admittance,ESS=suppressed", "PV=admittance,ESS=admittance"}
    assert all(not v["errors"] for v in info.values())
    v2 = {lab: [x for x in rows if x["formula"] == "V-2"] for lab, rows in wins.items()}
    bus = {lab: next(x for x in rows if x["relay"] == "BUS_L1") for lab, rows in wins.items()}
    ess = [c for s in spec["samples"] for sid, c in s["converters"].items() if c and sid.startswith("ESS")]
    share = spec["negativeSweep"][1]["options"]["admittance"]["share"]
    bound = share * min(c["limit"] for c in ess) * ess[0]["impedance"][1]
    ess_bays = {r["id"] for r in spec["relays"] if r["cls"] == "储能集电线路"}
    for lab in wins:
        if lab.endswith("ESS=admittance"):
            assert v2[lab] and all(x["status"] == "infeasible" for x in v2[lab]), lab
            for x in v2[lab]:
                if x["relay"] in ess_bays:
                    continue
                u2 = x["hi"] * spec["factors"]["kSen47"]
                assert bound * (1 - 1e-6) <= u2 <= bound * 1.10, (lab, x["relay"], u2, bound)
            assert bus[lab]["hi"] > 200.0
        else:
            assert all(x["status"] == "ok" for x in v2[lab]), lab
            assert bus[lab]["hi"] < 0.2 * bus[lab.replace("ESS=suppressed", "ESS=admittance")]["hi"]


@pytest.fixture(scope="module")
def tr4_s8():
    if not (TR4 / "mgflow").is_dir():
        pytest.skip("没有 tr4 检出（BMGBMZZZZZ/cases）")
    sys.path.insert(0, str(TR4))
    try:
        from mgflow import model as M, modes as MD, sc as SC  # noqa: E401
    finally:
        sys.path.remove(str(TR4))
    cfg = M.load_scheme("S8")
    m = M.build(cfg)
    rec = next(x for x in MD.enumerate_modes(m)[0] if x["id"] == "I01")
    return SC, m, rec["switches"], SC.theta_samples(cfg)


def test_s8_coil_capacitive_current_matches_tr4_base(s8, tr4_s8):
    """消弧线圈所在片的电容电流：workflow base 样本 = tr4 SeqNet（base 样本）ground_info。"""
    from wf import faults
    from wf.descriptor import energized_buses

    SC, m, switches, samples = tr4_s8
    ref = SC.SeqNet(m, switches, samples[0], False).ground_info
    spec = faults.spec_of(s8)
    spec = dict(spec, samples=[s for s in spec["samples"] if s["name"] == samples[0]["name"]])
    act = _actual(s8)
    en, _ = energized_buses(s8, act, "I")
    sec = faults.study_section(s8, spec, act, en, "I")
    assert set(ref) == set(sec["bySample"]["earth"])
    for gid, r in ref.items():
        assert sec["bySample"]["earth"][gid]["base"]["icA"] == pytest.approx(r["ic_a"], rel=1e-6), gid

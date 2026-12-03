"""Network binding: map fsm-mg identifiers to a pandapower network and issue model keys.

fsm-mg 的断面签名（engine/core/mode_index.cjs）要求“模型键由工程适配器签发，须能追到具体网络版本
与控制方程或短路模型”。这里的键全部是网络文件与绑定参数的内容哈希：任何参数变动都会改变签名，
旧的计算结果不会被静默复用。
"""

from __future__ import annotations

import copy
import math
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .util import read_json, sha256_file, short_hash

SCHEMA = "network-binding.v1"


class BindingError(ValueError):
    pass


def _pp():
    warnings.filterwarnings("ignore", message=".*numba.*")
    import logging

    logging.getLogger("pandapower").setLevel(logging.ERROR)
    import pandapower as pp

    return pp


def _rows(df, cols):
    """Rows of a pandapower table as plain dicts, only the given columns, stable order."""
    out = []
    for idx, row in df.iterrows():
        out.append({c: (row[c] if c in df.columns else None) for c in cols} | {"_idx": int(idx)})
    return out


@dataclass
class Bound:
    net: Any
    binding: dict
    network_file: Path
    network_sha256: str
    keys: dict = field(default_factory=dict)

    # ---- lookups -------------------------------------------------------
    def index(self, table: str, name: str) -> int:
        df = self.net[table]
        hits = df.index[df["name"] == name].tolist()
        if len(hits) != 1:
            raise BindingError(f"{table} 中名称为 {name!r} 的元件有 {len(hits)} 个，须恰好 1 个")
        return int(hits[0])

    def bus_index(self, name: str) -> int:
        return self.index("bus", name)

    def bus_name(self, idx: int) -> str:
        return str(self.net.bus.at[idx, "name"])

    @property
    def sources(self) -> dict[str, dict]:
        return {s["id"]: s for s in self.binding["elements"]["sources"]}

    @property
    def loads(self) -> dict[str, dict]:
        return {g["id"]: g for g in self.binding["elements"]["loads"]}

    @property
    def switches(self) -> dict[str, dict]:
        return {s["id"]: s for s in self.binding["elements"]["switches"]}

    @property
    def motors(self) -> dict[str, dict]:
        """异步电动机（短路反馈）：随所属负荷组 ``loadId`` 投退；给出 ``element`` 的才进短路计算。"""
        return {m["id"]: m for m in self.binding["elements"].get("motors") or []}

    @property
    def pccs(self) -> dict[str, dict]:
        return {p["id"]: p for p in self.binding["elements"]["pcc"]}

    def pcc_switches(self, p: dict) -> list[int]:
        """并网点对应的 pandapower 开关号；多回进线时任一合位即并网。"""
        return [self.index("switch", name) for name in (p.get("switches") or [p["switch"]])]

    def pcc_closed(self, p: dict, sw: dict[int, bool]) -> bool:
        return any(bool(sw.get(i)) for i in self.pcc_switches(p))

    def fresh_net(self):
        return copy.deepcopy(self.net)


def load(binding_path: Path) -> Bound:
    binding_path = Path(binding_path)
    binding = read_json(binding_path)
    if binding.get("schema") != SCHEMA:
        raise BindingError(f"{binding_path} 不是 {SCHEMA}")
    net_file = (binding_path.parent / binding["network"]["file"]).resolve()
    pp = _pp()
    net = pp.from_json(str(net_file))
    bound = Bound(net=net, binding=binding, network_file=net_file, network_sha256=sha256_file(net_file))
    validate(bound)
    bound.keys = issue_keys(bound)
    return bound


def validate(b: Bound) -> None:
    el = b.binding["elements"]
    island = b.binding["islandBuses"]
    for name in island:
        b.bus_index(name)
    for s in el["sources"]:
        tab = s["element"]["table"]
        if tab not in ("sgen", "gen"):
            raise BindingError(f"电源 {s['id']} 的元件表须为 sgen 或 gen，而不是 {tab}")
        i = b.index(tab, s["element"]["name"])
        if b.bus_name(int(b.net[tab].at[i, "bus"])) != s["bus"]:
            raise BindingError(f"电源 {s['id']} 的 bus 与网络中元件所接母线不一致")
        if s["bus"] not in island:
            raise BindingError(f"电源 {s['id']} 所接母线 {s['bus']} 不在 islandBuses 中")
        if s["kind"] not in ("ess", "pv", "wind", "hydro", "genset"):
            raise BindingError(f"电源 {s['id']} 的 kind 无效：{s['kind']}")
    for g in el["loads"]:
        els = g.get("elements") or [g["element"]]
        for e in els:
            b.index(e.get("table", "load"), e["name"])
        if g.get("elements") and abs(sum(float(e["share"]) for e in els) - 1.0) > 1e-9:
            raise BindingError(f"负荷组 {g['id']} 的 share 合计须为 1")
    for s in el["switches"]:
        b.index("switch", s["switch"])
    for mid, mo in b.motors.items():
        if mo["loadId"] not in b.loads:
            raise BindingError(f"电动机 {mid} 的 loadId {mo['loadId']!r} 不是已定义的负荷组")
        e = mo.get("element")
        if not e:
            continue      # 只进 fsm-mg 短路签名，不进短路计算
        if e.get("table", "motor") != "motor":
            raise BindingError(f"电动机 {mid} 的元件表须为 motor，而不是 {e.get('table')}")
        i = b.index("motor", e["name"])
        if b.bus_name(int(b.net.motor.at[i, "bus"])) not in island:
            raise BindingError(f"电动机 {mid} 所接母线不在 islandBuses 中")
        # 电动机的功率已含在所属负荷组里（loadsAsElements），潮流不能再取一次
        lp = float(b.net.motor.at[i, "loading_percent"]) * float(b.net.motor.at[i, "scaling"]
                                                                  if "scaling" in b.net.motor.columns else 1.0)
        if lp != 0.0:
            raise BindingError(f"电动机 {mid} 的 loading_percent·scaling 须为 0：其功率由负荷组 {mo['loadId']} 承担，"
                               f"潮流里再计一次会重复")
        for col in ("pn_mech_mw", "vn_kv", "lrc_pu", "rx", "cos_phi_n", "efficiency_n_percent"):
            v = b.net.motor.at[i, col] if col in b.net.motor.columns else None
            if v is None or not (float(v) > 0):
                raise BindingError(f"电动机 {mid} 缺短路参数 {col}（IEC 60909-0 异步电动机阻抗须有 P_rM、U_rM、I_LR/I_rM、"
                                   f"R/X、cosφ、η）")
    for p in el["pcc"]:
        if not p.get("switch") and not p.get("switches"):
            raise BindingError(f"并网点 {p['id']} 须给出 switch 或 switches")
        b.pcc_switches(p)
        b.index("ext_grid", p["extGrid"])
        if p.get("switches"):
            listed = {s["switch"] for s in el["switches"]}
            if set(p["switches"]) - listed:
                raise BindingError(f"并网点 {p['id']} 的进线开关也须列入 elements.switches")
        elif p["id"] not in b.switches:
            raise BindingError(f"并网点 {p['id']} 也须列入 elements.switches（fsm-mg 按开关记录 PCC 位置）")
    for eq in b.binding.get("shortCircuit", {}).get("equipment", []):
        b.bus_index(eq["bus"])
        for k in ("ratingKA", "peakKA", "thermalKA", "thermalS", "clearingS"):
            v = eq.get(k)
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0):
                raise BindingError(f"设备 {eq['bus']} 的 {k} 须为正数，而不是 {v!r}")
        given = [k for k in ("thermalKA", "thermalS", "clearingS") if eq.get(k) is not None]
        if given and len(given) != 3:
            raise BindingError(f"设备 {eq['bus']} 的短时耐受校核须同时给出 thermalKA（额定短时耐受电流）、thermalS（额定持续时间 T_kr）"
                               f"和 clearingS（故障持续时间 T_k），现只给了 {given}")
    for pr in b.binding.get("shortCircuit", {}).get("protection", []):
        fb = b.bus_index(pr["faultBus"])
        if pr.get("branch"):
            tab, name, *side = pr["branch"].split(":")
            if tab not in ("line", "trafo") or (tab == "line" and side) or (tab == "trafo" and side not in (["hv"], ["lv"])):
                raise BindingError(f"保护 {pr['id']} 的 branch 须为 line:<名称> 或 trafo:<名称>:hv|lv，而不是 {pr['branch']!r}")
            i = b.index(tab, name)
            ends = ("from_bus", "to_bus") if tab == "line" else ("hv_bus", "lv_bus")
            if fb not in {int(b.net[tab].at[i, c]) for c in ends}:
                raise BindingError(f"保护 {pr['id']} 的校核点 {pr['faultBus']} 不是 {pr['branch']} 的端点")
    for key, groups in (b.binding.get("contingencyResponse") or {}).items():
        # 拼错的组名、开关号会被静默忽略，在这里拦下
        if isinstance(groups, dict):      # shedOnTransfer 按转供合上的开关给出
            if set(groups) - set(b.switches):
                raise BindingError(f"contingencyResponse.{key} 引用了未定义的开关：{sorted(set(groups) - set(b.switches))}")
            groups = [g for v in groups.values() for g in v]
        if isinstance(groups, list) and set(groups) - set(b.loads):
            raise BindingError(f"contingencyResponse.{key} 引用了未定义的负荷组：{sorted(set(groups) - set(b.loads))}")
    for s in el["switches"]:
        if s.get("ratedKA") is not None and float(s["ratedKA"]) <= 0:
            raise BindingError(f"开关 {s['id']} 的 ratedKA 须为正数")
    from . import topology

    topology.validate(b)


def issue_keys(b: Bound) -> dict[str, Any]:
    net, bd = b.net, b.binding
    bus = lambda i: b.bus_name(int(i))  # noqa: E731

    topo = {
        "bus": sorted((str(r["name"]), float(r["vn_kv"])) for _, r in net.bus.iterrows()),
        "line": sorted((str(r["name"]), bus(r["from_bus"]), bus(r["to_bus"])) for _, r in net.line.iterrows()),
        "trafo": sorted((str(r["name"]), bus(r["hv_bus"]), bus(r["lv_bus"])) for _, r in net.trafo.iterrows()),
        "switch": sorted((str(r["name"]), bus(r["bus"]), str(r["et"]),
                          bus(r["element"]) if r["et"] == "b" else str(net[{"l": "line", "t": "trafo"}[r["et"]]].at[int(r["element"]), "name"]))
                         for _, r in net.switch.iterrows()),
        "ext_grid": sorted((str(r["name"]), bus(r["bus"])) for _, r in net.ext_grid.iterrows()),
        "injections": sorted((t, str(r["name"]), bus(r["bus"])) for t in ("load", "sgen", "gen", "shunt", "motor")
                             for _, r in net[t].iterrows()),
        "islandBuses": sorted(bd["islandBuses"]),
    }
    line_cols = ["name", "length_km", "r_ohm_per_km", "x_ohm_per_km", "c_nf_per_km", "g_us_per_km", "parallel", "df"]
    trafo_cols = ["name", "sn_mva", "vn_hv_kv", "vn_lv_kv", "vk_percent", "vkr_percent", "pfe_kw", "i0_percent",
                  "shift_degree", "tap_pos", "tap_neutral", "tap_step_percent", "tap_side", "parallel"]
    pf_model = {
        "line": _rows(net.line, line_cols),
        "trafo": _rows(net.trafo, trafo_cols),
        "ext_grid": _rows(net.ext_grid, ["name", "vm_pu", "va_degree"]),
        "shunt": _rows(net.shunt, ["name", "p_mw", "q_mvar", "vn_kv", "step"]),
        "loads": [{"id": g["id"], "cosPhi": g.get("cosPhi", 1.0)} for g in bd["elements"]["loads"]],
        "sn_mva": float(net.sn_mva), "f_hz": float(net.f_hz),
    }
    for extra in ("topology", "aggregates"):   # 只在给出时计入，已有算例的键不变
        if bd.get(extra):
            topo[extra] = bd[extra]
    roles = [{"id": s["id"], "kind": s["kind"], "pf": s.get("pf", {}), "gridForming": bool(s.get("gridForming", False))}
             for s in bd["elements"]["sources"]]
    settings = {"referenceVoltagePu": bd.get("referenceVoltagePu", 1.0)}
    sc_opts = bd.get("shortCircuit", {})
    sc_model = {
        "line": _rows(net.line, line_cols + ["endtemp_degree"]),
        "trafo": _rows(net.trafo, trafo_cols),
        "ext_grid": _rows(net.ext_grid, ["name", "s_sc_max_mva", "s_sc_min_mva", "rx_max", "rx_min"]),
        "gen": _rows(net.gen, ["name", "sn_mva", "vn_kv", "xdss_pu", "rdss_ohm", "cos_phi"]),
        "sgen": _rows(net.sgen, ["name", "sn_mva", "generator_type", "k", "kappa", "rx"]),
        "options": {k: sc_opts.get(k) for k in ("lvTolPercent", "tkS", "kappaMethod", "topology")},
    }
    if "motor" in net and len(net.motor):   # 只在有电动机时计入，已有算例的键不变
        sc_model["motor"] = _rows(net.motor, ["name", "pn_mech_mw", "vn_kv", "lrc_pu", "rx", "cos_phi_n",
                                              "efficiency_n_percent"])
    src_keys = {}
    for s in bd["elements"]["sources"]:
        tab = s["element"]["table"]
        i = b.index(tab, s["element"]["name"])
        cols = ["sn_mva", "vn_kv", "xdss_pu", "rdss_ohm", "cos_phi"] if tab == "gen" else ["sn_mva", "generator_type", "k", "kappa", "rx"]
        row = {c: (net[tab].at[i, c] if c in net[tab].columns else None) for c in cols}
        row["minK"] = sc_opts.get("converterMinK", {}).get(s["id"])
        src_keys[s["id"]] = short_hash("src", [s["kind"], tab, row], 12)
    sk_keys = {}
    for p in bd["elements"]["pcc"]:
        i = b.index("ext_grid", p["extGrid"])
        row = {c: net.ext_grid.at[i, c] for c in ("s_sc_max_mva", "s_sc_min_mva", "rx_max", "rx_min") if c in net.ext_grid.columns}
        sk_keys[p["id"]] = short_hash("sk", [p.get("skLabel"), row], 12)
    topo_key = short_hash("topo", topo)
    return {
        "topologyKey": topo_key,
        "pfModelKey": short_hash("pfm", pf_model),
        "rolesKey": short_hash("roles", roles),
        "settingsKey": short_hash("set", settings),
        "scModelKey": short_hash("scm", sc_model),
        "sourceModelKeys": src_keys,
        "skKeys": sk_keys,
    }

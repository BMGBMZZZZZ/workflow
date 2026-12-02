"""适配层：把 fsm-mg 的单岛逻辑实况映射到物理网络（多进线、母联、成组电源）。

fsm-mg 保持单岛、单并网点。物理网络里的“两回进线 + 母联”和成组的储能、柴发由本模块管理：

* ``binding.topology.modes``：运行方式表，方式名 → 各物理开关的分合位置；
* ``binding.topology.byFsmMode``：fsm-mg 主模式（G/I/B）对应的默认方式；
* ``case.topologyWindows``：并网期间临时改用其他方式的时段（例如一台主变检修），只在 fsm-mg 处于 G 时生效；
* ``binding.aggregates``：fsm-mg 的一个电源号 → 若干物理电源及其功率分摊比例；
  ``membersByFsmMode`` 可限定某个主模式下实际并列的成员（例如并网期间只留几台柴发并列，以压低短路水平），
  其余成员在该模式下视为停运。

并网点的判据是“任一进线带电”：单台主变停运仍是并网（G），全部进线失去才是失网。
绑定里没有 ``topology`` 和 ``aggregates`` 时，本模块原样返回输入（恒等映射）。
"""

from __future__ import annotations

import copy

from .binding import Bound, BindingError


class Mapper:
    def __init__(self, b: Bound, windows: list[dict] | None = None):
        self.b = b
        self.topo = b.binding.get("topology")
        self.agg = b.binding.get("aggregates") or {}
        self.windows = sorted(windows or [], key=lambda w: w["startMin"])
        if self.windows and not self.topo:
            raise BindingError("算例给了 topologyWindows，但绑定里没有 topology.modes")
        for w in self.windows:
            if w["mode"] not in self.topo["modes"]:
                raise BindingError(f"topologyWindows {w.get('id')} 引用了未定义的方式 {w['mode']!r}")
        for a, c in zip(self.windows, self.windows[1:]):
            if c["startMin"] < a["endMin"]:
                raise BindingError(f"topologyWindows {a.get('id')} 与 {c.get('id')} 时段重叠")

    @property
    def identity(self) -> bool:
        return not self.topo and not self.agg

    def mode_name(self, fsm_mode: str, t: float) -> str | None:
        if not self.topo:
            return None
        if fsm_mode == "G":
            for w in self.windows:
                if w["startMin"] <= t < w["endMin"]:
                    return w["mode"]
        name = self.topo["byFsmMode"].get(fsm_mode)
        if name is None:
            raise BindingError(f"topology.byFsmMode 没有给出 fsm-mg 模式 {fsm_mode!r} 对应的方式")
        return name

    def _members(self, sid: str, fsm_mode: str | None = None) -> list[tuple[str, float]]:
        """成组电源的成员与分摊比例；给出主模式且该模式限定了并列成员时，只返回并列的成员。"""
        spec = self.agg.get(sid)
        if not spec:
            return [(sid, 1.0)]
        shares = spec.get("shares") or [1.0 / len(spec["members"])] * len(spec["members"])
        rows = list(zip(spec["members"], shares))
        subset = (spec.get("membersByFsmMode") or {}).get(fsm_mode) if fsm_mode else None
        if subset:
            rows = [(m, s) for m, s in rows if m in subset]
            tot = sum(s for _, s in rows)
            rows = [(m, s / tot) for m, s in rows]
        return rows

    def actual(self, actual: dict, fsm_mode: str, t: float) -> dict:
        """fsm-mg 的 actual 记录 → 物理网络口径（开关按方式表，成组电源展开到成员）。"""
        if self.identity or not isinstance(actual, dict):
            return actual
        out = copy.deepcopy(actual)
        for key in ("sources", "units"):
            rows = []
            for r in actual.get(key, []):
                active = {m for m, _ in self._members(r["id"], fsm_mode)}
                for m, _ in self._members(r["id"]):
                    row = {**r, "id": m}
                    if m not in active:   # 该模式下不并列的成员
                        row["online"] = False
                    rows.append(row)
            out[key] = rows
        ref = actual.get("reference") or {}
        if ref.get("id") in self.agg:
            out["reference"] = {**ref, "id": self.agg[ref["id"]].get("reference", self.agg[ref["id"]]["members"][0])}
        name = self.mode_name(fsm_mode, t)
        if name is not None and fsm_mode != "D":
            out["switches"] = [{"id": k, "closed": bool(v)} for k, v in self.topo["modes"][name].items()]
            logical = {p["id"] for p in self.b.binding["elements"]["pcc"]}
            out["outages"] = {k: v for k, v in (actual.get("outages") or {}).items() if k not in logical}
            out["_topologyMode"] = name
        return out

    def injections(self, inj: dict, fsm_mode: str | None = None) -> dict:
        if not self.agg:
            return inj
        out = dict(inj)
        for key in ("storage", "units", "renewables"):
            rows = {}
            for sid, p in inj.get(key, {}).items():
                for m, share in self._members(sid, fsm_mode):
                    rows[m] = p * share
            out[key] = rows
        return out

    def point(self, pt: dict) -> dict:
        """潮流计算点（actual + injections）整体映射。"""
        if self.identity:
            return pt
        out = dict(pt)
        out["actual"] = self.actual(pt["actual"], pt["mode"], pt["timeMin"])
        out["injections"] = self.injections(pt["injections"], pt["mode"])
        out["topologyMode"] = out["actual"].get("_topologyMode")
        return out

    def frame_gaps(self, scenario: dict) -> list[dict]:
        """方式窗口的起止时刻须与场景帧对齐：网络描述只在帧上更新。"""
        times = {0.0} | {float(e["timeMin"]) for e in scenario.get("events", [])}
        return [{"id": w.get("id"), "timeMin": t} for w in self.windows for t in (w["startMin"], w["endMin"])
                if float(t) not in times]


def validate(b: Bound) -> None:
    """绑定中 topology / aggregates 的自洽性。"""
    el = b.binding["elements"]
    phys = {s["id"] for s in el["sources"]}
    seen: set[str] = set()
    for sid, spec in (b.binding.get("aggregates") or {}).items():
        members = spec.get("members") or []
        if not members or set(members) - phys:
            raise BindingError(f"aggregates.{sid} 的成员须是 elements.sources 里的电源：{sorted(set(members) - phys)}")
        if seen & set(members):
            raise BindingError(f"aggregates.{sid} 的成员与其他成组电源重复")
        seen |= set(members)
        kinds = {next(s["kind"] for s in el["sources"] if s["id"] == m) for m in members}
        if len(kinds) != 1:
            raise BindingError(f"aggregates.{sid} 的成员类型不一致：{sorted(kinds)}")
        shares = spec.get("shares")
        if shares is not None and (len(shares) != len(members) or abs(sum(shares) - 1.0) > 1e-9):
            raise BindingError(f"aggregates.{sid}.shares 须与成员一一对应且合计为 1")
        if spec.get("reference", members[0]) not in members:
            raise BindingError(f"aggregates.{sid}.reference 须是成员之一")
        for m, subset in (spec.get("membersByFsmMode") or {}).items():
            if not subset or set(subset) - set(members):
                raise BindingError(f"aggregates.{sid}.membersByFsmMode.{m} 须是成员的非空子集")
    topo = b.binding.get("topology")
    if topo:
        ids = {s["id"] for s in el["switches"]}
        for name, pos in topo["modes"].items():
            if set(pos) != ids:
                raise BindingError(f"topology.modes.{name} 须给出全部物理开关的位置，差异：{sorted(set(pos) ^ ids)}")
        for m, name in topo["byFsmMode"].items():
            if name not in topo["modes"]:
                raise BindingError(f"topology.byFsmMode.{m} 引用了未定义的方式 {name!r}")
        for name, row in (topo.get("transfers") or {}).items():
            if name not in topo["modes"]:
                raise BindingError(f"topology.transfers.{name} 引用了未定义的方式")
            for key, target in row.items():
                where = f"topology.transfers.{name}.{key}"
                _check_contingency_key(b, key, ids, where)
                if isinstance(target, str):
                    if target not in topo["modes"]:
                        raise BindingError(f"{where} 转入的方式 {target!r} 未定义")
                elif isinstance(target, dict):
                    bad = set(target.get("close", [])) | set(target.get("open", []))
                    if set(target) - {"close", "open"} or bad - ids:
                        raise BindingError(f"{where} 的动作只能有 close、open 两项，且须是 elements.switches 里的开关：{sorted(bad - ids)}")
                else:
                    raise BindingError(f"{where} 须为方式名或 {{close, open}} 动作")
        auto = topo.get("autoTransfer")
        if auto is not None:
            cand = auto.get("close") or []
            if not cand or set(cand) - ids or len(set(cand)) != len(cand):
                raise BindingError(f"topology.autoTransfer.close 须是 elements.switches 里不重复的开关：{sorted(set(cand) - ids)}")
            if set(auto) - {"close", "isolateIdle", "reconnectSources", "description"}:
                raise BindingError(f"topology.autoTransfer 有未知字段：{sorted(set(auto) - {'close', 'isolateIdle', 'reconnectSources', 'description'})}")


def _check_contingency_key(b: Bound, key: str, ids: set[str], where: str) -> None:
    """转供表的键：事故号（infeed:/line:/trafo:/tie:/source:）或进线开关号（旧写法）。"""
    if ":" not in key:
        if key not in ids:
            raise BindingError(f"{where}：开关 {key!r} 不在 elements.switches 中")
        return
    kind, ident = key.split(":", 1)
    if kind in ("line", "trafo"):
        b.index(kind, ident)
    elif kind == "tie":
        if ident not in ids:
            raise BindingError(f"{where}：母联 {ident!r} 不在 elements.switches 中")
    elif kind == "infeed":
        names = {n for p in b.binding["elements"]["pcc"] for n in (p.get("switches") or [p.get("switch")]) if n}
        if ident not in names:
            raise BindingError(f"{where}：{ident!r} 不是并网点进线开关")
    elif kind == "source":
        if ident not in {s["id"] for s in b.binding["elements"]["sources"]}:
            raise BindingError(f"{where}：电源 {ident!r} 未定义")
    else:
        raise BindingError(f"{where}：事故类别 {kind!r} 无效（infeed、line、trafo、tie、source）")

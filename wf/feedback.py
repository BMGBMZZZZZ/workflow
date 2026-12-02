"""Stage S3d: write power-flow results back into the scenario as fsm-mg ``powerFlowResult``.

fsm-mg 核对回传与帧一一对应（state_machine.cjs ``POWERFLOW_SECTION_MISMATCH``）：岛号、时刻、
事件号与步号须与所在帧一致。回传规则：

* 代表点恰好是某输入帧之后的区间 → 写入该帧；
* 代表点是整步计时边界（timer@t，t 为 stepMin 的整数倍）→ 新增只含回传的帧 ``pf@t``；
* 代表点起于派生时刻（如 SOC 下穿时刻）→ 不回传，只在报告中给出结果，避免在解析时刻插帧扰动回放；
* 黑启动（B）断面、带 ``bsFeedback`` 的帧 → 不回传（黑启动步骤校核另有语义）。

fsm-mg 对普通运行点“未收敛”按 ``POWERFLOW_NOT_CONVERGED`` 停算，这是有意的：不能求解的运行点不能
作为已核运行点。因此未收敛结果照实回传，第三遍回放会在该点停算并在不变量对比中标明。
"""

from __future__ import annotations

import copy
import math
from typing import Any


def _pf_result(island_id: str, time_min: float, event_id: str, row: dict) -> dict:
    return {
        "islandId": island_id, "timeMin": time_min, "eventId": event_id, "stepId": None,
        "converged": bool(row["converged"]), "solver": row["solver"], "iterations": int(row["iterations"]),
        "violations": [{"element": v["element"], "quantity": v["quantity"], "value": float(v["value"]),
                        "limit": float(v["limit"])} for v in row.get("violations", [])],
    }


def _regular_step(t: float, step: float) -> bool:
    k = round(t / step)
    return k * step == t


def inject(scenario: dict, pf_rows: list[dict]) -> tuple[dict, dict]:
    out = copy.deepcopy(scenario)
    island, step = out["islandId"], float(out["stepMin"])
    frames = {(e["id"], e["timeMin"]): e for e in out.get("events", [])}
    times = {e["timeMin"] for e in out.get("events", [])}
    log: dict[str, Any] = {"attached": [], "added": [], "skipped": []}
    for row in pf_rows:
        t, eid = row["timeMin"], row.get("eventId") or ""
        why = None
        if row.get("mode") == "B":
            why = "黑启动断面不回传"
        elif not isinstance(row.get("iterations"), int) or row["iterations"] <= 0 or "converged" not in row:
            why = "缺少迭代次数或收敛状态（fsm-mg 要求 iterations 为正整数）"
        elif not row.get("converged") and not row.get("iterations"):
            why = "求解失败且无迭代信息"
        if why:
            row["feedback"] = {"status": "skipped", "reason": why}
            log["skipped"].append({"timeMin": t, "eventId": eid, "reason": why})
            continue
        frame = frames.get((eid, t))
        if frame is not None:
            if frame.get("bsFeedback") is not None:
                why = "该帧含 bsFeedback（黑启动步骤校核）"
            elif frame.get("powerFlowResult") is not None:
                why = "源场景该帧已有 powerFlowResult"
        if why:
            row["feedback"] = {"status": "skipped", "reason": why}
            log["skipped"].append({"timeMin": t, "eventId": eid, "reason": why})
            continue
        if frame is not None:
            frame["powerFlowResult"] = _pf_result(island, t, eid, row)
            row["feedback"] = {"status": "attached", "frameId": eid}
            log["attached"].append({"timeMin": t, "eventId": eid})
        elif eid.startswith("timer@") and _regular_step(t, step) and t not in times and math.isfinite(t):
            fid = f"pf@{t:g}"
            out.setdefault("events", []).append({"id": fid, "timeMin": t, "powerFlowResult": _pf_result(island, t, fid, row)})
            times.add(t)
            row["feedback"] = {"status": "added", "frameId": fid}
            log["added"].append({"timeMin": t, "eventId": fid})
        else:
            why = "代表点起于派生时刻（非输入帧、非整步边界），不插帧"
            row["feedback"] = {"status": "skipped", "reason": why}
            log["skipped"].append({"timeMin": t, "eventId": eid, "reason": why})
    out["events"] = sorted(out.get("events", []), key=lambda e: e["timeMin"])
    return out, log

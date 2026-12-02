"""Stage S2: replay a scenario with the fsm-mg command line (TR4 V1.8).

fsm-mg 的退出码：0 回放完成；2 事件未决，仍返回已核轨迹；1 输入、模型校验或读写出错。
本模块只调用其公开 CLI（bin/fsm-mg.cjs），不引用内部模块，避免与其版本细节耦合。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from .util import read_json, write_json


class FsmError(RuntimeError):
    pass


def node_version() -> str | None:
    node = shutil.which("node")
    if not node:
        return None
    return subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip() or None


def replay(fsm_repo: Path, scenario: dict[str, Any], scenario_path: Path, result_path: Path) -> dict[str, Any]:
    """Write ``scenario`` to ``scenario_path``, replay it, return the result dict.

    The result carries an extra key ``_exitCode`` (0 or 2). Exit code 1 raises.
    """
    node = shutil.which("node")
    if not node:
        raise FsmError("node 不在 PATH 中；fsm-mg 需要 Node.js 22 或更高版本")
    cli = Path(fsm_repo) / "bin" / "fsm-mg.cjs"
    if not cli.is_file():
        raise FsmError(f"找不到 fsm-mg 命令行入口：{cli}")
    write_json(scenario_path, scenario)
    result_path = Path(result_path)
    if result_path.exists():
        # fsm-mg 以 'wx' 方式写结果，不覆盖已有文件。
        result_path.unlink()
    proc = subprocess.run([node, str(cli), str(scenario_path), "--output", str(result_path)],
                          capture_output=True, text=True, encoding="utf-8")
    if proc.returncode not in (0, 2) or not result_path.is_file():
        raise FsmError(f"fsm-mg 退出码 {proc.returncode}：{(proc.stderr or proc.stdout).strip()[:2000]}")
    result = read_json(result_path)
    result["_exitCode"] = proc.returncode
    return result


def trajectory_signature(result: dict[str, Any]) -> dict[str, Any]:
    """What must not change when only network descriptors or feedback are added."""
    return {
        "status": result.get("status"),
        "throughMin": result.get("throughMin"),
        "transitions": [(t.get("timeMin"), t.get("rule"), t.get("status"), t.get("before", {}).get("mode") if isinstance(t.get("before"), dict) else None)
                        for t in result.get("transitions", [])],
        "totals": result.get("totals", {}),
        "modeHours": result.get("modeHours", {}),
    }


def compare_trajectories(a: dict[str, Any], b: dict[str, Any], tol: float = 1e-9) -> list[str]:
    """Differences between two replays that should be the same physical trajectory."""
    sa, sb = trajectory_signature(a), trajectory_signature(b)
    diffs: list[str] = []
    for key in ("status", "throughMin"):
        if sa[key] != sb[key]:
            diffs.append(f"{key}: {sa[key]} → {sb[key]}")
    if len(sa["transitions"]) != len(sb["transitions"]):
        diffs.append(f"transitions: {len(sa['transitions'])} → {len(sb['transitions'])} 条")
    else:
        for i, (x, y) in enumerate(zip(sa["transitions"], sb["transitions"])):
            if x[1:] != y[1:] or abs((x[0] or 0) - (y[0] or 0)) > tol:
                diffs.append(f"transitions[{i}]: {x} → {y}")
                break
    for group in ("totals", "modeHours"):
        for k in sorted(set(sa[group]) | set(sb[group])):
            va, vb = sa[group].get(k), sb[group].get(k)
            if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
                if abs(va - vb) > tol:
                    diffs.append(f"{group}.{k}: {va} → {vb}")
            elif va != vb:
                diffs.append(f"{group}.{k}: {va} → {vb}")
    return diffs

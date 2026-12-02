"""Small helpers shared by the stages: canonical hashing and JSON files."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any


def canonical(obj: Any) -> str:
    """JSON text that does not depend on key order or float noise below 1e-12."""

    def clean(x: Any) -> Any:
        if hasattr(x, "item") and not isinstance(x, (str, bytes, dict, list, tuple)):
            x = x.item()  # numpy / pandas scalars
        if isinstance(x, float):
            if math.isnan(x):
                return "NaN"
            return float(f"{x:.12g}")
        if isinstance(x, dict):
            return {str(k): clean(v) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            return [clean(v) for v in x]
        return x

    return json.dumps(clean(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def short_hash(prefix: str, obj: Any, n: int = 16) -> str:
    return f"{prefix}-{hashlib.sha256(canonical(obj).encode()).hexdigest()[:n]}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> Any:
    # fsm-mg 的示例可能带 UTF-8 BOM。
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path: Path, obj: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, allow_nan=False) + "\n", encoding="utf-8")
    return path


def finite(x: Any) -> float | None:
    """A float for JSON, or None for NaN/inf (JSON has no NaN)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None

"""Contract checks: every hand-off between repos is validated against contracts/*.schema.json."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from .util import read_json

CONTRACTS = Path(__file__).resolve().parent.parent / "contracts"


@lru_cache(maxsize=None)
def _validator(name: str):
    from jsonschema import Draft202012Validator

    schema = read_json(CONTRACTS / f"{name}.schema.json")
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def errors(obj: Any, name: str, limit: int = 20) -> list[str]:
    out = []
    for e in sorted(_validator(name).iter_errors(obj), key=lambda e: list(e.absolute_path)):
        path = "/".join(str(p) for p in e.absolute_path) or "(root)"
        out.append(f"{path}: {e.message}")
        if len(out) >= limit:
            break
    return out


def require(obj: Any, name: str, what: str) -> None:
    errs = errors(obj, name)
    if errs:
        raise ValueError(f"{what} 不符合契约 {name}：\n  " + "\n  ".join(errs))

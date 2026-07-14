"""Backend-neutral execution identity used by checkpoints and reports."""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any


def strict_json_value(value: Any, *, label: str = "runtime artifact") -> Any:
    """Return a detached JSON-native value without weakening strictness."""
    if value is None or type(value) in {str, int, bool}:
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError(f"{label} contains a non-finite number")
        return value
    if isinstance(value, Mapping):
        return {
            str(key): strict_json_value(item, label=label)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [strict_json_value(item, label=label) for item in value]
    raise ValueError(f"{label} contains unsupported type {type(value).__name__}")


def strategy_execution_identity(strategy: Any) -> dict[str, Any]:
    """Return exact Bundle and environment identity, when the strategy has it."""
    bundle_sha256 = str(getattr(strategy, "bundle_sha256", "") or "")
    environment = getattr(strategy, "execution_environment", None)
    return {
        "bundleSha256": bundle_sha256,
        "environmentFingerprint": (
            strict_json_value(environment, label="execution environment fingerprint")
            if environment is not None
            else None
        ),
    }


__all__ = [
    "strategy_execution_identity",
    "strict_json_value",
]

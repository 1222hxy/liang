"""Strict-JSON checkpoint helpers for the standard bar runtime."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
import hashlib
import json
import math
from typing import Any

from ..futures.position import FuturesAccount


RUNTIME_CHECKPOINT_ENGINE = "liang-runtime-bar"
RUNTIME_CHECKPOINT_VERSION = 2


def json_clone(value: Any, *, label: str) -> Any:
    """Round-trip through strict JSON and return a detached native value."""
    try:
        encoded = json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be strict JSON: {exc}") from exc
    return json.loads(encoded)


def checkpoint_fingerprint(value: Any) -> str:
    """Stable SHA-256 over JSON-native input data."""
    try:
        encoded = json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"checkpoint input data must be strict JSON: {exc}") from exc
    return hashlib.sha256(encoded).hexdigest()


def config_fingerprint(config: Any) -> str:
    """Detect a resume attempt against a materially different engine config."""
    value = asdict(config) if is_dataclass(config) else config
    return checkpoint_fingerprint(_normalize_config_value(value))


def _normalize_config_value(value: Any) -> Any:
    """Canonicalize config-only values such as an unbounded ``inf`` cap."""
    if isinstance(value, float) and not math.isfinite(value):
        if math.isnan(value):
            label = "nan"
        elif value > 0:
            label = "positive-infinity"
        else:
            label = "negative-infinity"
        return {"__liangNonFiniteFloat__": label}
    if isinstance(value, dict):
        return {
            key: _normalize_config_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_normalize_config_value(item) for item in value]
    return value


def normalize_checkpoint(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(snapshot, Mapping):
        raise ValueError("resume_from must be a runtime checkpoint JSON object")
    normalized = json_clone(dict(snapshot), label="runtime checkpoint")
    if normalized.get("engine") != RUNTIME_CHECKPOINT_ENGINE:
        raise ValueError("checkpoint engine does not match the runtime bar engine")
    if normalized.get("version") != RUNTIME_CHECKPOINT_VERSION:
        raise ValueError("unsupported runtime checkpoint version")
    expected = {"engine", "version", "identity", "sharedKernel", "driverState"}
    if set(normalized) != expected:
        raise ValueError("runtime checkpoint fields differ from the version-two contract")
    for field in ("identity", "sharedKernel", "driverState"):
        if not isinstance(normalized.get(field), dict):
            raise ValueError(f"runtime checkpoint {field} must be an object")
    return normalized


def snapshot_account(account: FuturesAccount) -> dict[str, Any]:
    """Capture every mutable ledger field needed for deterministic continuation."""
    return {
        "version": 2,
        "multiSymbolMode": account.multi_symbol_mode,
        "legacySymbol": account._legacy_symbol,
        "sharedKernel": account._kernel.snapshot(),
        "ledgerSequence": account._ledger_sequence,
        "leverageBySymbol": dict(sorted(account.leverage_by_symbol.items())),
        "trades": json_clone(account.trades, label="account trades"),
        "fundingEvents": json_clone(
            account.funding_events,
            label="account funding events",
        ),
        "liquidationCount": account.liquidation_count,
        "totalLiquidationFees": account.total_liquidation_fees,
        "liquidationEvents": json_clone(
            account.liquidation_events,
            label="account liquidation events",
        ),
        "maxLeverageUsed": account.max_leverage_used,
    }


def restore_account(account: FuturesAccount, snapshot: Mapping[str, Any]) -> None:
    """Restore a ledger into an already configured account instance."""
    state = json_clone(dict(snapshot), label="account checkpoint")
    if state.get("version") != 2:
        raise ValueError("unsupported account checkpoint version")
    if bool(state.get("multiSymbolMode")) != account.multi_symbol_mode:
        raise ValueError("checkpoint account mode does not match runtime config")
    shared_kernel = state.get("sharedKernel")
    if not isinstance(shared_kernel, Mapping):
        raise ValueError("checkpoint account sharedKernel must be an object")
    account._kernel.restore(shared_kernel)
    account._ledger = account._kernel.ledger
    account.positions = account._kernel.positions
    account.isolated_balances = account._kernel.isolated_balances
    account._sync_kernel_state()
    account._ledger_sequence = int(state.get("ledgerSequence", 0))
    account.leverage_by_symbol.clear()
    account.leverage_by_symbol.update({
        str(symbol): float(value)
        for symbol, value in dict(state.get("leverageBySymbol") or {}).items()
    })
    account._legacy_symbol = str(state.get("legacySymbol") or "")
    account.trades.clear()
    account.trades.extend(state.get("trades") or [])
    account.funding_events.clear()
    account.funding_events.extend(state.get("fundingEvents") or [])
    account.liquidation_count = int(state.get("liquidationCount", 0))
    account.total_liquidation_fees = float(
        state.get("totalLiquidationFees", 0.0)
    )
    account.liquidation_events.clear()
    account.liquidation_events.extend(state.get("liquidationEvents") or [])
    account.max_leverage_used = float(state.get("maxLeverageUsed", 0.0))


__all__ = [
    "RUNTIME_CHECKPOINT_ENGINE",
    "RUNTIME_CHECKPOINT_VERSION",
    "checkpoint_fingerprint",
    "config_fingerprint",
    "json_clone",
    "normalize_checkpoint",
    "restore_account",
    "snapshot_account",
]

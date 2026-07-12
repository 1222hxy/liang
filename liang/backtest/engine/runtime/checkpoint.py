"""Strict-JSON checkpoint helpers for the standard bar runtime."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
import hashlib
import json
import math
from typing import Any

from ..futures.position import FuturesAccount, FuturesPosition


RUNTIME_CHECKPOINT_ENGINE = "liang-runtime-bar"
RUNTIME_CHECKPOINT_VERSION = 1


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
    return normalized


def snapshot_account(account: FuturesAccount) -> dict[str, Any]:
    """Capture every mutable ledger field needed for deterministic continuation."""
    return {
        "version": 1,
        "multiSymbolMode": account.multi_symbol_mode,
        "legacySymbol": account._legacy_symbol,
        "walletBalance": account.wallet_balance,
        "leverageBySymbol": dict(sorted(account.leverage_by_symbol.items())),
        "positions": {
            symbol: asdict(position)
            for symbol, position in sorted(account.positions.items())
        },
        "trades": json_clone(account.trades, label="account trades"),
        "totalFees": account.total_fees,
        "totalSlippage": account.total_slippage,
        "totalPrecisionLoss": account.total_precision_loss,
        "totalFunding": account.total_funding,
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
    if state.get("version") != 1:
        raise ValueError("unsupported account checkpoint version")
    if bool(state.get("multiSymbolMode")) != account.multi_symbol_mode:
        raise ValueError("checkpoint account mode does not match runtime config")
    positions = state.get("positions")
    if not isinstance(positions, dict):
        raise ValueError("checkpoint account positions must be an object")

    account.wallet_balance = float(state["walletBalance"])
    account.leverage_by_symbol.clear()
    account.leverage_by_symbol.update({
        str(symbol): float(value)
        for symbol, value in dict(state.get("leverageBySymbol") or {}).items()
    })
    account._legacy_symbol = str(state.get("legacySymbol") or "")
    account.positions.clear()
    account.positions.update({
        str(symbol): FuturesPosition(**row)
        for symbol, row in positions.items()
    })
    account.trades.clear()
    account.trades.extend(state.get("trades") or [])
    account.total_fees = float(state.get("totalFees", 0.0))
    account.total_slippage = float(state.get("totalSlippage", 0.0))
    account.total_precision_loss = float(state.get("totalPrecisionLoss", 0.0))
    account.total_funding = float(state.get("totalFunding", 0.0))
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

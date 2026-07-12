"""Authoritative position-risk reconciliation records for the R2 ledger."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .contracts import RiskScope


@dataclass(frozen=True, slots=True, kw_only=True)
class PositionRiskUpdate:
    scope: RiskScope
    account_id: str
    strategy_id: str | None
    symbol: str | None
    position_risk_amount: Decimal
    unprotected_position_risk_amount: Decimal
    gross_position_notional_amount: Decimal

    def __post_init__(self) -> None:
        if self.scope not in {
            RiskScope.ACCOUNT,
            RiskScope.STRATEGY,
            RiskScope.SYMBOL,
        }:
            raise ValueError("position risk update only supports account, strategy, or symbol")
        _require_id(self.account_id, "account_id")
        if self.strategy_id is not None:
            _require_id(self.strategy_id, "strategy_id")
        if self.symbol is not None:
            _require_id(self.symbol, "symbol")
            if self.symbol != self.symbol.upper():
                raise ValueError("symbol must use canonical uppercase spelling")
        if self.scope is RiskScope.ACCOUNT and (
            self.strategy_id is not None or self.symbol is not None
        ):
            raise ValueError("account position update cannot include strategy or symbol")
        if self.scope is RiskScope.STRATEGY and (
            self.strategy_id is None or self.symbol is not None
        ):
            raise ValueError("strategy position update requires only strategy_id")
        if self.scope is RiskScope.SYMBOL and self.symbol is None:
            raise ValueError("symbol position update requires symbol")
        for label, value in (
            ("position_risk_amount", self.position_risk_amount),
            ("unprotected_position_risk_amount", self.unprotected_position_risk_amount),
            ("gross_position_notional_amount", self.gross_position_notional_amount),
        ):
            if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
                raise ValueError(f"{label} must be a non-negative finite Decimal")


@dataclass(frozen=True, slots=True, kw_only=True)
class PositionRiskReconciliationEvent:
    event_id: str
    ledger_sequence: int
    source_version: str
    updates: tuple[PositionRiskUpdate, ...]
    occurred_at_ms: int

    def __post_init__(self) -> None:
        _require_id(self.event_id, "event_id")
        if type(self.ledger_sequence) is not int or self.ledger_sequence <= 0:
            raise ValueError("ledger_sequence must be a positive integer")
        _require_id(self.source_version, "source_version")
        if not isinstance(self.updates, tuple) or not self.updates:
            raise ValueError("position reconciliation updates must be a non-empty tuple")
        if any(not isinstance(update, PositionRiskUpdate) for update in self.updates):
            raise ValueError("position reconciliation contains an invalid update")
        keys = tuple(position_update_key(update) for update in self.updates)
        if len(set(keys)) != len(keys):
            raise ValueError("position reconciliation update keys must be unique")
        scopes = {update.scope for update in self.updates}
        if not {
            RiskScope.ACCOUNT,
            RiskScope.STRATEGY,
            RiskScope.SYMBOL,
        }.issubset(scopes):
            raise ValueError("position reconciliation requires account, strategy, and symbol scopes")
        account_ids = {update.account_id for update in self.updates}
        if len(account_ids) != 1:
            raise ValueError("position reconciliation must target one account")
        if type(self.occurred_at_ms) is not int or self.occurred_at_ms < 0:
            raise ValueError("occurred_at_ms must be a non-negative UTC epoch millisecond")


def position_update_key(update: PositionRiskUpdate) -> tuple[str, str, str, str, str]:
    return (
        update.scope.value,
        update.account_id,
        update.strategy_id or "",
        update.symbol or "",
        "",
    )


def _require_id(value: str, label: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{label} must be a non-empty trimmed string")


__all__ = [
    "PositionRiskReconciliationEvent",
    "PositionRiskUpdate",
    "position_update_key",
]

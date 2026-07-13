"""Fail-closed safety configuration for live exchange access."""

from __future__ import annotations

from dataclasses import dataclass
import math
import os

from .modes import TradingMode


LIVE_CONFIRMATION_PHRASE = "ENABLE_LIANG_LIVE_TRADING"


class LiveTradingDisabled(RuntimeError):
    pass


@dataclass(frozen=True)
class LiveTradingSafety:
    enabled: bool = False
    confirmation_phrase: str = ""
    max_order_notional: float | None = None
    max_leverage: float | None = None

    @classmethod
    def from_env(cls) -> "LiveTradingSafety":
        return cls(
            enabled=_env_bool("LIANG_LIVE_TRADING_ENABLED"),
            confirmation_phrase=os.getenv("LIANG_LIVE_CONFIRMATION", ""),
            max_order_notional=_env_optional_float("LIANG_LIVE_MAX_ORDER_NOTIONAL"),
            max_leverage=_env_optional_float("LIANG_LIVE_MAX_LEVERAGE"),
        )

    def validate_mode(self, mode: TradingMode) -> None:
        if mode is not TradingMode.LIVE:
            return
        if not self.enabled:
            raise LiveTradingDisabled(
                "Live trading is disabled. Set LIANG_LIVE_TRADING_ENABLED=true explicitly."
            )
        if self.confirmation_phrase != LIVE_CONFIRMATION_PHRASE:
            raise LiveTradingDisabled(
                "Live trading confirmation is missing or invalid. "
                f"Set LIANG_LIVE_CONFIRMATION={LIVE_CONFIRMATION_PHRASE}."
            )
        if not _positive_finite(self.max_order_notional):
            raise LiveTradingDisabled(
                "Live trading requires a positive LIANG_LIVE_MAX_ORDER_NOTIONAL safety limit."
            )
        if not _positive_finite(self.max_leverage):
            raise LiveTradingDisabled(
                "Live trading requires a positive LIANG_LIVE_MAX_LEVERAGE safety limit."
            )
        if float(self.max_leverage) > 125.0:
            raise LiveTradingDisabled("LIANG_LIVE_MAX_LEVERAGE cannot exceed 125.")

    def validate_write(
        self,
        mode: TradingMode,
        *,
        confirmation: str | None,
        order_notional: float | None = None,
        leverage: float | None = None,
        reduces_exposure: bool = False,
        requires_order_notional: bool = True,
    ) -> None:
        if mode is not TradingMode.LIVE:
            return
        self.validate_mode(mode)
        if confirmation != LIVE_CONFIRMATION_PHRASE:
            raise LiveTradingDisabled(
                "Live write refused: liveConfirmation must contain the configured confirmation phrase."
            )
        if requires_order_notional and not reduces_exposure and order_notional is None:
            raise LiveTradingDisabled(
                "Live opening orders require an explicit calculable order notional."
            )
        if order_notional is not None:
            if not _positive_finite(order_notional):
                raise LiveTradingDisabled("Live order notional must be positive and finite.")
            if float(order_notional) > float(self.max_order_notional):
                raise LiveTradingDisabled("Live order exceeds LIANG_LIVE_MAX_ORDER_NOTIONAL.")
        if leverage is not None:
            if not _positive_finite(leverage):
                raise LiveTradingDisabled("Live leverage must be positive and finite.")
            if float(leverage) > float(self.max_leverage):
                raise LiveTradingDisabled("Live leverage exceeds LIANG_LIVE_MAX_LEVERAGE.")


def reject_backtest_network_mode(mode: TradingMode) -> None:
    if mode is TradingMode.BACKTEST:
        raise ValueError("Backtest mode cannot create a network exchange adapter.")


def _env_bool(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _env_optional_float(name: str) -> float | None:
    value = os.getenv(name)
    if value is None or not value.strip():
        return None
    try:
        return float(value)
    except ValueError as exc:
        raise LiveTradingDisabled(f"{name} must be a number.") from exc


def _positive_finite(value: float | None) -> bool:
    return value is not None and math.isfinite(float(value)) and float(value) > 0.0


__all__ = [
    "LIVE_CONFIRMATION_PHRASE",
    "LiveTradingDisabled",
    "LiveTradingSafety",
    "reject_backtest_network_mode",
]

"""Shared futures account configuration and report finalization.

This module is infrastructure shared by the standard strategy runtime and the
frozen declarative futures runner. It deliberately contains no strategy loop or
matching policy, so the runtime never needs to import a legacy runner.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..broker import CostModel, ExchangeRules
from ..metrics import (
    average_exposure,
    bars_per_year,
    calmar_ratio,
    max_drawdown,
    per_bar_returns,
    sharpe_ratio,
    sortino_ratio,
    trade_stats,
    turnover,
)


@dataclass
class FuturesEngineConfig:
    initial_capital: float = 10_000.0
    interval_seconds: float = 3600.0
    rules: ExchangeRules = field(default_factory=ExchangeRules)
    cost: CostModel = field(default_factory=CostModel)
    leverage: float = 1.0
    margin_mode: str = "cross"
    position_mode: str = "one_way"
    max_position_fraction: float = 1.0
    max_total_exposure: float = 1.0
    max_drawdown_stop: float | None = None
    max_hold_bars: int | None = None
    fill_latency_bars: int = 0
    max_participation: float = 1.0
    market_fill_policy: str = "bar_participation"
    risk_max_leverage: float = 125.0
    risk_max_open_orders: int | None = None
    risk_max_order_notional: float | None = None
    risk_max_symbol_notional: float | None = None
    risk_max_total_notional: float | None = None
    rules_by_symbol: dict[str, ExchangeRules] = field(default_factory=dict)
    funding_rates_by_symbol: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    funding_metadata_by_symbol: dict[str, dict[str, Any]] = field(default_factory=dict)
    maintenance_brackets_by_symbol: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    bracket_metadata_by_symbol: dict[str, dict[str, Any]] = field(default_factory=dict)
    mark_price_bars_by_symbol: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    mark_price_metadata_by_symbol: dict[str, dict[str, Any]] = field(default_factory=dict)
    funding_enabled: bool = False
    funding_rates: list[dict[str, Any]] = field(default_factory=list)
    funding_metadata: dict[str, Any] = field(default_factory=dict)
    maintenance_brackets: list[dict[str, Any]] = field(default_factory=list)
    bracket_metadata: dict[str, Any] = field(default_factory=dict)
    mark_price_bars: list[dict[str, Any]] = field(default_factory=list)
    mark_price_metadata: dict[str, Any] = field(default_factory=dict)
    liquidation_insurance_fee: float = 0.005
    market_type: str = "futures"


@dataclass
class FuturesEngineResult:
    final_capital: float
    equity_series: list[dict[str, Any]]
    drawdown_series: list[dict[str, Any]]
    exposure_series: list[dict[str, Any]]
    leverage_series: list[dict[str, Any]]
    markers: list[dict[str, Any]]
    trades: list[dict[str, Any]]
    orders: list[dict[str, Any]]
    indicator_series: dict[str, list[dict[str, Any]]]
    total_fees: float
    total_slippage: float
    total_precision_loss: float
    metrics: dict[str, Any]
    futures: dict[str, Any]
    events: list[dict[str, Any]]


def finalize_futures_result(
    account: Any,
    config: FuturesEngineConfig,
    equity_series: list[dict[str, Any]],
    drawdown_series: list[dict[str, Any]],
    exposure_series: list[dict[str, Any]],
    leverage_series: list[dict[str, Any]],
    markers: list[dict[str, Any]],
    orders: list[dict[str, Any]],
    indicator_accum: dict[str, list[dict[str, Any]]],
    *,
    mark_price_audit: dict[str, Any] | None = None,
) -> FuturesEngineResult:
    """Build the normalized futures result without owning an execution loop."""
    initial = config.initial_capital
    final = equity_series[-1]["value"] if equity_series else initial
    returns = per_bar_returns(equity_series)
    ppy = bars_per_year(config.interval_seconds)
    max_dd, max_dd_amount, dd_duration = max_drawdown(equity_series)
    period_days = max(
        (equity_series[-1]["time"] - equity_series[0]["time"]) / 86400,
        1 / 24,
    ) if len(equity_series) >= 2 else 1 / 24
    total_return = (final / initial - 1) if initial else 0.0
    stats = trade_stats(account.trades)

    metrics = {
        "sharpeRatio": round(sharpe_ratio(returns, ppy), 6),
        "sortinoRatio": round(sortino_ratio(returns, ppy), 6),
        "calmarRatio": round(calmar_ratio(total_return, period_days, max_dd), 6),
        "maxDrawdown": round(max_dd, 6),
        "maxDrawdownAmount": round(max_dd_amount, 6),
        "maxDrawdownDurationBars": dd_duration,
        "exposure": average_exposure(exposure_series),
        "turnover": turnover(account.trades, initial),
        "totalReturn": round(total_return, 6),
        **stats,
    }
    mark_audit = dict(mark_price_audit or {})
    mark_bar_count = int(mark_audit.get("barCount", 0))
    mark_fallback_count = int(mark_audit.get("fallbackBarCount", 0))
    mark_fallback_ratio = (
        float(mark_audit.get("fallbackRatio", 0.0))
        if mark_bar_count else 0.0
    )
    symbol_brackets_modelled = bool(config.maintenance_brackets_by_symbol) and all(
        config.maintenance_brackets_by_symbol.values()
    )
    symbol_mark_prices_modelled = bool(config.mark_price_bars_by_symbol) and all(
        config.mark_price_bars_by_symbol.values()
    )
    funding_interval = _metadata_value(
        config.funding_metadata_by_symbol,
        "settlementIntervalHours",
        mixed=None,
    ) if config.funding_metadata_by_symbol else config.funding_metadata.get(
        "settlementIntervalHours"
    )
    bracket_source = (
        _metadata_value(
            config.bracket_metadata_by_symbol, "source", mixed="mixed"
        )
        if config.bracket_metadata_by_symbol
        else config.bracket_metadata.get("source")
    )
    if bracket_source is None and symbol_brackets_modelled:
        bracket_source = "per-symbol"
    mark_price_source = (
        _metadata_value(
            config.mark_price_metadata_by_symbol, "source", mixed="mixed"
        )
        if config.mark_price_metadata_by_symbol
        else config.mark_price_metadata.get("source")
    )
    if mark_price_source is None and symbol_mark_prices_modelled:
        mark_price_source = "per-symbol"
    if config.mark_price_metadata_by_symbol:
        mark_symbols = (
            set(config.mark_price_bars_by_symbol)
            | set(config.mark_price_metadata_by_symbol)
        )
        configured_mark_fallback = any(
            bool(config.mark_price_metadata_by_symbol.get(symbol, {}).get(
                "fallback",
                not config.mark_price_bars_by_symbol.get(symbol),
            ))
            for symbol in mark_symbols
        )
    else:
        configured_mark_fallback = bool(config.mark_price_metadata.get(
            "fallback",
            not (config.mark_price_bars or symbol_mark_prices_modelled),
        ))
    mark_fallback = bool(
        mark_fallback_count
        or configured_mark_fallback
    )
    liquidation_modelled = bool(getattr(
        account,
        "liquidation_modelled",
        (
            symbol_brackets_modelled
            if config.maintenance_brackets_by_symbol
            else bool(config.maintenance_brackets)
        ),
    ))
    futures = {
        "market": "futures",
        "leverage": round(config.leverage, 4),
        "marginMode": config.margin_mode,
        "longTrades": sum(1 for trade in account.trades if trade["direction"] == "LONG"),
        "shortTrades": sum(1 for trade in account.trades if trade["direction"] == "SHORT"),
        "totalFunding": round(account.total_funding, 8),
        "fundingModelled": config.funding_enabled,
        "fundingIntervalHours": funding_interval,
        "liquidationCount": account.liquidation_count,
        "totalLiquidationFees": round(account.total_liquidation_fees, 8),
        "liquidationModelled": liquidation_modelled,
        "bracketSource": bracket_source or "engine-default",
        "markPriceSource": mark_price_source or "ordinary-ohlc-fallback",
        "markPriceFallback": mark_fallback,
        "markPriceBarCount": mark_bar_count,
        "markPriceFallbackBarCount": mark_fallback_count,
        "markPriceFallbackRatio": round(mark_fallback_ratio, 8),
        "maxLeverageUsed": round(account.max_leverage_used, 6),
    }
    return FuturesEngineResult(
        final_capital=round(final, 6),
        equity_series=equity_series,
        drawdown_series=drawdown_series,
        exposure_series=exposure_series,
        leverage_series=leverage_series,
        markers=markers,
        trades=account.trades,
        orders=orders,
        indicator_series={name: points for name, points in indicator_accum.items()},
        total_fees=round(account.total_fees, 6),
        total_slippage=round(account.total_slippage, 6),
        total_precision_loss=round(account.total_precision_loss, 6),
        metrics=metrics,
        futures=futures,
        events=sorted(
            [*account.funding_events, *account.liquidation_events],
            key=lambda event: int(event.get("time", 0)),
        ),
    )


def _metadata_value(
    metadata_by_symbol: dict[str, dict[str, Any]],
    key: str,
    *,
    mixed: Any,
) -> Any:
    values = [metadata.get(key) for metadata in metadata_by_symbol.values()]
    present = {value for value in values if value is not None}
    if len(present) == 1 and all(value is not None for value in values):
        return next(iter(present))
    return mixed if present else None


__all__ = ["FuturesEngineConfig", "FuturesEngineResult", "finalize_futures_result"]

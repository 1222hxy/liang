"""Strategy simulation dispatch across spot, futures, runtime, and script engines."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .datasets import interval_seconds


def _runtime_artifacts_from_result(runtime: Any) -> dict[str, Any]:
    run_config = getattr(runtime, "run_config", None)
    return {
        "runConfig": run_config.to_dict() if run_config is not None else None,
        "driver": dict(getattr(runtime, "driver", {}) or {}),
        "strategyIdentity": dict(
            getattr(runtime, "strategy_identity", {}) or {}
        ),
        "riskCapabilityStatus": str(
            getattr(runtime, "risk_capability_status", "active")
        ),
        "riskEnforcementStatus": str(
            getattr(runtime, "risk_enforcement_status", "unavailable")
        ),
        "riskEvidence": getattr(runtime, "risk_evidence", None),
        "riskEvidenceError": str(
            getattr(runtime, "risk_evidence_error", "") or ""
        ),
    }


def _primary_bar_series(
    bars: list[dict[str, Any]] | dict[str, list[dict[str, Any]]],
    primary_symbol: str,
) -> list[dict[str, Any]]:
    if not isinstance(bars, dict):
        return bars
    primary = str(primary_symbol).strip().upper()
    if not primary:
        primary = sorted(str(key).strip().upper() for key in bars)[0]
    normalized = {str(key).strip().upper(): rows for key, rows in bars.items()}
    try:
        return normalized[primary]
    except KeyError as exc:
        raise ValueError(f"primary symbol {primary!r} has no price bars") from exc


def simulate_strategy(
    *,
    bars: list[dict[str, Any]] | dict[str, list[dict[str, Any]]],
    strategy: dict[str, Any],
    initial_capital: float,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Run a strategy and adapt its result to the report shape.

    Runtime and script interfaces use the standard runtime. Existing declarative
    presets still route through frozen compatibility runners until migrated.
    """
    from ..engine.broker import CostModel, ExchangeRules
    from ..engine.runner import EngineConfig, run_backtest
    from ..engine.strategy import create_strategy

    interface = strategy.get("interface") or strategy.get("parameters", {}).get("interface")
    if interface == "runtime":
        return _simulate_runtime_strategy(
            bars=bars, strategy=strategy, initial_capital=initial_capital, on_progress=on_progress
        )
    if interface in {"script", "ctx-v1"}:
        return _simulate_script_strategy(
            bars=bars, strategy=strategy, initial_capital=initial_capital, on_progress=on_progress
        )

    if isinstance(bars, dict):
        raise ValueError("multi-symbol bars require a runtime or script strategy")

    market = strategy.get("market") or strategy.get("parameters", {}).get("market") or "spot"
    if market == "futures":
        return _simulate_futures_strategy(
            bars=bars, strategy=strategy, initial_capital=initial_capital, on_progress=on_progress
        )

    params = strategy["parameters"]
    interval = strategy.get("_interval") or bars[0].get("interval") or "1h"
    engine_strategy = create_strategy(strategy["id"], params)

    rules = ExchangeRules(
        tick_size=float(params.get("tickSize", 0.01)),
        step_size=float(params.get("stepSize", 0.00001)),
        min_notional=float(params.get("minNotional", 0.0)),
    )
    cost = CostModel(
        maker_fee=float(params.get("makerFee", params.get("feeRate", 0.001))),
        taker_fee=float(params.get("takerFee", params.get("feeRate", 0.001))),
        slippage_model=str(params.get("slippageModel", "percent")),
        slippage_rate=float(params.get("slippageRate", 0.0005)),
        buy_slippage_rate=_optional_float_param(params, "buySlippageRate"),
        sell_slippage_rate=_optional_float_param(params, "sellSlippageRate"),
        volume_impact=float(params.get("volumeImpact", 0.5)),
    )
    config = EngineConfig(
        initial_capital=float(initial_capital),
        interval_seconds=float(interval_seconds(interval)),
        rules=rules,
        cost=cost,
        max_position_fraction=float(params.get("capitalFraction", 1.0)),
        max_total_exposure=float(params.get("maxTotalExposure", 1.0)),
        allow_pyramiding=bool(params.get("allowPyramiding", False)),
        max_hold_bars=params.get("maxHoldBars"),
        max_drawdown_stop=params.get("maxDrawdownStop"),
    )

    result = run_backtest(bars, engine_strategy, config, on_progress)

    return {
        "finalCapital": result.final_capital,
        "equitySeries": result.equity_series,
        "drawdownSeries": result.drawdown_series,
        "exposureSeries": result.exposure_series,
        "markers": result.markers,
        "trades": result.trades,
        "engineOrders": result.orders,
        "indicatorSeries": result.indicator_series,
        "totalFees": result.total_fees,
        "totalSlippage": result.total_slippage,
        "totalPrecisionLoss": result.total_precision_loss,
        "metrics": result.metrics,
    }


def _optional_float_param(params: dict[str, Any], key: str) -> float | None:
    value = params.get(key)
    return None if value is None else float(value)


def _runtime_engine_config(params: dict[str, Any]) -> dict[str, Any]:
    return {
        "fill_latency_bars": max(0, int(params.get("fillLatencyBars", 0))),
        "max_participation": float(params.get("maxParticipation", 1.0)),
        "market_fill_policy": str(params.get("marketFillPolicy", "bar_participation")),
        "risk_max_leverage": float(params.get("riskMaxLeverage", 125.0)),
        "risk_max_open_orders": (
            None if params.get("riskMaxOpenOrders") is None
            else int(params["riskMaxOpenOrders"])
        ),
        "risk_max_order_notional": _optional_float_param(params, "riskMaxOrderNotional"),
        "risk_max_symbol_notional": _optional_float_param(params, "riskMaxSymbolNotional"),
        "risk_max_total_notional": _optional_float_param(params, "riskMaxTotalNotional"),
    }


def _funding_config(strategy: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    funding_data = strategy.get("_funding_data")
    enabled = bool(params.get("fundingEnabled", funding_data is not None))
    if funding_data is None:
        return {
            "funding_enabled": enabled,
            "funding_rates": [],
            "funding_metadata": {},
            "funding_rates_by_symbol": {},
            "funding_metadata_by_symbol": {},
        }
    by_symbol = dict(funding_data.get("bySymbol") or {})
    return {
        "funding_enabled": enabled,
        "funding_rates": list(funding_data.get("rates") or []),
        "funding_metadata": dict(funding_data.get("metadata") or {}),
        "funding_rates_by_symbol": {
            str(symbol).upper(): list(item.get("rates") or [])
            for symbol, item in by_symbol.items()
        },
        "funding_metadata_by_symbol": {
            str(symbol).upper(): dict(item.get("metadata") or {})
            for symbol, item in by_symbol.items()
        },
    }


def _risk_config(strategy: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    from ..engine.broker import ExchangeRules

    risk_data = strategy.get("_risk_data") or {}
    by_symbol = dict(risk_data.get("bySymbol") or {})
    return {
        "maintenance_brackets": list(risk_data.get("brackets") or []),
        "bracket_metadata": dict(risk_data.get("bracketMetadata") or {}),
        "mark_price_bars": list(risk_data.get("markBars") or []),
        "mark_price_metadata": dict(risk_data.get("markMetadata") or {}),
        "rules_by_symbol": {
            str(symbol).upper(): ExchangeRules(
                tick_size=float(item["rules"].get("tickSize", 0.01)),
                step_size=float(item["rules"].get("stepSize", 0.00001)),
                min_notional=float(item["rules"].get("minNotional", 0.0)),
            )
            for symbol, item in by_symbol.items()
            if item.get("rules")
        },
        "maintenance_brackets_by_symbol": {
            str(symbol).upper(): list(item.get("brackets") or [])
            for symbol, item in by_symbol.items()
        },
        "bracket_metadata_by_symbol": {
            str(symbol).upper(): dict(item.get("bracketMetadata") or {})
            for symbol, item in by_symbol.items()
        },
        "mark_price_bars_by_symbol": {
            str(symbol).upper(): list(item.get("markBars") or [])
            for symbol, item in by_symbol.items()
        },
        "mark_price_metadata_by_symbol": {
            str(symbol).upper(): dict(item.get("markMetadata") or {})
            for symbol, item in by_symbol.items()
        },
        "liquidation_insurance_fee": float(params.get("liquidationInsuranceFee", 0.005)),
    }


def _simulate_futures_strategy(
    *,
    bars: list[dict[str, Any]],
    strategy: dict[str, Any],
    initial_capital: float,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Run the bar-level futures engine and adapt it to the report shape.

    Same output keys as the spot adapter plus futures-only extras
    (``leverageSeries``, ``futuresSummary``) that ``build_analysis_report``
    folds into the report additively.
    """
    from ..engine.broker import CostModel, ExchangeRules
    from ..engine.futures import FuturesEngineConfig, run_futures_backtest
    from ..engine.strategy import create_strategy

    params = strategy["parameters"]
    interval = strategy.get("_interval") or bars[0].get("interval") or "1h"
    engine_strategy = create_strategy(strategy["id"], params)

    rules = ExchangeRules(
        tick_size=float(params.get("tickSize", 0.01)),
        step_size=float(params.get("stepSize", 0.00001)),
        min_notional=float(params.get("minNotional", 0.0)),
    )
    cost = CostModel(
        maker_fee=float(params.get("makerFee", params.get("feeRate", 0.0004))),
        taker_fee=float(params.get("takerFee", params.get("feeRate", 0.0004))),
        slippage_model=str(params.get("slippageModel", "percent")),
        slippage_rate=float(params.get("slippageRate", 0.0005)),
        buy_slippage_rate=_optional_float_param(params, "buySlippageRate"),
        sell_slippage_rate=_optional_float_param(params, "sellSlippageRate"),
        volume_impact=float(params.get("volumeImpact", 0.5)),
    )
    config = FuturesEngineConfig(
        initial_capital=float(initial_capital),
        interval_seconds=float(interval_seconds(interval)),
        rules=rules,
        cost=cost,
        leverage=float(params.get("leverage", 1.0)),
        margin_mode=str(params.get("marginMode", "cross")),
        max_position_fraction=float(params.get("capitalFraction", 1.0)),
        max_total_exposure=float(params.get("maxTotalExposure", float(params.get("leverage", 1.0)))),
        max_drawdown_stop=params.get("maxDrawdownStop"),
        max_hold_bars=params.get("maxHoldBars"),
        **_runtime_engine_config(params),
        **_funding_config(strategy, params),
        **_risk_config(strategy, params),
    )

    result = run_futures_backtest(bars, engine_strategy, config, on_progress)

    return {
        "finalCapital": result.final_capital,
        "equitySeries": result.equity_series,
        "drawdownSeries": result.drawdown_series,
        "exposureSeries": result.exposure_series,
        "leverageSeries": result.leverage_series,
        "markers": result.markers,
        "trades": result.trades,
        "engineOrders": result.orders,
        "indicatorSeries": result.indicator_series,
        "totalFees": result.total_fees,
        "totalSlippage": result.total_slippage,
        "totalPrecisionLoss": result.total_precision_loss,
        "metrics": result.metrics,
        "futuresSummary": result.futures,
        "events": result.events,
    }


def _simulate_runtime_strategy(
    *,
    bars: list[dict[str, Any]] | dict[str, list[dict[str, Any]]],
    strategy: dict[str, Any],
    initial_capital: float,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Run the imperative ctx.orders runtime engine and adapt it to the report.

    Same output keys as the futures adapter (it reuses the futures result shape),
    plus ``orderLifecycle`` — the full state-machine audit trail. The runtime
    engine is a sibling of the futures engine; it declares ``market="futures"``
    so ``_augment_futures_report`` folds in the same additive fields.
    """
    from ..engine.broker import CostModel, ExchangeRules
    from ..engine.futures import FuturesEngineConfig
    from ..engine.runtime import run_runtime_backtest
    from ..engine.strategy import create_strategy

    params = strategy["parameters"]
    symbol = strategy.get("_symbol") or ""
    primary_bars = _primary_bar_series(bars, symbol)
    interval = strategy.get("_interval") or primary_bars[0].get("interval") or "1h"
    engine_strategy = create_strategy(strategy["id"], params)

    rules = ExchangeRules(
        tick_size=float(params.get("tickSize", 0.01)),
        step_size=float(params.get("stepSize", 0.00001)),
        min_notional=float(params.get("minNotional", 0.0)),
    )
    cost = CostModel(
        maker_fee=float(params.get("makerFee", params.get("feeRate", 0.0002))),
        taker_fee=float(params.get("takerFee", params.get("feeRate", 0.0004))),
        slippage_model=str(params.get("slippageModel", "percent")),
        slippage_rate=float(params.get("slippageRate", 0.0005)),
        buy_slippage_rate=_optional_float_param(params, "buySlippageRate"),
        sell_slippage_rate=_optional_float_param(params, "sellSlippageRate"),
        volume_impact=float(params.get("volumeImpact", 0.5)),
    )
    config = FuturesEngineConfig(
        initial_capital=float(initial_capital),
        interval_seconds=float(interval_seconds(interval)),
        rules=rules,
        cost=cost,
        leverage=float(params.get("leverage", 1.0)),
        margin_mode=str(params.get("marginMode", "cross")),
        max_position_fraction=float(params.get("capitalFraction", 1.0)),
        max_total_exposure=float(params.get("maxTotalExposure", float(params.get("leverage", 1.0)))),
        max_drawdown_stop=params.get("maxDrawdownStop"),
        max_hold_bars=params.get("maxHoldBars"),
        **_runtime_engine_config(params),
        **_funding_config(strategy, params),
        **_risk_config(strategy, params),
    )

    runtime = run_runtime_backtest(bars, engine_strategy, config, symbol=symbol,
                                   on_progress=on_progress)
    result = runtime.result

    return {
        "finalCapital": result.final_capital,
        "equitySeries": result.equity_series,
        "drawdownSeries": result.drawdown_series,
        "exposureSeries": result.exposure_series,
        "leverageSeries": result.leverage_series,
        "markers": result.markers,
        "trades": result.trades,
        "engineOrders": result.orders,
        "indicatorSeries": result.indicator_series,
        "totalFees": result.total_fees,
        "totalSlippage": result.total_slippage,
        "totalPrecisionLoss": result.total_precision_loss,
        "metrics": result.metrics,
        "futuresSummary": result.futures,
        "orderLifecycle": runtime.order_events,
        "orderFills": runtime.order_fills,
        "events": result.events,
        "_runtimeArtifacts": _runtime_artifacts_from_result(runtime),
        "_engineTag": "futures-runtime-engine",
    }


def _load_script_source(strategy: dict[str, Any], params: dict[str, Any]) -> tuple[str, str]:
    """Resolve the strategy .py source text + a filename for a script strategy."""
    source = params.get("sourceCode") or strategy.get("sourceCode")
    if source:
        return str(source), str(strategy.get("id") or "strategy")
    path = params.get("strategyFile") or strategy.get("strategyFile")
    if not path:
        raise ValueError("script strategy requires 'sourceCode' or 'strategyFile'")
    return Path(path).read_text(encoding="utf-8"), Path(path).name


def _simulate_script_strategy(
    *,
    bars: list[dict[str, Any]] | dict[str, list[dict[str, Any]]],
    strategy: dict[str, Any],
    initial_capital: float,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Run a script-style ``.py`` strategy through the ctx.orders runtime.

    Same output shape as ``_simulate_runtime_strategy`` (it reuses the runtime
    engine and its report augmentation); the only difference is the strategy is
    loaded from a user ``.py`` file via the façade loader instead of the built-in
    registry. The gateway's native resize routing (add/reduce/flip) makes the
    ``order_target_*`` façade behave as authors expect.
    """
    from ..engine.broker import CostModel, ExchangeRules
    from ..engine.futures import FuturesEngineConfig
    from ..engine.runtime import run_runtime_backtest
    from ..engine.runtime.facade import load_script_strategy

    params = strategy["parameters"]
    symbol = strategy.get("_symbol") or ""
    primary_bars = _primary_bar_series(bars, symbol)
    interval = strategy.get("_interval") or primary_bars[0].get("interval") or "1h"
    interface = strategy.get("interface") or "script"
    try:
        if interface == "ctx-v1":
            from ...strategy_bundles import load_bundle_strategy

            engine_strategy = load_bundle_strategy(
                bundle_snapshot=strategy["bundleSnapshot"],
                params=strategy.get("ctxParams") or {},
                strategy_id=strategy["id"],
                strategy_name=strategy["name"],
                market=strategy.get("market") or "futures",
            )
        else:
            source, filename = _load_script_source(strategy, params)
            engine_strategy = load_script_strategy(
                source=source,
                filename=filename,
                params=params,
                trusted=params.get("sourceKind") == "local",
            )
    except (SyntaxError, ImportError, ValueError, TypeError, NameError) as exc:
        raise ValueError(f"策略加载失败：{exc}") from exc

    # Account-level assumptions belong to the strategy. A literal declaration
    # takes precedence over workflow/UI defaults and is frozen into the report.
    if interface == "script":
        params.update(engine_strategy.runtime.strategy_config)
        params.update(params.get("workflowOverrides") or {})
    market = str(params.get("market", strategy.get("market", "futures"))).strip().lower()
    if market not in {"spot", "futures"}:
        raise ValueError("script strategy market must be spot or futures")
    strategy["market"] = market

    rules = ExchangeRules(
        tick_size=float(params.get("tickSize", 0.01)),
        step_size=float(params.get("stepSize", 0.00001)),
        min_notional=float(params.get("minNotional", 0.0)),
    )
    cost = CostModel(
        maker_fee=float(params.get("makerFee", params.get("feeRate", 0.0002))),
        taker_fee=float(params.get("takerFee", params.get("feeRate", 0.0004))),
        slippage_model=str(params.get("slippageModel", "percent")),
        slippage_rate=float(params.get("slippageRate", 0.0005)),
        buy_slippage_rate=_optional_float_param(params, "buySlippageRate"),
        sell_slippage_rate=_optional_float_param(params, "sellSlippageRate"),
        volume_impact=float(params.get("volumeImpact", 0.5)),
    )
    funding_config = _funding_config(strategy, params)
    if market == "spot":
        funding_config["funding_enabled"] = False
    config = FuturesEngineConfig(
        initial_capital=float(initial_capital),
        interval_seconds=float(interval_seconds(interval)),
        rules=rules,
        cost=cost,
        market_type=market,
        leverage=1.0 if market == "spot" else float(params.get("leverage", 1.0)),
        margin_mode="cash" if market == "spot" else str(params.get("marginMode", "cross")),
        max_position_fraction=float(params.get("capitalFraction", 1.0)),
        max_total_exposure=(
            min(float(params.get("maxTotalExposure", 1.0)), 1.0)
            if market == "spot"
            else float(params.get("maxTotalExposure", float(params.get("leverage", 1.0))))
        ),
        max_drawdown_stop=params.get("maxDrawdownStop"),
        max_hold_bars=params.get("maxHoldBars"),
        **_runtime_engine_config(params),
        **funding_config,
        **_risk_config(strategy, params),
    )

    # A crash inside the user's initialize/handle_data must not 500 the API.
    try:
        runtime = run_runtime_backtest(bars, engine_strategy, config, symbol=symbol,
                                       on_progress=on_progress)
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001 - user script code can raise anything
        raise ValueError(f"策略脚本运行出错：{exc}") from exc
    result = runtime.result

    simulation = {
        "finalCapital": result.final_capital,
        "equitySeries": result.equity_series,
        "drawdownSeries": result.drawdown_series,
        "exposureSeries": result.exposure_series,
        "leverageSeries": result.leverage_series,
        "markers": result.markers,
        "trades": result.trades,
        "engineOrders": result.orders,
        "indicatorSeries": result.indicator_series,
        "totalFees": result.total_fees,
        "totalSlippage": result.total_slippage,
        "totalPrecisionLoss": result.total_precision_loss,
        "metrics": result.metrics,
        "orderLifecycle": runtime.order_events,
        "orderFills": runtime.order_fills,
        "events": result.events,
        "_runtimeArtifacts": _runtime_artifacts_from_result(runtime),
        "_engineTag": f"{market}-runtime-engine",
    }
    if market == "futures":
        simulation["futuresSummary"] = result.futures
    if runtime.custom_series:
        simulation["customSeries"] = runtime.custom_series
    return simulation

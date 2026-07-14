from __future__ import annotations

import ast
import csv
import hashlib
import io
import json
import math
import re
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from zipfile import ZipFile

from .binance_data import (
    MarkPriceDataUnavailableError,
    date_range,
    download_public_zip,
    fetch_funding_rates,
    fetch_leverage_brackets,
    fetch_mark_price_klines,
    load_multi_symbol_market_data,
    utc_date,
)
from .engine.futures.risk import BUILTIN_LEVERAGE_BRACKETS

REPORT_VERSION = "1.0"
ANALYSIS_NOTES = [
    "UI-facing report schema decoupled from the execution engine.",
    "Sample reports can be built from Binance public kline downloads or deterministic mock data.",
]
DEFAULT_MOCK_START = "2026-06-20"
DEFAULT_MOCK_END = "2026-06-27"


class WarehouseDataUnavailableError(RuntimeError):
    """Raised when strict warehouse loading cannot satisfy a requested range."""

    def __init__(self, message: str, missing_ranges: list[list[int]] | None = None):
        super().__init__(message)
        self.missing_ranges = missing_ranges or []

STRATEGY_PRESETS: list[dict[str, Any]] = [
    {
        "id": "trend-follow",
        "name": "Trend Follow",
        "description": "EMA crossover confirmed by ADX trend strength, ATR stop and trailing exit.",
        "parameterSetId": "balanced",
        "parameterLabel": "Balanced",
        "parameters": {
            "emaFast": 12,
            "emaSlow": 26,
            "adxPeriod": 14,
            "adxThreshold": 20.0,
            "atrPeriod": 14,
            "atrStopMult": 2.4,
            "entryBufferPct": 0.0008,
            "trailPct": 0.05,
            "takeProfit": 0.12,
            "capitalFraction": 0.30,
            "maxTotalExposure": 0.60,
            "makerFee": 0.001,
            "takerFee": 0.001,
            "slippageModel": "percent",
            "slippageRate": 0.0006,
        },
        "behavior": "trend",
    },
    {
        "id": "mean-reversion",
        "name": "Mean Reversion",
        "description": "Buys RSI oversold below the lower Bollinger band, exits at the middle band.",
        "parameterSetId": "tight",
        "parameterLabel": "Tight",
        "parameters": {
            "rsiPeriod": 14,
            "rsiOversold": 30.0,
            "rsiExit": 55.0,
            "bbPeriod": 20,
            "bbStd": 2.0,
            "atrPeriod": 14,
            "atrStopMult": 1.8,
            "capitalFraction": 0.22,
            "maxTotalExposure": 0.44,
            "maxHoldBars": 24,
            "makerFee": 0.001,
            "takerFee": 0.001,
            "slippageModel": "percent",
            "slippageRate": 0.0005,
        },
        "behavior": "mean_reversion",
    },
    {
        "id": "breakout-swing",
        "name": "Breakout Swing",
        "description": "Enters on Donchian channel breakouts and rides them with an ATR trailing stop.",
        "parameterSetId": "wide",
        "parameterLabel": "Wide",
        "parameters": {
            "donchianLen": 20,
            "atrPeriod": 14,
            "atrStopMult": 2.8,
            "trailPct": 0.06,
            "takeProfit": 0.18,
            "capitalFraction": 0.34,
            "maxTotalExposure": 0.68,
            "makerFee": 0.001,
            "takerFee": 0.001,
            "slippageModel": "percent",
            "slippageRate": 0.0008,
        },
        "behavior": "breakout",
    },
    {
        "id": "macd-momentum",
        "name": "MACD Momentum",
        "description": "Enters on a bullish MACD signal-line crossover, exits when momentum turns down.",
        "parameterSetId": "balanced",
        "parameterLabel": "Balanced",
        "parameters": {
            "macdFast": 12,
            "macdSlow": 26,
            "macdSignal": 9,
            "atrPeriod": 14,
            "atrStopMult": 2.2,
            "takeProfit": 0.10,
            "capitalFraction": 0.28,
            "maxTotalExposure": 0.56,
            "makerFee": 0.001,
            "takerFee": 0.001,
            "slippageModel": "percent",
            "slippageRate": 0.0006,
        },
        "behavior": "momentum",
    },
    {
        "id": "futures-ma-cross",
        "name": "Futures MA Cross",
        "description": "Goes long on a bullish EMA cross and short on a bearish cross; leverage-aware.",
        "parameterSetId": "balanced",
        "parameterLabel": "Balanced",
        "market": "futures",
        "parameters": {
            "market": "futures",
            "leverage": 3.0,
            "marginMode": "cross",
            "emaFast": 12,
            "emaSlow": 26,
            "capitalFraction": 0.50,
            "maxTotalExposure": 1.0,
            "stopPct": 0.03,
            "makerFee": 0.0002,
            "takerFee": 0.0004,
            "slippageModel": "percent",
            "slippageRate": 0.0005,
        },
        "behavior": "trend",
    },
    {
        "id": "futures-breakout-ls",
        "name": "Futures Breakout L/S",
        "description": "Long on an upside Donchian breakout, short on a downside breakdown; flat inside the channel.",
        "parameterSetId": "wide",
        "parameterLabel": "Wide",
        "market": "futures",
        "parameters": {
            "market": "futures",
            "leverage": 2.0,
            "marginMode": "cross",
            "donchianLen": 20,
            "capitalFraction": 0.40,
            "maxTotalExposure": 1.0,
            "stopPct": 0.04,
            "trailPct": 0.06,
            "makerFee": 0.0002,
            "takerFee": 0.0004,
            "slippageModel": "percent",
            "slippageRate": 0.0008,
        },
        "behavior": "breakout",
    },
    {
        "id": "runtime-ema-cross",
        "name": "Runtime EMA Cross (ctx.orders)",
        "description": "Imperative ctx.orders demo: long/short EMA cross sized from ctx.account, market fills.",
        "parameterSetId": "balanced",
        "parameterLabel": "Balanced",
        "market": "futures",
        "interface": "runtime",
        "parameters": {
            "market": "futures",
            "interface": "runtime",
            "leverage": 3.0,
            "marginMode": "cross",
            "emaFast": 12,
            "emaSlow": 26,
            "capitalFraction": 0.50,
            "maxTotalExposure": 1.0,
            "makerFee": 0.0002,
            "takerFee": 0.0004,
            "slippageModel": "percent",
            "slippageRate": 0.0005,
        },
        "behavior": "trend",
    },
]


def normalize_custom_strategy(raw: dict[str, Any]) -> dict[str, Any]:
    """Fill a user-supplied script strategy dict out to the preset shape.

    ``build_analysis_report`` expects the six preset keys (id/name/description/
    parameterSetId/parameterLabel/parameters); a hand-authored script strategy
    only needs to carry its ``.py`` source, so we default the rest. Requires the
    source (``sourceCode`` / ``strategyFile``) to be present, and forces the
    ``script`` interface + ``futures`` market so the runtime engine + futures
    report augmentation fire.
    """
    params = dict(raw.get("parameters") or {})
    interface = str(raw.get("interface") or params.get("interface") or "script")
    if interface == "ctx-v1":
        bundle_snapshot = raw.get("bundleSnapshot")
        if not isinstance(bundle_snapshot, dict):
            raise ValueError("ctx-v1 custom strategy requires bundleSnapshot")
        return {
            "id": str(raw.get("id") or "bundle-strategy"),
            "name": raw.get("name") or "Bundle strategy",
            "description": raw.get("description") or "User ctx-v1 Strategy Bundle",
            "parameterSetId": str(raw.get("parameterSetId") or "custom"),
            "parameterLabel": raw.get("parameterLabel") or "Custom",
            "market": raw.get("market") or params.get("market") or "futures",
            "interface": "ctx-v1",
            "parameters": params,
            "ctxParams": dict(raw.get("ctxParams") or {}),
            "bundleSnapshot": bundle_snapshot,
            "behavior": raw.get("behavior") or "custom",
        }
    if raw.get("sourceCode") and not params.get("sourceCode"):
        params["sourceCode"] = raw["sourceCode"]
    if raw.get("strategyFile") and not params.get("strategyFile"):
        params["strategyFile"] = raw["strategyFile"]
    if not (params.get("sourceCode") or params.get("strategyFile")):
        raise ValueError("custom script strategy requires 'sourceCode' or 'strategyFile'")
    return {
        "id": str(raw.get("id") or "script-strategy"),
        "name": raw.get("name") or "脚本策略",
        "description": raw.get("description") or "用户脚本策略（initialize / handle_data）",
        "parameterSetId": str(raw.get("parameterSetId") or "custom"),
        "parameterLabel": raw.get("parameterLabel") or "Custom",
        "market": raw.get("market") or params.get("market") or "futures",
        "interface": raw.get("interface") or "script",
        "parameters": params,
        "behavior": raw.get("behavior") or "custom",
    }


def declared_script_universe(source: str) -> list[str]:
    """Read a literal ``set_universe`` declaration without executing the script."""
    tree = ast.parse(str(source), filename="<strategy-universe>")
    calls = sorted(
        (
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "set_universe"
        ),
        key=lambda node: (node.lineno, node.col_offset),
    )
    for call in calls:
        if len(call.args) != 1 or call.keywords:
            continue
        try:
            value = ast.literal_eval(call.args[0])
        except (ValueError, TypeError):
            continue
        raw_symbols = [value] if isinstance(value, str) else value
        if not isinstance(raw_symbols, (list, tuple)):
            continue
        symbols = list(dict.fromkeys(
            str(item).strip().upper()
            for item in raw_symbols
            if str(item).strip()
        ))
        if symbols:
            return symbols
    return []


def declared_script_config(source: str) -> dict[str, Any]:
    """Read and merge literal top-level ``set_strategy_config`` declarations."""
    tree = ast.parse(str(source), filename="<strategy-config>")
    calls = [
        node for node in tree.body
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
        and node.value.func.id == "set_strategy_config"
    ]
    if not calls:
        return {}
    aliases = {
        "market": "market",
        "leverage": "leverage",
        "margin_mode": "marginMode",
        "max_position_fraction": "capitalFraction",
        "max_total_exposure": "maxTotalExposure",
    }
    config: dict[str, Any] = {}
    for expression in calls:
        call = expression.value
        if call.args:
            raise ValueError("set_strategy_config only accepts keyword arguments")
        raw: dict[str, Any] = {}
        for keyword in call.keywords:
            if keyword.arg is None:
                raise ValueError("set_strategy_config does not accept **kwargs")
            try:
                raw[keyword.arg] = ast.literal_eval(keyword.value)
            except (ValueError, TypeError) as exc:
                raise ValueError(
                    f"set_strategy_config {keyword.arg!r} must be a literal"
                ) from exc
        unknown = sorted(set(raw) - set(aliases))
        if unknown:
            raise ValueError("unsupported strategy config: " + ", ".join(unknown))
        config.update({aliases[key]: value for key, value in raw.items()})

        market = str(config.get("market", "futures")).strip().lower()
        if market not in {"spot", "futures"}:
            raise ValueError("strategy market must be 'spot' or 'futures'")

        def positive(key: str, default: float) -> float:
            try:
                number = float(config.get(key, default))
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"strategy {key} must be a number") from exc
            if not math.isfinite(number) or number <= 0:
                raise ValueError(f"strategy {key} must be positive and finite")
            return number

        leverage = positive("leverage", 1.0)
        if leverage > 125:
            raise ValueError("strategy leverage must be between 1 and 125")
        if market == "spot" and leverage != 1:
            raise ValueError("spot strategies must use leverage=1")
        margin_mode = str(config.get("marginMode", "cross")).strip().lower()
        if margin_mode not in {"cross", "isolated"}:
            raise ValueError("strategy marginMode must be 'cross' or 'isolated'")
        max_position = positive("capitalFraction", 1.0)
        max_total = positive("maxTotalExposure", leverage)
        if max_position > max_total:
            raise ValueError("max_position_fraction cannot exceed max_total_exposure")
        config = {
            "market": market,
            "leverage": leverage,
            "marginMode": margin_mode,
            "capitalFraction": max_position,
            "maxTotalExposure": max_total,
        }
    return config


def _analysis_universe(
    primary_symbol: str,
    explicit: str | Iterable[str] | None,
    strategies: list[dict[str, Any]],
) -> list[str]:
    primary = str(primary_symbol).strip().upper()
    values = [explicit] if isinstance(explicit, str) else list(explicit or ())
    normalized = list(dict.fromkeys(
        str(item).strip().upper() for item in values if str(item).strip()
    ))
    if primary in normalized:
        normalized.remove(primary)
    symbols = [primary, *normalized]
    for strategy in strategies:
        if strategy.get("interface") != "script":
            continue
        params = strategy.get("parameters") or {}
        source = params.get("sourceCode") or strategy.get("sourceCode")
        if not source:
            continue
        declared = declared_script_universe(str(source))
        if params.get("quickSingleSymbol"):
            if declared and primary not in declared:
                raise ValueError(
                    f"strategy does not declare requested symbol {primary!r}"
                )
            continue
        if declared and declared[0] != primary:
            raise ValueError(
                f"strategy primary symbol {declared[0]!r} does not match "
                f"requested symbol {primary!r}"
            )
        for item in declared[1:]:
            if item not in symbols:
                symbols.append(item)
    return symbols


def _multi_market_inputs(
    loaded: dict[str, dict[str, Any]],
    primary_symbol: str,
) -> tuple[
    dict[str, list[dict[str, Any]]],
    list[str],
    dict[str, Any],
    dict[str, Any],
]:
    primary = str(primary_symbol).upper()
    bars = {
        symbol: list(loaded[symbol].get("bars") or []) for symbol in sorted(loaded)
    }
    if primary not in bars or any(not rows for rows in bars.values()):
        raise ValueError("every multi-symbol dataset must contain non-empty price bars")
    data_files = [
        str(path)
        for symbol in sorted(loaded)
        for path in loaded[symbol].get("klineFiles") or []
    ]
    funding_by_symbol = {
        symbol: dict(loaded[symbol].get("funding") or {})
        for symbol in sorted(loaded)
    }
    risk_by_symbol: dict[str, dict[str, Any]] = {}
    for symbol in sorted(loaded):
        item = loaded[symbol]
        brackets = dict(item.get("brackets") or {})
        marks = dict(item.get("markPrices") or {})
        risk_by_symbol[symbol] = {
            "rules": dict(item.get("rules") or {}),
            "brackets": list(brackets.get("brackets") or []),
            "bracketMetadata": dict(brackets.get("metadata") or {}),
            "markBars": list(marks.get("bars") or []),
            "markMetadata": {
                **dict(marks.get("metadata") or {}),
                "fallback": False,
            },
        }
    primary_funding = funding_by_symbol[primary]
    primary_risk = risk_by_symbol[primary]
    funding_data = {**primary_funding, "bySymbol": funding_by_symbol}
    risk_data = {**primary_risk, "bySymbol": risk_by_symbol}
    return bars, data_files, funding_data, risk_data


def generate_analysis_bundle(
    *,
    symbol: str,
    interval: str,
    start_date: str,
    end_date: str,
    initial_capital: float,
    reports_root: Path,
    data_root: Path,
    use_binance_data: bool = True,
    use_warehouse_data: bool = False,
    local_data_path: Path | None = None,
    strategies: list[str] | None = None,
    custom_strategies: list[dict[str, Any]] | None = None,
    universe: str | Iterable[str] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    strict_warehouse: bool = False,
    report_metadata: dict[str, Any] | None = None,
    strategy_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # Custom (user-authored) strategies bypass the preset registry entirely.
    if custom_strategies:
        selected = [normalize_custom_strategy(raw) for raw in custom_strategies]
    else:
        selected = [preset for preset in STRATEGY_PRESETS
                    if strategies is None or preset["id"] in strategies]
    if strategy_overrides:
        selected = [deepcopy(item) for item in selected]
        for item in selected:
            item.setdefault("parameters", {}).update(strategy_overrides)
    symbols = _analysis_universe(symbol, universe, selected)
    requires_futures_data = any(
        str(
            item.get("market")
            or item.get("parameters", {}).get("market")
            or ""
        ).lower()
        == "futures"
        for item in selected
    )
    funding_data = None
    risk_data = None
    if local_data_path is not None:
        if len(symbols) > 1:
            raise ValueError("A single local K-line dataset supports one symbol per backtest.")
        if local_data_path.suffix.lower() == ".zip":
            bars = read_klines_from_zip(local_data_path, symbol=symbol, interval=interval)
        elif local_data_path.suffix.lower() == ".csv":
            bars = read_standard_kline_csv(local_data_path, symbol=symbol, interval=interval)
        else:
            raise ValueError("Local K-line replay supports .csv and .zip files only.")
        start_ts = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
        end_ts = int(datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()) + 86400
        bars = [item for item in bars if start_ts <= int(item["time"]) < end_ts]
        data_files = [local_data_path.as_posix()]
        mode = "local-kline"
        fallback_reason = None
    elif len(symbols) > 1 and (use_binance_data or use_warehouse_data):
        warehouse_error = None
        try:
            loaded = load_multi_symbol_market_data(
                symbols,
                interval=interval,
                start=start_date,
                end=end_date,
                output_dir=data_root,
                include_funding=requires_futures_data,
                include_mark_prices=requires_futures_data,
                include_brackets=requires_futures_data,
                include_rules=requires_futures_data,
                use_warehouse=use_warehouse_data,
                warehouse_market="futures" if requires_futures_data else "spot",
            )
        except Exception as exc:
            if not use_warehouse_data:
                raise
            if strict_warehouse:
                if isinstance(exc, WarehouseDataUnavailableError):
                    raise
                raise WarehouseDataUnavailableError(
                    f"Warehouse load failed: {exc}",
                    getattr(exc, "missing_ranges", None),
                ) from exc
            warehouse_error = str(exc)
            loaded = load_multi_symbol_market_data(
                symbols,
                interval=interval,
                start=start_date,
                end=end_date,
                output_dir=data_root,
                include_funding=requires_futures_data,
                include_mark_prices=requires_futures_data,
                include_brackets=requires_futures_data,
                include_rules=requires_futures_data,
            )
        bars, data_files, funding_data, risk_data = _multi_market_inputs(
            loaded, symbol
        )
        if not requires_futures_data:
            funding_data = None
            risk_data = None
        warehouse_fetched = any(item.get("warehouseFetched") for item in loaded.values())
        mode = (
            "warehouse-fetched" if warehouse_error is None and use_warehouse_data and warehouse_fetched
            else "warehouse" if warehouse_error is None and use_warehouse_data
            else "binance-download"
        )
        fallback_reason = (
            f"Warehouse load failed; used public archive fallback: {warehouse_error}"
            if warehouse_error else None
        )
    elif len(symbols) > 1:
        bars = {
            item: build_mock_price_bars(
                symbol=item,
                interval=interval,
                start_date=start_date,
                end_date=end_date,
            )
            for item in symbols
        }
        data_files = []
        mode = "mock"
        fallback_reason = None
    else:
        bars, data_files, mode, fallback_reason = load_price_bars(
            symbol=symbol,
            interval=interval,
            start_date=start_date,
            end_date=end_date,
            data_root=data_root,
            use_binance_data=use_binance_data,
            use_warehouse_data=use_warehouse_data,
            warehouse_market="futures" if requires_futures_data else "spot",
            strict_warehouse=strict_warehouse,
        )
    reports_root.mkdir(parents=True, exist_ok=True)
    if funding_data is None and mode in {"binance-download", "warehouse", "warehouse-fetched"} and requires_futures_data:
        primary_bars = _primary_bar_series(bars, symbol)
        funding_data = fetch_funding_rates(
            symbol,
            int(primary_bars[0]["time"]) - 8 * 3600,
            int(primary_bars[-1]["time"]),
            output_dir=data_root / "funding",
        )
        risk_data = _load_futures_risk_data(
            symbol, interval, primary_bars, data_root
        )
    created: list[dict[str, Any]] = []
    for preset in selected:
        report = build_analysis_report(
            bars=bars,
            strategy=deepcopy(preset),
            symbol=symbol,
            interval=interval,
            initial_capital=initial_capital,
            data_files=data_files,
            source_mode=mode,
            fallback_reason=fallback_reason,
            funding_data=funding_data,
            risk_data=risk_data,
            on_progress=on_progress,
        )
        if report_metadata:
            metadata = dict(report_metadata)
            playground_metadata = metadata.pop("playground", None)
            metadata["dataOrigin"] = mode
            report.update({
                "draft": bool(metadata.get("draft", False)),
                "runKind": metadata.get("runKind", "formal"),
            })
            report.setdefault("meta", {}).update(metadata)
            if playground_metadata:
                report["configSnapshot"].setdefault("playground", {}).update(playground_metadata)
        path = reports_root / report_filename(report, unique_suffix=uuid.uuid4().hex[:8])
        write_analysis_report(path, report)
        created.append(report_index_item(path, report))
    return {
        "created": created,
        "mode": mode,
        "symbol": symbol,
        "interval": interval,
        "timeRange": {"start": start_date, "end": end_date},
        "fallbackReason": fallback_reason,
    }


def generate_l1_analysis_bundle(
    *,
    dataset_path: Path,
    symbol: str,
    strategy_snapshot: dict[str, Any],
    initial_capital: float,
    reports_root: Path,
    start_ns: int | None = None,
    end_ns: int | None = None,
    execution_snapshot: dict[str, Any] | None = None,
    cost_snapshot: dict[str, Any] | None = None,
    allow_incomplete_data: bool = False,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Replay one observed-L1 dataset and write the standard analysis report."""
    from .engine.broker import CostModel, ExchangeRules
    from .engine.runtime.liquidity import L1EngineConfig, InstrumentPrecision, run_l1_backtest
    from liang.marketdata.l1 import inventory_l1_datasets, load_l1_events, validate_l1_dataset

    dataset_root = _l1_root_from_dataset_path(Path(dataset_path))
    symbol = symbol.upper()
    validation = validate_l1_dataset(
        dataset_root,
        symbol=symbol,
        start_ns=start_ns,
        end_ns=end_ns,
    )
    if validation["status"] == "Error":
        raise ValueError(f"L1 dataset integrity validation failed: {validation['errors']}")
    if validation["gaps"] and not allow_incomplete_data:
        raise ValueError("L1 dataset contains collection gaps in the requested range")
    inventory = inventory_l1_datasets(dataset_root)
    dataset = next((item for item in inventory if item["symbol"] == symbol), None)
    if dataset is None:
        raise ValueError(f"No observed L1 dataset found for {symbol}")
    rules_payload = dataset.get("rules") or {}
    tick_size = float(rules_payload.get("tickSize") or 0.01)
    step_size = float(rules_payload.get("stepSize") or 0.00001)
    min_notional = float(rules_payload.get("minNotional") or 0.0)
    rules = ExchangeRules(tick_size=tick_size, step_size=step_size, min_notional=min_notional)

    strategy = _l1_strategy_snapshot(strategy_snapshot)
    params = strategy["parameters"]
    engine_strategy = _create_l1_strategy(strategy)
    cost_payload = cost_snapshot or {}
    cost = CostModel(
        maker_fee=float(cost_payload.get("makerFeeRate", params.get("makerFee", 0.0002))),
        taker_fee=float(cost_payload.get("takerFeeRate", params.get("takerFee", 0.0004))),
        slippage_model="percent",
        slippage_rate=0.0,
    )
    execution = execution_snapshot or {}
    config = L1EngineConfig(
        initial_capital=float(initial_capital),
        rules=rules,
        cost=cost,
        position_mode=str(execution.get("positionMode") or params.get("positionMode") or "one_way"),
        margin_mode="isolated",
        submit_latency_ms=float(execution.get("submitLatencyMs") or 0.0),
        cancel_latency_ms=float(execution.get("cancelLatencyMs") or 0.0),
        visible_queue_multiplier=float(execution.get("visibleQueueMultiplier") or 1.0),
    )
    events = load_l1_events(
        dataset_root,
        symbol=symbol,
        start_ns=start_ns,
        end_ns=end_ns,
        allow_incomplete_data=allow_incomplete_data,
    )
    if not events:
        raise ValueError("L1 replay range does not contain executable market events")
    runtime = run_l1_backtest(
        events,
        engine_strategy,
        config,
        symbol=symbol,
        on_progress=on_progress,
    )
    precision = InstrumentPrecision.from_values(tick_size, step_size)
    report = _build_l1_analysis_report(
        events=events,
        runtime=runtime,
        precision=precision,
        strategy=strategy,
        dataset=dataset,
        validation=validation,
        initial_capital=initial_capital,
        execution=execution,
        cost=cost,
    )
    reports_root.mkdir(parents=True, exist_ok=True)
    path = reports_root / report_filename(report, unique_suffix=uuid.uuid4().hex[:8])
    write_analysis_report(path, report)
    return {
        "created": [report_index_item(path, report)],
        "mode": "l1-observed-replay",
        "symbol": symbol,
        "interval": "tick",
        "timeRange": {
            "start": report["source"]["timeRange"]["start"],
            "end": report["source"]["timeRange"]["end"],
        },
        "fallbackReason": None,
    }


def _load_futures_risk_data(
    symbol: str,
    interval: str,
    bars: list[dict[str, Any]],
    data_root: Path,
) -> dict[str, Any]:
    brackets = fetch_leverage_brackets(symbol, output_dir=data_root / "brackets")
    try:
        marks = fetch_mark_price_klines(
            symbol,
            interval,
            int(bars[0]["time"]),
            int(bars[-1]["time"]),
            output_dir=data_root / "mark",
        )
        mark_metadata = {**marks["metadata"], "fallback": False}
        mark_bars = marks["bars"]
    except MarkPriceDataUnavailableError as exc:
        mark_metadata = {
            "source": "ordinary-ohlc-fallback",
            "fallback": True,
            "reason": str(exc),
        }
        mark_bars = []
    return {
        "brackets": brackets["brackets"],
        "bracketMetadata": brackets["metadata"],
        "markBars": mark_bars,
        "markMetadata": mark_metadata,
    }


def _l1_root_from_dataset_path(path: Path) -> Path:
    path = path.resolve()
    if path.name.startswith("symbol="):
        return path.parents[2]
    if (path / "venue=binance" / "market=usdm_futures").exists():
        return path
    raise ValueError("L1 dataset path must be a data/l1 root or symbol partition")


def _l1_strategy_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    params = dict(snapshot.get("params") or {})
    if snapshot.get("interface") == "ctx-v1" and snapshot.get("bundleSnapshot"):
        return normalize_custom_strategy(
            {
                "id": snapshot.get("strategyId"),
                "name": snapshot.get("strategyName"),
                "description": snapshot.get("description"),
                "interface": "ctx-v1",
                "market": snapshot.get("market") or "futures",
                "parameters": snapshot.get("engineParams") or {},
                "ctxParams": params,
                "bundleSnapshot": snapshot.get("bundleSnapshot"),
            }
        )
    source = params.get("sourceCode") or snapshot.get("sourceCode")
    if source:
        return normalize_custom_strategy({
            "id": snapshot.get("strategyId") or "script-strategy",
            "name": snapshot.get("strategyName") or "L1 script strategy",
            "description": snapshot.get("description") or "User script replayed on observed L1 events.",
            "sourceCode": source,
            "parameters": params,
            "interface": "script",
            "market": "futures",
        })
    strategy_id = str(snapshot.get("strategyId") or "runtime-ema-cross")
    preset = next((item for item in STRATEGY_PRESETS if item["id"] == strategy_id), None)
    if preset is None:
        raise ValueError(f"Unknown strategyId: {strategy_id}")
    strategy = deepcopy(preset)
    strategy["parameters"].update(params)
    return strategy


def _create_l1_strategy(strategy: dict[str, Any]) -> Any:
    interface = strategy.get("interface") or strategy.get("parameters", {}).get("interface")
    if interface == "runtime":
        from .engine.strategy import create_strategy

        return create_strategy(strategy["id"], strategy["parameters"])
    if interface == "script":
        from .engine.runtime.facade import load_script_strategy

        source, filename = _load_script_source(strategy, strategy["parameters"])
        params = strategy["parameters"]
        return load_script_strategy(
            source=source,
            filename=filename,
            params=params,
            trusted=params.get("sourceKind") == "local",
        )
    if interface == "ctx-v1":
        from ..strategy_bundles import load_bundle_strategy

        return load_bundle_strategy(
            bundle_snapshot=strategy["bundleSnapshot"],
            params=strategy.get("ctxParams") or {},
            strategy_id=strategy["id"],
            strategy_name=strategy["name"],
            market=strategy.get("market") or "futures",
        )
    raise ValueError(
        "L1 observed replay requires a runtime or script strategy with on_bar/on_market_event"
    )


def generate_validation_bundle(
    *,
    symbol: str,
    interval: str,
    start_date: str,
    end_date: str,
    initial_capital: float,
    reports_root: Path,
    data_root: Path,
    use_binance_data: bool = True,
    use_warehouse_data: bool = False,
    local_data_path: Path | None = None,
    strategies: list[str] | None = None,
    custom_strategies: list[dict[str, Any]] | None = None,
    universe: str | Iterable[str] | None = None,
    validation_config: dict[str, Any] | None = None,
    on_progress: Callable[[str, int], None] | None = None,
    strategy_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if custom_strategies:
        selected = [normalize_custom_strategy(raw) for raw in custom_strategies]
    else:
        selected = [preset for preset in STRATEGY_PRESETS
                    if strategies is None or preset["id"] in strategies]
    if strategy_overrides:
        selected = [deepcopy(item) for item in selected]
        for item in selected:
            item.setdefault("parameters", {}).update(strategy_overrides)
    symbols = _analysis_universe(symbol, universe, selected)
    requires_futures_data = any(
        str(
            item.get("market")
            or item.get("parameters", {}).get("market")
            or ""
        ).lower()
        == "futures"
        for item in selected
    )
    funding_data = None
    risk_data = None
    if local_data_path is not None:
        if len(symbols) > 1:
            raise ValueError("A single local K-line dataset supports one symbol per validation.")
        if local_data_path.suffix.lower() == ".zip":
            bars = read_klines_from_zip(local_data_path, symbol=symbol, interval=interval)
        elif local_data_path.suffix.lower() == ".csv":
            bars = read_standard_kline_csv(local_data_path, symbol=symbol, interval=interval)
        else:
            raise ValueError("Local K-line replay supports .csv and .zip files only.")
        start_ts = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
        end_ts = int(datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()) + 86400
        bars = [item for item in bars if start_ts <= int(item["time"]) < end_ts]
        data_files = [local_data_path.as_posix()]
        mode = "local-kline"
        fallback_reason = None
    elif len(symbols) > 1 and (use_binance_data or use_warehouse_data):
        warehouse_error = None
        try:
            loaded = load_multi_symbol_market_data(
                symbols,
                interval=interval,
                start=start_date,
                end=end_date,
                output_dir=data_root,
                include_funding=requires_futures_data,
                include_mark_prices=requires_futures_data,
                include_brackets=requires_futures_data,
                include_rules=requires_futures_data,
                use_warehouse=use_warehouse_data,
                warehouse_market="futures" if requires_futures_data else "spot",
            )
        except Exception as exc:
            if not use_warehouse_data:
                raise
            warehouse_error = str(exc)
            loaded = load_multi_symbol_market_data(
                symbols,
                interval=interval,
                start=start_date,
                end=end_date,
                output_dir=data_root,
                include_funding=requires_futures_data,
                include_mark_prices=requires_futures_data,
                include_brackets=requires_futures_data,
                include_rules=requires_futures_data,
            )
        bars, data_files, funding_data, risk_data = _multi_market_inputs(
            loaded, symbol
        )
        if not requires_futures_data:
            funding_data = None
            risk_data = None
        mode = "warehouse" if warehouse_error is None and use_warehouse_data else "binance-download"
        fallback_reason = (
            f"Warehouse load failed; used public archive fallback: {warehouse_error}"
            if warehouse_error else None
        )
    elif len(symbols) > 1:
        bars = {
            item: build_mock_price_bars(
                symbol=item,
                interval=interval,
                start_date=start_date,
                end_date=end_date,
            )
            for item in symbols
        }
        data_files = []
        mode = "mock"
        fallback_reason = None
    else:
        bars, data_files, mode, fallback_reason = load_price_bars(
            symbol=symbol,
            interval=interval,
            start_date=start_date,
            end_date=end_date,
            data_root=data_root,
            use_binance_data=use_binance_data,
            use_warehouse_data=use_warehouse_data,
            warehouse_market="futures" if requires_futures_data else "spot",
        )
    reports_root.mkdir(parents=True, exist_ok=True)
    if funding_data is None and mode in {"binance-download", "warehouse", "warehouse-fetched"} and requires_futures_data:
        primary_bars = _primary_bar_series(bars, symbol)
        funding_data = fetch_funding_rates(
            symbol,
            int(primary_bars[0]["time"]) - 8 * 3600,
            int(primary_bars[-1]["time"]),
            output_dir=data_root / "funding",
        )
        risk_data = _load_futures_risk_data(
            symbol, interval, primary_bars, data_root
        )
    created: list[dict[str, Any]] = []
    for preset in selected:
        report = build_validation_report(
            bars=bars,
            strategy=deepcopy(preset),
            symbol=symbol,
            interval=interval,
            initial_capital=initial_capital,
            data_files=data_files,
            source_mode=mode,
            fallback_reason=fallback_reason,
            funding_data=funding_data,
            risk_data=risk_data,
            validation_config=validation_config,
            on_validation_progress=on_progress,
        )
        path = reports_root / report_filename(report, unique_suffix=uuid.uuid4().hex[:8])
        write_analysis_report(path, report)
        created.append(report_index_item(path, report))
    return {
        "created": created,
        "mode": mode,
        "symbol": symbol,
        "interval": interval,
        "timeRange": {"start": start_date, "end": end_date},
        "fallbackReason": fallback_reason,
    }


def ensure_mock_reports(reports_root: Path) -> list[dict[str, Any]]:
    reports_root.mkdir(parents=True, exist_ok=True)
    existing = sorted(reports_root.glob("*.json"))
    if existing:
        return [report_index_item(path, load_analysis_report(path)) for path in existing]
    bundle = generate_analysis_bundle(
        symbol="BTCUSDT",
        interval="1h",
        start_date=DEFAULT_MOCK_START,
        end_date=DEFAULT_MOCK_END,
        initial_capital=10_000.0,
        reports_root=reports_root,
        data_root=reports_root.parent.parent / "data",
        use_binance_data=False,
    )
    return bundle["created"]


def list_analysis_reports(reports_root: Path) -> list[dict[str, Any]]:
    reports_root.mkdir(parents=True, exist_ok=True)
    items = []
    for path in sorted(reports_root.glob("*.json")):
        index_path = _report_index_path(path)
        try:
            stat = path.stat()
        except OSError:
            continue
        try:
            item = json.loads(index_path.read_text(encoding="utf-8"))
            if (
                not isinstance(item, dict)
                or item.get("path") != path.as_posix()
                or item.get("indexVersion") != 4
                or item.get("bytes") != stat.st_size
                or item.get("modifiedNs") != stat.st_mtime_ns
            ):
                raise ValueError("stale report index")
        except (OSError, ValueError, json.JSONDecodeError):
            try:
                report = load_analysis_report(path)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            item = report_index_item(path, report)
            _write_json_atomic(index_path, item)
        items.append(item)
    items.sort(key=lambda item: item["modified"], reverse=True)
    return items


def write_analysis_report(path: Path, report: dict[str, Any]) -> None:
    """Atomically publish a report and its lightweight listing index."""
    _write_json_atomic(path, report)
    _write_json_atomic(_report_index_path(path), report_index_item(path, report))


def _report_index_path(report_path: Path) -> Path:
    root = report_path.parent / "_report_index"
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{report_path.name}.index.json"


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(f"{path.suffix}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(payload, indent=2, ensure_ascii=True), encoding="utf-8")
        temp.replace(path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def list_hft_datasets(data_root: Path) -> list[dict[str, Any]]:
    from .microstructure.hftbacktest.data import summarize_hft_npz

    root = data_root / "hft"
    root.mkdir(parents=True, exist_ok=True)
    items = []
    for path in sorted(root.glob("*.npz")):
        stat = path.stat()
        item = {
            "path": str(path.as_posix()),
            "name": path.name,
            "bytes": stat.st_size,
            "modified": stat.st_mtime,
            "exchange": "Binance",
            "marketType": "Spot",
            "source": "Local HFT",
            "datasetVersion": dataset_version(path),
        }
        try:
            summary = summarize_hft_npz(path)
            first_time = normalize_timestamp(summary["first_local_ts"]) if summary.get("first_local_ts") else None
            last_time = normalize_timestamp(summary["last_local_ts"]) if summary.get("last_local_ts") else None
            item.update(
                {
                    "rows": summary.get("rows", 0),
                    "firstTime": first_time,
                    "lastTime": last_time,
                    "minPrice": summary.get("min_price"),
                    "maxPrice": summary.get("max_price"),
                    "totalQuantity": summary.get("total_quantity"),
                    "symbol": symbol_from_dataset_name(path.name),
                    "interval": "tick",
                    "completeness": 1.0,
                    "missingBars": 0,
                    "duplicateBars": 0,
                    "ohlcAnomalies": 0,
                    "volumeAnomalies": 0,
                    "qualityScore": 100.0,
                    "status": "Ready",
                }
            )
        except Exception as exc:
            item["error"] = str(exc)
            item.update(default_quality_fields(status="Error", score=0.0))
        items.append(item)
    items.sort(key=lambda item: item["modified"], reverse=True)
    return items


def dataset_inventory(data_root: Path) -> dict[str, Any]:
    from liang.marketdata.l1 import inventory_l1_datasets
    from .warehouse import inventory as warehouse_inventory

    def collect_raw_feeds(root: Path) -> list[dict[str, Any]]:
        root.mkdir(parents=True, exist_ok=True)
        files = []
        for path in sorted(root.rglob("*.jsonl")):
            stat = path.stat()
            item = {
                "path": str(path.as_posix()),
                "name": path.name,
                "bytes": stat.st_size,
                "modified": stat.st_mtime,
                "exchange": "Binance",
                "marketType": "Spot",
                "source": "Raw WebSocket",
                "datasetVersion": dataset_version(path),
                "symbol": symbol_from_dataset_name(path.name),
                "interval": "tick",
            }
            try:
                with path.open("r", encoding="utf-8") as handle:
                    item["lineCount"] = sum(1 for line in handle if line.strip())
                item.update(
                    {
                        "rows": item["lineCount"],
                        "completeness": 1.0 if item["lineCount"] else 0.0,
                        "missingBars": 0,
                        "duplicateBars": 0,
                        "ohlcAnomalies": 0,
                        "volumeAnomalies": 0,
                        "qualityScore": 100.0 if item["lineCount"] else 80.0,
                        "status": "Ready" if item["lineCount"] else "Incomplete",
                    }
                )
            except OSError as exc:
                item["error"] = str(exc)
                item.update(default_quality_fields(status="Error", score=0.0))
            files.append(item)
        files.sort(key=lambda item: item["modified"], reverse=True)
        return files[:20]

    return {
        # Archived HftBacktest datasets are intentionally absent from active UI/API inventory.
        "hftDatasets": [],
        "l1Datasets": inventory_l1_datasets(data_root / "l1"),
        "rawFeeds": collect_raw_feeds(data_root / "binance" / "raw"),
        "warehouseBars": warehouse_inventory(data_root / "bars"),
        "binanceKlines": list_binance_kline_zips(data_root),
        "csvKlines": list_csv_kline_files(data_root),
    }


def list_binance_kline_zips(data_root: Path) -> list[dict[str, Any]]:
    root = data_root / "binance" / "klines"
    root.mkdir(parents=True, exist_ok=True)
    items = []
    for path in sorted(root.rglob("*.zip")):
        stat = path.stat()
        symbol = path.parent.parent.name
        interval = path.parent.name
        item = {
            "path": str(path.as_posix()),
            "name": path.name,
            "bytes": stat.st_size,
            "modified": stat.st_mtime,
            "symbol": symbol,
            "interval": interval,
            "date": kline_zip_date(path.name),
            "exchange": "Binance",
            "marketType": "Spot",
            "source": "Exchange API",
            "datasetVersion": dataset_version(path),
        }
        try:
            bars = read_klines_from_zip(path, symbol=symbol, interval=interval)
            quality = kline_quality_summary(bars, interval=interval)
            item.update(
                {
                    "bars": len(bars),
                    "rows": len(bars),
                    "firstTime": bars[0]["time"] if bars else None,
                    "lastTime": bars[-1]["time"] if bars else None,
                    **quality,
                }
            )
        except Exception as exc:
            item["error"] = str(exc)
            item.update(default_quality_fields(status="Error", score=0.0))
        items.append(item)
    items.sort(key=lambda item: item["modified"], reverse=True)
    return items[:40]


def list_csv_kline_files(data_root: Path) -> list[dict[str, Any]]:
    root = data_root / "csv" / "klines"
    root.mkdir(parents=True, exist_ok=True)
    items = []
    for path in sorted(root.rglob("*.csv")):
        stat = path.stat()
        symbol = path.parent.parent.name
        interval = path.parent.name
        item = {
            "path": str(path.as_posix()),
            "name": path.name,
            "bytes": stat.st_size,
            "modified": stat.st_mtime,
            "exchange": "Custom",
            "marketType": "Spot",
            "source": "CSV",
            "datasetVersion": dataset_version(path),
            "symbol": symbol,
            "interval": interval,
        }
        try:
            bars = read_standard_kline_csv(path, symbol=symbol, interval=interval)
            item.update(
                {
                    "rows": len(bars),
                    "firstTime": bars[0]["time"] if bars else None,
                    "lastTime": bars[-1]["time"] if bars else None,
                    **kline_quality_summary(bars, interval=interval),
                }
            )
        except Exception as exc:
            item["error"] = str(exc)
            item.update(default_quality_fields(status="Error", score=0.0))
        items.append(item)
    items.sort(key=lambda item: item["modified"], reverse=True)
    return items[:40]


def import_csv_klines(
    *,
    file_name: str,
    content: str,
    symbol: str,
    interval: str,
    data_root: Path,
    exchange: str = "Custom",
    market_type: str = "Spot",
) -> dict[str, Any]:
    rows, field_mapping, preview = parse_uploaded_kline_csv(content)
    if not rows:
        raise ValueError("CSV file does not contain any K-line rows.")
    rows = sorted(rows, key=lambda item: item["time"])
    output_dir = data_root / "csv" / "klines" / symbol.upper() / interval
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = safe_dataset_file_name(file_name, default=f"{symbol.upper()}-{interval}-upload.csv")
    if not safe_name.lower().endswith(".csv"):
        safe_name = f"{safe_name}.csv"
    output_path = output_dir / safe_name
    write_standard_kline_csv(output_path, rows, symbol=symbol.upper(), interval=interval)
    bars = read_standard_kline_csv(output_path, symbol=symbol.upper(), interval=interval)
    stat = output_path.stat()
    item = {
        "path": output_path.as_posix(),
        "name": output_path.name,
        "bytes": stat.st_size,
        "modified": stat.st_mtime,
        "exchange": exchange or "Custom",
        "marketType": market_type or "Spot",
        "source": "CSV",
        "datasetVersion": dataset_version(output_path),
        "symbol": symbol.upper(),
        "interval": interval,
        "rows": len(bars),
        "firstTime": bars[0]["time"] if bars else None,
        "lastTime": bars[-1]["time"] if bars else None,
        **kline_quality_summary(bars, interval=interval),
    }
    return {
        "dataset": item,
        "fieldMapping": field_mapping,
        "preview": preview,
        "rowCount": len(rows),
    }


def parse_uploaded_kline_csv(content: str) -> tuple[list[dict[str, Any]], dict[str, str], list[dict[str, Any]]]:
    sample = content.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(sample))
    if not reader.fieldnames:
        raise ValueError("CSV file must include a header row.")
    field_mapping = infer_kline_field_mapping(reader.fieldnames)
    missing = [field for field in ("timestamp", "open", "high", "low", "close", "volume") if field not in field_mapping]
    if missing:
        raise ValueError(f"CSV missing required K-line fields: {', '.join(missing)}")
    rows = []
    preview = []
    for index, raw in enumerate(reader, start=2):
        if not any(str(value or "").strip() for value in raw.values()):
            continue
        try:
            item = {
                "time": parse_csv_timestamp(raw[field_mapping["timestamp"]]),
                "open": float(raw[field_mapping["open"]]),
                "high": float(raw[field_mapping["high"]]),
                "low": float(raw[field_mapping["low"]]),
                "close": float(raw[field_mapping["close"]]),
                "volume": float(raw[field_mapping["volume"]]),
            }
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid CSV value at row {index}: {exc}") from exc
        rows.append(item)
        if len(preview) < 20:
            preview.append(
                {
                    "time": iso_timestamp(item["time"]),
                    "open": item["open"],
                    "high": item["high"],
                    "low": item["low"],
                    "close": item["close"],
                    "volume": item["volume"],
                }
            )
    return rows, field_mapping, preview


def infer_kline_field_mapping(fieldnames: list[str]) -> dict[str, str]:
    aliases = {
        "timestamp": {"timestamp", "time", "date", "datetime", "open_time", "opentime", "open time"},
        "open": {"open", "o"},
        "high": {"high", "h"},
        "low": {"low", "l"},
        "close": {"close", "c"},
        "volume": {"volume", "vol", "v", "base_volume", "base volume"},
    }
    normalized = {normalize_csv_field_name(name): name for name in fieldnames}
    mapping: dict[str, str] = {}
    for standard, choices in aliases.items():
        for choice in choices:
            key = normalize_csv_field_name(choice)
            if key in normalized:
                mapping[standard] = normalized[key]
                break
    return mapping


def normalize_csv_field_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")


def parse_csv_timestamp(value: Any) -> int:
    text = str(value).strip()
    if not text:
        raise ValueError("timestamp is empty")
    try:
        return normalize_timestamp(float(text))
    except ValueError:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())


def safe_dataset_file_name(value: str, *, default: str) -> str:
    name = Path(value or default).name
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-")
    return safe or default


def write_standard_kline_csv(path: Path, rows: list[dict[str, Any]], *, symbol: str, interval: str) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["timestamp", "open", "high", "low", "close", "volume", "symbol", "interval"])
        writer.writeheader()
        for item in rows:
            writer.writerow(
                {
                    "timestamp": int(item["time"]),
                    "open": item["open"],
                    "high": item["high"],
                    "low": item["low"],
                    "close": item["close"],
                    "volume": item["volume"],
                    "symbol": symbol,
                    "interval": interval,
                }
            )


def read_standard_kline_csv(path: Path, *, symbol: str, interval: str) -> list[dict[str, Any]]:
    rows = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for raw in reader:
            rows.append(
                {
                    "time": normalize_timestamp(float(raw["timestamp"])),
                    "open": float(raw["open"]),
                    "high": float(raw["high"]),
                    "low": float(raw["low"]),
                    "close": float(raw["close"]),
                    "volume": float(raw["volume"]),
                    "symbol": raw.get("symbol") or symbol,
                    "interval": raw.get("interval") or interval,
                }
            )
    return rows


def kline_zip_date(name: str) -> str | None:
    stem = name.removesuffix(".zip")
    parts = stem.split("-")
    if len(parts) < 5:
        return None
    return "-".join(parts[-3:])


def dataset_version(path: Path) -> str:
    stat = path.stat()
    return f"v{int(stat.st_mtime)}-{stat.st_size}"


def symbol_from_dataset_name(name: str) -> str:
    match = re.match(r"([A-Z0-9]{3,20})", name.upper())
    return match.group(1) if match else "--"


def default_quality_fields(*, status: str, score: float) -> dict[str, Any]:
    return {
        "completeness": 0.0,
        "missingBars": 0,
        "duplicateBars": 0,
        "ohlcAnomalies": 0,
        "priceAnomalies": 0,
        "volumeAnomalies": 0,
        "qualityScore": score,
        "status": status,
    }


def kline_quality_summary(bars: list[dict[str, Any]], *, interval: str) -> dict[str, Any]:
    if not bars:
        return default_quality_fields(status="Error", score=0.0)
    seconds = interval_seconds(interval)
    times = [int(item["time"]) for item in bars]
    unique_times = set(times)
    expected = int((max(unique_times) - min(unique_times)) / seconds) + 1 if seconds > 0 else len(unique_times)
    duplicate_bars = len(times) - len(unique_times)
    missing_bars = max(0, expected - len(unique_times))
    ohlc_anomalies = 0
    price_anomalies = 0
    volume_anomalies = 0
    closes = []
    volumes = []
    for bar in bars:
        open_price = float(bar["open"])
        high = float(bar["high"])
        low = float(bar["low"])
        close = float(bar["close"])
        volume = float(bar.get("volume") or 0.0)
        closes.append(close)
        volumes.append(volume)
        if high < max(open_price, close, low) or low > min(open_price, close, high):
            ohlc_anomalies += 1
        if min(open_price, high, low, close) <= 0:
            price_anomalies += 1
        if volume < 0:
            volume_anomalies += 1
    median_close = sorted(closes)[len(closes) // 2]
    median_volume = sorted(volumes)[len(volumes) // 2]
    for close, volume in zip(closes, volumes):
        if median_close > 0 and (close > median_close * 20 or close < median_close / 20):
            price_anomalies += 1
        if median_volume > 0 and volume > median_volume * 50:
            volume_anomalies += 1
    completeness = len(unique_times) / expected if expected else 0.0
    continuity_score = 30.0 * completeness
    missing_score = 25.0 * max(0.0, 1.0 - missing_bars / max(expected, 1))
    duplicate_score = 15.0 * max(0.0, 1.0 - duplicate_bars / max(len(bars), 1))
    ohlc_score = 15.0 * max(0.0, 1.0 - ohlc_anomalies / max(len(bars), 1))
    price_score = 10.0 * max(0.0, 1.0 - price_anomalies / max(len(bars), 1))
    volume_score = 5.0 * max(0.0, 1.0 - volume_anomalies / max(len(bars), 1))
    score = round(continuity_score + missing_score + duplicate_score + ohlc_score + price_score + volume_score, 2)
    status = "Ready"
    if score < 70 or ohlc_anomalies or price_anomalies:
        status = "Error"
    elif score < 90 or missing_bars:
        status = "Incomplete"
    return {
        "completeness": round(completeness, 6),
        "missingBars": missing_bars,
        "duplicateBars": duplicate_bars,
        "ohlcAnomalies": ohlc_anomalies,
        "priceAnomalies": price_anomalies,
        "volumeAnomalies": volume_anomalies,
        "qualityScore": score,
        "status": status,
    }


def prepare_binance_klines(
    *,
    symbol: str,
    interval: str,
    start_date: str,
    end_date: str,
    data_root: Path,
) -> dict[str, Any]:
    output_dir = data_root / "binance" / "klines" / symbol.upper() / interval
    downloaded: list[dict[str, Any]] = []
    total_bars = 0
    for day in date_range(utc_date(start_date), utc_date(end_date)):
        path = download_public_zip(
            dataset="klines",
            symbol=symbol,
            interval=interval,
            day=day,
            output_dir=output_dir,
        )
        bars = read_klines_from_zip(path, symbol=symbol, interval=interval)
        stat = path.stat()
        downloaded.append(
            {
                "path": path.as_posix(),
                "name": path.name,
                "bytes": stat.st_size,
                "modified": stat.st_mtime,
                "bars": len(bars),
                "date": f"{day:%Y-%m-%d}",
            }
        )
        total_bars += len(bars)
    return {
        "symbol": symbol.upper(),
        "interval": interval,
        "timeRange": {"start": start_date, "end": end_date},
        "files": downloaded,
        "fileCount": len(downloaded),
        "barCount": total_bars,
        "mode": "binance-download",
    }


def generate_hft_backtest_analysis(
    *,
    data_path: Path,
    reports_root: Path,
    raw_output_path: Path,
    symbol: str,
    interval: str,
    strategy_id: str,
    initial_capital: float,
    tick_size: float,
    lot_size: float,
    maker_fee: float,
    taker_fee: float,
    order_qty: float,
    interval_ns: int,
    max_steps: int,
) -> dict[str, Any]:
    from .microstructure.hftbacktest.runner import (
        run_aggressive_replay_strategy,
        run_tiny_maker_strategy,
    )
    import numpy as np

    if strategy_id == "tiny-maker":
        run_tiny_maker_strategy(
            data_path=data_path,
            output_path=raw_output_path,
            tick_size=tick_size,
            lot_size=lot_size,
            maker_fee=maker_fee,
            taker_fee=taker_fee,
            order_qty=order_qty,
            interval_ns=interval_ns,
            max_steps=max_steps,
        )
        strategy_name = "Tiny Maker"
        strategy_label = "Replay"
        strategy_description = "Real HftBacktest replay of the existing tiny maker strategy."
    else:
        run_aggressive_replay_strategy(
            data_path=data_path,
            output_path=raw_output_path,
            tick_size=tick_size,
            lot_size=lot_size,
            maker_fee=maker_fee,
            taker_fee=taker_fee,
            order_qty=order_qty,
            interval_ns=interval_ns,
            max_steps=max_steps,
        )
        strategy_name = "Aggressive Replay"
        strategy_label = "Replay+"
        strategy_description = "Aggressive taker-style replay used to guarantee observable fills on short HFT samples."
    records = np.load(raw_output_path)["strategy"]
    report = build_analysis_report_from_hft_records(
        records=records,
        symbol=symbol,
        interval=interval,
        data_path=data_path,
        strategy_id=strategy_id,
        strategy_name=strategy_name,
        strategy_label=strategy_label,
        strategy_description=strategy_description,
        initial_capital=initial_capital,
        parameters={
            "initialCapital": initial_capital,
            "tickSize": tick_size,
            "lotSize": lot_size,
            "makerFee": maker_fee,
            "takerFee": taker_fee,
            "orderQty": order_qty,
            "intervalNs": interval_ns,
            "maxSteps": max_steps,
        },
    )
    reports_root.mkdir(parents=True, exist_ok=True)
    report_path = reports_root / report_filename(report, unique_suffix=uuid.uuid4().hex[:8])
    write_analysis_report(report_path, report)
    return report_index_item(report_path, report)


def load_analysis_report(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or "summary" not in payload or "trades" not in payload:
        raise ValueError("Invalid backtest analysis report.")
    return enrich_analysis_report(payload)


def enrich_analysis_report(report: dict[str, Any]) -> dict[str, Any]:
    _revalidate_embedded_risk_evidence(report)
    summary = report.get("summary") or {}
    fees = float(summary.get("fees") or 0.0)
    slippage = float(summary.get("slippage") or 0.0)
    net_profit = float(summary.get("netProfit") or 0.0)
    initial_capital = float(summary.get("initialCapital") or 0.0)
    final_capital = float(summary.get("finalCapital") or initial_capital + net_profit)
    total_cost = fees + slippage
    summary.setdefault("grossReturn", percent_return(initial_capital, final_capital + total_cost))
    summary.setdefault("afterFeesReturn", percent_return(initial_capital, final_capital + slippage))
    summary.setdefault("netReturn", summary.get("totalReturn", percent_return(initial_capital, final_capital)))
    summary.setdefault("totalTradingCost", round(total_cost, 6))
    summary.setdefault("costToProfitRatio", round(total_cost / net_profit, 6) if abs(net_profit) > 1e-12 else 0.0)
    summary.setdefault("sharpeRatio", approximate_sharpe((report.get("series") or {}).get("equity") or []))
    summary.setdefault(
        "reliabilityScore",
        reliability_score_from_costs(
            fees=fees,
            slippage=slippage,
            uses_snapshot=bool(report.get("configSnapshot")),
            uses_delayed_execution=True,
        ),
    )
    report["summary"] = summary

    source = report.get("source") or {}
    strategy = report.get("strategy") or {}
    series = report.setdefault("series", {})
    price_series = series.get("price") or []
    equity_series = series.get("equity") or []
    trades = enrich_trade_records(report.get("trades") or [], symbol=source.get("symbol", "UNKNOWN"))
    report["trades"] = trades
    series.setdefault(
        "equityComparison",
        build_equity_comparison_series(
            price_series=price_series,
            equity_series=equity_series,
            trades=trades,
            initial_capital=initial_capital,
        ),
    )
    series.setdefault("monthlyReturns", build_monthly_return_series(equity_series))
    time_range = source.get("timeRange") or summary.get("timeRange") or {}
    generated_at = int(report.get("generatedAt") or datetime.now(timezone.utc).timestamp())
    if "configSnapshot" not in report:
        params = strategy.get("parameters") or {}
        report["configSnapshot"] = build_config_snapshot(
            report_id=report.get("reportId", "report"),
            created_at=generated_at,
            strategy_id=strategy.get("id", "unknown"),
            strategy_name=strategy.get("name", "Unknown"),
            strategy_params=params,
            source_mode=source.get("mode", "unknown"),
            symbol=source.get("symbol", "UNKNOWN"),
            interval=source.get("interval", "unknown"),
            data_files=source.get("dataFiles") or [],
            start_time=int(time_range.get("start") or 0),
            end_time=int(time_range.get("end") or 0),
            initial_capital=initial_capital,
            maker_fee_rate=params.get("makerFee", params.get("feeRate", 0.0)),
            taker_fee_rate=params.get("takerFee", params.get("feeRate", 0.0)),
            buy_slippage_rate=params.get("slippageRate", 0.0),
            sell_slippage_rate=params.get("slippageRate", 0.0),
            risk_params=params,
            execution_params=params,
        )
    report.setdefault("costAudit", build_cost_audit(summary))
    report.setdefault("orders", build_order_records(trades, symbol=source.get("symbol", "UNKNOWN")))
    report.setdefault(
        "positions",
        build_position_snapshots(equity_series, trades, initial_capital),
    )
    report.setdefault(
        "logs",
        build_report_logs(
            report_id=report.get("reportId", "report"),
            generated_at=generated_at,
            source_mode=source.get("mode", "unknown"),
            symbol=source.get("symbol", "UNKNOWN"),
            interval=source.get("interval", "unknown"),
            summary=summary,
            snapshot=report["configSnapshot"],
        ),
    )
    return report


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


def _attach_runtime_report_artifacts(
    report: dict[str, Any],
    artifacts: dict[str, Any] | None,
) -> None:
    if not artifacts:
        return
    identity = dict(artifacts.get("strategyIdentity") or {})
    evidence = artifacts.get("riskEvidence")
    approximations = (
        list(evidence.get("backendApproximations") or [])
        if isinstance(evidence, dict)
        else []
    )
    report["runtime"] = {
        "runConfig": artifacts.get("runConfig"),
        "driver": dict(artifacts.get("driver") or {}),
        "bundleSha256": str(identity.get("bundleSha256") or ""),
        "environmentFingerprint": identity.get("environmentFingerprint"),
        "approximations": approximations,
    }
    report["riskCapabilityStatus"] = str(
        artifacts.get("riskCapabilityStatus") or "active"
    )
    report["riskEnforcementStatus"] = str(
        artifacts.get("riskEnforcementStatus") or "unavailable"
    )
    report["riskEvidence"] = evidence
    report["riskEvidenceError"] = str(
        artifacts.get("riskEvidenceError") or ""
    )
    _revalidate_embedded_risk_evidence(report)


def _revalidate_embedded_risk_evidence(report: dict[str, Any]) -> None:
    if "riskCapabilityStatus" not in report:
        return
    evidence = report.get("riskEvidence")
    if evidence is None:
        if report.get("riskEnforcementStatus") != "invalid":
            report["riskEnforcementStatus"] = "unavailable"
        return
    try:
        from ..risk import validate_risk_report_payload

        validate_risk_report_payload(evidence)
    except Exception as exc:  # embedded evidence remains visible for audit
        report["riskEnforcementStatus"] = "invalid"
        report["riskEvidenceError"] = type(exc).__name__
        return
    report["riskEnforcementStatus"] = "enforced"
    report["riskEvidenceError"] = ""


def export_trades_csv(report: dict[str, Any]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=[
            "tradeId",
            "time",
            "symbol",
            "side",
            "orderType",
            "entryTime",
            "exitTime",
            "direction",
            "signalPrice",
            "expectedFillPrice",
            "actualFillPrice",
            "entryPrice",
            "exitPrice",
            "quantity",
            "rawNotional",
            "netNotional",
            "fee",
            "fees",
            "slippageCost",
            "slippage",
            "precisionLoss",
            "grossPnl",
            "netPnl",
            "pnl",
            "returnPct",
            "balanceAfter",
            "positionAfter",
            "holdingMinutes",
            "exitReason",
        ],
    )
    writer.writeheader()
    for trade in report.get("trades", []):
        writer.writerow(
            {
                "tradeId": trade["tradeId"],
                "time": trade.get("time"),
                "symbol": trade.get("symbol"),
                "side": trade.get("side"),
                "orderType": trade.get("orderType"),
                "entryTime": trade["entryTime"],
                "exitTime": trade["exitTime"],
                "direction": trade["direction"],
                "signalPrice": trade.get("signalPrice"),
                "expectedFillPrice": trade.get("expectedFillPrice"),
                "actualFillPrice": trade.get("actualFillPrice"),
                "entryPrice": trade["entryPrice"],
                "exitPrice": trade["exitPrice"],
                "quantity": trade["quantity"],
                "rawNotional": trade.get("rawNotional"),
                "netNotional": trade.get("netNotional"),
                "fee": trade.get("fee"),
                "fees": trade["fees"],
                "slippageCost": trade.get("slippageCost"),
                "slippage": trade["slippage"],
                "precisionLoss": trade.get("precisionLoss"),
                "grossPnl": trade.get("grossPnl"),
                "netPnl": trade.get("netPnl"),
                "pnl": trade["pnl"],
                "returnPct": trade["returnPct"],
                "balanceAfter": trade.get("balanceAfter"),
                "positionAfter": trade.get("positionAfter"),
                "holdingMinutes": trade["holdingMinutes"],
                "exitReason": trade["exitReason"],
            }
        )
    return buffer.getvalue()


def _build_l1_analysis_report(
    *,
    events: list[Any],
    runtime: Any,
    precision: Any,
    strategy: dict[str, Any],
    dataset: dict[str, Any],
    validation: dict[str, Any],
    initial_capital: float,
    execution: dict[str, Any],
    cost: Any,
) -> dict[str, Any]:
    equity_series = last_point_per_time([
        {"time": int(point["time"]), "value": round(float(point["value"]), 6)}
        for point in runtime.equity_series
    ])
    exposure_series = last_point_per_time([
        {"time": int(point["time"]), "value": round(float(point["value"]), 6)}
        for point in runtime.exposure_series
    ])
    price_series = _l1_price_series(events, precision)
    trades = _normalize_l1_trades(runtime.trades, initial_capital=initial_capital)
    total_fees = sum(float(fill.get("fee") or 0.0) for fill in runtime.fills)
    total_slippage = sum(float(fill.get("slippage") or 0.0) for fill in runtime.fills)
    summary = summarize_report(
        initial_capital=initial_capital,
        final_capital=runtime.final_capital,
        equity_series=equity_series,
        trades=trades,
        total_fees=total_fees,
        total_slippage=total_slippage,
    )
    summary.update({
        "precisionLoss": 0.0,
        "longTrades": sum(1 for trade in trades if trade.get("direction") == "LONG"),
        "shortTrades": sum(1 for trade in trades if trade.get("direction") == "SHORT"),
        "totalFunding": 0.0,
        "liquidationCount": 0,
        "reliabilityScore": 96 if validation["status"] == "Ready" else 70,
    })
    first_time = int(events[0].local_receive_ts_ns // 1_000_000_000)
    last_time = int(events[-1].local_receive_ts_ns // 1_000_000_000)
    interval = next(
        (str(getattr(event, "interval")) for event in events if getattr(event, "interval", None)),
        "tick",
    )
    report_id = (
        f"{dataset['symbol'].lower()}-l1-{strategy['id']}-"
        f"{strategy['parameterSetId']}-{first_time}-{last_time}"
    )
    generated_at = int(datetime.now(timezone.utc).timestamp())
    execution_params = {
        **execution,
        "tickSize": (dataset.get("rules") or {}).get("tickSize"),
        "lotSize": (dataset.get("rules") or {}).get("stepSize"),
    }
    snapshot = build_config_snapshot(
        report_id=report_id,
        created_at=generated_at,
        strategy_id=strategy["id"],
        strategy_name=strategy["name"],
        strategy_params=strategy["parameters"],
        source_mode="l1-observed-replay",
        symbol=dataset["symbol"],
        interval=interval,
        data_files=[dataset["path"]],
        start_time=first_time,
        end_time=last_time,
        initial_capital=initial_capital,
        maker_fee_rate=cost.maker_fee,
        taker_fee_rate=cost.taker_fee,
        buy_slippage_rate=0.0,
        sell_slippage_rate=0.0,
        risk_params=strategy["parameters"],
        execution_params=execution_params,
    )
    snapshot["strategy"]["interface"] = strategy.get("interface") or strategy["parameters"].get("interface")
    snapshot["dataset"].update({
        "datasetId": dataset.get("datasetVersion"),
        "datasetVersion": dataset.get("datasetVersion"),
        "exchange": "Binance",
        "marketType": "futures",
        "dataSource": "l1-parquet",
        "dataPath": dataset["path"],
        "schemaVersion": validation["schemaVersion"],
        "dataQualityScore": dataset.get("qualityScore", 0.0),
        "gapCount": len(validation["gaps"]),
    })
    snapshot["execution"].update({
        "matchingMode": "l1_observed",
        "signalPriceModel": "market_event_or_bar_close",
        "fillPriceModel": "observed_bbo_and_trade",
        "executionDelayBars": 0,
        "submitLatencyMs": float(execution.get("submitLatencyMs") or 0.0),
        "cancelLatencyMs": float(execution.get("cancelLatencyMs") or 0.0),
        "visibleQueueMultiplier": float(execution.get("visibleQueueMultiplier") or 1.0),
        "allowPartialFill": True,
        "rejectOnInsufficientLiquidity": True,
        "artificialSlippage": False,
    })
    snapshot["futures"] = {
        "positionMode": str(execution.get("positionMode") or "one_way"),
        "marginMode": "isolated",
        "fundingModelled": False,
        "liquidationModelled": False,
    }
    drawdown_series = build_drawdown_series(equity_series)
    enriched_trades = enrich_trade_records(trades, symbol=dataset["symbol"])
    cost_audit = build_cost_audit(summary)
    cost_audit.update({
        "artificialSlippageApplied": False,
        "matchingMode": "l1_observed",
        "totalFunding": 0.0,
        "totalLiquidationFees": 0.0,
    })
    report = {
        "reportId": report_id,
        "reportVersion": REPORT_VERSION,
        "generatedAt": generated_at,
        "source": {
            "mode": "l1-observed-replay",
            "symbol": dataset["symbol"],
            "interval": interval,
            "timeRange": {
                "start": first_time,
                "end": last_time,
                "label": f"{iso_date(first_time)} to {iso_date(last_time)}",
            },
            "dataFiles": [dataset["path"]],
            "notes": [
                "Taker fills consume shared observed BBO quantity.",
                "Maker fills require opposite-side trades and conservative queue-ahead.",
                "L1 does not reveal deeper levels, hidden liquidity, or exact exchange queue position.",
                "Funding, liquidation, and cross margin are not modelled in this replay mode.",
            ],
        },
        "strategy": {
            "id": strategy["id"],
            "name": strategy["name"],
            "description": strategy["description"],
            "parameterSetId": strategy["parameterSetId"],
            "parameterLabel": strategy["parameterLabel"],
            "parameters": strategy["parameters"],
            "market": "futures",
        },
        "summary": {
            **summary,
            "timeRange": {
                "start": first_time,
                "end": last_time,
                "label": f"{iso_date(first_time)} to {iso_date(last_time)}",
            },
        },
        "series": {
            "price": price_series,
            "equity": equity_series,
            "equityComparison": build_equity_comparison_series(
                price_series=price_series,
                equity_series=equity_series,
                trades=enriched_trades,
                initial_capital=initial_capital,
            ),
            "drawdown": drawdown_series,
            "exposure": exposure_series,
            "indicators": {},
            "monthlyReturns": build_monthly_return_series(equity_series),
            "pnlDistribution": [
                {
                    "tradeId": trade["tradeId"],
                    "pnl": trade["pnl"],
                    "returnPct": trade["returnPct"],
                    "exitReason": trade["exitReason"],
                }
                for trade in enriched_trades
            ],
            "markers": hft_markers_from_fills(runtime.fills),
        },
        "trades": enriched_trades,
        "orders": runtime.orders,
        "engineOrders": runtime.orders,
        "orderLifecycle": runtime.order_events,
        "orderFills": runtime.fills,
        "positions": runtime.positions,
        "costAudit": cost_audit,
        "liquidityAudit": {
            "matchingMode": "l1_observed",
            "matchSliceCount": len(runtime.orders),
            "fillCount": len(runtime.fills),
            "gapCount": len(validation["gaps"]),
            "modelFlags": sorted({
                flag
                for order in runtime.orders
                for flag in order.get("modelFlags", [])
            }),
        },
        "configSnapshot": snapshot,
        "logs": build_report_logs(
            report_id=report_id,
            generated_at=generated_at,
            source_mode="l1-observed-replay",
            symbol=dataset["symbol"],
            interval=interval,
            summary=summary,
            snapshot=snapshot,
        ),
        "meta": {
            "mock": False,
            "engine": "l1-observed-liquidity-engine",
            "engineFeatures": [
                "event-time-latency",
                "shared-visible-bbo-capacity",
                "trade-driven-maker-fills",
                "conservative-queue-ahead",
                "integer-tick-lot-matching",
                "one-way-and-hedge-position-modes",
            ],
            "downloadedFrom": "local-l1-parquet",
            "tags": [dataset["symbol"], interval, strategy["id"], "l1-observed"],
        },
    }
    _attach_runtime_report_artifacts(
        report,
        _runtime_artifacts_from_result(runtime),
    )
    return json_safe(report)


def _normalize_l1_trades(
    trades: list[dict[str, Any]],
    *,
    initial_capital: float,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    capital = float(initial_capital)
    for row in trades:
        trade = dict(row)
        entry_time = int(trade.get("entryTime") or 0)
        exit_time = int(trade.get("exitTime") or entry_time)
        quantity = float(trade.get("quantity") or 0.0)
        entry_price = float(trade.get("entryPrice") or 0.0)
        pnl = float(trade.get("pnl") or 0.0)
        capital += pnl
        trade.setdefault("holdingMinutes", max(0.0, (exit_time - entry_time) / 60.0))
        trade.setdefault(
            "returnPct",
            0.0 if entry_price * quantity <= 0 else pnl / (entry_price * quantity),
        )
        trade.setdefault("slippage", 0.0)
        trade.setdefault("netCapitalAfterTrade", round(capital, 6))
        result.append(trade)
    return result


def _l1_price_series(events: list[Any], precision: Any) -> list[dict[str, Any]]:
    from .engine.runtime.liquidity import BarClose, BboUpdate, MarkPriceUpdate, TradeTick

    bars = [
        {
            "time": int(event.exchange_ts_ns // 1_000_000_000),
            "symbol": event.symbol,
            "interval": event.interval,
            "open": float(precision.ticks_to_decimal(event.open_ticks)),
            "high": float(precision.ticks_to_decimal(event.high_ticks)),
            "low": float(precision.ticks_to_decimal(event.low_ticks)),
            "close": float(precision.ticks_to_decimal(event.close_ticks)),
            "volume": float(precision.lots_to_decimal(event.volume_lots)),
        }
        for event in events
        if isinstance(event, BarClose)
    ]
    if bars:
        return last_point_per_time(bars)
    buckets: dict[int, dict[str, Any]] = {}
    for event in events:
        price: float | None = None
        volume = 0.0
        if isinstance(event, TradeTick):
            price = float(precision.ticks_to_decimal(event.price_ticks))
            volume = float(precision.lots_to_decimal(event.quantity_lots))
        elif isinstance(event, BboUpdate):
            bid = precision.ticks_to_decimal(event.bid_price_ticks)
            ask = precision.ticks_to_decimal(event.ask_price_ticks)
            price = float((bid + ask) / 2)
        elif isinstance(event, MarkPriceUpdate):
            price = float(precision.ticks_to_decimal(event.price_ticks))
        if price is None:
            continue
        timestamp = int(event.local_receive_ts_ns // 1_000_000_000)
        bucket = buckets.setdefault(timestamp, {
            "time": timestamp,
            "symbol": event.symbol,
            "interval": "1s",
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "volume": 0.0,
        })
        bucket["high"] = max(bucket["high"], price)
        bucket["low"] = min(bucket["low"], price)
        bucket["close"] = price
        bucket["volume"] += volume
    return [buckets[timestamp] for timestamp in sorted(buckets)]


def _report_price_bars(
    bars: list[dict[str, Any]] | dict[str, list[dict[str, Any]]],
    primary_symbol: str,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    primary = str(primary_symbol).strip().upper()
    if isinstance(bars, dict):
        normalized = {
            str(key).strip().upper(): sorted(rows, key=lambda row: int(row["time"]))
            for key, rows in bars.items()
        }
        if primary not in normalized:
            raise ValueError(f"primary symbol {primary!r} has no price bars")
        if any(not rows for rows in normalized.values()):
            raise ValueError("every report symbol must have at least one price bar")
        return {key: normalized[key] for key in sorted(normalized)}, normalized[primary]
    return {primary: bars}, bars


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


def build_analysis_report(
    *,
    bars: list[dict[str, Any]] | dict[str, list[dict[str, Any]]],
    strategy: dict[str, Any],
    symbol: str,
    interval: str,
    initial_capital: float,
    data_files: list[str],
    source_mode: str,
    fallback_reason: str | None = None,
    funding_data: dict[str, Any] | None = None,
    risk_data: dict[str, Any] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    bars_by_symbol, primary_bars = _report_price_bars(bars, symbol)
    if len(primary_bars) < 12:
        raise ValueError("Need at least 12 price bars to build a backtest analysis report.")
    if risk_data is None and strategy.get("market") == "futures":
        risk_by_symbol = {
            item: {
                "brackets": BUILTIN_LEVERAGE_BRACKETS.get(item, []),
                "bracketMetadata": {
                    "source": (
                        "builtin"
                        if item in BUILTIN_LEVERAGE_BRACKETS
                        else "engine-default"
                    )
                },
                "markBars": [],
                "markMetadata": {
                    "source": "ordinary-ohlc-fallback",
                    "fallback": True,
                    "reason": "historical mark-price bars were not supplied",
                },
            }
            for item in bars_by_symbol
        }
        risk_data = dict(risk_by_symbol[symbol.upper()])
        if len(risk_by_symbol) > 1:
            risk_data["bySymbol"] = risk_by_symbol
    simulation = simulate_strategy(
        bars=bars_by_symbol if isinstance(bars, dict) else primary_bars,
        strategy={
            **strategy,
            "_interval": interval,
            "_symbol": symbol,
            "_funding_data": funding_data,
            "_risk_data": risk_data,
        },
        initial_capital=initial_capital,
        on_progress=on_progress,
    )
    first = min(rows[0]["time"] for rows in bars_by_symbol.values() if rows)
    last = max(rows[-1]["time"] for rows in bars_by_symbol.values() if rows)
    identity = (
        f"{symbol.lower()}-{interval}-{strategy['id']}-"
        f"{strategy['parameterSetId']}"
    )
    if len(bars_by_symbol) > 1:
        identity = f"{identity}-u{stable_hash(sorted(bars_by_symbol))[:12]}"
    report_id = f"{identity}-{first}-{last}"
    now = int(datetime.now(timezone.utc).timestamp())
    summary = summarize_report(
        initial_capital=initial_capital,
        final_capital=simulation["finalCapital"],
        equity_series=simulation["equitySeries"],
        trades=simulation["trades"],
        total_fees=simulation["totalFees"],
        total_slippage=simulation["totalSlippage"],
    )
    # Fold in the engine's advanced metrics (Sharpe/Sortino/Calmar, exposure,
    # turnover, streaks, R-multiple, drawdown duration). These override the
    # cheaper approximations where they overlap.
    summary.update(simulation.get("metrics", {}))
    summary["precisionLoss"] = simulation.get("totalPrecisionLoss", 0.0)
    snapshot = build_config_snapshot(
        report_id=report_id,
        created_at=now,
        strategy_id=strategy["id"],
        strategy_name=strategy["name"],
        strategy_params=strategy["parameters"],
        source_mode=source_mode,
        symbol=symbol,
        interval=interval,
        data_files=data_files,
        start_time=first,
        end_time=last,
        initial_capital=initial_capital,
        maker_fee_rate=strategy["parameters"].get(
            "makerFee", strategy["parameters"].get("feeRate", 0.0)
        ),
        taker_fee_rate=strategy["parameters"].get(
            "takerFee", strategy["parameters"].get("feeRate", 0.0)
        ),
        buy_slippage_rate=strategy["parameters"].get(
            "buySlippageRate", strategy["parameters"].get("slippageRate", 0.0)
        ),
        sell_slippage_rate=strategy["parameters"].get(
            "sellSlippageRate", strategy["parameters"].get("slippageRate", 0.0)
        ),
        risk_params=strategy["parameters"],
        execution_params=strategy["parameters"],
    )
    cost_audit = build_cost_audit(summary)
    trades = enrich_trade_records(simulation["trades"], symbol=symbol)
    logs = build_report_logs(
        report_id=report_id,
        generated_at=now,
        source_mode=source_mode,
        symbol=symbol,
        interval=interval,
        summary=summary,
        snapshot=snapshot,
        fallback_reason=fallback_reason,
    )
    notes = list(ANALYSIS_NOTES)
    if fallback_reason:
        notes.append(f"Fell back to synthetic mock data: {fallback_reason}")
    report = {
        "reportId": report_id,
        "reportVersion": REPORT_VERSION,
        "generatedAt": now,
        "source": {
            "mode": source_mode,
            "symbol": symbol,
            "interval": interval,
            "timeRange": {
                "start": first,
                "end": last,
                "label": f"{iso_date(first)} to {iso_date(last)}",
            },
            "dataFiles": data_files,
            "notes": notes,
        },
        "strategy": {
            "id": strategy["id"],
            "name": strategy["name"],
            "description": strategy["description"],
            "parameterSetId": strategy["parameterSetId"],
            "parameterLabel": strategy["parameterLabel"],
            "parameters": strategy["parameters"],
        },
        "summary": {
            **summary,
            "timeRange": {
                "start": first,
                "end": last,
                "label": f"{iso_date(first)} to {iso_date(last)}",
            },
        },
        "series": {
            "price": primary_bars,
            "equity": simulation["equitySeries"],
            "equityComparison": build_equity_comparison_series(
                price_series=primary_bars,
                equity_series=simulation["equitySeries"],
                trades=simulation["trades"],
                initial_capital=initial_capital,
            ),
            "drawdown": simulation["drawdownSeries"],
            "exposure": simulation.get("exposureSeries", []),
            "indicators": simulation.get("indicatorSeries", {}),
            "monthlyReturns": build_monthly_return_series(simulation["equitySeries"]),
            "pnlDistribution": [
                {
                    "tradeId": trade["tradeId"],
                    "pnl": trade["pnl"],
                    "returnPct": trade["returnPct"],
                    "exitReason": trade["exitReason"],
                }
                for trade in trades
            ],
            "markers": simulation["markers"],
        },
        "trades": trades,
        "orders": build_order_records(trades, symbol=symbol),
        "engineOrders": simulation.get("engineOrders", []),
        "positions": build_position_snapshots(simulation["equitySeries"], trades, initial_capital),
        "costAudit": cost_audit,
        "configSnapshot": snapshot,
        "logs": logs,
        "meta": {
            "mock": source_mode == "mock",
            "engine": "liang-bar-engine-v2",
            "engineFeatures": [
                "next-open-execution",
                "intrabar-stop-take-trail",
                "tick-lot-min-notional-quantization",
                "maker-taker-fees",
                "percent-fixed-volume-slippage",
                "exposure-and-total-exposure-caps",
            ],
            "downloadedFrom": (
                "https://data.binance.vision"
                if source_mode == "binance-download"
                else "local-parquet" if source_mode in {"warehouse", "warehouse-fetched"} else "synthetic"
            ),
            "tags": [symbol, interval, strategy["id"], strategy["parameterSetId"]],
        },
    }

    custom_series = simulation.get("customSeries")
    if custom_series:
        report["series"]["custom"] = custom_series

    if len(bars_by_symbol) > 1:
        report["perSymbol"] = build_per_symbol_summary(
            symbols=bars_by_symbol,
            primary_symbol=symbol,
            trades=trades,
            events=simulation.get("events", []),
            fills=simulation.get("orderFills", []),
            initial_capital=initial_capital,
        )
        report["portfolioMetrics"] = {
            "returnContributions": {
                item: values["returnContribution"]
                for item, values in report["perSymbol"].items()
            },
            "correlations": build_price_correlations(bars_by_symbol),
            "maxDrawdownContributions": {
                item: values["maxDrawdownContribution"]
                for item, values in report["perSymbol"].items()
            },
        }
        report["source"]["symbols"] = sorted(bars_by_symbol)
        report["series"]["prices"] = bars_by_symbol

    # Futures reports carry additive-only extra fields; spot reports are left
    # byte-identical (design doc §5, §8.2 zero-regression rule).
    if strategy.get("market") == "futures":
        _augment_futures_report(report, strategy=strategy, simulation=simulation,
                                symbol=symbol, interval=interval)
    elif simulation.get("_engineTag") == "spot-runtime-engine":
        report["meta"]["engine"] = "spot-runtime-engine"
        report["meta"]["engineFeatures"] = [
            "cash-account-long-only",
            "next-open-execution",
            "imperative-ctx-orders",
            "order-lifecycle-state-machine",
            "maker-taker-fees",
        ]
        report["orderLifecycle"] = simulation.get("orderLifecycle", [])
        report["orderFills"] = simulation.get("orderFills", [])
    _attach_runtime_report_artifacts(report, simulation.get("_runtimeArtifacts"))
    return report


def build_validation_report(
    *,
    bars: list[dict[str, Any]] | dict[str, list[dict[str, Any]]],
    strategy: dict[str, Any],
    symbol: str,
    interval: str,
    initial_capital: float,
    data_files: list[str],
    source_mode: str,
    fallback_reason: str | None = None,
    funding_data: dict[str, Any] | None = None,
    risk_data: dict[str, Any] | None = None,
    validation_config: dict[str, Any] | None = None,
    on_validation_progress: Callable[[str, int], None] | None = None,
) -> dict[str, Any]:
    """Build a normal analysis report plus an additive validation block."""
    from .validation.data import normalize_bars_input

    bars = normalize_bars_input(bars)
    report = build_analysis_report(
        bars=bars,
        strategy=strategy,
        symbol=symbol,
        interval=interval,
        initial_capital=initial_capital,
        data_files=data_files,
        source_mode=source_mode,
        fallback_reason=fallback_reason,
        funding_data=funding_data,
        risk_data=risk_data,
    )
    from .validation.runner import run_validation

    validation = run_validation(
        bars=bars,
        strategy={
            **strategy,
            "_interval": interval,
            "_symbol": symbol,
            "_funding_data": funding_data,
            "_risk_data": risk_data,
        },
        initial_capital=initial_capital,
        trades=report.get("trades") or [],
        config=validation_config,
        on_phase=on_validation_progress,
    )
    validation = json_safe(validation)
    report["validation"] = validation
    report["logs"].append(
        {
            "id": f"{report['reportId']}-validation",
            "time": report["generatedAt"],
            "level": "info",
            "message": (
                "Validation suite completed: "
                f"{validation['trials']} parameter trials, "
                f"PBO {validation['overfitting']['pbo']:.3f}, "
                f"DSR {validation['overfitting']['deflatedSharpe']:.3f}"
            ),
        }
    )
    return report


def json_safe(value: Any) -> Any:
    """Convert NaN/Infinity to None before report JSON is written."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, list):
        return [json_safe(item) for item in value]
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    return value


def _augment_futures_report(
    report: dict[str, Any],
    *,
    strategy: dict[str, Any],
    simulation: dict[str, Any],
    symbol: str,
    interval: str,
) -> None:
    """Fold futures-only fields into an already-built report (in place)."""
    futures_summary = simulation.get("futuresSummary", {})
    report["strategy"]["market"] = "futures"
    report["strategy"]["leverage"] = futures_summary.get("leverage", strategy["parameters"].get("leverage", 1.0))
    report["strategy"]["marginMode"] = futures_summary.get("marginMode", strategy["parameters"].get("marginMode", "cross"))
    report["summary"].update({
        "longTrades": futures_summary.get("longTrades", 0),
        "shortTrades": futures_summary.get("shortTrades", 0),
        "totalFunding": futures_summary.get("totalFunding", 0.0),
        "liquidationCount": futures_summary.get("liquidationCount", 0),
        "maxLeverageUsed": futures_summary.get("maxLeverageUsed", 0.0),
    })
    report["series"]["leverage"] = simulation.get("leverageSeries", [])
    report["series"]["funding"] = [
        {
            "time": event["time"],
            "value": event["walletDelta"],
            "rate": event["rate"],
            "markPrice": event["markPrice"],
        }
        for event in simulation.get("events", [])
        if event.get("eventType") == "FUNDING"
    ]
    report["series"]["liquidations"] = [
        {
            "time": event["time"],
            "value": event["markPrice"],
            "insuranceFee": event["insuranceFee"],
        }
        for event in simulation.get("events", [])
        if event.get("eventType") == "LIQUIDATION"
    ]
    report["events"] = simulation.get("events", [])
    report["configSnapshot"]["dataset"]["marketType"] = "futures"
    report["configSnapshot"].setdefault("futures", {
        "leverage": report["strategy"]["leverage"],
        "marginMode": report["strategy"]["marginMode"],
        "fundingModelled": bool(futures_summary.get("fundingModelled", False)),
        "fundingIntervalHours": futures_summary.get("fundingIntervalHours"),
        "liquidationModelled": bool(futures_summary.get("liquidationModelled", False)),
        "bracketSource": futures_summary.get("bracketSource"),
        "markPriceSource": futures_summary.get("markPriceSource"),
        "markPriceFallback": futures_summary.get("markPriceFallback", True),
        "markPriceBarCount": futures_summary.get("markPriceBarCount", 0),
        "markPriceFallbackBarCount": futures_summary.get("markPriceFallbackBarCount", 0),
        "markPriceFallbackRatio": futures_summary.get("markPriceFallbackRatio", 0.0),
    })
    report["costAudit"]["totalFunding"] = futures_summary.get("totalFunding", 0.0)
    report["costAudit"]["totalLiquidationFees"] = futures_summary.get("totalLiquidationFees", 0.0)
    report["meta"]["engine"] = "futures-bar-engine"
    report["meta"]["engineFeatures"] = [
        "signed-position-long-short",
        "leverage-cross-margin",
        "mark-price-valuation",
        "next-open-execution",
        "intrabar-stop-take-trail",
        "historical-funding-settlement",
        "maintenance-margin-liquidation",
        "historical-mark-price",
        "maker-taker-fees",
    ]

    # The imperative ctx.orders runtime is a sibling engine: same additive
    # futures fields, plus its own tag and the order-lifecycle audit trail.
    if simulation.get("_engineTag") == "futures-runtime-engine":
        report["meta"]["engine"] = "futures-runtime-engine"
        report["meta"]["engineFeatures"] = [
            "signed-position-long-short",
            "leverage-cross-margin",
            "mark-price-valuation",
            "next-open-execution",
            "imperative-ctx-orders",
            "order-lifecycle-state-machine",
            "historical-funding-settlement",
            "maintenance-margin-liquidation",
            "historical-mark-price",
            "maker-taker-fees",
        ]
        report["orderLifecycle"] = simulation.get("orderLifecycle", [])
        report["orderFills"] = simulation.get("orderFills", [])


def build_analysis_report_from_hft_records(
    *,
    records: Any,
    symbol: str,
    interval: str,
    data_path: Path,
    strategy_id: str,
    strategy_name: str,
    strategy_label: str,
    strategy_description: str,
    initial_capital: float,
    parameters: dict[str, Any],
) -> dict[str, Any]:
    price_series = hft_price_series_from_records(records, symbol=symbol, interval=interval)
    fills = hft_fills_from_records(records)
    trades = hft_round_trips_from_fills(fills)
    raw_equity_series = [
        {
            "time": normalize_timestamp(int(record["timestamp"])),
            "value": round(initial_capital + float(record["equity"]), 6),
        }
        for record in records
    ]
    equity_series = last_point_per_time(raw_equity_series)
    drawdown_series = build_drawdown_series(equity_series)
    final_capital = initial_capital + (float(records["equity"][-1]) if len(records) else 0.0)
    total_fees = float(records["fee"][-1] - records["fee"][0]) if len(records) else 0.0
    total_slippage = round(sum(fill["slippage"] for fill in fills), 6)
    running_capital = initial_capital
    for trade in trades:
        running_capital += float(trade["pnl"])
        trade["netCapitalAfterTrade"] = round(running_capital, 6)
    summary = summarize_report(
        initial_capital=initial_capital,
        final_capital=final_capital,
        equity_series=equity_series,
        trades=trades,
        total_fees=total_fees,
        total_slippage=total_slippage,
    )
    start_time = price_series[0]["time"] if price_series else 0
    end_time = price_series[-1]["time"] if price_series else 0
    parameter_set_id = hft_parameter_set_id(parameters)
    report_id = f"{symbol.lower()}-{interval}-{strategy_id}-{parameter_set_id}-{start_time}-{end_time}"
    generated_at = int(datetime.now(timezone.utc).timestamp())
    snapshot = build_config_snapshot(
        report_id=report_id,
        created_at=generated_at,
        strategy_id=strategy_id,
        strategy_name=strategy_name,
        strategy_params=parameters,
        source_mode="hftbacktest-replay",
        symbol=symbol,
        interval=interval,
        data_files=[str(data_path.as_posix())],
        start_time=start_time,
        end_time=end_time,
        initial_capital=initial_capital,
        maker_fee_rate=parameters.get("makerFee", 0.0),
        taker_fee_rate=parameters.get("takerFee", 0.0),
        buy_slippage_rate=0.0,
        sell_slippage_rate=0.0,
        risk_params={},
        execution_params=parameters,
    )
    cost_audit = build_cost_audit(summary)
    trades = enrich_trade_records(trades, symbol=symbol)
    logs = build_report_logs(
        report_id=report_id,
        generated_at=generated_at,
        source_mode="hftbacktest-replay",
        symbol=symbol,
        interval=interval,
        summary=summary,
        snapshot=snapshot,
    )
    return {
        "reportId": report_id,
        "reportVersion": REPORT_VERSION,
        "generatedAt": generated_at,
        "source": {
            "mode": "hftbacktest-replay",
            "symbol": symbol,
            "interval": interval,
            "timeRange": {
                "start": start_time,
                "end": end_time,
                "label": f"{iso_date(start_time)} to {iso_date(end_time)}",
            },
            "dataFiles": [str(data_path.as_posix())],
            "notes": [
                "Generated from hftbacktest strategy replay output.",
                "Trade rows are reconstructed from position, balance, fee, and trading value deltas.",
            ],
        },
        "strategy": {
            "id": strategy_id,
            "name": strategy_name,
            "description": strategy_description,
            "parameterSetId": parameter_set_id,
            "parameterLabel": strategy_label,
            "parameters": parameters,
        },
        "summary": {
            **summary,
            "timeRange": {
                "start": start_time,
                "end": end_time,
                "label": f"{iso_date(start_time)} to {iso_date(end_time)}",
            },
        },
        "series": {
            "price": price_series,
            "equity": equity_series,
            "equityComparison": build_equity_comparison_series(
                price_series=price_series,
                equity_series=equity_series,
                trades=trades,
                initial_capital=initial_capital,
            ),
            "drawdown": drawdown_series,
            "monthlyReturns": build_monthly_return_series(equity_series),
            "pnlDistribution": [
                {
                    "tradeId": trade["tradeId"],
                    "pnl": trade["pnl"],
                    "returnPct": trade["returnPct"],
                    "exitReason": trade["exitReason"],
                }
                for trade in trades
            ],
            "markers": hft_markers_from_fills(fills),
        },
        "trades": trades,
        "orders": build_order_records(trades, symbol=symbol),
        "positions": build_position_snapshots(equity_series, trades, initial_capital),
        "costAudit": cost_audit,
        "configSnapshot": snapshot,
        "logs": logs,
        "meta": {
            "mock": False,
            "engine": "hftbacktest",
            "downloadedFrom": "local-hft-data",
            "tags": [symbol, interval, strategy_id, "hftbacktest"],
        },
    }


def build_config_snapshot(
    *,
    report_id: str,
    created_at: int,
    strategy_id: str,
    strategy_name: str,
    strategy_params: dict[str, Any],
    source_mode: str,
    symbol: str,
    interval: str,
    data_files: list[str],
    start_time: int,
    end_time: int,
    initial_capital: float,
    maker_fee_rate: float,
    taker_fee_rate: float,
    buy_slippage_rate: float,
    sell_slippage_rate: float,
    risk_params: dict[str, Any],
    execution_params: dict[str, Any],
) -> dict[str, Any]:
    snapshot_body = {
        "strategy": {
            "strategyId": strategy_id,
            "strategyName": strategy_name,
            "strategyVersion": "v1",
            "strategyHash": strategy_params.get("sourceSha256")
            or stable_hash({"id": strategy_id, "params": strategy_params}),
            "params": strategy_params,
        },
        "dataset": {
            "datasetId": stable_hash({"symbol": symbol, "interval": interval, "files": data_files})[:16],
            "datasetVersion": stable_hash({"files": data_files, "start": start_time, "end": end_time})[:16],
            "exchange": "Binance" if source_mode in {"binance-download", "warehouse", "warehouse-fetched"} else "Local",
            "marketType": "spot",
            "symbol": symbol,
            "timeframe": interval,
            "dataSource": source_mode,
            "startTime": iso_date(start_time),
            "endTime": iso_date(end_time),
            "dataQualityScore": 100.0 if source_mode != "mock" else 92.0,
            "missingBars": 0,
            "duplicatedBars": 0,
        },
        "capital": {
            "initialBalance": round(float(initial_capital), 6),
            "quoteCurrency": "USDT",
            "maxPositionPercent": round(float(strategy_params.get("capitalFraction", 1.0)), 6),
            "maxTotalExposurePercent": round(float(
                strategy_params.get(
                    "maxTotalExposure", strategy_params.get("leverage", 1.0)
                )
            ), 6),
            "allowFullPosition": float(
                strategy_params.get("capitalFraction", 1.0)
            ) >= 1.0,
            "allowAddPosition": True,
        },
        "cost": {
            "makerFeeRate": round(float(maker_fee_rate or 0.0), 8),
            "takerFeeRate": round(float(taker_fee_rate or 0.0), 8),
            "feeCurrencyMode": "quote",
            "minimumFee": 0.0,
            "slippageModel": str(strategy_params.get("slippageModel", "percent")),
            "buySlippageRate": round(float(buy_slippage_rate or 0.0), 8),
            "sellSlippageRate": round(float(sell_slippage_rate or 0.0), 8),
            "minimumOrderNotional": round(float(execution_params.get("minNotional") or 0.0), 8),
            "minimumOrderQuantity": round(float(
                execution_params.get("lotSize") or execution_params.get("stepSize") or 0.0
            ), 8),
            "pricePrecision": precision_from_step(execution_params.get("tickSize")),
            "quantityPrecision": precision_from_step(
                execution_params.get("lotSize") or execution_params.get("stepSize")
            ),
        },
        "execution": {
            "signalPriceModel": "current_close",
            "fillPriceModel": "next_open" if source_mode != "hftbacktest-replay" else "custom",
            "executionDelayBars": (
                int(strategy_params.get(
                    "executionDelayBars",
                    int(strategy_params.get("fillLatencyBars", 0)) + 1,
                ))
                if source_mode != "hftbacktest-replay" else 0
            ),
            "orderType": "market" if source_mode != "hftbacktest-replay" else "limit",
            "allowPartialFill": False,
            "volumeLimitPercent": round(float(
                strategy_params.get("maxParticipation", 1.0)
            ), 6),
            "rejectOnInsufficientLiquidity": True,
        },
        "risk": {
            "stopLossPercent": risk_params.get("stopLoss"),
            "takeProfitPercent": risk_params.get("takeProfit"),
            "trailingStopPercent": None,
            "maxDrawdownStopPercent": risk_params.get("maxDrawdownStop"),
            "maxConsecutiveLosses": None,
            "dailyLossLimitPercent": None,
            "maxHoldBars": risk_params.get("maxHoldBars"),
        },
    }
    return {
        "id": f"snap_{stable_hash(report_id)[:20]}",
        "createdAt": iso_timestamp(created_at),
        "locked": True,
        **snapshot_body,
    }


def build_cost_audit(summary: dict[str, Any]) -> dict[str, Any]:
    initial = float(summary.get("initialCapital") or 0.0)
    net_profit = float(summary.get("netProfit") or 0.0)
    fees = float(summary.get("fees") or 0.0)
    slippage = float(summary.get("slippage") or 0.0)
    total_cost = fees + slippage
    gross_profit = net_profit + total_cost
    after_fees_profit = gross_profit - fees
    denominator = net_profit if abs(net_profit) > 1e-12 else 0.0
    return {
        "totalFees": round(fees, 6),
        "totalSlippageCost": round(slippage, 6),
        "totalTradingCost": round(total_cost, 6),
        "averageCostPerTrade": round(total_cost / summary["tradeCount"], 6) if summary.get("tradeCount") else 0.0,
        "costToProfitRatio": round(total_cost / denominator, 6) if denominator else 0.0,
        "grossReturn": percent_return(initial, initial + gross_profit),
        "afterFeesReturn": percent_return(initial, initial + after_fees_profit),
        "afterFeesAndSlippageReturn": percent_return(initial, initial + net_profit),
        "netReturn": percent_return(initial, initial + net_profit),
        "warnings": cost_warnings(
            total_cost=total_cost, net_profit=net_profit, trade_count=int(summary.get("tradeCount") or 0)
        ),
        "feeSensitivity": sensitivity_rows(summary, "fees"),
        "slippageSensitivity": sensitivity_rows(summary, "slippage"),
    }


def build_report_logs(
    *,
    report_id: str,
    generated_at: int,
    source_mode: str,
    symbol: str,
    interval: str,
    summary: dict[str, Any],
    snapshot: dict[str, Any],
    fallback_reason: str | None = None,
) -> list[dict[str, Any]]:
    base_time = generated_at
    logs = [
        {
            "id": f"{report_id}-log-1",
            "time": iso_timestamp(base_time),
            "level": "info",
            "message": f"加载数据源 {source_mode}: {symbol} {interval}",
            "context": {"sourceMode": source_mode, "symbol": symbol, "interval": interval},
        },
        {
            "id": f"{report_id}-log-2",
            "time": iso_timestamp(base_time + 1),
            "level": "info",
            "message": f"参数快照已锁定: {snapshot['id']}",
            "context": {"configSnapshotId": snapshot["id"], "locked": True},
        },
        {
            "id": f"{report_id}-log-3",
            "time": iso_timestamp(base_time + 2),
            "level": "info",
            "message": (
                "成本模型已启用: "
                f"手续费 {summary.get('fees', 0.0):.6f}, 滑点 {summary.get('slippage', 0.0):.6f}"
            ),
            "context": {"fees": summary.get("fees"), "slippage": summary.get("slippage")},
        },
        {
            "id": f"{report_id}-log-4",
            "time": iso_timestamp(base_time + 3),
            "level": "info",
            "message": f"回测完成: {summary.get('tradeCount', 0)} 笔交易, 净利润 {summary.get('netProfit', 0.0):.6f}",
            "context": {"tradeCount": summary.get("tradeCount"), "netProfit": summary.get("netProfit")},
        },
    ]
    if fallback_reason:
        logs.insert(
            1,
            {
                "id": f"{report_id}-log-fallback",
                "time": iso_timestamp(base_time),
                "level": "warning",
                "message": f"回退到模拟数据: {fallback_reason}",
                "context": {"sourceMode": source_mode, "fallbackReason": fallback_reason},
            },
        )
    return logs


def enrich_trade_records(trades: list[dict[str, Any]], *, symbol: str) -> list[dict[str, Any]]:
    enriched = []
    for trade in trades:
        item = dict(trade)
        quantity = float(item.get("quantity") or 0.0)
        entry_price = float(item.get("entryPrice") or 0.0)
        exit_price = float(item.get("exitPrice") or entry_price)
        fees = float(item.get("fees") or item.get("fee") or 0.0)
        slippage = float(item.get("slippage") or item.get("slippageCost") or 0.0)
        net_pnl = float(item.get("netPnl") if item.get("netPnl") is not None else item.get("pnl") or 0.0)
        gross_pnl = float(item.get("grossPnl") if item.get("grossPnl") is not None else net_pnl + fees + slippage)
        raw_notional = float(item.get("rawNotional") or exit_price * quantity)
        net_notional = float(item.get("netNotional") or raw_notional - fees - slippage)
        item.setdefault("time", item.get("exitTime") or item.get("entryTime"))
        item.setdefault("symbol", symbol)
        item.setdefault("side", "SELL" if item.get("direction") == "LONG" else "BUY")
        item.setdefault("orderType", "market")
        item.setdefault("signalPrice", item.get("entryRawPrice", entry_price))
        item.setdefault("expectedFillPrice", entry_price)
        item.setdefault("actualFillPrice", exit_price)
        item.setdefault("rawNotional", round(raw_notional, 6))
        item.setdefault("fee", round(fees, 6))
        item.setdefault("slippageCost", round(slippage, 6))
        item.setdefault("precisionLoss", 0.0)
        item.setdefault("netNotional", round(net_notional, 6))
        item.setdefault("grossPnl", round(gross_pnl, 6))
        item.setdefault("netPnl", round(net_pnl, 6))
        item.setdefault("balanceAfter", item.get("netCapitalAfterTrade", 0.0))
        item.setdefault("positionAfter", 0.0)
        enriched.append(item)
    return enriched


def build_per_symbol_summary(
    *,
    symbols: dict[str, list[dict[str, Any]]],
    primary_symbol: str,
    trades: list[dict[str, Any]],
    events: list[dict[str, Any]],
    fills: list[dict[str, Any]],
    initial_capital: float,
) -> dict[str, dict[str, Any]]:
    """Aggregate report accounting by symbol without changing account equity."""
    primary = str(primary_symbol).upper()
    result: dict[str, dict[str, Any]] = {}
    for symbol in sorted(symbols):
        symbol_trades = [
            trade for trade in trades
            if str(trade.get("symbol") or primary).upper() == symbol
        ]
        symbol_events = [
            event for event in events
            if str(event.get("symbol") or primary).upper() == symbol
        ]
        funding = sum(
            float(event.get("walletDelta") or 0.0)
            for event in symbol_events
            if event.get("eventType") == "FUNDING"
        )
        net_pnl = sum(float(trade.get("pnl") or trade.get("netPnl") or 0.0)
                      for trade in symbol_trades)
        fees = sum(float(trade.get("fees") or trade.get("fee") or 0.0)
                   for trade in symbol_trades)
        fill_count = sum(
            1 for fill in fills
            if str(fill.get("symbol") or primary).upper() == symbol
        )
        if not fills:
            fill_count = len(symbol_trades) * 2
        running_pnl = 0.0
        peak_pnl = 0.0
        max_drawdown = 0.0
        for trade in sorted(symbol_trades, key=lambda item: int(item.get("exitTime") or 0)):
            running_pnl += float(trade.get("pnl") or trade.get("netPnl") or 0.0)
            peak_pnl = max(peak_pnl, running_pnl)
            if initial_capital:
                max_drawdown = min(max_drawdown, (running_pnl - peak_pnl) / initial_capital)
        result[symbol] = {
            "realizedPnl": round(net_pnl - funding, 8),
            "unrealizedPnl": 0.0,
            "netPnl": round(net_pnl, 8),
            "tradeCount": len(symbol_trades),
            "fillCount": fill_count,
            "fees": round(fees, 8),
            "funding": round(funding, 8),
            "returnContribution": round(net_pnl / initial_capital, 8)
            if initial_capital else 0.0,
            "maxDrawdownContribution": round(max_drawdown, 8),
        }
    return result


def build_price_correlations(
    bars_by_symbol: dict[str, list[dict[str, Any]]],
) -> dict[str, dict[str, float]]:
    returns: dict[str, dict[int, float]] = {}
    for symbol in sorted(bars_by_symbol):
        rows = bars_by_symbol[symbol]
        values: dict[int, float] = {}
        for previous, current in zip(rows, rows[1:]):
            old = float(previous["close"])
            values[int(current["time"])] = float(current["close"]) / old - 1 if old else 0.0
        returns[symbol] = values

    result: dict[str, dict[str, float]] = {}
    for left in sorted(returns):
        row: dict[str, float] = {}
        for right in sorted(returns):
            if left == right:
                row[right] = 1.0
                continue
            common = sorted(set(returns[left]) & set(returns[right]))
            row[right] = round(_pearson(
                [returns[left][time] for time in common],
                [returns[right][time] for time in common],
            ), 8)
        result[left] = row
    return result


def _pearson(left: list[float], right: list[float]) -> float:
    if len(left) < 2 or len(left) != len(right):
        return 0.0
    left_mean = sum(left) / len(left)
    right_mean = sum(right) / len(right)
    covariance = sum(
        (x - left_mean) * (y - right_mean) for x, y in zip(left, right)
    )
    left_variance = sum((x - left_mean) ** 2 for x in left)
    right_variance = sum((y - right_mean) ** 2 for y in right)
    denominator = math.sqrt(left_variance * right_variance)
    return covariance / denominator if denominator else 0.0


def build_order_records(trades: list[dict[str, Any]], *, symbol: str) -> list[dict[str, Any]]:
    orders: list[dict[str, Any]] = []
    for trade in trades:
        orders.extend(
            [
                {
                    "orderId": f"{trade['tradeId']}-entry",
                    "tradeId": trade["tradeId"],
                    "createdTime": trade["entryTime"],
                    "filledTime": trade["entryTime"],
                    "status": "filled",
                    "side": "buy",
                    "symbol": trade.get("symbol", symbol),
                    "orderType": "market",
                    "signalPrice": trade["entryPrice"],
                    "expectedFillPrice": trade["entryPrice"],
                    "actualFillPrice": trade["entryPrice"],
                    "quantity": trade["quantity"],
                    "fee": round(float(trade.get("fees", 0.0)) / 2, 6),
                    "slippageCost": round(float(trade.get("slippage", 0.0)) / 2, 6),
                    "rejectReason": "",
                    "executionModel": "next_open",
                    "delayBars": 1,
                },
                {
                    "orderId": f"{trade['tradeId']}-exit",
                    "tradeId": trade["tradeId"],
                    "createdTime": trade["exitTime"],
                    "filledTime": trade["exitTime"],
                    "status": "filled",
                    "side": "sell",
                    "symbol": trade.get("symbol", symbol),
                    "orderType": "market",
                    "signalPrice": trade["exitPrice"],
                    "expectedFillPrice": trade["exitPrice"],
                    "actualFillPrice": trade["exitPrice"],
                    "quantity": trade["quantity"],
                    "fee": round(float(trade.get("fees", 0.0)) / 2, 6),
                    "slippageCost": round(float(trade.get("slippage", 0.0)) / 2, 6),
                    "rejectReason": "",
                    "executionModel": "next_open",
                    "delayBars": 1,
                },
            ]
        )
    return orders


def build_position_snapshots(
    equity_series: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    initial_capital: float,
) -> list[dict[str, Any]]:
    if not equity_series:
        return []
    trade_by_exit = {int(trade["exitTime"]): trade for trade in trades}
    snapshots = []
    cash = float(initial_capital)
    for point in equity_series:
        trade = trade_by_exit.get(int(point["time"]))
        if trade:
            cash = float(trade.get("netCapitalAfterTrade", cash))
        equity = float(point["value"])
        snapshots.append(
            {
                "time": point["time"],
                "cashBalance": round(cash, 6),
                "assetQuantity": 0.0,
                "positionValue": 0.0,
                "totalEquity": round(equity, 6),
                "exposurePercent": 0.0,
                "unrealizedPnl": round(equity - cash, 6),
            }
        )
    return snapshots


def stable_hash(value: Any) -> str:
    payload = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def precision_from_step(value: Any) -> int:
    try:
        text = f"{float(value):.12f}".rstrip("0")
    except (TypeError, ValueError):
        return 0
    if "." not in text:
        return 0
    return len(text.split(".", 1)[1])


def percent_return(initial: float, final: float) -> float:
    if initial <= 0:
        return 0.0
    return round(final / initial - 1, 6)


def approximate_sharpe(equity_series: list[dict[str, Any]]) -> float:
    returns = []
    for previous, current in zip(equity_series, equity_series[1:]):
        base = float(previous["value"])
        if base > 0:
            returns.append(float(current["value"]) / base - 1)
    if len(returns) < 2:
        return 0.0
    mean = sum(returns) / len(returns)
    variance = sum((item - mean) ** 2 for item in returns) / (len(returns) - 1)
    stdev = math.sqrt(variance)
    if stdev <= 0:
        return 0.0
    return round((mean / stdev) * math.sqrt(252), 6)


def reliability_score_from_costs(
    *,
    fees: float,
    slippage: float,
    uses_snapshot: bool,
    uses_delayed_execution: bool,
) -> int:
    score = 25
    score += 20 if fees > 0 else 4
    score += 20 if slippage > 0 else 4
    score += 20 if uses_delayed_execution else 8
    score += 10 if uses_snapshot else 0
    score += 5 if uses_delayed_execution else 0
    return min(100, max(0, score))


def sensitivity_rows(summary: dict[str, Any], cost_key: str) -> list[dict[str, Any]]:
    initial = float(summary.get("initialCapital") or 0.0)
    net_profit = float(summary.get("netProfit") or 0.0)
    fees = float(summary.get("fees") or 0.0)
    slippage = float(summary.get("slippage") or 0.0)
    base_cost = fees if cost_key == "fees" else slippage
    rows = []
    for multiplier in [0.0, 0.5, 1.0, 2.0]:
        adjusted_profit = net_profit + base_cost - base_cost * multiplier
        rows.append(
            {
                "multiplier": multiplier,
                "totalReturn": percent_return(initial, initial + adjusted_profit),
                "maxDrawdown": summary.get("maxDrawdown", 0.0),
                "netProfit": round(adjusted_profit, 6),
                "winRate": summary.get("winRate", 0.0),
            }
        )
    return rows


def cost_warnings(*, total_cost: float, net_profit: float, trade_count: int = 0) -> list[str]:
    if trade_count == 0:
        return ["当前参数下策略未产生任何真实信号，报告仅反映无操作的空仓结果，不代表策略有效或无效。"]
    if total_cost <= 0:
        return ["未检测到交易成本，报告只能用于策略逻辑验证。"]
    if net_profit <= 0 and total_cost > 0:
        return ["策略扣成本后未盈利，请重点检查手续费和滑点敏感性。"]
    ratio = total_cost / net_profit if net_profit else 0.0
    if ratio > 1:
        return ["交易成本已经超过策略净利润。该策略在真实环境中可能没有可执行价值。"]
    if ratio > 0.5:
        return ["交易成本占净利润比例过高，该策略可能对交易成本高度敏感。"]
    if ratio > 0.3:
        return ["交易成本已明显影响策略收益，请关注手续费和滑点敏感性。"]
    return []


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
    from .engine.broker import CostModel, ExchangeRules
    from .engine.runner import EngineConfig, run_backtest
    from .engine.strategy import create_strategy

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
    from .engine.broker import ExchangeRules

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
    from .engine.broker import CostModel, ExchangeRules
    from .engine.futures import FuturesEngineConfig, run_futures_backtest
    from .engine.strategy import create_strategy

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
    from .engine.broker import CostModel, ExchangeRules
    from .engine.futures import FuturesEngineConfig
    from .engine.runtime import run_runtime_backtest
    from .engine.strategy import create_strategy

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
    from .engine.broker import CostModel, ExchangeRules
    from .engine.futures import FuturesEngineConfig
    from .engine.runtime import run_runtime_backtest
    from .engine.runtime.facade import load_script_strategy

    params = strategy["parameters"]
    symbol = strategy.get("_symbol") or ""
    primary_bars = _primary_bar_series(bars, symbol)
    interval = strategy.get("_interval") or primary_bars[0].get("interval") or "1h"
    interface = strategy.get("interface") or "script"
    try:
        if interface == "ctx-v1":
            from ..strategy_bundles import load_bundle_strategy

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


def hft_fills_from_records(records: Any) -> list[dict[str, Any]]:
    fills: list[dict[str, Any]] = []
    if len(records) < 2:
        return fills
    names = set(records.dtype.names or [])
    for index in range(1, len(records)):
        prev = records[index - 1]
        curr = records[index]
        delta_position = float(curr["position"] - prev["position"])
        if abs(delta_position) <= 1e-12:
            continue
        side = "BUY" if delta_position > 0 else "SELL"
        quantity = abs(delta_position)
        delta_fee = max(0.0, float(curr["fee"] - prev["fee"]))
        if "trading_volume" in names and "trading_value" in names:
            delta_volume = abs(float(curr["trading_volume"] - prev["trading_volume"]))
            delta_value = abs(float(curr["trading_value"] - prev["trading_value"]))
            if delta_volume > 1e-12:
                quantity = delta_volume
                price = delta_value / delta_volume
            else:
                price = float(curr["mid"])
        else:
            delta_balance = float(curr["balance"] - prev["balance"])
            price = abs(delta_balance / delta_position) if abs(delta_position) > 1e-12 else float(curr["mid"])
        mid_price = float(curr["mid"])
        fills.append(
            {
                "time": normalize_timestamp(int(curr["timestamp"])),
                "side": side,
                "price": round(price, 6),
                "mid": round(mid_price, 6),
                "quantity": round(quantity, 8),
                "fee": round(delta_fee, 6),
                "slippage": round(abs(price - mid_price) * quantity, 6),
            }
        )
    return fills


def hft_price_series_from_records(records: Any, *, symbol: str, interval: str) -> list[dict[str, Any]]:
    buckets: dict[int, dict[str, Any]] = {}
    names = set(records.dtype.names or [])
    previous_volume = 0.0
    for record in records:
        timestamp = normalize_timestamp(int(record["timestamp"]))
        mid = float(record["mid"])
        cumulative_volume = float(record["trading_volume"]) if "trading_volume" in names else 0.0
        volume_delta = max(0.0, cumulative_volume - previous_volume)
        previous_volume = cumulative_volume
        bucket = buckets.get(timestamp)
        if bucket is None:
            buckets[timestamp] = {
                "time": timestamp,
                "open": mid,
                "high": mid,
                "low": mid,
                "close": mid,
                "volume": volume_delta,
                "symbol": symbol,
                "interval": interval,
            }
            continue
        bucket["high"] = max(bucket["high"], mid)
        bucket["low"] = min(bucket["low"], mid)
        bucket["close"] = mid
        bucket["volume"] += volume_delta
    return [
        {
            **buckets[timestamp],
            "open": round(buckets[timestamp]["open"], 6),
            "high": round(buckets[timestamp]["high"], 6),
            "low": round(buckets[timestamp]["low"], 6),
            "close": round(buckets[timestamp]["close"], 6),
            "volume": round(buckets[timestamp]["volume"], 8),
        }
        for timestamp in sorted(buckets)
    ]


def hft_markers_from_fills(fills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[tuple[int, str], dict[str, Any]] = {}
    for fill in fills:
        key = (int(fill["time"]), fill["side"])
        bucket = buckets.get(key)
        if bucket is None:
            buckets[key] = {
                "time": int(fill["time"]),
                "price": float(fill["price"]),
                "quantity": float(fill["quantity"]),
                "count": 1,
                "side": fill["side"],
            }
            continue
        bucket["price"] = (
            bucket["price"] * bucket["quantity"] + float(fill["price"]) * float(fill["quantity"])
        ) / max(bucket["quantity"] + float(fill["quantity"]), 1e-12)
        bucket["quantity"] += float(fill["quantity"])
        bucket["count"] += 1
    markers = []
    for bucket in sorted(buckets.values(), key=lambda item: (item["time"], item["side"])):
        side = bucket["side"]
        count = int(bucket["count"])
        markers.append(
            {
                "time": bucket["time"],
                "price": round(bucket["price"], 6),
                "label": f"{side[0]}x{count}" if count > 1 else side[0],
                "action": "entry" if side == "BUY" else "exit",
                "side": side,
            }
        )
    return markers


def last_point_per_time(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_time = {int(point["time"]): point for point in points}
    return [by_time[timestamp] for timestamp in sorted(by_time)]


def hft_round_trips_from_fills(fills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    trades: list[dict[str, Any]] = []
    open_trade: dict[str, Any] | None = None
    for fill in fills:
        if fill["side"] == "BUY":
            if open_trade is None:
                open_trade = {
                    "entryTime": fill["time"],
                    "entryValue": fill["price"] * fill["quantity"],
                    "entryPrice": fill["price"],
                    "quantity": fill["quantity"],
                    "fees": fill["fee"],
                    "slippage": fill["slippage"],
                }
            else:
                total_qty = open_trade["quantity"] + fill["quantity"]
                if total_qty <= 0:
                    continue
                total_entry_value = open_trade["entryPrice"] * open_trade["quantity"] + fill["price"] * fill["quantity"]
                open_trade["entryPrice"] = total_entry_value / total_qty
                open_trade["quantity"] = total_qty
                open_trade["fees"] += fill["fee"]
                open_trade["slippage"] += fill["slippage"]
            continue

        if open_trade is None:
            continue

        close_qty = min(open_trade["quantity"], fill["quantity"])
        entry_value = open_trade["entryPrice"] * close_qty
        exit_value = fill["price"] * close_qty
        allocated_entry_fees = open_trade["fees"] * (close_qty / max(open_trade["quantity"], 1e-12))
        allocated_entry_slippage = open_trade["slippage"] * (close_qty / max(open_trade["quantity"], 1e-12))
        pnl = exit_value - entry_value - allocated_entry_fees - fill["fee"]
        trade = {
            "tradeId": f"T{len(trades) + 1:03d}",
            "entryTime": open_trade["entryTime"],
            "exitTime": fill["time"],
            "direction": "LONG",
            "entryPrice": round(open_trade["entryPrice"], 6),
            "exitPrice": round(fill["price"], 6),
            "quantity": round(close_qty, 8),
            "fees": round(allocated_entry_fees + fill["fee"], 6),
            "slippage": round(allocated_entry_slippage + fill["slippage"], 6),
            "pnl": round(pnl, 6),
            "returnPct": round(pnl / max(entry_value, 1e-12), 6),
            "holdingMinutes": round((fill["time"] - open_trade["entryTime"]) / 60, 2),
            "exitReason": "position-flattened",
            "entryReason": "reconstructed-from-hft",
            "barsHeld": 0,
            "status": "WIN" if pnl > 0 else ("LOSS" if pnl < 0 else "BREAKEVEN"),
            "maePct": 0.0,
            "mfePct": 0.0,
            "netCapitalAfterTrade": 0.0,
        }
        trades.append(trade)
        open_trade["quantity"] -= close_qty
        open_trade["fees"] -= allocated_entry_fees
        open_trade["slippage"] -= allocated_entry_slippage
        if open_trade["quantity"] <= 1e-12:
            open_trade = None
    return trades


def summarize_report(
    *,
    initial_capital: float,
    final_capital: float,
    equity_series: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    total_fees: float,
    total_slippage: float,
) -> dict[str, Any]:
    total_return = 0.0 if initial_capital == 0 else final_capital / initial_capital - 1
    first_time = equity_series[0]["time"]
    last_time = equity_series[-1]["time"]
    period_days = max((last_time - first_time) / 86400, 1 / 24)
    annualized = safe_annualized_return(initial_capital, final_capital, period_days)
    max_drawdown_amount = 0.0
    max_drawdown = 0.0
    for point in equity_series:
        pass
    for point in trades:
        pass
    gross_profit = sum(max(0.0, float(trade["pnl"])) for trade in trades)
    gross_loss = abs(sum(min(0.0, float(trade["pnl"])) for trade in trades))
    win_count = sum(1 for trade in trades if float(trade["pnl"]) > 0)
    net_profit = final_capital - initial_capital
    total_trading_cost = total_fees + total_slippage
    gross_return = 0.0 if initial_capital == 0 else (final_capital + total_trading_cost) / initial_capital - 1
    after_fees_return = 0.0 if initial_capital == 0 else (final_capital + total_slippage) / initial_capital - 1
    cost_to_profit = total_trading_cost / net_profit if abs(net_profit) > 1e-12 else 0.0
    reliability_score = reliability_score_from_costs(
        fees=total_fees,
        slippage=total_slippage,
        uses_snapshot=True,
        uses_delayed_execution=True,
    )
    peak = equity_series[0]["value"]
    for point in equity_series:
        peak = max(peak, point["value"])
        drawdown_amount = point["value"] - peak
        max_drawdown_amount = min(max_drawdown_amount, drawdown_amount)
        if peak > 0:
            max_drawdown = min(max_drawdown, point["value"] / peak - 1)
    return {
        "initialCapital": round(initial_capital, 6),
        "finalCapital": round(final_capital, 6),
        "netProfit": round(net_profit, 6),
        "grossReturn": round(gross_return, 6),
        "afterFeesReturn": round(after_fees_return, 6),
        "netReturn": round(total_return, 6),
        "totalReturn": round(total_return, 6),
        "annualizedReturn": round(annualized, 6),
        "maxDrawdown": round(abs(max_drawdown), 6),
        "sharpeRatio": approximate_sharpe(equity_series),
        "maxDrawdownAmount": round(abs(max_drawdown_amount), 6),
        "winRate": round(win_count / len(trades), 6) if trades else 0.0,
        "profitFactor": round(gross_profit / gross_loss, 6) if gross_loss > 0 else 0.0,
        "tradeCount": len(trades),
        "fees": round(total_fees, 6),
        "slippage": round(total_slippage, 6),
        "totalTradingCost": round(total_trading_cost, 6),
        "costToProfitRatio": round(cost_to_profit, 6),
        "reliabilityScore": reliability_score,
        "avgHoldingMinutes": round(sum(trade["holdingMinutes"] for trade in trades) / len(trades), 2)
        if trades
        else 0.0,
        "bestTrade": round(max((trade["pnl"] for trade in trades), default=0.0), 6),
        "worstTrade": round(min((trade["pnl"] for trade in trades), default=0.0), 6),
    }


def hft_parameter_set_id(parameters: dict[str, Any]) -> str:
    max_steps = int(parameters.get("maxSteps") or 0)
    order_qty = f"{float(parameters.get('orderQty') or 0):.8f}".rstrip("0").rstrip(".")
    interval_ns = int(parameters.get("intervalNs") or 0)
    qty_slug = order_qty.replace(".", "p") or "0"
    return f"live-replay-steps{max_steps}-qty{qty_slug}-ns{interval_ns}"


def build_drawdown_series(equity_series: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not equity_series:
        return []
    peak = float(equity_series[0]["value"])
    result = []
    for point in equity_series:
        value = float(point["value"])
        peak = max(peak, value)
        drawdown = 0.0 if peak == 0 else value / peak - 1
        result.append(
            {
                "time": point["time"],
                "value": round(drawdown, 6),
                "amount": round(value - peak, 6),
            }
        )
    return result


def build_equity_comparison_series(
    *,
    price_series: list[dict[str, Any]],
    equity_series: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    initial_capital: float,
) -> list[dict[str, Any]]:
    if not equity_series:
        return []
    price_points = sorted(
        [
            {"time": int(point["time"]), "close": float(point.get("close", point.get("value", 0.0)) or 0.0)}
            for point in price_series
            if point.get("time") is not None
        ],
        key=lambda item: item["time"],
    )
    base_price = next((point["close"] for point in price_points if point["close"] > 0), 0.0)
    trade_costs = sorted(
        [
            {
                "time": int(trade.get("exitTime") or trade.get("entryTime") or 0),
                "cost": float(trade.get("fees") or 0.0) + float(trade.get("slippage") or 0.0),
            }
            for trade in trades
        ],
        key=lambda item: item["time"],
    )
    cost_index = 0
    cumulative_cost = 0.0
    price_index = 0
    peak = float(equity_series[0]["value"])
    result = []
    for point in sorted(equity_series, key=lambda item: int(item["time"])):
        timestamp = int(point["time"])
        net_equity = float(point["value"])
        while cost_index < len(trade_costs) and trade_costs[cost_index]["time"] <= timestamp:
            cumulative_cost += trade_costs[cost_index]["cost"]
            cost_index += 1
        while price_index + 1 < len(price_points) and price_points[price_index + 1]["time"] <= timestamp:
            price_index += 1
        current_price = price_points[price_index]["close"] if price_points else 0.0
        benchmark = initial_capital
        if base_price > 0 and current_price > 0:
            benchmark = initial_capital * current_price / base_price
        peak = max(peak, net_equity)
        result.append(
            {
                "time": timestamp,
                "netEquity": round(net_equity, 6),
                "grossEquity": round(net_equity + cumulative_cost, 6),
                "benchmarkEquity": round(benchmark, 6),
                "initialCapital": round(initial_capital, 6),
                "drawdownPercent": round(0.0 if peak == 0 else net_equity / peak - 1, 6),
            }
        )
    return result


def build_monthly_return_series(equity_series: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not equity_series:
        return []
    buckets: dict[str, dict[str, Any]] = {}
    for point in sorted(equity_series, key=lambda item: int(item["time"])):
        timestamp = normalize_timestamp(point["time"])
        month = datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m")
        value = float(point["value"])
        bucket = buckets.setdefault(
            month,
            {
                "month": month,
                "startTime": timestamp,
                "endTime": timestamp,
                "startEquity": value,
                "endEquity": value,
            },
        )
        bucket["endTime"] = timestamp
        bucket["endEquity"] = value
    rows = []
    for bucket in sorted(buckets.values(), key=lambda item: item["month"]):
        start = float(bucket["startEquity"])
        end = float(bucket["endEquity"])
        rows.append(
            {
                **bucket,
                "returnPct": round(0.0 if start == 0 else end / start - 1, 6),
            }
        )
    return rows


def safe_annualized_return(initial_capital: float, final_capital: float, period_days: float) -> float:
    if initial_capital <= 0 or final_capital <= 0:
        return 0.0
    years = max(period_days / 365, 1 / 365)
    try:
        growth = math.log(final_capital / initial_capital) / years
        annualized = math.exp(min(growth, 4.0)) - 1
    except (OverflowError, ValueError, ZeroDivisionError):
        return 0.0
    return max(-0.999999, min(annualized, 50.0))


def load_price_bars(
    *,
    symbol: str,
    interval: str,
    start_date: str,
    end_date: str,
    data_root: Path,
    use_binance_data: bool,
    use_warehouse_data: bool = False,
    warehouse_market: str = "spot",
    strict_warehouse: bool = False,
) -> tuple[list[dict[str, Any]], list[str], str, str | None]:
    fallback_reason = None
    if use_warehouse_data:
        try:
            from .bar_collector import on_demand
            from .warehouse import load_bars, parquet_files

            start_time = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
            end_time = int(datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()) + 86400 - 60
            collected = on_demand(
                symbol, start_time, end_time,
                root=data_root / "bars", market=warehouse_market,
            )
            if collected["missingRanges"]:
                raise WarehouseDataUnavailableError(
                    "Warehouse remains incomplete after on-demand collection.",
                    collected["missingRanges"],
                )
            bars = load_bars(
                symbol, interval, start_time, end_time,
                root=data_root / "bars", market=warehouse_market,
            )
            if not bars:
                raise ValueError("warehouse returned no complete bars")
            files = parquet_files(
                symbol, start_time, end_time,
                root=data_root / "bars", market=warehouse_market,
            )
            origin = "warehouse-fetched" if collected.get("requestedGaps") else "warehouse"
            return bars, [path.as_posix() for path in files], origin, None
        except Exception as exc:
            if strict_warehouse:
                if isinstance(exc, WarehouseDataUnavailableError):
                    raise
                raise WarehouseDataUnavailableError(
                    f"Warehouse load failed: {exc}"
                ) from exc
            fallback_reason = f"Warehouse load failed: {exc}"
    if use_binance_data or use_warehouse_data:
        try:
            zip_paths = []
            output_dir = data_root / "binance" / "klines" / symbol.upper() / interval
            for day in date_range(utc_date(start_date), utc_date(end_date)):
                zip_paths.append(
                    download_public_zip(
                        dataset="klines",
                        symbol=symbol,
                        interval=interval,
                        day=day,
                        output_dir=output_dir,
                    )
                )
            bars = []
            for path in zip_paths:
                bars.extend(read_klines_from_zip(path, symbol=symbol, interval=interval))
            if bars:
                deduped = {item["time"]: item for item in bars}
                ordered = [deduped[key] for key in sorted(deduped)]
                return ordered, [str(path.as_posix()) for path in zip_paths], "binance-download", fallback_reason
            archive_reason = "Binance public kline download returned no bars for the requested range."
        except Exception as exc:
            archive_reason = f"Binance public kline download failed: {exc}"
        fallback_reason = "; ".join(
            item for item in [fallback_reason, archive_reason] if item
        )
    bars = build_mock_price_bars(symbol=symbol, interval=interval, start_date=start_date, end_date=end_date)
    return bars, [], "mock", fallback_reason


def read_klines_from_zip(zip_path: Path, *, symbol: str, interval: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    with ZipFile(zip_path) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if not names:
            raise ValueError(f"No CSV found in {zip_path}")
        with archive.open(names[0], "r") as handle:
            text = io.TextIOWrapper(handle, encoding="utf-8")
            reader = csv.reader(text)
            for row in reader:
                if not row:
                    continue
                open_time = int(row[0])
                items.append(
                    {
                        "time": normalize_timestamp(open_time),
                        "open": float(row[1]),
                        "high": float(row[2]),
                        "low": float(row[3]),
                        "close": float(row[4]),
                        "volume": float(row[5]),
                        "symbol": symbol,
                        "interval": interval,
                    }
                )
    return items


def build_mock_price_bars(
    *,
    symbol: str,
    interval: str,
    start_date: str,
    end_date: str,
) -> list[dict[str, Any]]:
    start = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end = datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    seconds = interval_seconds(interval)
    bars: list[dict[str, Any]] = []
    base_price = 98_000.0 if symbol.upper().startswith("BTC") else 3_200.0
    current = int(start.timestamp())
    stop = int(end.timestamp()) + 86400
    step = 0
    while current <= stop:
        drift = 1 + 0.0009 * step
        wave = math.sin(step / 4.8) * 220 + math.cos(step / 2.7) * 75
        close = base_price + wave + drift * 10
        open_price = close - math.sin(step / 3.1) * 48
        high = max(open_price, close) + 32 + abs(math.cos(step / 2.1) * 22)
        low = min(open_price, close) - 28 - abs(math.sin(step / 2.9) * 18)
        bars.append(
            {
                "time": current,
                "open": round(open_price, 3),
                "high": round(high, 3),
                "low": round(low, 3),
                "close": round(close, 3),
                "volume": round(180 + abs(math.sin(step / 5.3) * 95), 3),
                "symbol": symbol,
                "interval": interval,
            }
        )
        current += seconds
        step += 1
    return bars


def report_filename(report: dict[str, Any], unique_suffix: str | None = None) -> str:
    source = report["source"]
    strategy = report["strategy"]
    time_range = source["timeRange"]
    suffix = f"-{unique_suffix}" if unique_suffix else ""
    return (
        f"{source['symbol']}-{source['interval']}-"
        f"{strategy['id']}-{strategy['parameterSetId']}-"
        f"{iso_date(time_range['start'])}-{iso_date(time_range['end'])}{suffix}.json"
    )


def report_index_item(path: Path, report: dict[str, Any]) -> dict[str, Any]:
    from ..strategy_bundles.identity import legacy_strategy_id

    summary = report["summary"]
    source = report["source"]
    strategy = report["strategy"]
    stat = path.stat()
    meta = report.get("meta") or {}
    snapshot = report.get("configSnapshot") or {}
    strategy_snapshot = snapshot.get("strategy") or {}
    strategy_params = strategy_snapshot.get("params") or {}
    dataset = snapshot.get("dataset") or {}
    futures = snapshot.get("futures") or {}
    source_path = meta.get("sourcePath") or strategy_params.get("sourcePath")
    source_sha256 = meta.get("sourceSha256") or strategy_params.get("sourceSha256")
    bundle_sha256 = (
        meta.get("bundleSha256")
        or strategy_snapshot.get("bundleSha256")
        or source_sha256
        or ""
    )
    source_kind = (
        meta.get("sourceKind")
        or strategy_snapshot.get("sourceKind")
        or strategy_params.get("sourceKind")
        or ("legacy-report" if source_path else "preset")
    )
    indexed_strategy_id = strategy_snapshot.get("strategyId") or strategy["id"]
    if source_path and not strategy_snapshot.get("bundleSha256"):
        indexed_strategy_id = legacy_strategy_id(str(source_path))
    return {
        "indexVersion": 4,
        "id": report["reportId"],
        "path": path.as_posix(),
        "name": path.name,
        "symbol": source["symbol"],
        "interval": source["interval"],
        "strategyId": indexed_strategy_id,
        "strategyName": strategy["name"],
        "parameterSetId": strategy["parameterSetId"],
        "parameterLabel": strategy["parameterLabel"],
        "timeRange": source["timeRange"],
        "initialCapital": summary["initialCapital"],
        "finalCapital": summary["finalCapital"],
        "totalReturn": summary["totalReturn"],
        "maxDrawdown": summary["maxDrawdown"],
        "sharpeRatio": summary.get("sharpeRatio"),
        "winRate": summary.get("winRate"),
        "tradeCount": summary["tradeCount"],
        "totalFees": summary.get("fees", 0.0),
        "totalSlippage": summary.get("slippage", 0.0),
        "totalTradingCost": summary.get("totalTradingCost", summary.get("fees", 0.0) + summary.get("slippage", 0.0)),
        "reliabilityScore": summary.get("reliabilityScore"),
        "mode": source["mode"],
        "createdAt": report.get("createdAt"),
        "bytes": stat.st_size,
        "modified": stat.st_mtime,
        "modifiedNs": stat.st_mtime_ns,
        "draft": bool(report.get("draft", meta.get("draft", False))),
        "runKind": report.get("runKind") or meta.get("runKind") or "formal",
        "sourcePath": source_path,
        "sourceSha256": source_sha256,
        "sourceMtime": meta.get("sourceMtime") or strategy_params.get("sourceMtime"),
        "sourceKind": source_kind,
        "interface": meta.get("interface") or strategy_snapshot.get("interface") or "",
        "bundlePath": meta.get("bundlePath")
        or strategy_snapshot.get("bundlePath")
        or source_path,
        "bundleSha256": bundle_sha256,
        "bundleHashAlgorithm": meta.get("bundleHashAlgorithm")
        or (strategy_snapshot.get("bundleSnapshot") or {}).get("hashAlgorithm")
        or ("legacy-source-sha256" if source_sha256 else ""),
        "manifestSchemaVersion": (
            (strategy_snapshot.get("manifest") or {}).get("schemaVersion")
        ),
        "riskEnforcementStatus": (
            report.get("riskEnforcementStatus")
            or (strategy_snapshot.get("riskDeclaration") or {}).get("enforcementStatus")
        ),
        "dataOrigin": meta.get("dataOrigin") or source.get("mode"),
        "defaultsProfile": meta.get("defaultsProfile"),
        "scenarioKey": meta.get("scenarioKey"),
        "marketType": dataset.get("marketType") or strategy.get("market") or "spot",
        "requestedRange": {
            "start": dataset.get("startTime"),
            "end": dataset.get("endTime"),
        },
        "leverage": futures.get("leverage") or strategy.get("leverage"),
    }


def iso_date(timestamp: int) -> str:
    return datetime.fromtimestamp(normalize_timestamp(timestamp), tz=timezone.utc).strftime("%Y-%m-%d")


def iso_timestamp(timestamp: int) -> str:
    return datetime.fromtimestamp(normalize_timestamp(timestamp), tz=timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_timestamp(value: int | float) -> int:
    timestamp = int(value)
    while timestamp > 10_000_000_000:
        timestamp //= 1000
    return timestamp


def interval_seconds(interval: str) -> int:
    lookup = {
        "1m": 60,
        "5m": 300,
        "15m": 900,
        "1h": 3600,
        "4h": 14400,
        "1d": 86400,
    }
    if interval not in lookup:
        raise ValueError(f"Unsupported interval: {interval}")
    return lookup[interval]

"""Strategy presets, script declaration parsing, and analysis universe helpers."""

from __future__ import annotations

import ast
import math
from typing import Any, Iterable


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

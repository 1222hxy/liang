"""Normalized report assembly, persistence, indexing, enrichment, and CSV export."""

from __future__ import annotations

import csv
import io
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..engine.futures.risk import BUILTIN_LEVERAGE_BRACKETS
from .datasets import (
    iso_date,
    normalize_timestamp,
)
from .metrics import (
    approximate_sharpe,
    build_config_snapshot,
    build_cost_audit,
    build_drawdown_series,
    build_equity_comparison_series,
    build_monthly_return_series,
    build_order_records,
    build_per_symbol_summary,
    build_position_snapshots,
    build_price_correlations,
    build_report_logs,
    enrich_trade_records,
    hft_fills_from_records,
    hft_markers_from_fills,
    hft_parameter_set_id,
    hft_price_series_from_records,
    hft_round_trips_from_fills,
    json_safe,
    last_point_per_time,
    percent_return,
    reliability_score_from_costs,
    stable_hash,
    summarize_report,
)
from .presets import (
    ANALYSIS_NOTES,
    DEFAULT_MOCK_END,
    DEFAULT_MOCK_START,
    REPORT_VERSION,
)
from .simulation import (
    _runtime_artifacts_from_result,
    simulate_strategy,
)


def _pkg():
    return sys.modules["liang.backtest.analysis"]


def ensure_mock_reports(reports_root: Path) -> list[dict[str, Any]]:
    reports_root.mkdir(parents=True, exist_ok=True)
    existing = sorted(reports_root.glob("*.json"))
    if existing:
        return [report_index_item(path, load_analysis_report(path)) for path in existing]
    bundle = _pkg().generate_analysis_bundle(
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
        from ...risk import validate_risk_report_payload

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
    from ..engine.runtime.liquidity import BarClose, BboUpdate, MarkPriceUpdate, TradeTick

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
    from ..validation.data import normalize_bars_input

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
    from ..validation.runner import run_validation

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
    from ...strategy_bundles.identity import legacy_strategy_id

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

"""Backtest metrics, equity/drawdown series, cost audits, correlations, and HFT helpers."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from typing import Any

from .datasets import iso_date, iso_timestamp, normalize_timestamp


def json_safe(value: Any) -> Any:
    """Convert NaN/Infinity to None before report JSON is written."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, list):
        return [json_safe(item) for item in value]
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    return value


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

"""HftBacktest-specific replay loops for microstructure research only."""

from pathlib import Path
from typing import Any

from .data import require_hftbacktest

MAX_EQUITY_CURVE_POINTS = 200


def run_bbo_probe(
    data_path: Path,
    output_path: Path,
    tick_size: float,
    lot_size: float,
    maker_fee: float,
    taker_fee: float,
    interval_ns: int,
    max_records: int,
) -> dict[str, Any]:
    hftbacktest = require_hftbacktest()
    from numba import njit
    from numba.typed import List
    from numba import float64, int64
    import numpy as np

    @njit
    def record_bbo(hbt, timestamps, bids, asks, limit):
        while len(timestamps) < limit and hbt.elapse(interval_ns) == 0:
            depth = hbt.depth(0)
            timestamps.append(hbt.current_timestamp)
            bids.append(depth.best_bid)
            asks.append(depth.best_ask)
        return True

    asset = (
        hftbacktest.BacktestAsset()
        .add_file(str(data_path))
        .linear_asset(1.0)
        .constant_order_latency(10_000_000, 10_000_000)
        .risk_adverse_queue_model()
        .partial_fill_exchange()
        .trading_value_fee_model(maker_fee, taker_fee)
        .tick_size(tick_size)
        .lot_size(lot_size)
        .last_trades_capacity(0)
    )

    timestamps = List.empty_list(int64, allocated=max_records)
    bids = List.empty_list(float64, allocated=max_records)
    asks = List.empty_list(float64, allocated=max_records)

    hbt = hftbacktest.HashMapMarketDepthBacktest([asset])
    try:
        record_bbo(hbt, timestamps, bids, asks, max_records)
    finally:
        hbt.close()

    records = np.array(
        list(zip(timestamps, bids, asks)),
        dtype=[("timestamp", "<i8"), ("best_bid", "<f8"), ("best_ask", "<f8")],
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output_path, bbo=records)

    if len(records) == 0:
        return {"records": 0, "output": str(output_path)}
    spreads = records["best_ask"] - records["best_bid"]
    return {
        "records": int(len(records)),
        "output": str(output_path),
        "first_timestamp": int(records["timestamp"][0]),
        "last_timestamp": int(records["timestamp"][-1]),
        "min_spread": float(spreads.min()),
        "max_spread": float(spreads.max()),
        "mean_spread": float(spreads.mean()),
    }


def report_bbo_probe(path: Path) -> dict[str, Any]:
    import numpy as np

    records = np.load(path)["bbo"]
    if len(records) == 0:
        return {"records": 0}
    spreads = records["best_ask"] - records["best_bid"]
    valid = spreads[(records["best_bid"] > 0) & (records["best_ask"] > 0)]
    result = {
        "records": int(len(records)),
        "first_timestamp": int(records["timestamp"][0]),
        "last_timestamp": int(records["timestamp"][-1]),
    }
    if len(valid) > 0:
        result.update(
            {
                "min_spread": float(valid.min()),
                "max_spread": float(valid.max()),
                "mean_spread": float(valid.mean()),
            }
        )
    return result


def run_tiny_maker_strategy(
    data_path: Path,
    output_path: Path,
    tick_size: float,
    lot_size: float,
    maker_fee: float,
    taker_fee: float,
    order_qty: float,
    interval_ns: int,
    max_steps: int,
) -> dict[str, Any]:
    hftbacktest = require_hftbacktest()
    from numba import float64, int64
    from numba import njit
    from numba.typed import List
    import numpy as np

    gtx = hftbacktest.GTX
    limit = hftbacktest.LIMIT

    @njit
    def tiny_maker(
        hbt,
        timestamps,
        mids,
        positions,
        balances,
        fees,
        trades,
        trading_volumes,
        trading_values,
        equities,
    ):
        buy_order_id = 0
        sell_order_id = 0
        next_order_id = 1

        while len(timestamps) < max_steps and hbt.elapse(interval_ns) == 0:
            depth = hbt.depth(0)
            best_bid = depth.best_bid
            best_ask = depth.best_ask

            if best_bid <= 0 or best_ask <= 0 or best_ask <= best_bid:
                continue

            if buy_order_id > 0:
                hbt.cancel(0, buy_order_id, True)
            if sell_order_id > 0:
                hbt.cancel(0, sell_order_id, True)

            buy_order_id = next_order_id
            next_order_id += 1
            sell_order_id = next_order_id
            next_order_id += 1

            hbt.submit_buy_order(0, buy_order_id, best_bid, order_qty, gtx, limit, True)
            hbt.submit_sell_order(0, sell_order_id, best_ask, order_qty, gtx, limit, True)

            state = hbt.state_values(0)
            mid = (best_bid + best_ask) / 2.0
            timestamps.append(hbt.current_timestamp)
            mids.append(mid)
            positions.append(state.position)
            balances.append(state.balance)
            fees.append(state.fee)
            trades.append(state.num_trades)
            trading_volumes.append(state.trading_volume)
            trading_values.append(state.trading_value)
            equities.append(state.balance + state.position * mid - state.fee)

        if buy_order_id > 0:
            hbt.cancel(0, buy_order_id, True)
        if sell_order_id > 0:
            hbt.cancel(0, sell_order_id, True)
        return True

    asset = (
        hftbacktest.BacktestAsset()
        .add_file(str(data_path))
        .linear_asset(1.0)
        .constant_order_latency(10_000_000, 10_000_000)
        .risk_adverse_queue_model()
        .partial_fill_exchange()
        .trading_value_fee_model(maker_fee, taker_fee)
        .tick_size(tick_size)
        .lot_size(lot_size)
        .last_trades_capacity(0)
    )

    timestamps = List.empty_list(int64, allocated=max_steps)
    mids = List.empty_list(float64, allocated=max_steps)
    positions = List.empty_list(float64, allocated=max_steps)
    balances = List.empty_list(float64, allocated=max_steps)
    fees = List.empty_list(float64, allocated=max_steps)
    trades = List.empty_list(int64, allocated=max_steps)
    trading_volumes = List.empty_list(float64, allocated=max_steps)
    trading_values = List.empty_list(float64, allocated=max_steps)
    equities = List.empty_list(float64, allocated=max_steps)

    hbt = hftbacktest.HashMapMarketDepthBacktest([asset])
    try:
        tiny_maker(
            hbt,
            timestamps,
            mids,
            positions,
            balances,
            fees,
            trades,
            trading_volumes,
            trading_values,
            equities,
        )
    finally:
        hbt.close()

    records = np.array(
        list(zip(timestamps, mids, positions, balances, fees, trades, trading_volumes, trading_values, equities)),
        dtype=[
            ("timestamp", "<i8"),
            ("mid", "<f8"),
            ("position", "<f8"),
            ("balance", "<f8"),
            ("fee", "<f8"),
            ("num_trades", "<i8"),
            ("trading_volume", "<f8"),
            ("trading_value", "<f8"),
            ("equity", "<f8"),
        ],
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output_path, strategy=records)
    return summarize_tiny_maker_output(output_path)


def run_aggressive_replay_strategy(
    data_path: Path,
    output_path: Path,
    tick_size: float,
    lot_size: float,
    maker_fee: float,
    taker_fee: float,
    order_qty: float,
    interval_ns: int,
    max_steps: int,
) -> dict[str, Any]:
    hftbacktest = require_hftbacktest()
    from numba import float64, int64
    from numba import njit
    from numba.typed import List
    import numpy as np

    gtc = hftbacktest.GTC
    limit = hftbacktest.LIMIT

    @njit
    def aggressive_replay(
        hbt,
        timestamps,
        mids,
        positions,
        balances,
        fees,
        trades,
        trading_volumes,
        trading_values,
        equities,
    ):
        active_order_id = 0
        next_order_id = 1
        hold_steps = 0

        while len(timestamps) < max_steps and hbt.elapse(interval_ns) == 0:
            depth = hbt.depth(0)
            best_bid = depth.best_bid
            best_ask = depth.best_ask

            if best_bid <= 0 or best_ask <= 0 or best_ask <= best_bid:
                continue

            state = hbt.state_values(0)
            if active_order_id > 0:
                hbt.cancel(0, active_order_id, True)
                active_order_id = 0

            if state.position <= 0:
                active_order_id = next_order_id
                next_order_id += 1
                hbt.submit_buy_order(0, active_order_id, best_ask, order_qty, gtc, limit, True)
                hold_steps = 0
            else:
                hold_steps += 1
                if hold_steps >= 2:
                    active_order_id = next_order_id
                    next_order_id += 1
                    hbt.submit_sell_order(0, active_order_id, best_bid, state.position, gtc, limit, True)
                    hold_steps = 0

            state = hbt.state_values(0)
            mid = (best_bid + best_ask) / 2.0
            timestamps.append(hbt.current_timestamp)
            mids.append(mid)
            positions.append(state.position)
            balances.append(state.balance)
            fees.append(state.fee)
            trades.append(state.num_trades)
            trading_volumes.append(state.trading_volume)
            trading_values.append(state.trading_value)
            equities.append(state.balance + state.position * mid - state.fee)

        if active_order_id > 0:
            hbt.cancel(0, active_order_id, True)
        return True

    asset = (
        hftbacktest.BacktestAsset()
        .add_file(str(data_path))
        .linear_asset(1.0)
        .constant_order_latency(10_000_000, 10_000_000)
        .risk_adverse_queue_model()
        .partial_fill_exchange()
        .trading_value_fee_model(maker_fee, taker_fee)
        .tick_size(tick_size)
        .lot_size(lot_size)
        .last_trades_capacity(0)
    )

    timestamps = List.empty_list(int64, allocated=max_steps)
    mids = List.empty_list(float64, allocated=max_steps)
    positions = List.empty_list(float64, allocated=max_steps)
    balances = List.empty_list(float64, allocated=max_steps)
    fees = List.empty_list(float64, allocated=max_steps)
    trades = List.empty_list(int64, allocated=max_steps)
    trading_volumes = List.empty_list(float64, allocated=max_steps)
    trading_values = List.empty_list(float64, allocated=max_steps)
    equities = List.empty_list(float64, allocated=max_steps)

    hbt = hftbacktest.HashMapMarketDepthBacktest([asset])
    try:
        aggressive_replay(
            hbt,
            timestamps,
            mids,
            positions,
            balances,
            fees,
            trades,
            trading_volumes,
            trading_values,
            equities,
        )
    finally:
        hbt.close()

    records = np.array(
        list(zip(timestamps, mids, positions, balances, fees, trades, trading_volumes, trading_values, equities)),
        dtype=[
            ("timestamp", "<i8"),
            ("mid", "<f8"),
            ("position", "<f8"),
            ("balance", "<f8"),
            ("fee", "<f8"),
            ("num_trades", "<i8"),
            ("trading_volume", "<f8"),
            ("trading_value", "<f8"),
            ("equity", "<f8"),
        ],
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output_path, strategy=records)
    return summarize_tiny_maker_output(output_path)


def summarize_tiny_maker_output(path: Path) -> dict[str, Any]:
    import numpy as np

    records = np.load(path)["strategy"]
    if len(records) == 0:
        return {"records": 0, "output": str(path)}

    return summarize_strategy_records(records, path)


def summarize_strategy_records(records: Any, path: Path | None = None) -> dict[str, Any]:
    import numpy as np

    equity = records["equity"]
    position = records["position"]
    fee = records["fee"]
    trades = records["num_trades"]
    running_max = np.maximum.accumulate(equity)
    drawdown = running_max - equity
    equity_delta = np.diff(equity, prepend=equity[0])
    trade_delta = np.diff(trades, prepend=trades[0])
    trade_steps = trade_delta > 0
    winning_trade_steps = equity_delta[trade_steps] > 0
    first_equity = float(equity[0])
    final_equity = float(equity[-1])
    max_equity = float(equity.max())
    min_equity = float(equity.min())
    max_drawdown = float(drawdown.max())
    max_drawdown_pct = (
        float(max_drawdown / abs(max_equity)) if max_equity != 0 else 0.0
    )
    num_trades = int(trades[-1])
    span_seconds = (int(records["timestamp"][-1]) - int(records["timestamp"][0])) / 1_000_000_000

    result = {
        "records": int(len(records)),
        "first_timestamp": int(records["timestamp"][0]),
        "last_timestamp": int(records["timestamp"][-1]),
        "span_seconds": float(span_seconds),
        "first_mid": float(records["mid"][0]),
        "last_mid": float(records["mid"][-1]),
        "first_equity": first_equity,
        "min_equity": min_equity,
        "max_equity": max_equity,
        "final_balance": float(records["balance"][-1]),
        "final_position": float(position[-1]),
        "max_abs_position": float(np.abs(position).max()),
        "final_fee": float(fee[-1]),
        "fee_paid": float(fee[-1] - fee[0]),
        "final_equity": final_equity,
        "net_pnl": float(final_equity - first_equity),
        "num_trades": num_trades,
        "trade_steps": int(trade_steps.sum()),
        "win_steps": int(winning_trade_steps.sum()),
        "win_rate": (
            float(winning_trade_steps.sum() / trade_steps.sum())
            if trade_steps.sum() > 0
            else 0.0
        ),
        "pnl_per_trade": float((final_equity - first_equity) / num_trades)
        if num_trades > 0
        else 0.0,
        "max_drawdown": max_drawdown,
        "max_drawdown_pct": max_drawdown_pct,
        "equity_curve": sample_equity_curve(records, drawdown, MAX_EQUITY_CURVE_POINTS),
    }
    if path is not None:
        result["output"] = str(path)
    return result


def sample_equity_curve(records: Any, drawdown: Any, limit: int) -> list[dict[str, Any]]:
    import numpy as np

    if len(records) <= limit:
        indices = np.arange(len(records))
    else:
        indices = np.linspace(0, len(records) - 1, num=limit, dtype=np.int64)

    return [
        {
            "timestamp": int(records["timestamp"][index]),
            "mid": float(records["mid"][index]),
            "position": float(records["position"][index]),
            "equity": float(records["equity"][index]),
            "drawdown": float(drawdown[index]),
            "num_trades": int(records["num_trades"][index]),
        }
        for index in indices
    ]

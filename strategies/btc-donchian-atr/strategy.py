from .lib.runtime import (
    advance_trailing_stop,
    should_exit,
    submit_target,
    sync_position_state,
)
from .lib.signals import average_true_range, donchian_levels, risk_target_fraction


def initialize(ctx):
    ctx.state.setdefault("bar_index", 0)
    ctx.state.setdefault("active_side", 0)
    ctx.state.setdefault("extreme_price", None)
    ctx.state.setdefault("stop_price", None)
    ctx.state.setdefault("cooldown_until", 0)
    ctx.state.setdefault("pending_order_id", None)
    ctx.state.setdefault("pending_action", None)


def on_bar(ctx):
    ctx.state["bar_index"] += 1
    bar_index = ctx.state["bar_index"]
    entry_lookback = ctx.params["entry_lookback"]
    exit_lookback = ctx.params["exit_lookback"]
    atr_period = ctx.params["atr_period"]
    required = max(entry_lookback, exit_lookback, atr_period) + 1
    bars = ctx.data.bars(limit=required)
    if len(bars) < required:
        return

    atr = average_true_range(bars, atr_period)
    levels = donchian_levels(bars, entry_lookback, exit_lookback)
    if atr is None or levels is None:
        return

    current = bars[-1]
    high = float(current["high"])
    low = float(current["low"])
    close = float(current["close"])
    position = ctx.positions.get(ctx.symbol)
    quantity = float(position.qty) if position is not None else 0.0
    current_side = 1 if quantity > 0.0 else -1 if quantity < 0.0 else 0
    previous_side = int(ctx.state["active_side"])

    if current_side != previous_side:
        sync_position_state(ctx, position, current_side, atr, bar_index)

    if ctx.orders.open_order_count(ctx.symbol):
        return
    ctx.state["pending_order_id"] = None
    ctx.state["pending_action"] = None

    if current_side:
        if should_exit(ctx, current_side, high, low, close, levels):
            submit_target(ctx, 0.0, "exit")
            return
        advance_trailing_stop(ctx, current_side, high, low, atr)
        return

    if bar_index <= int(ctx.state["cooldown_until"]):
        return

    signal = 0
    if close > levels["entry_high"]:
        signal = 1
    elif close < levels["entry_low"]:
        signal = -1
    if signal == 0:
        return

    fraction = risk_target_fraction(
        close,
        atr,
        stop_multiple=ctx.params["atr_stop_multiple"],
        risk_per_trade=ctx.params["risk_per_trade"],
        maximum=ctx.params["max_target_fraction"],
    )
    if fraction > 0.0:
        submit_target(ctx, signal * fraction, "entry")

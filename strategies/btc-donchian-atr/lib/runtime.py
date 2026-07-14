def sync_position_state(ctx, position, current_side, atr, bar_index):
    previous_side = int(ctx.state["active_side"])
    ctx.state["active_side"] = current_side
    ctx.state["pending_order_id"] = None
    ctx.state["pending_action"] = None
    if current_side == 0:
        if previous_side != 0:
            ctx.state["cooldown_until"] = bar_index + ctx.params["cooldown_bars"]
        ctx.state["extreme_price"] = None
        ctx.state["stop_price"] = None
        return

    entry_price = float(position.entry_price)
    distance = atr * ctx.params["atr_stop_multiple"]
    ctx.state["extreme_price"] = entry_price
    ctx.state["stop_price"] = (
        entry_price - distance if current_side > 0 else entry_price + distance
    )


def should_exit(ctx, side, high, low, close, levels):
    stop = ctx.state.get("stop_price")
    if side > 0:
        stop_hit = stop is not None and low <= float(stop)
        channel_exit = close < levels["exit_low"]
    else:
        stop_hit = stop is not None and high >= float(stop)
        channel_exit = close > levels["exit_high"]
    return stop_hit or channel_exit


def advance_trailing_stop(ctx, side, high, low, atr):
    distance = atr * ctx.params["atr_stop_multiple"]
    previous_extreme = ctx.state.get("extreme_price")
    previous_stop = ctx.state.get("stop_price")
    if side > 0:
        extreme = max(float(previous_extreme), high)
        candidate = extreme - distance
        stop = candidate if previous_stop is None else max(float(previous_stop), candidate)
    else:
        extreme = min(float(previous_extreme), low)
        candidate = extreme + distance
        stop = candidate if previous_stop is None else min(float(previous_stop), candidate)
    ctx.state["extreme_price"] = extreme
    ctx.state["stop_price"] = stop


def submit_target(ctx, target, action):
    ticket = ctx.positions.target_percent(
        target,
        ctx.symbol,
        tags=("donchian-atr", action),
    )
    if ticket is not None:
        ctx.state["pending_order_id"] = ticket.client_order_id
        ctx.state["pending_action"] = action

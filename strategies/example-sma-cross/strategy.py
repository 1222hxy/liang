def initialize(ctx):
    ctx.state.setdefault("above", None)


def on_bar(ctx):
    fast_period = ctx.params["fast_period"]
    slow_period = ctx.params["slow_period"]
    bars = ctx.data.bars(limit=slow_period)
    if len(bars) < slow_period:
        return
    closes = [float(bar["close"]) for bar in bars]
    fast = sum(closes[-fast_period:]) / fast_period
    slow = sum(closes) / slow_period
    above = fast > slow
    previous = ctx.state.get("above")
    ctx.state["above"] = above
    if previous is None or previous == above or ctx.orders.open_order_count(ctx.symbol):
        return
    target = ctx.params["target_fraction"] if above else 0.0
    ctx.positions.target_percent(target, ctx.symbol)

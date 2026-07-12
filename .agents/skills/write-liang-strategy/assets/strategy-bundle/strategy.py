from .lib.signals import cross_direction


def initialize(ctx):
    ctx.state.setdefault("last_signal", 0)


def on_bar(ctx):
    slow_period = ctx.params["slow_period"]
    bars = ctx.data.bars(limit=slow_period + 1)
    if len(bars) < slow_period + 1:
        return
    closes = [float(bar["close"]) for bar in bars]
    signal = cross_direction(
        closes,
        fast_period=ctx.params["fast_period"],
        slow_period=slow_period,
    )
    ctx.state["last_signal"] = signal
    if signal == 0 or ctx.orders.open_order_count(ctx.symbol):
        return
    target = ctx.params["target_fraction"] if signal > 0 else 0.0
    ctx.positions.target_percent(target, ctx.symbol, tags=("ma-cross",))

def average_true_range(bars, period):
    if period < 1 or len(bars) < period + 1:
        return None
    ranges = []
    window = bars[-(period + 1):]
    for previous, current in zip(window, window[1:]):
        high = float(current["high"])
        low = float(current["low"])
        previous_close = float(previous["close"])
        ranges.append(max(
            high - low,
            abs(high - previous_close),
            abs(low - previous_close),
        ))
    value = sum(ranges) / period
    return value if value > 0.0 else None


def donchian_levels(bars, entry_lookback, exit_lookback):
    previous = bars[:-1]
    required = max(entry_lookback, exit_lookback)
    if required < 1 or len(previous) < required:
        return None
    entry_window = previous[-entry_lookback:]
    exit_window = previous[-exit_lookback:]
    return {
        "entry_high": max(float(bar["high"]) for bar in entry_window),
        "entry_low": min(float(bar["low"]) for bar in entry_window),
        "exit_high": max(float(bar["high"]) for bar in exit_window),
        "exit_low": min(float(bar["low"]) for bar in exit_window),
    }


def risk_target_fraction(
    close,
    atr,
    *,
    stop_multiple,
    risk_per_trade,
    maximum,
):
    close = float(close)
    atr = float(atr)
    stop_distance = atr * float(stop_multiple)
    if close <= 0.0 or stop_distance <= 0.0:
        return 0.0
    stop_ratio = stop_distance / close
    return min(float(maximum), float(risk_per_trade) / stop_ratio)

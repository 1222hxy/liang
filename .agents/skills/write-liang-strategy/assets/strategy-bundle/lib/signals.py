def cross_direction(
    closes,
    *,
    fast_period,
    slow_period,
):
    if not 1 < fast_period < slow_period:
        raise ValueError("periods must satisfy 1 < fast_period < slow_period")
    if len(closes) < slow_period + 1:
        return 0
    previous = closes[:-1]
    previous_fast = sum(previous[-fast_period:]) / fast_period
    previous_slow = sum(previous[-slow_period:]) / slow_period
    current_fast = sum(closes[-fast_period:]) / fast_period
    current_slow = sum(closes[-slow_period:]) / slow_period
    if previous_fast <= previous_slow and current_fast > current_slow:
        return 1
    if previous_fast >= previous_slow and current_fast < current_slow:
        return -1
    return 0

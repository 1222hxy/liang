"""Vectorless, pure-Python technical indicators for the bar backtest engine.

All functions take a list of floats (or OHLC lists) and return a list of the
same length. Warm-up positions that cannot be computed yet are filled with
``None`` so callers can detect "not ready" without look-ahead. No indicator
here reads a value at index > i when producing output i — this is a hard
invariant the engine relies on to stay causal (no future leak).
"""

from __future__ import annotations

from typing import Sequence


def sma(values: Sequence[float], period: int) -> list[float | None]:
    if period <= 0:
        raise ValueError("period must be positive")
    out: list[float | None] = [None] * len(values)
    window_sum = 0.0
    for i, value in enumerate(values):
        window_sum += value
        if i >= period:
            window_sum -= values[i - period]
        if i >= period - 1:
            out[i] = window_sum / period
    return out


def ema(values: Sequence[float], period: int) -> list[float | None]:
    if period <= 0:
        raise ValueError("period must be positive")
    out: list[float | None] = [None] * len(values)
    if len(values) < period:
        return out
    multiplier = 2.0 / (period + 1)
    # Seed with the SMA of the first ``period`` values, then recurse.
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(values)):
        prev = (values[i] - prev) * multiplier + prev
        out[i] = prev
    return out


def rolling_max(values: Sequence[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    for i in range(len(values)):
        if i >= period - 1:
            out[i] = max(values[i - period + 1 : i + 1])
    return out


def rolling_min(values: Sequence[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    for i in range(len(values)):
        if i >= period - 1:
            out[i] = min(values[i - period + 1 : i + 1])
    return out


def true_range(highs: Sequence[float], lows: Sequence[float], closes: Sequence[float]) -> list[float]:
    out: list[float] = [0.0] * len(highs)
    for i in range(len(highs)):
        if i == 0:
            out[i] = highs[i] - lows[i]
            continue
        prev_close = closes[i - 1]
        out[i] = max(
            highs[i] - lows[i],
            abs(highs[i] - prev_close),
            abs(lows[i] - prev_close),
        )
    return out


def atr(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int,
) -> list[float | None]:
    """Wilder's Average True Range."""
    tr = true_range(highs, lows, closes)
    out: list[float | None] = [None] * len(tr)
    if len(tr) < period:
        return out
    seed = sum(tr[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(tr)):
        prev = (prev * (period - 1) + tr[i]) / period
        out[i] = prev
    return out


def rsi(values: Sequence[float], period: int) -> list[float | None]:
    """Wilder's Relative Strength Index (0..100)."""
    out: list[float | None] = [None] * len(values)
    if len(values) <= period:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        change = values[i] - values[i - 1]
        gains += max(change, 0.0)
        losses += max(-change, 0.0)
    avg_gain = gains / period
    avg_loss = losses / period
    out[period] = _rsi_from_averages(avg_gain, avg_loss)
    for i in range(period + 1, len(values)):
        change = values[i] - values[i - 1]
        gain = max(change, 0.0)
        loss = max(-change, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = _rsi_from_averages(avg_gain, avg_loss)
    return out


def _rsi_from_averages(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def macd(
    values: Sequence[float],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """Return (macd_line, signal_line, histogram)."""
    fast_ema = ema(values, fast)
    slow_ema = ema(values, slow)
    macd_line: list[float | None] = [
        None if (f is None or s is None) else f - s for f, s in zip(fast_ema, slow_ema)
    ]
    # Signal line is an EMA over the defined portion of the MACD line.
    defined = [(i, v) for i, v in enumerate(macd_line) if v is not None]
    signal_line: list[float | None] = [None] * len(values)
    if len(defined) >= signal:
        seed = sum(v for _, v in defined[:signal]) / signal
        first_idx = defined[signal - 1][0]
        signal_line[first_idx] = seed
        prev = seed
        multiplier = 2.0 / (signal + 1)
        for idx, value in defined[signal:]:
            prev = (value - prev) * multiplier + prev
            signal_line[idx] = prev
    histogram: list[float | None] = [
        None if (m is None or s is None) else m - s for m, s in zip(macd_line, signal_line)
    ]
    return macd_line, signal_line, histogram


def bollinger(
    values: Sequence[float],
    period: int = 20,
    num_std: float = 2.0,
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """Return (middle, upper, lower) Bollinger Bands."""
    middle = sma(values, period)
    upper: list[float | None] = [None] * len(values)
    lower: list[float | None] = [None] * len(values)
    for i in range(len(values)):
        if i >= period - 1:
            window = values[i - period + 1 : i + 1]
            mean = middle[i]
            variance = sum((v - mean) ** 2 for v in window) / period
            std = variance ** 0.5
            upper[i] = mean + num_std * std
            lower[i] = mean - num_std * std
    return middle, upper, lower


def adx(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> list[float | None]:
    """Wilder's Average Directional Index (trend strength, 0..100)."""
    n = len(highs)
    out: list[float | None] = [None] * n
    if n <= 2 * period:
        return out
    plus_dm = [0.0] * n
    minus_dm = [0.0] * n
    tr = true_range(highs, lows, closes)
    for i in range(1, n):
        up_move = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]
        plus_dm[i] = up_move if (up_move > down_move and up_move > 0) else 0.0
        minus_dm[i] = down_move if (down_move > up_move and down_move > 0) else 0.0

    # Wilder smoothing of TR, +DM, -DM over the first window (indices 1..period).
    atr_s = sum(tr[1 : period + 1])
    plus_s = sum(plus_dm[1 : period + 1])
    minus_s = sum(minus_dm[1 : period + 1])

    dx_values: list[tuple[int, float]] = []
    for i in range(period + 1, n):
        atr_s = atr_s - (atr_s / period) + tr[i]
        plus_s = plus_s - (plus_s / period) + plus_dm[i]
        minus_s = minus_s - (minus_s / period) + minus_dm[i]
        if atr_s == 0:
            dx_values.append((i, 0.0))
            continue
        plus_di = 100.0 * plus_s / atr_s
        minus_di = 100.0 * minus_s / atr_s
        di_sum = plus_di + minus_di
        dx = 0.0 if di_sum == 0 else 100.0 * abs(plus_di - minus_di) / di_sum
        dx_values.append((i, dx))

    if len(dx_values) < period:
        return out
    seed = sum(v for _, v in dx_values[:period]) / period
    seed_idx = dx_values[period - 1][0]
    out[seed_idx] = seed
    prev = seed
    for idx, dx in dx_values[period:]:
        prev = (prev * (period - 1) + dx) / period
        out[idx] = prev
    return out


def vwap(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    volumes: Sequence[float],
    period: int = 14,
) -> list[float | None]:
    """Rolling typical-price volume-weighted average price."""
    _require_same_length(highs, lows, closes, volumes)
    _require_positive_period(period)
    out: list[float | None] = [None] * len(closes)
    weighted_sum = 0.0
    volume_sum = 0.0
    weighted = [
        ((high + low + close) / 3.0) * volume
        for high, low, close, volume in zip(highs, lows, closes, volumes)
    ]
    for index, (weighted_price, volume) in enumerate(zip(weighted, volumes)):
        weighted_sum += weighted_price
        volume_sum += volume
        if index >= period:
            weighted_sum -= weighted[index - period]
            volume_sum -= volumes[index - period]
        if index >= period - 1 and volume_sum != 0:
            out[index] = weighted_sum / volume_sum
    return out


def obv(closes: Sequence[float], volumes: Sequence[float]) -> list[float]:
    """On-balance volume seeded at zero on the first observation."""
    _require_same_length(closes, volumes)
    if not closes:
        return []
    out = [0.0] * len(closes)
    for index in range(1, len(closes)):
        if closes[index] > closes[index - 1]:
            out[index] = out[index - 1] + volumes[index]
        elif closes[index] < closes[index - 1]:
            out[index] = out[index - 1] - volumes[index]
        else:
            out[index] = out[index - 1]
    return out


def kdj(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 9,
    k_smoothing: int = 3,
    d_smoothing: int = 3,
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """Chinese-market KDJ stochastic oscillator, returning ``(K, D, J)``."""
    _require_same_length(highs, lows, closes)
    _require_positive_period(period, k_smoothing, d_smoothing)
    k_values: list[float | None] = [None] * len(closes)
    d_values: list[float | None] = [None] * len(closes)
    j_values: list[float | None] = [None] * len(closes)
    previous_k = 50.0
    previous_d = 50.0
    for index in range(period - 1, len(closes)):
        highest = max(highs[index - period + 1 : index + 1])
        lowest = min(lows[index - period + 1 : index + 1])
        spread = highest - lowest
        rsv = 50.0 if spread == 0 else 100.0 * (closes[index] - lowest) / spread
        current_k = ((k_smoothing - 1) * previous_k + rsv) / k_smoothing
        current_d = ((d_smoothing - 1) * previous_d + current_k) / d_smoothing
        current_j = 3.0 * current_k - 2.0 * current_d
        k_values[index] = current_k
        d_values[index] = current_d
        j_values[index] = current_j
        previous_k = current_k
        previous_d = current_d
    return k_values, d_values, j_values


def stochastic(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
    smooth_k: int = 3,
    smooth_d: int = 3,
) -> tuple[list[float | None], list[float | None]]:
    """Slow stochastic oscillator, returning smoothed ``(%K, %D)``."""
    _require_same_length(highs, lows, closes)
    _require_positive_period(period, smooth_k, smooth_d)
    raw: list[float | None] = [None] * len(closes)
    for index in range(period - 1, len(closes)):
        highest = max(highs[index - period + 1 : index + 1])
        lowest = min(lows[index - period + 1 : index + 1])
        spread = highest - lowest
        raw[index] = 0.0 if spread == 0 else 100.0 * (closes[index] - lowest) / spread
    k_values = _sma_optional(raw, smooth_k)
    return k_values, _sma_optional(k_values, smooth_d)


def cci(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 20,
) -> list[float | None]:
    """Commodity Channel Index using population mean deviation."""
    _require_same_length(highs, lows, closes)
    _require_positive_period(period)
    typical = [
        (high + low + close) / 3.0
        for high, low, close in zip(highs, lows, closes)
    ]
    out: list[float | None] = [None] * len(closes)
    for index in range(period - 1, len(closes)):
        window = typical[index - period + 1 : index + 1]
        mean = sum(window) / period
        deviation = sum(abs(value - mean) for value in window) / period
        out[index] = 0.0 if deviation == 0 else (typical[index] - mean) / (0.015 * deviation)
    return out


def stoch_rsi(
    values: Sequence[float],
    rsi_period: int = 14,
    stoch_period: int = 14,
    smooth_k: int = 3,
    smooth_d: int = 3,
) -> tuple[list[float | None], list[float | None]]:
    """Stochastic RSI, returning smoothed ``(%K, %D)`` on a 0..100 scale."""
    _require_positive_period(rsi_period, stoch_period, smooth_k, smooth_d)
    rsi_values = rsi(values, rsi_period)
    raw: list[float | None] = [None] * len(values)
    for index in range(stoch_period - 1, len(values)):
        window = rsi_values[index - stoch_period + 1 : index + 1]
        if any(value is None for value in window):
            continue
        defined = [float(value) for value in window if value is not None]
        lowest = min(defined)
        highest = max(defined)
        spread = highest - lowest
        current = float(rsi_values[index])
        raw[index] = 0.0 if spread == 0 else 100.0 * (current - lowest) / spread
    k_values = _sma_optional(raw, smooth_k)
    return k_values, _sma_optional(k_values, smooth_d)


def williams_r(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> list[float | None]:
    """Williams %R oscillator on the conventional -100..0 scale."""
    _require_same_length(highs, lows, closes)
    _require_positive_period(period)
    out: list[float | None] = [None] * len(closes)
    for index in range(period - 1, len(closes)):
        highest = max(highs[index - period + 1 : index + 1])
        lowest = min(lows[index - period + 1 : index + 1])
        spread = highest - lowest
        out[index] = 0.0 if spread == 0 else -100.0 * (highest - closes[index]) / spread
    return out


def _sma_optional(
    values: Sequence[float | None],
    period: int,
) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    for index in range(period - 1, len(values)):
        window = values[index - period + 1 : index + 1]
        if any(value is None for value in window):
            continue
        out[index] = sum(float(value) for value in window if value is not None) / period
    return out


def _require_positive_period(*periods: int) -> None:
    if any(period <= 0 for period in periods):
        raise ValueError("period must be positive")


def _require_same_length(*values: Sequence[float]) -> None:
    if len({len(items) for items in values}) > 1:
        raise ValueError("indicator inputs must have the same length")

"""Pure-Python cross-sectional operators over an aligned symbol clock."""

from __future__ import annotations

import math
from typing import Mapping, Sequence


AlignedValues = Mapping[str, Sequence[float | None]]


def rank(values_by_symbol: AlignedValues) -> dict[str, list[float | None]]:
    """Percentile rank each clock point; ties receive their average rank."""
    symbols, length = _shape(values_by_symbol)
    output = {symbol: [None] * length for symbol in symbols}
    for index in range(length):
        available = [
            (symbol, _finite(values_by_symbol[symbol][index]))
            for symbol in symbols
            if values_by_symbol[symbol][index] is not None
        ]
        if not available:
            continue
        ordered = sorted(available, key=lambda item: (item[1], item[0]))
        denominator = len(ordered) - 1
        cursor = 0
        while cursor < len(ordered):
            end = cursor + 1
            while end < len(ordered) and ordered[end][1] == ordered[cursor][1]:
                end += 1
            percentile = 0.5 if denominator == 0 else (
                ((cursor + end - 1) / 2.0) / denominator
            )
            for symbol, _value in ordered[cursor:end]:
                output[symbol][index] = percentile
            cursor = end
    return output


def zscore(values_by_symbol: AlignedValues) -> dict[str, list[float | None]]:
    """Population z-score each clock point across currently available symbols."""
    symbols, length = _shape(values_by_symbol)
    output = {symbol: [None] * length for symbol in symbols}
    for index in range(length):
        available = [
            (symbol, _finite(values_by_symbol[symbol][index]))
            for symbol in symbols
            if values_by_symbol[symbol][index] is not None
        ]
        if not available:
            continue
        mean = sum(value for _symbol, value in available) / len(available)
        variance = sum(
            (value - mean) ** 2 for _symbol, value in available
        ) / len(available)
        deviation = math.sqrt(variance)
        for symbol, value in available:
            output[symbol][index] = 0.0 if deviation == 0 else (value - mean) / deviation
    return output


def rolling_corr(
    values_by_symbol: AlignedValues,
    period: int,
) -> dict[str, dict[str, list[float | None]]]:
    """Pairwise rolling correlations; any stale value invalidates its window."""
    if period <= 0:
        raise ValueError("period must be positive")
    symbols, length = _shape(values_by_symbol)
    output = {
        left: {right: [None] * length for right in symbols}
        for left in symbols
    }
    for left_index, left in enumerate(symbols):
        for right in symbols[left_index:]:
            points: list[float | None] = [None] * length
            for index in range(period - 1, length):
                left_window = values_by_symbol[left][index - period + 1 : index + 1]
                right_window = values_by_symbol[right][index - period + 1 : index + 1]
                if any(value is None for value in (*left_window, *right_window)):
                    continue
                left_values = [_finite(value) for value in left_window]
                right_values = [_finite(value) for value in right_window]
                points[index] = _correlation(left_values, right_values, same=left == right)
            output[left][right] = points
            output[right][left] = list(points)
    return output


def _correlation(left: list[float], right: list[float], *, same: bool) -> float:
    if same:
        return 1.0
    left_mean = sum(left) / len(left)
    right_mean = sum(right) / len(right)
    covariance = sum(
        (left_value - left_mean) * (right_value - right_mean)
        for left_value, right_value in zip(left, right)
    )
    left_scale = math.sqrt(sum((value - left_mean) ** 2 for value in left))
    right_scale = math.sqrt(sum((value - right_mean) ** 2 for value in right))
    denominator = left_scale * right_scale
    return 0.0 if denominator == 0 else covariance / denominator


def _shape(values_by_symbol: AlignedValues) -> tuple[list[str], int]:
    symbols = sorted(str(symbol) for symbol in values_by_symbol)
    lengths = {len(values_by_symbol[symbol]) for symbol in symbols}
    if len(lengths) > 1:
        raise ValueError("cross-sectional inputs must share one aligned length")
    return symbols, next(iter(lengths), 0)


def _finite(value: float | None) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("cross-sectional inputs must be finite or None")
    return number


__all__ = ["rank", "rolling_corr", "zscore"]

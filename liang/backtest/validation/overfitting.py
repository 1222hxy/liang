"""Overfitting quantification — validation suite phase E (design doc §3.5).

Answers "how many trials did it take to get this result": Deflated Sharpe
Ratio (DSR, Bailey & Lopez de Prado 2014) corrects the observed Sharpe of the
*selected* trial for having picked the best of N attempts; PBO (Probability
of Backtest Overfitting, via CSCV — Bailey et al. 2015) estimates how often
the in-sample winner turns out to be a below-median out-of-sample performer.

Every statistical helper here works on plain per-bar return lists — no
numpy/scipy, matching the rest of ``validation/`` and ``engine/metrics.py``.
``run_overfitting_analysis`` is the only function that touches the engine,
and it does so exactly once per ``param_grid`` candidate (full-sample, no
walk-forward split — DSR/PBO measure selection bias across trials on one
dataset, which is a different question from OOS generalization in
``walkforward.py``). CSCV's block combinations are then pure list-slicing
arithmetic over the already-computed per-bar returns — no extra engine runs.
"""

from __future__ import annotations

import math
from itertools import combinations
from typing import Any

from ..engine.metrics import per_bar_returns
from .data import BarsInput, normalize_bars_input
from .walkforward import _merge_params

EULER_MASCHERONI = 0.5772156649015329
DEFAULT_BLOCKS = 8
DEFAULT_CONFIDENCE = 0.95


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _periodic_sharpe(returns: list[float]) -> float:
    """Non-annualized mean/std Sharpe — the ratio the PSR/DSR formulas expect."""
    if not returns:
        return 0.0
    mean = _mean(returns)
    variance = sum((r - mean) ** 2 for r in returns) / len(returns)
    std = math.sqrt(variance)
    return (mean / std) if std > 0 else 0.0


def _skew_kurtosis(returns: list[float]) -> tuple[float, float]:
    """Population-moment skewness/kurtosis. Degenerates to (0.0, 3.0) — a
    normal distribution's kurtosis — when std is 0, since that value only
    ever multiplies a zero Sharpe term in the PSR denominator."""
    n = len(returns)
    if n == 0:
        return 0.0, 3.0
    mean = _mean(returns)
    m2 = sum((r - mean) ** 2 for r in returns) / n
    std = math.sqrt(m2)
    if std == 0:
        return 0.0, 3.0
    m3 = sum((r - mean) ** 3 for r in returns) / n
    m4 = sum((r - mean) ** 4 for r in returns) / n
    return m3 / std**3, m4 / std**4


def _norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _norm_ppf(p: float) -> float:
    """Inverse standard normal CDF via bisection on ``_norm_cdf`` (monotonic,
    so this converges reliably without scipy)."""
    if p <= 0.0:
        return -math.inf
    if p >= 1.0:
        return math.inf
    lo, hi = -10.0, 10.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if _norm_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def probabilistic_sharpe_ratio(returns: list[float], benchmark_sr: float = 0.0) -> float:
    """PSR(SR*): probability the true (periodic) Sharpe exceeds ``benchmark_sr``,
    correcting for skew/kurtosis of the return distribution."""
    n = len(returns)
    if n < 2:
        return 0.5
    sr_hat = _periodic_sharpe(returns)
    skew, kurtosis = _skew_kurtosis(returns)
    denom_sq = 1 - skew * sr_hat + (kurtosis - 1) / 4 * sr_hat**2
    if denom_sq <= 0:
        return 0.5
    z = (sr_hat - benchmark_sr) * math.sqrt(n - 1) / math.sqrt(denom_sq)
    return _norm_cdf(z)


def expected_max_sharpe(sharpe_values: list[float]) -> float:
    """Expected max Sharpe achievable across N trials by pure luck (Sharpe
    values with zero true skill), given the empirical variability ``sharpe_values``
    actually showed in this experiment."""
    n = len(sharpe_values)
    if n <= 1:
        return sharpe_values[0] if sharpe_values else 0.0
    mean = _mean(sharpe_values)
    variance = sum((v - mean) ** 2 for v in sharpe_values) / (n - 1)
    sigma = math.sqrt(variance)
    if sigma == 0:
        return 0.0
    z1 = _norm_ppf(1 - 1 / n)
    z2 = _norm_ppf(1 - 1 / (n * math.e))
    return sigma * ((1 - EULER_MASCHERONI) * z1 + EULER_MASCHERONI * z2)


def deflated_sharpe_ratio(
    *, returns: list[float], n_trials: int, sharpe_values_across_trials: list[float]
) -> float:
    """DSR = PSR of ``returns`` against the expected-max-Sharpe benchmark for
    ``n_trials`` attempts. ``n_trials`` must match ``len(sharpe_values_across_trials)``
    (the honest multiple-testing count)."""
    if n_trials != len(sharpe_values_across_trials):
        raise ValueError("n_trials must equal len(sharpe_values_across_trials)")
    sr0 = expected_max_sharpe(sharpe_values_across_trials)
    return probabilistic_sharpe_ratio(returns, benchmark_sr=sr0)


def min_track_record_length(
    *, returns: list[float], confidence: float = DEFAULT_CONFIDENCE, benchmark_sr: float = 0.0
) -> float:
    """Minimum number of periodic observations needed for the observed Sharpe
    to be significant at ``confidence`` against ``benchmark_sr``."""
    sr_hat = _periodic_sharpe(returns)
    skew, kurtosis = _skew_kurtosis(returns)
    gap = sr_hat - benchmark_sr
    if gap <= 0:
        return math.inf
    z = _norm_ppf(confidence)
    denom_sq = 1 - skew * sr_hat + (kurtosis - 1) / 4 * sr_hat**2
    if denom_sq <= 0:
        return math.inf
    return 1 + denom_sq * (z / gap) ** 2


def run_pbo_cscv(*, per_trial_returns: list[list[float]], blocks: int = DEFAULT_BLOCKS) -> dict[str, Any]:
    """Probability of Backtest Overfitting via Combinatorially Symmetric
    Cross-Validation. Pure arithmetic over precomputed per-bar returns — no
    engine calls. Every trial's return series must share the same length
    (same bars, different parameters)."""
    if blocks < 2 or blocks % 2 != 0:
        raise ValueError("blocks must be an even number >= 2")
    if not per_trial_returns:
        raise ValueError("per_trial_returns must not be empty")

    n_trials = len(per_trial_returns)
    total_len = len(per_trial_returns[0])
    if any(len(r) != total_len for r in per_trial_returns):
        raise ValueError("all trials must have the same number of return observations")

    block_size = total_len // blocks
    if block_size < 2:
        raise ValueError("not enough observations to form the requested number of blocks")

    slices = [[trial[b * block_size : (b + 1) * block_size] for b in range(blocks)] for trial in per_trial_returns]

    combos = list(combinations(range(blocks), blocks // 2))
    below_median = 0
    for combo in combos:
        is_blocks = set(combo)
        oos_blocks = [b for b in range(blocks) if b not in is_blocks]

        is_sharpes = [_periodic_sharpe([x for b in combo for x in slices[i][b]]) for i in range(n_trials)]
        oos_sharpes = [_periodic_sharpe([x for b in oos_blocks for x in slices[i][b]]) for i in range(n_trials)]

        best = max(range(n_trials), key=lambda i: is_sharpes[i])
        rank = sum(1 for v in oos_sharpes if v <= oos_sharpes[best])
        omega = rank / (n_trials + 1)
        logit = math.log(omega / (1 - omega))
        if logit <= 0:
            below_median += 1

    return {
        "pbo": below_median / len(combos),
        "combinations": len(combos),
        "blocks": blocks,
    }


def run_overfitting_analysis(
    *,
    bars: BarsInput,
    strategy: dict[str, Any],
    param_grid: list[dict[str, Any]],
    initial_capital: float,
    blocks: int = DEFAULT_BLOCKS,
    confidence: float = DEFAULT_CONFIDENCE,
) -> dict[str, Any]:
    """Run every ``param_grid`` candidate once on the full ``bars`` sample,
    pick the best by periodic Sharpe, and quantify how much of that result is
    selection bias. Returns::

        {"trials": 9, "selectedParams": {...},
         "deflatedSharpe": 0.41, "pbo": 0.18, "minTRL": 14.2}
    """
    if not param_grid:
        raise ValueError("param_grid must not be empty")
    bars = normalize_bars_input(bars)

    from ..analysis import simulate_strategy  # local import: avoids a cycle with analysis.py

    per_trial_returns: list[list[float]] = []
    for params in param_grid:
        candidate_strategy = _merge_params(strategy, params)
        result = simulate_strategy(bars=bars, strategy=candidate_strategy, initial_capital=initial_capital)
        per_trial_returns.append(per_bar_returns(result.get("equitySeries") or []))

    sharpe_values = [_periodic_sharpe(r) for r in per_trial_returns]
    selected = max(range(len(param_grid)), key=lambda i: sharpe_values[i])

    dsr = deflated_sharpe_ratio(
        returns=per_trial_returns[selected],
        n_trials=len(param_grid),
        sharpe_values_across_trials=sharpe_values,
    )
    pbo_result = run_pbo_cscv(per_trial_returns=per_trial_returns, blocks=blocks)
    min_trl = min_track_record_length(returns=per_trial_returns[selected], confidence=confidence)

    return {
        "trials": len(param_grid),
        "selectedParams": param_grid[selected],
        "deflatedSharpe": dsr,
        "pbo": pbo_result["pbo"],
        "minTRL": min_trl,
    }

from __future__ import annotations

from copy import deepcopy
import json

import pytest

from liang.backtest.analysis import STRATEGY_PRESETS, build_mock_price_bars, build_validation_report
from liang.backtest.validation.runner import axes_to_param_grid, infer_param_axes, run_validation


def _strategy() -> dict:
    return deepcopy(next(p for p in STRATEGY_PRESETS if p["id"] == "trend-follow"))


def _bars() -> list[dict]:
    return build_mock_price_bars(
        symbol="BTCUSDT",
        interval="1h",
        start_date="2026-06-20",
        end_date="2026-06-23",
    )


def test_infer_param_axes_builds_small_two_dimensional_grid():
    axes = infer_param_axes(_strategy())
    grid = axes_to_param_grid(axes)

    assert axes == {"emaFast": [8, 12, 16], "emaSlow": [21, 26, 34]}
    assert len(grid) == 9
    assert {"emaFast": 12, "emaSlow": 26} in grid


def test_run_validation_returns_all_report_blocks():
    report = run_validation(
        bars=_bars(),
        strategy=_strategy(),
        initial_capital=10_000,
        config={"monteCarloIterations": 5, "pboBlocks": 4},
    )

    assert report["trials"] == 9
    assert set(report) == {
        "method",
        "trials",
        "config",
        "walkForward",
        "paramSensitivity",
        "costSensitivity",
        "monteCarlo",
        "overfitting",
    }
    assert report["walkForward"]["folds"]
    assert report["paramSensitivity"]["grid"]
    assert report["costSensitivity"]["curves"]
    assert report["monteCarlo"]["methods"]
    assert 0.0 <= report["overfitting"]["pbo"] <= 1.0


def test_build_validation_report_is_strict_json_serializable():
    report = build_validation_report(
        bars=_bars(),
        strategy=_strategy(),
        symbol="BTCUSDT",
        interval="1h",
        initial_capital=10_000,
        data_files=[],
        source_mode="mock",
        validation_config={"monteCarloIterations": 5, "pboBlocks": 4},
    )

    assert "validation" in report
    assert report["logs"][-1]["message"].startswith("Validation suite completed")
    json.dumps(report, allow_nan=False)


def test_validation_rejects_multi_symbol_bars_with_specific_error():
    bars = _bars()
    with pytest.raises(
        ValueError,
        match="multi-symbol validation is not supported",
    ):
        run_validation(
            bars={"BTCUSDT": bars, "ETHUSDT": bars},
            strategy=_strategy(),
            initial_capital=10_000,
        )

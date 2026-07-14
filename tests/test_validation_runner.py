from __future__ import annotations

from copy import deepcopy
import json

from liang.backtest.analysis import (
    STRATEGY_PRESETS,
    build_mock_price_bars,
    build_validation_report,
    normalize_custom_strategy,
)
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


def _multi_strategy() -> dict:
    source = """
def initialize(context):
    set_universe(["BTCUSDT", "ETHUSDT"])
    g.placed = False

def handle_data(context, data):
    if g.placed:
        return
    order_target_percent("BTCUSDT", 0.2)
    order_target_percent("ETHUSDT", -0.2)
    g.placed = True
"""
    strategy = normalize_custom_strategy(
        {
            "id": "multi-validation",
            "sourceCode": source,
            "parameters": {
                "alpha": 1.0,
                "feeRate": 0.0,
                "slippageRate": 0.0,
                "maxTotalExposure": 2.0,
            },
        }
    )
    strategy["_interval"] = "1h"
    strategy["_symbol"] = "BTCUSDT"
    return strategy


def test_infer_param_axes_builds_small_two_dimensional_grid():
    axes = infer_param_axes(_strategy())
    grid = axes_to_param_grid(axes)

    assert axes == {"emaFast": [8, 12, 16], "emaSlow": [21, 26, 34]}
    assert len(grid) == 9
    assert {"emaFast": 12, "emaSlow": 26} in grid


def test_run_validation_returns_all_report_blocks():
    phases = []
    report = run_validation(
        bars=_bars(),
        strategy=_strategy(),
        initial_capital=10_000,
        config={"monteCarloIterations": 5, "pboBlocks": 4},
        on_phase=lambda phase, progress: phases.append((phase, progress)),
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
    monte_carlo_progress = [progress for phase, progress in phases if phase == "monteCarlo"]
    assert monte_carlo_progress[0] == 68
    assert monte_carlo_progress[-1] == 84
    assert len(set(monte_carlo_progress)) > 2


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


def test_single_symbol_dict_validation_is_identical_to_list_input():
    bars = _bars()
    kwargs = {
        "strategy": _strategy(),
        "initial_capital": 10_000,
        "config": {"monteCarloIterations": 5, "pboBlocks": 4},
    }

    assert run_validation(bars={"btcusdt": bars}, **kwargs) == run_validation(
        bars=bars, **kwargs
    )


def test_multi_symbol_validation_runs_all_blocks_on_portfolio_equity():
    btc = _bars()
    eth = build_mock_price_bars(
        symbol="ETHUSDT",
        interval="1h",
        start_date="2026-06-20",
        end_date="2026-06-23",
    )
    report = run_validation(
        bars={"ETHUSDT": eth, "BTCUSDT": btc},
        strategy=_multi_strategy(),
        initial_capital=10_000,
        trades=[],
        config={
            "folds": 2,
            "paramAxes": {"alpha": [0.8, 1.2]},
            "monteCarloIterations": 3,
            "monteCarloMethods": ["blockBootstrap"],
            "pboBlocks": 2,
        },
    )

    assert len(report["walkForward"]["folds"]) == 2
    assert len(report["paramSensitivity"]["grid"]) == 2
    assert set(report["monteCarlo"]["methods"]) == {"blockBootstrap"}
    assert report["overfitting"]["trials"] == 2

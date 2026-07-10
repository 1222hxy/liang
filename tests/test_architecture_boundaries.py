"""Executable boundaries for the standard runtime and isolated backends."""

from __future__ import annotations

import argparse
from pathlib import Path

import liang.backtest.engine.runtime as runtime_package
from liang.backtest.microstructure.hftbacktest import HFTBACKTEST_ARCHIVED_FROZEN
from liang.backtest.engine import STANDARD_STRATEGY_RUNTIME
from liang.backtest.engine.futures import runner as legacy_futures_runner
from liang.backtest.engine import runner as legacy_spot_runner
from liang.cli import build_parser


def test_runtime_is_the_declared_standard_strategy_runtime():
    assert STANDARD_STRATEGY_RUNTIME == "liang.backtest.engine.runtime"


def test_compatibility_runners_are_explicitly_frozen():
    assert legacy_spot_runner.LEGACY_RUNNER_FROZEN is True
    assert legacy_futures_runner.LEGACY_RUNNER_FROZEN is True


def test_runtime_does_not_depend_on_legacy_runners_or_microstructure():
    runtime_root = Path(runtime_package.__file__).resolve().parent
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in runtime_root.rglob("*.py")
    )
    assert "futures.runner" not in source
    assert "engine.runner" not in source
    assert "microstructure" not in source
    assert "hftbacktest" not in source.lower()


def test_hftbacktest_implementation_is_archived_and_frozen():
    assert HFTBACKTEST_ARCHIVED_FROZEN is True
    backtest_root = Path(runtime_package.__file__).resolve().parents[2]
    assert not (backtest_root / "hft_data.py").exists()
    assert not (backtest_root / "hft_runner.py").exists()
    isolated = backtest_root / "microstructure" / "hftbacktest"
    assert (isolated / "data.py").is_file()
    assert (isolated / "runner.py").is_file()


def test_hftbacktest_commands_are_absent_from_cli():
    parser = build_parser()
    root_commands = next(
        action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
    )
    backtest_parser = root_commands.choices["backtest"]
    backtest_commands = next(
        action
        for action in backtest_parser._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    assert not {
        "collect-spot-feed",
        "prepare-hft-data",
        "run",
        "run-tiny-maker",
        "report",
    } & backtest_commands.choices.keys()

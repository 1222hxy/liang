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


def test_strategy_bundles_do_not_import_backend_or_account_implementations():
    repository = Path(runtime_package.__file__).resolve().parents[4]
    runtime_sources = []
    for bundle in (repository / "strategies").iterdir():
        if not bundle.is_dir():
            continue
        entrypoint = bundle / "strategy.py"
        if entrypoint.is_file():
            runtime_sources.append(entrypoint.read_text(encoding="utf-8"))
        lib = bundle / "lib"
        if lib.is_dir():
            runtime_sources.extend(
                path.read_text(encoding="utf-8")
                for path in lib.rglob("*.py")
            )
    source = "\n".join(runtime_sources)
    forbidden = (
        "liang.backtest.engine",
        "liang.risk",
        "liang.exchange",
        "futures_adapter",
        "binance",
        "execution_mode",
    )
    assert not [item for item in forbidden if item in source.lower()]


def test_product_assembly_routes_commands_and_events_through_drivers():
    runtime_root = Path(runtime_package.__file__).resolve().parent
    assembly_sources = {
        "bar": (runtime_root / "runner.py").read_text(encoding="utf-8"),
        "l1": (runtime_root / "liquidity" / "runtime.py").read_text(encoding="utf-8"),
        "venue": (runtime_root / "live" / "session.py").read_text(encoding="utf-8"),
    }
    assert all("bind_execution_driver(execution_driver)" in source for source in (
        assembly_sources["bar"],
        assembly_sources["l1"],
    ))
    assert "bind_execution_driver(self._execution_driver)" in assembly_sources["venue"]

    gateway_sources = (
        (runtime_root / "orders.py").read_text(encoding="utf-8"),
        assembly_sources["l1"],
        (runtime_root / "live" / "orders.py").read_text(encoding="utf-8"),
    )
    assert all("_execution_driver.submit(command)" in source for source in gateway_sources)
    assert all("_execution_driver.advance(event)" in source for source in gateway_sources)


def test_runtime_orchestration_has_no_direct_account_write_path():
    runtime_root = Path(runtime_package.__file__).resolve().parent
    paths = (
        runtime_root / "runner.py",
        runtime_root / "orders.py",
        runtime_root / "liquidity" / "runtime.py",
        runtime_root / "live" / "orders.py",
        runtime_root / "live" / "session.py",
    )
    source = "\n".join(path.read_text(encoding="utf-8") for path in paths)
    forbidden = (
        "_account.wallet_balance =",
        "_account.positions[",
        "_account.isolated_balances[",
        "_account._free_wallet",
    )
    assert not [item for item in forbidden if item in source]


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

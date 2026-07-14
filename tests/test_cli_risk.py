from __future__ import annotations

import json

import pytest

from liang import cli
from liang.backtest.engine.runtime import live


def test_demo_order_soak_cli_requires_confirmation():
    parser = cli.build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args(["risk", "demo-order-soak"])


def test_demo_order_soak_cli_dispatches_all_safety_settings(monkeypatch, capsys):
    captured = {}

    async def fake_run_demo_order_soak(**kwargs):
        captured.update(kwargs)
        return {"passed": True, "summary": "reports/order-summary.json"}

    monkeypatch.setattr(live, "run_demo_order_soak", fake_run_demo_order_soak)

    result = cli.main([
        "risk",
        "demo-order-soak",
        "--symbol",
        "ETHUSDT",
        "--duration-seconds",
        "120",
        "--cycle-interval-seconds",
        "30",
        "--max-order-notional",
        "60",
        "--confirmation",
        live.DEMO_ORDER_SOAK_CONFIRMATION,
    ])

    assert result == 0
    assert captured["confirmation"] == live.DEMO_ORDER_SOAK_CONFIRMATION
    assert captured["symbol"] == "ETHUSDT"
    assert captured["duration_seconds"] == 120.0
    assert captured["cycle_interval_seconds"] == 30.0
    assert captured["max_order_notional"] == 60.0
    assert json.loads(capsys.readouterr().out)["passed"] is True


def test_demo_fault_drill_cli_dispatches_read_only_settings(monkeypatch, capsys):
    captured = {}

    async def fake_run_demo_fault_drill(**kwargs):
        captured.update(kwargs)
        return {"passed": True, "summary": "reports/fault-summary.json"}

    monkeypatch.setattr(live, "run_demo_fault_drill", fake_run_demo_fault_drill)

    result = cli.main([
        "risk",
        "demo-fault-drill",
        "--symbol",
        "ETHUSDT",
        "--recovery-timeout-seconds",
        "12",
        "--rate-limit-backoff-seconds",
        "3",
    ])

    assert result == 0
    assert captured["symbol"] == "ETHUSDT"
    assert captured["recovery_timeout_seconds"] == 12.0
    assert captured["rate_limit_backoff_seconds"] == 3.0
    assert json.loads(capsys.readouterr().out)["passed"] is True

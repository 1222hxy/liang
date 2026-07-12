from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest

from liang.backtest.engine.runtime.context import StrategyState
from liang.backtest.engine.runtime.facade import FacadeRuntime
from liang.backtest.engine.runtime.scheduler import RuntimeScheduler
from liang.backtest.engine.runtime.universe import RuntimeUniverse


def _ts(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> int:
    return int(dt.datetime(
        year, month, day, hour, minute, tzinfo=dt.timezone.utc
    ).timestamp())


def test_strategy_state_rejects_non_json_values_immediately():
    state = StrategyState()
    state["safe"] = {"numbers": [1, 2, 3]}
    assert state["safe"]["numbers"] == [1, 2, 3]

    with pytest.raises(TypeError, match=r"ctx\.state\['bad'\].*JSON serializable"):
        state["bad"] = object()


def test_facade_g_and_ctx_state_are_bidirectionally_visible():
    runtime = FacadeRuntime()
    state = StrategyState({"native": 1})
    runtime.bind(SimpleNamespace(symbol="BTCUSDT", state=state))

    runtime.g.from_attr = 2
    runtime.g["from_key"] = 3
    state["from_native"] = 4

    assert state["from_attr"] == 2
    assert runtime.g.from_key == 3
    assert runtime.g["from_native"] == 4

    with pytest.raises(TypeError, match="JSON serializable"):
        runtime.g.invalid = lambda: None


def test_active_universe_restores_from_json_state_without_emitting_change():
    state = StrategyState({"active_universe": ["ethusdt"]})
    applied: list[tuple[str, ...]] = []
    events: list[dict] = []

    def apply(symbols: tuple[str, ...]) -> bool:
        applied.append(symbols)
        return True

    universe = RuntimeUniverse(
        ["BTCUSDT", "ETHUSDT"],
        state=state,
        events=events,
        now=lambda: 123,
        apply_active=apply,
    )

    assert universe.candidates == ("BTCUSDT", "ETHUSDT")
    assert universe.active_symbols == ("ETHUSDT",)
    assert state["active_universe"] == ["ETHUSDT"]
    assert applied == [("ETHUSDT",)]
    assert events == []


def test_daily_scheduler_crosses_once_and_long_bars_do_not_miss_days():
    scheduler = RuntimeScheduler()
    calls: list[str] = []
    ctx = SimpleNamespace()
    scheduler.run_daily(lambda _ctx: calls.append("daily"), time="09:30")

    scheduler.advance(_ts(2024, 1, 1, 9), _ts(2024, 1, 1, 10), ctx)
    scheduler.advance(_ts(2024, 1, 1, 10), _ts(2024, 1, 1, 11), ctx)
    scheduler.advance(_ts(2024, 1, 1, 11), _ts(2024, 1, 4, 10), ctx)

    assert calls == ["daily", "daily", "daily", "daily"]


def test_scheduler_orders_same_occurrence_by_registration_order():
    scheduler = RuntimeScheduler()
    calls: list[str] = []
    scheduler.run_daily(lambda _ctx: calls.append("first"), time="09:30")
    scheduler.run_daily(lambda _ctx: calls.append("second"), time="09:30")

    scheduler.advance(_ts(2024, 1, 1, 9), _ts(2024, 1, 1, 10), object())

    assert calls == ["first", "second"]


def test_weekly_and_monthly_schedules_use_utc_calendar():
    scheduler = RuntimeScheduler()
    calls: list[str] = []
    scheduler.run_weekly(lambda _ctx: calls.append("weekly"), weekday=1, time="01:00")
    scheduler.run_monthly(lambda _ctx: calls.append("monthly"), monthday=1, time="01:00")

    scheduler.advance(_ts(2023, 12, 31), _ts(2024, 1, 2), object())

    assert calls == ["weekly", "monthly"]


def test_monthly_day_31_clamps_to_the_last_day_of_short_months():
    scheduler = RuntimeScheduler()
    calls: list[str] = []
    scheduler.run_monthly(lambda _ctx: calls.append("monthly"), monthday=31)

    scheduler.advance(_ts(2024, 2, 27), _ts(2024, 3, 1), object())

    assert calls == ["monthly"]

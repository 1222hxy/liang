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


def test_strategy_state_snapshot_is_detached_and_restore_is_in_place():
    state = StrategyState({"nested": {"values": [1, 2]}, "count": 3})
    snapshot = state.snapshot()
    state["nested"]["values"].append(4)

    assert snapshot == {"count": 3, "nested": {"values": [1, 2]}}

    identity = id(state)
    state.restore(snapshot)
    assert id(state) == identity
    assert dict(state) == snapshot


def test_strategy_state_snapshot_rejects_post_assignment_json_corruption():
    state = StrategyState({"values": []})
    state["values"].append(float("nan"))

    with pytest.raises(
        TypeError,
        match="ctx.state snapshot must be JSON serializable",
    ):
        state.snapshot()

    with pytest.raises(TypeError, match="ctx.state restore expects a JSON object"):
        state.restore([1, 2])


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


@pytest.mark.parametrize(
    ("policy", "expected_calls", "expected_action"),
    [
        ("skip", [], "skipped"),
        ("fire_once", ["daily"], "fired-once"),
    ],
)
def test_daily_scheduler_misfire_policy_is_deterministic_over_data_gap(
    policy,
    expected_calls,
    expected_action,
):
    scheduler = RuntimeScheduler()
    calls: list[str] = []
    ctx = SimpleNamespace(runtime_events=[])
    scheduler.run_daily(
        lambda _ctx: calls.append("daily"),
        time="09:30",
        misfire=policy,
    )

    scheduler.advance(_ts(2024, 1, 1, 9), _ts(2024, 1, 4, 10), ctx)

    assert calls == expected_calls
    assert ctx.runtime_events == [{
        "eventType": "MISFIRE",
        "time": _ts(2024, 1, 4, 10),
        "scheduleKind": "daily",
        "policy": policy,
        "action": expected_action,
        "missedCount": 4,
        "firstScheduledTime": _ts(2024, 1, 1, 9, 30),
        "lastScheduledTime": _ts(2024, 1, 4, 9, 30),
    }]


def test_scheduler_checkpoint_restores_occurrence_cursor_after_reregistration():
    first = RuntimeScheduler()
    first_calls: list[int] = []
    first.run_daily(
        lambda _ctx: first_calls.append(1),
        time="09:30",
        misfire="fire_once",
    )
    first.advance(_ts(2024, 1, 1, 9), _ts(2024, 1, 1, 10), object())
    snapshot = first.snapshot()

    resumed = RuntimeScheduler()
    resumed_calls: list[int] = []
    resumed.run_daily(
        lambda _ctx: resumed_calls.append(1),
        time="09:30",
        misfire="fire_once",
    )
    resumed.restore(snapshot)
    resumed.advance(_ts(2024, 1, 1, 10), _ts(2024, 1, 2, 10), object())

    assert first_calls == [1]
    assert resumed_calls == [1]


def test_scheduler_rejects_invalid_misfire_policy():
    scheduler = RuntimeScheduler()
    with pytest.raises(ValueError, match="misfire must be 'skip' or 'fire_once'"):
        scheduler.run_daily(lambda _ctx: None, time="09:30", misfire="catch_up")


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

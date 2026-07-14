from __future__ import annotations

import json

import pytest

from liang.backtest.binance_data import (
    MarkPriceDataUnavailableError,
    fetch_leverage_brackets,
    fetch_mark_price_klines,
)
from liang.backtest.engine.broker import CostModel, ExchangeRules, Fill
from liang.backtest.engine.futures import FuturesEngineConfig, run_futures_backtest
from liang.backtest.engine.futures.position import FuturesAccount
from liang.backtest.engine.futures.risk import BUILTIN_LEVERAGE_BRACKETS, normalize_brackets
from liang.backtest.engine.runtime import run_runtime_backtest
from liang.backtest.engine.runtime.types import OrderIntent
from liang.backtest.engine.strategy import Strategy, StrategyContext, TargetPosition


def _bars(low: float = 99.0) -> list[dict]:
    return [
        {
            "time": index * 3600,
            "open": 100.0,
            "high": 101.0,
            "low": low,
            "close": 100.0,
            "volume": 1_000_000.0,
            "interval": "1h",
        }
        for index in range(3)
    ]


def _marks(low: float) -> list[dict]:
    return [
        {"time": 0, "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0},
        {"time": 3600, "open": 100.0, "high": 101.0, "low": low, "close": 99.0},
        {"time": 7200, "open": 99.0, "high": 100.0, "low": 98.0, "close": 99.0},
    ]


def _config(leverage: float, mark_low: float = 95.0) -> FuturesEngineConfig:
    return FuturesEngineConfig(
        initial_capital=10_000.0,
        rules=ExchangeRules(0.0001, 0.00001, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
        leverage=leverage,
        max_position_fraction=leverage,
        max_total_exposure=leverage,
        maintenance_brackets=BUILTIN_LEVERAGE_BRACKETS["BTCUSDT"],
        bracket_metadata={"source": "builtin"},
        mark_price_bars=_marks(mark_low),
        mark_price_metadata={"source": "test-mark", "fallback": False},
        liquidation_insurance_fee=0.005,
    )


class _LeveragedLong(Strategy):
    market = "futures"

    def prepare(self, bars):
        return None

    def decide(self, ctx: StrategyContext) -> TargetPosition:
        return TargetPosition(
            target_fraction=float(self.params["leverage"]),
            stop_pct=self.params.get("stop_pct"),
        )


def test_20x_liquidates_after_five_percent_adverse_move_and_equity_stays_nonnegative():
    result = run_futures_backtest(
        _bars(), _LeveragedLong({"leverage": 20.0}), _config(20.0)
    )

    assert result.futures["liquidationCount"] == 1
    assert result.final_capital >= 0.0
    assert result.events[0]["eventType"] == "LIQUIDATION"
    assert result.trades[0]["liquidation"] is True
    assert result.markers[1]["action"] == "liquidation"


def test_3x_same_move_does_not_liquidate():
    result = run_futures_backtest(
        _bars(), _LeveragedLong({"leverage": 3.0}), _config(3.0)
    )

    assert result.futures["liquidationCount"] == 0
    assert all(event["eventType"] != "LIQUIDATION" for event in result.events)


def test_liquidation_has_priority_over_stop_loss():
    result = run_futures_backtest(
        _bars(),
        _LeveragedLong({"leverage": 20.0, "stop_pct": 0.03}),
        _config(20.0),
    )

    assert result.trades[0]["exitReason"] == "liquidation"


def _fill(price: float, quantity: float) -> Fill:
    return Fill(
        side="BUY",
        signal_price=price,
        fill_price=price,
        requested_quantity=quantity,
        quantity=quantity,
        notional=price * quantity,
        fee=0.0,
        slippage_cost=0.0,
        precision_loss=0.0,
        is_maker=False,
    )


def test_maintenance_margin_moves_to_next_bracket_tier():
    account = FuturesAccount(
        initial_capital=100_000.0,
        leverage=20.0,
        maintenance_brackets=BUILTIN_LEVERAGE_BRACKETS["BTCUSDT"],
    )
    account.open(
        _fill(100.0, 400.0), side_sign=1, time=0, index=0, reason="test",
        leverage=20.0, mark_price=100.0, stop=None, take=None, trail=None,
    )
    assert account.maint_margin(100.0) == 160.0

    account.add_to_position(
        _fill(100.0, 200.0), side_sign=1, time=1, index=1,
        leverage=20.0, mark_price=100.0,
    )
    assert account.maint_margin(100.0) == 250.0


def test_mark_price_not_last_price_drives_liquidation():
    bars = _bars()
    assert bars[1]["low"] == 99.0
    result = run_futures_backtest(
        bars, _LeveragedLong({"leverage": 20.0}), _config(20.0, mark_low=95.0)
    )
    assert result.futures["liquidationCount"] == 1


def _fallback_config(leverage: float) -> FuturesEngineConfig:
    config = _config(leverage)
    config.mark_price_bars = []
    config.mark_price_metadata = {
        "source": "ordinary-ohlc-fallback",
        "fallback": True,
    }
    return config


def test_ordinary_ohlc_fallback_detects_intrabar_liquidation():
    bars = _bars()
    bars[1].update({"open": 100.0, "high": 101.0, "low": 95.0, "close": 100.0})

    result = run_futures_backtest(
        bars, _LeveragedLong({"leverage": 20.0}), _fallback_config(20.0),
    )

    assert result.futures["liquidationCount"] == 1
    assert result.futures["markPriceFallbackBarCount"] == len(bars)
    assert result.futures["markPriceFallbackRatio"] == 1.0


class _OpenThenFlatten(Strategy):
    market = "futures"

    def prepare(self, bars):
        return None

    def decide(self, ctx: StrategyContext) -> TargetPosition:
        return TargetPosition(
            target_fraction=20.0 if ctx.index == 0 else 0.0,
            reason="target-flat" if ctx.index > 0 else "open",
        )


def test_ordinary_ohlc_fallback_does_not_use_current_close_as_open():
    bars = _bars()
    bars[2].update({"open": 100.0, "high": 101.0, "low": 99.0, "close": 94.0})

    result = run_futures_backtest(
        bars, _OpenThenFlatten({}), _fallback_config(20.0),
    )

    assert result.futures["liquidationCount"] == 0
    assert result.trades[0]["exitReason"] == "target-flat"
    assert result.trades[0]["exitPrice"] == 100.0


def test_partial_mark_data_reports_fallback_bar_ratio():
    config = _config(3.0)
    config.mark_price_bars = [_marks(95.0)[0], _marks(95.0)[2]]
    result = run_futures_backtest(
        _bars(), _LeveragedLong({"leverage": 3.0}), config,
    )

    assert result.futures["markPriceFallback"] is True
    assert result.futures["markPriceBarCount"] == 3
    assert result.futures["markPriceFallbackBarCount"] == 1
    assert result.futures["markPriceFallbackRatio"] == pytest.approx(1 / 3)


def test_liquidation_price_matches_demo_formula_fixture_within_one_percent():
    account = FuturesAccount(
        initial_capital=10_000.0,
        leverage=20.0,
        maintenance_brackets=BUILTIN_LEVERAGE_BRACKETS["BTCUSDT"],
    )
    account.open(
        _fill(100.0, 2_000.0), side_sign=1, time=0, index=0, reason="fixture",
        leverage=20.0, mark_price=100.0, stop=None, take=None, trail=None,
    )
    demo_fixture = 95.4522613065
    assert account.liquidation_price() == pytest.approx(demo_fixture, rel=0.01)


class _RuntimeLong:
    params: dict = {}

    def prepare(self, bars):
        return None

    def on_bar(self, ctx):
        if ctx.index == 0:
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol, side="BUY", type="MARKET", quantity=2_000.0,
            ))


def test_runtime_runner_uses_same_liquidation_model():
    result = run_runtime_backtest(
        _bars(), _RuntimeLong(), _config(20.0), symbol="BTCUSDT"
    ).result
    assert result.futures["liquidationCount"] == 1
    assert result.events[0]["eventType"] == "LIQUIDATION"


class _RuntimeIntrabarStopEntry:
    params: dict = {}

    def prepare(self, bars):
        return None

    def on_bar(self, ctx):
        if ctx.index == 0:
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol,
                side="BUY",
                type="STOP_MARKET",
                quantity=1_800.0,
                trigger_price=110.0,
            ))


def test_intrabar_stop_entry_is_not_liquidated_by_a_pre_entry_low():
    bars = [
        {"time": 0, "open": 100.0, "high": 100.0, "low": 100.0,
         "close": 100.0, "volume": 1_000_000.0, "interval": "1h"},
        {"time": 3600, "open": 100.0, "high": 111.0, "low": 50.0,
         "close": 105.0, "volume": 1_000_000.0, "interval": "1h"},
        {"time": 7200, "open": 110.0, "high": 111.0, "low": 109.0,
         "close": 110.0, "volume": 1_000_000.0, "interval": "1h"},
    ]

    result = run_runtime_backtest(
        bars,
        _RuntimeIntrabarStopEntry(),
        _fallback_config(20.0),
        symbol="BTCUSDT",
    ).result

    assert result.futures["liquidationCount"] == 0
    assert result.trades[0]["entryPrice"] == 110.0
    assert result.trades[0]["exitPrice"] == 110.0


class _RuntimeOpenThenCloseAtNextOpen:
    params: dict = {}

    def prepare(self, bars):
        return None

    def on_bar(self, ctx):
        if ctx.index == 0:
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol, side="BUY", type="MARKET", quantity=1_800.0,
            ))
        elif ctx.index == 1:
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol, side="SELL", type="MARKET", quantity=1_800.0,
                reduce_only=True,
            ))


def test_open_phase_close_precedes_later_intrabar_liquidation_price():
    bars = [
        {"time": 0, "open": 100.0, "high": 100.0, "low": 100.0,
         "close": 100.0, "volume": 1_000_000.0, "interval": "1h"},
        {"time": 3600, "open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.0, "volume": 1_000_000.0, "interval": "1h"},
        {"time": 7200, "open": 100.0, "high": 101.0, "low": 50.0,
         "close": 100.0, "volume": 1_000_000.0, "interval": "1h"},
    ]

    result = run_runtime_backtest(
        bars,
        _RuntimeOpenThenCloseAtNextOpen(),
        _fallback_config(20.0),
        symbol="BTCUSDT",
    ).result

    assert result.futures["liquidationCount"] == 0
    assert result.trades[0]["exitPrice"] == 100.0
    assert result.trades[0]["liquidation"] is False


def test_bar_margin_policies_require_real_brackets_without_rejecting_isolated():
    config = _fallback_config(20.0)
    config.maintenance_brackets = []
    bars = _bars()
    bars[1]["low"] = 90.0

    result = run_futures_backtest(
        bars, _LeveragedLong({"leverage": 20.0}), config,
    )

    assert result.futures["marginMode"] == "cross"
    assert result.futures["liquidationModelled"] is False
    assert result.futures["liquidationCount"] == 0

    config.margin_mode = "isolated"
    isolated = run_futures_backtest(
        bars,
        _LeveragedLong({"leverage": 20.0}),
        config,
    )
    assert isolated.futures["marginMode"] == "isolated"
    assert isolated.futures["liquidationModelled"] is False
    assert isolated.futures["liquidationCount"] == 0


def test_invalid_or_gapped_maintenance_brackets_are_rejected():
    with pytest.raises(ValueError, match="less than 1"):
        normalize_brackets([{
            "notionalFloor": 0,
            "notionalCap": 100,
            "maintMarginRatio": 1,
        }])
    with pytest.raises(ValueError, match="contiguous"):
        normalize_brackets([
            {"notionalFloor": 0, "notionalCap": 100, "maintMarginRatio": 0.01},
            {"notionalFloor": 200, "notionalCap": 300, "maintMarginRatio": 0.02},
        ])


def test_legacy_maintenance_bracket_without_leverage_cap_stays_uncapped():
    brackets = normalize_brackets([{
        "notionalFloor": 0,
        "notionalCap": float("inf"),
        "maintMarginRatio": 0.01,
    }])
    account = FuturesAccount(
        initial_capital=10_000.0,
        leverage=20.0,
        maintenance_brackets=brackets,
    )

    account.open(
        _fill(100.0, 2_000.0),
        side_sign=1,
        time=0,
        index=0,
        reason="legacy-bracket",
        leverage=20.0,
        mark_price=100.0,
        stop=None,
        take=None,
        trail=None,
    )

    assert account.position is not None
    assert account.max_initial_leverage(200_000.0) is None


def test_funding_is_recorded_before_liquidation_at_the_same_bar_open():
    config = _config(20.0, mark_low=95.0)
    config.funding_enabled = True
    config.funding_metadata = {"settlementIntervalHours": 8}
    config.funding_rates = [{
        "fundingTime": 3600,
        "fundingRate": 0.001,
        "markPrice": 100.0,
    }]

    result = run_futures_backtest(
        _bars(), _LeveragedLong({"leverage": 20.0}), config,
    )

    assert [event["eventType"] for event in result.events] == [
        "FUNDING", "LIQUIDATION",
    ]


class _MarkGateway:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    async def mark_price_klines(self, **kwargs):
        self.calls.append(kwargs)
        return [
            row for row in self.rows
            if kwargs["start_time"] <= row[0] <= kwargs["end_time"]
        ][: kwargs["limit"]]


def _mark_row(time_ms: int, price: float) -> list:
    return [time_ms, str(price), str(price + 1), str(price - 1), str(price), "0", time_ms + 299_999]


def test_mark_price_cache_updates_only_the_tail(tmp_path):
    gateway = _MarkGateway([_mark_row(0, 100.0), _mark_row(300_000, 101.0)])
    first = fetch_mark_price_klines(
        "BTCUSDT", "5m", 0, 300, output_dir=tmp_path, gateway=gateway,
    )
    assert [bar["time"] for bar in first["bars"]] == [0, 300]

    gateway.rows.append(_mark_row(600_000, 102.0))
    second = fetch_mark_price_klines(
        "BTCUSDT", "5m", 0, 600, output_dir=tmp_path, gateway=gateway,
    )
    assert gateway.calls[-1]["start_time"] == 300_001
    assert [bar["time"] for bar in second["bars"]] == [0, 300, 600]


def test_disjoint_mark_requests_do_not_claim_the_gap(tmp_path):
    june = 150 * 24 * 60 * 60 * 1000
    gateway = _MarkGateway([
        _mark_row(0, 100.0),
        _mark_row(300_000, 101.0),
        _mark_row(june, 110.0),
        _mark_row(june + 300_000, 111.0),
    ])
    fetch_mark_price_klines(
        "BTCUSDT", "5m", 0, 300, output_dir=tmp_path, gateway=gateway,
    )
    fetch_mark_price_klines(
        "BTCUSDT", "5m", june, june + 300_000,
        output_dir=tmp_path, gateway=gateway,
    )

    cached = json.loads(
        (tmp_path / "BTCUSDT-5m.json").read_text(encoding="utf-8")
    )
    assert cached["metadata"]["coverageRanges"] == [
        [0, 300_000],
        [june, june + 300_000],
    ]

    gateway.rows = []
    march = 60 * 24 * 60 * 60 * 1000
    with pytest.raises(MarkPriceDataUnavailableError, match="No mark-price bars returned"):
        fetch_mark_price_klines(
            "BTCUSDT", "5m", march, march + 300,
            output_dir=tmp_path, gateway=gateway,
        )


def test_empty_mark_tail_does_not_advance_cache_coverage(tmp_path):
    gateway = _MarkGateway([_mark_row(0, 100.0), _mark_row(300_000, 101.0)])
    fetch_mark_price_klines(
        "BTCUSDT", "5m", 0, 300, output_dir=tmp_path, gateway=gateway,
    )
    gateway.rows = []

    with pytest.raises(MarkPriceDataUnavailableError, match="No mark-price bars returned"):
        fetch_mark_price_klines(
            "BTCUSDT", "5m", 0, 600, output_dir=tmp_path, gateway=gateway,
        )

    cached = json.loads(
        (tmp_path / "BTCUSDT-5m.json").read_text(encoding="utf-8")
    )
    assert cached["metadata"]["coverageRanges"] == [[0, 300_000]]


def test_mark_cache_rejects_missing_bar_inside_returned_range(tmp_path):
    gateway = _MarkGateway([_mark_row(0, 100.0), _mark_row(600_000, 102.0)])

    with pytest.raises(MarkPriceDataUnavailableError, match="not continuous"):
        fetch_mark_price_klines(
            "BTCUSDT", "5m", 0, 600, output_dir=tmp_path, gateway=gateway,
        )

    assert not (tmp_path / "BTCUSDT-5m.json").exists()


class _BracketAdapter:
    def __init__(self, error: Exception | None = None):
        self.error = error

    def leverage_brackets(self, *, symbol):
        if self.error:
            raise self.error
        return [{
            "symbol": symbol,
            "brackets": [{
                "bracket": 1,
                "initialLeverage": 50,
                "notionalFloor": 0,
                "notionalCap": 1_000_000,
                "maintMarginRatio": 0.01,
                "cum": 0,
            }],
        }]


def test_bracket_snapshot_and_builtin_fallback_record_the_source(tmp_path):
    venue = fetch_leverage_brackets(
        "BTCUSDT", output_dir=tmp_path / "venue", adapter=_BracketAdapter(),
    )
    builtin = fetch_leverage_brackets(
        "ETHUSDT", output_dir=tmp_path / "builtin",
        adapter=_BracketAdapter(OSError("no demo credentials")),
    )
    assert venue["metadata"]["source"] == "venue-snapshot"
    assert venue["brackets"][0]["maintMarginRatio"] == 0.01
    assert builtin["metadata"]["source"] == "builtin"

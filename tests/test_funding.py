from __future__ import annotations

import json

import pytest

from liang.backtest.binance_data import (
    FUNDING_PAGE_LIMIT,
    FundingDataUnavailableError,
    fetch_funding_rates,
)
from liang.backtest.engine.broker import CostModel, ExchangeRules, Fill
from liang.backtest.engine.futures import FuturesEngineConfig, run_futures_backtest
from liang.backtest.engine.futures.funding import FundingSchedule, settle_funding_points
from liang.backtest.engine.futures.position import FuturesAccount
from liang.backtest.engine.runtime import run_runtime_backtest
from liang.backtest.engine.runtime.types import OrderIntent
from liang.backtest.engine.strategy import (
    Strategy,
    StrategyContext,
    TargetPosition,
    register_strategy,
)


def _fill(side: str, price: float, qty: float) -> Fill:
    return Fill(
        side=side,
        signal_price=price,
        fill_price=price,
        requested_quantity=qty,
        quantity=qty,
        notional=price * qty,
        fee=0.0,
        slippage_cost=0.0,
        precision_loss=0.0,
        is_maker=False,
    )


def _account(side: int) -> FuturesAccount:
    account = FuturesAccount(
        initial_capital=10_000,
        leverage=1,
        max_position_fraction=1,
        max_total_exposure=1,
    )
    account.open(
        _fill("BUY" if side > 0 else "SELL", 100.0, 10.0),
        side_sign=side,
        time=0,
        index=0,
        reason="test",
        leverage=1,
        mark_price=100.0,
        stop=None,
        take=None,
        trail=None,
    )
    return account


@pytest.mark.parametrize(
    ("side", "rate", "expected"),
    [
        (1, 0.01, -10.0),
        (-1, 0.01, 10.0),
        (1, -0.01, 10.0),
        (-1, -0.01, -10.0),
    ],
)
def test_account_settles_funding_with_signed_position(side, rate, expected):
    account = _account(side)
    event = account.settle_funding(rate, 100.0, 123)

    assert event is not None
    assert event["eventType"] == "FUNDING"
    assert event["walletDelta"] == expected
    assert account.total_funding == expected
    assert account.wallet_balance == 10_000 + expected
    assert account.position is not None
    assert account.position.funding_paid == expected


def _bars(*, count: int, step: int = 3600, start: int = 0) -> list[dict]:
    return [
        {
            "time": start + index * step,
            "open": 100.0,
            "high": 100.0,
            "low": 100.0,
            "close": 100.0,
            "volume": 1_000_000.0,
            "interval": "1h",
        }
        for index in range(count)
    ]


class _Targets(Strategy):
    id = "funding-targets"
    market = "futures"

    def prepare(self, bars):
        return None

    def decide(self, ctx: StrategyContext) -> TargetPosition:
        targets = self.params.get("targets", {})
        return TargetPosition(target_fraction=targets.get(ctx.index, self.params["default"]))


def _config(rates, *, metadata=None) -> FuturesEngineConfig:
    return FuturesEngineConfig(
        initial_capital=10_000,
        rules=ExchangeRules(0.0001, 0.00001, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
        leverage=1,
        max_position_fraction=1,
        max_total_exposure=1,
        funding_enabled=True,
        funding_rates=rates,
        funding_metadata=metadata or {"settlementIntervalHours": 8},
    )


def test_flattening_at_funding_open_is_not_charged():
    bars = _bars(count=4, step=8 * 3600)
    strategy = _Targets({"targets": {0: 0.5, 1: 0.0}, "default": 0.0})
    result = run_futures_backtest(
        bars,
        strategy,
        _config([{"fundingTime": bars[2]["time"], "fundingRate": 0.01}]),
    )

    assert result.futures["totalFunding"] == 0.0
    assert result.events == []


def test_long_bar_crosses_and_settles_two_funding_points():
    bars = _bars(count=3, step=24 * 3600)
    rates = [
        {"fundingTime": 32 * 3600, "fundingRate": 0.001},
        {"fundingTime": 40 * 3600, "fundingRate": 0.002},
    ]
    result = run_futures_backtest(
        bars,
        _Targets({"default": 0.5}),
        _config(rates),
    )
    disabled_config = _config(rates)
    disabled_config.funding_enabled = False
    disabled = run_futures_backtest(
        bars,
        _Targets({"default": 0.5}),
        disabled_config,
    )

    assert len(result.events) == 2
    assert result.futures["totalFunding"] == -15.0
    assert result.trades[0]["fundingPaid"] == -15.0
    assert result.final_capital == 9_985.0
    assert disabled.final_capital - result.final_capital == 15.0


class _RuntimeHold:
    params: dict = {}

    def __init__(self) -> None:
        self.seen_rates: list[float] = []

    def prepare(self, bars) -> None:
        return None

    def on_bar(self, ctx) -> None:
        self.seen_rates.append(ctx.data.funding_rate())
        if ctx.index == 0:
            ctx.orders.place(
                OrderIntent(
                    symbol=ctx.symbol,
                    side="BUY",
                    type="MARKET",
                    quantity=10.0,
                )
            )


def test_runtime_uses_same_settlement_and_exposes_current_rate():
    bars = _bars(count=4)
    strategy = _RuntimeHold()
    result = run_runtime_backtest(
        bars,
        strategy,
        _config([{"fundingTime": bars[2]["time"], "fundingRate": 0.01}]),
        symbol="BTCUSDT",
    ).result

    assert result.futures["totalFunding"] == -10.0
    assert result.events[0]["eventType"] == "FUNDING"
    assert strategy.seen_rates == [0.0, 0.0, 0.01]


class _RuntimeStopAtFundingOpen:
    params: dict = {}

    def prepare(self, bars) -> None:
        return None

    def on_bar(self, ctx) -> None:
        if ctx.index == 0:
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol,
                side="BUY",
                type="STOP_MARKET",
                quantity=10.0,
                trigger_price=110.0,
            ))


def test_funding_open_does_not_charge_position_triggered_later_in_bar():
    bars = _bars(count=3)
    bars[1].update({"high": 111.0, "close": 110.0})
    bars[2].update({"open": 110.0, "high": 110.0, "low": 110.0, "close": 110.0})
    strategy = _RuntimeStopAtFundingOpen()

    result = run_runtime_backtest(
        bars,
        strategy,
        _config([{"fundingTime": bars[1]["time"], "fundingRate": 0.01}]),
        symbol="BTCUSDT",
    ).result

    assert result.futures["totalFunding"] == 0.0
    assert all(event["eventType"] != "FUNDING" for event in result.events)
    assert result.trades[0]["entryPrice"] == 110.0


def test_report_exposes_real_total_and_funding_event_stream():
    from liang.backtest.analysis import build_analysis_report

    register_strategy(_Targets.id, lambda params: _Targets(params))
    bars = _bars(count=12)
    funding_data = {
        "metadata": {"settlementIntervalHours": 8},
        "rates": [{"fundingTime": bars[2]["time"], "fundingRate": 0.01}],
    }
    report = build_analysis_report(
        bars=bars,
        strategy={
            "id": _Targets.id,
            "name": "Funding test",
            "description": "Always long",
            "parameterSetId": "test",
            "parameterLabel": "Test",
            "market": "futures",
            "parameters": {
                "default": 0.5,
                "feeRate": 0.0,
                "slippageRate": 0.0,
            },
        },
        symbol="BTCUSDT",
        interval="1h",
        initial_capital=10_000,
        data_files=[],
        source_mode="mock",
        funding_data=funding_data,
    )

    assert report["summary"]["totalFunding"] == -50.0
    assert report["costAudit"]["totalFunding"] == -50.0
    assert report["configSnapshot"]["futures"]["fundingModelled"] is True
    assert report["events"][0]["eventType"] == "FUNDING"
    assert report["series"]["funding"][0]["value"] == -50.0


class _FakeFundingGateway:
    def __init__(self, rows=None, error: Exception | None = None) -> None:
        self.rows = list(rows or [])
        self.error = error
        self.info_calls = 0
        self.rate_calls: list[dict] = []

    async def funding_info(self):
        self.info_calls += 1
        return [{"symbol": "BTCUSDT", "fundingIntervalHours": 4}]

    async def funding_rate(self, **kwargs):
        self.rate_calls.append(kwargs)
        if self.error:
            raise self.error
        start = kwargs["start_time"]
        end = kwargs["end_time"]
        return [
            row for row in self.rows
            if start <= row["fundingTime"] <= end
        ][: kwargs["limit"]]


def test_fetch_funding_rates_pages_and_tail_updates_cache(tmp_path):
    rows = [
        {
            "fundingTime": 1_700_000_000_000 + index,
            "fundingRate": "0.0001",
            "markPrice": "60000",
        }
        for index in range(FUNDING_PAGE_LIMIT + 1)
    ]
    gateway = _FakeFundingGateway(rows)
    first = fetch_funding_rates(
        "btcusdt",
        rows[0]["fundingTime"],
        rows[-1]["fundingTime"],
        output_dir=tmp_path,
        gateway=gateway,
    )

    assert len(first["rates"]) == FUNDING_PAGE_LIMIT + 1
    assert first["metadata"]["settlementIntervalHours"] == 4
    assert gateway.info_calls == 1
    assert len(gateway.rate_calls) == 2

    tail_time = rows[-1]["fundingTime"] + 10
    gateway.rows.append({
        "fundingTime": tail_time,
        "fundingRate": "0.0002",
        "markPrice": "61000",
    })
    second = fetch_funding_rates(
        "BTCUSDT",
        rows[0]["fundingTime"],
        tail_time,
        output_dir=tmp_path,
        gateway=gateway,
    )

    assert gateway.info_calls == 1
    assert gateway.rate_calls[-1]["start_time"] == rows[-1]["fundingTime"] + 1
    assert second["rates"][-1]["fundingTime"] == tail_time
    cached = json.loads((tmp_path / "BTCUSDT.json").read_text(encoding="utf-8"))
    assert cached["metadata"]["coverageEndTime"] == tail_time


def test_fetch_funding_rates_without_cache_or_network_fails_loudly(tmp_path):
    gateway = _FakeFundingGateway(error=OSError("offline"))
    with pytest.raises(FundingDataUnavailableError, match="no complete cache"):
        fetch_funding_rates(
            "BTCUSDT",
            1_700_000_000,
            1_700_028_800,
            output_dir=tmp_path,
            gateway=gateway,
        )


def test_missing_funding_mark_price_stays_missing_and_uses_settlement_fallback(tmp_path):
    funding_time = 1_700_000_000_000
    gateway = _FakeFundingGateway([{
        "fundingTime": funding_time,
        "fundingRate": "0.01",
        "markPrice": "",
    }])

    loaded = fetch_funding_rates(
        "BTCUSDT",
        funding_time,
        funding_time,
        output_dir=tmp_path,
        gateway=gateway,
    )

    assert loaded["rates"][0]["markPrice"] is None
    cached = json.loads((tmp_path / "BTCUSDT.json").read_text(encoding="utf-8"))
    assert cached["rates"][0]["markPrice"] is None

    account = _account(1)
    schedule = FundingSchedule(loaded["rates"], enabled=True, metadata=loaded["metadata"])
    settle_funding_points(account, schedule.points, mark_price=100.0)
    assert account.total_funding == -10.0


def test_disjoint_funding_requests_do_not_claim_the_gap(tmp_path):
    step = 4 * 60 * 60 * 1000
    january = 1_700_000_000_000
    june = january + 150 * 24 * 60 * 60 * 1000
    gateway = _FakeFundingGateway([
        {"fundingTime": january, "fundingRate": "0.0001", "markPrice": "100"},
        {"fundingTime": january + step, "fundingRate": "0.0001", "markPrice": "100"},
        {"fundingTime": june, "fundingRate": "0.0002", "markPrice": "110"},
        {"fundingTime": june + step, "fundingRate": "0.0002", "markPrice": "110"},
    ])

    fetch_funding_rates(
        "BTCUSDT", january, january + step, output_dir=tmp_path, gateway=gateway,
    )
    fetch_funding_rates(
        "BTCUSDT", june, june + step, output_dir=tmp_path, gateway=gateway,
    )

    cached = json.loads((tmp_path / "BTCUSDT.json").read_text(encoding="utf-8"))
    assert cached["metadata"]["coverageRanges"] == [
        [january, january + step],
        [june, june + step],
    ]

    gateway.error = OSError("offline")
    march = january + 60 * 24 * 60 * 60 * 1000
    with pytest.raises(FundingDataUnavailableError, match="no complete cache"):
        fetch_funding_rates(
            "BTCUSDT", march, march + step, output_dir=tmp_path, gateway=gateway,
        )


def test_empty_funding_tail_does_not_advance_cache_coverage(tmp_path):
    start = 1_700_000_000_000
    step = 8 * 60 * 60 * 1000
    gateway = _FakeFundingGateway([
        {"fundingTime": start, "fundingRate": "0.0001", "markPrice": "100"},
    ])
    fetch_funding_rates(
        "BTCUSDT", start, start, output_dir=tmp_path, gateway=gateway,
    )

    with pytest.raises(FundingDataUnavailableError, match="No funding rates returned"):
        fetch_funding_rates(
            "BTCUSDT", start, start + step, output_dir=tmp_path, gateway=gateway,
        )

    cached = json.loads((tmp_path / "BTCUSDT.json").read_text(encoding="utf-8"))
    assert cached["metadata"]["coverageRanges"] == [[start, start]]


def test_funding_cache_rejects_missing_settlement_inside_returned_range(tmp_path):
    start = 1_700_000_000_000
    step = 4 * 60 * 60 * 1000
    gateway = _FakeFundingGateway([
        {"fundingTime": start, "fundingRate": "0.0001", "markPrice": "100"},
        {"fundingTime": start + 2 * step, "fundingRate": "0.0001", "markPrice": "100"},
    ])

    with pytest.raises(FundingDataUnavailableError, match="settlement gap"):
        fetch_funding_rates(
            "BTCUSDT", start, start + 2 * step,
            output_dir=tmp_path, gateway=gateway,
        )

    assert not (tmp_path / "BTCUSDT.json").exists()


def test_enabled_funding_without_data_is_rejected():
    with pytest.raises(ValueError, match="Funding is enabled"):
        run_futures_backtest(
            _bars(count=2),
            _Targets({"default": 0.0}),
            FuturesEngineConfig(funding_enabled=True),
        )

import pytest

from liang.backtest.engine.broker import Fill
from liang.backtest.engine.futures.position import FuturesAccount
from liang.backtest.engine.runtime.providers import PositionProvider


def _fill(side: str, price: float, quantity: float) -> Fill:
    return Fill(
        side=side, signal_price=price, fill_price=price,
        requested_quantity=quantity, quantity=quantity,
        notional=price * quantity, fee=0.0, slippage_cost=0.0,
        precision_loss=0.0, is_maker=False,
    )


def _open(account: FuturesAccount, symbol: str, quantity: float, price: float) -> None:
    account.open(
        _fill("BUY" if quantity > 0 else "SELL", price, abs(quantity)),
        side_sign=1 if quantity > 0 else -1, time=0, index=0,
        reason="test", leverage=1.0, mark_price=price,
        stop=None, take=None, trail=None, symbol=symbol,
    )


def test_cross_margin_equity_sums_long_and_short_unrealized_pnl():
    account = FuturesAccount(1_000.0)
    _open(account, "BTCUSDT", 1.0, 100.0)
    _open(account, "ETHUSDT", -2.0, 50.0)

    marks = {"BTCUSDT": 110.0, "ETHUSDT": 45.0}
    assert account.equity(marks) == pytest.approx(1_020.0)
    assert account.exposure(marks) == pytest.approx(200.0 / 1_020.0)

    provider = PositionProvider(account, ["ETHUSDT", "BTCUSDT"])
    provider._advance(marks, 3600)
    assert [position.symbol for position in provider.list()] == ["BTCUSDT", "ETHUSDT"]
    assert provider.get("ETHUSDT").qty == -2.0
    assert provider.net_exposure() == pytest.approx(20.0)


def test_funding_settles_each_symbol_against_its_own_mark():
    account = FuturesAccount(1_000.0)
    _open(account, "BTCUSDT", 1.0, 100.0)
    _open(account, "ETHUSDT", -2.0, 50.0)

    btc = account.settle_funding(0.01, 110.0, 3600, symbol="BTCUSDT")
    eth = account.settle_funding(0.02, 45.0, 3600, symbol="ETHUSDT")

    assert btc["walletDelta"] == pytest.approx(-1.1)
    assert eth["walletDelta"] == pytest.approx(1.8)
    assert account.wallet_balance == pytest.approx(1_000.7)
    assert [event["symbol"] for event in account.funding_events] == [
        "BTCUSDT", "ETHUSDT"
    ]


def test_cross_margin_failure_liquidates_every_position_in_symbol_order():
    account = FuturesAccount(100.0)
    _open(account, "ETHUSDT", -1.0, 50.0)
    _open(account, "BTCUSDT", 2.0, 100.0)

    events = account.liquidate_all(
        {"BTCUSDT": 1.0, "ETHUSDT": 50.0}, time=3600, index=1,
        taker_fee_rate=0.0, insurance_fee_rate=0.0,
    )

    assert [event["symbol"] for event in events] == ["BTCUSDT", "ETHUSDT"]
    assert account.positions == {}
    assert account.liquidation_count == 2

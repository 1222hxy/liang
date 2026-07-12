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


def test_position_liquidation_price_uses_other_cross_margin_positions():
    brackets = [{
        "bracket": 1,
        "initialLeverage": 10,
        "notionalFloor": 0.0,
        "notionalCap": float("inf"),
        "maintMarginRatio": 0.1,
        "cum": 0.0,
    }]
    account = FuturesAccount(
        1_000.0,
        multi_symbol_mode=True,
        maintenance_brackets=[],
    )
    account.set_maintenance_brackets("BTCUSDT", brackets)
    account.set_maintenance_brackets("ETHUSDT", brackets)
    _open(account, "BTCUSDT", 1.0, 100.0)
    _open(account, "ETHUSDT", 10.0, 100.0)
    marks = {"BTCUSDT": 100.0, "ETHUSDT": 10.0}

    provider = PositionProvider(account, ["BTCUSDT", "ETHUSDT"])
    provider._advance(marks, 3600)
    liquidation_price = provider.get("BTCUSDT").liquidation_price

    assert liquidation_price == pytest.approx(100.0 / 9.0)
    trigger_marks = {**marks, "BTCUSDT": liquidation_price}
    assert account.margin_balance(trigger_marks) == pytest.approx(
        account.maint_margin(trigger_marks)
    )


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


def _renamed_liquidation_balance(loss_symbol: str) -> tuple[float, float]:
    account = FuturesAccount(89.0, multi_symbol_mode=True)
    _open(account, loss_symbol, 1.0, 100.0)
    _open(account, "MIDUSDT", 1.0, 10.0)

    events = account.liquidate_all(
        {loss_symbol: 1.0, "MIDUSDT": 20.0},
        time=3600,
        index=1,
        taker_fee_rate=0.0,
        insurance_fee_rate=0.0,
    )
    return account.wallet_balance, sum(
        float(event["walletDeficitAbsorbed"]) for event in events
    )


def test_cross_liquidation_absorbs_wallet_deficit_once_after_all_legs():
    loss_first = _renamed_liquidation_balance("AAAUSDT")
    loss_last = _renamed_liquidation_balance("ZZZUSDT")

    assert loss_first == pytest.approx((0.0, 0.0))
    assert loss_last == pytest.approx((0.0, 0.0))

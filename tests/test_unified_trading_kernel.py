"""Gold vectors for the backend-neutral trading kernel and driver boundary."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest

from liang.backtest.engine.runtime.account_kernel import (
    AccountKernel,
    AccountKernelError,
    CashPolicy,
    CrossMarginPolicy,
    IsolatedMarginPolicy,
)
from liang.backtest.engine.runtime.config import RunConfig
from liang.backtest.engine.runtime.drivers import (
    CanonicalEventDecoder,
    DriverContractError,
    GateApprovalConsumer,
    GateApprovalIdentity,
    OrderCommand,
)
from liang.backtest.engine.runtime.types import (
    FillEvent,
    OrderEvent,
    OrderIntent,
    OrderStatus,
)


def _config(
    *,
    market: str = "futures",
    margin_mode: str = "cross",
    position_mode: str = "one_way",
    symbols: tuple[str, ...] = ("BTCUSDT",),
) -> RunConfig:
    return RunConfig(
        market=market,
        symbols=symbols,
        primary_symbol=symbols[0],
        timeframe="1m",
        margin_mode=margin_mode,
        position_mode=position_mode,
        leverage_by_symbol={
            symbol: (1.0 if market == "spot" else 10.0)
            for symbol in symbols
        },
        execution_mode="bar",
    )


def _fill(
    sequence: int,
    *,
    symbol: str = "BTCUSDT",
    side: str = "BUY",
    price: float = 100.0,
    quantity: float = 1.0,
    fee: float = 0.0,
    position_side: str = "BOTH",
    role: str = "fill",
) -> FillEvent:
    return FillEvent(
        fill_id=f"fill-{sequence}",
        engine_order_id=f"engine-{sequence}",
        client_order_id=f"client-{sequence}",
        symbol=symbol,
        side=side,
        price=price,
        quantity=quantity,
        fee=fee,
        slippage=0.0,
        precision_loss=0.0,
        notional=price * quantity,
        is_maker=fee < 0,
        time=sequence,
        role=role,
        position_side=position_side,
        sequence=sequence,
        source_event_id=f"source-{sequence}",
        liquidity_role="maker" if fee < 0 else "taker",
        backend_timestamp=sequence,
    )


def test_run_config_is_normalized_immutable_and_backend_private():
    config = RunConfig(
        market="FUTURES",
        symbols=("btcusdt", "ethusdt"),
        primary_symbol="btcusdt",
        timeframe="1M",
        margin_mode="CROSS",
        position_mode="ONE_WAY",
        leverage_by_symbol={"BTCUSDT": 5, "ETHUSDT": 3},
        execution_mode="L1",
    )

    assert config.symbols == ("BTCUSDT", "ETHUSDT")
    assert config.leverage_for("ethusdt") == 3.0
    assert config.to_dict()["executionMode"] == "l1"
    with pytest.raises(TypeError):
        config.leverage_by_symbol["BTCUSDT"] = 2.0
    with pytest.raises(ValueError, match="ordered and unique"):
        replace(config, symbols=("BTCUSDT", "BTCUSDT"))


def test_cash_cross_and_isolated_are_policies_not_account_subclasses():
    assert isinstance(AccountKernel(_config(market="spot", margin_mode="cash"), 1_000), AccountKernel)
    assert isinstance(
        AccountKernel(_config(market="spot", margin_mode="cash"), 1_000).policy,
        CashPolicy,
    )
    assert isinstance(AccountKernel(_config(), 1_000).policy, CrossMarginPolicy)
    assert isinstance(
        AccountKernel(_config(margin_mode="isolated"), 1_000).policy,
        IsolatedMarginPolicy,
    )


def test_cross_kernel_covers_open_add_reduce_flip_and_maker_rebate():
    account = AccountKernel(_config(), 1_000.0)
    account.update_marks({"BTCUSDT": 100.0})
    account.apply_fill(_fill(1, quantity=1.0, fee=-0.01))
    account.apply_fill(_fill(2, price=110.0, quantity=1.0))
    account.apply_fill(_fill(3, side="SELL", price=120.0, quantity=0.5))
    account.apply_fill(_fill(4, side="SELL", price=90.0, quantity=2.0))

    position = account.ledger.position("BTCUSDT")
    assert position is not None
    assert position.quantity == pytest.approx(-0.5)
    assert len(account.trades) == 2
    assert account.trades[0]["partial"] is True
    assert account.trades[1]["partial"] is False
    assert account.total_maker_fees == pytest.approx(-0.01)
    assert account.wallet_balance == pytest.approx(
        1_000.01 + (120.0 - 105.0) * 0.5 + (90.0 - 105.0) * 1.5
    )


def test_hedge_ledger_uses_symbol_side_keys_and_closes_only_selected_side():
    account = AccountKernel(_config(margin_mode="isolated", position_mode="hedge"), 1_000.0)
    account.apply_fill(_fill(1, position_side="LONG", quantity=1.0))
    account.apply_fill(_fill(2, side="SELL", position_side="SHORT", quantity=2.0))
    account.apply_fill(
        _fill(3, side="SELL", position_side="LONG", price=110.0, quantity=1.0)
    )

    assert "BTCUSDT:LONG" not in account.positions
    assert account.positions["BTCUSDT:SHORT"].quantity == -2.0
    assert account.trades[0]["positionSide"] == "LONG"


def test_spot_cash_rejects_negative_inventory_and_conserves_cash_inventory():
    account = AccountKernel(
        _config(market="spot", margin_mode="cash"),
        1_000.0,
    )
    account.apply_fill(_fill(1, quantity=2.0, fee=1.0))
    assert account.wallet_balance == pytest.approx(799.0)
    account.update_marks({"BTCUSDT": 110.0})
    assert account.equity == pytest.approx(1_019.0)
    with pytest.raises(AccountKernelError, match="negative inventory"):
        account.apply_fill(_fill(2, side="SELL", quantity=3.0))
    account.apply_fill(_fill(3, side="SELL", price=110.0, quantity=2.0, fee=1.0))
    assert account.wallet_balance == pytest.approx(1_018.0)
    assert account.positions == {}


def test_isolated_margin_never_uses_another_symbol_balance_for_liquidation():
    account = AccountKernel(
        _config(margin_mode="isolated", symbols=("BTCUSDT", "ETHUSDT")),
        1_000.0,
        maintenance_brackets_by_symbol={
            "BTCUSDT": [{
                "notionalFloor": 0.0,
                "notionalCap": float("inf"),
                "maintMarginRatio": 0.1,
                "cum": 0.0,
            }],
            "ETHUSDT": [{
                "notionalFloor": 0.0,
                "notionalCap": float("inf"),
                "maintMarginRatio": 0.1,
                "cum": 0.0,
            }],
        },
    )
    account.apply_fill(_fill(1, symbol="BTCUSDT", quantity=1.0))
    account.apply_fill(_fill(2, symbol="ETHUSDT", price=10.0, quantity=10.0))
    account.update_marks({"BTCUSDT": 89.0, "ETHUSDT": 100.0})

    assert account.equity > account.maintenance_margin
    assert account.liquidation_candidates() == ("BTCUSDT:BOTH",)
    events = account.liquidate(time=3, taker_fee_rate=0.0, insurance_fee_rate=0.0)
    assert [item["symbol"] for item in events] == ["BTCUSDT"]
    assert "ETHUSDT:BOTH" in account.positions


def test_kernel_checkpoint_resume_is_byte_deterministic():
    config = _config(margin_mode="isolated")
    first = AccountKernel(config, 1_000.0)
    first.apply_fill(_fill(1, quantity=2.0, fee=0.2))
    first.settle_funding(symbol="BTCUSDT", rate=0.01, mark_price=100.0, time=2)
    snapshot = json.loads(json.dumps(first.snapshot(), allow_nan=False))

    restored = AccountKernel(config, 1_000.0)
    restored.restore(snapshot)
    next_fill = _fill(2, side="SELL", price=105.0, quantity=1.0, fee=0.1)
    first.apply_fill(next_fill)
    restored.apply_fill(next_fill)

    assert restored.snapshot() == first.snapshot()


def test_canonical_decoder_is_idempotent_but_rejects_conflicts_and_reordering():
    decoder = CanonicalEventDecoder()
    event = OrderEvent(
        time=1,
        client_order_id="client-1",
        engine_order_id="engine-1",
        event_type="ACCEPTED",
        status=OrderStatus.ACCEPTED,
        symbol="BTCUSDT",
        side="BUY",
        sequence=1,
        source_event_id="event-1",
    )
    assert decoder.decode(event) is event
    assert decoder.decode(event) is None
    with pytest.raises(DriverContractError, match="conflicting"):
        decoder.decode(replace(event, status=OrderStatus.WORKING))
    with pytest.raises(DriverContractError, match="out of order"):
        decoder.decode(replace(event, sequence=1, source_event_id="event-2"))


def test_gate_approval_identity_is_consumed_exactly_once():
    approval = SimpleNamespace(
        accepted=True,
        decision=SimpleNamespace(
            decision_id="decision-1",
            approved_quantity=Decimal("1"),
        ),
        intent=SimpleNamespace(
            engine_order_id="engine-1",
            intent_id="intent-1",
        ),
    )
    identity = GateApprovalIdentity.from_authorization(approval)
    command = OrderCommand(
        command_id="command-1",
        engine_order_id="engine-1",
        client_order_id="client-1",
        intent=OrderIntent(symbol="BTCUSDT", side="BUY", quantity=1.0),
        approval=identity,
        submitted_at=1,
        sequence=1,
    )
    consumer = GateApprovalConsumer()
    consumer.consume(command)
    with pytest.raises(DriverContractError, match="already consumed"):
        consumer.consume(command)

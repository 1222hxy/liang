"""Contract-parity tests shared by bar, live/demo, and L1 runtimes.

These tests deliberately assert one public contract against three independent
implementations.  Backend-specific matching/accounting can differ, but names,
units, canonical enums, snapshots, and common order validation may not drift.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from liang.backtest.engine.broker import Broker, CostModel, ExchangeRules
from liang.backtest.engine.futures.position import FuturesAccount
from liang.backtest.engine.runtime.context import OrdersFacade, RuntimeContext
from liang.backtest.engine.runtime.dispatcher import RuntimeEventDispatcher
from liang.backtest.engine.runtime.contracts import (
    AccountRead,
    DataRead,
    OrderGatewayLike,
    PositionRead,
)
from liang.backtest.engine.runtime.live.orders import LiveOrderGateway
from liang.backtest.engine.runtime.facade.api import FacadeRuntime
from liang.backtest.engine.runtime.live.providers import (
    LiveAccountProvider,
    LiveDataProvider,
    LivePositionProvider,
)
from liang.backtest.engine.runtime.liquidity.account import ObservedFuturesAccount
from liang.backtest.engine.runtime.liquidity.events import BarClose, MarkPriceUpdate
from liang.backtest.engine.runtime.liquidity.fixed_point import InstrumentPrecision
from liang.backtest.engine.runtime.liquidity.runtime import (
    EventAccountProvider,
    EventDataProvider,
    EventOrderGateway,
    EventPositionProvider,
    L1EngineConfig,
)
from liang.backtest.engine.runtime.orders import BacktestOrderGateway
from liang.backtest.engine.runtime.providers import (
    AccountProvider,
    DataProvider,
    PositionProvider,
)
from liang.backtest.engine.runtime.types import (
    AccountType,
    OrderIntent,
    OrderStatus,
    normalize_account_type,
    normalize_order_intent,
    order_ticket_accepted,
)


_SYMBOL = "BTCUSDT"
_MAKER_FEE = 0.0002
_TAKER_FEE = 0.0007
_COST = CostModel(_MAKER_FEE, _TAKER_FEE, "percent", 0.0)
_RULES = ExchangeRules(1.0, 1.0, 0.0)
_BAR = {
    "time": 1,
    "open": 100.0,
    "high": 101.0,
    "low": 99.0,
    "close": 100.0,
    "volume": 100.0,
    "interval": "1m",
}


@dataclass
class _Backend:
    name: str
    ctx: RuntimeContext
    gateway: OrderGatewayLike
    now: int = 1


class _NoopAdapter:
    """Dry-run live gateway dependency; no venue call is permitted in this test."""

    def place_order(self, payload):
        raise AssertionError(f"dry-run gateway attempted venue submission: {payload}")


def _context(
    *,
    data: DataRead,
    account: AccountRead,
    positions: PositionRead,
    gateway: OrderGatewayLike,
) -> RuntimeContext:
    orders = OrdersFacade(gateway)
    orders._advance(1, 100.0)
    return RuntimeContext(
        data=data,
        account=account,
        positions=positions,
        orders=orders,
        symbol=_SYMBOL,
        instrument_type="usdm_futures",
        params={},
    )


def _bar_backend() -> _Backend:
    account = FuturesAccount(
        initial_capital=1_000.0,
        leverage=1.0,
        max_position_fraction=1.0,
        max_total_exposure=1.0,
    )
    data = DataProvider([dict(_BAR)], _SYMBOL, "usdm_futures")
    data._advance(0, 100.0, 0.0)
    account_provider = AccountProvider(account, _COST)
    account_provider._advance(100.0)
    position_provider = PositionProvider(account, _SYMBOL)
    position_provider._advance(100.0, 1)
    gateway = BacktestOrderGateway(
        _SYMBOL,
        account,
        leverage=1.0,
        broker=Broker(_RULES, _COST),
    )
    return _Backend(
        "bar",
        _context(
            data=data,
            account=account_provider,
            positions=position_provider,
            gateway=gateway,
        ),
        gateway,
    )


def _live_backend() -> _Backend:
    data = LiveDataProvider(_SYMBOL)
    data.refresh([dict(_BAR)], 100.0, 0.0)
    account = LiveAccountProvider(
        fee_maker=_MAKER_FEE,
        fee_taker=_TAKER_FEE,
    )
    account.refresh({
        "totalMarginBalance": "1000",
        "totalWalletBalance": "1000",
        "availableBalance": "1000",
        "totalInitialMargin": "0",
        "totalMaintMargin": "0",
        "totalUnrealizedProfit": "0",
        "assets": [],
    })
    positions = LivePositionProvider(_SYMBOL)
    positions.refresh([])
    gateway = LiveOrderGateway(
        _NoopAdapter(),
        _SYMBOL,
        dry_run=True,
        fee_maker=_MAKER_FEE,
        fee_taker=_TAKER_FEE,
    )
    return _Backend(
        "live",
        _context(data=data, account=account, positions=positions, gateway=gateway),
        gateway,
    )


def _l1_backend() -> _Backend:
    precision = InstrumentPrecision.from_values(
        _RULES.tick_size,
        _RULES.step_size,
    )
    account = ObservedFuturesAccount(1_000.0)
    config = L1EngineConfig(
        initial_capital=1_000.0,
        rules=_RULES,
        cost=_COST,
    )
    data = EventDataProvider(_SYMBOL, precision)
    data.ingest(MarkPriceUpdate(
        event_id="mark-1",
        symbol=_SYMBOL,
        exchange_ts_ns=500_000_000,
        local_receive_ts_ns=500_000_000,
        receive_seq=1,
        price_ticks=100,
    ))
    data.ingest(BarClose(
        event_id="bar-1",
        symbol=_SYMBOL,
        exchange_ts_ns=1_000_000_000,
        local_receive_ts_ns=1_000_000_000,
        receive_seq=2,
        interval="1m",
        open_ticks=100,
        high_ticks=101,
        low_ticks=99,
        close_ticks=100,
        volume_lots=100,
    ))
    account_provider = EventAccountProvider(account, _COST)
    account_provider.advance(100.0)
    positions = EventPositionProvider(account, _SYMBOL)
    positions.advance(100.0, 1)
    gateway = EventOrderGateway(_SYMBOL, precision, account, config)
    gateway.advance_time(1_000_000_000)
    return _Backend(
        "l1",
        _context(
            data=data,
            account=account_provider,
            positions=positions,
            gateway=gateway,
        ),
        gateway,
    )


def test_position_facade_targets_and_guards_against_duplicate_active_orders():
    backend = _bar_backend()
    config = backend.ctx.positions.set_leverage(5, "BTCUSDT")
    assert (config.symbol, config.leverage, config.margin_mode) == (
        "BTCUSDT", 5.0, "cross"
    )
    assert backend.ctx.runtime_events[-1] == {
        "type": "position_config",
        "time": 1,
        "symbol": "BTCUSDT",
        "field": "leverage",
        "previous": 1.0,
        "value": 5.0,
        "marginMode": "cross",
    }

    ticket = backend.ctx.positions.target_percent(
        0.2,
        "BTCUSDT",
        tags=["dynamic-target"],
    )
    assert ticket is not None and ticket.accepted
    order = backend.ctx.orders.get(ticket.client_order_id)
    assert order is not None
    assert (order.side, order.orig_qty, order.tags) == (
        "BUY", 2.0, ["dynamic-target"]
    )
    stored = backend.gateway._orders[ticket.engine_order_id]
    assert stored.intent.leverage == 5.0

    with pytest.raises(RuntimeError, match="active orders"):
        backend.ctx.positions.target_quantity(3.0, "BTCUSDT")
    with pytest.raises(RuntimeError, match="active orders"):
        backend.ctx.positions.set_leverage(4, "BTCUSDT")


def test_live_position_leverage_uses_adapter_boundary_and_confirmation():
    calls = []

    class Adapter:
        def change_leverage(self, **kwargs):
            calls.append(kwargs)
            return {"symbol": kwargs["symbol"], "leverage": kwargs["leverage"]}

    gateway = LiveOrderGateway(
        Adapter(),
        _SYMBOL,
        dry_run=False,
        live_confirmation="confirmed",
    )
    view = gateway.set_leverage(_SYMBOL, 7, now=123)
    assert (view.symbol, view.leverage, view.updated_at) == (_SYMBOL, 7.0, 123)
    assert calls == [{
        "symbol": _SYMBOL,
        "leverage": 7,
        "live_confirmation": "confirmed",
    }]


@pytest.mark.parametrize("value", [0, 126, 2.5, float("inf")])
def test_position_leverage_rejects_values_without_cross_backend_parity(value):
    backend = _bar_backend()
    with pytest.raises(ValueError, match="leverage"):
        backend.ctx.positions.set_leverage(value)


def test_dynamic_position_config_survives_gateway_checkpoint_restore():
    original = _bar_backend()
    original.ctx.positions.set_leverage(9, _SYMBOL)
    snapshot = original.gateway.snapshot_state()

    restored = _bar_backend()
    restored.gateway.restore_state(snapshot)

    assert restored.ctx.positions.config(_SYMBOL).leverage == 9.0


def test_script_position_proxy_exposes_commands_without_runtime_internals():
    backend = _bar_backend()
    runtime = FacadeRuntime()
    runtime.bind(backend.ctx)

    positions = runtime.context.positions
    with pytest.raises(AttributeError, match="private .* state"):
        _ = positions._runtime
    assert positions.set_leverage(6, _SYMBOL).leverage == 6.0
    assert positions.config(_SYMBOL).leverage == 6.0


@pytest.fixture(
    params=[
        pytest.param(_bar_backend, id="bar"),
        pytest.param(_live_backend, id="live"),
        pytest.param(_l1_backend, id="l1"),
    ]
)
def backend(request) -> _Backend:
    return request.param()


def test_callback_registration_and_order_dispatch_contract_is_shared(backend):
    observed = []
    backend.ctx.on(
        "order_update",
        lambda ctx, order: observed.append((
            ctx.symbol,
            order.client_order_id,
            order.engine_order_id,
            order.status,
        )),
    )
    ticket = backend.ctx.orders.place(OrderIntent(
        symbol=_SYMBOL,
        side="BUY",
        type="LIMIT",
        quantity=1.0,
        price=90.0,
    ))

    RuntimeEventDispatcher(backend.gateway, backend.ctx).dispatch_once()

    assert observed
    assert all(item[0] == _SYMBOL for item in observed)
    assert all(item[1] == ticket.client_order_id for item in observed)
    assert all(item[2] == ticket.engine_order_id for item in observed)


def test_duplicate_client_order_id_rejection_callback_uses_rejected_order_snapshot(backend):
    observed = []
    backend.ctx.on("order_update", lambda _ctx, order: observed.append(order))
    intent = OrderIntent(
        symbol=_SYMBOL,
        side="BUY",
        type="LIMIT",
        quantity=1.0,
        price=90.0,
        client_order_id="same-id",
    )
    original = backend.ctx.orders.place(intent)
    duplicate = backend.ctx.orders.place(intent)

    RuntimeEventDispatcher(backend.gateway, backend.ctx).dispatch_once()

    rejected = [item for item in observed if item.status is OrderStatus.REJECTED]
    assert duplicate.accepted is False
    assert len(rejected) == 1
    assert rejected[0].engine_order_id == duplicate.engine_order_id
    assert rejected[0].engine_order_id != original.engine_order_id
    assert rejected[0].reject_reason == "duplicate-client-order-id"
    canonical = backend.gateway.get("same-id")
    assert canonical is not None
    assert canonical.engine_order_id == original.engine_order_id
    assert canonical.status is not OrderStatus.REJECTED


def test_callback_registration_rejects_unknown_event(backend):
    with pytest.raises(ValueError, match="fill.*order_update"):
        backend.ctx.on("trade", lambda ctx, event: None)


def test_explicit_protocol_subclasses_cannot_inherit_empty_contract_stubs():
    class _IncompleteAccount(AccountRead):
        pass

    with pytest.raises(TypeError, match="abstract"):
        _IncompleteAccount()


def test_account_type_normalizes_legacy_backend_spellings():
    for value in ("futures", "usdm", "usdm_futures", "usd-m-futures"):
        assert normalize_account_type(value) is AccountType.USDM_FUTURES


def test_all_backends_implement_the_explicit_ctx_contracts(backend: _Backend):
    assert isinstance(backend.ctx.data, DataRead)
    assert isinstance(backend.ctx.account, AccountRead)
    assert isinstance(backend.ctx.positions, PositionRead)
    assert isinstance(backend.gateway, OrderGatewayLike)

    assert backend.ctx.data.symbol == _SYMBOL
    assert backend.ctx.data.instrument_type == "usdm_futures"
    assert backend.ctx.data.current_bar()["close"] == 100.0
    assert backend.ctx.data.value("close") == 100.0
    assert backend.ctx.now == 1
    assert backend.ctx.index == 0
    assert backend.ctx.positions.list() == []
    assert backend.ctx.positions.get(_SYMBOL) is None
    assert backend.ctx.positions.net_exposure() == 0.0


def test_account_fields_have_one_name_unit_and_snapshot_semantics(backend: _Backend):
    account = backend.ctx.account
    snapshot = account.snapshot()

    assert account.account_type is AccountType.USDM_FUTURES
    assert snapshot.account_type is AccountType.USDM_FUTURES
    assert account.fee_maker == pytest.approx(_MAKER_FEE)
    assert account.fee_taker == pytest.approx(_TAKER_FEE)
    assert snapshot.fee_maker == pytest.approx(_MAKER_FEE)
    assert snapshot.fee_taker == pytest.approx(_TAKER_FEE)

    # Direct reads and snapshots are two views of the same contract, not two
    # independently named/unit-bearing APIs.
    for field in (
        "equity",
        "wallet_balance",
        "available_balance",
        "initial_margin",
        "maint_margin",
        "unrealized_pnl",
        "fee_maker",
        "fee_taker",
    ):
        assert getattr(snapshot, field) == pytest.approx(getattr(account, field))


@pytest.mark.parametrize(
    ("intent", "reason"),
    [
        (
            OrderIntent(symbol="ETHUSDT", side="BUY", quantity=1.0),
            "symbol-mismatch",
        ),
        (
            OrderIntent(symbol=_SYMBOL, side="hold", quantity=1.0),
            "unsupported-side",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                type="ICEBERG",
                quantity=1.0,
            ),
            "unsupported-type",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                quantity=1.0,
                quote_order_qty=100.0,
            ),
            "quote-order-quantity-not-supported",
        ),
        (
            OrderIntent(symbol=_SYMBOL, side="BUY", quantity=0.0),
            "invalid-quantity",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                type="LIMIT",
                quantity=1.0,
            ),
            "invalid-price",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                type="MARKET",
                quantity=1.0,
                price=0.0,
            ),
            "invalid-price",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                type="LIMIT",
                quantity=1.0,
                price=99.0,
                time_in_force="DAY",
            ),
            "unsupported-time-in-force",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                type="MARKET",
                quantity=1.0,
                time_in_force="IOC",
            ),
            "market-time-in-force",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                type="LIMIT",
                quantity=1.0,
                price=99.0,
                working_type="INDEX_PRICE",
            ),
            "unsupported-working-type",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                type="MARKET",
                quantity=1.0,
                post_only=True,
            ),
            "post-only-requires-limit",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                type="LIMIT",
                quantity=1.0,
                price=99.0,
                time_in_force="IOC",
                post_only=True,
            ),
            "post-only-immediate-tif",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="SELL",
                type="MARKET",
                quantity=1.0,
                close_position=True,
                reduce_only=True,
            ),
            "close-position-reduce-only-conflict",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                quantity=1.0,
                position_side="NET",
            ),
            "unsupported-position-side",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                quantity=1.0,
                margin_mode="portfolio",
            ),
            "unsupported-margin-mode",
        ),
        (
            OrderIntent(
                symbol=_SYMBOL,
                side="BUY",
                quantity=1.0,
                leverage=0.0,
            ),
            "invalid-leverage",
        ),
    ],
)
def test_common_order_validation_rejects_identically(
    backend: _Backend,
    intent: OrderIntent,
    reason: str,
):
    ticket = backend.gateway.place(
        intent,
        now=backend.now,
        reference_price=100.0,
    )
    view = backend.gateway.get(ticket.client_order_id)

    assert ticket.accepted is False
    assert ticket.status is OrderStatus.REJECTED
    assert ticket.reject_reason == reason
    assert view is not None and view.reject_reason == reason


def test_gtx_is_a_shared_post_only_spelling_and_is_accepted_everywhere(
    backend: _Backend,
):
    raw = OrderIntent(
        symbol="btcusdt",
        side="buy",
        type="limit",
        quantity=1.0,
        price=99.0,
        time_in_force="gtx",
        position_side="both",
    )
    canonical = normalize_order_intent(raw)
    assert canonical.time_in_force == "GTX"
    assert canonical.post_only is True

    ticket = backend.gateway.place(
        raw,
        now=backend.now,
        reference_price=100.0,
    )
    view = backend.gateway.get(ticket.client_order_id)

    assert ticket.accepted is True
    assert ticket.status is not OrderStatus.REJECTED
    assert (ticket.symbol, ticket.side, ticket.type) == (
        _SYMBOL,
        "BUY",
        "LIMIT",
    )
    assert view is not None
    assert (view.symbol, view.side, view.type, view.position_side) == (
        _SYMBOL,
        "BUY",
        "LIMIT",
        "BOTH",
    )


@pytest.mark.parametrize("status", list(OrderStatus))
def test_order_ticket_accepted_means_not_definitively_rejected(
    status: OrderStatus,
):
    assert order_ticket_accepted(status) is (status is not OrderStatus.REJECTED)

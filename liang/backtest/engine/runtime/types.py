"""Frozen contract types for the strategy runtime (ctx.* SDK).

These are the engine-agnostic data types a strategy sees and produces when it
runs on the *imperative* runtime: it calls ``ctx.orders.place(OrderIntent)`` and
reads back ``OrderView`` / ``AccountView`` / ``PositionView`` snapshots. They are
deliberately plain dataclasses (no engine imports) so the same contract can back
backtest, demo, or live exchange adapters unchanged — see
``docs/strategy-engine-implementation-plan.md`` §4 and the deep-research report's
``ctx.*`` tables.

Numbers stay ``float`` this increment (the whole engine is float today); the plan
calls for a later, isolated migration to ``Decimal`` — do not widen float usage,
but do not force Decimal here either.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any


class OrderStatus(str, Enum):
    """Order lifecycle states (superset of Binance spot/futures semantics).

    ``UNKNOWN`` is the critical engine-internal state: a request that timed out
    or returned an indeterminate transport result may have *succeeded* on the
    exchange. A backtest never hits it naturally (no network); demo/live keeps
    it active until polling or a future event stream reconciles the result.
    """

    DRAFT = "DRAFT"                     # created locally, not yet submitted
    SUBMITTING = "SUBMITTING"          # in flight to the venue
    ACCEPTED = "ACCEPTED"              # venue acknowledged, not yet resting/filled
    WORKING = "WORKING"               # resting on the book (limit)
    PARTIALLY_FILLED = "PARTIALLY_FILLED"  # reserved: some qty filled, rest working
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"               # execution result unknown -> must reconcile

    @property
    def is_terminal(self) -> bool:
        return self in (
            OrderStatus.FILLED,
            OrderStatus.CANCELED,
            OrderStatus.REJECTED,
            OrderStatus.EXPIRED,
        )

    @property
    def is_active(self) -> bool:
        """Counts toward ``open_order_count`` (still live on the book)."""
        return self in (
            OrderStatus.DRAFT,
            OrderStatus.SUBMITTING,
            OrderStatus.ACCEPTED,
            OrderStatus.WORKING,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.UNKNOWN,
        )


def order_ticket_accepted(status: OrderStatus) -> bool:
    """Return whether an order command has not been definitively rejected.

    This is deliberately weaker than venue acknowledgement or execution.
    In particular, ``SUBMITTING`` and ``UNKNOWN`` remain accepted so callers do
    not mistake an uncertain submission for a safe-to-retry rejection.
    """
    return status is not OrderStatus.REJECTED


OrderSide = str          # "BUY" | "SELL"
OrderType = str          # "MARKET" | "LIMIT" | STOP/TAKE_PROFIT variants
PositionSideT = str      # "BOTH" | "LONG" | "SHORT"


class AccountType(str, Enum):
    """Canonical account families exposed through ``ctx.account``."""

    SPOT = "SPOT"
    USDM_FUTURES = "USDM_FUTURES"

    def __str__(self) -> str:
        return self.value


def normalize_account_type(value: AccountType | str) -> AccountType:
    """Coerce backend-specific strings into the public account-type enum."""
    if isinstance(value, AccountType):
        return value
    normalized = str(value).strip().upper().replace("-", "_")
    aliases = {
        "FUTURES": AccountType.USDM_FUTURES,
        "USDM": AccountType.USDM_FUTURES,
        "USD_M_FUTURES": AccountType.USDM_FUTURES,
    }
    if normalized in aliases:
        return aliases[normalized]
    return AccountType(normalized)


@dataclass
class OrderIntent:
    """A strategy's request to trade, expressed through ``ctx.orders.place``.

    Cross-market by design (spot + usdm_futures); the adapter maps it to a
    venue request. Shared validation defines the common spelling, while each
    backend declares execution capabilities. Bar replay supports STOP/
    TAKE_PROFIT variants plus TRAILING_STOP_MARKET; observed-liquidity replay
    supports the fixed-price conditional set; demo/live currently submits only
    MARKET/LIMIT. Several remaining fields are validated or carried for forward
    compatibility but are not acted on uniformly by every backend.
    """

    symbol: str
    side: OrderSide
    type: OrderType = "MARKET"
    quantity: float | None = None
    quote_order_qty: float | None = None       # spot MARKET convenience (reserved)
    price: float | None = None                 # required for LIMIT
    trigger_price: float | None = None         # STOP/TP trigger
    activation_price: float | None = None      # optional trailing activation threshold
    callback_rate: float | None = None         # trailing callback in percent (1 == 1%)
    working_type: str = "LAST_PRICE"           # LAST_PRICE | MARK_PRICE
    time_in_force: str | None = None           # GTC | IOC | FOK | GTX
    post_only: bool = False                    # maker-only; reject if it would cross
    reduce_only: bool = False
    close_position: bool = False
    position_side: PositionSideT = "BOTH"
    leverage: float | None = None
    margin_mode: str | None = None             # isolated | cross
    client_order_id: str | None = None
    tags: list[str] = field(default_factory=list)


def normalize_order_intent(
    intent: OrderIntent,
    *,
    symbol_fallback: str = "",
    default_time_in_force: str | None = None,
) -> OrderIntent:
    """Return the canonical order command consumed by every runtime gateway.

    Strategy inputs are intentionally ergonomic and may arrive in lower case.
    Validation alone is not enough: downstream matching and execution compare
    enum-like fields against canonical strings, so gateways must store and act
    on the normalized command rather than merely validate an upper-cased copy.
    """
    time_in_force = intent.time_in_force or default_time_in_force
    normalized_time_in_force = (
        str(time_in_force).upper() if time_in_force else None
    )
    return replace(
        intent,
        symbol=str(intent.symbol or symbol_fallback).upper(),
        side=str(intent.side).upper(),
        type=str(intent.type or "MARKET").upper(),
        working_type=str(intent.working_type or "LAST_PRICE").upper(),
        time_in_force=normalized_time_in_force,
        post_only=bool(intent.post_only or normalized_time_in_force == "GTX"),
        position_side=str(intent.position_side or "BOTH").upper(),
        margin_mode=(str(intent.margin_mode).lower() if intent.margin_mode is not None else None),
    )


# ``OrderRequest`` is the doc-09 name for a strategy's normalized order command;
# ``OrderIntent`` already fills that role, so it is the canonical request object.
OrderRequest = OrderIntent


@dataclass
class OrderView:
    """Read-only snapshot of an order's current lifecycle state."""

    client_order_id: str
    symbol: str
    side: OrderSide
    type: OrderType
    status: OrderStatus
    orig_qty: float
    executed_qty: float = 0.0
    price: float | None = None
    triggered: bool = False
    activation_price: float | None = None
    callback_rate: float | None = None
    trailing_activated: bool = False
    trailing_watermark: float | None = None
    reduce_only: bool = False
    close_position: bool = False
    position_side: PositionSideT = "BOTH"
    engine_order_id: str = ""                   # engine-generated internal primary key
    venue_order_id: str | None = None          # exchange id (None in backtest)
    created_at: int = 0
    updated_at: int = 0
    reject_reason: str = ""
    tags: list[str] = field(default_factory=list)


def snapshot_order_view(view: OrderView) -> OrderView:
    """Copy an order state for an event without sharing mutable tag storage."""
    return replace(view, tags=list(view.tags))


@dataclass
class OrderTicket:
    """Returned the instant an order is submitted — a *tracking handle*, not a fill.

    ``accepted`` is false only for a definitive local or venue rejection.  True
    does not promise venue acknowledgement or execution: ``SUBMITTING`` and
    ``UNKNOWN`` tickets are accepted tracking handles that still require
    reconciliation.  The order's current/final state must be read from the event
    stream or ``OrderView`` (``ctx.orders.get``), never inferred from this
    submission-time snapshot.  The three ids correlate the engine, the
    client-order-id sent to a venue, and the venue's own id once known.
    """

    engine_order_id: str
    client_order_id: str
    symbol: str
    side: OrderSide
    type: OrderType
    status: OrderStatus
    accepted: bool
    created_at: int = 0
    venue_order_id: str | None = None
    reject_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "engineOrderId": self.engine_order_id,
            "clientOrderId": self.client_order_id,
            "venueOrderId": self.venue_order_id,
            "symbol": self.symbol,
            "side": self.side,
            "orderType": self.type,
            "status": self.status.value,
            "accepted": self.accepted,
            "rejectReason": self.reject_reason,
        }


@dataclass
class FillView:
    """One execution against an order — the leaf the audit trail bottoms out at.

    Every fill links back to its order by ``engine_order_id`` (primary) and
    ``client_order_id``, so a ticket can be traced to each fill and each fill to
    its cost. A flip books two fills (close leg + open leg) under one order id.
    """

    fill_id: str
    engine_order_id: str
    client_order_id: str
    symbol: str
    side: OrderSide
    price: float
    quantity: float
    fee: float
    slippage: float
    precision_loss: float
    notional: float
    is_maker: bool
    time: int
    role: str = "fill"                         # open|add|reduce|close|flip-close|flip-open
    position_side: PositionSideT = "BOTH"
    sequence: int = 0
    source_event_id: str = ""
    liquidity_role: str = ""
    backend_timestamp: int | None = None
    venue_trade_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "fillId": self.fill_id,
            "engineOrderId": self.engine_order_id,
            "clientOrderId": self.client_order_id,
            "symbol": self.symbol,
            "side": self.side,
            "price": round(self.price, 8),
            "quantity": round(self.quantity, 10),
            "fee": round(self.fee, 8),
            "slippage": round(self.slippage, 8),
            "precisionLoss": round(self.precision_loss, 8),
            "notional": round(self.notional, 8),
            "isMaker": self.is_maker,
            "time": self.time,
            "role": self.role,
            "positionSide": self.position_side,
            "sequence": self.sequence,
            "sourceEventId": self.source_event_id,
            "liquidityRole": self.liquidity_role or (
                "maker" if self.is_maker else "taker"
            ),
            "backendTimestamp": self.backend_timestamp,
            "venueTradeId": self.venue_trade_id,
        }


@dataclass
class OrderEstimate:
    """A dry-run of an order at a reference price — no state change, no fill booked."""

    symbol: str
    side: OrderSide
    reference_price: float
    expected_fill_price: float
    quantity: float
    notional: float
    fee: float
    slippage: float
    is_maker: bool
    rejected: bool = False
    reject_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "referencePrice": round(self.reference_price, 8),
            "expectedFillPrice": round(self.expected_fill_price, 8),
            "quantity": round(self.quantity, 10),
            "notional": round(self.notional, 8),
            "fee": round(self.fee, 8),
            "slippage": round(self.slippage, 8),
            "isMaker": self.is_maker,
            "rejected": self.rejected,
            "rejectReason": self.reject_reason,
        }


@dataclass
class OrderEvent:
    """A single lifecycle transition, accumulated for the report/audit trail."""

    time: int
    client_order_id: str
    event_type: str                            # e.g. "SUBMITTED" | "FILLED" | ...
    status: OrderStatus
    symbol: str
    side: OrderSide
    order_type: OrderType = "MARKET"
    price: float | None = None
    quantity: float = 0.0
    reason: str = ""
    engine_order_id: str = ""                   # internal primary key (event-log / recovery)
    order_view: OrderView | None = field(default=None, repr=False)
    sequence: int = 0
    source_event_id: str = ""
    backend_timestamp: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "time": self.time,
            "engineOrderId": self.engine_order_id,
            "clientOrderId": self.client_order_id,
            "eventType": self.event_type,
            "status": self.status.value,
            "symbol": self.symbol,
            "side": self.side,
            "orderType": self.order_type,
            "price": None if self.price is None else round(self.price, 8),
            "quantity": round(self.quantity, 10),
            "reason": self.reason,
            "sequence": self.sequence,
            "sourceEventId": self.source_event_id,
            "backendTimestamp": self.backend_timestamp,
        }


@dataclass
class BalanceView:
    asset: str
    free: float
    locked: float = 0.0
    wallet_balance: float = 0.0
    margin_available: bool = True


@dataclass
class AccountView:
    """Read-only projection of the funding pool a strategy is allowed to see."""

    account_type: AccountType                  # canonical public enum
    equity: float
    wallet_balance: float
    available_balance: float
    initial_margin: float = 0.0
    maint_margin: float = 0.0
    unrealized_pnl: float = 0.0
    fee_maker: float = 0.0                    # configured fee rate, not cumulative fees paid
    fee_taker: float = 0.0                    # configured fee rate, not cumulative fees paid
    balances: list[BalanceView] = field(default_factory=list)
    permissions: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.account_type = normalize_account_type(self.account_type)


@dataclass
class PositionView:
    """Unified position view (native futures, or synthetic spot inventory)."""

    symbol: str
    kind: str                                  # "futures" | "synthetic_spot"
    position_side: PositionSideT
    qty: float                                 # signed for futures, >=0 for spot
    entry_price: float
    mark_price: float | None
    notional: float
    unrealized_pnl: float
    leverage: float = 1.0
    margin_mode: str = "isolated"
    initial_margin: float = 0.0
    maint_margin: float = 0.0
    break_even_price: float | None = None
    liquidation_price: float | None = None     # None until liquidation is modelled
    updated_at: int = 0


@dataclass(frozen=True)
class PositionConfigView:
    """Per-symbol execution settings effective for subsequent position changes."""

    symbol: str
    leverage: float
    margin_mode: str = "cross"
    updated_at: int = 0


class OrderIdGenerator:
    """Deterministic, reproducible order-id source for a single run.

    Backtests must be replayable, so ids are a monotonic counter over a fixed
    prefix — no wall clock, no randomness. Used for both engine ids (``eng-``)
    and client-order-ids (``rt-``); the prefix keeps the two id spaces distinct
    and unique across concurrently-run strategies within a report.
    """

    def __init__(self, prefix: str = "rt") -> None:
        self._prefix = prefix
        self._counter = 0

    def next(self) -> str:
        self._counter += 1
        return f"{self._prefix}-{self._counter:06d}"

    def snapshot(self) -> int:
        return self._counter

    def restore(self, counter: int) -> None:
        if isinstance(counter, bool) or not isinstance(counter, int) or counter < 0:
            raise ValueError("order id checkpoint counter must be non-negative")
        self._counter = counter


# Back-compat alias: the generator used to be client-specific.
ClientOrderIdGenerator = OrderIdGenerator


# Canonical execution facts reuse the existing public snapshot DTOs.  Keeping
# aliases avoids a second set of near-identical event classes at the driver
# boundary while making the internal intent explicit.
FillEvent = FillView
AccountSnapshot = AccountView
PositionSnapshot = PositionView

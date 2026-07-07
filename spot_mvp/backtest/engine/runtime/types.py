"""Frozen contract types for the strategy runtime (ctx.* SDK).

These are the engine-agnostic data types a strategy sees and produces when it
runs on the *imperative* runtime: it calls ``ctx.orders.place(OrderIntent)`` and
reads back ``OrderView`` / ``AccountView`` / ``PositionView`` snapshots. They are
deliberately plain dataclasses (no engine imports) so the same contract can back
a future Binance demo/testnet adapter unchanged — see
``docs/strategy-engine-implementation-plan.md`` §4 and the deep-research report's
``ctx.*`` tables.

Numbers stay ``float`` this increment (the whole engine is float today); the plan
calls for a later, isolated migration to ``Decimal`` — do not widen float usage,
but do not force Decimal here either.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class OrderStatus(str, Enum):
    """Order lifecycle states (superset of Binance spot/futures semantics).

    ``UNKNOWN`` is the critical engine-internal state: a request that timed out
    or returned a 5xx may have *succeeded* on the exchange. A backtest never
    hits it naturally (no network), but the state and its reconcile path are
    kept so the future demo adapter has one defined contract, not two. See the
    deep-research report §"订单生命周期" and §"错误分类".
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
        )


OrderSide = str          # "BUY" | "SELL"
OrderType = str          # "MARKET" | "LIMIT" (STOP variants reserved for later)
PositionSideT = str      # "BOTH" | "LONG" | "SHORT"


@dataclass
class OrderIntent:
    """A strategy's request to trade, expressed through ``ctx.orders.place``.

    Cross-market by design (spot + usdm_futures); the adapter maps it to a
    venue request. This increment's runtime honours MARKET / LIMIT, ``post_only``
    (GTX/maker-only), ``reduce_only`` and ``close_position``; the remaining
    fields are carried for forward-compatibility and validated but not all acted
    on yet (STOP/TP triggers land with the order-type expansion).
    """

    symbol: str
    side: OrderSide
    type: OrderType = "MARKET"
    quantity: float | None = None
    quote_order_qty: float | None = None       # spot MARKET convenience (reserved)
    price: float | None = None                 # required for LIMIT
    trigger_price: float | None = None         # STOP/TP trigger (reserved)
    time_in_force: str | None = None           # GTC | IOC | FOK | GTX | GTD
    post_only: bool = False                    # maker-only; reject if it would cross
    reduce_only: bool = False
    close_position: bool = False
    position_side: PositionSideT = "BOTH"
    leverage: float | None = None
    margin_mode: str | None = None             # isolated | cross
    client_order_id: str | None = None
    tags: list[str] = field(default_factory=list)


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
    reduce_only: bool = False
    close_position: bool = False
    position_side: PositionSideT = "BOTH"
    venue_order_id: str | None = None          # None in backtest
    created_at: int = 0
    updated_at: int = 0
    reject_reason: str = ""
    tags: list[str] = field(default_factory=list)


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "time": self.time,
            "clientOrderId": self.client_order_id,
            "eventType": self.event_type,
            "status": self.status.value,
            "symbol": self.symbol,
            "side": self.side,
            "orderType": self.order_type,
            "price": None if self.price is None else round(self.price, 8),
            "quantity": round(self.quantity, 10),
            "reason": self.reason,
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

    account_type: str                          # "SPOT" | "USDM_FUTURES"
    equity: float
    wallet_balance: float
    available_balance: float
    initial_margin: float = 0.0
    maint_margin: float = 0.0
    unrealized_pnl: float = 0.0
    fee_maker: float = 0.0
    fee_taker: float = 0.0
    balances: list[BalanceView] = field(default_factory=list)
    permissions: list[str] = field(default_factory=list)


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


class ClientOrderIdGenerator:
    """Deterministic, reproducible client-order-id source for a single run.

    Backtests must be replayable, so ids are a monotonic counter over a fixed
    prefix — no wall clock, no randomness. The prefix keeps ids unique across
    concurrently-run strategies within a report.
    """

    def __init__(self, prefix: str = "rt") -> None:
        self._prefix = prefix
        self._counter = 0

    def next(self) -> str:
        self._counter += 1
        return f"{self._prefix}-{self._counter:06d}"

"""``RuntimeContext`` — the single object an imperative strategy is handed.

The strategy only ever touches ``ctx.data`` / ``ctx.account`` / ``ctx.positions``
/ ``ctx.orders``. It never imports the broker, the account, or any Binance SDK —
that is the whole point of the controlled-runtime design (deep-research report
§"总体架构"). ``ctx.orders`` is a thin facade that stamps the current bar time
onto every gateway call so a strategy never has to pass ``now`` itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .orders import BacktestOrderGateway
from .types import FillView, OrderEstimate, OrderIntent, OrderTicket, OrderView
from .providers import AccountProvider, DataProvider, PositionProvider


class OrdersFacade:
    """Time-stamping wrapper over ``BacktestOrderGateway`` for ``ctx.orders``."""

    def __init__(self, gateway: BacktestOrderGateway) -> None:
        self._gateway = gateway
        self._now = 0
        self._last_close = 0.0

    def _advance(self, now: int, close: float = 0.0) -> None:
        self._now = now
        self._last_close = close

    def place(self, intent: OrderIntent | dict[str, Any]) -> OrderTicket:
        """Submit an order; returns a tracking ``OrderTicket`` (final state via ``get``)."""
        return self._gateway.place(
            _coerce_intent(intent),
            now=self._now,
            reference_price=self._last_close,
        )

    def cancel(self, client_order_id: str) -> bool:
        return self._gateway.cancel(client_order_id, now=self._now)

    def cancel_all(self, symbol: str | None = None) -> int:
        return self._gateway.cancel_all(symbol, now=self._now)

    def open_orders(self, symbol: str | None = None) -> list[OrderView]:
        return self._gateway.open_orders(symbol)

    def open_order_count(self, symbol: str | None = None) -> int:
        return self._gateway.open_order_count(symbol)

    def get(self, client_order_id: str) -> OrderView | None:
        return self._gateway.get(client_order_id)

    def fills(self, client_order_id: str | None = None) -> list[FillView]:
        """Executions so far (optionally for one order's client id)."""
        return self._gateway.fills(client_order_id)

    def estimate(self, intent: OrderIntent | dict[str, Any], *, price: float | None = None,
                 is_maker: bool = False) -> OrderEstimate:
        """Dry-run an order's cost at ``price`` (defaults to the current close)."""
        ref = price if price is not None else self._last_close
        return self._gateway.estimate(_coerce_intent(intent), ref, is_maker=is_maker)

    def next_client_order_id(self) -> str:
        return self._gateway.next_client_order_id()


@dataclass
class RuntimeContext:
    """What a strategy sees at one decision point (the current bar close)."""

    data: DataProvider
    account: AccountProvider
    positions: PositionProvider
    orders: OrdersFacade
    symbol: str
    instrument_type: str
    params: dict[str, Any]

    @property
    def now(self) -> int:
        return self.data.now

    @property
    def index(self) -> int:
        return self.data.index


# camelCase keys (as in the report examples) mapped to OrderIntent fields.
_INTENT_ALIASES = {
    "quoteOrderQty": "quote_order_qty",
    "triggerPrice": "trigger_price",
    "timeInForce": "time_in_force",
    "postOnly": "post_only",
    "reduceOnly": "reduce_only",
    "closePosition": "close_position",
    "positionSide": "position_side",
    "marginMode": "margin_mode",
    "clientOrderId": "client_order_id",
}


def _coerce_intent(intent: OrderIntent | dict[str, Any]) -> OrderIntent:
    """Accept an ``OrderIntent`` or a (camelCase-friendly) dict from a strategy."""
    if isinstance(intent, OrderIntent):
        return intent
    if not isinstance(intent, dict):
        raise TypeError("ctx.orders.place expects an OrderIntent or a dict")
    kwargs = {_INTENT_ALIASES.get(k, k): v for k, v in intent.items()}
    return OrderIntent(**kwargs)

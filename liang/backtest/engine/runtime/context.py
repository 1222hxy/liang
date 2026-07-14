"""``RuntimeContext`` — the single object an imperative strategy is handed.

The strategy only ever touches ``ctx.data`` / ``ctx.account`` / ``ctx.positions``
/ ``ctx.orders`` / ``ctx.universe``. It never imports the broker, account, or an
exchange SDK — that is the controlled-runtime boundary. ``ctx.orders`` stamps
the current bar time onto gateway calls; ``ctx.universe`` can narrow the static
preloaded candidate pool without changing which market data remains readable.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterator, Mapping, MutableMapping
from dataclasses import dataclass, field, fields
from typing import Any, Callable, Sequence

from .contracts import AccountRead, DataRead, OrderGatewayLike, PositionRead
from .scheduler import RuntimeScheduler
from .types import (
    FillView,
    OrderEstimate,
    OrderIntent,
    OrderTicket,
    OrderView,
    PositionConfigView,
    PositionView,
)
from .universe import RuntimeUniverse


class StrategyState(MutableMapping[str, Any]):
    """JSON-native per-strategy state with explicit snapshot/restore support."""

    def __init__(self, initial: dict[str, Any] | None = None) -> None:
        self._values: dict[str, Any] = {}
        if initial:
            self.update(initial)

    def __getitem__(self, key: str) -> Any:
        return self._values[key]

    def __setitem__(self, key: str, value: Any) -> None:
        if not isinstance(key, str):
            raise TypeError("ctx.state keys must be strings for JSON persistence")
        try:
            _validate_json_native(value, path=f"ctx.state[{key!r}]")
        except (TypeError, ValueError) as exc:
            raise TypeError(
                f"ctx.state[{key!r}] must be JSON serializable: {exc}"
            ) from exc
        self._values[key] = value

    def __delitem__(self, key: str) -> None:
        del self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def snapshot(self) -> dict[str, Any]:
        """Return a detached, strict-JSON snapshot of the current state."""
        try:
            _validate_json_native(self._values, path="ctx.state")
            encoded = json.dumps(
                self._values,
                allow_nan=False,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        except (TypeError, ValueError) as exc:
            raise TypeError(
                f"ctx.state snapshot must be JSON serializable: {exc}"
            ) from exc
        return json.loads(encoded)

    def restore(self, snapshot: Mapping[str, Any]) -> None:
        """Replace state in-place from a strict-JSON mapping snapshot."""
        if not isinstance(snapshot, Mapping):
            raise TypeError("ctx.state restore expects a JSON object")
        candidate = dict(snapshot)
        try:
            _validate_json_native(candidate, path="ctx.state")
            encoded = json.dumps(
                candidate,
                allow_nan=False,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        except (TypeError, ValueError) as exc:
            raise TypeError(
                f"ctx.state restore expects JSON-serializable values: {exc}"
            ) from exc
        restored = json.loads(encoded)
        self._values.clear()
        self._values.update(restored)


def _validate_json_native(
    value: Any,
    *,
    path: str,
    seen: set[int] | None = None,
) -> None:
    """Reject values whose JSON round-trip would change their Python shape."""
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains a non-finite number")
        return
    if seen is None:
        seen = set()
    if isinstance(value, list):
        identity = id(value)
        if identity in seen:
            raise ValueError(f"{path} contains a reference cycle")
        seen.add(identity)
        try:
            for index, item in enumerate(value):
                _validate_json_native(item, path=f"{path}[{index}]", seen=seen)
        finally:
            seen.remove(identity)
        return
    if isinstance(value, dict):
        identity = id(value)
        if identity in seen:
            raise ValueError(f"{path} contains a reference cycle")
        seen.add(identity)
        try:
            for key, item in value.items():
                if not isinstance(key, str):
                    raise TypeError(f"{path} contains a non-string object key")
                _validate_json_native(
                    item,
                    path=f"{path}[{key!r}]",
                    seen=seen,
                )
        finally:
            seen.remove(identity)
        return
    raise TypeError(f"{path} contains unsupported type {type(value).__name__}")


class OrdersFacade:
    """Time-stamping wrapper over any runtime order gateway."""

    def __init__(self, gateway: OrderGatewayLike) -> None:
        self._gateway = gateway
        self._now = 0
        self._last_close: dict[str, float] = {}
        self._primary_symbol = ""

    def _advance(self, now: int, close: float | dict[str, float] = 0.0,
                 primary_symbol: str = "") -> None:
        self._now = now
        if isinstance(close, dict):
            self._last_close = {str(key).upper(): float(value) for key, value in close.items()}
        elif primary_symbol:
            self._last_close = {str(primary_symbol).upper(): float(close)}
        else:
            self._last_close = {"": float(close)}
        self._primary_symbol = str(primary_symbol).upper()
        update_marks = getattr(self._gateway, "set_mark_prices", None)
        if callable(update_marks):
            update_marks(self._last_close)
        refresh_risk = getattr(self._gateway, "refresh_risk_snapshot", None)
        if callable(refresh_risk):
            refresh_risk(now=self._now)

    def _reference_price(self, intent: OrderIntent) -> float:
        symbol = str(intent.symbol or self._primary_symbol).upper()
        return self._last_close.get(symbol, self._last_close.get("", 0.0))

    def place(self, intent: OrderIntent | dict[str, Any]) -> OrderTicket:
        """Submit an order; returns a tracking ``OrderTicket`` (final state via ``get``)."""
        normalized = _coerce_intent(intent)
        return self._gateway.place(
            normalized,
            now=self._now,
            reference_price=self._reference_price(normalized),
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
        normalized = _coerce_intent(intent)
        ref = price if price is not None else self._reference_price(normalized)
        if ref <= 0:
            raise ValueError("reference price is unavailable for the requested symbol")
        return self._gateway.estimate(normalized, ref, is_maker=is_maker)

    def next_client_order_id(self) -> str:
        return self._gateway.next_client_order_id()

    def reference_price(self, symbol: str | None = None) -> float:
        """Current decision price for a symbol, or zero when not yet available."""
        target = str(symbol or self._primary_symbol).upper()
        return self._last_close.get(target, self._last_close.get("", 0.0))

    def position_config(self, symbol: str | None = None) -> PositionConfigView:
        target = str(symbol or self._primary_symbol).upper()
        return self._gateway.position_config(target)

    def set_leverage(
        self,
        leverage: float,
        symbol: str | None = None,
    ) -> PositionConfigView:
        target = str(symbol or self._primary_symbol).upper()
        return self._gateway.set_leverage(target, leverage, now=self._now)

    def _set_active_symbols(self, symbols: tuple[str, ...]) -> bool:
        setter = getattr(self._gateway, "set_active_symbols", None)
        if not callable(setter):
            return False
        setter(symbols)
        return True


class PositionsFacade(PositionRead):
    """Unified position reads and target-based portfolio commands.

    A target is always translated into an ``OrderIntent`` and routed through the
    normal order gateway. This keeps matching, risk, adapter safety, and audit
    behavior identical to direct ``ctx.orders`` usage.
    """

    def __init__(
        self,
        provider: PositionRead,
        orders: OrdersFacade,
        account: AccountRead,
        primary_symbol: str,
        events: list[dict[str, Any]] | None = None,
        now: Callable[[], int] | None = None,
    ) -> None:
        self._provider = provider
        self._orders = orders
        self._account = account
        self._primary_symbol = str(primary_symbol).upper()
        self._events = events
        self._now = now or (lambda: 0)

    def list(self) -> list[PositionView]:
        return self._provider.list()

    def get(
        self,
        symbol: str | None = None,
        side: str | None = None,
    ) -> PositionView | None:
        return self._provider.get(symbol, side)

    def net_exposure(self, quote_asset: str = "USDT") -> float:
        return self._provider.net_exposure(quote_asset)

    def config(self, symbol: str | None = None) -> PositionConfigView:
        target = self._symbol(symbol)
        position = self.get(target)
        configured = self._orders.position_config(target)
        if position is None:
            return configured
        return PositionConfigView(
            symbol=target,
            leverage=(
                configured.leverage
                if configured.updated_at > 0
                else position.leverage
            ),
            margin_mode=position.margin_mode,
            updated_at=max(position.updated_at, configured.updated_at),
        )

    def set_leverage(
        self,
        leverage: float,
        symbol: str | None = None,
    ) -> PositionConfigView:
        target = self._symbol(symbol)
        if self._orders.open_order_count(target):
            raise RuntimeError(
                f"cannot change leverage for {target} while it has active orders"
            )
        before = self.config(target)
        updated = self._orders.set_leverage(leverage, target)
        if self._events is not None:
            self._events.append({
                "type": "position_config",
                "time": self._now(),
                "symbol": updated.symbol,
                "field": "leverage",
                "previous": before.leverage,
                "value": updated.leverage,
                "marginMode": updated.margin_mode,
            })
        return updated

    def target_quantity(
        self,
        quantity: float,
        symbol: str | None = None,
        *,
        order_type: str = "MARKET",
        price: float | None = None,
        leverage: float | None = None,
        tags: Sequence[str] = (),
    ) -> OrderTicket | None:
        target = self._symbol(symbol)
        desired = _finite_number(quantity, "target quantity")
        current_view = self.get(target)
        current = current_view.qty if current_view is not None else 0.0
        delta = desired - current
        if abs(delta) <= 1e-12:
            return None
        if self._orders.open_order_count(target):
            raise RuntimeError(
                f"cannot target {target} while it has active orders; cancel or wait first"
            )
        effective_leverage = (
            self.set_leverage(leverage, target).leverage
            if leverage is not None
            else self.config(target).leverage
        )
        reducing = (
            current != 0
            and desired * current >= 0
            and abs(desired) < abs(current)
        )
        return self._orders.place(OrderIntent(
            symbol=target,
            side="BUY" if delta > 0 else "SELL",
            type=order_type,
            quantity=abs(delta),
            price=price,
            reduce_only=reducing,
            leverage=effective_leverage,
            tags=list(tags) or ["position-target"],
        ))

    def target_value(
        self,
        value: float,
        symbol: str | None = None,
        **kwargs: Any,
    ) -> OrderTicket | None:
        target = self._symbol(symbol)
        desired_value = _finite_number(value, "target value")
        mark = self._orders.reference_price(target)
        if mark <= 0:
            raise ValueError(f"reference price is unavailable for {target}")
        return self.target_quantity(desired_value / mark, target, **kwargs)

    def target_percent(
        self,
        percent: float,
        symbol: str | None = None,
        **kwargs: Any,
    ) -> OrderTicket | None:
        fraction = _finite_number(percent, "target percent")
        return self.target_value(self._account.equity * fraction, symbol, **kwargs)

    def target_portfolio(
        self,
        targets: Mapping[str, float],
        *,
        leverage: float | Mapping[str, float] | None = None,
        tags: Sequence[str] = (),
    ) -> list[OrderTicket]:
        """Target signed equity fractions, reducing exposure before increasing it."""
        if not isinstance(targets, Mapping):
            raise TypeError("position portfolio targets must be a symbol mapping")
        normalized = {
            self._symbol(symbol): _finite_number(value, f"target for {symbol}")
            for symbol, value in targets.items()
        }
        leverage_by_symbol = (
            {
                self._symbol(symbol): _finite_number(
                    value, f"leverage for {symbol}"
                )
                for symbol, value in leverage.items()
            }
            if isinstance(leverage, Mapping)
            else None
        )
        current = {view.symbol: view.qty for view in self.list()}
        changes: list[tuple[bool, str, float]] = []
        for symbol, fraction in normalized.items():
            mark = self._orders.reference_price(symbol)
            if mark <= 0:
                raise ValueError(f"reference price is unavailable for {symbol}")
            desired = self._account.equity * fraction / mark
            old = current.get(symbol, 0.0)
            reducing = old != 0 and desired * old >= 0 and abs(desired) < abs(old)
            changes.append((not reducing, symbol, desired))
        tickets: list[OrderTicket] = []
        for _increasing, symbol, desired in sorted(changes):
            symbol_leverage = (
                leverage_by_symbol.get(symbol)
                if leverage_by_symbol is not None
                else leverage
            )
            ticket = self.target_quantity(
                desired,
                symbol,
                leverage=symbol_leverage,
                tags=tags or ("portfolio-target",),
            )
            if ticket is not None:
                tickets.append(ticket)
        return tickets

    def close(
        self,
        symbol: str | None = None,
        *,
        tags: Sequence[str] = (),
    ) -> OrderTicket | None:
        return self.target_quantity(0.0, symbol, tags=tags or ("position-close",))

    def _symbol(self, symbol: str | None) -> str:
        target = str(symbol or self._primary_symbol).strip().upper()
        if not target:
            raise ValueError("position symbol cannot be empty")
        return target


@dataclass
class RuntimeContext:
    """What a strategy sees at one decision point (the current bar close)."""

    data: DataRead
    account: AccountRead
    positions: PositionRead
    orders: OrdersFacade
    symbol: str
    instrument_type: str
    params: dict[str, Any]
    risk: Any | None = None
    state: StrategyState = field(default_factory=StrategyState)
    scheduler: RuntimeScheduler = field(default_factory=RuntimeScheduler)
    candidate_symbols: Sequence[str] = field(default_factory=tuple, repr=False)
    runtime_events: list[dict[str, Any]] = field(
        default_factory=list,
        init=False,
        repr=False,
    )
    universe: RuntimeUniverse = field(init=False)
    _callbacks: dict[str, list[Callable[[Any, Any], None]]] = field(
        default_factory=lambda: {"fill": [], "order_update": []},
        init=False,
        repr=False,
    )

    def __post_init__(self) -> None:
        candidates = (
            (self.candidate_symbols,)
            if isinstance(self.candidate_symbols, str)
            else tuple(self.candidate_symbols)
        ) or (self.symbol,)
        self.universe = RuntimeUniverse(
            candidates,
            state=self.state,
            events=self.runtime_events,
            now=lambda: self.now,
            apply_active=self.orders._set_active_symbols,
        )
        if not isinstance(self.positions, PositionsFacade):
            self.positions = PositionsFacade(
                self.positions,
                self.orders,
                self.account,
                self.symbol,
                events=self.runtime_events,
                now=lambda: self.now,
            )

    @property
    def now(self) -> int:
        return self.data.now

    @property
    def index(self) -> int:
        return self.data.index

    def on(self, event: str, callback: Callable[[Any, Any], None]) -> None:
        """Append a synchronous ``fill`` or ``order_update`` callback."""
        name = str(event).strip().lower()
        if name not in self._callbacks:
            raise ValueError("ctx.on event must be 'fill' or 'order_update'")
        if not callable(callback):
            raise TypeError("ctx.on callback must be callable")
        self._callbacks[name].append(callback)

    def callbacks(self, event: str) -> tuple[Callable[[Any, Any], None], ...]:
        return tuple(self._callbacks.get(event, ()))

    @property
    def has_callbacks(self) -> bool:
        return any(self._callbacks.values())


# camelCase keys (as in the report examples) mapped to OrderIntent fields.
_INTENT_ALIASES = {
    "quoteOrderQty": "quote_order_qty",
    "triggerPrice": "trigger_price",
    "activationPrice": "activation_price",
    "callbackRate": "callback_rate",
    "workingType": "working_type",
    "timeInForce": "time_in_force",
    "postOnly": "post_only",
    "reduceOnly": "reduce_only",
    "closePosition": "close_position",
    "positionSide": "position_side",
    "marginMode": "margin_mode",
    "clientOrderId": "client_order_id",
}
_INTENT_FIELDS = frozenset(field.name for field in fields(OrderIntent))


def _coerce_intent(intent: OrderIntent | dict[str, Any]) -> OrderIntent:
    """Accept an ``OrderIntent`` or a (camelCase-friendly) dict from a strategy."""
    if isinstance(intent, OrderIntent):
        return intent
    if not isinstance(intent, dict):
        raise TypeError("ctx.orders.place expects an OrderIntent or a dict")
    unknown = sorted(
        key for key in intent
        if _INTENT_ALIASES.get(key, key) not in _INTENT_FIELDS
    )
    if unknown:
        supported = ", ".join(sorted(_INTENT_FIELDS))
        names = ", ".join(unknown)
        raise TypeError(
            f"ctx.orders received unknown order field(s): {names}. "
            f"Supported fields: {supported}"
        )
    kwargs = {_INTENT_ALIASES.get(k, k): v for k, v in intent.items()}
    return OrderIntent(**kwargs)


def _finite_number(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise TypeError(f"{name} must be a number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number

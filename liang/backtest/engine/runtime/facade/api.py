"""Script-style strategy façade over the single-symbol runtime.

Free functions a strategy author calls — ``order_target_value``, ``history``,
``set_universe``, ``run_daily`` — bound to one live ``RuntimeContext`` per run.
Every order function normalizes to a signed *delta* and calls the existing
``ctx.orders.place(OrderIntent)``; the gateway infers open / add / reduce / close
/ flip from the delta's side and size (see ``orders.py``). Nothing here touches
the broker, the account, or any exchange SDK — the façade only speaks ``ctx``.

Single-symbol only: ``set_universe`` with more than one symbol raises, and the
stock-market helpers (fundamentals, index/industry membership) raise
``NotImplementedError`` — this is a Binance crypto runtime, not a stock backtest.
"""

from __future__ import annotations

import datetime as _dt
from typing import Any, Callable, Sequence

from ..context import StrategyState
from ..scheduler import parse_utc_time
from ..types import OrderIntent, OrderStatus


_raw_get = object.__getattribute__
_raw_set = object.__setattr__


class _OpaqueFacadeObject:
    """Hide implementation references from ordinary strategy attribute access."""

    __slots__ = ()

    def __getattribute__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError("private façade state is not exposed to strategies")
        return _raw_get(self, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            raise AttributeError("private façade state is not writable by strategies")
        _raw_set(self, name, value)


class _FacadeCallable(_OpaqueFacadeObject):
    """Callable proxy that does not expose a runtime bound method via ``__self__``."""

    __slots__ = ("_callback",)

    def __init__(self, callback: Callable[..., Any]) -> None:
        _raw_set(self, "_callback", callback)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        callback = _raw_get(self, "_callback")
        return callback(*args, **kwargs)


class _G(_OpaqueFacadeObject):
    """Mutable cross-bar state bag (``context.g`` / global ``g``)."""

    __slots__ = ("_state",)

    def __init__(self, state: StrategyState) -> None:
        _raw_set(self, "_state", state)

    def bind(self, state: StrategyState) -> None:
        current = _raw_get(self, "_state")
        for key, value in current.items():
            if key not in state:
                state[key] = value
        _raw_set(self, "_state", state)

    def __getitem__(self, key: str) -> Any:
        return _raw_get(self, "_state")[key]

    def __setitem__(self, key: str, value: Any) -> None:
        _raw_get(self, "_state")[key] = value

    def __delitem__(self, key: str) -> None:
        del _raw_get(self, "_state")[key]

    def __iter__(self):
        return iter(_raw_get(self, "_state"))

    def __len__(self) -> int:
        return len(_raw_get(self, "_state"))

    def __getattribute__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError("private façade state is not exposed to strategies")
        try:
            return _raw_get(self, "_state")[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            raise AttributeError("private façade state is not writable by strategies")
        _raw_get(self, "_state")[name] = value

    def __delattr__(self, name: str) -> None:
        if name.startswith("_"):
            raise AttributeError("private façade state is not writable by strategies")
        try:
            del _raw_get(self, "_state")[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


class _Log(_OpaqueFacadeObject):
    """Minimal ``log.info/warn/error`` sink; messages are collected, not printed."""

    __slots__ = ("_records",)

    def __init__(self) -> None:
        _raw_set(self, "_records", [])

    @property
    def records(self) -> list[tuple[str, str]]:
        return list(_raw_get(self, "_records"))

    def info(self, *args: Any) -> None:
        _log_emit(self, "info", args)

    def warn(self, *args: Any) -> None:
        _log_emit(self, "warn", args)

    def warning(self, *args: Any) -> None:
        _log_emit(self, "warn", args)

    def error(self, *args: Any) -> None:
        _log_emit(self, "error", args)

    def debug(self, *args: Any) -> None:
        _log_emit(self, "debug", args)


def _log_emit(log: _Log, level: str, args: tuple[Any, ...]) -> None:
    _raw_get(log, "_records").append((level, " ".join(str(a) for a in args)))


class _BarData(_OpaqueFacadeObject):
    """What ``handle_data(context, data)`` sees for the current bar per symbol."""

    __slots__ = ("_bar",)

    def __init__(self, bar: dict[str, Any]) -> None:
        _raw_set(self, "_bar", dict(bar))

    def __getitem__(self, key: str) -> float:
        return float(_raw_get(self, "_bar")[key])

    @property
    def close(self) -> float:
        return float(_raw_get(self, "_bar")["close"])

    @property
    def open(self) -> float:  # noqa: A003 - market field name
        return float(_raw_get(self, "_bar")["open"])

    @property
    def high(self) -> float:
        return float(_raw_get(self, "_bar")["high"])

    @property
    def low(self) -> float:
        return float(_raw_get(self, "_bar")["low"])

    @property
    def volume(self) -> float:
        return float(_raw_get(self, "_bar").get("volume", 0.0))


class _PositionObj(_OpaqueFacadeObject):
    """Position view (``total_amount`` is **signed** for futures long/short)."""

    __slots__ = ("_total_amount", "_avg_cost", "_price", "_value", "_side")

    def __init__(self, view: Any) -> None:
        _raw_set(self, "_total_amount", float(view.qty))
        _raw_set(self, "_avg_cost", float(view.entry_price))
        _raw_set(self, "_price", float(view.mark_price or 0.0))
        _raw_set(self, "_value", float(view.notional))
        _raw_set(self, "_side", str(view.position_side))

    @property
    def total_amount(self) -> float:
        return _raw_get(self, "_total_amount")

    @property
    def avg_cost(self) -> float:
        return _raw_get(self, "_avg_cost")

    @property
    def price(self) -> float:
        return _raw_get(self, "_price")

    @property
    def value(self) -> float:
        return _raw_get(self, "_value")

    @property
    def side(self) -> str:
        return _raw_get(self, "_side")


class _Portfolio(_OpaqueFacadeObject):
    """``context.portfolio`` — equity, cash and the single open position."""

    __slots__ = ("_total_value", "_available_cash", "_positions")

    def __init__(self, ctx: Any) -> None:
        _raw_set(self, "_total_value", float(ctx.account.equity))
        _raw_set(self, "_available_cash", float(ctx.account.available_balance))
        view = ctx.positions.get()
        positions = {view.symbol: _PositionObj(view)} if view is not None else {}
        _raw_set(self, "_positions", positions)

    @property
    def total_value(self) -> float:
        return _raw_get(self, "_total_value")

    @property
    def available_cash(self) -> float:
        return _raw_get(self, "_available_cash")

    @property
    def positions(self) -> dict[str, _PositionObj]:
        return dict(_raw_get(self, "_positions"))

    @property
    def long_positions(self) -> dict[str, _PositionObj]:
        return {k: p for k, p in self.positions.items() if p.total_amount > 0}

    @property
    def short_positions(self) -> dict[str, _PositionObj]:
        return {k: p for k, p in self.positions.items() if p.total_amount < 0}


class _Context(_OpaqueFacadeObject):
    """``context`` handed to ``initialize`` / ``handle_data`` / scheduled funcs."""

    __slots__ = ("_runtime", "g")

    def __init__(self, runtime: "FacadeRuntime") -> None:
        _raw_set(self, "_runtime", runtime)
        _raw_set(self, "g", runtime.g)

    @property
    def portfolio(self) -> _Portfolio:
        runtime = _raw_get(self, "_runtime")
        return _Portfolio(runtime.ctx)

    @property
    def current_dt(self) -> _dt.datetime:
        runtime = _raw_get(self, "_runtime")
        return _dt.datetime.fromtimestamp(runtime.ctx.now, _dt.timezone.utc)

    @property
    def previous_date(self) -> _dt.date:
        runtime = _raw_get(self, "_runtime")
        return _dt.datetime.fromtimestamp(runtime.ctx.now, _dt.timezone.utc).date()

    @property
    def universe(self) -> list[str]:
        runtime = _raw_get(self, "_runtime")
        return [runtime.universe] if runtime.universe else []


class FacadeRuntime:
    """Per-run façade state: the live ctx, script globals, and the schedule table."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        self.g = _G(StrategyState())
        self.params = params or {}
        self.universe: str = ""
        self.log = _Log()
        self._ctx: Any = None
        self._context = _Context(self)
        self._pending_schedules: list[tuple[str, Callable[[Any], None], int, str]] = []

    # --- runner glue -----------------------------------------------------
    def bind(self, ctx: Any) -> None:
        ctx_symbol = _normalize_symbol(ctx.symbol)
        if self.universe and self.universe != ctx_symbol:
            raise ValueError(
                f"strategy universe {self.universe!r} does not match "
                f"runtime symbol {ctx_symbol!r}"
            )
        self._ctx = ctx
        if not self.universe:
            self.universe = ctx_symbol
        state = getattr(ctx, "state", None)
        if state is not None:
            _G.bind(self.g, state)
        if self._pending_schedules:
            pending = self._pending_schedules
            self._pending_schedules = []
            for kind, func, day, when in pending:
                self._register_schedule(kind, func, day, when)

    @property
    def ctx(self) -> Any:
        if self._ctx is None:
            raise RuntimeError("facade order/data function called before the bar loop started")
        return self._ctx

    @property
    def context(self) -> _Context:
        return self._context

    def current_data(self) -> dict[str, _BarData]:
        return {self.universe: _BarData(dict(self.ctx.data.current_bar()))}

    # --- helpers ---------------------------------------------------------
    def _price(self) -> float:
        p = self.ctx.data.value("close")
        return float(p) if p else 0.0

    def _cur_qty(self, security: str) -> float:
        symbol = self._check_symbol(security)
        view = self.ctx.positions.get(symbol)
        quantity = float(view.qty) if view is not None else 0.0
        for order in self.ctx.orders.open_orders(symbol):
            remaining = max(float(order.orig_qty) - float(order.executed_qty), 0.0)
            if str(order.side).upper() == "BUY":
                quantity += remaining
            elif str(order.side).upper() == "SELL":
                quantity -= remaining
        return quantity

    def _check_symbol(self, security: str) -> str:
        symbol = _normalize_symbol(security)
        if symbol != self.universe:
            raise ValueError(
                f"security {symbol!r} is not the runtime symbol {self.universe!r} "
                f"(single-symbol crypto runtime)"
            )
        return symbol

    def _place_delta(self, security: str, delta: float) -> Any:
        symbol = self._check_symbol(security)
        if abs(delta) <= 1e-15:
            return None
        side = "BUY" if delta > 0 else "SELL"
        ticket = self.ctx.orders.place(OrderIntent(
            symbol=symbol, side=side, type="MARKET", quantity=abs(delta), tags=["script"]))
        if not ticket.accepted or ticket.status is OrderStatus.REJECTED:
            message = (
                f"order rejected for {symbol}: "
                f"{ticket.reject_reason or ticket.status.value}"
            )
            self.log.error(message)
            raise RuntimeError(message)
        return ticket

    # --- order façade (all reduce to a signed delta) ---------------------
    def order(self, security: str, amount: float) -> Any:
        return self._place_delta(security, float(amount))

    def order_value(self, security: str, value: float) -> Any:
        price = self._price()
        if price <= 0:
            return None
        return self._place_delta(security, float(value) / price)

    def order_target(self, security: str, amount: float) -> Any:
        return self._place_delta(security, float(amount) - self._cur_qty(security))

    def order_target_value(self, security: str, value: float) -> Any:
        price = self._price()
        if price <= 0:
            return None
        target = float(value) / price
        return self._place_delta(security, target - self._cur_qty(security))

    def order_percent(self, security: str, percent: float) -> Any:
        price = self._price()
        if price <= 0:
            return None
        value = float(percent) * self.context.portfolio.total_value
        return self._place_delta(security, value / price)

    def order_target_percent(self, security: str, percent: float) -> Any:
        price = self._price()
        if price <= 0:
            return None
        target = (float(percent) * self.context.portfolio.total_value) / price
        return self._place_delta(security, target - self._cur_qty(security))

    # --- data façade -----------------------------------------------------
    def history(self, security: str, count: int, field: str = "close",
                unit: str | None = None) -> list[float]:
        self._check_symbol(security)
        normalized_count = int(count)
        if normalized_count <= 0:
            raise ValueError("history count must be positive")
        bars = self.ctx.data.bars(timeframe=unit, limit=normalized_count)
        return [float(b[field]) for b in bars if field in b]

    def attribute_history(self, security: str, count: int,
                          fields: Sequence[str] = ("close",),
                          unit: str | None = None) -> dict[str, list[float]]:
        self._check_symbol(security)
        normalized_count = int(count)
        if normalized_count <= 0:
            raise ValueError("attribute_history count must be positive")
        bars = self.ctx.data.bars(timeframe=unit, limit=normalized_count)
        return {f: [float(b[f]) for b in bars if f in b] for f in fields}

    def get_current_data(self) -> dict[str, _BarData]:
        return self.current_data()

    # --- universe / scheduling ------------------------------------------
    def set_universe(self, security: str | Sequence[str]) -> None:
        syms = [_normalize_symbol(symbol) for symbol in _as_symbol_list(security)]
        if len(syms) > 1:
            raise ValueError(
                f"Liang runtime is single-symbol; set_universe got {len(syms)} symbols: {syms}"
            )
        if syms:
            if self._ctx is not None:
                ctx_symbol = _normalize_symbol(self._ctx.symbol)
                if syms[0] != ctx_symbol:
                    raise ValueError(
                        f"strategy universe {syms[0]!r} does not match "
                        f"runtime symbol {ctx_symbol!r}"
                    )
            self.universe = syms[0]

    def set_benchmark(self, security: str) -> None:
        # Accepted for source compatibility; a single-symbol runtime has no
        # separate benchmark to track.
        return None

    def run_daily(self, func: Callable[[Any], None], time: str = "every_bar") -> None:
        when = _normalize_schedule_time(time, allow_every_bar=True, api="run_daily")
        self._schedule("daily", func, 1, when)

    def run_weekly(self, func: Callable[[Any], None], weekday: int = 1, time: str = "00:00") -> None:
        when = _normalize_schedule_time(time, allow_every_bar=False, api="run_weekly")
        self._schedule("weekly", func, weekday, when)

    def run_monthly(self, func: Callable[[Any], None], monthday: int = 1, time: str = "00:00") -> None:
        when = _normalize_schedule_time(time, allow_every_bar=False, api="run_monthly")
        self._schedule("monthly", func, monthday, when)

    def _schedule(
        self,
        kind: str,
        func: Callable[[Any], None],
        day: int,
        when: str,
    ) -> None:
        if not callable(func):
            raise TypeError(f"run_{kind} expects a callable")
        if self._ctx is None:
            self._pending_schedules.append((kind, func, day, when))
            return
        self._register_schedule(kind, func, day, when)

    def _register_schedule(
        self,
        kind: str,
        func: Callable[[Any], None],
        day: int,
        when: str,
    ) -> None:
        callback = lambda _ctx, fn=func: fn(self.context)
        if kind == "daily":
            self.ctx.scheduler.run_daily(callback, time=when)
        elif kind == "weekly":
            self.ctx.scheduler.run_weekly(callback, weekday=day, time=when)
        else:
            self.ctx.scheduler.run_monthly(callback, monthday=day, time=when)


def _as_symbol_list(security: str | Sequence[str]) -> list[str]:
    if isinstance(security, str):
        return [security]
    return [str(s) for s in security]


def _normalize_symbol(symbol: Any) -> str:
    normalized = str(symbol).strip().upper()
    if not normalized:
        raise ValueError("security symbol cannot be empty")
    return normalized


def _normalize_schedule_time(
    value: Any,
    *,
    allow_every_bar: bool,
    api: str,
) -> str:
    if not isinstance(value, str):
        expected = "'every_bar' or strict UTC 'HH:MM'" if allow_every_bar else "strict UTC 'HH:MM'"
        raise ValueError(f"{api} time must be {expected}")
    normalized = value.strip()
    if allow_every_bar and normalized.lower() == "every_bar":
        return "every_bar"
    try:
        parse_utc_time(normalized)
    except ValueError as exc:
        raise ValueError(f"invalid {api} time {value!r}; expected UTC 'HH:MM'") from exc
    return normalized


def _stock_stub(name: str) -> Callable[..., Any]:
    def _raise(*_args: Any, **_kwargs: Any) -> Any:
        raise NotImplementedError(
            f"{name} is unavailable in the Liang single-symbol crypto runtime"
        )
    _raise.__name__ = name
    return _raise


# Stock-market APIs a script might call; unsupported here, fail loudly.
_STOCK_STUBS = (
    "get_fundamentals", "get_index_stocks", "get_industry_stocks", "get_industry",
    "get_concept_stocks", "get_all_securities", "get_security_info", "get_index_weights",
    "run_query", "get_extras", "get_fundamentals_continuously", "get_billboard_list",
)


def build_namespace(runtime: FacadeRuntime) -> dict[str, Any]:
    """Names injected into a strategy ``.py`` file's global namespace."""
    ns: dict[str, Any] = {
        "g": runtime.g,
        "log": runtime.log,
        # order façade
        "order": _FacadeCallable(runtime.order),
        "order_value": _FacadeCallable(runtime.order_value),
        "order_target": _FacadeCallable(runtime.order_target),
        "order_target_value": _FacadeCallable(runtime.order_target_value),
        "order_percent": _FacadeCallable(runtime.order_percent),
        "order_target_percent": _FacadeCallable(runtime.order_target_percent),
        # data façade
        "history": _FacadeCallable(runtime.history),
        "attribute_history": _FacadeCallable(runtime.attribute_history),
        "get_current_data": _FacadeCallable(runtime.get_current_data),
        # universe / scheduling
        "set_universe": _FacadeCallable(runtime.set_universe),
        "set_benchmark": _FacadeCallable(runtime.set_benchmark),
        "run_daily": _FacadeCallable(runtime.run_daily),
        "run_weekly": _FacadeCallable(runtime.run_weekly),
        "run_monthly": _FacadeCallable(runtime.run_monthly),
    }
    for name in _STOCK_STUBS:
        ns[name] = _FacadeCallable(_stock_stub(name))
    return ns

"""Script-style strategy façade over the runtime.

Free functions a strategy author calls — ``order_target_value``, ``history``,
``set_universe``, ``set_active_universe``, ``run_daily`` — bound to one live
``RuntimeContext`` per run.
Every order function normalizes to a signed *delta* and calls the existing
``ctx.orders.place(OrderIntent)``; the gateway infers open / add / reduce / close
/ flip from the delta's side and size (see ``orders.py``). Nothing here touches
the broker, the account, or any exchange SDK — the façade only speaks ``ctx``.

The stock-market helpers (fundamentals, index/industry membership) raise
``NotImplementedError`` — this is a crypto runtime, not a stock backtest.
"""

from __future__ import annotations

import datetime as _dt
import math
from typing import Any, Callable, Mapping, Sequence

from ..context import StrategyState
from ..scheduler import parse_utc_time
from ..types import OrderIntent, OrderStatus


_raw_get = object.__getattribute__
_raw_set = object.__setattr__
_MAX_CUSTOM_SERIES = 16
_STRATEGY_CONFIG_KEYS = {
    "market": "market",
    "leverage": "leverage",
    "margin_mode": "marginMode",
    "max_position_fraction": "capitalFraction",
    "max_total_exposure": "maxTotalExposure",
}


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
        return _bar_field(self, key)

    @property
    def close(self) -> float:
        return _bar_field(self, "close")

    @property
    def open(self) -> float:  # noqa: A003 - market field name
        return _bar_field(self, "open")

    @property
    def high(self) -> float:
        return _bar_field(self, "high")

    @property
    def low(self) -> float:
        return _bar_field(self, "low")

    @property
    def volume(self) -> float:
        return float(_raw_get(self, "_bar").get("volume", 0.0))

    @property
    def stale(self) -> bool:
        return bool(_raw_get(self, "_bar").get("stale", False))


def _bar_field(data: _BarData, key: str) -> float:
    bar = _raw_get(data, "_bar")
    if key in bar:
        return float(bar[key])
    symbol = str(bar.get("symbol") or "unknown symbol")
    if bar.get("stale") and "time" not in bar:
        raise ValueError(
            f"{symbol} market data is unavailable before its first listed bar"
        )
    raise ValueError(f"{symbol} current bar has no {key!r} field")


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
    """``context.portfolio`` — account equity, cash and open positions."""

    __slots__ = ("_total_value", "_available_cash", "_positions")

    def __init__(self, ctx: Any) -> None:
        _raw_set(self, "_total_value", float(ctx.account.equity))
        _raw_set(self, "_available_cash", float(ctx.account.available_balance))
        positions = {
            view.symbol: _PositionObj(view)
            for view in ctx.positions.list()
        }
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

    @property
    def exposures(self) -> dict[str, float]:
        return {
            symbol: position.value * (1.0 if position.total_amount >= 0 else -1.0)
            for symbol, position in sorted(self.positions.items())
        }

    @property
    def gross_exposure(self) -> float:
        return sum(abs(value) for value in self.exposures.values())

    @property
    def net_exposure(self) -> float:
        return sum(self.exposures.values())

    @property
    def gross_leverage(self) -> float:
        total = self.total_value
        return self.gross_exposure / total if total else 0.0

    @property
    def net_leverage(self) -> float:
        total = self.total_value
        return self.net_exposure / total if total else 0.0

    @property
    def weights(self) -> dict[str, float]:
        total = self.total_value
        if not total:
            return {symbol: 0.0 for symbol in self.exposures}
        return {symbol: value / total for symbol, value in self.exposures.items()}


class _PositionsControl(_OpaqueFacadeObject):
    """Opaque script-facing proxy for the native dynamic position surface."""

    __slots__ = ("_runtime",)

    def __init__(self, runtime: "FacadeRuntime") -> None:
        _raw_set(self, "_runtime", runtime)

    def _positions(self) -> Any:
        return _raw_get(self, "_runtime").ctx.positions

    def list(self) -> list[Any]:
        return _raw_get(self, "_positions")().list()

    def get(self, symbol: str | None = None, side: str | None = None) -> Any:
        return _raw_get(self, "_positions")().get(symbol, side)

    def net_exposure(self, quote_asset: str = "USDT") -> float:
        return _raw_get(self, "_positions")().net_exposure(quote_asset)

    def config(self, symbol: str | None = None) -> Any:
        return _raw_get(self, "_positions")().config(symbol)

    def set_leverage(self, leverage: float, symbol: str | None = None) -> Any:
        return _raw_get(self, "_positions")().set_leverage(leverage, symbol)

    def target_quantity(self, quantity: float, symbol: str | None = None, **kwargs: Any) -> Any:
        return _raw_get(self, "_positions")().target_quantity(quantity, symbol, **kwargs)

    def target_value(self, value: float, symbol: str | None = None, **kwargs: Any) -> Any:
        return _raw_get(self, "_positions")().target_value(value, symbol, **kwargs)

    def target_percent(self, percent: float, symbol: str | None = None, **kwargs: Any) -> Any:
        return _raw_get(self, "_positions")().target_percent(percent, symbol, **kwargs)

    def target_portfolio(self, targets: Mapping[str, float], **kwargs: Any) -> list[Any]:
        return _raw_get(self, "_positions")().target_portfolio(targets, **kwargs)

    def close(self, symbol: str | None = None, **kwargs: Any) -> Any:
        return _raw_get(self, "_positions")().close(symbol, **kwargs)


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
        return list(runtime.universe_symbols)

    @property
    def active_universe(self) -> list[str]:
        runtime = _raw_get(self, "_runtime")
        controller = getattr(runtime.ctx, "universe", None)
        if controller is None:
            return list(runtime.universe_symbols)
        return list(controller.active_symbols)

    @property
    def symbol(self) -> str:
        runtime = _raw_get(self, "_runtime")
        return str(runtime.ctx.symbol)

    @property
    def positions(self) -> _PositionsControl:
        """Dynamic position surface without exposing runtime internals."""
        runtime = _raw_get(self, "_runtime")
        return _PositionsControl(runtime)


class FacadeRuntime:
    """Per-run façade state: the live ctx, script globals, and the schedule table."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        self.g = _G(StrategyState())
        self.params = params or {}
        self.universe: str = ""
        self._universe_symbols: list[str] = []
        self._universe_declared = False
        self._pending_active_universe: list[str] | None = None
        self.log = _Log()
        self._ctx: Any = None
        self._context = _Context(self)
        self._pending_schedules: list[
            tuple[str, Callable[[Any], None], int, str, str | None]
        ] = []
        self._custom_series: dict[str, dict[int, float]] = {}
        self._strategy_config: dict[str, Any] = {}

    # --- runner glue -----------------------------------------------------
    def bind(self, ctx: Any) -> None:
        ctx_symbol = _normalize_symbol(ctx.symbol)
        configured = self.universe_symbols
        if configured and configured[0] != ctx_symbol:
            raise ValueError(
                f"strategy primary symbol {configured[0]!r} does not match "
                f"runtime symbol {ctx_symbol!r}"
            )
        self._ctx = ctx
        if not configured:
            self.universe = ctx_symbol
            self._universe_symbols = [ctx_symbol]
        else:
            self.universe = configured[0]
            self._universe_symbols = configured
            self._validate_data_universe(configured)
        if self._universe_declared:
            self._configure_context_universe(self._universe_symbols)
        state = getattr(ctx, "state", None)
        if state is not None:
            _G.bind(self.g, state)
        if self._pending_schedules:
            pending = self._pending_schedules
            self._pending_schedules = []
            for kind, func, day, when, misfire in pending:
                self._register_schedule(kind, func, day, when, misfire)
        if self._pending_active_universe is not None:
            pending_active = self._pending_active_universe
            self._pending_active_universe = None
            self.set_active_universe(pending_active)

    @property
    def ctx(self) -> Any:
        if self._ctx is None:
            raise RuntimeError("facade order/data function called before the bar loop started")
        return self._ctx

    @property
    def context(self) -> _Context:
        return self._context

    @property
    def universe_symbols(self) -> list[str]:
        if self._universe_symbols:
            return list(self._universe_symbols)
        return [self.universe] if self.universe else []

    @property
    def strategy_config(self) -> dict[str, Any]:
        return dict(self._strategy_config)

    def set_strategy_config(self, **values: Any) -> None:
        """Declare account-level assumptions before the runtime is created."""
        if self._ctx is not None:
            raise RuntimeError("set_strategy_config must run at module load time")
        unknown = sorted(set(values) - set(_STRATEGY_CONFIG_KEYS))
        if unknown:
            raise TypeError(
                "unsupported strategy config: " + ", ".join(unknown)
            )

        config = dict(self._strategy_config)
        config.update({
            _STRATEGY_CONFIG_KEYS[key]: value
            for key, value in values.items()
        })
        market = str(config.get("market", "futures")).strip().lower()
        if market not in {"spot", "futures"}:
            raise ValueError("strategy market must be 'spot' or 'futures'")
        leverage = _finite_positive(config.get("leverage", 1.0), "leverage")
        if leverage > 125:
            raise ValueError("strategy leverage must be between 1 and 125")
        if market == "spot" and leverage != 1:
            raise ValueError("spot strategies must use leverage=1")
        margin_mode = str(config.get("marginMode", "cross")).strip().lower()
        if margin_mode not in {"cross", "isolated"}:
            raise ValueError("margin_mode must be 'cross' or 'isolated'")
        max_position = _finite_positive(
            config.get("capitalFraction", 1.0), "max_position_fraction"
        )
        max_total = _finite_positive(
            config.get("maxTotalExposure", leverage), "max_total_exposure"
        )
        if max_position > max_total:
            raise ValueError(
                "max_position_fraction cannot exceed max_total_exposure"
            )
        self._strategy_config = {
            "market": market,
            "leverage": leverage,
            "marginMode": margin_mode,
            "capitalFraction": max_position,
            "maxTotalExposure": max_total,
        }

    def current_data(self) -> dict[str, _BarData]:
        return {
            symbol: _BarData(dict(self._data_for(symbol).current_bar()))
            for symbol in sorted(self.universe_symbols)
        }

    @property
    def custom_series(self) -> dict[str, list[dict[str, float | int]]]:
        return {
            name: [
                {"time": timestamp, "value": points[timestamp]}
                for timestamp in sorted(points)
            ]
            for name, points in sorted(self._custom_series.items())
            if points
        }

    def reset_for_resume(self) -> None:
        """Drop process-local bindings before a checkpoint reinitialization."""
        self._ctx = None
        self._pending_schedules = []
        self._pending_active_universe = None
        self._custom_series = {}
        _raw_get(self.log, "_records").clear()

    def checkpoint_state(self) -> dict[str, Any]:
        return {
            "customSeries": self.custom_series,
            "logs": [list(item) for item in self.log.records],
        }

    def restore_checkpoint_state(self, snapshot: Mapping[str, Any]) -> None:
        custom = snapshot.get("customSeries") or {}
        if not isinstance(custom, Mapping):
            raise ValueError("script checkpoint customSeries must be an object")
        self._custom_series = {
            str(name): {
                int(point["time"]): float(point["value"])
                for point in points
            }
            for name, points in custom.items()
        }
        logs = snapshot.get("logs") or []
        records = _raw_get(self.log, "_records")
        records.clear()
        records.extend((str(item[0]), str(item[1])) for item in logs)

    # --- helpers ---------------------------------------------------------
    def _data_for(self, security: str) -> Any:
        symbol = self._check_symbol(security)
        return self.ctx.data.of(symbol)

    def _price(self, security: str) -> float:
        p = self._data_for(security).value("close")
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
        if symbol not in self.universe_symbols:
            raise ValueError(
                f"security {symbol!r} is not in the strategy universe "
                f"{self.universe_symbols!r}"
            )
        return symbol

    def _validate_data_universe(self, symbols: Sequence[str]) -> None:
        data = getattr(self.ctx, "data", None)
        if data is None:
            return
        for symbol in symbols:
            try:
                data.of(symbol)
            except KeyError as exc:
                raise ValueError(
                    f"strategy symbol {symbol!r} has no runtime data"
                ) from exc

    def _configure_context_universe(self, symbols: Sequence[str]) -> None:
        controller = getattr(self.ctx, "universe", None)
        configure = getattr(controller, "_configure_candidates", None)
        if callable(configure):
            configure(symbols)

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
        price = self._price(security)
        if price <= 0:
            return None
        return self._place_delta(security, float(value) / price)

    def order_target(self, security: str, amount: float) -> Any:
        return self._place_delta(security, float(amount) - self._cur_qty(security))

    def order_target_value(self, security: str, value: float) -> Any:
        price = self._price(security)
        if price <= 0:
            return None
        target = float(value) / price
        return self._place_delta(security, target - self._cur_qty(security))

    def order_percent(self, security: str, percent: float) -> Any:
        price = self._price(security)
        if price <= 0:
            return None
        value = float(percent) * self.context.portfolio.total_value
        return self._place_delta(security, value / price)

    def order_target_percent(self, security: str, percent: float) -> Any:
        price = self._price(security)
        if price <= 0:
            return None
        target = (float(percent) * self.context.portfolio.total_value) / price
        return self._place_delta(security, target - self._cur_qty(security))

    def order_target_portfolio(self, targets: Mapping[str, float]) -> dict[str, Any]:
        if not isinstance(targets, Mapping):
            raise TypeError("order_target_portfolio expects a symbol-to-weight mapping")
        normalized = {
            _normalize_symbol(symbol): float(percent)
            for symbol, percent in targets.items()
        }
        for symbol in normalized:
            self._check_symbol(symbol)
        return {
            symbol: self.order_target_percent(symbol, normalized[symbol])
            for symbol in sorted(normalized)
        }

    def set_leverage(self, security: str, leverage: float) -> Any:
        symbol = self._check_symbol(security)
        return self.ctx.positions.set_leverage(leverage, symbol)

    # --- data façade -----------------------------------------------------
    def history(self, security: str, count: int, field: str = "close",
                unit: str | None = None) -> list[float]:
        data = self._data_for(security)
        normalized_count = int(count)
        if normalized_count <= 0:
            raise ValueError("history count must be positive")
        bars = data.bars(timeframe=unit, limit=normalized_count)
        return [float(b[field]) for b in bars if field in b]

    def attribute_history(self, security: str, count: int,
                          fields: Sequence[str] = ("close",),
                          unit: str | None = None) -> dict[str, list[float]]:
        data = self._data_for(security)
        normalized_count = int(count)
        if normalized_count <= 0:
            raise ValueError("attribute_history count must be positive")
        bars = data.bars(timeframe=unit, limit=normalized_count)
        return {f: [float(b[f]) for b in bars if f in b] for f in fields}

    def get_current_data(self) -> dict[str, _BarData]:
        return self.current_data()

    def record(self, **values: Any) -> None:
        if not values:
            return
        names = list(values)
        if any(not name.strip() for name in names):
            raise ValueError("record series names cannot be empty")
        if len(set(self._custom_series) | set(names)) > _MAX_CUSTOM_SERIES:
            raise ValueError(
                f"record supports at most {_MAX_CUSTOM_SERIES} custom series"
            )
        normalized: dict[str, float] = {}
        for name, value in values.items():
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise TypeError(
                    f"record value for {name!r} must be numeric"
                ) from exc
            if not math.isfinite(number):
                raise ValueError(f"record value for {name!r} must be finite")
            normalized[name] = number
        timestamp = int(self.ctx.now)
        for name, value in normalized.items():
            self._custom_series.setdefault(name, {})[timestamp] = value

    # --- universe / scheduling ------------------------------------------
    def set_universe(self, security: str | Sequence[str]) -> None:
        syms = list(dict.fromkeys(
            _normalize_symbol(symbol) for symbol in _as_symbol_list(security)
        ))
        if syms and self.params.get("quickSingleSymbol"):
            selected = _normalize_symbol(self.params.get("quickSymbol"))
            if selected not in syms:
                raise ValueError(
                    f"Quick Test symbol {selected!r} is not in the strategy universe"
                )
            syms = [selected]
        if syms:
            if self._universe_declared and syms != self.universe_symbols:
                raise ValueError(
                    "set_universe declares a static candidate pool and cannot "
                    "change during a run"
                )
            if self._ctx is not None:
                ctx_symbol = _normalize_symbol(self._ctx.symbol)
                if syms[0] != ctx_symbol:
                    raise ValueError(
                        f"strategy primary symbol {syms[0]!r} does not match "
                        f"runtime symbol {ctx_symbol!r}"
                    )
                self._validate_data_universe(syms)
            self.universe = syms[0]
            self._universe_symbols = syms
            self._universe_declared = True
            if self._ctx is not None:
                self._configure_context_universe(syms)

    def set_active_universe(self, security: str | Sequence[str]) -> None:
        syms = list(dict.fromkeys(
            _normalize_symbol(symbol) for symbol in _as_symbol_list(security)
        ))
        unknown = [symbol for symbol in syms if symbol not in self.universe_symbols]
        if unknown:
            raise ValueError(
                "active universe must stay inside the static candidate pool; unknown: "
                + ", ".join(unknown)
            )
        if self._ctx is None:
            self._pending_active_universe = syms
            return
        controller = getattr(self.ctx, "universe", None)
        setter = getattr(controller, "set_active", None)
        if not callable(setter):
            raise RuntimeError("runtime context has no active-universe controller")
        setter(syms)

    def set_benchmark(self, security: str) -> None:
        # Accepted for source compatibility; a single-symbol runtime has no
        # separate benchmark to track.
        return None

    def run_daily(
        self,
        func: Callable[[Any], None],
        time: str = "every_bar",
        *,
        misfire: str | None = None,
    ) -> None:
        when = _normalize_schedule_time(time, allow_every_bar=True, api="run_daily")
        self._schedule(
            "daily",
            func,
            1,
            when,
            _normalize_schedule_misfire(misfire),
        )

    def run_weekly(
        self,
        func: Callable[[Any], None],
        weekday: int = 1,
        time: str = "00:00",
        *,
        misfire: str | None = None,
    ) -> None:
        when = _normalize_schedule_time(time, allow_every_bar=False, api="run_weekly")
        self._schedule(
            "weekly",
            func,
            weekday,
            when,
            _normalize_schedule_misfire(misfire),
        )

    def run_monthly(
        self,
        func: Callable[[Any], None],
        monthday: int = 1,
        time: str = "00:00",
        *,
        misfire: str | None = None,
    ) -> None:
        when = _normalize_schedule_time(time, allow_every_bar=False, api="run_monthly")
        self._schedule(
            "monthly",
            func,
            monthday,
            when,
            _normalize_schedule_misfire(misfire),
        )

    def _schedule(
        self,
        kind: str,
        func: Callable[[Any], None],
        day: int,
        when: str,
        misfire: str | None,
    ) -> None:
        if not callable(func):
            raise TypeError(f"run_{kind} expects a callable")
        if self._ctx is None:
            self._pending_schedules.append((kind, func, day, when, misfire))
            return
        self._register_schedule(kind, func, day, when, misfire)

    def _register_schedule(
        self,
        kind: str,
        func: Callable[[Any], None],
        day: int,
        when: str,
        misfire: str | None,
    ) -> None:
        def callback(_ctx: Any) -> None:
            func(self.context)

        if kind == "daily":
            self.ctx.scheduler.run_daily(callback, time=when, misfire=misfire)
        elif kind == "weekly":
            self.ctx.scheduler.run_weekly(
                callback,
                weekday=day,
                time=when,
                misfire=misfire,
            )
        else:
            self.ctx.scheduler.run_monthly(
                callback,
                monthday=day,
                time=when,
                misfire=misfire,
            )


def _as_symbol_list(security: str | Sequence[str]) -> list[str]:
    if isinstance(security, str):
        return [security]
    return [str(s) for s in security]


def _normalize_symbol(symbol: Any) -> str:
    normalized = str(symbol).strip().upper()
    if not normalized:
        raise ValueError("security symbol cannot be empty")
    return normalized


def _finite_positive(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise TypeError(f"{name} must be a number") from exc
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name} must be positive and finite")
    return number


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


def _normalize_schedule_misfire(value: Any) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if normalized not in {"skip", "fire_once"}:
        raise ValueError("misfire must be 'skip' or 'fire_once'")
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
        "order_target_portfolio": _FacadeCallable(runtime.order_target_portfolio),
        "set_leverage": _FacadeCallable(runtime.set_leverage),
        # data façade
        "history": _FacadeCallable(runtime.history),
        "attribute_history": _FacadeCallable(runtime.attribute_history),
        "get_current_data": _FacadeCallable(runtime.get_current_data),
        "record": _FacadeCallable(runtime.record),
        # universe / scheduling
        "set_universe": _FacadeCallable(runtime.set_universe),
        "set_active_universe": _FacadeCallable(runtime.set_active_universe),
        "set_benchmark": _FacadeCallable(runtime.set_benchmark),
        "set_strategy_config": _FacadeCallable(runtime.set_strategy_config),
        "run_daily": _FacadeCallable(runtime.run_daily),
        "run_weekly": _FacadeCallable(runtime.run_weekly),
        "run_monthly": _FacadeCallable(runtime.run_monthly),
    }
    for name in _STOCK_STUBS:
        ns[name] = _FacadeCallable(_stock_stub(name))
    return ns

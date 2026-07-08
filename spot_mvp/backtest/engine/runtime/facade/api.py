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

from ..types import OrderIntent


class _G:
    """Mutable cross-bar state bag (``context.g`` / global ``g``)."""


class _Log:
    """Minimal ``log.info/warn/error`` sink; messages are collected, not printed."""

    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def _emit(self, level: str, args: tuple[Any, ...]) -> None:
        self.records.append((level, " ".join(str(a) for a in args)))

    def info(self, *args: Any) -> None:
        self._emit("info", args)

    def warn(self, *args: Any) -> None:
        self._emit("warn", args)

    def warning(self, *args: Any) -> None:
        self._emit("warn", args)

    def error(self, *args: Any) -> None:
        self._emit("error", args)

    def debug(self, *args: Any) -> None:
        self._emit("debug", args)


class _BarData:
    """What ``handle_data(context, data)`` sees for the current bar per symbol."""

    def __init__(self, bar: dict[str, Any]) -> None:
        self._b = bar

    def __getitem__(self, key: str) -> float:
        return float(self._b[key])

    @property
    def close(self) -> float:
        return float(self._b["close"])

    @property
    def open(self) -> float:  # noqa: A003 - market field name
        return float(self._b["open"])

    @property
    def high(self) -> float:
        return float(self._b["high"])

    @property
    def low(self) -> float:
        return float(self._b["low"])

    @property
    def volume(self) -> float:
        return float(self._b.get("volume", 0.0))


class _PositionObj:
    """Position view (``total_amount`` is **signed** for futures long/short)."""

    def __init__(self, view: Any) -> None:
        self._v = view

    @property
    def total_amount(self) -> float:
        return self._v.qty

    @property
    def avg_cost(self) -> float:
        return self._v.entry_price

    @property
    def price(self) -> float:
        return self._v.mark_price

    @property
    def value(self) -> float:
        return self._v.notional

    @property
    def side(self) -> str:
        return self._v.position_side


class _Portfolio:
    """``context.portfolio`` — equity, cash and the single open position."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx

    @property
    def total_value(self) -> float:
        return self._ctx.account.equity

    @property
    def available_cash(self) -> float:
        return self._ctx.account.available_balance

    @property
    def positions(self) -> dict[str, _PositionObj]:
        view = self._ctx.positions.get()
        return {view.symbol: _PositionObj(view)} if view is not None else {}

    @property
    def long_positions(self) -> dict[str, _PositionObj]:
        return {k: p for k, p in self.positions.items() if p.total_amount > 0}

    @property
    def short_positions(self) -> dict[str, _PositionObj]:
        return {k: p for k, p in self.positions.items() if p.total_amount < 0}


class _Context:
    """``context`` handed to ``initialize`` / ``handle_data`` / scheduled funcs."""

    def __init__(self, runtime: "FacadeRuntime") -> None:
        self._rt = runtime
        self.g = runtime.g

    @property
    def portfolio(self) -> _Portfolio:
        return _Portfolio(self._rt.ctx)

    @property
    def current_dt(self) -> _dt.datetime:
        return _dt.datetime.fromtimestamp(self._rt.ctx.now, _dt.timezone.utc)

    @property
    def previous_date(self) -> _dt.date:
        return _dt.datetime.fromtimestamp(self._rt.ctx.now, _dt.timezone.utc).date()

    @property
    def universe(self) -> list[str]:
        return [self._rt.universe] if self._rt.universe else []


class FacadeRuntime:
    """Per-run façade state: the live ctx, script globals, and the schedule table."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        self.g = _G()
        self.params = params or {}
        self.universe: str = ""
        self.log = _Log()
        self._ctx: Any = None
        self._context = _Context(self)
        # (callback, when) — when == "every_bar" fires each bar, else once/day.
        self.scheduled: list[tuple[Callable[[Any], None], str]] = []

    # --- runner glue -----------------------------------------------------
    def bind(self, ctx: Any) -> None:
        self._ctx = ctx
        if not self.universe:
            self.universe = ctx.symbol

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
        view = self.ctx.positions.get(security)
        return float(view.qty) if view is not None else 0.0

    def _check_symbol(self, security: str) -> None:
        if security != self.universe:
            raise ValueError(
                f"security {security!r} is not the runtime symbol {self.universe!r} "
                f"(single-symbol crypto runtime)"
            )

    def _place_delta(self, security: str, delta: float) -> Any:
        self._check_symbol(security)
        if abs(delta) <= 1e-15:
            return None
        side = "BUY" if delta > 0 else "SELL"
        return self.ctx.orders.place(OrderIntent(
            symbol=security, side=side, type="MARKET", quantity=abs(delta), tags=["script"]))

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
        bars = self.ctx.data.bars(limit=int(count))
        return [float(b[field]) for b in bars if field in b]

    def attribute_history(self, security: str, count: int,
                          fields: Sequence[str] = ("close",),
                          unit: str | None = None) -> dict[str, list[float]]:
        self._check_symbol(security)
        bars = self.ctx.data.bars(limit=int(count))
        return {f: [float(b[f]) for b in bars if f in b] for f in fields}

    def get_current_data(self) -> dict[str, _BarData]:
        return self.current_data()

    # --- universe / scheduling ------------------------------------------
    def set_universe(self, security: str | Sequence[str]) -> None:
        syms = _as_symbol_list(security)
        if len(syms) > 1:
            raise ValueError(
                f"Liang runtime is single-symbol; set_universe got {len(syms)} symbols: {syms}"
            )
        if syms:
            self.universe = syms[0]

    def set_benchmark(self, security: str) -> None:
        # Accepted for source compatibility; a single-symbol runtime has no
        # separate benchmark to track.
        return None

    def run_daily(self, func: Callable[[Any], None], time: str = "every_bar") -> None:
        self.scheduled.append((func, time or "every_bar"))

    def run_weekly(self, func: Callable[[Any], None], weekday: int = 1, time: str = "00:00") -> None:
        raise NotImplementedError(
            "run_weekly is not yet supported in the Liang runtime; use run_daily or handle_data"
        )

    def run_monthly(self, func: Callable[[Any], None], monthday: int = 1, time: str = "00:00") -> None:
        raise NotImplementedError(
            "run_monthly is not yet supported in the Liang runtime; use run_daily or handle_data"
        )


def _as_symbol_list(security: str | Sequence[str]) -> list[str]:
    if isinstance(security, str):
        return [security]
    return [str(s) for s in security]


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
        "order": runtime.order,
        "order_value": runtime.order_value,
        "order_target": runtime.order_target,
        "order_target_value": runtime.order_target_value,
        "order_percent": runtime.order_percent,
        "order_target_percent": runtime.order_target_percent,
        # data façade
        "history": runtime.history,
        "attribute_history": runtime.attribute_history,
        "get_current_data": runtime.get_current_data,
        # universe / scheduling
        "set_universe": runtime.set_universe,
        "set_benchmark": runtime.set_benchmark,
        "run_daily": runtime.run_daily,
        "run_weekly": runtime.run_weekly,
        "run_monthly": runtime.run_monthly,
    }
    for name in _STOCK_STUBS:
        ns[name] = _stock_stub(name)
    return ns

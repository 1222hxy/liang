"""Read-only providers backing ``ctx.data`` / ``ctx.account`` / ``ctx.positions``.

Each provider is a thin, **read-only** view over engine state that already
exists — the bar series + ``engine.indicators`` for data, and the existing
``FuturesAccount`` (``engine/futures/position.py``) for money and positions. No
provider recomputes accounting; they project it into the frozen contract types
in ``types.py``. The runner mutates the underlying account/index each bar and the
providers reflect it, so a strategy always sees the state at *its* decision
point and never a future bar (causality is enforced by the runner advancing the
index only after ``on_bar`` returns).
"""

from __future__ import annotations

from typing import Any, Sequence

from .. import indicators
from ..broker import CostModel
from ..futures.position import FuturesAccount
from .types import AccountView, BalanceView, PositionView


class DataProvider:
    """``ctx.data`` — causal, read-only market data for the current bar."""

    def __init__(self, bars: list[dict[str, Any]], symbol: str, instrument_type: str) -> None:
        self._bars = bars
        self.symbol = symbol
        self.instrument_type = instrument_type
        self._index = 0
        self._mark_price = float(bars[0]["close"]) if bars else 0.0
        self._funding_rate = 0.0

    # The runner advances these each bar before calling the strategy.
    def _advance(self, index: int, mark_price: float, funding_rate: float) -> None:
        self._index = index
        self._mark_price = mark_price
        self._funding_rate = funding_rate

    @property
    def index(self) -> int:
        return self._index

    @property
    def now(self) -> int:
        return int(self._bars[self._index]["time"])

    def current_bar(self) -> dict[str, Any]:
        return self._bars[self._index]

    def bars(self, timeframe: str | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        """Return visible history ``bars[0..index]`` (optionally the last ``limit``).

        ``timeframe`` is accepted for forward-compatibility (multi-timeframe is
        not modelled this increment); passing a different one is ignored.
        """
        window = self._bars[: self._index + 1]
        if limit is not None and limit > 0:
            window = window[-limit:]
        return window

    def value(self, field: str = "close", offset: int = 0) -> float | None:
        """Read a bar field ``offset`` bars back from the current one (0 = now)."""
        i = self._index - offset
        if i < 0 or i > self._index:
            return None
        bar = self._bars[i]
        return None if field not in bar else float(bar[field])

    def mark_price(self) -> float:
        return self._mark_price

    def funding_rate(self) -> float:
        """Current funding-interval rate; 0.0 until funding is modelled."""
        return self._funding_rate

    def indicator(self, name: str, source: Sequence[float] | None = None, **kwargs: Any) -> Any:
        """Compute a named indicator over ``source`` and return its latest value.

        Reuses ``engine.indicators`` (the same causal implementations the
        declarative engine uses) so runtime and legacy strategies can never
        disagree on an indicator value. ``source`` defaults to visible closes.
        Returns the last element of the indicator series (may be ``None`` during
        warm-up); tuple-returning indicators (macd/bollinger) return a tuple of
        latest values.
        """
        if source is None:
            source = [float(b["close"]) for b in self.bars()]
        source = list(source)
        key = name.lower()
        if key == "sma":
            return _last(indicators.sma(source, int(kwargs["period"])))
        if key == "ema":
            return _last(indicators.ema(source, int(kwargs["period"])))
        if key == "rsi":
            return _last(indicators.rsi(source, int(kwargs["period"])))
        if key in ("rolling_max", "max"):
            return _last(indicators.rolling_max(source, int(kwargs["period"])))
        if key in ("rolling_min", "min"):
            return _last(indicators.rolling_min(source, int(kwargs["period"])))
        if key == "macd":
            line, signal, hist = indicators.macd(
                source, int(kwargs.get("fast", 12)), int(kwargs.get("slow", 26)),
                int(kwargs.get("signal", 9)),
            )
            return _last(line), _last(signal), _last(hist)
        if key in ("bollinger", "boll"):
            mid, up, low = indicators.bollinger(
                source, int(kwargs.get("period", 20)), float(kwargs.get("numStd", 2.0)),
            )
            return _last(mid), _last(up), _last(low)
        raise ValueError(f"Unknown indicator: {name}")


class AccountProvider:
    """``ctx.account`` — read-only funding-pool view over ``FuturesAccount``."""

    def __init__(self, account: FuturesAccount, cost: CostModel, account_type: str = "USDM_FUTURES",
                 quote_asset: str = "USDT") -> None:
        self._account = account
        self._cost = cost
        self._account_type = account_type
        self._quote_asset = quote_asset
        self._mark_price = 0.0
        self._reserved_order_margin = 0.0

    def _advance(self, mark_price: float, reserved_order_margin: float = 0.0) -> None:
        self._mark_price = mark_price
        self._reserved_order_margin = reserved_order_margin

    # --- convenience reads a strategy uses directly ----------------------
    @property
    def account_type(self) -> str:
        return self._account_type

    @property
    def equity(self) -> float:
        return self._account.equity(self._mark_price)

    @property
    def wallet_balance(self) -> float:
        return self._account.wallet_balance

    @property
    def initial_margin(self) -> float:
        pos = self._account.position
        return (pos.initial_margin if pos else 0.0) + self._reserved_order_margin

    @property
    def maint_margin(self) -> float:
        # Maintenance margin is not modelled yet (funding/liq increment); 0.0.
        return 0.0

    @property
    def unrealized_pnl(self) -> float:
        pos = self._account.position
        return pos.unrealized_pnl(self._mark_price) if pos else 0.0

    @property
    def available_balance(self) -> float:
        """Equity minus margin locked by the open position and working orders."""
        return max(self.equity - self.initial_margin, 0.0)

    @property
    def fee_maker(self) -> float:
        return self._cost.maker_fee

    @property
    def fee_taker(self) -> float:
        return self._cost.taker_fee

    def snapshot(self) -> AccountView:
        return AccountView(
            account_type=self._account_type,
            equity=self.equity,
            wallet_balance=self.wallet_balance,
            available_balance=self.available_balance,
            initial_margin=self.initial_margin,
            maint_margin=self.maint_margin,
            unrealized_pnl=self.unrealized_pnl,
            fee_maker=self.fee_maker,
            fee_taker=self.fee_taker,
            balances=[BalanceView(
                asset=self._quote_asset,
                free=self.available_balance,
                locked=self.initial_margin,
                wallet_balance=self.wallet_balance,
                margin_available=True,
            )],
            permissions=[self._account_type],
        )


class PositionProvider:
    """``ctx.positions`` — unified view over the single signed futures position."""

    def __init__(self, account: FuturesAccount, symbol: str) -> None:
        self._account = account
        self._symbol = symbol
        self._mark_price = 0.0
        self._time = 0

    def _advance(self, mark_price: float, time: int) -> None:
        self._mark_price = mark_price
        self._time = time

    def _to_view(self) -> PositionView | None:
        pos = self._account.position
        if pos is None:
            return None
        mark = self._mark_price
        return PositionView(
            symbol=self._symbol,
            kind="futures",
            position_side=pos.side,
            qty=pos.quantity,
            entry_price=pos.entry_price,
            mark_price=mark,
            notional=pos.notional(mark),
            unrealized_pnl=pos.unrealized_pnl(mark),
            leverage=pos.leverage,
            margin_mode=self._account.margin_mode,
            initial_margin=pos.initial_margin,
            maint_margin=0.0,
            break_even_price=pos.entry_price,
            liquidation_price=None,
            updated_at=self._time,
        )

    def list(self) -> list[PositionView]:
        view = self._to_view()
        return [view] if view is not None else []

    def get(self, symbol: str | None = None, side: str | None = None) -> PositionView | None:
        view = self._to_view()
        if view is None:
            return None
        if symbol is not None and symbol != view.symbol:
            return None
        if side is not None and side != view.position_side:
            return None
        return view

    def net_exposure(self, quote_asset: str = "USDT") -> float:
        """Signed notional exposure in the quote asset (>0 long, <0 short)."""
        pos = self._account.position
        if pos is None:
            return 0.0
        return pos.quantity * self._mark_price


def _last(series: list[Any]) -> Any:
    return series[-1] if series else None

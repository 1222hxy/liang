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

from bisect import bisect_right
from collections.abc import Mapping
from typing import Any, Sequence

from .. import indicators
from ..broker import CostModel
from ..futures.position import FuturesAccount
from .contracts import AccountRead, DataRead, PositionRead
from .alignment import AlignedBars, align_bars
from .resample import resample_complete_bars, timeframe_seconds
from .types import (
    AccountType,
    AccountView,
    BalanceView,
    PositionView,
    normalize_account_type,
)


class DataProvider(DataRead):
    """``ctx.data`` — causal, read-only market data for the current bar."""

    def __init__(self, bars: list[dict[str, Any]] | dict[str, list[dict[str, Any]]],
                 symbol: str, instrument_type: str) -> None:
        self._symbol = str(symbol).upper()
        self._alignment: AlignedBars | None = None
        self._clock_index = 0
        self._stale = False
        self._views: dict[str, DataProvider] = {self._symbol: self}
        if isinstance(bars, dict):
            normalized = {str(key).upper(): value for key, value in bars.items()}
            if self._symbol not in normalized:
                raise ValueError(f"primary symbol {self._symbol!r} has no bars")
            self._alignment = align_bars(normalized)
            primary_bars = normalized[self._symbol]
            bars = primary_bars
            for child_symbol in sorted(normalized):
                if child_symbol == self._symbol:
                    continue
                child = DataProvider(normalized[child_symbol], child_symbol, instrument_type)
                child._alignment = self._alignment
                self._views[child_symbol] = child
            for child in self._views.values():
                child._views = self._views
        self._bars = bars
        self._instrument_type = instrument_type
        self._index = 0
        self._mark_price = float(bars[0]["close"]) if bars else 0.0
        self._funding_rate = 0.0
        self._indicator_cache: dict[tuple[Any, ...], Any] = {}
        self._indicator_cache_bars = bars
        self._indicator_cache_length = len(bars)
        self._base_timeframe = str(bars[0].get("interval") or "") if bars else ""
        self._resample_full_cache: dict[str, list[dict[str, Any]]] = {}
        self._resample_times_cache: dict[str, list[int]] = {}
        if self._alignment is not None and self._alignment.timeline:
            self._advance(0, {}, {})

    # The runner advances these each bar before calling the strategy.
    def _advance(self, index: int, mark_price: float | dict[str, float],
                 funding_rate: float | dict[str, float]) -> None:
        if self._alignment is None:
            self._index = index
            self._clock_index = index
            self._stale = False
            self._mark_price = float(mark_price)
            self._funding_rate = float(funding_rate)
            return
        self._clock_index = index
        for child_symbol in sorted(self._views):
            child = self._views[child_symbol]
            child._clock_index = index
            child._index = self._alignment.visible_indices[child_symbol][index]
            child._stale = self._alignment.stale[child_symbol][index]
            if isinstance(mark_price, dict) and child_symbol in mark_price:
                child._mark_price = float(mark_price[child_symbol])
            elif child._index >= 0:
                child._mark_price = float(child._bars[child._index]["close"])
            else:
                child._mark_price = 0.0
            if isinstance(funding_rate, dict):
                child._funding_rate = float(funding_rate.get(child_symbol, 0.0))
            else:
                child._funding_rate = float(funding_rate)

    @property
    def symbol(self) -> str:
        return self._symbol

    @property
    def instrument_type(self) -> str:
        return self._instrument_type

    @property
    def index(self) -> int:
        return self._clock_index if self._alignment is not None else self._index

    @property
    def now(self) -> int:
        if self._alignment is not None:
            if not self._alignment.timeline:
                return 0
            return self._alignment.timeline[self._clock_index]
        if not self._bars:
            return 0
        return int(self._bars[self._index]["time"])

    def current_bar(self) -> dict[str, Any]:
        if not self._bars:
            return {}
        if self._index < 0:
            return {"symbol": self._symbol, "stale": True}
        return {**self._bars[self._index], "stale": self._stale}

    def of(self, symbol: str) -> "DataProvider":
        normalized = str(symbol).strip().upper()
        try:
            return self._views[normalized]
        except KeyError as exc:
            raise KeyError(f"symbol {normalized!r} is not in the data universe") from exc

    @property
    def stale(self) -> bool:
        return self._stale

    @property
    def alignment(self) -> AlignedBars | None:
        return self._alignment

    def bars(self, timeframe: str | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        """Return visible base bars or complete upward-resampled bars."""
        if self._index < 0:
            return []
        visible = self._bars[: self._index + 1]
        if timeframe is not None and timeframe != self._base_timeframe:
            if not self._base_timeframe:
                raise ValueError("base bar timeframe is unavailable")
            target = str(timeframe)
            if target not in self._resample_full_cache:
                full = resample_complete_bars(
                    self._bars,
                    base_timeframe=self._base_timeframe,
                    target_timeframe=target,
                )
                self._resample_full_cache[target] = full
                self._resample_times_cache[target] = [int(bar["time"]) for bar in full]
            visible_end = int(self._bars[self._index]["time"]) + timeframe_seconds(
                self._base_timeframe
            )
            latest_complete_start = visible_end - timeframe_seconds(target)
            count = bisect_right(
                self._resample_times_cache[target], latest_complete_start
            )
            visible = self._resample_full_cache[target][:count]
        if limit is not None and limit > 0:
            return visible[-limit:]
        return visible

    def value(self, field: str = "close", offset: int = 0) -> float | None:
        """Read a bar field ``offset`` bars back from the current one (0 = now)."""
        i = self._index - offset
        if i < 0 or i > self._index or i >= len(self._bars):
            return None
        bar = self._bars[i]
        return None if field not in bar else float(bar[field])

    def mark_price(self) -> float:
        return self._mark_price

    def funding_rate(self) -> float:
        """Latest settled funding rate visible in the current funding period."""
        return self._funding_rate

    def indicator(
        self,
        name: str,
        source: Sequence[float] | None = None,
        timeframe: str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Compute a named indicator and return the value visible at this bar.

        Reuses ``engine.indicators`` (the same causal implementations the
        declarative engine uses) so runtime and legacy strategies can never
        disagree on an indicator value. With the default close source, the
        prefix-stable full series is cached and indexed at the current bar.
        Explicit ``source`` values are computed directly and return their final
        value. Results may be ``None`` during warm-up; tuple-returning indicators
        (macd/bollinger) return a tuple of values.
        """
        key = name.lower()
        if source is None:
            if timeframe is not None and timeframe != self._base_timeframe:
                aggregated = self.bars(timeframe=timeframe)
                if not aggregated:
                    return None
                cache_key = (
                    "timeframe", timeframe, *_indicator_cache_key(key, kwargs),
                    self._symbol,
                )
                if cache_key not in self._indicator_cache:
                    full = self._resample_full_cache[str(timeframe)]
                    self._indicator_cache[cache_key] = _indicator_series(
                        key,
                        [float(bar["close"]) for bar in full],
                        kwargs,
                    )
                return _at(self._indicator_cache[cache_key], len(aggregated) - 1)
            self._refresh_indicator_cache()
            cache_key = (*_indicator_cache_key(key, kwargs), self._symbol)
            if cache_key not in self._indicator_cache:
                source_values = [float(b["close"]) for b in self._bars]
                self._indicator_cache[cache_key] = _indicator_series(
                    key,
                    source_values,
                    kwargs,
                )
            return _at(self._indicator_cache[cache_key], self._index)
        return _last_value(_indicator_series(key, list(source), kwargs))

    def _refresh_indicator_cache(self) -> None:
        if (
            self._indicator_cache_bars is self._bars
            and self._indicator_cache_length == len(self._bars)
        ):
            return
        self._indicator_cache.clear()
        self._resample_full_cache.clear()
        self._resample_times_cache.clear()
        self._indicator_cache_bars = self._bars
        self._indicator_cache_length = len(self._bars)


class AccountProvider(AccountRead):
    """``ctx.account`` — read-only funding-pool view over ``FuturesAccount``."""

    def __init__(
        self,
        account: FuturesAccount,
        cost: CostModel,
        account_type: AccountType | str = AccountType.USDM_FUTURES,
        quote_asset: str = "USDT",
    ) -> None:
        self._account = account
        self._cost = cost
        self._account_type = normalize_account_type(account_type)
        self._quote_asset = quote_asset
        self._mark_price: float | dict[str, float] = 0.0
        self._reserved_order_margin = 0.0

    def _advance(self, mark_price: float | dict[str, float],
                 reserved_order_margin: float = 0.0) -> None:
        self._mark_price = mark_price
        self._reserved_order_margin = reserved_order_margin

    # --- convenience reads a strategy uses directly ----------------------
    @property
    def account_type(self) -> AccountType:
        return self._account_type

    @property
    def equity(self) -> float:
        return self._account.equity(self._mark_price)

    @property
    def wallet_balance(self) -> float:
        return self._account.wallet_balance

    @property
    def initial_margin(self) -> float:
        if self._account.is_spot:
            return 0.0
        return sum(
            pos.initial_margin for pos in self._account.positions.values()
        ) + self._reserved_order_margin

    @property
    def maint_margin(self) -> float:
        return self._account.maint_margin(self._mark_price)

    @property
    def unrealized_pnl(self) -> float:
        if self._account.is_spot:
            return sum(
                position.unrealized_pnl(self._account._mark(self._mark_price, symbol))
                for symbol, position in self._account.positions.items()
            )
        return self.equity - self.wallet_balance

    @property
    def available_balance(self) -> float:
        """Equity minus margin locked by the open position and working orders."""
        if self._account.is_spot:
            return max(self.wallet_balance - self._reserved_order_margin, 0.0)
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
                margin_available=not self._account.is_spot,
            )],
            permissions=[self._account_type.value],
        )


class PositionProvider(PositionRead):
    """``ctx.positions`` — all signed futures positions in symbol order."""

    def __init__(self, account: FuturesAccount, symbol: str | Sequence[str]) -> None:
        self._account = account
        if isinstance(symbol, str):
            self._symbols = [symbol.upper()]
            self._symbol = self._symbols[0]
        else:
            configured = list(dict.fromkeys(str(item).upper() for item in symbol))
            self._symbols = sorted(configured)
            self._symbol = configured[0]
        self._mark_price: float | dict[str, float] = 0.0
        self._time = 0

    def _advance(self, mark_price: float | dict[str, float], time: int) -> None:
        self._mark_price = mark_price
        self._time = time

    def _mark_for(self, symbol: str) -> float:
        if isinstance(self._mark_price, Mapping):
            return float(self._mark_price.get(symbol, 0.0))
        return float(self._mark_price)

    def _to_view(self, symbol: str) -> PositionView | None:
        pos = self._account.get_position(symbol)
        if pos is None:
            return None
        mark = self._mark_for(symbol)
        single_legacy = len(self._symbols) == 1
        return PositionView(
            symbol=symbol,
            kind="spot" if self._account.is_spot else "futures",
            position_side=pos.side,
            qty=pos.quantity,
            entry_price=pos.entry_price,
            mark_price=mark,
            notional=pos.notional(mark),
            unrealized_pnl=pos.unrealized_pnl(mark),
            leverage=pos.leverage,
            margin_mode="cash" if self._account.is_spot else self._account.margin_mode,
            initial_margin=0.0 if self._account.is_spot else pos.initial_margin,
            maint_margin=(
                0.0
                if self._account.is_spot else (
                    self._account.maint_margin(mark)
                    if single_legacy else self._account.maint_margin(mark, symbol)
                )
            ),
            break_even_price=pos.entry_price,
            liquidation_price=(
                None if self._account.is_spot else self._account.liquidation_price(
                    None if single_legacy else symbol,
                    None if single_legacy else self._mark_price,
                )
            ),
            updated_at=self._time,
        )

    def list(self) -> list[PositionView]:
        return [
            view for symbol in sorted(self._symbols)
            if (view := self._to_view(symbol)) is not None
        ]

    def get(self, symbol: str | None = None, side: str | None = None) -> PositionView | None:
        target = self._symbol if symbol is None else str(symbol).upper()
        if target not in self._symbols:
            return None
        view = self._to_view(target)
        if view is None or (side is not None and side != view.position_side):
            return None
        return view

    def net_exposure(self, quote_asset: str = "USDT") -> float:
        """Signed notional exposure in the quote asset (>0 long, <0 short)."""
        return sum(view.qty * float(view.mark_price or 0.0) for view in self.list())


def _indicator_cache_key(key: str, kwargs: dict[str, Any]) -> tuple[Any, ...]:
    if key in {"sma", "ema", "rsi"}:
        return key, int(kwargs["period"])
    if key in {"rolling_max", "max"}:
        return "rolling_max", int(kwargs["period"])
    if key in {"rolling_min", "min"}:
        return "rolling_min", int(kwargs["period"])
    if key == "macd":
        return (
            "macd",
            int(kwargs.get("fast", 12)),
            int(kwargs.get("slow", 26)),
            int(kwargs.get("signal", 9)),
        )
    if key in {"bollinger", "boll"}:
        return (
            "bollinger",
            int(kwargs.get("period", 20)),
            float(kwargs.get("numStd", 2.0)),
        )
    raise ValueError(f"Unknown indicator: {key}")


def _indicator_series(
    key: str,
    source: list[float],
    kwargs: dict[str, Any],
) -> Any:
    if key == "sma":
        return indicators.sma(source, int(kwargs["period"]))
    if key == "ema":
        return indicators.ema(source, int(kwargs["period"]))
    if key == "rsi":
        return indicators.rsi(source, int(kwargs["period"]))
    if key in ("rolling_max", "max"):
        return indicators.rolling_max(source, int(kwargs["period"]))
    if key in ("rolling_min", "min"):
        return indicators.rolling_min(source, int(kwargs["period"]))
    if key == "macd":
        return indicators.macd(
            source,
            int(kwargs.get("fast", 12)),
            int(kwargs.get("slow", 26)),
            int(kwargs.get("signal", 9)),
        )
    if key in ("bollinger", "boll"):
        return indicators.bollinger(
            source,
            int(kwargs.get("period", 20)),
            float(kwargs.get("numStd", 2.0)),
        )
    raise ValueError(f"Unknown indicator: {key}")


def _last_value(series: Any) -> Any:
    if isinstance(series, tuple):
        return tuple(values[-1] if values else None for values in series)
    return series[-1] if series else None


def _at(series: Any, index: int) -> Any:
    if isinstance(series, tuple):
        return tuple(values[index] if 0 <= index < len(values) else None for values in series)
    return series[index] if 0 <= index < len(series) else None

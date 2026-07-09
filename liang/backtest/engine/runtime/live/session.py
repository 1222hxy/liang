"""``LiveRuntimeSession`` — drives an imperative strategy against a live/demo venue.

The live sibling of ``run_runtime_backtest``: same ``RuntimeContext`` + ``OrdersFacade``
+ view types, but instead of iterating a fixed bar array it **pulls** the latest
state from ``FuturesExchangeAdapter`` each ``sync()`` (klines + mark + funding +
account + positions + …) and hands the strategy the same ``ctx.*``.

Precision (this increment): bar-close **pull** model (no WS tick stream), single
symbol, MARKET/LIMIT, float money. Order submission is dry-run unless
``allow_orders=True`` (demo only; mainnet gated at the adapter).

Migration-ready driver: ``run`` is cancellable/stepwise — it checks ``should_stop``
each iteration and honors ``max_steps``, never a buried ``while True``. A future
FastAPI always-on service just wraps this session in a managed task and passes its
own ``should_stop``; the session needs no change.
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from ..context import OrdersFacade, RuntimeContext
from .orders import LiveOrderGateway
from .providers import LiveAccountProvider, LiveDataProvider, LivePositionProvider


class LiveRuntimeSession:
    """A single-symbol live/demo run: assemble ``ctx``, ``sync()`` it, ``step()`` a strategy."""

    def __init__(self, symbol: str, *, environment: str = "demo", interval: str = "1m",
                 allow_orders: bool = False, adapter: Any = None,
                 live_confirmation: str | None = None,
                 fee_maker: float = 0.0002, fee_taker: float = 0.0004,
                 klines_limit: int = 500, drop_unclosed: bool = True,
                 params: dict[str, Any] | None = None) -> None:
        self.symbol = symbol
        self.environment = environment
        self._interval = interval
        self._klines_limit = klines_limit
        self._drop_unclosed = drop_unclosed
        if adapter is None:
            # Lazy import keeps the SDK/adapter out of the module load path for
            # callers that only touch providers/orders (and offline tests).
            from liang.exchange import MarketType, configured_exchange_adapter
            adapter = configured_exchange_adapter(
                MarketType.USDM_FUTURES,
                mode=environment,
            )
        self._adapter = adapter

        self._data = LiveDataProvider(symbol)
        self._account = LiveAccountProvider(fee_maker=fee_maker, fee_taker=fee_taker)
        self._positions = LivePositionProvider(symbol)
        self._gateway = LiveOrderGateway(adapter, symbol, dry_run=not allow_orders,
                                         live_confirmation=live_confirmation,
                                         fee_maker=fee_maker, fee_taker=fee_taker)
        self._orders_facade = OrdersFacade(self._gateway)
        self._ctx = RuntimeContext(
            data=self._data, account=self._account, positions=self._positions,
            orders=self._orders_facade, symbol=symbol, instrument_type="usdm_futures",
            params=params or {},
        )
        self._last_bar_time: int | None = None

    # --- accessors -----------------------------------------------------------
    @property
    def ctx(self) -> RuntimeContext:
        return self._ctx

    @property
    def order_gateway(self) -> LiveOrderGateway:
        return self._gateway

    @property
    def allow_orders(self) -> bool:
        return not self._gateway.dry_run

    # --- pull + drive --------------------------------------------------------
    async def sync(self) -> int | None:
        """Pull the latest venue state into the providers. Returns the current closed-bar time."""
        klines = await self._adapter.klines(symbol=self.symbol, interval=self._interval,
                                             limit=self._klines_limit)
        # The last REST kline is the still-forming interval; drop it so ctx.data
        # ends on the last CLOSED bar (matches the backtest decide-on-close contract).
        if self._drop_unclosed and len(klines) > 1:
            klines = klines[:-1]
        mark = await self._adapter.mark_price(symbol=self.symbol)
        account = self._adapter.account()
        positions = self._adapter.positions(symbol=self.symbol)

        self._data.refresh(klines, mark.get("markPrice", 0.0), mark.get("lastFundingRate", 0.0))
        self._account.refresh(account)
        self._positions.refresh(positions)
        if not klines:
            return None
        close = self._data.value("close") or float(mark.get("markPrice") or 0.0)
        self._orders_facade._advance(self._data.now, close)
        return self._data.now

    def _dispatch(self, strategy: Any) -> None:
        # Re-prepare each bar so precompute strategies see the fresh window;
        # ``ScriptStrategy.prepare`` just stores bars, so this is cheap for scripts.
        prepare = getattr(strategy, "prepare", None)
        if callable(prepare):
            prepare(self._data.bars())
        strategy.on_bar(self._ctx)

    async def step(self, strategy: Any) -> int | None:
        """``sync()`` then run the strategy once on the current bar. Returns the bar time."""
        bar_time = await self.sync()
        if bar_time is None:
            return None
        self._dispatch(strategy)
        self._last_bar_time = bar_time
        return bar_time

    async def run(self, strategy: Any, *, poll_seconds: float = 5.0, max_steps: int | None = None,
                  should_stop: Callable[[], bool] | None = None) -> int:
        """Poll and dispatch the strategy once per new closed bar. Returns steps taken.

        Cancellable/stepwise: checks ``should_stop`` each iteration and honors
        ``max_steps``. A future FastAPI service wraps this in a managed task and
        passes its own ``should_stop`` — no change to the session needed.
        """
        steps = 0
        while True:
            if should_stop is not None and should_stop():
                break
            if max_steps is not None and steps >= max_steps:
                break
            bar_time = await self.sync()
            if bar_time is not None and bar_time != self._last_bar_time:
                self._last_bar_time = bar_time
                self._dispatch(strategy)
                steps += 1
            if should_stop is not None and should_stop():
                break
            if max_steps is not None and steps >= max_steps:
                break
            await asyncio.sleep(poll_seconds)
        return steps

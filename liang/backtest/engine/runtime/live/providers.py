"""Live/demo providers backing ``ctx.data`` / ``ctx.account`` / ``ctx.positions``.

The mirror of ``runtime/providers.py`` (which projects the *simulated*
``FuturesAccount`` into the frozen view types) — here the same view types are
filled from a real venue read through ``FuturesExchangeAdapter``. A strategy sees
an identical ``RuntimeContext``; only the backing changes, which is the whole
point of the engine-agnostic contract in ``runtime/types.py``.

Pure ``*_view_from_dict`` mappers (normalized adapter dict → frozen view) are kept
free of any network/SDK import so they unit-test offline.
"""

from __future__ import annotations

from typing import Any

from ..contracts import AccountRead, PositionRead
from ..providers import DataProvider
from ..types import (
    AccountType,
    AccountView,
    BalanceView,
    PositionView,
    normalize_account_type,
)


# ─── Pure mappers (normalized dict → frozen view) ───────────────────────────


def account_view_from_dict(
    data: dict[str, Any],
    *,
    fee_maker: float = 0.0,
    fee_taker: float = 0.0,
    account_type: AccountType | str = AccountType.USDM_FUTURES,
) -> AccountView:
    """Map ``normalize_futures_account`` output to an ``AccountView``.

    Equity uses total *margin* balance (wallet + unrealized), matching how the
    account panel and the backtest ``AccountProvider.equity`` treat it.
    """
    assets = data.get("assets", []) if isinstance(data.get("assets"), list) else []
    balances = [
        BalanceView(
            asset=item.get("asset"),
            free=float(item.get("availableBalance") or 0.0),
            locked=max(float(item.get("walletBalance") or 0.0) - float(item.get("availableBalance") or 0.0), 0.0),
            wallet_balance=float(item.get("walletBalance") or 0.0),
            margin_available=True,
        )
        for item in assets
    ]
    return AccountView(
        account_type=normalize_account_type(account_type),
        equity=float(data.get("totalMarginBalance") or 0.0),
        wallet_balance=float(data.get("totalWalletBalance") or 0.0),
        available_balance=float(data.get("availableBalance") or 0.0),
        initial_margin=float(data.get("totalInitialMargin") or 0.0),
        maint_margin=float(data.get("totalMaintMargin") or 0.0),
        unrealized_pnl=float(data.get("totalUnrealizedProfit") or 0.0),
        fee_maker=fee_maker,
        fee_taker=fee_taker,
        balances=balances,
        permissions=[normalize_account_type(account_type).value],
    )


def position_view_from_dict(data: dict[str, Any]) -> PositionView:
    """Map ``normalize_futures_position`` output to a ``PositionView`` (signed qty)."""
    liq = data.get("liquidationPrice")
    bep = data.get("breakEvenPrice")
    return PositionView(
        symbol=data.get("symbol"),
        kind="futures",
        position_side=data.get("positionSide", "BOTH"),
        qty=float(data.get("positionAmt") or 0.0),
        entry_price=float(data.get("entryPrice") or 0.0),
        mark_price=float(data.get("markPrice") or 0.0),
        notional=float(data.get("notional") or 0.0),
        unrealized_pnl=float(data.get("unrealizedProfit") or 0.0),
        leverage=float(data.get("leverage") or 1.0) or 1.0,
        margin_mode=data.get("marginType") or "isolated",
        initial_margin=float(data.get("initialMargin") or 0.0),
        maint_margin=float(data.get("maintMargin") or 0.0),
        break_even_price=(float(bep) if bep else None),
        liquidation_price=(float(liq) if liq else None),
        updated_at=int(data.get("updateTime") or 0),
    )


# ─── Providers ──────────────────────────────────────────────────────────────


class LiveDataProvider(DataProvider):
    """``ctx.data`` over a rolling window of real bars.

    Subclasses ``DataProvider`` to inherit ``bars()`` / ``value()`` / ``indicator()``
    verbatim (the same causal indicator implementations the engines use); only the
    bar source differs — ``refresh`` swaps in the latest fetched window.
    """

    def __init__(self, symbol: str, instrument_type: str = "usdm_futures") -> None:
        super().__init__([], symbol, instrument_type)

    def refresh(self, bars: list[dict[str, Any]], mark_price: float, funding_rate: float) -> None:
        if not bars:
            self._bars = []
            self._index = 0
            self._mark_price = float(mark_price or 0.0)
            self._funding_rate = float(funding_rate or 0.0)
            return
        self._bars = bars
        self._advance(len(bars) - 1, float(mark_price or bars[-1]["close"]), float(funding_rate or 0.0))


class LiveAccountProvider(AccountRead):
    """``ctx.account`` — read-only view over the latest venue account snapshot.

    Mirrors the public surface of the backtest ``AccountProvider`` so a strategy
    reads ``ctx.account.equity`` / ``.available_balance`` identically.
    """

    def __init__(
        self,
        *,
        fee_maker: float = 0.0002,
        fee_taker: float = 0.0004,
        account_type: AccountType | str = AccountType.USDM_FUTURES,
    ) -> None:
        self._fee_maker = fee_maker
        self._fee_taker = fee_taker
        self._account_type = normalize_account_type(account_type)
        self._view = AccountView(
            account_type=self._account_type,
            equity=0.0,
            wallet_balance=0.0,
            available_balance=0.0,
            fee_maker=fee_maker,
            fee_taker=fee_taker,
        )

    def refresh(self, account: dict[str, Any]) -> None:
        self._view = account_view_from_dict(
            account,
            fee_maker=self._fee_maker,
            fee_taker=self._fee_taker,
            account_type=self._account_type,
        )

    @property
    def account_type(self) -> AccountType:
        return self._account_type

    @property
    def equity(self) -> float:
        return self._view.equity

    @property
    def wallet_balance(self) -> float:
        return self._view.wallet_balance

    @property
    def available_balance(self) -> float:
        return self._view.available_balance

    @property
    def initial_margin(self) -> float:
        return self._view.initial_margin

    @property
    def maint_margin(self) -> float:
        return self._view.maint_margin

    @property
    def unrealized_pnl(self) -> float:
        return self._view.unrealized_pnl

    @property
    def fee_maker(self) -> float:
        return self._fee_maker

    @property
    def fee_taker(self) -> float:
        return self._fee_taker

    def snapshot(self) -> AccountView:
        return self._view


class LivePositionProvider(PositionRead):
    """``ctx.positions`` — read-only view over the latest venue positions list."""

    def __init__(self, symbol: str) -> None:
        self._symbol = symbol
        self._views: list[PositionView] = []

    def refresh(self, positions: list[dict[str, Any]]) -> None:
        self._views = [position_view_from_dict(p) for p in positions if float(p.get("positionAmt") or 0.0) != 0.0]

    def list(self) -> list[PositionView]:
        return list(self._views)

    def get(self, symbol: str | None = None, side: str | None = None) -> PositionView | None:
        for view in self._views:
            if symbol is not None and symbol != view.symbol:
                continue
            if side is not None and side != view.position_side:
                continue
            return view
        return None

    def net_exposure(self, quote_asset: str = "USDT") -> float:
        """Signed notional exposure in the quote asset (>0 long, <0 short)."""
        total = 0.0
        for view in self._views:
            total += view.qty * (view.mark_price or 0.0)
        return total

"""Explicit strategy-runtime contracts shared by every backend.

The runtime has several physical implementations (bar replay, live/demo, and
observed-liquidity replay), but strategies must depend on one logical API.
These protocols turn that API from a docstring convention into an importable,
testable contract.  Concrete providers/gateways implement them structurally
and also inherit them explicitly so drift is visible during review and static
analysis.
"""

from __future__ import annotations

from abc import abstractmethod
from typing import Any, Protocol, Sequence, runtime_checkable

from .types import (
    AccountType,
    AccountView,
    FillView,
    OrderEstimate,
    OrderIntent,
    OrderTicket,
    OrderView,
    PositionView,
    PositionConfigView,
)


@runtime_checkable
class DataRead(Protocol):
    """Read-only market-data surface exposed as ``ctx.data``."""

    @property
    @abstractmethod
    def symbol(self) -> str: ...

    @property
    @abstractmethod
    def instrument_type(self) -> str: ...

    @property
    @abstractmethod
    def index(self) -> int: ...

    @property
    @abstractmethod
    def now(self) -> int: ...

    @abstractmethod
    def current_bar(self) -> dict[str, Any]: ...

    @abstractmethod
    def of(self, symbol: str) -> "DataRead": ...

    @abstractmethod
    def bars(
        self,
        timeframe: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    def value(self, field: str = "close", offset: int = 0) -> float | None: ...

    @abstractmethod
    def mark_price(self) -> float: ...

    @abstractmethod
    def funding_rate(self) -> float: ...

    @abstractmethod
    def indicator(
        self,
        name: str,
        source: Sequence[float] | None = None,
        timeframe: str | None = None,
        **kwargs: Any,
    ) -> Any: ...


@runtime_checkable
class AccountRead(Protocol):
    """Read-only funding-pool surface exposed as ``ctx.account``."""

    @property
    @abstractmethod
    def account_type(self) -> AccountType: ...

    @property
    @abstractmethod
    def equity(self) -> float: ...

    @property
    @abstractmethod
    def wallet_balance(self) -> float: ...

    @property
    @abstractmethod
    def available_balance(self) -> float: ...

    @property
    @abstractmethod
    def initial_margin(self) -> float: ...

    @property
    @abstractmethod
    def maint_margin(self) -> float: ...

    @property
    @abstractmethod
    def unrealized_pnl(self) -> float: ...

    @property
    @abstractmethod
    def fee_maker(self) -> float: ...

    @property
    @abstractmethod
    def fee_taker(self) -> float: ...

    @abstractmethod
    def snapshot(self) -> AccountView: ...


@runtime_checkable
class PositionRead(Protocol):
    """Read-only position surface exposed as ``ctx.positions``."""

    @abstractmethod
    def list(self) -> list[PositionView]: ...

    @abstractmethod
    def get(
        self,
        symbol: str | None = None,
        side: str | None = None,
    ) -> PositionView | None: ...

    @abstractmethod
    def net_exposure(self, quote_asset: str = "USDT") -> float: ...


@runtime_checkable
class UniverseControl(Protocol):
    """Static data candidates plus the subset currently allowed to open."""

    @property
    @abstractmethod
    def candidates(self) -> tuple[str, ...]: ...

    @property
    @abstractmethod
    def active_symbols(self) -> tuple[str, ...]: ...

    @abstractmethod
    def is_active(self, symbol: str) -> bool: ...

    @abstractmethod
    def set_active(self, symbols: str | Sequence[str]) -> tuple[str, ...]: ...


@runtime_checkable
class OrderGatewayLike(Protocol):
    """Backend boundary consumed by the shared ``OrdersFacade``."""

    @abstractmethod
    def next_client_order_id(self) -> str: ...

    @abstractmethod
    def place(
        self,
        intent: OrderIntent,
        *,
        now: int,
        reference_price: float | None = None,
    ) -> OrderTicket: ...

    @abstractmethod
    def cancel(self, client_order_id: str, *, now: int) -> bool: ...

    @abstractmethod
    def cancel_all(self, symbol: str | None = None, *, now: int) -> int: ...

    @abstractmethod
    def open_orders(self, symbol: str | None = None) -> list[OrderView]: ...

    @abstractmethod
    def open_order_count(self, symbol: str | None = None) -> int: ...

    @abstractmethod
    def get(self, client_order_id: str) -> OrderView | None: ...

    @abstractmethod
    def fills(self, client_order_id: str | None = None) -> list[FillView]: ...

    @abstractmethod
    def position_config(self, symbol: str) -> PositionConfigView: ...

    @abstractmethod
    def set_leverage(
        self,
        symbol: str,
        leverage: float,
        *,
        now: int,
    ) -> PositionConfigView: ...

    @abstractmethod
    def estimate(
        self,
        intent: OrderIntent,
        reference_price: float,
        *,
        is_maker: bool = False,
    ) -> OrderEstimate: ...


__all__ = [
    "AccountRead",
    "DataRead",
    "OrderGatewayLike",
    "PositionRead",
    "UniverseControl",
]

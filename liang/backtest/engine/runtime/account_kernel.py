"""Shared position ledger, account kernel, and margin policies.

The module owns backend-neutral accounting. Matchers and venue adapters submit
canonical ``FillEvent`` facts; they never mutate positions or balances.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
import math
from typing import Any, Protocol

from .config import RunConfig
from .types import (
    AccountType,
    AccountView,
    BalanceView,
    FillEvent,
    PositionView,
)


_EPSILON = 1e-12
_DEFAULT_BRACKET = ({
    "notionalFloor": 0.0,
    "notionalCap": float("inf"),
    "maintMarginRatio": 0.004,
    "cum": 0.0,
},)


class AccountKernelError(RuntimeError):
    """A canonical fill or account transition could not be applied safely."""


@dataclass(slots=True)
class LedgerPosition:
    symbol: str
    position_side: str
    quantity: float
    entry_price: float
    entry_time: int
    entry_sequence: int
    entry_index: int = 0
    entry_fee: float = 0.0
    entry_slippage: float = 0.0
    entry_reason: str = "fill"
    leverage: float = 1.0
    initial_margin: float = 0.0
    highest_price: float = 0.0
    lowest_price: float = 0.0
    funding_paid: float = 0.0
    stop_price: float | None = None
    take_price: float | None = None
    trail_pct: float | None = None

    @property
    def sign(self) -> int:
        return 1 if self.quantity > 0 else (-1 if self.quantity < 0 else 0)

    @property
    def side(self) -> str:
        return "LONG" if self.quantity > 0 else (
            "SHORT" if self.quantity < 0 else "FLAT"
        )

    def notional(self, mark_price: float) -> float:
        return abs(self.quantity) * float(mark_price)

    def unrealized_pnl(self, mark_price: float) -> float:
        return (float(mark_price) - self.entry_price) * self.quantity


@dataclass(frozen=True, slots=True)
class ClosedPositionSlice:
    key: str
    symbol: str
    position_side: str
    direction: str
    entry_time: int
    entry_sequence: int
    entry_index: int
    exit_time: int
    exit_sequence: int
    exit_index: int
    entry_price: float
    exit_price: float
    quantity: float
    entry_fee: float
    exit_fee: float
    entry_slippage: float
    exit_slippage: float
    funding: float
    gross_pnl: float
    entry_reason: str
    exit_reason: str
    leverage: float
    partial: bool
    liquidation: bool

    @property
    def fees(self) -> float:
        return self.entry_fee + self.exit_fee

    @property
    def net_pnl(self) -> float:
        return self.gross_pnl - self.fees + self.funding


@dataclass(slots=True)
class LedgerMutation:
    before: dict[str, LedgerPosition]
    after: dict[str, LedgerPosition]
    closed: list[ClosedPositionSlice] = field(default_factory=list)
    opened_keys: set[str] = field(default_factory=set)
    increased_keys: set[str] = field(default_factory=set)

    @property
    def realized_pnl(self) -> float:
        return sum(item.gross_pnl for item in self.closed)


class PositionLedger:
    """The only position mutation path used by the shared account kernel."""

    def __init__(
        self,
        *,
        market: str,
        position_mode: str,
        positions: dict[str, Any] | None = None,
        qualified_keys: bool = True,
        position_factory: type[Any] = LedgerPosition,
    ) -> None:
        self.market = str(market).lower()
        self.position_mode = str(position_mode).lower()
        if self.market not in {"spot", "futures"}:
            raise ValueError("PositionLedger market must be spot or futures")
        if self.position_mode not in {"one_way", "hedge"}:
            raise ValueError("PositionLedger mode must be one_way or hedge")
        if self.market == "spot" and self.position_mode != "one_way":
            raise ValueError("spot PositionLedger requires one_way mode")
        self.positions = positions if positions is not None else {}
        self.qualified_keys = bool(qualified_keys)
        self.position_factory = position_factory

    @staticmethod
    def canonical_key(symbol: str, position_side: str) -> str:
        return f"{str(symbol).upper()}:{str(position_side).upper()}"

    def key(self, symbol: str, position_side: str = "BOTH") -> str:
        symbol = str(symbol).upper()
        side = "BOTH" if self.position_mode == "one_way" else str(position_side).upper()
        return self.canonical_key(symbol, side) if self.qualified_keys else symbol

    def position(
        self,
        symbol: str,
        position_side: str = "BOTH",
    ) -> Any | None:
        return self.positions.get(self.key(symbol, position_side))

    def apply_fill(
        self,
        fill: FillEvent,
        *,
        leverage: float = 1.0,
        reason: str | None = None,
        index: int = 0,
        liquidation: bool = False,
    ) -> LedgerMutation:
        _validate_fill(fill)
        if not math.isfinite(leverage) or leverage <= 0:
            raise ValueError("fill leverage must be positive and finite")
        before = {
            key: _copy_position(position)
            for key, position in self.positions.items()
        }
        mutation = LedgerMutation(before=before, after={})
        if self.position_mode == "hedge":
            self._apply_hedge(
                fill,
                leverage=leverage,
                reason=reason or fill.role,
                index=index,
                liquidation=liquidation,
                mutation=mutation,
            )
        else:
            self._apply_one_way(
                fill,
                leverage=leverage,
                reason=reason or fill.role,
                index=index,
                liquidation=liquidation,
                mutation=mutation,
            )
        mutation.after = {
            key: _copy_position(position)
            for key, position in self.positions.items()
        }
        return mutation

    def _apply_one_way(
        self,
        fill: FillEvent,
        *,
        leverage: float,
        reason: str,
        index: int,
        liquidation: bool,
        mutation: LedgerMutation,
    ) -> None:
        key = self.key(fill.symbol, "BOTH")
        position = self.positions.get(key)
        signed = fill.quantity if fill.side == "BUY" else -fill.quantity
        incoming_sign = 1 if signed > 0 else -1
        if position is None:
            if self.market == "spot" and incoming_sign < 0:
                raise AccountKernelError("spot fill would create a short position")
            self.positions[key] = self._new_position(
                fill,
                position_side="BOTH",
                signed_quantity=signed,
                leverage=leverage,
                fee=fill.fee,
                slippage=fill.slippage,
                reason=reason,
                index=index,
            )
            mutation.opened_keys.add(key)
            return
        if position.sign == incoming_sign:
            self._add(
                position,
                signed_quantity=signed,
                fill=fill,
                leverage=leverage,
            )
            mutation.increased_keys.add(key)
            return

        closing = min(abs(position.quantity), fill.quantity)
        close_fraction = closing / fill.quantity
        self._close_slice(
            key,
            position,
            fill,
            quantity=closing,
            exit_fee=fill.fee * close_fraction,
            exit_slippage=fill.slippage * close_fraction,
            reason=reason,
            index=index,
            liquidation=liquidation,
            mutation=mutation,
        )
        remaining = fill.quantity - closing
        if remaining <= _EPSILON:
            return
        if self.market == "spot":
            raise AccountKernelError("spot fill would create a short position")
        self.positions[key] = self._new_position(
            fill,
            position_side="BOTH",
            signed_quantity=incoming_sign * remaining,
            leverage=leverage,
            fee=fill.fee * (remaining / fill.quantity),
            slippage=fill.slippage * (remaining / fill.quantity),
            reason=reason,
            index=index,
        )
        mutation.opened_keys.add(key)

    def _apply_hedge(
        self,
        fill: FillEvent,
        *,
        leverage: float,
        reason: str,
        index: int,
        liquidation: bool,
        mutation: LedgerMutation,
    ) -> None:
        position_side = str(fill.position_side).upper()
        if position_side not in {"LONG", "SHORT"}:
            raise AccountKernelError("hedge fills require position_side LONG or SHORT")
        opening = (position_side == "LONG" and fill.side == "BUY") or (
            position_side == "SHORT" and fill.side == "SELL"
        )
        key = self.key(fill.symbol, position_side)
        position = self.positions.get(key)
        sign = 1 if position_side == "LONG" else -1
        if opening:
            if position is None:
                self.positions[key] = self._new_position(
                    fill,
                    position_side=position_side,
                    signed_quantity=sign * fill.quantity,
                    leverage=leverage,
                    fee=fill.fee,
                    slippage=fill.slippage,
                    reason=reason,
                    index=index,
                )
                mutation.opened_keys.add(key)
            else:
                self._add(
                    position,
                    signed_quantity=sign * fill.quantity,
                    fill=fill,
                    leverage=leverage,
                )
                mutation.increased_keys.add(key)
            return
        if position is None:
            raise AccountKernelError("hedge close fill has no position")
        if fill.quantity > abs(position.quantity) + _EPSILON:
            raise AccountKernelError("hedge close fill exceeds position quantity")
        self._close_slice(
            key,
            position,
            fill,
            quantity=fill.quantity,
            exit_fee=fill.fee,
            exit_slippage=fill.slippage,
            reason=reason,
            index=index,
            liquidation=liquidation,
            mutation=mutation,
        )

    def _new_position(
        self,
        fill: FillEvent,
        *,
        position_side: str,
        signed_quantity: float,
        leverage: float,
        fee: float,
        slippage: float,
        reason: str,
        index: int,
    ) -> Any:
        margin = 0.0 if self.market == "spot" else (
            abs(signed_quantity) * fill.price / leverage
        )
        return self.position_factory(
            symbol=str(fill.symbol).upper(),
            position_side=position_side,
            quantity=signed_quantity,
            entry_price=fill.price,
            entry_time=fill.time,
            entry_sequence=fill.sequence,
            entry_index=index,
            entry_fee=fee,
            entry_slippage=slippage,
            entry_reason=reason,
            leverage=leverage,
            initial_margin=margin,
            highest_price=fill.price,
            lowest_price=fill.price,
        )

    @staticmethod
    def _add(
        position: Any,
        *,
        signed_quantity: float,
        fill: FillEvent,
        leverage: float,
    ) -> None:
        old = abs(position.quantity)
        added = abs(signed_quantity)
        position.entry_price = (
            position.entry_price * old + fill.price * added
        ) / (old + added)
        position.quantity += signed_quantity
        position.entry_fee += fill.fee
        position.entry_slippage += fill.slippage
        position.initial_margin += fill.price * added / leverage
        position.leverage = leverage
        position.highest_price = max(position.highest_price, fill.price)
        position.lowest_price = min(position.lowest_price, fill.price)

    def _close_slice(
        self,
        key: str,
        position: Any,
        fill: FillEvent,
        *,
        quantity: float,
        exit_fee: float,
        exit_slippage: float,
        reason: str,
        index: int,
        liquidation: bool,
        mutation: LedgerMutation,
    ) -> None:
        original = abs(position.quantity)
        if quantity <= 0 or quantity > original + _EPSILON:
            raise AccountKernelError("fill close quantity exceeds its position")
        fraction = min(quantity / original, 1.0)
        signed_quantity = position.sign * quantity
        entry_fee = position.entry_fee * fraction
        entry_slippage = position.entry_slippage * fraction
        funding = position.funding_paid * fraction
        gross = (fill.price - position.entry_price) * signed_quantity
        position.highest_price = max(position.highest_price, fill.price)
        position.lowest_price = min(position.lowest_price, fill.price)
        mutation.closed.append(ClosedPositionSlice(
            key=key,
            symbol=str(getattr(position, "symbol", fill.symbol)).upper(),
            position_side=str(getattr(position, "position_side", "BOTH")),
            direction=position.side,
            entry_time=position.entry_time,
            entry_sequence=int(getattr(position, "entry_sequence", 0)),
            entry_index=position.entry_index,
            exit_time=fill.time,
            exit_sequence=fill.sequence,
            exit_index=index,
            entry_price=position.entry_price,
            exit_price=fill.price,
            quantity=quantity,
            entry_fee=entry_fee,
            exit_fee=exit_fee,
            entry_slippage=entry_slippage,
            exit_slippage=exit_slippage,
            funding=funding,
            gross_pnl=gross,
            entry_reason=position.entry_reason,
            exit_reason=reason,
            leverage=position.leverage,
            partial=quantity < original - _EPSILON,
            liquidation=liquidation,
        ))
        position.quantity -= signed_quantity
        position.entry_fee -= entry_fee
        position.entry_slippage -= entry_slippage
        position.initial_margin *= 1.0 - fraction
        position.funding_paid -= funding
        if abs(position.quantity) <= _EPSILON:
            self.positions.pop(key, None)


class MarginPolicy(Protocol):
    name: str

    def validate_fill(self, account: "AccountKernel", fill: FillEvent) -> None: ...

    def apply_fill(
        self,
        account: "AccountKernel",
        fill: FillEvent,
        mutation: LedgerMutation,
    ) -> None: ...

    def available_balance(self, account: "AccountKernel") -> float: ...

    def apply_funding(
        self,
        account: "AccountKernel",
        key: str,
        wallet_delta: float,
    ) -> None: ...


class CashPolicy:
    name = "cash"

    def validate_fill(self, account: "AccountKernel", fill: FillEvent) -> None:
        position = account.ledger.position(fill.symbol, "BOTH")
        if fill.side == "SELL" and (
            position is None or fill.quantity > position.quantity + _EPSILON
        ):
            raise AccountKernelError("spot fill would create negative inventory")
        if fill.side == "BUY" and fill.notional + fill.fee > account._free_wallet + _EPSILON:
            raise AccountKernelError("insufficient spot cash")

    def apply_fill(
        self,
        account: "AccountKernel",
        fill: FillEvent,
        mutation: LedgerMutation,
    ) -> None:
        account._free_wallet += (
            fill.notional - fill.fee
            if fill.side == "SELL"
            else -(fill.notional + fill.fee)
        )

    def available_balance(self, account: "AccountKernel") -> float:
        return max(account._free_wallet, 0.0)

    def apply_funding(
        self,
        account: "AccountKernel",
        key: str,
        wallet_delta: float,
    ) -> None:
        raise AccountKernelError("spot cash accounts do not settle funding")


class CrossMarginPolicy:
    name = "cross"

    def validate_fill(self, account: "AccountKernel", fill: FillEvent) -> None:
        if not account._fill_increases_exposure(fill):
            return
        if not account.enforce_initial_margin:
            return
        leverage = account.config.leverage_for(fill.symbol)
        added_margin = fill.notional / leverage
        if added_margin > self.available_balance(account) + _EPSILON:
            raise AccountKernelError("insufficient cross initial margin")

    def apply_fill(
        self,
        account: "AccountKernel",
        fill: FillEvent,
        mutation: LedgerMutation,
    ) -> None:
        account._free_wallet += mutation.realized_pnl - fill.fee

    def available_balance(self, account: "AccountKernel") -> float:
        return max(account.equity - account.initial_margin, 0.0)

    def apply_funding(
        self,
        account: "AccountKernel",
        key: str,
        wallet_delta: float,
    ) -> None:
        account._free_wallet += wallet_delta


class IsolatedMarginPolicy:
    name = "isolated"

    def validate_fill(self, account: "AccountKernel", fill: FillEvent) -> None:
        if not account._fill_increases_exposure(fill):
            return
        if not account.enforce_initial_margin:
            return
        leverage = account.leverage_for(fill.symbol)
        required = fill.notional / leverage + max(fill.fee, 0.0)
        if required > account._free_wallet + _EPSILON:
            raise AccountKernelError("insufficient isolated initial margin")

    def apply_fill(
        self,
        account: "AccountKernel",
        fill: FillEvent,
        mutation: LedgerMutation,
    ) -> None:
        closed_exit_fees = 0.0
        for item in mutation.closed:
            closed_exit_fees += item.exit_fee
            prior = mutation.before[item.key]
            before_balance = account.isolated_balances.get(
                item.key,
                prior.initial_margin - prior.entry_fee + prior.funding_paid,
            )
            fraction = min(item.quantity / abs(prior.quantity), 1.0)
            released_base = before_balance * fraction
            release = released_base + item.gross_pnl - item.exit_fee
            account._free_wallet += release
            if fraction >= 1.0 - _EPSILON:
                account.isolated_balances.pop(item.key, None)
            else:
                account.isolated_balances[item.key] = before_balance - released_base

        remaining_fee = fill.fee - closed_exit_fees
        for key in sorted(mutation.opened_keys | mutation.increased_keys):
            fully_closed = any(
                item.key == key and not item.partial
                for item in mutation.closed
            )
            before_margin = (
                0.0
                if fully_closed
                else (
                    mutation.before.get(key).initial_margin
                    if key in mutation.before
                    else 0.0
                )
            )
            after_margin = mutation.after[key].initial_margin
            transfer = max(after_margin - before_margin, 0.0)
            if transfer > account._free_wallet + _EPSILON:
                raise AccountKernelError("isolated margin transfer exceeds free wallet")
            account._free_wallet -= transfer
            account.isolated_balances[key] = (
                account.isolated_balances.get(key, 0.0)
                + transfer
                - remaining_fee
            )
            remaining_fee = 0.0
        if remaining_fee > _EPSILON:
            # A close with no surviving position releases the fee through the
            # corresponding closed slice above. This branch only covers a
            # malformed allocation and therefore fails closed.
            raise AccountKernelError("isolated fill fee could not be attributed")

    def available_balance(self, account: "AccountKernel") -> float:
        return max(account._free_wallet, 0.0)

    def apply_funding(
        self,
        account: "AccountKernel",
        key: str,
        wallet_delta: float,
    ) -> None:
        if key not in account.isolated_balances:
            raise AccountKernelError("isolated funding has no position balance")
        account.isolated_balances[key] += wallet_delta


@dataclass
class AccountKernel:
    """Authoritative replay account composed from a ledger and margin policy."""

    config: RunConfig
    initial_capital: float
    maintenance_brackets_by_symbol: Mapping[str, list[dict[str, Any]]] = field(
        default_factory=dict
    )
    fee_maker: float = 0.0
    fee_taker: float = 0.0
    qualified_position_keys: bool = True
    position_factory: type[Any] = LedgerPosition
    enforce_initial_margin: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.config, RunConfig):
            raise TypeError("AccountKernel config must be RunConfig")
        if not math.isfinite(self.initial_capital) or self.initial_capital <= 0:
            raise ValueError("initial_capital must be positive and finite")
        self._free_wallet = float(self.initial_capital)
        self.isolated_balances: dict[str, float] = {}
        self.ledger = PositionLedger(
            market=self.config.market,
            position_mode=self.config.position_mode,
            qualified_keys=self.qualified_position_keys,
            position_factory=self.position_factory,
        )
        self.leverage_overrides: dict[str, float] = {}
        policies: dict[str, MarginPolicy] = {
            "cash": CashPolicy(),
            "cross": CrossMarginPolicy(),
            "isolated": IsolatedMarginPolicy(),
        }
        self.policy = policies[self.config.margin_mode]
        self.marks: dict[str, float] = {}
        self.trades: list[dict[str, Any]] = []
        self.funding_events: list[dict[str, Any]] = []
        self.liquidation_events: list[dict[str, Any]] = []
        self.total_fees = 0.0
        self.total_maker_fees = 0.0
        self.total_taker_fees = 0.0
        self.total_slippage = 0.0
        self.total_precision_loss = 0.0
        self.total_funding = 0.0
        self.liquidation_count = 0
        self.total_liquidation_fees = 0.0
        self._last_sequence = 0
        self._event_fingerprints: dict[str, tuple[Any, ...]] = {}
        self.maintenance_brackets_by_symbol = {
            str(symbol).upper(): [dict(item) for item in rows]
            for symbol, rows in self.maintenance_brackets_by_symbol.items()
        }

    @property
    def positions(self) -> dict[str, LedgerPosition]:
        return self.ledger.positions

    @property
    def wallet_balance(self) -> float:
        if self.config.margin_mode == "isolated":
            return self._free_wallet + sum(self.isolated_balances.values())
        return self._free_wallet

    @property
    def initial_margin(self) -> float:
        if self.config.market == "spot":
            return 0.0
        return sum(position.initial_margin for position in self.positions.values())

    @property
    def unrealized_pnl(self) -> float:
        if self.config.market == "spot":
            return 0.0
        return sum(
            position.unrealized_pnl(self._mark(position.symbol))
            for position in self.positions.values()
        )

    @property
    def equity(self) -> float:
        if self.config.market == "spot":
            return self._free_wallet + sum(
                position.quantity * self._mark(position.symbol)
                for position in self.positions.values()
            )
        return self.wallet_balance + self.unrealized_pnl

    @property
    def available_balance(self) -> float:
        return self.policy.available_balance(self)

    @property
    def maintenance_margin(self) -> float:
        return sum(
            self.maintenance_margin_for(position.symbol, position.position_side)
            for position in self.positions.values()
        )

    def maintenance_margin_for(
        self,
        symbol: str,
        position_side: str = "BOTH",
    ) -> float:
        if self.config.market == "spot":
            return 0.0
        position = self.ledger.position(symbol, position_side)
        if position is None:
            return 0.0
        notional = position.notional(self._mark(symbol))
        bracket = self._maintenance_bracket(symbol, notional)
        return max(
            notional * float(bracket.get("maintMarginRatio", 0.0))
            - float(bracket.get("cum", 0.0)),
            0.0,
        )

    def update_marks(self, marks: Mapping[str, float]) -> None:
        candidate = {
            str(symbol).upper(): float(value)
            for symbol, value in marks.items()
        }
        if any(not math.isfinite(value) or value <= 0 for value in candidate.values()):
            raise ValueError("account marks must be positive and finite")
        self.marks.update(candidate)

    def leverage_for(self, symbol: str) -> float:
        key = str(symbol).upper()
        return self.leverage_overrides.get(key, self.config.leverage_for(key))

    def register_symbol(self, symbol: str, *, leverage: float = 1.0) -> None:
        key = str(symbol).strip().upper()
        if key in self.config.symbols:
            return
        symbols = list(self.config.symbols)
        if symbols == ["__PRIMARY__"] and not self.positions and self._last_sequence == 0:
            symbols = [key]
        else:
            symbols.append(key)
        leverage_by_symbol = dict(self.config.leverage_by_symbol)
        leverage_by_symbol.pop("__PRIMARY__", None)
        leverage_by_symbol[key] = float(leverage)
        self.config = RunConfig(
            market=self.config.market,
            symbols=tuple(symbols),
            primary_symbol=(
                key if self.config.primary_symbol == "__PRIMARY__" else self.config.primary_symbol
            ),
            timeframe=self.config.timeframe,
            margin_mode=self.config.margin_mode,
            position_mode=self.config.position_mode,
            leverage_by_symbol=leverage_by_symbol,
            execution_mode=self.config.execution_mode,
        )

    def set_leverage(self, symbol: str, leverage: float) -> None:
        value = float(leverage)
        if not math.isfinite(value) or not 1.0 <= value <= 125.0:
            raise ValueError("account leverage must be finite and between 1 and 125")
        if self.config.market == "spot" and value != 1.0:
            raise ValueError("spot account leverage must remain 1x")
        self.register_symbol(symbol, leverage=value)
        self.leverage_overrides[str(symbol).upper()] = value

    def absorb_wallet_deficit(self) -> float:
        deficit = max(-self.wallet_balance, 0.0)
        if deficit:
            self._free_wallet += deficit
        return deficit

    def apply_fill(self, fill: FillEvent) -> LedgerMutation:
        _validate_fill(fill, require_identity=True)
        self.register_symbol(fill.symbol)
        self.marks.setdefault(str(fill.symbol).upper(), float(fill.price))
        fingerprint = _fill_fingerprint(fill)
        previous = self._event_fingerprints.get(fill.source_event_id)
        if previous is not None:
            if previous == fingerprint:
                raise AccountKernelError("duplicate FillEvent consumption refused")
            raise AccountKernelError("FillEvent source identity conflicts with prior fact")
        if fill.sequence <= self._last_sequence:
            raise AccountKernelError("FillEvent sequence is duplicate or out of order")
        self.policy.validate_fill(self, fill)
        leverage = self.leverage_for(fill.symbol)
        mutation = self.ledger.apply_fill(
            fill,
            leverage=leverage,
            reason=fill.role,
            index=fill.sequence,
            liquidation=fill.role == "liquidation",
        )
        self.policy.apply_fill(self, fill, mutation)
        self.total_fees += fill.fee
        if fill.is_maker:
            self.total_maker_fees += fill.fee
        else:
            self.total_taker_fees += fill.fee
        self.total_slippage += fill.slippage
        self.total_precision_loss += fill.precision_loss
        for item in mutation.closed:
            self.trades.append(self._trade_record(item))
        self._event_fingerprints[fill.source_event_id] = fingerprint
        self._last_sequence = fill.sequence
        return mutation

    def settle_funding(
        self,
        *,
        symbol: str,
        rate: float,
        mark_price: float,
        time: int,
        position_side: str = "BOTH",
    ) -> dict[str, Any] | None:
        if self.config.market == "spot":
            return None
        position = self.ledger.position(symbol, position_side)
        if position is None:
            return None
        key = self.ledger.key(symbol, position_side)
        payment = position.quantity * float(mark_price) * float(rate)
        wallet_delta = -payment
        self.policy.apply_funding(self, key, wallet_delta)
        position.funding_paid += wallet_delta
        self.total_funding += wallet_delta
        event = {
            "eventType": "FUNDING",
            "time": int(time),
            "symbol": str(symbol).upper(),
            "positionSide": position.position_side,
            "rate": float(rate),
            "markPrice": float(mark_price),
            "positionQty": position.quantity,
            "payment": payment,
            "walletDelta": wallet_delta,
            "walletBalance": self.wallet_balance,
        }
        self.funding_events.append(event)
        return event

    def liquidation_candidates(self) -> tuple[str, ...]:
        if self.config.market == "spot" or not self.positions:
            return ()
        if self.config.margin_mode == "cross":
            return (
                tuple(sorted(self.positions))
                if self.equity < self.maintenance_margin
                else ()
            )
        candidates = []
        for key, position in sorted(self.positions.items()):
            balance = self.isolated_balances.get(key, 0.0)
            position_equity = balance + position.unrealized_pnl(
                self._mark(position.symbol)
            )
            if position_equity < self.maintenance_margin_for(
                position.symbol,
                position.position_side,
            ):
                candidates.append(key)
        return tuple(candidates)

    def liquidate(
        self,
        *,
        time: int,
        taker_fee_rate: float,
        insurance_fee_rate: float,
    ) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for key in self.liquidation_candidates():
            position = self.positions.get(key)
            if position is None:
                continue
            price = self._mark(position.symbol)
            quantity = abs(position.quantity)
            position_quantity = position.quantity
            position_symbol = position.symbol
            position_side = position.position_side
            fee = quantity * price * (
                max(float(taker_fee_rate), 0.0)
                + max(float(insurance_fee_rate), 0.0)
            )
            sequence = self._last_sequence + 1
            fill = FillEvent(
                fill_id=f"liquidation-{sequence}",
                engine_order_id=f"liquidation-{sequence}",
                client_order_id=f"liquidation-{sequence}",
                symbol=position.symbol,
                side="SELL" if position.sign > 0 else "BUY",
                price=price,
                quantity=quantity,
                fee=fee,
                slippage=0.0,
                precision_loss=0.0,
                notional=quantity * price,
                is_maker=False,
                time=int(time),
                role="liquidation",
                position_side=position.position_side,
                sequence=sequence,
                source_event_id=f"liquidation:{key}:{sequence}",
                liquidity_role="taker",
                backend_timestamp=int(time),
            )
            self.apply_fill(fill)
            self.liquidation_count += 1
            self.total_liquidation_fees += fee
            event = {
                "eventType": "LIQUIDATION",
                "time": int(time),
                "symbol": position_symbol,
                "positionSide": position_side,
                "markPrice": price,
                "positionQty": position_quantity,
                "notional": quantity * price,
                "fee": fee,
                "marginMode": self.config.margin_mode,
            }
            self.liquidation_events.append(event)
            events.append(event)
        return events

    def account_view(self) -> AccountView:
        account_type = (
            AccountType.SPOT
            if self.config.market == "spot"
            else AccountType.USDM_FUTURES
        )
        return AccountView(
            account_type=account_type,
            equity=self.equity,
            wallet_balance=self.wallet_balance,
            available_balance=self.available_balance,
            initial_margin=self.initial_margin,
            maint_margin=self.maintenance_margin,
            unrealized_pnl=self.unrealized_pnl,
            fee_maker=self.fee_maker,
            fee_taker=self.fee_taker,
            balances=[BalanceView(
                asset="USDT",
                free=self.available_balance,
                locked=self.initial_margin,
                wallet_balance=self.wallet_balance,
                margin_available=self.config.market == "futures",
            )],
            permissions=[account_type.value],
        )

    def position_views(self, *, updated_at: int = 0) -> list[PositionView]:
        result = []
        for position in sorted(
            self.positions.values(),
            key=lambda item: (item.symbol, item.position_side),
        ):
            mark = self._mark(position.symbol)
            result.append(PositionView(
                symbol=position.symbol,
                kind="synthetic_spot" if self.config.market == "spot" else "futures",
                position_side=position.position_side,
                qty=position.quantity,
                entry_price=position.entry_price,
                mark_price=mark,
                notional=position.notional(mark),
                unrealized_pnl=position.unrealized_pnl(mark),
                leverage=position.leverage,
                margin_mode=self.config.margin_mode,
                initial_margin=position.initial_margin,
                maint_margin=self.maintenance_margin_for(
                    position.symbol,
                    position.position_side,
                ),
                break_even_price=position.entry_price,
                liquidation_price=None,
                updated_at=updated_at,
            ))
        return result

    def project_venue_snapshot(
        self,
        account: AccountView,
        positions: list[PositionView],
    ) -> None:
        """Atomically replace the mirror from one authoritative venue snapshot."""
        if not isinstance(account, AccountView):
            raise TypeError("venue account projection requires AccountView")
        wallet = float(account.wallet_balance)
        if not math.isfinite(wallet):
            raise ValueError("venue wallet balance must be finite")
        projected: dict[str, LedgerPosition] = {}
        marks: dict[str, float] = {}
        isolated: dict[str, float] = {}
        for view in positions:
            if not isinstance(view, PositionView):
                raise TypeError("venue position projection requires PositionView")
            if abs(float(view.qty)) <= _EPSILON:
                continue
            symbol = str(view.symbol).upper()
            self.register_symbol(symbol, leverage=float(view.leverage or 1.0))
            mark = float(view.mark_price or 0.0)
            if not math.isfinite(mark) or mark <= 0:
                raise ValueError("venue position mark price must be positive and finite")
            side = (
                "BOTH"
                if self.config.position_mode == "one_way"
                else str(view.position_side).upper()
            )
            key = self.ledger.key(symbol, side)
            leverage = float(view.leverage or self.leverage_for(symbol))
            self.leverage_overrides[symbol] = leverage
            projected[key] = LedgerPosition(
                symbol=symbol,
                position_side=side,
                quantity=float(view.qty),
                entry_price=float(view.entry_price),
                entry_time=int(view.updated_at),
                entry_sequence=0,
                leverage=leverage,
                initial_margin=max(float(view.initial_margin), 0.0),
                highest_price=max(float(view.entry_price), mark),
                lowest_price=min(float(view.entry_price), mark),
            )
            marks[symbol] = mark
            if self.config.margin_mode == "isolated":
                isolated[key] = max(float(view.initial_margin), 0.0)
        isolated_total = sum(isolated.values())
        free_wallet = wallet - isolated_total
        candidate_positions = dict(projected)
        candidate_marks = dict(marks)
        candidate_isolated = dict(isolated)
        self.ledger.positions.clear()
        self.ledger.positions.update(candidate_positions)
        self.marks = candidate_marks
        self.isolated_balances = candidate_isolated
        self._free_wallet = free_wallet if self.config.margin_mode == "isolated" else wallet

    def snapshot(self) -> dict[str, Any]:
        return {
            "version": 1,
            "runConfig": self.config.to_dict(),
            "initialCapital": self.initial_capital,
            "freeWallet": self._free_wallet,
            "isolatedBalances": dict(sorted(self.isolated_balances.items())),
            "marks": dict(sorted(self.marks.items())),
            "leverageOverrides": dict(sorted(self.leverage_overrides.items())),
            "positions": {
                key: asdict(position)
                for key, position in sorted(self.positions.items())
            },
            "trades": [dict(item) for item in self.trades],
            "fundingEvents": [dict(item) for item in self.funding_events],
            "liquidationEvents": [dict(item) for item in self.liquidation_events],
            "totals": {
                "fees": self.total_fees,
                "makerFees": self.total_maker_fees,
                "takerFees": self.total_taker_fees,
                "slippage": self.total_slippage,
                "precisionLoss": self.total_precision_loss,
                "funding": self.total_funding,
                "liquidations": self.liquidation_count,
                "liquidationFees": self.total_liquidation_fees,
            },
            "lastSequence": self._last_sequence,
            "eventFingerprints": {
                key: list(value)
                for key, value in sorted(self._event_fingerprints.items())
            },
        }

    def restore(self, snapshot: Mapping[str, Any]) -> None:
        if snapshot.get("version") != 1:
            raise AccountKernelError("unsupported AccountKernel checkpoint")
        checkpoint_config = snapshot.get("runConfig")
        if checkpoint_config != self.config.to_dict():
            if not isinstance(checkpoint_config, Mapping):
                raise AccountKernelError("AccountKernel checkpoint RunConfig mismatch")
            candidate = RunConfig(
                market=str(checkpoint_config.get("market") or ""),
                symbols=tuple(checkpoint_config.get("symbols") or ()),
                primary_symbol=str(checkpoint_config.get("primarySymbol") or ""),
                timeframe=str(checkpoint_config.get("timeframe") or ""),
                margin_mode=str(checkpoint_config.get("marginMode") or ""),
                position_mode=str(checkpoint_config.get("positionMode") or ""),
                leverage_by_symbol=dict(
                    checkpoint_config.get("leverageBySymbol") or {}
                ),
                execution_mode=str(checkpoint_config.get("executionMode") or ""),
            )
            current_identity = (
                self.config.market,
                self.config.timeframe,
                self.config.margin_mode,
                self.config.position_mode,
                self.config.execution_mode,
            )
            candidate_identity = (
                candidate.market,
                candidate.timeframe,
                candidate.margin_mode,
                candidate.position_mode,
                candidate.execution_mode,
            )
            if candidate_identity != current_identity:
                raise AccountKernelError("AccountKernel checkpoint RunConfig mismatch")
            self.config = candidate
        self._free_wallet = float(snapshot["freeWallet"])
        self.isolated_balances = {
            str(key): float(value)
            for key, value in dict(snapshot.get("isolatedBalances") or {}).items()
        }
        self.marks = {
            str(key): float(value)
            for key, value in dict(snapshot.get("marks") or {}).items()
        }
        self.leverage_overrides = {
            str(key): float(value)
            for key, value in dict(snapshot.get("leverageOverrides") or {}).items()
        }
        self.positions.clear()
        self.positions.update({
            str(key): LedgerPosition(**dict(value))
            for key, value in dict(snapshot.get("positions") or {}).items()
        })
        self.trades = [dict(item) for item in snapshot.get("trades") or []]
        self.funding_events = [dict(item) for item in snapshot.get("fundingEvents") or []]
        self.liquidation_events = [
            dict(item) for item in snapshot.get("liquidationEvents") or []
        ]
        totals = dict(snapshot.get("totals") or {})
        self.total_fees = float(totals.get("fees", 0.0))
        self.total_maker_fees = float(totals.get("makerFees", 0.0))
        self.total_taker_fees = float(totals.get("takerFees", 0.0))
        self.total_slippage = float(totals.get("slippage", 0.0))
        self.total_precision_loss = float(totals.get("precisionLoss", 0.0))
        self.total_funding = float(totals.get("funding", 0.0))
        self.liquidation_count = int(totals.get("liquidations", 0))
        self.total_liquidation_fees = float(totals.get("liquidationFees", 0.0))
        self._last_sequence = int(snapshot.get("lastSequence", 0))
        self._event_fingerprints = {
            str(key): tuple(value)
            for key, value in dict(snapshot.get("eventFingerprints") or {}).items()
        }

    def _fill_increases_exposure(self, fill: FillEvent) -> bool:
        if self.config.position_mode == "hedge":
            return (fill.position_side == "LONG" and fill.side == "BUY") or (
                fill.position_side == "SHORT" and fill.side == "SELL"
            )
        position = self.ledger.position(fill.symbol, "BOTH")
        if position is None:
            return True
        incoming = 1 if fill.side == "BUY" else -1
        return incoming == position.sign or fill.quantity > abs(position.quantity) + _EPSILON

    def _mark(self, symbol: str) -> float:
        try:
            return self.marks[str(symbol).upper()]
        except KeyError as exc:
            raise AccountKernelError(f"mark price is unavailable for {symbol}") from exc

    def _maintenance_bracket(self, symbol: str, notional: float) -> dict[str, Any]:
        rows = self.maintenance_brackets_by_symbol.get(
            str(symbol).upper(),
            list(_DEFAULT_BRACKET),
        )
        if not rows:
            raise AccountKernelError(
                f"maintenance brackets are unavailable for {str(symbol).upper()}"
            )
        ordered = sorted(rows, key=lambda item: float(item.get("notionalFloor", 0.0)))
        for row in ordered:
            if notional <= float(row.get("notionalCap", float("inf"))):
                return row
        return ordered[-1]

    def _trade_record(self, item: ClosedPositionSlice) -> dict[str, Any]:
        return {
            "tradeId": f"T{len(self.trades) + 1:06d}",
            "symbol": item.symbol,
            "direction": item.direction,
            "positionSide": item.position_side,
            "marginMode": self.config.margin_mode,
            "entryTime": item.entry_time,
            "exitTime": item.exit_time,
            "entrySequence": item.entry_sequence,
            "exitSequence": item.exit_sequence,
            "entryPrice": item.entry_price,
            "exitPrice": item.exit_price,
            "quantity": item.quantity,
            "fees": item.fees,
            "slippage": item.entry_slippage + item.exit_slippage,
            "fundingPaid": item.funding,
            "grossPnl": item.gross_pnl,
            "pnl": item.net_pnl,
            "entryReason": item.entry_reason,
            "exitReason": item.exit_reason,
            "partial": item.partial,
            "liquidation": item.liquidation,
        }


def _copy_position(position: Any) -> LedgerPosition:
    return LedgerPosition(
        symbol=str(getattr(position, "symbol", "")),
        position_side=str(getattr(position, "position_side", "BOTH")),
        quantity=float(position.quantity),
        entry_price=float(position.entry_price),
        entry_time=int(position.entry_time),
        entry_sequence=int(getattr(position, "entry_sequence", 0)),
        entry_index=int(getattr(position, "entry_index", 0)),
        entry_fee=float(position.entry_fee),
        entry_slippage=float(getattr(position, "entry_slippage", 0.0)),
        entry_reason=str(getattr(position, "entry_reason", "fill")),
        leverage=float(getattr(position, "leverage", 1.0)),
        initial_margin=float(getattr(position, "initial_margin", 0.0)),
        highest_price=float(getattr(position, "highest_price", position.entry_price)),
        lowest_price=float(getattr(position, "lowest_price", position.entry_price)),
        funding_paid=float(getattr(position, "funding_paid", 0.0)),
        stop_price=getattr(position, "stop_price", None),
        take_price=getattr(position, "take_price", None),
        trail_pct=getattr(position, "trail_pct", None),
    )


def _validate_fill(fill: FillEvent, *, require_identity: bool = False) -> None:
    if not isinstance(fill, FillEvent):
        raise TypeError("account mutations require a canonical FillEvent")
    if fill.side not in {"BUY", "SELL"}:
        raise ValueError("FillEvent side must be BUY or SELL")
    for label, value in (
        ("price", fill.price),
        ("quantity", fill.quantity),
        ("fee", fill.fee),
        ("slippage", fill.slippage),
        ("precision_loss", fill.precision_loss),
        ("notional", fill.notional),
    ):
        if not math.isfinite(value):
            raise ValueError(f"FillEvent {label} must be finite")
    if fill.price <= 0 or fill.quantity <= 0 or fill.notional <= 0:
        raise ValueError("FillEvent price, quantity, and notional must be positive")
    tolerance = max(abs(fill.notional), 1.0) * 1e-10
    if abs(fill.notional - fill.price * fill.quantity) > tolerance:
        raise ValueError("FillEvent notional must equal price * quantity")
    if fill.slippage < 0 or fill.precision_loss < 0:
        raise ValueError("FillEvent execution costs must be non-negative")
    if require_identity and (
        fill.sequence <= 0 or not str(fill.source_event_id).strip()
    ):
        raise ValueError("FillEvent requires a positive sequence and source identity")


def _fill_fingerprint(fill: FillEvent) -> tuple[Any, ...]:
    return (
        fill.fill_id,
        fill.engine_order_id,
        fill.client_order_id,
        fill.symbol,
        fill.side,
        fill.position_side,
        fill.price,
        fill.quantity,
        fill.fee,
        fill.notional,
        fill.time,
        fill.sequence,
    )


__all__ = [
    "AccountKernel",
    "AccountKernelError",
    "CashPolicy",
    "ClosedPositionSlice",
    "CrossMarginPolicy",
    "IsolatedMarginPolicy",
    "LedgerMutation",
    "LedgerPosition",
    "MarginPolicy",
    "PositionLedger",
]

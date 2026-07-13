"""Account execution router for runtime backtests.

The matcher decides *what* should fill. The gateway owns order lifecycle. This
module sits between them: it turns an eligible order fill into broker fills,
account mutations, report order records, fill records, and chart markers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..broker import Broker, Side
from ..futures.position import FuturesAccount
from .types import FillView, OrderIdGenerator, OrderStatus, OrderView


_PRICE_LIMITED_TYPES = frozenset({"LIMIT", "STOP", "TAKE_PROFIT"})


@dataclass
class ExecutionOutcome:
    """Result of trying to apply one order fill to the account ledger."""

    status: OrderStatus
    reason: str
    price: float | None = None
    quantity: float = 0.0


class BacktestExecutionEngine:
    """Route order fills to ``FuturesAccount`` and collect execution artifacts."""

    def __init__(
        self,
        symbol: str,
        account: FuturesAccount,
        leverage: float,
        fill_ids: OrderIdGenerator,
    ) -> None:
        self._symbol = symbol
        self._account = account
        self._leverage = leverage if leverage > 0 else 1.0
        self._fill_ids = fill_ids
        self.order_records: list[dict[str, Any]] = []
        self.fill_records: list[FillView] = []
        self.markers: list[dict[str, Any]] = []

    @property
    def _position(self) -> Any:
        return self._account.get_position(
            self._symbol if self._account.multi_symbol_mode else None
        )

    def set_leverage(self, leverage: float) -> None:
        self._leverage = float(leverage)

    @property
    def _mutation_symbol(self) -> str | None:
        return self._symbol if self._account.multi_symbol_mode else None

    def execute(
        self,
        view: OrderView,
        broker: Broker,
        *,
        reference_price: float,
        quantity: float,
        volume: float,
        now: int,
        index: int,
        is_maker: bool,
    ) -> ExecutionOutcome:
        """Apply a fill quantity to account state and return lifecycle outcome."""
        if quantity <= 0:
            return ExecutionOutcome(OrderStatus.REJECTED, "missing-quantity")

        order_sign = 1 if view.side == "BUY" else -1
        pos = self._position
        pos_sign = pos.sign if pos else 0

        if pos_sign == 0:
            if view.reduce_only or view.close_position:
                return ExecutionOutcome(OrderStatus.REJECTED, "reduce-only-no-position")
            if self._account.is_spot and order_sign < 0:
                return ExecutionOutcome(OrderStatus.REJECTED, "spot-short-not-allowed")
            return self._open(view, broker, order_sign, reference_price, quantity,
                              volume, now, index, is_maker)

        if order_sign == pos_sign:
            if view.reduce_only or view.close_position:
                return ExecutionOutcome(OrderStatus.REJECTED, "reduce-only-wrong-side")
            return self._add(view, broker, order_sign, reference_price, quantity,
                             volume, now, index, is_maker)

        pos_qty = abs(pos.quantity)
        dq = min(quantity, pos_qty) if (view.reduce_only or view.close_position) else quantity
        if (
            self._account.is_spot
            and order_sign < 0
            and dq > pos_qty + 1e-12
        ):
            return ExecutionOutcome(OrderStatus.REJECTED, "spot-short-not-allowed")
        if dq + 1e-12 < pos_qty:
            return self._reduce(view, broker, reference_price, dq, volume, now, index, is_maker)
        if dq <= pos_qty + 1e-12:
            return self._close(view, broker, reference_price, pos_qty, volume, now, index, is_maker)
        return self._flip(view, broker, order_sign, reference_price, pos_qty, dq,
                          volume, now, index, is_maker)

    def can_execute_fully(
        self,
        view: OrderView,
        broker: Broker,
        *,
        reference_price: float,
        quantity: float,
        volume: float,
        is_maker: bool,
    ) -> bool:
        """Preview a FOK execution without mutating account or order state."""
        if quantity <= 0:
            return False

        tolerance = max(1e-12, abs(quantity) * 1e-12)

        def exact(fill: Any, expected: float) -> bool:
            return (
                not fill.rejected
                and abs(float(fill.quantity) - expected) <= tolerance
            )

        order_sign = 1 if view.side == "BUY" else -1
        pos = self._position
        pos_sign = pos.sign if pos else 0
        if pos_sign == 0:
            if view.reduce_only or view.close_position:
                return False
            if self._account.is_spot and order_sign < 0:
                return False
            fill = self._build_fill(
                view,
                broker,
                side=view.side,
                reference_price=reference_price,
                requested_quantity=quantity,
                bar_volume=volume,
                is_maker=is_maker,
                quote_budget=(
                    self._account.wallet_balance
                    if self._account.is_spot and order_sign > 0
                    else None
                ),
            )
            return (
                exact(fill, quantity)
                and self._opening_risk_reason(
                    fill.notional,
                    fill.fill_price,
                ) is None
            )

        if order_sign == pos_sign:
            if view.reduce_only or view.close_position:
                return False
            fill = self._build_fill(
                view,
                broker,
                side=view.side,
                reference_price=reference_price,
                requested_quantity=quantity,
                bar_volume=volume,
                is_maker=is_maker,
                quote_budget=(
                    self._account.wallet_balance
                    if self._account.is_spot and order_sign > 0
                    else None
                ),
            )
            candidate_notional = (
                abs(pos.quantity) + float(fill.quantity)
            ) * float(fill.fill_price)
            return (
                exact(fill, quantity)
                and self._opening_risk_reason(
                    candidate_notional,
                    fill.fill_price,
                ) is None
            )

        pos_qty = abs(pos.quantity)
        if view.reduce_only or view.close_position:
            if quantity > pos_qty + tolerance:
                return False
            fill = self._build_fill(
                view,
                broker,
                side=view.side,
                reference_price=reference_price,
                requested_quantity=quantity,
                bar_volume=volume,
                is_maker=is_maker,
                enforce_min_notional=False,
            )
            return exact(fill, quantity)

        closing_quantity = min(quantity, pos_qty)
        close_fill = self._build_fill(
            view,
            broker,
            side=view.side,
            reference_price=reference_price,
            requested_quantity=closing_quantity,
            bar_volume=volume,
            is_maker=is_maker,
            enforce_min_notional=False,
        )
        if not exact(close_fill, closing_quantity):
            return False
        opening_quantity = quantity - closing_quantity
        if opening_quantity <= tolerance:
            return True
        if self._account.is_spot:
            return False
        open_fill = self._build_fill(
            view,
            broker,
            side=view.side,
            reference_price=reference_price,
            requested_quantity=opening_quantity,
            bar_volume=volume,
            is_maker=is_maker,
        )
        return (
            exact(open_fill, opening_quantity)
            and self._opening_risk_reason(
                open_fill.notional,
                open_fill.fill_price,
            ) is None
        )

    def force_close(
        self,
        view: OrderView,
        broker: Broker,
        *,
        reference_price: float,
        volume: float,
        now: int,
        index: int,
        reason: str,
    ) -> ExecutionOutcome:
        """Engine-initiated full position close, used at time/end-of-range exits."""
        pos = self._position
        if pos is None:
            return ExecutionOutcome(OrderStatus.REJECTED, "reduce-only-no-position")
        order_side: Side = "SELL" if pos.sign > 0 else "BUY"
        direction = pos.side
        fill = broker.build_fill(
            side=order_side,
            reference_price=reference_price,
            requested_quantity=abs(pos.quantity),
            bar_volume=volume,
            is_maker=False,
            enforce_min_notional=False,
        )
        self._record_order(view, order_side, reference_price, fill)
        if fill.rejected:
            return ExecutionOutcome(OrderStatus.REJECTED, fill.reject_reason or "fill-rejected")
        self._account.close(
            fill, time=now, index=index, exit_reason=reason,
            symbol=self._mutation_symbol,
        )
        self._record_fill(view, fill, "close", now)
        self._record_marker(
            time=now, price=fill.fill_price,
            label=f"X{len(self._account.trades)}", action="exit",
            side=order_side, direction=direction,
        )
        return ExecutionOutcome(OrderStatus.FILLED, reason, fill.fill_price, fill.quantity)

    def _open(
        self,
        view: OrderView,
        broker: Broker,
        side_sign: int,
        reference_price: float,
        qty: float,
        volume: float,
        now: int,
        index: int,
        is_maker: bool,
    ) -> ExecutionOutcome:
        order_side: Side = "BUY" if side_sign > 0 else "SELL"
        fill = self._build_fill(
            view, broker, side=order_side, reference_price=reference_price,
            requested_quantity=qty, bar_volume=volume, is_maker=is_maker,
            quote_budget=self._account.wallet_balance if self._account.is_spot else None,
        )
        if not fill.rejected:
            reason = self._opening_risk_reason(
                fill.notional,
                fill.fill_price,
            )
            if reason is not None:
                self._reject_fill(fill, reason)
        self._record_order(view, order_side, reference_price, fill)
        if fill.rejected:
            return ExecutionOutcome(OrderStatus.REJECTED, fill.reject_reason or "fill-rejected")
        self._account.open(fill, side_sign=side_sign, time=now, index=index,
                           reason=_reason(view), leverage=self._leverage,
                           mark_price=reference_price, stop=None, take=None, trail=None,
                           symbol=self._mutation_symbol)
        view.executed_qty += fill.quantity
        self._record_fill(view, fill, "open", now)
        direction = "LONG" if side_sign > 0 else "SHORT"
        self._record_marker(
            time=now, price=fill.fill_price,
            label=f"{direction[0]}{len(self._account.trades) + 1}",
            action="entry", side=order_side, direction=direction,
        )
        return ExecutionOutcome(OrderStatus.FILLED, "fill", fill.fill_price, fill.quantity)

    def _close(
        self,
        view: OrderView,
        broker: Broker,
        reference_price: float,
        qty: float,
        volume: float,
        now: int,
        index: int,
        is_maker: bool,
    ) -> ExecutionOutcome:
        pos = self._position
        if pos is None:
            return ExecutionOutcome(OrderStatus.REJECTED, "reduce-only-no-position")
        order_side: Side = "SELL" if pos.sign > 0 else "BUY"
        direction = pos.side
        fill = self._build_fill(view, broker, side=order_side, reference_price=reference_price,
                                requested_quantity=qty, bar_volume=volume, is_maker=is_maker,
                                enforce_min_notional=False)
        self._record_order(view, order_side, reference_price, fill)
        if fill.rejected:
            return ExecutionOutcome(OrderStatus.REJECTED, fill.reject_reason or "fill-rejected")
        trade = self._account.close(
            fill, time=now, index=index, exit_reason=_reason(view),
            symbol=self._mutation_symbol,
        )
        view.executed_qty += fill.quantity
        self._record_fill(view, fill, "close", now)
        if trade is not None:
            self._record_marker(
                time=now, price=fill.fill_price,
                label=f"X{len(self._account.trades)}", action="exit",
                side=order_side, direction=direction,
            )
        return ExecutionOutcome(OrderStatus.FILLED, "fill", fill.fill_price, fill.quantity)

    def _add(
        self,
        view: OrderView,
        broker: Broker,
        side_sign: int,
        reference_price: float,
        qty: float,
        volume: float,
        now: int,
        index: int,
        is_maker: bool,
    ) -> ExecutionOutcome:
        order_side: Side = "BUY" if side_sign > 0 else "SELL"
        fill = self._build_fill(
            view, broker, side=order_side, reference_price=reference_price,
            requested_quantity=qty, bar_volume=volume, is_maker=is_maker,
            quote_budget=self._account.wallet_balance if self._account.is_spot else None,
        )
        if not fill.rejected:
            candidate_notional = (
                abs(self._position.quantity) + float(fill.quantity)
            ) * float(fill.fill_price)
            reason = self._opening_risk_reason(
                candidate_notional,
                fill.fill_price,
            )
            if reason is not None:
                self._reject_fill(fill, reason)
        self._record_order(view, order_side, reference_price, fill)
        if fill.rejected:
            return ExecutionOutcome(OrderStatus.REJECTED, fill.reject_reason or "fill-rejected")
        self._account.add_to_position(fill, side_sign=side_sign, time=now, index=index,
                                      leverage=self._leverage, mark_price=reference_price,
                                      symbol=self._mutation_symbol)
        view.executed_qty += fill.quantity
        self._record_fill(view, fill, "add", now)
        direction = "LONG" if side_sign > 0 else "SHORT"
        self._record_marker(
            time=now, price=fill.fill_price, label=f"{direction[0]}+",
            action="entry", side=order_side, direction=direction,
        )
        return ExecutionOutcome(OrderStatus.FILLED, "fill", fill.fill_price, fill.quantity)

    def _reduce(
        self,
        view: OrderView,
        broker: Broker,
        reference_price: float,
        qty: float,
        volume: float,
        now: int,
        index: int,
        is_maker: bool,
    ) -> ExecutionOutcome:
        pos = self._position
        if pos is None:
            return ExecutionOutcome(OrderStatus.REJECTED, "reduce-only-no-position")
        order_side: Side = "SELL" if pos.sign > 0 else "BUY"
        direction = pos.side
        fill = self._build_fill(view, broker, side=order_side, reference_price=reference_price,
                                requested_quantity=qty, bar_volume=volume, is_maker=is_maker,
                                enforce_min_notional=False)
        self._record_order(view, order_side, reference_price, fill)
        if fill.rejected:
            return ExecutionOutcome(OrderStatus.REJECTED, fill.reject_reason or "fill-rejected")
        if fill.quantity >= abs(pos.quantity):
            trade = self._account.close(
                fill, time=now, index=index, exit_reason=_reason(view),
                symbol=self._mutation_symbol,
            )
        else:
            trade = self._account.reduce_position(fill, time=now, index=index,
                                                  exit_reason=_reason(view),
                                                  symbol=self._mutation_symbol)
        view.executed_qty += fill.quantity
        self._record_fill(view, fill, "reduce", now)
        if trade is not None:
            self._record_marker(
                time=now, price=fill.fill_price,
                label=f"X{len(self._account.trades)}", action="exit",
                side=order_side, direction=direction,
            )
        return ExecutionOutcome(OrderStatus.FILLED, "fill", fill.fill_price, fill.quantity)

    def _flip(
        self,
        view: OrderView,
        broker: Broker,
        order_sign: int,
        reference_price: float,
        pos_qty: float,
        dq: float,
        volume: float,
        now: int,
        index: int,
        is_maker: bool,
    ) -> ExecutionOutcome:
        pos = self._position
        if pos is None:
            return ExecutionOutcome(OrderStatus.REJECTED, "reduce-only-no-position")
        close_side: Side = "SELL" if pos.sign > 0 else "BUY"
        close_direction = pos.side
        reason = _reason(view)
        close_fill = self._build_fill(
            view, broker, side=close_side, reference_price=reference_price,
            requested_quantity=pos_qty, bar_volume=volume, is_maker=is_maker,
            enforce_min_notional=False,
        )
        if close_fill.rejected:
            self._record_order(view, close_side, reference_price, close_fill)
            return ExecutionOutcome(OrderStatus.REJECTED, close_fill.reject_reason or "fill-rejected")
        open_side: Side = "BUY" if order_sign > 0 else "SELL"
        open_fill = self._build_fill(
            view, broker, side=open_side, reference_price=reference_price,
            requested_quantity=dq - pos_qty, bar_volume=volume, is_maker=is_maker,
        )
        if not open_fill.rejected:
            opening_risk_reason = self._opening_risk_reason(
                open_fill.notional,
                open_fill.fill_price,
            )
            if opening_risk_reason is not None:
                self._reject_fill(open_fill, opening_risk_reason)
                self._record_order(view, open_side, reference_price, open_fill)
                return ExecutionOutcome(OrderStatus.REJECTED, opening_risk_reason)
        self._record_order(view, close_side, reference_price, close_fill)
        self._account.close(
            close_fill, time=now, index=index, exit_reason=reason,
            symbol=self._mutation_symbol,
        )
        self._record_fill(view, close_fill, "flip-close", now)
        self._record_marker(
            time=now, price=close_fill.fill_price,
            label=f"X{len(self._account.trades)}", action="exit",
            side=close_side, direction=close_direction,
        )
        filled_qty = close_fill.quantity
        last_price = close_fill.fill_price

        self._record_order(view, open_side, reference_price, open_fill)
        if not open_fill.rejected:
            self._account.open(open_fill, side_sign=order_sign, time=now, index=index,
                               reason=reason, leverage=self._leverage,
                               mark_price=reference_price, stop=None, take=None, trail=None,
                               symbol=self._mutation_symbol)
            self._record_fill(view, open_fill, "flip-open", now)
            new_dir = "LONG" if order_sign > 0 else "SHORT"
            self._record_marker(
                time=now, price=open_fill.fill_price,
                label=f"{new_dir[0]}{len(self._account.trades) + 1}",
                action="entry", side=open_side, direction=new_dir,
            )
            filled_qty += open_fill.quantity
            last_price = open_fill.fill_price
        view.executed_qty += filled_qty
        return ExecutionOutcome(OrderStatus.FILLED, "fill", last_price, filled_qty)

    def _opening_risk_reason(
        self,
        notional: float,
        mark_price: float,
    ) -> str | None:
        if self._account.is_spot:
            return None
        brackets = self._account.maintenance_brackets_for(
            self._mutation_symbol
        )
        if (
            self._account.multi_symbol_mode
            and self._account.maintenance_model_enabled
            and not brackets
        ):
            return "maintenance-brackets-unavailable"
        maximum = self._account.max_initial_leverage(
            notional,
            self._mutation_symbol,
        )
        if maximum is not None and self._leverage > maximum + 1e-12:
            return "leverage-bracket-exceeded"
        current = self._position
        conservative_equity = float(self._account.wallet_balance)
        other_initial_margin = 0.0
        for position in self._account.positions.values():
            if position is current:
                conservative_equity += position.unrealized_pnl(mark_price)
            else:
                other_initial_margin += position.initial_margin
        required_initial_margin = (
            other_initial_margin + float(notional) / self._leverage
        )
        tolerance = max(1e-12, abs(conservative_equity) * 1e-12)
        if required_initial_margin > max(conservative_equity, 0.0) + tolerance:
            return "insufficient-initial-margin"
        return None

    @staticmethod
    def _reject_fill(fill: Any, reason: str) -> None:
        fill.quantity = 0.0
        fill.notional = 0.0
        fill.fee = 0.0
        fill.slippage_cost = 0.0
        fill.precision_loss = 0.0
        fill.rejected = True
        fill.reject_reason = reason

    def _record_marker(self, **marker: Any) -> None:
        if self._account.multi_symbol_mode:
            marker["symbol"] = self._symbol
        self.markers.append(marker)

    @staticmethod
    def _build_fill(
        view: OrderView,
        broker: Broker,
        *,
        side: Side,
        reference_price: float,
        requested_quantity: float,
        bar_volume: float,
        is_maker: bool,
        enforce_min_notional: bool = True,
        quote_budget: float | None = None,
    ) -> Any:
        price_limit = view.price if view.type in _PRICE_LIMITED_TYPES else None
        if side == "BUY" and quote_budget is not None:
            return broker.build_affordable_buy(
                reference_price=reference_price,
                requested_quantity=requested_quantity,
                bar_volume=bar_volume,
                quote_budget=quote_budget,
                is_maker=is_maker,
                price_limit=price_limit,
                enforce_min_notional=enforce_min_notional,
            )
        return broker.build_fill(
            side=side,
            reference_price=reference_price,
            requested_quantity=requested_quantity,
            bar_volume=bar_volume,
            is_maker=is_maker,
            price_limit=price_limit,
            enforce_min_notional=enforce_min_notional,
        )

    def _record_fill(self, view: OrderView, fill: Any, role: str, now: int) -> None:
        self.fill_records.append(FillView(
            fill_id=self._fill_ids.next(),
            engine_order_id=view.engine_order_id,
            client_order_id=view.client_order_id,
            symbol=view.symbol,
            side=fill.side,
            price=fill.fill_price,
            quantity=fill.quantity,
            fee=fill.fee,
            slippage=fill.slippage_cost,
            precision_loss=fill.precision_loss,
            notional=fill.notional,
            is_maker=fill.is_maker,
            time=now,
            role=role,
        ))

    def _record_order(self, view: OrderView, side: Side, signal_price: float, fill: Any) -> None:
        entry: dict[str, Any] = {
            "time": view.updated_at,
            "engineOrderId": view.engine_order_id,
            "clientOrderId": view.client_order_id,
            "side": side,
            "orderType": view.type,
            "signalPrice": round(signal_price, 8),
            "requestedQuantity": round(fill.requested_quantity, 10),
            "quantity": round(fill.quantity, 10),
            "rejected": fill.rejected,
            "reason": fill.reject_reason or _reason(view),
        }
        if not fill.rejected:
            entry.update({
                "expectedFillPrice": round(signal_price, 8),
                "actualFillPrice": round(fill.fill_price, 8),
                "rawNotional": round(fill.notional, 8),
                "fee": round(fill.fee, 8),
                "slippageCost": round(fill.slippage_cost, 8),
                "precisionLoss": round(fill.precision_loss, 8),
                "isMaker": fill.is_maker,
            })
        self.order_records.append(entry)


def _reason(view: OrderView) -> str:
    return view.tags[0] if view.tags else "signal"


__all__ = ["BacktestExecutionEngine", "ExecutionOutcome"]

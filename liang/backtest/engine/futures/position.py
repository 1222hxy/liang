"""Signed futures position + cross-margin account accounting.

Mirrors the spot ``portfolio.py`` but for a single **signed** position (long =
positive qty, short = negative qty) with leverage. PnL, equity and margin all
use the mark price (design doc §3.1/§8.3). Historical funding is settled into
the wallet and attributed to the open lot; liquidation remains a later layer.
Reversals are booked as close-then-open (two legs), so every closed trade is one
clean entry→exit record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..broker import Fill


DEFAULT_MAINTENANCE_BRACKETS: tuple[dict[str, Any], ...] = ({
    "notionalFloor": 0.0,
    "notionalCap": float("inf"),
    "maintMarginRatio": 0.004,
    "cum": 0.0,
},)


@dataclass
class FuturesPosition:
    """A single signed position lot (long if qty>0, short if qty<0)."""
    quantity: float                 # signed
    entry_price: float              # average fill price
    entry_time: int
    entry_index: int
    entry_fee: float
    entry_slippage: float
    entry_reason: str
    leverage: float
    initial_margin: float           # notional / leverage at entry
    highest_price: float            # for MFE / trailing (long)
    lowest_price: float             # for MAE / trailing (short)
    funding_paid: float = 0.0       # wallet impact: paid < 0, received > 0
    stop_price: float | None = None
    take_price: float | None = None
    trail_pct: float | None = None

    @property
    def side(self) -> str:
        if self.quantity > 0:
            return "LONG"
        if self.quantity < 0:
            return "SHORT"
        return "FLAT"

    @property
    def sign(self) -> int:
        return 1 if self.quantity > 0 else (-1 if self.quantity < 0 else 0)

    def notional(self, mark_price: float) -> float:
        return abs(self.quantity) * mark_price

    def unrealized_pnl(self, mark_price: float) -> float:
        # Signed qty makes shorts profit when price falls, with no branch.
        return (mark_price - self.entry_price) * self.quantity


@dataclass
class FuturesAccount:
    """Wallet + single signed position + closed-trade ledger (cross margin)."""
    initial_capital: float
    leverage: float = 1.0
    margin_mode: str = "cross"
    max_position_fraction: float = 1.0     # cap on |target_fraction| per entry
    max_total_exposure: float = 1.0        # cap on notional / equity
    wallet_balance: float = field(init=False)
    position: FuturesPosition | None = field(default=None, init=False)
    trades: list[dict[str, Any]] = field(default_factory=list, init=False)
    total_fees: float = field(default=0.0, init=False)
    total_slippage: float = field(default=0.0, init=False)
    total_precision_loss: float = field(default=0.0, init=False)
    total_funding: float = field(default=0.0, init=False)
    funding_events: list[dict[str, Any]] = field(default_factory=list, init=False)
    liquidation_count: int = field(default=0, init=False)
    total_liquidation_fees: float = field(default=0.0, init=False)
    liquidation_events: list[dict[str, Any]] = field(default_factory=list, init=False)
    maintenance_brackets: list[dict[str, Any]] = field(
        default_factory=lambda: [dict(row) for row in DEFAULT_MAINTENANCE_BRACKETS]
    )
    max_leverage_used: float = field(default=0.0, init=False)

    def __post_init__(self) -> None:
        self.margin_mode = str(self.margin_mode).lower()
        if self.margin_mode != "cross":
            raise ValueError(
                "bar futures liquidation currently supports cross margin only"
            )
        self.wallet_balance = float(self.initial_capital)

    # --- valuation -------------------------------------------------------
    @property
    def position_quantity(self) -> float:
        return self.position.quantity if self.position else 0.0

    def equity(self, mark_price: float) -> float:
        unrealized = self.position.unrealized_pnl(mark_price) if self.position else 0.0
        return self.wallet_balance + unrealized

    def exposure(self, mark_price: float) -> float:
        if self.position is None:
            return 0.0
        equity = self.equity(mark_price)
        if equity <= 0:
            return float("inf")
        return self.position.notional(mark_price) / equity

    def leverage_used(self, mark_price: float) -> float:
        """Effective leverage = notional / equity (0 when flat)."""
        return self.exposure(mark_price)

    def maintenance_bracket(self, mark_price: float) -> dict[str, Any]:
        if not self.maintenance_brackets:
            raise ValueError("maintenance-margin brackets are unavailable")
        notional = self.position.notional(mark_price) if self.position else 0.0
        brackets = sorted(
            self.maintenance_brackets,
            key=lambda item: float(item.get("notionalFloor", 0.0)),
        )
        for bracket in brackets:
            cap = float(bracket.get("notionalCap", float("inf")))
            if notional <= cap:
                return bracket
        return brackets[-1]

    def maint_margin(self, mark_price: float) -> float:
        if self.position is None or not self.maintenance_brackets:
            return 0.0
        bracket = self.maintenance_bracket(mark_price)
        return max(
            self.position.notional(mark_price)
            * float(bracket.get("maintMarginRatio", 0.0))
            - float(bracket.get("cum", 0.0)),
            0.0,
        )

    def margin_balance(self, mark_price: float) -> float:
        return self.equity(mark_price)

    def liquidation_price(self) -> float | None:
        pos = self.position
        if pos is None or pos.quantity == 0 or not self.maintenance_brackets:
            return None
        quantity = abs(pos.quantity)
        for bracket in sorted(
            self.maintenance_brackets,
            key=lambda item: float(item.get("notionalFloor", 0.0)),
        ):
            rate = float(bracket.get("maintMarginRatio", 0.0))
            cumulative = float(bracket.get("cum", 0.0))
            if pos.sign > 0:
                denominator = quantity * (1.0 - rate)
                if denominator <= 0:
                    continue
                price = (quantity * pos.entry_price - self.wallet_balance - cumulative) / denominator
            else:
                denominator = quantity * (1.0 + rate)
                if denominator <= 0:
                    continue
                price = (self.wallet_balance + quantity * pos.entry_price + cumulative) / denominator
            floor = float(bracket.get("notionalFloor", 0.0))
            cap = float(bracket.get("notionalCap", float("inf")))
            notional = quantity * price
            if price > 0 and floor <= notional <= cap:
                return price
        return None

    def liquidate(
        self,
        mark_price: float,
        *,
        time: int,
        index: int,
        taker_fee_rate: float,
        insurance_fee_rate: float,
    ) -> dict[str, Any] | None:
        pos = self.position
        if pos is None:
            return None
        quantity = abs(pos.quantity)
        side = "SELL" if pos.sign > 0 else "BUY"
        taker_fee = quantity * mark_price * max(float(taker_fee_rate), 0.0)
        insurance_fee = quantity * mark_price * max(float(insurance_fee_rate), 0.0)
        fill = Fill(
            side=side,
            signal_price=mark_price,
            fill_price=mark_price,
            requested_quantity=quantity,
            quantity=quantity,
            notional=quantity * mark_price,
            fee=taker_fee + insurance_fee,
            slippage_cost=0.0,
            precision_loss=0.0,
            is_maker=False,
        )
        position_qty = pos.quantity
        maint_margin = self.maint_margin(mark_price)
        trade = self.close(
            fill,
            time=time,
            index=index,
            exit_reason="liquidation",
            liquidation=True,
        )
        if trade is None:
            return None
        self.total_liquidation_fees += taker_fee + insurance_fee
        deficit_absorbed = max(-self.wallet_balance, 0.0)
        if deficit_absorbed:
            self.wallet_balance = 0.0
        trade["liquidationTakerFee"] = round(taker_fee, 8)
        trade["liquidationInsuranceFee"] = round(insurance_fee, 8)
        trade["netCapitalAfterTrade"] = round(self.wallet_balance, 8)
        event = {
            "eventType": "LIQUIDATION",
            "time": int(time),
            "markPrice": float(mark_price),
            "positionQty": float(position_qty),
            "notional": quantity * mark_price,
            "maintMargin": maint_margin,
            "takerFee": taker_fee,
            "insuranceFee": insurance_fee,
            "walletDeficitAbsorbed": deficit_absorbed,
            "walletBalance": self.wallet_balance,
        }
        self.liquidation_events.append(event)
        return event

    def settle_funding(
        self,
        rate: float,
        mark_price: float,
        time: int,
    ) -> dict[str, Any] | None:
        """Apply one funding settlement to the current signed position.

        ``quantity * mark * rate`` is the amount owed by the position. The
        wallet movement has the opposite sign, so positive-rate longs pay and
        positive-rate shorts receive.
        """
        pos = self.position
        if pos is None or pos.quantity == 0:
            return None
        payment = pos.quantity * float(mark_price) * float(rate)
        wallet_delta = -payment
        self.wallet_balance += wallet_delta
        self.total_funding += wallet_delta
        pos.funding_paid += wallet_delta
        event = {
            "eventType": "FUNDING",
            "time": int(time),
            "rate": float(rate),
            "markPrice": float(mark_price),
            "positionQty": float(pos.quantity),
            "notional": abs(pos.quantity) * float(mark_price),
            "payment": payment,
            "walletDelta": wallet_delta,
            "walletBalance": self.wallet_balance,
        }
        self.funding_events.append(event)
        return event

    # --- sizing ----------------------------------------------------------
    def target_quantity(self, price: float, target_fraction: float, mark_price: float) -> float:
        """Signed quantity for a target notional = |fraction| * equity, capped.

        Follows the doc: ``target_fraction`` is notional/equity. Leverage does
        not scale notional here; it sets the margin requirement and (later)
        liquidation distance.
        """
        if price <= 0:
            return 0.0
        equity = self.equity(mark_price)
        if equity <= 0:
            return 0.0
        # Magnitude caps: leverage ceiling, per-entry cap, total-exposure cap.
        magnitude = min(abs(target_fraction), self.leverage,
                        self.max_position_fraction, self.max_total_exposure)
        if magnitude <= 0:
            return 0.0
        qty = (magnitude * equity) / price
        return qty if target_fraction >= 0 else -qty

    # --- mutations -------------------------------------------------------
    def open(self, fill: Fill, *, side_sign: int, time: int, index: int, reason: str,
             leverage: float, mark_price: float, stop: float | None, take: float | None,
             trail: float | None) -> None:
        if fill.quantity <= 0 or side_sign == 0:
            return
        if self.position is not None:
            raise RuntimeError("cannot open a new futures position before closing the existing position")
        self.wallet_balance -= fill.fee
        self.total_fees += fill.fee
        self.total_slippage += fill.slippage_cost
        self.total_precision_loss += fill.precision_loss
        signed_qty = fill.quantity * side_sign
        notional = fill.fill_price * fill.quantity
        self.position = FuturesPosition(
            quantity=signed_qty,
            entry_price=fill.fill_price,
            entry_time=time,
            entry_index=index,
            entry_fee=fill.fee,
            entry_slippage=fill.slippage_cost,
            entry_reason=reason,
            leverage=leverage,
            initial_margin=notional / leverage if leverage > 0 else notional,
            highest_price=fill.fill_price,
            lowest_price=fill.fill_price,
            stop_price=stop,
            take_price=take,
            trail_pct=trail,
        )
        self.max_leverage_used = max(self.max_leverage_used, self.leverage_used(mark_price))

    def close(self, fill: Fill, *, time: int, index: int, exit_reason: str,
              liquidation: bool = False) -> dict[str, Any] | None:
        pos = self.position
        if pos is None or fill.quantity <= 0:
            return None
        self.wallet_balance -= fill.fee
        self.total_fees += fill.fee
        self.total_slippage += fill.slippage_cost
        self.total_precision_loss += fill.precision_loss

        # Realized PnL uses signed qty; short (qty<0) profits when exit < entry.
        gross_pnl = (fill.fill_price - pos.entry_price) * pos.quantity
        self.wallet_balance += gross_pnl
        total_fee = pos.entry_fee + fill.fee
        total_slip = pos.entry_slippage + fill.slippage_cost
        net_pnl = gross_pnl - total_fee + pos.funding_paid
        entry_notional = pos.entry_price * abs(pos.quantity)
        return_pct = net_pnl / entry_notional if entry_notional else 0.0

        side = pos.side
        sign = pos.sign
        # Direction-aware excursions (in favorable/adverse PnL terms).
        if sign > 0:
            mfe_pct = (pos.highest_price / pos.entry_price - 1) if pos.entry_price else 0.0
            mae_pct = (pos.lowest_price / pos.entry_price - 1) if pos.entry_price else 0.0
        else:
            mfe_pct = (1 - pos.lowest_price / pos.entry_price) if pos.entry_price else 0.0
            mae_pct = (1 - pos.highest_price / pos.entry_price) if pos.entry_price else 0.0

        risk_per_unit = abs(pos.entry_price - pos.stop_price) if pos.stop_price else 0.0
        r_multiple = 0.0
        if risk_per_unit > 0:
            r_multiple = ((fill.fill_price - pos.entry_price) * sign) / risk_per_unit

        trade = {
            "tradeId": f"T{len(self.trades) + 1:03d}",
            "direction": side,
            "positionSide": side,
            "marginMode": self.margin_mode,
            "leverage": round(pos.leverage, 4),
            "fundingPaid": round(pos.funding_paid, 8),
            "liquidation": liquidation,
            "entryTime": pos.entry_time,
            "exitTime": time,
            "entryIndex": pos.entry_index,
            "exitIndex": index,
            "entryPrice": round(pos.entry_price, 8),
            "exitPrice": round(fill.fill_price, 8),
            "quantity": round(abs(pos.quantity), 10),
            "fees": round(total_fee, 8),
            "slippage": round(total_slip, 8),
            "grossPnl": round(gross_pnl, 8),
            "pnl": round(net_pnl, 8),
            "returnPct": round(return_pct, 8),
            "holdingMinutes": round((time - pos.entry_time) / 60, 2),
            "barsHeld": index - pos.entry_index,
            "entryReason": pos.entry_reason,
            "exitReason": exit_reason,
            "status": "WIN" if net_pnl >= 0 else "LOSS",
            "maePct": round(mae_pct, 8),
            "mfePct": round(mfe_pct, 8),
            "rMultiple": round(r_multiple, 4),
            "netCapitalAfterTrade": round(self.wallet_balance, 8),
        }
        self.trades.append(trade)
        if liquidation:
            self.liquidation_count += 1
        self.position = None
        return trade

    def add_to_position(self, fill: Fill, *, side_sign: int, time: int, index: int,
                        leverage: float, mark_price: float) -> None:
        """Grow the existing lot on the **same** side (pyramiding).

        No realized PnL: only the blended (notional-weighted) entry price, the
        added initial margin and the accumulated entry costs change. The caller
        (gateway) guarantees ``self.position`` exists and ``side_sign`` matches
        the position's sign. Entry fee/slippage are accumulated onto the lot so a
        later reduce/close attributes them proportionally, mirroring ``open``.
        """
        pos = self.position
        if pos is None or fill.quantity <= 0 or side_sign != pos.sign:
            return
        self.wallet_balance -= fill.fee
        self.total_fees += fill.fee
        self.total_slippage += fill.slippage_cost
        self.total_precision_loss += fill.precision_loss

        old_abs = abs(pos.quantity)
        add_abs = fill.quantity
        new_abs = old_abs + add_abs
        # Notional-weighted average entry (VWAP of the two entries).
        pos.entry_price = (old_abs * pos.entry_price + add_abs * fill.fill_price) / new_abs
        pos.quantity += side_sign * add_abs
        added_notional = fill.fill_price * add_abs
        pos.initial_margin += added_notional / leverage if leverage > 0 else added_notional
        pos.entry_fee += fill.fee
        pos.entry_slippage += fill.slippage_cost
        # entry_time/entry_index and excursion trackers stay at the first open:
        # holding time and MFE/MAE are measured from when the lot was first held.
        self.max_leverage_used = max(self.max_leverage_used, self.leverage_used(mark_price))

    def reduce_position(self, fill: Fill, *, time: int, index: int,
                        exit_reason: str) -> dict[str, Any] | None:
        """Partially close the lot (fill on the **opposite** side, dq < |qty|).

        Realizes PnL on the closed slice only, attributes a proportional share of
        the still-open entry costs to it, appends a closed-trade record (same
        schema as ``close`` plus ``"partial": True``), then shrinks the surviving
        lot in place — entry price unchanged, quantity/margin/entry-costs scaled
        down so ``realized + remaining == original`` (conservation). The caller
        guarantees ``0 < fill.quantity < abs(pos.quantity)``.
        """
        pos = self.position
        if pos is None or fill.quantity <= 0:
            return None
        closed_abs = fill.quantity
        pos_abs = abs(pos.quantity)
        if closed_abs >= pos_abs:
            return None
        frac = closed_abs / pos_abs
        closed_signed = pos.sign * closed_abs

        self.wallet_balance -= fill.fee
        self.total_fees += fill.fee
        self.total_slippage += fill.slippage_cost
        self.total_precision_loss += fill.precision_loss

        # Realized PnL on the closed slice; short (sign<0) profits when exit<entry.
        gross_pnl = (fill.fill_price - pos.entry_price) * closed_signed
        self.wallet_balance += gross_pnl
        # Entry costs were debited in full at open; attribute a share to this slice
        # for the trade record only (do NOT re-debit — same convention as close).
        entry_fee_portion = pos.entry_fee * frac
        entry_slip_portion = pos.entry_slippage * frac
        funding_portion = pos.funding_paid * frac
        total_fee = entry_fee_portion + fill.fee
        total_slip = entry_slip_portion + fill.slippage_cost
        net_pnl = gross_pnl - total_fee + funding_portion
        entry_notional = pos.entry_price * closed_abs
        return_pct = net_pnl / entry_notional if entry_notional else 0.0

        side = pos.side
        sign = pos.sign
        if sign > 0:
            mfe_pct = (pos.highest_price / pos.entry_price - 1) if pos.entry_price else 0.0
            mae_pct = (pos.lowest_price / pos.entry_price - 1) if pos.entry_price else 0.0
        else:
            mfe_pct = (1 - pos.lowest_price / pos.entry_price) if pos.entry_price else 0.0
            mae_pct = (1 - pos.highest_price / pos.entry_price) if pos.entry_price else 0.0

        risk_per_unit = abs(pos.entry_price - pos.stop_price) if pos.stop_price else 0.0
        r_multiple = 0.0
        if risk_per_unit > 0:
            r_multiple = ((fill.fill_price - pos.entry_price) * sign) / risk_per_unit

        trade = {
            "tradeId": f"T{len(self.trades) + 1:03d}",
            "direction": side,
            "positionSide": side,
            "marginMode": self.margin_mode,
            "leverage": round(pos.leverage, 4),
            "fundingPaid": round(funding_portion, 8),
            "liquidation": False,
            "partial": True,
            "entryTime": pos.entry_time,
            "exitTime": time,
            "entryIndex": pos.entry_index,
            "exitIndex": index,
            "entryPrice": round(pos.entry_price, 8),
            "exitPrice": round(fill.fill_price, 8),
            "quantity": round(closed_abs, 10),
            "fees": round(total_fee, 8),
            "slippage": round(total_slip, 8),
            "grossPnl": round(gross_pnl, 8),
            "pnl": round(net_pnl, 8),
            "returnPct": round(return_pct, 8),
            "holdingMinutes": round((time - pos.entry_time) / 60, 2),
            "barsHeld": index - pos.entry_index,
            "entryReason": pos.entry_reason,
            "exitReason": exit_reason,
            "status": "WIN" if net_pnl >= 0 else "LOSS",
            "maePct": round(mae_pct, 8),
            "mfePct": round(mfe_pct, 8),
            "rMultiple": round(r_multiple, 4),
            "netCapitalAfterTrade": round(self.wallet_balance, 8),
        }
        self.trades.append(trade)

        # Shrink the surviving lot in place (entry price unchanged).
        pos.quantity -= closed_signed
        pos.initial_margin *= (1 - frac)
        pos.entry_fee -= entry_fee_portion
        pos.entry_slippage -= entry_slip_portion
        pos.funding_paid -= funding_portion
        return trade

    def update_excursions(self, high: float, low: float) -> None:
        if self.position is None:
            return
        self.position.highest_price = max(self.position.highest_price, high)
        self.position.lowest_price = min(self.position.lowest_price, low)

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
from collections.abc import Mapping
import math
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
    """One USDT cross-margin wallet with one signed net position per symbol."""
    initial_capital: float
    leverage: float = 1.0
    margin_mode: str = "cross"
    max_position_fraction: float = 1.0     # cap on |target_fraction| per entry
    max_total_exposure: float = 1.0        # cap on notional / equity
    multi_symbol_mode: bool = False
    market_type: str = "futures"
    wallet_balance: float = field(init=False)
    positions: dict[str, FuturesPosition] = field(default_factory=dict, init=False)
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
    maintenance_brackets_by_symbol: dict[str, list[dict[str, Any]]] = field(
        default_factory=dict
    )
    required_maintenance_symbols: set[str] = field(default_factory=set)
    leverage_by_symbol: dict[str, float] = field(default_factory=dict)
    max_leverage_used: float = field(default=0.0, init=False)
    _legacy_symbol: str = field(default="", init=False, repr=False)

    def __post_init__(self) -> None:
        if not math.isfinite(self.initial_capital) or self.initial_capital <= 0:
            raise ValueError("initial_capital must be positive and finite")
        self.market_type = str(self.market_type).strip().lower()
        if self.market_type not in {"spot", "futures"}:
            raise ValueError("market_type must be spot or futures")
        if self.market_type == "spot":
            self.leverage = 1.0
            self.margin_mode = "cash"
            self.max_total_exposure = min(float(self.max_total_exposure), 1.0)
        self.margin_mode = str(self.margin_mode).lower()
        if not math.isfinite(self.leverage) or not 1.0 <= self.leverage <= 125.0:
            raise ValueError("leverage must be finite and between 1 and 125")
        for label, value in (
            ("max_position_fraction", self.max_position_fraction),
            ("max_total_exposure", self.max_total_exposure),
        ):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{label} must be non-negative and finite")
        if self.market_type == "futures" and self.margin_mode != "cross":
            raise ValueError(
                "bar futures liquidation currently supports cross margin only"
            )
        self.wallet_balance = float(self.initial_capital)

    @property
    def is_spot(self) -> bool:
        return self.market_type == "spot"

    # --- valuation -------------------------------------------------------
    @property
    def position(self) -> FuturesPosition | None:
        """Compatibility view used by the legacy single-symbol engines."""
        if self._legacy_symbol and self._legacy_symbol in self.positions:
            return self.positions[self._legacy_symbol]
        if len(self.positions) == 1:
            return next(iter(self.positions.values()))
        return None

    @position.setter
    def position(self, value: FuturesPosition | None) -> None:
        key = self._legacy_symbol or "__PRIMARY__"
        self._legacy_symbol = key
        if value is None:
            self.positions.pop(key, None)
        else:
            self.positions[key] = value

    def get_position(self, symbol: str | None = None) -> FuturesPosition | None:
        if symbol is None:
            return self.position
        key = str(symbol).upper()
        position = self.positions.get(key)
        if position is None and self._legacy_symbol == "__PRIMARY__" and len(self.positions) == 1:
            return self.position
        return position

    def leverage_for(self, symbol: str | None = None) -> float:
        key = self._position_key(symbol)
        position = self.positions.get(key)
        if position is not None:
            return position.leverage
        return self.leverage_by_symbol.get(key, self.leverage)

    def set_leverage(
        self,
        leverage: float,
        *,
        symbol: str | None = None,
        mark_price: float | None = None,
    ) -> float:
        """Set subsequent-entry leverage and re-margin an existing symbol lot."""
        value = float(leverage)
        if self.is_spot and value != 1.0:
            raise ValueError("spot accounts only support 1x leverage")
        if not 1.0 <= value <= 125.0:
            raise ValueError("leverage must be between 1 and 125")
        key = self._position_key(symbol, create=True)
        position = self.positions.get(key)
        if position is not None:
            margin_price = float(mark_price or position.entry_price)
            self.validate_initial_leverage(
                value,
                position.notional(margin_price),
                symbol=key,
            )
            position.leverage = value
            position.initial_margin = position.notional(margin_price) / value
        self.leverage_by_symbol[key] = value
        return value

    def _position_key(self, symbol: str | None, *, create: bool = False) -> str:
        if symbol is not None:
            key = str(symbol).strip().upper()
            if not key:
                raise ValueError("position symbol cannot be empty")
            if create and not self._legacy_symbol:
                self._legacy_symbol = key
            if not create and key not in self.positions and self._legacy_symbol == "__PRIMARY__":
                return "__PRIMARY__"
            return key
        if self._legacy_symbol:
            return self._legacy_symbol
        if len(self.positions) == 1:
            return next(iter(self.positions))
        if create:
            self._legacy_symbol = "__PRIMARY__"
            return self._legacy_symbol
        return "__PRIMARY__"

    @staticmethod
    def _mark(marks: float | Mapping[str, float], symbol: str) -> float:
        if isinstance(marks, Mapping):
            if symbol in marks:
                return float(marks[symbol])
            if symbol == "__PRIMARY__" and len(marks) == 1:
                return float(next(iter(marks.values())))
            raise KeyError(f"mark price is unavailable for {symbol}")
        return float(marks)

    @property
    def position_quantity(self) -> float:
        return self.position.quantity if self.position else 0.0

    def equity(self, mark_price: float | Mapping[str, float]) -> float:
        if self.is_spot:
            market_value = sum(
                pos.quantity * self._mark(mark_price, symbol)
                for symbol, pos in self.positions.items()
            )
            return self.wallet_balance + market_value
        unrealized = sum(
            pos.unrealized_pnl(self._mark(mark_price, symbol))
            for symbol, pos in self.positions.items()
        )
        return self.wallet_balance + unrealized

    def exposure(self, mark_price: float | Mapping[str, float]) -> float:
        if not self.positions:
            return 0.0
        equity = self.equity(mark_price)
        if equity <= 0:
            return float("inf")
        gross = sum(
            pos.notional(self._mark(mark_price, symbol))
            for symbol, pos in self.positions.items()
        )
        return gross / equity

    def leverage_used(self, mark_price: float | Mapping[str, float]) -> float:
        """Effective leverage = notional / equity (0 when flat)."""
        return self.exposure(mark_price)

    def maintenance_brackets_for(
        self, symbol: str | None = None
    ) -> list[dict[str, Any]]:
        key = self._position_key(symbol)
        if self.multi_symbol_mode:
            if key in self.maintenance_brackets_by_symbol:
                return self.maintenance_brackets_by_symbol[key]
            if self.maintenance_brackets_by_symbol:
                return []
            return self.maintenance_brackets
        return self.maintenance_brackets_by_symbol.get(
            key, self.maintenance_brackets
        )

    @property
    def maintenance_model_enabled(self) -> bool:
        if self.multi_symbol_mode:
            return bool(self.maintenance_brackets) or any(
                self.maintenance_brackets_by_symbol.values()
            )
        return bool(self.maintenance_brackets)

    @property
    def liquidation_modelled(self) -> bool:
        if self.multi_symbol_mode:
            required = {
                str(symbol).upper()
                for symbol in self.required_maintenance_symbols
            }
            if required:
                if not self.maintenance_brackets_by_symbol:
                    return bool(self.maintenance_brackets)
                return all(
                    bool(self.maintenance_brackets_by_symbol.get(symbol))
                    for symbol in required
                )
            return (
                bool(self.maintenance_brackets_by_symbol)
                and all(self.maintenance_brackets_by_symbol.values())
            )
        return bool(self.maintenance_brackets)

    def max_initial_leverage(
        self, notional: float, symbol: str | None = None
    ) -> float | None:
        brackets = sorted(
            self.maintenance_brackets_for(symbol),
            key=lambda item: float(item.get("notionalFloor", 0.0)),
        )
        for bracket in brackets:
            cap = float(bracket.get("notionalCap", float("inf")))
            if float(notional) <= cap:
                value = bracket.get("initialLeverage")
                return None if value is None else float(value)
        if not brackets:
            return None
        value = brackets[-1].get("initialLeverage")
        return None if value is None else float(value)

    def validate_initial_leverage(
        self,
        leverage: float,
        notional: float,
        *,
        symbol: str | None = None,
    ) -> None:
        if (
            self.multi_symbol_mode
            and self.maintenance_model_enabled
            and not self.maintenance_brackets_for(symbol)
        ):
            key = self._position_key(symbol)
            raise ValueError(
                f"maintenance-margin brackets are unavailable for {key}"
            )
        maximum = self.max_initial_leverage(notional, symbol)
        if maximum is not None and float(leverage) > maximum + 1e-12:
            raise ValueError("leverage exceeds maintenance bracket initialLeverage")

    def maintenance_bracket(self, mark_price: float, symbol: str | None = None) -> dict[str, Any]:
        key = self._position_key(symbol)
        brackets_for_symbol = self.maintenance_brackets_for(key)
        if not brackets_for_symbol:
            raise ValueError("maintenance-margin brackets are unavailable")
        pos = self.positions.get(key)
        notional = pos.notional(mark_price) if pos else 0.0
        brackets = sorted(
            brackets_for_symbol,
            key=lambda item: float(item.get("notionalFloor", 0.0)),
        )
        for bracket in brackets:
            cap = float(bracket.get("notionalCap", float("inf")))
            if notional <= cap:
                return bracket
        return brackets[-1]

    def maint_margin(self, mark_price: float | Mapping[str, float],
                     symbol: str | None = None) -> float:
        if self.is_spot:
            return 0.0
        symbols = [self._position_key(symbol)] if symbol is not None else sorted(self.positions)
        total = 0.0
        for key in symbols:
            pos = self.positions.get(key)
            if pos is None:
                continue
            if not self.maintenance_brackets_for(key):
                if self.multi_symbol_mode and self.maintenance_model_enabled:
                    raise ValueError(
                        f"maintenance-margin brackets are unavailable for {key}"
                    )
                continue
            mark = self._mark(mark_price, key)
            bracket = self.maintenance_bracket(mark, key)
            total += max(
                pos.notional(mark) * float(bracket.get("maintMarginRatio", 0.0))
                - float(bracket.get("cum", 0.0)),
                0.0,
            )
        return total

    def margin_balance(self, mark_price: float | Mapping[str, float]) -> float:
        return self.equity(mark_price)

    def liquidation_price(
        self,
        symbol: str | None = None,
        marks: Mapping[str, float] | None = None,
    ) -> float | None:
        key = self._position_key(symbol)
        pos = self.positions.get(key)
        brackets_for_symbol = self.maintenance_brackets_for(key)
        if pos is None or pos.quantity == 0:
            return None
        if not brackets_for_symbol:
            if self.multi_symbol_mode and self.maintenance_model_enabled:
                raise ValueError(
                    f"maintenance-margin brackets are unavailable for {key}"
                )
            return None
        if self.multi_symbol_mode and len(self.positions) > 1 and marks is None:
            return None
        other_unrealized = 0.0
        other_maintenance = 0.0
        if marks is not None:
            for other_symbol, other_position in self.positions.items():
                if other_symbol == key:
                    continue
                other_mark = self._mark(marks, other_symbol)
                other_unrealized += other_position.unrealized_pnl(other_mark)
                other_maintenance += self.maint_margin(
                    other_mark, symbol=other_symbol
                )
        cross_margin_support = (
            self.wallet_balance + other_unrealized - other_maintenance
        )
        quantity = abs(pos.quantity)
        for bracket in sorted(
            brackets_for_symbol,
            key=lambda item: float(item.get("notionalFloor", 0.0)),
        ):
            rate = float(bracket.get("maintMarginRatio", 0.0))
            cumulative = float(bracket.get("cum", 0.0))
            if pos.sign > 0:
                denominator = quantity * (1.0 - rate)
                if denominator <= 0:
                    continue
                price = (
                    quantity * pos.entry_price
                    - cross_margin_support
                    - cumulative
                ) / denominator
            else:
                denominator = quantity * (1.0 + rate)
                if denominator <= 0:
                    continue
                price = (
                    cross_margin_support
                    + quantity * pos.entry_price
                    + cumulative
                ) / denominator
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
        symbol: str | None = None,
        _absorb_wallet_deficit: bool = True,
    ) -> dict[str, Any] | None:
        if self.is_spot:
            return None
        key = self._position_key(symbol)
        pos = self.positions.get(key)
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
        maint_margin = self.maint_margin(mark_price, key)
        trade = self.close(
            fill,
            time=time,
            index=index,
            exit_reason="liquidation",
            liquidation=True,
            symbol=key,
        )
        if trade is None:
            return None
        self.total_liquidation_fees += taker_fee + insurance_fee
        deficit_absorbed = (
            max(-self.wallet_balance, 0.0) if _absorb_wallet_deficit else 0.0
        )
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
        if key != "__PRIMARY__":
            event["symbol"] = key
        self.liquidation_events.append(event)
        return event

    def settle_funding(
        self,
        rate: float,
        mark_price: float,
        time: int,
        symbol: str | None = None,
    ) -> dict[str, Any] | None:
        """Apply one funding settlement to the current signed position.

        ``quantity * mark * rate`` is the amount owed by the position. The
        wallet movement has the opposite sign, so positive-rate longs pay and
        positive-rate shorts receive.
        """
        if self.is_spot:
            return None
        key = self._position_key(symbol)
        pos = self.positions.get(key)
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
        if key != "__PRIMARY__":
            event["symbol"] = key
        self.funding_events.append(event)
        return event

    # --- sizing ----------------------------------------------------------
    def target_quantity(self, price: float, target_fraction: float,
                        mark_price: float | Mapping[str, float]) -> float:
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
             trail: float | None, symbol: str | None = None) -> None:
        if fill.quantity <= 0 or side_sign == 0:
            return
        if self.is_spot and side_sign < 0:
            raise ValueError("spot accounts cannot open short positions")
        if self.is_spot and fill.notional + fill.fee > self.wallet_balance + 1e-9:
            raise ValueError("insufficient spot balance")
        key = self._position_key(symbol, create=True)
        if key in self.positions:
            raise RuntimeError("cannot open a new futures position before closing the existing position")
        if not self.is_spot:
            self.validate_initial_leverage(
                leverage,
                fill.fill_price * fill.quantity,
                symbol=key,
            )
        self.wallet_balance -= fill.notional + fill.fee if self.is_spot else fill.fee
        self.total_fees += fill.fee
        self.total_slippage += fill.slippage_cost
        self.total_precision_loss += fill.precision_loss
        signed_qty = fill.quantity * side_sign
        notional = fill.fill_price * fill.quantity
        self.positions[key] = FuturesPosition(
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
        if not self.multi_symbol_mode:
            self.max_leverage_used = max(self.max_leverage_used, self.leverage_used(mark_price))

    def close(self, fill: Fill, *, time: int, index: int, exit_reason: str,
              liquidation: bool = False, symbol: str | None = None) -> dict[str, Any] | None:
        key = self._position_key(symbol)
        pos = self.positions.get(key)
        if pos is None or fill.quantity <= 0:
            return None
        pos.highest_price = max(pos.highest_price, fill.fill_price)
        pos.lowest_price = min(pos.lowest_price, fill.fill_price)
        if self.is_spot:
            self.wallet_balance += fill.notional - fill.fee
        else:
            self.wallet_balance -= fill.fee
        self.total_fees += fill.fee
        self.total_slippage += fill.slippage_cost
        self.total_precision_loss += fill.precision_loss

        # Realized PnL uses signed qty; short (qty<0) profits when exit < entry.
        gross_pnl = (fill.fill_price - pos.entry_price) * pos.quantity
        if not self.is_spot:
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
            "status": (
                "WIN" if net_pnl > 0 else ("LOSS" if net_pnl < 0 else "BREAKEVEN")
            ),
            "maePct": round(mae_pct, 8),
            "mfePct": round(mfe_pct, 8),
            "rMultiple": round(r_multiple, 4),
            "netCapitalAfterTrade": round(self.wallet_balance, 8),
        }
        if not self.is_spot:
            trade.update({
                "positionSide": side,
                "marginMode": self.margin_mode,
                "leverage": round(pos.leverage, 4),
                "fundingPaid": round(pos.funding_paid, 8),
                "liquidation": liquidation,
            })
        if key != "__PRIMARY__":
            trade["symbol"] = key
        self.trades.append(trade)
        if liquidation:
            self.liquidation_count += 1
        self.positions.pop(key, None)
        return trade

    def add_to_position(self, fill: Fill, *, side_sign: int, time: int, index: int,
                        leverage: float, mark_price: float,
                        symbol: str | None = None) -> None:
        """Grow the existing lot on the **same** side (pyramiding).

        No realized PnL: only the blended (notional-weighted) entry price, the
        added initial margin and the accumulated entry costs change. The caller
        (gateway) guarantees ``self.position`` exists and ``side_sign`` matches
        the position's sign. Entry fee/slippage are accumulated onto the lot so a
        later reduce/close attributes them proportionally, mirroring ``open``.
        """
        key = self._position_key(symbol)
        pos = self.positions.get(key)
        if pos is None or fill.quantity <= 0 or side_sign != pos.sign:
            return
        if self.is_spot and side_sign < 0:
            raise ValueError("spot accounts cannot add to short positions")
        if self.is_spot and fill.notional + fill.fee > self.wallet_balance + 1e-9:
            raise ValueError("insufficient spot balance")
        if not self.is_spot:
            self.validate_initial_leverage(
                leverage,
                fill.fill_price * (abs(pos.quantity) + fill.quantity),
                symbol=key,
            )
        self.wallet_balance -= fill.notional + fill.fee if self.is_spot else fill.fee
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
        if not self.multi_symbol_mode:
            self.max_leverage_used = max(self.max_leverage_used, self.leverage_used(mark_price))

    def reduce_position(self, fill: Fill, *, time: int, index: int,
                        exit_reason: str, symbol: str | None = None) -> dict[str, Any] | None:
        """Partially close the lot (fill on the **opposite** side, dq < |qty|).

        Realizes PnL on the closed slice only, attributes a proportional share of
        the still-open entry costs to it, appends a closed-trade record (same
        schema as ``close`` plus ``"partial": True``), then shrinks the surviving
        lot in place — entry price unchanged, quantity/margin/entry-costs scaled
        down so ``realized + remaining == original`` (conservation). The caller
        guarantees ``0 < fill.quantity < abs(pos.quantity)``.
        """
        key = self._position_key(symbol)
        pos = self.positions.get(key)
        if pos is None or fill.quantity <= 0:
            return None
        pos.highest_price = max(pos.highest_price, fill.fill_price)
        pos.lowest_price = min(pos.lowest_price, fill.fill_price)
        closed_abs = fill.quantity
        pos_abs = abs(pos.quantity)
        if closed_abs >= pos_abs:
            return None
        frac = closed_abs / pos_abs
        closed_signed = pos.sign * closed_abs

        if self.is_spot:
            self.wallet_balance += fill.notional - fill.fee
        else:
            self.wallet_balance -= fill.fee
        self.total_fees += fill.fee
        self.total_slippage += fill.slippage_cost
        self.total_precision_loss += fill.precision_loss

        # Realized PnL on the closed slice; short (sign<0) profits when exit<entry.
        gross_pnl = (fill.fill_price - pos.entry_price) * closed_signed
        if not self.is_spot:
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
            "status": (
                "WIN" if net_pnl > 0 else ("LOSS" if net_pnl < 0 else "BREAKEVEN")
            ),
            "maePct": round(mae_pct, 8),
            "mfePct": round(mfe_pct, 8),
            "rMultiple": round(r_multiple, 4),
            "netCapitalAfterTrade": round(self.wallet_balance, 8),
        }
        if not self.is_spot:
            trade.update({
                "positionSide": side,
                "marginMode": self.margin_mode,
                "leverage": round(pos.leverage, 4),
                "fundingPaid": round(funding_portion, 8),
                "liquidation": False,
            })
        if key != "__PRIMARY__":
            trade["symbol"] = key
        self.trades.append(trade)

        # Shrink the surviving lot in place (entry price unchanged).
        pos.quantity -= closed_signed
        pos.initial_margin *= (1 - frac)
        pos.entry_fee -= entry_fee_portion
        pos.entry_slippage -= entry_slip_portion
        pos.funding_paid -= funding_portion
        return trade

    def update_excursions(self, high: float, low: float, symbol: str | None = None) -> None:
        pos = self.get_position(symbol)
        if pos is None:
            return
        pos.highest_price = max(pos.highest_price, high)
        pos.lowest_price = min(pos.lowest_price, low)

    def set_maintenance_brackets(
        self, symbol: str, brackets: list[dict[str, Any]]
    ) -> None:
        self.maintenance_brackets_by_symbol[str(symbol).upper()] = [
            dict(row) for row in brackets
        ]

    def liquidate_all(
        self,
        marks: Mapping[str, float],
        *,
        time: int,
        index: int,
        taker_fee_rate: float,
        insurance_fee_rate: float,
        indices: Mapping[str, int] | None = None,
    ) -> list[dict[str, Any]]:
        """Account-level cross liquidation, closing every symbol atomically."""
        maintenance = self.maint_margin(marks)
        if maintenance <= 0 or self.margin_balance(marks) >= maintenance:
            return []
        events: list[dict[str, Any]] = []
        first_trade = len(self.trades)
        for symbol in sorted(self.positions):
            event = self.liquidate(
                self._mark(marks, symbol), time=time,
                index=(indices.get(symbol, index) if indices is not None else index),
                taker_fee_rate=taker_fee_rate,
                insurance_fee_rate=insurance_fee_rate,
                symbol=symbol,
                _absorb_wallet_deficit=False,
            )
            if event is not None:
                events.append(event)
        deficit_absorbed = max(-self.wallet_balance, 0.0)
        if deficit_absorbed:
            self.wallet_balance = 0.0
            events[-1]["walletDeficitAbsorbed"] = deficit_absorbed
            events[-1]["walletBalance"] = self.wallet_balance
        if len(self.trades) > first_trade:
            trade = self.trades[-1]
            trade["netCapitalAfterTrade"] = round(self.wallet_balance, 8)
        return events

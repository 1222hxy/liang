"""Execution model: quantization, slippage, fees, fill pricing.

The broker converts an order intent into a realistic fill. It enforces
exchange rules (tick/lot/min-notional) by flooring to the step and records
the precision loss, applies one of three slippage models, and charges
maker/taker fees. Fills always happen at a forward bar's price supplied by
the caller — the broker itself never peeks at future bars.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_DOWN
import math
from typing import Literal

SlippageModel = Literal["percent", "fixed", "volume_based"]
Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class ExchangeRules:
    tick_size: float = 0.01
    step_size: float = 0.00001
    min_notional: float = 0.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.tick_size) or self.tick_size <= 0:
            raise ValueError("tick_size must be positive and finite")
        if not math.isfinite(self.step_size) or self.step_size <= 0:
            raise ValueError("step_size must be positive and finite")
        if not math.isfinite(self.min_notional) or self.min_notional < 0:
            raise ValueError("min_notional must be non-negative and finite")

    def floor_price(self, price: float) -> float:
        return _floor_to_step(price, self.tick_size)

    def floor_quantity(self, quantity: float) -> float:
        return _floor_to_step(quantity, self.step_size)

    def ceil_price(self, price: float) -> float:
        return _ceil_to_step(price, self.tick_size)

    def meets_min_notional(self, price: float, quantity: float) -> bool:
        if self.min_notional <= 0:
            return quantity > 0
        return price * quantity >= self.min_notional


@dataclass(frozen=True)
class CostModel:
    maker_fee: float = 0.001
    taker_fee: float = 0.001
    slippage_model: SlippageModel = "percent"
    # percent: fraction of price; fixed: absolute price offset (in quote);
    # volume_based: base fraction scaled by order/bar-volume participation.
    slippage_rate: float = 0.0005
    volume_impact: float = 0.5
    buy_slippage_rate: float | None = None
    sell_slippage_rate: float | None = None

    def __post_init__(self) -> None:
        for label, value in (
            ("maker_fee", self.maker_fee),
            ("taker_fee", self.taker_fee),
        ):
            if not math.isfinite(value) or not -1.0 < value < 1.0:
                raise ValueError(f"{label} must be finite and between -1 and 1")
        if self.slippage_model not in {"percent", "fixed", "volume_based"}:
            raise ValueError("slippage_model must be percent, fixed, or volume_based")
        for label, value in (
            ("slippage_rate", self.slippage_rate),
            ("volume_impact", self.volume_impact),
            ("buy_slippage_rate", self.buy_slippage_rate),
            ("sell_slippage_rate", self.sell_slippage_rate),
        ):
            if value is not None and (not math.isfinite(value) or value < 0):
                raise ValueError(f"{label} must be non-negative and finite")

    def fee(self, price: float, quantity: float, *, is_maker: bool) -> float:
        rate = self.maker_fee if is_maker else self.taker_fee
        return abs(price * quantity) * rate

    def apply_slippage(
        self,
        reference_price: float,
        side: Side,
        quantity: float,
        bar_volume: float,
    ) -> float:
        """Return the effective fill price after adverse slippage."""
        offset = self._slippage_offset(reference_price, side, quantity, bar_volume)
        # Slippage is always adverse: buys fill higher, sells fill lower.
        if side == "BUY":
            return reference_price + offset
        return max(reference_price - offset, 0.0)

    def _slippage_offset(
        self,
        reference_price: float,
        side: Side,
        quantity: float,
        bar_volume: float,
    ) -> float:
        configured_rate = (
            self.buy_slippage_rate if side == "BUY" else self.sell_slippage_rate
        )
        rate = self.slippage_rate if configured_rate is None else configured_rate
        if self.slippage_model == "fixed":
            return rate
        if self.slippage_model == "volume_based":
            participation = 0.0
            if bar_volume > 0:
                participation = min(quantity / bar_volume, 1.0)
            return reference_price * rate * (1.0 + self.volume_impact * participation)
        # default: percent
        return reference_price * rate


@dataclass
class Fill:
    side: Side
    signal_price: float          # reference (e.g. next-open) before slippage
    fill_price: float            # after slippage + tick flooring
    requested_quantity: float
    quantity: float             # after lot flooring
    notional: float
    fee: float
    slippage_cost: float
    precision_loss: float       # value lost to tick/lot flooring
    is_maker: bool
    rejected: bool = False
    reject_reason: str = ""


class Broker:
    def __init__(self, rules: ExchangeRules, cost: CostModel):
        self.rules = rules
        self.cost = cost

    def build_fill(
        self,
        *,
        side: Side,
        reference_price: float,
        requested_quantity: float,
        bar_volume: float,
        is_maker: bool = False,
        price_limit: float | None = None,
        enforce_min_notional: bool = True,
    ) -> Fill:
        requested_quantity = max(requested_quantity, 0.0)
        raw_fill_price = self.cost.apply_slippage(reference_price, side, requested_quantity, bar_volume)
        if price_limit is not None:
            if side == "BUY":
                raw_fill_price = min(raw_fill_price, price_limit)
            else:
                raw_fill_price = max(raw_fill_price, price_limit)
        fill_price = self.rules.floor_price(raw_fill_price)
        # Flooring is favorable for a BUY but could push a SELL below its limit.
        if price_limit is not None and side == "SELL" and fill_price < price_limit:
            fill_price = self.rules.ceil_price(price_limit)
        quantity = self.rules.floor_quantity(requested_quantity)

        if quantity <= 0:
            return Fill(
                side=side,
                signal_price=reference_price,
                fill_price=fill_price,
                requested_quantity=requested_quantity,
                quantity=0.0,
                notional=0.0,
                fee=0.0,
                slippage_cost=0.0,
                precision_loss=0.0,
                is_maker=is_maker,
                rejected=True,
                reject_reason="quantity floored to zero",
            )
        if enforce_min_notional and not self.rules.meets_min_notional(fill_price, quantity):
            return Fill(
                side=side,
                signal_price=reference_price,
                fill_price=fill_price,
                requested_quantity=requested_quantity,
                quantity=0.0,
                notional=0.0,
                fee=0.0,
                slippage_cost=0.0,
                precision_loss=0.0,
                is_maker=is_maker,
                rejected=True,
                reject_reason="below min notional",
            )

        notional = fill_price * quantity
        fee = self.cost.fee(fill_price, quantity, is_maker=is_maker)
        slippage_cost = abs(fill_price - reference_price) * quantity
        # Value the caller intended to trade but lost to flooring the quantity.
        precision_loss = abs(requested_quantity - quantity) * fill_price
        return Fill(
            side=side,
            signal_price=reference_price,
            fill_price=fill_price,
            requested_quantity=requested_quantity,
            quantity=quantity,
            notional=notional,
            fee=fee,
            slippage_cost=slippage_cost,
            precision_loss=precision_loss,
            is_maker=is_maker,
        )

    def build_affordable_buy(
        self,
        *,
        reference_price: float,
        requested_quantity: float,
        bar_volume: float,
        quote_budget: float,
        is_maker: bool = False,
        price_limit: float | None = None,
        enforce_min_notional: bool = True,
    ) -> Fill:
        """Return the largest quantized BUY fill whose notional plus fee fits cash."""
        requested = max(float(requested_quantity), 0.0)

        def candidate(quantity: float) -> Fill:
            return self.build_fill(
                side="BUY",
                reference_price=reference_price,
                requested_quantity=quantity,
                bar_volume=bar_volume,
                is_maker=is_maker,
                price_limit=price_limit,
                enforce_min_notional=enforce_min_notional,
            )

        full = candidate(requested)
        if full.rejected or full.notional + full.fee <= quote_budget + 1e-9:
            return full

        low = 0.0
        high = requested
        best: Fill | None = None
        for _ in range(64):
            middle = (low + high) / 2.0
            fill = candidate(middle)
            if not fill.rejected and fill.notional + fill.fee <= quote_budget + 1e-9:
                best = fill
                low = middle
            else:
                high = middle
        return best if best is not None else candidate(0.0)


def _floor_to_step(value: float, step: float) -> float:
    if step <= 0:
        return value
    dv = Decimal(str(value))
    ds = Decimal(str(step))
    units = (dv / ds).to_integral_value(rounding=ROUND_DOWN)
    return float(units * ds)


def _ceil_to_step(value: float, step: float) -> float:
    if step <= 0:
        return value
    dv = Decimal(str(value))
    ds = Decimal(str(step))
    units = (dv / ds).to_integral_value(rounding=ROUND_CEILING)
    return float(units * ds)

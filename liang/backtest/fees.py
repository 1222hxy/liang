from dataclasses import dataclass
import math


@dataclass(frozen=True)
class FeeSchedule:
    maker: float = 0.001
    taker: float = 0.001

    def __post_init__(self) -> None:
        for label, value in (("maker", self.maker), ("taker", self.taker)):
            if not math.isfinite(value) or not -1.0 < value < 1.0:
                raise ValueError(f"{label} fee must be finite and between -1 and 1")

    def maker_fee(self, price: float, quantity: float) -> float:
        return abs(price * quantity) * self.maker

    def taker_fee(self, price: float, quantity: float) -> float:
        return abs(price * quantity) * self.taker

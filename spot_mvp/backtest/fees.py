from dataclasses import dataclass


@dataclass(frozen=True)
class FeeSchedule:
    maker: float = 0.001
    taker: float = 0.001

    def maker_fee(self, price: float, quantity: float) -> float:
        return abs(price * quantity) * self.maker

    def taker_fee(self, price: float, quantity: float) -> float:
        return abs(price * quantity) * self.taker

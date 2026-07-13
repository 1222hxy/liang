"""Binance Spot implementation of the venue-neutral exchange boundary."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .binance_gateway import BinancePublicRestGateway, public_rest_gateway
from .cli import build_client, response_payload
from .exchange.modes import MarketType, TradingMode
from .exchange.safety import LiveTradingSafety, reject_backtest_network_mode
from .exchange.safety import LiveTradingDisabled


@dataclass(slots=True)
class SpotExchangeAdapter:
    mode: TradingMode | str = TradingMode.DEMO
    safety: LiveTradingSafety = field(default_factory=LiveTradingSafety.from_env)
    venue: str = field(default="binance", init=False)
    market: MarketType = field(default=MarketType.SPOT, init=False)

    def __post_init__(self) -> None:
        self.mode = TradingMode.parse(self.mode)
        reject_backtest_network_mode(self.mode)
        self.safety.validate_mode(self.mode)

    @property
    def base_url(self) -> str:
        from .cli import SPOT_REST_BASE_URLS

        return SPOT_REST_BASE_URLS[self.mode.value]

    @property
    def credential_env_names(self) -> tuple[str, str]:
        from .cli import SPOT_CREDENTIAL_ENVS

        return SPOT_CREDENTIAL_ENVS[self.mode.value]

    def client(self, *, require_credentials: bool = True):
        return build_client(
            require_credentials=require_credentials,
            environment=self.mode,
            safety=self.safety,
        )

    def public(self) -> BinancePublicRestGateway:
        return public_rest_gateway()

    def response_payload(self, response: Any) -> dict[str, Any]:
        return response_payload(response, environment=self.mode)

    def validate_write(
        self,
        *,
        confirmation: str | None,
        order_notional: float | None = None,
        reduces_exposure: bool = False,
        risk_approved: bool = False,
    ) -> None:
        del risk_approved  # Boolean flags are not canonical authorization evidence.
        self.safety.validate_write(
            self.mode,
            confirmation=confirmation,
            order_notional=order_notional,
            reduces_exposure=reduces_exposure,
        )
        if self.mode is TradingMode.LIVE and not reduces_exposure:
            raise LiveTradingDisabled(
                "Live opening order requires a canonical risk approval."
            )


__all__ = ["SpotExchangeAdapter"]

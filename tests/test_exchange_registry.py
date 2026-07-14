from __future__ import annotations

import pytest
import binance_common.utils as binance_utils
from binance_common.errors import BadRequestError
from fastapi.testclient import TestClient

from liang.api import app
from liang.futures_adapter import FuturesExchangeAdapter
from liang.spot_adapter import SpotExchangeAdapter
from liang.exchange import (
    LIVE_CONFIRMATION_PHRASE,
    ExchangeAdapterRegistry,
    LiveTradingDisabled,
    LiveTradingSafety,
    MarketType,
    TradingMode,
    configured_exchange_adapter,
)


def _live_safety(
    *,
    enabled: bool = True,
    confirmation_phrase: str = LIVE_CONFIRMATION_PHRASE,
    max_order_notional: float | None = 1_000.0,
    max_leverage: float | None = 10.0,
) -> LiveTradingSafety:
    return LiveTradingSafety(
        enabled=enabled,
        confirmation_phrase=confirmation_phrase,
        max_order_notional=max_order_notional,
        max_leverage=max_leverage,
    )


def _configure_live_env(monkeypatch) -> None:
    monkeypatch.setenv("LIANG_TRADING_MODE", "live")
    monkeypatch.setenv("LIANG_EXCHANGE", "binance")
    monkeypatch.setenv("LIANG_LIVE_TRADING_ENABLED", "true")
    monkeypatch.setenv("LIANG_LIVE_CONFIRMATION", LIVE_CONFIRMATION_PHRASE)
    monkeypatch.setenv("LIANG_LIVE_MAX_ORDER_NOTIONAL", "1000")
    monkeypatch.setenv("LIANG_LIVE_MAX_LEVERAGE", "10")


def test_trading_mode_defaults_to_demo(monkeypatch):
    monkeypatch.delenv("LIANG_TRADING_MODE", raising=False)

    assert TradingMode.parse(None) is TradingMode.DEMO


def test_registry_resolves_custom_factory_by_venue_market_and_mode():
    registry = ExchangeAdapterRegistry()
    created = []

    def factory(mode, safety):
        created.append((mode, safety))
        return {"mode": mode, "safety": safety}

    safety = LiveTradingSafety()
    registry.register("Paper", MarketType.SPOT, factory)

    adapter = registry.resolve("paper", "spot", TradingMode.DEMO, safety=safety)

    assert adapter == {"mode": TradingMode.DEMO, "safety": safety}
    assert created == [(TradingMode.DEMO, safety)]


def test_registry_rejects_missing_adapter():
    registry = ExchangeAdapterRegistry()

    with pytest.raises(LookupError, match="No exchange adapter registered"):
        registry.resolve("missing", MarketType.SPOT, TradingMode.DEMO)


def test_registry_rejects_backtest_before_factory_runs():
    registry = ExchangeAdapterRegistry()
    called = False

    def factory(mode, safety):
        nonlocal called
        called = True
        return object()

    registry.register("paper", MarketType.SPOT, factory)

    with pytest.raises(ValueError, match="Backtest mode"):
        registry.resolve("paper", MarketType.SPOT, TradingMode.BACKTEST)
    assert called is False


@pytest.mark.parametrize(
    ("safety", "message"),
    [
        (_live_safety(enabled=False), "disabled"),
        (_live_safety(confirmation_phrase="wrong"), "confirmation"),
        (_live_safety(max_order_notional=None), "MAX_ORDER_NOTIONAL"),
        (_live_safety(max_leverage=None), "MAX_LEVERAGE"),
    ],
)
def test_live_mode_fails_closed_before_factory_runs(safety, message):
    registry = ExchangeAdapterRegistry()
    called = False

    def factory(mode, resolved_safety):
        nonlocal called
        called = True
        return object()

    registry.register("paper", MarketType.SPOT, factory)

    with pytest.raises(LiveTradingDisabled, match=message):
        registry.resolve("paper", MarketType.SPOT, TradingMode.LIVE, safety=safety)
    assert called is False


def test_live_write_requires_request_confirmation_and_enforces_limits():
    safety = _live_safety()

    with pytest.raises(LiveTradingDisabled, match="liveConfirmation"):
        safety.validate_write(
            TradingMode.LIVE,
            confirmation=None,
            order_notional=100,
        )
    with pytest.raises(LiveTradingDisabled, match="MAX_ORDER_NOTIONAL"):
        safety.validate_write(
            TradingMode.LIVE,
            confirmation=LIVE_CONFIRMATION_PHRASE,
            order_notional=1_001,
        )
    with pytest.raises(LiveTradingDisabled, match="MAX_LEVERAGE"):
        safety.validate_write(
            TradingMode.LIVE,
            confirmation=LIVE_CONFIRMATION_PHRASE,
            leverage=11,
            reduces_exposure=True,
        )


def test_demo_write_does_not_require_live_confirmation():
    LiveTradingSafety().validate_write(
        TradingMode.DEMO,
        confirmation=None,
        order_notional=None,
    )


def test_live_spot_opening_cannot_bypass_gate_with_boolean_approval():
    adapter = SpotExchangeAdapter(
        mode=TradingMode.LIVE,
        safety=_live_safety(),
    )

    with pytest.raises(LiveTradingDisabled, match="canonical risk approval"):
        adapter.validate_write(
            confirmation=LIVE_CONFIRMATION_PHRASE,
            order_notional=100,
            risk_approved=True,
        )


def test_live_futures_order_checks_current_venue_leverage_before_submit(monkeypatch):
    class Response:
        def data(self):
            return [{"symbol": "BTCUSDT", "leverage": "20"}]

    class RestApi:
        def position_information_v3(self, *, symbol):
            assert symbol == "BTCUSDT"
            return Response()

    class Client:
        rest_api = RestApi()

    placed = []
    adapter = FuturesExchangeAdapter(
        environment=TradingMode.LIVE,
        safety=_live_safety(max_leverage=5),
    )
    monkeypatch.setattr(FuturesExchangeAdapter, "_client", lambda self: Client())
    monkeypatch.setattr(
        "liang.futures_adapter.place_futures_order",
        lambda client, payload: placed.append((client, payload)),
    )
    monkeypatch.setattr(
        "liang.futures_adapter._validate_live_risk_approval",
        lambda approval, payload, order_notional: "decision-1",
    )

    with pytest.raises(LiveTradingDisabled, match="MAX_LEVERAGE"):
        adapter.place_order(
            {
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "quantity": 1,
                "price": 100,
            },
            live_confirmation=LIVE_CONFIRMATION_PHRASE,
        )

    assert placed == []


def test_live_margin_type_change_requires_flat_symbol_and_no_orders(monkeypatch):
    class Response:
        def __init__(self, value):
            self._value = value

        def data(self):
            return self._value

    class RestApi:
        def current_all_open_orders(self, **kwargs):
            return Response([])

        def position_information_v3(self, **kwargs):
            return Response([{"symbol": "BTCUSDT", "positionAmt": "0.25"}])

        def change_margin_type(self, **kwargs):
            raise AssertionError("unsafe margin change reached the venue")

    class Client:
        rest_api = RestApi()

    adapter = FuturesExchangeAdapter(
        environment=TradingMode.LIVE,
        safety=_live_safety(),
    )
    monkeypatch.setattr(FuturesExchangeAdapter, "_client", lambda self: Client())

    with pytest.raises(LiveTradingDisabled, match="flat position"):
        adapter.change_margin_type(
            symbol="BTCUSDT",
            margin_type="ISOLATED",
            live_confirmation=LIVE_CONFIRMATION_PHRASE,
        )


def test_default_registry_constructs_demo_adapters_without_network():
    spot = configured_exchange_adapter(MarketType.SPOT, mode=TradingMode.DEMO)
    futures = configured_exchange_adapter(
        MarketType.USDM_FUTURES,
        mode=TradingMode.DEMO,
    )

    assert spot.venue == "binance"
    assert spot.mode is TradingMode.DEMO
    assert spot.base_url == "https://demo-api.binance.com"
    assert futures.venue == "binance"
    assert futures.mode is TradingMode.DEMO
    assert futures.base_url == "https://demo-fapi.binance.com"
    assert futures.public().base_urls == ("https://demo-fapi.binance.com",)


def test_futures_adapter_calibrates_signed_timestamp_to_demo_server(monkeypatch):
    observed_timestamps: list[int] = []

    class Response:
        def __init__(self, value):
            self._value = value

        def data(self):
            return self._value

    class Rest:
        def check_server_time(self):
            return Response({"serverTime": 1_000})

        def account_information_v3(self):
            observed_timestamps.append(binance_utils.get_timestamp())
            return Response({})

    class Client:
        rest_api = Rest()

    adapter = FuturesExchangeAdapter(environment=TradingMode.DEMO)
    monkeypatch.setattr(FuturesExchangeAdapter, "_client", lambda self: Client())
    monkeypatch.setattr("liang.futures_adapter._local_timestamp_ms", lambda: 2_000)

    adapter.account()

    assert adapter.clock_offset_ms == -1_250
    assert observed_timestamps == [750]


def test_futures_adapter_reads_flat_symbol_position_configuration(monkeypatch):
    class Response:
        def data(self):
            return [{
                "symbol": "BTCUSDT",
                "positionAmt": "0.0000",
                "positionSide": "BOTH",
                "marginType": "isolated",
                "leverage": "5",
            }]

    class Rest:
        def position_information_v2(self, *, symbol):
            assert symbol == "BTCUSDT"
            return Response()

    class Client:
        rest_api = Rest()

    adapter = FuturesExchangeAdapter(environment=TradingMode.DEMO)
    monkeypatch.setattr(
        FuturesExchangeAdapter,
        "_ensure_clock_sync",
        lambda self: None,
    )
    monkeypatch.setattr(FuturesExchangeAdapter, "_client", lambda self: Client())

    configuration = adapter.position_configuration(symbol="btcusdt")

    assert configuration["symbol"] == "BTCUSDT"
    assert configuration["marginType"] == "isolated"
    assert configuration["leverage"] == 5.0


def test_futures_adapter_recalibrates_and_retries_only_timestamp_error(monkeypatch):
    calls = {"clock": 0, "account": 0}

    class Response:
        def __init__(self, value):
            self._value = value

        def data(self):
            return self._value

    class Rest:
        def check_server_time(self):
            calls["clock"] += 1
            return Response({"serverTime": 10_000})

        def account_information_v3(self):
            calls["account"] += 1
            if calls["account"] == 1:
                raise BadRequestError(
                    error_message="Timestamp for this request was ahead",
                    status_code=-1021,
                )
            return Response({})

    class Client:
        rest_api = Rest()

    adapter = FuturesExchangeAdapter(environment=TradingMode.DEMO)
    monkeypatch.setattr(FuturesExchangeAdapter, "_client", lambda self: Client())
    monkeypatch.setattr("liang.futures_adapter._local_timestamp_ms", lambda: 10_000)

    adapter.account()

    assert calls == {"clock": 2, "account": 2}


def test_futures_adapter_does_not_retry_timestamp_text_without_minus_1021(monkeypatch):
    calls = {"clock": 0, "account": 0}

    class Response:
        def __init__(self, value):
            self._value = value

        def data(self):
            return self._value

    class Rest:
        def check_server_time(self):
            calls["clock"] += 1
            return Response({"serverTime": 10_000})

        def account_information_v3(self):
            calls["account"] += 1
            raise BadRequestError(
                error_message="Timestamp for this request was malformed",
                status_code=-1022,
            )

    class Client:
        rest_api = Rest()

    adapter = FuturesExchangeAdapter(environment=TradingMode.DEMO)
    monkeypatch.setattr(FuturesExchangeAdapter, "_client", lambda self: Client())
    monkeypatch.setattr("liang.futures_adapter._local_timestamp_ms", lambda: 10_000)

    with pytest.raises(BadRequestError):
        adapter.account()

    assert calls == {"clock": 1, "account": 1}


def test_live_adapters_use_separate_live_credentials_without_connecting():
    safety = _live_safety()
    spot = configured_exchange_adapter(
        MarketType.SPOT,
        mode=TradingMode.LIVE,
        safety=safety,
    )
    futures = configured_exchange_adapter(
        MarketType.USDM_FUTURES,
        mode=TradingMode.LIVE,
        safety=safety,
    )

    assert spot.credential_env_names == (
        "BINANCE_LIVE_API_KEY",
        "BINANCE_LIVE_API_SECRET",
    )
    assert futures.credential_env_names == (
        "BINANCE_LIVE_API_KEY",
        "BINANCE_LIVE_API_SECRET",
    )
    assert futures.public().base_urls == ("https://fapi.binance.com",)


def test_api_live_spot_order_is_not_unlocked_by_confirm_true_alone(monkeypatch):
    _configure_live_env(monkeypatch)
    client = TestClient(app)

    response = client.post(
        "/api/orders/place",
        json={
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "MARKET",
            "quoteOrderQty": 20,
            "confirm": True,
        },
    )

    assert response.status_code == 400
    assert "liveConfirmation" in response.json()["detail"]


def test_health_reports_live_configuration_error_without_connecting(monkeypatch):
    monkeypatch.setenv("LIANG_TRADING_MODE", "live")
    monkeypatch.setenv("LIANG_EXCHANGE", "binance")
    monkeypatch.delenv("LIANG_LIVE_TRADING_ENABLED", raising=False)
    client = TestClient(app)

    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "configuration_error"
    assert payload["mode"] == "live"
    assert payload["adapterReady"] is False
    assert "disabled" in payload["detail"].lower()


def test_api_live_futures_opening_market_order_fails_without_notional(monkeypatch):
    _configure_live_env(monkeypatch)
    client = TestClient(app)

    response = client.post(
        "/api/futures/orders/place",
        json={
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "MARKET",
            "quantity": 0.01,
            "confirm": True,
            "liveConfirmation": LIVE_CONFIRMATION_PHRASE,
        },
    )

    assert response.status_code == 400
    assert "notional" in response.json()["detail"].lower()


def test_api_live_futures_opening_order_requires_canonical_risk_approval(monkeypatch):
    _configure_live_env(monkeypatch)
    client = TestClient(app)

    response = client.post(
        "/api/futures/orders/place",
        json={
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "LIMIT",
            "quantity": 1,
            "price": 100,
            "confirm": True,
            "liveConfirmation": LIVE_CONFIRMATION_PHRASE,
        },
    )

    assert response.status_code == 400
    assert "canonical risk approval" in response.json()["detail"].lower()


def test_api_live_spot_opening_order_requires_canonical_risk_approval(monkeypatch):
    _configure_live_env(monkeypatch)
    client = TestClient(app)

    response = client.post(
        "/api/orders/place",
        json={
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "MARKET",
            "quoteOrderQty": 20,
            "confirm": True,
            "liveConfirmation": LIVE_CONFIRMATION_PHRASE,
        },
    )

    assert response.status_code == 400
    assert "canonical risk approval" in response.json()["detail"].lower()

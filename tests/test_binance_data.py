import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from liang.backtest import binance_data


def _http_error(code: int, headers: dict[str, str] | None = None) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url="https://example.invalid",
        code=code,
        msg="error",
        hdrs=headers or {},
        fp=None,
    )


def test_urlopen_with_retry_retries_on_429_then_succeeds(monkeypatch):
    sleeps = []
    attempts = {"count": 0}

    def fake_urlopen(request, timeout):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise _http_error(429)
        return "ok"

    monkeypatch.setattr(binance_data.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(binance_data.time, "sleep", lambda seconds: sleeps.append(seconds))

    result = binance_data._urlopen_with_retry(urllib.request.Request("https://example.invalid"), timeout=5)

    assert result == "ok"
    assert attempts["count"] == 3
    assert len(sleeps) == 2


def test_urlopen_with_retry_respects_retry_after_header(monkeypatch):
    sleeps = []
    attempts = {"count": 0}

    def fake_urlopen(request, timeout):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise _http_error(429, headers={"Retry-After": "7"})
        return "ok"

    monkeypatch.setattr(binance_data.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(binance_data.time, "sleep", lambda seconds: sleeps.append(seconds))

    result = binance_data._urlopen_with_retry(urllib.request.Request("https://example.invalid"), timeout=5)

    assert result == "ok"
    assert sleeps == [7.0]


def test_urlopen_with_retry_raises_after_max_attempts(monkeypatch):
    attempts = {"count": 0}

    def fake_urlopen(request, timeout):
        attempts["count"] += 1
        raise _http_error(503)

    monkeypatch.setattr(binance_data.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(binance_data.time, "sleep", lambda seconds: None)

    with pytest.raises(urllib.error.HTTPError):
        binance_data._urlopen_with_retry(urllib.request.Request("https://example.invalid"), timeout=5)

    assert attempts["count"] == binance_data.BINANCE_MAX_RETRY_ATTEMPTS


def test_urlopen_with_retry_does_not_retry_non_retryable_status(monkeypatch):
    attempts = {"count": 0}

    def fake_urlopen(request, timeout):
        attempts["count"] += 1
        raise _http_error(404)

    monkeypatch.setattr(binance_data.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(binance_data.time, "sleep", lambda seconds: None)

    with pytest.raises(urllib.error.HTTPError):
        binance_data._urlopen_with_retry(urllib.request.Request("https://example.invalid"), timeout=5)

    assert attempts["count"] == 1


def test_fetch_futures_exchange_rules_parses_public_filters(tmp_path):
    class Gateway:
        async def exchange_info(self, **kwargs):
            assert kwargs == {"symbol": "ETHUSDT"}
            return {
                "symbols": [{
                    "symbol": "ETHUSDT",
                    "filters": [
                        {"filterType": "PRICE_FILTER", "tickSize": "0.10"},
                        {"filterType": "LOT_SIZE", "stepSize": "0.001"},
                        {"filterType": "NOTIONAL", "minNotional": "5"},
                    ],
                }]
            }

    rules = binance_data.fetch_futures_exchange_rules(
        "ethusdt", output_dir=tmp_path, gateway=Gateway()
    )

    assert rules["tickSize"] == 0.1
    assert rules["stepSize"] == 0.001
    assert rules["minNotional"] == 5.0
    assert Path(rules["cachePath"]).exists()


def test_fetch_futures_exchange_rules_recovers_from_corrupt_cache(tmp_path):
    cache = tmp_path / "ETHUSDT.json"
    cache.write_text("{not-json", encoding="utf-8")
    calls = []

    class Gateway:
        async def exchange_info(self, **kwargs):
            calls.append(kwargs)
            return {
                "symbols": [{
                    "symbol": "ETHUSDT",
                    "filters": [
                        {"filterType": "PRICE_FILTER", "tickSize": "0.20"},
                        {"filterType": "LOT_SIZE", "stepSize": "0.002"},
                        {"filterType": "MIN_NOTIONAL", "notional": "10"},
                    ],
                }]
            }

    rules = binance_data.fetch_futures_exchange_rules(
        "ETHUSDT", output_dir=tmp_path, gateway=Gateway()
    )

    assert calls == [{"symbol": "ETHUSDT"}]
    assert rules["tickSize"] == 0.2
    assert json.loads(cache.read_text(encoding="utf-8"))["stepSize"] == 0.002


def test_fetch_futures_exchange_rules_refreshes_only_after_ttl(monkeypatch, tmp_path):
    monkeypatch.setattr(binance_data.time, "time", lambda: 1_000.0)
    cache = tmp_path / "BTCUSDT.json"
    cached = {
        "symbol": "BTCUSDT",
        "tickSize": 0.1,
        "stepSize": 0.001,
        "minNotional": 5.0,
        "metadata": {"source": "cache", "updatedAt": 990},
    }
    cache.write_text(json.dumps(cached), encoding="utf-8")
    calls = []

    class Gateway:
        async def exchange_info(self, **kwargs):
            calls.append(kwargs)
            return {
                "symbols": [{
                    "symbol": "BTCUSDT",
                    "filters": [
                        {"filterType": "PRICE_FILTER", "tickSize": "0.50"},
                        {"filterType": "LOT_SIZE", "stepSize": "0.010"},
                        {"filterType": "MIN_NOTIONAL", "notional": "20"},
                    ],
                }]
            }

    fresh = binance_data.fetch_futures_exchange_rules(
        "BTCUSDT", output_dir=tmp_path, gateway=Gateway(),
        cache_ttl_seconds=60,
    )
    cached["metadata"]["updatedAt"] = 900
    cache.write_text(json.dumps(cached), encoding="utf-8")
    refreshed = binance_data.fetch_futures_exchange_rules(
        "BTCUSDT", output_dir=tmp_path, gateway=Gateway(),
        cache_ttl_seconds=60,
    )

    assert fresh["tickSize"] == 0.1
    assert calls == [{"symbol": "BTCUSDT"}]
    assert refreshed["tickSize"] == 0.5
    assert refreshed["metadata"]["updatedAt"] == 1_000


def test_multi_symbol_loader_uses_existing_caches_in_symbol_order(monkeypatch, tmp_path):
    calls = []

    def download(**kwargs):
        calls.append(("kline", kwargs["symbol"]))
        return Path(f"{kwargs['symbol']}.zip")

    monkeypatch.setattr(binance_data, "download_public_zip", download)
    monkeypatch.setattr(
        binance_data, "_read_kline_zip",
        lambda path, symbol, interval: [{
            "time": 1, "open": 1.0, "high": 1.0, "low": 1.0,
            "close": 1.0, "volume": 1.0, "symbol": symbol,
            "interval": interval,
        }],
    )
    monkeypatch.setattr(
        binance_data, "fetch_funding_rates",
        lambda symbol, *args, **kwargs: calls.append(("funding", symbol)) or {},
    )
    monkeypatch.setattr(
        binance_data, "fetch_mark_price_klines",
        lambda symbol, *args, **kwargs: calls.append(("mark", symbol)) or {},
    )
    monkeypatch.setattr(
        binance_data, "fetch_leverage_brackets",
        lambda symbol, **kwargs: calls.append(("brackets", symbol)) or {},
    )
    monkeypatch.setattr(
        binance_data,
        "fetch_futures_exchange_rules",
        lambda symbol, **kwargs: calls.append(("rules", symbol)) or {},
        raising=False,
    )

    loaded = binance_data.load_multi_symbol_market_data(
        ["ethusdt", "BTCUSDT"], interval="1h", start=0, end=0,
        output_dir=tmp_path,
    )

    assert list(loaded) == ["BTCUSDT", "ETHUSDT"]
    assert [item for item in calls if item[0] == "kline"] == [
        ("kline", "BTCUSDT"), ("kline", "ETHUSDT")
    ]
    assert [item for item in calls if item[0] == "rules"] == [
        ("rules", "BTCUSDT"), ("rules", "ETHUSDT")
    ]

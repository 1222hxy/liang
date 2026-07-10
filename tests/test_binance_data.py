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

    loaded = binance_data.load_multi_symbol_market_data(
        ["ethusdt", "BTCUSDT"], interval="1h", start=0, end=0,
        output_dir=tmp_path,
    )

    assert list(loaded) == ["BTCUSDT", "ETHUSDT"]
    assert [item for item in calls if item[0] == "kline"] == [
        ("kline", "BTCUSDT"), ("kline", "ETHUSDT")
    ]

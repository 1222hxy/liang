import urllib.error
import urllib.request

import pytest

from spot_mvp.backtest import binance_data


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

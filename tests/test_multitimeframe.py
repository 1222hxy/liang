from __future__ import annotations

from types import SimpleNamespace

import pytest

from liang.backtest.engine.runtime.facade import FacadeRuntime
from liang.backtest.engine.runtime.providers import DataProvider


def _bars(count: int = 24) -> list[dict]:
    return [
        {
            "time": index * 300,
            "open": float(index),
            "high": float(index + 2),
            "low": float(index - 1),
            "close": float(index + 1),
            "volume": float(index + 1),
            "interval": "5m",
        }
        for index in range(count)
    ]


def _provider(index: int, count: int = 24) -> DataProvider:
    provider = DataProvider(_bars(count), "BTCUSDT", "usdm_futures")
    provider._advance(index, float(index + 1), 0.0)
    return provider


def test_5m_to_1h_matches_native_snapshot_fields():
    result = _provider(11).bars(timeframe="1h")

    assert result == [{
        "time": 0,
        "open": 0.0,
        "high": 13.0,
        "low": -1.0,
        "close": 12.0,
        "volume": 78.0,
        "interval": "1h",
    }]


def test_incomplete_higher_timeframe_bucket_is_invisible():
    provider = _provider(10)
    assert provider.bars(timeframe="1h") == []


def test_non_integer_timeframe_multiple_is_rejected():
    with pytest.raises(ValueError, match="integer multiple"):
        _provider(11).bars(timeframe="7m")


def test_indicator_runs_on_aggregated_close_series():
    provider = _provider(23)
    assert [bar["close"] for bar in provider.bars(timeframe="1h")] == [12.0, 24.0]
    assert provider.indicator("sma", timeframe="1h", period=2) == 18.0


def test_facade_history_unit_uses_same_aggregation():
    provider = _provider(23)
    runtime = FacadeRuntime()
    runtime.bind(SimpleNamespace(symbol="BTCUSDT", data=provider))

    assert runtime.history("BTCUSDT", 2, "close", unit="1h") == [12.0, 24.0]
    attrs = runtime.attribute_history("BTCUSDT", 1, ("open", "volume"), unit="1h")
    assert attrs == {"open": [12.0], "volume": [222.0]}


def test_single_timeframe_path_remains_visible_through_current_bar():
    provider = _provider(4)
    assert provider.bars(limit=2) == _bars()[3:5]
    assert provider.bars(timeframe="5m", limit=2) == _bars()[3:5]


def test_multitimeframe_caches_do_not_grow_once_per_bar():
    provider = _provider(0, count=120)
    for index in range(120):
        provider._advance(index, float(index + 1), 0.0)
        provider.bars(timeframe="1h")
        provider.indicator("sma", timeframe="1h", period=2)

    assert len(getattr(provider, "_resample_cache", {})) <= 1
    timeframe_keys = [
        key for key in provider._indicator_cache if key[0] == "timeframe"
    ]
    assert len(timeframe_keys) == 1


def test_facade_history_rejects_non_positive_count():
    runtime = FacadeRuntime()
    runtime.bind(SimpleNamespace(symbol="BTCUSDT", data=_provider(23)))

    with pytest.raises(ValueError, match="count must be positive"):
        runtime.history("BTCUSDT", 0)
    with pytest.raises(ValueError, match="count must be positive"):
        runtime.attribute_history("BTCUSDT", -1)

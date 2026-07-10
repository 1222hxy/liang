from liang.backtest.engine.runtime.alignment import StaleInterval, align_bars
from liang.backtest.engine.runtime.providers import DataProvider
from liang.backtest.engine.runtime.liquidity.runtime import L1_BACKEND_CAPABILITIES


def _bar(symbol: str, time: int, close: float) -> dict:
    return {
        "symbol": symbol, "interval": "1h", "time": time,
        "open": close, "high": close, "low": close, "close": close,
        "volume": 1.0,
    }


def test_alignment_never_exposes_a_future_bar_and_records_stale_ranges():
    aligned = align_bars({
        "BTCUSDT": [_bar("BTCUSDT", 0, 100), _bar("BTCUSDT", 3600, 101),
                    _bar("BTCUSDT", 7200, 102)],
        "ETHUSDT": [_bar("ETHUSDT", 0, 10), _bar("ETHUSDT", 7200, 12)],
    })

    assert aligned.timeline == (0, 3600, 7200)
    assert aligned.visible_indices["ETHUSDT"] == (0, 0, 1)
    assert aligned.stale["ETHUSDT"] == (False, True, False)
    assert StaleInterval("ETHUSDT", 3600, 3600) in aligned.stale_intervals


def test_data_provider_symbol_views_share_clock_and_mark_stale():
    provider = DataProvider({
        "BTCUSDT": [_bar("BTCUSDT", 0, 100), _bar("BTCUSDT", 3600, 101)],
        "ETHUSDT": [_bar("ETHUSDT", 0, 10), _bar("ETHUSDT", 7200, 12)],
    }, "BTCUSDT", "usdm_futures")

    provider._advance(1, {"BTCUSDT": 101, "ETHUSDT": 10}, {})
    eth = provider.of("ethusdt")
    assert provider.now == eth.now == 3600
    assert eth.value("close") == 10
    assert eth.current_bar()["time"] == 0
    assert eth.current_bar()["stale"] is True

    provider._advance(2, {"BTCUSDT": 101, "ETHUSDT": 12}, {})
    assert eth.value("close") == 12
    assert eth.current_bar()["stale"] is False


def test_single_symbol_provider_keeps_primary_api_and_adds_fresh_flag():
    bars = [_bar("BTCUSDT", 0, 100), _bar("BTCUSDT", 3600, 101)]
    provider = DataProvider(bars, "BTCUSDT", "usdm_futures")
    provider._advance(1, 101, 0)

    assert provider.of("BTCUSDT") is provider
    assert provider.value("close") == 101
    assert provider.current_bar() == {**bars[1], "stale": False}


def test_l1_backend_explicitly_declares_single_symbol_capability():
    assert L1_BACKEND_CAPABILITIES["multi_symbol"] is False

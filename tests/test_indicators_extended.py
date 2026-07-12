from __future__ import annotations

import pytest

from liang.backtest.engine import indicators
from liang.backtest.engine.cross_section import rank, rolling_corr, zscore


def test_volume_indicators_match_hand_calculated_values():
    highs = [2.0, 3.0, 4.0]
    lows = [2.0, 3.0, 4.0]
    closes = [2.0, 3.0, 4.0]
    volumes = [1.0, 3.0, 2.0]

    assert indicators.vwap(highs, lows, closes, volumes, period=2) == [
        None, 2.75, 3.4,
    ]
    assert indicators.obv(
        [10.0, 11.0, 10.0, 10.0, 12.0],
        [100.0, 200.0, 300.0, 400.0, 500.0],
    ) == [0.0, 200.0, -100.0, -100.0, 400.0]


def test_oscillators_match_hand_calculated_values_and_warmups():
    k_values, d_values, j_values = indicators.kdj(
        [10.0, 12.0, 14.0],
        [0.0, 2.0, 4.0],
        [5.0, 10.0, 14.0],
        period=3,
    )
    assert k_values[:2] == [None, None]
    assert k_values[2] == pytest.approx(66.6666666667)
    assert d_values[2] == pytest.approx(55.5555555556)
    assert j_values[2] == pytest.approx(88.8888888889)

    cci_values = indicators.cci(
        [1.0, 2.0, 3.0, 4.0],
        [1.0, 2.0, 3.0, 4.0],
        [1.0, 2.0, 3.0, 4.0],
        period=3,
    )
    assert cci_values[:2] == [None, None]
    assert cci_values[2:] == pytest.approx([100.0, 100.0])

    williams = indicators.williams_r(
        [3.0, 4.0, 5.0],
        [1.0, 2.0, 3.0],
        [2.0, 3.0, 4.0],
        period=3,
    )
    assert williams == [None, None, -25.0]


def test_stoch_rsi_and_constant_boundaries_are_deterministic():
    k_values, d_values = indicators.stoch_rsi(
        [float(index) for index in range(1, 10)],
        rsi_period=2,
        stoch_period=2,
        smooth_k=2,
        smooth_d=2,
    )
    assert k_values[:4] == [None] * 4
    assert d_values[:5] == [None] * 5
    assert k_values[4:] == [0.0] * 5
    assert d_values[5:] == [0.0] * 4

    assert indicators.vwap([1.0] * 2, [1.0] * 2, [1.0] * 2, [0.0] * 2, 2) == [None, None]
    assert indicators.cci([1.0] * 3, [1.0] * 3, [1.0] * 3, 3) == [None, None, 0.0]
    assert indicators.williams_r([1.0] * 3, [1.0] * 3, [1.0] * 3, 3) == [None, None, 0.0]
    assert indicators.vwap([1.0], [1.0], [1.0], [1.0], 2) == [None]


def test_cross_section_operators_propagate_sparse_points():
    aligned = {
        "BTCUSDT": [1.0, 2.0, 3.0, 4.0],
        "ETHUSDT": [None, 4.0, 3.0, None],
    }

    assert rank(aligned) == {
        "BTCUSDT": [0.5, 0.0, 0.5, 0.5],
        "ETHUSDT": [None, 1.0, 0.5, None],
    }
    scores = zscore(aligned)
    assert scores["BTCUSDT"] == [0.0, -1.0, 0.0, 0.0]
    assert scores["ETHUSDT"] == [None, 1.0, 0.0, None]

    correlations = rolling_corr(aligned, period=2)
    assert correlations["BTCUSDT"]["ETHUSDT"][:2] == [None, None]
    assert correlations["BTCUSDT"]["ETHUSDT"][2] == pytest.approx(-1.0)
    assert correlations["BTCUSDT"]["ETHUSDT"][3] is None
    assert correlations["ETHUSDT"]["BTCUSDT"] == correlations["BTCUSDT"]["ETHUSDT"]


def test_extended_indicator_and_cross_section_inputs_are_validated():
    with pytest.raises(ValueError, match="same length"):
        indicators.vwap([1.0], [1.0, 2.0], [1.0], [1.0])
    with pytest.raises(ValueError, match="positive"):
        indicators.kdj([1.0], [1.0], [1.0], period=0)
    with pytest.raises(ValueError, match="aligned length"):
        rank({"BTCUSDT": [1.0], "ETHUSDT": [1.0, 2.0]})

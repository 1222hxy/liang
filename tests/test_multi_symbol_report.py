from liang.backtest.analysis import build_analysis_report
from liang.backtest.engine.metrics import per_bar_returns
from liang.backtest.validation.montecarlo import run_monte_carlo
from liang.backtest.validation.overfitting import (
    deflated_sharpe_ratio,
    run_pbo_cscv,
)


def _bars(symbol: str, closes: list[float]) -> list[dict]:
    return [
        {
            "symbol": symbol,
            "interval": "1h",
            "time": index * 3600,
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "volume": 1_000_000.0,
        }
        for index, close in enumerate(closes)
    ]


def test_multi_symbol_report_keeps_account_equity_and_adds_symbol_breakdown():
    source = """
def initialize(context):
    set_universe(["BTCUSDT", "ETHUSDT"])
    g.placed = False

def handle_data(context, data):
    if g.placed:
        return
    order_target_percent("BTCUSDT", 0.3)
    order_target_percent("ETHUSDT", -0.2)
    g.placed = True
"""
    report = build_analysis_report(
        bars={
            "ETHUSDT": _bars("ETHUSDT", [50.0 - index * 0.5 for index in range(12)]),
            "BTCUSDT": _bars("BTCUSDT", [100.0 + index for index in range(12)]),
        },
        strategy={
            "id": "multi-symbol-script",
            "name": "Multi symbol script",
            "description": "Long BTC and short ETH",
            "parameterSetId": "default",
            "parameterLabel": "Default",
            "market": "futures",
            "interface": "script",
            "parameters": {
                "sourceCode": source,
                "feeRate": 0.0,
                "slippageRate": 0.0,
                "capitalFraction": 1.0,
                "maxTotalExposure": 2.0,
            },
        },
        symbol="BTCUSDT",
        interval="1h",
        initial_capital=10_000.0,
        data_files=[],
        source_mode="mock",
    )

    assert report["source"]["symbols"] == ["BTCUSDT", "ETHUSDT"]
    assert set(report["series"]["prices"]) == {"BTCUSDT", "ETHUSDT"}
    assert len(report["series"]["equity"]) == 12
    assert set(report["perSymbol"]) == {"BTCUSDT", "ETHUSDT"}
    assert {trade["symbol"] for trade in report["trades"]} == {
        "BTCUSDT", "ETHUSDT",
    }
    assert {order["symbol"] for order in report["orders"]} == {
        "BTCUSDT", "ETHUSDT",
    }
    assert all(row["tradeCount"] == 1 for row in report["perSymbol"].values())
    total_contribution = sum(
        row["returnContribution"] for row in report["perSymbol"].values()
    )
    assert abs(total_contribution - report["summary"]["totalReturn"]) < 1e-6
    metrics = report["portfolioMetrics"]
    assert metrics["returnContributions"] == {
        symbol: row["returnContribution"]
        for symbol, row in report["perSymbol"].items()
    }
    assert metrics["correlations"]["BTCUSDT"]["BTCUSDT"] == 1.0
    assert (
        metrics["correlations"]["BTCUSDT"]["ETHUSDT"]
        == metrics["correlations"]["ETHUSDT"]["BTCUSDT"]
    )

    account_returns = per_bar_returns(report["series"]["equity"])
    sharpes = [0.2, 0.1]
    dsr = deflated_sharpe_ratio(
        returns=account_returns,
        n_trials=len(sharpes),
        sharpe_values_across_trials=sharpes,
    )
    pbo = run_pbo_cscv(
        per_trial_returns=[account_returns, list(reversed(account_returns))],
        blocks=2,
    )
    monte_carlo = run_monte_carlo(
        bars=report["series"]["price"],
        strategy={},
        initial_capital=10_000.0,
        trades=report["trades"],
        seed=7,
        iterations=4,
        methods=("tradeOrderShuffle", "tradeResample"),
    )
    assert 0.0 <= dsr <= 1.0
    assert 0.0 <= pbo["pbo"] <= 1.0
    assert set(monte_carlo["methods"]) == {"tradeOrderShuffle", "tradeResample"}

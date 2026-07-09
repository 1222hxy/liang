"""End-to-end: a user script strategy flows through the report/bundle path.

Covers the plumbing the API relies on: ``normalize_custom_strategy`` fills a
minimal user dict out to the preset shape, ``build_analysis_report`` runs it and
carries ``orderLifecycle`` + ``orderFills``, ``generate_analysis_bundle`` accepts
custom strategies, and a broken script surfaces as a clean ``ValueError`` (→ 400)
rather than a 500.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from spot_mvp.backtest.analysis import (
    build_analysis_report,
    build_mock_price_bars,
    generate_analysis_bundle,
    normalize_custom_strategy,
)

_SRC = """
def initialize(context):
    context.g.opened = False
    set_universe("BTCUSDT")

def handle_data(context, data):
    if not context.g.opened:
        order_target_percent("BTCUSDT", 0.5)
        context.g.opened = True
"""


def _bars():
    return build_mock_price_bars(symbol="BTCUSDT", interval="1h",
                                 start_date="2025-01-01", end_date="2025-01-08")


def test_normalize_fills_defaults_and_requires_source():
    strat = normalize_custom_strategy({"id": "my", "sourceCode": _SRC,
                                       "parameters": {"leverage": 2}})
    assert strat["interface"] == "script" and strat["market"] == "futures"
    assert strat["parameterSetId"] == "custom" and strat["name"]
    assert strat["parameters"]["sourceCode"] == _SRC
    # sourceCode at the top level is folded into parameters
    strat2 = normalize_custom_strategy({"id": "m2", "sourceCode": _SRC})
    assert strat2["parameters"]["sourceCode"] == _SRC
    with pytest.raises(ValueError):
        normalize_custom_strategy({"id": "no-src", "parameters": {}})


def test_build_report_runs_script_and_carries_fills():
    strat = normalize_custom_strategy({"id": "my", "sourceCode": _SRC, "parameters": {}})
    report = build_analysis_report(bars=_bars(), strategy=strat, symbol="BTCUSDT",
                                   interval="1h", initial_capital=10_000.0, data_files=[],
                                   source_mode="mock")
    assert report["meta"]["engine"] == "futures-runtime-engine"
    assert report["strategy"]["market"] == "futures"
    assert report["orderLifecycle"], "lifecycle events expected"
    assert report["orderFills"], "order fills expected in the report"
    for f in report["orderFills"]:
        assert f["engineOrderId"] and f["clientOrderId"]


def test_bad_script_is_clean_value_error_not_500():
    bad = normalize_custom_strategy({
        "id": "bad",
        "sourceCode": "import binance\ndef initialize(c):\n pass\ndef handle_data(c, d):\n pass\n",
        "parameters": {},
    })
    with pytest.raises(ValueError):
        build_analysis_report(bars=_bars(), strategy=bad, symbol="BTCUSDT", interval="1h",
                              initial_capital=10_000.0, data_files=[], source_mode="mock")


def test_generate_bundle_accepts_custom_strategy():
    scratch = Path(".tmp") / "tests" / uuid.uuid4().hex
    reports_root = scratch / "reports"
    data_root = scratch / "data"
    bundle = generate_analysis_bundle(
        symbol="BTCUSDT", interval="1h", start_date="2025-01-01", end_date="2025-01-06",
        initial_capital=10_000.0, reports_root=reports_root, data_root=data_root,
        use_binance_data=False,
        custom_strategies=[{"id": "my-script", "sourceCode": _SRC, "parameters": {}}],
    )
    assert len(bundle["created"]) == 1
    assert bundle["created"][0]["strategyId"] == "my-script"
    assert list(reports_root.glob("*.json")), "a report file should be written"

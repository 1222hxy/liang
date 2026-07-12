from __future__ import annotations

import math
import pytest

from liang.marketdata.l1.aggregator import BucketAggregator


def _quote(
    aggregator: BucketAggregator,
    event_ms: int,
    bid: float,
    ask: float,
    *,
    bid_qty: float = 1.0,
    ask_qty: float = 2.0,
    update_id: int | None = None,
) -> None:
    aggregator.on_book_ticker(
        "BTCUSDT", event_ms, bid, bid_qty, ask, ask_qty, update_id or event_ms
    )


def test_first_quote_only_covers_time_after_it_arrives() -> None:
    aggregator = BucketAggregator(grace_ms=0)
    _quote(aggregator, 4_000, 99.0, 101.0)

    rows = aggregator.advance("BTCUSDT", 10_000)

    assert len(rows) == 1
    assert rows[0]["bboCoverage"] == pytest.approx(0.6)
    assert rows[0]["midOpen"] == 100.0
    assert rows[0]["quoteUpdates"] == 1


def test_quote_weights_use_elapsed_time_and_include_updates_in_extrema() -> None:
    aggregator = BucketAggregator(grace_ms=0)
    _quote(aggregator, 0, 99.0, 101.0, bid_qty=1.0, ask_qty=3.0, update_id=1)
    _quote(aggregator, 2_000, 98.0, 102.0, bid_qty=5.0, ask_qty=7.0, update_id=2)
    _quote(aggregator, 7_000, 99.5, 100.5, bid_qty=2.0, ask_qty=4.0, update_id=3)

    row = aggregator.advance("BTCUSDT", 10_000)[0]

    assert row["spreadTwBps"] == pytest.approx((200 * 2 + 400 * 5 + 100 * 3) / 10)
    assert row["bidQtyTw"] == pytest.approx((1 * 2 + 5 * 5 + 2 * 3) / 10)
    assert row["askQtyTw"] == pytest.approx((3 * 2 + 7 * 5 + 4 * 3) / 10)
    assert row["spreadMinBps"] == pytest.approx(100.0)
    assert row["spreadMaxBps"] == pytest.approx(400.0)


def test_quote_state_carries_across_three_full_buckets() -> None:
    aggregator = BucketAggregator(grace_ms=0)
    _quote(aggregator, 0, 99.0, 101.0, update_id=1)

    rows = aggregator.advance("BTCUSDT", 30_000)

    assert [row["time"] for row in rows] == [0, 10, 20]
    assert [row["quoteUpdates"] for row in rows] == [1, 0, 0]
    assert all(row["bboCoverage"] == 1.0 for row in rows)
    assert all(row["midOpen"] == 100.0 for row in rows)


def test_boundary_seed_is_included_in_mid_and_spread_extrema() -> None:
    aggregator = BucketAggregator(grace_ms=0)
    _quote(aggregator, 9_000, 98.0, 102.0, update_id=1)
    _quote(aggregator, 12_000, 99.5, 100.5, update_id=2)

    rows = aggregator.advance("BTCUSDT", 20_000)
    second = rows[1]
    assert second["midOpen"] == 100.0
    assert second["spreadMinBps"] == pytest.approx(100.0)
    assert second["spreadMaxBps"] == pytest.approx(400.0)


def test_trades_marks_deduplication_and_null_quote_fields() -> None:
    aggregator = BucketAggregator(grace_ms=0)
    aggregator.on_trade("BTCUSDT", 1_000, 100.0, 2.0, False, 10)
    aggregator.on_trade("BTCUSDT", 2_000, 110.0, 1.0, True, 11)
    aggregator.on_trade("BTCUSDT", 3_000, 999.0, 9.0, False, 11)
    aggregator.on_mark_price("BTCUSDT", 2_500, 101.0)
    aggregator.on_mark_price("BTCUSDT", 2_000, 99.0)

    row = aggregator.advance("BTCUSDT", 10_000)[0]
    assert row["trades"] == 2
    assert row["volume"] == 3.0
    assert row["quoteVolume"] == 310.0
    assert row["takerBuyVolume"] == 2.0
    assert row["vwap"] == pytest.approx(310 / 3)
    assert row["markPriceClose"] == 101.0
    assert row["midOpen"] is None
    assert row["spreadTwBps"] is None


def test_no_trade_has_null_vwap_and_update_ids_are_deduplicated() -> None:
    aggregator = BucketAggregator(grace_ms=0)
    _quote(aggregator, 0, 99.0, 101.0, update_id=5)
    _quote(aggregator, 1_000, 90.0, 110.0, update_id=5)

    row = aggregator.advance("BTCUSDT", 10_000)[0]
    assert row["quoteUpdates"] == 1
    assert row["vwap"] is None


def test_closed_bucket_events_are_counted_as_late() -> None:
    aggregator = BucketAggregator(grace_ms=5_000)
    aggregator.on_trade("BTCUSDT", 1_000, 100.0, 1.0, False, 1)
    aggregator.advance("BTCUSDT", 15_000)
    aggregator.on_trade("BTCUSDT", 9_000, 100.0, 1.0, False, 2)

    assert aggregator.late_event_count == 1


def test_drain_truncates_coverage_at_last_event_and_clears_open_buckets() -> None:
    aggregator = BucketAggregator()
    _quote(aggregator, 1_000, 99.0, 101.0, update_id=1)
    aggregator.on_mark_price("BTCUSDT", 6_000, 100.0)

    row = aggregator.drain("BTCUSDT")[0]

    assert row["bboCoverage"] == pytest.approx(0.5)
    assert aggregator.open_bucket_count == 0


def test_heartbeat_does_not_advance_open_quote_cursor_past_exchange_events() -> None:
    aggregator = BucketAggregator()
    _quote(aggregator, 1_000, 99.0, 101.0, update_id=1)

    assert aggregator.advance("BTCUSDT", 2_500, observed_only=True) == []
    _quote(aggregator, 2_400, 100.0, 102.0, update_id=2)

    assert aggregator.late_event_count == 0
    row = aggregator.drain("BTCUSDT")[0]
    assert row["quoteUpdates"] == 2


def test_drain_after_heartbeat_still_truncates_at_last_exchange_event() -> None:
    aggregator = BucketAggregator()
    _quote(aggregator, 1_000, 99.0, 101.0, update_id=1)

    aggregator.advance("BTCUSDT", 8_000, observed_only=True)

    assert aggregator.drain("BTCUSDT") == []


def test_checkpoint_allows_same_bucket_reconnect_to_extend_cumulative_snapshot() -> None:
    aggregator = BucketAggregator()
    aggregator.on_trade("BTCUSDT", 1_000, 100.0, 1.0, False, 1)

    first = aggregator.checkpoint("BTCUSDT")
    aggregator.on_trade("BTCUSDT", 6_000, 101.0, 2.0, False, 2)
    second = aggregator.checkpoint("BTCUSDT")

    assert first[0]["trades"] == 1
    assert second[0]["trades"] == 2
    assert second[0]["volume"] == 3.0
    assert aggregator.late_event_count == 0


def test_restore_continues_a_partial_bucket_without_carrying_stale_quotes() -> None:
    first = BucketAggregator()
    first.on_trade("BTCUSDT", 1_000, 100.0, 1.0, False, 1)
    snapshot = first.checkpoint("BTCUSDT")[0]
    restored = BucketAggregator()
    restored.restore("BTCUSDT", snapshot)

    restored.on_trade("BTCUSDT", 6_000, 101.0, 2.0, False, 2)
    row = restored.checkpoint("BTCUSDT")[0]

    assert row["trades"] == 2
    assert row["volume"] == 3.0
    assert row["bboCoverage"] == 0.0


@pytest.mark.parametrize("invalid", [math.nan, math.inf, -math.inf])
def test_non_finite_market_values_are_rejected(invalid: float) -> None:
    aggregator = BucketAggregator()
    with pytest.raises(ValueError, match="BBO"):
        _quote(aggregator, 1_000, invalid, 101.0, update_id=1)
    with pytest.raises(ValueError, match="finite and positive"):
        aggregator.on_trade("BTCUSDT", 1_000, 100.0, invalid, False, 1)
    with pytest.raises(ValueError, match="finite and positive"):
        aggregator.on_mark_price("BTCUSDT", 1_000, invalid)


def test_zero_quantity_trade_is_rejected() -> None:
    with pytest.raises(ValueError, match="finite and positive"):
        BucketAggregator().on_trade("BTCUSDT", 1_000, 100.0, 0.0, False, 1)

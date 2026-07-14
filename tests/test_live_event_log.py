from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from liang.backtest.engine.runtime.live.event_log import (
    LiveEventLog,
    LiveEventLogError,
    _record_hash,
)


def test_live_event_log_reopens_and_verifies_checkpoint_watermark(tmp_path):
    path = tmp_path / "events.jsonl"
    log = LiveEventLog(path, session_id="demo-session", fsync=False)
    first = log.append(
        "system.started",
        {"environment": "demo"},
        event_time_ns=10,
    )
    first_watermark = log.watermark()
    second = log.append(
        "venue.reconciled",
        {"orders": 2},
        event_time_ns=20,
        source_sequence=7,
    )

    restored = LiveEventLog(path, fsync=False)
    restored.verify_watermark(first_watermark)

    assert restored.session_id == "demo-session"
    assert restored.sequence == 2
    assert restored.last_hash == second["recordHash"]
    assert second["previousHash"] == first["recordHash"]
    assert [item["eventType"] for item in restored.records()] == [
        "system.started",
        "venue.reconciled",
    ]


def test_live_event_log_rejects_tampering_and_partial_records(tmp_path):
    path = tmp_path / "events.jsonl"
    log = LiveEventLog(path, session_id="demo-session", fsync=False)
    log.append("system.started", {"ready": True}, event_time_ns=10)

    record = json.loads(path.read_text(encoding="utf-8"))
    record["payload"]["ready"] = False
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(LiveEventLogError, match="record hash differs"):
        LiveEventLog(path, fsync=False)

    path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(LiveEventLogError, match="partial record"):
        LiveEventLog(path, fsync=False)


def test_live_event_log_serializes_concurrent_appends(tmp_path):
    log = LiveEventLog(
        tmp_path / "events.jsonl",
        session_id="concurrent-session",
        fsync=False,
    )

    with ThreadPoolExecutor(max_workers=8) as executor:
        records = list(
            executor.map(
                lambda index: log.append(
                    "test.event",
                    {"index": index},
                    event_time_ns=index,
                ),
                range(32),
            )
        )

    reopened = LiveEventLog(log.path, fsync=False)
    assert sorted(item["sequence"] for item in records) == list(range(1, 33))
    assert reopened.sequence == 32
    assert reopened.last_hash == log.last_hash


def test_live_event_log_rejects_non_json_payload(tmp_path):
    log = LiveEventLog(tmp_path / "events.jsonl", fsync=False)

    with pytest.raises(ValueError, match="strict JSON"):
        log.append("bad.event", {"value": float("nan")})


def test_live_event_log_rejects_duplicate_fields_and_boolean_schema(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text(
        '{"schemaVersion":1,"schemaVersion":1}\n',
        encoding="utf-8",
    )
    with pytest.raises(LiveEventLogError, match="duplicate live event log field"):
        LiveEventLog(path, fsync=False)

    path.unlink()
    log = LiveEventLog(path, session_id="demo-session", fsync=False)
    record = log.append("system.started", {"ready": True}, event_time_ns=10)
    record["schemaVersion"] = True
    record["recordHash"] = _record_hash(record)
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(LiveEventLogError, match="unsupported live event log schema"):
        LiveEventLog(path, fsync=False)

    watermark = log.watermark()
    watermark["schemaVersion"] = True
    with pytest.raises(
        LiveEventLogError,
        match="unsupported live event log watermark version",
    ):
        log.verify_watermark(watermark)

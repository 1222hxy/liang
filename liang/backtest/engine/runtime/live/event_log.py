"""Durable, hash-chained event log for demo/live runtime evidence."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import os
from pathlib import Path
from threading import RLock
import time
from typing import Any
from uuid import uuid4

from ..checkpoint import json_clone


LIVE_EVENT_LOG_SCHEMA_VERSION = 1
_ZERO_HASH = "0" * 64
_RECORD_KEYS = {
    "schemaVersion",
    "sessionId",
    "sequence",
    "eventTimeNs",
    "localReceiveTimeNs",
    "sourceSequence",
    "eventType",
    "payload",
    "previousHash",
    "recordHash",
}


class LiveEventLogError(RuntimeError):
    """Raised when durable live evidence cannot be written or verified."""


class LiveEventLog:
    """Append strict JSON records with a durable SHA-256 hash chain."""

    def __init__(
        self,
        path: str | Path,
        *,
        session_id: str | None = None,
        fsync: bool = True,
    ) -> None:
        self.path = Path(path)
        self._fsync = bool(fsync)
        self._lock = RLock()
        self._records: list[dict[str, Any]] = []
        self._hash_by_sequence: dict[int, str] = {0: _ZERO_HASH}
        self._session_id = _validate_session_id(session_id) if session_id else ""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists():
                self._load_existing()
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            if isinstance(exc, LiveEventLogError):
                raise
            raise LiveEventLogError(f"cannot open live event log: {exc}") from exc
        if not self._session_id:
            self._session_id = uuid4().hex

    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def sequence(self) -> int:
        return len(self._records)

    @property
    def last_hash(self) -> str:
        return self._hash_by_sequence[self.sequence]

    def append(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        event_time_ns: int | None = None,
        source_sequence: int | None = None,
    ) -> dict[str, Any]:
        event_name = str(event_type).strip()
        if not event_name:
            raise ValueError("event_type must be a non-empty string")
        if not isinstance(payload, Mapping):
            raise ValueError("event payload must be an object")
        event_ns = time.time_ns() if event_time_ns is None else event_time_ns
        if type(event_ns) is not int or event_ns < 0:
            raise ValueError("event_time_ns must be a non-negative integer")
        if source_sequence is not None and (
            type(source_sequence) is not int or source_sequence < 0
        ):
            raise ValueError("source_sequence must be a non-negative integer")
        normalized_payload = json_clone(
            dict(payload),
            label="live event payload",
        )

        with self._lock:
            sequence = self.sequence + 1
            record = {
                "schemaVersion": LIVE_EVENT_LOG_SCHEMA_VERSION,
                "sessionId": self.session_id,
                "sequence": sequence,
                "eventTimeNs": event_ns,
                "localReceiveTimeNs": time.time_ns(),
                "sourceSequence": source_sequence,
                "eventType": event_name,
                "payload": normalized_payload,
                "previousHash": self.last_hash,
            }
            record["recordHash"] = _record_hash(record)
            encoded = _canonical_json(record) + "\n"
            try:
                with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(encoded)
                    handle.flush()
                    if self._fsync:
                        os.fsync(handle.fileno())
            except OSError as exc:
                raise LiveEventLogError(
                    f"cannot append live event log record {sequence}: {exc}"
                ) from exc
            self._records.append(record)
            self._hash_by_sequence[sequence] = record["recordHash"]
            return json_clone(record, label="live event log record")

    def watermark(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schemaVersion": LIVE_EVENT_LOG_SCHEMA_VERSION,
                "sessionId": self.session_id,
                "sequence": self.sequence,
                "lastHash": self.last_hash,
            }

    def verify_watermark(self, value: Mapping[str, Any]) -> None:
        if not isinstance(value, Mapping):
            raise LiveEventLogError("live event log watermark must be an object")
        expected_keys = {"schemaVersion", "sessionId", "sequence", "lastHash"}
        if set(value) != expected_keys:
            raise LiveEventLogError("live event log watermark fields differ")
        if (
            type(value["schemaVersion"]) is not int
            or value["schemaVersion"] != LIVE_EVENT_LOG_SCHEMA_VERSION
        ):
            raise LiveEventLogError("unsupported live event log watermark version")
        if value["sessionId"] != self.session_id:
            raise LiveEventLogError("live event log session differs from checkpoint")
        sequence = value["sequence"]
        if type(sequence) is not int or sequence < 0 or sequence > self.sequence:
            raise LiveEventLogError("live event log sequence is unavailable")
        if value["lastHash"] != self._hash_by_sequence[sequence]:
            raise LiveEventLogError("live event log checkpoint hash differs")

    def records(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(
                json_clone(item, label="live event log record")
                for item in self._records
            )

    def _load_existing(self) -> None:
        raw = self.path.read_bytes()
        if not raw:
            return
        if not raw.endswith(b"\n"):
            raise LiveEventLogError("live event log ends with a partial record")
        previous_hash = _ZERO_HASH
        expected_session = self._session_id
        for expected_sequence, line in enumerate(raw.splitlines(), start=1):
            if not line:
                raise LiveEventLogError("live event log contains an empty record")
            record = _loads_strict(line.decode("utf-8"))
            _validate_record(
                record,
                sequence=expected_sequence,
                previous_hash=previous_hash,
            )
            if not expected_session:
                expected_session = record["sessionId"]
            if record["sessionId"] != expected_session:
                raise LiveEventLogError("live event log mixes session identifiers")
            self._records.append(record)
            previous_hash = record["recordHash"]
            self._hash_by_sequence[expected_sequence] = previous_hash
        self._session_id = expected_session


def _validate_record(
    record: Any,
    *,
    sequence: int,
    previous_hash: str,
) -> None:
    if not isinstance(record, dict) or set(record) != _RECORD_KEYS:
        raise LiveEventLogError("live event log record fields differ")
    if (
        type(record["schemaVersion"]) is not int
        or record["schemaVersion"] != LIVE_EVENT_LOG_SCHEMA_VERSION
    ):
        raise LiveEventLogError("unsupported live event log schema")
    _validate_session_id(record["sessionId"])
    if type(record["sequence"]) is not int or record["sequence"] != sequence:
        raise LiveEventLogError("live event log sequence is not contiguous")
    for key in ("eventTimeNs", "localReceiveTimeNs"):
        if type(record[key]) is not int or record[key] < 0:
            raise LiveEventLogError(f"live event log {key} is invalid")
    source_sequence = record["sourceSequence"]
    if source_sequence is not None and (
        type(source_sequence) is not int or source_sequence < 0
    ):
        raise LiveEventLogError("live event log sourceSequence is invalid")
    if type(record["eventType"]) is not str or not record["eventType"].strip():
        raise LiveEventLogError("live event log eventType is invalid")
    if not isinstance(record["payload"], dict):
        raise LiveEventLogError("live event log payload must be an object")
    if record["previousHash"] != previous_hash:
        raise LiveEventLogError("live event log hash chain is broken")
    if record["recordHash"] != _record_hash(record):
        raise LiveEventLogError("live event log record hash differs")


def _validate_session_id(value: Any) -> str:
    if type(value) is not str or not value.strip() or value != value.strip():
        raise LiveEventLogError("live event log session id is invalid")
    return value


def _record_hash(record: Mapping[str, Any]) -> str:
    payload = {key: value for key, value in record.items() if key != "recordHash"}
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise LiveEventLogError(f"live event log value is not strict JSON: {exc}") from exc


def _loads_strict(value: str) -> Any:
    try:
        return json.loads(
            value,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except (json.JSONDecodeError, LiveEventLogError) as exc:
        if isinstance(exc, LiveEventLogError):
            raise
        raise LiveEventLogError(f"invalid live event log JSON: {exc}") from exc


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise LiveEventLogError(f"duplicate live event log field: {key}")
        value[key] = item
    return value


def _reject_non_finite(value: str) -> None:
    raise LiveEventLogError(f"non-finite live event log value: {value}")


__all__ = [
    "LIVE_EVENT_LOG_SCHEMA_VERSION",
    "LiveEventLog",
    "LiveEventLogError",
]

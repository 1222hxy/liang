"""Atomic Parquet partitions, manifests, validation, and L1 event loading."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
from typing import Any

from liang.backtest.engine.runtime.liquidity.events import (
    BarClose,
    BboUpdate,
    MarkPriceUpdate,
    TradeTick,
)


SCHEMA_VERSION = "l1-v1"
PARQUET_PROTOCOL_VERSION = "liang-l1-parquet-v1"
HEARTBEAT_GAP_NS = 5_000_000_000

EVENT_COLUMNS = (
    "schema_version",
    "venue",
    "market",
    "symbol",
    "event_type",
    "event_id",
    "session_id",
    "segment_id",
    "source",
    "exchange_ts_ns",
    "local_receive_ts_ns",
    "receive_seq",
    "sequence_first",
    "sequence_last",
    "sequence_previous",
    "bid_price_ticks",
    "bid_quantity_lots",
    "ask_price_ticks",
    "ask_quantity_lots",
    "trade_id",
    "trade_price_ticks",
    "trade_quantity_lots",
    "aggressor_side",
    "mark_price_ticks",
    "interval",
    "bar_open_ticks",
    "bar_high_ticks",
    "bar_low_ticks",
    "bar_close_ticks",
    "bar_volume_lots",
    "clock_offset_ns",
    "clock_rtt_ns",
    "quality",
    "message",
    "payload_json",
    "rule_version",
)


class L1DatasetError(RuntimeError):
    pass


class ParquetHelperError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class EventSchema:
    version: str = SCHEMA_VERSION
    names: tuple[str, ...] = EVENT_COLUMNS


def event_schema() -> EventSchema:
    return EventSchema()


class _ParquetBridge:
    def __init__(self, executable: str | Path | None = None) -> None:
        self.executable = _resolve_helper(str(executable) if executable else None)

    def write(
        self,
        path: Path,
        rows: list[dict[str, Any]],
        *,
        compression: str,
    ) -> dict[str, Any]:
        payload = "".join(
            json.dumps(row, separators=(",", ":"), ensure_ascii=True) + "\n"
            for row in rows
        )
        output = self._run(
            ["write", "--output", str(path), "--compression", compression],
            payload,
        )
        return self._decode_stats(output)

    def read(self, paths: list[Path]) -> list[dict[str, Any]]:
        if not paths:
            return []
        output = self._run(
            ["read"],
            json.dumps([str(path) for path in paths], ensure_ascii=True),
        )
        try:
            return [json.loads(line) for line in output.splitlines() if line.strip()]
        except json.JSONDecodeError as exc:
            raise ParquetHelperError("Parquet helper returned invalid row data") from exc

    def compact(
        self,
        output_path: Path,
        paths: list[Path],
        *,
        compression: str,
    ) -> dict[str, Any]:
        output = self._run(
            ["compact", "--output", str(output_path), "--compression", compression],
            json.dumps([str(path) for path in paths], ensure_ascii=True),
        )
        return self._decode_stats(output)

    def _run(self, arguments: list[str], payload: str) -> str:
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            result = subprocess.run(
                [str(self.executable), *arguments],
                input=payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="strict",
                timeout=300,
                check=False,
                creationflags=creationflags,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ParquetHelperError(f"Could not run Parquet helper: {exc}") from exc
        if result.returncode != 0:
            detail = result.stderr.strip() or f"exit code {result.returncode}"
            raise ParquetHelperError(f"Parquet helper failed: {detail}")
        return result.stdout

    @staticmethod
    def _decode_stats(output: str) -> dict[str, Any]:
        try:
            stats = json.loads(output)
        except json.JSONDecodeError as exc:
            raise ParquetHelperError("Parquet helper returned invalid statistics") from exc
        if (
            stats.get("protocol") != PARQUET_PROTOCOL_VERSION
            or stats.get("schemaVersion") != SCHEMA_VERSION
        ):
            raise ParquetHelperError("Parquet helper protocol or schema version mismatch")
        return stats


@lru_cache(maxsize=8)
def _resolve_helper(explicit: str | None = None) -> Path:
    names = ["l1-parquet.exe", "l1-parquet"] if sys.platform == "win32" else ["l1-parquet", "l1-parquet.exe"]
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    configured = os.environ.get("LIANG_L1_PARQUET_HELPER")
    if configured:
        candidates.append(Path(configured))
    project_root = Path(__file__).resolve().parents[3]
    candidates.extend(project_root / "bin" / name for name in names)
    candidates.extend(Path(sys.executable).resolve().parent / name for name in names)
    for name in names:
        located = shutil.which(name)
        if located:
            candidates.append(Path(located))
    for candidate in candidates:
        path = candidate.expanduser().resolve()
        if path.is_file():
            return path
    raise ParquetHelperError(
        "L1 Parquet helper was not found. Run .\\build_l1_parquet_helper.ps1 "
        "or set LIANG_L1_PARQUET_HELPER to the l1-parquet executable."
    )


@dataclass(slots=True)
class _Buffer:
    rows: list[dict[str, Any]] = field(default_factory=list)
    first_receive_ns: int = 0


class ParquetEventWriter:
    """Deprecated tick writer retained for historical L1 compatibility."""
    def __init__(
        self,
        root: Path,
        *,
        flush_seconds: int = 60,
        compression: str = "zstd",
        helper_path: str | Path | None = None,
    ) -> None:
        self.root = Path(root)
        self.flush_seconds = max(1, int(flush_seconds))
        self.compression = compression
        self._bridge = _ParquetBridge(helper_path)
        self._buffers: dict[tuple[str, str, str, str], _Buffer] = {}
        self._rules: dict[str, dict[str, Any]] = {}

    def set_rules(self, symbol: str, rules: dict[str, Any]) -> None:
        self._rules[symbol.upper()] = dict(rules)

    def write(self, row: dict[str, Any]) -> None:
        normalized = {name: row.get(name) for name in event_schema().names}
        normalized["schema_version"] = SCHEMA_VERSION
        normalized["venue"] = normalized["venue"] or "binance"
        normalized["market"] = normalized["market"] or "usdm_futures"
        normalized["symbol"] = str(normalized["symbol"]).upper()
        receive_ns = int(normalized["local_receive_ts_ns"])
        dt = datetime.fromtimestamp(receive_ns / 1_000_000_000, timezone.utc)
        key = (
            normalized["symbol"],
            str(normalized["event_type"]),
            dt.strftime("%Y-%m-%d"),
            dt.strftime("%H"),
        )
        expiration_ns = self.flush_seconds * 1_000_000_000
        for buffered_key, pending in list(self._buffers.items()):
            if receive_ns - pending.first_receive_ns >= expiration_ns:
                self._flush_key(buffered_key)
        buffer = self._buffers.setdefault(key, _Buffer(first_receive_ns=receive_ns))
        buffer.rows.append(normalized)
        if receive_ns - buffer.first_receive_ns >= expiration_ns:
            self._flush_key(key)

    def flush(self) -> list[Path]:
        paths: list[Path] = []
        for key in list(self._buffers):
            path = self._flush_key(key)
            if path is not None:
                paths.append(path)
        return paths

    def close(self) -> list[Path]:
        return self.flush()

    def compact_closed(self, *, before_ns: int | None = None, limit: int = 24) -> list[Path]:
        return compact_closed_partitions(
            self.root,
            before_ns=before_ns,
            limit=limit,
            helper_path=self._bridge.executable,
        )

    def _flush_key(self, key: tuple[str, str, str, str]) -> Path | None:
        buffer = self._buffers.get(key)
        if buffer is None or not buffer.rows:
            return None
        symbol, event_type, day, hour = key
        directory = (
            self.root
            / "venue=binance"
            / "market=usdm_futures"
            / f"symbol={symbol}"
            / f"date={day}"
            / f"hour={hour}"
            / f"event_type={event_type}"
        )
        directory.mkdir(parents=True, exist_ok=True)
        first_seq = int(buffer.rows[0]["receive_seq"])
        last_seq = int(buffer.rows[-1]["receive_seq"])
        filename = f"part-{first_seq:020d}-{last_seq:020d}-{uuid.uuid4().hex[:8]}.parquet"
        target = directory / filename
        temp = directory / f".{filename}.tmp"
        try:
            self._bridge.write(temp, buffer.rows, compression=self.compression)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        digest = _sha256(target)
        self._update_manifest(
            directory.parent,
            target,
            digest=digest,
            rows=len(buffer.rows),
            first_receive_ns=int(buffer.rows[0]["local_receive_ts_ns"]),
            last_receive_ns=int(buffer.rows[-1]["local_receive_ts_ns"]),
            first_seq=first_seq,
            last_seq=last_seq,
            symbol=symbol,
            event_type=event_type,
        )
        self._buffers.pop(key, None)
        return target

    def _update_manifest(
        self,
        hour_directory: Path,
        path: Path,
        **entry: Any,
    ) -> None:
        manifest_path = hour_directory / "_manifest.json"
        manifest = _read_json(manifest_path, default={})
        manifest.setdefault("schemaVersion", SCHEMA_VERSION)
        manifest.setdefault("venue", "binance")
        manifest.setdefault("market", "usdm_futures")
        manifest.setdefault("symbol", entry["symbol"])
        manifest.setdefault("rules", self._rules.get(entry["symbol"], {}))
        manifest.setdefault("parts", [])
        manifest["parts"].append({
            "path": str(path.relative_to(hour_directory)).replace("\\", "/"),
            "eventType": entry["event_type"],
            "sha256": entry["digest"],
            "rows": entry["rows"],
            "firstReceiveNs": entry["first_receive_ns"],
            "lastReceiveNs": entry["last_receive_ns"],
            "firstSequence": entry["first_seq"],
            "lastSequence": entry["last_seq"],
        })
        manifest["rowCount"] = sum(int(item["rows"]) for item in manifest["parts"])
        manifest["firstReceiveNs"] = min(int(item["firstReceiveNs"]) for item in manifest["parts"])
        manifest["lastReceiveNs"] = max(int(item["lastReceiveNs"]) for item in manifest["parts"])
        manifest["status"] = "Incomplete" if _hour_has_gap(hour_directory, self._bridge) else "Ready"
        _atomic_json(manifest_path, manifest)


def compact_partition(
    event_directory: Path,
    *,
    delete_parts: bool = True,
    helper_path: str | Path | None = None,
) -> Path | None:
    event_directory = Path(event_directory)
    sources = sorted(
        path
        for path in event_directory.glob("*.parquet")
        if not path.name.startswith(".")
    )
    if len(sources) <= 1:
        return sources[0] if sources else None
    bridge = _ParquetBridge(helper_path)
    target = event_directory / "hour.parquet"
    temp = event_directory / ".hour.parquet.tmp"
    try:
        stats = bridge.compact(temp, sources, compression="zstd")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)

    hour_directory = event_directory.parent
    manifest_path = hour_directory / "_manifest.json"
    manifest = _read_json(manifest_path, default={})
    event_type = event_directory.name.removeprefix("event_type=")
    source_paths = {
        str(path.relative_to(hour_directory)).replace("\\", "/")
        for path in sources
    }
    retained = [
        entry
        for entry in manifest.get("parts", [])
        if entry.get("path") not in source_paths
    ]
    retained.append({
        "path": str(target.relative_to(hour_directory)).replace("\\", "/"),
        "eventType": event_type,
        "sha256": _sha256(target),
        "rows": int(stats["rows"]),
        "firstReceiveNs": int(stats.get("firstReceiveNs", 0)),
        "lastReceiveNs": int(stats.get("lastReceiveNs", 0)),
        "firstSequence": int(stats.get("firstSequence", 0)),
        "lastSequence": int(stats.get("lastSequence", 0)),
    })
    manifest.setdefault("schemaVersion", SCHEMA_VERSION)
    manifest.setdefault("venue", "binance")
    manifest.setdefault("market", "usdm_futures")
    manifest.setdefault("symbol", _symbol_from_partition(event_directory))
    manifest.setdefault("rules", {})
    manifest["parts"] = retained
    _recompute_manifest(manifest, hour_directory, bridge)
    _atomic_json(manifest_path, manifest)

    if delete_parts:
        for path in sources:
            if path != target:
                path.unlink(missing_ok=True)
    return target


def compact_closed_partitions(
    root: Path,
    *,
    before_ns: int | None = None,
    limit: int = 24,
    helper_path: str | Path | None = None,
) -> list[Path]:
    cutoff_ns = int(before_ns if before_ns is not None else time.time_ns())
    cutoff_hour = datetime.fromtimestamp(cutoff_ns / 1_000_000_000, timezone.utc).strftime(
        "%Y-%m-%d-%H"
    )
    candidates: list[tuple[str, Path]] = []
    for event_directory in Path(root).rglob("event_type=*"):
        if not event_directory.is_dir():
            continue
        hour_directory = event_directory.parent
        date_directory = hour_directory.parent
        if not hour_directory.name.startswith("hour=") or not date_directory.name.startswith("date="):
            continue
        partition_hour = (
            f"{date_directory.name.split('=', 1)[1]}-"
            f"{hour_directory.name.split('=', 1)[1]}"
        )
        files = [path for path in event_directory.glob("*.parquet") if not path.name.startswith(".")]
        if partition_hour < cutoff_hour and len(files) > 1:
            candidates.append((partition_hour, event_directory))
    compacted: list[Path] = []
    for _partition_hour, event_directory in sorted(candidates)[:max(0, int(limit))]:
        path = compact_partition(event_directory, helper_path=helper_path)
        if path is not None:
            compacted.append(path)
    return compacted


def validate_l1_dataset(
    root: Path,
    *,
    symbol: str,
    start_ns: int | None = None,
    end_ns: int | None = None,
    helper_path: str | Path | None = None,
) -> dict[str, Any]:
    bridge = _ParquetBridge(helper_path)
    symbol_root = _symbol_root(root, symbol)
    manifests = sorted(symbol_root.rglob("_manifest.json")) if symbol_root.exists() else []
    errors: list[str] = []
    gaps: list[dict[str, Any]] = []
    rows = 0
    files = 0
    if not manifests:
        errors.append(f"no-data:{symbol_root}")
    for manifest_path in manifests:
        manifest = _read_json(manifest_path, default={})
        for part in manifest.get("parts", []):
            first = int(part.get("firstReceiveNs", 0))
            last = int(part.get("lastReceiveNs", 0))
            if start_ns is not None and last < start_ns:
                continue
            if end_ns is not None and first > end_ns:
                continue
            path = manifest_path.parent / part["path"]
            files += 1
            rows += int(part.get("rows", 0))
            if not path.exists():
                errors.append(f"missing:{path}")
            elif _sha256(path) != part.get("sha256"):
                errors.append(f"checksum:{path}")
        try:
            gaps.extend(_control_gaps(manifest_path.parent, start_ns, end_ns, bridge))
        except ParquetHelperError as exc:
            errors.append(f"parquet-read:{manifest_path.parent}:{exc}")
    gaps.extend(_heartbeat_gaps(manifests, start_ns=start_ns, end_ns=end_ns))
    gaps = _deduplicate_gaps(gaps)
    status = "Error" if errors else ("Incomplete" if gaps else "Ready")
    return {
        "symbol": symbol.upper(),
        "status": status,
        "files": files,
        "rows": rows,
        "gaps": gaps,
        "errors": errors,
        "schemaVersion": SCHEMA_VERSION,
    }


def load_l1_events(
    root: Path,
    *,
    symbol: str,
    start_ns: int | None = None,
    end_ns: int | None = None,
    allow_incomplete_data: bool = False,
    helper_path: str | Path | None = None,
) -> list[Any]:
    bridge = _ParquetBridge(helper_path)
    validation = validate_l1_dataset(
        root,
        symbol=symbol,
        start_ns=start_ns,
        end_ns=end_ns,
        helper_path=bridge.executable,
    )
    if validation["status"] == "Error":
        raise L1DatasetError("L1 dataset failed integrity validation")
    if validation["gaps"] and not allow_incomplete_data:
        raise L1DatasetError("L1 dataset contains collection gaps in the requested range")
    symbol_root = _symbol_root(root, symbol)
    paths = _manifest_event_paths(
        symbol_root,
        start_ns=start_ns,
        end_ns=end_ns,
        event_types={"bbo", "trade", "mark_price", "bar_close"},
    )
    rows = bridge.read(paths)
    events: list[Any] = []
    for row in rows:
        receive_ns = int(row["local_receive_ts_ns"] or 0)
        if start_ns is not None and receive_ns < start_ns:
            continue
        if end_ns is not None and receive_ns > end_ns:
            continue
        event = _row_to_event(row)
        if event is not None:
            events.append(event)
    events.sort(key=lambda event: (event.local_receive_ts_ns, event.receive_seq))
    return _deduplicate_events(events)


def inventory_l1_datasets(
    root: Path,
    *,
    helper_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    base = Path(root) / "venue=binance" / "market=usdm_futures"
    results: list[dict[str, Any]] = []
    if not base.exists():
        return results
    for directory in sorted(base.glob("symbol=*")):
        symbol = directory.name.split("=", 1)[1]
        validation = validate_l1_dataset(root, symbol=symbol, helper_path=helper_path)
        manifests = [_read_json(path, default={}) for path in directory.rglob("_manifest.json")]
        starts = [int(item.get("firstReceiveNs", 0)) for item in manifests if item.get("firstReceiveNs")]
        ends = [int(item.get("lastReceiveNs", 0)) for item in manifests if item.get("lastReceiveNs")]
        rules = next((item.get("rules") for item in manifests if item.get("rules")), {})
        files = [
            path
            for manifest_path in directory.rglob("_manifest.json")
            for entry in _read_json(manifest_path, default={}).get("parts", [])
            if (path := manifest_path.parent / entry.get("path", "")).is_file()
        ]
        version_material = "|".join(
            sorted(_sha256(path) for path in files)
        )
        status = validation["status"]
        results.append({
            **validation,
            "kind": "l1-parquet",
            "name": f"{symbol} observed L1",
            "path": directory.as_posix(),
            "exchange": "Binance",
            "marketType": "USD-M Futures",
            "source": "BBO + trade",
            "interval": "tick",
            "bytes": sum(path.stat().st_size for path in files),
            "modified": max((path.stat().st_mtime for path in files), default=0.0),
            "datasetVersion": hashlib.sha256(version_material.encode("ascii")).hexdigest()[:16],
            "startNs": min(starts) if starts else None,
            "endNs": max(ends) if ends else None,
            "firstTime": min(starts) // 1_000_000_000 if starts else None,
            "lastTime": max(ends) // 1_000_000_000 if ends else None,
            "completeness": 1.0 if status == "Ready" else 0.0,
            "qualityScore": 100.0 if status == "Ready" else (60.0 if status == "Incomplete" else 0.0),
            "gapCount": len(validation["gaps"]),
            "missingBars": len(validation["gaps"]),
            "duplicateBars": 0,
            "ohlcAnomalies": 0,
            "priceAnomalies": 0,
            "volumeAnomalies": 0,
            "rules": rules,
        })
    return results


def _row_to_event(row: dict[str, Any]) -> Any | None:
    common = {
        "event_id": row["event_id"],
        "symbol": row["symbol"],
        "exchange_ts_ns": int(row["exchange_ts_ns"] or 0),
        "local_receive_ts_ns": int(row["local_receive_ts_ns"]),
        "receive_seq": int(row["receive_seq"]),
    }
    kind = row["event_type"]
    if kind == "bbo":
        return BboUpdate(
            **common,
            bid_price_ticks=int(row["bid_price_ticks"]),
            bid_quantity_lots=int(row["bid_quantity_lots"]),
            ask_price_ticks=int(row["ask_price_ticks"]),
            ask_quantity_lots=int(row["ask_quantity_lots"]),
            update_id=int(row["sequence_last"] or 0),
            source=row["source"] or "depth",
        )
    if kind == "trade":
        return TradeTick(
            **common,
            price_ticks=int(row["trade_price_ticks"]),
            quantity_lots=int(row["trade_quantity_lots"]),
            aggressor_side=row["aggressor_side"],
            trade_id=int(row["trade_id"]),
        )
    if kind == "mark_price":
        return MarkPriceUpdate(**common, price_ticks=int(row["mark_price_ticks"]))
    if kind == "bar_close":
        return BarClose(
            **common,
            interval=row["interval"],
            open_ticks=int(row["bar_open_ticks"]),
            high_ticks=int(row["bar_high_ticks"]),
            low_ticks=int(row["bar_low_ticks"]),
            close_ticks=int(row["bar_close_ticks"]),
            volume_lots=int(row["bar_volume_lots"]),
        )
    return None


def _symbol_root(root: Path, symbol: str) -> Path:
    return (
        Path(root)
        / "venue=binance"
        / "market=usdm_futures"
        / f"symbol={symbol.upper()}"
    )


def _control_gaps(
    directory: Path,
    start_ns: int | None,
    end_ns: int | None,
    bridge: _ParquetBridge,
) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    control = directory / "event_type=control"
    paths = sorted(
        path for path in control.glob("*.parquet") if not path.name.startswith(".")
    ) if control.exists() else []
    seen: set[tuple[int, str | None, str | None]] = set()
    for row in bridge.read(paths):
        receive_ns = int(row["local_receive_ts_ns"] or 0)
        if row.get("quality") != "gap":
            continue
        if start_ns is not None and receive_ns < start_ns:
            continue
        if end_ns is not None and receive_ns > end_ns:
            continue
        identity = (receive_ns, row.get("message"), row.get("segment_id"))
        if identity in seen:
            continue
        seen.add(identity)
        gaps.append({
            "receiveNs": receive_ns,
            "message": row.get("message") or "collection gap",
            "segmentId": row.get("segment_id"),
        })
    return gaps


def _hour_has_gap(hour_directory: Path, bridge: _ParquetBridge) -> bool:
    return (
        bool(_control_gaps(hour_directory, None, None, bridge))
        if (hour_directory / "event_type=control").exists()
        else False
    )


def _manifest_event_paths(
    symbol_root: Path,
    *,
    start_ns: int | None,
    end_ns: int | None,
    event_types: set[str],
) -> list[Path]:
    paths: list[Path] = []
    seen: set[Path] = set()
    for manifest_path in sorted(symbol_root.rglob("_manifest.json")):
        manifest = _read_json(manifest_path, default={})
        for entry in manifest.get("parts", []):
            if entry.get("eventType") not in event_types:
                continue
            first = int(entry.get("firstReceiveNs", 0))
            last = int(entry.get("lastReceiveNs", 0))
            if start_ns is not None and last < start_ns:
                continue
            if end_ns is not None and first > end_ns:
                continue
            path = (manifest_path.parent / entry["path"]).resolve()
            if path not in seen:
                seen.add(path)
                paths.append(path)
    return paths


def _heartbeat_gaps(
    manifests: list[Path],
    *,
    start_ns: int | None,
    end_ns: int | None,
) -> list[dict[str, Any]]:
    intervals: list[tuple[int, int]] = []
    for manifest_path in manifests:
        manifest = _read_json(manifest_path, default={})
        for entry in manifest.get("parts", []):
            if entry.get("eventType") != "mark_price":
                continue
            first = int(entry.get("firstReceiveNs", 0))
            last = int(entry.get("lastReceiveNs", 0))
            if first > 0 and last >= first:
                intervals.append((first, last))
    if not intervals:
        return []
    intervals.sort()
    gaps: list[dict[str, Any]] = []
    requested_start = start_ns if start_ns is not None else intervals[0][0]
    requested_end = end_ns if end_ns is not None else intervals[-1][1]
    relevant = [
        (max(first, requested_start), min(last, requested_end))
        for first, last in intervals
        if last >= requested_start and first <= requested_end
    ]
    if not relevant:
        return [{
            "receiveNs": requested_start,
            "endReceiveNs": requested_end,
            "message": "requested range has no mark-price heartbeat coverage",
            "kind": "coverage",
        }]
    if relevant[0][0] - requested_start > HEARTBEAT_GAP_NS:
        gaps.append({
            "receiveNs": requested_start,
            "endReceiveNs": relevant[0][0],
            "message": "requested range starts before collected heartbeat coverage",
            "kind": "coverage_start",
        })
    covered_until = relevant[0][1]
    for first, last in relevant[1:]:
        if first - covered_until > HEARTBEAT_GAP_NS:
            gaps.append({
                "receiveNs": covered_until,
                "endReceiveNs": first,
                "message": "mark-price heartbeat gap exceeds 5 seconds",
                "kind": "heartbeat",
            })
        covered_until = max(covered_until, last)
    if requested_end - covered_until > HEARTBEAT_GAP_NS:
        gaps.append({
            "receiveNs": covered_until,
            "endReceiveNs": requested_end,
            "message": "requested range ends after collected heartbeat coverage",
            "kind": "coverage_end",
        })
    return gaps


def _deduplicate_gaps(gaps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for gap in sorted(gaps, key=lambda item: int(item.get("receiveNs", 0))):
        identity = (
            gap.get("receiveNs"),
            gap.get("endReceiveNs"),
            gap.get("message"),
            gap.get("segmentId"),
            gap.get("kind"),
        )
        if identity not in seen:
            seen.add(identity)
            result.append(gap)
    return result


def _deduplicate_events(events: list[Any]) -> list[Any]:
    result: list[Any] = []
    seen: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    for event in events:
        identity, fingerprint = _event_identity(event)
        previous = seen.get(identity)
        if previous is None:
            seen[identity] = fingerprint
            result.append(event)
            continue
        if previous != fingerprint:
            raise L1DatasetError(f"L1 dataset contains conflicting duplicate {identity}")
    return result


def _event_identity(event: Any) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    if isinstance(event, BboUpdate):
        return (
            (event.symbol, "bbo", event.update_id),
            (
                event.bid_price_ticks,
                event.bid_quantity_lots,
                event.ask_price_ticks,
                event.ask_quantity_lots,
            ),
        )
    if isinstance(event, TradeTick):
        return (
            (event.symbol, "trade", event.trade_id),
            (event.price_ticks, event.quantity_lots, event.aggressor_side.upper()),
        )
    if isinstance(event, BarClose):
        return (
            (event.symbol, "bar_close", event.interval, event.exchange_ts_ns),
            (
                event.open_ticks,
                event.high_ticks,
                event.low_ticks,
                event.close_ticks,
                event.volume_lots,
            ),
        )
    return (
        (event.symbol, event.event_type, event.event_id),
        (event.exchange_ts_ns, event.local_receive_ts_ns, event.receive_seq),
    )


def _recompute_manifest(
    manifest: dict[str, Any],
    hour_directory: Path,
    bridge: _ParquetBridge,
) -> None:
    parts = manifest.get("parts", [])
    manifest["rowCount"] = sum(int(item.get("rows", 0)) for item in parts)
    if parts:
        manifest["firstReceiveNs"] = min(int(item["firstReceiveNs"]) for item in parts)
        manifest["lastReceiveNs"] = max(int(item["lastReceiveNs"]) for item in parts)
    else:
        manifest.pop("firstReceiveNs", None)
        manifest.pop("lastReceiveNs", None)
    manifest["status"] = "Incomplete" if _hour_has_gap(hour_directory, bridge) else "Ready"


def _symbol_from_partition(path: Path) -> str:
    for parent in (path, *path.parents):
        if parent.name.startswith("symbol="):
            return parent.name.split("=", 1)[1]
    return ""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_json(path: Path, *, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temp, path)


__all__ = [
    "EVENT_COLUMNS",
    "L1DatasetError",
    "PARQUET_PROTOCOL_VERSION",
    "ParquetEventWriter",
    "ParquetHelperError",
    "SCHEMA_VERSION",
    "compact_partition",
    "compact_closed_partitions",
    "event_schema",
    "inventory_l1_datasets",
    "load_l1_events",
    "validate_l1_dataset",
]

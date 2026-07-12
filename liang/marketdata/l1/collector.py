"""Long-running L1 collector that writes 10-second feature buckets."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import time
import uuid
from typing import Any

from .aggregator import BucketAggregator, BucketRow
from .binance_usdm import BinanceUsdmL1Adapter
from .feature_store import collector_writer_lock, merge_rows, read_range


_SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,30}$")
_PENDING_ROW_LIMIT = 10_000
_MAX_EVENT_JUMP_MS = 300_000


@dataclass(slots=True)
class CollectorConfig:
    output_root: Path = Path("data/l1")
    symbols: list[str] = field(default_factory=lambda: ["BTCUSDT"])
    interval: str = "1m"
    flush_seconds: int = 1800
    bucket_seconds: int = 10
    grace_ms: int = 5_000
    reconnect_max_seconds: float = 30.0
    proxy_url: str | None = field(
        default_factory=lambda: os.getenv("LIANG_MARKETDATA_PROXY") or None
    )
    watchlist_path: Path | None = None

    def __post_init__(self) -> None:
        self.output_root = Path(self.output_root)
        if self.watchlist_path is None:
            self.watchlist_path = self.output_root / "collector-watchlist.json"
        else:
            self.watchlist_path = Path(self.watchlist_path)
        self.symbols = sorted({_normalize_symbol(item) for item in self.symbols})
        self.flush_seconds = max(60, int(self.flush_seconds))
        self.bucket_seconds = int(self.bucket_seconds)
        if self.bucket_seconds != 10:
            raise ValueError("L1 feature schema requires bucket_seconds=10")
        self.grace_ms = max(0, int(self.grace_ms))
        self.reconnect_max_seconds = max(1.0, float(self.reconnect_max_seconds))


class L1CollectorService:
    def __init__(
        self,
        config: CollectorConfig,
        *,
        adapter: BinanceUsdmL1Adapter | None = None,
        aggregator: BucketAggregator | None = None,
        store_merge: Callable[..., Any] | None = None,
        store_read: Callable[..., list[BucketRow]] | None = None,
    ) -> None:
        self.config = config
        self.adapter = adapter or BinanceUsdmL1Adapter(proxy_url=config.proxy_url)
        self.aggregator = aggregator or BucketAggregator(
            bucket_seconds=config.bucket_seconds, grace_ms=config.grace_ms
        )
        self._store_merge = store_merge or merge_rows
        self._store_read = store_read or read_range
        self._watchlist = set(config.symbols)
        self._watchlist_changed = asyncio.Event()
        self._stop = asyncio.Event()
        self._receive_seq = 0
        self._session_id = uuid.uuid4().hex
        self._segment_id = ""
        self._status = "stopped"
        self._last_error = ""
        self._last_event_ns = 0
        self._reconnects = 0
        self._pending_rows: dict[str, dict[int, BucketRow]] = {}
        self._persisted_rows: dict[str, dict[int, BucketRow]] = {}
        self._writer_error = ""
        self._last_flush_ns = 0
        self._rows_written = 0
        self._next_flush = time.monotonic() + self.config.flush_seconds
        self._flush_lock = asyncio.Lock()
        self._exchange_clocks: dict[str, tuple[int, float]] = {}
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._hydrated_symbols: set[str] = set()
        self._load_watchlist()

    def status(self) -> dict[str, Any]:
        pending = self._pending_count()
        return {
            "status": self._status,
            "sessionId": self._session_id,
            "segmentId": self._segment_id,
            "watchlist": sorted(self._watchlist),
            "receiveSequence": self._receive_seq,
            "lastEventNs": self._last_event_ns,
            "lastError": self._last_error,
            "reconnects": self._reconnects,
            "writerQueueDepth": pending,
            "writerError": self._writer_error,
            "outputRoot": str(self.config.output_root),
            "bufferedBuckets": self.aggregator.open_bucket_count,
            "pendingRows": pending,
            "lastFlushNs": self._last_flush_ns,
            "rowsWritten": self._rows_written,
            "lateEvents": self.aggregator.late_event_count,
            "flushSeconds": self.config.flush_seconds,
            "bucketSeconds": self.config.bucket_seconds,
            "featuresRoot": str(self.config.output_root / "features"),
        }

    async def set_watchlist(self, symbols: list[str]) -> list[str]:
        normalized = {_normalize_symbol(item) for item in symbols}
        if normalized == self._watchlist:
            return sorted(self._watchlist)
        previous = sorted(self._watchlist)
        self._watchlist = normalized
        self._watchlist_changed.set()
        for symbol in previous:
            rows = (
                self.aggregator.checkpoint(symbol)
                if symbol in normalized
                else self.aggregator.drain(symbol)
            )
            self._queue_rows(symbol, rows)
            self._exchange_clocks.pop(symbol, None)
        await self._flush()
        self._persist_watchlist()
        return sorted(self._watchlist)

    async def add_symbol(self, symbol: str) -> list[str]:
        return await self.set_watchlist([*self._watchlist, _normalize_symbol(symbol)])

    async def remove_symbol(self, symbol: str) -> list[str]:
        normalized = _normalize_symbol(symbol)
        return await self.set_watchlist(
            [item for item in self._watchlist if item != normalized]
        )

    async def stop(self) -> None:
        self._stop.set()
        self._watchlist_changed.set()

    async def run(self) -> None:
        with collector_writer_lock(self.config.output_root):
            await self._run_exclusive()

    async def _run_exclusive(self) -> None:
        self._status = "starting"
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        backoff = 1.0
        try:
            while not self._stop.is_set():
                symbols = sorted(self._watchlist)
                if not symbols:
                    self._status = "idle"
                    await self._wait_for_change()
                    continue
                if self._storage_at_capacity():
                    self._status = "storage_blocked"
                    await self._flush()
                    if self._storage_at_capacity():
                        await asyncio.sleep(
                            min(backoff, self.config.reconnect_max_seconds)
                        )
                        backoff = min(
                            backoff * 2, self.config.reconnect_max_seconds
                        )
                        continue
                self._watchlist_changed.clear()
                try:
                    await self._collect_connection(symbols)
                    await self._checkpoint_and_flush(symbols)
                    backoff = 1.0
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - reconnect after any stream failure
                    self._last_error = f"{type(exc).__name__}: {exc}"
                    self._status = "reconnecting"
                    self._reconnects += 1
                    await self._checkpoint_and_flush(symbols)
                    try:
                        await asyncio.wait_for(
                            self._watchlist_changed.wait(),
                            timeout=min(backoff, self.config.reconnect_max_seconds),
                        )
                    except asyncio.TimeoutError:
                        pass
                    backoff = min(backoff * 2, self.config.reconnect_max_seconds)
        finally:
            await self._drain_and_flush()
            task = self._heartbeat_task
            self._heartbeat_task = None
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            self._status = "stopped"

    async def _collect_connection(self, symbols: list[str]) -> None:
        import websockets

        await self._hydrate_current_buckets(symbols)
        self._segment_id = uuid.uuid4().hex
        urls = self.adapter.stream_urls(symbols, self.config.interval)
        self._status = "connecting"
        async with (
            websockets.connect(
                urls["public"],
                ping_interval=20,
                ping_timeout=20,
                proxy=self.config.proxy_url,
                max_queue=100_000,
            ) as public_websocket,
            websockets.connect(
                urls["market"],
                ping_interval=20,
                ping_timeout=20,
                proxy=self.config.proxy_url,
                max_queue=100_000,
            ) as market_websocket,
        ):
            receive_queue: asyncio.Queue[tuple[int, str | bytes | BaseException]] = (
                asyncio.Queue(maxsize=100_000)
            )
            receiver_tasks = [
                asyncio.create_task(_receive_stream(public_websocket, receive_queue)),
                asyncio.create_task(_receive_stream(market_websocket, receive_queue)),
            ]
            try:
                await self._collect_streams(set(symbols), receive_queue)
            finally:
                for task in receiver_tasks:
                    task.cancel()
                await asyncio.gather(*receiver_tasks, return_exceptions=True)

    async def _collect_streams(
        self,
        symbols: set[str],
        receive_queue: asyncio.Queue[tuple[int, str | bytes | BaseException]],
    ) -> None:
        self._last_error = ""
        self._status = "collecting"
        while not self._stop.is_set() and not self._watchlist_changed.is_set():
            if self._storage_at_capacity():
                raise RuntimeError("L1 feature storage backlog reached its hard limit")
            receive_task = asyncio.create_task(receive_queue.get())
            changed_task = asyncio.create_task(self._watchlist_changed.wait())
            stop_task = asyncio.create_task(self._stop.wait())
            done, pending = await asyncio.wait(
                {receive_task, changed_task, stop_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            if changed_task in done and changed_task.result():
                return
            if stop_task in done and stop_task.result():
                return
            receive_ns, raw_or_error = receive_task.result()
            if isinstance(raw_or_error, BaseException):
                raise raw_or_error
            self._last_event_ns = receive_ns
            self._receive_seq += 1
            envelope = json.loads(raw_or_error)
            payload = envelope.get("data", envelope)
            event_type = payload.get("e")
            if event_type == "serverShutdown":
                raise ConnectionError("Binance server shutdown")
            symbol = str(payload.get("s") or "").upper()
            if symbol not in symbols:
                continue
            if event_type == "bookTicker":
                event_ms = _required_event_ms(payload, "E")
            elif event_type == "aggTrade":
                event_ms = _required_event_ms(payload, "T", "E")
            elif event_type == "markPriceUpdate":
                event_ms = _required_event_ms(payload, "E")
            else:
                continue
            self._validate_exchange_clock(symbol, event_ms)
            if event_type == "bookTicker":
                self.aggregator.on_book_ticker(
                    symbol,
                    event_ms,
                    float(payload["b"]),
                    float(payload["B"]),
                    float(payload["a"]),
                    float(payload["A"]),
                    int(payload.get("u", 0)),
                )
            elif event_type == "aggTrade":
                self.aggregator.on_trade(
                    symbol,
                    event_ms,
                    float(payload["p"]),
                    float(payload["q"]),
                    bool(payload.get("m")),
                    int(payload["a"]),
                )
            elif event_type == "markPriceUpdate":
                self.aggregator.on_mark_price(symbol, event_ms, float(payload["p"]))
            self._update_exchange_clock(symbol, event_ms)
            self._queue_rows(
                symbol,
                self.aggregator.advance(symbol, event_ms, observed_only=True),
            )
            if self._pending_count() >= _PENDING_ROW_LIMIT:
                await self._flush()

    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            if self._storage_at_capacity():
                await self._flush()
                continue
            for symbol in sorted(self._exchange_clocks):
                virtual_now = self._virtual_now_ms(symbol)
                if virtual_now is not None:
                    self._queue_rows(
                        symbol,
                        self.aggregator.advance(
                            symbol, virtual_now, observed_only=True
                        ),
                    )
            if (
                time.monotonic() >= self._next_flush
                or self._pending_count() >= _PENDING_ROW_LIMIT
            ):
                await self._flush()

    async def _drain_and_flush(self, symbols: list[str] | None = None) -> None:
        selected = symbols or sorted(
            set(self._exchange_clocks) | set(self._pending_rows) | self._watchlist
        )
        for symbol in selected:
            self._queue_rows(symbol, self.aggregator.drain(symbol))
            self._exchange_clocks.pop(symbol, None)
        await self._flush()

    async def _checkpoint_and_flush(self, symbols: list[str]) -> None:
        for symbol in symbols:
            self._queue_rows(symbol, self.aggregator.checkpoint(symbol))
            self._exchange_clocks.pop(symbol, None)
        await self._flush()

    async def _hydrate_current_buckets(self, symbols: list[str]) -> None:
        current = int(time.time()) // self.config.bucket_seconds * self.config.bucket_seconds
        for symbol in symbols:
            if symbol in self._hydrated_symbols:
                continue
            rows = await asyncio.to_thread(
                self._store_read,
                symbol,
                current,
                current,
                root=self.config.output_root,
                market="usdm_futures",
            )
            persisted = self._persisted_rows.setdefault(symbol, {})
            for row in rows:
                self.aggregator.restore(symbol, row)
                persisted[row["time"]] = row
            self._hydrated_symbols.add(symbol)

    async def _flush(self) -> None:
        async with self._flush_lock:
            if not self._pending_count():
                self._next_flush = time.monotonic() + self.config.flush_seconds
                return
            had_error = False
            for symbol in sorted(list(self._pending_rows)):
                snapshot = self._pending_rows.pop(symbol, {})
                rows = [snapshot[key] for key in sorted(snapshot)]
                if not rows:
                    continue
                try:
                    await asyncio.to_thread(
                        self._store_merge,
                        symbol,
                        rows,
                        root=self.config.output_root,
                        market="usdm_futures",
                    )
                except Exception as exc:  # noqa: BLE001 - retry storage on next flush
                    current = self._pending_rows.setdefault(symbol, {})
                    for row in rows:
                        current.setdefault(row["time"], row)
                    self._writer_error = f"{type(exc).__name__}: {exc}"
                    had_error = True
                else:
                    self._rows_written += len(rows)
                    persisted = self._persisted_rows.setdefault(symbol, {})
                    for row in rows:
                        persisted[row["time"]] = row
            if not had_error:
                self._writer_error = ""
                self._last_flush_ns = time.time_ns()
                self._next_flush = time.monotonic() + self.config.flush_seconds

    def _queue_rows(self, symbol: str, rows: list[BucketRow]) -> None:
        pending = self._pending_rows.setdefault(symbol, {})
        for row in rows:
            if self._persisted_rows.get(symbol, {}).get(row["time"]) != row:
                pending[row["time"]] = row
        if not pending:
            self._pending_rows.pop(symbol, None)

    def _pending_count(self) -> int:
        return sum(len(rows) for rows in self._pending_rows.values())

    def _storage_at_capacity(self) -> bool:
        return bool(self._writer_error) and self._pending_count() >= _PENDING_ROW_LIMIT

    def _update_exchange_clock(self, symbol: str, event_ms: int) -> None:
        current = self._exchange_clocks.get(symbol)
        if current is None or event_ms >= current[0]:
            self._exchange_clocks[symbol] = (event_ms, time.monotonic())

    def _validate_exchange_clock(self, symbol: str, event_ms: int) -> None:
        current = self._exchange_clocks.get(symbol)
        if current is not None and abs(event_ms - current[0]) > _MAX_EVENT_JUMP_MS:
            raise ValueError(
                f"implausible exchange-time jump for {symbol}: "
                f"{current[0]} -> {event_ms}"
            )

    def _virtual_now_ms(self, symbol: str) -> int | None:
        clock = self._exchange_clocks.get(symbol)
        if clock is None:
            return None
        exchange_ms, anchored_at = clock
        return exchange_ms + int((time.monotonic() - anchored_at) * 1000)

    async def _wait_for_change(self) -> None:
        self._watchlist_changed.clear()
        stop_task = asyncio.create_task(self._stop.wait())
        change_task = asyncio.create_task(self._watchlist_changed.wait())
        _done, pending = await asyncio.wait(
            {stop_task, change_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    def _load_watchlist(self) -> None:
        try:
            payload = json.loads(self.config.watchlist_path.read_text(encoding="utf-8"))
            self._watchlist = {
                _normalize_symbol(item) for item in payload.get("symbols", [])
            }
        except (FileNotFoundError, json.JSONDecodeError, ValueError):
            return

    def _persist_watchlist(self) -> None:
        path = self.config.watchlist_path
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.tmp")
        try:
            temp.write_text(
                json.dumps({"symbols": sorted(self._watchlist)}, indent=2) + "\n",
                encoding="utf-8",
            )
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def _normalize_symbol(symbol: str) -> str:
    normalized = str(symbol).strip().upper()
    if not _SYMBOL_RE.fullmatch(normalized):
        raise ValueError(f"Invalid market-data symbol: {symbol!r}")
    return normalized


def _required_event_ms(payload: dict[str, Any], *keys: str) -> int:
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        timestamp = int(value)
        if timestamp > 0:
            return timestamp
    raise ValueError(f"market-data event is missing a positive {'/'.join(keys)} timestamp")


async def _receive_stream(
    websocket: Any,
    queue: asyncio.Queue[tuple[int, str | bytes | BaseException]],
) -> None:
    try:
        while True:
            raw = await websocket.recv()
            await queue.put((time.time_ns(), raw))
    except asyncio.CancelledError:
        raise
    except BaseException as exc:  # noqa: BLE001 - forward connection failure to supervisor
        await queue.put((time.time_ns(), exc))


__all__ = ["CollectorConfig", "L1CollectorService"]

"""Long-running Binance USD-M L1 collector service."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid
from typing import Any

from .binance_usdm import BinanceUsdmL1Adapter, DepthBook
from .storage import ParquetEventWriter


_SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,30}$")


@dataclass(slots=True)
class CollectorConfig:
    output_root: Path = Path("data/l1")
    symbols: list[str] = field(default_factory=lambda: ["BTCUSDT"])
    interval: str = "1m"
    flush_seconds: int = 60
    snapshot_limit: int = 1000
    time_sync_seconds: int = 300
    reconnect_max_seconds: float = 30.0
    writer_queue_size: int = 100_000
    compaction_seconds: int = 300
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
        self.compaction_seconds = max(60, int(self.compaction_seconds))


class L1CollectorService:
    def __init__(
        self,
        config: CollectorConfig,
        *,
        adapter: BinanceUsdmL1Adapter | None = None,
        writer: ParquetEventWriter | None = None,
    ) -> None:
        self.config = config
        self.adapter = adapter or BinanceUsdmL1Adapter(proxy_url=config.proxy_url)
        self.writer = writer or ParquetEventWriter(
            config.output_root,
            flush_seconds=config.flush_seconds,
        )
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
        self._last_trade_id: dict[str, int] = {}
        self._last_bar_close_ms: dict[str, int] = {}
        self._last_depth_update_id: dict[str, int] = {}
        self._last_book_ticker_update_id: dict[str, int] = {}
        self._write_queue: asyncio.Queue[tuple[str, dict[str, Any] | None]] = (
            asyncio.Queue(maxsize=max(1, config.writer_queue_size))
        )
        self._writer_task: asyncio.Task[None] | None = None
        self._bar_poll_task: asyncio.Task[None] | None = None
        self._writer_error: BaseException | None = None
        self._load_watchlist()

    def status(self) -> dict[str, Any]:
        return {
            "status": self._status,
            "sessionId": self._session_id,
            "segmentId": self._segment_id,
            "watchlist": sorted(self._watchlist),
            "receiveSequence": self._receive_seq,
            "lastEventNs": self._last_event_ns,
            "lastError": self._last_error,
            "reconnects": self._reconnects,
            "writerQueueDepth": self._write_queue.qsize(),
            "writerError": str(self._writer_error or ""),
            "outputRoot": str(self.config.output_root),
        }

    async def set_watchlist(self, symbols: list[str]) -> list[str]:
        normalized = {_normalize_symbol(item) for item in symbols}
        if normalized == self._watchlist:
            return sorted(self._watchlist)
        self._watchlist = normalized
        self._persist_watchlist()
        self._watchlist_changed.set()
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
        self._status = "starting"
        self._writer_task = asyncio.create_task(self._writer_loop())
        backoff = 1.0
        try:
            while not self._stop.is_set():
                symbols = sorted(self._watchlist)
                if not symbols:
                    self._status = "idle"
                    await self._wait_for_change()
                    continue
                self._watchlist_changed.clear()
                try:
                    await self._collect_connection(symbols)
                    await self._stop_bar_poll()
                    backoff = 1.0
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - daemon must resynchronize after any stream failure
                    await self._stop_bar_poll()
                    self._last_error = f"{type(exc).__name__}: {exc}"
                    self._status = "reconnecting"
                    self._reconnects += 1
                    self._write_control_all(symbols, "gap", self._last_error)
                    await self._flush_writer()
                    try:
                        await asyncio.wait_for(
                            self._watchlist_changed.wait(),
                            timeout=min(backoff, self.config.reconnect_max_seconds),
                        )
                    except asyncio.TimeoutError:
                        pass
                    backoff = min(backoff * 2, self.config.reconnect_max_seconds)
        finally:
            await self._stop_bar_poll()
            await self._shutdown_writer()
            self._status = "stopped"

    async def _collect_connection(self, symbols: list[str]) -> None:
        import websockets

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
            receive_queue: asyncio.Queue[tuple[int, str | BaseException]] = (
                asyncio.Queue(maxsize=100_000)
            )
            receiver_tasks = [
                asyncio.create_task(_receive_stream(public_websocket, receive_queue)),
                asyncio.create_task(_receive_stream(market_websocket, receive_queue)),
            ]
            try:
                await self._collect_streams(
                    symbols,
                    receive_queue,
                )
            finally:
                for task in receiver_tasks:
                    task.cancel()
                await asyncio.gather(*receiver_tasks, return_exceptions=True)

    async def _collect_streams(
        self,
        symbols: list[str],
        receive_queue: asyncio.Queue[tuple[int, str | BaseException]],
    ) -> None:
        precision_rows = await asyncio.gather(
            *(self.adapter.precision(symbol) for symbol in symbols)
        )
        snapshots = await asyncio.gather(
            *(
                self.adapter.depth_snapshot(symbol, self.config.snapshot_limit)
                for symbol in symbols
            )
        )
        books: dict[str, DepthBook] = {}
        precisions: dict[str, Any] = {}
        rule_versions: dict[str, str] = {}
        for symbol, (precision, rules), snapshot in zip(
            symbols, precision_rows, snapshots
        ):
            rule_version = hashlib.sha256(
                json.dumps(rules, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16]
            rules["ruleVersion"] = rule_version
            self.writer.set_rules(symbol, rules)
            rule_versions[symbol] = rule_version
            precisions[symbol] = precision
            book = DepthBook(symbol, precision)
            book.apply_snapshot(snapshot)
            books[symbol] = book
            self._write_control(
                symbol,
                "snapshot",
                f"lastUpdateId={snapshot['lastUpdateId']}",
                quality="syncing",
                rule_version=rule_version,
            )
        self._last_error = ""
        self._status = "collecting"
        self._bar_poll_task = asyncio.create_task(
            self._bar_poll_loop(symbols, precisions, rule_versions)
        )
        direct_bbo: dict[str, tuple[int, int, int, int]] = {}
        next_time_sync = time.monotonic()
        next_compaction = time.monotonic() + self.config.compaction_seconds
        while not self._stop.is_set() and not self._watchlist_changed.is_set():
            receive_task = asyncio.create_task(receive_queue.get())
            changed_task = asyncio.create_task(self._watchlist_changed.wait())
            done, pending = await asyncio.wait(
                {receive_task, changed_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            if changed_task in done and changed_task.result():
                return
            receive_ns, raw_or_error = receive_task.result()
            if isinstance(raw_or_error, BaseException):
                raise raw_or_error
            raw = raw_or_error
            self._last_event_ns = receive_ns
            self._receive_seq += 1
            envelope = json.loads(raw)
            payload = envelope.get("data", envelope)
            event_type = payload.get("e")
            symbol = str(payload.get("s") or "").upper()
            if event_type == "serverShutdown":
                raise ConnectionError("Binance server shutdown")
            if symbol not in books:
                continue
            exchange_ts_ms = int(payload.get("E") or payload.get("T") or 0)
            if event_type in {"aggTrade", "trade"}:
                exchange_ts_ms = int(payload.get("T") or payload.get("E") or 0)
            elif event_type == "kline" and payload.get("k", {}).get("x"):
                exchange_ts_ms = int(payload["k"].get("T") or payload.get("E") or 0)
            common = self._common(
                symbol,
                event_type=_event_kind(event_type),
                receive_ns=receive_ns,
                exchange_ts_ns=exchange_ts_ms * 1_000_000,
                source="binance_ws",
                rule_version=rule_versions[symbol],
            )
            precision = precisions[symbol]
            if event_type == "depthUpdate":
                bbo = books[symbol].apply_depth(payload)
                update_id = int(payload["u"])
                if bbo is not None and update_id > self._last_depth_update_id.get(
                    symbol, -1
                ):
                    self._last_depth_update_id[symbol] = update_id
                    quality = "unchecked"
                    if symbol in direct_bbo:
                        quality = "match" if direct_bbo[symbol] == bbo else "mismatch"
                    self._write(
                        {
                            **common,
                            "event_type": "bbo",
                            "event_id": f"{self._session_id}:{self._receive_seq}",
                            "source": "depth",
                            "sequence_first": int(payload["U"]),
                            "sequence_last": int(payload["u"]),
                            "sequence_previous": int(payload.get("pu", 0)),
                            "bid_price_ticks": bbo[0],
                            "bid_quantity_lots": bbo[1],
                            "ask_price_ticks": bbo[2],
                            "ask_quantity_lots": bbo[3],
                            "quality": quality,
                        }
                    )
            elif event_type == "bookTicker":
                update_id = int(payload.get("u", 0))
                if update_id <= self._last_book_ticker_update_id.get(symbol, -1):
                    continue
                self._last_book_ticker_update_id[symbol] = update_id
                bbo = (
                    precision.price_to_ticks(payload["b"]),
                    precision.quantity_to_lots(payload["B"]),
                    precision.price_to_ticks(payload["a"]),
                    precision.quantity_to_lots(payload["A"]),
                )
                direct_bbo[symbol] = bbo
                self._write(
                    {
                        **common,
                        "event_type": "book_ticker",
                        "event_id": f"{self._session_id}:{self._receive_seq}",
                        "source": "book_ticker",
                        "sequence_last": update_id,
                        "bid_price_ticks": bbo[0],
                        "bid_quantity_lots": bbo[1],
                        "ask_price_ticks": bbo[2],
                        "ask_quantity_lots": bbo[3],
                        "quality": "diagnostic",
                    }
                )
            elif event_type in {"aggTrade", "trade"}:
                trade_id = int(
                    payload["a"] if event_type == "aggTrade" else payload["t"]
                )
                if trade_id <= self._last_trade_id.get(symbol, -1):
                    continue
                self._last_trade_id[symbol] = trade_id
                self._write(
                    {
                        **common,
                        "event_type": "trade",
                        "event_id": f"{self._session_id}:{self._receive_seq}",
                        "trade_id": trade_id,
                        "trade_price_ticks": precision.price_to_ticks(payload["p"]),
                        "trade_quantity_lots": precision.quantity_to_lots(payload["q"]),
                        "aggressor_side": "SELL" if payload.get("m") else "BUY",
                        "quality": "accepted",
                    }
                )
            elif event_type == "markPriceUpdate":
                self._write(
                    {
                        **common,
                        "event_type": "mark_price",
                        "event_id": f"{self._session_id}:{self._receive_seq}",
                        "mark_price_ticks": precision.price_to_ticks(payload["p"]),
                        "quality": "accepted",
                    }
                )
            elif event_type == "kline" and payload.get("k", {}).get("x"):
                kline = payload["k"]
                close_time = int(kline["T"])
                if close_time <= self._last_bar_close_ms.get(symbol, -1):
                    continue
                self._last_bar_close_ms[symbol] = close_time
                self._write(
                    {
                        **common,
                        "event_type": "bar_close",
                        "event_id": f"{self._session_id}:{self._receive_seq}",
                        "interval": kline["i"],
                        "bar_open_ticks": precision.price_to_ticks(kline["o"]),
                        "bar_high_ticks": precision.price_to_ticks(kline["h"]),
                        "bar_low_ticks": precision.price_to_ticks(kline["l"]),
                        "bar_close_ticks": precision.price_to_ticks(kline["c"]),
                        "bar_volume_lots": precision.quantity_to_lots(kline["v"]),
                        "quality": "accepted",
                    }
                )
            if time.monotonic() >= next_time_sync:
                await self._record_time_sync(symbols, rule_versions)
                next_time_sync = time.monotonic() + self.config.time_sync_seconds
            if time.monotonic() >= next_compaction:
                self._enqueue_maintenance("compact")
                next_compaction = time.monotonic() + self.config.compaction_seconds

    async def _bar_poll_loop(
        self,
        symbols: list[str],
        precisions: dict[str, Any],
        rule_versions: dict[str, str],
    ) -> None:
        while not self._stop.is_set() and not self._watchlist_changed.is_set():
            try:
                await self._record_latest_closed_bars(
                    symbols, precisions, rule_versions
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - WS remains authoritative while REST recovers
                message = f"{type(exc).__name__}: {exc}"
                for symbol in symbols:
                    self._write_control(
                        symbol,
                        "bar_reconcile_warning",
                        message,
                        quality="warning",
                        rule_version=rule_versions[symbol],
                    )
            try:
                await asyncio.wait_for(
                    self._watchlist_changed.wait(),
                    timeout=_next_bar_poll_delay(self.config.interval),
                )
            except asyncio.TimeoutError:
                pass

    async def _record_latest_closed_bars(
        self,
        symbols: list[str],
        precisions: dict[str, Any],
        rule_versions: dict[str, str],
    ) -> None:
        results = await asyncio.gather(
            self.adapter.server_time(),
            *(
                self.adapter.klines(symbol, self.config.interval, limit=2)
                for symbol in symbols
            ),
        )
        server_time_ms = int(results[0])
        for symbol, rows in zip(symbols, results[1:]):
            closed_rows = [
                row for row in rows if len(row) >= 7 and int(row[6]) <= server_time_ms
            ]
            if not closed_rows:
                continue
            row = max(closed_rows, key=lambda item: int(item[6]))
            close_time_ms = int(row[6])
            if close_time_ms <= self._last_bar_close_ms.get(symbol, -1):
                continue
            self._last_bar_close_ms[symbol] = close_time_ms
            self._receive_seq += 1
            receive_ns = time.time_ns()
            precision = precisions[symbol]
            self._write(
                {
                    **self._common(
                        symbol,
                        event_type="bar_close",
                        receive_ns=receive_ns,
                        exchange_ts_ns=close_time_ms * 1_000_000,
                        source="rest_kline",
                        rule_version=rule_versions[symbol],
                    ),
                    "event_id": f"{self._session_id}:{self._receive_seq}",
                    "interval": self.config.interval,
                    "bar_open_ticks": precision.price_to_ticks(row[1]),
                    "bar_high_ticks": precision.price_to_ticks(row[2]),
                    "bar_low_ticks": precision.price_to_ticks(row[3]),
                    "bar_close_ticks": precision.price_to_ticks(row[4]),
                    "bar_volume_lots": precision.quantity_to_lots(row[5]),
                    "quality": "accepted",
                }
            )

    async def _stop_bar_poll(self) -> None:
        task = self._bar_poll_task
        if task is None:
            return
        self._bar_poll_task = None
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def _record_time_sync(
        self,
        symbols: list[str],
        rule_versions: dict[str, str],
    ) -> None:
        started = time.time_ns()
        server_ns = (await self.adapter.server_time()) * 1_000_000
        ended = time.time_ns()
        midpoint = started + (ended - started) // 2
        for symbol in symbols:
            self._receive_seq += 1
            self._write(
                {
                    **self._common(
                        symbol,
                        event_type="control",
                        receive_ns=ended,
                        exchange_ts_ns=server_ns,
                        source="rest_time",
                        rule_version=rule_versions[symbol],
                    ),
                    "event_id": f"{self._session_id}:{self._receive_seq}",
                    "quality": "time_sync",
                    "clock_offset_ns": server_ns - midpoint,
                    "clock_rtt_ns": ended - started,
                    "message": "time synchronization sample",
                }
            )

    async def _wait_for_change(self) -> None:
        self._watchlist_changed.clear()
        stop_task = asyncio.create_task(self._stop.wait())
        change_task = asyncio.create_task(self._watchlist_changed.wait())
        _done, pending = await asyncio.wait(
            {stop_task, change_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()

    def _common(
        self,
        symbol: str,
        *,
        event_type: str,
        receive_ns: int,
        exchange_ts_ns: int,
        source: str,
        rule_version: str,
    ) -> dict[str, Any]:
        return {
            "venue": "binance",
            "market": "usdm_futures",
            "symbol": symbol,
            "event_type": event_type,
            "session_id": self._session_id,
            "segment_id": self._segment_id,
            "source": source,
            "exchange_ts_ns": exchange_ts_ns,
            "local_receive_ts_ns": receive_ns,
            "receive_seq": self._receive_seq,
            "rule_version": rule_version,
        }

    def _write_control_all(
        self, symbols: list[str], quality: str, message: str
    ) -> None:
        for symbol in symbols:
            self._write_control(symbol, quality, message, quality=quality)

    def _write_control(
        self,
        symbol: str,
        kind: str,
        message: str,
        *,
        quality: str,
        rule_version: str = "",
    ) -> None:
        self._receive_seq += 1
        now = time.time_ns()
        self._write(
            {
                **self._common(
                    symbol,
                    event_type="control",
                    receive_ns=now,
                    exchange_ts_ns=0,
                    source="collector",
                    rule_version=rule_version,
                ),
                "event_id": f"{self._session_id}:{self._receive_seq}",
                "quality": quality,
                "message": message,
                "payload_json": json.dumps({"kind": kind}),
            }
        )

    def _write(self, row: dict[str, Any]) -> None:
        if self._writer_task is None:
            self.writer.write(row)
            return
        self._check_writer()
        try:
            self._write_queue.put_nowait(("write", row))
        except asyncio.QueueFull as exc:
            raise RuntimeError(
                "L1 storage queue is full; collection cannot remain lossless"
            ) from exc

    def _enqueue_maintenance(self, command: str) -> None:
        if self._writer_task is None:
            if command == "compact":
                self.writer.compact_closed()
            return
        self._check_writer()
        try:
            self._write_queue.put_nowait((command, None))
        except asyncio.QueueFull:
            return

    async def _flush_writer(self) -> None:
        if self._writer_task is None:
            await asyncio.to_thread(self.writer.flush)
            return
        self._check_writer()
        await self._write_queue.put(("flush", None))
        await self._write_queue.join()
        self._check_writer()

    async def _writer_loop(self) -> None:
        while True:
            command, row = await self._write_queue.get()
            try:
                if command == "write":
                    assert row is not None
                    await asyncio.to_thread(self.writer.write, row)
                elif command == "flush":
                    await asyncio.to_thread(self.writer.flush)
                elif command == "compact":
                    await asyncio.to_thread(self.writer.compact_closed)
                elif command == "close":
                    await asyncio.to_thread(self.writer.close)
                    return
            except BaseException as exc:
                self._writer_error = exc
                raise
            finally:
                self._write_queue.task_done()

    def _check_writer(self) -> None:
        if self._writer_error is not None:
            raise RuntimeError(
                f"L1 storage writer failed: {self._writer_error}"
            ) from self._writer_error
        if self._writer_task is not None and self._writer_task.done():
            error = self._writer_task.exception()
            if error is not None:
                self._writer_error = error
                raise RuntimeError(f"L1 storage writer failed: {error}") from error

    async def _shutdown_writer(self) -> None:
        task = self._writer_task
        if task is None:
            await asyncio.to_thread(self.writer.close)
            return
        if self._writer_error is None and not task.done():
            await self._write_queue.put(("close", None))
            await self._write_queue.join()
            await task
        else:
            if not task.done():
                task.cancel()
            try:
                await task
            except BaseException:
                pass
            try:
                await asyncio.to_thread(self.writer.close)
            except BaseException as exc:
                if self._writer_error is None:
                    self._writer_error = exc
        self._writer_task = None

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
        temp.write_text(
            json.dumps({"symbols": sorted(self._watchlist)}, indent=2),
            encoding="utf-8",
        )
        os.replace(temp, path)


def _normalize_symbol(symbol: str) -> str:
    normalized = str(symbol).strip().upper()
    if not _SYMBOL_RE.fullmatch(normalized):
        raise ValueError(f"Invalid market-data symbol: {symbol!r}")
    return normalized


async def _receive_stream(
    websocket: Any,
    queue: asyncio.Queue[tuple[int, str | BaseException]],
) -> None:
    try:
        while True:
            raw = await websocket.recv()
            await queue.put((time.time_ns(), raw))
    except asyncio.CancelledError:
        raise
    except BaseException as exc:  # noqa: BLE001 - forward connection failure to supervisor
        await queue.put((time.time_ns(), exc))


def _event_kind(event_type: str | None) -> str:
    return {
        "depthUpdate": "bbo",
        "bookTicker": "book_ticker",
        "aggTrade": "trade",
        "trade": "trade",
        "markPriceUpdate": "mark_price",
        "kline": "bar_close",
    }.get(event_type or "", "control")


def _next_bar_poll_delay(interval: str) -> float:
    match = re.fullmatch(r"(\d+)([smhdwM])", interval)
    if match is None:
        period_seconds = 60
    else:
        count = max(1, int(match.group(1)))
        unit = match.group(2)
        multiplier = {
            "s": 1,
            "m": 60,
            "h": 3_600,
            "d": 86_400,
            "w": 604_800,
            "M": 3_600,
        }[unit]
        period_seconds = count * multiplier
    now = time.time()
    next_boundary = (int(now) // period_seconds + 1) * period_seconds
    return max(1.0, next_boundary + 1.0 - now)


__all__ = ["CollectorConfig", "L1CollectorService"]

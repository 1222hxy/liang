"""Local-only control API for the independent L1 collector daemon."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import os
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .collector import CollectorConfig, L1CollectorService


class WatchlistRequest(BaseModel):
    symbols: list[str] = Field(default_factory=list)


def create_collector_app(config: CollectorConfig | None = None) -> FastAPI:
    service = L1CollectorService(config or CollectorConfig())

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(service.run())
        try:
            yield
        finally:
            await service.stop()
            await task

    app = FastAPI(title="Liang L1 Collector", lifespan=lifespan)
    app.state.collector = service

    @app.get("/health")
    async def health() -> dict[str, Any]:
        status = service.status()
        return {"ok": _collector_is_healthy(status), **status}

    @app.get("/status")
    async def status() -> dict[str, Any]:
        return service.status()

    @app.put("/watchlist")
    async def set_watchlist(request: WatchlistRequest) -> dict[str, Any]:
        try:
            symbols = await service.set_watchlist(request.symbols)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"symbols": symbols}

    return app


def _collector_is_healthy(status: dict[str, Any]) -> bool:
    return (
        status.get("status") not in {"stopped", "storage_blocked"}
        and not status.get("writerError")
    )


app = create_collector_app()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Liang L1 collector daemon")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--output-root", default="data/l1")
    parser.add_argument("--symbols", default="BTCUSDT")
    parser.add_argument("--interval", default="1m")
    parser.add_argument("--flush-seconds", type=int, default=1800)
    parser.add_argument("--bucket-seconds", type=int, default=10)
    parser.add_argument("--proxy-url", default=os.getenv("LIANG_MARKETDATA_PROXY"))
    args = parser.parse_args(argv)
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("collector control API must bind to a loopback host")
    config = CollectorConfig(
        output_root=Path(args.output_root),
        symbols=[item for item in args.symbols.split(",") if item.strip()],
        interval=args.interval,
        flush_seconds=args.flush_seconds,
        bucket_seconds=args.bucket_seconds,
        proxy_url=args.proxy_url,
    )
    import uvicorn

    uvicorn.run(create_collector_app(config), host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["app", "create_collector_app", "main"]

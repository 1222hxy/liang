import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from enum import Enum
from typing import Any, Callable

from binance_common.configuration import ConfigurationRestAPI
from binance_common.errors import Error as BinanceSDKError
from binance_sdk_spot import Spot
from binance_sdk_spot.rest_api.models import (
    NewOrderSideEnum,
    NewOrderTimeInForceEnum,
    NewOrderTypeEnum,
    OrderTestSideEnum,
    OrderTestTimeInForceEnum,
    OrderTestTypeEnum,
)
from dotenv import load_dotenv
from pydantic import BaseModel

from .exchange.modes import TradingMode
from .exchange.safety import LiveTradingSafety, reject_backtest_network_mode
from .network import ensure_binance_no_proxy

DEMO_REST_BASE_URL = "https://demo-api.binance.com"
LIVE_REST_BASE_URL = "https://api.binance.com"
SPOT_REST_BASE_URLS = {
    TradingMode.DEMO.value: DEMO_REST_BASE_URL,
    TradingMode.LIVE.value: LIVE_REST_BASE_URL,
}
API_KEY_ENV = "BINANCE_DEMO_API_KEY"
API_SECRET_ENV = "BINANCE_DEMO_API_SECRET"
LIVE_API_KEY_ENV = "BINANCE_LIVE_API_KEY"
LIVE_API_SECRET_ENV = "BINANCE_LIVE_API_SECRET"
SPOT_CREDENTIAL_ENVS = {
    TradingMode.DEMO.value: (API_KEY_ENV, API_SECRET_ENV),
    TradingMode.LIVE.value: (LIVE_API_KEY_ENV, LIVE_API_SECRET_ENV),
}


class ConfigError(RuntimeError):
    pass


def build_client(
    require_credentials: bool,
    *,
    environment: TradingMode | str | None = None,
    safety: LiveTradingSafety | None = None,
) -> Spot:
    load_dotenv()
    ensure_binance_no_proxy()

    mode = TradingMode.parse(environment)
    reject_backtest_network_mode(mode)
    resolved_safety = safety if safety is not None else LiveTradingSafety.from_env()
    resolved_safety.validate_mode(mode)
    api_key_env, api_secret_env = SPOT_CREDENTIAL_ENVS[mode.value]
    api_key = os.getenv(api_key_env)
    api_secret = os.getenv(api_secret_env)

    if require_credentials and (not api_key or not api_secret):
        raise ConfigError(
            f"Missing credentials. Set {api_key_env} and {api_secret_env} in .env "
            "or in your shell environment."
        )

    config = ConfigurationRestAPI(
        api_key=api_key,
        api_secret=api_secret,
        base_path=SPOT_REST_BASE_URLS[mode.value],
        timeout=5000,
    )
    return Spot(config_rest_api=config)


def response_payload(
    response: Any,
    *,
    environment: TradingMode | str | None = None,
) -> dict[str, Any]:
    mode = TradingMode.parse(environment)
    reject_backtest_network_mode(mode)
    data = response.data()
    return {
        "baseUrl": SPOT_REST_BASE_URLS[mode.value],
        "mode": mode.value,
        "status": response.status,
        "data": to_jsonable(data),
        "rateLimits": to_jsonable(response.rate_limits),
    }


def to_jsonable(value: Any) -> Any:
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return to_jsonable(value.to_dict())
    if isinstance(value, BaseModel):
        return to_jsonable(value.model_dump(by_alias=True, exclude_none=True))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, list):
        return [to_jsonable(item) for item in value]
    if isinstance(value, tuple):
        return [to_jsonable(item) for item in value]
    if isinstance(value, set):
        return sorted(to_jsonable(item) for item in value)
    if isinstance(value, dict):
        return {
            key: to_jsonable(item)
            for key, item in value.items()
            if key not in {"additional_properties", "one_of_schemas"}
        }
    if hasattr(value, "__dict__"):
        return to_jsonable(value.__dict__)
    return value


def print_json(payload: Any) -> None:
    print(json.dumps(to_jsonable(payload), indent=2, sort_keys=True))


def cmd_ping(_args: argparse.Namespace) -> None:
    client = build_client(require_credentials=False)
    print_json(response_payload(client.rest_api.time()))


def cmd_ticker(args: argparse.Namespace) -> None:
    client = build_client(require_credentials=False)
    print_json(response_payload(client.rest_api.ticker_price(symbol=args.symbol)))


def cmd_account(args: argparse.Namespace) -> None:
    client = build_client(require_credentials=True)
    print_json(
        response_payload(
            client.rest_api.get_account(omit_zero_balances=args.nonzero_only)
        )
    )


def cmd_balances(args: argparse.Namespace) -> None:
    mode = TradingMode.parse(None)
    if mode is TradingMode.LIVE:
        raise ConfigError(
            "Live CLI opening orders require the canonical runtime Gate; "
            "direct CLI submission is disabled."
        )
    client = build_client(require_credentials=True)
    account = client.rest_api.get_account(omit_zero_balances=args.nonzero_only).data()
    balances = to_jsonable(account).get("balances", [])

    if args.nonzero_only:
        balances = [
            balance
            for balance in balances
            if float(balance.get("free", 0)) != 0 or float(balance.get("locked", 0)) != 0
        ]

    print_json({"baseUrl": SPOT_REST_BASE_URLS[mode.value], "mode": mode.value,
                "balances": balances})


def cmd_open_orders(args: argparse.Namespace) -> None:
    client = build_client(require_credentials=True)
    print_json(
        response_payload(client.rest_api.get_open_orders(symbol=args.symbol))
    )


def cmd_test_order(args: argparse.Namespace) -> None:
    client = build_client(require_credentials=True)
    order_type = OrderTestTypeEnum(args.type)
    side = OrderTestSideEnum(args.side)
    time_in_force = (
        OrderTestTimeInForceEnum(args.time_in_force) if args.time_in_force else None
    )

    print_json(
        response_payload(
            client.rest_api.order_test(
                symbol=args.symbol,
                side=side,
                type=order_type,
                time_in_force=time_in_force,
                quantity=args.quantity,
                quote_order_qty=args.quote_order_qty,
                price=args.price,
                recv_window=args.recv_window,
            )
        )
    )


def cmd_place_order(args: argparse.Namespace) -> None:
    if not args.yes:
        raise ConfigError(
            "Refusing to place an order without --yes. Use test-order first, "
            "then re-run with --yes when the payload is intentional."
        )

    mode = TradingMode.parse(None)
    notional = args.quote_order_qty
    if notional is None and args.quantity is not None and args.price is not None:
        notional = args.quantity * args.price
    LiveTradingSafety.from_env().validate_write(
        mode,
        confirmation=args.live_confirmation,
        order_notional=notional,
    )
    client = build_client(require_credentials=True)
    order_type = NewOrderTypeEnum(args.type)
    side = NewOrderSideEnum(args.side)
    time_in_force = (
        NewOrderTimeInForceEnum(args.time_in_force) if args.time_in_force else None
    )

    print_json(
        response_payload(
            client.rest_api.new_order(
                symbol=args.symbol,
                side=side,
                type=order_type,
                time_in_force=time_in_force,
                quantity=args.quantity,
                quote_order_qty=args.quote_order_qty,
                price=args.price,
                recv_window=args.recv_window,
            )
        )
    )


def cmd_backtest_fetch_spot_data(args: argparse.Namespace) -> None:
    from .backtest.binance_data import (
        date_range,
        download_public_zip,
        extract_zip,
        fetch_exchange_info,
        utc_date,
    )

    output_dir = Path(args.output_dir)
    paths: list[str] = []

    if args.exchange_info:
        paths.append(str(fetch_exchange_info(args.symbol, output_dir / "rules")))

    for day in date_range(utc_date(args.start_date), utc_date(args.end_date)):
        zip_path = download_public_zip(
            dataset=args.dataset,
            symbol=args.symbol,
            day=day,
            output_dir=output_dir / args.dataset / args.symbol.upper(),
            interval=args.interval,
        )
        paths.append(str(zip_path))
        if args.extract:
            paths.extend(
                str(path)
                for path in extract_zip(
                    zip_path,
                    output_dir / args.dataset / args.symbol.upper() / "csv",
                )
            )

    print_json({"downloaded": paths})


def cmd_backtest_generate_analysis_sample(args: argparse.Namespace) -> None:
    from .backtest.analysis import generate_analysis_bundle

    result = generate_analysis_bundle(
        symbol=args.symbol,
        interval=args.interval,
        start_date=args.start_date,
        end_date=args.end_date,
        initial_capital=args.initial_capital,
        reports_root=Path(args.reports_dir),
        data_root=Path(args.data_dir),
        use_binance_data=not args.mock_only,
        strategies=args.strategies or None,
    )
    print_json(result)


def cmd_backtest_prepare_analysis_data(args: argparse.Namespace) -> None:
    from .backtest.analysis import prepare_binance_klines

    result = prepare_binance_klines(
        symbol=args.symbol,
        interval=args.interval,
        start_date=args.start_date,
        end_date=args.end_date,
        data_root=Path(args.data_dir),
    )
    print_json(result)


def cmd_l1_collect(args: argparse.Namespace) -> None:
    from .marketdata.l1.daemon import main as collector_main

    collector_args = [
        "--host", args.host,
        "--port", str(args.port),
        "--output-root", args.data_dir,
        "--symbols", ",".join(args.symbols),
        "--interval", args.interval,
        "--flush-seconds", str(args.flush_seconds),
        "--bucket-seconds", str(args.bucket_seconds),
    ]
    if args.proxy_url:
        collector_args.extend(["--proxy-url", args.proxy_url])
    collector_main(collector_args)


def cmd_bars_sync(args: argparse.Namespace) -> None:
    from .backtest.bar_collector import increment

    symbols = [args.symbol] if args.symbol else args.watchlist
    print_json(increment(
        symbols,
        args.start,
        args.end,
        root=Path(args.data_dir),
        market=args.market,
    ))


def cmd_bars_backfill(args: argparse.Namespace) -> None:
    from .backtest.bar_collector import backfill

    print_json(backfill(
        args.symbol,
        args.start,
        args.end,
        root=Path(args.data_dir),
        download_root=Path(args.download_dir),
        market=args.market,
    ))


def cmd_l1_status(args: argparse.Namespace) -> None:
    import httpx

    try:
        with httpx.Client(base_url=args.collector_url, timeout=5.0, proxy=None) as client:
            response = client.get("/status")
            response.raise_for_status()
            print_json(response.json())
    except httpx.HTTPError as exc:
        raise RuntimeError(f"L1 collector request failed: {exc}") from exc


def cmd_l1_watchlist(args: argparse.Namespace) -> None:
    import httpx

    symbols = [str(symbol).strip().upper() for symbol in args.symbols]
    try:
        with httpx.Client(base_url=args.collector_url, timeout=5.0, proxy=None) as client:
            response = client.put("/watchlist", json={"symbols": symbols})
            response.raise_for_status()
            print_json(response.json())
    except httpx.HTTPError as exc:
        raise RuntimeError(f"L1 collector request failed: {exc}") from exc


def cmd_l1_inventory(args: argparse.Namespace) -> None:
    from .marketdata.l1 import inventory_l1_datasets, inventory_l1_features

    root = Path(args.data_dir)
    print_json({
        "datasets": [
            *inventory_l1_datasets(root),
            *inventory_l1_features(root),
        ]
    })


def cmd_l1_features_coverage(args: argparse.Namespace) -> None:
    from .marketdata.l1 import inventory_l1_features, missing_buckets, read_range
    from .marketdata.l1.feature_store import validate_manifest

    root = Path(args.data_dir)
    symbol = args.symbol.upper()
    dataset = next(
        (
            item
            for item in inventory_l1_features(root)
            if item.get("symbol") == symbol
        ),
        None,
    )
    start = (
        (_cli_timestamp_ns(args.start, end=False) or 0) // 1_000_000_000
        if args.start
        else dataset.get("firstTime") if dataset else None
    )
    end = (
        (_cli_timestamp_ns(args.end, end=True) or 0) // 1_000_000_000
        if args.end
        else dataset.get("lastTime") if dataset else None
    )
    rows = (
        read_range(symbol, int(start), int(end), root=root)
        if start is not None and end is not None and int(end) >= int(start)
        else []
    )
    gaps = (
        missing_buckets(symbol, int(start), int(end), root=root)
        if start is not None and end is not None and int(end) >= int(start)
        else []
    )
    print_json({
        "symbol": symbol,
        "interval": "10s",
        "rows": len(rows),
        "firstTime": rows[0]["time"] if rows else None,
        "lastTime": rows[-1]["time"] if rows else None,
        "missingBuckets": [
            {"start": gap_start, "end": gap_end}
            for gap_start, gap_end in gaps
        ],
        "manifestErrors": validate_manifest(symbol, root=root),
    })


def cmd_l1_validate(args: argparse.Namespace) -> None:
    from .marketdata.l1 import validate_l1_dataset

    print_json(validate_l1_dataset(
        Path(args.data_dir),
        symbol=args.symbol.upper(),
        start_ns=_cli_timestamp_ns(args.start, end=False),
        end_ns=_cli_timestamp_ns(args.end, end=True),
    ))


def cmd_l1_compact(args: argparse.Namespace) -> None:
    from .marketdata.l1 import compact_closed_partitions

    paths = compact_closed_partitions(Path(args.data_dir), limit=args.limit)
    print_json({"compacted": [path.as_posix() for path in paths], "count": len(paths)})


def cmd_l1_replay(args: argparse.Namespace) -> None:
    from .backtest.analysis import generate_l1_analysis_bundle
    from .marketdata.l1 import inventory_l1_datasets

    data_root = Path(args.data_dir)
    datasets = inventory_l1_datasets(data_root)
    dataset = next((item for item in datasets if item["symbol"] == args.symbol.upper()), None)
    if dataset is None:
        raise ValueError(f"No L1 dataset found for {args.symbol.upper()}")
    result = generate_l1_analysis_bundle(
        dataset_path=Path(dataset["path"]),
        symbol=args.symbol.upper(),
        strategy_snapshot={
            "strategyId": args.strategy,
            "strategyName": args.strategy,
            "params": {},
        },
        initial_capital=args.initial_capital,
        reports_root=Path(args.reports_dir),
        start_ns=_cli_timestamp_ns(args.start, end=False) or dataset.get("startNs"),
        end_ns=_cli_timestamp_ns(args.end, end=True) or dataset.get("endNs"),
        execution_snapshot={
            "matchingMode": "l1_observed",
            "submitLatencyMs": args.submit_latency_ms,
            "cancelLatencyMs": args.cancel_latency_ms,
            "visibleQueueMultiplier": args.visible_queue_multiplier,
            "positionMode": args.position_mode,
        },
        allow_incomplete_data=args.allow_incomplete_data,
    )
    print_json(result)


def _cli_timestamp_ns(value: str | None, *, end: bool) -> int | None:
    if not value:
        return None
    from datetime import datetime, timedelta, timezone

    text = value.strip()
    if len(text) == 10:
        parsed = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        if end:
            parsed += timedelta(days=1)
            return int(parsed.timestamp() * 1_000_000_000) - 1
        return int(parsed.timestamp() * 1_000_000_000)
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1_000_000_000)


def add_order_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--symbol", default="BTCUSDT", help="Spot symbol, e.g. BTCUSDT")
    parser.add_argument("--side", choices=["BUY", "SELL"], required=True)
    parser.add_argument(
        "--type",
        choices=["MARKET", "LIMIT", "LIMIT_MAKER"],
        default="MARKET",
        help="Supported order type",
    )
    parser.add_argument("--quantity", type=float, help="Base asset quantity")
    parser.add_argument("--quote-order-qty", type=float, help="Quote asset amount")
    parser.add_argument("--price", type=float, help="Limit price")
    parser.add_argument(
        "--time-in-force",
        choices=["GTC", "IOC", "FOK"],
        help="Required for most LIMIT orders",
    )
    parser.add_argument("--recv-window", type=float, default=5000)


def set_handler(
    parser: argparse.ArgumentParser, handler: Callable[[argparse.Namespace], None]
) -> None:
    parser.set_defaults(handler=handler)


def cmd_strategies_migrate(args: argparse.Namespace) -> None:
    from .strategy_bundles import migrate_legacy_strategy

    result = migrate_legacy_strategy(args.source, output=args.output)
    print_json(result.to_dict())


def cmd_strategies_validate(args: argparse.Namespace) -> None:
    from .strategy_bundles import freeze_strategy_bundle

    frozen = freeze_strategy_bundle(Path(args.bundle).resolve())
    print_json({
        "schemaVersion": 1,
        "strategyId": frozen.manifest.id,
        "bundleSha256": frozen.snapshot.bundle_sha256,
        "runtimeFileCount": len(frozen.snapshot.files),
        "sizeBytes": sum(item.size_bytes for item in frozen.snapshot.files),
        "ready": True,
    })


def cmd_risk_demo_soak(args: argparse.Namespace) -> None:
    from .backtest.engine.runtime.live import run_demo_soak

    summary = asyncio.run(run_demo_soak(
        symbol=args.symbol,
        interval=args.interval,
        duration_seconds=args.duration_seconds,
        poll_seconds=args.poll_seconds,
        output_dir=args.output_dir,
        checkpoint_every_cycles=args.checkpoint_every_cycles,
        sync_timeout_seconds=args.sync_timeout_seconds,
        resume_run_dir=args.resume_run,
        enable_user_stream=args.user_stream,
    ))
    print_json(summary)
    if not summary["passed"]:
        raise ConfigError(
            f"Demo soak did not pass; evidence: {summary['summary']}"
        )


def cmd_risk_demo_order_soak(args: argparse.Namespace) -> None:
    from .backtest.engine.runtime.live import run_demo_order_soak

    summary = asyncio.run(run_demo_order_soak(
        confirmation=args.confirmation,
        symbol=args.symbol,
        interval=args.interval,
        duration_seconds=args.duration_seconds,
        poll_seconds=args.poll_seconds,
        cycle_interval_seconds=args.cycle_interval_seconds,
        state_timeout_seconds=args.state_timeout_seconds,
        sync_timeout_seconds=args.sync_timeout_seconds,
        max_order_notional=args.max_order_notional,
        output_dir=args.output_dir,
    ))
    print_json(summary)
    if not summary["passed"]:
        raise ConfigError(
            f"Demo order soak did not pass; evidence: {summary['summary']}"
        )


def cmd_risk_demo_fault_drill(args: argparse.Namespace) -> None:
    from .backtest.engine.runtime.live import run_demo_fault_drill

    summary = asyncio.run(run_demo_fault_drill(
        symbol=args.symbol,
        interval=args.interval,
        output_dir=args.output_dir,
        recovery_timeout_seconds=args.recovery_timeout_seconds,
        sync_timeout_seconds=args.sync_timeout_seconds,
        poll_seconds=args.poll_seconds,
        rate_limit_backoff_seconds=args.rate_limit_backoff_seconds,
    ))
    print_json(summary)
    if not summary["passed"]:
        raise ConfigError(
            f"Demo fault drill did not pass; evidence: {summary['summary']}"
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m liang",
        description="Liang trading workbench CLI (demo trading by default).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    ping = subparsers.add_parser("ping", help="Call /api/v3/time on demo API")
    set_handler(ping, cmd_ping)

    ticker = subparsers.add_parser("ticker", help="Read latest symbol price")
    ticker.add_argument("--symbol", default="BTCUSDT")
    set_handler(ticker, cmd_ticker)

    account = subparsers.add_parser("account", help="Read account information")
    account.add_argument("--nonzero-only", action="store_true")
    set_handler(account, cmd_account)

    balances = subparsers.add_parser("balances", help="Print account balances")
    balances.add_argument("--nonzero-only", action="store_true")
    set_handler(balances, cmd_balances)

    open_orders = subparsers.add_parser("open-orders", help="List open orders")
    open_orders.add_argument("--symbol", default="BTCUSDT")
    set_handler(open_orders, cmd_open_orders)

    test_order = subparsers.add_parser(
        "test-order", help="Validate an order without sending it to the book"
    )
    add_order_args(test_order)
    set_handler(test_order, cmd_test_order)

    place_order = subparsers.add_parser(
        "place-order", help="Place an order in the configured trading mode"
    )
    add_order_args(place_order)
    place_order.add_argument(
        "--yes",
        action="store_true",
        help="Required to submit the order",
    )
    place_order.add_argument(
        "--live-confirmation",
        help="Required confirmation phrase when LIANG_TRADING_MODE=live",
    )
    set_handler(place_order, cmd_place_order)

    risk = subparsers.add_parser("risk", help="Run risk readiness workflows")
    risk_subparsers = risk.add_subparsers(dest="risk_command", required=True)
    demo_soak = risk_subparsers.add_parser(
        "demo-soak",
        help="Run read-only Demo account and order reconciliation",
    )
    demo_soak.add_argument("--symbol", default="BTCUSDT")
    demo_soak.add_argument("--interval", default="1m")
    demo_soak.add_argument("--duration-seconds", type=float, default=300.0)
    demo_soak.add_argument("--poll-seconds", type=float, default=5.0)
    demo_soak.add_argument("--sync-timeout-seconds", type=float, default=20.0)
    demo_soak.add_argument(
        "--checkpoint-every-cycles",
        type=int,
        default=12,
    )
    demo_soak.add_argument(
        "--output-dir",
        default="reports/risk/demo-soak",
    )
    demo_soak.add_argument(
        "--resume-run",
        help="Resume an existing soak run directory from checkpoint",
    )
    demo_soak.add_argument(
        "--user-stream",
        action="store_true",
        help="Also require the read-only Demo private stream and REST gap barrier",
    )
    set_handler(demo_soak, cmd_risk_demo_soak)

    demo_order_soak = risk_subparsers.add_parser(
        "demo-order-soak",
        help="Run bounded open-and-flatten order cycles on Demo",
    )
    demo_order_soak.add_argument("--symbol", default="BTCUSDT")
    demo_order_soak.add_argument("--interval", default="1m")
    demo_order_soak.add_argument("--duration-seconds", type=float, default=300.0)
    demo_order_soak.add_argument("--poll-seconds", type=float, default=1.0)
    demo_order_soak.add_argument(
        "--cycle-interval-seconds",
        type=float,
        default=60.0,
    )
    demo_order_soak.add_argument(
        "--state-timeout-seconds",
        type=float,
        default=30.0,
    )
    demo_order_soak.add_argument(
        "--sync-timeout-seconds",
        type=float,
        default=20.0,
    )
    demo_order_soak.add_argument(
        "--max-order-notional",
        type=float,
        default=75.0,
    )
    demo_order_soak.add_argument(
        "--output-dir",
        default="reports/risk/demo-order-soak",
    )
    demo_order_soak.add_argument(
        "--confirmation",
        required=True,
        help="Required exact Demo order-soak confirmation phrase",
    )
    set_handler(demo_order_soak, cmd_risk_demo_order_soak)

    demo_fault_drill = risk_subparsers.add_parser(
        "demo-fault-drill",
        help="Inject read-only transport failures and verify recovery on Demo",
    )
    demo_fault_drill.add_argument("--symbol", default="BTCUSDT")
    demo_fault_drill.add_argument("--interval", default="1m")
    demo_fault_drill.add_argument(
        "--recovery-timeout-seconds",
        type=float,
        default=30.0,
    )
    demo_fault_drill.add_argument(
        "--sync-timeout-seconds",
        type=float,
        default=20.0,
    )
    demo_fault_drill.add_argument("--poll-seconds", type=float, default=0.25)
    demo_fault_drill.add_argument(
        "--rate-limit-backoff-seconds",
        type=float,
        default=2.0,
    )
    demo_fault_drill.add_argument(
        "--output-dir",
        default="reports/risk/demo-fault-drill",
    )
    set_handler(demo_fault_drill, cmd_risk_demo_fault_drill)

    backtest = subparsers.add_parser("backtest", help="Run backtests and prepare market data")
    backtest_subparsers = backtest.add_subparsers(dest="backtest_command", required=True)

    fetch_data = backtest_subparsers.add_parser(
        "fetch-spot-data",
        help="Download Binance public Spot data and exchange rules",
    )
    fetch_data.add_argument("--symbol", default="BTCUSDT")
    fetch_data.add_argument("--dataset", choices=["klines", "aggTrades", "trades"], default="aggTrades")
    fetch_data.add_argument("--interval", default="1m", help="Required for klines")
    fetch_data.add_argument("--start-date", required=True, help="UTC date, YYYY-MM-DD")
    fetch_data.add_argument("--end-date", required=True, help="UTC date, YYYY-MM-DD")
    fetch_data.add_argument("--output-dir", default="data/binance")
    fetch_data.add_argument("--extract", action="store_true")
    fetch_data.add_argument("--exchange-info", action="store_true")
    set_handler(fetch_data, cmd_backtest_fetch_spot_data)

    analysis_data = backtest_subparsers.add_parser(
        "analysis-data",
        help="Download and validate Binance kline data for UI-facing analysis reports",
    )
    analysis_data.add_argument("--symbol", default="BTCUSDT")
    analysis_data.add_argument("--interval", choices=["1m", "5m", "15m", "1h", "4h", "1d"], default="1h")
    analysis_data.add_argument("--start-date", required=True, help="UTC date, YYYY-MM-DD")
    analysis_data.add_argument("--end-date", required=True, help="UTC date, YYYY-MM-DD")
    analysis_data.add_argument("--data-dir", default="data")
    set_handler(analysis_data, cmd_backtest_prepare_analysis_data)

    analysis_sample = backtest_subparsers.add_parser(
        "analysis-sample",
        help="Generate UI-facing backtest analysis reports from Binance klines or mock data",
    )
    analysis_sample.add_argument("--symbol", default="BTCUSDT")
    analysis_sample.add_argument("--interval", choices=["1m", "5m", "15m", "1h", "4h", "1d"], default="1h")
    analysis_sample.add_argument("--start-date", required=True, help="UTC date, YYYY-MM-DD")
    analysis_sample.add_argument("--end-date", required=True, help="UTC date, YYYY-MM-DD")
    analysis_sample.add_argument("--initial-capital", type=float, default=10000)
    analysis_sample.add_argument("--data-dir", default="data")
    analysis_sample.add_argument("--reports-dir", default="reports/backtests")
    analysis_sample.add_argument("--mock-only", action="store_true")
    analysis_sample.add_argument("--strategies", nargs="*", default=[])
    set_handler(analysis_sample, cmd_backtest_generate_analysis_sample)

    l1 = subparsers.add_parser("l1", help="Collect, validate, and replay observed L1 market data")
    l1_subparsers = l1.add_subparsers(dest="l1_command", required=True)

    l1_collect = l1_subparsers.add_parser("collect", help="Run the loopback L1 collector daemon")
    l1_collect.add_argument("--host", default="127.0.0.1")
    l1_collect.add_argument("--port", type=int, default=8010)
    l1_collect.add_argument("--data-dir", default="data/l1")
    l1_collect.add_argument("--symbols", nargs="+", default=["BTCUSDT"])
    l1_collect.add_argument("--interval", default="1m")
    l1_collect.add_argument("--flush-seconds", type=int, default=1800)
    l1_collect.add_argument("--bucket-seconds", type=int, default=10)
    l1_collect.add_argument("--proxy-url", default=os.getenv("LIANG_MARKETDATA_PROXY"))
    set_handler(l1_collect, cmd_l1_collect)

    for command_name, handler, help_text in (
        ("status", cmd_l1_status, "Read collector daemon status"),
        ("watchlist", cmd_l1_watchlist, "Replace the collector watchlist"),
    ):
        command = l1_subparsers.add_parser(command_name, help=help_text)
        command.add_argument("--collector-url", default="http://127.0.0.1:8010")
        if command_name == "watchlist":
            command.add_argument("symbols", nargs="+")
        set_handler(command, handler)

    l1_inventory = l1_subparsers.add_parser("inventory", help="List local L1 Parquet datasets")
    l1_inventory.add_argument("--data-dir", default="data/l1")
    set_handler(l1_inventory, cmd_l1_inventory)

    l1_features = l1_subparsers.add_parser("features", help="Inspect L1 feature datasets")
    l1_features_subparsers = l1_features.add_subparsers(
        dest="l1_features_command", required=True
    )
    l1_features_coverage = l1_features_subparsers.add_parser(
        "coverage", help="Report 10-second feature coverage and manifest integrity"
    )
    l1_features_coverage.add_argument("--data-dir", default="data/l1")
    l1_features_coverage.add_argument("--symbol", default="BTCUSDT")
    l1_features_coverage.add_argument("--start", help="UTC date or ISO timestamp")
    l1_features_coverage.add_argument("--end", help="UTC date or ISO timestamp")
    set_handler(l1_features_coverage, cmd_l1_features_coverage)

    l1_validate = l1_subparsers.add_parser("validate", help="Validate checksums and collection gaps")
    l1_validate.add_argument("--data-dir", default="data/l1")
    l1_validate.add_argument("--symbol", default="BTCUSDT")
    l1_validate.add_argument("--start", help="UTC date or ISO timestamp")
    l1_validate.add_argument("--end", help="UTC date or ISO timestamp")
    set_handler(l1_validate, cmd_l1_validate)

    l1_compact = l1_subparsers.add_parser("compact", help="Compact closed-hour Parquet parts")
    l1_compact.add_argument("--data-dir", default="data/l1")
    l1_compact.add_argument("--limit", type=int, default=24)
    set_handler(l1_compact, cmd_l1_compact)

    l1_replay = l1_subparsers.add_parser("replay", help="Run an observed-L1 backtest")
    l1_replay.add_argument("--data-dir", default="data/l1")
    l1_replay.add_argument("--reports-dir", default="reports/backtests")
    l1_replay.add_argument("--symbol", default="BTCUSDT")
    l1_replay.add_argument("--strategy", default="runtime-ema-cross")
    l1_replay.add_argument("--initial-capital", type=float, default=10_000.0)
    l1_replay.add_argument("--start", help="UTC date or ISO timestamp")
    l1_replay.add_argument("--end", help="UTC date or ISO timestamp")
    l1_replay.add_argument("--submit-latency-ms", type=float, default=0.0)
    l1_replay.add_argument("--cancel-latency-ms", type=float, default=0.0)
    l1_replay.add_argument("--visible-queue-multiplier", type=float, default=1.0)
    l1_replay.add_argument("--position-mode", choices=["one_way", "hedge"], default="one_way")
    l1_replay.add_argument("--allow-incomplete-data", action="store_true")
    set_handler(l1_replay, cmd_l1_replay)

    bars = subparsers.add_parser("bars", help="Maintain the local 1m Parquet bar warehouse")
    bars_subparsers = bars.add_subparsers(dest="bars_command", required=True)

    bars_sync = bars_subparsers.add_parser("sync", help="Fill missing 1m bars through public REST")
    bars_sync.add_argument("symbol", nargs="?", help="Symbol to synchronize")
    bars_sync.add_argument("--watchlist", nargs="+", default=[], help="Symbols to synchronize")
    bars_sync.add_argument("--from", dest="start", required=True, help="UTC date or ISO timestamp")
    bars_sync.add_argument("--to", dest="end", help="UTC date or ISO timestamp; defaults to last closed minute")
    bars_sync.add_argument("--market", choices=["spot", "futures"], default="spot")
    bars_sync.add_argument("--data-dir", default="data/bars")
    set_handler(bars_sync, cmd_bars_sync)

    bars_backfill = bars_subparsers.add_parser("backfill", help="Backfill 1m bars from daily archives")
    bars_backfill.add_argument("symbol")
    bars_backfill.add_argument("--from", dest="start", required=True, help="UTC date or ISO timestamp")
    bars_backfill.add_argument("--to", dest="end", required=True, help="UTC date or ISO timestamp")
    bars_backfill.add_argument("--market", choices=["spot", "futures"], default="spot")
    bars_backfill.add_argument("--data-dir", default="data/bars")
    bars_backfill.add_argument("--download-dir", default="data/binance/klines")
    set_handler(bars_backfill, cmd_bars_backfill)

    strategies = subparsers.add_parser("strategies", help="Validate and migrate strategy files")
    strategies_subparsers = strategies.add_subparsers(
        dest="strategies_command",
        required=True,
    )
    strategies_validate = strategies_subparsers.add_parser(
        "validate",
        help="Validate and hash a ctx-v1 Strategy Bundle",
    )
    strategies_validate.add_argument("bundle", help="Path to a Strategy Bundle directory")
    set_handler(strategies_validate, cmd_strategies_validate)
    strategies_migrate = strategies_subparsers.add_parser(
        "migrate",
        help="Create a non-destructive ctx-v1 migration scaffold",
    )
    strategies_migrate.add_argument("source", help="Top-level legacy strategy file")
    strategies_migrate.add_argument("--output", help="Target Bundle directory name")
    set_handler(strategies_migrate, cmd_strategies_migrate)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        args.handler(args)
    except (ConfigError, BinanceSDKError, OSError, RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0

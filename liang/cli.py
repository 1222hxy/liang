import argparse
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


def cmd_backtest_collect_spot_feed(args: argparse.Namespace) -> None:
    from .backtest.binance_data import collect_spot_feed_sync

    path = collect_spot_feed_sync(
        symbol=args.symbol,
        duration_seconds=args.duration_seconds,
        output_path=Path(args.output),
        depth_limit=args.depth_limit,
        depth_speed_ms=args.depth_speed_ms,
    )
    print_json({"rawFeed": str(path)})


def cmd_backtest_prepare_hft_data(args: argparse.Namespace) -> None:
    from .backtest.hft_data import convert_binance_jsonl_to_hft_npz

    counts = convert_binance_jsonl_to_hft_npz(Path(args.input), Path(args.output))
    print_json({"output": args.output, "counts": counts})


def cmd_backtest_run(args: argparse.Namespace) -> None:
    from .backtest.hft_runner import run_bbo_probe

    result = run_bbo_probe(
        data_path=Path(args.data),
        output_path=Path(args.output),
        tick_size=args.tick_size,
        lot_size=args.lot_size,
        maker_fee=args.maker_fee,
        taker_fee=args.taker_fee,
        interval_ns=args.interval_ns,
        max_records=args.max_records,
    )
    print_json(result)


def cmd_backtest_run_tiny_maker(args: argparse.Namespace) -> None:
    from .backtest.hft_runner import run_tiny_maker_strategy

    result = run_tiny_maker_strategy(
        data_path=Path(args.data),
        output_path=Path(args.output),
        tick_size=args.tick_size,
        lot_size=args.lot_size,
        maker_fee=args.maker_fee,
        taker_fee=args.taker_fee,
        order_qty=args.order_qty,
        interval_ns=args.interval_ns,
        max_steps=args.max_steps,
    )
    print_json(result)


def cmd_backtest_report(args: argparse.Namespace) -> None:
    from .backtest.hft_data import summarize_hft_npz
    from .backtest.hft_runner import report_bbo_probe, summarize_tiny_maker_output

    path = Path(args.input)
    if args.kind == "hft-data":
        print_json(summarize_hft_npz(path))
    elif args.kind == "strategy":
        print_json(summarize_tiny_maker_output(path))
    else:
        print_json(report_bbo_probe(path))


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

    backtest = subparsers.add_parser(
        "backtest", help="Prepare and run Binance Spot HftBacktest workflows"
    )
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

    collect_feed = backtest_subparsers.add_parser(
        "collect-spot-feed",
        help="Collect current Binance Spot depth/trade JSONL for HftBacktest replay",
    )
    collect_feed.add_argument("--symbol", default="BTCUSDT")
    collect_feed.add_argument("--duration-seconds", type=int, required=True)
    collect_feed.add_argument("--output", required=True)
    collect_feed.add_argument("--depth-limit", type=int, default=1000)
    collect_feed.add_argument("--depth-speed-ms", type=int, choices=[100, 1000], default=100)
    set_handler(collect_feed, cmd_backtest_collect_spot_feed)

    prepare_hft = backtest_subparsers.add_parser(
        "prepare-hft-data",
        help="Convert collected Binance Spot JSONL depth/trade feed to HftBacktest npz",
    )
    prepare_hft.add_argument("--input", required=True)
    prepare_hft.add_argument("--output", required=True)
    set_handler(prepare_hft, cmd_backtest_prepare_hft_data)

    run_backtest = backtest_subparsers.add_parser(
        "run",
        help="Run an HftBacktest best-bid/ask replay probe",
    )
    run_backtest.add_argument("--data", required=True)
    run_backtest.add_argument("--output", required=True)
    run_backtest.add_argument("--tick-size", type=float, default=0.01)
    run_backtest.add_argument("--lot-size", type=float, default=0.00001)
    run_backtest.add_argument("--maker-fee", type=float, default=0.001)
    run_backtest.add_argument("--taker-fee", type=float, default=0.001)
    run_backtest.add_argument("--interval-ns", type=int, default=1_000_000_000)
    run_backtest.add_argument("--max-records", type=int, default=1000)
    set_handler(run_backtest, cmd_backtest_run)

    tiny_maker = backtest_subparsers.add_parser(
        "run-tiny-maker",
        help="Run a tiny post-only maker strategy on HftBacktest data",
    )
    tiny_maker.add_argument("--data", required=True)
    tiny_maker.add_argument("--output", required=True)
    tiny_maker.add_argument("--tick-size", type=float, default=0.01)
    tiny_maker.add_argument("--lot-size", type=float, default=0.00001)
    tiny_maker.add_argument("--maker-fee", type=float, default=0.001)
    tiny_maker.add_argument("--taker-fee", type=float, default=0.001)
    tiny_maker.add_argument("--order-qty", type=float, default=0.0001)
    tiny_maker.add_argument("--interval-ns", type=int, default=1_000_000_000)
    tiny_maker.add_argument("--max-steps", type=int, default=1000)
    set_handler(tiny_maker, cmd_backtest_run_tiny_maker)

    report = backtest_subparsers.add_parser(
        "report",
        help="Summarize prepared HftBacktest data or BBO probe output",
    )
    report.add_argument("--input", required=True)
    report.add_argument("--kind", choices=["hft-data", "bbo", "strategy"], default="bbo")
    set_handler(report, cmd_backtest_report)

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

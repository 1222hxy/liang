import argparse
import json
import os
import sys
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

DEMO_REST_BASE_URL = "https://demo-api.binance.com"
API_KEY_ENV = "BINANCE_DEMO_API_KEY"
API_SECRET_ENV = "BINANCE_DEMO_API_SECRET"


class ConfigError(RuntimeError):
    pass


def build_client(require_credentials: bool) -> Spot:
    load_dotenv()

    api_key = os.getenv(API_KEY_ENV)
    api_secret = os.getenv(API_SECRET_ENV)

    if require_credentials and (not api_key or not api_secret):
        raise ConfigError(
            f"Missing credentials. Set {API_KEY_ENV} and {API_SECRET_ENV} in .env "
            "or in your shell environment."
        )

    config = ConfigurationRestAPI(
        api_key=api_key,
        api_secret=api_secret,
        base_path=DEMO_REST_BASE_URL,
        timeout=5000,
    )
    return Spot(config_rest_api=config)


def response_payload(response: Any) -> dict[str, Any]:
    data = response.data()
    return {
        "baseUrl": DEMO_REST_BASE_URL,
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
    client = build_client(require_credentials=True)
    account = client.rest_api.get_account(omit_zero_balances=args.nonzero_only).data()
    balances = to_jsonable(account).get("balances", [])

    if args.nonzero_only:
        balances = [
            balance
            for balance in balances
            if float(balance.get("free", 0)) != 0 or float(balance.get("locked", 0)) != 0
        ]

    print_json({"baseUrl": DEMO_REST_BASE_URL, "balances": balances})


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
            "Refusing to place a demo order without --yes. Use test-order first, "
            "then re-run with --yes when the payload is intentional."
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


def add_order_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--symbol", default="BTCUSDT", help="Spot symbol, e.g. BTCUSDT")
    parser.add_argument("--side", choices=["BUY", "SELL"], required=True)
    parser.add_argument(
        "--type",
        choices=["MARKET", "LIMIT", "LIMIT_MAKER"],
        default="MARKET",
        help="Order type supported by this MVP",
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
        prog="python -m spot_mvp",
        description="Binance Spot MVP wired to https://demo-api.binance.com.",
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
        "place-order", help="Place an order on demo-api.binance.com"
    )
    add_order_args(place_order)
    place_order.add_argument(
        "--yes",
        action="store_true",
        help="Required to actually submit the demo order",
    )
    set_handler(place_order, cmd_place_order)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        args.handler(args)
    except (ConfigError, BinanceSDKError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0

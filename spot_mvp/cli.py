from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Mapping, Sequence, TextIO

from binance.client import Client
from binance.enums import ORDER_TYPE_LIMIT, ORDER_TYPE_MARKET, SIDE_BUY, SIDE_SELL, TIME_IN_FORCE_GTC

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dependency is declared, this keeps errors friendly.
    def load_dotenv(*_: Any, **__: Any) -> bool:
        return False


API_KEY_ENV = "BINANCE_TESTNET_API_KEY"
API_SECRET_ENV = "BINANCE_TESTNET_API_SECRET"


@dataclass(frozen=True)
class Credentials:
    api_key: str
    api_secret: str


class CliError(Exception):
    """Expected user-facing CLI error."""


def positive_decimal(value: str) -> str:
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError("must be a valid decimal number") from exc

    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return format(parsed, "f")


def get_credentials(env: Mapping[str, str] | None = None) -> Credentials:
    source = os.environ if env is None else env
    api_key = source.get(API_KEY_ENV, "").strip()
    api_secret = source.get(API_SECRET_ENV, "").strip()

    if not api_key or not api_secret:
        raise CliError(
            f"Missing testnet credentials. Set {API_KEY_ENV} and {API_SECRET_ENV}; "
            "never use mainnet keys with this project."
        )

    return Credentials(api_key=api_key, api_secret=api_secret)


def create_binance_client(credentials: Credentials) -> Client:
    return Client(
        api_key=credentials.api_key,
        api_secret=credentials.api_secret,
        testnet=True,
        ping=False,
    )


def normalize_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper()
    if not normalized:
        raise CliError("Symbol cannot be empty.")
    return normalized


def build_order_params(args: argparse.Namespace) -> dict[str, str]:
    symbol = normalize_symbol(args.symbol)
    side = args.side.upper()
    order_type = args.order_type.upper()

    params: dict[str, str] = {
        "symbol": symbol,
        "side": side,
        "type": order_type,
    }

    if order_type == ORDER_TYPE_MARKET:
        if args.price is not None:
            raise CliError("Market orders do not accept --price.")
        if side == SIDE_BUY:
            if args.quote_quantity is None or args.quantity is not None:
                raise CliError("Market BUY requires --quote-quantity and must not use --quantity.")
            params["quoteOrderQty"] = args.quote_quantity
        elif side == SIDE_SELL:
            if args.quantity is None or args.quote_quantity is not None:
                raise CliError("Market SELL requires --quantity and must not use --quote-quantity.")
            params["quantity"] = args.quantity
        else:
            raise CliError("Side must be BUY or SELL.")
        return params

    if order_type == ORDER_TYPE_LIMIT:
        if args.quantity is None or args.price is None:
            raise CliError("Limit orders require --quantity and --price.")
        if args.quote_quantity is not None:
            raise CliError("Limit orders do not accept --quote-quantity.")
        params["quantity"] = args.quantity
        params["price"] = args.price
        params["timeInForce"] = TIME_IN_FORCE_GTC
        return params

    raise CliError("Order type must be MARKET or LIMIT.")


def non_zero_balances(account: Mapping[str, Any]) -> list[dict[str, str]]:
    balances = []
    for item in account.get("balances", []):
        free = Decimal(str(item.get("free", "0")))
        locked = Decimal(str(item.get("locked", "0")))
        if free != 0 or locked != 0:
            balances.append(
                {
                    "asset": str(item.get("asset", "")),
                    "free": format(free, "f"),
                    "locked": format(locked, "f"),
                }
            )
    return balances


def write_json(stdout: TextIO, payload: Mapping[str, Any] | Sequence[Any]) -> None:
    stdout.write(json.dumps(payload, indent=2, sort_keys=True, default=str))
    stdout.write("\n")


def handle_account(client: Any, stdout: TextIO) -> int:
    account = client.get_account()
    write_json(
        stdout,
        {
            "accountType": account.get("accountType"),
            "canTrade": account.get("canTrade"),
            "balances": non_zero_balances(account),
        },
    )
    return 0


def handle_ticker(client: Any, args: argparse.Namespace, stdout: TextIO) -> int:
    ticker = client.get_symbol_ticker(symbol=normalize_symbol(args.symbol))
    write_json(stdout, ticker)
    return 0


def handle_order(client: Any, args: argparse.Namespace, stdout: TextIO) -> int:
    params = build_order_params(args)
    if not args.confirm_testnet_order:
        write_json(
            stdout,
            {
                "status": "DRY_RUN_TESTNET_ORDER",
                "message": "Add --confirm-testnet-order to submit this Binance Spot Testnet order.",
                "params": params,
            },
        )
        return 0

    response = client.create_order(**params)
    write_json(stdout, response)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m spot_mvp",
        description="Binance Spot Testnet MVP. Testnet only; never use mainnet keys.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("account", help="Show non-zero Spot Testnet balances.")

    ticker = subparsers.add_parser("ticker", help="Show a Spot Testnet symbol ticker.")
    ticker.add_argument("--symbol", required=True, help="Trading pair, for example BTCUSDT.")

    order = subparsers.add_parser("order", help="Create a Binance Spot Testnet order.")
    order.add_argument("--symbol", required=True, help="Trading pair, for example BTCUSDT.")
    order.add_argument("--side", required=True, choices=[SIDE_BUY, SIDE_SELL])
    order.add_argument("--type", dest="order_type", required=True, choices=[ORDER_TYPE_MARKET, ORDER_TYPE_LIMIT])
    order.add_argument("--quantity", type=positive_decimal, help="Base asset quantity.")
    order.add_argument("--quote-quantity", type=positive_decimal, help="Quote asset amount for market BUY.")
    order.add_argument("--price", type=positive_decimal, help="Limit price.")
    order.add_argument(
        "--confirm-testnet-order",
        action="store_true",
        help="Submit the order to Binance Spot Testnet. Without this flag, output a dry run.",
    )

    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    client_factory: Callable[[Credentials], Any] = create_binance_client,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr

    if env is None:
        load_dotenv()

    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        credentials = get_credentials(env)
        client = client_factory(credentials)

        if args.command == "account":
            return handle_account(client, stdout)
        if args.command == "ticker":
            return handle_ticker(client, args, stdout)
        if args.command == "order":
            return handle_order(client, args, stdout)

        raise CliError("Unknown command.")
    except CliError as exc:
        stderr.write(f"error: {exc}\n")
        return 2

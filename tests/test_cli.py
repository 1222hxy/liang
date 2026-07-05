from __future__ import annotations

import io
import json
import unittest
from unittest.mock import Mock, patch

from spot_mvp.cli import (
    API_KEY_ENV,
    API_SECRET_ENV,
    CliError,
    Credentials,
    build_parser,
    create_binance_client,
    get_credentials,
    main,
)


class CliTests(unittest.TestCase):
    def test_missing_credentials_returns_error_without_secret_leak(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()

        code = main(["account"], env={}, stdout=stdout, stderr=stderr)

        self.assertEqual(code, 2)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn(API_KEY_ENV, stderr.getvalue())
        self.assertNotIn("secret-value", stderr.getvalue())

    def test_credentials_are_loaded_from_testnet_env_names(self) -> None:
        credentials = get_credentials({API_KEY_ENV: " key ", API_SECRET_ENV: " secret "})

        self.assertEqual(credentials.api_key, "key")
        self.assertEqual(credentials.api_secret, "secret")

    def test_client_factory_is_testnet_only(self) -> None:
        with patch("spot_mvp.cli.Client") as client_cls:
            create_binance_client(Credentials(api_key="key", api_secret="secret"))

        client_cls.assert_called_once_with(
            api_key="key",
            api_secret="secret",
            testnet=True,
            ping=False,
        )

    def test_market_buy_dry_run_does_not_create_order(self) -> None:
        client = Mock()
        stdout = io.StringIO()

        code = main(
            ["order", "--symbol", "btcusdt", "--side", "BUY", "--type", "MARKET", "--quote-quantity", "10"],
            client_factory=lambda _: client,
            env={API_KEY_ENV: "key", API_SECRET_ENV: "secret"},
            stdout=stdout,
            stderr=io.StringIO(),
        )

        payload = json.loads(stdout.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(payload["status"], "DRY_RUN_TESTNET_ORDER")
        self.assertEqual(
            payload["params"],
            {"side": "BUY", "symbol": "BTCUSDT", "type": "MARKET", "quoteOrderQty": "10"},
        )
        client.create_order.assert_not_called()

    def test_confirmed_limit_order_maps_params_and_creates_order(self) -> None:
        client = Mock()
        client.create_order.return_value = {"orderId": 123, "status": "NEW"}
        stdout = io.StringIO()

        code = main(
            [
                "order",
                "--symbol",
                "ETHUSDT",
                "--side",
                "SELL",
                "--type",
                "LIMIT",
                "--quantity",
                "0.5",
                "--price",
                "3500",
                "--confirm-testnet-order",
            ],
            client_factory=lambda _: client,
            env={API_KEY_ENV: "key", API_SECRET_ENV: "secret"},
            stdout=stdout,
            stderr=io.StringIO(),
        )

        self.assertEqual(code, 0)
        client.create_order.assert_called_once_with(
            symbol="ETHUSDT",
            side="SELL",
            type="LIMIT",
            quantity="0.5",
            price="3500",
            timeInForce="GTC",
        )
        self.assertEqual(json.loads(stdout.getvalue())["orderId"], 123)

    def test_market_sell_requires_quantity(self) -> None:
        client = Mock()
        stderr = io.StringIO()

        code = main(
            ["order", "--symbol", "BTCUSDT", "--side", "SELL", "--type", "MARKET", "--quote-quantity", "10"],
            client_factory=lambda _: client,
            env={API_KEY_ENV: "key", API_SECRET_ENV: "secret"},
            stdout=io.StringIO(),
            stderr=stderr,
        )

        self.assertEqual(code, 2)
        self.assertIn("Market SELL requires --quantity", stderr.getvalue())
        client.create_order.assert_not_called()

    def test_limit_order_rejects_quote_quantity(self) -> None:
        args = build_parser().parse_args(
            [
                "order",
                "--symbol",
                "BTCUSDT",
                "--side",
                "BUY",
                "--type",
                "LIMIT",
                "--quantity",
                "0.1",
                "--price",
                "60000",
                "--quote-quantity",
                "10",
            ]
        )

        with self.assertRaisesRegex(CliError, "Limit orders do not accept"):
            from spot_mvp.cli import build_order_params

            build_order_params(args)


if __name__ == "__main__":
    unittest.main()

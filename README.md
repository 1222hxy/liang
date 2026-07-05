# Liang

Local workspace for Binance Spot demo/testnet experiments.

This repository currently keeps only environment-variable setup files and documentation. Trading code has been cleared and should be rebuilt from a clean baseline.

## Environment Variables

The project uses these variable names for Binance Spot demo/testnet credentials:

```text
BINANCE_TESTNET_API_KEY=replace-with-demo-or-testnet-api-key
BINANCE_TESTNET_API_SECRET=replace-with-demo-or-testnet-api-secret
```

Use demo/testnet credentials only. Do not use live Binance account credentials in this repository.

## Option 1: Local `.env`

Create a local `.env` file from `.env.example`:

```powershell
Copy-Item .env.example .env
notepad .env
```

`.env` is ignored by git. `.env.example` is safe to commit because it contains placeholders only.

## Option 2: Persistent Windows Variables

Run `configure_testnet_env.bat` as Administrator:

1. Right-click `configure_testnet_env.bat`.
2. Choose `Run as administrator`.
3. Enter the Binance Spot demo/testnet API key.
4. Enter the Binance Spot demo/testnet API secret.
5. Open a new terminal before running any future project command.

The script saves machine-level Windows environment variables:

```text
BINANCE_TESTNET_API_KEY
BINANCE_TESTNET_API_SECRET
```

## Safety Notes

- Keep credentials in local environment variables or an untracked `.env` file.
- Never commit secrets, account identifiers, `.env`, logs, caches, or virtual environment files.
- Use Binance Spot demo/testnet keys only unless the project scope is explicitly changed.
- Do not add live trading, mainnet order execution, or real-account integration without an explicit scope change.

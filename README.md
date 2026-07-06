# Liang

Minimal Binance Spot MVP for the Binance demo API.

This project is wired to:

```text
https://demo-api.binance.com
```

It does not use `https://testnet.binance.vision`.

## Environment Variables

The project uses these variable names for Binance Spot demo credentials:

```text
BINANCE_DEMO_API_KEY=replace-with-demo-api-key
BINANCE_DEMO_API_SECRET=replace-with-demo-api-secret
```

Use Binance demo credentials only. Do not use live Binance account credentials in this repository.

## Option 1: Local `.env`

Create a local `.env` file from `.env.example`:

```powershell
Copy-Item .env.example .env
notepad .env
```

`.env` is ignored by git. `.env.example` is safe to commit because it contains placeholders only.

## Option 2: Persistent Windows Variables

Run `configure_demo_env.bat`:

1. Double-click `configure_demo_env.bat`, or run it from PowerShell or Command Prompt.
2. Enter the Binance Spot demo API key.
3. Enter the Binance Spot demo API secret.
4. Open a new terminal before running any future project command.

The script saves user-level Windows environment variables:

```text
BINANCE_DEMO_API_KEY
BINANCE_DEMO_API_SECRET
```

Older `BINANCE_TESTNET_API_KEY` and `BINANCE_TESTNET_API_SECRET` variables are ignored by the current code. If both `.env` and Windows environment variables define the same names, the already-loaded Windows environment value takes precedence.

## Install

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Commands

All commands use `https://demo-api.binance.com`.

```powershell
.\.venv\Scripts\python.exe -m spot_mvp ping
.\.venv\Scripts\python.exe -m spot_mvp ticker --symbol BTCUSDT
.\.venv\Scripts\python.exe -m spot_mvp account --nonzero-only
.\.venv\Scripts\python.exe -m spot_mvp balances --nonzero-only
.\.venv\Scripts\python.exe -m spot_mvp open-orders --symbol BTCUSDT
```

Validate an order without sending it to the matching engine:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp test-order --symbol BTCUSDT --side BUY --type MARKET --quote-order-qty 20
```

Place an order on the demo API only:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp place-order --symbol BTCUSDT --side BUY --type MARKET --quote-order-qty 20 --yes
```

## Safety Notes

- Keep credentials in local environment variables or an untracked `.env` file.
- Never commit secrets, account identifiers, `.env`, logs, caches, or virtual environment files.
- Use Binance Spot demo keys only unless the project scope is explicitly changed.
- Do not add live trading, mainnet order execution, or real-account integration without an explicit scope change.

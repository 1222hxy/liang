# Liang

Python project for simulated Binance trading experiments using `python-binance`.

This repository is intended for paper trading and Binance Spot Testnet workflows only. Do not connect it to a live Binance account or commit API keys.

## Setup

Create and use the project virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, use the virtual environment Python directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Testnet Credentials

Create a local `.env` file from `.env.example` and paste Binance Spot Testnet credentials only:

```powershell
Copy-Item .env.example .env
```

Required variables:

```text
BINANCE_TESTNET_API_KEY=replace-with-testnet-api-key
BINANCE_TESTNET_API_SECRET=replace-with-testnet-api-secret
```

The `.env` file is ignored by git. Do not put real Binance account keys in this project.

## Spot MVP Usage

Show non-zero Spot Testnet balances:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp account
```

Show a ticker:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp ticker --symbol BTCUSDT
```

Preview a market buy without submitting it:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp order --symbol BTCUSDT --side BUY --type MARKET --quote-quantity 10
```

Submit a real Binance Spot Testnet market buy:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp order --symbol BTCUSDT --side BUY --type MARKET --quote-quantity 10 --confirm-testnet-order
```

Submit a real Binance Spot Testnet limit sell:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp order --symbol BTCUSDT --side SELL --type LIMIT --quantity 0.001 --price 70000 --confirm-testnet-order
```

## Safety Notes

- This code is testnet-only. The Binance client is created with `testnet=True`.
- The CLI has no mainnet mode, no live trading flag, and no configurable production base URL.
- Orders are dry-run previews unless `--confirm-testnet-order` is present.
- A confirmed order can still change your Binance Spot Testnet balances.
- Use Binance Spot Testnet API keys only. Never use mainnet keys here.
- Keep credentials in local environment variables or an untracked `.env` file.
- Never commit secrets, account identifiers, `.env`, logs, caches, or virtual environment files.

## Tests

Run the unit tests with the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m unittest
```

## Dependencies

- `python-binance`
- `python-dotenv`

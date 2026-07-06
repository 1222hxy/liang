# Liang

Minimal Binance Spot MVP for the Binance demo API.

This project is wired to:

```text
https://demo-api.binance.com
```

It does not use `https://testnet.binance.vision`.

## Environment Variables

The project uses product-neutral variable names for Binance demo credentials:

```text
BINANCE_DEMO_API_KEY=replace-with-binance-demo-api-key
BINANCE_DEMO_API_SECRET=replace-with-binance-demo-api-secret
```

Use Binance demo credentials only. Do not use live Binance account credentials in this repository.

These names are intentionally not spot-specific. Binance spot and futures demo/testnet workflows can use the same Binance credential pair for the same environment; this app currently only calls Spot demo endpoints.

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
2. Enter the Binance demo API key.
3. Enter the Binance demo API secret.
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

Account, balance, and order-validation commands use `https://demo-api.binance.com`.
Backtest commands are read-only market-data workflows described below.

```powershell
.\.venv\Scripts\python.exe -m spot_mvp ping
.\.venv\Scripts\python.exe -m spot_mvp ticker --symbol BTCUSDT
.\.venv\Scripts\python.exe -m spot_mvp account --nonzero-only
.\.venv\Scripts\python.exe -m spot_mvp balances --nonzero-only
.\.venv\Scripts\python.exe -m spot_mvp open-orders --symbol BTCUSDT
```

## HftBacktest Spot Replay

The backtest commands are read-only market-data workflows. They do not place
orders and do not use account credentials.

Install the dependencies:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

On Python 3.14 for Windows, HftBacktest 2.4.4 currently declares older
NumPy/Numba constraints than the available wheels. If the `backtest` commands
say HftBacktest is not importable after installing requirements, use the
working local workaround:

```powershell
.\.venv\Scripts\python.exe -m pip install numpy==2.4.6 numba==0.66.0 hftbacktest==2.4.4 --no-deps
```

Download public Spot data and symbol rules:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp backtest fetch-spot-data --symbol BTCUSDT --dataset aggTrades --start-date 2026-07-01 --end-date 2026-07-01 --exchange-info --output-dir data/binance
```

For true order-book replay, collect a current Spot depth/trade feed:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp backtest collect-spot-feed --symbol BTCUSDT --duration-seconds 60 --output data/binance/raw/BTCUSDT-feed.jsonl
```

Convert the collected JSONL to HftBacktest npz format:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp backtest prepare-hft-data --input data/binance/raw/BTCUSDT-feed.jsonl --output data/hft/BTCUSDT-feed.npz
```

Run the first replay probe and report it:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp backtest run --data data/hft/BTCUSDT-feed.npz --output reports/BTCUSDT-bbo.npz --tick-size 0.01 --lot-size 0.00001 --maker-fee 0.001 --taker-fee 0.001
.\.venv\Scripts\python.exe -m spot_mvp backtest report --kind bbo --input reports/BTCUSDT-bbo.npz
```

Run a minimal post-only maker strategy:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp backtest run-tiny-maker --data data/hft/BTCUSDT-feed.npz --output reports/BTCUSDT-tiny-maker.npz --tick-size 0.01 --lot-size 0.00001 --maker-fee 0.001 --taker-fee 0.001 --order-qty 0.0001
.\.venv\Scripts\python.exe -m spot_mvp backtest report --kind strategy --input reports/BTCUSDT-tiny-maker.npz
```

The tiny strategy cancels old quotes each step, then posts one buy at best bid
and one sell at best ask using post-only limit orders. It is a plumbing smoke
test for order simulation, fees, position, and mark-to-market reporting, not a
profitability claim.

Binance REST endpoints and `data.binance.vision` are not full historical Spot
order-book replay sources. The HftBacktest path above uses locally collected
depth/trade JSONL, with an initial REST depth snapshot followed by WebSocket
updates.

## Backtest Analysis Workbench

The web workbench consumes normalized JSON reports under `reports/backtests/`
and local datasets under `data/`. It supports two data paths:

- Binance public kline zip files for UI-facing strategy analysis.
- Local HftBacktest `.npz` feeds for replay analysis.

Prepare Binance kline data explicitly:

```powershell
$env:HTTP_PROXY='http://127.0.0.1:7897'
$env:HTTPS_PROXY='http://127.0.0.1:7897'
.\.venv\Scripts\python.exe -m spot_mvp backtest analysis-data --symbol BTCUSDT --interval 1h --start-date 2026-07-01 --end-date 2026-07-03
```

Generate UI reports from the prepared Binance data:

```powershell
.\.venv\Scripts\python.exe -m spot_mvp backtest analysis-sample --symbol BTCUSDT --interval 1h --start-date 2026-07-01 --end-date 2026-07-03 --initial-capital 10000
```

The web API exposes the same workflow:

- `GET /api/backtests/analysis/datasets`
- `POST /api/backtests/analysis/prepare-data`
- `GET /api/backtests/analysis/runs`
- `GET /api/backtests/analysis/run?path=...`
- `POST /api/backtests/analysis/generate-sample`
- `POST /api/backtests/analysis/run-hft`
- `GET /api/backtests/analysis/export?path=...&format=json|csv`

HftBacktest replay reports are written to `reports/backtests/`; raw recorder
outputs are written to `reports/hft-raw/`. Replay report filenames include
the strategy and replay parameters, so different `maxSteps`, `orderQty`, and
`intervalNs` settings do not overwrite each other.

The frontend API client tries the current origin first and falls back to
`http://127.0.0.1:8000`, which allows the workbench to keep working when it is
served from a static or proxy port.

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
- Use Binance demo keys only unless the project scope is explicitly changed.
- Do not add live trading, mainnet order execution, or real-account integration without an explicit scope change.

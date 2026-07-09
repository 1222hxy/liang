# Liang

Trading workbench with spot, USD-M futures, backtest, and strategy-runtime
workflows. Exchange connectivity defaults to simulated/demo trading.

Exchange access is resolved by `venue + market + mode` through a swappable
adapter registry. Binance is the first adapter. Supported modes are `backtest`,
`demo`, and `live`; network clients cannot be created in `backtest` mode, and
`demo` is the default.

## Environment Variables

Select the venue and mode explicitly when needed:

```text
LIANG_EXCHANGE=binance
LIANG_TRADING_MODE=demo
```

Binance demo credentials use:

```text
BINANCE_DEMO_API_KEY=replace-with-binance-demo-api-key
BINANCE_DEMO_API_SECRET=replace-with-binance-demo-api-secret
```

These names are intentionally not spot-specific. Binance spot and futures demo/testnet workflows can use the same Binance credential pair for the same environment. The app now calls both Spot demo endpoints (`demo-api.binance.com`) and USD-M Futures demo endpoints (`demo-fapi.binance.com`); the same `BINANCE_DEMO_API_KEY`/`BINANCE_DEMO_API_SECRET` pair works for both.

Live mode uses a separate credential pair and is fail-closed:

```text
LIANG_TRADING_MODE=live
LIANG_LIVE_TRADING_ENABLED=true
LIANG_LIVE_CONFIRMATION=ENABLE_LIANG_LIVE_TRADING
LIANG_LIVE_MAX_ORDER_NOTIONAL=1000
LIANG_LIVE_MAX_LEVERAGE=10
BINANCE_LIVE_API_KEY=replace-with-live-api-key
BINANCE_LIVE_API_SECRET=replace-with-live-api-secret
```

Setting `confirm=true` is not enough to authorize a live write. Every live
order or account-changing request must also provide
`liveConfirmation=ENABLE_LIANG_LIVE_TRADING`, and orders remain bounded by the
configured notional and leverage limits. Keep live values in a local `.env` or
shell environment only.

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

## Workbench Manager

`bin\workbench-manager.exe` is a desktop launcher that starts, stops, and
supervises the backend (`uvicorn`) and frontend (`vite`) processes. Its
settings live in `config.toml` at the project root; the file is created with
defaults on first run.

Each of the `[backend]` and `[frontend]` sections accepts:

| Key | Default | Purpose |
| --- | --- | --- |
| `enabled` | `true` | Whether the manager controls this service. |
| `host` / `port` | `127.0.0.1` / `8000`,`7586` | Address the service must open to count as ready. |
| `kill_on_port_conflict` | `false` | If the port is already open, terminate the owner before starting. When `false`, an open port is treated as an external service and left alone. |
| `disable_auto_restart` | `false` | Opt out of automatic restart for this service (see below). |
| `start_timeout_seconds` | `25` | How long to wait for the port to open before failing the start. |
| `stop_timeout_seconds` | `10` | How long to wait for the process to exit and release the port on stop. |
| `workdir` | `.` / `frontend` | Working directory, relative to the project root. |
| `command` / `args` | — | Executable and arguments. `{root}`, `{host}`, `{port}` are substituted. |

**Auto-restart.** By default the manager supervises each service: if a process
exits unexpectedly after having started successfully, it is relaunched with an
exponential backoff (1s, 2s, 4s … capped at 30s). After 8 consecutive failures
the manager gives up and reports a crash loop in the service's last-error field;
start it again manually to retry. Auto-restart only applies to a process that
reached its port at least once, so a misconfigured command fails once instead of
looping. Set `disable_auto_restart = true` under `[backend]` or `[frontend]` to
turn supervision off for that service.

**System tray.** Closing the window hides it to the system tray rather than
quitting, so the manager keeps supervising the services in the background. The
tray icon's menu can reopen the window, start/stop/restart all services, and
truly quit (which stops the managed services first). Left-clicking the tray icon
reopens the window.

**Memory.** The Go layer sets a soft heap limit and periodically returns freed
memory to the OS, so `workbench-manager.exe` itself stays small (tens of MB).
Note the bulk of memory in a running workbench belongs to the child processes it
launches — `node` (Vite dev server) and `python` (uvicorn) — and to the WebView2
runtime that renders this window; those are separate processes and are not
affected by the Go layer's limits. Minimizing to the tray does **not** free the
WebView2 memory (the window is only hidden). To reclaim it, quit from the tray.

`workbenchctl.exe` is a terminal (no-WebView) alternative that manages the same
`config.toml` and shares the same supervision logic; use it when you want the
smallest possible footprint.

## Commands

Account, balance, and order-validation commands use the configured adapter.
With the default configuration they use `https://demo-api.binance.com`.
Backtest commands are read-only market-data workflows described below.

```powershell
.\.venv\Scripts\python.exe -m liang ping
.\.venv\Scripts\python.exe -m liang ticker --symbol BTCUSDT
.\.venv\Scripts\python.exe -m liang account --nonzero-only
.\.venv\Scripts\python.exe -m liang balances --nonzero-only
.\.venv\Scripts\python.exe -m liang open-orders --symbol BTCUSDT
```

## 合约 (USD-M Futures)

The `合约` tab in the workbench is a Binance-style USD-M perpetual futures screen
(hedge/dual-side aware): kline chart + order book, a leverage order ticket
(1–125x, cross/isolated, long/short, limit/market), a positions/open-orders table
with one-click market close, and a margin/wallet overview.

Data sources mirror the spot design:

- **Public market data** (`/api/futures/*` klines, depth, ticker24, mark-price,
  symbols, symbol-info) reads from production `https://fapi.binance.com`.
- **Signed account/order calls** (account, positions, orders, leverage,
  margin-type, position-mode) use the configured futures adapter. Demo mode uses
  `https://demo-fapi.binance.com`; live mode uses the separately gated live
  endpoint and live credentials.
- **Live streams** (`/ws/futures`) connect to `wss://fstream.binancefuture.com`
  first, then fall back to `wss://fstream.binance.com`. The `binancefuture.com`
  host serves the same production stream payloads and is reachable in environments
  where `fstream.binance.com` is blocked.

The order ticket reads the account's actual position mode: it sends
`positionSide=LONG/SHORT` in hedge mode and `BOTH` (with `reduceOnly` on close) in
one-way mode. Orders require `confirm=true`; live writes additionally require the
live confirmation phrase and configured safety limits.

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
.\.venv\Scripts\python.exe -m liang backtest fetch-spot-data --symbol BTCUSDT --dataset aggTrades --start-date 2026-07-01 --end-date 2026-07-01 --exchange-info --output-dir data/binance
```

For true order-book replay, collect a current Spot depth/trade feed:

```powershell
.\.venv\Scripts\python.exe -m liang backtest collect-spot-feed --symbol BTCUSDT --duration-seconds 60 --output data/binance/raw/BTCUSDT-feed.jsonl
```

Convert the collected JSONL to HftBacktest npz format:

```powershell
.\.venv\Scripts\python.exe -m liang backtest prepare-hft-data --input data/binance/raw/BTCUSDT-feed.jsonl --output data/hft/BTCUSDT-feed.npz
```

Run the first replay probe and report it:

```powershell
.\.venv\Scripts\python.exe -m liang backtest run --data data/hft/BTCUSDT-feed.npz --output reports/BTCUSDT-bbo.npz --tick-size 0.01 --lot-size 0.00001 --maker-fee 0.001 --taker-fee 0.001
.\.venv\Scripts\python.exe -m liang backtest report --kind bbo --input reports/BTCUSDT-bbo.npz
```

Run a minimal post-only maker strategy:

```powershell
.\.venv\Scripts\python.exe -m liang backtest run-tiny-maker --data data/hft/BTCUSDT-feed.npz --output reports/BTCUSDT-tiny-maker.npz --tick-size 0.01 --lot-size 0.00001 --maker-fee 0.001 --taker-fee 0.001 --order-qty 0.0001
.\.venv\Scripts\python.exe -m liang backtest report --kind strategy --input reports/BTCUSDT-tiny-maker.npz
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
.\.venv\Scripts\python.exe -m liang backtest analysis-data --symbol BTCUSDT --interval 1h --start-date 2026-07-01 --end-date 2026-07-03
```

Generate UI reports from the prepared Binance data:

```powershell
.\.venv\Scripts\python.exe -m liang backtest analysis-sample --symbol BTCUSDT --interval 1h --start-date 2026-07-01 --end-date 2026-07-03 --initial-capital 10000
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
.\.venv\Scripts\python.exe -m liang test-order --symbol BTCUSDT --side BUY --type MARKET --quote-order-qty 20
```

Place an order in the default demo mode:

```powershell
.\.venv\Scripts\python.exe -m liang place-order --symbol BTCUSDT --side BUY --type MARKET --quote-order-qty 20 --yes
```

## Safety Notes

- Keep credentials in local environment variables or an untracked `.env` file.
- Never commit secrets, account identifiers, `.env`, logs, caches, or virtual environment files.
- Demo trading remains the default mode.
- Live trading requires explicit mode selection, a separate enable flag, a
  confirmation phrase, and configured safety limits.
- Live and demo credentials use separate environment variable names.
- Backtest mode cannot create a network exchange adapter.

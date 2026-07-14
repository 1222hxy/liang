# Liang

> 文档总入口见 [`docs/README.md`](docs/README.md)。遇到实现、路线图和历史材料
> 相互冲突时，按该页的真相优先级判断。

Automated quantitative research workbench for data preparation, strategy
experiments, backtests, validation, scheduled tasks, risk monitoring, and
report audit. The active web frontend is intentionally not a manual spot or
futures trading terminal. Exchange connectivity defaults to simulated/demo
trading and remains behind the backend adapter and safety boundaries.

`liang.backtest.engine.runtime` is the only standard strategy runtime. The old
Spot/Futures runners are frozen compatibility baselines, and HftBacktest is
archived and frozen outside the active product path. See
[`docs/runtime-boundaries.md`](docs/runtime-boundaries.md).

Standard strategy execution now uses one backend-neutral kernel. Bar and L1
run through a Replay Driver; Demo and explicitly gated Live run through a Venue
Driver. All four share the `ctx-v1` lifecycle, canonical order/fill events,
account projection, canonical risk Gate, checkpoint partitions, and report
evidence. A strategy never receives the backend/execution mode and must not
branch on it. New strategies are immutable Strategy Bundles under `strategies/`.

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

Install and validate the React frontend separately:

```powershell
Set-Location frontend
npm install
npm run typecheck
npm run test
npm run build
```

The active frontend uses React 19, TypeScript, Vite, Tailwind CSS 4, and
shadcn/ui. Vite does not define a default host or port in frontend source;
the manager or shell may provide `LIANG_FRONTEND_HOST` and
`LIANG_FRONTEND_PORT`. The retired Vue frontend is frozen under
`archive/frontend-vue-legacy-20260712/frontend` and is not part of the active
build.

## Workbench Manager

`bin\workbench-manager.exe` is a desktop launcher that starts, stops, and
supervises the backend (`uvicorn`), L1 collector, and frontend (`vite`) processes. Its
settings live in `config.toml` at the project root; the file is created with
defaults on first run.

Each of the `[backend]`, `[collector]`, and `[frontend]` sections accepts:

| Key | Default | Purpose |
| --- | --- | --- |
| `enabled` | `true` | Whether the manager controls this service. |
| `host` / `port` | `127.0.0.1` / `8000`,`8010`,`7584` | Address the service must open to count as ready. |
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
looping. Set `disable_auto_restart = true` under any service section to
turn supervision off for that service.

**System tray.** Closing the window hides it to the system tray rather than
quitting, so the manager keeps supervising the services in the background. The
tray icon's menu can reopen the window, start/stop/restart all services, and
truly quit (which stops the managed services first). Left-clicking the tray icon
reopens the window.

**Memory.** The Go layer sets a soft heap limit and periodically returns freed
memory to the OS, so `workbench-manager.exe` itself stays small (tens of MB).
Note the bulk of memory in a running workbench belongs to the child processes it
launches — `node` (Vite dev server) and Python (uvicorn/collector) — and to the WebView2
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

## Exchange Adapters and USD-M Futures

The backend retains adapter-mediated spot and USD-M futures capabilities for
automated execution workflows. The active React frontend does not expose an
exchange-style futures tab, order book, leverage ticket, one-click close, or
other manual trading controls.

Backend data and execution boundaries are:

- **Research public market data** (`/api/futures/*` klines, depth, ticker24,
  mark-price, symbols, symbol-info) reads from production
  `https://fapi.binance.com`. A `LiveRuntimeSession` instead routes both public
  and signed requests through its selected adapter mode; Demo stays on
  `https://demo-fapi.binance.com`.
- **Signed account/order calls** (account, positions, orders, leverage,
  margin-type, position-mode) use the configured futures adapter. Demo mode uses
  `https://demo-fapi.binance.com`; live mode uses the separately gated live
  endpoint and live credentials.
- **Live streams** (`/ws/futures`) connect to `wss://fstream.binancefuture.com`
  first, then fall back to `wss://fstream.binance.com`. The `binancefuture.com`
  host serves the same production stream payloads and is reachable in environments
  where `fstream.binance.com` is blocked.

Automated execution reads the account's actual position mode. The current
order-enabled runtime supports one-way mode only and fails closed when the venue
reports hedge mode or an unknown mode. Orders require `confirm=true`; live writes additionally
require the live confirmation phrase and configured safety limits. Live mode is
off by default.

Run a read-only Demo reconciliation soak without exposing order write methods:

```powershell
.\.venv\Scripts\python.exe -m liang risk demo-soak --duration-seconds 300
```

The command writes a hash-chained EventLog, checkpoint, and summary below
`reports/risk/demo-soak/`. Use `--resume-run <run-directory>` to verify a
checkpoint in a new process before the first venue reconcile unlocks runtime
progress. Add `--user-stream` to require the mode-bound Demo private stream and
its stable REST gap barrier. This workflow never submits or cancels orders.

## Archived HftBacktest Backend

The retained source under `liang/backtest/microstructure/hftbacktest/` is
archived and frozen. It has no active CLI/API run entry point and its optional
dependencies are not installed by `requirements.txt`. Historical source and
reports remain available for reference; new strategy work belongs in
`liang.backtest.engine.runtime`.

## Backtest Analysis Workbench

The web workbench consumes normalized JSON reports under `reports/backtests/`
and local datasets under `data/`. It supports two active data paths:

- Binance public kline zip files for UI-facing strategy analysis.
- Imported CSV kline files.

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

Observed L1 collection and replay:

```powershell
.\build_l1_parquet_helper.ps1
.\.venv\Scripts\python.exe -m liang l1 collect --symbols BTCUSDT
.\.venv\Scripts\python.exe -m liang l1 validate --symbol BTCUSDT
.\.venv\Scripts\python.exe -m liang l1 replay --symbol BTCUSDT
```

See [docs/l1-observed-data-and-matching.md](docs/l1-observed-data-and-matching.md)
for storage guarantees, matching rules, and explicit L1 limitations.
See
[docs/l1-realtime-trading-capability-roadmap.md](docs/l1-realtime-trading-capability-roadmap.md)
for the current capability matrix and the staged path to realtime simulated,
Demo, Live, and Shadow execution.

The web API exposes the same workflow:

- `GET /api/backtests/analysis/datasets`
- `POST /api/backtests/analysis/prepare-data`
- `GET /api/backtests/analysis/runs`
- `GET /api/backtests/analysis/run?path=...`
- `POST /api/backtests/analysis/generate-sample`
- `GET /api/backtests/analysis/export?path=...&format=json|csv`

The frontend API client uses same-origin relative `/api` by default. A deployment
may provide `VITE_API_BASE_URL`; no localhost, host, or port fallback is compiled
into the active frontend.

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

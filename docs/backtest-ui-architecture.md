# Backtest UI Architecture

> **Historical design snapshot.** The active React workbench and its current routes are
> documented in [`system-design/03-frontend.md`](./system-design/03-frontend.md) and
> [`system-design/12-quant-console-frontend.md`](./system-design/12-quant-console-frontend.md).

## Information architecture

The backtest experience is organized as a desktop-first analysis workbench with four clear regions:

1. Control bar
   - Symbol, interval, strategy preset, parameter group
   - Start/end date range
   - Prepare Binance data, generate sample, run HFT replay
   - Refresh, export JSON, export CSV

2. Run browser
   - Recent backtest runs grouped by strategy and parameter set
   - Quick summary for symbol, interval, time range, return, drawdown, trade count
   - Selecting a run swaps the entire analysis context without reloading the page shell

3. Analysis canvas
   - KPI cards for capital, return, risk, execution cost, and trade quality
   - Four chart panels:
     - Price chart with buy/sell markers
     - Equity curve
     - Drawdown curve
     - Trade PnL distribution
   - Each panel exposes hover values and compact legends

4. Trade ledger
   - Sortable, filterable, paginated trade table
   - Expandable trade detail row for full lifecycle and exit reason

## Report schema

The UI does not bind directly to raw engine output. It consumes a normalized `BacktestAnalysisReport` JSON document:

- `reportId`, `reportVersion`, `generatedAt`
- `source`
  - `mode`, `symbol`, `interval`, `timeRange`, `dataFiles`, `notes`
- `strategy`
  - `id`, `name`, `description`, `parameterSetId`, `parameterLabel`, `parameters`
- `summary`
  - `initialCapital`, `finalCapital`, `netProfit`, `totalReturn`, `annualizedReturn`
  - `maxDrawdown`, `maxDrawdownAmount`, `winRate`, `profitFactor`
  - `tradeCount`, `fees`, `slippage`, `timeRange`
- `series`
  - `price`, `equity`, `drawdown`, `pnlDistribution`, `markers`
- `trades`
  - `tradeId`, `entryTime`, `exitTime`, `direction`, `entryPrice`, `exitPrice`
  - `quantity`, `fees`, `slippage`, `pnl`, `holdingMinutes`, `exitReason`
- `meta`
  - `tags`, `engine`, `mock`, `downloadedFrom`

This schema is stable enough for the UI and loose enough for future engine integration. A real backtest engine only needs to emit this contract or a converter into it.

## Frontend component split

- `BacktestWorkbench.vue`
  - Owns page composition and selected report state
- `BacktestControlBar.vue`
  - Data preparation, run generation, HFT replay controls, date range, export actions
- `BacktestRunList.vue`
  - Recent run selector and lightweight summaries
- `BacktestKpiGrid.vue`
  - Summary cards
- `BacktestTimeSeriesChart.vue`
  - Reusable lightweight-charts wrapper for price, equity, and drawdown panels
- `BacktestPnlHistogram.vue`
  - SVG histogram with hover tooltip for per-trade PnL distribution
- `BacktestTradeTable.vue`
  - Sorting, filtering, pagination, row expansion

## Backend structure

- `liang/backtest/analysis.py`
  - Report schema builders
  - Binance kline sample-data ingestion
  - Binance kline data preparation and dataset inventory
  - Historical HftBacktest report normalization
  - Mock data generation
  - Trade/equity metric computation
  - CSV/JSON export helpers
- `liang/api.py`
  - Analysis run list/detail/export/generation endpoints
  - `POST /api/backtests/analysis/prepare-data`
  - `GET /api/backtests/analysis/datasets`
  - Archived `POST /api/backtests/analysis/run-hft` route returns `410 Gone`
- `liang/cli.py`
  - `backtest analysis-data` to download and validate Binance kline zips
  - `backtest analysis-sample` for UI report generation from Binance or mock data

## Data preparation

The UI has an explicit `Prepare data` action so data downloads are not hidden inside report generation. It calls:

```http
POST /api/backtests/analysis/prepare-data
```

with `symbol`, `interval`, `startDate`, and `endDate`. The backend downloads daily public kline zip files into:

```text
data/binance/klines/<SYMBOL>/<INTERVAL>/
```

Each zip is opened and parsed once so the response can report `fileCount`, `barCount`, and dataset inventory. The same operation is available from the CLI:

```powershell
.\.venv\Scripts\python.exe -m liang backtest analysis-data --symbol BTCUSDT --interval 1h --start-date 2026-07-01 --end-date 2026-07-03
```

## Archived HftBacktest reports

New HftBacktest runs are frozen and `POST /api/backtests/analysis/run-hft`
returns `410 Gone`. The report normalization code remains only so historical
artifacts can still be inspected.

HFT recorder rows can arrive at sub-second granularity while lightweight-charts requires unique ascending timestamps. The analysis layer aggregates HFT records into one OHLC/equity/drawdown point per second and compacts dense buy/sell markers before returning the report.

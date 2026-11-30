# LiangQuant

**End-to-End Quantitative Research, Validation & Risk-Gated Execution Workbench**

[![CI](https://github.com/1222hxy/liang/actions/workflows/ci.yml/badge.svg)](https://github.com/1222hxy/liang/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](requirements.txt)
[![Go 1.22+](https://img.shields.io/badge/Go-1.22%2B-00ADD8?logo=go&logoColor=white)](go.mod)
[![React 19 + TypeScript](https://img.shields.io/badge/React-19%20%2B%20TS-61DAFB?logo=react&logoColor=black)](frontend/package.json)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

English | [简体中文](README.zh-CN.md) | [Documentation Index](docs/README.md)

---

**LiangQuant** (Python package `liang`) is an automated quantitative research and execution platform covering **market data ingestion, immutable strategy packaging, bar & L1 order-book backtesting, out-of-sample overfitting validation, independent pre-trade risk enforcement, and multi-process orchestration**.

Rather than a manual retail trading terminal, LiangQuant is engineered as a **research-to-simulation infrastructure workbench**: strategies are authored once against a backend-neutral `ctx-v1` interface and execute identically across **Bar Replay, L1 Order-Book Replay, Demo Venue, and explicitly gated Live Venue** drivers.

---

## Architecture Overview

```mermaid
flowchart TB
    subgraph UI["Research Workbench (React 19 + TypeScript + Vite)"]
        W1["Overview & Experiments"]
        W2["Strategy Bundles & Quick Test"]
        W3["Reports, Validation & Risk Audit"]
    end

    subgraph ORCH["Process Orchestration (Go)"]
        MGR["workbench-manager / workbenchctl<br/>Exponential-backoff supervision + memory governance"]
        L1GO["cmd/l1-parquet<br/>High-throughput L1 Parquet bridge"]
    end

    subgraph API["Modular FastAPI Layer (liang/api/)"]
        R1["routes/backtests.py & jobs.py<br/>Async jobs + SSE progress stream"]
        R2["routes/market.py & routes/trading.py<br/>Adapter-mediated market & order APIs"]
        R3["risk/api.py<br/>Risk state, decisions & evidence"]
    end

    subgraph CORE["Unified Strategy & Risk Kernel (liang/)"]
        SB["Immutable Strategy Bundles<br/>strategy.toml + strategy.py + tests/"]
        RT["Unified Runtime Kernel (ctx-v1)<br/>Shared Account Projection + Order State Machine"]
        RG["Canonical Risk Gate & Ledger<br/>Pre-trade sizing + reservations + Hash-chained EventLog"]
        VAL["Validation Suite<br/>Purged/Embargoed Walk-Forward + Monte Carlo + Sensitivity + PBO"]
    end

    subgraph DRIVERS["Execution & Data Boundaries"]
        D1["Replay Drivers<br/>DuckDB Bar Warehouse & Observed L1 Parquet"]
        D2["Swappable Venue Adapters<br/>Binance Spot / USD-M Futures (Demo default; Live fail-closed)"]
    end

    UI -->|"/api & SSE"| API
    MGR -.->|"Supervises :8000 / :8010 / :7584"| API
    API --> CORE
    SB --> RT
    RT <--> RG
    VAL --> RT
    RT --> D1
    RT --> D2
    D1 <--> L1GO
```

---

## Key Engineering Highlights

- **Single Backend-Neutral Strategy Kernel (`liang/backtest/engine/runtime/`)**
  Bar replay, L1 order-book replay, Demo venue, and Live venue all share the `ctx-v1` lifecycle, canonical order/fill events, account projection, checkpoint partitions, and report evidence. Strategies never branch on execution mode and are frozen as immutable SHA-256 **Strategy Bundles** (`strategies/`).
- **Out-of-Sample & Overfitting Validation Suite (`liang/backtest/validation/`)**
  Built-in robustness verification beyond raw backtest PnL: rolling/anchored **Walk-Forward** validation with `purge_bars` and `embargo_bars` leakage guards, **Parameter Sensitivity**, **Cost Stress Testing**, **Monte Carlo** (trade-order shuffle, block bootstrap, resample), and **Probability of Backtest Overfitting (PBO) / Deflated Sharpe Ratio (DSR)**.
- **Fail-Closed Independent Risk Kernel & Crash Recovery (`liang/risk/`)**
  Pre-trade **Risk Gate** with dynamic budget sizing, atomic **Risk Ledger** reservations, tamper-evident **Hash-chained `EventLog`**, and startup recovery locks that block order progression until venue reconciliation succeeds. Live trading is **OFF by default** and requires explicit mode selection, enable flags, a confirmation phrase, and hard notional/leverage caps.
- **Multi-Language Performance & Operations (`cmd/`, `internal/`, `frontend/`)**
  - **Go**: `cmd/l1-parquet` Parquet I/O helper for observed L1 feeds and `cmd/workbench-manager` / `cmd/workbenchctl` service supervisor with exponential backoff auto-restart.
  - **DuckDB + Parquet**: Monthly partitioned ZSTD bar warehouse (`liang/backtest/warehouse.py`) with staged bulk ingestion and exact multi-timeframe resampling.
  - **React 19 + TypeScript**: Research-only audit console (Lightweight Charts, Recharts, TanStack Query/Table, Zod schemas).

---

## Workbench Preview

| Research Overview & Risk Audit | Backtest Report & Validation Suite |
| :---: | :---: |
| ![Overview Workbench](docs/assets/workbench-overview.png) | ![Report and Validation](docs/assets/workbench-report.png) |

---

## 60-Second Offline Quickstart (Zero API Keys Required)

You can run the complete data quality audit, immutable Strategy Bundle backtest, Risk Gate enforcement, and out-of-sample validation pipeline locally with **no exchange credentials and no internet access**:

```powershell
# 1. Create virtual environment and install Python dependencies
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. (Optional) Build the Go L1 Parquet helper for L1 tests & benchmarks
go build -o bin\l1-parquet.exe .\cmd\l1-parquet

# 3. Run the zero-API-key offline research & validation demo
.\.venv\Scripts\python.exe scripts\run_offline_demo.py
```

The demo evaluates [`strategies/btc-donchian-atr`](strategies/btc-donchian-atr) on the bundled [`examples/sample_data/BTCUSDT-4h-sample.csv`](examples/sample_data/BTCUSDT-4h-sample.csv) dataset and persists normalized JSON reports into `reports/backtests/` for immediate inspection in the React workbench.

### Launch the Web Workbench

```powershell
# Terminal 1: FastAPI backend (port 8000)
.\.venv\Scripts\python.exe -m uvicorn liang.api:app --host 127.0.0.1 --port 8000

# Terminal 2: React 19 frontend (port 7584)
Set-Location frontend
npm install
$env:LIANG_FRONTEND_HOST="127.0.0.1"; $env:LIANG_FRONTEND_PORT="7584"
npm run dev
```

Or supervise all three services (backend `8000`, L1 collector `8010`, frontend `7584`) via the Go process manager configured in [`config.toml`](config.toml):

```powershell
.\build_workbench_manager.ps1
.\bin\workbenchctl.exe start
```

---

## Reproducible Performance Benchmarks

Run `.\.venv\Scripts\python.exe scripts\benchmark_engine.py` to reproduce on your machine.  
Measured on **Python 3.14.6 / Windows 11 (AMD64)**:

| Benchmark | Workload | Latency / Time | Throughput |
| --- | --- | --- | --- |
| Unified Runtime Bar Backtest (`btc-donchian-atr` + Risk Gate) | 2,000 bars | 4,923.3 ms | 406 bars/s |
| Canonical Risk Gate (`evaluate_and_reserve`) | 2,000 evaluations | P50 104.6 us / P99 239.6 us | 8,765 evals/s |
| DuckDB Bar Warehouse (ZSTD Parquet write + 1h resample) | 10,000 1m bars | write 597.0 ms / resample 37.2 ms | 16,750 rows/s |
| Go `l1-parquet` Helper (Parquet write + read round-trip) | 10,000 L1 events | write 1,523.5 ms / read 244.6 ms | 5,656 events/s |

---

## Repository Structure

```text
liang/
├── liang/
│   ├── api/                 # Modular FastAPI app (schemas, helpers, normalizers, jobs, routes/)
│   ├── backtest/
│   │   ├── analysis/        # Dataset ingestion, metrics, simulation, reporting & bundle runners
│   │   ├── engine/runtime/  # Backend-neutral ctx-v1 strategy runtime & liquidity matching
│   │   ├── validation/      # Walk-Forward, Monte Carlo, Sensitivity, Stress & Overfitting (PBO)
│   │   └── warehouse.py     # DuckDB + ZSTD Parquet monthly bar store
│   ├── exchange/            # Swappable venue/market/mode adapter registry & live safety rails
│   ├── marketdata/l1/       # Observed L1 collector, quality validator & Go Parquet bridge
│   ├── risk/                # Canonical Risk Gate, Ledger, Contracts, Evidence & State Machine
│   └── strategy_bundles/    # Immutable Strategy Bundle manifest, freezing & loader
├── cmd/ & internal/         # Go l1-parquet CLI and workbench-manager / workbenchctl supervisor
├── frontend/                # React 19 + TypeScript + Vite + Tailwind CSS 4 research console
├── strategies/              # Immutable ctx-v1 Strategy Bundles (btc-donchian-atr, example-sma-cross)
├── examples/sample_data/    # Bundled offline CSV dataset for zero-config demos
├── scripts/                 # Offline demo, benchmark suite, and documentation verifier
├── tests/                   # Automated pytest suite (980+ tests covering engine, risk, API, L1)
└── docs/                    # Architecture specifications and runtime contracts
```

---

## Testing & Quality Gates

```powershell
# Python lint, doc-link verification, and full pytest suite
.\.venv\Scripts\python.exe -m ruff check liang tests scripts strategies
.\.venv\Scripts\python.exe scripts\check_docs.py
.\.venv\Scripts\python.exe -m pytest -q

# Go core package verification
go vet ./internal/... ./cmd/l1-parquet/...
go test -v ./internal/... ./cmd/l1-parquet/...

# Frontend typecheck, lint, unit tests, and build
Set-Location frontend
npm run typecheck && npm run lint && npm run test && npm run build
```

---

## Exchange Connectivity & Safety Boundaries

- **Demo Mode is the Default**: `LIANG_EXCHANGE=binance`, `LIANG_TRADING_MODE=demo` (`demo-api.binance.com` / `demo-fapi.binance.com`). Copy [`.env.example`](.env.example) to `.env` for local credentials; never commit secrets.
- **Backtest Isolation**: Network exchange clients cannot be instantiated in `backtest` mode.
- **Live Mode is Fail-Closed**: Mainnet execution requires explicit `LIANG_TRADING_MODE=live`, `LIANG_LIVE_TRADING_ENABLED=true`, `LIANG_LIVE_CONFIRMATION=ENABLE_LIANG_LIVE_TRADING`, separate live credentials, and configured notional/leverage limits (`LIANG_LIVE_MAX_ORDER_NOTIONAL`, `LIANG_LIVE_MAX_LEVERAGE`).
- **Read-Only Demo Soak**: Verify crash recovery and private-stream reconciliation without order writes via:

```powershell
.\.venv\Scripts\python.exe -m liang risk demo-soak --duration-seconds 300
```

---

## License

Released under the [MIT License](LICENSE).

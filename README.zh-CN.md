# LiangQuant

**全链路量化研究、防过拟合验证与独立风控执行工作台**

[![CI](https://github.com/1222hxy/liang/actions/workflows/ci.yml/badge.svg)](https://github.com/1222hxy/liang/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](requirements.txt)
[![Go 1.22+](https://img.shields.io/badge/Go-1.22%2B-00ADD8?logo=go&logoColor=white)](go.mod)
[![React 19 + TypeScript](https://img.shields.io/badge/React-19%20%2B%20TS-61DAFB?logo=react&logoColor=black)](frontend/package.json)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[English](README.md) | 简体中文 | [文档中心](docs/README.md)

---

**LiangQuant**（Python 包名 `liang`）是一套面向策略研发到仿真/实盘落地的自动化量化平台，覆盖 **多源行情清洗入库、不可变策略包（Strategy Bundle）、Bar 与 L1 订单簿回测、防数据泄露验证套件、独立交易前风控内核与跨进程编排** 完整工程链路。

与手工下单终端不同，LiangQuant 聚焦**研究与系统工程基础设施**：策略基于后端无关的 `ctx-v1` 接口编写一次，即可在不修改业务代码的前提下无缝运行于 **Bar 回放、L1 订单簿回放、Demo 模拟盘与显式门控 Live 实盘** 四类驱动之上。

---

## 系统架构

```mermaid
flowchart TB
    subgraph UI["量化研究工作台 (React 19 + TypeScript + Vite)"]
        W1["总览与实验任务中心"]
        W2["Strategy Bundle 与快速回测"]
        W3["报告分析、验证套件与风控审计"]
    end

    subgraph ORCH["多进程编排与高性能存储组件 (Go)"]
        MGR["workbench-manager / workbenchctl<br/>指数退避自动重启 + 内存治理"]
        L1GO["cmd/l1-parquet<br/>L1 行情 Parquet 读写桥接"]
    end

    subgraph API["模块化 FastAPI 服务层 (liang/api/)"]
        R1["routes/backtests.py & jobs.py<br/>异步任务编排 + SSE 实时进度流"]
        R2["routes/market.py & routes/trading.py<br/>经适配器与安全门控的行情/账户路由"]
        R3["risk/api.py<br/>风控状态、决策规则与证据链查询"]
    end

    subgraph CORE["统一策略执行与独立风控内核 (liang/)"]
        SB["不可变 Strategy Bundle<br/>strategy.toml + strategy.py + tests/"]
        RT["统一策略运行时 (ctx-v1)<br/>共享账户投影 + 订单状态机"]
        RG["规范化 Risk Gate 与预占账本<br/>动态仓位裁剪 + 资金预占 + Hash-chained EventLog"]
        VAL["防过拟合验证套件<br/>Purged/Embargoed Walk-Forward + 蒙特卡洛 + 敏感性 + PBO"]
    end

    subgraph DRIVERS["执行与数据边界"]
        D1["回放驱动<br/>DuckDB 月度 Bar 仓库与实测 L1 Parquet"]
        D2["可插拔交易所适配器<br/>Binance 现货 / USD-M 永续（默认 Demo，Live fail-closed）"]
    end

    UI -->|"/api 与 SSE"| API
    MGR -.->|"守护 :8000 / :8010 / :7584"| API
    API --> CORE
    SB --> RT
    RT <--> RG
    VAL --> RT
    RT --> D1
    RT --> D2
    D1 <--> L1GO
```

---

## 核心工程亮点

- **后端无关统一策略内核（`liang/backtest/engine/runtime/`）**
  Bar 回测、L1 订单簿回放、Demo 模拟盘与 Live 实盘共享同一套 `ctx-v1` 生命周期、规范化订单/成交事件、账户状态投影、Checkpoint 分区与审计报告证据。策略代码无法感知或分支判断执行模式，并以 SHA-256 冻结为不可变 **Strategy Bundle**（`strategies/`）。
- **系统化防过拟合验证套件（`liang/backtest/validation/`）**
  超越单一回测收益率，提供带 `purge_bars` / `embargo_bars` 隔离区的滚动 **Walk-Forward 样本外验证**、**参数敏感性分析**、**手续费/滑点压力测试**、**蒙特卡洛仿真**（交易顺序打乱、区块自助法 Block Bootstrap、重采样）及 **回测过拟合概率（PBO）/ Deflated Sharpe Ratio（DSR）**。
- **Fail-Closed 独立风控内核与崩溃恢复（`liang/risk/`）**
  订单前 **Risk Gate** 支持动态风险预算裁剪、原子化 **Risk Ledger** 资金预占、不可篡改的 **Hash-chained `EventLog`**，以及进程崩溃重启后的恢复锁（完成首次交易所对账前严格阻塞新单）。实盘交易默认关闭，必须同时满足显式模式、开关、确认短语及单笔名义金额/杠杆硬上限。
- **Python + Go + React 多语言协同架构**
  - **Go**：`cmd/l1-parquet` 负责 L1 高频事件 Parquet 读写，`cmd/workbench-manager` / `cmd/workbenchctl` 提供服务编排与指数退避自动拉起。
  - **DuckDB + Parquet**：月度分区 ZSTD 压缩 Bar 仓库（`liang/backtest/warehouse.py`），采用分阶段批量入库与精确多周期重采样。
  - **React 19 + TypeScript**：专注科研与风控审计的可视化工作台（Lightweight Charts、Recharts、TanStack Query/Table、Zod 校验）。

---

## 工作台界面预览

| 量化总览与风控审计 | 回测报告与防过拟合验证 |
| :---: | :---: |
| ![量化总览工作台](docs/assets/workbench-overview.png) | ![回测报告与验证面板](docs/assets/workbench-report.png) |

---

## 60 秒零配置离线体验（无需交易所 API Key）

无需配置任何 Binance 密钥或网络代理，克隆仓库后即可离线跑通完整的数据质量审计、Strategy Bundle 回测、Risk Gate 风控校验与样本外验证流水线：

```powershell
# 1. 创建虚拟环境并安装 Python 依赖
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. （可选）编译 Go L1 Parquet 助手（用于 L1 测试与性能基准）
go build -o bin\l1-parquet.exe .\cmd\l1-parquet

# 3. 一键运行零 API Key 离线研究与验证 Demo
.\.venv\Scripts\python.exe scripts\run_offline_demo.py
```

脚本会使用内置示例数据集 [`examples/sample_data/BTCUSDT-4h-sample.csv`](examples/sample_data/BTCUSDT-4h-sample.csv) 驱动 [`strategies/btc-donchian-atr`](strategies/btc-donchian-atr) 策略包，并在 `reports/backtests/` 生成标准化报告，启动前端工作台即可直接查看交互图表。

### 启动前后端工作台

```powershell
# 终端 1：启动 FastAPI 后端（端口 8000）
.\.venv\Scripts\python.exe -m uvicorn liang.api:app --host 127.0.0.1 --port 8000

# 终端 2：启动 React 19 前端（端口 7584）
Set-Location frontend
npm install
$env:LIANG_FRONTEND_HOST="127.0.0.1"; $env:LIANG_FRONTEND_PORT="7584"
npm run dev
```

也可通过 [`config.toml`](config.toml) 配置 Go 进程编排器，统一托管后端（`8000`）、L1 采集器（`8010`）与前端（`7584`）：

```powershell
.\build_workbench_manager.ps1
.\bin\workbenchctl.exe start
```

---

## 可复现性能基准（Benchmark）

运行 `.\.venv\Scripts\python.exe scripts\benchmark_engine.py` 可在本机直接复现。  
以下为 **Python 3.14.6 / Windows 11 (AMD64)** 实测结果：

| 基准项 | 测试负载 | 耗时 / 延迟 | 吞吐量 |
| --- | --- | --- | --- |
| 统一内核 Bar 回测（`btc-donchian-atr` + Risk Gate） | 2,000 根 K 线 | 4,923.3 ms | 406 bars/s |
| 规范化风控 Gate（`evaluate_and_reserve`） | 2,000 次评估 | P50 104.6 us / P99 239.6 us | 8,765 evals/s |
| DuckDB Bar 仓库（ZSTD Parquet 写入 + 1h 重采样） | 10,000 条 1m K 线 | 写入 597.0 ms / 重采样 37.2 ms | 16,750 rows/s |
| Go `l1-parquet` 助手（Parquet 写入 + 读取往返） | 10,000 条 L1 事件 | 写入 1,523.5 ms / 读取 244.6 ms | 5,656 events/s |

---

## 自动化测试与质量门禁

```powershell
# Python 代码检查、文档断链校验与全量 pytest 测试
.\.venv\Scripts\python.exe -m ruff check liang tests scripts strategies
.\.venv\Scripts\python.exe scripts\check_docs.py
.\.venv\Scripts\python.exe -m pytest -q

# Go 核心包检查与单测
go vet ./internal/... ./cmd/l1-parquet/...
go test -v ./internal/... ./cmd/l1-parquet/...

# 前端类型检查、Lint、单测与生产构建
Set-Location frontend
npm run typecheck && npm run lint && npm run test && npm run build
```

---

## 安全与实盘边界说明

- **默认模拟盘模式**：`LIANG_EXCHANGE=binance`、`LIANG_TRADING_MODE=demo`（仅连接 Binance Demo 端点）。密钥仅存放于本地未跟踪的 `.env` 文件（参考 [`.env.example`](.env.example)）。
- **回测网络隔离**：`backtest` 模式下物理禁止创建任何网络交易所客户端。
- **实盘 Fail-Closed 门控**：必须显式启用 `LIANG_TRADING_MODE=live`、`LIANG_LIVE_TRADING_ENABLED=true`、`LIANG_LIVE_CONFIRMATION=ENABLE_LIANG_LIVE_TRADING`，并提供独立实盘密钥与单笔名义金额/杠杆硬限制。
- **只读 Demo 对账演练**：可通过 `.\.venv\Scripts\python.exe -m liang risk demo-soak --duration-seconds 300` 验证无下单写入的崩溃恢复与对账闭环。

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。

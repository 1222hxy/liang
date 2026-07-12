# 01 · 后端导航与契约边界

最后核对：2026-07-12

本文提供后端入口和维护边界，不复制随代码频繁变化的完整路由表。原子能力及限制
见 [`backend-capability-inventory.md`](../backend-capability-inventory.md)，实际契约以
`liang/api.py`、请求模型、normalize 函数和测试为准。

## 1. 主要模块

| 位置 | 职责 |
|---|---|
| `liang/api.py` | FastAPI app、HTTP/WS、任务注册表、文件边界和 DTO |
| `liang/cli.py` | `python -m liang` 命令和 adapter 介导的账户/订单操作 |
| `liang/exchange/` | mode、market、adapter registry 和 live safety |
| `liang/spot_adapter.py` | Binance Spot 的首个 adapter 实现 |
| `liang/futures_adapter.py` | Binance USD-M Futures 的首个 adapter 实现 |
| `liang/binance_gateway.py` / `futures_gateway.py` | 公共行情读取与响应归一化辅助 |
| `liang/backtest/` | 数据准备、runtime、兼容 runner、验证和报告 |
| `liang/marketdata/` | Bar 仓库、L1 采集、存储、校验和回放数据 |
| `liang/local_strategies.py` | `strategies/*.py` 发现、元数据与本地运行记录 |

## 2. API 分组

| 前缀 | 当前用途 |
|---|---|
| `/api/health` | mode、environment、venue、adapter readiness 和凭证布尔状态 |
| `/api/market/*` | Spot 公共行情、symbol 信息、深度和成交 |
| `/ws/market` | Spot 公共行情流 |
| `/api/account/*`、`/api/orders/*` | adapter 介导的 Spot 账户与订单 |
| `/api/futures/*` | USD-M 公共行情、账户、仓位、订单与账户设置 |
| `/ws/futures` | USD-M 公共行情流 |
| `/api/backtests*` | 后台任务、状态、SSE、取消、验证和结果 |
| `/api/backtests/analysis/*` | 报告、数据准备、CSV、导出和冻结入口 |
| `/api/backtests/strategies`、`/api/strategies/local*` | 内置/本地策略和运行历史 |
| `/api/backtests/playground/defaults` | Quick Test 参数默认值 |
| `/api/market-data/bars/*` | 1m Bar 仓库同步 |
| `/api/market-data/l1/*` | L1 inventory、校验和 collector 控制 |

不要在文档中手抄全部路由和行号；改 API 时以 `@app.*` 定义和
`frontend/src/lib/api/endpoints.ts` 的调用点做双向核对。

## 3. Exchange adapter 与安全

`ExchangeAdapterRegistry` 用 `(venue, market)` 注册工厂，解析时再传入
`TradingMode`。默认 registry 注册 Binance Spot 与 USD-M Futures，但业务层只应看到
venue-neutral 契约。

- 未配置 mode 时为 `demo`。
- `backtest` mode 拒绝创建网络 adapter。
- `live` mode 在 adapter 创建前校验 enable、确认短语和正数安全上限。
- Live 写操作再次校验 `liveConfirmation`、order notional 和 leverage；不能只依赖
  进程启动时的一次确认。
- Demo 与 live 使用不同环境变量和凭证，不允许自动回退或混用。

公共行情接口不代表交易授权。任何 signed write 都必须走 adapter 和风险门；Agent
未经用户显式授权也不得主动调用 live 主网。

## 4. 回测任务与文件安全

`POST /api/backtests` 使用进程内 `asyncio` task 执行，SSE 会先回放已有事件再推送新
事件。任务可查询、取消和在终态删除，但注册表、队列和事件尚不跨进程持久化，后端
重启会丢失任务状态。

报告、CSV、数据集和导出路径必须经过受控根目录与 path traversal 校验。不要把客户端
路径直接交给 `Path` 打开，也不要返回本机绝对路径作为公开契约。

HftBacktest 相关执行 API 固定返回 `410 Gone`。保留的源码和历史数据不是可重新接线
的隐藏入口。

## 5. CLI

当前一级命令包括：

```text
ping  ticker  account  balances  open-orders  test-order  place-order
backtest  l1  bars
```

查看精确参数：

```powershell
.\.venv\Scripts\python.exe -m liang --help
.\.venv\Scripts\python.exe -m liang backtest --help
.\.venv\Scripts\python.exe -m liang l1 --help
.\.venv\Scripts\python.exe -m liang bars --help
```

账户和订单命令使用当前 adapter 配置；不要把命令示例理解成 live 授权。

## 6. 修改契约时

1. 更新 Pydantic 请求/响应和 normalize 边界。
2. 保持前端 camelCase 契约，后端内部可用 snake_case。
3. 同步 `frontend/src/lib/api/endpoints.ts`、`queries.ts`、`schemas/` 和消费页面。
4. 补 Python API 测试与前端 schema/query 测试。
5. 若能力状态变化，同步后端能力清单和对应专题文档。

详细操作见 [06-playbooks.md](./06-playbooks.md)。

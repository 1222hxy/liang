# 00 · 系统总览

最后核对：2026-07-13

## 1. 产品边界

Liang 是单机、单用户的自动化量化研究工作台，主流程是：

```text
公共/本地数据 -> 本地 Python 策略 -> 回测与验证任务 -> 规范化报告 -> 审计与比较
                                |
                                +-> 显式配置后的 Demo/Live 自动执行边界
```

当前 React 前端服务于研究和自动任务，不是人工交易终端。后端仍保留 adapter
介导的 Spot 与 USD-M 数据、账户和订单能力，供自动化执行与兼容调用使用。

项目已决定转型为 NautilusTrader 之上的策略研究、风险政策、编排和审计产品层。
当前自研 runtime 尚是实际运行路径，但已冻结通用功能扩展；NautilusTrader 尚未成为
项目依赖或默认后端。目标架构与迁移门见
[14-runtime-platform-transition.md](./14-runtime-platform-transition.md)。

## 2. 硬约束

- Exchange 访问必须经过可替换 adapter；上层不能依赖 Binance 原始对象或字段。
- mode 支持 `backtest`、`demo`、`live`，默认 `demo`；`backtest` 不创建网络 adapter。
- Live 默认关闭。真实凭证、主网连接和真实订单必须由用户显式启用，并通过 live
  enable、确认短语、单次写确认、notional 和 leverage 上限。
- 当前策略缺陷和迁移支持仍在 `liang/backtest/engine/runtime/`，但不再增加通用内核
  功能。旧 Spot/Futures runner 是冻结兼容基线；HftBacktest 源码归档冻结。
- 目标运行时只能通过可替换 `RuntimeProvider` 接入；上层不得依赖 NautilusTrader
  或 Binance 原始对象。
- 凭证、`.env`、数据、报告、日志、缓存、虚拟环境和构建产物不得提交。

## 3. 架构与进程

| 层 | 技术与入口 | 职责 |
|---|---|---|
| Product frontend | `frontend/`，React 19 / TypeScript / Vite | 策略、数据、实验、任务、报告、设置 |
| Backend | `liang/api.py`，FastAPI / uvicorn | HTTP、WebSocket、任务、报告、adapter 边界 |
| Current legacy runtime | `liang/backtest/engine/runtime/` | 当前 `ctx.*`、回测和有限 Demo/Live；冻结扩展，供兼容与迁移 |
| Target runtime provider | 规划中的 `liang/runtime/` | 隔离 NautilusTrader 与 legacy backend，输出稳定能力、事件和报告 |
| Market data | `liang/marketdata/`、`liang/backtest/` | Bar 仓库、L1、数据准备与回放 |
| Orchestration | `cmd/`、`internal/manager/` | GUI/TUI 管理器和子进程监管 |

`config.toml` 是管理器服务配置的事实源：

| Service | 默认地址 | 默认入口 |
|---|---|---|
| Backend | `127.0.0.1:8000` | `.\.venv\Scripts\python.exe -m uvicorn liang.api:app ...` |
| L1 collector | `127.0.0.1:8010` | `.\.venv\Scripts\python.exe -m liang.marketdata.l1.daemon ...` |
| Frontend | `127.0.0.1:7584` | `npm.cmd run dev`，工作目录 `frontend/` |

管理器 GUI 自身也有一个独立的 Wails 前端；它和 `frontend/` React 产品前端不是
同一个应用。

## 4. 策略与回测边界

标准策略通过 `RuntimeContext` 读取 `ctx.data`、`ctx.account`、`ctx.positions`、
`ctx.orders`、`ctx.universe`、`ctx.state` 和 `ctx.scheduler`。聚宽风格脚本 façade
最终仍进入同一 runtime。

Bar runtime 支持多标的组合、订单生命周期、风险、合约账务、动态 active universe、
受控目标仓位/逐 symbol 杠杆、调度和 checkpoint。L1 replay 与 Demo/Live session 的能力面更窄，尤其仍有单标的、
订单类型和恢复能力限制；精确矩阵以 `docs/runtime-boundaries.md` 与
`docs/backend-capability-inventory.md` 为准。

旧 declarative Spot/Futures presets 仍可能由分析分发器送入兼容 runner。共享报告
schema 不代表共享事件循环或账本。

## 5. 数据与报告

- 本地 1m Bar 仓库位于 `data/` 下，向上重采样供策略和回测使用。
- L1 collector 保存可校验的 observed data/feature 数据集；回放只能声明 L1 可见范围
  内的撮合真实性。
- 报告写入 `reports/backtests/`，前端只消费规范化报告，不直接绑定引擎内部对象。
- `data/` 和 `reports/` 都是本地产物，不进入版本库。

## 6. 文档入口

- 全部文档分类：[`docs/README.md`](../README.md)
- 转型目标与迁移门：[14-runtime-platform-transition.md](./14-runtime-platform-transition.md)
- 当前策略执行所有权：[`runtime-boundaries.md`](../runtime-boundaries.md)
- `ctx` 策略接口：[`ctx/README.md`](../ctx/README.md)
- 后端能力底账：[`backend-capability-inventory.md`](../backend-capability-inventory.md)
- React 前端：[03-frontend.md](./03-frontend.md)
- 进程编排：[04-orchestration.md](./04-orchestration.md)

旧 Vue 人工交易页相关的 09/10 文档属于历史材料，不代表当前产品范围。

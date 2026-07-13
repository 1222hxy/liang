# 02 · 回测、验证与报告

最后核对：2026-07-13

策略运行时所有权以 [`runtime-boundaries.md`](../runtime-boundaries.md) 为准；本文说明
活跃回测产品链路。报告字段的实际定义以 `liang/backtest/analysis.py`、前端 Zod schema
和测试为准。

> 转型说明：项目已选择 NautilusTrader 作为目标交易运行时，但尚未接入。以下内容仍
> 准确描述当前实现；`engine/runtime/` 已冻结通用能力扩展，只用于兼容、缺陷修复和
> 迁移对照。目标架构和 T0-T8 迁移门见
> [运行时平台转型](./14-runtime-platform-transition.md)。

## 1. 三类执行路径

| 路径 | 状态 | 用途 |
|---|---|---|
| `engine/runtime/` | 当前 legacy 标准，冻结扩展 | 原生 `ctx.*` 与脚本 façade，供当前调用、兼容和迁移 oracle |
| `engine/runner.py` | 冻结兼容 | 既有 declarative Spot presets 和回归基线 |
| `engine/futures/runner.py` | 冻结兼容 | 既有 declarative Futures presets 和回归基线 |
| `microstructure/hftbacktest/` | 归档冻结 | 历史研究源码，无活跃 CLI/API 运行入口 |

分析分发器仍可把旧 presets 送进兼容 runner；迁移必须逐策略做 golden comparison，不能
因为报告 shape 相同就假定账本和事件循环相同。

## 2. 标准 runtime 能力

Bar runtime 当前包括下一根 bar 因果成交、多标的共享 cross-margin、历史 funding、
mark price、leverage bracket、保守 bar 强平、共享流动性、条件/跟踪订单、动态 active
universe、目标仓位/组合命令、逐 symbol 杠杆、调度、指标、事件审计和 JSON
checkpoint/resume。

能力不是跨 backend 自动等价：

- Bar replay 支持的订单面最宽，包括 trailing stop。
- Observed L1 replay 只使用可观察 BBO/trade 流动性，不声明 L2、隐藏量或完整合约账务。
- Demo/Live runtime 当前是单 symbol、REST polling 的有限路径，只接受 `MARKET`、
  `LIMIT`，不能称为无人值守生产闭环。

精确矩阵见 [`runtime-boundaries.md`](../runtime-boundaries.md) 和
[`backend-capability-inventory.md`](../backend-capability-inventory.md)。

## 3. 任务生命周期

`POST /api/backtests` 创建进程内后台任务。任务提供：

- 列表与状态：`GET /api/backtests`、`/{id}/status`
- 事件流：`GET /api/backtests/{id}/stream`
- 结果：`GET /api/backtests/{id}/result`
- 取消：`POST /api/backtests/{id}/cancel`
- 终态删除：`DELETE /api/backtests/{id}`

任务事件来自真实进度回调，但任务 registry 和队列只在内存中；服务重启恢复和跨进程
worker 尚未实现。Runtime checkpoint 是调用者持有的数据能力，不等于任务系统已持久化。

## 4. 验证

`POST /api/backtests/validate` 为 Bar 模式运行 walk-forward、参数/成本敏感性、
Monte Carlo/block bootstrap 和过拟合诊断。多标的 Monte Carlo 共享 block index 以保留
相关性。L1 请求验证套件会明确拒绝，避免把 K 线验证结果冒充 L1 证据。

验证能力的算法和前端证据布局见 [08-backtest-validation-suite.md](./08-backtest-validation-suite.md)。

## 5. 数据来源

活跃路径包括：

- 本地 1m Parquet Bar 仓库与向上重采样。
- Binance 公共日级 K 线归档准备。
- 导入并规范化的 CSV K 线。
- 经过 manifest/checksum/quality 校验的 observed L1 数据集。

报告必须保留数据 source、覆盖、mock 标记和质量说明。数据不足时生成的 mock 分析不能
当成真实历史回测。`data/` 是本地产物，不进入 git。

## 6. 规范化报告

前端消费 `BacktestAnalysisReport`，而不是引擎对象。核心域包括：

```text
source / config / summary / series / trades / orders / positions
costAudit / validation / logs / metadata
```

多标的报告还包括 symbols、per-symbol price/result 与组合指标，同时保留主标的兼容
字段。新增字段通常向后兼容；改名、删除或改变语义必须同步：

```text
liang/backtest/analysis.py
frontend/src/schemas/backtests.ts
frontend/src/types/domain.ts
frontend/src/features/reports/
Python + frontend tests
```

报告落在 `reports/backtests/`，API 支持受限路径下的列举、读取、删除和 JSON/CSV 导出。
`reports/` 不进入 git。

## 7. Checkpoint 边界

Runtime snapshot 只接受严格 JSON-native `ctx.state`，并保存账户、订单/ID、dispatcher、
scheduler cursor、报告前缀和审计事件。Resume 会校验 engine/version、mode、symbol、数据
与配置 fingerprint 和 scheduler registration，从下一绝对 bar/clock 继续。

它不持久化任意 Python 实例属性，也不负责落盘、任务恢复、live venue 对账或 user stream
watermark。持久用户状态必须放在 `ctx.state`（脚本 façade 中为 `g`）。

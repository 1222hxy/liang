# Runtime 撮合引擎架构

> 运行时归属、HftBacktest 隔离和旧 runner 冻结规则以
> [`runtime-boundaries.md`](./runtime-boundaries.md) 为准。

> **转型状态（2026-07-13）：** 本文只记录 legacy runtime 的当前实现和迁移 oracle，
> 不再指导新增撮合能力。目标撮合、订单和账户机制由 NautilusTrader 拥有，见
> [运行时平台转型](./system-design/14-runtime-platform-transition.md)。

本文记录 `liang/backtest/engine/runtime/` 里订单撮合链路的当前边界，用于缺陷修复、
历史复现和迁移比较。不得据此继续扩建撮合、延迟、风控或订单状态机。

## 1. 当前职责划分

```text
ctx.orders.place(OrderIntent)
        |
        v
BacktestOrderGateway
  - 生成 engine/client id
  - 管理订单生命周期
  - 记录 OrderEvent
  - 调用 latency / matcher / execution
        |
        +--> LatencyEngine
        |      只决定订单最早可撮合 bar
        |
        +--> MatchingStrategy
        |      只决定当前 bar 上 fill/rest/reject/expire
        |
        +--> FuturesAccount + Broker
               只负责成交后的账务、费用、滑点、取整
```

## 2. 模块边界

| 模块 | 职责 | 不应承担 |
|---|---|---|
| `orders.py` | 生命周期、ID、OrderEvent、调度 latency/matcher/execution | 价格触发规则、延迟模型、插件安全校验、账户账务、风控策略 |
| `matching.py` | bar 级撮合策略：订单类型、触发、参与率、部分成交 | 账户账务、订单状态写入、延迟判断 |
| `latency.py` | 订单提交后何时允许第一次撮合 | 是否成交、成交价格、账户状态 |
| `guardrails.py` | 保护网关免受坏 matcher/latency 插件影响 | 业务撮合规则、账务规则 |
| `risk.py` | 下单前 intent、杠杆、挂单数、名义额限制 | 撮合价格、账户落账 |
| `execution.py` | 成交执行路由、账户落账、FillView、report order record、marker | 订单何时 eligible、订单是否触发、生命周期状态机 |
| `runner.py` | 把 config 接到 risk/matcher/latency/gateway | 各插件内部规则 |

## 3. 当前支持的订单语义

- `MARKET`
- `LIMIT`
- `STOP_MARKET`
- `TAKE_PROFIT_MARKET`
- `STOP`
- `TAKE_PROFIT`
- `post_only`
- `IOC` 可立即部分成交，记录成交后将剩余量当场 `EXPIRED`
- `FOK` 仅在当前 bar 容量足够时全量成交，否则零成交并 `EXPIRED`
- `reduce_only` / `close_position`
- `PARTIALLY_FILLED`
- 每 bar 最大参与率：`max_participation`
- bar 级提交延迟：`fill_latency_bars`

## 4. Guardrail 规则

`guardrails.py` 是插件边界：

- latency 返回当前 bar 或过去 bar 时，强制 clamp 到下一根 bar。
- latency 返回非法值或抛出异常时，回退到下一根 bar。
- matcher 抛异常时，当前订单 `REJECTED`，原因 `matcher-error:<ExceptionType>`。
- matcher 返回非 `MatchDecision` 时，当前订单 `REJECTED`。
- matcher 返回非法 outcome 时，当前订单 `REJECTED`。
- matcher 返回 fill 但价格不是正有限数时，当前订单 `REJECTED`。
- matcher 返回 partial quantity 但数量不是正有限数时，当前订单 `REJECTED`。

这些规则保证自定义撮合/延迟策略只能影响当前订单，不能让整个回测循环崩溃或产生非因果成交。

## 5. 下单前风控

`BacktestOrderGateway.place()` 的固定顺序是：

```text
SUBMITTED -> RiskEngine.evaluate -> latency -> ACCEPTED -> matcher -> execution
```

- 风控拒绝写入 `REJECTED`，不计算 latency，也不进入 matcher。
- 风控插件抛异常时拒单，原因是 `risk-engine-error:<ExceptionType>`。
- 默认 `BacktestRiskEngine` 校验 intent 结构、订单类型、TIF、价格、数量、
  position side、margin mode、leverage、最大挂单数和最大订单名义额。
- `OrdersFacade` 将当前 close 作为 `reference_price` 提供给名义额检查。

## 6. Exchange Adapter 与运行模式

网络交易边界按 `venue + market + TradingMode` 从
`ExchangeAdapterRegistry` 解析。`TradingMode` 支持 `backtest`、`demo`、
`live`，默认是 `demo`；`backtest` 不允许创建网络 adapter。

live 模式必须同时满足显式 enable、固定确认短语、最大订单名义额、最大
杠杆和独立 live 凭证。每次写操作还要再次携带确认短语。上层 API 和
`LiveRuntimeSession` 都通过注册表获取 adapter，不直接构造 Binance
客户端。

## 7. 扩展方向

优先顺序：

1. **EventLog 并行输出**
   - 把当前 `OrderEvent`、`FillView`、账户/仓位变化统一写入 append-only event log
   - 报告仍可先保留旧路径，逐步改为从 event log 派生

2. **更细数据粒度 matcher**
   - tick/depth matcher 可实现同一个 `MatchingStrategy`
   - 不应修改网关生命周期

3. **订单状态 reconcile**
   - REST 返回只代表提交结果，最终状态来自 user stream 或 reconcile
   - adapter 继续复用 `OrderIntent` / `OrderTicket` / `OrderEvent`

## 8. 当前验证命令

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_runtime_matching.py tests\test_runtime_risk.py -q
.\.venv\Scripts\python.exe -m pytest tests\test_exchange_registry.py tests\test_live_ctx.py -q
.\.venv\Scripts\python.exe -m pytest -q
```

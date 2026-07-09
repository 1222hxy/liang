# 回测、模拟盘与实盘一致性

## 1. 目标

同一份策略代码应尽量只通过运行配置切换：

```text
backtest
demo
live
```

共享的核心对象：

```text
ctx.data
ctx.account
ctx.positions
ctx.orders
OrderIntent / OrderTicket / OrderView / FillView
```

但“一套接口”不表示三种环境的物理执行完全相同。文档必须把可保证的一致性和
无法保证的差异分开。

## 2. 当前模式边界

| 能力 | backtest | demo | live |
|---|---|---|---|
| `RuntimeContext` | 可用 | USD-M pull session 可用 | USD-M pull session 可构造，受安全门控 |
| 数据 | 固定历史 bars | adapter 轮询已完成 K 线 | adapter 轮询已完成 K 线 |
| 账户/仓位 | 模拟账本 | adapter 快照 | adapter 快照 |
| 下单默认 | 本地撮合 | session 默认 dry-run | 默认关闭且需显式安全配置 |
| 订单状态 | 本地状态机 | 当前提交跟踪有限 | 必须对账，当前流式 reconcile 尚未完成 |
| Spot `ctx` | 未接通 | 未接通 | 未接通 |
| 多 symbol | 不支持 | 不支持 | 不支持 |
| user stream | 不适用 | 未接入 runtime | 未接入 runtime |

当前 live/demo session 是 bar-close pull 模型，不是持续 WebSocket 事件内核。

## 3. 运行模式与 adapter

网络访问通过：

```text
ExchangeAdapterRegistry
venue + market + TradingMode
```

解析。上层策略和 runtime 不直接构造 Binance SDK 客户端。

模式：

```text
backtest  禁止创建网络 adapter
demo      默认网络交易模式
live      必须显式启用并通过安全门
```

Binance 是当前首个 adapter，未来其他 venue 应实现相同领域边界。

## 4. live 安全规则

live 默认关闭。当前安全门要求运行环境显式提供：

```text
LIANG_TRADING_MODE=live
LIANG_LIVE_TRADING_ENABLED=true
LIANG_LIVE_CONFIRMATION=<固定确认短语>
LIANG_LIVE_MAX_ORDER_NOTIONAL=<正有限数>
LIANG_LIVE_MAX_LEVERAGE=<正有限数且不超过系统上限>
独立 live API key/secret
```

每次 live 写操作还必须携带确认短语。普通 `confirm=true` 不能解锁实盘。

策略代码不应读取、记录或传递这些密钥和确认配置；安全门属于 runtime 和
adapter。

本文档示例默认只用于 backtest 或 demo，不给出绕过安全门的做法。

## 5. 可以保持一致的语义

### 数据字段

相同字段应表达相同概念：

```text
open/high/low/close/volume
mark_price
funding_rate
event time
bar open/close time
```

adapter 在进入 Provider 前负责字段名、数字类型和时间单位归一化。

### 账户和仓位

策略始终通过 view 读取：

```python
ctx.account.equity
ctx.account.available_balance
ctx.positions.get(...)
```

不得在 demo/live 中突然返回交易所原始字典。

### 订单命令

相同 `OrderIntent` 表达相同业务意图。adapter 负责转换：

```text
统一 order type -> venue 普通订单或条件订单
统一 post_only  -> venue maker-only 语义
统一 client_order_id -> venue 客户端 ID
统一 position_side -> venue 持仓模式字段
```

### Ticket 和状态

三种模式都必须区分：

```text
命令提交
订单接受
订单工作
部分成交
完全成交
撤销
拒绝
过期
结果未知
```

## 6. 无法完全一致的地方

### 成交价格

回测基于历史 bar 和成本模型；demo/live 由 venue 订单簿决定。即使信号相同，
成交价、成交量和时间也可能不同。

### bar 内路径

一根 bar 同时出现 high 和 low 时，回测通常不知道先后顺序。STOP、TP、LIMIT
组合在 bar matcher 中只能使用约定模型，无法等同于逐笔成交。

### 延迟

回测使用可配置 bar latency；实时包含：

- 网络延迟；
- adapter 排队；
- venue 接收延迟；
- 用户数据流延迟；
- 本地 reconcile 延迟。

### 过滤器和精度

回测使用缓存或配置的规则；venue 规则可能变化。实时下单必须以 adapter 最新
能力和过滤器为准。

### 资金费和清算

当前回测尚未完整模拟；demo/live 由 venue 账户事实决定。资金费或强平策略在
回测模型完成前不能宣称已与实时对齐。

## 7. 决策时间一致性

当前约定：

```text
回测：第 t 根已完成 bar 决策，第 t+1 根最早成交
实时：只在新完成 bar 上决策，提交后由 venue 处理
```

这保证策略不会在回测里使用未完成 bar 的最终 close，同时在实时中也默认丢弃
最后一根形成中 K 线。

长期 `ctx.clock` 应进一步统一：

```python
ctx.clock.event_ts_ns
ctx.clock.visible_ts_ns
ctx.clock.bar_close_ts_ns
ctx.clock.include_partial
```

## 8. 订单返回一致性

回测 `place()` 可以同步完成本地风险校验并进入 `ACCEPTED`，但策略仍必须按
异步思维编写：

```python
ticket = ctx.orders.place(intent)
if not ticket.accepted:
    handle_local_reject(ticket)
    return

# 不在这里假设 filled
```

这样同一策略迁移到 demo/live 时，不会把 REST ACK 当作成交。

## 9. `UNKNOWN` 与 reconcile

实时请求可能出现：

```text
请求已送达但响应超时
venue 已创建订单但本地断连
取消请求状态未知
用户数据流先后顺序异常
本地快照落后
```

处理原则：

```text
1. 标记 UNKNOWN
2. 停止对同一业务意图盲目重试
3. 使用 client_order_id 查询
4. 拉取 open orders / order status / trades
5. 合并 user stream 事件
6. 解析为确定状态
7. 记录 Reconciled 事件
```

当前回测 gateway 已定义 `mark_unknown()` 和 `reconcile()` 合约；当前实时
gateway 尚未把完整流程接入 user stream。

更具体地说，当前实时 gateway 对提交异常仍会记录本地 `REJECTED`。对超时、
连接中断和部分 5xx 来说，这不能证明 venue 没有创建订单。该行为是接通真实
订单前必须修复的安全缺口：不确定的提交结果应先进入 `UNKNOWN`，再按
`client_order_id` 对账，不能直接当作确定拒绝后重试。

## 10. 数据和快照陈旧

实时策略必须考虑：

```text
行情最新，但账户快照旧
账户最新，但订单流断开
mark price 更新，position snapshot 未更新
网络恢复后本地事件有缺口
```

长期 `ctx.environment` 和各 view 应暴露：

```python
ctx.environment.connection_state
ctx.environment.reconciling
view.updated_at
view.is_stale
```

默认规则应是：关键订单或账户事实不确定时禁止扩大风险，但允许经过独立规则
验证的风险降低命令。

## 11. 环境能力声明

**状态：已设计**

```python
ctx.environment.mode
ctx.environment.market
ctx.environment.venue
ctx.environment.capabilities
ctx.environment.is_replay
ctx.environment.orders_enabled
ctx.environment.connection_state
ctx.environment.reconciling
```

策略启动时检查必要能力：

```python
required = {"limit_order", "post_only", "funding"}
missing = required - ctx.environment.capabilities
if missing:
    raise RuntimeError(f"missing capabilities: {sorted(missing)}")
```

不要写：

```python
if ctx.environment.venue == "binance":
    ...
```

这会重新把上层绑死到交易所。

## 12. 策略可移植性清单

一份可迁移策略应满足：

- 只通过 `ctx` 或 façade 读取市场与账户；
- 不 import Binance、ccxt、requests、socket 等网络模块；
- 不解析 venue 原始错误文本；
- 不假设 `place()` 等于 fill；
- 不依赖回测 `prepare(all_bars)` 获得未来信息；
- 显式处理指标 warm-up 和缺失值；
- 显式处理活动订单，避免每根 bar 重复下单；
- 使用 `client_order_id` / Ticket 追踪命令；
- 对数据陈旧和 reconcile 状态有保护；
- 不把 `maint_margin=0` 当成无清算风险；
- 不把回测 funding `0.0` 当成真实资金费；
- 不修改 Provider 返回对象；
- 参数和状态可序列化。

## 13. 验证路线

### 契约测试

同一组 Provider fixture 验证：

- 字段名；
- 缺失行为；
- view 序列化；
- OrderIntent 转换；
- 状态归一化。

### 影子比较

同一策略在：

```text
历史回放
demo 只读/干跑
demo 允许订单
```

比较：

- 决策时间；
- 信号；
- 订单 intent；
- 风险拒绝；
- 成交偏差；
- 仓位偏差；
- 账户偏差。

### live 前置验收

在任何 live 运行前至少确认：

- demo reconcile 完整；
- user stream 断线恢复测试通过；
- UNKNOWN 不会重复下单；
- 名义额和杠杆安全限额生效；
- kill switch 和撤单路径经过演练；
- 凭证与日志脱敏；
- 策略明确声明所需 capability。

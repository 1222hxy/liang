# 策略生命周期

> 新策略权威入口是一个策略一个目录的 `ctx-v1` Strategy Bundle，固定导出
> `initialize(ctx)` 与 `on_bar(ctx)`。本页的内部 class/`prepare(all_bars)` 和脚本
> facade 章节仅用于既有实现与迁移兼容；Agent 不应据此创建新策略。

规范 Bundle 示例见 `strategies/example-sma-cross/`，完整契约和迁移状态见
[Strategy Bundle 路线图](./21-strategy-bundle-contract-and-roadmap.md)。

## 0. 当前 `ctx-v1` 统一生命周期

**状态：当前可用（Bar、L1、Demo、Live）**

新 Bundle 固定导出同步 `initialize(ctx)`、`on_bar(ctx)`，可选导出
`on_order_update(ctx, order)` 和 `on_fill(ctx, fill)`。四后端均由同一个
`StrategyLifecycle` 调用：每次 fresh/resume execution 先注册并调用一次可恢复安全的
`initialize`，恢复 checkpoint 时随后覆盖持久状态；每个决策点先派发既有订单/成交
回调和到期 scheduler，再调用 `on_bar`。新订单不能回溯成交在触发本次决策的市场事件上。

`ctx-v1` 不暴露 `prepare(all_bars)`，也不向策略公开 execution mode、matcher、venue 或
adapter。下面 class 与 façade 章节是 compatibility 行为说明，不是新 Bundle 契约。

## 1. 兼容 class 生命周期

**状态：兼容入口；不用于新 `ctx-v1` Bundle**

当前 `run_runtime_backtest()` 接受一个实现以下接口的策略对象：

```python
class Strategy:
    def prepare(self, bars):
        ...

    def on_bar(self, ctx):
        ...
```

bar 回测执行顺序：

```text
strategy.prepare(all_bars)                  # 一次

for each bar:
    match_previous_orders()
    apply_engine_time_exit()
    advance_ctx_to_current_closed_bar()

    if final_bar:
        expire_open_orders()
        force_close_position()
    else:
        initialize(ctx) once, when provided
        dispatch order/fill callbacks
        dispatch due UTC schedules
        strategy.on_bar(ctx)

    mark_to_market()
```

### `prepare(bars)` 的边界

`prepare()` 的调用频率和输入窗口当前取决于后端：

| 后端 | 调用频率 | `bars` 内容 |
|---|---|---|
| bar 回测 | 事件循环前一次 | 完整回测 bar 数组 |
| L1 observed-liquidity 回测 | 事件循环前一次 | 输入事件中的全部 `BarClose` |
| demo/live pull session | 每根新的已关闭 bar 一次 | 本次轮询可见的滚动窗口 |

demo/live 重复轮询同一根已关闭 bar 时不会再次调用；检测到下一根已关闭 bar 后，
会先用更新后的窗口再次调用 `prepare()`，再调用 `on_bar()`。

因此 `prepare()` 不具备跨后端统一的“一次性初始化”语义，也不具备未来函数
隔离能力。demo/live 策略中的实现必须可重复调用、结果幂等，并避免下单、外部
写入、计数累加或重置策略运行状态等一次性副作用。需要只执行一次的状态初始化
应放在当前原生 `initialize(ctx)` 或脚本 façade 的 `initialize(context)` 中。
该方法不应成为长期面向普通策略作者的稳定接口。

特别不要这样写跨环境策略：

```python
def prepare(self, bars):
    self.counter = 0
    self.pending_order_id = None
```

它在 bar/L1 回测中只重置一次，在 demo/live 中却会每根新关闭 bar 重置一次。
跨后端策略应把运行状态初始化与批量指标准备分开。

允许的当前用法：

```python
def prepare(self, bars):
    closes = [float(bar["close"]) for bar in bars]
    self.sma = indicators.sma(closes, 20)

def on_bar(self, ctx):
    current_sma = self.sma[ctx.index]
```

危险用法：

```python
def prepare(self, bars):
    self.future_close = bars[-1]["close"]
```

新策略优先在 `on_bar()` 中使用 `ctx.data.bars()` 和
`ctx.data.indicator()`，避免依赖完整数据集。

长期职责拆分为：

```text
initialize(ctx)  # 每次策略运行严格一次
on_bar(ctx)      # 每根可决策 bar
prepare(bars)    # 仅兼容旧策略和高级批量预计算
```

### `on_bar(ctx)`

`on_bar()` 在当前已完成 bar 的决策点调用。策略可以：

- 读取当前和历史 bar；
- 读取账户、仓位、订单快照；
- 提交或撤销订单；
- 更新策略自身状态。

策略不应：

- 修改 Provider 返回的对象；
- 直接修改账户或仓位；
- 阻塞等待订单成交；
- 访问网络或交易所 SDK；
- 假设 `place()` 后仓位立即变化。

## 2. 当前脚本 façade 生命周期

**状态：有限可用**

脚本文件必须定义：

```python
def initialize(context):
    ...

def handle_data(context, data):
    ...
```

可选定义：

```python
def before_trading_start(context):
    ...

def after_trading_end(context):
    ...
```

当前实际行为：

| 回调 | 当前行为 |
|---|---|
| `initialize(context)` | 第一根可决策 bar 上执行一次，不是在 runner 构造阶段 |
| `before_trading_start(context)` | 每个新的 UTC 日期第一次进入策略时执行 |
| `run_daily(func, "every_bar")` | 每根可决策 bar 执行 |
| `run_daily(func, "HH:MM")` | 按 `上一 bar 时间 < 触发点 <= 当前 bar 时间` 的 UTC 规则执行；长 bar 跨多日时逐日补齐 |
| `run_weekly(func, weekday, "HH:MM")` | `weekday=1..7` 对应周一到周日，使用同一跨点规则 |
| `run_monthly(func, monthday, "HH:MM")` | `monthday=1..31`，不存在的日期不触发 |
| `handle_data(context, data)` | 每根可决策 bar 执行 |
| `after_trading_end(context)` | 当前 loader 会读取，但 runner 尚未分发，不应依赖 |

当前每根 bar 的脚本调用顺序：

```text
bind native ctx
initialize once
order/fill callbacks
scheduled callbacks
before_trading_start on new UTC day
handle_data
```

`data` 是单标的字典：

```python
bar = data["BTCUSDT"]
bar.open
bar.high
bar.low
bar.close
bar.volume
```

`context.g` 是原生 `ctx.state` 的兼容代理：

```python
context.g.counter = 1
context.g["counter"] += 1
assert ctx.state["counter"] == 2
```

写入值必须能通过 `json.dumps`；不可序列化对象会立即抛 `TypeError`。当前仍只
Bar、L1 和 Demo/Live checkpoint 已统一为 v2 顶层分区：`identity`、`sharedKernel`、
`driverState`。回放恢复校验代码/环境/配置身份并证明任意边界续跑等价；Venue 恢复还要
先完成 EventLog 水位校验和 venue reconcile，不能只凭 checkpoint 解锁新增风险。

## 3. 长期稳定生命周期

**状态：部分当前可用**

长期原生协议保留简单同步回调，同时把市场、订单、成交和时间事件分开：

```python
class Strategy:
    def initialize(self, ctx):
        ...

    def before_session(self, ctx):
        ...

    def on_bar(self, ctx):
        ...

    def on_timer(self, ctx, event):
        ...

    def on_order(self, ctx, event):
        ...

    def on_fill(self, ctx, fill):
        ...

    def after_session(self, ctx):
        ...

    def shutdown(self, ctx, reason):
        ...
```

只有 `on_bar()` 等策略订阅的事件回调是必需的；其他回调可选。

当前已可用的子集：

```python
def initialize(self, ctx):
    ctx.on("fill", self.on_fill)
    ctx.on("order_update", self.on_order)

def on_fill(self, ctx, fill):
    ...

def on_order(self, ctx, order):
    ...
```

`initialize(ctx)` 在 bar、L1 和 demo/live runtime 中每次策略运行调用一次。
`before_session/on_timer/after_session/shutdown` 仍属于后续范围。

### 为什么保留 `on_bar(ctx)` 单参数

当前原生策略已经使用 `on_bar(ctx)`。长期设计不强制改成
`on_bar(ctx, bar)`，避免制造第二次迁移。当前事件可以通过：

```python
ctx.data.current_bar()
ctx.clock
ctx.event          # 规划中
```

读取。专用事件回调如 `on_order(ctx, event)` 和 `on_fill(ctx, fill)` 则显式
接收事件对象。

## 4. 回调顺序设计

当前 bar 决策点使用以下稳定顺序：

```text
1. ingest market/system event
2. advance clock and data visibility
3. match or reconcile existing orders
4. apply fills to ledger
5. publish order/fill/account/position events
6. invoke registered `order_update` / `fill` callbacks
7. invoke due `run_daily/weekly/monthly` callbacks
8. invoke on_bar/on_tick
9. run post-decision risk checks
10. append audit events and checkpoint when needed
```

关键规则：

- 策略看到的账户和仓位必须已经包含本事件之前确认的成交。
- `on_fill()` 被调用时，对应账户和仓位快照必须已更新。
- 同一时间戳事件使用稳定的二级排序键，保证回放确定性。
- 回调内新提交的订单不能倒流到早于当前可见时间的市场事件中成交。
- 回调内下单或撤单产生的新事件留到下一轮 dispatcher，不递归派发。
- L1 当前只在 `BarClose` 前派发一次，不做 bar 内 tick 级多次派发。

## 5. 会话在 24/7 市场中的含义

加密市场没有股票式收盘，但仍需要逻辑 session：

```text
UTC 日界
策略配置的统计日界
资金费结算区间
数据文件或回放分片
交易所维护与恢复窗口
用户定义的调度会话
```

因此 `before_session` / `after_session` 不等同于交易所开盘和收盘。未来稳定 Clock
配置应明确：

```python
ctx.clock.session_timezone
ctx.clock.session_boundary
```

默认建议使用 UTC 日界。execution mode、venue 和 adapter capability 不通过该接口暴露。

## 6. 生命周期异常

每个回调都应有明确失败策略：

| 场景 | 建议行为 |
|---|---|
| `initialize` 抛异常 | 启动失败，不进入交易循环 |
| 数据回调抛异常 | 记录策略错误，按运行配置停止或隔离 |
| 已注册的 `order_update` / `fill` 回调抛异常 | 记录 `CALLBACK_ERROR`，不回滚事实，继续当前运行 |
| `after_session` 抛异常 | 记录错误，不丢失此前事件 |
| `shutdown` 超时 | 强制结束策略任务，运行时负责订单安全策略 |

长期配置应允许：

```text
stop_strategy
stop_run
log_and_continue
cancel_open_orders_then_stop
reduce_positions_then_stop
```

其中自动减仓属于高风险动作，必须由明确配置启用，不能作为隐藏默认值。

## 7. 原生与 façade 的映射

| façade | 原生稳定契约 |
|---|---|
| `initialize(context)` | `Strategy.initialize(ctx)` |
| `before_trading_start(context)` | `Strategy.before_session(ctx)` |
| `handle_data(context, data)` | `Strategy.on_bar(ctx)` |
| `after_trading_end(context)` | `Strategy.after_session(ctx)` |
| `run_daily/weekly/monthly` | `ctx.scheduler.run_daily/run_weekly/run_monthly(...)` |
| `context.g` | `ctx.state` |
| `context.portfolio` | `ctx.portfolio` |
| `log` | `ctx.log` |

façade 可以保留聚宽式函数名，但调度、订单和数据可见性必须服从原生运行时。

## 8. 迁移原则

1. 当前 `prepare()` 暂时保留，标记为高级/兼容接口。
2. 当前 `initialize(ctx)` 不要求现有策略立即改写。
3. 当前 `on_bar(ctx)` 签名保持不变。
4. 脚本 façade 继续支持 `initialize/handle_data`。
5. 新事件回调以可选方法加入，不破坏旧策略。
6. `after_trading_end` 在真正接入分发前一直标记为不可依赖。

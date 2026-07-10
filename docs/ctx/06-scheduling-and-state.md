# 调度、参数、状态与日志

## 1. 四个概念必须分开

```text
ctx.params       运行开始前确定的参数
ctx.state        策略拥有的跨事件可变状态
ctx.scheduler    按事件时间触发回调
ctx.log          结构化策略日志
```

将它们混在普通 Python 全局变量里，会破坏多策略隔离、回测复现、断点恢复和
审计。

## 2. 当前 `ctx.params`

**状态：当前可用**

原生策略可以读取：

```python
fast = int(ctx.params.get("fast", 12))
slow = int(ctx.params.get("slow", 26))
```

当前 `RuntimeContext.params` 是普通 `dict`，内容来自策略实例或 session 构造
参数。长期契约把它视为不可变运行配置。

建议：

- 只在初始化时读取和校验；
- 为缺失值提供明确默认；
- 不在策略中修改；
- 不存放订单、指标缓存等运行状态；
- 参数应可 JSON 序列化并写入报告。

不推荐：

```python
ctx.params["fast"] = 5
```

推荐：

```python
self.fast = int(ctx.params.get("fast", 12))
if self.fast <= 0:
    raise ValueError("fast must be positive")
```

## 3. 当前脚本 `context.g`

**状态：有限可用**

脚本 façade 提供：

```python
def initialize(context):
    context.g.count = 0
    context.g.last_ticket = None


def handle_data(context, data):
    context.g.count += 1
```

当前特征：

- 同一运行中跨 bar 保存；
- 任意属性均可写；
- 不自动序列化；
- 不持久化；
- 进程重启后丢失；
- 可能存入不可序列化对象；
- 当前没有 schema/version。

因此它适合回测计数器和简单状态，不适合作为实时恢复依据。

## 4. 长期 `ctx.state`

**状态：已设计**

`ctx.state` 是 `context.g` 的原生对应物：

```python
ctx.state["count"] = ctx.state.get("count", 0) + 1
ctx.state.last_signal = "long"
```

正式契约建议采用受控 mapping，而不是无约束对象：

```python
ctx.state.get(key, default=None)
ctx.state.set(key, value)
ctx.state.delete(key)
ctx.state.contains(key)
ctx.state.snapshot()
```

状态值第一阶段只允许：

```text
None
bool
int
float
str
list / dict of supported values
明确注册的可序列化 dataclass
```

禁止默认持久化：

```text
网络连接
adapter
文件句柄
lambda / 闭包
线程锁
大型 DataFrame
账户或订单内部可变对象
```

## 5. 状态与事实的边界

`ctx.state` 只能保存策略自己的派生状态，例如：

```text
上一次信号
冷却计数器
用户定义的统计量
调仓阶段
已处理事件 ID
```

不能把它当作订单、余额或仓位事实：

```python
# 不推荐：可能与引擎事实分叉
ctx.state["position_qty"] = 0.1
```

仓位必须读：

```python
ctx.positions.get(...)
```

订单必须读：

```python
ctx.orders.get(...)
```

状态中可以保存引用：

```python
ctx.state["entry_client_order_id"] = ticket.client_order_id
```

恢复后再通过订单接口查询事实。

## 6. 检查点设计

**状态：规划中**

实时运行需要 checkpoint：

```text
strategy_id
strategy_version
state_schema_version
params_hash
last_processed_event_id
last_visible_ts_ns
state_payload
created_at
```

恢复顺序：

```text
1. 恢复 adapter 连接
2. 拉取订单、账户和仓位快照
3. reconcile 本地与 venue 状态
4. 恢复策略 state checkpoint
5. 从 last_processed_event_id 补事件
6. 确认数据/账户/订单一致
7. 恢复策略调度
```

不能先恢复策略并允许下单，再进行订单对账。

## 7. 当前调度 façade

**状态：有限可用**

```python
run_daily(func, time="every_bar")
```

当前行为：

- `time="every_bar"`：每根 bar 调用；
- `time="HH:MM"`：严格校验 24 小时制 UTC 时刻；
- 每天在第一根事件时间达到或越过目标分钟的可决策 bar 上调用一次；
- 若当天没有达到目标时刻的 bar，则当天不调用；
- `"HH:MM"` 必须带前导零；`"9:30"`、`"24:00"`、`"12:60"`、`"noon"`
  等输入会被拒绝；
- `run_weekly` 和 `run_monthly` 明确不支持。

因此：

```python
run_daily(rebalance, time="08:30")
```

这不是 wall-clock timer。若 bar 时间依次为 08:25、08:35，则回调在 08:35
处理该 bar 时执行；不会在没有市场事件的 08:30 单独唤醒进程。所有时刻均为
UTC，当前 façade 不接受其他时区。

同一根 bar 内，调度回调发生在 `initialize`（仅首次）和当天的
`before_trading_start` 之后、`handle_data` 之前。

## 8. 长期 `ctx.scheduler`

**状态：已设计**

目标 API：

```python
ctx.scheduler.every_bar(callback)
ctx.scheduler.daily(callback, at="00:00", timezone="UTC")
ctx.scheduler.weekly(callback, weekday=1, at="00:00", timezone="UTC")
ctx.scheduler.monthly(callback, day=1, at="00:00", timezone="UTC")
ctx.scheduler.interval(callback, every="15m")
ctx.scheduler.once(callback, at=timestamp)
ctx.scheduler.cancel(schedule_id)
```

调度依据必须是事件时间，不是回测运行的墙上时钟。

### 触发规则

需要明确：

- bar 跨过目标时刻但没有精确 bar 时如何触发；
- 数据缺口后是否补触发；
- 回放暂停恢复后是否重复触发；
- DST 如何处理；
- 24/7 市场的日/周/月边界；
- 同一时间多个 callback 的稳定顺序；
- 回调失败是否重试。

建议默认规则：

1. 使用指定 timezone 计算日历边界；
2. 在 `visible_ts` 第一次达到或越过目标时刻时触发；
3. 每个 schedule occurrence 有唯一 ID；
4. checkpoint 保存已触发 occurrence；
5. 恢复后不重复执行已提交过交易命令的 occurrence；
6. 是否补触发由 `misfire_policy` 明确控制。

可能的 misfire policy：

```text
skip
fire_once
catch_up
```

交易策略默认建议 `fire_once`，避免长时间断连后一次性执行大量过期调度。

## 9. 当前日志

**状态：脚本 façade 有限可用**

脚本中可以：

```python
log.info("signal", "long")
log.warning("data missing")
log.error("order rejected")
log.debug("value", 123)
```

当前 `_Log` 只是把：

```text
(level, joined_message)
```

收集在内存列表中，不是完整结构化日志、报告日志或持久审计。

原生 `RuntimeContext` 当前没有 `ctx.log`。

## 10. 长期 `ctx.log`

**状态：已设计**

```python
ctx.log.info("signal", side="LONG", fast=fast, slow=slow)
ctx.log.warning("data_stale", symbol=ctx.symbol, age_ms=age)
ctx.log.error("order_rejected", reason=ticket.reject_reason)
```

每条记录自动附加：

```text
run_id
strategy_id
event_id
visible_ts
mode
symbol
callback
level
message
fields
```

敏感信息处理：

- 禁止记录 API key/secret；
- adapter 错误先脱敏；
- 订单 payload 只记录归一化安全字段；
- live confirmation 和环境变量值不得进入策略日志。

## 11. 随机数和确定性

策略若使用随机数，必须由运行配置提供 seed：

```python
ctx.random              # 已设计
ctx.environment.seed
```

当前脚本 loader 允许导入 `random`，但不会自动控制所有模块级随机状态。需要
复现的策略应自行使用固定种子的局部生成器，直到 `ctx.random` 实现。

不推荐：

```python
import random
signal = random.random()
```

过渡用法：

```python
import random

def initialize(context):
    context.g.rng = random.Random(42)
```

注意：`Random` 对象当前可保存在 `context.g`，但未来受控 `ctx.state` 不一定
直接序列化它。稳定实现应保存 seed 和 generator state 的标准形式。

## 12. façade 映射

| 当前 façade | 长期原生对象 |
|---|---|
| `context.g` | `ctx.state` |
| `run_daily` | `ctx.scheduler.daily/every_bar` |
| `run_weekly` | `ctx.scheduler.weekly` |
| `run_monthly` | `ctx.scheduler.monthly` |
| 全局 `log` | `ctx.log` |
| loader `params` | `ctx.params` |

## 13. 实施顺序

1. 先把 `ctx.params` 暴露为只读 mapping。
2. 增加进程内 `ctx.state`，让 façade `context.g` 代理到同一状态。
3. 定义 state 序列化白名单和 schema version。
4. 增加事件时间 scheduler，替换 façade 当前的日期判断。
5. 增加结构化 `ctx.log`。
6. EventLog 和 reconcile 稳定后再启用 checkpoint 恢复。

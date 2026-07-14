# 调度、参数、状态与日志

> 2026-07-14 统一后端切换：Bar、L1、Demo、Live 共享生命周期、scheduler、dispatcher
> 与 checkpoint 分区。Bundle hash 和安装环境指纹分别进入运行身份；恢复时先校验身份，
> 再恢复 shared kernel 与 driver state。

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

`ctx-v1` Bundle 的参数由冻结 manifest 合并默认值和显式 override，严格校验后以深只读
mapping 暴露；嵌套对象也不可修改。旧 class/façade 调用点仍可能传入普通 `dict`，但这
只是 compatibility 行为，不能作为新策略契约。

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

**状态：当前可用（代理 `ctx.state`）**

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
- 属性和键访问双向可见；
- 每次写入立即用 `json.dumps` 检查可序列化性；
- 不持久化；
- 进程重启后丢失；
- 当前没有 schema/version。

因此它适合回测计数器和简单状态，不适合作为实时恢复依据。

## 4. 当前 `ctx.state`

**状态：当前可用（纯内存）**

`ctx.state` 是 `context.g` 的原生对应物：

```python
ctx.state["count"] = ctx.state.get("count", 0) + 1
ctx.state["last_signal"] = "long"
```

当前实现是 `MutableMapping[str, Any]`，支持标准 mapping 操作：

```python
ctx.state.get(key, default=None)
ctx.state[key] = value
del ctx.state[key]
key in ctx.state
dict(ctx.state)
```

状态值必须能被 `json.dumps` 序列化，典型值包括：

```text
None
bool
int
float
str
list / dict of supported values
由上述类型递归组成的 list / dict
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

## 6. 检查点

**状态：Bar runtime 与 Live session checkpoint 当前可用；应用任务持久化仍规划中**

`run_runtime_backtest(..., checkpoint_at=index)` 会在指定 bar 完整处理后返回严格
JSON checkpoint；`resume_from=checkpoint` 从下一绝对 bar/clock 继续。当前快照包含：

```text
engine/version/mode/symbol
data/config fingerprint
cursor
account ledger
orders and identifiers
dispatcher and scheduler cursors
strategy state / façade state
report prefixes and runtime audit events
```

恢复会拒绝 engine、mode、symbol、数据、配置或 scheduler registration 不一致的输入。
回调本身不序列化，而是在新策略实例初始化时等价注册；任意策略实例属性也不会保存，
持久状态必须放在 `ctx.state`（脚本中为 `g`）。

`LiveRuntimeSession` 的严格 JSON checkpoint 已覆盖：

```text
strategy_id
strategy_version
state_schema_version
params_hash
last_processed_event_id
last_visible_ts_ns
state_payload
created_at
canonical risk ledger / decision sequence
kill switch / restart reconcile lock
EventLog session / sequence / hash watermark
```

恢复顺序已经固定为：

```text
1. 验证 EventLog hash chain 和 checkpoint watermark
2. 恢复策略、订单、scheduler、dispatcher 和 canonical ledger
3. 设置 `restart-reconcile-required`，禁止新增风险
4. 拉取订单、成交、账户和仓位快照
5. reconcile 本地与 venue 状态
6. 确认一致后解除 restart lock
7. 恢复策略调度
```

`risk demo-soak --resume-run ...` 已用新进程验证该顺序。启用私有流时，checkpoint 还会
保存本地 generation/cursor/health，恢复后从 connecting/reconciling 重新经过稳定 REST
屏障；该本地 cursor 不是交易所可回放游标。当前 EventLog 是 Live session 事实的追加式
持久化，不等于应用任务数据库；尚缺 REST 分页追赶、常驻 session supervisor 和任务
自动重启。不能先恢复策略并允许下单，再进行订单对账。

## 7. 当前调度 façade

**状态：当前可用（UTC bar event time）**

```python
run_daily(func, time="every_bar")
run_weekly(func, weekday=1, time="00:00")
run_monthly(func, monthday=1, time="00:00")
```

当前行为：

- `time="every_bar"`：每根 bar 调用；
- `time="HH:MM"`：严格校验 24 小时制 UTC 时刻；
- 每天在第一根事件时间达到或越过目标分钟的可决策 bar 上调用一次；
- 长周期 bar 跨过多个 occurrence 时逐个触发，不漏掉中间日/周/月；
- `weekday=1..7` 对应周一到周日；不存在的 `monthday` 当月不触发；
- `"HH:MM"` 必须带前导零；`"9:30"`、`"24:00"`、`"12:60"`、`"noon"`
  等输入会被拒绝；
- 同一 occurrence 的多个回调按注册顺序执行。

因此：

```python
run_daily(rebalance, time="08:30")
```

这不是 wall-clock timer。若 bar 时间依次为 08:25、08:35，则回调在 08:35
处理该 bar 时执行；不会在没有市场事件的 08:30 单独唤醒进程。所有时刻均为
UTC，当前 façade 不接受其他时区。

同一根 bar 内，调度回调发生在 `initialize`（仅首次）之后、
`before_trading_start` 和 `handle_data` 之前。

## 8. 当前 `ctx.scheduler` 与长期扩展

**状态：daily/weekly/monthly 当前可用；interval/once/cancel 已设计**

当前原生 API：

```python
ctx.scheduler.run_daily(callback, time="00:00", misfire="fire_once")
ctx.scheduler.run_weekly(callback, weekday=1, time="00:00", misfire="skip")
ctx.scheduler.run_monthly(callback, monthday=1, time="00:00")
```

长期扩展仍是设计稿：

```python
ctx.scheduler.interval(callback, every="15m")
ctx.scheduler.once(callback, at=timestamp)
ctx.scheduler.cancel(schedule_id)
```

调度依据必须是事件时间，不是回测运行的墙上时钟。

### 已实现的触发与恢复规则

- 未传 `misfire` 时保持兼容行为：补触发跨过的全部 occurrence；
- `misfire="skip"` 丢弃数据缺口中错过的 occurrence；
- `misfire="fire_once"` 把错过的 occurrence 合并为一次；
- misfire 写入 `MISFIRE` runtime audit event；
- checkpoint 保存 registration spec 与 `lastOccurrence`，恢复要求注册完全一致；
- 相同时间多个 callback 按注册顺序执行。

仍需在 live runtime 明确和持久化：

- bar 跨过目标时刻但没有精确 bar 时如何触发；
- 数据缺口后是否补触发；
- 回放暂停恢复后是否重复触发；
- DST 如何处理；
- 24/7 市场的日/周/月边界；
- 同一时间多个 callback 的稳定顺序；
- 回调失败是否重试。

长期规则：

1. 使用指定 timezone 计算日历边界；
2. 在 `visible_ts` 第一次达到或越过目标时刻时触发；
3. 每个 schedule occurrence 有唯一 ID；
4. checkpoint 保存已触发 occurrence；
5. 恢复后不重复执行已提交过交易命令的 occurrence；
6. 是否补触发由 `misfire_policy` 明确控制。

当前接受的 misfire policy：

```text
skip
fire_once
```

不传值时相当于兼容 catch-up，但 `catch_up` 不是可传入的字符串。交易策略通常应显式
选择 `fire_once` 或 `skip`，避免长时间缺口后一次性执行大量过期调度。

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
```

`ctx-v1` 当前不开放随机接口，并拒绝直接导入 `random`；需要随机性的能力必须先由平台
提供冻结 seed 和可 checkpoint 的生成器，不能从 wall clock、环境变量或 backend 派生。

不推荐：

```python
import random
signal = random.random()
```

不要把生成器对象写入 state；它会立即因不可 JSON 序列化而抛出 `TypeError`：

```python
import random

def initialize(context):
    context.g.seed = 42

def handle_data(context, data):
    rng = random.Random(context.g.seed + context.current_dt.toordinal())
    signal = rng.random()
```

需要精确延续随机流时，应把 `getstate()` 转换为 JSON 支持的结构后保存，或等待
未来受控 `ctx.random`；不要保存 `Random` 实例。

## 12. façade 映射

| 当前 façade | 长期原生对象 |
|---|---|
| `context.g` | `ctx.state` |
| `run_daily` | `ctx.scheduler.run_daily` |
| `run_weekly` | `ctx.scheduler.run_weekly` |
| `run_monthly` | `ctx.scheduler.run_monthly` |
| 全局 `log` | `ctx.log` |
| loader `params` | `ctx.params` |

## 13. 后续实施顺序

1. 为用户 `ctx.state` 增加显式 schema/version 迁移策略。
2. 在现有 checkpoint/EventLog/user stream/REST reconcile 上补 venue 可回放游标和分页追赶。
4. 为 live scheduler 增加应用级常驻任务恢复和重启去重。
5. 在统一 Clock 后支持时区、interval、once 和 cancel。
6. 增加结构化 `ctx.log`。

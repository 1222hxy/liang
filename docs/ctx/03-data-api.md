# `ctx.data` 数据接口

> 2026-07-14 统一后端切换后，同一 `ctx-v1` Bundle 在 Bar/L1 Replay Driver 与
> Demo/Live Venue Driver 使用相同的数据读取表面和因果决策边界。Driver 的行情精度、
> 撮合输入和陈旧度可以不同，但不得改变 `ctx.data` 的策略契约或暴露 backend 标识。

## 1. 当前契约

**状态：当前可用（多 symbol 对齐 bar 数据与向上多周期聚合）**

主品种调用保持不变；其他品种通过 `of(symbol)` 获取绑定到同一时钟的视图：

```python
ctx.data.symbol
ctx.data.instrument_type
ctx.data.index
ctx.data.now
ctx.data.current_bar()
ctx.data.bars(timeframe=None, limit=None)
ctx.data.value(field="close", offset=0)
ctx.data.mark_price()
ctx.data.funding_rate()
ctx.data.indicator(name, source=None, timeframe=None, **kwargs)
ctx.data.of("ETHUSDT")
```

`ctx.now` 和 `ctx.index` 是上述 Provider 的便捷转发。

## 2. 当前 bar 语义

回测和当前实时拉取 session 都把已完成 bar 暴露给策略：

```python
bar = ctx.data.current_bar()
```

典型 bar：

```python
{
    "time": 1700000000,
    "open": 100.0,
    "high": 101.0,
    "low": 99.0,
    "close": 100.5,
    "volume": 1200.0,
    "interval": "1h",
}
```

当前返回的是普通字典。策略必须把它视为只读，不得修改。

多品种回测采用各品种 bar 开盘时间的并集作为统一时钟。`current_bar()` 增加
`stale` 布尔字段；缺口时返回该品种最近已收盘 bar 并标记 `stale=True`，绝不
读取或前向填充未来 bar。品种遍历与事件处理按 symbol 字典序确定。

在回测中：

- 当前 bar 的 `open/high/low/close/volume` 都可见；
- 当前 bar 已经结束；
- 本次回调提交的订单最早在下一根 bar 撮合；
- 最后一根 bar 不调用策略，而是过期挂单并平掉回测持仓。

在当前实时 USD-M session 中：

- 默认丢弃 REST 返回的最后一根未完成 K 线；
- 策略只在发现新的已完成 bar 时执行；
- 数据由轮询更新，不是 tick/WebSocket 事件流。

## 3. `bars()`

```python
bars = ctx.data.bars(timeframe=None, limit=100)
```

当前行为：

- 只返回 `0..ctx.index` 的可见窗口；
- `limit` 为正数时返回末尾 `limit` 根；
- `limit=None` 返回全部当前可见历史；
- 不传 `timeframe` 或传入基础周期时返回基础 bar；
- 更高周期按 UTC 桶聚合，OHLCV 规则为首 open、最高 high、最低 low、末 close、
  volume 求和；
- 只有包含全部连续基础 bar 的完整收盘桶可见，当前未走完的桶不可见；
- 目标周期必须是基础周期整数倍，否则立即抛出 `ValueError`；
- 不支持从高周期向下钻取。

例如，基础输入为 `5m` 时，`bars(timeframe="1h")` 只返回已经收齐 12 根
基础 bar 的小时桶；不会返回正在形成的小时 bar。

建议用法：

```python
window = ctx.data.bars(limit=20)
if len(window) < 20:
    return
closes = [float(bar["close"]) for bar in window]
```

## 4. `value()`

```python
close = ctx.data.value("close", offset=0)
previous_close = ctx.data.value("close", offset=1)
```

当前规则：

- `offset=0` 是当前已完成 bar；
- `offset=1` 是上一根；
- 越过已有历史返回 `None`；
- 字段不存在返回 `None`；
- 返回值会转换为 `float`。

策略应显式处理缺失：

```python
close = ctx.data.value("close")
if close is None or close <= 0:
    return
```

## 5. mark price 与 funding rate

```python
mark = ctx.data.mark_price()
funding = ctx.data.funding_rate()
```

当前 USD-M 行为：

- 配置历史 mark-price K 线时，回测 `mark_price()` 返回与普通 bar 开盘时间对齐的
  mark close；
- mark K 线缺失时退化为普通 close，报告用 `markPriceFallback=true` 和
  `markPriceSource="ordinary-ohlc-fallback"` 明确标注，并报告 fallback bar 数量与比例；
- 开启历史 funding 模型时，回测 `funding_rate()` 返回当前决策点最近已生效的
  结算费率，不暴露未来费率；
- Binance 历史回测会加载并缓存 funding；缓存缺失且网络失败时明确报错；
- mock 或显式 `fundingEnabled: false` 时返回 `0.0`，表示本次运行关闭模型；
- 实时 Provider 从 adapter 的 mark price 响应读取；
- 实时 Provider 从同一响应读取最近 funding rate。

报告通过 `configSnapshot.futures.fundingModelled` 标记本次运行是否启用了历史
资金费。模型关闭时不要把 `0.0` 理解为市场真实费率。

长期 Spot 语义应返回 `None` 或明确的“不适用”值，而不是伪造合约字段。

## 6. 当前指标

```python
value = ctx.data.indicator("ema", period=20)
hourly = ctx.data.indicator("ema", timeframe="1h", period=20)
```

如果不传 `source`，默认使用全部当前可见 close。当前支持：

| 名称 | 参数 | 返回 |
|---|---|---|
| `sma` | `period` | 最新值或 `None` |
| `ema` | `period` | 最新值或 `None` |
| `rsi` | `period` | 最新值或 `None` |
| `rolling_max` / `max` | `period` | 最新值或 `None` |
| `rolling_min` / `min` | `period` | 最新值或 `None` |
| `macd` | `fast=12, slow=26, signal=9` | `(line, signal, hist)` |
| `bollinger` / `boll` | `period=20, numStd=2.0` | `(mid, upper, lower)` |

示例：

```python
fast = ctx.data.indicator("ema", period=12)
slow = ctx.data.indicator("ema", period=26)
if fast is None or slow is None:
    return
```

指定 `timeframe` 时，指标只在已完整聚合的高周期 close 序列上计算。缓存键包含
周期、参数和当前可见 index；策略不要依赖内部缓存对象本身。

## 7. 长期数据模型

**状态：已设计**

参考《聚宽》报告的易用性，但把时间可见性和加密专有数据显式化：

```python
ctx.data.current(symbol=None)
ctx.data.history(
    symbol=None,
    timeframe=None,
    count=None,
    start=None,
    end=None,
    fields=None,
    include_partial=False,
)
ctx.data.bars(
    symbols=None,
    timeframe=None,
    count=100,
    fields=None,
    align="right",
    include_partial=False,
)
ctx.data.value(field, offset=0, symbol=None, timeframe=None)
ctx.data.mark(symbol=None)
ctx.data.funding(symbol=None, count=1)
ctx.data.ticks(symbol=None, count=None, since=None)
ctx.data.depth(symbol=None, levels=20, local_book=True)
ctx.data.indicator(name, symbol=None, timeframe=None, **params)
ctx.data.resample(source_timeframe, target_timeframe, **options)
```

### `current()` 与 `current_bar()`

长期保留两个不同概念：

| API | 语义 |
|---|---|
| `current_bar()` | 当前 bar 事件的 K 线视图，主要用于 bar 策略兼容 |
| `current(symbol)` | 当前已知市场快照，可包含 last、bid/ask、mark、状态和时间 |

`current()` 不保证所有字段来自同一交易所消息，因此返回对象必须携带各字段或
整体的时间戳和陈旧度信息。

### `history()` 与 `bars()`

建议职责：

- `history()`：单标的统一时间序列查询，支持 count 或时间范围；
- `bars()`：一个或多个标的的对齐 K 线窗口；
- 两者都受 `visible_ts_ns` 限制；
- `include_partial=False` 为默认值；
- 返回稳定的只读 `TimeSeriesFrame` / `BarFrame`，不直接暴露内部列表。

## 8. `ctx.clock` 与未来函数保护

**状态：已设计**

长期时钟至少提供：

```python
ctx.clock.event_ts_ns
ctx.clock.visible_ts_ns
ctx.clock.bar_open_ts_ns
ctx.clock.bar_close_ts_ns
ctx.clock.timezone
ctx.clock.include_partial
```

规则：

1. 所有查询的默认 `end` 不得超过 `visible_ts_ns`。
2. `include_partial=False` 时不暴露未结束 bar 的最终 close。
3. 指标缓存键必须包含 symbol、timeframe、参数、可见时间和 partial 模式。
4. 多标的数据对齐不能用未来一根 bar 填补当前缺口。
5. 正式回测不提供普通 `peek()`；调试未来数据必须显式启用且污染运行标记。

### 当前时间单位注意事项

当前 runtime 直接使用输入 bar 的整数 `time`，脚本 façade 使用
`datetime.fromtimestamp()` 将其解释为 Unix 秒。当前数据和测试也按秒构造。

长期设计统一到 UTC 纳秒整数，但迁移前不能在同一运行中混用秒、毫秒和纳秒。
adapter 必须在进入 `ctx` 前完成单位归一化。

## 9. 缺失和陈旧数据

稳定接口建议区分：

| 情况 | 表现 |
|---|---|
| 指标热身不足 | 返回 `None` / 缺失标记 |
| 当前 symbol 无 bar | 返回 `None` 或 `DataUnavailable` |
| 某字段不适用于市场 | 返回 `None`，并可由 capability 判断 |
| 实时数据超过最大陈旧时间 | 返回带 `is_stale=True` 的快照，禁止静默当新数据 |
| 多标的对齐缺口 | 保留缺失，不默认前向填充可交易价格 |
| 请求未订阅的大对象 | 明确错误或异步预订阅，不在回调内隐式网络拉取 |

策略示例：

```python
snapshot = ctx.data.current("BTCUSDT")
if snapshot is None or snapshot.is_stale:
    return
```

## 10. 多周期和重采样

**状态：向上整数倍聚合当前可用；多数据源与向下钻取规划中**

多周期数据必须明确：

- 原始周期；
- 目标周期；
- K 线分箱时区；
- bar 是否完成；
- 缺口处理；
- 交易日或 24/7 日界；
- 回测与实时是否使用相同聚合器。

当前 `DataProvider.bars(timeframe=...)` 已执行以下规则：

1. 请求当前周期时正常返回；
2. 请求更高且为整数倍的周期时返回连续、完整收盘的 UTC 聚合桶；
3. 未完成桶不可见；缺少任一基础 bar 的桶不输出；
4. 请求向下周期、非整数倍或不支持格式时抛明确错误。

当前只支持 `m/h/d` 周期字符串，不提供独立高周期数据源、向下钻取或交易所
特定周/月日历。基础 bar 的跨 symbol 因果对齐当前可用。

## 11. 数据 API 当前/目标对照

| 能力 | 当前 | 长期 |
|---|---|---|
| 当前已完成 bar | 可用 | 保留 |
| 单标的历史窗口 | 可用 | 返回只读 frame |
| offset 字段读取 | 主视图及 `of(symbol)` 可用 | 增加统一查询参数 |
| 内置指标 | 可用 | 缓存、注册表和结果元数据 |
| mark | USD-M 可用 | 市场能力化 |
| funding | Binance 历史回测与实时读取可用；mock 可关闭 | 历史序列查询和 live 统一事件 |
| 多 timeframe | 向上整数倍聚合可用 | 扩展多数据源、跨 symbol 对齐 |
| 多 symbol | 回测统一时钟与 stale 标记可用 | 扩展只读 frame |
| tick/depth | 不支持 | 规划中 |
| partial bar | 实时默认丢弃 | 显式配置 |
| 纳秒 clock | 不支持 | 统一可见性边界 |

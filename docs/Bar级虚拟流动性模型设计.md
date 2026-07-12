# you asked

> **研究对话原稿**：本文保存早期 Bar 级虚拟流动性讨论，不是当前实现规格。
> 当前订单能力、Bar/L1 差异与撮合边界见
> [`runtime-boundaries.md`](./runtime-boundaries.md) 和
> [`runtime-matching-engine.md`](./runtime-matching-engine.md)。

message time: 2026-07-10 12:40:33

Bar 级虚拟流动性模型，不是完整的虚拟订单簿。

  它可以近似模拟：

  - 限价单挂单、触价和部分成交
  - Maker/Taker
  - 共享成交量
  - 我方订单之间的价格时间优先
  - 市价单、止损单、跳空
  - participation 对成交能力的约束  设计一下

---

# chatgpt response

可以。这个模型最合适的定位是：

> 不伪造完整订单簿，只把每根 Bar 转换成若干个按时间排序的“虚拟流动性片段”，所有我方订单共同争夺这些有限的成交容量。

模型只长期维护：

- 我方订单
- 我方订单在同价位的 FIFO 队列
- 每个价位前方的估算外部排队量
- 当前 Bar 尚未消耗的虚拟成交容量

不保存完整外部买卖盘。

## 一、整体结构

```text
OHLCV Bar
   ↓
IntrabarPathGenerator
   ↓
LiquidityPulse[]
   ↓
BarLiquidityMatcher
   ├─ SharedLiquidityLedger
   ├─ OwnOrderQueues
   ├─ QueueAheadModel
   ├─ SpreadImpactModel
   └─ FeeModel
   ↓
Fill / PartialFill / Cancel / Remain
```

核心组件：

| 组件 | 职责 |
|---|---|
| `IntrabarPathGenerator` | 推断 Bar 内价格经过顺序 |
| `LiquidityPulse` | 表示一小段价格移动和可成交量 |
| `SharedLiquidityLedger` | 防止不同订单重复使用同一份成交量 |
| `OwnOrderQueues` | 实现我方订单的价格—时间优先 |
| `QueueAheadModel` | 估算限价单前面还有多少外部挂单 |
| `SpreadImpactModel` | 给市价单、Taker 限价单计算价差和冲击 |
| `BarLiquidityMatcher` | 驱动订单触发、撮合、部分成交 |

---

## 二、把一根 Bar 转成虚拟流动性脉冲

一根 Bar：

```python
Bar(
    open,
    high,
    low,
    close,
    volume,
    start_ts,
    end_ts,
)
```

转换成：

```python
LiquidityPulse(
    ts,
    price_from,
    price_to,
    trade_price,
    volume,
    aggressive_buy_volume,
    aggressive_sell_volume,
    bid,
    ask,
)
```

### 1. Bar 内路径

只有 OHLC 时，最高价和最低价谁先出现是不知道的。

至少存在两条合法路径：

```text
O → H → L → C
O → L → H → C
```

建议支持三种模式：

- `lower_timeframe`：优先使用更小周期 Bar，最可靠。
- `dual_scenario`：两条路径都跑，输出结果区间。
- `seeded_path`：固定随机种子选择或生成受 OHLC 约束的路径，保证可复现。

不要只靠“阳线走 O→L→H→C、阴线反过来”作为最终结果。它可以用于快速模式，但对于止损和止盈同 Bar 触发的情况，偏差会很明显。

### 2. 成交量分配

把总成交量 $V$ 分给各个 pulse：

$$
V=\sum_k V_k
$$

可以根据以下因素分配：

- 每段价格移动距离
- 开盘和收盘附近权重
- 历史成交量分布
- 更小周期 Bar 的真实 volume

如果数据里已经保存了主动买入量，可以直接使用：

```python
aggressive_buy = taker_buy_volume
aggressive_sell = volume - taker_buy_volume
```

否则再根据价格方向估算。例如上涨 pulse 中 65% 视为主动买，35% 为主动卖。这个比例必须可配置、可校准。

---

## 三、共享流动性账本

这是整个模型最重要的部分。

假设某根 Bar 成交量为 1000，最大参与率为 2%，那么所有我方订单在这根 Bar 中加起来最多只能成交：

$$
1000 \times 2\%=20
$$

不是每张订单都能成交 20。

建议维护三级限制：

```python
bar_capacity       = bar.volume * max_bar_participation
pulse_capacity     = pulse.volume * max_pulse_participation
side_capacity      = opposing_flow * max_side_participation
```

每次实际成交量：

$$
q_{\text{fill}} =
\min(
q_{\text{remaining}},
q_{\text{candidate}},
q_{\text{bar-left}},
q_{\text{pulse-left}},
q_{\text{side-left}},
q_{\text{order-cap-left}}
)
$$

其中：

- `candidate`：价格触达、排队量消耗后，真正轮到我方的成交量。
- `bar-left`：整根 Bar 剩余容量。
- `pulse-left`：当前虚拟片段剩余容量。
- `side-left`：相应主动买/卖流量剩余容量。
- `order-cap-left`：订单自己的 participation 限制。

任何成交都要同时扣减共享账本，避免多个订单重复使用同一份 Bar volume。

---

## 四、限价单与虚拟排队

### 1. 只维护我方价位队列

```python
OwnPriceQueue(
    side,
    price,
    external_ahead_qty,
    orders: deque[OrderId],
)
```

不需要生成所有 tick 的外部挂单。

例如同一价格有三张我方买单：

```text
外部排队量 8
→ 我方订单 A：5
→ 我方订单 B：7
→ 我方订单 C：3
```

主动卖出流量首先消耗 `external_ahead_qty`，然后按照 A、B、C 的顺序成交。

### 2. 外部排队量估算

如果没有 L1/L2，可以根据过去数据估算：

```python
external_ahead_qty =
    rolling_volume_density(price)
    * queue_multiplier
```

注意要使用此前已经发生的 Bar 建立历史流动性轮廓，不能在订单提交时偷看当前 Bar 最终成交量。

如果以后有 BBO 数量，可以改为：

```python
external_ahead_qty =
    visible_best_qty * visible_queue_multiplier
    + estimated_hidden_qty
```

### 3. 触价不等于成交

买入限价单只有满足以下条件才成交：

```text
价格到达或跌破限价
+ 存在主动卖出流量
+ 外部排队量已被消耗
+ participation 容量仍然存在
```

因此：

- `low == buy_limit`：可能只是触价，不保证成交。
- `low < buy_limit`：成交概率更高，但仍受容量和排队限制。
- 零成交量 Bar：不能产生被动限价成交。

### 4. 我方价格—时间优先

被主动卖单冲击时，买单按：

```text
更高买价优先 → 同价更早挂单优先
```

被主动买单冲击时，卖单按：

```text
更低卖价优先 → 同价更早挂单优先
```

改单规则建议：

- 减少数量：保留优先级。
- 增加数量：增加部分排到队尾，或者简单地全部失去优先级。
- 修改价格：一定失去原优先级。
- 撤单重挂：生成新的时间序号。

---

## 五、Maker/Taker 判定

Maker/Taker 必须记录在每一笔 `Fill` 上，不能只记录在订单上，因为一张限价单可能先 Taker 部分成交，剩余部分挂出去后又以 Maker 成交。

先通过虚拟报价模型生成：

```python
bid = reference_price - spread / 2
ask = reference_price + spread / 2
```

判定规则：

| 行为 | 分类 |
|---|---|
| 买入限价 `limit >= ask` | Taker |
| 卖出限价 `limit <= bid` | Taker |
| 非市场化限价单挂出后，被外部主动单击中 | Maker |
| 市价单 | Taker |
| Stop Market 触发后的成交 | Taker |
| Stop Limit 触发后立即穿过盘口 | Taker |
| Stop Limit 触发后挂在盘口等待 | 后续成交为 Maker |

手续费也按每个 fill 的 `maker/taker` 分别计算。

---

## 六、市价单和冲击模型

市价单不能简单地永远按 Bar open 或 close 全额成交。

建议使用连续冲击曲线，而不是制造完整档位：

$$
P_{\text{buy}}(x)
=
Ask\left(1+\eta\left(\frac{x}{Q}\right)^\gamma\right)
$$

$$
P_{\text{sell}}(x)
=
Bid\left(1-\eta\left(\frac{x}{Q}\right)^\gamma\right)
$$

其中：

- $Q$：当前 pulse 的虚拟可用流动性。
- $x$：已经消耗的数量。
- $\eta$：冲击强度。
- $\gamma$：冲击的非线性程度。

然后对成交区间积分，得到该部分成交的 VWAP。

市价单可能出现：

```text
FILLED
PARTIALLY_FILLED + 剩余取消
REJECTED_LIQUIDITY_EXHAUSTED
```

不要为了让市价单“必然成交”而突破 participation 上限。否则大订单会被模型虚假地按好价格全部吃掉。

市场化限价单使用同一套冲击模型，但成交价格不得突破限价。

---

## 七、止损单与跳空

### Stop Market

```text
未触发
→ 价格穿越 stop price
→ TRIGGERED
→ 加上触发/网络延迟
→ 转成市价单
→ 按当时 bid/ask 和冲击模型成交
```

止损价只是触发条件，不是保证成交价。

如果发生跳空：

```text
前收盘：100
卖出止损：95
下一根开盘：90
```

则应：

- 在开盘事件直接触发。
- 从开盘附近的虚拟 bid 开始成交。
- 不允许按 95 成交。

### Stop Limit

触发后只转成普通限价单。

如果卖出止损限价为：

```text
stop = 95
limit = 94
open = 90
```

订单会触发，但由于市场已经低于 94，可能完全无法成交，只能等待价格反弹。

### 跳空事件的容量

建议把跳空处理为：

```python
GapPulse(
    from_price=prev_close,
    to_price=bar.open,
    volume=0,
)
```

GapPulse 可以触发止损，但不凭空提供成交量。成交需要等待开盘处的第一个有 volume 的 pulse。

已经提前挂出的限价单如果被跳空跨过，可以在开盘流动性中获得 Maker 成交资格；默认成交价取限价，价格改善另做可配置项。

---

## 八、每个 pulse 的处理顺序

推荐固定为：

```text
1. 应用已经到达交易所的下单、撤单、改单
2. 更新虚拟 bid / ask
3. 检查价格路径是否触发 Stop
4. 激活已完成触发延迟的 Stop 订单
5. 撮合市价单和市场化限价单
6. 使用主动买卖流量冲击被动限价队列
7. 扣减共享容量
8. 生成 Fill、手续费和账户更新
9. 处理 OCO / bracket 联动
10. 发出 execution callback
```

所有同时间事件再使用单调递增的 `sequence_id` 决定顺序，保证回放结果完全确定。

---

## 九、避免同 Bar 偷看未来

如果策略通过 `on_bar_close(bar_t)` 看到了完整的第 $t$ 根 Bar，那么它提交的普通订单默认只能从：

```text
第 t+1 根 Bar 的开盘
```

开始参与撮合。

不能读取完 `bar_t.close/high/low` 后，又让订单回到 `bar_t` 内部成交。

可以保留一个显式配置：

```python
cheat_on_close = False
```

如果用户主动开启，报告中必须标记。

---

## 十、推荐接口

```python
class BarLiquidityMatcher:
    def begin_bar(
        self,
        bar: Bar,
        previous_close: Decimal | None,
    ) -> None:
        ...

    def accept_order(self, order: SimOrder) -> None:
        ...

    def cancel_order(self, order_id: str, accepted_ts: int) -> None:
        ...

    def run_bar(self) -> list[ExecutionEvent]:
        ...

    def snapshot(self) -> MatcherSnapshot:
        ...
```

主要输出：

```python
Fill(
    order_id,
    symbol,
    ts,
    price,
    qty,
    liquidity="maker" | "taker",
    fee,
    reason=(
        "market"
        | "marketable_limit"
        | "passive_trade"
        | "stop_trigger"
        | "gap_trigger"
    ),
    bar_id,
    pulse_id,
    path_scenario,
    queue_ahead_before,
    queue_ahead_after,
    capacity_before,
    capacity_after,
    model_flags,
)
```

这些字段会让你以后排查“为什么这张单成交了”变得非常容易。

---

## 十一、一个简单例子

某个向下 pulse：

```text
pulse volume              = 120
主动卖出量                 = 80
Maker participation       = 10%
当前 Maker 买单容量        = 8
外部排队量                 = 3

我方买单 A：5，先挂
我方买单 B：7，后挂
```

主动卖出流量先消耗 3 的外部排队量。

虽然剩余外部流量很多，但 participation 限制我方最多使用 8：

```text
A 成交 5
B 成交 3
B 剩余 4 继续挂单
```

这同时实现了：

- 触价与部分成交
- 共享成交量
- 外部排队近似
- 我方价格时间优先
- participation 硬约束

---

## 十二、建议的 V1 范围

第一版先实现：

- OHLC 两种路径
- 16～32 个 pulse
- 市价、限价、Stop Market、Stop Limit
- 共享 Bar/pulse/side 成交容量
- 我方同价 FIFO
- 外部 `queue_ahead_qty`
- Maker/Taker 按 fill 判定
- 固定 spread + 简单冲击曲线
- 跳空处理
- 完整撮合审计日志

暂时不要做：

- 完整外部多档盘口
- 外部订单逐笔新增/撤销
- 隐藏单、冰山单的精确还原
- 真实交易所队列位置
- 复杂盘口冲击恢复

以后换成 `L1Matcher` 或逐笔撮合器时，订单接口和 `ExecutionEvent` 不需要变化，只替换流动性来源与撮合实现即可。

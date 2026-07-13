# R3 双路径与安全缩量交付记录

> 状态：**已完成（独立 Gate，R7 前不接管 runtime）**
> 完成日期：2026-07-12
> 目标规范：[完整风险系统目标架构](../system-design/13-risk-system-target-architecture.md)
> 路线图：[完整风险系统收敛路线图](./17-risk-system-convergence-roadmap.md)

R3 建立交易所无关的最终数量计算与原子风险预占。它已经可以从冻结的政策、快照、
纯内核评估和标准化交易规则生成 `PASS / CLIP / REJECT`，但在 R7 一次性切换前不会
替换当前 runtime 的临时 `RiskEngine`，也不会连接 Demo 或 Live 下单路径。

## 1. 代码边界

| 模块 | 职责 |
|---|---|
| `liang/risk/gate_types.py` | 标准化订单意图、交易规则、预检和最终放置结果 |
| `liang/risk/sizing.py` | 纯数量分类、风险计量、连续上限、步长和最小订单处理 |
| `liang/risk/gate.py` | 最新预算重算、不可变决定生成和原子预占编排 |
| `liang/risk/ledger.py` | 在同一账本锁内执行 Gate 计算与 R2 预占 |

`RiskOrderIntent` 只接受 `Decimal` 数量和金额，不包含 Binance 字段。后端差异只通过
`ExecutionBackend`、能力矩阵和 `InstrumentTradingRules` 输入。

## 2. 双风险路径

受保护路径仅接受满足全部条件的 `ProtectionPlan`：后端能力支持、执行类型和价格源
匹配、已确认、可执行、数量绑定、可审计、reduce-only 且覆盖当前批准数量。线性产品
每单位最大损失为：

```text
multiplier * (
    abs(entry_price - stop_price)
    + entry_price * (round_trip_fee_ratio + round_trip_slippage_ratio)
    + entry_price * gap_latency_buffer_ratio
)
```

保护不足时先限制到覆盖数量；保护无效时明确记录
`risk.gate.protection_invalid_fallback`，并回退到 `UNPROTECTED` 名义敞口计量，不能把
本地意图冒充为有效保护。

未保护路径按名义敞口同时受单笔、品种、账户、保证金和流动性上限约束。动态模式还
应用四层账本剩余预算、动态状态倍率和未保护倍率；`guardrail_only` 跳过这些动态
预算缩放，但仍执行硬规则、灾难状态和所有绝对上限。

2026-07-13 对抗硬化额外固定：sticky `HALTED` 对所有模式都是零数量硬上限；快照
超过政策年龄即拒绝；投影初始保证金不得越过政策利用率；活动快照订单与 Ledger
预占共同消费 `max_open_orders`；同一保护计划的覆盖数量在 Ledger 临界区内原子消费。
单向持仓 `PositionSide.BOTH` 固定为 BUY 先减空、SELL 先减多，剩余数量才增加反向
风险。

## 3. 数量与决定顺序

固定顺序如下：

```text
订单语义与快照校验
  -> REDUCING / PROTECTED / UNPROTECTED 分类
  -> 硬规则和可选动态规则
  -> 连续数量上限取最小值
  -> quantity_step 向下取整
  -> minimum_quantity / minimum_notional 检查
  -> PASS / CLIP / REJECT
  -> 风险增加订单原子预占
```

`auto` 接受安全缩量；`all_or_none` 在新增风险数量不能全量通过时拒绝。合法减仓不
消费风险预算，数量超过现有仓位时可向零仓位夹紧。单一反转意图不会在一次决定中
隐式越过零仓位：`auto` 最多夹到平仓，`all_or_none` 拒绝；原子拆分为“先平后开”
留给 R6 的跨后端编排。

`preflight()` 是无预占估算。`evaluate_and_reserve()` 必须在账本锁内重新读取预算并
重新计算；只有最终 `PASS/CLIP` 的风险增加决定会产生预占。并发请求因此不能重复
消费同一份动态预算。

## 4. 决定证据

最终 `RiskDecision` 保存请求和批准数量、名义额、风险额、保护分类、缩量政策、全部
原因、决定性规则、规则结果、快照/政策/模型/能力版本和预占标识。固定契约向量的
canonical JSON SHA-256 为：

```text
60cf514a7f9ec40fd8156081189de955cbbe087c5202966945ac8f823b6f0ef4
```

## 5. 定向验收

执行命令：

```powershell
.\.venv\Scripts\python.exe -m compileall -q liang\risk
.\.venv\Scripts\python.exe -m ruff check liang\risk tests\test_risk_gate.py
.\.venv\Scripts\python.exe -m pytest tests\test_risk_gate.py -q
```

结果：编译通过，Ruff 通过，`21 passed`。覆盖受保护最大损失、无效保护降级、硬上限、
动态倍率、步长和最小名义额、reduce-only、反转、预检非授权、最终重算和并发原子
竞争，以及 HALTED、过期快照、投影保证金、挂单槽、保护覆盖和 `BOTH` 对抗反例。

## 6. 未包含范围

- R4 只读策略接口和 R5 产品证据已经独立完成，但尚未接入当前 runtime。
- 尚未完成反转拆单和 Bar/L1/Demo/Live parity；属于 R6。
- 保护取消/失败/替换后的风险迁移，以及成交/持仓快照的因果水位线属于 R6/R8；它们
  是 R7 切换阻断项。
- 尚未替换当前 runtime `RiskEngine`；只允许在 R7 一次性切换。
- 没有启用 Live、连接 mainnet、读取真实密钥或发送真实订单。

# 风险系统 R0 契约冻结记录

> 状态：**已完成（领域契约，不代表订单运行路径已切换）**
> 完成日期：2026-07-12
> 目标规范：[完整风险系统目标架构](../system-design/13-risk-system-target-architecture.md)
> 后续实施：[完整风险系统收敛路线图](./17-risk-system-convergence-roadmap.md)

本文是 R0 的评审和验收记录。字段真相位于 `liang/risk/contracts.py`，版本化编解码
位于 `liang/risk/serialization.py`，后端保护能力位于
`liang/risk/capabilities.py`。这三个模块不导入 runtime、交易所 SDK 或网络客户端，
也尚未接入现有订单 Gate。

## 1. 冻结结论

R0 冻结了以下边界：

1. 策略模式只有 `dynamic` 和 `guardrail_only`；后者只跳过动态预算。
2. 缩量政策只有 `auto` 和 `all_or_none`，Gate 结果只有 `PASS / CLIP / REJECT`。
3. 动态状态为 `NORMAL / CAUTION / DELEVERAGE / LOCKED`，灾难状态 `HALTED`
   独立保存，二者不能相互替代。
4. 风险增加分为 `PROTECTED` 和 `UNPROTECTED`；减仓单独标记 `REDUCING`。
5. 只有 `ACTIVE`、可执行、数量绑定、已确认且可审计，同时通过当前后端能力声明的
   `ProtectionPlan`，才能进入最大损失路径。
6. `UNKNOWN` 不是终态。订单和预占进入 `UNKNOWN` 后必须保留剩余数量和风险，直到
   对账确认终态。
7. 公共契约使用交易所无关字段；Binance 字段不得进入 `liang.risk`。
8. R0 不提供风险计算、账本写入或下单许可。当前 runtime Gate 在 R7 前仍是唯一
   订单前检查路径。

## 2. 单位与方向

所有后端使用同一套字段单位，不允许 adapter 改变公共字段含义：

| 字段后缀或类型 | 统一单位与编码 |
|---|---|
| `*_amount` | `risk_currency` 计价金额；当前政策使用 `USDT` |
| `*_notional_amount` | `risk_currency` 计价的绝对名义额，不带方向 |
| `*_ratio` | 十进制比例，`0.05` 表示 5%，不是 5 |
| `*_multiple` | 倍数，例如杠杆 `20` 表示 20x |
| `*_quantity` | 标的基础资产数量，非负；方向由 `OrderSide`、`PositionSide` 表达 |
| `*_price` | 每一单位基础资产对应的报价资产价格 |
| `*_count` | 非负整数 |
| `*_ms` | UTC Unix epoch 毫秒或毫秒时长，按字段名区分 |

内存数值类型为有限 `Decimal`。JSON 中所有 `Decimal` 必须编码成规范十进制字符串，
例如 `"0.05"`；JSON 浮点数 `0.05` 会被拒绝。规范编码去除多余尾零、禁止指数、
`NaN` 和无穷值，确保同一对象产生相同字节。

## 3. 公共对象与字段分类

`required` 表示 v1 envelope 必须出现，即使值为空元组；`optional` 表示字段仍必须
出现，但值可以为 `null`；`capability-gated` 表示只有对应模式、订单路径或后端能力
满足时才允许非空或生效。v1 reader 对缺失字段和未知字段都 fail closed。

| 对象 | Required | Optional / capability-gated |
|---|---|---|
| `RiskPolicy` | 标识/版本、模型版本、创建时间、币种、时区、默认模式、硬上限、预算、成本、状态倍率、规则 | 无省略字段；禁用规则仍以显式 `enabled=false` 保存 |
| `RiskSnapshot` | 快照/运行/后端、账户、策略、品种、预算、订单、数据质量、状态、版本和时间 | `reconciliation_id` optional；品种 `mark_price/price_source` 必须成对出现；策略动态预算只允许 `dynamic` 使用 |
| `ProtectionPlan` | 计划/策略/品种、后端、持仓方向、执行类型、触发价、覆盖数量、状态、所有者、能力版本、失败行为和时间 | `limit_price` 只允许 `STOP_LIMIT`；执行/审计引用与确认时间在 `ACTIVE` 时必填；`replaces_plan_id` 与正的替换序号成对出现 |
| `RuleResult` | 规则/作用域、硬或动态层、触发、状态要求、拒绝/停机、原因、快照/政策版本和时间 | 数量上限 optional；观测值与阈值成对出现；金额指标必须带币种 |
| `RiskDecision` | 意图/账户/策略/品种、模式、政策、结果、风险路径、请求/批准数量与金额、规则证据和版本 | `PROTECTED` 必须有保护 ID；批准的风险增加必须有预占 ID；`REJECT` 不得有预占；决定性规则在纯 `PASS` 时可为空 |
| `RiskReservation` | 决定/订单/账户/策略/品种、订单状态、数量和风险守恒项、事件版本与时间 | `PROTECTED` 必须有保护 ID；`UNKNOWN` 必须要求对账且不得释放未确认部分 |
| `RiskState` | 动态档位/倍率、独立灾难状态、原因、进入/迁移/评估时间、高水位、交易日边界、连亏数和恢复条件 | 最短保持截止时间 optional；非正常或停机状态必须有原因 |

为表达顶层对象，v1 同时冻结了账户、品种、策略配置、四层预算、订单风险、数据质量、
硬上限、动态规则和后端能力等嵌套对象。所有集合使用 tuple，所有 dataclass 为
`frozen=True, slots=True`。回撤、日亏、连亏、保证金和数据时效指标在 v1 只允许
`ACCOUNT` scope；未保护风险和 UNKNOWN 订单计数允许按账户、策略、品种或订单作用域
展开。不可计算的 metric/scope 组合在政策构造时直接拒绝。

## 4. 已覆盖的恢复与订单状态

契约可以无歧义表达：

| 场景 | 契约表达 |
|---|---|
| 多策略共享账户 | `RiskSnapshot.strategies` 和每张订单稳定 `strategy_id` |
| 多品种 | `instruments`、symbol scope 预算和订单均使用规范大写 symbol |
| 部分成交 | `filled + remaining + released = approved` |
| 风险守恒 | `held + converted + released = approved_risk` |
| 未知提交或撤单 | 订单/预占状态 `UNKNOWN`、`reconciliation_required=true`，held 不释放 |
| 保护替换 | 新计划保存 `replaces_plan_id` 和递增 `replacement_sequence` |
| 重启恢复 | `RiskState` 保存状态版本、高水位、交易日、连亏和恢复条件；快照保存 `recovery_epoch` 与对账 ID |
| 动态屏蔽 | `guardrail_only` 的策略动态预算必须为 `null`，硬 Gate 语义不变 |

R2 会实现状态迁移和持久账本；R0 只保证这些状态可以被严格表达、序列化和校验。

## 5. 序列化与版本规则

每个顶层对象使用同一 envelope：

```json
{
  "schema": "liang.risk",
  "schema_version": 1,
  "contract_type": "RiskState",
  "payload": {
    "dynamic_level": "CAUTION",
    "dynamic_multiplier": "0.5"
  }
}
```

上例为结构节选；真实 v1 payload 必须包含 `RiskState` 的全部字段。

版本规则固定如下：

| Writer | Reader | 结果 |
|---|---|---|
| v1 | v1 | 严格读取并运行对象不变量校验 |
| v1 增加未知字段但不升版 | v1 | 拒绝，禁止静默漂移 |
| v1 缺少 required 或 optional 字段 | v1 | 拒绝 |
| v2 或更高 | v1 | 拒绝，必须先提供显式迁移器 |
| v1 未知 enum | v1 | 拒绝 |
| v1 JSON number 传入 Decimal 字段 | v1 | 拒绝，避免二进制浮点污染 |

字段增删、字段含义/单位变化和 enum 删除必须提升 `schema_version`。enum 新增也必须
提升版本，因为旧 reader 会 fail closed。政策的 `policy_version`、模型的
`model_version` 和后端的 `capability_version` 独立于 wire schema 版本，任何风险决定
必须同时记录它们。

## 6. ProtectionPlan 后端能力矩阵

该矩阵冻结的是当前标准执行路径能够证明的事实，不是交易所接口理论能力：

| 后端 | `STOP_MARKET` | `STOP_LIMIT` | 可用价格源 | v1 结论 |
|---|---|---|---|---|
| Bar | `MODELED` | `MODELED` | `LAST` | 可进入受保护回测路径，但没有 venue 保证 |
| L1 | `MODELED` | `MODELED` | `LAST / MARK` | 可进入受保护回放路径，但只基于可观察 L1 与模型 |
| Demo | `UNSUPPORTED` | `UNSUPPORTED` | 无 | 标准 live gateway 当前只提交 MARKET/LIMIT，必须降级 `UNPROTECTED` 或拒绝 |
| Live | `UNSUPPORTED` | `UNSUPPORTED` | 无 | 与 Demo 相同；Live 仍默认关闭且没有任何新增授权 |

`ProtectionPlan.qualifies_for_protected_path` 只证明计划自身材料齐全；还必须通过
`protection_plan_is_supported()` 对 capability version、后端、执行类型、所有者和
价格源逐项核对。两者任一失败都不能按最大损失放大仓位。

## 7. 契约测试清单

测试入口为 `tests/test_risk_contracts.py`，当前固定覆盖：

- 七个目标领域对象和后端能力对象的严格 round-trip；
- 相同对象的字节级稳定 JSON 向量；
- 多策略、多品种、部分成交、UNKNOWN 与恢复状态；
- 数量/风险守恒和确认撤单后的释放；
- 保护激活、替换、能力版本不匹配及 Demo 降级；
- `PASS / CLIP / REJECT`、`auto / all_or_none` 不变量；
- 未来版本、未知/缺失字段、重复 JSON key、未知 enum、float 和非规范 Decimal 拒绝；
- dataclass 冻结、tuple 集合及单位校验。

定向验收命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_risk_contracts.py -q
```

验收结果：`19 passed`。

全量回归与文档验收：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\check_docs.py
```

结果：`709 passed`；文档检查通过 `42` 个现行/链接文件和 `141` 条本地链接。

## 8. 下一步边界

R1 可以在 `liang.risk` 内新增纯规则协议、聚合器和状态机，但必须保持：

1. 不访问网络、不写账户、不提交订单。
2. 相同 `RiskPolicy + RiskSnapshot` 产生规范字节一致的结果。
3. 异常输入不能默认为安全。
4. 不修改或删除当前 runtime Gate。
5. 新字段需要先按本文版本规则更新契约，不能由规则实现偷偷引入。

# 14 · NautilusTrader 备选底座架构与迁移测试参考

> 状态：**历史/冻结参考；不属于当前路线图，不授权实施迁移**
> 初始评估日期：2026-07-13
> 冻结日期：2026-07-13
> 当前决策：Liang 继续发展现有自研 runtime、Strategy Bundle 和风险系统；
> NautilusTrader 仅作为未来可能的备选底座、架构对照和测试基准。
> 启用条件：只有用户以后再次明确决定立项，本文才可转为候选实施方案；在此之前不得
> 据此安装依赖、冻结当前 runtime、改写策略接口或调整风险路线。
> 上游核对基线：NautilusTrader `develop`
> `ba64d945b9299cc15b182d04d5828b714f40ea01`（2026-07-12）；最新正式发布为
> `v1.230.0 Beta`（2026-06-29）。接入时必须重新记录并固定实际版本。

本文保留一次完整的外部底座评估，供未来比较架构、设计 provider contract、构造
parity/golden test 和评估迁移成本。它不是现行规范；当前事实和实施方向以
[运行时边界](../runtime-boundaries.md)、风险路线、代码和测试为准。任何未来评估也不得
降低 [`AGENTS.md`](../../AGENTS.md) 中的 exchange adapter、Demo 默认和 Live 安全约束。

## 1. 原始备选方案摘要（冻结）

以下内容描述当时评估的假设方案，不代表当前产品定义：

> Liang 是面向单机、单用户的量化策略工作台和运行控制平面。它负责让用户创建、
> 冻结、验证、比较、调度和审计策略；NautilusTrader 负责确定性事件循环、市场模型、
> 订单与账户状态、回测执行、Live 对账和 venue 连接。

若未来重新立项，可参考“先冻结、再包边界、逐项迁移、证据通过后切换”的方式：

1. 届时现有自研 runtime 停止新增通用内核能力，只允许缺陷、安全和迁移支持修复。
2. NautilusTrader 只能通过 Liang 的运行时 provider 和 exchange-adapter 配置边界接入。
3. Strategy Bundle、验证、报告、产品级风险政策、前端和任务编排继续由 Liang 拥有。
4. 每条策略和每种 mode 独立迁移；没有对等证据时继续走 legacy 路径。
5. 旧内核在完成全部迁移门槛前不删除，也不再作为长期架构扩建。

## 2. 为什么曾考虑该备选方案

截至核对基线，上游已经提供：

- Rust/Cython/Python 组成的事件驱动内核和统一时间模型；
- Backtest、Sandbox/模拟和 Live 共用的策略与执行架构；
- `DataEngine`、`RiskEngine`、`ExecutionEngine`、Portfolio、Cache 和 MessageBus；
- 订单状态、仓位、账户、撮合、对账、恢复和多 venue adapter；
- Binance Spot、USD-M/COIN-M、Demo/Testnet/Live 环境和标准化数据/执行客户端；
- tick、bar、order book 和自定义数据回测，以及复杂订单和执行算法。

继续自研同类机制会把主要投入消耗在维护基础设施，而不是 Liang 的用户价值。更关键的
互补关系来自 NautilusTrader 自己声明的开源非目标：UI dashboard、分布式/批量回测
编排、集成参数优化和外部监控不由其核心项目负责。这些正是 Liang 已经建设或适合继续
建设的产品层。

本决策不等于接受上游所有宣传，也不等于已证明集成可行。API 仍在演进，v2 仍处于
迁移阶段；Windows 精度、策略生命周期、报告映射、风险插入点和 Demo 行为都必须以
固定版本的可执行试验为准。

上游事实来源：

- [项目说明](https://github.com/nautechsystems/nautilus_trader/blob/develop/README.md)
- [架构](https://nautilustrader.io/docs/latest/concepts/architecture)
- [Live 与对账](https://nautilustrader.io/docs/latest/concepts/live)
- [Adapter](https://nautilustrader.io/docs/latest/concepts/adapters)
- [策略](https://nautilustrader.io/docs/latest/concepts/strategies)
- [Binance 集成](https://nautilustrader.io/docs/latest/integrations/binance)
- [项目范围](https://github.com/nautechsystems/nautilus_trader/blob/develop/ROADMAP.md#open-source-scope)

## 3. 备选产品边界

### 3.1 Liang 继续负责

- React 研究与运行工作台、FastAPI 产品 API、CLI 和进程管理器；
- Strategy Bundle 的 manifest、稳定 ID、参数 schema、测试、完整冻结与 hash；
- 数据集发现、质量说明、任务编排、验证套件和实验比较；
- 规范化报告、历史兼容、风险证据、AI Context 和 UI 解释；
- 产品级风险政策、策略/账户预算、审批、Live 门禁和操作审计；
- `backtest`、`demo`、`live` 的产品语义和 fail-closed 安全默认值；
- 引擎版本、策略版本、数据版本、政策版本和配置的可复现 provenance。

### 3.2 NautilusTrader 负责

- 事件循环、时钟、事件顺序和 backtest/live 共用的执行语义；
- instrument、order、fill、position、account 和 portfolio 领域状态；
- 回测撮合、订单簿/Bar/Tick 执行、费用和保证金等引擎机制；
- 订单生命周期、执行路由、Cache、持久事件和 Live reconciliation；
- 数据客户端、执行客户端和 Binance 等 venue adapter；
- 引擎级 pre-trade 校验、余额/保证金检查、订单限频和基础交易状态。

### 3.3 Liang 不再建设

- 新的通用撮合器、订单状态机、账户/仓位账本或跨 venue 领域模型；
- 新的 Binance REST/WebSocket transport 或上游已有的通用 adapter；
- 为追平成熟引擎而增加的订单类型、TIF、执行算法或恢复机制；
- 与上游平行维护的完整 backtest/live 事件循环；
- 仅为证明“自研完整性”而存在、没有产品差异化的基础设施。

## 4. 备选目标架构

```text
React / CLI / Agent
        |
        v
Liang Product API + Task Orchestrator
        |
        +--> Strategy Bundle / Validation / Reports / Evidence
        |
        +--> Liang Risk Policy + Live Authorization
        |
        v
RuntimeProvider boundary
        |
        +--> NautilusRuntimeProvider --------------+
        |                                          |
        |     Nautilus Strategy / Data / Risk / Execution / Cache
        |                                          |
        |     VenueAdapterProvider                  |
        |       +--> Binance adapter                |
        |       +--> future venue adapter           |
        |                                          |
        +<-- normalized events, status and report --+

        +--> LegacyLiangRuntimeProvider
             仅供未迁移策略、历史复现和迁移对照
```

依赖只能向下：前端、任务、Bundle、验证和报告不能导入 NautilusTrader 对象。只有
`NautilusRuntimeProvider` 和它的私有映射模块可以依赖上游 API。上游对象必须在边界内
转换为 Liang 的稳定 DTO、事件和报告；不得直接序列化后透传给前端。

## 5. 两个可替换边界

### 5.1 `RuntimeProvider`

目标 provider 是产品任务与交易引擎之间的防腐层。名称和 Python 签名在 T1 实现时
冻结，但语义现在确定。

输入至少包括：

- frozen Bundle ID、Bundle hash、接口版本和代码快照；
- resolved 参数、universe、timeframe、market 和 instrument 映射；
- `backtest/demo/live` mode、venue、账户引用和 adapter 配置引用；
- immutable 数据集引用及 checksum，或实时数据订阅声明；
- 初始资本、费用/执行配置、风险政策 ID/version 和运行限制；
- 固定的 provider 名称、引擎版本和 capability snapshot。

输出至少包括：

- 追加式 task/runtime 事件和稳定状态机；
- 规范化 order/fill/position/risk 事件；
- 规范化 `BacktestAnalysisReport` 或 live session summary；
- 引擎、adapter、数据、Bundle、政策和配置 provenance；
- 可恢复状态引用、停止结果和未解决订单说明；
- 结构化失败类别，不泄漏上游异常作为公共契约。

provider 必须公开能力而不是让调用者猜测，例如：数据类型、支持的订单类型、对冲模式、
checkpoint/reconciliation、Demo 环境和多策略能力。能力不足时在任务启动前拒绝，不在
运行中静默降级。

### 5.2 `VenueAdapterProvider`

Exchange 访问仍必须通过可替换边界。NautilusTrader 自带 adapter 不意味着 Liang 上层
可以直接构造 Binance client。目标规则是：

1. 上层只提交 `venue + market + mode + account_ref` 和能力需求。
2. Liang 的 exchange 配置层先应用 mode 与 Live 安全政策。
3. `NautilusRuntimeProvider` 再将中立配置转换为对应的 Nautilus data/exec client。
4. Binance 名称、枚举、凭证变量和原始字段只存在于 provider 私有实现中。
5. 新 venue 通过注册 provider/factory 加入，不修改产品层任务或策略契约。

当前 `liang.exchange` 可以演进为该解析和安全边界；现有 Spot/Futures adapter transport
在迁移后退休，而不是让两组 transport 长期并存。

## 6. Mode 和 Live 安全不变量

NautilusTrader 的上游默认值不能覆盖 Liang 的产品安全语义。尤其 Binance 上游配置的
缺省环境是 Live，Liang **禁止依赖该缺省值**。

| Liang mode | 目标执行 | 强制规则 |
|---|---|---|
| `backtest` | Nautilus Backtest engine/node | 不创建任何网络 data/exec client；数据只能来自冻结输入 |
| `demo` | Trading node + venue Demo/Testnet adapter | 默认模式；显式传递 Demo 环境；只使用独立 Demo 凭证 |
| `live` | Trading node + venue Live adapter | 默认关闭；必须满足现有全部 enable、确认、单次写确认和限额 |

不可削弱的不变量：

- 缺少 mode 时解析为 `demo`，不能继承上游 Live 默认值；
- `backtest` 配置出现网络 client、API key 或 account write 能力时立即拒绝；
- Demo 与 Live 凭证命名和加载路径分离，不能回退复用；
- Live 配置必须显式填写环境，禁止 `None`、空值或“使用上游默认”；
- provider 构造、node 启动和每次写操作都检查 Live 授权，不能只在 UI 检查；
- 测试不得连接 mainnet、读取真实密钥或发送真实订单；
- 初次迁移只开放 backtest 和 Demo，Live 保持关闭直到 T7 单独验收。

## 7. Strategy Bundle 的去留

Strategy Bundle 是 Liang 的产品资产，继续作为策略的文件、身份、参数、测试和可复现
边界。它不是交易引擎，因此不随 legacy runtime 一起删除。

迁移原则：

1. 当前 `ctx-v1` Bundle 保持可读，并由 legacy provider 运行，直到逐策略迁移。
2. 目标接口使用单独版本标识；暂定名 `nautilus-v1`，T1/T2 spike 后再冻结名称和字段。
3. 目标策略采用 NautilusTrader 原生 Strategy 生命周期或极薄的 Liang 基类，不重新
   仿制完整 `ctx` API。
4. manifest 继续拥有稳定策略 ID、市场/周期、参数 schema、风险声明和 Bundle hash。
5. loader 将 frozen manifest 映射为固定版本的 StrategyConfig；策略不得自行读取凭证、
   构造 venue client 或选择 Live。
6. Bundle 私有 `lib/`、tests 和 fixtures 继续保留；测试可以使用 provider testkit。
7. 不做不受验证的批量语法转换。每个策略通过 golden data、事件和报告比较后迁移。

旧 `ctx-v1` 的价值是兼容和迁移 oracle，而不是要求新 provider 模拟所有内部细节。
只有对策略作者确有价值、且不与上游 API 冲突的高层 helper 才迁移为 Liang SDK。

## 8. 风险系统重新分层

### 8.1 上游引擎级风险

固定版本核对显示，NautilusTrader RiskEngine 已覆盖 instrument price/quantity/notional
校验、free balance/保证金影响、reduce-only、每单最大名义额、提交/修改限频，以及
`ACTIVE/REDUCING/HALTED` 交易状态。这些机制应由上游引擎拥有，且必须保持
`bypass = false`。

Liang 不再重复维护这些通用机制的第二套权威实现。现有重复检查在迁移期只作为 parity
oracle；切换后删除或降级为 provider 配置验证。

### 8.2 Liang 产品级风险

`liang.risk` R0-R5 不整体删除，而是按以下三类处理：

| 分类 | 现有资产 | 转型处理 |
|---|---|---|
| 直接保留 | 风险领域契约、policy/model version、稳定 reason code、Bundle 风险声明、报告、API、UI、AI Context | 继续由 Liang 拥有 |
| 适配后保留 | 四层预算、原子预占、动态状态、最大损失、ProtectionPlan、安全 CLIP、策略只读风险视图 | 改为消费 Nautilus 权威快照和事件；通过唯一可靠插入点执行 |
| 计划退休 | 与 instrument、余额、保证金、订单状态和限频重复的 runtime guardrail | 上游 parity 通过后删除 |

R0-R5 的契约和对抗测试仍有价值，但不自动证明它们可以直接接到 NautilusTrader。
特别是 reservation、迟到 fill、外部订单和 reconciliation 必须重做 adapter 语义验证。

### 8.3 单一裁决链

一张订单的目标链路是：

```text
Strategy intent
  -> Liang product policy Gate（预算、策略政策、审计、可选安全缩量）
  -> Nautilus RiskEngine（引擎与账户硬校验，禁止 bypass）
  -> Nautilus ExecutionEngine
  -> Venue execution adapter
```

规则必须有明确所有者。相同预算不能被两套账本分别预占；相同订单状态不能由 Liang 和
Nautilus 各自推进。Liang Gate 记录 policy decision，Nautilus order/fill/cache 是执行
事实，二者通过稳定 correlation ID 关联。

在以下问题全部验证前，产品只能显示 `staged/evidence-only`，不得声称新 Gate 已经接管：

- 是否存在所有 Bundle 订单和执行算法都无法绕过的命令插入点；
- 多策略同账户并发时，最新 Nautilus 快照和 Liang reservation 是否原子一致；
- startup reconciliation、external order 和未知提交结果如何占用/释放预算；
- fill、cancel、reject、expire、replace 和迟到事件如何幂等映射；
- ProtectionPlan 由 venue、Nautilus emulation 还是 Liang 管理，失效时如何迁移风险；
- node restart 后 policy ledger、Nautilus cache 和 venue 状态如何收敛；
- CLIP 后的数量是否仍满足 instrument precision、最小名义额和上游硬限制。

若固定版本不存在可靠的内核插入点，不能用“策略自觉调用 helper”冒充硬 Gate。此时应
保留上游原生硬风险，并把 Liang 动态风险暂时限定为建议、观测或下单前产品审批，直到
找到可证明不可绕过的扩展方式。

## 9. 数据、验证与报告

### 9.1 数据

Liang 继续拥有数据集身份、导入、质量、checksum 和 UI 工作流。底层回测输入优先映射
到 Nautilus 原生 catalog/data type，避免再维护一套事件解析和回放格式。

迁移时必须显式记录：

- timestamp 单位、时区、事件时间与接收时间；
- symbol 到 Nautilus `InstrumentId`/venue 的稳定映射；
- Price/Quantity/Money 精度，尤其 Windows wheel 的精度模式；
- BarType、price type、aggregation source 和 closed/open bar 语义；
- quote、trade、L1/L2/order book 数据的能力和缺失声明；
- funding、mark、fees、instrument definition 和 leverage/margin 数据来源。

### 9.2 验证

Walk-forward、敏感性、Monte Carlo、压力和过拟合诊断仍是 Liang 产品能力。验证 runner
通过 `RuntimeProvider` 重复创建隔离 run，不依赖上游内部对象。上游“一进程一个 node”
限制意味着并行隔离优先使用多进程，由 Liang task orchestrator 管理。

### 9.3 报告

前端继续只消费 Liang 的规范化报告。迁移不是把上游 analyzer JSON 原样返回，而是建立
显式 mapper：

```text
Nautilus events / cache / portfolio / analyzer
                    |
                    v
Liang normalized report + provenance + mapping warnings
```

历史报告继续可读。字段语义无法严格映射时新增 provider/version/mapping warning，不用
伪造数值填满旧字段。旧引擎和新引擎的结果差异必须能归因到数据、撮合、费用、精度或
策略迁移，不能只用收益率相近作为通过标准。

## 10. 未来迁移的参考阶段和验收门

### T0 · 固定上游基线与可行性 spike

交付：

- 选定精确 release/commit 和 Python API 代际，禁止运行时跟随 `develop` 漂移；
- 用项目 `.venv` 验证 Windows/Python 3.14 安装、import 和最小 BacktestNode；
- 运行官方最小策略，记录生命周期、事件、精度、异常和清理行为；
- 验证 Binance Demo data/exec 配置可以显式选择，且不触及 Live；
- 形成 capability/差距表，不修改现有默认运行路径。

通过门：同一冻结输入重复运行结果确定；进程可干净退出；没有隐式网络或 Live；版本和
精度可记录。失败则停在 legacy，不通过增加胶水掩盖根本不兼容。

### T1 · 建立 provider 防腐层

交付：

- 新建独立 `liang/runtime/` provider 契约和 capability DTO；
- 实现 `LegacyLiangRuntimeProvider`，先证明现有 API 可经同一边界运行；
- 实现最小 `NautilusRuntimeProvider`，仅支持冻结数据的 backtest；
- 建立 instrument、时间、Decimal、order/fill/status/error 映射测试；
- provider 之外禁止 import `nautilus_trader` 的架构测试。

通过门：产品任务不感知引擎对象；provider 选择显式；旧路径行为不回归；未知能力会在
启动前拒绝。

### T2 · 迁移第一个 Bundle

交付：

- 冻结目标 Bundle interface 和 StrategyConfig 映射；
- 迁移 `example-sma-cross`，保留 legacy 版本作为 oracle；
- 测试初始化、warm-up、数据订阅、下单、停止和 Bundle ID/hash provenance；
- 更新 Strategy Skill 和 testkit，但不批量重写其他策略。

通过门：没有未来数据；相同信号时点可解释；订单和交易事件完整；报告能关联 frozen
Bundle；策略不能访问 adapter、凭证或 mode 开关。

### T3 · 回测与报告切换候选

交付：

- Bar、trade/quote 和需要保留的数据类型映射；
- 费用、滑点、延迟、funding、mark、margin 和 liquidation 能力审计；
- 规范化报告 mapper 与 golden fixture；
- validation suite 通过 provider 运行；
- legacy/new 差异报告和已知不等价清单。

通过门：因果、确定性、现金/仓位守恒、订单生命周期和报告 schema 通过；数值差异均有
明确原因；前端无需知道 provider。

### T4 · 风险政策接入

交付：

- 上游 RiskEngine 与 Liang R0-R5 的逐规则所有权矩阵；
- 唯一 Gate 插入点和 correlation ID；
- Nautilus snapshot/event 到 Liang risk contract 的 adapter；
- 并发 reservation、external order、unknown outcome、reconciliation、restart 和
  ProtectionPlan 对抗测试；
- 将原风险 R6-R8 路线改写为 provider 集成路线，不再接入 legacy runtime。

通过门：所有目标订单路径不可绕过；没有双重预占；事件乱序/重放收敛；能力不足时
fail closed；证据链能追到最终 Nautilus order/fill。否则保持 evidence-only。

### T5 · Demo 运行闭环

交付：

- 通过 venue provider 显式构造 Binance Demo data/exec clients；
- 账户、订单、cancel、partial fill、断线、未知响应和 startup reconciliation 验证；
- 进程重启、cache/policy 恢复、kill switch 和操作审计；
- 至少一次持续运行 soak，不包含 Live。

通过门：重启后与 venue 收敛；未解决订单不会被误判终态；风险预算不会静默释放；停止
流程可撤单/退出或明确报告残留；任何配置错误都不会回退到 Live。

### T6 · 默认切换和 legacy 冻结

交付：

- 目标 Bundle 默认选择 Nautilus provider；
- legacy provider 仅运行 `ctx-v1`、历史复现和迁移对照；
- 文档、CLI/API、前端状态与报告 provenance 显示实际 provider；
- 删除已被证明完全重复、且不再被调用的 transport/guardrail。

通过门：所有活跃策略已迁移或有显式 legacy 标记；没有静默 provider fallback；完整
回归和迁移回滚演练通过。

### T7 · Live 单独验收

Live 不随 T6 自动开放。只有用户再次明确授权 Live 实施后，才能进行：

- 独立 Live 配置、凭证和最小限额；
- shadow/read-only、极小额度 canary、kill switch 和人工监控；
- venue 故障、网络分区、进程崩溃、重复事件和恢复演练；
- runbook、审计和回滚验收。

未完成这些工作前，Live 继续默认关闭。

### T8 · 删除旧内核

只有同时满足以下条件才能删除，而不是仅仅 archive：

- 连续两个稳定发布没有活跃 legacy 策略或 API 调用；
- 历史报告无需旧代码即可读取；
- golden migration fixtures 和关键行为测试已转移；
- 回滚依赖固定的上一发布，而不是运行时双轨；
- 文档、依赖图和 dead-code 检查确认没有引用；
- 删除清单经过人工审阅并单独提交。

## 11. 若正式采用时的代码处置参考

本节不描述当前冻结范围。Liang 当前代码继续按现行 runtime、Bundle 和风险路线发展；
只有未来明确重新立项后，才可使用以下分类制定实际处置清单。

### 11.1 保留并继续发展

- `frontend/`
- `liang/api.py` 中的产品 API、任务和报告边界
- `liang/strategy_bundles/`
- `liang/backtest/validation/`
- 数据集、warehouse、collector 和质量能力
- 规范化 analysis/report mapper 和历史报告兼容
- `liang/risk/` 中经第 8 节分类后保留的政策与证据能力
- `liang/exchange/modes.py`、安全门和 adapter registry 的中立配置职责
- `cmd/`、`internal/manager/` 和 `config.toml`

### 11.2 未来正式采用时再冻结扩展

- `liang/backtest/engine/runtime/`
- `liang/backtest/engine/runner.py`
- `liang/backtest/engine/futures/runner.py`
- 自研 broker、matching、liquidity、account/position 推进和 liquidation 机制
- `liang/binance_gateway.py`、`liang/futures_gateway.py` 及其 transport 扩展
- 当前 Demo/Live session 的通用能力扩建

冻结允许：安全修复、确定性修复、历史复现修复、provider 抽取和迁移测试。冻结禁止：
新增订单类型、venue、撮合模型、账户模型、恢复系统或仅用于追平上游的能力。

### 11.3 暂不删除

当前 runtime 测试、风险测试和报告 fixture 是迁移 oracle。即使最终实现被替换，也必须
先把不变量和失败场景迁移到 provider/adapter 测试，再删除原代码。

## 12. 全局验收标准

每个阶段除自己的门槛外，还必须持续满足：

1. **安全**：Demo 默认、Live 显式授权、backtest 无网络、凭证不落盘不进报告。
2. **边界**：上层不依赖 Binance 或 NautilusTrader 原始对象；provider 可替换。
3. **因果**：策略只能看到当前事件时点可见的数据，没有未来函数。
4. **确定性**：固定数据、Bundle、provider、引擎和配置产生可重复结果。
5. **守恒**：现金、仓位、成交、费用、funding 和风险 reservation 可核对。
6. **状态**：未知提交、迟到 fill、重连和 reconciliation 不被静默当成成功或失败。
7. **可解释**：每个 run 记录数据、策略、引擎、adapter、政策和 mapper 版本。
8. **兼容**：历史报告可读，legacy 策略不会被无提示地换引擎。
9. **失败关闭**：能力、映射或配置不确定时拒绝启动，不猜测、不回退到 Live。
10. **证据**：文档中的“已完成”必须对应代码、自动化测试和固定 fixture。

## 13. 若未来重启评估的执行顺序

未来重新立项后，在任何大规模代码迁移前，参考以下顺序：

1. 等待上游源码拉取完成，记录本地 checkout 的 commit、branch 和工作区状态。
2. 决定 spike 使用 `v1.230.0 Beta` 还是固定的 v2 RC；生产路径不跟随浮动分支。
3. 在 `requirements.txt` 变更前先验证 Python 3.14/Windows wheel 和最小 import。
4. 用冻结 BTCUSDT 小数据集运行官方最小 backtest，保存输入、事件和输出证据。
5. 编写 T0 capability matrix，重点核对 Bundle、报告、风险插入点和 Demo 显式环境。
6. T0 通过后再设计 `liang/runtime/` 公共契约；不先重写前端或删除旧内核。

这份顺序用于未来做受控对比试验：先证明外部底座确实优于现有系统，再决定是否迁移，
同时保护 Liang 已有产品资产和安全不变量。

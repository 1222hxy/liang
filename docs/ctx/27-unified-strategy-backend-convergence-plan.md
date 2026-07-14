# 统一策略后端与共享交易内核实施计划（阶段 A-I）

> 状态：**阶段 A-I 已完成**
> 更新日期：2026-07-14
> 当前标准运行时：`liang/backtest/engine/runtime/`
> 前置文档：[Strategy Bundle 契约](./21-strategy-bundle-contract-and-roadmap.md)、
> [风险后端一致性](./25-risk-backend-parity-r6-progress.md)、
> [R7/R8 记录](./26-risk-cutover-and-live-readiness-r7-r8.md)

本文定义 Liang 从当前 Bar、L1、Demo 和 Live 实现收敛到一个共享交易内核的实施顺序。
它不建立第二套 runtime，不迁移到 NautilusTrader，也不要求策略根据 backend 分支。

最终必须满足：同一个 `ctx-v1` Strategy Bundle、同一份参数和同一个运行配置，不修改
策略源码即可运行在 Bar、L1、Demo 和 Live。后端差异只能影响行情精度、撮合结果和 venue
响应，不能改变 `ctx`、订单状态、账户记账、保证金、风险或回调语义。

---

## 0. 实施状态

- [x] 阶段 A：冻结统一契约与金标基线
- [x] 阶段 B：规范执行事件与驱动端口
- [x] 阶段 C：提取共享 Position Ledger 与 Account Kernel
- [x] 阶段 D：提取 Cash/Cross/Isolated 保证金政策
- [x] 阶段 E：收敛 Replay Driver（Bar + L1）
- [x] 阶段 F：收敛 Venue Driver（Demo + Live）
- [x] 阶段 G：冻结统一 `ctx-v1`、Bundle 与依赖契约
- [x] 阶段 H：统一 checkpoint、报告和风险证据
- [x] 阶段 I：四后端切换、重复实现扫描、文档/Skill 收口与全量门禁

实现证据位于 `tests/test_unified_trading_kernel.py`、
`tests/test_backend_conformance.py`、`tests/test_architecture_boundaries.py` 及各既有
runtime/risk/report 测试。最终门禁证据见第 7 节。

---

## 1. 已锁定原则

1. `liang/backtest/engine/runtime/` 继续作为唯一标准策略 runtime。
2. 策略只依赖 `liang.strategy` 和 `ctx-v1`；不得读取 backend 名称或编写 backend 分支。
3. Bar、L1、Demo、Live 适配统一策略契约；不让策略适配四套后端。
4. 不复制现有实现。先从 Bar 和 L1 提取共享组件，再让 Demo/Live 接入。
5. 账户、持仓、订单状态、风险和报告只保留一个权威实现。
6. Bar/L1 组成 Replay Driver；Demo/Live 组成 Venue Driver。四种产品模式只保留两类物理驱动。
7. Cross、isolated 和 spot cash 是共享账户内核的 policy，不是三套账户类。
8. 保证金模式属于运行配置，启动后不可由策略切换；策略只能读取并在订单中声明预期模式。
9. Live 默认关闭；mainnet、真实凭证和真实订单仍受显式配置、确认和安全门约束。
10. Strategy Bundle 可以使用项目环境中安装的任意库，依赖统一声明在 `requirements.txt`；
    Bundle 仍不得自行安装依赖、直接访问交易所、读取密钥或绕过 adapter。
11. 策略代码是可信仓库代码，loader 不宣称安全沙箱；依赖和 Python 环境必须进入报告指纹。
12. Capability matrix 仅用于平台开发验收。策略不可读取它，也不能据此降级逻辑。

“四后端支持”定义为四个 backend 都通过相同 conformance suite。未通过的 backend 是平台
未完成，不是某个策略“不兼容”。

---

## 2. 当前基线与复用来源

当前能力并非由某一个 backend 完整拥有，而是分散在以下实现中。实施必须移动、提取和
参数化这些代码，不得在新目录重新手写等价逻辑。

| 当前实现 | 保留并提取的能力 | 收敛后归属 |
|---|---|---|
| `engine/futures/position.py::FuturesAccount` | 多 symbol、cross wallet、funding、维持保证金、账户级强平、checkpoint | Shared Account Kernel + `CrossMarginPolicy` |
| `runtime/liquidity/account.py::ObservedFuturesAccount` | 规范 fill 入账、逐 symbol position key、one-way/hedge、isolated 交易记录 | `PositionLedger` + `IsolatedMarginPolicy` |
| `runtime/orders.py` | Order gateway、活动订单索引、ID、状态推进、风险接线 | Shared Order Gateway |
| `runtime/execution.py`、`runtime/matching.py` | Bar 撮合和执行结果 | Replay Driver 的 `BarMatcher` |
| `runtime/liquidity/*` | L1 fixed-point、队列、延迟和 observed-liquidity 撮合 | Replay Driver 的 `L1Matcher` |
| `runtime/live/orders.py`、`runtime/live/session.py` | venue submit、同步、UNKNOWN、checkpoint、reconcile | Venue Driver |
| `runtime/risk_gate.py`、`liang/risk/*` | canonical Gate、Ledger、预算、决定和证据 | 原地保留并接入共享内核 |
| `runtime/context.py` | `ctx`、facade、state、universe、callbacks | 唯一策略表面 |

以下内容已经完成，不得重复开发：

- Strategy Bundle 冻结、hash、loader 和稳定策略 ID；
- `OrderIntent`、`OrderTicket`、`OrderView`、`FillView` 基础领域对象；
- canonical Risk Gate、预算 Ledger、决定 journal 和 venue reconciler；
- Bar/L1 的 matcher 算法；
- Demo/Live adapter registry 和 Live 安全门；
- `ctx.state`、scheduler、callback 和 checkpoint 基础设施。

---

## 3. 目标架构

```text
Strategy Bundle
      |
      v
Standard Runtime / ctx-v1
      |
      v
Shared Trading Kernel
|-- Shared Order Gateway
|-- Order State Machine
|-- Position Ledger
|-- Account Kernel
|   |-- CashPolicy
|   |-- CrossMarginPolicy
|   `-- IsolatedMarginPolicy
|-- Canonical Risk Gate
|-- State / Scheduler / Callbacks
`-- Audit / Checkpoint / Evidence
      |
      v
Execution Driver
|-- Replay Driver
|   |-- BarFeed + BarMatcher
|   `-- L1Feed + L1Matcher
`-- Venue Driver
    |-- Demo adapter
    `-- Live adapter + safety rails
```

### 3.1 统一运行配置

平台在 runtime 装配前产生一个不可变 `RunConfig`。至少包含：

```text
market                 spot | futures
symbols                ordered unique symbols
primary_symbol         symbols 的成员
timeframe              canonical timeframe
margin_mode            cash | cross | isolated
position_mode          one_way | hedge
leverage_by_symbol     normalized positive values
execution_mode         bar | l1 | demo | live（仅驱动装配使用）
```

`market/timeframe/symbols` 与 Bundle manifest 求交并校验；`margin_mode`、
`position_mode` 和杠杆是任务/账户配置，不进入 `ctx.params`。`execution_mode` 不进入
策略可见对象或报告中的策略参数。

### 3.2 统一事件和命令

优先扩展现有类型，禁止创建第二组同义 DTO。所有驱动归一到：

```text
MarketEvent     规范行情事件和单调 sequence
OrderCommand    经公共校验和 Gate 批准的执行命令
OrderEvent      订单生命周期事实
FillEvent       成交事实；包含 price/qty/fee/role/time/source IDs
AccountSnapshot venue 或回放账户的原子快照
PositionSnapshot 逐 symbol/side 的原子仓位快照
```

`OrderCommand` 必须携带不可重复消费的 Gate approval identity。Replay matcher 与 venue
adapter 只能返回规范事件，不能直接修改 `ctx` 或账户对象。

### 3.3 统一事件顺序

每个 backend 固定执行：

```text
1. 接收并规范化 MarketEvent 或 venue event
2. 推进此前已存在订单的撮合/venue 状态
3. 将 FillEvent 应用到共享 PositionLedger
4. 更新保证金、funding、强平和 Risk reconciliation
5. 分发 order_update / fill callback
6. 原子刷新 data/account/positions/risk 只读视图
7. 到决策点时调用 scheduler，再调用 on_bar(ctx)
8. 校验新的 OrderIntent，并由 Gate 重新评估和预占
9. 将获批 OrderCommand 交给当前 Execution Driver
```

同一市场事件触发的新订单不得回溯成交在该事件上。Bar、L1、Demo、Live 必须共享这条
因果顺序。

### 3.4 回放与 venue 的权威差异

- Replay 中 Shared Account Kernel 是账户权威；matcher 产生的 `FillEvent` 推进账本。
- Demo/Live 中 venue 是账户和成交权威；Shared Account Kernel 是规范投影与对账镜像，
  不得将 submit 响应当成 fill，也不得覆盖较新的 venue 事实。
- 两类驱动对策略暴露相同的 `AccountView`、`PositionView`、订单状态和回调。

---

## 4. 阶段依赖

```text
A -> B -> C -> D -> E -> F -> G -> H -> I
```

每阶段必须独立通过验收门再进入下一阶段。允许先写下一阶段测试和 adapter，但不得在
前一阶段未通过时切换产品路径。

---

## 阶段 A：冻结统一契约与金标基线

### 目标

在移动代码前冻结当前行为，防止“重构”顺便改变成交、PnL、风险或报告。

### 实施

1. 定义 backend-neutral conformance vectors：单/多 symbol、spot/futures、one-way/hedge、
   cross/isolated、部分成交、反手、funding、强平、UNKNOWN、checkpoint/resume。
2. 对 Bar、L1、离线 Demo adapter 和离线 Live adapter 捕获现有规范输出：订单事件、fill、
   trades、账户、仓位、风险决定和报告摘要。
3. 冻结统一事件顺序和 ID/sequence 规则；明确哪些差异是 matcher 输入造成的允许差异。
4. 增加架构测试：策略/runtime 不依赖 matcher、venue SDK 或具体 adapter。
5. 记录重复逻辑清单及唯一迁移归属，后续阶段不得新建第三份实现。

### 验收

- 当前全量测试通过；
- 每个金标可确定性重复运行；
- checkpoint/resume 与不中断执行输出一致；
- 本阶段不改变生产代码行为。

### 停止条件

任何现有行为无法用测试稳定描述时，先补契约或明确废弃，不进入阶段 B。

---

## 阶段 B：规范执行事件与驱动端口

### 目标

让 Bar matcher、L1 matcher 和 venue adapter 输出同一套事件，停止直接操作各自账户。

### 实施

1. 复用并补齐现有 `OrderEvent`、`FillView` 和 order ID 类型；只在缺失时增加 sequence、
   source event ID、liquidity role 和 backend timestamp。
2. 从现有 gateway 提取内部 `ExecutionDriver` 端口：advance、submit、cancel、snapshot、
   restore；该端口不进入 `liang.strategy`。
3. 为 Bar、L1 和 Live 当前返回值增加薄 adapter，先双写比较规范事件，不切账户权威。
4. 所有事件转换使用结构化对象；禁止通过字符串或报告字典反向驱动账本。
5. Gate approval 在 gateway 到 driver 的边界一次性消费；driver 不重新实现风险规则。

### 验收

- 三类现有执行路径产生的规范事件可通过同一 decoder；
- 旧结果与规范事件重建的订单/fill 序列逐项一致；
- 重复、乱序和冲突事件 fail closed；
- 不改变 Bar/L1 撮合算法。

---

## 阶段 C：提取共享 Position Ledger 与 Account Kernel

### 目标

合并 Bar 与 L1 的持仓、成交、手续费和 PnL 代码，建立唯一账户账本。

### 实施

1. 从 `FuturesAccount` 和 `ObservedFuturesAccount` 移动共同的 position key、开仓、加仓、
   减仓、平仓、反手、fee、realized/unrealized PnL 和 trade audit 逻辑。
2. `PositionLedger.apply_fill(FillEvent)` 成为回放成交入账唯一入口。
3. one-way 使用 `symbol:BOTH`；hedge 使用 `symbol:LONG/SHORT`，禁止 backend 自行编码。
4. Spot 通过同一 fill 路径执行库存和现金检查，不允许产生负库存。
5. Account Kernel 组合 ledger、wallet、marks 和 policy；不包含 matcher 或 adapter 引用。
6. 保留旧类作为临时 wrapper，委托共享内核；金标通过前不删除旧公共调用点。

### 验收

- 手算覆盖开/加/减/平/反手、maker rebate、部分成交和多 symbol；
- Bar 与 L1 将相同 FillEvent 输入内核时，账户和仓位输出逐字段一致；
- Spot 库存、futures signed position、one-way/hedge 金标通过；
- 旧报告关键数值在允许的浮点容差内不变。

---

## 阶段 D：提取 Cash/Cross/Isolated 保证金政策

### 目标

把保证金差异从账户类中移出，使所有 backend 复用同一 cross 和 isolated 语义。

### 实施

1. `CashPolicy` 管理现货现金与库存，不计算杠杆或强平。
2. `CrossMarginPolicy` 移动当前 Bar 的共享钱包、账户级 maintenance margin、funding、
   margin ratio 和全账户强平逻辑。
3. `IsolatedMarginPolicy` 从 L1 的逐 symbol 结构扩展为完整模型：
   - 开仓从可用钱包划入该 position 的 isolated balance；
   - 加仓增加独立初始保证金，减仓按比例释放；
   - fee、funding 和未实现盈亏只影响对应 isolated position；
   - 不允许其他 symbol 或钱包余额补贴其 maintenance margin；
   - 清仓释放剩余 isolated balance；
   - 达到维持保证金与清算费用边界时仅清算对应 position。
4. 保证金模式在 `RunConfig` 装配时固定；不增加策略侧 `set_margin_mode()`。
5. `ctx.positions.config(symbol)` 在四 backend 返回同一 `margin_mode/leverage` 语义；
   `OrderIntent.margin_mode` 只校验预期，不触发切换。
6. maintenance brackets、contract multiplier、quantity step 和 funding 输入由平台规则提供，
   不进入策略代码。

### 验收

- Cross 现有多 symbol/funding/强平金标不回退；
- Isolated 覆盖开仓、补仓、减仓、funding、单 position 强平和无跨仓补贴；
- 同一 fill 序列在 Bar/L1 使用同一 policy 时产生逐字段一致的账户结果；
- cross/isolated checkpoint 恢复后字节级确定。

---

## 阶段 E：收敛 Replay Driver（Bar + L1）

### 目标

Bar 和 L1 只保留 feed/matcher 差异，共用 runner lifecycle、gateway、账户、风险和报告。

### 实施

1. 提取 `ReplayDriver`，统一 clock、事件循环、callback 顺序、checkpoint 和结束清算。
2. Bar 保留现有 next-open、bar-touch、participation 和 latency 模型，作为 `BarMatcher`。
3. L1 保留 fixed-point、BBO、queue-ahead、observed trade 和纳秒延迟，作为 `L1Matcher`。
4. 两个 matcher 只消费规范 MarketEvent/OrderCommand 并产生 OrderEvent/FillEvent。
5. 删除 matcher 对具体账户类的写引用，统一调用 Shared Account Kernel。
6. 多 symbol 使用一个组合决策时钟；每个对齐时点只调用一次 `on_bar(ctx)`。
7. `ctx.symbol` 固定 primary；策略通过 `ctx.universe.active_symbols` 和
   `ctx.data.of(symbol)` 读取其他品种，`DataRead.stale` 正式进入公共契约。

### 验收

- 同一 Bundle 无源码分支运行 Bar 和 L1；
- 相同规范 fill 输入的账户、风险、callback 和报告一致；
- Bar 与 L1 仅在各自拍摄/撮合金标允许的字段上不同；
- 多 symbol、稀疏时间线、checkpoint/resume 和动态 universe 通过共享测试。

---

## 阶段 F：收敛 Venue Driver（Demo + Live）

### 目标

Demo 和 Live 共用 session、订单状态、用户流、REST reconcile 和账户投影，仅安全策略不同。

### 实施

1. 提取单一 `VenueDriver`；environment 只用于 adapter 选择和安全门，不进入策略 context。
2. Demo/Live adapter 将 REST/WS 响应转换为阶段 B 规范事件。
3. submit 只产生提交/接受事实；fill 和最终状态必须来自用户流或 reconcile。
4. venue snapshot 通过共享 projector 原子更新 Account Kernel 镜像；冲突、倒序和 UNKNOWN
   按现有 fail-closed 规则处理。
5. 启动前由平台校验/配置 margin mode、position mode 和 leverage；Live 修改仍要求空仓、
   无挂单、显式启用和操作确认。
6. Demo 与 Live 共用 checkpoint/EventLog/restart reconcile；Live 额外保留 mainnet 开关、
   confirmation、名义额上限、kill switch 和告警。
7. 本阶段测试全部使用离线 fake adapter 或明确的 Demo 环境；不得连接 mainnet。

### 验收

- 同一 Bundle 无源码修改运行离线 Demo/Live driver；
- Demo/Live 对相同规范 venue 事件产生一致的订单、账户、风险和 callback 输出；
- submit-not-fill、部分成交、断线追赶、UNKNOWN、重复事件和恢复锁全部通过；
- Live 未显式启用时任何写操作 fail closed。

---

## 阶段 G：冻结统一 `ctx-v1`、Bundle 与依赖契约

### 目标

让策略只看到一套稳定 API，并修复当前 skill、validator、loader 与 runtime 的漂移。

### 实施

1. `ctx.risk` 固定为强类型只读接口：`snapshot/state/limits/risk_mode/clip_policy`、
   `preflight(OrderIntent)`、decision 查询与回调；首次策略回调前快照必须可读。
2. `preflight()` 只返回估算，不预占、不授权；`ctx.orders.place()` 必须重新评估。
3. `ctx.params` 由 loader 根据冻结 manifest 合并默认值并严格校验，再深度只读；直接 loader、
   测试和报告重放不能绕过。
4. Validator 和 loader 共用 lifecycle/signature policy，拒绝 async/generator、非 callable
   回调和入口重绑定造成的无效策略。
5. 不维护第三方库包名 allowlist。依赖加入 `requirements.txt`，缺失依赖返回结构化错误；
   Bundle 不得运行安装器或把依赖声明塞入 manifest。
6. `liang.strategy` 是唯一公共 SDK import；策略不得导入 engine/risk/adapter 内部实现。
7. 记录 Python、SDK、loader policy 和已安装依赖版本指纹；Bundle hash 仍只表示 Bundle
   runtime bytes，环境指纹单独表示执行环境。
8. Bundle manifest 的风险声明只包含 `mode/clipPolicy`，不混入执行状态。

### 验收

- 同一 Bundle 在四 backend 的 params/state/risk/callback 行为一致；
- `import` 第三方依赖在 validator 与 loader 不再出现“校验通过、加载策略拒绝”的漂移；
- 缺依赖、错误入口和 generator 回调均在任务开始前得到稳定诊断；
- Strategy Skill 模板包含真实行为测试，不再只有 freeze smoke test。

---

## 阶段 H：统一 checkpoint、报告和风险证据

### 目标

让四 backend 产出同构、可恢复、可审计的运行工件。

### 实施

1. checkpoint 分成 shared kernel state 与 driver state；前者包含 ledger、margin policy、
   orders、risk、strategy state、scheduler，后者只包含 feed cursor 或 venue reconcile 水位。
2. 恢复顺序固定为：校验代码/环境指纹 -> 恢复 shared kernel -> 恢复 driver -> venue reconcile
   （如适用）-> 原子刷新 ctx -> 恢复策略回调。
3. 主报告完整嵌入 canonical `RiskEvidenceReport`：capability、policy、初始/决定/终态快照、
   decisions、budgets、reservations、Ledger events 和 summary。
4. 运行前只记录 `riskCapabilityStatus=active`；只有完整证据校验通过后报告写
   `riskEnforcementStatus=enforced`，未生成写 `unavailable`，校验失败写 `invalid`。
5. 零订单运行只要包含 active capability、policy、初始/终态快照并通过完整性校验，仍为
   `enforced`。
6. 报告保存 Bundle hash、环境指纹、RunConfig、driver model/version 和全部 approximation；
   策略身份不包含 backend。
7. 当前项目没有需要迁移的有效历史报告，本阶段直接切换新报告契约，不编写历史迁移器。

### 验收

- 四 backend 报告通过同一严格 schema；
- 风险证据可独立重新校验，篡改任一决定/快照会变为 `invalid`；
- 任意回放断点恢复与不中断结果一致；
- Live 恢复前完成 venue reconcile，不能凭 checkpoint 自动解锁新风险。

---

## 阶段 I：四后端切换、删除重复实现与 Skill 收口

### 目标

在共享路径通过完整验收后一次性切换产品入口，并清理旧双轨。

### 实施

1. 建立一个 backend-neutral Strategy Bundle conformance fixture，原样运行 Bar、L1、
   Demo、Live；策略源码中禁止 backend/mode 分支。
2. 四 backend 必须通过相同 lifecycle、ctx、order、account、margin、risk、callback、
   checkpoint 和 report 测试。
3. 产品入口只装配 Shared Trading Kernel + Replay/Venue Driver；禁止 fallback 到旧账户或
   supplemental risk 路径。
4. 删除已完成委托的旧账户/订单重复逻辑和临时 wrapper；用 `rg` 架构门确保零旧写路径。
5. 更新 `docs/ctx/01-10`、Bundle 文档、runtime boundaries、capability inventory 和
   `write-liang-strategy` Skill，使其只描述已切换事实。
6. 前端只展示统一运行配置、风险能力和证据，不把 backend 差异暴露成策略选项。

### 验收

- 同一 Strategy Bundle 在四 backend 不改源码正常运行；
- `ctx` 公共属性和类型逐项相同；
- 所有账户变化均可追溯到规范 FillEvent 或 venue snapshot；
- 所有 opening order 均有唯一 canonical Gate 决定；
- 不存在 backend 专属策略 API、重复账户写路径或绕过 adapter 的交易访问；
- Python、前端、文档链接和架构边界全量门禁通过。

---

## 5. 每阶段通用工程规则

1. **先金标，后移动**：没有测试覆盖的算法不得直接提取。
2. **移动后委托**：旧调用点先变成薄 wrapper，确认 parity 后再删除。
3. **禁止双写权威状态**：双写阶段只能比较输出，不得让两个账户同时决定结果。
4. **禁止 backend 泄漏**：`ctx`、Bundle manifest、策略参数和策略状态中不得出现 backend
   分支字段。
5. **失败关闭**：无法验证事件、账户、Gate approval、venue snapshot 或环境指纹时停止
   新风险，不使用猜测值继续运行。
6. **Live 不扩大授权**：离线测试、Demo 验收和 Live mainnet 授权是独立门；本文不授权
   mainnet 测试或真实订单。
7. **依赖集中**：所有依赖放入 `requirements.txt`，不允许 Bundle 内 installer、venv 或
   动态下载依赖。

---

## 6. 最终完成定义

全部条件同时满足才算完成：

- 一个 Strategy Bundle 不含 backend 判断即可运行 Bar、L1、Demo、Live；
- 四 backend 共用一个 Account Kernel、Position Ledger、Order Gateway 和 Risk Gate；
- Bar/L1 只保留 matcher 差异，Demo/Live 只保留 adapter 环境与 Live 安全差异；
- spot cash、futures cross 和 futures isolated 使用 policy 组合而非重复账户类；
- 订单、成交、账户、保证金、风险、回调、checkpoint 和报告均有统一契约；
- 旧重复实现被删除，而不是长期保留 compatibility 双轨；
- Live 继续默认关闭，任何 mainnet 写入仍要求显式配置、确认和安全门。

达到该状态后，Liang 的一致性定义为“所有后端适配同一个策略运行时”，而不是“策略为
每个后端编写兼容逻辑”。

---

## 7. 最终验收证据

2026-07-14 在项目虚拟环境与本地工具链完成：

- Python 全量：`990 passed, 1 skipped`；skip 为既有平台条件用例；
- Ruff：`liang tests scripts` 全部通过；
- 文档：51 个现行/链接文件、15 个历史标签、203 个本地链接通过；
- 前端：TypeScript typecheck、Oxlint、Vitest `71 passed` 和生产构建通过；
- Go：`go test ./cmd/... ./internal/...` 通过；
- Skill 模板 validator 为 ready，真实因果行为测试通过；规范示例 Bundle hash 为
  `20930ba5f530b336d98a5d130448c348aa398b22abf5eca10d0d0b2ad10e6e5a`；
- 四后端 conformance checkpoint 均包含 Driver 单次 approval 消费记录和规范事件
  fingerprint；架构测试锁定无 backend 策略导入、无编排层账户直写和实际 Driver 接线。

本轮自动化只使用本地数据和 fake/offline adapter；没有连接 mainnet、读取真实密钥或
提交真实订单。实现提交为 `7762e8d`。

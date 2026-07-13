# Strategy Bundle 契约与迁移路线图

> 状态：**A-G、I 已完成；H 配接层已完成，统一 Gate 激活等待风险 R7**
> 更新日期：2026-07-12
> 当前权威实现：新建策略使用 Bundle；顶层 `strategies/*.py` 只保留兼容和迁移
> 目标：将 Agent 新写策略统一迁移为一个策略一个目录的 Strategy Bundle，并以
> 原生 `ctx-v1`、不可变代码快照和完整风险 Gate 作为最终产品入口

> **运行时转型说明（2026-07-13）：** Bundle 的身份、manifest、冻结、hash、测试和
> 产品工作流继续有效；“`ctx-v1` 是最终运行时接口”这一目标已暂停。当前 Bundle 仍由
> legacy runtime 运行，目标 NautilusTrader 接口将在 T1/T2 spike 后单独版本化，不能
> 静默改变已有 `ctx-v1` 语义。见
> [运行时平台转型](../system-design/14-runtime-platform-transition.md#7-strategy-bundle-的去留)。

本文冻结 Strategy Bundle v1 的契约和 A-I 实施顺序。A-G 已实现发现、冻结、loader、
产品工作流、前端和 legacy 迁移，I 已发布 Agent Skill。H 已完成 manifest 到目标风险
类型的严格配接，但按照风险路线图的一次性切换原则，在 R7 前仍写
`riskEnforcementStatus = "declared-only"`，不把 staged Gate 描述成当前订单权威路径。

风险对象和 Gate 语义不在本文重新定义。风险真相来自
[R0 契约](./18-risk-contract-r0.md)、
[R2 预算与预占账本](./20-risk-ledger-r2.md)、
[风险收敛路线图](./17-risk-system-convergence-roadmap.md)和
[风险系统目标架构](../system-design/13-risk-system-target-architecture.md)。本文只定义
Bundle 如何声明策略级风险偏好，以及它们何时才能被标记为已执行。

---

## 1. 当前基线和替换原因

### 1.1 当前事实

截至 2026-07-12，仓库中的本地策略模型是：

- `liang/local_strategies.py` 只扫描 `strategies/` 顶层的 `*.py`。
- 文件名去掉 `.py` 后作为本地显示 ID，路径同时承担位置和身份职责。
- `set_universe()` 和 `set_strategy_config()` 由 AST 静态提取。
- 本地脚本通过 `initialize(context)`、`handle_data(context, data)` facade 执行。
- 创建任务时，`_freeze_backtest_source()` 将一个文件冻结为 `sourceCode`、
  `sourceSha256`、`sourceMtime` 和 `sourcePath`。
- Quick Test、报告索引和进步查看器主要按 `sourcePath + sourceSha256` 追溯。
- 原生 runtime 策略仍是内部类，依赖 `prepare(all_bars)` 和内部模块路径，不适合作为
  Agent 长期生成的公共策略格式。

这套实现当前可继续使用，但不能自然承载多个 helper、策略自己的测试、静态 manifest、
稳定策略身份和未来完整风险画像。

### 1.2 为什么改成文件包

一个策略一个 Bundle 解决以下问题：

1. **身份与位置分离**：`manifest.id` 是身份，目录只是位置，重命名目录不切断历史。
2. **代码与配置分离**：市场、周期、universe、参数 schema 和风险偏好不再靠执行脚本
   或脆弱 AST 猜测。
3. **多文件可维护性**：运行时代码可以拆进 `lib/`，测试和 fixtures 与策略同处一包。
4. **可复现性**：任务冻结所有运行时文件并计算一个 Bundle hash，不再只冻结入口文件。
5. **Agent 约束明确**：Skill 可以生成固定结构、调用稳定 SDK、运行包内测试，而不是
   学习内部 engine 路径。
6. **风险身份稳定**：风险账本使用稳定 `strategy_id`，代码版本另外由
   `bundleSha256` 记录。

### 1.3 目标和非目标

目标：

- Agent 新写策略只创建 `ctx-v1` Bundle。
- 回测、模拟盘和显式启用的实盘共用同一策略契约和 exchange-adapter 边界。
- Bundle 在排队前完成稳定读取、完整校验、哈希和冻结。
- Quick Test、正式回测、验证、克隆、报告和进步查看器使用同一身份模型。
- 风险声明最终映射到完整 `StrategyRiskProfile` 和统一 Gate 证据链。
- 旧单文件策略和旧报告在迁移期可读、可运行、可追溯。

非目标：

- 不在网页中增加策略文件 CRUD 或代码编辑器。
- 不允许策略直接访问交易所 SDK、API key、网络客户端或 adapter。
- 不允许 Bundle 在运行时安装依赖或声明任意 Python dependency。
- 不把 Python loader 宣称为对恶意代码的完整安全沙箱。
- 不在本文重构风险内核，也不提前替换当前订单 Gate。
- 不自动重写历史报告文件，不让目录名重新成为策略身份。
- v1 不支持自定义入口文件、多个入口或 manifest plugin。

---

## 2. Bundle v1 目录契约

每个新策略的规范结构固定为：

```text
strategies/<bundle-dir>/
├── strategy.toml       # 必需：静态契约唯一真源
├── strategy.py         # 必需：固定运行时入口
├── lib/                # 可选：Bundle 私有运行时 Python helper
├── tests/              # 必需：至少一个 test_*.py
└── fixtures/           # 可选：仅供测试使用的数据
```

规则：

1. `<bundle-dir>` 是位置 slug，不是身份；允许与 `manifest.id` 不同，但推荐相同。
2. `strategy.toml` 和 `strategy.py` 文件名固定，不能在 manifest 中改入口。
3. `lib/` 只允许 Python source；运行时代码使用相对导入，例如
   `from .lib.signals import crossed_above`。
4. `tests/` 必须存在，并至少包含一个 `test_*.py`；它不会被运行时加载或计入代码版本。
5. `fixtures/` 只能由测试读取，不进入任务快照。
6. v1 不加载 Bundle 根目录中的其他 Python 文件，也不支持运行时数据资源。
7. 所有运行时相对路径必须使用 ASCII Python identifier/slug 片段；拒绝绝对路径、
   `.`、`..`、空片段、反斜线别名和大小写冲突。
8. Bundle 内任何 symlink、junction、mount point 或 Windows reparse point 都拒绝；
   扫描和冻结不能跟随它们。
9. `__pycache__`、`.pyc`、编辑器临时文件、日志和虚拟环境不是 Bundle 内容，不能提交。

运行时文件集合严格为：

```text
strategy.toml
strategy.py
lib/**/*.py
```

`tests/**` 和 `fixtures/**` 不影响 `bundleSha256`。因此只改测试不会制造新的运行代码
版本；只要 manifest、入口或 helper 的任一字节变化，就会产生新版本。

---

## 3. `strategy.toml` v1

### 3.1 完整示例

```toml
schema = "liang.strategy-bundle"
schema_version = 1
id = "ema-cross"
name = "EMA Cross"
description = "Trade a causal fast/slow EMA crossover."
interface = "ctx-v1"

[market]
supported = ["spot", "futures"]
default = "futures"

[timeframes]
supported = ["5m", "15m", "1h", "4h"]
default = "1h"

[universe]
configurable = true
default = ["BTCUSDT"]
min_size = 1
max_size = 8

[risk]
mode = "dynamic"
clip_policy = "auto"

[parameters.fast_period]
type = "integer"
title = "Fast period"
description = "Number of completed bars used by the fast EMA."
default = 12
minimum = 2
maximum = 200
step = 1

[parameters.slow_period]
type = "integer"
title = "Slow period"
default = 26
minimum = 3
maximum = 500
step = 1

[parameters.capital_fraction]
type = "number"
title = "Capital fraction"
default = 0.25
minimum = 0.0
maximum = 1.0
step = 0.05

[parameters.signal_mode]
type = "enum"
title = "Signal mode"
default = "close-cross"
choices = ["close-cross", "confirmed-cross"]

[parameters.allow_short]
type = "boolean"
title = "Allow short"
default = true
```

### 3.2 顶层字段

| 字段 | 类型 | 规则 |
|---|---|---|
| `schema` | string | 必须精确为 `liang.strategy-bundle` |
| `schema_version` | integer | v1 必须为 `1`；未知未来版本 fail closed |
| `id` | string | 必需；稳定、不可复用的策略身份 |
| `name` | string | 必需；给用户看的名称 |
| `description` | string | 可选；简短说明，不承载运行语义 |
| `interface` | string | v1 必须精确为 `ctx-v1` |
| `market` | table | 必需；支持和默认市场 |
| `timeframes` | table | 必需；支持和默认 bar 周期 |
| `universe` | table | 必需；默认和可配置范围 |
| `risk` | table | 必需；策略风险模式和缩量偏好 |
| `parameters` | table | 可为空；命名参数 schema |

未知顶层字段或未知子字段都报错，不能静默忽略。TOML 日期/时间、NaN、Infinity、
heterogeneous array 和隐式 dependency 声明不属于 v1。

`id` 使用：

```text
^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$
```

同一次发现中，两个 Bundle 声明相同 `id` 时，两者都不可运行并返回
`DUPLICATE_STRATEGY_ID`。改变 `id` 等同创建新策略，旧历史不会自动转移。目录改名、
目录移动或 display name 修改不改变身份。

### 3.3 市场、周期和 universe

`market`：

- `supported` 是去重后的非空数组，只允许 `spot`、`futures`。
- `default` 必须属于 `supported`。
- 上层仍通过可替换 exchange adapter 执行；manifest 不能声明 `binance`。

`timeframes`：

- `supported` 是非空、无重复的规范 interval 数组。
- 每个值必须被所选数据和执行 backend 支持，不能由策略自行 resample 规避能力矩阵。
- `default` 必须属于 `supported`。

`universe`：

- `default` 是大写、去重、非空 symbol 数组。
- `min_size >= 1`，`max_size >= min_size`，默认数组长度必须在范围内。
- `configurable = false` 时，任务必须使用完整默认数组。
- `configurable = true` 时，任务可替换 symbol，但仍须满足数量、市场、数据源和 backend
  能力校验。
- universe 不再通过 `set_universe()` 修改；runtime 的动态 active subset 能力仍由
  `ctx.universe` 当前契约和 backend 能力决定。

市场、周期和 universe 是任务维度，不得重复塞进 `ctx.params`。

### 3.4 参数 schema

参数名必须匹配 `^[a-z][a-z0-9_]{0,63}$`。每个参数都必须有 `type`、`title` 和
`default`，因此任意任务都能得到完整、确定的 resolved params。v1 支持：

| `type` | 允许字段 | 校验 |
|---|---|---|
| `integer` | `minimum`、`maximum`、`step` | bool 不算 integer；边界包含；`step > 0` |
| `number` | `minimum`、`maximum`、`step` | 必须有限；边界包含；`step > 0` |
| `boolean` | 无附加约束 | 只接受真正 boolean |
| `string` | `min_length`、`max_length` | UTF-8 string；长度边界包含 |
| `enum` | `choices` | 非空、无重复 string 数组；default 必须在其中 |

`description` 对所有类型可选。类型不适用的约束、倒置的边界、越界 default、未知参数
类型和未知参数字段都拒绝。v1 不支持 secret、文件路径、任意对象、任意数组或可执行
表达式参数。

参数解析顺序固定为：

1. 从 frozen manifest 读取所有 default。
2. 合并用户显式 override。
3. 拒绝 manifest 未声明的 override。
4. 按 schema 严格校验，不做 string-to-number 等隐式转换。
5. 将 resolved params 以 JSON-native 值冻结进任务和报告。
6. 以深只读视图暴露为 `ctx.params`。

### 3.5 风险声明边界

`risk.mode` 只允许：

- `dynamic`：参与动态风险模型和全部硬 Gate。
- `guardrail_only`：跳过动态预算，但仍必须经过全部硬 Gate。

`risk.clip_policy` 只允许：

- `auto`：允许 Gate 向安全方向缩量。
- `all_or_none`：无法全量批准时拒绝。

manifest **不得**提供硬上限、`policy_id`、`policy_version`、`model_version`、账户预算、
策略预算金额、恢复授权或 Live 开关。这些都由平台配置和风险系统解析。

在阶段 H 完成前，可以解析并冻结这两个字段，但报告必须写
`riskEnforcementStatus = "declared-only"`，日志和 UI 必须明确它们尚未由完整新 Gate
执行。禁止把“manifest 能解析”描述成“风险已生效”。最终状态只能由统一 Gate 写成
`enforced`，前端不得自行推断。

---

## 4. `ctx-v1` 策略生命周期

### 4.1 固定入口

`strategy.py` 必须导出：

```python
def initialize(ctx):
    ...


def on_bar(ctx):
    ...
```

可选导出：

```python
def on_order_update(ctx, order):
    ...


def on_fill(ctx, fill):
    ...
```

loader 静态校验导出名称和签名。v1 不接受 class entrypoint、async function、generator、
可配置函数名或多个 entrypoint。

调用顺序：

```text
加载 frozen Bundle
    -> 构造最终只读 ctx.params 和 JSON-native ctx.state
    -> initialize(ctx)，每次全新运行或 checkpoint 恢复按恢复契约调用
    -> 每个可决策 bar 调 on_bar(ctx)
    -> 订单状态/成交事件按 runtime 因果顺序调用可选 callback
    -> checkpoint 只保存平台状态和 ctx.state，不保存任意 Python object
```

恢复时 `ctx.state` 先从 checkpoint 还原；`initialize(ctx)` 必须可重入，不能覆盖已有
state。具体恢复顺序在 D 阶段用 parity 测试固定后，同步更新
[状态与调度契约](./06-scheduling-and-state.md)。

### 4.2 不再公开 `prepare(all_bars)`

新 Bundle 不提供全量 bars，也不允许实现 `prepare(all_bars)`。指标必须通过当前时点
可见的 `ctx.data` 历史窗口增量或因果计算，防止未来数据泄漏。内部 runtime 可以保留
旧类策略的 `prepare()`，但它不进入 `liang.strategy` 公共 SDK，也不进入 Agent Skill。

### 4.3 params、state 和 SDK

- `ctx.params` 是对 resolved manifest 参数的深只读映射；嵌套容器也不能修改。
- `ctx.state` 是唯一策略可变持久状态，只允许严格 JSON-native 值。
- 策略不得把 module、class、Decimal、datetime、NumPy scalar 或 engine object 放入 state。
- `ctx` 的行情、账户、仓位、订单、调度和未来 `ctx.risk` 语义继续服从本目录专题契约。
- 下单只表达 `OrderIntent`，返回 Ticket 不代表成交。

阶段 D 新增稳定公共命名空间：

```python
from liang.strategy import OrderIntent
```

`OrderIntent`、公开 enum/status、只读 view、风险 view 和测试 harness 只能从
`liang.strategy` 或明确的 `liang.strategy.testing` 导入。Agent 策略不能导入
`liang.backtest.engine.*`、`liang.risk.*` 或其他内部模块。

---

## 5. 发现、描述符和诊断

### 5.1 扫描规则

新 scanner 在 `strategies/` 下处理两类条目：

1. 直接子目录：按 Bundle v1 检查，不把任意嵌套目录当另一策略。
2. 顶层 `*.py`：进入只读 legacy compatibility，继续走当前 facade。

`.gitkeep` 和明确允许的仓库元文件忽略。发现阶段读取和 AST 解析，但不能 import、exec、
运行测试或访问网络。单个无效 Bundle 返回自己的 diagnostics，不能拖垮整个列表。

### 5.2 v2 descriptor

`GET /api/strategies/local` 在迁移阶段保留路由，目标响应升级为有 schema 版本的统一列表：

```json
{
  "schemaVersion": 2,
  "strategies": [
    {
      "strategyId": "ema-cross",
      "name": "EMA Cross",
      "description": "Trade a causal fast/slow EMA crossover.",
      "sourceKind": "bundle",
      "interface": "ctx-v1",
      "bundlePath": "ema-cross",
      "bundleSha256": "7f2c...",
      "modifiedAt": "2026-07-12T09:30:00Z",
      "sizeBytes": 4281,
      "runtimeFileCount": 3,
      "ready": true,
      "manifest": {
        "schemaVersion": 1,
        "market": {"supported": ["spot", "futures"], "default": "futures"},
        "timeframes": {"supported": ["1h"], "default": "1h"},
        "universe": {"configurable": true, "default": ["BTCUSDT"], "minSize": 1, "maxSize": 8},
        "risk": {"mode": "dynamic", "clipPolicy": "auto", "enforcementStatus": "declared-only"},
        "parameters": {}
      },
      "diagnostics": []
    }
  ]
}
```

`modifiedAt` 是全部运行时文件最大 mtime，只用于 UI 提示；它不参与身份或版本。API
返回 normalized manifest 给动态表单使用，但任务必须重新从稳定冻结的原始 bytes
解析，不能信任之前的列表响应。

### 5.3 统一 diagnostics

每条诊断至少含：

```json
{
  "code": "INVALID_MANIFEST_FIELD",
  "severity": "error",
  "message": "parameters.fast_period.minimum is not valid for boolean",
  "bundlePath": "ema-cross",
  "path": "strategy.toml",
  "line": 24,
  "column": 1,
  "details": {}
}
```

首批稳定 code：

- `MANIFEST_MISSING`、`MANIFEST_INVALID_TOML`、`MANIFEST_SCHEMA_UNSUPPORTED`
- `INVALID_MANIFEST_FIELD`、`INVALID_STRATEGY_ID`、`DUPLICATE_STRATEGY_ID`
- `ENTRYPOINT_MISSING`、`PYTHON_SYNTAX_ERROR`、`INVALID_ENTRYPOINT_SIGNATURE`
- `TESTS_MISSING`、`INVALID_PARAMETER_SCHEMA`
- `PATH_ESCAPE`、`REPARSE_POINT_REJECTED`、`CASE_COLLISION`
- `INVALID_UTF8`、`FORBIDDEN_IMPORT`、`FORBIDDEN_RUNTIME_CAPABILITY`
- `BUNDLE_CHANGED_DURING_FREEZE`、`BUNDLE_VERSION_MISMATCH`
- `RISK_DECLARATION_NOT_ENFORCED`

`severity=error` 令 `ready=false`；warning 允许发现但必须在任务入口按能力门判断。错误响应
使用同一 code，而不是让前端解析英文 message。建议 HTTP 映射：无此 ID 为 404，版本
冲突/读取中变化为 409，Bundle 或参数不合法为 422，请求形状错误为 400。

---

## 6. Bundle hash 和稳定冻结

### 6.1 `liang-bundle-sha256-v1`

输入是 raw `strategy.toml`、raw `strategy.py` 和所有 raw `lib/**/*.py`。不做换行、
Unicode、TOML 或 Python 格式化归一化。CRLF/LF、注释和空白变化都会形成新版本。

算法固定为：

```python
runtime_files = {
    "strategy.toml": raw_manifest,
    "strategy.py": raw_entrypoint,
    # sorted lib/**/*.py
}

h = sha256()
h.update(b"liang-strategy-bundle-v1\0")
for path in sorted(runtime_files, key=lambda value: value.encode("utf-8")):
    path_bytes = path.encode("utf-8")  # normalized POSIX relative path
    content = runtime_files[path]
    h.update(len(path_bytes).to_bytes(4, "big"))
    h.update(path_bytes)
    h.update(len(content).to_bytes(8, "big"))
    h.update(content)
bundle_sha256 = h.hexdigest()
```

目录名、absolute path、mtime、owner、权限、测试和 fixture 不参与 hash。每个文件还单独
记录普通 SHA-256，便于定位差异。排序按 UTF-8 bytes，不按 locale 或文件系统顺序。

### 6.2 排队前稳定冻结

任务创建不能先排队再读磁盘。顺序固定为：

1. 按 `strategyId` 从 server-side discovery 解析当前目录，客户端不能用 path 指定代码。
2. 若请求带 `expectedBundleSha256`，先做 optimistic version check。
3. 不跟随链接地枚举一次运行时文件集合 `P1`，检查 reparse、路径和大小写冲突。
4. 对每个文件记录 file identity、size、mtime_ns，读取 exact bytes，再次 stat；任何变化
   都令本次读取失效。
5. 再枚举运行时文件集合 `P2`；`P1 != P2` 同样失效。
6. 从这一批 frozen bytes 解析 TOML、AST、imports、入口签名和参数；不能回头读取磁盘。
7. 计算单文件 hash 和 Bundle hash。
8. 若 optimistic hash 与实际 frozen hash 不同，返回 409；不静默运行新版本。
9. 将 bytes、normalized manifest、resolved params 和 hash 写入不可变任务快照。
10. 只有快照持久化成功后才注册/排队任务。

允许对瞬时变化做少量有界重试；连续不稳定最终返回
`BUNDLE_CHANGED_DURING_FREEZE`。runner、retry、validation 和报告生成只使用 frozen
snapshot，绝不能再次读取 `strategies/` 当前磁盘内容。

### 6.3 快照 schema

新任务的 `configSnapshot.strategy` 目标形状：

```json
{
  "strategyId": "ema-cross",
  "strategyName": "EMA Cross",
  "sourceKind": "bundle",
  "interface": "ctx-v1",
  "bundlePath": "ema-cross",
  "bundleSha256": "7f2c...",
  "params": {"fast_period": 12, "slow_period": 26},
  "manifest": {},
  "riskDeclaration": {
    "mode": "dynamic",
    "clipPolicy": "auto",
    "enforcementStatus": "declared-only"
  },
  "bundleSnapshot": {
    "schemaVersion": 1,
    "hashAlgorithm": "liang-bundle-sha256-v1",
    "bundleSha256": "7f2c...",
    "files": [
      {
        "path": "strategy.py",
        "sizeBytes": 901,
        "sha256": "26ba...",
        "contentBase64": "Li4u"
      }
    ]
  }
}
```

`contentBase64` 保存 exact bytes，避免 JSON newline 或 Unicode 转码破坏证据。报告索引
只保存 identity/hash/metadata，不复制 source；完整报告保留快照。后续可以增加按 hash
去重的 content-addressed artifact，但不能让旧报告失去独立重放所需内容。

来自当前磁盘的新任务请求至少包含：

```json
{
  "strategy": {
    "strategyId": "ema-cross",
    "expectedBundleSha256": "7f2c...",
    "params": {"fast_period": 20}
  }
}
```

`bundlePath` 不作为客户端权威输入。market、timeframe 和 symbols 仍位于 dataset/workflow
快照中，再由 frozen manifest 约束。历史 rerun 直接携带原 frozen Bundle，不要求当前
磁盘仍存在该策略。

---

## 7. Loader、导入和执行安全边界

### 7.1 私有模块命名空间

loader 从 `bundleSnapshot` 物化到每任务私有只读目录，并再次校验 hash。它创建与
`strategyId + bundleSha256 + runId` 绑定的 synthetic package namespace，将
`strategy.py` 作为该 package 的 `strategy` module 加载。原始 `strategies/` 目录不能
加入全局 `sys.path`。

这样 `.lib.*` 只解析当前 frozen Bundle；不同 Bundle 即使都有 `lib/signals.py` 也不会
碰撞。loader 结束时清理该 namespace，不能让 module state 泄漏到下一任务。

### 7.2 允许和拒绝

v1 import policy 版本化并冻结进任务。允许：

- Bundle 内显式相对导入 `.lib...`。
- 稳定公共 SDK `liang.strategy`。
- 平台列出的确定性、无 I/O 标准库和已审核公共依赖。

明确拒绝：

- 其他策略目录、absolute local module 和 `liang` 内部模块。
- Binance 或其他 exchange SDK、adapter、HTTP/WebSocket、socket 和 DNS 客户端。
- 文件系统、环境变量、subprocess、shell、ctypes 和凭证读取。
- `pip`、conda、uv 等动态安装或 dependency mutation。
- 动态 import、`eval`、`exec`、任意 code loading 和未审核 serialization hook。

静态 AST 检查用于快速诊断，runtime import/capability guard 负责阻止间接调用。二者都
不是敌对代码的完整 OS sandbox；Bundle 仍属于本机受信代码。进入 Demo/Live 前必须有
隔离 worker、无策略可见凭证、默认断网和 adapter-only 下单边界。即使用户显式启用
Live，策略也只能提交 exchange-neutral intent，不能直接连 mainnet。

### 7.3 可复现性约束

- 策略时间只能来自 `ctx`，不能读取 wall clock。
- 策略随机性必须使用平台提供并冻结 seed 的接口；v1 初始版本可以不开放随机接口。
- Bundle module global 只允许不可变常量；跨 bar 可变数据放 `ctx.state`。
- loader policy version、SDK version、runtime/backend capability version 都进入报告。
- 任何 capability 降级必须 fail closed 或形成明确诊断，不能静默换执行路径。

---

## 8. 产品工作流和报告迁移

### 8.1 统一身份

新代码统一使用：

- `strategyId = manifest.id`：跨目录、跨代码版本稳定的策略身份。
- `bundleSha256`：一次运行实际代码和静态 manifest 的版本。
- `bundlePath`：当时的磁盘位置，仅用于导航和诊断。
- `runId`：单次执行实例。

报告、Quick Test sidecar、任务状态、验证结果和进步查看器按
`strategyId + bundleSha256` 标识策略版本。不能再用 `sourcePath + sourceSha256` 作为新
Bundle 主键，也不能通过字符串拼接猜组合键。

风险账本使用稳定 `strategyId`；`bundleSha256` 是代码证据，不自动创建新的风险预算
身份。并发部署实例另由 run/deployment identity 区分。

### 8.2 Quick Test 和正式回测

从策略详情页提交时：

1. UI 使用 descriptor 的 manifest 渲染 market、timeframe、universe 和 typed params。
2. 请求携带 `strategyId + expectedBundleSha256`，防止编辑期间静默换版本。
3. server 从 frozen manifest 重新校验全部值并冻结 Bundle。
4. Quick Test 和正式回测共用同一冻结函数、loader 和错误 DTO。
5. Quick Test 仍是 simulated/backtest 语义，不能触发 Demo/Live adapter。
6. draft、正式报告和 validation 都记录相同 Bundle snapshot。

`scenarioKey` 继续只表达数据、市场、周期、区间、资金、执行、成本和已解析风险配置等
可比条件；Bundle hash 不进入 `scenarioKey`，否则不同版本无法画同场景进步曲线。
曲线先按 `strategyId` 归档，再在相同 `scenarioKey` 内比较不同 `bundleSha256`。

### 8.3 克隆和重跑

- **重跑历史报告**默认使用报告内 frozen Bundle，保证代码级复现。
- **克隆到向导**预填 frozen params 和 workflow，并保持 pinned hash。
- 用户显式选择“使用磁盘当前版本”时，server 重新发现和冻结，UI 必须展示 hash 已变化。
- 当前目录不存在、已改名或当前 manifest.id 改变，都不影响 frozen rerun。
- 不能从报告中的旧 `bundlePath` 偷偷读取当前文件。

### 8.4 报告和索引字段

新报告/sidecar/index 至少保存：

```text
strategyId
strategyName
sourceKind
interface
bundlePath
bundleSha256
bundleHashAlgorithm
manifestSchemaVersion
resolvedParams
scenarioKey
riskDeclaration
riskEnforcementStatus
riskPolicyVersion / modelVersion / capabilityVersion（H 完成后）
sdkVersion / loaderPolicyVersion
```

完整报告保存 `bundleSnapshot.files`；轻量索引不保存内容。报告详情页展示 ID、hash、
manifest、resolved params、每个 runtime file hash，以及声明风险和实际 Gate 证据的区别。
前端不得重新计算风险状态或把声明值渲染成已执行状态。

### 8.5 历史兼容

旧报告只有 `sourcePath/sourceSha256` 时，reader 在内存中合成 legacy identity 和
`bundleSha256=sourceSha256`，同时标记 `hashAlgorithm=legacy-source-sha256`。不原地重写
历史 JSON。旧索引可按需惰性补建，但原始报告仍是事实来源。

---

## 9. Legacy 单文件兼容和切换

### 9.1 兼容规则

顶层 `strategies/*.py` 在迁移期：

- 继续使用当前 script facade、`set_universe()` 和 `set_strategy_config()`。
- 继续支持已有 Quick Test、正式回测和报告重放。
- 通过 synthetic descriptor 进入统一列表，`sourceKind=legacy-file`、
  `interface=script-facade-v1`。
- 使用保留 namespace 的 `legacy:<normalized-source-path>` 作为 synthetic strategy ID；
  新 manifest ID 的语法不允许 `:`，因此不会冲突。
- 单文件 `sourceSha256` 映射为兼容 `bundleSha256`，但明确标记旧 hash algorithm。
- 只读兼容表示网页和 Agent 不再新建此格式，不表示禁止用户在 VS Code 维护已有脚本。

Agent Skill 只能生成 Bundle，不能把 legacy facade 当新策略模板。

### 9.2 迁移命令

阶段 G 提供 migration assistant，默认保留原文件：

```powershell
.\.venv\Scripts\python.exe -m liang.cli strategies migrate strategies\momentum.py
```

迁移器静态提取可确定的 market、universe 和现有 config，生成目标 manifest、`ctx-v1`
入口骨架、tests 和迁移 diagnostics。只有受支持的 facade 子集才能自动改写；遇到动态
universe、全局 helper、副作用或语义不确定 API 时必须停止并给出待人工处理项，不能
假装转换成功。

迁移完成标准：Bundle validator 通过、包内测试通过、代表性历史区间 parity 差异已
解释、Quick Test 和正式报告成功。原 `.py` 的删除或归档由用户显式执行，工具不默认
删除。

### 9.3 最终切换

最终产品入口从 legacy-first 切为 bundle-first 是一次受控切换。切换后仍保留旧报告
reader 和 legacy runner 的兼容窗口，但所有新建文档、模板、UI 主动作和 Agent Skill
只指向 Bundle。compatibility 的删除需要单独版本和迁移公告，不属于 A-I。

---

## 10. A-I 实施路线图

### 总依赖

```text
A 契约冻结
  -> B manifest / discovery
      -> C stable freeze / hash / snapshot
          -> D ctx-v1 loader / public SDK
              -> E backend workflows
                  -> F frontend migration
              -> G legacy migration

风险系统 public Gate 就绪 -> H risk integration
A-H 全部验收且产品切换 -> I Agent Skill
```

A-G 预计 10-14 个工作日，可在接口冻结后有限并行；H 在风险依赖就绪后预计 2-3 个
工作日；I 预计 1 个工作日。风险系统完成时间是总日历的不确定依赖，不能为了赶进度
把 declared-only 当 enforced。

### A. 契约、schema 和迁移边界冻结

**依赖**：无。

**状态**：已完成（2026-07-12）。

**交付**：

- 本文和相关 `ctx` 状态说明。
- manifest v1 字段表、normalized DTO、diagnostic code、任务 snapshot schema。
- hash golden vectors、legacy synthetic identity 和错误 HTTP 映射。
- feature/cutover gate、历史 reader 和回滚边界。

**预计文件**：

- `docs/ctx/20-strategy-bundle-contract-and-roadmap.md`
- `docs/ctx/README.md`
- `docs/README.md`
- `scripts/check_docs.py`
- 实施开始后再增加 machine-readable schema/golden fixture，不在本次文档任务创建代码。

**测试/验收**：文档链接检查通过；所有目标能力标为未实现；与风险 R0-R2 和当前
single-file 文档无矛盾；评审后 schema/hash 变更必须提升相应版本。

### B. Manifest parser、diagnostics 和 discovery

**依赖**：A。

**状态**：已完成（2026-07-12）。

**交付**：

- 独立 `liang/strategy_bundles/` 包，避免继续堆入 `liang/api.py`。
- frozen dataclass/typed contracts、`tomllib` 严格 parser、normalized descriptor。
- Bundle/legacy 并列发现、duplicate ID、静态 AST、路径和 reparse 检查。
- `GET /api/strategies/local` v2 response；单 Bundle 失败不影响列表。

**预计文件**：

- `liang/strategy_bundles/contracts.py`
- `liang/strategy_bundles/manifest.py`
- `liang/strategy_bundles/diagnostics.py`
- `liang/strategy_bundles/discovery.py`
- `liang/api.py`
- `tests/test_strategy_bundle_manifest.py`
- `tests/test_strategy_bundle_discovery.py`

**测试/验收**：覆盖所有 manifest 类型和边界、未知字段/版本、duplicate ID、无效
UTF-8、syntax error、缺 tests、case collision、symlink/junction/reparse、目录逃逸、单包
错误隔离；发现阶段零 import/exec/network。

### C. 稳定冻结、Bundle hash 和历史快照

**依赖**：B。

**状态**：已完成（2026-07-12）。

**交付**：

- `liang-bundle-sha256-v1` 和跨平台 golden vectors。
- 两次枚举、前后 stat、有限重试和 optimistic hash check。
- exact bytes Base64 snapshot，排队前原子持久化。
- 报告/index/Quick sidecar 新字段和旧 report reader adapter。

**预计文件**：

- `liang/strategy_bundles/hashing.py`
- `liang/strategy_bundles/freeze.py`
- `liang/api.py`
- `liang/backtest/analysis.py`
- `tests/test_strategy_bundle_hashing.py`
- `tests/test_strategy_bundle_freeze.py`
- `tests/test_analysis_reports.py` 或现有对应测试

**测试/验收**：文件顺序不影响 hash；内容、路径、CRLF、manifest 注释变化会改变 hash；
tests/fixtures/mtime/目录名变化不改变 hash；冻结中新增、删除、替换文件返回 409；排队后
改磁盘不影响运行；历史报告无需当前目录即可读取。

**完成证据**：实现位于 `liang/strategy_bundles/`，报告索引升级为 v4 并为旧
`sourcePath/sourceSha256` 合成 legacy identity。A-C 与旧单文件兼容定向测试为
`54 passed, 1 skipped`，全量 Python 回归为 `792 passed, 1 skipped`；skip 是当前主机
无 symlink 创建权限，另有 Windows junction/reparse 定向测试覆盖同一拒绝路径。Ruff、
文档链接和 diff 检查通过。

### D. `ctx-v1` loader、隔离 import 和公共 SDK

**依赖**：C，以及当前 runtime lifecycle 能提供所需 adapter。

**状态**：已完成（2026-07-12）。

**交付**：

- 从 frozen snapshot 加载固定函数入口的 adapter。
- Bundle 私有 synthetic package namespace 和 runtime import guard。
- `liang.strategy` 稳定导出、深只读 `ctx.params`、测试 harness。
- causal lifecycle、callback、checkpoint/resume 和 module cleanup。

**预计文件**：

- `liang/strategy_bundles/loader.py`
- `liang/strategy_bundles/import_policy.py`
- `liang/strategy/__init__.py`
- `liang/strategy/testing.py`
- runtime dispatcher/context/runner 的小范围 adapter 改动
- `tests/test_strategy_bundle_loader.py`
- `tests/test_strategy_public_sdk.py`
- `tests/test_strategy_bundle_parity.py`

**测试/验收**：没有 `prepare(all_bars)`；params 任何深度都不可改；state checkpoint 可
重放；两个同名 `lib` 不碰撞；跨策略/内部 engine/network/exchange/dynamic install 都
拒绝；Bundle 修改后旧任务仍运行 frozen bytes；bar 因果性测试通过。

**完成证据**：`liang/strategy_bundles/loader.py` 从 frozen snapshot 建立隔离 synthetic
package，`liang.strategy` 提供稳定导出，`tests/test_strategy_bundle_loader.py` 固定深只读
参数、私有 helper、snapshot 防篡改和 callback 语义。

### E. 后端任务、Quick Test、正式回测、克隆和进步索引

**依赖**：C、D。

**状态**：已完成（2026-07-12）。

**交付**：

- task create/validate 接收 `strategyId + expectedBundleSha256 + params`。
- Quick Test、formal、validation、rerun 和 clone 共用 freeze/loader。
- 统一 `strategyId + bundleSha256` 报告索引和查询。
- scenarioKey、错误 DTO、SSE progress 和 cancellation 保持兼容。
- 旧 `sourcePath` query 只保留兼容 reader，不再驱动新 Bundle。

**预计文件**：

- `liang/api.py`
- `liang/backtest/analysis.py`
- backtest task/validation runner 相关模块
- `tests/test_api.py`
- `tests/test_local_strategies.py`
- 新 Bundle workflow 集成测试

**测试/验收**：同一 ID 的多个 hash 在同场景正确连线；不同 ID 不混合；目录改名不
切断历史；stale UI hash 返回 409；历史 clone 默认 pinned；选择 current version 才更新
hash；Quick/formal/validation 产出相同 provenance 字段。

**完成证据**：任务按 `strategyId + expectedBundleSha256` 重新发现并冻结，策略参数与
平台 `engineParams` 分离，Quick/formal/validation 从同一 Bundle snapshot 执行并把完整
provenance 写回报告；runs API 支持稳定 `strategyId` 查询。

### F. 前端 schema、策略中心和动态表单

**依赖**：B 的 DTO；完整提交和结果页依赖 E。

**状态**：已完成（2026-07-12）。

**交付**：

- Zod/domain types 从 `sourcePath/sourceSha256` 主模型迁移到 Bundle descriptor。
- 策略表展示 ID、位置、interface、hash、诊断和 legacy badge。
- 详情页按 typed parameters 动态生成正确控件和校验。
- market/timeframe/universe 受 manifest 和 backend capability 双重约束。
- Quick Test、正式向导、进度页、报告、clone 和进步曲线迁移。
- stale hash、invalid bundle、declared-only risk 和 Gate evidence 有明确 UI 状态。

**预计文件**：

- `frontend/src/schemas/backtests.ts`
- `frontend/src/types/domain.ts`
- `frontend/src/lib/api/endpoints.ts`
- `frontend/src/lib/api/queries.ts`
- `frontend/src/features/strategies/*`
- `frontend/src/features/experiments/*`
- `frontend/src/features/reports/*`
- 对应 Vitest 文件

**测试/验收**：最长 ID/诊断文本不溢出；参数控件类型和边界正确；unknown schema
fail closed；legacy 和 Bundle 不混淆；目录改名后路由仍按 strategyId 打开；页面不重新
计算风险；Vitest、TypeScript build 和桌面/移动视口人工检查通过。

**完成证据**：前端 Zod/domain DTO、列表路由、详情动态参数控件、实验向导和 runs
query 已迁移到 Bundle 身份；`npm run build` 与策略页面定向 Vitest 通过。

### G. Legacy synthetic Bundle、迁移工具和文档样例

**依赖**：C、D、E；可与 F 后半段并行。

**状态**：已完成（2026-07-12）。

**交付**：

- 顶层 `.py` synthetic descriptor 和 legacy hash adapter。
- 安全、非破坏的 migration assistant 和 parity 检查。
- 一个规范示例 Bundle、包内 tests/fixtures 收集规则。
- 更新旧文档，将单文件标成 compatibility，而不是突然删除。

**预计文件**：

- `liang/local_strategies.py`
- `liang/strategy_bundles/legacy.py`
- `liang/cli.py`
- `strategies/<example>/...`
- `tests/test_strategy_bundle_legacy.py`
- `tests/test_strategy_bundle_migration.py`
- `docs/ctx/02-strategy-lifecycle.md`、`08-examples.md`、`14`、`16`

**测试/验收**：旧脚本行为和报告读取不回归；synthetic ID 稳定且不与 manifest ID
冲突；迁移默认不删除原文件；不确定 facade 语义 fail closed；样例 Bundle 在 Windows
项目 venv 内通过测试和 Quick/formal smoke。

**完成证据**：`strategies migrate` 非破坏地保留 legacy 源码并生成带人工迁移 guard 的
骨架；`strategies/example-sma-cross/` 是规范样例，旧生命周期和工作流文档已明确标为
compatibility。

### H. 完整风险模型和 Gate 集成

**依赖**：D、E，以及风险路线图中 public `ctx.risk`、CLIP、预算/预占、报告证据和统一
Gate 已达到可集成状态。最终产品切换至少等待风险 R7 意义上的统一订单路径，不能接到
半成品 Gate。

**状态**：配接层已完成（2026-07-12）；统一 Gate 激活仍等待风险 R6-R7。

**交付**：

- `risk.mode -> RiskMode`、`risk.clip_policy -> ClipPolicy` 的严格映射。
- 平台解析 `policy_id/version`、model/capability version 和最终策略预算，构造
  `StrategyRiskProfile`。
- `ctx.risk` 只读 view、预检、限制和原因；不读取它的策略仍由 Gate 强制保护。
- PASS/CLIP/REJECT、requested/approved/reserved 数量和 reason evidence 进入报告。
- Bar、L1、Demo、Live 共享策略 ID、单位、缩量和硬 Gate 语义。

**预计文件**：以风险 Agent 最终公共接口为准，预计涉及：

- `liang/strategy_bundles/risk.py`
- `liang/strategy/*` 公共 risk view
- runtime order gateway/Gate integration
- report/DTO/UI risk evidence
- Bundle-risk integration 和跨 backend parity 测试

**测试/验收**：`dynamic/guardrail_only`、`auto/all_or_none` 映射无歧义；hard limits、
policy version 和 resolved budget 不可由 manifest 覆盖；CLIP 可解释且安全向下取整；
减仓不反向；未知订单不释放预占；所有 backend parity 通过；Live 仍默认关闭并需要显式
配置、确认和安全门。只有这些通过后 `riskEnforcementStatus` 才能写 `enforced`。

**当前证据与边界**：`liang/strategy_bundles/risk.py` 只接受已解析的两个 author-owned
字段，并由平台注入 policy identity 和 resolved budget 构造 `StrategyRiskProfile`；
`liang.strategy` 稳定导出只读风险类型。严格映射、预算边界、manifest 越权字段和公共
导出测试已通过。R6 backend parity 与 R7 order-path cutover 不属于本次提前激活范围，
因此 API、报告、UI 和 Skill 均继续使用 `declared-only`。

### I. 发布 `write-liang-strategy` Agent Skill

**依赖**：A-G、公共 SDK/manifest/report contract 稳定；风险部分按已冻结的 R4 目标
contract 编写，并显式保留 R7 激活门。

**状态**：已完成（2026-07-12）。

现有 `.agents/skills/write-liang-strategy/` 只是 TODO 脚手架；此前不能发布一个会教 Agent
调用未完成 API 的 Skill。

**交付**：

- 精简 `SKILL.md`：触发描述、编写 workflow、检查清单和失败处理。
- `agents/openai.yaml` 与最终 Skill 一致。
- `references/`：Bundle/manifest、`ctx-v1`、订单/风险、测试和迁移参考；只按需加载。
- `assets/strategy-bundle/`：规范 manifest、entrypoint、lib 和 test 模板。
- 仅在确有重复确定性操作时加入 `scripts/`；优先调用项目自己的 validator/test CLI。
- Skill 只生成 Bundle，不生成顶层 `.py`，不导入 engine internals，不访问网络/exchange
  SDK，不绕过风险或 Live gate。

**预计文件**：

- `.agents/skills/write-liang-strategy/SKILL.md`
- `.agents/skills/write-liang-strategy/agents/openai.yaml`
- `.agents/skills/write-liang-strategy/references/*.md`
- `.agents/skills/write-liang-strategy/assets/strategy-bundle/**`

**测试/验收**：使用 skill validator；模板通过 Bundle validator 和包内测试；用干净上下文
分别 forward-test 现货、合约、多 helper、参数边界和风险声明任务；检查 Agent 不产生
`prepare(all_bars)`、facade、Binance import、网络调用或虚假的 risk enforced 描述。
Skill body 保持简洁，详细 schema 放 references，不创建 Skill README/安装指南等冗余文件。

**完成证据**：`.agents/skills/write-liang-strategy/` 已包含精简 workflow、四份按需
reference 和可直接复制的 Bundle asset；官方 `quick_validate.py` 返回 `Skill is valid!`。
模板通过 `strategies validate`，hash 为
`0694f5b0c1ff395f3d87bf8fc34f66b7d93baf7e2d6fd8d806a14e0fc994e7f9`，包内测试通过。
本轮按用户要求压缩测试，且当前协作规则不允许另起 Agent，因此未执行独立上下文
forward-test；它保留为后续 Skill hardening，不影响本次 validator、模板和全仓回归证据。

---

## 11. 全局质量门

每阶段除定向测试外，合并前至少执行：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\check_docs.py
cd frontend
npm test -- --run
npm run build
```

具体阶段不涉及前端时可在 PR 说明中标注未运行原因，但 E-H 和最终切换必须跑全套。还要
具备以下专项证据：

1. Windows reparse、大小写和并发修改测试。
2. 跨进程/不同枚举顺序 hash golden vectors。
3. 冻结后修改磁盘、目录改名和删除目录的重放测试。
4. 未来数据泄漏、params 深只读和 checkpoint/resume 测试。
5. 禁止 import/network/exchange/dynamic install 的静态和 runtime 测试。
6. legacy report/index/clone 兼容测试。
7. Quick/formal/validation provenance parity。
8. 风险 PASS/CLIP/REJECT 和 Bar/L1/Demo/Live parity。
9. Live 默认关闭、无真实凭证进入策略进程、adapter-only 下单验证。

**2026-07-12 收口证据**：Bundle/legacy 定向为 `74 passed, 1 skipped`，最终 Python
全量为 `862 passed, 1 skipped`；skip 是当前 Windows 主机无 symlink 创建权限，junction
拒绝用例已覆盖同类 reparse 边界。前端全量为 `66 passed`，TypeScript/Vite build 通过；
Ruff、Skill validator、文档链接检查和 `git diff --check` 全部通过。

---

## 12. 切换状态与剩余验收

Bundle authoring/product workflow 已切换，legacy 文件保留 compatibility。统一风险订单路径
仍未切换；以下状态分别记录已完成项和 R6-R7 剩余门槛：

- A-G 的 Bundle discovery、freeze、loader、workflow、UI 和 legacy reader 已完成。
- H 的严格声明映射和公开只读契约已完成，但完整 public risk/Gate 激活仍等待 R6-R7；
  目前不存在 `declared-only` 被当作 `enforced` 的产品路径。
- `manifest.id` 和 `bundleSha256` 已贯穿任务、Quick Test、报告、clone 和进步查看器。
- 历史 `sourcePath/sourceSha256` 报告仍可读，旧脚本仍在 compatibility 入口运行。
- 新任务不在排队后读取当前 Bundle，不存在未 hash 的运行时 helper。
- I 阶段 Skill 只生成 `ctx-v1` Bundle，并禁止 engine/risk internals、exchange/network 和
  虚假 enforced 描述；官方 validator、模板与全仓测试已通过。
- R6 仍需证明 Bar/L1/Demo/Live 的新 Gate parity；R7 才能一次性替换临时订单风险路径。
- Live 在所有阶段保持默认关闭，继续要求显式配置、确认和安全门。

风险 R7 完成后再把 `riskEnforcementStatus` 改为 Gate 证据驱动的 `enforced`，并同步
runtime capability inventory；不能仅因 Bundle authoring 已切换而提前改变该状态。

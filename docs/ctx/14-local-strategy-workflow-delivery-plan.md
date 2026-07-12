# 本地策略工作流交付计划

> 状态：A、B、D1、正式回测预填、E、F 已完成；Quick Test 方案暂停
> 更新日期：2026-07-12
> 当前入口：VS Code 编写 `strategies/<bundle-dir>/`，网页按稳定 `strategyId` 发现、
> 快测、回测和追溯；顶层 `strategies/*.py` 只保留只读兼容与迁移
> 产品边界：`strategies/` 是策略唯一真源，网页不编辑、不保存、不删除策略文件

本文主体是原单文件工作流的交付记录。新建策略必须遵循
[Strategy Bundle 契约](./21-strategy-bundle-contract-and-roadmap.md)；涉及 `sourcePath`、
facade 或顶层 `.py` 的条目只描述 legacy compatibility，不再是新策略设计依据。

## 1. 目标

建立以下完整研究循环：

```text
VS Code 保存 strategies/*.py
    -> 网页在 10 秒内发现版本变化
    -> 行内 Quick Test
    -> 查看语法、运行错误或粗略 KPI
    -> 进入正式回测向导
    -> 生成带源码版本证据的正式报告
    -> 验证、修改并重新运行
```

本计划当前实施 A、B、D1、正式回测预填、E 和 F。Quick Test 与 draft 报告不在本轮实现，后续须按用户可指定回测区间的产品模型重新设计。已经由近期任务完成的验证入口、SSE 重连、任务监控等能力不重复建设。

## 2. 固定产品边界

### 2.1 VS Code 和本地文件负责

- 新建、编辑、重命名和删除策略。
- 格式化、补全、静态检查和 Git 版本管理。
- 决定当前磁盘上的策略版本。

### 2.2 网页负责

- 扫描并展示 `strategies/` 顶层的 `.py` 文件。
- 展示 docstring、声明标的、修改时间、hash 和语法状态。
- 通过 `sourcePath` 创建 Quick Test 或正式回测。
- 展示任务进度、错误、KPI 和报告。
- 保存实际执行源码、SHA-256、mtime 和相对路径。
- 判断当前文件是否在上次测试后发生修改。

### 2.3 本轮不做

- CodeMirror、Monaco 或其他网页代码编辑器。
- 策略文件 CRUD API。
- 网页保存、删除或重命名策略。
- 网页与磁盘双向同步。
- 多文件策略包和递归子目录。
- 保存时自动运行策略。
- draft 报告专用管理页面。
- 浏览器端策略版本库。
- 尚未重新设计完成的 Quick Test 和 draft 报告。

内联 `sourceCode` 继续保留，但只作为临时实验和历史源码复现入口，不进入本地策略目录。

## 3. 安全和可信代码口径

这是单用户个人平台，本地策略按可信代码处理：

- 不新增危险函数、import 或调用模式的 AST 审计。
- 不尝试建立 Python 安全沙箱。
- backtest 环境允许普通 Python builtins 和本地依赖。
- 扫描列表时仍然只做静态解析，不能 import 或执行脚本。
- 路径仍必须位于 `strategies/` 内，这是唯一真源和配置正确性要求。
- 创建任务前必须冻结源码，这是可复现性要求。
- Quick Test 固定使用 backtest/simulated 语义。
- Quick Test 仅接入现有 bar 级回测链路，不进入 L1/tick 撮合路径。
- live 默认关闭，真实订单仍须显式配置、确认和安全门。
- 交易所访问仍须经过可替换 adapter；上层不能写死 Binance。

## 4. 当前基线

### 4.1 已有后端能力

- `POST /api/backtests` 创建回测任务。
- `POST /api/backtests/validate` 创建验证任务。
- 任务状态、取消、SSE 和报告生命周期。
- 内联 `sourceCode` 脚本策略。
- `declared_script_universe()` 静态解析。
- 不可变报告参数快照。
- 动态 universe、runtime checkpoint 和恢复能力。
- bar、L1 observed 和多标的运行路径。

### 4.2 已有前端能力

- 策略中心已使用 TanStack Query。
- 数据和报告表已使用 `@tanstack/react-table`。
- 实验向导支持 backtest/validation、L1 数据和执行参数。
- 任务列表可进入实时监控页。
- SSE 已实现指数退避、离线恢复、状态补读和事件去重。
- 任务页已具备 metric sparkline 容器。
- 报告详情已具备验证入口和验证证据视图。
- 任务和报告删除已有确认对话框。
- CSV 上传结果已有 preview。

### 4.3 本轮交付状态

- 已完成仓库根 `strategies/` 约定和 `GET /api/strategies/local`。
- 已完成 `params.sourcePath`、任务创建前源码冻结和报告版本追溯。
- 已完成本地策略工作表和本地策略预填正式实验向导。
- 已完成以报告配置克隆实验。
- 已完成已有 K 线/CSV 数据集直接创建实验及 `local-kline` 真实回放路径。
- 未实现 Quick Test 服务端预设、行内快测、draft 报告和 `includeDrafts`；这些能力等待重新设计。

### 4.4 基线验证

计划制定时的基线结果：

- 前端 Vitest：21 个测试文件、47 条测试通过。
- 后端定向测试：`test_api.py` 和 `test_script_facade.py` 共 101 条通过。

实施过程中必须区分既有失败和新改动引入的失败。

## 5. 交付顺序

```text
A 本地策略扫描
    -> B sourcePath 与源码冻结
    -> D1 本地策略工作表
    -> D2 正式回测预填
    -> E 克隆实验
    -> F 已有数据集与实验贯通
```

依赖关系：

- A-B 是当前后端递进链，必须顺序完成。
- D1 只依赖 A。
- D2 当前只实现正式回测预填，依赖 B 和 D1。
- E 应在 `sourcePath` 快照语义稳定后实施。
- F 与本地策略主链无强依赖，可在 D2 后或与 D2 并行。
- C Quick Test 与 draft 报告整体暂停，不作为 D1、D2、E、F 的前置依赖。

## 6. 阶段 A：本地策略扫描

### 6.1 文件结构

新增：

```text
strategies/
liang/local_strategies.py
tests/test_local_strategies.py
```

`liang/local_strategies.py` 负责：

- 固定和解析策略根目录。
- 读取本地策略文件。
- 计算 SHA-256。
- 提取静态元数据。
- 返回单文件错误而不拖垮整个列表。

不要继续把所有文件处理逻辑堆入 `liang/api.py`。

### 6.2 扫描接口

```http
GET /api/strategies/local
```

返回示例：

```json
{
  "strategies": [
    {
      "id": "momentum",
      "name": "momentum.py",
      "path": "momentum.py",
      "modifiedAt": "2026-07-12T08:20:30.123456Z",
      "sizeBytes": 3142,
      "sourceSha256": "8f468f6f...",
      "docstring": "双均线动量策略。",
      "declaredUniverse": ["BTCUSDT", "ETHUSDT"],
      "syntaxOk": true,
      "syntaxError": null
    }
  ]
}
```

语法错误：

```json
{
  "syntaxOk": false,
  "syntaxError": {
    "message": "'(' was never closed",
    "line": 18,
    "column": 12
  }
}
```

### 6.3 扫描规则

- 只扫描 `strategies/*.py`。
- 不递归子目录。
- 文件名去掉 `.py` 后作为 ID。
- 使用 UTF-8 读取。
- 使用 `ast.parse()` 判断语法。
- 使用 `ast.get_docstring()` 获取模块 docstring 首段。
- 复用 `declared_script_universe()`。
- 对源码字节计算 SHA-256。
- 不 import、不 exec、不调用策略。
- 单文件异常转换为该行错误。
- 空目录返回空数组。

### 6.4 路径规则

- 客户端只能使用相对于 `strategies/` 的路径。
- 拒绝绝对路径。
- 拒绝 `..` 逃逸。
- `resolve()` 后必须仍位于策略根目录。
- 首期拒绝子目录路径。
- 只允许普通 `.py` 文件。

### 6.5 测试

至少覆盖：

1. 空目录返回空数组。
2. 正常文件返回 docstring、universe、mtime、size 和 hash。
3. 没有 `set_universe()` 时 universe 为空。
4. 语法错误返回行、列和消息。
5. 非字面量 universe 不执行，返回空数组。
6. 子目录和非 `.py` 文件不被扫描。
7. `../` 和绝对路径被拒绝。
8. 一个异常文件不影响其他文件。

验收命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_local_strategies.py -q
```

## 7. 阶段 B：sourcePath 与源码冻结

### 7.1 请求契约

脚本策略支持二选一：

```json
{
  "params": {
    "sourcePath": "momentum.py"
  }
}
```

或：

```json
{
  "params": {
    "sourceCode": "..."
  }
}
```

约束：

```text
sourcePath XOR sourceCode
```

两者同时存在或都不存在时返回 400，不隐式决定优先级。

### 7.2 冻结时机

任务创建顺序必须是：

```text
接收请求
    -> 解析 sourcePath
    -> 一次性读取源码
    -> 计算 hash 和 mtime
    -> 生成新的 configSnapshot
    -> 校验冻结后的快照
    -> 创建异步任务
```

不得等到 worker 真正开始运行时才读取文件。

冻结后的参数：

```json
{
  "sourcePath": "momentum.py",
  "sourceCode": "...本次实际执行源码...",
  "sourceSha256": "8f468f6f...",
  "sourceMtime": "2026-07-12T08:20:30.123456Z",
  "sourceKind": "local"
}
```

内联源码也应生成 `sourceSha256` 和 `sourceKind: inline`。

### 7.3 行为保证

- 任务成功创建后，磁盘文件变化不影响该任务。
- 历史报告保存实际执行源码，而不只保存路径。
- 脚本策略的 `strategyHash` 优先使用 `sourceSha256`。
- checkpoint 恢复继续引用同一个冻结快照。
- 下一次创建任务重新读取磁盘并生成新 hash。

### 7.4 错误语义

| 情况 | 状态码 | 行为 |
|---|---:|---|
| 两种源码同时存在 | 400 | 不创建任务 |
| 没有源码 | 400 | 不创建任务 |
| 路径非法 | 400 | 不创建任务 |
| 文件不存在 | 422 | 返回可读错误 |
| 文件无法读取 | 422 | 返回可读错误 |
| UTF-8 解码失败 | 422 | 返回可读错误 |
| 创建后的运行时异常 | 异步失败 | 通过任务状态和 SSE 返回 |

### 7.5 可信执行模式

脚本加载器增加明确执行上下文：

```text
backtest + local-trusted
```

该模式允许普通 Python builtins 和 import，不做新的 AST 能力审计。demo/live 下单路径继续使用现有安全门，不能因为放宽 backtest 脚本而解除实盘保护。

### 7.6 测试

至少覆盖：

1. `sourcePath` 完成普通回测。
2. 报告包含源码、hash、mtime 和路径。
3. 目录逃逸和绝对路径被拒绝。
4. 文件不存在返回 422。
5. 两种源码同时提供返回 400。
6. 修改文件前后两次任务 hash 不同。
7. 创建任务后修改文件，本次仍执行冻结源码。
8. 内联脚本继续可用。
9. 本地 backtest 脚本可使用普通依赖。
10. live 真实订单安全门不回归。

## 8. 阶段 C：Quick Test 与 draft 报告（暂停）

本节原方案已停止实施，不再作为验收依据。主要问题是固定“最近 7 天”不能代替研究者选择回测区间；Quick Test 需要参考聚宽一类研究工作流重新定义时间范围、bar 周期、数据可用性和参数入口。重新设计完成前，不增加 `quick` 请求字段、`cache-or-mock` 数据源、draft 报告或行内 SSE 状态。

以下内容仅保留为已否决方案的历史记录，不得据此开发。

### 8.1 请求

`BacktestCreateRequest` 增加：

```python
quick: bool = False
```

前端仅提交：

```json
{
  "name": "Quick Test · momentum.py",
  "quick": true,
  "configSnapshot": {
    "strategy": {
      "strategyId": "local-momentum",
      "strategyName": "momentum.py",
      "interface": "script",
      "params": {
        "sourcePath": "momentum.py"
      }
    }
  }
}
```

固定预设由服务端维护，前端不提交日期、周期或费率副本。

### 8.2 服务端预设

- 当前 UTC 日期向前 7 天。
- 周期 `1h`。
- 运行粒度固定为 OHLCV bar，直接复用现有 bar engine；不新增简化执行器。
- universe 来源于冻结源码的静态声明。
- 最多使用前三个声明标的。
- 第一个标的是主标的。
- 使用系统默认资金、手续费和滑点。
- 数据来源为 `cache-or-mock`。
- 不接受 `l1-parquet`、`tick` 或 `l1_observed` 配置；请求中即使携带也由 Quick Test 预设覆盖。
- 标记 `draft: true` 和 `runKind: quick-test`。
- 复用现有任务、SSE、取消和报告路径。

缺少 universe 时返回：

```text
无法运行快速测试：策略未声明交易标的。
请在脚本顶层添加 set_universe(["BTCUSDT"])。
```

### 8.3 数据语义

新增通用数据来源：

```text
cache-or-mock
```

行为：

1. 通过数据提供层查询当前 adapter 可识别的本地缓存。
2. 有足够缓存时使用缓存。
3. 没有缓存时使用 mock。
4. 不主动触发网络下载。
5. 不读取 live API key。
6. 不连接主网或发送订单。

该来源只向 bar 数据提供层请求 OHLCV：缓存命中时读取现有 K 线 bar，未命中时生成确定性 mock bar。它不查询 L1 数据集，也不调用 L1 撮合引擎。

第一版底层可以识别现有 Binance 缓存格式，但 API 和任务层不得直接依赖 Binance。

### 8.4 draft 报告

报告 metadata：

```json
{
  "meta": {
    "draft": true,
    "runKind": "quick-test"
  }
}
```

报告索引增加：

- `draft`
- `runKind`
- `sourcePath`
- `sourceSha256`
- `sourceMtime`
- `dataOrigin`

列表接口：

```http
GET /api/backtests/analysis/runs
GET /api/backtests/analysis/runs?includeDrafts=true
```

默认隐藏 draft；策略中心显式获取 draft。draft 正常持久化，但首期不提供专用管理页面或自动清理。

### 8.5 测试

至少覆盖：

1. Quick Test 完成现有任务和 SSE 生命周期。
2. 固定使用 7 天和 `1h`。
3. universe 来自冻结源码。
4. 缺少 universe 返回明确错误。
5. 无缓存时使用 mock 且不访问网络。
6. 有缓存时使用缓存。
7. draft 保存源码版本字段。
8. 默认列表隐藏 draft。
9. `includeDrafts=true` 返回 draft。
10. 正式报告仍正常显示。
11. Quick Test 不能进入 live。
12. 取消 Quick Test 复用原取消接口。
13. Quick Test 始终调用现有 bar 级回测路径，夹带 L1/tick 配置也不能改变执行粒度。

## 9. 阶段 D1：本地策略工作表

### 9.1 页面结构

策略中心改为：

```text
[本地策略] [内置策略]
```

- 本地策略为默认 tab。
- 内置策略保留当前紧凑卡片目录。
- 不重写或删除已有 preset 功能。

### 9.2 Query 和类型

新增：

```typescript
queryKeys.localStrategies
useLocalStrategiesQuery()
```

配置：

```typescript
refetchInterval: 10_000
refetchOnWindowFocus: true
```

新增 Zod schema 和 `LocalStrategy` 类型，所有 API 数据继续经过前端 schema 校验。

### 9.3 表格

使用 `@tanstack/react-table`，复用当前数据表和报告表的紧凑模式。

| 列 | 内容 |
|---|---|
| 策略 | 文件名和 docstring |
| 标的 | universe badges |
| 修改时间 | 时间和版本状态点 |
| 语法 | 成功或错误行号 |
| 上次快测 | KPI 或状态 |
| 操作 | Quick Test、正式回测 |

必须覆盖：

- 加载 skeleton。
- 空目录引导。
- API 错误和重试。
- 搜索和排序。
- 语法错误行。
- 10 秒轮询。
- 文本和操作按钮不溢出表格。

当前交付不显示“上次快测”列和 Quick Test 操作；这两项随阶段 C 暂停。表格保留策略、标的、修改时间、语法和正式回测操作。

## 10. 阶段 D2：正式回测向导预填

本轮只实现 10.4 的正式回测向导。10.1-10.3 行内 Quick Test 与版本状态随阶段 C 一并暂停。

### 10.1 复用 SSE

不得新建另一套 SSE 重连器。直接复用现有：

```typescript
watchBacktestEvents()
```

每一行仅管理自身状态：

```text
idle -> creating -> running -> completed | failed | cancelled
```

### 10.2 版本状态

最近 Quick Test 按以下字段匹配：

```text
sourcePath + sourceSha256
```

状态：

- 从未测试：灰色。
- 当前版本未测试：黄色。
- 测试中：spinner。
- 当前版本成功：绿色。
- 当前版本失败：红色。
- 历史版本成功但文件已修改：黄色。

### 10.3 行内结果

成功显示：

- 收益率。
- 最大回撤。
- 交易数。
- 缓存或模拟数据标识。
- 本次源码 hash 短值。

失败显示：

- 主错误消息。
- 语法错误的文件、行和列。
- 可折叠的完整 traceback。
- 等宽字体并保留换行。

模拟数据结果必须标记为仅用于代码冒烟测试。

### 10.4 正式回测向导

跳转：

```text
/experiments/new?sourcePath=momentum.py&step=data
```

策略来源从：

```text
preset | script
```

扩展为：

```text
preset | local | inline
```

- `local` 提交 `sourcePath`。
- `inline` 提交 `sourceCode`。
- 从策略中心进入时默认打开数据步骤。
- 自动回填静态 universe。
- 用户仍可返回策略步骤。
- 保留现有 validation、L1、延迟、撮合和防重复提交逻辑。

### 10.5 前端测试

至少覆盖：

1. 本地策略表格渲染。
2. universe、docstring、mtime 和语法状态。
3. hash 相同显示已测试。
4. hash 不同显示改过未测。
5. Quick Test 请求只提交 `sourcePath + quick`。
6. pending、progress、metric、completed 和 error 状态。
7. 取消状态。
8. traceback 展开。
9. 正式回测 URL。
10. 向导读取 `sourcePath` 并进入数据步骤。
11. 本地、内联和 preset 三种提交方式。
12. 现有 L1 和 validation 流程不回归。

## 11. 阶段 E：克隆实验

报告详情增加：

```text
以此配置重跑
```

行为：

- 使用 `configSnapshot` 回填实验向导。
- 不自动提交。
- 新任务生成新的冻结快照。
- 本地文件 hash 未变化时回填 `sourcePath`。
- 本地文件已修改时警告，并默认使用当前文件。
- 本地文件不存在时，使用报告中的冻结 `sourceCode` 回填 inline 模式。
- 用户可以选择使用历史冻结源码严格复现。

验证入口和验证证据视图已经完成，不属于本阶段工作。

## 12. 阶段 F：已有数据集与实验贯通

当前已有：

- L1 数据集选择。
- CSV 上传 preview。
- 数据清单表格。

剩余：

- K 线和 CSV 数据行增加“用此数据建实验”。
- 实验向导选择已有 K 线/CSV 数据集。
- 通过数据集 path/version 回填 symbol、interval 和范围。
- 避免重复下载已有数据。

本阶段与 A-C 无强依赖，可在 D2 后实施。

## 13. 已完成且不得重复开发

- 策略页迁移到 TanStack Query。
- SSE 指数退避重连。
- 浏览器离线恢复。
- SSE 事件去重和任务状态补读。
- 任务监控入口。
- 任务页 metric sparkline 容器。
- 验证套件启动入口。
- 验证证据可视化。
- L1 数据源进入向导。
- CSV 上传 preview。
- 任务删除确认。
- 报告删除确认。
- 数据和报告 TanStack 表格基础。

Quick Test 和本地策略页面应复用这些能力，不能复制实现。

## 14. 质量门禁

### 14.1 Python

所有 Python 命令必须使用项目虚拟环境：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_local_strategies.py -q
.\.venv\Scripts\python.exe -m pytest tests\test_api.py tests\test_script_facade.py -q
.\.venv\Scripts\python.exe -m pytest -q
```

本计划使用的文件扫描和 hash 能力来自标准库，预计不需要新增后端依赖。

### 14.2 前端

在 `frontend/` 下运行：

```powershell
npm run test
npm run typecheck
npm run build
```

### 14.3 端到端验收

1. 在 VS Code 新建 `strategies/demo.py`。
2. 页面在 10 秒内显示文件。
3. 保存语法错误后，页面显示准确行号。
4. 修复后显示当前版本未测试。
5. 点击 Quick Test，行内显示任务进度。
6. 成功后显示收益、回撤和交易数，或失败时显示可读错误。
7. 报告中心默认看不到 draft。
8. `includeDrafts=true` 能返回该 draft。
9. 修改源码后，页面在 10 秒内显示改过未测。
10. 再次 Quick Test 后版本状态更新。
11. 点击正式回测，向导进入数据步骤并预填本地策略。
12. 正式报告快照包含路径、源码、hash 和 mtime。
13. 正式报告出现在报告中心。
14. Quick Test 全程没有访问 live/mainnet 或发送真实订单。

## 15. 建议提交拆分

1. `feat(api): add local strategy discovery`
2. `feat(backtest): freeze local script source in task snapshots`
3. `refactor(runtime): support trusted local scripts in backtest mode`
4. `feat(backtest): add quick-test preset and draft reports`
5. `feat(frontend): add local strategy table`
6. `feat(frontend): add inline quick-test workflow`
7. `feat(frontend): prefill experiments from local source paths`
8. `feat(research): clone report configurations`
9. `feat(data): create experiments from existing datasets`

每个提交都应保持可独立验证，不混入无关重构。

## 16. 预计排期

| 阶段 | 预计 |
|---|---:|
| A 本地策略扫描 | 0.5-1 天 |
| B `sourcePath` 与源码冻结 | 1 天 |
| C Quick Test 与 draft | 1-1.5 天 |
| D1 本地策略工作表 | 1 天 |
| D2 行内快测和向导预填 | 1-1.5 天 |
| E 克隆实验 | 0.5-1 天 |
| F 数据集与实验贯通 | 1 天 |

A-D 主链预计 4-6 个工作日。现有 Query、表格、SSE 和测试基础已经完成，目标应尽量控制在 4-5 天。

实际本轮完成 A、B、D1、正式回测预填、E、F；C 与行内快测未计入完成范围。

## 17. 开工规则

- 从阶段 A 开始，A 的测试全部通过后再进入 B。
- 每个阶段开工前重新检查 `git status --short`。
- 保留并适配用户或其他任务的现有改动。
- 不修改无关文档和元数据。
- 不覆盖当前前端紧凑工作台、验证视图和任务监控成果。
- 不连接主网，不使用真实 API key，不发送真实订单。

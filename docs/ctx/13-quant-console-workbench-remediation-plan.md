# Quant Console 工作台整改计划（UI-A–UI-L）

> 状态：**UI-A–UI-L 已全部完成并关闭；DevTools 验收通过（2026-07-12）**
>
> 基线提交：`c5bc653 feat(frontend): rebuild quantitative workbench in React`
>
> 适用范围：`frontend/` React 主前端；旧 Vue 归档不参与整改
>
> 提交纪律：每 2–3 个阶段形成一个提交，固定分组为 **A–C / D–F / G–H / I–J / K–L**

本文把两类问题合并成一条实施路线：

1. `docs/system-design/12-quant-console-frontend.md` 记录的研究闭环缺口；
2. 2026-07-12 明暗双模式截图审查发现的视觉问题：**营销页式 Hero、统计卡密度失控、表格数据卡片化**。

阶段在本文中写作 `UI-A`–`UI-L`，对应用户要求的 A–L。`UI-` 前缀只为避免与
`docs/ctx/12-delivery-plan-research-workbench-completion.md` 的后端阶段 A–G 混淆。

---

## 一、总目标

把当前“研究功能已经接上，但像营销落地页”的界面收敛为可以长时间、高频使用的量化工作台：

- 第一屏优先显示状态、数据和操作，不重复展示口号；
- 同类数据使用同一信息密度和视觉语义；
- 列表数据回归表格，卡片只保留给真正需要分组或解释的对象；
- 功能状态来自真实 API，不用硬编码安全状态或伪造业务数据；
- 删除、取消、验证和任务流形成可审计闭环；
- 保持 OpenAI 风格的克制、留白和细边框，但不再把“留白”误用成空旷；
- 金融绿/石墨/海蓝/研究紫/琥珀与亮暗模式继续完整可用；
- 不重新引入现货/合约人工交易、订单簿、手动下单或账户资产终端。

### 量化验收指标

1. 常规桌面页在 topbar 下 **80px 内进入第一组有效数据或表单**，不再出现约 200px Hero。
2. StatTile：comfortable 高度约 88px，compact 约 72px；报告 5 KPI 在 xl 宽度单行展示。
3. 数据清单在 1440px 桌面宽度下，11 行日度文件可在一个表格视口内完成浏览，不再形成 300px/项的大卡。
4. 常规表格 comfortable 行高约 44px，compact 约 38–40px。
5. 策略卡目标高度约 180–210px，不显示永久占位的参数盒。
6. 全站删除动作都有对象名称明确的二次确认；取消任务与删除任务语义分离。
7. 报告权益图能辨识真实波动，PnL 正负使用 success/destructive 语义色。
8. compact 密度不只改变根字号；区块间距、卡片 padding、表格行高和控件高度必须同步变化。

---

## 二、不变约束

1. API 默认同源 `/api`；host、port、backend URL 继续由环境注入，源码不得写死。
2. 交易访问只能经过后端 exchange-adapter；live 默认关闭，前端不是安全权威。
3. 主前端禁止加入人工买卖、撤单、调杠杆、平仓、订单簿、逐笔成交和冻结资产界面。
4. 后端没有契约的功能不得在前端伪造 endpoint、字段或业务状态。
5. 报告 schema 只增不破坏；未知字段继续由 Zod `.catchall(z.unknown())` 宽松保留。
6. `frontend/shots/` 与 `shot*.mjs` 只作临时审查工具，不作为产品资源提交。
7. 并行的 `ctx/12` 策略运行时/验证工作不得被覆盖；特别是 `series.custom` 自定义研究序列必须在 UI-I/J 中保留。

---

## 三、阶段与提交总览

| 提交批次 | 阶段 | 主目标 | 建议提交信息 |
|---|---|---|---|
| 1 | UI-A–UI-C | 建立密度基础、砍 Hero、压缩统计与总览 | `refactor(frontend): establish compact workbench layout` |
| 2 | UI-D–UI-F | 数据/报告/策略目录回归表格与紧凑卡片 | `refactor(frontend): compact research catalogs and tables` |
| 3 | UI-G–UI-H | 收紧实验表单并补齐任务生命周期 | `feat(frontend): tighten experiment and task workflows` |
| 4 | UI-I–UI-J | 修正报告图表并重建验证证据工作区 | `feat(frontend): rebuild report evidence workspace` |
| 5 | UI-K–UI-L | 统一设置/主题/密度，补 E2E 并清理死代码 | `test(frontend): harden compact console and remove dead weight` |

每一批只在对应 2–3 个阶段全部通过验收后提交。若某阶段暴露后端契约阻塞，允许把该阶段留在工作区，先完成同批次中不依赖该契约的部分，但**不得用假数据或假 endpoint 代替**。

---

## UI-A：建立工作台密度契约与基准

### 目标

先建立全站共用的尺寸语言，让后续页面不是各自手调 class。

### 实施

1. 在 `src/index.css` 定义语义尺寸变量，并由 `data-density` 覆盖：
   - `--page-gap`
   - `--section-gap`
   - `--card-padding`
   - `--stat-height`
   - `--table-row-height`
   - `--control-height`
   - `--form-max-width`
2. comfortable 作为默认；compact 必须改变上述全部变量，而不只是根字号。
3. 增加三类可复用布局原语：
   - `WorkspacePage`：页面纵向节奏；
   - `SectionToolbar`：标题、筛选、右侧动作；
   - `StatTile`：标签、数值、可选趋势/tooltip。
4. 记录整改前桌面/移动、亮/暗截图基准；截图只保留在本地临时目录。
5. 给 `StatTile` 和密度属性增加组件测试，验证 comfortable/compact DOM 属性与 class/token 生效。

### 验收

- 无页面外观大改，仅新增稳定原语和 token；
- comfortable 与 compact 的 stat、table、card、control 至少四项 computed size 不同；
- `typecheck/lint/test/build` 全绿；
- 不修改 shadcn 组件的公开 API，优先通过 wrapper 和 CSS token 收口。

### 本阶段不做

- 不迁移具体业务页；
- 不引入新的 UI 库；
- 不提交截图和临时脚本。

---

## UI-B：砍掉营销 Hero，统一紧凑页头

### 目标

消除每页 eyebrow + 大标题 + 宣传段落 + 分隔线造成的约 180–200px 首屏浪费。

### 实施

1. `PageHeader` 收敛为单行工作台页头：
   - 标题约 20px / semibold；
   - 右侧动作区；
   - 无 eyebrow、无 32–40px 落地页标题、无长宣传文案、无固定分隔线。
2. topbar 继续承担路由名称与简短上下文描述；正文不重复描述。
3. 无页面级动作的页面可以直接省略正文 `PageHeader`，从首个工具栏/内容块开始。
4. `/overview` 如需保留产品定位，只保留一条紧凑、数据相关的说明，不保留 Hero。
5. 移动端动作区允许换行或收进菜单，不造成横向溢出。

### 验收

- 所有主要路由 topbar 下 80px 内出现有效内容；
- 每页只有一个主要视觉标题层级；
- 桌面与 390px 移动宽度无横向溢出；
- 页面动作的键盘焦点顺序与原功能不变。

---

## UI-C：重设统计卡并收紧总览

### 目标

让数字成为主角，同时修复总览的硬编码安全状态和最近结果布局。

### 实施

1. 全站摘要卡迁移到 `StatTile`：
   - comfortable 高约 88px，compact 高约 72px；
   - padding 16px/compact 12px；
   - 标签 12px muted，数值 24–28px tabular-nums；
   - 删除说明性长句；必要解释进入 tooltip；
   - 图标取消大圆形底盘，与标签同排显示 16px 图标。
2. `/overview`：
   - 4 KPI 紧凑单行/响应式双列；
   - “最近研究结果”行高收至约 44–52px；
   - “查看全部”进入列表标题栏右侧；
   - “实盘安全门”从 `health.mode`、健康状态和 adapter readiness 派生，不再硬编码；
   - 前端文案只表达服务端返回状态，不自行授权 live。
3. `/strategies`、`/reports`、`/reports/detail` 的摘要区先完成 StatTile 迁移，具体内容重排留在后续阶段。
4. 报告详情 5 KPI 在 `xl:grid-cols-5` 单行展示；小屏仍保持 2 列/1 列可读。

### 验收

- 1440px 下总览首屏能同时看到 KPI 与最近结果开头；
- 5 个报告 KPI 不再出现第五卡独占一行；
- overview 安全状态有 loading/error/demo/live/backtest 的明确测试；
- 无硬编码“默认关闭”冒充实时状态。

### 第一批提交门（UI-A–UI-C）

实施状态：**已完成**。已落地密度 token/工作台原语、全站紧凑页头、StatTile 迁移、总览真实运行隔离状态与对应测试。

```text
npm run typecheck
npm run lint
npm run test
npm run build
```

浏览器人工验收：`overview/strategies/reports/report-detail/settings/themes` 的亮暗桌面与移动布局。通过后提交：

```text
refactor(frontend): establish compact workbench layout
```

---

## UI-D：数据中心从巨型卡片迁移为数据表

### 目标

把文件清单恢复为可以扫描、排序和筛选的表格；11 个日度文件应在一个视口中完成浏览。

### 实施

1. 使用已安装的 `@tanstack/react-table` 管理排序、筛选、列定义和行模型；展示层继续复用 shadcn `Table`。
2. 默认列：
   - 名称（mono，可截断）；
   - 标的；
   - 周期；
   - 数据量；
   - 文件大小；
   - 质量分/状态；
   - 覆盖区间或更新时间；
   - 行动作。
3. comfortable 行高约 44px，compact 约 38–40px；表头 sticky，可排序列有明确 aria-sort。
4. 使用 inventory 分类而不是只展示扁平数组：Binance Kline、CSV、L1、raw、归档 HFT 分区/筛选。
5. 小屏使用横向滚动与列优先级，不退回一文件一巨卡。
6. 详情使用 Sheet/Dialog 或可展开行，展示 path、质量异常和 gap 信息；不把全部详情常驻表格。
7. 删除只有在确认真实后端契约存在后加入；没有 endpoint 时显示只读状态，禁止创造幻影 API。
8. CSV preview/fieldMapping 在导入成功后以紧凑预览表展示。

### 验收

- 11 行日度文件在 1440px 下无需滚三屏；
- 名称、行数、质量分、时间排序正确；
- inventory 分类计数与后端响应一致；
- 空态、loading、错误、超长路径与 100+ 行数据均有测试。

---

## UI-E：报告中心收紧表格并修正数据语义

### 目标

保持现有全站最佳的表格结构，去掉 Hero/KPI 空盒和装饰噪声，同时修复“区间”列错误。

### 实施

1. “区间”改用 `timeRange.start/end`，文件修改时间只在明确标记的“更新时间”字段展示。
2. 搜索、结果数、总大小和主要动作合并进 `SectionToolbar`，不再留下孤立窄搜索框。
3. 行高约 44px；去掉每行无信息增益的红/绿装饰圆圈，收益直接使用文字语义色。
4. 适量展示已有 `sharpeRatio`、`winRate`、`reliabilityScore`，通过列显隐或详情而非无限加宽。
5. 删除报告统一使用 `AlertDialog`：显示策略、标的、时间区间和不可恢复提示。
6. 下载与打开动作保持可键盘访问；小屏动作收进 DropdownMenu。

### 验收

- 时间区间来自报告契约而不是文件元数据；
- 删除取消不会发请求，确认只发一次请求；
- 搜索、排序、打开、JSON/CSV 下载无回归；
- 收益、回撤和风险颜色符合统一语义。

---

## UI-F：策略中心瘦身并统一 Query 架构

### 目标

把约 330px 的多焦点策略卡压到约 180–210px，并消除唯一绕开 TanStack Query 的页面。

### 实施

1. 改用 `useStrategiesQuery` 和统一 query key，删除页面内 loader/reloadKey 与重复请求状态。
2. 合并重复的 `StrategyDefinition`/`BacktestStrategy` 类型，以 API schema 为单一来源。
3. 卡片结构：
   - 标题与市场/接口徽章同一行；
   - 一段最多两行描述；
   - 参数方案改成 12px 元数据：`Balanced · 3 参数`；
   - 后端未返回 `parameters` 时不显示永久占位盒，也不伪造参数数量；
   - 底部只保留一个主操作“创建实验”。
4. 详情入口使用明确的标题/详情触发器，避免“整卡可点 + 内嵌按钮”形成非法嵌套交互。
5. 过滤器与搜索进入紧凑工具栏；统计卡使用 UI-C 的 `StatTile`。
6. 如果需要真实参数清单，先扩展后端策略目录契约和 Zod schema，再显示；本阶段不在前端猜参数。

### 验收

- 7 个策略在常规桌面下一屏至少可看到两完整行中的大部分内容；
- 无“向导中配置”永久占位盒；
- Query 缓存、错误重试和刷新行为与其他页面一致；
- 键盘可进入详情并创建实验。

### 第二批提交门（UI-D–UI-F）

实施状态：**已完成**。数据清单迁移为 TanStack Table，报告区间与删除语义修正，策略中心统一 Query 架构并压缩卡片密度。

除四项 npm 门禁外，增加数据/报告/策略页面的排序、筛选、删除确认组件测试。通过后提交：

```text
refactor(frontend): compact research catalogs and tables
```

---

## UI-G：收紧实验向导与研究参数入口

### 目标

保留“左步骤轨 + 右表单”的正确结构，降低空旷表单与模式切换的视觉重量，并接入已有真实研究能力。

### 实施

1. 表单内容宽度限制在约 640px（`--form-max-width`），长脚本编辑器可单独放宽。
2. 实验名、symbol、interval 等短字段不再横跨 900px；可组成两列的字段在桌面两列、小屏单列。
3. preset/script 切换改用 shadcn Tabs 的 line/outline 形式，视觉优先级低于“下一步”。
4. 步骤卡 padding 和最小高度由密度 token 控制，不再为了对齐强撑 370px。
5. 在后端契约确认后接入：
   - `l1-parquet` 数据源；
   - 已上传 CSV 数据集选择；
   - execution model、延迟和成本参数；
   - 当前后端真实支持的 validation 配置入口。
6. Review 页按真实提交 payload 分组，清楚显示数据源、执行模型、风险和验证设置。
7. 未被后端接受的选项不显示，不通过前端隐藏字段“预埋”。

### 验收

- 3 个控件的步骤不再形成大面积空卡；
- 模式切换不会抢过主按钮视觉权重；
- 每个新增字段有 Zod、表单和最终请求 payload 测试；
- preset/script 两条路径均可创建任务。

---

## UI-H：补齐任务中心与 SSE 生命周期

### 目标

让任务列表、实时监控、取消、删除和报告形成完整导航链，并使事件流能应对短暂断网。

### 实施

1. 任务中心从大卡收敛为紧凑行/表格；状态、进度、时间、任务 ID 和动作一行可扫描。
2. 任务行可进入 `/experiments/:taskId`；运行中和终态都保留详情入口。
3. 删除任务增加 `AlertDialog`，显示任务 ID、状态和关联报告提示；取消任务不与删除混淆。
4. 实时页增加返回任务中心链接。
5. SSE 状态机：
   - 指数退避 + jitter；
   - online/offline 状态感知；
   - AbortController 清理；
   - 按稳定事件键去重；
   - 重连后先补读任务状态；
   - completed/failed/cancelled 后永久停止重连；
   - 多次失败显示非阻塞状态条，不连续 toast 轰炸。
6. 消费 metric 事件绘制紧凑权益/回撤 sparkline；上限保留最近 N 点，避免内存无限增长。
7. 页面刷新后以服务端状态为事实，不假设浏览器一直在线。

### 验收

- 模拟两次断流后能恢复且不重复事件；
- 离开页面立即 abort；终态不再连接；
- 任务列表可进入详情、取消、确认删除和打开报告；
- 事件超过上限时内存数据结构保持定长。

### 第三批提交门（UI-G–UI-H）

实施状态：**已完成**。向导接入标准回测/稳健性验证/L1 真实契约，任务列表与详情贯通，SSE 具备退避重连、补读、去重与终态停止。

执行四项 npm 门禁，并增加 fake stream 重连测试与创建实验→任务详情浏览器 smoke。通过后提交：

```text
feat(frontend): tighten experiment and task workflows
```

---

## UI-I：修正报告详情密度与图表语义

### 目标

让报告详情真正用于分析，而不是只“有图”；同时保留并行阶段新增的自定义研究序列 pane。

### 实施

1. 5 KPI 使用 UI-C 的单行紧凑 StatTile。
2. 权益曲线 Y 轴使用数据域（`auto/auto` 或等价带 padding 的 dataMin/dataMax），不从 0 强制起轴。
3. 恢复可读的 X 轴时间刻度，按区间自动减少 tick，避免标签重叠。
4. PnL Bar 使用 Recharts `Cell`：正值 `--success`，负值 `--destructive`，0 使用 muted。
5. Tooltip 统一显示格式化时间、数值、百分比和币种/单位。
6. 成交审计从 `slice(0, 200)` 改为明确分页或虚拟化；默认紧凑行，支持方向/退出原因筛选。
7. 价格与信号图必须继续：
   - 读取主题颜色并转换为 Lightweight Charts 支持的 RGB；
   - `attributionLogo: false`；
   - 仅保留文字 TradingView 署名；
   - 保留 `series.custom` 附加 pane 和图例；
   - 不演变成实时交易终端。

### 验收

- 9200–10000 的权益波动清晰可见；
- PnL 正负颜色逐柱正确；
- 时间轴在短/中/长报告都可读；
- 500+ 成交不会一次渲染全部行；
- 价格图亮暗/五色板下无颜色解析异常，控制台无错误。

---

## UI-J：验证入口与结构化证据工作区

### 目标

落地 `ctx/12` 阶段 G：替换“平铺 JSON”的最大功能倒退，形成可执行、可监控、可解释的稳健性验证闭环。

### 依赖

- 单标的可先消费现有 validation API；
- 多标的验证等待 `ctx/12` 阶段 C 的统一时钟契约；
- 只消费真实 schema，不在前端计算或伪造 DSR/PBO/Monte Carlo 结果。

### 实施

1. 报告页与实验向导提供“运行稳健性验证”入口，复用现有 validate mutation。
2. 验证任务进入统一任务中心和 SSE 生命周期，不创建第二套任务机制。
3. 建立 `features/reports/validation/`：
   - scorecard；
   - walk-forward folds；
   - parameter heatmap；
   - Monte Carlo distribution；
   - cost sensitivity curves。
4. 为 validation 块建立独立 Zod schema，允许部分结果与未知增量字段。
5. 评分阈值、seed、trials、样本内/外口径必须带 tooltip，避免“漂亮但无法解释”的图。
6. 某块缺失时只隐藏/降级对应区块，不让整个报告崩溃。
7. 图表走 Recharts 与主题 token；热图优先 CSS grid，不因缺少原生 heatmap 再引重量级库。

### 验收

- 运行验证→任务进度→完成→报告五区可见全流程通过；
- 每个图表数值与真实 JSON 抽样核对；
- 空态、部分态、错误态和旧报告兼容；
- 单标的报告不因多标的阶段未完成而被阻塞。

### 第四批提交门（UI-I–UI-J）

实施状态：**已完成**。报告图表修正真实数据域、时间轴与盈亏语义，成交审计分页，五类验证证据工作区及报告复验入口落地。

执行四项 npm 门禁，使用至少一份真实报告做人工数值核对，并跑价格图/验证页 E2E。通过后提交：

```text
feat(frontend): rebuild report evidence workspace
```

---

## UI-K：统一设置、主题与全局 compact 行为

### 目标

删除死控件，明确主题预览语义，并完成全站密度迁移的最后一轮扫尾。

### 实施

1. `/settings`：
   - 数字格式若本期不实现真实持久化则删除；不保留无 onChange 控件；
   - “减少动画”复用 `ThemePreferencesProvider`，不得复制第二份状态；
   - 展示 health 返回的 mode、adapter readiness、凭据布尔和服务状态；
   - 安全门三卡压缩为短事实，不重复长宣传文案；
   - 主题细节统一引导到 `/themes`。
2. `/themes`：
   - 预览卡明确标注“样式预览”；
   - 保持静态、确定性示例，不为了“动态”耦合后端；
   - 预览按钮要么成为真实导航，要么改成非交互示例，不能是死按钮。
3. 全站 compact sweep：
   - Card padding；
   - section/page gap；
   - Table 行高；
   - 表单 control 高度；
   - Tabs/toolbar；
   - Dialog/Sheet 内边距。
4. 明暗与五色板的 surface、对比度和 focus ring 回归。

### 验收

- 设置页无死控件；
- 减动效从设置或主题中心修改后状态一致；
- comfortable/compact 在至少 overview/data/reports/detail/settings 五页有明显而一致的密度差异；
- 切换 palette 不改变盈亏/警告语义。

---

## UI-L：测试、可访问性、依赖与临时资产收口

### 目标

让整改后的工作台具备可持续维护的回归护栏，并清理“装了但没用”和审查残留。

### 实施

1. 建立 `e2e/`，Playwright 地址继续只由 `PLAYWRIGHT_BASE_URL` 提供，不写死 web host/port。
2. E2E 最小集合：
   - 主路由 smoke；
   - 亮暗/五色板与持久化；
   - comfortable/compact；
   - 创建实验→任务详情；
   - SSE 断流恢复；
   - 数据表排序/过滤；
   - 报告打开、图表、验证区；
   - 删除确认；
   - 页面不存在人工买卖入口。
3. 给改动过的 feature 增加直接组件测试，不再只依赖 App 冒烟。
4. 依赖决策：
   - TanStack Table 因 UI-D 已实际使用，保留；
   - MSW 若用于 E2E/component fixtures 则保留，否则删除；
   - cmdk/command 若仍无命令面板产品需求则删除，而不是为了消耗依赖制造功能；
   - 清理未使用 shadcn 组件和 import。
5. 删除 `frontend/shot.mjs`、`shot2.mjs` 和 `frontend/shots/`；需要长期保留的对比图只能进入明确的文档资产目录并说明用途。
6. 执行键盘、焦点、aria-sort、Dialog focus trap、颜色对比度、移动端溢出检查。
7. 更新 `docs/system-design/12-quant-console-frontend.md` 的完成度和缺口状态。
8. 执行禁用界面/API/地址审计：无 `.vue`、无人工交易模块、无 forbidden endpoints、无硬编码 host/port。

### 验收

```text
npm run typecheck
npm run lint
npm run test
npm run test:e2e
npm run build
```

- 控制台无 error/warn；
- 主路由桌面/移动无横向溢出；
- 未使用生产依赖有明确去留；
- 临时截图脚本和目录不存在；
- 文档与代码一致。

### 第五批提交门（UI-K–UI-L）

实施状态：**已完成**。设置与主题中心无死控件；compact 覆盖 Tabs/Dialog/Sheet；Playwright 桌面与移动共 20 项通过，并持续断言无 console error/warn、失败 HTTP 或异常网络失败；`cmdk`、`msw` 与零引用组件已清理；临时截图资产已删除。

全部门禁通过后提交：

```text
test(frontend): harden compact console and remove dead weight
```

---

## 四、每批次通用工作流

1. 开始前确认并行 `ctx/12` 工作已提交或明确保留；禁止用 checkout/reset 覆盖他人工作区。
2. 更新本计划对应阶段状态为 `in progress`。
3. 只改该批次范围；发现相邻问题记录到后续阶段，不顺手扩大。
4. 每阶段先跑定向测试；批次末跑完整前端门禁。
5. 用真实 API/报告抽查，不以纯 mock 证明业务正确。
6. DevTools 检查 console、失败网络请求、溢出、主题和移动视口。
7. `git diff --check`；只暂存该批次文件，保留并行后端/研究工作。
8. 2–3 阶段完成后创建一个提交，并在提交后更新本计划状态。

---

## 五、最终完成定义

UI-A–UI-L 全部完成时，Quant Console 应满足：

- 视觉上是高密度研究工作台，而不是营销落地页；
- 第一屏能看到状态、表格、图表或表单，而不是口号与空卡；
- 数据、报告和任务可快速扫描、排序、筛选和安全操作；
- 实验、任务、验证、报告形成闭环；
- 主题、密度、减少动画均真实生效；
- 所有状态来自真实契约，删除有确认，SSE 可恢复；
- E2E 和 feature 测试覆盖核心研究路径；
- 无人工交易界面、无固定地址、无死控件、无临时审查资产。

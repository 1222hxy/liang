# 12 · Quant Console 前端设计报告（React 重写版）

> 快照时间 2026-07-12；初始重构基线为 `c5bc653`，整改进度以 `docs/ctx/13-quant-console-workbench-remediation-plan.md` 为准。
> 定位：**纯研究控制台**——策略/数据/实验/报告，无手动交易界面（测试显式断言无买/卖按钮）。

## 一、总体架构

- **栈**：React 19 + TS + Vite 8 + Tailwind v4（`@theme inline` tokens）、shadcn/radix、TanStack Query v5、react-router v7（**hash 路由**）、react-hook-form + zod v4、recharts v3（统计图）+ lightweight-charts v5（K 线）、sonner、lucide。
- **外壳**（`components/layout/app-shell.tsx`）：固定左侧栏（w-64，移动端 Sheet 抽屉）+ 置顶 topbar（标题/描述来自 `app/navigation.ts`）+ 主题切换。8 个导航项；侧栏含"当前空间 策略研究 / Demo"卡与"实盘默认关闭"页脚提示。内容区 max-w 104rem。
- **主题双层**：next-themes（亮/暗/系统）+ 自定义 `ThemePreferences`（`app/theme-preferences.tsx`：5 色板 financial/graphite/ocean/violet/amber × 圆角 precise/balanced/soft × 密度 comfortable/compact × 减动效，以 `data-*` 属性 + OKLCH 变量落地，localStorage 持久化，`index.html` 内联脚本防 FOUC 并按色板同步 `theme-color`）。字体 Geist Variable + PingFang SC/微软雅黑回退，mono 用 Cascadia/Consolas。
- **API 层**（`lib/api/`）：`apiRequest` 统一错误码（ABORTED/HTTP_ERROR/INVALID_RESPONSE/NETWORK_ERROR）、仅允许相对 URL（可选 `VITE_API_BASE_URL` 前缀）、每个端点带 zod schema 校验（`.catchall(unknown)` 宽松解析，后端加字段不崩）、`queryKeys` 统一键、轮询节奏（health 30s / 任务列表 5s / 任务状态 2s / L1 collector 10s）。SSE 为手写 fetch 流解析器（非 EventSource），**无自动重连**。
- **端点核对**：前端引用的全部端点在 `liang/api.py` 均存在，无幻影端点。后端存在但 UI 未暴露：`/api/backtests/reports|report|run-tiny-maker|analysis/run-hft`、全部现货/合约行情与下单端点、`/ws`——与"只做研究、不做手动交易"的定位一致。

## 二、路由表（`app/router.tsx`，全部 lazy 加载，`*`→404）

| 路径 | 页面 | 一句话定位 |
|---|---|---|
| `/overview` | overview-page | 系统健康 + 研究进度仪表盘 |
| `/strategies` | strategies-page | 策略目录浏览/详情/跳建实验 |
| `/experiments/new` | experiment-page | 4 步实验向导（建回测任务） |
| `/experiments/:taskId` | experiment-task-page | 任务实时监控（SSE 事件流） |
| `/data` | data-page | 数据清单/CSV 导入/L1 采集 |
| `/tasks` | tasks-page | 任务生命周期列表 |
| `/reports` | reports-page | 报告列表 + 导出/删除 |
| `/reports/detail?path=` | report-detail-page | 报告详情（5 tab） |
| `/themes` | theme-center-page | 外观偏好中心 |
| `/settings` | settings-page | 偏好摘要 + 服务连接 + 安全门 |

## 三、逐页设计报告

### 1. /overview 量化总览
- **布局**：PageHeader（检查数据/新建实验两个动作）→ 4 指标卡（策略能力/可用数据集/运行中任务/研究报告）→ 双栏：最近 5 条研究结果列表（逐条链接到报告详情）+ 系统姿态卡（量化服务/L1 Collector/实盘安全门徽章）与"自动化优先"信息卡。
- **数据**：6 个查询 hook 并发（health/strategies/runs/datasets/backtests/l1-collector），无变更操作、无 SSE。
- **状态**：骨架屏、虚线空态、聚合错误 Alert；collector 出错显示"未连接"徽章。
- **缺口**："实盘安全门 默认关闭"徽章为**硬编码**，未从 `health.mode` 派生。

### 2. /strategies 策略中心
- **布局**：3 统计卡（可用策略/运行时策略/参数方案）+ 搜索框 + 市场筛选 Select（all/spot/futures/runtime）+ 3 列卡片网格；每卡详情 Dialog（市场/接口徽章、id/参数集事实、参数 `<dl>` 网格）+ "创建实验"带 `?strategy=<id>` 跳转。
- **数据**：**唯一绕开 TanStack Query 的页面**——自带可注入 loader（`features/strategies/api.ts` → GET `/api/backtests/strategies`）+ useState/reloadKey，并本地复制了 `StrategyDefinition` 类型（多加了可选 `parameters` 字段）。
- **状态**：6 卡骨架、错误 Alert 带重试、空态带清除筛选。
- **缺口**：Dialog 参数区永远显示占位文案——后端 `GET /api/backtests/strategies`（api.py:1881）只返回 id/name/description/market/interface/parameterSetId/parameterLabel，**不含 `parameters`**；"参数项"统计恒为"向导中配置"。架构上应统一回 `useStrategiesQuery`。

### 3. /experiments/new 回测实验向导
- **布局**：左步骤轨（策略→数据→执行与风险→确认，只允许回退点击）+ "自动执行边界"提示；右侧每步一张表单卡。步骤 0：实验名、preset↔script 双模式切换、策略 Select 带选中信息面板，或 scriptName + 内置 `initialize/handle_data` 模板的 Textarea；步骤 1：主标的、universe 逗号列表→去重徽章 chips、周期（1m–1d）、数据源（mock/binance-download）、起止日期；步骤 2：初始资金、杠杆（1–125）、maker/taker 费率、固定滑点、最大回撤止损；步骤 3：6 格 Review + 不可变快照提示。
- **数据**：zod `experimentSchema` + react-hook-form，分步 `form.trigger` 门控，superRefine 校验日期顺序与 script 必含 `handle_data`；`useCreateBacktestMutation` → POST `/api/backtests`（script 模式提交 `strategyId:'script-strategy'` + `interface:'script'` + `params.sourceCode`），成功跳 `/experiments/:id`。
- **缺口**：数据源缺后端已支持的 **`l1-parquet`**；执行模型硬编码（next_open/延迟 1 bar/市价）不可调；**验证套件无入口**（`useCreateValidationMutation` 已写好但无页面调用）；不能选择数据中心已上传的 CSV。

### 4. /experiments/:taskId 任务监控
- **布局**：PageHeader 上下文动作（运行中=取消任务，完成=打开报告）；状态卡（图标 + 进度条 + processedBars/totalBars 格）+ "运行原则"静态卡；全宽终端风事件流卡（`bg-code-surface`、mono、时间/类型/消息三列、ScrollArea h-80、保留末 200 条）。
- **数据**：状态 2s 轮询 + SSE 流（`streamBacktestEvents`，按 `type:timestamp:message` 去重，completed/error 触发状态刷新，AbortController 清理，离开终态自动重启订阅）；取消 mutation。
- **缺口**：SSE 断流**无重连/退避**（只 toast 一次）；metric 事件携带 equity/return/drawdown 但**没有实时权益小图**；无返回 /tasks 的链接。

### 5. /data 数据中心
- **布局**：3 摘要卡 + 3 tab——**数据清单**（搜索 + 卡片网格：名称/mono 路径/状态徽章 + 6 事实格：标的/周期/数据量/文件大小/质量分/更新时间）、**导入与准备**（CSV 上传表单 file+symbol+interval；prepare-data 表单 symbol+interval+日期范围）、**L1 采集**（watchlist 编辑卡：保存列表 + 验证主标的 + 验证结果 Alert；collector 状态卡 5 行）。
- **数据**：datasets/l1-collector 查询 + 4 个 mutation（upload-csv 客户端读 File.text() 入 JSON、prepare-data、l1-validate、watchlist PUT）。
- **缺口**：数据集无删除/详情动作；schema 已解析的分类清单（binanceKlines/csvKlines/hftDatasets/l1Datasets/rawFeeds）只展示扁平列表；L1 验证只显示聚合计数（gaps 明细未用）；CSV 上传响应的 preview/fieldMapping 被忽略。

### 6. /tasks 任务中心
- **布局**：垂直卡列表——状态图标 + mono backtestId + 状态徽章 + 消息/创建时间 + 进度条百分比 + 动作（有 reportPath 显示"报告"、运行中可取消、终态可删除）。
- **数据**：5s 轮询列表 + cancel/delete mutation，无 SSE。
- **缺口**：无筛选/分页；**不能点进 `/experiments/:taskId` 实时视图**（只有报告链接）；删除无确认弹窗（alert-dialog 组件存在未用）。

### 7. /reports 报告中心
- **布局**：3 指标卡（报告数量/正收益报告/平均收益）+ 搜索 + 全宽表（策略/标的、区间、收益、最大回撤、交易、成本 + 导出 JSON/删除/打开）+ 页脚总字节数。
- **数据**：runs 查询（GET `analysis/runs`）+ delete（DELETE `analysis/run?path=`）/export（blob 下载 `saveDownload`）。
- **缺口**："区间"列实际显示**文件修改时间**而非回测时间范围（timeRange 字段未用）；schema 里的 sharpe/winRate/reliabilityScore 未展示；文案写"比较策略绩效"但**无对比视图**；删除无确认；以文件系统 path 作 querystring 标识。

### 8. /reports/detail 报告详情
- **布局**：PageHeader（返回、成交 CSV、完整 JSON 下载）+ 5 KPI 卡（总收益/期末资金/最大回撤/胜率/成交笔数）+ 5 tab：**绩效**（recharts 权益 LineChart、回撤 AreaChart、单笔 PnL BarChart，色彩走 `--chart-*` 变量）、**价格与信号**（lazy 的 `ResearchCandlestickChart`：lightweight-charts v5 K 线 + 出入场 marker + TradingView 署名）、**成交审计**（前 200 笔表：编号/方向/入场/退出/数量/PnL/退出原因）、**稳健性验证**（`ValidationPanel` 占位：前 12 个 key 平铺瓷砖，嵌套对象显示"查看完整 JSON"，无数据时引导 Alert）、**参数快照**（`<pre>` JSON）。
- **数据**：`useAnalysisRunQuery(path)`（zod `analysisReportSchema`）；消费的 `series.equity/drawdown/pnlDistribution/price/markers`、`summary.winRate`、`validation` 均已核对存在于 `analysis.py` 输出。
- **缺口**：验证 tab 是**相对旧 Vue 前端最大的倒退**（walk-forward/蒙卡/参数热图/月度热图/PnL 直方图全部消失）——重建已由 `docs/ctx/12` 阶段 G 立项；成交表 200 条截断无分页；recharts X 轴隐藏（无时间刻度）。

### 9. /themes 主题中心
- **布局**：PageHeader（恢复默认）；左列卡：外观模式（3 按钮）、色彩方案（5 色点按钮）、界面细节（圆角三选/密度二选/减动效 Switch，全部接线生效）；右侧 sticky 实时预览卡。
- **数据**：无 API，`useTheme` + `useThemePreferences`（localStorage）。
- **评价**：完成度最高的页面，偏好全链路可用。**缺口**：预览卡为静态假数据（82.4/正常硬编码，"创建实验"按钮纯装饰）。

### 10. /settings 系统设置
- **布局**：信息 Alert（客户端不保存交易凭据）+ 双栏：界面偏好卡（主题 Select 已接 next-themes；数字格式 Select；减少动画 Switch）、服务连接卡（连接策略/服务状态徽章/运行模式/适配器，来自 health）+ 全宽安全门卡（3 静态格）。
- **缺口**：**两个死控件**——"数字格式"Select 无 onChange（`lib/format.ts` 硬编码 zh-CN）、"减少动画"Switch 未接线（能用的那个在 /themes）；health 返回的凭据布尔未展示。

## 四、横切问题清单（按修复优先级）

1. **死控件与硬编码状态**：settings 两个死控件；overview 安全门徽章硬编码。
2. **能力已接线但无入口**：验证套件（`POST /api/backtests/validate` hook 闲置）、`l1-parquet` 数据源、generate-sample。
3. **SSE 无重连**；metric 事件未可视化（实时权益图缺失）。
4. **一致性**：strategies 页绕开 Query 层 + 类型复制；reports"区间"列语义错误；删除操作一律无确认。
5. **装而未用**：cmdk/command（无命令面板）、@tanstack/react-table（表格全是普通 Table）、msw、alert-dialog/breadcrumb/checkbox/pagination/popover/radio-group；playwright 配置存在但 `e2e/` 目录不存在（0 条用例）。
6. **相对旧 Vue 前端的功能倒退**：交易界面（有意移除，符合研究定位）、验证可视化（需重建，见 `docs/ctx/12` 阶段 G）。

## 五、测试现状

- **vitest** 4 个文件：App 冒烟（stub fetch 6 端点，断言总览渲染且无买/卖按钮）、theme-preferences（色板 OKLCH 断言 + 过期 localStorage 拒绝）、api client（URL 解析/绝对 URL 拒绝/错误传播/zod INVALID_RESPONSE）、SSE 帧解析。**feature 页面零直接测试**（coverage 排除 `components/ui/**`）。
- **playwright**：配置齐（chromium + Pixel 7，baseURL 走环境变量）但无任何 spec、无 webServer 配置。

## 六、页面完成度小结

| 页面 | 完成度 | 主要短板 |
|---|---|---|
| themes | ~95% | 静态预览 |
| overview | ~85% | 硬编码徽章 |
| experiments/new | ~80% | 无验证入口/l1-parquet/执行模型不可调 |
| experiments/:id | ~75% | 无重连/无实时权益图 |
| data | ~75% | 分类清单/明细动作缺 |
| tasks | ~75% | 无实时视图入口/无确认 |
| reports | ~70% | 区间列错/无对比 |
| reports/detail | ~65% | 验证 tab 占位 |
| strategies | ~70% | 参数占位/架构不一致 |
| settings | ~60% | 两个死控件 |

**整体评价**：信息架构、主题系统、API 层（统一错误码 + zod 校验 + 查询键规范）质量高且风格统一，研究闭环的骨架完整；短板集中在"接线未闭环"（验证入口、L1 数据源、死控件、SSE 重连）与测试覆盖（页面级 0 测试、e2e 空转）。验证可视化重建与入口接通已在 `docs/ctx/12-delivery-plan-research-workbench-completion.md` 阶段 G 立项。

## 七、视觉密度诊断（明暗截图复核）

配色、字体和暗色模式基础成立；“丑”和低效率的主要原因不是颜色，而是**营销页排版进入工作台、统计卡密度失控、表格数据被卡片化**。

### 三个根因

1. **每页重复落地页 Hero**：eyebrow、32–40px 标题、宣传文案和分隔线占据首屏约 180–200px；topbar 已经提供页名和描述，正文再次重复。
2. **StatTile 尺寸与信息量失衡**：约 150–160px 高的卡片只承载标签、数字和一行说明，留白约占七成；报告详情第五张 KPI 还会独占一行。
3. **表格数据巨型卡片化**：数据中心把日度文件渲染为约 300px 高的卡片，使 11 行数据拉长到数千像素；策略卡也因嵌套占位盒和多操作焦点膨胀。

### 整改原则

- `PageHeader` 收敛为紧凑标题/动作行；无动作页可直接从有效内容开始；
- StatTile comfortable 约 88px、compact 约 72px，解释进入 tooltip；
- 文件、报告、任务等同构行数据使用 Table/TanStack Table；
- 策略卡只保留标题、徽章、短描述、参数摘要和一个主操作；
- 表单限制内容宽度，模式切换视觉级别低于主操作；
- 图表使用真实数据域和时间轴，PnL 正负遵守 success/destructive 语义；
- `data-density` 必须同时控制间距、padding、行高和控件高度。

完整分阶段施工路线见：

- `docs/ctx/13-quant-console-workbench-remediation-plan.md`：UI-A–UI-L，按 A–C / D–F / G–H / I–J / K–L 共五批提交。

页面完成度百分比只用于方向判断，不作为验收标准；最终验收以真实数据语义、首屏密度、交互闭环、自动化测试和安全边界为准。

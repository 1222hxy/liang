# 12 · Quant Console 前端设计报告（React 工作台版）

> 快照时间：2026-07-12
>
> 状态：UI-A–UI-L 已全部完成并关闭；DevTools 验收通过。
>
> 定位：纯研究控制台。覆盖策略、数据、实验、任务、验证和报告，不提供人工交易终端。

## 一、架构与边界

- **技术栈**：React 19、TypeScript、Vite 8、Tailwind v4、shadcn/radix、TanStack Query v5、TanStack Table v8、react-router v7 hash 路由、react-hook-form、Zod v4、Recharts v3、lightweight-charts v5、next-themes、Lucide。
- **应用外壳**：桌面固定侧栏、移动 Sheet、置顶 topbar、最大 104rem 工作区。正文使用紧凑 `PageHeader`，不再重复营销 Hero。
- **主题系统**：next-themes 管理亮色/暗色/系统；`ThemePreferencesProvider` 管理金融绿、石墨、海蓝、研究紫、琥珀五色板，以及圆角、comfortable/compact 和减少动画。偏好写入 localStorage。
- **密度系统**：`--page-gap`、`--section-gap`、`--card-padding`、`--stat-height`、`--table-row-height`、`--control-height` 和 `--form-max-width` 统一驱动页面、卡片、表格、控件、Tabs、Dialog、AlertDialog 与 Sheet。
- **API 层**：请求只使用相对路径或环境注入的 `VITE_API_BASE_URL`；每端点独立 Zod 校验；TanStack Query 统一查询键、缓存与轮询。
- **事件流**：fetch SSE 支持指数退避与 jitter、online/offline 感知、AbortController 清理、重放去重、重连前状态补读、事件上限和终态永久停止。
- **安全边界**：浏览器不保存凭据、不生成 Live 确认令牌，也不成为实盘安全权威。交易所能力只通过后端可替换 adapter 暴露；源码不提供默认 host、port 或 backend URL。

## 二、路由与职责

| 路径 | 职责 | 当前实现 |
|---|---|---|
| `/overview` | 系统与研究总览 | 真实 health 模式、数据/任务/报告摘要、最近结果 |
| `/strategies` | 策略目录 | Query 缓存、搜索/筛选、紧凑卡片、创建实验 |
| `/experiments/new` | 研究向导 | 标准回测、稳健性验证、preset/script、K 线/L1、成本与风险快照 |
| `/experiments/:taskId` | 任务监控 | 状态补读、可恢复 SSE、实时权益/回撤、取消与报告入口 |
| `/data` | 数据中心 | 五类 inventory、100+ 行表格、排序/筛选/详情、CSV 导入、L1 管理 |
| `/tasks` | 任务中心 | 紧凑表格、监控入口、取消、确认删除、关联报告 |
| `/reports` | 报告中心 | 真实回测区间、排序/搜索、JSON/CSV 导出、确认删除 |
| `/reports/detail?path=` | 证据工作区 | 绩效、只读价格图、成交审计、五类验证证据、参数快照 |
| `/themes` | 主题中心 | 五色板、明暗、圆角、密度、减少动画、静态样式预览 |
| `/settings` | 系统设置 | 已接线偏好、真实 health 事实、短安全边界说明 |

## 三、关键设计结果

### 工作台密度

- 页面 topbar 后直接进入数据、表格、图表或表单，不再展示 eyebrow、口号和大段宣传文案。
- `StatTile` 默认约 88px、compact 约 72px；报告 5 KPI 在宽屏单行显示。
- 数据、任务和报告等同构集合使用紧凑表格；详细元数据进入 Dialog 或下钻页。
- 策略卡只保留标题、真实徽章、短描述、参数方案元数据和一个创建实验动作。
- 常规向导宽度受 `--form-max-width` 限制，脚本编辑器按内容单独放宽。

### 研究闭环

- 实验向导提交不可变 `configSnapshot`，标准回测使用 `/api/backtests`，验证使用 `/api/backtests/validate`。
- L1 观测回放只允许 runtime/script 策略，并提交真实 dataset path、撮合模式、提交/取消延迟与可见队列倍数。
- L1 与基于 K 线的稳健性验证在前端按后端约束互斥；未获得任务端点支持的 CSV 回放选择不伪造。
- 向导使用提交锁，阻止路由切换或快速重复操作产生重复任务 POST；失败后释放锁，允许用户重试。
- 任务中心和任务详情共享同一生命周期；取消与删除分离，删除必须二次确认。

### 报告证据

- 权益曲线使用带 8% padding 的真实数据域，不从零强制起轴；时间 X 轴恢复。
- 回撤使用 destructive；PnL 正、负、零分别使用 success、destructive、muted 语义色。
- 成交审计每页 50 条，并支持方向与退出原因筛选，避免 500+ 成交同时渲染。
- validation 独立 Zod schema 允许部分结果和未知增量字段；前端只展示服务端证据，不重新计算研究结论。
- 验证工作区包括 DSR/PBO/OOS/参数高原评分卡、Walk-forward、参数敏感性、Monte Carlo 和成本敏感性。
- lightweight-charts 仅用于只读报告，设置 `attributionLogo: false`，保留文字 TradingView 署名与 `series.custom` 独立研究 pane。

### 设置与主题

- 设置页删除未实现的数字格式控件；减少动画与主题中心共享同一偏好状态。
- health 区展示 status、mode、environment、venue、adapter readiness、API Key/Secret 布尔状态和 detail，不暴露凭据值。
- 主题中心预览明确标为静态确定性样例；“创建实验”是真实路由；恢复默认同时重置自定义偏好和 next-themes 模式。
- 模式、色板、圆角与密度按钮公开 `aria-pressed`；Switch 具有关联 label。

## 四、保留的产品限制

1. 数据集没有真实删除 endpoint，因此数据清单保持只读，不创建幻影接口。
2. CSV 可以导入和预览映射，但当前回测任务契约不能按上传路径回放，因此向导不展示无效 CSV 选项。
3. 前端不暴露买入、卖出、撤单、平仓、订单簿、冻结资产或人工调杠杆界面；这是研究控制台的有意边界，不是功能缺口。
4. Live 始终由后端配置、显式确认和风控授权；前端 health 只读展示不能开启实盘。

## 五、测试与维护

- **Vitest**：21 个测试文件、47 项测试。覆盖主题偏好、API/Zod、SSE 两次断流恢复与离线等待、100+ 行数据表、向导真实 payload、任务事件上限、报告删除确认、权益域、PnL 语义色、成交分页和五类验证状态。
- **Playwright**：10 个场景在 Desktop Chrome 与 Pixel 7 两项目运行，共 20 项。覆盖主路由、无人工交易入口、主题/密度持久化、设置 health、移动溢出、数据排序过滤、实验到任务、SSE 恢复、报告删除、价格图与五类验证证据。
- **地址策略**：Playwright 只读取 `PLAYWRIGHT_BASE_URL`，缺失时明确失败；配置和测试不提供 host/port 回退值。
- **依赖审计**：`@tanstack/react-table` 已用于数据和报告表，保留；无使用方的 `cmdk` 与 `msw` 已删除。
- **组件审计**：删除零引用的 breadcrumb、checkbox、command、input-group、pagination、popover、radio-group；移动导航使用的 Sheet 保留。
- **门禁**：`typecheck`、`lint`、Vitest、Playwright、生产 build 和 `git diff --check`。Playwright 公共 fixture 持续断言无 console error/warn、失败 HTTP 或异常网络失败，并覆盖主题、密度和移动溢出。

## 六、完成判断

UI-A–UI-L 已完成：前端从营销页式排版收敛为高密度量化研究工作台，实验、任务、验证和报告形成闭环，主题与密度真实生效，关键失败路径有自动化护栏。实施记录见 `docs/ctx/13-quant-console-workbench-remediation-plan.md`。

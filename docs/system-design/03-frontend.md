# 03 · 前端架构（Frontend）

> `frontend/` 的权威参考。当前主前端于 2026-07-12 从零重构为 **React 19 + TypeScript + Vite 8 + Tailwind CSS 4 + shadcn/ui**。
> 被替换的 Vue 前端冻结在 `archive/frontend-vue-legacy-20260712/frontend/`，不参与当前构建、运行或后续开发。

---

## 1. 产品定位与硬边界【约束】

主前端是自动化量化研究与运行工作台，核心链路为：

```text
数据 → 策略 → 回测实验 → 验证 → 自动任务 → 风险监控 → 报告与审计
```

它不是交易所式人工盯盘终端。活跃前端不得加入：

- 现货或合约人工交易页面；
- 订单簿、逐笔成交、手工买入/卖出/撤单、调杠杆或平仓控件；
- 交易所式账户资产、冻结/锁定/保留资产面板；
- 对 `/api/market/*`、`/ws/market`、`/api/orders/*`、`/api/futures/*`、`/ws/futures`、`/api/account/*`、`/api/fund-pool` 的调用。

回测成交仅作为只读审计数据展示。实盘默认关闭；前端不能绕过后端的 exchange-adapter、显式 live 确认和安全门。

---

## 2. 技术栈与脚本【现状】

| 领域 | 实现 |
|---|---|
| UI | React 19、TypeScript、Tailwind CSS 4、shadcn/ui、Radix UI、Lucide React |
| 路由 | React Router，Hash Router，页面级 lazy loading |
| 服务端状态 | TanStack Query |
| 表格与表单 | TanStack Table、React Hook Form、Zod |
| 图表 | Recharts；TradingView Lightweight Charts 仅用于报告价格/信号图 |
| 主题 | next-themes + 自定义 `ThemePreferencesProvider` |
| 测试 | Vitest、Testing Library、Playwright 配置 |
| 字体 | Geist Variable |

常用命令：

```powershell
Set-Location frontend
npm install
npm run dev
npm run typecheck
npm run lint
npm run test
npm run build
```

`npm run build` 先执行 `tsc -b`，再生成 Vite 生产产物。

---

## 3. 工程结构【现状】

```text
frontend/
├─ index.html
├─ package.json
├─ components.json
├─ vite.config.ts
├─ vitest.config.ts
├─ playwright.config.ts
├─ public/
│  └─ favicon.svg
└─ src/
   ├─ main.tsx
   ├─ App.tsx
   ├─ index.css
   ├─ app/
   │  ├─ providers.tsx
   │  ├─ router.tsx
   │  ├─ navigation.ts
   │  └─ theme-preferences.tsx
   ├─ components/
   │  ├─ ui/                 # shadcn/Radix 基础组件
   │  ├─ layout/             # 应用壳、侧栏、页头、主题切换
   │  └─ charts/             # 研究报告图表
   ├─ features/              # 按页面/业务能力组织
   ├─ lib/api/               # 请求、端点、Query hooks、SSE
   ├─ schemas/               # Zod 响应与事件校验
   ├─ types/                 # 前端领域类型
   └─ test/                  # Vitest 公共设置
```

业务能力放在 `features/`，通用视觉组件放在 `components/`，传输逻辑统一放在 `lib/api/`；页面不得自行拼装绝对后端地址。

---

## 4. Host、Port 与 API 地址【约束】

`vite.config.ts` 不提供 host 或 port 默认值：

- `LIANG_FRONTEND_HOST`：存在时才传给 Vite；
- `LIANG_FRONTEND_PORT`：存在且为正整数时才传给 Vite，并启用 `strictPort`；
- `LIANG_BACKEND_URL`：存在时用于开发期 `/api` 代理；
- 变量缺失时，对应 Vite 配置项直接省略。

浏览器请求规则：

- 默认 API base 是同源相对路径 `/api`；
- 部署需要跨源 base 时，由构建环境提供 `VITE_API_BASE_URL`；
- `src/lib/api/client.ts` 只接受站内 endpoint，不允许调用方传入任意绝对 URL；
- 活跃源码不得写死 `localhost`、IP 或数值端口。

Playwright 同样不写死地址，E2E 目标由 `PLAYWRIGHT_BASE_URL` 提供。

---

## 5. 应用壳与路由【现状】

`src/app/providers.tsx` 组合：

- `ThemeProvider`：亮色、暗色、跟随系统；
- `ThemePreferencesProvider`：配色、圆角、密度、减少动画；
- `QueryClientProvider`：请求缓存与重试策略；
- Tooltip 与全局 toast。

`src/components/layout/app-shell.tsx` 提供桌面侧栏、移动 Sheet 导航、粘性顶栏、安全提示和路由滚动复位。

| 路由 | 页面职责 |
|---|---|
| `/overview` | 系统健康、量化流程、运行状态总览 |
| `/strategies` | 策略目录与能力元数据 |
| `/strategies/:strategyId` | 本地策略详情、Quick Test Playground 与历史进步记录 |
| `/experiments/new` | 多步骤回测实验配置 |
| `/experiments/:taskId` | 任务状态、指标图、SSE 事件与完整事件 payload |
| `/data` | 数据集库存、CSV 导入、数据准备、L1 采集状态/校验 |
| `/tasks` | 自动任务列表、刷新、取消、删除 |
| `/reports` | 报告检索、导出与删除 |
| `/reports/detail?path=...` | 完整摘要、绩效/风险图、价格信号、成交与执行审计、验证和原始报告 |
| `/risk` | 最新风险状态、预算、决定和风险报告档案 |
| `/risk/reports/detail?path=...` | 风险策略、规则结果、快照、预占、账本与完整原始证据 |
| `/settings` | 环境、安全门与配置状态 |
| `/themes` | 完整主题中心 |

未知路由进入 404 页面。路由页面均使用动态导入，报告详情和 Lightweight Charts 单独拆包。

---

## 6. API 与 SSE【现状】

`src/lib/api/` 分层：

| 文件 | 职责 |
|---|---|
| `client.ts` | same-origin 请求、base URL 处理、错误与下载 |
| `sse.ts` | `event:` / `data:` 帧解析、JSON/文本事件、AbortController |
| `endpoints.ts` | `healthApi`、`backtestsApi`、`analysisApi`、`riskApi`、`l1Api` |
| `queries.ts` | TanStack Query keys、queries 与 mutations |
| `index.ts` | 对 feature 层的公共出口 |

所有结构化响应和回测事件先经过 `src/schemas/` 的 Zod 校验。feature 层优先消费 query/mutation hooks，而不是直接调用 `fetch`。

L1 的 `/api/market-data/l1/*` 是量化数据采集与质量校验接口，不是人工市场交易接口。

---

## 7. 报告图表与 TradingView【现状】

- KPI、权益对比、回撤、PnL、月度收益、敞口/杠杆和风险证据图使用 Recharts；
- 价格与信号使用 `lightweight-charts`，只读且仅出现在报告详情；
- `ChartFrame` 统一标题、图例、坐标轴、tooltip、空态和图表/数据表切换；
- 图表背景、网格、边框和文字从当前 CSS 主题令牌读取；
- 涨跌、警告仍使用稳定的语义色；主报告曲线跟随当前 palette；
- Lightweight Charts 配置 `attributionLogo: false`，不显示内置图形 logo；图下保留最小文本链接 `Charts by TradingView`。

已知报告字段使用指标组、图表和可搜索审计表结构化展示；每条记录可下钻全部字段，完整报告同时进入可搜索树形/JSON 检查器。未知增量字段由 Zod `catchall` 保留并通过原始检查器访问，不因前端尚未提供专用组件而静默丢失。凭据名称匹配 API key、secret、token 或 password 时只显示脱敏值。

不得把报告图表扩展为人工下单、画线交易或实时交易终端。

---

## 8. 视觉系统与主题中心【现状】

视觉方向是 OpenAI 官网风格的工作台：暖/中性表面、石墨文字、充分留白、细边框、克制圆角与阴影。默认方案为金融绿，同时支持：

- 金融绿 `financial`
- 石墨 `graphite`
- 海蓝 `ocean`
- 研究紫 `violet`
- 琥珀 `amber`

每套 palette 都完整覆盖页面背景、前景、卡片、弹层、secondary、muted、accent、边框、输入框、侧栏、代码/事件面板和主图表色，并提供亮色/暗色组合。盈利、亏损、警告、信息等语义色不随品牌 palette 改变含义。

主题偏好存储键：

```text
liang.theme.preferences
```

存储值包含 `palette`、`radius`、`density`、`reduceMotion`。`index.html` 在 React 挂载前校验并预载这些值，降低闪烁；运行时还会同步 `<meta name="theme-color">`。

---

## 9. 安全与验收【验收】

前端封版或合并前至少执行：

```powershell
Set-Location frontend
npm run typecheck
npm run lint
npm run test
npm run build
```

并检查：

1. `frontend/src` 下没有 `.vue`；
2. 没有人工交易、订单簿、仓位或账户资产页面模块；
3. 没有本章 §1 所列禁用接口；
4. 没有写死 host、IP、localhost 或 port；
5. 金融绿、石墨、海蓝、研究紫、琥珀在亮/暗模式下都会改变主要 surface；
6. 页面在桌面和移动宽度下无横向溢出；
7. 报告价格/信号图无内置 TradingView 图形 logo，并保留文本署名；
8. 不显示真实密钥，不从浏览器绕过服务端 live 安全门。

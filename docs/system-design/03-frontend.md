# 03 · 前端架构（Frontend）

> `frontend/` 的权威参考。技术栈：**Vue 3 (`<script setup>`) + Vite + Tailwind 3 + lightweight-charts + @lucide/vue**。
> 状态管理：**无 Pinia/Vuex**，全用组合式 `ref/reactive/computed`（单页、状态在 `App.vue` 与
> `BacktestWorkbench.vue` 内聚）。

---

## 1. 工程结构与工具链【现状】

```text
frontend/
├─ package.json          # name=liang-workbench, type=module
├─ vite.config.js        # vue 插件 + dev server + /api /ws 代理
├─ tailwind.config.js postcss.config.js
├─ BinanceNova-*.woff2   # 品牌字体（Regular/Medium）
└─ src/
   ├─ main.js            # createApp(App).mount('#app')
   ├─ App.vue            # 主壳（2781 行）：dashboard/market/orders/settings 视图 + 行情/下单逻辑
   ├─ api.js             # HTTP 客户端（多 base-url 回退 + SSE）
   ├─ style.css          # Tailwind 指令 + 自定义类（.panel .btn .field .market-* 等）
   └─ components/backtest/  # 回测工作台组件族（见 §5）
```

### 脚本【现状】
- `npm run dev` → `vite --host 127.0.0.1`
- `npm run build` → `vite build`（产物 `dist/`，git 忽略）
- `npm run preview` → `vite preview`

### Vite dev server【现状 · 关键】
`vite.config.js`：
- `host = LIANG_FRONTEND_HOST || 127.0.0.1`
- `port = LIANG_FRONTEND_PORT || 7586`，`strictPort: true`
- **代理**：`/api` 与 `/ws`（`ws:true`）→ `LIANG_BACKEND_URL || http://127.0.0.1:8000`

> 这些 `LIANG_*` 变量正是 Go 管理器注入的（[04-orchestration](./04-orchestration.md#环境注入)）。
> 手动 `npm run dev` 时它们缺省，走默认值。**dev 端口默认 7586，与 `config.toml` 的 7584 不一致**，
> 见 [00-overview 端口表](./00-overview.md#3-进程拓扑与端口)。

---

## 2. API 客户端 `src/api.js`【现状 · 权威】

导出函数：`apiGet, apiPost, apiPut, apiDelete, apiDownload, apiStreamEvents`。

### base-url 回退逻辑（`api.js:123` `requestCandidates`）
候选顺序：`[VITE_API_BASE_URL, '', 'http://127.0.0.1:8000', 'http://localhost:8000']`（去空去重）。
- `''` = 当前 origin（走 Vite 代理或同源部署）。
- `shouldTryFallback`（`api.js:135`）：仅当响应 `404/502/503/504` 且还有候选时才试下一个 base。
- 网络异常也会滚到下一个候选。

> **含义**：前端在 Vite dev（同源代理）、静态部署（同源）、以及裸开后端（跨域到 8000）三种场景都能工作。
> 加新接口**不用改** `api.js`，直接 `apiGet('/api/...')` 即可。

### SSE（`api.js:49` `apiStreamEvents`）
`fetch` + `ReadableStream` 手动解析 `event:`/`data:` 分块（`parseSseChunk` `api.js:112`），回调 `onEvent({type,data})`。
用于回测任务流 `GET /api/backtests/{id}/stream`。

### 下载（`api.js:32` `apiDownload`）
拉 blob → 造 `<a download>` 触发浏览器下载；文件名取参数或 `Content-Disposition`。用于报告导出。

### 错误约定（`api.js:141` `readResponse`）
非 2xx → `throw new Error(payload.detail || 'HTTP <status>')`。**后端错误文本在 `detail`**，与 `_http_error` 对齐。

---

## 3. `App.vue` 主壳【现状】

`<script setup>`，无子路由，用 `activeView` 切换视图。

### 视图（`navItems` `App.vue:70`）
`dashboard`(总览) / `market`(行情) / `backtests`(回测) / `orders`(Demo 订单) / `settings`(设置)。
- 初始视图可由 URL `?view=` 或 `#hash` 指定（`initialActiveView` `App.vue:172`）。
- `?symbol=&interval=&chartMode=&orderTab=` 也可深链（`applyInitialViewFromUrl` `App.vue:1678`）。
- `backtests` 视图渲染 `<BacktestWorkbench>`（`App.vue:37` 导入）。

### 顶层状态（`App.vue:79-218`）
`ref/reactive` 分组：`loading`(各区加载态)、行情(`symbol,marketCandles,orderBook,recentTrades,marketTicker24,marketSymbolInfo`)、
账户(`balances,openOrders,orderHistory,tradeHistory,fundPool`)、下单票(`buyTicket,sellTicket,orderForm`)、图表句柄(`chart,candleSeries,...`)。

### 行情数据流（无凭证）
- 快照：`loadMarketKlines/DepthSnapshot/RecentTrades/Ticker24/SymbolInfo/Symbols`（`App.vue:609+`）。
- 实时：`connectMarketStream(kind)`（`App.vue:871`）连 `ws(s)://<host>/ws/market?...`，
  消息类型 `status/error/depth/kline/trade` 分别更新盘口/K线/成交；
  断线指数退避重连（`scheduleReconnect` `App.vue:954`，上限 10s）。
- `buildMarketStreamParams`（`App.vue:1001`）：`book` 流订阅 depth+trades，`kline` 流订阅 kline，二流分离。

### 下单（需凭证）
- `evaluateTicket(side)`（`App.vue:1395`）：本地做**下单前校验**（价格/数量/最小量/最小名义额/余额/confirm），
  产出 `{ok,reason,payload}`，用交易规则 `priceTickSize/quantityStepSize/minOrderNotional`（来自 `symbol-info`）。
- 提交：`placeQuickDemoOrder`（`App.vue:1375`）/ `testOrder` / `placeDemoOrder` / `cancelAllOpenOrders` → `apiPost`。
- **缺凭证降级**：`credentialsReady`(false) 时 `loadOrderWorkbench`（`App.vue:1279`）不发账户请求，直接提示。

### 图表【现状】
`lightweight-charts` v5：`createChart` + `CandlestickSeries/LineSeries(MA7/25/99)/HistogramSeries(成交量)`（`initChart` `App.vue:734`）。
`ResizeObserver` + `requestAnimationFrame` 做尺寸同步。深度图是手绘 SVG（`depthChart` computed `App.vue:439`）。

---

## 4. 回测工作台 `BacktestWorkbench.vue`【现状】

`backtests` 视图的根组件，自持状态并编排全部回测 API：

| 动作 | 调用 | 后端 |
|---|---|---|
| 加载运行列表 | `apiGet` | `/api/backtests/analysis/runs` |
| 加载数据集 | `apiGet` | `/api/backtests/analysis/datasets` |
| 打开某报告 | `apiGet` | `/api/backtests/analysis/run?path=` |
| 生成样本 | `apiPost` | `/api/backtests/analysis/generate-sample` |
| 跑任务(向导) | `apiPost` + `apiStreamEvents` + `apiGet` | `POST /api/backtests` → `/{id}/stream` → `/{id}/result` |
| 准备数据 | `apiPost` | `/api/backtests/analysis/prepare-data` |
| 导入 CSV | `apiPost` | `/api/backtests/analysis/upload-csv` |
| HFT 回放 | `apiPost` | `/api/backtests/analysis/run-hft` |
| 导出 JSON/CSV | `apiDownload` | `/api/backtests/analysis/export?...&format=` |
| 删除 | `apiDelete` | `/api/backtests/analysis/run?path=` |

（调用点见 `BacktestWorkbench.vue:141-389`。）

---

## 5. 回测组件族【现状】

`frontend/src/components/backtest/`，一句话职责：

| 组件 | 职责 |
|---|---|
| `BacktestWorkbench.vue` | 根：页面组合 + 选中报告状态 + 全部 API 编排 |
| `BacktestControlBar.vue` | 控制栏：symbol/interval/策略/日期范围/准备数据/生成/刷新/导出 |
| `BacktestDatasetPanel.vue` | 本地数据集清单（hft/raw/binance/csv） |
| `BacktestWizard.vue` | 新建回测向导（组装 `configSnapshot` 提交 `POST /api/backtests`） |
| `BacktestRunnerPanel.vue` | 运行控制 / 任务进度（消费 SSE 事件） |
| `BacktestRunList.vue` / `BacktestHistoryPanel.vue` | 历史运行选择器与摘要 |
| `BacktestKpiGrid.vue` | summary KPI 卡片网格 |
| `BacktestReportTabs.vue` | 报告分区标签容器 |
| `BacktestTimeSeriesChart.vue` | 通用 lightweight-charts 包装：价格/权益/回撤 |
| `BacktestEquityComparisonChart.vue` | 策略 vs 基准权益对比 |
| `BacktestMonthlyHeatmap.vue` | 月度收益热力图（`series.monthlyReturns`） |
| `BacktestPnlHistogram.vue` | 逐笔 PnL 分布直方图（SVG + hover） |
| `BacktestTradeTable.vue` | 交易账本：排序/筛选/分页/行展开 |
| `backtestDisplay.js` | 展示层纯函数（格式化/派生），非组件 |

> 组件通过 props 消费 `BacktestAnalysisReport` 的对应切片（如 `KpiGrid←summary`、
> `TradeTable←trades`、`TimeSeriesChart←series.*`）。**改 schema 字段名 → 对应组件同步。**

---

## 6. 样式与品牌【现状】

- Tailwind 3（`tailwind.config.js`）+ `postcss` + `autoprefixer`；自定义工具类在 `src/style.css`。
- 字体：`BinanceNova-Regular/Medium.woff2`（Binance 风格）。图表字体也设成 `BinanceNova`（`App.vue:742`）。
- 配色走 Binance 视觉：涨 `#0ecb81`/`#2ebd85`，跌 `#f6465d`，主题金 `#f0b90b`。
- 文案**中文**（导航「总览/行情/回测/Demo 订单/设置」、下单票、提示均中文）。

---

## 7. 前端改动验收【验收】

1. `npm run dev` 起得来，控制台无报错。
2. 涉及行情：`market` 视图 K 线/盘口/成交实时刷新，右上角状态显示 `live`。
3. 涉及下单：勾选「Demo 确认」后按钮才可点；缺凭证时给出中文降级提示。
4. 涉及回测：`backtests` 视图能加载运行列表、打开报告、KPI/图表/账本正常渲染。
5. **不要**在前端直连 Binance——一切经本地 `/api`、`/ws`。

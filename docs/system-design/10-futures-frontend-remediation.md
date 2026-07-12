# 10 · 合约前端整改计划（Futures Frontend Remediation）

> **历史交付记录（旧 Vue 前端）**：本文开头的“待实施”及后续完成标记只描述
> 归档前的人工合约交易页。该前端已被 React Quant Console 替代，当前产品不提供
> 人工交易终端。见 [03-frontend.md](./03-frontend.md) 和
> [12-quant-console-frontend.md](./12-quant-console-frontend.md)。

> 状态：路线图 / 待实施。合约优先。
> 前置：本文是对 `09-gap-analysis.md`、`09-futures-frontend-design.md`、`09-futures-contract-ui.md`、`09-futures-trading-page-analysis.md` 的**收敛与落地**——把"逆向出来的规格"翻译成"照着做的施工单"。
> 编制日期：2026-07-09。

## 背景 / 为什么做这件事

`09-gap-analysis.md`（2026-07-08）当时给合约打了 35 分，说它"单列堆叠、无暗色主题"。但那之后合约已经重写成币安式三栏 `FuturesWorkbench`（12 个子组件），**结构不再是问题**。

真正的问题是：**合约页"金玉其外"——看着做完了，但大量交互接的是空气**。这才是体感"糟糕"的根因：代码读起来还行，一上手点什么都没反应或直接报错。核心破绽见下。

## 一、现状诊断：看着能用、实际不能用的交互

| 表面能用 | 实际行为 | 位置 |
|---|---|---|
| 条件委托 tab | **提交必 422**：后端 `FuturesOrderRequest.type` 只认 `MARKET/LIMIT`，`STOP` 被拒 | `api.py:137`；`FuturesWorkbench.vue:246` |
| 下单区 止盈/止损 输入框 | **纯装饰**：`evaluateOrder` 不读 `tpPrice/slPrice`，什么都不发 | `FuturesWorkbench.vue:238`、`FuturesOrderForm.vue` |
| 仓位「止盈止损」弹窗 | **不调 API**：确认后只 `notice = 'TP/SL 已设置'` | `FuturesWorkbench.vue:560` |
| 当前委托单行「撤单」 | **点了没反应**：事件未绑定，且无单笔撤单接口（仅 `cancel-all`） | `FuturesOrderTable.vue` → Workbench 未绑 |
| 盘口点价格自动填单 | **没接**：`price-click` 无人监听 | `OrderBookWidget.vue` → Workbench 未绑 |
| BBO / 滑点容差 复选框 | **死勾选框**：无 v-model、无 handler | `FuturesOrderForm.vue:138,203` |
| 数量滑块 | **`v-if="false"`** 且标签内含畸形注释 | `FuturesOrderForm.vue:159` |
| 下单区 强平价格 | **写死 `-- USDT`** | `FuturesOrderForm.vue:211,329` |
| 历史委托 tab | 有现成后端接口 `orders/history` 但**前端从不调用** | Workbench `orderHistory` 恒为 `[]` |
| 历史成交 / 资金流水 / 资产 tab | `— 待接入` 占位 | `FuturesBottomPanel.vue:83` |
| InfoTab：杠杆阶梯 / 资金费率历史 / 指数信息 | `待接入` 占位 | `FuturesInfoTab.vue` |

## 二、后端接口可用性（决定纯前端 vs 全栈）

| 功能 | 状态 | 落地方式 |
|---|---|---|
| 历史委托 历史 | ✅ 已有 `GET /api/futures/orders/history`（`api.py:1065`） | **仅前端接线** |
| 资产列表 | ✅ 已有：`/api/futures/account` 返回 `.assets[]`（`api.py:1386`） | **仅前端渲染** |
| 历史成交 | ❌ 缺 | 新增 `GET /api/futures/trades/history` → `account_trade_list` |
| 资金流水 | ❌ 缺 | 新增 `GET /api/futures/income` → `get_income_history` |
| 杠杆保证金阶梯 | ❌ 缺 | 新增 `GET /api/futures/leverage-brackets` → `notional_and_leverage_brackets`（签名） |
| 资金费率历史 | ❌ 缺 | `futures_gateway.py` 加 `funding_rate`（仿 `premium_index`）+ `GET /api/futures/funding-rate-history` |
| 指数成分 | ❌ 缺（价值最低） | 新增 gateway 方法 + 路由 `/fapi/v1/constituents`（公共） |
| 条件单 / TP-SL 下单 | ❌ 缺 | 扩 `FuturesOrderRequest.type` + 加 `stopPrice/closePosition/workingType`，`new_order(...)` 透传（`api.py:1094`） |
| 单笔撤单 | ❌ 缺 | 新增 `POST /api/futures/orders/cancel` → `cancel_order(symbol, orderId)` |
| 仓位新字段 | ❌ 缺 | `normalize_futures_position`（`api.py:1401`）补 `breakEvenPrice / marginRatio / estimatedFundingFee` |

## 三、逐组件差距（摘要）

- **`FuturesOrderForm.vue`（最大保真缺口）**：双侧同时下单（与币安"单侧切换"结构不同，可保留但偏离像素规格）；缺单位(S)chip；BBO/滑点/滑块非功能；条件单缺"委托价类型下拉 + 最新参考价"；强平价未算；TP/SL 不提交。
- **`FuturesBottomPanel.vue` + 表**：6 tab 只做了 2；`FuturesPositionTable` 9 列（缺 损益两平价 / 保证金率 / 预估资金费用 三数据列 + 止盈止损状态列）；当前委托缺单笔撤单接线。
- **`FuturesInfoTab.vue`**：交易参数部分行缺（PERCENT_PRICE / 清算费等，多可由 exchangeInfo 推）；三子页待接入。
- **`shared/OrderBookWidget.vue`**：行高 22（应 20px）；只 10 行未虚拟滚动；depth-fill/价格有过渡动画（规格要求无）；第三列是逐行成交额（应为累计合计）；点价未接。
- **`FuturesTickerBar.vue`**：缺 24h 涨跌额、指数价、成交量/额（有涨跌幅）。
- **`FuturesAccountPanel` / `FuturesLeverageModal` / `FuturesRecentTrades` / `FuturesSymbolBar`**：基本达标，细节差异小。
- **`FuturesWorkbench.vue`**：静态三栏 grid（比 react-grid-layout 更简洁，保留）；缺 历史委托加载、点价接线、单笔撤单接线、TP/SL 提交、悬浮交易条、响应式收拢。

## 四、实施路线（7 阶段，合约优先，按价值排序）

> **进度（2026-07-09）**：阶段 1–7 已完成并通过 `pytest` + `npm run build`。阶段 5=盘口累计合计列(prop `cumulative` 门控,不影响现货)+20px行+更多行;阶段 6=`FuturesFloatingTradeBar`(移动端吸底,复用 submitOrder + eval 门控);阶段 7=1100/1024px 断点单列堆叠。真·虚拟滚动(行数少无需)留后。
>
> **架构补充（用户 2026-07-09 中途指示）**：这些端点不只喂前端,还要做成策略内部调用上下文的接口。为此新增 `liang/futures_adapter.py` 的 **`FuturesExchangeAdapter`**（环境参数化 demo/live 的"取+归一"边界）。本轮采**增量归口**：阶段 3/4 新读端点 + place/cancel 走适配器;旧只读路由(account/positions/open-orders)暂内联,后续迁。live 版 `RuntimeContext`(让策略在 demo 真读 `ctx.*`)留待下轮——本轮只做"适配器就绪"。适配器返回的归一化 dict 即将来 view 的单一真源。

### 阶段 1 · 真·下单闭环（最高价值）✅
让每种下单方式真能提交、计算行是真的。
- 后端 `liang/api.py`：
  - `FuturesOrderRequest.type` 增 `STOP/STOP_MARKET/TAKE_PROFIT/TAKE_PROFIT_MARKET`；增 `stop_price(alias stopPrice)`、`close_position(alias closePosition)`、`working_type`、`price_protect`；`new_order(...)` 透传。
  - 新增单笔撤单 `POST /api/futures/orders/cancel`。
  - TP/SL 下单路径（入场后补两笔 reduce-only 的 `TAKE_PROFIT_MARKET`/`STOP_MARKET` `closePosition=true`，或独立 `POST /api/futures/orders/tpsl`）。
- 前端 `FuturesWorkbench.vue`：修 `evaluateOrder`（条件单 `stopPrice`/type 正确、启用时带 TP/SL）；`FuturesPositionTpslModal @confirm` → 真 `apiPost`（替换 :560 的仅提示）；绑 `@cancel-order`；绑 `OrderBookWidget @price-click` → 填单价；算强平价填计算行。
- 前端 `FuturesOrderForm.vue`：接 BBO / 滑点 / 数量滑块（删 `v-if="false"` 与畸形注释）；条件单加委托价类型下拉 + 最新参考价。

### 阶段 2 · 仓位表 12+4 列 ✅
- 后端：`normalize_futures_position` 补 `breakEvenPrice / marginRatio`（`normalize_futures_order` 补 `closePosition / workingType` 供 TP/SL 状态列识别）。`estimatedFundingFee` 仓位接口无资金费率,改前端用 mark-price 流的 `fundingRate` 现算(`-(数量×标记价×费率)`),不加恒 null 的后端字段。
- `FuturesPositionTable.vue`：扩到 12 数据列 + 操作组 + 止盈止损状态列，保持 sticky 表头。

### 阶段 3 · 底部 4 个 tab ✅
- 历史委托：接现有 `orders/history` → 新 `FuturesOrderHistoryTable.vue`。
- 资产：渲染 `account.assets` → 新 `FuturesAssetsTable.vue`（无需后端）。
- 历史成交：后端 `trades/history` + `FuturesTradeHistoryTable.vue`。
- 资金流水：后端 `income` + `FuturesIncomeTable.vue`。
- 替换 `FuturesBottomPanel.vue` 的 `— 待接入` 分支。

### 阶段 4 · InfoTab 三子页 ✅
- 后端：`leverage-brackets`；`funding_rate` + `funding-rate-history`；（可选）constituents。
- `FuturesInfoTab.vue`：三占位换真表；交易参数补 exchangeInfo 行。

### 阶段 5 · 盘口虚拟滚动
- `shared/OrderBookWidget.vue`：精确 20px 行、虚拟滚动、去 depth-fill/价格过渡、累计合计列、提高合约 `maxVisibleRows`。**用 prop 门控，勿影响现货用法。**

### 阶段 6 · 悬浮快捷交易条
- 新 `FuturesFloatingTradeBar.vue`（`position:fixed;bottom:0`），复用 `submitOrder`，挂进 Workbench。

### 阶段 7 · 响应式
- `FuturesWorkbench.vue`：md/lg 断点、单列堆叠、移动端下单区吸底（§8）。

## 五、不做清单（文档里有但建议跳过）

- **react-grid-layout 可拖拽/缩放面板**：静态 CSS grid 已够，拖拽高成本低价值。
- **自建 5 层 Canvas K 线**：已用 lightweight-charts（`shared/KlineChart.vue`），文档自己也建议复用。
- **device-info 指纹 / fvideo-token / csrftoken 鉴权**：币安反爬栈，Demo SDK 鉴权已可用。
- **`futures-layout=pro` 布局持久化 cookie**：仅拖拽面板时才需要。
- **指数成分 tab**：真实但价值最低，可延后/可选。
- **账户面板 资金划转/购买/充值**：Demo 无对应后端，保持视觉占位。

## 六、验证方式

- 后端：`.\.venv\Scripts\python.exe -m pytest`；新增路由补 `tests/test_api.py` 用例。
- 端到端：启后端 + 前端（见 CLAUDE.md 命令），合约页逐项手测——条件单能提交、TP/SL 真下单、单笔撤单生效、点盘口填单价、强平价有数、底部 4 tab 有数据、InfoTab 三子页有表。
- 遵守硬约束：只连 Demo/公共端点；下单二次确认 `confirm=true`。

## 七、后续（现货 / 共享，本文未展开）

现货同样"结构问题"——整块交易 UI 硬塞在 `App.vue`（2935 行），重造盘口/WS/格式化，`components/market/` 是无人引用的死代码。共享层缺 `useMarketStream/useOrderBook/格式化` composable。这部分待合约阶段推进后另开文档，详见 `09-gap-analysis.md` 现货 / 架构章节与 `09-spot-trading-page-analysis.md`。

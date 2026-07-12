# Binance Demo 合约交易页逆向分析

> **历史研究材料（2026-07-08）**：本文是外部页面/API 调研，不是 Liang 当前 API
> 或前端契约。当前后端能力见
> [`backend-capability-inventory.md`](../backend-capability-inventory.md)。

> 分析时间：2026-07-08 | 页面：`https://demo.binance.com/zh-CN/futures/ETHUSDT`
> 目的：为复刻 U 本位永续合约交易页面提供完整参考

---

## 1. 总体架构

### 1.1 技术栈

| 层 | 技术 |
|---|---|
| 框架 | React (生产构建，minified) |
| 布局 | `react-grid-layout` — 可拖拽/缩放的网格面板系统 |
| 图表 | **自研 Canvas K 线**（非 TradingView / lightweight-charts）— 5 层 canvas: scene → frame → mark → info → hit |
| CSS | Tailwind CSS + 自定义语义色 token |
| 实时数据 | WebSocket `wss://demo-fstream.binance.com/swift/stream` |
| 认证 | Cookie `csrftoken` + `fvideo-token` header + `device-info` 指纹 |
| 国际化 | 静态文件托管 `bin.bnbstatic.com/api/i18n/-/web/cms/zh-CN/futures-*` |

### 1.2 Layout Cookie

页面布局通过 cookie `futures-layout=pro` 控制，"pro" 表示专业版布局。

---

## 2. 颜色系统 (Dark Theme)

全局深色主题，不使用 CSS 变量而是 Tailwind 语义类名。

| 角色 | 色值 | Tailwind 类名 | 用途 |
|---|---|---|---|
| 最深底 | `#0B0E11` | body background | 页面底色 |
| 卡片底 | `#181A20` | `bg-BasicBg` | 所有面板背景 |
| 分割线 | `#333B47` | `border-Line` | 面板边框 / 行分割 |
| 主文字 | `#EAECEF` | `text-PrimaryText` | 标题、价格、重要文字 |
| 次文字 | `#929AA5` | `text-SecondaryText` | 标签、辅助信息 |
| 三级文字 | `#707A8A` | `text-TertiaryText` | 占位、不太重要的数据 |
| 买入/涨 | `#2EBD85` | `text-Buy` | 买盘价格、做多按钮、涨幅 |
| 卖出/跌 | `#F6465D` | `text-Sell` | 卖盘价格、做空按钮、跌幅 |
| 警告橙 | `#FF693D` | — | 警告、强平相关 |

**注意**：买入/卖出行的背景微色（约 10% 透明度叠加）:
- 买盘行背景: `rgba(46, 189, 133, 0.1)` 
- 卖盘行背景: `rgba(246, 70, 93, 0.1)`

---

## 3. 页面布局 (8 面板网格)

页面使用 `react-grid-layout`，面板可拖拽/缩放。以下为默认布局尺寸（实际像素）：

```
┌──────────┬──────────────────────────────────────┬──────────┐
│  Panel 0 │         Panel 1 (ticker bar)         │ Panel 7  │
│  285x630 │              1141x60                 │  285x500 │
│  下单区  ├──────────────────────────────────────┤  账户区  │
│          │         Panel 2 (symbol bar)         │          │
│           │              1141x40                 │          │
│          ├──────────────────────────────────────┤          │
│          │         Panel 3 (图表区)             │          │
│          │              1141x530                │          │
│          │          tabs: 图表 / 信息            │          │
├──────────┤                                      │          │
│ Panel 4  │                                      │          │
│  285x430 │                                      │          │
│  订单簿  │                                      │          │
├──────────┼──────────────────────────────────────┼──────────┤
│ Panel 5  │         Panel 6 (底部多标签)          │          │
│  285x200 │              1426x500                │          │
│ 最新成交 │  tabs: 仓位/当前委托/历史委托/         │          │
│          │        历史成交/资金流水/资产          │          │
└──────────┴──────────────────────────────────────┴──────────┘
```

---

## 4. 各面板详细说明

### 4.1 Panel 0: 下单区 (Left Sidebar, 285x630)

#### 结构
```
┌──────────────────────────────┐
│ 全仓 20x  S  [保证金调整]     │  ← 保证金模式 + 杠杆选择
│ [价格 +/- 按钮]              │
├──────────────────────────────┤
│ [限价] [市价] [条件委托]      │  ← 订单类型 tabs
├──────────────────────────────┤
│ 可用 4,998.35 USDT           │
├──────────────────────────────┤
│ 触发价格  [          ] USDT  │  ← 条件委托时显示
│ 委托价格  [  1,735.46 ] USDT │  ← 限价时输入框，市价时隐藏
│ 限价数量  [          ] ETH   │
├──────────────────────────────┤
│ 止盈/止损  [只减仓]          │  ← checkbox
│ 生效时间  GTC                │  ← GTC / IOC / FOK
├──────────────────────────────┤
│ [────── 买入/做多 ──────]    │  ← 绿色按钮
│ [────── 卖出/做空 ──────]    │  ← 红色按钮
├──────────────────────────────┤
│ 强平价格 -- USDT             │  ← 计算并显示
│ 强平价格 -- USDT             │
│ 保证金比率                    │
└──────────────────────────────┘
```

#### 关键字段
- **保证金模式**: 全仓(Cross) / 逐仓(Isolated) — 选择器
- **杠杆倍数**: 1x-125x slider/dropdown，当前 20x
- **订单类型 Tab**:
  - 限价 (Limit): 价格 + 数量 + 止盈止损 + 生效时间
  - 市价 (Market): 数量 + 止盈止损
  - 条件委托 (Stop): 触发价格 + 委托价格 + 数量 + 止盈止损
- **止盈/止损**: checkbox，勾选后展开 TP/SL 价格输入
- **只减仓 (Reduce Only)**: checkbox
- **生效时间**: GTC (默认) / IOC / FOK
- **买入/做多**: 绿色 `#2EBD85` 背景按钮
- **卖出/做空**: 红色 `#F6465D` 背景按钮
- **强平价格**: 根据杠杆和持仓实时计算显示

#### 输入组件
- 使用 `bn-textField-input` 类名的受控 input
- 数字输入带步进 +/- 按钮
- 滑块 `bn-slider`（用于数量百分比）

---

### 4.2 Panel 1: 行情条 (Ticker Bar, 1141x60)

```
ETHUSDT 永续  1,738.56  -29.01  -1.64%
标记价格 1,735.80  指数价格 1,733.61
资金费率 0.0100% / 02:03:55  24h高 1,809.42  24h低 1,730.53
```

#### 数据来源
- `GET /bapi/demotrading/fapi/v1/ticker/24hr?symbol=ETHUSDT`
- `GET /bapi/demotrading/fapi/v1/premiumIndex?symbol=ETHUSDT`

#### 显示字段
| 字段 | API 来源 | 颜色逻辑 |
|---|---|---|
| 最新价 | `ticker/24hr.lastPrice` | 涨绿跌红 |
| 涨跌额 | `ticker/24hr.priceChange` | 涨绿跌红 |
| 涨跌幅 | `ticker/24hr.priceChangePercent` | 涨绿跌红 |
| 标记价格 | `premiumIndex.markPrice` | 白色 |
| 指数价格 | `premiumIndex.indexPrice` | 白色 |
| 资金费率 | `premiumIndex.lastFundingRate` | 正绿负红 |
| 倒计时 | `premiumIndex.nextFundingTime` | 白色 |
| 24h 最高 | `ticker/24hr.highPrice` | 白色 |
| 24h 最低 | `ticker/24hr.lowPrice` | 白色 |

---

### 4.3 Panel 2: Symbol 快捷切换栏 (1141x40)

横向滚动列表，当前 symbol 高亮。格式：`BTCUSDT -2.22% ETHUSDT -1.76% BNBUSDT -2.41%...`

**数据来源**: `POST /bapi/demotrading/v1/public/future/common/symbol-config-info` + 24hr ticker

---

### 4.4 Panel 3: K 线图表 (1141x530)

#### 图表库
**自研 Canvas 方案** — 5 层 canvas 叠加：
- `canvas.scene` — K 线主体（蜡烛 + 均线）
- `canvas.frame` — 坐标轴框架
- `canvas.mark` — 十字光标 / 标记
- `canvas.info` — 左上角 OHLC 信息浮层
- `canvas.hit` — 点击事件层（透明）

#### 功能
- **时间周期 Tabs**: 分时 / 1秒 / 15分钟 / 1小时 / 4小时 / 1天 / 1周
- **指标**: MA(7), MA(25), MA(99) — 可切换
- **成交量**: 底部柱状图
- **十字光标**: 显示 OHLC 数据
- **深度图**: 图表右下角小窗口（可选）
- **Info Tab**: 显示当前 K 线详细数据

#### 左上角显示
```
2026/07/08 开 1,767.81 高 1,783.25 低 1,730.53 收 1,738.56
涨跌幅 -1.65% 振幅 2.98%
MA(7) 1,757.74  MA(25) 1,693.04  MA(99) 2,023.00
Vol(ETH) 39.19M  Vol(USDT) 68.584B
```

#### K 线颜色
- 阳线 (涨): `#2EBD85` (绿色实体)
- 阴线 (跌): `#F6465D` (红色实体)

---

### 4.5 Panel 4: 订单簿 (Order Book, 285x430)

```
订单簿                    0.01  ← 价格精度分组
┌─────────────────────────────────┐
│  价格(USDT)   数量(ETH)  合计    │
│  1,739.04     2.87K    17.96K  │  ← 卖盘红色
│  1,739.03     2.87K    15.08K  │
│  1,739.02     2.87K    12.21K  │
│  ─────────────────────────────  │
│  1,738.99     841.05   841.05  │  ← 最新价分隔
│  ─────────────────────────────  │
│  1,738.56     0.033     ...    │  ← 买盘绿色
│  1,738.55     1.252     ...    │
└─────────────────────────────────┘
```

#### 数据来源
`GET /bapi/demotrading/fapi/v1/rpiDepth?symbol=ETHUSDT&limit=1000`

#### 数据结构
```json
{
  "lastUpdateId": 316661779759,
  "E": 1783518876790,
  "T": 1783518876777,
  "bids": [["1733.85", "0.046"], ...],
  "asks": [["1733.85", "0.046"], ...]
}
```

#### 显示规则
- 卖盘 (asks): 红色 `#F6465D`，价格从低到高排列
- 买盘 (bids): 绿色 `#2EBD85`，价格从高到低排列
- 中间分隔线显示最新成交价
- 每行背景色条: 数量/最大数量的比例作为宽度
- 买盘行右侧背景为绿色渐变（透明度 ~10%），卖盘为红色
- 悬停高亮行
- 点击价格自动填入下单区

---

### 4.6 Panel 5: 最新成交 (Recent Trades, 285x200)

```
最新成交
┌─────────────────────────┐
│ 价格(USDT)  数量(ETH) 时间│
│ 1,738.56    0.033   21:56│  ← 买盘绿色 / 卖盘红色
│ 1,736.47    0.025   21:56│
│ 1,738.99    1.252   21:56│
│ ...                     │
└─────────────────────────┘
```

#### 数据来源
WebSocket `wss://demo-fstream.binance.com/swift/stream` — 实时推送逐笔成交

#### 显示规则
- 每笔成交根据方向 (买/卖) 显示绿色或红色
- 最新成交在顶部，向下滚动

---

### 4.7 Panel 6: 底部多标签面板 (1426x500)

6 个 Tab：

| Tab | 内容 | API |
|---|---|---|
| **仓位(0)** | 当前持仓列表 | `POST .../user-position` |
| **当前委托(0)** | 挂单列表 | `POST .../open-orders` |
| **历史委托** | 历史订单 | `POST .../filled-order` |
| **历史成交** | 已成交记录 | — |
| **资金流水** | 资金变动记录 | — |
| **资产** | 各币种余额 | `POST .../user-balance` |

#### 仓位表结构
| 列名 | 说明 |
|---|---|
| 合约 | symbol 名称 |
| 数量 | 持仓数量 |
| 开仓价格 | 入场均价 |
| 损益两平价 | 盈亏平衡价格 |
| 标记价格 | 当前 mark price |
| 强平价格 | 预估强平价 |
| 保证金比率 | 当前保证金率 % |
| 保证金 | 占用保证金 |
| 盈亏(回报率) | PnL + ROI% |
| 预估资金费用 | 预估下次 funding 费用 |
| **操作** | 一键平仓 / 反手交易 / 仓位止盈止损 |

#### 仓位操作按钮
- **一键平仓**: 市价全平
- **反手交易**: 平仓后反向开同量
- **止盈/止损**: 设置 TP/SL

#### 空状态
"暂无仓位。" — 居中灰色文字

---

### 4.8 Panel 7: 账户区 (Right Sidebar, 285x500)

```
账户
┌─────────────────────────────┐
│ 保证金比率          0.00%   │
│ 维持保证金     0.0000 USDT  │
│ 保证金余额  4,998.3451 USDT │
│ 单币保证金模式              │  ← 下拉: USDT / USDC
├─────────────────────────────┤
│ USDT 钱包余额  4,998.3451   │
│ 未实现盈亏      0.0000 USDT │
└─────────────────────────────┘
```

#### 数据来源
`POST /bapi/demotrading/v6/private/future/user-data/user-balance`

---

## 5. API 接口清单

### 5.1 基础 URL

| 环境 | Base URL |
|---|---|
| Demo 合约 REST | `https://demo.binance.com/bapi/demotrading/` |
| Demo 合约 fapi | `https://demo.binance.com/bapi/demotrading/fapi/v1/` |
| 公共静态 | `https://bin.bnbstatic.com/api/i18n/` |

### 5.2 认证

所有私人接口需要：
- **Cookie**: `csrftoken`, `buvid`, `fvideo-token`, `device-info`
- **Headers**:
  - `csrftoken: <token>`
  - `bnc-uuid: <uuid>`
  - `fvideo-token: <encrypted token>`
  - `device-info: <base64 JSON fingerprint>`
  - `lang: zh-CN`
  - `clienttype: web`
  - `bnc-location: BINANCE`
  - `x-trace-id: <uuid>`
  - `x-ui-request-trace: <uuid>`

#### device-info (base64 decoded)
```json
{
  "screen_resolution": "1707,1067",
  "available_screen_resolution": "1707,1019",
  "system_version": "Windows 10",
  "brand_model": "unknown",
  "system_lang": "zh-CN",
  "timezone": "GMT+08:00",
  "timezoneOffset": -480,
  "user_agent": "Mozilla/5.0 ...",
  "list_plugin": "PDF Viewer,Chrome PDF Viewer,...",
  "canvas_code": "fa92c3e5",
  "webgl_vendor": "Google Inc. (Intel)",
  "webgl_renderer": "ANGLE (Intel, ...)",
  "audio": "124.04347527516074",
  "platform": "Win32",
  "web_timezone": "Asia/Hong_Kong",
  "device_name": "Chrome V149.0.0.0 (Windows)",
  "fingerprint": "ff38fc371b4fb08e2f2ea95966c9447f",
  "device_id": "",
  "related_device_ids": ""
}
```

### 5.3 接口详情

#### 公共接口

| Method | Path | 说明 | 响应关键字段 |
|---|---|---|---|
| GET | `/fapi/v1/ticker/24hr?symbol=ETHUSDT` | 24hr 行情 | `lastPrice, highPrice, lowPrice, openPrice, priceChange, priceChangePercent, volume, quoteVolume, weightedAvgPrice` |
| GET | `/fapi/v1/premiumIndex?symbol=ETHUSDT` | 溢价指数 | `markPrice, indexPrice, estimatedSettlePrice, lastFundingRate, nextFundingTime` |
| GET | `/fapi/v1/rpiDepth?symbol=ETHUSDT&limit=1000` | 订单簿深度 | `lastUpdateId, E, T, bids[][], asks[][]` |
| GET | `/fapi/v1/openInterest?symbol=ETHUSDT` | 持仓量 | — |
| POST | `/v1/public/future/common/symbol-config-info` | 全部 symbol 信息 | `configInfoList[{symbol, underlyingType, underlyingTypeSub}]` |
| POST | `/v1/public/future/common/get-funding-rate-history` | 资金费率历史 | `[{calcTime, symbol, fundingIntervalHours, lastFundingRate, markPrice}]` |
| POST | `/v1/public/future/common/get-funding-info` | 资金费率信息 | — |
| POST | `/v1/friendly/future/common/brackets` | 杠杆/保证金阶梯 | — |
| GET | `/fapi/v1/time` | 服务器时间 | — |
| GET | `/fapi/v1/serviceStatus` | 服务状态 | — |

#### 私有接口

| Method | Path | 说明 | 响应关键字段 |
|---|---|---|---|
| POST | `/v6/private/future/user-data/user-balance` | 账户余额 | `[{asset, walletBalance, unrealizedProfit, marginBalance, maintenanceMargin, initialMargin, availableBalance, crossWalletBalance}]` |
| POST | `/v6/private/future/user-data/user-position` | 持仓列表 | `data[]` (空时) |
| POST | `/v1/private/future/order/open-orders` | 当前挂单 | — |
| POST | `/v1/private/future/order/filled-order` | 历史成交 | — |
| POST | `/v1/private/future/order/open-algo-order` | 算法订单 (TP/SL) | — |
| POST | `/v1/private/future/user-data/user-listen-key` | WS 听单 key | `listenKey` |
| POST | `/v1/private/future/user-data/symbol-config` | 用户 symbol 设置 | `symbolConfigItemList[{symbol, marginType, leverage, maxNotionalValue, autoAddMargin}]` |
| POST | `/v1/private/future/user-setting/get-unit` | 单位设置 | — |
| POST | `/v1/private/future/user-setting/get-orderConfirmation` | 下单确认设置 | — |
| POST | `/v1/private/future/user-setting/get-pnl-price-basis` | PnL 计价基准 | — |
| POST | `/v1/private/future/user-data/account-tier-commission` | 手续费率 | — |
| POST | `/v1/private/future/user-data/get-position-side` | 持仓模式 (单向/双向) | — |
| POST | `/v1/private/future/common/user-setting/get-perpetual-price-differ-switch` | 永续价差开关 | — |
| POST | `/v1/private/future/user-data/get-join-margin` | 联合保证金 | — |
| POST | `/v3/private/account/user-config/get` | 用户配置 | — |
| POST | `/v1/private/account/user/base-detail` | 用户基础信息 | — |
| POST | `/v1/private/account/get-user-base-info` | 用户信息 | — |

---

## 6. WebSocket

### 6.1 端点

| 用途 | URL |
|---|---|
| U 本位合约行情 | `wss://demo-fstream.binance.com/swift/stream` |
| 币本位合约行情 | `wss://demo-dstream.binance.com/swift/stream` |
| 用户数据流 | `wss://demo-fstream.binance.com/swift/stream?listenKey=<key>` |

### 6.2 订阅的 Stream (推测)

基于页面展示的数据，可能包括：
- `ethusdt@ticker` — 24hr 行情更新
- `ethusdt@depth@100ms` — 订单簿增量
- `ethusdt@trade` — 逐笔成交
- `ethusdt@markPrice@1s` — 标记价格
- 用户 listenKey stream — 持仓/订单更新

### 6.3 消息格式

标准的 Binance WebSocket 格式：
```json
{
  "stream": "ethusdt@trade",
  "data": { ... }
}
```

---

## 7. UI 组件细节

### 7.1 面板通用结构

每个面板 (`react-grid-item`) 结构：
```html
<div class="react-grid-item react-draggable react-resizable">
  <div class="w-full h-full bg-BasicBg md:rounded-lg [RemovableCard]">
    <!-- Header (draggableHandle) -->
    <div class="flex justify-between items-center ... draggableHandle">
      <div class="... t-Subtitle4 text-PrimaryText">标题</div>
      <svg><!-- 拖拽手柄图标 --></svg>
    </div>
    <!-- Body (scrollable) -->
    <div class="overflow-y-auto overflow-x-hidden absolute left-0 right-0 bottom-0">
      ...
    </div>
  </div>
  <!-- Resize handle -->
  <span class="react-resizable-handle react-resizable-handle-se"></span>
</div>
```

### 7.2 Tab 组件

使用 `bn-tabs bn-tabs__default` 类名：
```html
<div class="bn-tabs bn-tabs__default cards-widget_tabs h-full">
  <div class="bn-tab-list bn-tab-list__default draggableHandle">
    <!-- tab items -->
  </div>
  <div class="bn-tab-pane-list">
    <!-- tab panels -->
  </div>
</div>
```

### 7.3 输入框

使用 `bn-textField-input` 类名的 input，是币安的组件库 (bn = Binance)。

### 7.4 Tooltip

`bn-tooltips-wrap bn-tooltips-web` 类名。

### 7.5 按钮

下单按钮：
```html
<button class="... bg-Buy text-white ...">买入/做多</button>
<button class="... bg-Sell text-white ...">卖出/做空</button>
```

---

## 8. 响应式断点

从类名推断的 Tailwind 断点：
- `md:` — 768px+：桌面端布局
- `lg:` — 1024px+：大屏优化
- 移动端 (<768px)：布局改为单列纵向滚动

---

## 9. 复刻建议

### 9.1 核心技术选型

| 模块 | 推荐方案 | 替代方案 |
|---|---|---|
| 布局 | `react-grid-layout` | 自研 grid CSS |
| K 线图 | **lightweight-charts** (已有) | Canvas 自绘 |
| 订单簿 | 自研虚拟滚动列表 | — |
| 实时数据 | WebSocket 直连 Binance | 经后端代理 |
| UI 组件 | 自研 (参考 bn 组件) | Headless UI |
| 颜色 | CSS 变量映射 Tailwind token | — |

### 9.2 已有能力可复用

- `liang/binance_gateway.py` → 扩展支持 Demo 合约 fapi
- `frontend/src/components/backtest/*` → 部分 UI 模式可参考
- lightweight-charts 已集成

### 9.3 开发顺序建议

1. **API 层**: 扩展后端支持合约 Demo REST + WS
2. **布局框架**: react-grid-layout + 暗色主题 + 8 面板
3. **行情条 + Symbol 切换栏**
4. **订单簿 + 最新成交**
5. **图表区** (套用已有 lightweight-charts)
6. **下单区** (表单 + 保证金计算)
7. **仓位/订单/资产面板**
8. **账户区**
9. **WS 实时更新全面板**

---

## 10. 附录：关键 API 响应示例

### 24hr Ticker
```json
{
  "symbol": "ETHUSDT",
  "lastPrice": "1733.86",
  "priceChange": "-39.37",
  "priceChangePercent": "-2.220",
  "highPrice": "1809.42",
  "lowPrice": "1730.53",
  "openPrice": "1773.23",
  "volume": "68301070.400",
  "quoteVolume": "120588722769.16",
  "weightedAvgPrice": "1765.55",
  "count": 456143
}
```

### Premium Index
```json
{
  "symbol": "ETHUSDT",
  "markPrice": "1734.45567829",
  "indexPrice": "1734.33720930",
  "estimatedSettlePrice": "1738.03355568",
  "lastFundingRate": "0.00010000",
  "nextFundingTime": 1783526400000,
  "time": 1783518874000
}
```

### User Balance
```json
[{
  "asset": "USDT",
  "walletBalance": "4998.34516000",
  "unrealizedProfit": "0.00000000",
  "marginBalance": "4998.34516000",
  "maintenanceMargin": "0.00000000",
  "initialMargin": "0.00000000",
  "crossWalletBalance": "4998.34516000",
  "marginAvailable": true,
  "availableBalance": "4998.34516000",
  "maxWithdrawAmount": "4998.34516000",
  "positionInitialMargin": "0.00000000",
  "openOrderInitialMargin": "0.00000000",
  "crossUnPnl": "0.00000000"
}]
```

### Symbol Config (User)
```json
{
  "symbol": "ETHUSDT",
  "marginType": "CROSSED",
  "leverage": 20,
  "maxNotionalValue": "375000",
  "autoAddMargin": false
}
```

### Funding Rate History
```json
[{
  "calcTime": 1783497600000,
  "symbol": "ETHUSDT",
  "fundingIntervalHours": 8,
  "lastFundingRate": "0.00010000",
  "markPrice": "1756.49000000"
}]
```

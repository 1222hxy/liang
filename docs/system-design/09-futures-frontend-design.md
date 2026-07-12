# 币安 Demo 合约交易页 — 前端设计逆向

> **历史研究材料（2026-07-08）**：本文记录 Binance 页面逆向，不描述当前 Liang
> React 前端。当前产品不提供人工交易终端，见 [03-frontend.md](./03-frontend.md)。

> 页面：`https://demo.binance.com/zh-CN/futures/ETHUSDT` | 分析时间：2026-07-08
> 目的：完整复刻前端 UI 设计 —— 布局、字体、颜色、间距、交互动效、组件库

---

## 1. 设计系统概览

### 1.1 字体系统

| 层级 | 字号 | 行高 | 字重 | 颜色 | 用途 |
|---|---|---|---|---|---|
| **大标题** | 24px | — | 700 | `#EAECEF` | symbol 名称（推测） |
| **页面标题** | 20px | — | 600 | `#EAECEF` | 页面级标题（推测） |
| **面板标题** | 16px | 22px | 500 | `#EAECEF` | 图表 Tab、面板 header |
| **正文** | 14px | 22px | 500 | `#EAECEF` | Tab 文字、标签、输入框 |
| **正文 (inactive)** | 14px | 22px | 500 | `#929AA5` | 未激活 Tab |
| **小标签** | 12px | 16px | 400 | `#707A8A` | "可用"、"触发价格" 等辅助标签 |
| **小标签 (active)** | 12px | 18px | 500 | `#707A8A` | 时间周期 tab |
| **价格 (大)** | 20px+ | — | 700 | 涨绿跌红 | ticker 条当前价（推测） |
| **价格 (中)** | 12px | 20px | 400 | 涨绿跌红 | 订单簿价格 |
| **按钮文字** | 14px | — | 500 | `#FFFFFF` | 买入/卖出按钮 |

**字体族**: `BinanceNova, Arial, sans-serif`
- `BinanceNova` 是币安定制的无衬线字体，数字部分为等宽/半等宽以对齐价格

### 1.2 颜色完整色板

```
┌─────────────────────────────────────────────────────────┐
│  背景色                                                  │
│  ┌───────┬──────────┬─────────────────────────────────┐ │
│  │ Token │ 色值      │ 用途                             │ │
│  ├───────┼──────────┼─────────────────────────────────┤ │
│  │ Base  │ #0B0E11  │ 页面底色 (body)                   │ │
│  │ Card  │ #181A20  │ 所有卡片/面板背景 (bg-BasicBg)     │ │
│  │ Input │ #2B3139  │ 输入框背景（推测）                 │ │
│  │ Hover │ #252830  │ 行悬停高亮（推测）                 │ │
│  └───────┴──────────┴─────────────────────────────────┘ │
│                                                          │
│  线条/边框                                               │
│  ┌───────┬──────────┬─────────────────────────────────┐ │
│  │ Line  │ #333B47  │ 边框/分割线 (border-Line)          │ │
│  │ Chip  │ #333B47  │ 小标签背景                        │ │
│  └───────┴──────────┴─────────────────────────────────┘ │
│                                                          │
│  文字色                                                  │
│  ┌───────┬──────────┬─────────────────────────────────┐ │
│  │ Pri.  │ #EAECEF  │ 主文字 (text-PrimaryText)          │ │
│  │ Sec.  │ #929AA5  │ 次文字 (text-SecondaryText)        │ │
│  │ Ter.  │ #707A8A  │ 三级辅助文字 (text-TertiaryText)   │ │
│  │ White │ #FFFFFF  │ 按钮上文字                        │ │
│  └───────┴──────────┴─────────────────────────────────┘ │
│                                                          │
│  功能色                                                  │
│  ┌───────┬──────────┬─────────────────────────────────┐ │
│  │ Buy   │ #2EBD85  │ 买入/做多/涨幅 (text-Buy)          │ │
│  │ Sell  │ #F6465D  │ 卖出/做空/跌幅 (text-Sell)         │ │
│  │ Warn  │ #FF693D  │ 警告/强平                         │ │
│  │ MA(7) │ #F0B90B  │ 均线黄色                          │ │
│  │ MA(25)│ #EB40B5  │ 均线粉色                          │ │
│  │ MA(99)│ #B385F8  │ 均线紫色                          │ │
│  └───────┴──────────┴─────────────────────────────────┘ │
└─────────────────────────────────────────────────────────┘
```

### 1.3 圆角规范

| 元素 | 圆角 | 说明 |
|---|---|---|
| 面板卡片 | `8px` (`md:rounded-lg`) | 所有 react-grid-item 面板 |
| 主按钮 | `6px` | 买入/卖出按钮 |
| 小标签/芯片 | `4px` | 全仓/20x/S 那些小标签 |
| 输入框 | `0px` | 无圆角，底部边框线 |

### 1.4 阴影

整个暗色主题**不使用明显阴影**（box-shadow: none / 无）。层次感通过颜色深浅区分，而非阴影。

### 1.5 分割线

面板之间的分割线：`border-b-[1px] border-solid border-Line`（1px 实线 `#333B47`）
面板内部 tab 下方有 `5px` 底部边距隐含分隔。

---

## 2. 总体布局

### 2.1 布局框架

- **引擎**: `react-grid-layout`（React 可拖拽网格）
- **总画布**: `1711px × 1130px`（在 1707×1019 视口内，有滚动）
- **列数**: 推测 24 列（行业标准 react-grid-layout 配置）
- **面板间距**: `[4px]` (`p-[4px] lg:p-0` — 移动端有 padding，桌面无)

### 2.2 默认布局 (8 面板)

```
视口宽度 ~1707px，面板间距 4px
┌──────────┬──────────────────────────────────┬──────────┐
│          │       Ticker Bar (56px高)         │          │
│ 下单区   ├──────────────────────────────────┤  账户区  │
│ 281×626  │      Symbol Bar (36px高)          │  281×496 │
│          ├──────────────────────────────────┤          │
│          │                                  │          │
├──────────┤       图表区 (526px高)            │          │
│          │       canvas: 1705×669           │          │
│ 订单簿   │       tabs: 图表/信息              │          │
│ 281×426  │                                  │          │
├──────────┼──────────────────────────────────┤          │
│ 最新成交  │       底部多面板 (446px高)         │          │
│ 281×200  │  仓位/委托/历史/成交/流水/资产      │          │
└──────────┴──────────────────────────────────┴──────────┘
```

### 2.3 面板 CSS 通用结构

```css
/* 每个面板 */
.react-grid-item {
  /* 由 react-grid-layout 自动定位 */
}
.react-grid-item > div:first-child {
  width: 100%;
  height: 100%;
  background: #181A20;       /* bg-BasicBg */
  border-radius: 8px;        /* md:rounded-lg */
  position: relative;
  border: 0;                 /* 无外边框 */
}
```

### 2.4 面板 Header 样式

```css
/* 带标题的面板 header（如订单簿、最新成交、仓位） */
.panel-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-shrink: 0;
  flex-grow: 0;
  position: relative;
  z-index: 1;
  padding: 0 16px;           /* px-4 */
  border: 0;
  border-bottom: 1px solid #333B47; /* border-Line */
  border-radius: 8px 8px 0 0;       /* rounded-tl-lg rounded-tr-lg */
  cursor: grab;              /* draggableHandle */
}
.panel-header .title {
  font-size: 14px;
  font-weight: 500;
  color: #EAECEF;            /* t-Subtitle4 text-PrimaryText */
  line-height: 22px;
}
```

### 2.5 面板 Body 样式

```css
/* 滚动内容区域 */
.panel-body {
  overflow-y: auto;
  overflow-x: hidden;
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  /* top 由 header 高度决定 */
}
```

---

## 3. 各面板前端设计规格

### 3.1 下单区 (281×626)

```
┌──────────────────────────────┐
│ 全仓  20x  S                 │  ← 芯片组: 24px高, 12px字, #333B47底, 4px圆角
│ [保证金模式] [杠杆] [单位]    │
├──────────────────────────────┤
│      限价 │ 市价 │ 条件委托   │  ← Tab: 14px/500, padding:8px 0 5px, 底边距5px
│  (active=白底边, inactive灰)  │     active底部2px绿色指示线
├──────────────────────────────┤
│ 可用 4,998.35 USDT           │  ← 标签12px/#707A8A + 数值14px/白
├──────────────────────────────┤
│ 触发价格    [________] USDT  │  ← label:12px/#707A8A, input:22px高, 14px字, 无边
│ 委托价格    [1,735.46] USDT  │
│ 数量        [________] ETH   │
├──────────────────────────────┤
│ □ 止盈/止损     □ 只减仓     │  ← checkbox: 12px/白
│ [ 生效时间: GTC  ▾ ]        │
├──────────────────────────────┤
│ [══════ 买入/做多 ══════]    │  ← 120.5×36px, #2EBD85, 6px圆角, 14px/500/白
│ [══════ 卖出/做空 ══════]    │  ← 120.5×36px, #F6465D, 6px圆角
├──────────────────────────────┤
│ 强平价格  -- USDT            │  ← 12px/#707A8A
│ 强平价格  -- USDT            │
│ 保证金比率                    │
└──────────────────────────────┘
```

#### 形态选择芯片
```css
.mode-chip {
  height: 24px;
  padding: 0 8px;
  font-size: 12px;
  font-weight: 500;
  color: #EAECEF;
  background: #333B47;
  border-radius: 4px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
}
```

#### 输入框
```css
.order-input {
  height: 22px;
  font-size: 14px;
  color: #EAECEF;
  background: transparent;
  border: 0;
  border-bottom: 1px solid #333B47;  /* 推测 */
  padding: 0;
  outline: none;
}
.order-input:focus {
  border-bottom-color: #F0B90B;       /* 黄色聚焦指示 */
}
```

#### 数量滑块
```css
.quantity-slider {
  width: 245px;
  height: 10px;
  background: transparent;
  /* 自定义轨道和拇指 */
}
```

#### Tab 切换
```css
.order-tab {
  font-size: 14px;
  font-weight: 500;
  padding: 8px 0 5px;
  color: #929AA5;              /* inactive */
  cursor: pointer;
  border-bottom: 2px solid transparent;
  margin-right: 12px;
}
.order-tab.active {
  color: #EAECEF;              /* active */
  border-bottom-color: #2EBD85; /* 绿色下划线指示 */
}
```

#### 买入/卖出按钮
```css
.action-btn {
  width: 120.5px;            /* 两按钮均分 */
  height: 36px;
  font-size: 14px;
  font-weight: 500;
  color: #FFFFFF;
  border-radius: 6px;
  border: 0;
  cursor: pointer;
  transition: opacity 0.15s;
}
.action-btn:hover { opacity: 0.9; }
.action-btn.buy  { background: #2EBD85; }
.action-btn.sell { background: #F6465D; }
```

---

### 3.2 行情条 (1137×56)

```
┌──────────────────────────────────────────────────────────────────┐
│  ETHUSDT 永续  1,736.43  -35.99  -2.03%                         │
│  标记 1,736.43  指数 1,736.94  资金费率 0.0100%/01:51:31        │
│  24h高 1,809.42  24h低 1,730.53  成交量 67.89M  成交额 119.84B  │
└──────────────────────────────────────────────────────────────────┘
```

#### Symbol 名称区域
```html
<div class="flex items-center gap-2" style="height:24px">
  <span style="font-size: 20px; font-weight: 700; color: #EAECEF">ETHUSDT</span>
  <span class="chip" style="height:16px; font-size:10px; color:#707A8A; background:#2B3139; border-radius:2px; padding:0 4px">永续</span>
</div>
```

#### 价格显示
```css
.ticker-price {
  font-size: 20px;           /* 推测，比12px大很多 */
  font-weight: 700;
  font-variant-numeric: tabular-nums;  /* 等宽数字 */
}
.ticker-price.up   { color: #2EBD85; }
.ticker-price.down { color: #F6465D; }
```

#### 涨跌幅
```css
.ticker-change {
  font-size: 12px;
  font-weight: 400;
}
/* 类名: favorite-item-change ml-[4px] text-[12px] text-Sell */
```

#### 标签-数值对
```css
.ticker-label {
  font-size: 12px;
  color: #707A8A;            /* text-TertiaryText */
  margin-right: 4px;
}
.ticker-value {
  font-size: 12px;
  color: #EAECEF;            /* text-PrimaryText */
}
.ticker-value.price-up   { color: #2EBD85; }
.ticker-value.price-down { color: #F6465D; }
```

#### 布局
```
[左区域 flex-1]
  ETHUSDT + 永续标签 + 价格 + 涨跌额 + 涨跌幅   (flex items-center gap-2)
  标记/指数/资金费率行                           (flex items-center gap-4)
[右区域]
  24h高低/成交量行                               (flex justify-end items-center)
```

#### 24h 成交量显示
成交量格式化为 `67,892,867.645`（3位小数，千分位逗号）

---

### 3.3 Symbol 快捷切换栏 (1137×36)

```
┌──────────────────────────────────────────────────────────────┐
│ ★ BTCUSDT -2.22%  ETHUSDT -1.76%  BNBUSDT -2.41%  ...  ►  │
└──────────────────────────────────────────────────────────────┘
```

横向可滚动的 symbol 列表，当前 symbol 高亮。
```css
.symbol-item {
  display: flex;
  align-items: center;
  padding: 4px 8px;
  font-size: 12px;
  color: #EAECEF;
  white-space: nowrap;
  cursor: pointer;
}
.symbol-item .change {
  margin-left: 4px;
  font-size: 12px;
}
.symbol-item .change.up   { color: #2EBD85; }
.symbol-item .change.down { color: #F6465D; }
```

---

### 3.4 K 线图表区 (1137×526)

#### 顶部 Tab 区
```
┌──────────────────────────────────────────────────────────────┐
│ [图表] [信息]                   分时 1秒 15分 1时 4时 1天 1周 │  ← 两端布局
├──────────────────────────────────────────────────────────────┤
│ 左上角浮动 OHLC 信息层                                       │
│ 2026/07/08 开1,767.81 高1,783.25 低1,730.53 收1,736.43      │
│ 涨跌幅 -1.76% 振幅 2.98%                                     │
│ MA(7)1,757.46 MA(25)1,693.01 MA(99)2,022.99                │  ← 各有颜色
│ Vol(ETH)39.19M Vol(USDT)68.58B                               │
├──────────────────────────────────────────────────────────────┤
│                                                              │
│                     Canvas K 线主体                           │
│               5层 canvas: scene/frame/mark/info/hit           │
│                                                              │
├──────────────────────────────────────────────────────────────┤
│                    成交量柱状图                                │
└──────────────────────────────────────────────────────────────┘
```

#### Tab 样式
```css
.chart-main-tab {
  font-size: 16px;
  font-weight: 500;
  padding: 12px 0 5px;
  color: #929AA5;            /* inactive */
  cursor: pointer;
  margin-right: 16px;
}
.chart-main-tab.active {
  color: #EAECEF;
  border-bottom: 2px solid #2EBD85;
}

/* 时间周期 chips */
.timeframe-chip {
  font-size: 12px;
  font-weight: 500;
  padding: 1px 6px;
  color: #707A8A;
  border-radius: 4px;
  cursor: pointer;
}
.timeframe-chip.active {
  color: #EAECEF;
  background: #333B47;
}
```

#### 图表左上角浮动层
使用 `canvas.info` 层绘制，展示当前十字光标位置的 OHLC + 均线值。

| 指标 | 颜色 |
|---|---|
| 开盘价 O | `#EAECEF` |
| 最高价 H | `#EAECEF` |
| 最低价 L | `#EAECEF` |
| 收盘价 C | `#F6465D`(跌)/`#2EBD85`(涨) |
| MA(7) | `#F0B90B` 黄 |
| MA(25) | `#EB40B5` 粉 |
| MA(99) | `#B385F8` 紫 |

#### K 线颜色
- **阳线**: 实体 `#2EBD85`，空心或实心
- **阴线**: 实体 `#F6465D`，空心或实心
- **成交量**: 涨 `#2EBD85`，跌 `#F6465D`，半透明（约 30% 不透明度）

#### Canvas 尺寸
- 5 层 canvas 统一尺寸：`1705×669`

---

### 3.5 订单簿 (281×426)

```
┌──────────────────────────────┐
│ 订单簿               [0.01▾] │  ← header: 14px/500, flex justify-between
├──────────────────────────────┤
│ 价格(USDT) 数量(ETH) 合计(ETH)│  ← 列头: 12px/#707A8A
│                              │
│ ████████████ 1,739.04  2.87K │  ← 卖盘: 红色 #F6465D, 20px行高
│ ██████      1,739.03  2.87K │    左侧数量条: 10%透明度红色
│ ████        1,739.02  2.87K │
│ ──────────────────────────── │  ← 最新价分隔线
│ 1,738.56  0.033  ████       │  ← 买盘: 绿色 #2EBD85, 20px行高
│ 1,738.55  1.252  ██████     │    右侧数量条: 10%透明度绿色
│ 1,738.54  0.845  ████       │
│ ...                          │
└──────────────────────────────┘
```

#### 虚拟滚动
订单簿使用**虚拟滚动**（react-window 或类似），每行高度精确 `20px`：
```html
<div style="position:absolute; left:0; top:0; height:20px; width:100%">
  <!-- 单行内容 -->
</div>
```

#### 单行结构
```css
.order-row {
  height: 20px;
  display: flex;
  align-items: center;
  padding: 0 8px;
  font-size: 12px;
  font-weight: 400;
  line-height: 20px;
  font-variant-numeric: tabular-nums;
  position: relative;
  cursor: pointer;
}
.order-row:hover {
  background: rgba(255,255,255, 0.04);  /* 悬停微亮 */
}
/* 卖盘 (asks) 行 */
.order-row.sell {
  color: #F6465D;
}
.order-row.sell .depth-bar {
  position: absolute;
  right: 0;
  top: 0;
  height: 100%;
  background: rgba(246, 70, 93, 0.1);
}
/* 买盘 (bids) 行 */
.order-row.buy {
  color: #2EBD85;
}
.order-row.buy .depth-bar {
  position: absolute;
  right: 0;
  top: 0;
  height: 100%;
  background: rgba(46, 189, 133, 0.1);
}
```

#### 深度条动画
深度条宽度随 WebSocket 数据实时变化，**无过渡动画**（直接设置 width，避免延迟感）。

#### 精度选择器
```css
.depth-step {
  font-size: 12px;
  color: #707A8A;
  cursor: pointer;
  padding: 2px 4px;
}
.depth-step:hover { color: #EAECEF; }
```

#### 中间最新价行
```css
.last-price-divider {
  height: 1px;
  background: #333B47;
  margin: 2px 0;
}
/* 最新价文字: 16px, 涨绿跌红 */
```

---

### 3.6 最新成交 (281×200)

```
┌──────────────────────────────┐
│ 最新成交                      │  ← header
├──────────────────────────────┤
│ 价格 (USDT)  数量(ETH) 时间   │  ← 列头: 12px/#707A8A
│ 1,738.56     0.033   21:56  │  ← 20px 行高, 12px 字
│ 1,736.47     0.025   21:56  │    买方主动=绿, 卖方主动=红
│ 1,738.99     1.252   21:56  │
│ ...                          │
└──────────────────────────────┘
```

```css
.trade-row {
  height: 20px;
  display: flex;
  align-items: center;
  padding: 0 8px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  cursor: pointer;
}
.trade-row:hover { background: rgba(255,255,255, 0.04); }
.trade-row.buy  .price { color: #2EBD85; }
.trade-row.sell .price { color: #F6465D; }
.trade-row .qty   { color: #EAECEF; flex: 1; text-align: right; }
.trade-row .time  { color: #707A8A; margin-left: 8px; }
```

---

### 3.7 底部多标签面板 (1422×446)

```
┌──────────────────────────────────────────────────────────────┐
│ [仓位(0)] [当前委托(0)] [历史委托] [历史成交] [资金流水] [资产]│  ← 16px Tab
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  仓位表 (有持仓时):                                           │
│  ┌────┬────┬────┬────┬────┬────┬────┬────┬────┬────┬────┐  │
│  │合约│数量│开仓│损益│标记│强平│保证│保证│盈亏│资金│操作│  │
│  │    │    │价格│平价│价格│价格│金率│金  │    │费用│    │  │
│  └────┴────┴────┴────┴────┴────┴────┴────┴────┴────┴────┘  │
│                                                              │
│  (空仓时)                                                    │
│          暂无仓位。                                           │  ← 居中, 14px/#707A8A
│                                                              │
└──────────────────────────────────────────────────────────────┘
```

#### Tab 样式
```css
.bottom-tab {
  font-size: 14px;
  font-weight: 500;
  padding: 12px 12px 8px;
  color: #929AA5;
  cursor: pointer;
  border-bottom: 2px solid transparent;
}
.bottom-tab.active {
  color: #EAECEF;
  border-bottom-color: #2EBD85;
}
```

#### 空状态
```css
.empty-state {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  font-size: 14px;
  color: #707A8A;
}
```

#### 表格样式 (有数据时)
```css
.data-table {
  width: 100%;
  font-size: 12px;
  border-collapse: collapse;
}
.data-table th {
  color: #707A8A;
  font-weight: 400;
  padding: 8px 12px;
  text-align: right;
  border-bottom: 1px solid #333B47;
  position: sticky;
  top: 0;
  background: #181A20;
  z-index: 1;
}
.data-table th:first-child { text-align: left; }
.data-table td {
  color: #EAECEF;
  padding: 6px 12px;
  text-align: right;
  white-space: nowrap;
  border-bottom: 1px solid rgba(51,59,71, 0.5);
}
.data-table td:first-child { text-align: left; }
.data-table tr:hover td {
  background: rgba(255,255,255, 0.03);
}
```

#### 操作按钮（表格内）
```css
.table-action-btn {
  font-size: 12px;
  color: #707A8A;
  padding: 2px 6px;
  border: 1px solid #333B47;
  border-radius: 4px;
  background: transparent;
  cursor: pointer;
}
.table-action-btn:hover {
  color: #EAECEF;
  border-color: #707A8A;
}
```

---

### 3.8 账户面板 (281×496)

```
┌──────────────────────────────┐
│ 账户                          │
├──────────────────────────────┤
│ 保证金比率           0.00%   │  ← label: 12px/#707A8A, value: 14px/#EAECEF
│ 维持保证金      0.0000 USDT  │
│ 保证金余额   4,998.3451 USDT │
│ [单币保证金模式: USDT ▾]     │  ← 下拉选择器
├──────────────────────────────┤
│ USDT 钱包余额                 │  ← 资产列表
│ 4,998.3451     0.0000 USDT   │     左=余额, 右=未实现盈亏
│                              │
│ USDC 钱包余额                 │
│ 5,000.0000     0.0000 USDC   │
└──────────────────────────────┘
```

```css
.account-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 6px 16px;
  font-size: 14px;
}
.account-row .label {
  color: #707A8A;
  font-size: 12px;
}
.account-row .value {
  color: #EAECEF;
  font-size: 14px;
  font-variant-numeric: tabular-nums;
}
.asset-row {
  display: flex;
  justify-content: space-between;
  padding: 4px 16px;
  font-size: 14px;
  cursor: pointer;
}
.asset-row:hover { background: rgba(255,255,255, 0.04); }
.asset-row .balance { color: #EAECEF; }
.asset-row .pnl { color: #707A8A; font-size: 12px; }
```

---

## 4. 导航栏 (Header)

全局顶部导航栏：`64px` 高，`#181A20` 背景，flex 布局。

```
┌──────────────────────────────────────────────────────────────┐
│ [Logo]  现货  合约  ...               [语言] [主题] [用户]  │
└──────────────────────────────────────────────────────────────┘
```

```css
.global-header {
  height: 64px;
  background: #181A20;
  display: flex;
  align-items: center;
  padding: 0 16px;
  border-bottom: 1px solid #333B47;
}
.global-header a {
  font-size: 14px;
  color: #EAECEF;
  text-decoration: none;
  padding: 0 12px;
  line-height: 64px;
}
.global-header a:hover {
  color: #F0B90B;            /* 币安黄色 hover */
}
```

---

## 5. 交互动效

### 5.1 Hover 状态

| 元素 | Hover 效果 |
|---|---|
| 表格行 | `background: rgba(255,255,255, 0.03)` |
| 按钮 (buy/sell) | `opacity: 0.9` |
| Tab | color 从 `#929AA5` → `#EAECEF` |
| 芯片/标签 | color 从 `#707A8A` → `#EAECEF` |
| 输入框 | border-bottom 从 `#333B47` → `#F0B90B` |
| 订单簿行 | `background: rgba(255,255,255, 0.04)` |

### 5.2 Active / Focus 状态

| 元素 | Active 效果 |
|---|---|
| Tab active | `color: #EAECEF` + `border-bottom: 2px solid #2EBD85` |
| 输入框 focus | `border-bottom-color: #F0B90B` + `outline: none` |
| 芯片 selected | `background: #F0B90B` + `color: #0B0E11`（推测） |

### 5.3 过渡动画

```css
/* 全局过渡时间 */
transition: all 0.15s ease;  /* 或 0.2s */
```

不适用动画的场景：
- 订单簿价格更新（直接刷新，无动画）
- 深度条宽度（直接设置，无过渡）

### 5.4 拖拽反馈

面板拖拽时：
- 半透明占位符显示目标位置
- 拖拽中的面板 `z-index` 提高，略微阴影
- 鼠标变为 `grabbing`

### 5.5 滚动条

```css
/* 暗色主题滚动条 */
::-webkit-scrollbar {
  width: 4px;
  height: 4px;
}
::-webkit-scrollbar-track {
  background: transparent;
}
::-webkit-scrollbar-thumb {
  background: #333B47;
  border-radius: 2px;
}
::-webkit-scrollbar-thumb:hover {
  background: #707A8A;
}
/* 某些容器隐藏滚动条 */
.noScrollBar::-webkit-scrollbar {
  display: none;
}
```

---

## 6. 数字格式化规范

| 场景 | 格式 | 示例 |
|---|---|---|
| 价格(≥1) | 千分位逗号, 2位小数 | `1,738.56` |
| 价格(<1) | 无逗号, 4位小数 | `0.0100%` |
| 数量(大) | 千分位逗号, 3位或自定义 | `67,892,867.645` |
| 数量(中) | K/M 缩写 | `2.87K`, `39.19M` |
| 金额(大) | B 缩写 + 2位小数 | `119.84B` |
| 百分比 | 带正负号, 2位小数 | `-2.03%`, `+0.01%` |
| 保证金 | 4位小数 | `4,998.3451` |

### 等宽数字
```css
font-variant-numeric: tabular-nums;
```
所有价格/数量/百分比列都使用等宽数字排版。

---

## 7. Icon 系统

页面使用 SVG icon，约 125 个 SVG 元素在页面中。

关键 icon 类名：
- `bn-svg` — 币安通用 SVG 容器
- `header-account-icon` — 顶部用户图标
- `header-right-dropdown-icon` — 顶部下拉箭头
- `back-to-live-icon` — 图表回到最新价图标

Icon 尺寸推测：
- 导航栏 icon: 24×24
- 内联 icon: 16×16
- 小 icon: 12×12

---

## 8. 移动端适配 (推测)

```css
/* < 768px: 单列布局 */
@media (max-width: 767px) {
  .react-grid-layout {
    /* 面板变为纵向堆叠 */
    /* 下单区固定在底部 */
  }
}

/* >= 768px: 桌面布局 */
@media (min-width: 768px) {
  .panel {
    border-radius: 8px;        /* md:rounded-lg */
  }
}

/* >= 1024px: 大屏优化 */
@media (min-width: 1024px) {
  .panel {
    padding: 0;                /* lg:p-0 */
  }
}
```

移动端特殊处理：
- 下单区固定在底部（`md:pb-0` vs 默认 `pb-[90px]` 留出底部空间）
- 图表最小高度 `min-h-[320px] md:min-h-0`
- 面板无圆角 → 有圆角

---

## 9. 复刻实现指南

### 9.1 CSS 变量定义

```css
:root {
  /* 背景 */
  --bg-base: #0B0E11;
  --bg-card: #181A20;
  --bg-chip: #333B47;
  --bg-input: #2B3139;
  --bg-hover: rgba(255,255,255,0.04);

  /* 文字 */
  --text-primary: #EAECEF;
  --text-secondary: #929AA5;
  --text-tertiary: #707A8A;
  --text-inverse: #FFFFFF;

  /* 功能色 */
  --color-buy: #2EBD85;
  --color-sell: #F6465D;
  --color-warn: #FF693D;
  --color-yellow: #F0B90B;

  /* 边框 */
  --border-color: #333B47;

  /* 圆角 */
  --radius-sm: 4px;
  --radius-md: 6px;
  --radius-lg: 8px;

  /* 间距 */
  --space-xs: 4px;
  --space-sm: 8px;
  --space-md: 12px;
  --space-lg: 16px;
  --space-xl: 24px;

  /* 字体 */
  --font-family: 'BinanceNova', 'Arial', sans-serif;

  /* 行高 */
  --row-height-sm: 20px;     /* 订单簿/成交行 */
  --row-height-md: 36px;     /* 按钮 */
  --row-height-lg: 56px;     /* ticker 条 */
}
```

### 9.2 Tailwind 配置补充

```js
// tailwind.config.js
module.exports = {
  theme: {
    extend: {
      colors: {
        BasicBg: '#181A20',
        PrimaryText: '#EAECEF',
        SecondaryText: '#929AA5',
        TertiaryText: '#707A8A',
        Buy: '#2EBD85',
        Sell: '#F6465D',
        Line: '#333B47',
      },
      fontFamily: {
        sans: ['BinanceNova', 'Arial', 'sans-serif'],
      },
      borderRadius: {
        'card': '8px',
      }
    }
  }
}
```

### 9.3 关键组件优先级

1. **布局**: react-grid-layout + 8 面板响应式
2. **暗色主题**: CSS 变量 + Tailwind token
3. **订单簿**: 虚拟滚动列表 (react-window)
4. **K 线图**: 已有 lightweight-charts 套暗色主题
5. **下单表单**: 输入框 + 滑块 + 芯片组件
6. **数据表格**: 持仓/委托/历史表
7. **行情条**: 实时数据流
8. **Account 面板**: 余额展示

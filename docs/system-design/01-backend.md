# 01 · 后端契约（Backend）

> 后端是所有真值的源头。改后端 = 改契约，必须同步前端。本篇是 `spot_mvp/` 的权威参考。
>
> 入口：`spot_mvp/api.py` 里的 `app = FastAPI(...)`（`api.py:72`）。

---

## 1. 模块结构与职责

| 文件 | 职责 |
|---|---|
| `spot_mvp/api.py` | FastAPI 应用：**所有** HTTP + WS 路由、DTO、规范化函数、回测任务内存注册表 |
| `spot_mvp/binance_gateway.py` | `BinancePublicRestGateway`（公共 REST 封装，多 base-url 回退）+ `BINANCE_INTERFACE_COVERAGE` |
| `spot_mvp/cli.py` | 命令行工具 + `build_client()`（构建 Demo Spot 客户端）+ `to_jsonable()` 序列化 |
| `spot_mvp/network.py` | `ensure_binance_no_proxy()`：把 Binance 域名加进 `NO_PROXY`，避免本地代理干扰 |
| `spot_mvp/backtest/*` | 回测子系统，见 [02-backtest](./02-backtest.md) |

### 关键常量【现状】

- `DEMO_REST_BASE_URL = "https://demo-api.binance.com"`（`cli.py:25`）——**Demo 下单唯一入口**。
- `API_KEY_ENV = "BINANCE_DEMO_API_KEY"`、`API_SECRET_ENV = "BINANCE_DEMO_API_SECRET"`（`cli.py:26`）。
- 公共 REST base：`("https://data-api.binance.vision", "https://api.binance.com")`（`api.py:42` & `binance_gateway.py:11`）。
- 公共 WS base：`data-stream.binance.vision/stream` → `stream.binance.com:443/stream` → `:9443`（`api.py:46`）。
- 目录锚点（`api.py:37`）：`APP_ROOT`（仓库根）、`DATA_ROOT=data/`、`REPORTS_ROOT=reports/`、
  `ANALYSIS_REPORTS_ROOT=reports/backtests/`、`HFT_RAW_REPORTS_ROOT=reports/hft-raw/`。
- 校验：`MARKET_INTERVALS={1m,5m,15m,1h,4h,1d}`、`MARKET_DEPTH_LEVELS={5,10,20}`、
  `SYMBOL_RE=^[A-Z0-9]{3,20}$`、`ASSET_RE=^[A-Z0-9]{1,20}$`（`api.py:51`）。
- `BACKTEST_TASKS: dict[str, dict] = {}`（`api.py:70`）——回测任务**内存**注册表，进程重启即丢。

### CORS【现状 · 约束】

`api.py:73` 白名单固定放行：`localhost/127.0.0.1` 的 `5173`、`7584`、`7586`。
**加新前端端口必须在此登记**，否则浏览器跨域被拦。

---

## 2. HTTP 路由全清单

> 完整枚举，按代码顺序。方法 + 路径 + 用途 + 请求/响应要点。所有错误经 `_http_error()` 统一成
> `HTTPException`（`detail` 字段承载错误文本）。

### 2.1 健康 / 元信息

| 方法 | 路径 | 用途 | 响应要点 |
|---|---|---|---|
| GET | `/api/health` | 存活 + 凭证是否就绪 | `{status, environment:"BINANCE_DEMO", baseUrl, credentials:{apiKey:bool, apiSecret:bool}}`（`api.py:185`） |
| GET | `/api/binance/coverage` | Binance 接口覆盖清单 | `{scope, policy, groups: BINANCE_INTERFACE_COVERAGE}`（`api.py:200`） |

> **前端如何判断凭证就绪**：`credentials.apiKey && credentials.apiSecret`（`App.vue:300` `credentialsReady`）。
> `/api/health` **不回传密钥本身**，只回 bool。

### 2.2 公共行情（无凭证，走 gateway）

| 方法 | 路径 | Query | 用途 | 响应 |
|---|---|---|---|---|
| GET | `/api/market/ticker` | `symbol` | 最新价（走 Demo 客户端 `ticker_price`，无需签名） | `response_payload` 包裹（`api.py:209`） |
| GET | `/api/market/klines` | `symbol,interval,limit(1..1000,默认500)` | K 线 | `{symbol,interval,klines:[normalize_kline_row]}`（`api.py:218`） |
| GET | `/api/market/ticker24` | `symbol` | 24h 统计 | `normalize_ticker24`（`api.py:237`） |
| GET | `/api/market/symbol-info` | `symbol` | 交易规则（tickSize/lotSize/notional 等） | `normalize_symbol_trading_rules`（`api.py:246`） |
| GET | `/api/market/depth` | `symbol,limit(5..1000,默认100)` | 盘口快照 | `normalize_depth_snapshot`→`{symbol,bids,asks,...}`（`api.py:255`） |
| GET | `/api/market/recent-trades` | `symbol,limit(1..1000,默认40)` | 近成交 | `{symbol,trades:[normalize_agg_trade]}`（`api.py:268`） |
| GET | `/api/market/symbols` | `quoteAsset(默认USDT),limit(1..2000,默认300)` | 交易对列表 | `{quoteAsset,symbols:[normalize_market_symbol_listing]}`（`api.py:284`） |

- `limit` 用 `Query(ge=,le=)` 强校验；`symbol/interval/asset` 用 `_market_symbol/_market_interval/_market_asset` 校验（`api.py:1548`）。
- 数据经 `fetch_public_*`（`api.py:384+`）→ gateway → 规范化函数。

### 2.3 Demo 账户 / 订单（需凭证，走 `build_client(require_credentials=True)`）

| 方法 | 路径 | 请求 | 用途 |
|---|---|---|---|
| GET | `/api/account/balances` | `nonzero_only=bool` | 账户余额（`get_account`，可过滤零余额）（`api.py:703`） |
| GET | `/api/orders/open` | `symbol` | 当前委托（`get_open_orders`）（`api.py:721`） |
| GET | `/api/orders/history` | `symbol,limit(1..1000,默认100)` | 历史委托（`all_orders`）（`api.py:733`） |
| GET | `/api/orders/trades` | `symbol,limit` | 历史成交（`my_trades`）（`api.py:754`） |
| POST | `/api/orders/test` | `OrderRequest` | **校验不下单**（`order_test`）（`api.py:778`） |
| POST | `/api/orders/place` | `OrderRequest`（须 `confirm=true`） | Demo 下单（`new_order`）（`api.py:802`） |
| POST | `/api/orders/cancel-all` | `CancelAllOrdersRequest`（须 `confirm=true`） | 撤销该 symbol 全部挂单（`delete_open_orders`）（`api.py:831`） |

> **【约束 · 二次确认】** `/place` 与 `/cancel-all` 若 `confirm != true` → 直接 `400`。
> 前端下单票只有勾选「Demo 确认」后 `evaluateTicket` 才放行（`App.vue:1436`）。**不要绕过这个开关。**

### 2.4 资金池（本地 JSON 持久化，非 Binance）

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/fund-pool` | 读 `data/fund_pool.json`，不存在则返回默认「交易资金池/风险预留」两项（`api.py:851`, `_load_fund_pool` `api.py:1480`） |
| PUT | `/api/fund-pool` | `FundPoolRequest` 覆盖写；逐项 `_normalize_fund_pool_item` 校验（非负、targetPercent∈[0,100]）（`api.py:857`, `api.py:1527`） |

响应含 `totals`（按 asset 聚合 available/reserved/total）与 `path`（相对路径）（`_fund_pool_response` `api.py:1514`）。

### 2.5 回测（详见 [02-backtest](./02-backtest.md)）

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/backtests/reports` | 扫描 `reports/` 原始文件清单（`api.py:866`） |
| GET | `/api/backtests/report` | `path,kind` 读单个原始报告摘要（`api.py:888`） |
| POST | `/api/backtests/run-tiny-maker` | `TinyMakerRequest` 跑 tiny-maker（`api.py:910`） |
| POST | `/api/backtests` | `BacktestCreateRequest` 创建任务（**同步执行**）（`api.py:932`） |
| GET | `/api/backtests` | 任务列表（内存）（`api.py:946`） |
| GET | `/api/backtests/{id}/status` | 任务状态（`api.py:963`） |
| GET | `/api/backtests/{id}/stream` | SSE 事件流（**预生成回放**）（`api.py:977`） |
| GET | `/api/backtests/{id}/result` | 完成后读规范化报告（`api.py:990`） |
| GET | `/api/backtests/analysis/runs` | 规范化报告清单（空则生成 mock）（`api.py:1006`） |
| GET | `/api/backtests/analysis/run` | `path` 读单个规范化报告（`api.py:1021`） |
| DELETE | `/api/backtests/analysis/run` | `path` 删报告（`api.py:1032`） |
| POST | `/api/backtests/analysis/generate-sample` | `BacktestAnalysisGenerateRequest` 生成报告（`api.py:1046`） |
| GET | `/api/backtests/analysis/datasets` | 本地数据集清单（`api.py:1069`） |
| POST | `/api/backtests/analysis/upload-csv` | `BacktestCsvUploadRequest` 导入 CSV K 线（`api.py:1081`） |
| POST | `/api/backtests/analysis/prepare-data` | `BacktestDataPrepareRequest` 下载 Binance kline zip（`api.py:1108`） |
| POST | `/api/backtests/analysis/run-hft` | `BacktestHftRunRequest` HftBacktest 回放（`api.py:1133`） |
| GET | `/api/backtests/analysis/export` | `path,format=json\|csv` 导出（`api.py:1164`） |

### 2.6 WebSocket

| 路径 | Query | 用途 |
|---|---|---|
| `/ws/market` | `symbol,interval,depth(默认20),includeDepth,includeKline,includeTrades` | 转发 Binance 公共组合流（`api.py:297`） |

- 后端向浏览器发的消息类型：`status`（连接态）、`error`、`depth`、`kline`、`trade`（见 `App.vue:882` 的分支）。
- 上游流名由 `build_market_stream_names`（`api.py:454`）组装：`<symbol>@depth<levels>@100ms`、`<symbol>@kline_<interval>`、`<symbol>@trade`。
- 前端只按 `kind`（'book'/'kline'）订阅不同子集（`App.vue:1001` `buildMarketStreamParams`）。

---

## 3. Pydantic DTO（请求体）

> 全部定义在 `api.py:89-183`。字段用 `alias` 做 camelCase 映射，**前端传 camelCase，后端属性是 snake_case**。

### `OrderRequest`（`api.py:93`）
```
symbol: str = "BTCUSDT"
side: "BUY" | "SELL"                       # 必填
type: "MARKET" | "LIMIT" | "LIMIT_MAKER" = "MARKET"
quantity: float | None
quote_order_qty: float | None   alias=quoteOrderQty
price: float | None
time_in_force: "GTC"|"IOC"|"FOK" | None  alias=timeInForce
recv_window: float = 5000       alias=recvWindow
confirm: bool = False                       # /place /cancel-all 必须 true
```

### `CancelAllOrdersRequest`（`api.py:107`）
`symbol="BTCUSDT"`, `recv_window=5000 (alias recvWindow)`, `confirm=False`

### `FundPoolItem` / `FundPoolRequest`（`api.py:113`）
`id, name, asset="USDT", available=0, reserved=0, target_percent(alias targetPercent)|None, note=""`；请求为 `{items:[FundPoolItem]}`。

### `TinyMakerRequest`（`api.py:127`）
`data, output, tickSize=0.01, lotSize=0.00001, makerFee=0.001, takerFee=0.001, orderQty=0.0001, intervalNs=1e9, maxSteps=1000`。

### `BacktestAnalysisGenerateRequest`（`api.py:139`）
`symbol, interval(枚举), startDate, endDate, initialCapital=10000, useBinanceData=True, strategies:[]`。

### `BacktestDataPrepareRequest`（`api.py:149`）
`symbol, interval(枚举), startDate, endDate`。

### `BacktestCsvUploadRequest`（`api.py:156`）
`fileName, content(必填,CSV文本), symbol, interval(枚举), exchange="Custom", marketType="Spot"`。

### `BacktestHftRunRequest`（`api.py:165`）
`data, symbol, interval, strategy: "aggressive-replay"|"tiny-maker", initialCapital, tickSize, lotSize, makerFee, takerFee, orderQty, intervalNs, maxSteps`。

### `BacktestCreateRequest`（`api.py:180`）
`name="专业回测任务"`, `config_snapshot: dict (alias configSnapshot)`。
`config_snapshot` 里被读取的键（`build_backtest_task` `api.py:1197`）：
`strategy.strategyId`、`dataset.{symbol,timeframe|interval,startTime|dataStartTime,endTime|dataEndTime,dataSource}`、`capital.initialBalance`。

---

## 4. Binance 公共 REST 网关

`BinancePublicRestGateway`（`binance_gateway.py:93`），`@dataclass(slots=True)`：

- `base_urls` 默认 `(data-api.binance.vision, api.binance.com)`；`get_json` 逐个尝试，**首个成功即返回**并记录 `_last_base_url`（`binance_gateway.py:104`）。
- 每次请求前调 `ensure_binance_no_proxy()`，且 `httpx.AsyncClient(proxy=None)` 显式禁代理。
- `timeout=15`，`User-Agent="liang-workbench/0.1"`。
- 已封装方法：`exchange_info, klines, ui_klines, depth, agg_trades, recent_trades, avg_price, ticker_24hr, ticker_price, book_ticker`。
  - **注意**：`ui_klines/recent_trades/avg_price/ticker_price/book_ticker` 网关已有方法，但**未必都接了 REST 路由**——见覆盖清单的 "next"。
- 工厂：`public_rest_gateway()`（`binance_gateway.py:187`）。

`BINANCE_INTERFACE_COVERAGE`（`binance_gateway.py:17`）是「已实现 / next」的结构化清单，也是 `/api/binance/coverage` 的数据源，需与实际路由保持同步。

---

## 5. Demo 客户端构建与序列化

- `build_client(require_credentials)`（`cli.py:34`）：`load_dotenv()` → 读两个 env → 缺失且 require 时抛 `ConfigError`
  → `ConfigurationRestAPI(base_path=DEMO_REST_BASE_URL, timeout=5000)` → `Spot(config_rest_api=...)`。
- `response_payload(response)`（`cli.py:56`）：统一包成 `{baseUrl, status, data, rateLimits}`，`data` 经 `to_jsonable`。
- `to_jsonable(value)`（`cli.py:66`）：递归把 SDK 模型/枚举/集合转成纯 JSON，剔除 `additional_properties`、`one_of_schemas`。

---

## 6. 规范化函数（Binance 原始 → 稳定 DTO）

集中在 `api.py:439-701`，**前端字段名以这些函数输出为准**：

| 函数 | 输出（关键字段） |
|---|---|
| `normalize_kline_row` (`:476`) | `{time,open,high,low,close,volume,...}`（`time` 为秒级，供 lightweight-charts） |
| `normalize_depth_snapshot` (`:510`) / `normalize_depth_event` (`:497`) | `{symbol,bids:[{price,quantity}],asks:[...]}` |
| `normalize_kline_event` (`:520`) | WS 单根 K 线 |
| `normalize_trade_event` (`:538`) / `normalize_agg_trade` (`:551`) | `{price,quantity,time,isBuyerMaker,tradeId,...}` |
| `normalize_ticker24` (`:564`) | `{lastPrice,priceChangePercent,highPrice,lowPrice,volume,quoteVolume,...}` |
| `normalize_exchange_symbol` (`:576`) / `normalize_symbol_trading_rules` (`:585`) | `{symbol,priceFilter:{tickSize},lotSize:{stepSize,minQty},marketLotSize,notional:{minNotional},baseAssetPrecision,quoteAssetPrecision}` |
| `normalize_market_symbol_listing` (`:627`) | 交易对列表项 |
| `normalize_order_item` (`:643`) | 订单项 |
| `normalize_trade_history_item` (`:681`) | 成交历史项 |

> **改这些函数 = 改前端契约**。加字段安全，改名/删字段要同步 `App.vue` 与回测组件。

---

## 7. 启动与运行

```powershell
# 装依赖（Python 3.14 需 HftBacktest 变通，见 README.md）
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 起后端
.\.venv\Scripts\python.exe -m uvicorn spot_mvp.api:app --host 127.0.0.1 --port 8000

# CLI 自测
.\.venv\Scripts\python.exe -m spot_mvp ping
.\.venv\Scripts\python.exe -m spot_mvp ticker --symbol BTCUSDT
```

**【验收】** 后端起来后：`GET http://127.0.0.1:8000/api/health` 应回 `status:"ok"`；
若 `credentials.apiKey=false`，说明 env 没配好——账户/订单类接口会 `ConfigError`，行情类不受影响。

---

## 8. 测试【现状】

- `tests/test_api.py`（929 行）：FastAPI 路由测试。
- `tests/test_backtest_helpers.py`（323 行）：回测辅助函数测试。
- 跑：`.\.venv\Scripts\python.exe -m pytest`（配置见 `pytest.ini`，临时文件落 `.tmp/pytest`）。
- **【验收】** 改后端后 `pytest` 必须全绿；新增路由应补对应测试。

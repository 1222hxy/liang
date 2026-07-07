<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { CandlestickSeries, HistogramSeries, LineSeries, createChart } from 'lightweight-charts'
import {
  Activity,
  AlertTriangle,
  ArrowDown,
  ArrowUpDown,
  ArrowUp,
  BarChart3,
  ChartCandlestick,
  CircleQuestionMark,
  CircleUserRound,
  ChevronDown,
  ChevronRight,
  Database,
  FileText,
  Globe,
  LayoutGrid,
  LogOut,
  Maximize2,
  RefreshCw,
  Search,
  Send,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Star,
  SunMedium,
  TrendingUp,
  Wallet,
  WalletCards,
  Wifi,
  WifiOff,
} from '@lucide/vue'
import { apiGet, apiPost, apiPut } from './api'
import BacktestWorkbench from './components/backtest/BacktestWorkbench.vue'
import FuturesWorkbench from './components/futures/FuturesWorkbench.vue'

const intervals = ['1m', '5m', '15m', '1h', '4h', '1d']
const quoteAssets = ['USDT', 'USDC', 'FDUSD', 'BTC', 'ETH', 'BNB']
const popularSymbols = ['BTCUSDT', 'ETHUSDT', 'BNBUSDT', 'SOLUSDT', 'XRPUSDT', 'DOGEUSDT']
const MARKET_LIST_ROW_COUNT = 18
const MARKET_TRADE_ROW_COUNT = 24
const FAVORITES_STORAGE_KEY = 'liang.market.favorites'
const marketCategoryTabs = [
  { id: 'all', label: '全部', enabled: true },
  { id: 'favorites', label: '收藏', enabled: true },
  { id: 'bStocks', label: 'bStocks', enabled: false },
  { id: 'tCommodities', label: 'tCommodities', enabled: false },
  { id: 'Solana', label: 'Solana', enabled: false },
  { id: 'RWA', label: 'RWA', enabled: false },
]
const marketQuoteTabs = [
  { id: 'USDT', enabled: true },
  { id: 'USDC', enabled: true },
  { id: 'U', enabled: false },
  { id: 'FDUSD', enabled: true },
  { id: 'USD1', enabled: false },
  { id: 'USD', enabled: false },
  { id: 'BNB', enabled: true },
  { id: 'BTC', enabled: true },
]
const orderTabs = [
  { id: 'open', label: '当前委托' },
  { id: 'history', label: '历史委托' },
  { id: 'assets', label: '持有币种' },
  { id: 'trades', label: '历史成交' },
  { id: 'funds', label: '个人资金池' },
]
const navItems = [
  { id: 'dashboard', label: '总览', icon: BarChart3 },
  { id: 'market', label: '行情', icon: ChartCandlestick },
  { id: 'futures', label: '合约', icon: TrendingUp },
  { id: 'backtests', label: '回测', icon: Database },
  { id: 'orders', label: 'Demo 订单', icon: Send },
  { id: 'settings', label: '设置', icon: ShieldCheck },
]
const navItemIds = new Set(navItems.map((item) => item.id))

const activeView = ref(initialActiveView())
const loading = reactive({
  health: false,
  ticker: false,
  market: false,
  balances: false,
  orders: false,
  reports: false,
  strategy: false,
  order: false,
})
const error = ref('')
const health = ref(null)
const ticker = ref(null)
const balances = ref([])
const openOrders = ref([])
const orderHistory = ref([])
const tradeHistory = ref([])
const activeOrderTab = ref('open')
const reports = ref([])
const selectedReport = ref(null)
const reportSummary = ref(null)
const orderResult = ref(null)
const orderError = ref('')
const fundPool = ref({ items: [], totals: {} })

const symbol = ref('BTCUSDT')
const marketSymbolInput = ref('BTCUSDT')
const marketQuoteAsset = ref('USDT')
const marketSymbols = ref([])
const marketInterval = ref('1m')
const chartMode = ref('basic')
const marketTradeTab = ref('latest')
const activeMarketCategory = ref('all')
const favoriteSymbols = ref(loadFavoriteSymbols())
const orderBookDisplay = ref('split')
const orderBookPrecision = ref(0.01)
const chartExpanded = ref(false)
const showMarketOrderTicket = ref(defaultShowMarketOrderTicket())
const marketStatus = ref('idle')
const marketError = ref('')
const marketBookStatus = ref('idle')
const marketKlineStatus = ref('idle')
const marketBookError = ref('')
const marketKlineError = ref('')
const marketTicker24 = ref(null)
const marketSymbolInfo = ref(null)
const marketCandles = ref([])
const latestTrade = ref(null)
const recentTrades = ref([])
const orderBook = reactive({ bids: [], asks: [] })
const chartEl = ref(null)
let chart = null
let candleSeries = null
let volumeSeries = null
let ma7Series = null
let ma25Series = null
let ma99Series = null
let resizeObserver = null
let chartResizeFrame = 0
let chartSize = { width: 0, height: 0 }
const marketStreamState = {
  book: {
    socket: null,
    reconnectTimer: null,
    reconnectAttempt: 0,
    manuallyClosed: false,
    status: marketBookStatus,
    error: marketBookError,
  },
  kline: {
    socket: null,
    reconnectTimer: null,
    reconnectAttempt: 0,
    manuallyClosed: false,
    status: marketKlineStatus,
    error: marketKlineError,
  },
}
let marketStarted = false

const backtestForm = reactive({
  data: 'data/hft/BTCUSDT-quick-feed.npz',
  output: 'reports/BTCUSDT-tiny-maker-web.npz',
  tickSize: 0.01,
  lotSize: 0.00001,
  makerFee: 0.001,
  takerFee: 0.001,
  orderQty: 0.0001,
  intervalNs: 1000000000,
  maxSteps: 1000,
})

function initialActiveView() {
  const queryView = new URLSearchParams(window.location.search).get('view')
  const hashView = window.location.hash.replace(/^#\/?/, '')
  const requestedView = queryView || hashView
  return navItemIds.has(requestedView) ? requestedView : 'dashboard'
}

function defaultShowMarketOrderTicket() {
  return typeof window === 'undefined' ? true : window.innerWidth >= 1280
}

function loadFavoriteSymbols() {
  if (typeof window === 'undefined') return new Set()
  try {
    const values = JSON.parse(window.localStorage.getItem(FAVORITES_STORAGE_KEY) || '[]')
    if (!Array.isArray(values)) return new Set()
    return new Set(values.map((item) => String(item).toUpperCase()).filter(Boolean))
  } catch {
    return new Set()
  }
}

function saveFavoriteSymbols(values) {
  if (typeof window === 'undefined') return
  window.localStorage.setItem(FAVORITES_STORAGE_KEY, JSON.stringify([...values].sort()))
}

const orderBookPrecisions = [0.01, 0.1, 1, 10]
const orderTicketTypes = [
  { id: 'limit', label: '限价', enabled: true },
  { id: 'market', label: '市价', enabled: true },
  { id: 'stop', label: '止盈止损', enabled: false },
]
const ticketType = ref('limit')
const orderTicketMarks = [0, 25, 50, 75, 100]
const buyTicket = reactive({ price: '', quantity: '', amount: '', percent: 0 })
const sellTicket = reactive({ price: '', quantity: '', amount: '', percent: 0 })
const orderForm = reactive({
  symbol: 'BTCUSDT',
  side: 'BUY',
  type: 'MARKET',
  quantity: '',
  quoteOrderQty: 20,
  price: '',
  timeInForce: '',
  confirm: false,
})

const latestReport = computed(() => reports.value[0] || null)
const tickerPrice = computed(() => ticker.value?.data?.price ?? '--')
const marketPair = computed(() => splitSymbol(symbol.value))
const marketDisplaySymbol = computed(() =>
  marketPair.value.quote ? `${marketPair.value.base}/${marketPair.value.quote}` : symbol.value,
)
const marketBaseAsset = computed(() => marketPair.value.base || 'Base')
const marketQuote = computed(() => marketPair.value.quote || marketQuoteAsset.value || 'Quote')
const marketPrice = computed(() => latestTrade.value?.price ?? marketTicker24.value?.lastPrice ?? tickerPrice.value)
const marketNumericPrice = computed(() => {
  const value = Number(marketPrice.value)
  return Number.isFinite(value) && value > 0 ? value : 0
})
const marketTradingRules = computed(() => marketSymbolInfo.value || {})
const priceTickSize = computed(() => Number(marketTradingRules.value.priceFilter?.tickSize || 0.01))
const quantityStepSize = computed(() =>
  Number(
    marketTradingRules.value.marketLotSize?.stepSize ||
      marketTradingRules.value.lotSize?.stepSize ||
      0.00001,
  ),
)
const minOrderQuantity = computed(() =>
  Number(
    marketTradingRules.value.marketLotSize?.minQty ||
      marketTradingRules.value.lotSize?.minQty ||
      0,
  ),
)
const minOrderNotional = computed(() => Number(marketTradingRules.value.notional?.minNotional || 0))
const baseAssetPrecision = computed(() => Number(marketTradingRules.value.baseAssetPrecision ?? 8))
const quoteAssetPrecision = computed(() => Number(marketTradingRules.value.quoteAssetPrecision ?? 8))
const quoteAmountStep = computed(() => 10 ** -Math.min(quoteAssetPrecision.value, 8))
const priceDisplayDigits = computed(() => clampDigits(stepPrecision(priceTickSize.value), 2, 8))
const quantityDisplayDigits = computed(() => clampDigits(stepPrecision(quantityStepSize.value), 0, 8))
const baseBalance = computed(() => assetBalance(marketBaseAsset.value))
const quoteBalance = computed(() => assetBalance(marketQuote.value))
const isLimitTicket = computed(() => ticketType.value === 'limit')
const effectiveBuyPrice = computed(() =>
  isLimitTicket.value ? toPositiveNumber(buyTicket.price) : marketNumericPrice.value,
)
const effectiveSellPrice = computed(() =>
  isLimitTicket.value ? toPositiveNumber(sellTicket.price) : marketNumericPrice.value,
)
const buyOrderQuantity = computed(() => {
  if (isLimitTicket.value) return roundDownStep(toPositiveNumber(buyTicket.quantity), quantityStepSize.value)
  return marketNumericPrice.value > 0
    ? roundDownStep(toPositiveNumber(buyTicket.amount) / marketNumericPrice.value, quantityStepSize.value)
    : 0
})
const buyOrderAmount = computed(() => {
  if (isLimitTicket.value) {
    return roundDownPrecision(effectiveBuyPrice.value * buyOrderQuantity.value, quoteAssetPrecision.value)
  }
  return roundDownPrecision(toPositiveNumber(buyTicket.amount), quoteAssetPrecision.value)
})
const sellOrderQuantity = computed(() => roundDownStep(toPositiveNumber(sellTicket.quantity), quantityStepSize.value))
const sellOrderAmount = computed(() =>
  roundDownPrecision(effectiveSellPrice.value * sellOrderQuantity.value, quoteAssetPrecision.value),
)
const buyValidation = computed(() => evaluateTicket('BUY'))
const sellValidation = computed(() => evaluateTicket('SELL'))
const quickBuyReady = computed(() => buyValidation.value.ok)
const quickSellReady = computed(() => sellValidation.value.ok)
const marketTickerStats = computed(() => [
  { label: '24h涨跌', value: `${formatNumber(marketTicker24.value?.priceChangePercent, 2)}%`, class: marketChangeClass.value },
  { label: '24h最高价', value: formatPrice(marketTicker24.value?.highPrice) },
  { label: '24h最低价', value: formatPrice(marketTicker24.value?.lowPrice) },
  { label: `24h 成交量(${marketBaseAsset.value})`, value: formatNumber(marketTicker24.value?.volume, 2) },
  { label: '24h 成交额', value: formatNumber(marketTicker24.value?.quoteVolume, 0) },
  { label: '市场标签', value: '交付', class: 'text-amber-soft' },
])
const marketChangeClass = computed(() => {
  const value = Number(marketTicker24.value?.priceChangePercent ?? 0)
  if (value > 0) return 'text-emerald-700'
  if (value < 0) return 'text-rose-700'
  return 'text-slate-700'
})
const nonzeroBalanceCount = computed(() => balances.value.length)
const totalFreeAssets = computed(() =>
  balances.value.reduce((total, item) => total + Number(item.free || 0), 0),
)
const credentialsReady = computed(
  () => Boolean(health.value?.credentials?.apiKey) && Boolean(health.value?.credentials?.apiSecret),
)
const pnlClass = computed(() => {
  const value = Number(reportSummary.value?.final_equity ?? 0)
  if (value > 0) return 'text-emerald-700'
  if (value < 0) return 'text-rose-700'
  return 'text-slate-900'
})
const backtestMetricCards = computed(() => [
  {
    label: '净盈亏',
    value: formatNumber(reportSummary.value?.net_pnl ?? reportSummary.value?.final_equity, 6),
    class: pnlClass.value,
  },
  {
    label: '最大回撤',
    value: formatNumber(reportSummary.value?.max_drawdown, 6),
    hint: formatPercent(reportSummary.value?.max_drawdown_pct),
  },
  {
    label: '胜率',
    value: formatPercent(reportSummary.value?.win_rate),
    hint: `${reportSummary.value?.win_steps ?? '--'} / ${reportSummary.value?.trade_steps ?? '--'} 个交易步`,
  },
  {
    label: '单笔盈亏',
    value: formatNumber(reportSummary.value?.pnl_per_trade, 8),
  },
  {
    label: '交易笔数',
    value: reportSummary.value?.num_trades ?? '--',
    hint: `${reportSummary.value?.records ?? '--'} 条记录`,
  },
  {
    label: '最大持仓',
    value: formatNumber(reportSummary.value?.max_abs_position, 8),
    hint: `期末 ${formatNumber(reportSummary.value?.final_position, 8)}`,
  },
])
const maxVisibleDepthRows = computed(() => (orderBookDisplay.value === 'split' ? 12 : 24))
const groupedAskRows = computed(() =>
  groupDepthRows([...orderBook.asks].reverse(), 'ask', orderBookPrecision.value).slice(0, maxVisibleDepthRows.value),
)
const groupedBidRows = computed(() =>
  groupDepthRows(orderBook.bids, 'bid', orderBookPrecision.value).slice(0, maxVisibleDepthRows.value),
)
const visibleBookMaxAmount = computed(() =>
  Math.max(
    1,
    ...groupedAskRows.value.map((row) => row.amount),
    ...groupedBidRows.value.map((row) => row.amount),
  ),
)
const askRows = computed(() => attachDepthBars(groupedAskRows.value, visibleBookMaxAmount.value))
const bidRows = computed(() => attachDepthBars(groupedBidRows.value, visibleBookMaxAmount.value))
const visibleAskRows = computed(() => padDepthRows(askRows.value, maxVisibleDepthRows.value, 'ask'))
const visibleBidRows = computed(() => padDepthRows(bidRows.value, maxVisibleDepthRows.value, 'bid'))
const spread = computed(() => {
  const ask = orderBook.asks[0]?.price
  const bid = orderBook.bids[0]?.price
  if (!ask || !bid) return null
  return ask - bid
})
const marketTrend = computed(() => {
  if (recentTrades.value.length >= 2) {
    const current = Number(recentTrades.value[0]?.price ?? 0)
    const previous = Number(recentTrades.value[1]?.price ?? 0)
    if (current > previous) return 1
    if (current < previous) return -1
  }
  const change = Number(marketTicker24.value?.priceChangePercent ?? 0)
  if (change > 0) return 1
  if (change < 0) return -1
  return 0
})
const marketPriceClass = computed(() => {
  if (marketTrend.value > 0) return 'text-[#2ebd85]'
  if (marketTrend.value < 0) return 'text-[#f6465d]'
  return 'text-slate-900'
})
const marketSymbolOptions = computed(() => marketSymbols.value.map((item) => item.symbol))
const filteredMarketSymbols = computed(() => {
  if (activeMarketCategory.value === 'favorites') {
    return marketSymbols.value.filter((item) => isFavoriteSymbol(item.symbol))
  }
  return marketSymbols.value
})
const rawMarketListRows = computed(() =>
  filteredMarketSymbols.value.slice(0, MARKET_LIST_ROW_COUNT).map((item) => ({
    ...item,
    display: formatSymbolPair(item.symbol, item.quoteAsset || marketQuoteAsset.value),
    price: item.symbol === symbol.value ? marketPrice.value : item.lastPrice,
    change:
      item.symbol === symbol.value
        ? marketTicker24.value?.priceChangePercent ?? item.priceChangePercent
        : item.priceChangePercent,
    favorite: isFavoriteSymbol(item.symbol),
  })),
)
const marketListRows = computed(() => padMarketRows(rawMarketListRows.value, MARKET_LIST_ROW_COUNT))
const marketListHasRows = computed(() => rawMarketListRows.value.length > 0)
const marketTopActions = [
  { id: 'account', icon: CircleUserRound, label: '账户' },
  { id: 'wallet', icon: WalletCards, label: '钱包' },
  { id: 'globe', icon: Globe, label: '语言' },
  { id: 'help', icon: CircleQuestionMark, label: '帮助' },
  { id: 'shield', icon: ShieldCheck, label: '安全' },
  { id: 'theme', icon: SunMedium, label: '主题' },
]
const rawMarketTradeRows = computed(() => {
  if (marketTradeTab.value === 'mine') {
    return tradeHistory.value.slice(0, MARKET_TRADE_ROW_COUNT).map((trade) => ({
      key: `mine-${trade.id}`,
      price: trade.price,
      quantity: trade.quantity,
      time: trade.date,
      isBuyerMaker: tradeSide(trade) !== 'BUY',
    }))
  }
  return recentTrades.value.slice(0, MARKET_TRADE_ROW_COUNT).map((trade) => ({
    key: `latest-${trade.tradeId}`,
    price: trade.price,
    quantity: trade.quantity,
    time: trade.time,
    isBuyerMaker: trade.isBuyerMaker,
  }))
})
const marketTradeRows = computed(() => padTradeRows(rawMarketTradeRows.value, MARKET_TRADE_ROW_COUNT))
const marketTradeHasRows = computed(() => rawMarketTradeRows.value.length > 0)
const marketTradeEmptyText = computed(() => {
  if (marketTradeTab.value === 'mine') {
    return credentialsReady.value ? '暂无我的成交' : '缺少 Demo API，无法读取我的成交'
  }
  return '等待成交流'
})
const chartHeightClass = computed(() =>
  chartExpanded.value ? 'h-[460px] sm:h-[600px] xl:h-[720px]' : 'h-[300px] sm:h-[380px] xl:h-[460px]',
)
const depthChart = computed(() => {
  const bids = orderBook.bids.slice(0, 42).reverse()
  const asks = orderBook.asks.slice(0, 42)
  const bidCum = cumulativeDepth(bids)
  const askCum = cumulativeDepth(asks)
  const max = Math.max(
    1,
    ...bidCum.map((item) => item.cumulative),
    ...askCum.map((item) => item.cumulative),
  )
  return {
    bidLine: depthSvgLine(bidCum, 36, 500, max),
    bidArea: depthSvgArea(bidCum, 36, 500, max),
    askLine: depthSvgLine(askCum, 500, 964, max),
    askArea: depthSvgArea(askCum, 500, 964, max),
    bidLabels: bidCum,
    askLabels: askCum,
    xLabels: depthPriceLabels(bidCum, askCum),
    yLabels: depthValueLabels(max),
  }
})
const hasDepthChart = computed(() => Boolean(depthChart.value.bidLine && depthChart.value.askLine))

onMounted(async () => {
  applyInitialViewFromUrl()
  await refreshAll()
  if (activeView.value === 'market') {
    await nextTick()
    await ensureMarketPage()
    return
  }
  if (activeView.value === 'orders') {
    await loadOrderWorkbench()
  }
})

onUnmounted(() => {
  stopMarketStream()
  destroyChart()
})

watch(activeView, async (view) => {
  if (view === 'market') {
    await nextTick()
    await ensureMarketPage()
  } else if (view === 'orders') {
    await loadOrderWorkbench()
  }
})

watch(ticketType, (mode) => {
  buyTicket.percent = 0
  sellTicket.percent = 0
  if (mode === 'limit') {
    if (marketNumericPrice.value > 0) {
      if (!toPositiveNumber(buyTicket.price)) buyTicket.price = String(marketNumericPrice.value)
      if (!toPositiveNumber(sellTicket.price)) sellTicket.price = String(marketNumericPrice.value)
    }
  } else {
    buyTicket.quantity = ''
    buyTicket.amount = ''
    sellTicket.quantity = ''
    sellTicket.amount = ''
  }
})

watch(marketNumericPrice, (price) => {
  if (price <= 0 || !isLimitTicket.value) return
  if (!toPositiveNumber(buyTicket.price)) buyTicket.price = String(price)
  if (!toPositiveNumber(sellTicket.price)) sellTicket.price = String(price)
})

async function refreshAll() {
  const tasks = [loadHealth(), loadReports()]
  if (activeView.value === 'dashboard' || activeView.value === 'market' || activeView.value === 'orders') {
    tasks.push(loadTicker())
  }
  await Promise.allSettled(tasks)
  if (credentialsReady.value && activeView.value !== 'backtests' && activeView.value !== 'settings') {
    await Promise.allSettled([loadBalances(), loadOpenOrders()])
  }
}

async function loadHealth() {
  return withLoading('health', async () => {
    health.value = await apiGet('/api/health')
  })
}

async function loadTicker() {
  return withLoading('ticker', async () => {
    ticker.value = await apiGet(`/api/market/ticker?symbol=${encodeURIComponent(symbol.value)}`)
  })
}

async function loadMarketTicker24() {
  marketTicker24.value = await apiGet(`/api/market/ticker24?symbol=${encodeURIComponent(symbol.value)}`)
}

async function loadMarketSymbolInfo() {
  marketSymbolInfo.value = await apiGet(`/api/market/symbol-info?symbol=${encodeURIComponent(symbol.value)}`)
}

async function loadMarketSymbols() {
  const payload = await apiGet(
    `/api/market/symbols?quoteAsset=${encodeURIComponent(marketQuoteAsset.value)}&limit=500`,
  )
  marketSymbols.value = payload.symbols || []
}

async function ensureMarketPage() {
  marketSymbolInput.value = symbol.value
  if (chartMode.value !== 'depth') {
    await nextTick()
    initChart()
  }
  if (!marketStarted) {
    marketStarted = true
    await Promise.allSettled([
      loadMarketSymbols(),
      loadMarketSymbolInfo(),
      credentialsReady.value ? loadBalances() : Promise.resolve(),
      reloadMarket({ resetBook: true, resetTrades: true, resetTicker: true }),
    ])
    return
  }
  const tasks = []
  if (!marketSymbols.value.length) tasks.push(loadMarketSymbols())
  if (!marketSymbolInfo.value || marketSymbolInfo.value.symbol !== symbol.value) tasks.push(loadMarketSymbolInfo())
  if (credentialsReady.value && !balances.value.length) tasks.push(loadBalances())
  if (!marketCandles.value.length) tasks.push(loadMarketKlines())
  if (!marketTicker24.value) tasks.push(loadMarketTicker24())
  if (tasks.length) await Promise.allSettled(tasks)
  ensureMarketStream('book')
  ensureMarketStream('kline')
}

async function reloadMarket(options = {}) {
  const {
    resetBook = true,
    resetTrades = true,
    resetTicker = false,
    restartBook = true,
    restartKline = true,
    reloadTicker = true,
    reloadKlines = true,
  } = options
  if (restartBook) stopMarketStream('book')
  if (restartKline) stopMarketStream('kline')
  resetMarketData({ resetBook, resetTrades, resetTicker })
  await withLoading('market', async () => {
    const tasks = []
    if (reloadKlines) tasks.push(loadMarketKlines())
    if (reloadTicker) tasks.push(loadMarketTicker24())
    tasks.push(loadMarketSymbolInfo())
    tasks.push(loadMarketDepthSnapshot(), loadMarketRecentTrades())
    if (tasks.length) await Promise.all(tasks)
    if (restartBook) {
      connectMarketStream('book')
    } else {
      ensureMarketStream('book')
    }
    if (restartKline) {
      connectMarketStream('kline')
    } else {
      ensureMarketStream('kline')
    }
  })
}

async function loadMarketKlines() {
  const payload = await apiGet(
    `/api/market/klines?symbol=${encodeURIComponent(symbol.value)}&interval=${encodeURIComponent(marketInterval.value)}&limit=500`,
  )
  const candles = (payload.klines || []).map(toChartCandle)
  marketCandles.value = candles
  syncMarketChartSeries(candles)
  chart?.timeScale().fitContent()
}

async function loadMarketDepthSnapshot() {
  const payload = await apiGet(`/api/market/depth?symbol=${encodeURIComponent(symbol.value)}&limit=100`)
  orderBook.bids = payload.bids || []
  orderBook.asks = payload.asks || []
}

async function loadMarketRecentTrades() {
  const payload = await apiGet(`/api/market/recent-trades?symbol=${encodeURIComponent(symbol.value)}&limit=40`)
  recentTrades.value = payload.trades || []
  latestTrade.value = recentTrades.value[0] || null
}

async function setChartMode(mode) {
  if (chartMode.value === mode) return
  chartMode.value = mode
  if (mode !== 'depth') {
    await nextTick()
    initChart()
    if (marketCandles.value.length) {
      syncMarketChartSeries(marketCandles.value)
      chart?.timeScale().fitContent()
    }
    chart?.resize?.(chartEl.value.clientWidth, chartEl.value.clientHeight)
  }
}

function toggleChartExpanded() {
  chartExpanded.value = !chartExpanded.value
  if (chartExpanded.value) {
    showMarketOrderTicket.value = false
  }
  nextTick(() => {
    if (!chartEl.value) return
    chart?.resize(chartEl.value.clientWidth, chartEl.value.clientHeight)
    if (marketCandles.value.length) {
      syncMarketChartSeries(marketCandles.value)
      chart?.timeScale().fitContent()
    }
  })
}

function toggleOrderTicketVisibility() {
  showMarketOrderTicket.value = !showMarketOrderTicket.value
}

async function setMarketTradeTab(tab) {
  if (marketTradeTab.value === tab) return
  marketTradeTab.value = tab
  if (tab === 'mine' && credentialsReady.value && !tradeHistory.value.length) {
    await loadTradeHistory()
  }
}

function applyMarketSymbol() {
  const nextSymbol = marketSymbolInput.value.trim().toUpperCase()
  if (!nextSymbol) return
  if (symbol.value === nextSymbol) return
  symbol.value = nextSymbol
  orderForm.symbol = nextSymbol
  resetTicketInputs('BUY')
  resetTicketInputs('SELL')
  buyTicket.price = ''
  sellTicket.price = ''
  loadTicker()
  if (activeView.value === 'market') {
    reloadMarket({ resetBook: true, resetTrades: true, resetTicker: true })
  }
}

function selectMarketSymbol(nextSymbol) {
  marketSymbolInput.value = nextSymbol
  applyMarketSymbol()
}

function isFavoriteSymbol(value) {
  return favoriteSymbols.value.has(String(value || '').toUpperCase())
}

function toggleFavoriteSymbol(value) {
  const normalized = String(value || symbol.value || '').toUpperCase()
  if (!normalized) return
  const next = new Set(favoriteSymbols.value)
  if (next.has(normalized)) {
    next.delete(normalized)
  } else {
    next.add(normalized)
  }
  favoriteSymbols.value = next
  saveFavoriteSymbols(next)
}

async function setMarketQuoteAsset(asset) {
  if (marketQuoteAsset.value === asset) return
  marketQuoteAsset.value = asset
  if (!marketSymbols.value.length || activeView.value === 'market') {
    await withLoading('market', loadMarketSymbols)
  }
}

function setMarketInterval(interval) {
  if (marketInterval.value === interval) return
  marketInterval.value = interval
  if (activeView.value === 'market') {
    reloadMarket({
      resetBook: false,
      resetTrades: false,
      resetTicker: false,
      restartBook: false,
      restartKline: true,
      reloadTicker: false,
      reloadKlines: true,
    })
  }
}

function initChart() {
  if (chart || !chartEl.value) return
  chart = createChart(chartEl.value, {
    autoSize: false,
    height: 520,
    layout: {
      background: { color: '#ffffff' },
      textColor: '#707a8a',
      fontFamily: 'BinanceNova, Arial, Helvetica Neue, sans-serif',
      attributionLogo: false,
    },
    grid: {
      vertLines: { color: '#f1f3f5' },
      horzLines: { color: '#f1f3f5' },
    },
    rightPriceScale: {
      borderColor: '#eaecef',
      scaleMargins: { top: 0.08, bottom: 0.30 },
    },
    timeScale: {
      borderColor: '#eaecef',
      timeVisible: true,
      secondsVisible: false,
    },
    crosshair: { mode: 1 },
  })
  candleSeries = chart.addSeries(CandlestickSeries, {
    upColor: '#0ecb81',
    downColor: '#f6465d',
    borderUpColor: '#0ecb81',
    borderDownColor: '#f6465d',
    wickUpColor: '#0ecb81',
    wickDownColor: '#f6465d',
  })
  ma7Series = chart.addSeries(LineSeries, {
    color: '#f0b90b',
    lineWidth: 1,
    priceLineVisible: false,
    lastValueVisible: false,
  })
  ma25Series = chart.addSeries(LineSeries, {
    color: '#e052b5',
    lineWidth: 1,
    priceLineVisible: false,
    lastValueVisible: false,
  })
  ma99Series = chart.addSeries(LineSeries, {
    color: '#7d3ac1',
    lineWidth: 1,
    priceLineVisible: false,
    lastValueVisible: false,
  })
  volumeSeries = chart.addSeries(HistogramSeries, {
    priceFormat: { type: 'volume' },
    priceScaleId: 'volume',
    lastValueVisible: false,
    priceLineVisible: false,
  })
  chart.priceScale('volume').applyOptions({
    scaleMargins: { top: 0.78, bottom: 0 },
    borderVisible: false,
  })
  if (marketCandles.value.length) {
    syncMarketChartSeries(marketCandles.value)
  }
  resizeObserver = new ResizeObserver(() => {
    scheduleChartResize()
  })
  resizeObserver.observe(chartEl.value)
  scheduleChartResize()
}

function destroyChart() {
  if (chartResizeFrame) {
    cancelAnimationFrame(chartResizeFrame)
    chartResizeFrame = 0
  }
  chartSize = { width: 0, height: 0 }
  resizeObserver?.disconnect()
  resizeObserver = null
  chart?.remove()
  chart = null
  candleSeries = null
  volumeSeries = null
  ma7Series = null
  ma25Series = null
  ma99Series = null
}

function scheduleChartResize() {
  if (chartResizeFrame) return
  chartResizeFrame = requestAnimationFrame(() => {
    chartResizeFrame = 0
    if (!chart || !chartEl.value) return
    const width = Math.round(chartEl.value.clientWidth)
    const height = Math.round(chartEl.value.clientHeight)
    if (width <= 0 || height <= 0) return
    if (width === chartSize.width && height === chartSize.height) return
    chartSize = { width, height }
    chart.resize(width, height)
  })
}

function syncMarketChartSeries(candles) {
  candleSeries?.setData(candles)
  volumeSeries?.setData(toVolumeBars(candles))
  ma7Series?.setData(toMovingAverage(candles, 7))
  ma25Series?.setData(toMovingAverage(candles, 25))
  ma99Series?.setData(toMovingAverage(candles, 99))
}

function toVolumeBars(candles) {
  return candles.map((item) => ({
    time: item.time,
    value: Number(item.volume || 0),
    color: item.close >= item.open ? 'rgba(14, 203, 129, 0.70)' : 'rgba(246, 70, 93, 0.70)',
  }))
}

function toMovingAverage(candles, period) {
  const values = []
  let sum = 0
  for (let index = 0; index < candles.length; index += 1) {
    sum += Number(candles[index].close || 0)
    if (index >= period) {
      sum -= Number(candles[index - period].close || 0)
    }
    if (index >= period - 1) {
      values.push({
        time: candles[index].time,
        value: sum / period,
      })
    }
  }
  return values
}

function connectMarketStream(kind) {
  const stream = marketStreamState[kind]
  stream.manuallyClosed = false
  stream.status.value = 'connecting'
  stream.error.value = ''
  syncMarketStreamUi()
  const params = buildMarketStreamParams(kind)
  const wsProtocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const socket = new WebSocket(`${wsProtocol}//${window.location.host}/ws/market?${params}`)
  stream.socket = socket

  socket.onmessage = (event) => {
    let payload
    try {
      payload = JSON.parse(event.data)
    } catch (err) {
      stream.status.value = 'error'
      stream.error.value = err.message || 'Invalid market stream message.'
      syncMarketStreamUi()
      return
    }
    if (payload.type === 'status') {
      stream.status.value = payload.status
      stream.reconnectAttempt = 0
      stream.error.value = ''
      syncMarketStreamUi()
      return
    }
    if (payload.type === 'error') {
      stream.status.value = 'error'
      stream.error.value = payload.message || 'market stream error'
      syncMarketStreamUi()
      return
    }
    if (payload.type === 'depth' && kind === 'book') {
      orderBook.bids = payload.bids || []
      orderBook.asks = payload.asks || []
      return
    }
    if (payload.type === 'kline' && kind === 'kline') {
      const candle = toChartCandle(payload)
      const nextCandles = [...marketCandles.value]
      const index = nextCandles.findIndex((item) => item.time === candle.time)
      if (index >= 0) {
        nextCandles[index] = candle
      } else {
        nextCandles.push(candle)
      }
      marketCandles.value = nextCandles.slice(-600)
      syncMarketChartSeries(marketCandles.value)
      return
    }
    if (payload.type === 'trade' && kind === 'book') {
      latestTrade.value = payload
      recentTrades.value = [payload, ...recentTrades.value].slice(0, 40)
    }
  }
  socket.onerror = () => {
    stream.status.value = 'error'
    stream.error.value = 'WebSocket connection failed.'
    syncMarketStreamUi()
  }
  socket.onclose = () => {
    stream.socket = null
    if (!stream.manuallyClosed && marketStarted && activeView.value === 'market') {
      stream.status.value = 'reconnecting'
      syncMarketStreamUi()
      scheduleReconnect(kind)
      return
    }
    if (stream.status.value !== 'idle') {
      stream.status.value = 'closed'
    }
    syncMarketStreamUi()
  }
}

function ensureMarketStream(kind) {
  if (!marketStreamState[kind].socket) {
    connectMarketStream(kind)
  }
}

function scheduleReconnect(kind) {
  const stream = marketStreamState[kind]
  clearTimeout(stream.reconnectTimer)
  const delay = Math.min(10000, 1000 * 2 ** stream.reconnectAttempt)
  stream.reconnectAttempt += 1
  stream.reconnectTimer = setTimeout(() => {
    if (marketStarted && activeView.value === 'market') {
      connectMarketStream(kind)
    }
  }, delay)
}

function stopMarketStream(kind = null) {
  if (!kind) {
    stopMarketStream('book')
    stopMarketStream('kline')
    return
  }
  const stream = marketStreamState[kind]
  clearTimeout(stream.reconnectTimer)
  stream.reconnectTimer = null
  stream.manuallyClosed = true
  stream.reconnectAttempt = 0
  if (stream.socket) {
    stream.socket.onclose = null
    stream.socket.close()
    stream.socket = null
  }
  if (stream.status.value !== 'idle') {
    stream.status.value = 'closed'
  }
  stream.error.value = ''
  syncMarketStreamUi()
}

function resetMarketData({ resetBook = true, resetTrades = true, resetTicker = false } = {}) {
  if (resetTrades) {
    latestTrade.value = null
    recentTrades.value = []
  }
  if (resetBook) {
    orderBook.bids = []
    orderBook.asks = []
  }
  if (resetTicker) marketTicker24.value = null
}

function buildMarketStreamParams(kind) {
  const params = new URLSearchParams({
    symbol: symbol.value,
    interval: marketInterval.value,
    depth: '20',
  })
  if (kind === 'book') {
    params.set('includeDepth', 'true')
    params.set('includeTrades', 'true')
    params.set('includeKline', 'false')
  } else {
    params.set('includeDepth', 'false')
    params.set('includeTrades', 'false')
    params.set('includeKline', 'true')
  }
  return params
}

function syncMarketStreamUi() {
  const statuses = [marketBookStatus.value, marketKlineStatus.value]
  const errors = [marketBookError.value, marketKlineError.value].filter(Boolean)
  marketError.value = errors[0] || ''

  if (statuses.every((status) => status === 'live')) {
    marketStatus.value = 'live'
    return
  }
  if (statuses.some((status) => status === 'reconnecting')) {
    marketStatus.value = 'reconnecting'
    return
  }
  if (statuses.some((status) => status === 'connecting')) {
    marketStatus.value = 'connecting'
    return
  }
  if (statuses.some((status) => status === 'error')) {
    marketStatus.value = statuses.some((status) => status === 'live') ? 'partial' : 'error'
    return
  }
  if (statuses.every((status) => status === 'closed')) {
    marketStatus.value = 'closed'
    return
  }
  if (statuses.every((status) => status === 'idle')) {
    marketStatus.value = 'idle'
    return
  }
  marketStatus.value = statuses.find((status) => status && status !== 'idle') || 'idle'
}

function toChartCandle(item) {
  return {
    time: item.time,
    open: Number(item.open),
    high: Number(item.high),
    low: Number(item.low),
    close: Number(item.close),
    volume: Number(item.volume || 0),
  }
}

function groupDepthRows(rows, side, precision) {
  const prepared = []
  for (const row of rows) {
    const rawPrice = Number(row.price || 0)
    const quantity = Number(row.quantity || 0)
    if (!Number.isFinite(rawPrice) || !Number.isFinite(quantity) || rawPrice <= 0 || quantity <= 0) continue
    const price = normalizeBookPrice(rawPrice, precision, side)
    const notional = rawPrice * quantity
    const last = prepared.at(-1)
    if (last && last.price === price) {
      last.quantity += quantity
      last.amount += notional
      continue
    }
    prepared.push({
      price,
      quantity,
      amount: notional,
    })
  }
  return prepared.slice(0, 24)
}

function normalizeBookPrice(price, precision, side) {
  const step = Number(precision || 0.01)
  if (!Number.isFinite(step) || step <= 0) return Number(price)
  const scaled = price / step
  if (side === 'ask') return Number((Math.ceil(scaled - 1e-9) * step).toFixed(8))
  return Number((Math.floor(scaled + 1e-9) * step).toFixed(8))
}

function attachDepthBars(rows, maxAmount) {
  const base = Number(maxAmount || 1)
  return rows.map((row) => ({
    ...row,
    barPercent: Math.max(4, (row.amount / base) * 100),
  }))
}

function withCumulativeDepth(rows, side) {
  const result = rows.map((row) => ({ ...row }))
  let running = 0
  if (side === 'ask') {
    for (let index = result.length - 1; index >= 0; index -= 1) {
      running += Number(result[index].quantity || 0)
      result[index].cumulative = running
    }
  } else {
    for (let index = 0; index < result.length; index += 1) {
      running += Number(result[index].quantity || 0)
      result[index].cumulative = running
    }
  }
  return result
}

function attachCumulativeBars(rows, maxCumulative) {
  const base = Number(maxCumulative) > 0 ? Number(maxCumulative) : 1
  return rows.map((row) => ({
    ...row,
    barPercent: Math.min(100, Math.max(2, (Number(row.cumulative || 0) / base) * 100)),
  }))
}

function cumulativeDepth(rows) {
  let cumulative = 0
  return rows.map((row) => {
    cumulative += Number(row.quantity || 0)
    return {
      price: Number(row.price || 0),
      quantity: Number(row.quantity || 0),
      cumulative,
    }
  })
}

function depthSvgLine(rows, startX, endX, max) {
  if (!rows.length) return ''
  const points = rows.map((row, index) => {
    const x = startX + (index / Math.max(1, rows.length - 1)) * (endX - startX)
    const y = 330 - (row.cumulative / max) * 245
    return `${x.toFixed(1)},${y.toFixed(1)}`
  })
  return points.join(' ')
}

function depthSvgArea(rows, startX, endX, max) {
  const line = depthSvgLine(rows, startX, endX, max)
  if (!line) return ''
  return `${startX},330 ${line} ${endX},330`
}

function splitSymbol(value) {
  const normalized = String(value || '').toUpperCase()
  const quote = quoteAssets.find((asset) => normalized.endsWith(asset))
  if (!quote) return { base: normalized, quote: '' }
  return {
    base: normalized.slice(0, -quote.length),
    quote,
  }
}

function assetBalance(asset) {
  const normalized = String(asset || '').toUpperCase()
  const item = balances.value.find((balance) => String(balance.asset || '').toUpperCase() === normalized)
  return {
    free: Number(item?.free || 0),
    locked: Number(item?.locked || 0),
  }
}

function roundDownStep(value, step) {
  const number = Number(value)
  const size = Number(step)
  if (!Number.isFinite(number) || number <= 0) return 0
  if (!Number.isFinite(size) || size <= 0) return number
  const precision = Math.min(stepPrecision(size), 12)
  const scale = 10 ** precision
  const scaledStep = Math.round(size * scale)
  if (scaledStep <= 0) return number
  const units = Math.floor((number * scale) / scaledStep + 1e-9)
  return Number(((units * scaledStep) / scale).toFixed(precision))
}

function roundDownPrecision(value, precision) {
  const number = Number(value)
  const digits = Number(precision)
  if (!Number.isFinite(number) || number <= 0) return 0
  if (!Number.isFinite(digits) || digits < 0) return number
  const safeDigits = Math.min(digits, 12)
  const scale = 10 ** safeDigits
  const units = Math.floor(number * scale + 1e-9)
  return Number((units / scale).toFixed(safeDigits))
}

function stepPrecision(step) {
  const text = String(step)
  if (text.includes('e-')) return Number(text.split('e-')[1])
  const [, decimals = ''] = text.split('.')
  return decimals.replace(/0+$/, '').length
}

function formatSymbolPair(value, quote) {
  const normalized = String(value || '').toUpperCase()
  const suffix = String(quote || '').toUpperCase()
  if (suffix && normalized.endsWith(suffix)) {
    return `${normalized.slice(0, -suffix.length)}/${suffix}`
  }
  const pair = splitSymbol(normalized)
  return pair.quote ? `${pair.base}/${pair.quote}` : normalized
}

function padDepthRows(rows, count, side) {
  const visibleRows = rows.slice(0, count)
  if (visibleRows.length >= count) return visibleRows
  return [
    ...visibleRows,
    ...Array.from({ length: count - visibleRows.length }, (_, index) => ({
      key: `${side}-placeholder-${index}`,
      placeholder: true,
      price: null,
      quantity: null,
      amount: null,
      barPercent: 0,
    })),
  ]
}

function padMarketRows(rows, count) {
  const visibleRows = rows.slice(0, count)
  if (visibleRows.length >= count) return visibleRows
  return [
    ...visibleRows,
    ...Array.from({ length: count - visibleRows.length }, (_, index) => ({
      symbol: `placeholder-${index}`,
      display: '',
      price: null,
      change: null,
      favorite: false,
      placeholder: true,
    })),
  ]
}

function padTradeRows(rows, count) {
  const visibleRows = rows.slice(0, count)
  if (visibleRows.length >= count) return visibleRows
  return [
    ...visibleRows,
    ...Array.from({ length: count - visibleRows.length }, (_, index) => ({
      key: `trade-placeholder-${index}`,
      price: null,
      quantity: null,
      time: null,
      isBuyerMaker: false,
      placeholder: true,
    })),
  ]
}

function depthPriceLabels(bids, asks) {
  const prices = [...bids, ...asks].map((item) => item.price).filter((item) => Number.isFinite(item))
  if (!prices.length) return []
  const min = Math.min(...prices)
  const max = Math.max(...prices)
  const step = (max - min) / 5 || 1
  return Array.from({ length: 6 }, (_, index) => ({
    left: `${8 + index * 17}%`,
    value: min + step * index,
  }))
}

function depthValueLabels(max) {
  return Array.from({ length: 6 }, (_, index) => max - (max / 5) * index)
}

async function loadBalances() {
  return withLoading('balances', async () => {
    const payload = await apiGet('/api/account/balances?nonzero_only=true')
    balances.value = payload.balances || []
  })
}

async function loadOpenOrders() {
  return withLoading('orders', async () => {
    const payload = await apiGet(`/api/orders/open?symbol=${encodeURIComponent(orderForm.symbol || symbol.value)}`)
    openOrders.value = payload.data || []
  })
}

async function loadOrderHistory() {
  return withLoading('orders', async () => {
    const payload = await apiGet(`/api/orders/history?symbol=${encodeURIComponent(orderForm.symbol || symbol.value)}&limit=100`)
    orderHistory.value = payload.data || []
  })
}

async function loadTradeHistory() {
  return withLoading('orders', async () => {
    const payload = await apiGet(`/api/orders/trades?symbol=${encodeURIComponent(orderForm.symbol || symbol.value)}&limit=100`)
    tradeHistory.value = payload.data || []
  })
}

async function loadFundPool() {
  return withLoading('orders', async () => {
    fundPool.value = await apiGet('/api/fund-pool')
  })
}

async function loadOrderWorkbench() {
  loading.orders = true
  orderError.value = ''
  try {
    const fundResult = await apiGet('/api/fund-pool').catch((err) => {
      orderError.value = err.message || String(err)
      return null
    })
    if (fundResult) fundPool.value = fundResult

    if (!credentialsReady.value) {
      balances.value = []
      openOrders.value = []
      orderHistory.value = []
      tradeHistory.value = []
      orderError.value = '缺少 Binance Demo API Key/Secret，当前委托、历史委托、持有币种、历史成交暂不可用。'
      return
    }

    const selectedSymbol = encodeURIComponent(orderForm.symbol || symbol.value)
    const results = await Promise.allSettled([
      apiGet('/api/account/balances?nonzero_only=true'),
      apiGet(`/api/orders/open?symbol=${selectedSymbol}`),
      apiGet(`/api/orders/history?symbol=${selectedSymbol}&limit=100`),
      apiGet(`/api/orders/trades?symbol=${selectedSymbol}&limit=100`),
    ])

    if (results[0].status === 'fulfilled') balances.value = results[0].value.balances || []
    if (results[1].status === 'fulfilled') openOrders.value = results[1].value.data || []
    if (results[2].status === 'fulfilled') orderHistory.value = results[2].value.data || []
    if (results[3].status === 'fulfilled') tradeHistory.value = results[3].value.data || []

    const failures = results
      .filter((result) => result.status === 'rejected')
      .map((result) => result.reason?.message || String(result.reason))
    if (failures.length) {
      orderError.value = failures.join(' / ')
    }
  } finally {
    loading.orders = false
  }
}

async function loadReports() {
  return withLoading('reports', async () => {
    const payload = await apiGet('/api/backtests/reports')
    reports.value = payload.reports || []
    if (!selectedReport.value && reports.value.length) {
      selectReport(reports.value[0])
    }
  })
}

async function selectReport(report) {
  selectedReport.value = report
  await withLoading('reports', async () => {
    reportSummary.value = await apiGet(
      `/api/backtests/report?path=${encodeURIComponent(report.path)}&kind=${encodeURIComponent(report.kind)}`,
    )
  })
}

async function runTinyMaker() {
  await withLoading('strategy', async () => {
    reportSummary.value = await apiPost('/api/backtests/run-tiny-maker', { ...backtestForm })
    await loadReports()
  })
}

async function testOrder() {
  orderResult.value = null
  await withLoading('order', async () => {
    orderResult.value = await apiPost('/api/orders/test', normalizeOrder(false))
  })
}

async function placeDemoOrder() {
  orderResult.value = null
  await withLoading('order', async () => {
    orderResult.value = await apiPost('/api/orders/place', normalizeOrder(true))
    await loadOrderWorkbench()
  })
}

async function cancelAllOpenOrders() {
  orderResult.value = null
  await withLoading('order', async () => {
    orderResult.value = await apiPost('/api/orders/cancel-all', {
      symbol: orderForm.symbol || symbol.value,
      recvWindow: 5000,
      confirm: orderForm.confirm,
    })
    await loadOrderWorkbench()
  })
}

async function placeQuickDemoOrder(side) {
  const validation = side === 'BUY' ? buyValidation.value : sellValidation.value
  if (!validation.ok) return
  orderResult.value = null
  await withLoading('order', async () => {
    orderResult.value = await apiPost('/api/orders/place', validation.payload)
    resetTicketInputs(side)
    await Promise.allSettled([loadBalances(), loadOrderWorkbench()])
  })
}

function toPositiveNumber(value) {
  const number = Number(value)
  return Number.isFinite(number) && number > 0 ? number : 0
}

function ticketOf(side) {
  return side === 'BUY' ? buyTicket : sellTicket
}

function evaluateTicket(side) {
  const isBuy = side === 'BUY'
  const price = isBuy ? effectiveBuyPrice.value : effectiveSellPrice.value
  const quantity = isBuy ? buyOrderQuantity.value : sellOrderQuantity.value
  const amount = isBuy ? buyOrderAmount.value : sellOrderAmount.value
  const payload = {
    symbol: symbol.value,
    side,
    confirm: orderForm.confirm,
    recvWindow: 5000,
  }
  if (isLimitTicket.value) {
    payload.type = 'LIMIT'
    payload.timeInForce = 'GTC'
    payload.price = roundDownStep(price, priceTickSize.value)
    payload.quantity = quantity
  } else if (isBuy) {
    payload.type = 'MARKET'
    payload.quoteOrderQty = amount
  } else {
    payload.type = 'MARKET'
    payload.quantity = quantity
  }

  const result = { ok: false, reason: '', payload }
  if (!credentialsReady.value) return { ...result, reason: '缺少 Demo API Key' }
  if (isLimitTicket.value && price <= 0) return { ...result, reason: '请输入价格' }
  if (marketNumericPrice.value <= 0) return { ...result, reason: '等待行情价' }
  if (quantity <= 0) return { ...result, reason: '请输入数量' }
  if (minOrderQuantity.value && quantity < minOrderQuantity.value) {
    return { ...result, reason: `数量需 ≥ ${formatNumber(minOrderQuantity.value, baseAssetPrecision.value)}` }
  }
  if (minOrderNotional.value && amount < minOrderNotional.value) {
    return { ...result, reason: `成交额需 ≥ ${formatNumber(minOrderNotional.value, 2)} ${marketQuote.value}` }
  }
  if (isBuy && amount > quoteBalance.value.free + 1e-12) {
    return { ...result, reason: `${marketQuote.value}余额不足` }
  }
  if (!isBuy && quantity > baseBalance.value.free + 1e-12) {
    return { ...result, reason: `${marketBaseAsset.value}余额不足` }
  }
  if (!orderForm.confirm) return { ...result, reason: '请勾选 Demo 确认' }
  return { ...result, ok: true }
}

function applyTicketPercent(side, percent) {
  const ticket = ticketOf(side)
  ticket.percent = percent
  const ratio = Number(percent || 0) / 100
  if (side === 'BUY') {
    const price = effectiveBuyPrice.value
    const budget = roundDownPrecision(quoteBalance.value.free * ratio, quoteAssetPrecision.value)
    if (isLimitTicket.value) {
      buyTicket.quantity = price > 0 ? String(roundDownStep(budget / price, quantityStepSize.value)) : ''
      buyTicket.amount = price > 0 ? String(roundDownPrecision(price * toPositiveNumber(buyTicket.quantity), quoteAssetPrecision.value)) : ''
    } else {
      buyTicket.amount = budget ? String(budget) : ''
    }
  } else {
    const qty = roundDownStep(baseBalance.value.free * ratio, quantityStepSize.value)
    sellTicket.quantity = qty ? String(qty) : ''
    sellTicket.amount = qty && effectiveSellPrice.value > 0 ? String(roundDownPrecision(effectiveSellPrice.value * qty, quoteAssetPrecision.value)) : ''
  }
}

function onTicketPriceInput(side) {
  const ticket = ticketOf(side)
  const price = toPositiveNumber(ticket.price)
  const qty = toPositiveNumber(ticket.quantity)
  if (price > 0 && qty > 0) {
    ticket.amount = String(roundDownPrecision(price * qty, quoteAssetPrecision.value))
  }
}

function onTicketQuantityInput(side) {
  const ticket = ticketOf(side)
  ticket.percent = 0
  const price = side === 'BUY' ? effectiveBuyPrice.value : effectiveSellPrice.value
  const qty = toPositiveNumber(ticket.quantity)
  if (price > 0 && qty > 0) {
    ticket.amount = String(roundDownPrecision(price * qty, quoteAssetPrecision.value))
  } else {
    ticket.amount = ''
  }
}

function onTicketAmountInput(side) {
  const ticket = ticketOf(side)
  ticket.percent = 0
  const price = side === 'BUY' ? effectiveBuyPrice.value : effectiveSellPrice.value
  const amount = toPositiveNumber(ticket.amount)
  if (price > 0 && amount > 0) {
    ticket.quantity = String(roundDownStep(amount / price, quantityStepSize.value))
  } else if (!isLimitTicket.value) {
    ticket.quantity = ''
  }
}

function fillTicketPrice(side) {
  const ticket = ticketOf(side)
  if (marketNumericPrice.value > 0) {
    ticket.price = String(marketNumericPrice.value)
    onTicketPriceInput(side)
  }
}

function resetTicketInputs(side) {
  const ticket = ticketOf(side)
  ticket.quantity = ''
  ticket.amount = ''
  ticket.percent = 0
}

async function saveFundPool() {
  await withLoading('orders', async () => {
    fundPool.value = await apiPut('/api/fund-pool', {
      items: fundPool.value.items.map((item) => ({
        id: item.id,
        name: item.name,
        asset: item.asset,
        available: Number(item.available || 0),
        reserved: Number(item.reserved || 0),
        targetPercent: item.targetPercent === '' || item.targetPercent == null ? null : Number(item.targetPercent),
        note: item.note || '',
      })),
    })
  })
}

function addFundPoolItem() {
  fundPool.value.items = [
    ...fundPool.value.items,
    {
      id: `pool-${Date.now()}`,
      name: '新资金池',
      asset: 'USDT',
      available: 0,
      reserved: 0,
      targetPercent: null,
      note: '',
    },
  ]
}

function removeFundPoolItem(id) {
  fundPool.value.items = fundPool.value.items.filter((item) => item.id !== id)
}

function normalizeOrder(confirm) {
  const payload = {
    symbol: orderForm.symbol,
    side: orderForm.side,
    type: orderForm.type,
    confirm,
    recvWindow: 5000,
  }
  if (orderForm.quantity !== '') payload.quantity = roundDownStep(Number(orderForm.quantity), quantityStepSize.value)
  if (orderForm.quoteOrderQty !== '') payload.quoteOrderQty = roundDownPrecision(Number(orderForm.quoteOrderQty), quoteAssetPrecision.value)
  if (orderForm.price !== '') payload.price = roundDownStep(Number(orderForm.price), priceTickSize.value)
  if (orderForm.timeInForce) payload.timeInForce = orderForm.timeInForce
  return payload
}

async function withLoading(key, task) {
  loading[key] = true
  error.value = ''
  try {
    await task()
  } catch (err) {
    error.value = err.message || String(err)
  } finally {
    loading[key] = false
  }
}

function isBlankValue(value) {
  return value === null || value === undefined || value === ''
}

function formatNumber(value, digits = 6) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString('en-US', {
    minimumFractionDigits: digits === 2 ? 2 : 0,
    maximumFractionDigits: digits,
  })
}

function clampDigits(value, min, max) {
  const number = Number(value)
  if (!Number.isFinite(number)) return min
  return Math.min(Math.max(Math.round(number), min), max)
}

function formatPrice(value, digits) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  const fractionDigits = digits === undefined ? 2 : clampDigits(digits, 0, 8)
  return number.toLocaleString('en-US', {
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  })
}

function formatQuantity(value, digits) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  const fractionDigits = digits === undefined ? 5 : clampDigits(digits, 0, 8)
  return number.toLocaleString('en-US', {
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  })
}

function formatCompact(value, digits = 2) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  if (Math.abs(number) >= 1_000_000) return `${formatNumber(number / 1_000_000, digits)}M`
  if (Math.abs(number) >= 1_000) return `${formatNumber(number / 1_000, digits)}K`
  return formatNumber(number, digits)
}

function formatPercent(value) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return `${formatNumber(number * 100, 4)}%`
}

function formatDuration(value) {
  const seconds = Number(value)
  if (!Number.isFinite(seconds)) return '--'
  if (seconds < 60) return `${formatNumber(seconds, 1)}s`
  if (seconds < 3600) return `${formatNumber(seconds / 60, 1)}m`
  return `${formatNumber(seconds / 3600, 2)}h`
}

function formatTime(value) {
  if (!value) return '--'
  return new Date(value * 1000).toLocaleString()
}

function formatClock(value) {
  if (!value) return '--'
  return new Date(value).toLocaleTimeString()
}

function formatDateTimeMs(value) {
  if (!value || Number(value) <= 0) return '--'
  return new Date(Number(value)).toLocaleString()
}

function orderTimestamp(item) {
  return item.date || item.time || item.updateTime || item.transactTime || item.workingTime
}

function orderFilledPercent(item) {
  if (Number.isFinite(Number(item.filledPercent))) {
    return `${Number(item.filledPercent).toFixed(1)}%`
  }
  const original = Number(item.origQty || item.quantity || 0)
  const executed = Number(item.executedQty || item.executedQuantity || 0)
  if (!original) return '--'
  return `${Math.min(100, (executed / original) * 100).toFixed(1)}%`
}

function orderAmount(item) {
  if (Number.isFinite(Number(item.amount))) return Number(item.amount)
  const quote = Number(item.cummulativeQuoteQty || item.cumulativeQuoteQty || 0)
  if (quote > 0) return quote
  return Number(item.price || 0) * Number(item.origQty || item.quantity || 0)
}

function orderTrigger(item) {
  return item.triggerCondition || item.stopPrice || item.trailingDelta || item.trailingTime || '--'
}

function orderSor(item) {
  return item.sor || item.usedSor || item.workingFloor === 'SOR' ? '是' : '否'
}

function orderTakeProfitStopLoss(item) {
  if (item.takeProfitStopLoss) return item.takeProfitStopLoss
  const values = [item.stopPrice, item.trailingDelta].filter(Boolean)
  return values.length ? values.join(' / ') : '--'
}

function tradeSide(item) {
  if (item.isBuyer === true) return 'BUY'
  if (item.isBuyer === false) return 'SELL'
  return item.side || '--'
}

function depthAmount(row) {
  return Number(row.price || 0) * Number(row.quantity || 0)
}

function applyInitialViewFromUrl() {
  const params = new URLSearchParams(window.location.search)
  const requestedView = params.get('view')
  const requestedSymbol = params.get('symbol')
  const requestedInterval = params.get('interval')
  const requestedChartMode = params.get('chartMode')
  const requestedOrderTab = params.get('orderTab')

  if (navItems.some((item) => item.id === requestedView)) {
    activeView.value = requestedView
  }
  if (requestedSymbol) {
    const normalized = requestedSymbol.trim().toUpperCase()
    if (normalized) {
      symbol.value = normalized
      marketSymbolInput.value = normalized
      orderForm.symbol = normalized
    }
  }
  if (intervals.includes(requestedInterval)) {
    marketInterval.value = requestedInterval
  }
  if (['basic', 'trading', 'depth'].includes(requestedChartMode)) {
    chartMode.value = requestedChartMode
  }
  if (orderTabs.some((tab) => tab.id === requestedOrderTab)) {
    activeOrderTab.value = requestedOrderTab
  }
}
</script>

<template>
  <div class="min-h-screen text-slate-900">
    <header v-if="activeView === 'market'" class="market-topbar">
      <div class="flex min-w-0 flex-wrap items-center gap-3 sm:gap-4 lg:gap-6">
        <div class="flex items-center gap-2 text-xl font-bold text-amber-500 sm:text-2xl">
          <span class="text-2xl sm:text-3xl">◆</span>
          <span>币安</span>
        </div>
        <span class="rounded-sm bg-amber-400 px-2 py-1 text-[10px] font-bold text-white">DEMO TRADING</span>
        <button class="text-sm font-semibold text-amber-500 sm:text-base" @click="activeView = 'market'">现货</button>
        <button class="text-sm font-semibold text-slate-900 hover:text-amber-500 sm:inline sm:text-base" @click="activeView = 'futures'">合约</button>
      </div>
      <div class="flex items-center gap-3 lg:gap-5">
        <button class="flex items-center gap-2 rounded-md bg-slate-100 px-2.5 py-1.5 text-xs font-semibold sm:px-4 sm:py-2 sm:text-sm" @click="activeView = 'dashboard'">
          <LogOut class="h-3.5 w-3.5 sm:h-4 sm:w-4" />
          返回实盘
        </button>
        <button
          v-for="action in marketTopActions"
          :key="action.id"
          class="market-icon-button"
          :title="action.label"
        >
          <component :is="action.icon" class="market-icon" />
        </button>
      </div>
    </header>

    <header v-else class="border-b border-line bg-white/95">
      <div class="flex min-h-16 items-center justify-between gap-3 px-4 sm:px-6">
        <div class="flex min-w-0 items-center gap-3">
          <div class="flex h-10 w-10 shrink-0 items-center justify-center border border-emerald-600 bg-emerald-600 text-white">
            <Activity class="h-5 w-5" />
          </div>
          <div class="min-w-0">
            <div class="truncate text-base font-semibold leading-5">Liang Trading Workbench</div>
            <div class="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
              <span class="border border-amber-soft bg-amber-50 px-2 py-0.5 font-semibold text-amber-soft">BINANCE DEMO</span>
              <span class="truncate">{{ health?.baseUrl || 'API 未连接' }}</span>
            </div>
          </div>
        </div>
        <nav class="hidden items-center gap-1 xl:flex">
          <button
            v-for="item in navItems"
            :key="item.id"
            class="h-9 border px-3 text-sm font-semibold transition"
            :class="activeView === item.id ? 'border-emerald-500 bg-emerald-50 text-emerald-800' : 'border-transparent text-slate-700 hover:bg-slate-50'"
            @click="activeView = item.id"
          >
            {{ item.label }}
          </button>
        </nav>
        <div class="flex shrink-0 items-center gap-2">
          <input v-model="symbol" class="field hidden w-32 sm:block" @keyup.enter="loadTicker" />
          <button class="btn" :disabled="loading.ticker" @click="refreshAll">
            <RefreshCw class="h-4 w-4" />
            刷新
          </button>
        </div>
      </div>
    </header>

    <div
      class="grid min-h-[calc(100vh-65px)] min-w-0 grid-cols-1 overflow-x-hidden"
      :class="activeView === 'market' ? 'xl:min-h-[calc(100vh-57px)] xl:grid-cols-[352px_minmax(0,1fr)_300px] 2xl:grid-cols-[384px_minmax(0,1fr)_336px]' : 'lg:grid-cols-[220px_1fr_320px]'"
    >
      <aside
        class="min-w-0 border-b border-line bg-ink-950 lg:border-b-0 lg:border-r"
        :class="activeView === 'market' ? 'order-2 xl:order-none xl:min-h-0' : ''"
      >
        <nav v-if="activeView !== 'market'" class="flex gap-2 overflow-x-auto p-3 lg:block lg:space-y-2">
          <button
            v-for="item in navItems"
            :key="item.id"
            class="flex h-11 min-w-24 items-center gap-3 border px-3 text-left text-sm font-semibold transition lg:w-full"
            :class="activeView === item.id ? 'border-emerald-500 bg-emerald-50 text-emerald-800' : 'border-transparent text-slate-600 hover:border-line hover:bg-white hover:text-slate-900'"
            @click="activeView = item.id"
          >
            <component :is="item.icon" class="h-4 w-4 shrink-0" />
            {{ item.label }}
          </button>
        </nav>
        <section v-else class="market-book-panel">
          <div class="market-left-ticker">
            <button
              class="flex h-8 w-8 items-center justify-center border border-line transition"
              :class="isFavoriteSymbol(symbol) ? 'bg-amber-50 text-amber-soft' : 'text-slate-400 hover:text-amber-soft'"
              title="收藏交易对"
              @click="toggleFavoriteSymbol(symbol)"
            >
              <Star class="h-4 w-4" :fill="isFavoriteSymbol(symbol) ? 'currentColor' : 'none'" />
            </button>
            <div class="flex h-8 w-8 items-center justify-center rounded-full bg-amber-100 text-amber-600">₿</div>
            <div class="min-w-0">
              <div class="flex items-baseline gap-2">
                <span class="text-xl font-semibold">{{ marketDisplaySymbol }}</span>
                <span class="font-mono text-xl font-semibold text-emerald-600">{{ formatPrice(marketPrice, priceDisplayDigits) }}</span>
              </div>
              <div class="text-xs text-slate-400">{{ marketBaseAsset }}价格 ↗</div>
            </div>
          </div>
          <div class="flex h-12 items-center justify-between border-b border-line px-5">
            <div class="text-base font-semibold">订单簿</div>
            <button class="h-8 px-2 text-xs font-semibold text-slate-500 hover:bg-slate-50">•••</button>
          </div>
          <div class="market-book-tools">
            <div class="flex items-center gap-2">
              <button
                class="book-tool"
                :class="{ active: orderBookDisplay === 'split' }"
                title="双边盘口"
                @click="orderBookDisplay = 'split'"
              >
                <span class="book-tool-bars">
                  <span class="ask"></span>
                  <span class="neutral"></span>
                  <span class="bid"></span>
                </span>
              </button>
              <button
                class="book-tool"
                :class="{ active: orderBookDisplay === 'asks' }"
                title="仅看卖盘"
                @click="orderBookDisplay = 'asks'"
              >
                <span class="book-tool-bars">
                  <span class="ask"></span>
                  <span class="ask faint"></span>
                  <span class="neutral"></span>
                </span>
              </button>
              <button
                class="book-tool"
                :class="{ active: orderBookDisplay === 'bids' }"
                title="仅看买盘"
                @click="orderBookDisplay = 'bids'"
              >
                <span class="book-tool-bars">
                  <span class="bid"></span>
                  <span class="bid faint"></span>
                  <span class="neutral"></span>
                </span>
              </button>
            </div>
            <label class="book-precision">
              <select v-model.number="orderBookPrecision" class="book-precision-select">
                <option v-for="item in orderBookPrecisions" :key="item" :value="item">{{ item }}</option>
              </select>
              <ChevronDown class="h-3.5 w-3.5 text-slate-400" />
            </label>
          </div>
          <div class="orderbook-header">
            <span class="text-left">价格 ({{ marketQuote }})</span>
            <span>数量 ({{ marketBaseAsset }})</span>
            <span>成交额</span>
          </div>
          <div
            v-if="orderBookDisplay !== 'bids'"
            class="orderbook-side"
            :class="orderBookDisplay === 'split' ? 'orderbook-side--split' : 'orderbook-side--full'"
          >
            <div
              v-for="row in visibleAskRows"
              :key="row.key || `ask-${row.price}`"
              class="orderbook-row ask"
              :class="{ 'orderbook-row--placeholder': row.placeholder }"
            >
              <span class="depth-fill ask-fill" :style="{ width: `${row.barPercent}%` }" />
              <span class="price">{{ row.placeholder ? '' : formatPrice(row.price, priceDisplayDigits) }}</span>
              <span>{{ row.placeholder ? '' : formatQuantity(row.quantity, quantityDisplayDigits) }}</span>
              <span>{{ row.placeholder ? '' : formatCompact(row.amount, 2) }}</span>
            </div>
          </div>
          <div class="market-mid-price">
            <div>
              <div class="flex items-center gap-2">
                <ArrowDown v-if="marketTrend < 0" class="h-5 w-5 text-[#f6465d]" />
                <ArrowUp v-else-if="marketTrend > 0" class="h-5 w-5 text-[#2ebd85]" />
                <div class="market-mid-value" :class="marketPriceClass">{{ formatPrice(marketPrice, priceDisplayDigits) }}</div>
              </div>
              <div class="mt-1 text-xs text-slate-400">≈ ${{ formatPrice(marketPrice, priceDisplayDigits) }}</div>
            </div>
            <div class="flex items-center gap-3">
              <div class="text-right text-[11px] leading-4 text-slate-400">
                Spread<br /><span class="font-mono text-slate-700">{{ formatPrice(spread, priceDisplayDigits) }}</span>
              </div>
              <ChevronRight class="h-4 w-4 text-slate-400" />
            </div>
          </div>
          <div
            v-if="orderBookDisplay !== 'asks'"
            class="orderbook-side"
            :class="orderBookDisplay === 'split' ? 'orderbook-side--split' : 'orderbook-side--full'"
          >
            <div
              v-for="row in visibleBidRows"
              :key="row.key || `bid-${row.price}`"
              class="orderbook-row bid"
              :class="{ 'orderbook-row--placeholder': row.placeholder }"
            >
              <span class="depth-fill bid-fill" :style="{ width: `${row.barPercent}%` }" />
              <span class="price">{{ row.placeholder ? '' : formatPrice(row.price, priceDisplayDigits) }}</span>
              <span>{{ row.placeholder ? '' : formatQuantity(row.quantity, quantityDisplayDigits) }}</span>
              <span>{{ row.placeholder ? '' : formatCompact(row.amount, 2) }}</span>
            </div>
          </div>
          <div class="border-t border-line px-5 py-2 text-xs text-emerald-600">系统连接稳定</div>
        </section>
      </aside>

      <main class="min-w-0 space-y-4 p-4 sm:p-6" :class="activeView === 'market' ? 'order-1 xl:order-none xl:min-h-0 xl:p-0' : ''">
        <div v-if="error" class="flex items-start gap-3 border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700">
          <AlertTriangle class="mt-0.5 h-4 w-4 shrink-0" />
          <span>{{ error }}</span>
        </div>

        <section v-if="activeView === 'dashboard'" class="space-y-4">
          <div class="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
            <div class="panel p-4">
              <div class="metric-label">BTCUSDT</div>
              <div class="metric-value mt-3">{{ formatNumber(tickerPrice, 2) }}</div>
              <div class="mt-2 text-xs text-slate-500">Demo 行情价格</div>
            </div>
            <div class="panel p-4">
              <div class="metric-label">非零资产</div>
              <div class="metric-value mt-3">{{ nonzeroBalanceCount }}</div>
              <div class="mt-2 text-xs text-slate-500">Demo 账户余额</div>
            </div>
            <div class="panel p-4">
              <div class="metric-label">最近净收益</div>
              <div class="metric-value mt-3" :class="pnlClass">{{ formatNumber(reportSummary?.final_equity, 6) }}</div>
              <div class="mt-2 text-xs text-slate-500">按市值计价 USDT</div>
            </div>
            <div class="panel p-4">
              <div class="metric-label">当前委托</div>
              <div class="metric-value mt-3">{{ openOrders.length }}</div>
              <div class="mt-2 text-xs text-slate-500">仅 Demo 环境</div>
            </div>
          </div>

          <div class="grid gap-4 xl:grid-cols-[1.4fr_1fr]">
            <section class="panel p-4">
              <div class="mb-4 flex items-center justify-between">
                <h2 class="text-sm font-semibold text-slate-900">最近回测报告</h2>
                <button class="btn h-8" @click="loadReports">
                  <FileText class="h-4 w-4" />
                  扫描
                </button>
              </div>
              <div class="overflow-x-auto">
                <table class="w-full min-w-[560px] text-left text-sm">
                  <thead class="text-xs uppercase text-slate-500">
                    <tr>
                      <th class="border-b border-line py-2">文件</th>
                      <th class="border-b border-line py-2">类型</th>
                      <th class="border-b border-line py-2">大小</th>
                      <th class="border-b border-line py-2">时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="report in reports.slice(0, 6)"
                      :key="report.path"
                      class="cursor-pointer text-slate-700 hover:bg-emerald-50"
                      @click="selectReport(report)"
                    >
                      <td class="border-b border-line py-2 font-mono text-xs">{{ report.name }}</td>
                      <td class="border-b border-line py-2">{{ report.kind }}</td>
                      <td class="border-b border-line py-2">{{ formatNumber(report.bytes, 0) }} B</td>
                      <td class="border-b border-line py-2">{{ formatTime(report.modified) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </section>

            <section class="panel p-4">
              <h2 class="mb-4 text-sm font-semibold">策略摘要</h2>
              <dl class="grid grid-cols-2 gap-3 text-sm">
                <div>
                  <dt class="metric-label">记录数</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ reportSummary?.records ?? '--' }}</dd>
                </div>
                <div>
                  <dt class="metric-label">交易笔数</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ reportSummary?.num_trades ?? '--' }}</dd>
                </div>
                <div>
                  <dt class="metric-label">期末持仓</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ formatNumber(reportSummary?.final_position, 8) }}</dd>
                </div>
                <div>
                  <dt class="metric-label">手续费</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ formatNumber(reportSummary?.final_fee, 6) }}</dd>
                </div>
                <div>
                  <dt class="metric-label">权益</dt>
                  <dd class="mt-1 font-mono" :class="pnlClass">{{ formatNumber(reportSummary?.final_equity, 6) }}</dd>
                </div>
                <div>
                  <dt class="metric-label">回撤</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ formatNumber(reportSummary?.max_drawdown, 6) }}</dd>
                </div>
                <div>
                  <dt class="metric-label">胜率</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ formatPercent(reportSummary?.win_rate) }}</dd>
                </div>
                <div>
                  <dt class="metric-label">单笔盈亏</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ formatNumber(reportSummary?.pnl_per_trade, 8) }}</dd>
                </div>
              </dl>
            </section>
          </div>
        </section>

        <section v-if="activeView === 'market'" class="market-center">
          <div class="market-ticker-strip">
            <div class="market-ticker-primary">
              <button
                class="flex h-8 w-8 items-center justify-center border border-line transition"
                :class="isFavoriteSymbol(symbol) ? 'bg-amber-50 text-amber-soft' : 'text-slate-400 hover:text-amber-soft'"
                title="收藏交易对"
                @click="toggleFavoriteSymbol(symbol)"
              >
                <Star class="h-4 w-4" :fill="isFavoriteSymbol(symbol) ? 'currentColor' : 'none'" />
              </button>
              <div class="flex h-8 w-8 items-center justify-center rounded-full bg-amber-100 text-amber-600">₿</div>
              <div class="min-w-0">
                <div class="flex items-baseline gap-2 sm:gap-3">
                  <h1 class="text-xl font-semibold leading-none sm:text-2xl">{{ marketDisplaySymbol }}</h1>
                  <span class="market-ticker-price text-emerald-600">{{ formatPrice(marketPrice, priceDisplayDigits) }}</span>
                </div>
                <div class="mt-1 text-xs text-slate-400">{{ marketBaseAsset }}价格 ↗</div>
              </div>
            </div>
            <div class="market-ticker-stats">
              <div v-for="item in marketTickerStats" :key="item.label" class="market-ticker-stat">
                <div class="text-xs font-semibold text-slate-400">{{ item.label }}</div>
                <div class="market-ticker-stat-value" :class="item.class">{{ item.value }}</div>
              </div>
            </div>
          </div>

          <section class="market-chart-panel">
            <div class="market-chart-toolbar">
              <div class="market-chart-section-tabs">
                <button class="h-full border-b-2 border-amber-300 px-1 text-sm font-semibold">图表</button>
                <button class="h-full px-1 text-sm font-semibold text-slate-400">币种信息</button>
              </div>
              <div class="market-chart-controls">
                <button
                  v-for="item in intervals"
                  :key="item"
                  class="chart-chip"
                  :class="marketInterval === item ? 'chart-chip--active' : ''"
                  @click="setMarketInterval(item)"
                >
                  {{ item }}
                </button>
                <span class="h-4 w-px bg-line" />
                <button
                  class="chart-chip"
                  :class="chartMode === 'basic' ? 'chart-chip--active' : ''"
                  @click="setChartMode('basic')"
                >
                  基本版
                </button>
                <button
                  class="chart-chip"
                  :class="chartMode === 'trading' ? 'chart-chip--active' : ''"
                  @click="setChartMode('trading')"
                >
                  Trading View
                </button>
                <button
                  class="chart-chip"
                  :class="chartMode === 'depth' ? 'chart-chip--active' : ''"
                  @click="setChartMode('depth')"
                >
                  深度图
                </button>
                <button class="market-inline-icon" title="展开图表" @click="toggleChartExpanded">
                  <Maximize2 class="h-4 w-4" />
                </button>
                <button class="market-inline-icon" title="显示或隐藏下方交易面板" @click="toggleOrderTicketVisibility">
                  <LayoutGrid class="h-4 w-4" />
                </button>
                <div class="market-stream-status" :class="marketStatus === 'live' ? 'text-emerald-600' : 'text-slate-400'">
                  <span class="inline-flex h-4 w-4 items-center justify-center">
                    <Wifi v-show="marketStatus === 'live'" class="h-4 w-4" />
                    <WifiOff v-show="marketStatus !== 'live'" class="h-4 w-4" />
                  </span>
                  <span class="inline-block w-16">{{ marketStatus }}</span>
                </div>
              </div>
            </div>
            <div class="market-chart-body">
              <div v-show="chartMode !== 'depth'" ref="chartEl" class="market-chart-canvas w-full" :class="chartHeightClass" />
              <div v-show="chartMode === 'depth'" class="depth-chart" :class="chartHeightClass">
                <svg viewBox="0 0 1000 360" preserveAspectRatio="none" class="h-full w-full">
                  <line x1="500" y1="0" x2="500" y2="330" stroke="#d6dde5" stroke-width="1" />
                  <line x1="36" y1="330" x2="964" y2="330" stroke="#e5edf0" stroke-width="1" />
                  <line x1="36" y1="248" x2="964" y2="248" stroke="#edf2f0" stroke-width="1" />
                  <line x1="36" y1="166" x2="964" y2="166" stroke="#edf2f0" stroke-width="1" />
                  <line x1="36" y1="84" x2="964" y2="84" stroke="#edf2f0" stroke-width="1" />
                  <polygon :points="depthChart.bidArea" fill="rgba(16, 185, 129, 0.10)" />
                  <polyline :points="depthChart.bidLine" fill="none" stroke="#10b981" stroke-width="2" />
                  <polygon :points="depthChart.askArea" fill="rgba(244, 63, 94, 0.10)" />
                  <polyline :points="depthChart.askLine" fill="none" stroke="#f43f5e" stroke-width="2" />
                </svg>
                <div v-if="!hasDepthChart" class="absolute inset-0 flex items-center justify-center text-sm text-slate-400">
                  等待真实盘口数据
                </div>
                <div
                  v-for="label in depthChart.xLabels"
                  :key="label.left"
                  class="depth-axis"
                  :style="{ left: label.left }"
                >
                  {{ formatPrice(label.value) }}
                </div>
                <div class="absolute right-5 top-16 space-y-10 text-right text-sm text-slate-400">
                  <div v-for="label in depthChart.yLabels" :key="label">{{ formatNumber(label, 0) }}</div>
                </div>
              </div>
              <div v-if="marketError" class="mt-3 border border-rose-200 bg-rose-50 p-2 text-sm text-rose-700">
                {{ marketError }}
              </div>
            </div>
          </section>

          <section v-if="showMarketOrderTicket" class="market-order-ticket">
            <div class="market-ticket-header">
              <div class="market-order-type-tabs">
                <button
                  v-for="item in orderTicketTypes"
                  :key="item.id"
                  class="market-order-type-tab"
                  :class="[
                    ticketType === item.id ? 'market-order-type-tab--active' : '',
                    item.enabled ? '' : 'market-order-type-tab--disabled',
                  ]"
                  :disabled="!item.enabled"
                  :title="item.enabled ? '' : '即将上线'"
                  @click="item.enabled && (ticketType = item.id)"
                >
                  {{ item.label }}
                </button>
              </div>
              <div class="market-ticket-rules">
                min {{ formatNumber(minOrderNotional, 2) }} {{ marketQuote }} · step {{ formatNumber(quantityStepSize, 8) }} · tick {{ formatNumber(priceTickSize, 8) }}
              </div>
              <label class="market-ticket-confirm">
                <input v-model="orderForm.confirm" type="checkbox" />
                <span>Demo确认</span>
              </label>
            </div>
            <div class="market-ticket-grid">
              <div class="market-ticket-col market-ticket-col--buy">
                <div class="market-ticket-avail">
                  <span>可用</span>
                  <strong class="font-mono">{{ formatNumber(quoteBalance.free, 2) }} {{ marketQuote }}</strong>
                </div>
                <label class="market-field" :class="{ 'market-field--muted': !isLimitTicket }">
                  <span class="market-field-label">价格</span>
                  <input
                    :value="isLimitTicket ? buyTicket.price : ''"
                    type="number"
                    inputmode="decimal"
                    :step="priceTickSize"
                    :disabled="!isLimitTicket"
                    :placeholder="isLimitTicket ? '限价' : '市价'"
                    class="market-field-input"
                    @input="buyTicket.price = $event.target.value; onTicketPriceInput('BUY')"
                  />
                  <button v-if="isLimitTicket" type="button" class="market-field-suffix" @click="fillTicketPrice('BUY')">最新</button>
                  <span v-else class="market-field-unit">{{ marketQuote }}</span>
                </label>
                <label class="market-field">
                  <span class="market-field-label">数量</span>
                  <input
                    v-model="buyTicket.quantity"
                    type="number"
                    inputmode="decimal"
                    :step="quantityStepSize"
                    :disabled="!isLimitTicket"
                    :placeholder="isLimitTicket ? '数量' : '按成交额自动计算'"
                    class="market-field-input"
                    @input="onTicketQuantityInput('BUY')"
                  />
                  <span class="market-field-unit">{{ marketBaseAsset }}</span>
                </label>
                <label class="market-field">
                  <span class="market-field-label">成交额</span>
                  <input
                    v-model="buyTicket.amount"
                    type="number"
                    inputmode="decimal"
                    :step="quoteAmountStep"
                    :placeholder="isLimitTicket ? '价格 × 数量' : '买入金额'"
                    class="market-field-input"
                    @input="onTicketAmountInput('BUY')"
                  />
                  <span class="market-field-unit">{{ marketQuote }}</span>
                </label>
                <div class="market-percent-row">
                  <button
                    v-for="mark in orderTicketMarks"
                    :key="`buy-mark-${mark}`"
                    type="button"
                    class="market-percent-chip"
                    :class="{ 'market-percent-chip--active': buyTicket.percent === mark && mark > 0 }"
                    @click="applyTicketPercent('BUY', mark)"
                  >
                    {{ mark }}%
                  </button>
                </div>
                <div class="market-ticket-estimate">
                  <span>预计</span>
                  <span class="font-mono">{{ formatNumber(buyOrderQuantity, 8) }} {{ marketBaseAsset }} · {{ formatNumber(buyOrderAmount, 2) }} {{ marketQuote }}</span>
                </div>
                <button
                  class="market-submit market-submit--buy"
                  :disabled="loading.order || !quickBuyReady"
                  :title="quickBuyReady ? '' : buyValidation.reason"
                  @click="placeQuickDemoOrder('BUY')"
                >
                  {{ loading.order ? '处理中...' : `买入 ${marketBaseAsset}` }}
                </button>
                <div class="market-submit-hint" :class="{ 'is-warning': !quickBuyReady }">
                  {{ quickBuyReady ? '可提交 Demo 订单' : buyValidation.reason }}
                </div>
              </div>

              <div class="market-ticket-col market-ticket-col--sell">
                <div class="market-ticket-avail">
                  <span>可用</span>
                  <strong class="font-mono">{{ formatNumber(baseBalance.free, baseAssetPrecision) }} {{ marketBaseAsset }}</strong>
                </div>
                <label class="market-field" :class="{ 'market-field--muted': !isLimitTicket }">
                  <span class="market-field-label">价格</span>
                  <input
                    :value="isLimitTicket ? sellTicket.price : ''"
                    type="number"
                    inputmode="decimal"
                    :step="priceTickSize"
                    :disabled="!isLimitTicket"
                    :placeholder="isLimitTicket ? '限价' : '市价'"
                    class="market-field-input"
                    @input="sellTicket.price = $event.target.value; onTicketPriceInput('SELL')"
                  />
                  <button v-if="isLimitTicket" type="button" class="market-field-suffix" @click="fillTicketPrice('SELL')">最新</button>
                  <span v-else class="market-field-unit">{{ marketQuote }}</span>
                </label>
                <label class="market-field">
                  <span class="market-field-label">数量</span>
                  <input
                    v-model="sellTicket.quantity"
                    type="number"
                    inputmode="decimal"
                    :step="quantityStepSize"
                    placeholder="卖出数量"
                    class="market-field-input"
                    @input="onTicketQuantityInput('SELL')"
                  />
                  <span class="market-field-unit">{{ marketBaseAsset }}</span>
                </label>
                <label class="market-field market-field--muted">
                  <span class="market-field-label">成交额</span>
                  <input
                    :value="formatNumber(sellOrderAmount, 2)"
                    type="text"
                    readonly
                    class="market-field-input"
                  />
                  <span class="market-field-unit">{{ marketQuote }}</span>
                </label>
                <div class="market-percent-row">
                  <button
                    v-for="mark in orderTicketMarks"
                    :key="`sell-mark-${mark}`"
                    type="button"
                    class="market-percent-chip"
                    :class="{ 'market-percent-chip--active': sellTicket.percent === mark && mark > 0 }"
                    @click="applyTicketPercent('SELL', mark)"
                  >
                    {{ mark }}%
                  </button>
                </div>
                <div class="market-ticket-estimate">
                  <span>预计</span>
                  <span class="font-mono">{{ formatNumber(sellOrderQuantity, 8) }} {{ marketBaseAsset }} · {{ formatNumber(sellOrderAmount, 2) }} {{ marketQuote }}</span>
                </div>
                <button
                  class="market-submit market-submit--sell"
                  :disabled="loading.order || !quickSellReady"
                  :title="quickSellReady ? '' : sellValidation.reason"
                  @click="placeQuickDemoOrder('SELL')"
                >
                  {{ loading.order ? '处理中...' : `卖出 ${marketBaseAsset}` }}
                </button>
                <div class="market-submit-hint" :class="{ 'is-warning': !quickSellReady }">
                  {{ quickSellReady ? '可提交 Demo 订单' : sellValidation.reason }}
                </div>
              </div>
            </div>
          </section>
        </section>

        <section v-if="activeView === 'backtests'">
          <BacktestWorkbench />
        </section>

        <section v-if="activeView === 'futures'">
          <FuturesWorkbench />
        </section>

        <section v-if="activeView === 'orders'" class="grid gap-4 xl:grid-cols-[420px_minmax(0,1fr)]">
          <form class="panel space-y-3 p-4" @submit.prevent="testOrder">
            <div class="flex items-center justify-between">
              <h2 class="text-sm font-semibold">Demo 订单</h2>
              <span class="border border-amber-soft bg-amber-50 px-2 py-1 text-xs font-semibold text-amber-soft">DEMO ONLY</span>
            </div>
            <div class="grid grid-cols-2 gap-3">
              <label class="block text-sm">
                <span class="metric-label">Symbol</span>
                <input v-model="orderForm.symbol" class="field mt-2" />
              </label>
              <label class="block text-sm">
                <span class="metric-label">Side</span>
                <select v-model="orderForm.side" class="field mt-2">
                  <option>BUY</option>
                  <option>SELL</option>
                </select>
              </label>
              <label class="block text-sm">
                <span class="metric-label">Type</span>
                <select v-model="orderForm.type" class="field mt-2">
                  <option>MARKET</option>
                  <option>LIMIT</option>
                  <option>LIMIT_MAKER</option>
                </select>
              </label>
              <label class="block text-sm">
                <span class="metric-label">Time in force</span>
                <select v-model="orderForm.timeInForce" class="field mt-2">
                  <option value="">None</option>
                  <option>GTC</option>
                  <option>IOC</option>
                  <option>FOK</option>
                </select>
              </label>
              <label class="block text-sm">
                <span class="metric-label">Quantity</span>
                <input v-model="orderForm.quantity" type="number" :step="quantityStepSize" :min="minOrderQuantity || undefined" class="field mt-2" />
              </label>
              <label class="block text-sm">
                <span class="metric-label">Quote amount</span>
                <input v-model="orderForm.quoteOrderQty" type="number" :step="quoteAmountStep" :min="minOrderNotional || undefined" class="field mt-2" />
              </label>
            </div>
            <label class="block text-sm">
              <span class="metric-label">Limit price</span>
              <input v-model="orderForm.price" type="number" :step="priceTickSize" class="field mt-2" />
            </label>
            <label class="flex items-center gap-2 border border-amber-200 bg-amber-50 p-3 text-sm text-slate-700">
              <input v-model="orderForm.confirm" type="checkbox" class="h-4 w-4" />
              我确认这是 Binance demo-api 订单，不是主网实盘。
            </label>
            <div class="grid grid-cols-2 gap-3">
              <button class="btn" type="submit" :disabled="loading.order">校验订单</button>
              <button class="btn btn-danger" type="button" :disabled="loading.order || !orderForm.confirm" @click="placeDemoOrder">
                提交 Demo
              </button>
            </div>
            <button class="btn btn-danger w-full" type="button" :disabled="loading.order || !orderForm.confirm || !openOrders.length" @click="cancelAllOpenOrders">
              全撤
            </button>
            <pre class="max-h-52 overflow-auto border border-line bg-slate-50 p-3 text-xs text-slate-700">{{ orderResult || '暂无响应' }}</pre>
          </form>

          <section class="panel min-w-0 p-4">
            <div v-if="orderError && activeOrderTab !== 'funds'" class="mb-4 flex items-start gap-3 border border-amber-200 bg-amber-50 p-3 text-sm text-amber-soft">
              <AlertTriangle class="mt-0.5 h-4 w-4 shrink-0" />
              <span>{{ orderError }}</span>
            </div>
            <div class="mb-4 flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
              <div class="flex flex-wrap gap-2">
                <button
                  v-for="tab in orderTabs"
                  :key="tab.id"
                  class="btn h-9 px-2 text-xs"
                  :class="activeOrderTab === tab.id ? 'border-emerald-600 bg-emerald-600 text-white hover:border-emerald-700 hover:bg-emerald-700 hover:text-white' : ''"
                  @click="activeOrderTab = tab.id"
                >
                  {{ tab.label }}
                </button>
              </div>
              <button class="btn h-9" :disabled="loading.orders" @click="loadOrderWorkbench">
                <RefreshCw class="h-4 w-4" />
                刷新
              </button>
            </div>

            <div v-if="activeOrderTab === 'open'" class="overflow-x-auto">
              <table class="w-full min-w-[1120px] text-left text-xs">
                <thead class="text-[11px] uppercase text-slate-500">
                  <tr>
                    <th class="border-b border-line py-2">日期</th>
                    <th class="border-b border-line py-2">交易对</th>
                    <th class="border-b border-line py-2">类型</th>
                    <th class="border-b border-line py-2">方向</th>
                    <th class="border-b border-line py-2 text-right">价格</th>
                    <th class="border-b border-line py-2 text-right">数量</th>
                    <th class="border-b border-line py-2 text-right">单笔冰山单数量</th>
                    <th class="border-b border-line py-2 text-right">完成度</th>
                    <th class="border-b border-line py-2 text-right">金额</th>
                    <th class="border-b border-line py-2">触发条件</th>
                    <th class="border-b border-line py-2">SOR</th>
                    <th class="border-b border-line py-2">止盈/止损</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in openOrders" :key="item.orderId || item.clientOrderId" class="text-slate-700">
                    <td class="border-b border-line py-2">{{ formatDateTimeMs(orderTimestamp(item)) }}</td>
                    <td class="border-b border-line py-2 font-mono">{{ item.symbol }}</td>
                    <td class="border-b border-line py-2">{{ item.type || '--' }}</td>
                    <td class="border-b border-line py-2" :class="item.side === 'BUY' ? 'text-emerald-700' : 'text-rose-700'">{{ item.side || '--' }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatPrice(item.price) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.quantity, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.icebergQuantity, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ orderFilledPercent(item) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(orderAmount(item), 4) }}</td>
                    <td class="border-b border-line py-2">{{ orderTrigger(item) }}</td>
                    <td class="border-b border-line py-2">{{ orderSor(item) }}</td>
                    <td class="border-b border-line py-2">{{ orderTakeProfitStopLoss(item) }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-if="!openOrders.length" class="border-t border-line py-4 text-center text-sm text-slate-500">暂无当前委托。</div>
            </div>

            <div v-else-if="activeOrderTab === 'history'" class="overflow-x-auto">
              <table class="w-full min-w-[920px] text-left text-xs">
                <thead class="text-[11px] uppercase text-slate-500">
                  <tr>
                    <th class="border-b border-line py-2">日期</th>
                    <th class="border-b border-line py-2">交易对</th>
                    <th class="border-b border-line py-2">类型</th>
                    <th class="border-b border-line py-2">方向</th>
                    <th class="border-b border-line py-2">状态</th>
                    <th class="border-b border-line py-2 text-right">价格</th>
                    <th class="border-b border-line py-2 text-right">数量</th>
                    <th class="border-b border-line py-2 text-right">完成度</th>
                    <th class="border-b border-line py-2 text-right">金额</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in orderHistory" :key="item.orderId || item.clientOrderId" class="text-slate-700">
                    <td class="border-b border-line py-2">{{ formatDateTimeMs(orderTimestamp(item)) }}</td>
                    <td class="border-b border-line py-2 font-mono">{{ item.symbol }}</td>
                    <td class="border-b border-line py-2">{{ item.type || '--' }}</td>
                    <td class="border-b border-line py-2" :class="item.side === 'BUY' ? 'text-emerald-700' : 'text-rose-700'">{{ item.side || '--' }}</td>
                    <td class="border-b border-line py-2">{{ item.status || '--' }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatPrice(item.price) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.quantity, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ orderFilledPercent(item) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(orderAmount(item), 4) }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-if="!orderHistory.length" class="border-t border-line py-4 text-center text-sm text-slate-500">暂无历史委托。</div>
            </div>

            <div v-else-if="activeOrderTab === 'assets'" class="overflow-x-auto">
              <table class="w-full min-w-[560px] text-left text-sm">
                <thead class="text-xs uppercase text-slate-500">
                  <tr>
                    <th class="border-b border-line py-2">持有币种</th>
                    <th class="border-b border-line py-2 text-right">可用</th>
                    <th class="border-b border-line py-2 text-right">冻结</th>
                    <th class="border-b border-line py-2 text-right">合计</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in balances" :key="item.asset" class="text-slate-700">
                    <td class="border-b border-line py-2 font-mono">{{ item.asset }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.free, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.locked, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(Number(item.free || 0) + Number(item.locked || 0), 8) }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-if="!balances.length" class="border-t border-line py-4 text-center text-sm text-slate-500">暂无持有币种。</div>
            </div>

            <div v-else-if="activeOrderTab === 'trades'" class="overflow-x-auto">
              <table class="w-full min-w-[860px] text-left text-xs">
                <thead class="text-[11px] uppercase text-slate-500">
                  <tr>
                    <th class="border-b border-line py-2">日期</th>
                    <th class="border-b border-line py-2">交易对</th>
                    <th class="border-b border-line py-2">方向</th>
                    <th class="border-b border-line py-2 text-right">价格</th>
                    <th class="border-b border-line py-2 text-right">数量</th>
                    <th class="border-b border-line py-2 text-right">金额</th>
                    <th class="border-b border-line py-2 text-right">手续费</th>
                    <th class="border-b border-line py-2">订单ID</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in tradeHistory" :key="item.id" class="text-slate-700">
                    <td class="border-b border-line py-2">{{ formatDateTimeMs(item.date) }}</td>
                    <td class="border-b border-line py-2 font-mono">{{ item.symbol || orderForm.symbol }}</td>
                    <td class="border-b border-line py-2" :class="tradeSide(item) === 'BUY' ? 'text-emerald-700' : 'text-rose-700'">{{ tradeSide(item) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatPrice(item.price) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.quantity, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.amount, 4) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.commission, 8) }} {{ item.commissionAsset }}</td>
                    <td class="border-b border-line py-2 font-mono">{{ item.orderId || '--' }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-if="!tradeHistory.length" class="border-t border-line py-4 text-center text-sm text-slate-500">暂无历史成交。</div>
            </div>

            <div v-else class="space-y-4">
              <div class="grid gap-3 md:grid-cols-3">
                <div v-for="(total, asset) in fundPool.totals" :key="asset" class="border border-line bg-ink-950 p-3">
                  <div class="metric-label">{{ asset }}</div>
                  <div class="metric-value mt-2">{{ formatNumber(total.total, 4) }}</div>
                  <div class="mt-2 text-xs text-slate-500">可用 {{ formatNumber(total.available, 4) }} / 预留 {{ formatNumber(total.reserved, 4) }}</div>
                </div>
              </div>
              <div class="overflow-x-auto">
                <table class="w-full min-w-[880px] text-left text-xs">
                  <thead class="text-[11px] uppercase text-slate-500">
                    <tr>
                      <th class="border-b border-line py-2">资金池</th>
                      <th class="border-b border-line py-2">资产</th>
                      <th class="border-b border-line py-2 text-right">可用</th>
                      <th class="border-b border-line py-2 text-right">预留</th>
                      <th class="border-b border-line py-2 text-right">目标%</th>
                      <th class="border-b border-line py-2">备注</th>
                      <th class="border-b border-line py-2"></th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="item in fundPool.items" :key="item.id">
                      <td class="border-b border-line py-2"><input v-model="item.name" class="field h-8" /></td>
                      <td class="border-b border-line py-2"><input v-model="item.asset" class="field h-8 uppercase" /></td>
                      <td class="border-b border-line py-2"><input v-model.number="item.available" type="number" min="0" step="0.00000001" class="field h-8 text-right" /></td>
                      <td class="border-b border-line py-2"><input v-model.number="item.reserved" type="number" min="0" step="0.00000001" class="field h-8 text-right" /></td>
                      <td class="border-b border-line py-2"><input v-model.number="item.targetPercent" type="number" min="0" max="100" step="0.01" class="field h-8 text-right" /></td>
                      <td class="border-b border-line py-2"><input v-model="item.note" class="field h-8" /></td>
                      <td class="border-b border-line py-2 text-right"><button class="btn h-8" @click="removeFundPoolItem(item.id)">删除</button></td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div class="flex flex-wrap gap-2">
                <button class="btn" @click="addFundPoolItem">新增资金池</button>
                <button class="btn btn-primary" :disabled="loading.orders" @click="saveFundPool">保存资金池</button>
              </div>
            </div>
          </section>
        </section>

        <section v-if="activeView === 'settings'" class="grid gap-4 xl:grid-cols-2">
          <section class="panel p-4">
            <h2 class="mb-4 text-sm font-semibold">环境</h2>
            <dl class="space-y-3 text-sm">
              <div class="flex justify-between gap-4">
                <dt class="text-slate-500">API</dt>
                <dd class="font-mono">{{ health?.baseUrl || '--' }}</dd>
              </div>
              <div class="flex justify-between gap-4">
                <dt class="text-slate-500">Credentials</dt>
                <dd :class="credentialsReady ? 'text-emerald-700' : 'text-amber-soft'">
                  {{ credentialsReady ? 'Ready' : 'Missing / partial' }}
                </dd>
              </div>
            </dl>
          </section>
          <section class="panel p-4">
            <h2 class="mb-4 text-sm font-semibold">默认参数</h2>
            <div class="grid grid-cols-2 gap-3">
              <label>
                <span class="metric-label">Tick size</span>
                <input v-model.number="backtestForm.tickSize" class="field mt-2" type="number" step="0.01" />
              </label>
              <label>
                <span class="metric-label">Lot size</span>
                <input v-model.number="backtestForm.lotSize" class="field mt-2" type="number" step="0.00001" />
              </label>
              <label>
                <span class="metric-label">Taker 吃单费率</span>
                <input v-model.number="backtestForm.takerFee" class="field mt-2" type="number" step="0.0001" min="0" />
                <span class="mt-1 block text-xs text-slate-500">{{ formatPercent(backtestForm.takerFee) }}</span>
              </label>
              <label>
                <span class="metric-label">Maker 挂单费率</span>
                <input v-model.number="backtestForm.makerFee" class="field mt-2" type="number" step="0.0001" min="0" />
                <span class="mt-1 block text-xs text-slate-500">{{ formatPercent(backtestForm.makerFee) }}</span>
              </label>
            </div>
          </section>
        </section>
      </main>

      <aside
        class="min-w-0 border-t border-line bg-ink-950 lg:border-l lg:border-t-0"
        :class="activeView === 'market' ? 'order-3 p-0 xl:order-none xl:min-h-0' : 'p-4'"
      >
        <div v-if="activeView === 'market'" class="market-right">
          <section class="market-list-panel">
            <form class="p-4" @submit.prevent="applyMarketSymbol">
              <div class="relative">
                <Search class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input v-model="marketSymbolInput" class="market-search pl-10" list="market-symbols" placeholder="查询" />
              </div>
              <datalist id="market-symbols">
                <option v-for="item in marketSymbolOptions" :key="item" :value="item" />
              </datalist>
            </form>
            <div class="market-category-tabs">
              <Star class="h-4 w-4 text-slate-400" />
              <button
                v-for="tab in marketCategoryTabs"
                :key="tab.id"
                class="pb-3"
                :class="activeMarketCategory === tab.id ? 'border-b-2 border-amber-300 text-slate-900' : tab.enabled ? '' : 'cursor-default text-slate-300'"
                :disabled="!tab.enabled"
                @click="activeMarketCategory = tab.id"
              >
                {{ tab.label }}
              </button>
              <ChevronRight class="ml-auto h-4 w-4 text-slate-400" />
            </div>
            <div class="market-quote-tabs">
              <button
                v-for="asset in marketQuoteTabs"
                :key="asset.id"
                class="rounded px-3 py-1 text-xs font-semibold"
                :class="marketQuoteAsset === asset.id ? 'bg-slate-100 text-slate-900' : asset.enabled ? 'text-slate-400' : 'cursor-default text-slate-300'"
                @click="asset.enabled && setMarketQuoteAsset(asset.id)"
              >
                {{ asset.id }}
              </button>
            </div>
            <div class="market-symbol-header">
              <span class="flex items-center gap-1">名称 <ArrowUpDown class="h-3.5 w-3.5" /></span>
              <span class="text-right">最新价格</span>
              <span class="flex items-center justify-end gap-1">24h涨跌 <SlidersHorizontal class="h-3.5 w-3.5" /></span>
            </div>
            <div class="market-symbol-list">
              <div
                v-for="item in marketListRows"
                :key="item.symbol"
                class="market-symbol-row"
                :class="{ 'market-placeholder-row': item.placeholder, 'hover:bg-slate-50': !item.placeholder }"
                role="button"
                :tabindex="item.placeholder ? -1 : 0"
                @click="!item.placeholder && selectMarketSymbol(item.symbol)"
                @keydown.enter="!item.placeholder && selectMarketSymbol(item.symbol)"
              >
                <span class="flex min-w-0 items-center gap-2 font-semibold text-slate-700">
                  <button
                    class="shrink-0 text-slate-400 transition hover:text-amber-soft"
                    :class="item.favorite ? 'text-amber-soft' : ''"
                    title="收藏交易对"
                    :disabled="item.placeholder"
                    @click.stop="toggleFavoriteSymbol(item.symbol)"
                  >
                    <Star class="h-4 w-4" :fill="item.favorite ? 'currentColor' : 'none'" />
                  </button>
                  <span class="truncate">{{ item.display }}</span>
                </span>
                <span class="text-right font-mono text-slate-700">{{ item.price ? formatPrice(item.price) : '--' }}</span>
                <span class="text-right font-mono" :class="Number(item.change) >= 0 ? 'text-emerald-500' : 'text-rose-500'">
                  {{ item.change == null ? '--' : `${formatNumber(item.change, 2)}%` }}
                </span>
              </div>
              <div v-if="!marketListHasRows" class="market-empty-overlay">
                {{ activeMarketCategory === 'favorites' ? '暂无收藏交易对' : '暂无真实市场数据' }}
              </div>
            </div>
          </section>

          <section class="market-trades-panel">
            <div class="flex h-12 items-center justify-between border-b border-line px-5">
              <div class="flex gap-5">
                <button
                  class="h-12 text-sm font-semibold"
                  :class="marketTradeTab === 'latest' ? 'border-b-2 border-amber-300 text-slate-900' : 'text-slate-400'"
                  @click="setMarketTradeTab('latest')"
                >
                  最新成交
                </button>
                <button
                  class="h-12 text-sm font-semibold"
                  :class="marketTradeTab === 'mine' ? 'border-b-2 border-amber-300 text-slate-900' : 'text-slate-400'"
                  @click="setMarketTradeTab('mine')"
                >
                  我的成交
                </button>
              </div>
              <span class="text-slate-400">•••</span>
            </div>
            <div class="grid grid-cols-[1fr_1fr_62px] px-5 py-3 text-xs font-semibold text-slate-400">
              <span>价格</span>
              <span class="text-right">数量</span>
              <span class="text-right">时间</span>
            </div>
            <div class="market-trades-list">
              <div
                v-for="trade in marketTradeRows"
                :key="trade.key"
                class="market-trade-row"
                :class="{ 'market-placeholder-row': trade.placeholder }"
              >
                <span class="font-mono" :class="trade.isBuyerMaker ? 'text-rose-500' : 'text-emerald-500'">{{ trade.placeholder ? '' : formatPrice(trade.price, priceDisplayDigits) }}</span>
                <span class="text-right font-mono text-slate-700">{{ trade.placeholder ? '' : formatQuantity(trade.quantity, quantityDisplayDigits) }}</span>
                <span class="text-right text-slate-500">{{ trade.placeholder ? '' : formatClock(trade.time) }}</span>
              </div>
              <div v-if="!marketTradeHasRows" class="market-empty-overlay">{{ marketTradeEmptyText }}</div>
            </div>
          </section>
        </div>

        <div v-else class="space-y-4">
          <section class="panel p-4">
            <div class="mb-3 flex items-center gap-2">
              <Server class="h-4 w-4 text-emerald-600" />
              <h2 class="text-sm font-semibold">连接状态</h2>
            </div>
            <div class="space-y-2 text-sm">
              <div class="flex justify-between">
                <span class="text-slate-500">API</span>
                <span class="text-emerald-700">{{ health?.status || 'unknown' }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-slate-500">Keys</span>
                <span :class="credentialsReady ? 'text-emerald-700' : 'text-amber-soft'">{{ credentialsReady ? 'ready' : 'missing' }}</span>
              </div>
            </div>
          </section>

          <section class="panel p-4">
            <div class="mb-3 flex items-center gap-2">
              <Wallet class="h-4 w-4 text-emerald-600" />
              <h2 class="text-sm font-semibold">余额</h2>
            </div>
            <div class="space-y-2">
              <div v-for="item in balances.slice(0, 8)" :key="item.asset" class="flex justify-between gap-3 text-sm">
                <span class="text-slate-700">{{ item.asset }}</span>
                <span class="font-mono text-slate-900">{{ formatNumber(item.free, 8) }}</span>
              </div>
              <div v-if="!balances.length" class="text-sm text-slate-500">暂无可显示余额</div>
            </div>
          </section>

          <section class="panel p-4">
            <h2 class="mb-3 text-sm font-semibold">风险提示</h2>
            <p class="text-sm leading-6 text-slate-600">
              当前工作台仅面向 Binance demo API 和本地回测数据。网页不会接入主网实盘；提交订单前必须勾选 demo 确认。
            </p>
            <div class="mt-3 text-xs text-slate-500">Total free fields: {{ formatNumber(totalFreeAssets, 4) }}</div>
          </section>
        </div>
      </aside>
    </div>
  </div>
</template>

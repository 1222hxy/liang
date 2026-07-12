<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { LayoutGrid, Maximize2, Wifi, WifiOff, Star, AlertTriangle } from '@lucide/vue'
import { apiGet, apiPost } from '../../api'
import { useTheme } from '../../composables/useTheme.js'
import { useOrderBook } from '../../composables/useOrderBook.js'
import { useMarketStream } from '../../composables/useMarketStream.js'
import {
  formatNumber,
  formatPrice,
  formatSymbolPair,
  roundDownStep,
  roundDownPrecision,
  stepPrecision,
  toPositiveNumber,
  splitSymbol,
  clampDigits,
} from '../../composables/formatters.js'
import KlineChart from '../shared/KlineChart.vue'
import OrderBookWidget from '../shared/OrderBookWidget.vue'
import SpotTickerBar from './SpotTickerBar.vue'
import SpotOrderForm from './SpotOrderForm.vue'
import SpotMarketList from './SpotMarketList.vue'
import SpotRecentTrades from './SpotRecentTrades.vue'

const emit = defineEmits(['symbol-change'])

const { theme } = useTheme()

// ─── Constants ──────────────────────────────────────
const intervals = ['1m', '5m', '15m', '1h', '4h', '1d']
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
const orderBookPrecisions = [0.01, 0.1, 1, 10]
const orderTicketTypes = [
  { id: 'limit', label: '限价', enabled: true },
  { id: 'market', label: '市价', enabled: true },
  { id: 'stop', label: '止盈止损', enabled: true },
]
const orderTicketMarks = [0, 25, 50, 75, 100]

// ─── State ──────────────────────────────────────────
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
const chartInfoTab = ref('chart') // 'chart' | 'info'
const marketTicker24 = ref(null)
const marketSymbolInfo = ref(null)
const marketCandles = ref([])
const latestTrade = ref(null)
const recentTrades = ref([])
const tradeHistory = ref([])
const balances = ref([])
const credentials = ref({ apiKey: false, apiSecret: false })
const error = ref('')
const loading = reactive({ market: false, order: false, balances: false })

const ticketType = ref('limit')
const buyTicket = reactive({ price: '', quantity: '', amount: '', percent: 0, triggerPrice: '' })
const sellTicket = reactive({ price: '', quantity: '', amount: '', percent: 0, triggerPrice: '' })
const confirm = ref(false)

const klineChart = ref(null)

const { orderBook, setDepth, reset: resetBook } = useOrderBook()
const stream = useMarketStream({
  getSymbol: () => symbol.value,
  getInterval: () => marketInterval.value,
  depth: '20',
  isActive: () => true,
  onDepth: (bids, asks) => setDepth(bids, asks),
  onTrade: (payload) => {
    latestTrade.value = payload
    recentTrades.value = [payload, ...recentTrades.value].slice(0, 40)
  },
  onKline: (payload) => {
    const candle = toChartCandle(payload)
    const next = [...marketCandles.value]
    const index = next.findIndex((item) => item.time === candle.time)
    if (index >= 0) next[index] = candle
    else next.push(candle)
    marketCandles.value = next.slice(-600)
  },
})

// ─── Computed ───────────────────────────────────────
const credentialsReady = computed(
  () => Boolean(credentials.value?.apiKey) && Boolean(credentials.value?.apiSecret),
)
const marketPair = computed(() => splitSymbol(symbol.value))
const marketDisplaySymbol = computed(() =>
  marketPair.value.quote ? `${marketPair.value.base}/${marketPair.value.quote}` : symbol.value,
)
const marketBaseAsset = computed(() => marketPair.value.base || 'Base')
const marketQuote = computed(() => marketPair.value.quote || marketQuoteAsset.value || 'Quote')
const marketPrice = computed(() => latestTrade.value?.price ?? marketTicker24.value?.lastPrice ?? '--')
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
const isStopTicket = computed(() => ticketType.value === 'stop')
const isMarketTicket = computed(() => ticketType.value === 'market')
const effectiveBuyPrice = computed(() =>
  (isLimitTicket.value || isStopTicket.value) ? toPositiveNumber(buyTicket.price) : marketNumericPrice.value,
)
const effectiveSellPrice = computed(() =>
  (isLimitTicket.value || isStopTicket.value) ? toPositiveNumber(sellTicket.price) : marketNumericPrice.value,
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

const marketChangeClass = computed(() => {
  const value = Number(marketTicker24.value?.priceChangePercent ?? 0)
  if (value > 0) return 'text-emerald-700'
  if (value < 0) return 'text-rose-700'
  return 'text-slate-700'
})
const marketTickerStats = computed(() => [
  { label: '24h涨跌', value: `${formatNumber(marketTicker24.value?.priceChangePercent, 2)}%`, class: marketChangeClass.value },
  { label: '24h最高价', value: formatPrice(marketTicker24.value?.highPrice) },
  { label: '24h最低价', value: formatPrice(marketTicker24.value?.lowPrice) },
  { label: `24h 成交量(${marketBaseAsset.value})`, value: formatNumber(marketTicker24.value?.volume, 2) },
  { label: '24h 成交额', value: formatNumber(marketTicker24.value?.quoteVolume, 0) },
  { label: '市场标签', value: '交付', class: 'text-amber-soft' },
])
const spread = computed(() => {
  const ask = orderBook.asks[0]?.price
  const bid = orderBook.bids[0]?.price
  if (!ask || !bid) return null
  return Number(ask) - Number(bid)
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
const marketListEmptyText = computed(() =>
  activeMarketCategory.value === 'favorites' ? '暂无收藏交易对' : '暂无真实市场数据',
)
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
const bookMaxVisibleRows = computed(() => (orderBookDisplay.value === 'split' ? 12 : 24))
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

// ─── Lifecycle ──────────────────────────────────────
onMounted(async () => {
  await loadHealth()
  await ensurePage()
})

onBeforeUnmount(() => {
  stream.stop()
})

watch(ticketType, (mode) => {
  buyTicket.percent = 0
  sellTicket.percent = 0
  buyTicket.triggerPrice = ''
  sellTicket.triggerPrice = ''
  if (mode === 'limit' || mode === 'stop') {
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

// ─── Data loading ───────────────────────────────────
async function loadHealth() {
  try {
    const h = await apiGet('/api/health')
    credentials.value = h.credentials || { apiKey: false, apiSecret: false }
  } catch { /* ok */ }
}

async function ensurePage() {
  marketSymbolInput.value = symbol.value
  await Promise.allSettled([
    loadMarketSymbols(),
    loadMarketSymbolInfo(),
    credentialsReady.value ? loadBalances() : Promise.resolve(),
    reloadMarket({ resetBook: true, resetTrades: true, resetTicker: true }),
  ])
}

async function reloadMarket(options = {}) {
  const {
    resetBook: doResetBook = true,
    resetTrades = true,
    resetTicker = false,
    restartBook = true,
    restartKline = true,
    reloadTicker = true,
    reloadKlines = true,
  } = options
  if (restartBook) stream.stop('book')
  if (restartKline) stream.stop('kline')
  resetMarketData({ resetBook: doResetBook, resetTrades, resetTicker })
  await withLoading('market', async () => {
    const tasks = []
    if (reloadKlines) tasks.push(loadMarketKlines())
    if (reloadTicker) tasks.push(loadMarketTicker24())
    tasks.push(loadMarketSymbolInfo())
    tasks.push(loadMarketDepthSnapshot(), loadMarketRecentTrades())
    if (tasks.length) await Promise.all(tasks)
    if (restartBook) stream.connect('book')
    else stream.ensure('book')
    if (restartKline) stream.connect('kline')
    else stream.ensure('kline')
  })
}

async function loadMarketSymbols() {
  const payload = await apiGet(
    `/api/market/symbols?quoteAsset=${encodeURIComponent(marketQuoteAsset.value)}&limit=500`,
  )
  marketSymbols.value = payload.symbols || []
}

async function loadMarketSymbolInfo() {
  marketSymbolInfo.value = await apiGet(`/api/market/symbol-info?symbol=${encodeURIComponent(symbol.value)}`)
}

async function loadMarketTicker24() {
  marketTicker24.value = await apiGet(`/api/market/ticker24?symbol=${encodeURIComponent(symbol.value)}`)
}

async function loadMarketKlines() {
  const payload = await apiGet(
    `/api/market/klines?symbol=${encodeURIComponent(symbol.value)}&interval=${encodeURIComponent(marketInterval.value)}&limit=500`,
  )
  marketCandles.value = (payload.klines || []).map(toChartCandle)
  nextTick(() => klineChart.value?.fitContent())
}

async function loadMarketDepthSnapshot() {
  const payload = await apiGet(`/api/market/depth?symbol=${encodeURIComponent(symbol.value)}&limit=100`)
  setDepth(payload.bids || [], payload.asks || [])
}

async function loadMarketRecentTrades() {
  const payload = await apiGet(`/api/market/recent-trades?symbol=${encodeURIComponent(symbol.value)}&limit=40`)
  recentTrades.value = payload.trades || []
  latestTrade.value = recentTrades.value[0] || null
}

async function loadBalances() {
  return withLoading('balances', async () => {
    const payload = await apiGet('/api/account/balances?nonzero_only=true')
    balances.value = payload.balances || []
  })
}

async function loadTradeHistory() {
  const payload = await apiGet(`/api/orders/trades?symbol=${encodeURIComponent(symbol.value)}&limit=100`)
  tradeHistory.value = payload.data || []
}

function resetMarketData({ resetBook: doResetBook = true, resetTrades = true, resetTicker = false } = {}) {
  if (resetTrades) {
    latestTrade.value = null
    recentTrades.value = []
  }
  if (doResetBook) resetBook()
  if (resetTicker) marketTicker24.value = null
}

// ─── Chart / view controls ─────────────────────────
function setChartMode(mode) {
  if (chartMode.value === mode) return
  chartMode.value = mode
  if (mode !== 'depth') {
    nextTick(() => klineChart.value?.fitContent())
  }
}

function toggleChartExpanded() {
  chartExpanded.value = !chartExpanded.value
  if (chartExpanded.value) {
    showMarketOrderTicket.value = false
  }
  nextTick(() => klineChart.value?.fitContent())
}

function toggleOrderTicketVisibility() {
  showMarketOrderTicket.value = !showMarketOrderTicket.value
}

async function setMarketTradeTab(tab) {
  if (marketTradeTab.value === tab) return
  marketTradeTab.value = tab
  if (tab === 'mine' && credentialsReady.value && !tradeHistory.value.length) {
    await withLoading('market', loadTradeHistory)
  }
}

// ─── Symbol / interval / quote ─────────────────────
function applyMarketSymbol() {
  const nextSymbol = marketSymbolInput.value.trim().toUpperCase()
  if (!nextSymbol) return
  if (symbol.value === nextSymbol) return
  symbol.value = nextSymbol
  resetTicketInputs('BUY')
  resetTicketInputs('SELL')
  buyTicket.price = ''
  sellTicket.price = ''
  emit('symbol-change', nextSymbol)
  reloadMarket({ resetBook: true, resetTrades: true, resetTicker: true })
}

function selectMarketSymbol(nextSymbol) {
  marketSymbolInput.value = nextSymbol
  applyMarketSymbol()
}

async function setMarketQuoteAsset(asset) {
  if (marketQuoteAsset.value === asset) return
  marketQuoteAsset.value = asset
  await withLoading('market', loadMarketSymbols)
}

function setMarketInterval(interval) {
  if (marketInterval.value === interval) return
  marketInterval.value = interval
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

// ─── Favorites ─────────────────────────────────────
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

// ─── Order ticket ──────────────────────────────────
function ticketOf(side) {
  return side === 'BUY' ? buyTicket : sellTicket
}

function assetBalance(asset) {
  const normalized = String(asset || '').toUpperCase()
  const item = balances.value.find((balance) => String(balance.asset || '').toUpperCase() === normalized)
  return {
    free: Number(item?.free || 0),
    locked: Number(item?.locked || 0),
  }
}

function evaluateTicket(side) {
  const isBuy = side === 'BUY'
  const ticket = ticketOf(side)
  const price = isBuy ? effectiveBuyPrice.value : effectiveSellPrice.value
  const quantity = isBuy ? buyOrderQuantity.value : sellOrderQuantity.value
  const amount = isBuy ? buyOrderAmount.value : sellOrderAmount.value
  const payload = {
    symbol: symbol.value,
    side,
    confirm: confirm.value,
    recvWindow: 5000,
  }
  if (isLimitTicket.value || isStopTicket.value) {
    payload.type = isStopTicket.value ? 'STOP_LOSS_LIMIT' : 'LIMIT'
    payload.timeInForce = isStopTicket.value ? 'GTC' : 'GTC'
    payload.price = roundDownStep(price, priceTickSize.value)
    if (isStopTicket.value) {
      payload.stopPrice = roundDownStep(toPositiveNumber(ticket.triggerPrice), priceTickSize.value)
    }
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
  if ((isLimitTicket.value || isStopTicket.value) && price <= 0) return { ...result, reason: '请输入价格' }
  if (isStopTicket.value && toPositiveNumber(ticket.triggerPrice) <= 0) return { ...result, reason: '请输入触发价' }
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
  if (!confirm.value) return { ...result, reason: '请勾选 Demo 确认' }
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

async function placeQuickDemoOrder(side) {
  const validation = side === 'BUY' ? buyValidation.value : sellValidation.value
  if (!validation.ok) return
  await withLoading('order', async () => {
    await apiPost('/api/orders/place', validation.payload)
    resetTicketInputs(side)
    await loadBalances()
  })
}

// ─── Order form event wiring ───────────────────────
function onTicketTriggerInput(side, value) {
  ticketOf(side).triggerPrice = value
}
function onTicketPriceEmit(side, value) {
  ticketOf(side).price = value
  onTicketPriceInput(side)
}
function onTicketQuantityEmit(side, value) {
  ticketOf(side).quantity = value
  onTicketQuantityInput(side)
}
function onTicketAmountEmit(side, value) {
  ticketOf(side).amount = value
  onTicketAmountInput(side)
}

// ─── Helpers ────────────────────────────────────────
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

function tradeSide(item) {
  if (item.isBuyer === true) return 'BUY'
  if (item.isBuyer === false) return 'SELL'
  return item.side || '--'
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

function defaultShowMarketOrderTicket() {
  return typeof window === 'undefined' ? true : window.innerWidth >= 1280
}
</script>

<template>
  <div
    class="grid min-h-[calc(100vh-57px)] min-w-0 grid-cols-1 overflow-x-hidden xl:min-h-[calc(100vh-57px)] xl:grid-cols-[352px_minmax(0,1fr)_300px] 2xl:grid-cols-[384px_minmax(0,1fr)_336px]"
  >
    <!-- LEFT: Order book -->
    <aside class="order-2 min-w-0 border-b border-line bg-ink-950 lg:border-b-0 lg:border-r xl:order-none xl:min-h-0">
      <section class="market-book-panel">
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
        <OrderBookWidget
          :bids="orderBook.bids"
          :asks="orderBook.asks"
          :display="orderBookDisplay"
          :precision="orderBookPrecision"
          :precision-options="orderBookPrecisions"
          :max-visible-rows="bookMaxVisibleRows"
          :spread="spread"
          :last-price="marketNumericPrice"
          :trend="marketTrend"
          :price-precision="priceDisplayDigits"
          :quantity-precision="quantityDisplayDigits"
          :quote-asset="marketQuote"
          :base-asset="marketBaseAsset"
          :cumulative="false"
          @update:display="orderBookDisplay = $event"
          @update:precision="orderBookPrecision = $event"
        />
        <div class="border-t border-line px-5 py-2 text-xs text-emerald-600">系统连接稳定</div>
      </section>
    </aside>

    <!-- CENTER: Ticker + Chart + Order ticket -->
    <main class="order-1 min-w-0 space-y-4 p-4 sm:p-6 xl:order-none xl:min-h-0 xl:p-0">
      <div v-if="error" class="flex items-start gap-3 border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700">
        <AlertTriangle class="mt-0.5 h-4 w-4 shrink-0" />
        <span>{{ error }}</span>
      </div>

      <section class="market-center">
        <SpotTickerBar
          :display-symbol="marketDisplaySymbol"
          :base-asset="marketBaseAsset"
          :price="marketPrice"
          :price-digits="priceDisplayDigits"
          :is-favorite="isFavoriteSymbol(symbol)"
          :stats="marketTickerStats"
          @toggle-favorite="toggleFavoriteSymbol(symbol)"
        />

        <section class="market-chart-panel">
          <div class="market-chart-toolbar">
            <div class="market-chart-section-tabs">
              <button
                class="h-full px-1 text-sm font-semibold transition border-b-2"
                :class="chartInfoTab === 'chart' ? 'border-amber-300' : 'border-transparent text-slate-400'"
                @click="chartInfoTab = 'chart'"
              >图表</button>
              <button
                class="h-full px-1 text-sm font-semibold transition border-b-2"
                :class="chartInfoTab === 'info' ? 'border-amber-300' : 'border-transparent text-slate-400'"
                @click="chartInfoTab = 'info'"
              >币种信息</button>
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
              <div class="market-stream-status" :class="stream.status.value === 'live' ? 'text-emerald-600' : 'text-slate-400'">
                <span class="inline-flex h-4 w-4 items-center justify-center">
                  <Wifi v-show="stream.status.value === 'live'" class="h-4 w-4" />
                  <WifiOff v-show="stream.status.value !== 'live'" class="h-4 w-4" />
                </span>
                <span class="inline-block w-16">{{ stream.status.value }}</span>
              </div>
            </div>
          </div>
          <div class="market-chart-body">
            <div v-show="chartMode !== 'depth'" class="market-chart-canvas w-full" :class="chartHeightClass">
              <KlineChart
                ref="klineChart"
                :candles="marketCandles"
                :theme="theme"
                :height="chartExpanded ? 460 : 300"
                :show-ma="true"
                :show-volume="true"
              />
            </div>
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
            <div v-if="stream.error.value" class="mt-3 border border-rose-200 bg-rose-50 p-2 text-sm text-rose-700">
              {{ stream.error.value }}
            </div>
          </div>
        </section>

        <!-- Coin Info Tab -->
        <section v-show="chartInfoTab === 'info'" class="market-chart-panel">
          <div class="market-chart-body">
            <div class="p-5 space-y-3 max-h-[460px] overflow-y-auto">
              <h3 class="text-sm font-semibold">交易参数</h3>
              <div class="grid grid-cols-2 gap-x-6 gap-y-2 text-xs">
                <div class="flex justify-between py-1.5 border-b border-dashed" style="border-color: var(--color-Line)">
                  <span style="color: var(--color-TertiaryText)">最小价格波动</span>
                  <span class="font-mono">{{ formatNumber(marketTradingRules.priceFilter?.tickSize, 8) }} {{ marketQuote }}</span>
                </div>
                <div class="flex justify-between py-1.5 border-b border-dashed" style="border-color: var(--color-Line)">
                  <span style="color: var(--color-TertiaryText)">最小下单数量</span>
                  <span class="font-mono">{{ formatNumber(minOrderQuantity, baseAssetPrecision) }} {{ marketBaseAsset }}</span>
                </div>
                <div class="flex justify-between py-1.5 border-b border-dashed" style="border-color: var(--color-Line)">
                  <span style="color: var(--color-TertiaryText)">最小下单总金额</span>
                  <span class="font-mono">{{ formatNumber(minOrderNotional, 2) }} {{ marketQuote }}</span>
                </div>
                <div class="flex justify-between py-1.5 border-b border-dashed" style="border-color: var(--color-Line)">
                  <span style="color: var(--color-TertiaryText)">最大下单数量</span>
                  <span class="font-mono">{{ formatNumber(marketTradingRules.lotSize?.maxQty || marketTradingRules.marketLotSize?.maxQty, 2) || '--' }} {{ marketBaseAsset }}</span>
                </div>
                <div class="flex justify-between py-1.5 border-b border-dashed" style="border-color: var(--color-Line)">
                  <span style="color: var(--color-TertiaryText)">限价单最大挂单数量</span>
                  <span class="font-mono">{{ formatNumber(marketTradingRules.maxNumOrders, 0) || '200' }}</span>
                </div>
                <div class="flex justify-between py-1.5 border-b border-dashed" style="border-color: var(--color-Line)">
                  <span style="color: var(--color-TertiaryText)">条件单最大挂单数量</span>
                  <span class="font-mono">{{ formatNumber(marketTradingRules.maxNumAlgoOrders, 0) || '5' }}</span>
                </div>
                <div class="flex justify-between py-1.5 border-b border-dashed" style="border-color: var(--color-Line)">
                  <span style="color: var(--color-TertiaryText)">最小数量波动</span>
                  <span class="font-mono">{{ formatNumber(marketTradingRules.marketLotSize?.stepSize || marketTradingRules.lotSize?.stepSize, baseAssetPrecision) }} {{ marketBaseAsset }}</span>
                </div>
                <div class="flex justify-between py-1.5 border-b border-dashed" style="border-color: var(--color-Line)">
                  <span style="color: var(--color-TertiaryText)">价格精度</span>
                  <span class="font-mono">{{ formatNumber(priceTickSize, 8) }}</span>
                </div>
              </div>
            </div>
          </div>
        </section>

        <SpotOrderForm
          v-if="showMarketOrderTicket"
          :order-ticket-types="orderTicketTypes"
          :ticket-type="ticketType"
          :is-limit-ticket="isLimitTicket"
          :is-stop-ticket="isStopTicket"
          :is-market-ticket="isMarketTicket"
          :order-ticket-marks="orderTicketMarks"
          :quote="marketQuote"
          :base-asset="marketBaseAsset"
          :min-order-notional="minOrderNotional"
          :quantity-step-size="quantityStepSize"
          :price-tick-size="priceTickSize"
          :quote-amount-step="quoteAmountStep"
          :base-asset-precision="baseAssetPrecision"
          :confirm="confirm"
          :quote-balance-free="quoteBalance.free"
          :base-balance-free="baseBalance.free"
          :buy-ticket="buyTicket"
          :sell-ticket="sellTicket"
          :buy-order-quantity="buyOrderQuantity"
          :buy-order-amount="buyOrderAmount"
          :sell-order-quantity="sellOrderQuantity"
          :sell-order-amount="sellOrderAmount"
          :buy-validation="buyValidation"
          :sell-validation="sellValidation"
          :loading-order="loading.order"
          @update:ticket-type="ticketType = $event"
          @update:confirm="confirm = $event"
          @input-trigger="onTicketTriggerInput"
          @input-price="onTicketPriceEmit"
          @input-quantity="onTicketQuantityEmit"
          @input-amount="onTicketAmountEmit"
          @apply-percent="applyTicketPercent"
          @fill-price="fillTicketPrice"
          @submit="placeQuickDemoOrder"
        />
      </section>
    </main>

    <!-- RIGHT: Symbol list + recent trades -->
    <aside class="order-3 min-w-0 border-t border-line bg-ink-950 p-0 lg:border-l lg:border-t-0 xl:order-none xl:min-h-0">
      <div class="market-right">
        <SpotMarketList
          v-model:symbol-input="marketSymbolInput"
          :symbol-options="marketSymbolOptions"
          :category-tabs="marketCategoryTabs"
          :active-category="activeMarketCategory"
          :quote-tabs="marketQuoteTabs"
          :quote-asset="marketQuoteAsset"
          :rows="marketListRows"
          :has-rows="marketListHasRows"
          :empty-text="marketListEmptyText"
          @submit="applyMarketSymbol"
          @update:active-category="activeMarketCategory = $event"
          @set-quote="setMarketQuoteAsset"
          @select-symbol="selectMarketSymbol"
          @toggle-favorite="toggleFavoriteSymbol"
        />

        <SpotRecentTrades
          :trade-tab="marketTradeTab"
          :rows="marketTradeRows"
          :has-rows="marketTradeHasRows"
          :empty-text="marketTradeEmptyText"
          :price-digits="priceDisplayDigits"
          :quantity-digits="quantityDisplayDigits"
          @set-tab="setMarketTradeTab"
        />
      </div>
    </aside>
  </div>
</template>

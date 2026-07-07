<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { CandlestickSeries, HistogramSeries, createChart } from 'lightweight-charts'
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  Gauge,
  RefreshCw,
  Wallet,
  Wifi,
  WifiOff,
} from '@lucide/vue'
import { apiGet, apiPost } from '../../api'

const intervals = ['1m', '5m', '15m', '1h', '4h', '1d']
const leverageMarks = [1, 5, 10, 20, 50, 75, 125]

const symbol = ref('BTCUSDT')
const symbolInput = ref('BTCUSDT')
const interval = ref('1m')
const marginType = ref('CROSSED')
const leverage = ref(20)
const orderType = ref('LIMIT')

const credentials = ref({ apiKey: false, apiSecret: false })
const dualSidePosition = ref(true)
const symbols = ref([])
const symbolInfo = ref(null)
const ticker24 = ref(null)
const markPrice = ref(null)
const candles = ref([])
const orderBook = reactive({ bids: [], asks: [] })
const account = ref(null)
const positions = ref([])
const openOrders = ref([])

const streamStatus = ref('idle')
const streamError = ref('')
const error = ref('')
const notice = ref('')
const loading = reactive({ market: false, account: false, order: false })

const longForm = reactive({ price: '', quantity: '', confirm: false })
const shortForm = reactive({ price: '', quantity: '', confirm: false })

const chartEl = ref(null)
let chart = null
let candleSeries = null
let volumeSeries = null
let resizeObserver = null
let socket = null
let reconnectTimer = null
let reconnectAttempt = 0
let manuallyClosed = false
let started = false

const credentialsReady = computed(() => Boolean(credentials.value.apiKey && credentials.value.apiSecret))
const pair = computed(() => splitSymbol(symbol.value))
const baseAsset = computed(() => pair.value.base || 'BTC')
const quoteAsset = computed(() => pair.value.quote || 'USDT')
const displaySymbol = computed(() => `${baseAsset.value}/${quoteAsset.value} 永续`)
const tickSize = computed(() => Number(symbolInfo.value?.priceFilter?.tickSize || 0.1))
const stepSize = computed(() => Number(symbolInfo.value?.lotSize?.stepSize || 0.001))
const pricePrecision = computed(() => Number(symbolInfo.value?.pricePrecision ?? 2))
const quantityPrecision = computed(() => Number(symbolInfo.value?.quantityPrecision ?? 3))
const lastPrice = computed(() => Number(markPrice.value?.markPrice || ticker24.value?.lastPrice || 0))
const changePercent = computed(() => Number(ticker24.value?.priceChangePercent ?? 0))
const changeClass = computed(() =>
  changePercent.value > 0 ? 'text-[#2ebd85]' : changePercent.value < 0 ? 'text-[#f6465d]' : 'text-slate-600',
)

const fundingRate = computed(() => Number(markPrice.value?.lastFundingRate ?? 0))
const nextFundingTime = computed(() => markPrice.value?.nextFundingTime || null)

const overviewCards = computed(() => [
  { label: '钱包余额', value: formatNumber(account.value?.totalWalletBalance, 2), suffix: 'USDT' },
  { label: '保证金余额', value: formatNumber(account.value?.totalMarginBalance, 2), suffix: 'USDT' },
  {
    label: '未实现盈亏',
    value: formatNumber(account.value?.totalUnrealizedProfit, 2),
    suffix: 'USDT',
    class: pnlClass(account.value?.totalUnrealizedProfit),
  },
  { label: '可用余额', value: formatNumber(account.value?.availableBalance, 2), suffix: 'USDT' },
])

const marginRatio = computed(() => {
  const maint = Number(account.value?.totalMaintMargin || 0)
  const marginBalance = Number(account.value?.totalMarginBalance || 0)
  if (marginBalance <= 0) return null
  return maint / marginBalance
})

const askRows = computed(() => orderBook.asks.slice(0, 10).reverse())
const bidRows = computed(() => orderBook.bids.slice(0, 10))
const bookMaxAmount = computed(() =>
  Math.max(1, ...askRows.value.map(rowAmount), ...bidRows.value.map(rowAmount)),
)

onMounted(async () => {
  await loadHealth()
  await ensurePage()
})

onBeforeUnmount(() => {
  stopStream()
  destroyChart()
})

watch(orderType, (mode) => {
  if (mode === 'MARKET') {
    longForm.price = ''
    shortForm.price = ''
  } else if (lastPrice.value > 0) {
    if (!Number(longForm.price)) longForm.price = String(lastPrice.value)
    if (!Number(shortForm.price)) shortForm.price = String(lastPrice.value)
  }
})

watch(lastPrice, (price) => {
  if (orderType.value !== 'LIMIT' || price <= 0) return
  if (!Number(longForm.price)) longForm.price = String(price)
  if (!Number(shortForm.price)) shortForm.price = String(price)
})

async function loadHealth() {
  try {
    const health = await apiGet('/api/health')
    credentials.value = health.credentials || { apiKey: false, apiSecret: false }
  } catch (err) {
    // health failures surface elsewhere; ignore here
  }
}

async function ensurePage() {
  symbolInput.value = symbol.value
  await nextTick()
  initChart()
  if (!started) {
    started = true
    await Promise.allSettled([
      loadSymbols(),
      loadSymbolInfo(),
      reloadMarket(),
      loadPositionMode(),
      loadAccountAndPositions(),
    ])
    return
  }
  await reloadMarket()
}

async function reloadMarket() {
  stopStream()
  orderBook.bids = []
  orderBook.asks = []
  await withLoading('market', async () => {
    await Promise.all([loadKlines(), loadTicker24(), loadMarkPrice(), loadDepthSnapshot(), loadSymbolInfo()])
  })
  connectStream()
}

async function loadSymbols() {
  const payload = await apiGet('/api/futures/symbols?quoteAsset=USDT&limit=200')
  symbols.value = payload.symbols || []
}

async function loadSymbolInfo() {
  symbolInfo.value = await apiGet(`/api/futures/symbol-info?symbol=${encodeURIComponent(symbol.value)}`)
}

async function loadTicker24() {
  ticker24.value = await apiGet(`/api/futures/ticker24?symbol=${encodeURIComponent(symbol.value)}`)
}

async function loadMarkPrice() {
  markPrice.value = await apiGet(`/api/futures/mark-price?symbol=${encodeURIComponent(symbol.value)}`)
}

async function loadKlines() {
  const payload = await apiGet(
    `/api/futures/klines?symbol=${encodeURIComponent(symbol.value)}&interval=${encodeURIComponent(interval.value)}&limit=500`,
  )
  candles.value = (payload.klines || []).map(toChartCandle)
  syncChart(candles.value)
  chart?.timeScale().fitContent()
}

async function loadDepthSnapshot() {
  const payload = await apiGet(`/api/futures/depth?symbol=${encodeURIComponent(symbol.value)}&limit=20`)
  orderBook.bids = payload.bids || []
  orderBook.asks = payload.asks || []
}

async function loadPositionMode() {
  if (!credentialsReady.value) return
  try {
    const payload = await apiGet('/api/futures/position-mode')
    dualSidePosition.value = Boolean(payload.dualSidePosition)
  } catch (err) {
    // non-fatal; default to hedge display
  }
}

async function loadAccountAndPositions() {
  if (!credentialsReady.value) {
    account.value = null
    positions.value = []
    openOrders.value = []
    return
  }
  await withLoading('account', async () => {
    const results = await Promise.allSettled([
      apiGet('/api/futures/account'),
      apiGet(`/api/futures/positions?symbol=${encodeURIComponent(symbol.value)}`),
      apiGet(`/api/futures/orders/open?symbol=${encodeURIComponent(symbol.value)}`),
    ])
    if (results[0].status === 'fulfilled') account.value = results[0].value
    if (results[1].status === 'fulfilled') positions.value = results[1].value.positions || []
    if (results[2].status === 'fulfilled') openOrders.value = results[2].value.data || []
    const failures = results.filter((r) => r.status === 'rejected').map((r) => r.reason?.message || String(r.reason))
    if (failures.length) error.value = failures[0]
  })
}

function applySymbol() {
  const next = symbolInput.value.trim().toUpperCase()
  if (!next || next === symbol.value) return
  symbol.value = next
  longForm.price = ''
  shortForm.price = ''
  reloadMarket()
  loadAccountAndPositions()
}

function selectSymbol(next) {
  symbolInput.value = next
  applySymbol()
}

function setInterval_(value) {
  if (interval.value === value) return
  interval.value = value
  stopStream()
  loadKlines().then(connectStream)
}

async function applyLeverage() {
  if (!credentialsReady.value) return
  await withLoading('order', async () => {
    await apiPost('/api/futures/leverage', { symbol: symbol.value, leverage: Number(leverage.value) })
    notice.value = `已设置 ${symbol.value} 杠杆为 ${leverage.value}x`
  })
}

async function applyMarginType(type) {
  marginType.value = type
  if (!credentialsReady.value) return
  await withLoading('order', async () => {
    try {
      await apiPost('/api/futures/margin-type', { symbol: symbol.value, marginType: type })
      notice.value = `已切换为${type === 'ISOLATED' ? '逐仓' : '全仓'}`
    } catch (err) {
      // -4046 = no need to change margin type; treat as already-applied
      if (!String(err.message || '').includes('4046')) throw err
    }
  })
}

function orderFormOf(side) {
  return side === 'LONG' ? longForm : shortForm
}

function fillPrice(side) {
  if (lastPrice.value > 0) orderFormOf(side).price = String(lastPrice.value)
}

function evaluateOrder(side) {
  const form = orderFormOf(side)
  const price = orderType.value === 'LIMIT' ? Number(form.price) : lastPrice.value
  const quantity = roundStep(Number(form.quantity), stepSize.value)
  const payload = {
    symbol: symbol.value,
    side: side === 'LONG' ? 'BUY' : 'SELL',
    positionSide: dualSidePosition.value ? side : 'BOTH',
    type: orderType.value,
    quantity,
    confirm: form.confirm,
  }
  if (orderType.value === 'LIMIT') {
    payload.price = roundStep(price, tickSize.value)
    payload.timeInForce = 'GTC'
  }
  const result = { ok: false, reason: '', payload, cost: 0 }
  if (!credentialsReady.value) return { ...result, reason: '缺少 Demo API Key' }
  if (orderType.value === 'LIMIT' && !(price > 0)) return { ...result, reason: '请输入价格' }
  if (lastPrice.value <= 0) return { ...result, reason: '等待行情价' }
  if (!(quantity > 0)) return { ...result, reason: '请输入数量' }
  const cost = (price * quantity) / Math.max(1, Number(leverage.value))
  if (!form.confirm) return { ...result, cost, reason: '请勾选 Demo 确认' }
  return { ...result, ok: true, cost }
}

const longEval = computed(() => evaluateOrder('LONG'))
const shortEval = computed(() => evaluateOrder('SHORT'))

async function submitOrder(side) {
  const evaluation = side === 'LONG' ? longEval.value : shortEval.value
  if (!evaluation.ok) return
  error.value = ''
  notice.value = ''
  await withLoading('order', async () => {
    await apiPost('/api/futures/orders/place', evaluation.payload)
    const form = orderFormOf(side)
    form.quantity = ''
    notice.value = `${side === 'LONG' ? '做多' : '做空'}委托已提交`
    await loadAccountAndPositions()
  })
}

async function closePosition(position) {
  if (!credentialsReady.value) return
  const amt = Math.abs(Number(position.positionAmt || 0))
  if (!(amt > 0)) return
  error.value = ''
  await withLoading('order', async () => {
    await apiPost('/api/futures/orders/place', {
      symbol: position.symbol,
      side: Number(position.positionAmt) > 0 ? 'SELL' : 'BUY',
      positionSide: dualSidePosition.value ? position.positionSide : 'BOTH',
      type: 'MARKET',
      quantity: roundStep(amt, stepSize.value),
      reduceOnly: !dualSidePosition.value,
      confirm: true,
    })
    notice.value = `已市价平仓 ${position.symbol} ${position.positionSide}`
    await loadAccountAndPositions()
  })
}

async function cancelOrder() {
  if (!credentialsReady.value || !openOrders.value.length) return
  await withLoading('order', async () => {
    await apiPost('/api/futures/orders/cancel-all', { symbol: symbol.value, confirm: true })
    notice.value = '已撤销全部委托'
    await loadAccountAndPositions()
  })
}

async function refreshAll() {
  await Promise.allSettled([loadTicker24(), loadMarkPrice(), loadAccountAndPositions()])
}

// --- chart ---
function initChart() {
  if (chart || !chartEl.value) return
  chart = createChart(chartEl.value, {
    autoSize: false,
    height: 420,
    layout: {
      background: { color: '#ffffff' },
      textColor: '#707a8a',
      fontFamily: 'BinanceNova, Arial, Helvetica Neue, sans-serif',
      attributionLogo: false,
    },
    grid: { vertLines: { color: '#f1f3f5' }, horzLines: { color: '#f1f3f5' } },
    rightPriceScale: { borderColor: '#eaecef', scaleMargins: { top: 0.08, bottom: 0.28 } },
    timeScale: { borderColor: '#eaecef', timeVisible: true, secondsVisible: false },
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
  volumeSeries = chart.addSeries(HistogramSeries, {
    priceFormat: { type: 'volume' },
    priceScaleId: 'volume',
    lastValueVisible: false,
    priceLineVisible: false,
  })
  chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.8, bottom: 0 }, borderVisible: false })
  if (candles.value.length) syncChart(candles.value)
  resizeObserver = new ResizeObserver(() => {
    if (chart && chartEl.value) chart.resize(chartEl.value.clientWidth, chartEl.value.clientHeight)
  })
  resizeObserver.observe(chartEl.value)
}

function destroyChart() {
  resizeObserver?.disconnect()
  resizeObserver = null
  chart?.remove()
  chart = null
  candleSeries = null
  volumeSeries = null
}

function syncChart(rows) {
  candleSeries?.setData(rows)
  volumeSeries?.setData(
    rows.map((item) => ({
      time: item.time,
      value: Number(item.volume || 0),
      color: item.close >= item.open ? 'rgba(14,203,129,0.7)' : 'rgba(246,70,93,0.7)',
    })),
  )
}

// --- websocket ---
function connectStream() {
  manuallyClosed = false
  streamStatus.value = 'connecting'
  streamError.value = ''
  const params = new URLSearchParams({
    symbol: symbol.value,
    interval: interval.value,
    depth: '20',
    includeDepth: 'true',
    includeKline: 'true',
    includeTrades: 'false',
    includeMarkPrice: 'true',
  })
  const wsProtocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  socket = new WebSocket(`${wsProtocol}//${window.location.host}/ws/futures?${params}`)
  socket.onmessage = (event) => {
    let payload
    try {
      payload = JSON.parse(event.data)
    } catch {
      return
    }
    if (payload.type === 'status') {
      streamStatus.value = payload.status
      reconnectAttempt = 0
      return
    }
    if (payload.type === 'error') {
      streamStatus.value = 'error'
      streamError.value = payload.message || 'stream error'
      return
    }
    if (payload.type === 'depth') {
      orderBook.bids = payload.bids || []
      orderBook.asks = payload.asks || []
      return
    }
    if (payload.type === 'kline') {
      const candle = toChartCandle(payload)
      const next = [...candles.value]
      const idx = next.findIndex((item) => item.time === candle.time)
      if (idx >= 0) next[idx] = candle
      else next.push(candle)
      candles.value = next.slice(-600)
      syncChart(candles.value)
    }
  }
  socket.onerror = () => {
    streamStatus.value = 'error'
    streamError.value = 'WebSocket 连接失败'
  }
  socket.onclose = () => {
    socket = null
    if (!manuallyClosed) {
      streamStatus.value = 'reconnecting'
      scheduleReconnect()
    } else if (streamStatus.value !== 'idle') {
      streamStatus.value = 'closed'
    }
  }
}

function scheduleReconnect() {
  clearTimeout(reconnectTimer)
  const delay = Math.min(10000, 1000 * 2 ** reconnectAttempt)
  reconnectAttempt += 1
  reconnectTimer = setTimeout(() => {
    if (!manuallyClosed) connectStream()
  }, delay)
}

function stopStream() {
  clearTimeout(reconnectTimer)
  reconnectTimer = null
  manuallyClosed = true
  reconnectAttempt = 0
  if (socket) {
    socket.onclose = null
    socket.close()
    socket = null
  }
  if (streamStatus.value !== 'idle') streamStatus.value = 'closed'
}

// --- helpers ---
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

function splitSymbol(value) {
  const normalized = String(value || '').toUpperCase()
  for (const quote of ['USDT', 'USDC', 'BTC', 'ETH', 'BNB']) {
    if (normalized.endsWith(quote)) return { base: normalized.slice(0, -quote.length), quote }
  }
  return { base: normalized, quote: '' }
}

function rowAmount(row) {
  return Number(row.price || 0) * Number(row.quantity || 0)
}

function roundStep(value, step) {
  const number = Number(value)
  const size = Number(step)
  if (!Number.isFinite(number) || number <= 0) return 0
  if (!Number.isFinite(size) || size <= 0) return number
  const precision = stepPrecision(size)
  return Number((Math.floor(number / size) * size).toFixed(precision))
}

function stepPrecision(step) {
  const text = String(step)
  if (text.includes('e-')) return Number(text.split('e-')[1])
  const [, decimals = ''] = text.split('.')
  return decimals.replace(/0+$/, '').length
}

function pnlClass(value) {
  const number = Number(value || 0)
  if (number > 0) return 'text-[#2ebd85]'
  if (number < 0) return 'text-[#f6465d]'
  return 'text-slate-900'
}

function isBlank(value) {
  return value === null || value === undefined || value === ''
}

function formatNumber(value, digits = 2) {
  if (isBlank(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function formatPrice(value) {
  if (isBlank(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString('en-US', {
    minimumFractionDigits: pricePrecision.value,
    maximumFractionDigits: pricePrecision.value,
  })
}

function formatSigned(value, digits = 2) {
  const number = Number(value || 0)
  const text = formatNumber(Math.abs(number), digits)
  if (number > 0) return `+${text}`
  if (number < 0) return `-${text}`
  return text
}

function formatPercent(value, digits = 2) {
  if (isBlank(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return `${(number * 100).toFixed(digits)}%`
}

function formatClock(ms) {
  if (!ms) return '--'
  return new Date(Number(ms)).toLocaleTimeString()
}
</script>

<template>
  <div class="space-y-4">
    <div v-if="error" class="flex items-start gap-3 border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700">
      <AlertTriangle class="mt-0.5 h-4 w-4 shrink-0" />
      <span>{{ error }}</span>
    </div>
    <div v-if="notice" class="border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-700">{{ notice }}</div>
    <div
      v-if="!credentialsReady"
      class="border border-amber-200 bg-amber-50 p-3 text-sm text-amber-700"
    >
      缺少 Binance Demo API Key/Secret，合约持仓、账户与下单不可用；行情与图表仍可浏览。
    </div>

    <!-- ticker strip -->
    <section class="panel flex flex-wrap items-center justify-between gap-4 p-4">
      <div class="flex items-center gap-4">
        <div class="flex h-10 w-10 items-center justify-center rounded-full bg-amber-100 text-lg text-amber-600">₿</div>
        <div>
          <div class="flex items-center gap-2">
            <input
              v-model="symbolInput"
              class="field w-32 text-base font-semibold"
              @keyup.enter="applySymbol"
            />
            <span class="rounded-sm bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-700">永续</span>
          </div>
          <div class="mt-1 text-xs text-slate-400">{{ displaySymbol }}</div>
        </div>
        <div>
          <div class="font-mono text-2xl font-semibold" :class="changeClass">{{ formatPrice(lastPrice) }}</div>
          <div class="text-xs text-slate-400">标记价</div>
        </div>
      </div>
      <div class="flex flex-wrap items-center gap-6 text-sm">
        <div>
          <div class="text-xs text-slate-400">24h 涨跌</div>
          <div class="font-mono font-semibold" :class="changeClass">{{ formatNumber(changePercent, 2) }}%</div>
        </div>
        <div>
          <div class="text-xs text-slate-400">资金费率</div>
          <div class="font-mono font-semibold" :class="pnlClass(fundingRate)">{{ formatPercent(fundingRate, 4) }}</div>
        </div>
        <div>
          <div class="text-xs text-slate-400">下次结算</div>
          <div class="font-mono">{{ formatClock(nextFundingTime) }}</div>
        </div>
        <div>
          <div class="text-xs text-slate-400">24h 最高</div>
          <div class="font-mono">{{ formatPrice(ticker24?.highPrice) }}</div>
        </div>
        <div>
          <div class="text-xs text-slate-400">24h 最低</div>
          <div class="font-mono">{{ formatPrice(ticker24?.lowPrice) }}</div>
        </div>
        <button class="btn h-9" :disabled="loading.market || loading.account" @click="refreshAll">
          <RefreshCw class="h-4 w-4" />
          刷新
        </button>
      </div>
    </section>

    <!-- overview cards -->
    <section class="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
      <div v-for="card in overviewCards" :key="card.label" class="panel p-4">
        <div class="metric-label flex items-center gap-1.5"><Wallet class="h-3.5 w-3.5" />{{ card.label }}</div>
        <div class="metric-value mt-3" :class="card.class">{{ card.value }}</div>
        <div class="mt-1 text-xs text-slate-400">{{ card.suffix }}</div>
      </div>
    </section>

    <div class="grid gap-4 xl:grid-cols-[minmax(0,1fr)_300px_360px]">
      <!-- chart -->
      <section class="panel min-w-0 p-0">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2">
          <div class="flex items-center gap-1">
            <button
              v-for="item in intervals"
              :key="item"
              class="chart-chip"
              :class="interval === item ? 'chart-chip--active' : ''"
              @click="setInterval_(item)"
            >
              {{ item }}
            </button>
          </div>
          <div class="flex items-center gap-1.5 text-xs" :class="streamStatus === 'live' ? 'text-emerald-600' : 'text-slate-400'">
            <Wifi v-if="streamStatus === 'live'" class="h-4 w-4" />
            <WifiOff v-else class="h-4 w-4" />
            <span>{{ streamStatus }}</span>
          </div>
        </div>
        <div ref="chartEl" class="h-[320px] w-full sm:h-[420px] xl:h-[460px]" />
      </section>

      <!-- order book -->
      <section class="panel p-0">
        <div class="border-b border-line px-4 py-2 text-sm font-semibold">订单簿</div>
        <div class="grid grid-cols-3 px-4 py-1 text-[11px] text-slate-400">
          <span>价格({{ quoteAsset }})</span>
          <span class="text-right">数量({{ baseAsset }})</span>
          <span class="text-right">金额</span>
        </div>
        <div class="space-y-0.5 px-2">
          <div
            v-for="(row, index) in askRows"
            :key="`ask-${index}`"
            class="relative grid grid-cols-3 px-2 py-0.5 text-xs"
          >
            <span class="absolute inset-y-0 right-0 bg-rose-100/60" :style="{ width: `${(rowAmount(row) / bookMaxAmount) * 100}%` }" />
            <span class="relative z-10 font-mono text-[#f6465d]">{{ formatPrice(row.price) }}</span>
            <span class="relative z-10 text-right font-mono">{{ formatNumber(row.quantity, quantityPrecision) }}</span>
            <span class="relative z-10 text-right font-mono text-slate-500">{{ formatNumber(rowAmount(row), 0) }}</span>
          </div>
        </div>
        <div class="my-1 border-y border-line px-4 py-1.5 font-mono text-base font-semibold" :class="changeClass">
          {{ formatPrice(lastPrice) }}
        </div>
        <div class="space-y-0.5 px-2 pb-2">
          <div
            v-for="(row, index) in bidRows"
            :key="`bid-${index}`"
            class="relative grid grid-cols-3 px-2 py-0.5 text-xs"
          >
            <span class="absolute inset-y-0 right-0 bg-emerald-100/60" :style="{ width: `${(rowAmount(row) / bookMaxAmount) * 100}%` }" />
            <span class="relative z-10 font-mono text-[#2ebd85]">{{ formatPrice(row.price) }}</span>
            <span class="relative z-10 text-right font-mono">{{ formatNumber(row.quantity, quantityPrecision) }}</span>
            <span class="relative z-10 text-right font-mono text-slate-500">{{ formatNumber(rowAmount(row), 0) }}</span>
          </div>
        </div>
      </section>

      <!-- order ticket -->
      <section class="panel space-y-3 p-4">
        <div class="flex items-center gap-2">
          <button
            class="flex-1 border px-2 py-1.5 text-xs font-semibold transition"
            :class="marginType === 'CROSSED' ? 'border-amber-400 bg-amber-50 text-amber-700' : 'border-line text-slate-500'"
            @click="applyMarginType('CROSSED')"
          >
            全仓
          </button>
          <button
            class="flex-1 border px-2 py-1.5 text-xs font-semibold transition"
            :class="marginType === 'ISOLATED' ? 'border-amber-400 bg-amber-50 text-amber-700' : 'border-line text-slate-500'"
            @click="applyMarginType('ISOLATED')"
          >
            逐仓
          </button>
        </div>

        <div>
          <div class="mb-1 flex items-center justify-between text-xs text-slate-500">
            <span class="flex items-center gap-1"><Gauge class="h-3.5 w-3.5" />杠杆</span>
            <span class="font-mono font-semibold text-amber-600">{{ leverage }}x</span>
          </div>
          <input v-model.number="leverage" type="range" min="1" max="125" step="1" class="w-full accent-amber-500" @change="applyLeverage" />
          <div class="mt-1 flex justify-between text-[10px] text-slate-400">
            <button v-for="mark in leverageMarks" :key="mark" @click="() => { leverage = mark; applyLeverage() }">{{ mark }}x</button>
          </div>
        </div>

        <div class="flex items-center gap-1">
          <button
            class="flex-1 border px-2 py-1.5 text-xs font-semibold transition"
            :class="orderType === 'LIMIT' ? 'border-slate-900 bg-slate-900 text-white' : 'border-line text-slate-500'"
            @click="orderType = 'LIMIT'"
          >
            限价
          </button>
          <button
            class="flex-1 border px-2 py-1.5 text-xs font-semibold transition"
            :class="orderType === 'MARKET' ? 'border-slate-900 bg-slate-900 text-white' : 'border-line text-slate-500'"
            @click="orderType = 'MARKET'"
          >
            市价
          </button>
        </div>

        <div class="grid grid-cols-2 gap-3">
          <!-- long -->
          <div class="space-y-2">
            <div v-if="orderType === 'LIMIT'">
              <label class="text-[11px] text-slate-400">价格</label>
              <div class="flex">
                <input v-model="longForm.price" class="field w-full text-xs" placeholder="价格" />
                <button class="border border-l-0 border-line px-1.5 text-[10px] text-slate-400" @click="fillPrice('LONG')">市价</button>
              </div>
            </div>
            <div>
              <label class="text-[11px] text-slate-400">数量 ({{ baseAsset }})</label>
              <input v-model="longForm.quantity" class="field w-full text-xs" placeholder="数量" />
            </div>
            <label class="flex items-center gap-1.5 text-[11px] text-slate-500">
              <input v-model="longForm.confirm" type="checkbox" class="accent-emerald-500" />
              Demo 确认
            </label>
            <div class="text-[10px] text-slate-400">保证金 ≈ {{ formatNumber(longEval.cost, 2) }} {{ quoteAsset }}</div>
            <button
              class="market-submit market-submit--buy w-full"
              :disabled="!longEval.ok || loading.order"
              @click="submitOrder('LONG')"
            >
              <ArrowUpRight class="h-4 w-4" />
              做多 / 开多
            </button>
            <div v-if="!longEval.ok && longEval.reason" class="text-center text-[10px] text-slate-400">{{ longEval.reason }}</div>
          </div>
          <!-- short -->
          <div class="space-y-2">
            <div v-if="orderType === 'LIMIT'">
              <label class="text-[11px] text-slate-400">价格</label>
              <div class="flex">
                <input v-model="shortForm.price" class="field w-full text-xs" placeholder="价格" />
                <button class="border border-l-0 border-line px-1.5 text-[10px] text-slate-400" @click="fillPrice('SHORT')">市价</button>
              </div>
            </div>
            <div>
              <label class="text-[11px] text-slate-400">数量 ({{ baseAsset }})</label>
              <input v-model="shortForm.quantity" class="field w-full text-xs" placeholder="数量" />
            </div>
            <label class="flex items-center gap-1.5 text-[11px] text-slate-500">
              <input v-model="shortForm.confirm" type="checkbox" class="accent-rose-500" />
              Demo 确认
            </label>
            <div class="text-[10px] text-slate-400">保证金 ≈ {{ formatNumber(shortEval.cost, 2) }} {{ quoteAsset }}</div>
            <button
              class="market-submit market-submit--sell w-full"
              :disabled="!shortEval.ok || loading.order"
              @click="submitOrder('SHORT')"
            >
              <ArrowDownRight class="h-4 w-4" />
              做空 / 开空
            </button>
            <div v-if="!shortEval.ok && shortEval.reason" class="text-center text-[10px] text-slate-400">{{ shortEval.reason }}</div>
          </div>
        </div>
        <div v-if="marginRatio !== null" class="border-t border-line pt-2 text-xs text-slate-500">
          保证金率 <span class="font-mono font-semibold text-slate-900">{{ formatPercent(marginRatio) }}</span>
        </div>
      </section>
    </div>

    <!-- positions & orders -->
    <section class="panel p-4">
      <div class="mb-3 flex items-center justify-between">
        <h2 class="text-sm font-semibold">当前持仓 ({{ positions.length }})</h2>
      </div>
      <div class="overflow-x-auto">
        <table class="w-full min-w-[720px] text-left text-sm">
          <thead class="text-xs uppercase text-slate-400">
            <tr>
              <th class="border-b border-line py-2">合约</th>
              <th class="border-b border-line py-2">方向</th>
              <th class="border-b border-line py-2 text-right">持仓量</th>
              <th class="border-b border-line py-2 text-right">开仓价</th>
              <th class="border-b border-line py-2 text-right">标记价</th>
              <th class="border-b border-line py-2 text-right">强平价</th>
              <th class="border-b border-line py-2 text-right">未实现盈亏</th>
              <th class="border-b border-line py-2 text-right">收益率</th>
              <th class="border-b border-line py-2 text-right">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="pos in positions" :key="`${pos.symbol}-${pos.positionSide}`" class="text-slate-700">
              <td class="border-b border-line py-2 font-mono text-xs">{{ pos.symbol }}</td>
              <td class="border-b border-line py-2">
                <span :class="Number(pos.positionAmt) >= 0 ? 'text-[#2ebd85]' : 'text-[#f6465d]'">
                  {{ pos.positionSide === 'LONG' || Number(pos.positionAmt) > 0 ? '多' : '空' }}
                  <span class="text-slate-400">{{ formatNumber(pos.leverage, 0) }}x</span>
                </span>
              </td>
              <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(Math.abs(pos.positionAmt), quantityPrecision) }}</td>
              <td class="border-b border-line py-2 text-right font-mono">{{ formatPrice(pos.entryPrice) }}</td>
              <td class="border-b border-line py-2 text-right font-mono">{{ formatPrice(pos.markPrice) }}</td>
              <td class="border-b border-line py-2 text-right font-mono text-amber-600">{{ formatPrice(pos.liquidationPrice) }}</td>
              <td class="border-b border-line py-2 text-right font-mono" :class="pnlClass(pos.unrealizedProfit)">{{ formatSigned(pos.unrealizedProfit) }}</td>
              <td class="border-b border-line py-2 text-right font-mono" :class="pnlClass(pos.roe)">{{ pos.roe === null ? '--' : formatPercent(pos.roe) }}</td>
              <td class="border-b border-line py-2 text-right">
                <button class="btn h-7 text-xs" :disabled="loading.order" @click="closePosition(pos)">市价平仓</button>
              </td>
            </tr>
            <tr v-if="!positions.length">
              <td colspan="9" class="py-6 text-center text-sm text-slate-400">
                {{ credentialsReady ? '暂无持仓' : '缺少 Demo API，无法读取持仓' }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel p-4">
      <div class="mb-3 flex items-center justify-between">
        <h2 class="text-sm font-semibold">当前委托 ({{ openOrders.length }})</h2>
        <button v-if="openOrders.length" class="btn-danger h-7 text-xs" :disabled="loading.order" @click="cancelOrder">撤销全部</button>
      </div>
      <div class="overflow-x-auto">
        <table class="w-full min-w-[640px] text-left text-sm">
          <thead class="text-xs uppercase text-slate-400">
            <tr>
              <th class="border-b border-line py-2">合约</th>
              <th class="border-b border-line py-2">类型</th>
              <th class="border-b border-line py-2">方向</th>
              <th class="border-b border-line py-2 text-right">价格</th>
              <th class="border-b border-line py-2 text-right">数量</th>
              <th class="border-b border-line py-2 text-right">已成交</th>
              <th class="border-b border-line py-2">状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="order in openOrders" :key="order.orderId" class="text-slate-700">
              <td class="border-b border-line py-2 font-mono text-xs">{{ order.symbol }}</td>
              <td class="border-b border-line py-2">{{ order.type }}</td>
              <td class="border-b border-line py-2">
                <span :class="order.side === 'BUY' ? 'text-[#2ebd85]' : 'text-[#f6465d]'">
                  {{ order.side === 'BUY' ? '买' : '卖' }} / {{ order.positionSide }}
                </span>
              </td>
              <td class="border-b border-line py-2 text-right font-mono">{{ formatPrice(order.price) }}</td>
              <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(order.quantity, quantityPrecision) }}</td>
              <td class="border-b border-line py-2 text-right font-mono">{{ order.filledPercent === null ? '--' : `${order.filledPercent.toFixed(1)}%` }}</td>
              <td class="border-b border-line py-2 text-xs text-slate-500">{{ order.status }}</td>
            </tr>
            <tr v-if="!openOrders.length">
              <td colspan="7" class="py-6 text-center text-sm text-slate-400">
                {{ credentialsReady ? '暂无委托' : '缺少 Demo API，无法读取委托' }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

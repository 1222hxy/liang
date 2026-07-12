<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { AlertTriangle, Wifi, WifiOff } from '@lucide/vue'
import { apiGet, apiPost } from '../../api'
import { useTheme } from '../../composables/useTheme.js'
import KlineChart from '../shared/KlineChart.vue'
import OrderBookWidget from '../shared/OrderBookWidget.vue'
import FuturesSymbolBar from './FuturesSymbolBar.vue'
import FuturesTickerBar from './FuturesTickerBar.vue'
import FuturesOrderForm from './FuturesOrderForm.vue'
import FuturesAccountPanel from './FuturesAccountPanel.vue'
import FuturesRecentTrades from './FuturesRecentTrades.vue'
import FuturesInfoTab from './FuturesInfoTab.vue'
import FuturesBottomPanel from './FuturesBottomPanel.vue'
import FuturesLeverageModal from './FuturesLeverageModal.vue'
import FuturesPositionTpslModal from './FuturesPositionTpslModal.vue'
import FuturesFloatingTradeBar from './FuturesFloatingTradeBar.vue'

const { theme } = useTheme()

// ─── State ──────────────────────────────────────────
const symbol = ref('BTCUSDT')
const symbolInput = ref('BTCUSDT')
const interval = ref('1m')
const marginType = ref('CROSSED')
const leverage = ref(20)
const showLeverageModal = ref(false)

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
const orderHistory = ref([])
const tradeHistory = ref([])
const income = ref([])
const recentTrades = ref([])

const streamStatus = ref('idle')
const streamError = ref('')
const error = ref('')
const notice = ref('')
const loading = reactive({ market: false, account: false, order: false })
const activeBottomTab = ref('positions')
const chartInfoTab = ref('chart')
const tpslPosition = ref(null)

// Order form state
const orderType = ref('LIMIT')
const workingType = ref('CONTRACT_PRICE')
const longForm = reactive({ price: '', quantity: '', confirm: false, triggerPrice: '', reduceOnly: false, timeInForce: 'GTC', tpslEnabled: false, tpPrice: '', slPrice: '', bbo: false })
const shortForm = reactive({ price: '', quantity: '', confirm: false, triggerPrice: '', reduceOnly: false, timeInForce: 'GTC', tpslEnabled: false, tpPrice: '', slPrice: '', bbo: false })

const klineChart = ref(null)

// WebSocket
let socket = null
let reconnectTimer = null
let reconnectAttempt = 0
let manuallyClosed = false
let started = false

// ─── Computed ───────────────────────────────────────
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
const fundingRate = computed(() => Number(markPrice.value?.lastFundingRate ?? 0))
const nextFundingTime = computed(() => markPrice.value?.nextFundingTime || null)
const isLimitOrder = computed(() => orderType.value === 'LIMIT')
const isMarketOrder = computed(() => orderType.value === 'MARKET')
const isStopOrder = computed(() => orderType.value === 'STOP')
const spread = computed(() => {
  const a = orderBook.asks[0]?.price; const b = orderBook.bids[0]?.price
  return (a && b) ? Number(a) - Number(b) : null
})
const bestBid = computed(() => Number(orderBook.bids[0]?.price) || 0)
const bestAsk = computed(() => Number(orderBook.asks[0]?.price) || 0)
const assets = computed(() => account.value?.assets || [])

const maxPosition = computed(() => {
  const lev = Number(leverage.value)
  const balance = Number(account.value?.availableBalance || 0)
  if (lev <= 0 || lastPrice.value <= 0) return 0
  return roundStep(balance * lev / lastPrice.value, stepSize.value)
})

// Estimated liquidation price for the pending order (isolated-margin approximation;
// precise maintenance-margin brackets land in a later phase). Better than showing "--".
const MAINT_MARGIN_RATE = 0.004
function estimateLiqPrice(side, entry) {
  const lev = Number(leverage.value)
  const p = Number(entry)
  if (!(lev > 0) || !(p > 0)) return 0
  const imr = 1 / lev
  return side === 'LONG'
    ? p * (1 - imr + MAINT_MARGIN_RATE)
    : p * (1 + imr - MAINT_MARGIN_RATE)
}
const longEntryPrice = computed(() => (isMarketOrder.value ? lastPrice.value : Number(longForm.price) || lastPrice.value))
const shortEntryPrice = computed(() => (isMarketOrder.value ? lastPrice.value : Number(shortForm.price) || lastPrice.value))
const liqPriceLong = computed(() => estimateLiqPrice('LONG', longEntryPrice.value))
const liqPriceShort = computed(() => estimateLiqPrice('SHORT', shortEntryPrice.value))

const marginRatio = computed(() => {
  const maint = Number(account.value?.totalMaintMargin || 0)
  const mb = Number(account.value?.totalMarginBalance || 0)
  if (mb <= 0) return null
  return maint / mb
})

const formattedCandles = computed(() => candles.value.map(toChartCandle))

// ─── Lifecycle ──────────────────────────────────────
onMounted(async () => {
  await loadHealth()
  await ensurePage()
})

onBeforeUnmount(() => { stopStream() })

watch(orderType, (mode) => {
  if (mode === 'MARKET') { longForm.price = ''; shortForm.price = '' }
  else if (lastPrice.value > 0) {
    if (!Number(longForm.price)) longForm.price = String(lastPrice.value)
    if (!Number(shortForm.price)) shortForm.price = String(lastPrice.value)
  }
})

watch(lastPrice, (price) => {
  if (orderType.value === 'MARKET' || price <= 0) return
  if (!Number(longForm.price)) longForm.price = String(price)
  if (!Number(shortForm.price)) shortForm.price = String(price)
})

// ─── Data loading ───────────────────────────────────
async function loadHealth() {
  try {
    const h = await apiGet('/api/health')
    credentials.value = h.credentials || { apiKey: false, apiSecret: false }
  } catch { /* ok */ }
}

async function ensurePage() {
  symbolInput.value = symbol.value
  if (!started) {
    started = true
    await Promise.allSettled([loadSymbols(), loadSymbolInfo(), reloadMarket(), loadPositionMode(), loadAccountAndPositions()])
    return
  }
  await reloadMarket()
}

async function reloadMarket() {
  stopStream()
  orderBook.bids = []; orderBook.asks = []; recentTrades.value = []
  await withLoading('market', async () => {
    await Promise.all([loadKlines(), loadTicker24(), loadMarkPrice(), loadDepthSnapshot(), loadSymbolInfo()])
  })
  connectStream()
}

async function loadSymbols() {
  const p = await apiGet('/api/futures/symbols?quoteAsset=USDT&limit=200')
  symbols.value = p.symbols || []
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
  const p = await apiGet(`/api/futures/klines?symbol=${encodeURIComponent(symbol.value)}&interval=${encodeURIComponent(interval.value)}&limit=500`)
  candles.value = (p.klines || [])
  nextTick(() => klineChart.value?.fitContent())
}

async function loadDepthSnapshot() {
  const p = await apiGet(`/api/futures/depth?symbol=${encodeURIComponent(symbol.value)}&limit=20`)
  orderBook.bids = p.bids || []; orderBook.asks = p.asks || []
}

async function loadPositionMode() {
  if (!credentialsReady.value) return
  try {
    const p = await apiGet('/api/futures/position-mode')
    dualSidePosition.value = Boolean(p.dualSidePosition)
  } catch { /* ok */ }
}

async function loadAccountAndPositions() {
  if (!credentialsReady.value) { account.value = null; positions.value = []; openOrders.value = []; return }
  await withLoading('account', async () => {
    const [accR, posR, ordR] = await Promise.allSettled([
      apiGet('/api/futures/account'),
      apiGet(`/api/futures/positions?symbol=${encodeURIComponent(symbol.value)}`),
      apiGet(`/api/futures/orders/open?symbol=${encodeURIComponent(symbol.value)}`),
    ])
    if (accR.status === 'fulfilled') account.value = accR.value
    if (posR.status === 'fulfilled') positions.value = posR.value.positions || []
    if (ordR.status === 'fulfilled') openOrders.value = ordR.value.data || []
  })
}

// ─── Bottom-panel lazy loads ────────────────────────
// History/income tabs fetch only when opened (and are symbol-scoped except income).
async function loadOrderHistory() {
  if (!credentialsReady.value) return
  const p = await apiGet(`/api/futures/orders/history?symbol=${encodeURIComponent(symbol.value)}&limit=100`)
  orderHistory.value = (p.data || []).slice().reverse()
}
async function loadTradeHistory() {
  if (!credentialsReady.value) return
  const p = await apiGet(`/api/futures/trades/history?symbol=${encodeURIComponent(symbol.value)}&limit=100`)
  tradeHistory.value = (p.data || []).slice().reverse()
}
async function loadIncome() {
  if (!credentialsReady.value) return
  const p = await apiGet('/api/futures/income?limit=100')
  income.value = (p.data || []).slice().reverse()
}
function loadBottomTab(tab) {
  if (tab === 'orderHistory') return withLoading('account', loadOrderHistory)
  if (tab === 'tradeHistory') return withLoading('account', loadTradeHistory)
  if (tab === 'fundFlow') return withLoading('account', loadIncome)
}

watch(activeBottomTab, (tab) => { loadBottomTab(tab) })

// ─── Symbol / Interval ─────────────────────────────
function applySymbol(sym) {
  const next = (sym || symbolInput.value).trim().toUpperCase()
  if (!next || next === symbol.value) return
  symbol.value = next
  symbolInput.value = next
  longForm.price = ''; shortForm.price = ''
  orderHistory.value = []; tradeHistory.value = []
  reloadMarket(); loadAccountAndPositions()
  loadBottomTab(activeBottomTab.value)
}

function onSymbolInputChanged(v) { symbolInput.value = v }
function onSelectSymbol(s) { symbolInput.value = s; applySymbol(s) }
function onChangeInterval(v) { if (interval.value === v) return; interval.value = v; stopStream(); loadKlines().then(connectStream) }

// ─── Order logic ───────────────────────────────────
async function applyLeverage() {
  if (!credentialsReady.value) return
  await withLoading('order', async () => {
    await apiPost('/api/futures/leverage', { symbol: symbol.value, leverage: Number(leverage.value) })
    notice.value = `已设置 ${symbol.value} 杠杆为 ${leverage.value}x`
    showLeverageModal.value = false
  })
}

async function applyMarginType(type) {
  marginType.value = type
  if (!credentialsReady.value) return
  await withLoading('order', async () => {
    try { await apiPost('/api/futures/margin-type', { symbol: symbol.value, marginType: type }) }
    catch (err) { if (!String(err.message || '').includes('4046')) throw err }
  })
}

function formOf(side) { return side === 'LONG' ? longForm : shortForm }

function evaluateOrder(side) {
  const form = formOf(side)
  const price = (isLimitOrder.value || isStopOrder.value) ? Number(form.price) : lastPrice.value
  const qty = roundStep(Number(form.quantity), stepSize.value)
  const payload = {
    symbol: symbol.value,
    side: side === 'LONG' ? 'BUY' : 'SELL',
    positionSide: dualSidePosition.value ? side : 'BOTH',
    type: isStopOrder.value ? 'STOP' : orderType.value,
    quantity: qty,
    confirm: form.confirm,
    reduceOnly: form.reduceOnly,
  }
  if (isLimitOrder.value || isStopOrder.value) {
    payload.price = roundStep(price, tickSize.value)
    payload.timeInForce = form.timeInForce || 'GTC'
  }
  if (isStopOrder.value && Number(form.triggerPrice) > 0) {
    payload.stopPrice = roundStep(Number(form.triggerPrice), tickSize.value)
    payload.workingType = workingType.value || 'CONTRACT_PRICE'
  }
  const result = { ok: false, reason: '', payload, cost: 0, qty }
  if (!credentialsReady.value) return { ...result, reason: '缺少 Demo API Key' }
  if ((isLimitOrder.value || isStopOrder.value) && !(price > 0)) return { ...result, reason: '请输入价格' }
  if (isStopOrder.value && !(Number(form.triggerPrice) > 0)) return { ...result, reason: '请输入触发价' }
  if (lastPrice.value <= 0) return { ...result, reason: '等待行情价' }
  if (!(qty > 0)) return { ...result, reason: '请输入数量' }
  const cost = (price * qty) / Math.max(1, Number(leverage.value))
  if (!form.confirm) return { ...result, cost, reason: '请勾选 Demo 确认' }
  return { ...result, ok: true, cost }
}

const longEval = computed(() => evaluateOrder('LONG'))
const shortEval = computed(() => evaluateOrder('SHORT'))

async function submitOrder(side) {
  const ev = side === 'LONG' ? longEval.value : shortEval.value
  if (!ev.ok) return
  await withLoading('order', async () => {
    await apiPost('/api/futures/orders/place', ev.payload)
    const f = formOf(side)
    // Attach reduce-only TP/SL that closes the position when triggered.
    if (f.tpslEnabled) {
      await placeTpslOrders({
        sym: symbol.value,
        positionSide: dualSidePosition.value ? side : 'BOTH',
        closeSide: side === 'LONG' ? 'SELL' : 'BUY',
        tpPrice: f.tpPrice,
        slPrice: f.slPrice,
      })
    }
    f.quantity = ''
    notice.value = `${side === 'LONG' ? '做多' : '做空'}委托已提交`
    await loadAccountAndPositions()
  })
}

// Place TP (TAKE_PROFIT_MARKET) and/or SL (STOP_MARKET) close-position orders.
async function placeTpslOrders({ sym, positionSide, closeSide, tpPrice, slPrice }) {
  const reqs = []
  if (Number(tpPrice) > 0) {
    reqs.push(apiPost('/api/futures/orders/place', {
      symbol: sym, side: closeSide, positionSide,
      type: 'TAKE_PROFIT_MARKET', stopPrice: Number(tpPrice),
      closePosition: true, confirm: true,
    }))
  }
  if (Number(slPrice) > 0) {
    reqs.push(apiPost('/api/futures/orders/place', {
      symbol: sym, side: closeSide, positionSide,
      type: 'STOP_MARKET', stopPrice: Number(slPrice),
      closePosition: true, confirm: true,
    }))
  }
  if (reqs.length) await Promise.all(reqs)
  return reqs.length
}

function onPriceClick(price) {
  if (!(price > 0) || orderType.value === 'MARKET') return
  longForm.price = String(price)
  shortForm.price = String(price)
}

async function cancelOrder(order) {
  if (!credentialsReady.value || !order?.orderId) return
  await withLoading('order', async () => {
    await apiPost('/api/futures/orders/cancel', {
      symbol: order.symbol || symbol.value,
      orderId: order.orderId,
      confirm: true,
    })
    notice.value = `已撤销委托 #${order.orderId}`
    await loadAccountAndPositions()
  })
}

async function submitPositionTpsl(pos, { tpPrice, slPrice }) {
  if (!credentialsReady.value || !pos) return
  await withLoading('order', async () => {
    const placed = await placeTpslOrders({
      sym: pos.symbol,
      positionSide: dualSidePosition.value ? pos.positionSide : 'BOTH',
      closeSide: Number(pos.positionAmt) > 0 ? 'SELL' : 'BUY',
      tpPrice,
      slPrice,
    })
    notice.value = placed ? `已为 ${pos.symbol} 设置止盈止损` : '请填写止盈或止损价'
    await loadAccountAndPositions()
  })
}

async function closePosition(pos) {
  if (!credentialsReady.value) return
  const amt = Math.abs(Number(pos.positionAmt || 0))
  if (!(amt > 0)) return
  await withLoading('order', async () => {
    await apiPost('/api/futures/orders/place', {
      symbol: pos.symbol, side: Number(pos.positionAmt) > 0 ? 'SELL' : 'BUY',
      positionSide: dualSidePosition.value ? pos.positionSide : 'BOTH',
      type: 'MARKET', quantity: roundStep(amt, stepSize.value),
      reduceOnly: !dualSidePosition.value, confirm: true,
    })
    notice.value = `已市价平仓 ${pos.symbol}`
    await loadAccountAndPositions()
  })
}

async function reversePosition(pos) {
  if (!credentialsReady.value) return
  const amt = Math.abs(Number(pos.positionAmt || 0))
  if (!(amt > 0)) return
  await withLoading('order', async () => {
    // Close + open opposite: double the amount (close + reverse)
    await apiPost('/api/futures/orders/place', {
      symbol: pos.symbol, side: Number(pos.positionAmt) > 0 ? 'SELL' : 'BUY',
      positionSide: dualSidePosition.value ? pos.positionSide : 'BOTH',
      type: 'MARKET', quantity: roundStep(amt * 2, stepSize.value),
      reduceOnly: false, confirm: true,
    })
    notice.value = `已反手 ${pos.symbol}`
    await loadAccountAndPositions()
  })
}

async function cancelAllOrders() {
  if (!credentialsReady.value || !openOrders.value.length) return
  await withLoading('order', async () => {
    await apiPost('/api/futures/orders/cancel-all', { symbol: symbol.value, confirm: true })
    notice.value = '已撤销全部委托'
    await loadAccountAndPositions()
  })
}

// ─── WebSocket ──────────────────────────────────────
function connectStream() {
  manuallyClosed = false; streamStatus.value = 'connecting'; streamError.value = ''
  const params = new URLSearchParams({
    symbol: symbol.value, interval: interval.value,
    depth: '20', includeDepth: 'true', includeKline: 'true',
    includeTrades: 'true', includeMarkPrice: 'true',
  })
  socket = new WebSocket(`${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}/ws/futures?${params}`)
  socket.onmessage = (event) => {
    let payload; try { payload = JSON.parse(event.data) } catch { return }
    if (payload.type === 'status') { streamStatus.value = payload.status; reconnectAttempt = 0; return }
    if (payload.type === 'error') { streamStatus.value = 'error'; streamError.value = payload.message || 'stream error'; return }
    if (payload.type === 'depth') { orderBook.bids = payload.bids || []; orderBook.asks = payload.asks || []; return }
    if (payload.type === 'trade') {
      recentTrades.value = [...recentTrades.value, payload].slice(-40)
      return
    }
    if (payload.type === 'kline') {
      const candle = toChartCandle(payload)
      const next = [...candles.value]; const idx = next.findIndex(item => item.time === candle.time)
      if (idx >= 0) next[idx] = payload; else next.push(payload)
      candles.value = next.slice(-600)
    }
  }
  socket.onerror = () => { streamStatus.value = 'error'; streamError.value = 'WebSocket 连接失败' }
  socket.onclose = () => { socket = null; if (!manuallyClosed) { streamStatus.value = 'reconnecting'; scheduleReconnect() } else if (streamStatus.value !== 'idle') streamStatus.value = 'closed' }
}

function scheduleReconnect() { clearTimeout(reconnectTimer); const delay = Math.min(10000, 1000 * 2 ** reconnectAttempt); reconnectAttempt += 1; reconnectTimer = setTimeout(() => { if (!manuallyClosed) connectStream() }, delay) }
function stopStream() { clearTimeout(reconnectTimer); manuallyClosed = true; if (socket) { socket.onclose = null; socket.close(); socket = null } }

// ─── Helpers ────────────────────────────────────────
async function withLoading(key, task) { loading[key] = true; error.value = ''; try { await task() } catch (err) { error.value = err.message || String(err) } finally { loading[key] = false } }
function toChartCandle(item) { return { time: item.time, open: Number(item.open), high: Number(item.high), low: Number(item.low), close: Number(item.close), volume: Number(item.volume || 0) } }
function splitSymbol(value) { const n = String(value || '').toUpperCase(); for (const q of ['USDT','USDC','BTC','ETH','BNB']) { if (n.endsWith(q)) return { base: n.slice(0,-q.length), quote: q } } return { base: n, quote: '' } }
function rowAmount(row) { return Number(row.price || 0) * Number(row.quantity || 0) }
function roundStep(v, step) { const n = Number(v), s = Number(step); if (!n || n <= 0 || !s || s <= 0) return 0; const p = stepPrecision(s); return Number((Math.floor(n / s) * s).toFixed(p)) }
function stepPrecision(s) { const t = String(s); if (t.includes('e-')) return Number(t.split('e-')[1]); const [, dec] = t.split('.'); return (dec || '').replace(/0+$/,'').length }
function pnlClass(v) { const n = Number(v || 0); if (n > 0) return 'text-buy'; if (n < 0) return 'text-sell'; return '' }
</script>

<template>
  <div class="futures-root">
    <!-- Alerts -->
    <div v-if="error" class="futures-alert futures-alert--error"><AlertTriangle class="h-4 w-4 shrink-0" /><span>{{ error }}</span></div>
    <div v-if="notice" class="futures-alert futures-alert--notice">{{ notice }}</div>
    <div v-if="!credentialsReady" class="futures-alert futures-alert--warn">缺少 Demo API Key，合约持仓、账户与下单不可用；行情与图表仍可浏览。</div>

    <!-- Main Grid -->
    <div class="futures-grid">
      <!-- LEFT COLUMN: Order Form + Order Book + Recent Trades -->
      <div class="futures-left">
        <FuturesOrderForm
          v-model:order-type="orderType"
          v-model:long-price="longForm.price"
          v-model:long-quantity="longForm.quantity"
          v-model:long-confirm="longForm.confirm"
          v-model:long-trigger-price="longForm.triggerPrice"
          v-model:long-reduce-only="longForm.reduceOnly"
          v-model:long-time-in-force="longForm.timeInForce"
          v-model:long-tpsl-enabled="longForm.tpslEnabled"
          v-model:long-tp-price="longForm.tpPrice"
          v-model:long-sl-price="longForm.slPrice"
          v-model:long-bbo="longForm.bbo"
          v-model:short-price="shortForm.price"
          v-model:short-quantity="shortForm.quantity"
          v-model:short-confirm="shortForm.confirm"
          v-model:short-trigger-price="shortForm.triggerPrice"
          v-model:short-reduce-only="shortForm.reduceOnly"
          v-model:short-time-in-force="shortForm.timeInForce"
          v-model:short-tpsl-enabled="shortForm.tpslEnabled"
          v-model:short-tp-price="shortForm.tpPrice"
          v-model:short-sl-price="shortForm.slPrice"
          v-model:short-bbo="shortForm.bbo"
          v-model:working-type="workingType"
          v-model:long-eval="longEval"
          v-model:short-eval="shortEval"
          :base-asset="baseAsset"
          :quote-asset="quoteAsset"
          :last-price="lastPrice"
          :best-bid="bestBid"
          :best-ask="bestAsk"
          :tick-size="tickSize"
          :step-size="stepSize"
          :price-precision="pricePrecision"
          :quantity-precision="quantityPrecision"
          :leverage="leverage"
          :margin-type="marginType"
          :max-position="maxPosition"
          :liq-price-long="liqPriceLong"
          :liq-price-short="liqPriceShort"
          :credentials-ready="credentialsReady"
          @submit-long="submitOrder('LONG')"
          @submit-short="submitOrder('SHORT')"
          @update:margin-type="applyMarginType"
          @open-leverage-modal="showLeverageModal = true"
        />

        <OrderBookWidget
          :bids="orderBook.bids"
          :asks="orderBook.asks"
          :display="'split'"
          :precision="0.01"
          :precision-options="[0.01, 0.1, 1, 10]"
          :max-visible-rows="14"
          :row-height="20"
          :cumulative="true"
          :spread="spread"
          :last-price="lastPrice"
          :trend="changePercent > 0 ? 1 : changePercent < 0 ? -1 : 0"
          :price-precision="pricePrecision"
          :quantity-precision="quantityPrecision"
          :quote-asset="quoteAsset"
          :base-asset="baseAsset"
          :compact="true"
          @price-click="onPriceClick"
        />

        <FuturesRecentTrades
          :trades="recentTrades"
          :price-precision="pricePrecision"
          :quantity-precision="quantityPrecision"
          :max-rows="16"
        />
      </div>

      <!-- CENTER: Ticker + Symbol Bar + Chart/Info + Bottom Panel -->
      <div class="futures-center">
        <FuturesTickerBar
          v-model:symbol-input="symbolInput"
          :symbol="symbol"
          :base-asset="baseAsset"
          :quote-asset="quoteAsset"
          :last-price="lastPrice"
          :change-percent="changePercent"
          :mark-price="Number(markPrice?.markPrice || 0)"
          :funding-rate="fundingRate"
          :next-funding-time="nextFundingTime"
          :high-price="Number(ticker24?.highPrice || 0)"
          :low-price="Number(ticker24?.lowPrice || 0)"
          :volume="Number(ticker24?.volume || 0)"
          :stream-status="streamStatus"
          :price-precision="pricePrecision"
          @refresh="() => { loadTicker24(); loadMarkPrice(); loadAccountAndPositions() }"
          @apply-symbol="applySymbol()"
        />

        <FuturesSymbolBar
          :symbols="symbols.slice(0, 20)"
          :current-symbol="symbol"
          :loading="loading.market"
          @select="onSelectSymbol"
        />

        <!-- Chart / Info area -->
        <div class="futures-chart-panel">
          <div class="futures-chart-toolbar">
            <div class="futures-chart-tabs">
              <button
                class="futures-chart-tab" :class="{ active: chartInfoTab === 'chart' }"
                @click="chartInfoTab = 'chart'"
              >图表</button>
              <button
                class="futures-chart-tab" :class="{ active: chartInfoTab === 'info' }"
                @click="chartInfoTab = 'info'"
              >信息</button>
            </div>
            <div class="futures-chart-intervals">
              <button
                v-for="it in ['1m','5m','15m','1h','4h','1d']"
                :key="it"
                class="futures-chart-chip"
                :class="{ active: interval === it }"
                @click="onChangeInterval(it)"
              >{{ it }}</button>
            </div>
          </div>
          <div v-show="chartInfoTab === 'chart'" class="futures-chart-body">
            <KlineChart
              ref="klineChart"
              :candles="formattedCandles"
              :theme="theme"
              :height="380"
              :show-ma="true"
              :show-volume="true"
            />
          </div>
          <div v-show="chartInfoTab === 'info'" class="futures-chart-body">
            <FuturesInfoTab
              :symbol-info="symbolInfo"
              :symbol="symbol"
              :base-asset="baseAsset"
              :quote-asset="quoteAsset"
              :mark-price="markPrice"
              :credentials-ready="credentialsReady"
            />
          </div>
        </div>

        <FuturesBottomPanel
          v-model:active-tab="activeBottomTab"
          :positions="positions"
          :open-orders="openOrders"
          :order-history="orderHistory"
          :trade-history="tradeHistory"
          :income="income"
          :assets="assets"
          :loading="loading.account"
          :credentials-ready="credentialsReady"
          :price-precision="pricePrecision"
          :quantity-precision="quantityPrecision"
          :funding-rate="fundingRate"
          :base-asset="baseAsset"
          :quote-asset="quoteAsset"
          @close-position="closePosition"
          @reverse-position="reversePosition"
          @open-tpsl-modal="tpslPosition = $event"
          @cancel-order="cancelOrder"
          @cancel-all-orders="cancelAllOrders"
        />
      </div>

      <!-- RIGHT COLUMN: Account Panel -->
      <div class="futures-right">
        <FuturesAccountPanel
          :account="account"
          :margin-ratio="marginRatio"
          :quote-asset="quoteAsset"
        />
      </div>
    </div>

    <!-- Mobile quick trade bar -->
    <FuturesFloatingTradeBar
      :last-price="lastPrice"
      :change-percent="changePercent"
      :price-precision="pricePrecision"
      :quote-asset="quoteAsset"
      :can-long="longEval.ok"
      :can-short="shortEval.ok"
      @submit-long="submitOrder('LONG')"
      @submit-short="submitOrder('SHORT')"
    />

    <!-- Modals -->
    <FuturesLeverageModal
      :visible="showLeverageModal"
      v-model:leverage="leverage"
      :max-position="maxPosition"
      :last-price="lastPrice"
      :base-asset="baseAsset"
      :quote-asset="quoteAsset"
      @confirm="applyLeverage"
      @close="showLeverageModal = false"
    />

    <FuturesPositionTpslModal
      v-if="tpslPosition"
      :position="tpslPosition"
      :base-asset="baseAsset"
      :quantity-precision="quantityPrecision"
      @close="tpslPosition = null"
      @confirm="(v) => { const p = tpslPosition; tpslPosition = null; submitPositionTpsl(p, v) }"
    />
  </div>
</template>

<style scoped>
.futures-root {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 4px;
  min-height: 100vh;
  background: var(--color-BgBase);
}

.futures-alert {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 16px;
  font-size: 13px;
  border-radius: var(--radii-lg);
}

.futures-alert--error {
  border: 1px solid var(--color-Sell);
  background: rgba(246, 70, 93, 0.08);
  color: var(--color-Sell);
}

.futures-alert--notice {
  border: 1px solid var(--color-Buy);
  background: rgba(46, 189, 133, 0.08);
  color: var(--color-Buy);
}

.futures-alert--warn {
  border: 1px solid var(--color-Warn);
  background: rgba(255, 105, 61, 0.08);
  color: var(--color-Warn);
}

/* Main layout grid */
.futures-grid {
  display: grid;
  grid-template-columns: 281px minmax(0, 1fr) 281px;
  gap: 4px;
  flex: 1;
  min-height: 0;
}

.futures-left {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.futures-center {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.futures-right {
  min-width: 0;
}

/* Chart panel */
.futures-chart-panel {
  background: var(--color-BasicBg);
  border-radius: var(--radii-lg);
  overflow: hidden;
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 420px;
}

.futures-chart-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 0 12px;
  border-bottom: 1px solid var(--color-Line);
  height: 44px;
  flex-shrink: 0;
}

.futures-chart-tabs {
  display: flex;
  gap: 20px;
  height: 100%;
}

.futures-chart-tab {
  padding: 0 4px;
  font-size: 14px;
  font-weight: 600;
  color: var(--color-TertiaryText);
  background: transparent;
  border: 0;
  border-bottom: 2px solid transparent;
  cursor: pointer;
  transition: color 0.15s;
  height: 100%;
  display: flex;
  align-items: center;
}

.futures-chart-tab:hover {
  color: var(--color-PrimaryText);
}

.futures-chart-tab.active {
  color: var(--color-PrimaryText);
  border-bottom-color: var(--color-Yellow);
}

.futures-chart-intervals {
  display: flex;
  gap: 4px;
}

.futures-chart-chip {
  padding: 2px 8px;
  font-size: 12px;
  font-weight: 500;
  color: var(--color-TertiaryText);
  background: transparent;
  border: 0;
  border-radius: var(--radii-xs);
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
}

.futures-chart-chip:hover {
  color: var(--color-PrimaryText);
  background: var(--color-Hover);
}

.futures-chart-chip.active {
  color: var(--color-PrimaryText);
  background: var(--color-Hover);
}

.futures-chart-body {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

/* Responsive fallback */
@media (max-width: 1280px) {
  .futures-grid {
    grid-template-columns: 260px 1fr 260px;
  }
}

/* Tablet: drop the right account column into the center flow. */
@media (max-width: 1100px) {
  .futures-grid {
    grid-template-columns: 260px 1fr;
  }
  .futures-right {
    grid-column: 1 / -1;
  }
}

/* Mobile: single-column stack; leave room for the fixed quick-trade bar. */
@media (max-width: 1024px) {
  .futures-grid {
    grid-template-columns: 1fr;
  }
  .futures-root {
    padding-bottom: 62px;
  }
}
</style>

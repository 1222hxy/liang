<script setup>
import { computed } from 'vue'
import { ChevronDown } from '@lucide/vue'

const props = defineProps({
  bids: { type: Array, default: () => [] },
  asks: { type: Array, default: () => [] },
  display: { type: String, default: 'split' }, // 'split' | 'asks' | 'bids'
  precision: { type: Number, default: 0.01 },
  precisionOptions: { type: Array, default: () => [0.01, 0.1, 1, 10] },
  maxVisibleRows: { type: Number, default: 12 },
  spread: { type: Number, default: null },
  lastPrice: { type: Number, default: 0 },
  trend: { type: Number, default: 0 }, // 1=up, -1=down, 0=flat
  pricePrecision: { type: Number, default: 2 },
  quantityPrecision: { type: Number, default: 5 },
  quoteAsset: { type: String, default: 'USDT' },
  baseAsset: { type: String, default: 'ETH' },
  rowHeight: { type: Number, default: 22 },
  compact: { type: Boolean, default: false },
  cumulative: { type: Boolean, default: false }, // futures: 3rd col = running total + depth bar
})

const emit = defineEmits(['update:display', 'update:precision', 'price-click'])

const visibleMaxAmount = computed(() =>
  Math.max(1, ...props.asks.map(r => rowAmount(r)), ...props.bids.map(r => rowAmount(r)))
)

// Cumulative depth from the best price outward (Binance's 3rd column semantics).
const cumAsks = computed(() => withCumulative(props.asks.slice(0, props.maxVisibleRows)))
const cumBids = computed(() => withCumulative(props.bids.slice(0, props.maxVisibleRows)))
const maxCum = computed(() => Math.max(1, cumAsks.value.at(-1)?.cumTotal || 0, cumBids.value.at(-1)?.cumTotal || 0))

function withCumulative(rows) {
  let run = 0
  return rows.map(row => { run += rowAmount(row); return { ...row, cumTotal: run } })
}

const askRows = computed(() => {
  if (props.cumulative) {
    return cumAsks.value
      .map(r => ({ ...r, barPercent: Math.max(4, (r.cumTotal / maxCum.value) * 100) }))
      .reverse()
  }
  const rows = props.asks.slice(0, props.maxVisibleRows * 2).reverse()
  return attachBars(rows, 'ask', visibleMaxAmount.value).slice(0, props.maxVisibleRows)
})

const bidRows = computed(() => {
  if (props.cumulative) {
    return cumBids.value.map(r => ({ ...r, barPercent: Math.max(4, (r.cumTotal / maxCum.value) * 100) }))
  }
  const rows = props.bids.slice(0, props.maxVisibleRows * 2)
  return attachBars(rows, 'bid', visibleMaxAmount.value).slice(0, props.maxVisibleRows)
})

const priceClass = computed(() => {
  if (props.trend > 0) return 'text-buy'
  if (props.trend < 0) return 'text-sell'
  return ''
})

function rowAmount(row) {
  return Number(row.price || 0) * Number(row.quantity || 0)
}

function attachBars(rows, side, maxAmount) {
  return rows.map(row => ({
    ...row,
    barPercent: Math.max(4, (rowAmount(row) / maxAmount) * 100),
  }))
}

function formatPrice(v) {
  if (v == null) return ''
  return Number(v).toLocaleString('en-US', {
    minimumFractionDigits: props.pricePrecision,
    maximumFractionDigits: props.pricePrecision,
  })
}

function formatQuantity(v) {
  if (v == null) return ''
  return Number(v).toLocaleString('en-US', {
    minimumFractionDigits: props.quantityPrecision,
    maximumFractionDigits: props.quantityPrecision,
  })
}

function formatCompact(v) {
  if (v == null) return ''
  const n = Number(v)
  if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(2) + 'M'
  if (Math.abs(n) >= 1e3) return (n / 1e3).toFixed(2) + 'K'
  return n.toFixed(2)
}

function onDisplayChange(mode) {
  emit('update:display', mode)
}

function onPrecisionChange(e) {
  emit('update:precision', Number(e.target.value))
}

function onPriceClick(price) {
  if (price != null) emit('price-click', price)
}
</script>

<template>
  <div class="market-book-panel">
    <!-- Tools bar -->
    <div class="market-book-tools">
      <div class="flex items-center gap-2">
        <button class="book-tool" :class="{ active: display === 'split' }" title="双边盘口" @click="onDisplayChange('split')">
          <span class="book-tool-bars">
            <span class="ask" /><span class="neutral" /><span class="bid" />
          </span>
        </button>
        <button class="book-tool" :class="{ active: display === 'asks' }" title="仅看卖盘" @click="onDisplayChange('asks')">
          <span class="book-tool-bars">
            <span class="ask" /><span class="ask faint" /><span class="neutral" />
          </span>
        </button>
        <button class="book-tool" :class="{ active: display === 'bids' }" title="仅看买盘" @click="onDisplayChange('bids')">
          <span class="book-tool-bars">
            <span class="bid" /><span class="bid faint" /><span class="neutral" />
          </span>
        </button>
      </div>
      <label class="book-precision">
        <select :value="precision" class="book-precision-select" @change="onPrecisionChange">
          <option v-for="item in precisionOptions" :key="item" :value="item">{{ item }}</option>
        </select>
        <ChevronDown class="h-3.5 w-3.5" style="color: var(--color-TertiaryText)" />
      </label>
    </div>

    <!-- Header -->
    <div class="orderbook-header">
      <span class="text-left">价格 ({{ quoteAsset }})</span>
      <span>数量 ({{ baseAsset }})</span>
      <span>{{ cumulative ? '累计' : '成交额' }}</span>
    </div>

    <!-- Ask side -->
    <div v-if="display !== 'bids'" class="orderbook-side" :class="display === 'split' ? 'orderbook-side--split' : 'orderbook-side--full'">
      <div
        v-for="(row, i) in askRows"
        :key="`ask-${i}`"
        class="orderbook-row ask"
        :class="{ 'orderbook-row--placeholder': !row.price }"
        @click="onPriceClick(row.price)"
      >
        <span class="depth-fill ask-fill" :style="{ width: `${row.barPercent}%` }" />
        <span class="price">{{ formatPrice(row.price) }}</span>
        <span>{{ formatQuantity(row.quantity) }}</span>
        <span>{{ formatCompact(cumulative ? row.cumTotal : rowAmount(row)) }}</span>
      </div>
    </div>

    <!-- Mid price -->
    <div class="market-mid-price">
      <div class="flex items-center gap-2">
        <div class="market-mid-value" :class="priceClass">{{ formatPrice(lastPrice) }}</div>
      </div>
      <div class="flex items-center gap-3">
        <div class="text-right text-[11px] leading-4" style="color: var(--color-TertiaryText)">
          Spread<br />
          <span class="font-mono" style="color: var(--color-SecondaryText)">{{ formatPrice(spread) }}</span>
        </div>
      </div>
    </div>

    <!-- Bid side -->
    <div v-if="display !== 'asks'" class="orderbook-side" :class="display === 'split' ? 'orderbook-side--split' : 'orderbook-side--full'">
      <div
        v-for="(row, i) in bidRows"
        :key="`bid-${i}`"
        class="orderbook-row bid"
        :class="{ 'orderbook-row--placeholder': !row.price }"
        @click="onPriceClick(row.price)"
      >
        <span class="depth-fill bid-fill" :style="{ width: `${row.barPercent}%` }" />
        <span class="price">{{ formatPrice(row.price) }}</span>
        <span>{{ formatQuantity(row.quantity) }}</span>
        <span>{{ formatCompact(cumulative ? row.cumTotal : rowAmount(row)) }}</span>
      </div>
    </div>
  </div>
</template>

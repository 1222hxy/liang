<script setup>
import { computed } from 'vue'
import { RefreshCw, Wifi, WifiOff } from '@lucide/vue'

const props = defineProps({
  symbol: { type: String, default: 'BTCUSDT' },
  baseAsset: { type: String, default: 'BTC' },
  quoteAsset: { type: String, default: 'USDT' },
  lastPrice: { type: Number, default: 0 },
  changePercent: { type: Number, default: 0 },
  markPrice: { type: Number, default: 0 },
  fundingRate: { type: Number, default: 0 },
  nextFundingTime: { type: Number, default: null },
  highPrice: { type: Number, default: 0 },
  lowPrice: { type: Number, default: 0 },
  volume: { type: Number, default: 0 },
  streamStatus: { type: String, default: 'idle' },
  pricePrecision: { type: Number, default: 2 },
})

const emit = defineEmits(['refresh', 'applySymbol', 'update:symbolInput'])

const symbolInput = defineModel('symbolInput', { type: String, default: '' })

const changeClass = computed(() => {
  if (props.changePercent > 0) return 'text-buy'
  if (props.changePercent < 0) return 'text-sell'
  return ''
})

function fmtNumber(v, d = 2) {
  if (v == null) return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}

function fmtPrice(v) {
  if (v == null) return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: props.pricePrecision, maximumFractionDigits: props.pricePrecision })
}

function fmtFundingRate(v) {
  if (v == null) return '--'
  return `${(Number(v) * 100).toFixed(4)}%`
}

function fmtClock(ms) {
  if (!ms) return '--'
  const now = Date.now()
  const left = Number(ms) - now
  if (left <= 0) return '结算中'
  const h = Math.floor(left / 3600000)
  const m = Math.floor((left % 3600000) / 60000)
  const s = Math.floor((left % 60000) / 1000)
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

function onKeyup(e) {
  if (e.key === 'Enter') emit('applySymbol')
}
</script>

<template>
  <div class="futures-ticker">
    <!-- Left: symbol + price -->
    <div class="futures-ticker__primary">
      <div class="futures-ticker__icon">₿</div>
      <div class="futures-ticker__info">
        <div class="futures-ticker__symbol-row">
          <input
            v-model="symbolInput"
            class="futures-ticker__symbol-input"
            @keyup="onKeyup"
          />
          <span class="futures-ticker__badge">永续</span>
        </div>
        <div class="futures-ticker__price" :class="changeClass">
          {{ fmtPrice(lastPrice) }}
        </div>
      </div>
    </div>

    <!-- Stats grid -->
    <div class="futures-ticker__stats">
      <div class="futures-ticker__stat">
        <span class="futures-ticker__label">24h涨跌</span>
        <span class="futures-ticker__value" :class="changeClass">{{ fmtNumber(changePercent, 2) }}%</span>
      </div>
      <div class="futures-ticker__stat">
        <span class="futures-ticker__label">标记价</span>
        <span class="futures-ticker__value">{{ fmtPrice(markPrice) }}</span>
      </div>
      <div class="futures-ticker__stat">
        <span class="futures-ticker__label">资金费率</span>
        <span class="futures-ticker__value">{{ fmtFundingRate(fundingRate) }}</span>
      </div>
      <div class="futures-ticker__stat">
        <span class="futures-ticker__label">结算倒计时</span>
        <span class="futures-ticker__value">{{ fmtClock(nextFundingTime) }}</span>
      </div>
      <div class="futures-ticker__stat">
        <span class="futures-ticker__label">24h高</span>
        <span class="futures-ticker__value">{{ fmtPrice(highPrice) }}</span>
      </div>
      <div class="futures-ticker__stat">
        <span class="futures-ticker__label">24h低</span>
        <span class="futures-ticker__value">{{ fmtPrice(lowPrice) }}</span>
      </div>
    </div>

    <!-- Right: actions -->
    <div class="futures-ticker__actions">
      <button class="futures-ticker__btn" @click="emit('refresh')">
        <RefreshCw class="futures-ticker__btn-icon" />
        <span>刷新</span>
      </button>
      <div class="futures-ticker__status" :class="streamStatus === 'live' ? 'text-buy' : ''">
        <Wifi v-if="streamStatus === 'live'" class="h-3.5 w-3.5" />
        <WifiOff v-else class="h-3.5 w-3.5" />
        <span class="futures-ticker__status-text">{{ streamStatus }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.futures-ticker {
  display: flex;
  align-items: center;
  min-height: 56px;
  gap: 16px;
  padding: 8px 16px;
  background: var(--color-BasicBg);
  border-bottom: 1px solid var(--color-Line);
  flex-wrap: wrap;
}

.futures-ticker__primary {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}

.futures-ticker__icon {
  width: 36px;
  height: 36px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: var(--color-Yellow);
  color: #000;
  font-size: 18px;
  flex-shrink: 0;
}

.futures-ticker__info {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.futures-ticker__symbol-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.futures-ticker__symbol-input {
  width: 100px;
  font-size: 16px;
  font-weight: 600;
  background: transparent;
  border: 0;
  outline: none;
  color: var(--color-PrimaryText);
  font-family: 'BinanceNova', Arial, sans-serif;
}

.futures-ticker__badge {
  padding: 1px 6px;
  font-size: 10px;
  font-weight: 700;
  border-radius: 2px;
  background: var(--color-Yellow);
  color: #000;
  line-height: 16px;
}

.futures-ticker__price {
  font-size: 24px;
  font-weight: 700;
  font-family: 'BinanceNova', Arial, sans-serif;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}

.futures-ticker__stats {
  display: grid;
  grid-template-columns: repeat(6, auto);
  gap: 16px;
  flex: 1;
  min-width: 0;
}

.futures-ticker__stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.futures-ticker__label {
  font-size: 11px;
  font-weight: 500;
  color: var(--color-TertiaryText);
  white-space: nowrap;
}

.futures-ticker__value {
  font-size: 13px;
  font-weight: 600;
  font-family: 'BinanceNova', Arial, sans-serif;
  font-variant-numeric: tabular-nums;
  color: var(--color-PrimaryText);
  white-space: nowrap;
}

.futures-ticker__actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}

.futures-ticker__btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 32px;
  padding: 0 12px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid var(--color-Line);
  border-radius: var(--radii-md);
  background: var(--color-BasicBg);
  color: var(--color-SecondaryText);
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s;
}

.futures-ticker__btn:hover {
  color: var(--color-PrimaryText);
  border-color: var(--color-PrimaryText);
}

.futures-ticker__btn-icon {
  width: 14px;
  height: 14px;
}

.futures-ticker__status {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  color: var(--color-TertiaryText);
}

.futures-ticker__status-text {
  white-space: nowrap;
}
</style>

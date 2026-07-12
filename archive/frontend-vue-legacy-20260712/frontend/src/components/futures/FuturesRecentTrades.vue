<script setup>
import { computed } from 'vue'

const props = defineProps({
  trades: { type: Array, default: () => [] },
  pricePrecision: { type: Number, default: 2 },
  quantityPrecision: { type: Number, default: 3 },
  maxRows: { type: Number, default: 20 },
})

function fmtPrice(v) {
  if (v == null) return ''
  const n = Number(v)
  if (!isFinite(n)) return ''
  return n.toLocaleString('en-US', { minimumFractionDigits: props.pricePrecision, maximumFractionDigits: props.pricePrecision })
}

function fmtQuantity(v) {
  if (v == null) return ''
  const n = Number(v)
  if (!isFinite(n)) return ''
  return n.toLocaleString('en-US', { minimumFractionDigits: props.quantityPrecision, maximumFractionDigits: props.quantityPrecision })
}

function fmtTime(t) {
  if (!t) return ''
  const d = new Date(Number(t))
  return d.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
}
</script>

<template>
  <div class="futures-trades">
    <div class="futures-trades__header">最新成交</div>

    <!-- Column headers -->
    <div class="futures-trades__cols">
      <span>价格</span>
      <span>数量</span>
      <span>时间</span>
    </div>

    <!-- Trade rows -->
    <div class="futures-trades__body">
      <div
        v-for="(row, i) in trades.slice(0, maxRows)"
        :key="`${row.time}-${i}`"
        class="futures-trades__row"
        :class="row.isBuyerMaker ? 'futures-trades__row--sell' : 'futures-trades__row--buy'"
      >
        <span class="futures-trades__price">{{ fmtPrice(row.price) }}</span>
        <span class="futures-trades__qty">{{ fmtQuantity(row.quantity) }}</span>
        <span class="futures-trades__time">{{ fmtTime(row.time) }}</span>
      </div>
      <div v-if="!trades.length" class="futures-trades__empty">
        暂无成交数据
      </div>
    </div>
  </div>
</template>

<style scoped>
.futures-trades {
  background: var(--color-BasicBg);
  border-radius: var(--radii-lg);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.futures-trades__header {
  padding: 10px 12px;
  font-size: 14px;
  font-weight: 500;
  color: var(--color-PrimaryText);
  border-bottom: 1px solid var(--color-Line);
  flex-shrink: 0;
}

.futures-trades__cols {
  display: flex;
  padding: 6px 12px;
  font-size: 11px;
  color: var(--color-TertiaryText);
  font-weight: 500;
  flex-shrink: 0;
}

.futures-trades__cols > *:nth-child(1) { flex: 1; }
.futures-trades__cols > *:nth-child(2) { flex: 1; text-align: right; }
.futures-trades__cols > *:nth-child(3) { width: 72px; text-align: right; }

.futures-trades__body {
  flex: 1;
  overflow-y: auto;
  min-height: 0;
}

.futures-trades__row {
  display: flex;
  align-items: center;
  padding: 0 12px;
  height: 20px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  font-family: 'BinanceNova', Arial, sans-serif;
  cursor: pointer;
  transition: background 0.15s;
}

.futures-trades__row:hover {
  background: var(--color-Hover);
}

.futures-trades__row--buy .futures-trades__price {
  color: var(--color-Buy);
}

.futures-trades__row--sell .futures-trades__price {
  color: var(--color-Sell);
}

.futures-trades__price {
  flex: 1;
}

.futures-trades__qty {
  flex: 1;
  text-align: right;
  color: var(--color-PrimaryText);
}

.futures-trades__time {
  width: 72px;
  text-align: right;
  color: var(--color-TertiaryText);
}

.futures-trades__empty {
  padding: 32px 12px;
  text-align: center;
  font-size: 13px;
  color: var(--color-TertiaryText);
}
</style>

<script setup>
import { ArrowDownRight, ArrowUpRight } from '@lucide/vue'

defineProps({
  lastPrice: { type: Number, default: 0 },
  changePercent: { type: Number, default: 0 },
  pricePrecision: { type: Number, default: 2 },
  quoteAsset: { type: String, default: 'USDT' },
  canLong: { type: Boolean, default: false },
  canShort: { type: Boolean, default: false },
})

const emit = defineEmits(['submitLong', 'submitShort'])

function fmt(v, d) {
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}
</script>

<template>
  <!-- Mobile-only quick trade bar; reuses the same submit path + eval gate as the form. -->
  <div class="futures-fab">
    <div class="futures-fab__price">
      <span class="futures-fab__last" :class="changePercent >= 0 ? 'text-buy' : 'text-sell'">
        {{ fmt(lastPrice, pricePrecision) }}
      </span>
      <span class="futures-fab__chg" :class="changePercent >= 0 ? 'text-buy' : 'text-sell'">
        {{ changePercent >= 0 ? '+' : '' }}{{ fmt(changePercent, 2) }}%
      </span>
    </div>
    <button class="futures-fab__btn futures-fab__btn--long" :disabled="!canLong" @click="emit('submitLong')">
      <ArrowUpRight class="h-4 w-4" /> 做多
    </button>
    <button class="futures-fab__btn futures-fab__btn--short" :disabled="!canShort" @click="emit('submitShort')">
      <ArrowDownRight class="h-4 w-4" /> 做空
    </button>
  </div>
</template>

<style scoped>
.futures-fab {
  display: none;
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 40;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: var(--color-BasicBg);
  border-top: 1px solid var(--color-Line);
}

/* Only surfaces on narrow (mobile) viewports — desktop uses the full order form. */
@media (max-width: 1024px) {
  .futures-fab { display: flex; }
}

.futures-fab__price {
  display: flex;
  flex-direction: column;
  min-width: 88px;
  font-variant-numeric: tabular-nums;
  font-family: 'BinanceNova', Arial, sans-serif;
}

.futures-fab__last {
  font-size: 14px;
  font-weight: 600;
}

.futures-fab__chg {
  font-size: 11px;
}

.futures-fab__btn {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  height: 38px;
  font-size: 14px;
  font-weight: 600;
  color: #fff;
  border: 0;
  border-radius: var(--radii-md);
  cursor: pointer;
}

.futures-fab__btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.futures-fab__btn--long { background: var(--color-Buy); }
.futures-fab__btn--short { background: var(--color-Sell); }
</style>

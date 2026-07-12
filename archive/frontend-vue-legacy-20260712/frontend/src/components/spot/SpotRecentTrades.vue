<script setup>
import { formatPrice, formatQuantity, formatClock } from '../../composables/formatters.js'

defineProps({
  tradeTab: { type: String, default: 'latest' },
  rows: { type: Array, default: () => [] },
  hasRows: { type: Boolean, default: false },
  emptyText: { type: String, default: '等待成交流' },
  priceDigits: { type: Number, default: 2 },
  quantityDigits: { type: Number, default: 5 },
})

defineEmits(['set-tab'])
</script>

<template>
  <section class="market-trades-panel">
    <div class="flex h-12 items-center justify-between border-b border-line px-5">
      <div class="flex gap-5">
        <button
          class="h-12 text-sm font-semibold"
          :class="tradeTab === 'latest' ? 'border-b-2 border-amber-300 text-slate-900' : 'text-slate-400'"
          @click="$emit('set-tab', 'latest')"
        >
          最新成交
        </button>
        <button
          class="h-12 text-sm font-semibold"
          :class="tradeTab === 'mine' ? 'border-b-2 border-amber-300 text-slate-900' : 'text-slate-400'"
          @click="$emit('set-tab', 'mine')"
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
        v-for="trade in rows"
        :key="trade.key"
        class="market-trade-row"
        :class="{ 'market-placeholder-row': trade.placeholder }"
      >
        <span class="font-mono" :class="trade.isBuyerMaker ? 'text-rose-500' : 'text-emerald-500'">{{ trade.placeholder ? '' : formatPrice(trade.price, priceDigits) }}</span>
        <span class="text-right font-mono text-slate-700">{{ trade.placeholder ? '' : formatQuantity(trade.quantity, quantityDigits) }}</span>
        <span class="text-right text-slate-500">{{ trade.placeholder ? '' : formatClock(trade.time) }}</span>
      </div>
      <div v-if="!hasRows" class="market-empty-overlay">{{ emptyText }}</div>
    </div>
  </section>
</template>

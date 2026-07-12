<script setup>
import { Star } from '@lucide/vue'
import { formatPrice } from '../../composables/formatters.js'

defineProps({
  displaySymbol: { type: String, default: '' },
  baseAsset: { type: String, default: 'Base' },
  price: { type: [Number, String], default: 0 },
  priceDigits: { type: Number, default: 2 },
  isFavorite: { type: Boolean, default: false },
  stats: { type: Array, default: () => [] },
})

defineEmits(['toggle-favorite'])
</script>

<template>
  <div class="market-ticker-strip">
    <div class="market-ticker-primary">
      <button
        class="flex h-8 w-8 items-center justify-center border border-line transition"
        :class="isFavorite ? 'bg-amber-50 text-amber-soft' : 'text-slate-400 hover:text-amber-soft'"
        title="收藏交易对"
        @click="$emit('toggle-favorite')"
      >
        <Star class="h-4 w-4" :fill="isFavorite ? 'currentColor' : 'none'" />
      </button>
      <div class="flex h-8 w-8 items-center justify-center rounded-full bg-amber-100 text-amber-600">₿</div>
      <div class="min-w-0">
        <div class="flex items-baseline gap-2 sm:gap-3">
          <h1 class="text-xl font-semibold leading-none sm:text-2xl">{{ displaySymbol }}</h1>
          <span class="market-ticker-price text-emerald-600">{{ formatPrice(price, priceDigits) }}</span>
        </div>
        <div class="mt-1 text-xs text-slate-400">{{ baseAsset }}价格 ↗</div>
      </div>
    </div>
    <div class="market-ticker-stats">
      <div v-for="item in stats" :key="item.label" class="market-ticker-stat">
        <div class="text-xs font-semibold text-slate-400">{{ item.label }}</div>
        <div class="market-ticker-stat-value" :class="item.class">{{ item.value }}</div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { Search, Star, ArrowUpDown, SlidersHorizontal, ChevronRight } from '@lucide/vue'
import { formatPrice, formatNumber } from '../../composables/formatters.js'

defineProps({
  symbolInput: { type: String, default: '' },
  symbolOptions: { type: Array, default: () => [] },
  categoryTabs: { type: Array, default: () => [] },
  activeCategory: { type: String, default: 'all' },
  quoteTabs: { type: Array, default: () => [] },
  quoteAsset: { type: String, default: 'USDT' },
  rows: { type: Array, default: () => [] },
  hasRows: { type: Boolean, default: false },
  emptyText: { type: String, default: '' },
})

const emit = defineEmits([
  'submit',
  'update:symbolInput',
  'update:activeCategory',
  'set-quote',
  'select-symbol',
  'toggle-favorite',
])
</script>

<template>
  <section class="market-list-panel">
    <form class="p-4" @submit.prevent="emit('submit')">
      <div class="relative">
        <Search class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
        <input
          :value="symbolInput"
          class="market-search pl-10"
          list="market-symbols"
          placeholder="查询"
          @input="emit('update:symbolInput', $event.target.value)"
        />
      </div>
      <datalist id="market-symbols">
        <option v-for="item in symbolOptions" :key="item" :value="item" />
      </datalist>
    </form>
    <div class="market-category-tabs">
      <Star class="h-4 w-4 text-slate-400" />
      <button
        v-for="tab in categoryTabs"
        :key="tab.id"
        class="pb-3"
        :class="activeCategory === tab.id ? 'border-b-2 border-amber-300 text-slate-900' : tab.enabled ? '' : 'cursor-default text-slate-300'"
        :disabled="!tab.enabled"
        @click="emit('update:activeCategory', tab.id)"
      >
        {{ tab.label }}
      </button>
      <ChevronRight class="ml-auto h-4 w-4 text-slate-400" />
    </div>
    <div class="market-quote-tabs">
      <button
        v-for="asset in quoteTabs"
        :key="asset.id"
        class="rounded px-3 py-1 text-xs font-semibold"
        :class="quoteAsset === asset.id ? 'bg-slate-100 text-slate-900' : asset.enabled ? 'text-slate-400' : 'cursor-default text-slate-300'"
        @click="asset.enabled && emit('set-quote', asset.id)"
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
        v-for="item in rows"
        :key="item.symbol"
        class="market-symbol-row"
        :class="{ 'market-placeholder-row': item.placeholder, 'hover:bg-slate-50': !item.placeholder }"
        role="button"
        :tabindex="item.placeholder ? -1 : 0"
        @click="!item.placeholder && emit('select-symbol', item.symbol)"
        @keydown.enter="!item.placeholder && emit('select-symbol', item.symbol)"
      >
        <span class="flex min-w-0 items-center gap-2 font-semibold text-slate-700">
          <button
            class="shrink-0 text-slate-400 transition hover:text-amber-soft"
            :class="item.favorite ? 'text-amber-soft' : ''"
            title="收藏交易对"
            :disabled="item.placeholder"
            @click.stop="emit('toggle-favorite', item.symbol)"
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
      <div v-if="!hasRows" class="market-empty-overlay">
        {{ emptyText }}
      </div>
    </div>
  </section>
</template>

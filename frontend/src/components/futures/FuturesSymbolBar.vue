<script setup>
import { computed } from 'vue'

const props = defineProps({
  symbols: { type: Array, default: () => [] },
  currentSymbol: { type: String, default: '' },
  loading: { type: Boolean, default: false },
})

const emit = defineEmits(['select'])

function fmtNumber(v, d = 2) {
  if (v == null) return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}
</script>

<template>
  <div class="futures-symbol-bar">
    <div class="futures-symbol-bar__scroll">
      <button
        v-for="s in symbols"
        :key="s.symbol"
        class="futures-symbol-bar__chip"
        :class="{ 'futures-symbol-bar__chip--active': s.symbol === currentSymbol }"
        @click="emit('select', s.symbol)"
      >
        <span class="futures-symbol-bar__name">{{ s.symbol }}</span>
        <span
          class="futures-symbol-bar__change"
          :class="Number(s.priceChangePercent || 0) >= 0 ? 'text-buy' : 'text-sell'"
        >{{ fmtNumber(s.priceChangePercent, 2) }}%</span>
      </button>
    </div>
    <div v-if="loading" class="futures-symbol-bar__loading">
      <span class="text-xs" style="color: var(--color-TertiaryText)">加载中...</span>
    </div>
  </div>
</template>

<style scoped>
.futures-symbol-bar {
  display: flex;
  align-items: center;
  min-height: 36px;
  background: var(--color-BasicBg);
  border-bottom: 1px solid var(--color-Line);
  padding: 0 8px;
}

.futures-symbol-bar__scroll {
  display: flex;
  align-items: center;
  gap: 4px;
  overflow-x: auto;
  scrollbar-width: none;
  flex: 1;
  min-width: 0;
}

.futures-symbol-bar__scroll::-webkit-scrollbar {
  display: none;
}

.futures-symbol-bar__chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  font-size: 12px;
  font-weight: 500;
  line-height: 18px;
  white-space: nowrap;
  border-radius: var(--radii-xs);
  border: 0;
  background: transparent;
  color: var(--color-SecondaryText);
  cursor: pointer;
  transition: color 0.15s, background 0.15s;
  flex-shrink: 0;
}

.futures-symbol-bar__chip:hover {
  color: var(--color-PrimaryText);
  background: var(--color-Hover);
}

.futures-symbol-bar__chip--active {
  background: var(--color-Yellow);
  color: #000;
}

.futures-symbol-bar__chip--active:hover {
  background: var(--color-Yellow);
  color: #000;
}

.futures-symbol-bar__chip--active .futures-symbol-bar__change {
  color: #000;
}

.futures-symbol-bar__name {
  font-size: 12px;
  font-weight: 500;
}

.futures-symbol-bar__change {
  font-size: 12px;
  font-weight: 500;
}

.futures-symbol-bar__loading {
  flex-shrink: 0;
  margin-left: 8px;
}
</style>

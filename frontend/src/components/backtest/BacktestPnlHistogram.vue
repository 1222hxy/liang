<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  trades: { type: Array, default: () => [] },
})

const hover = ref(null)

const bins = computed(() => {
  if (!props.trades.length) return []
  const values = props.trades.map((item) => Number(item.pnl))
  const min = Math.min(...values)
  const max = Math.max(...values)
  const count = Math.min(12, Math.max(5, Math.ceil(Math.sqrt(values.length))))
  const span = max - min || 1
  const step = span / count
  const bucketed = Array.from({ length: count }, (_, index) => ({
    from: min + step * index,
    to: index === count - 1 ? max : min + step * (index + 1),
    count: 0,
  }))
  values.forEach((value) => {
    const offset = Math.min(count - 1, Math.floor((value - min) / step))
    bucketed[offset].count += 1
  })
  const maxCount = Math.max(...bucketed.map((item) => item.count), 1)
  return bucketed.map((item, index) => ({
    ...item,
    id: index,
    height: (item.count / maxCount) * 220,
    color: item.to <= 0 ? '#be123c' : item.from >= 0 ? '#047857' : '#94a3b8',
  }))
})

function formatNumber(value) {
  return Number(value).toFixed(2)
}
</script>

<template>
  <section class="histogram-panel">
    <div class="histogram-panel__header">
      <div>
        <h4>单笔盈亏分布</h4>
        <p>按已实现盈亏分桶，观察交易结果是否集中或长尾。</p>
      </div>
      <span class="histogram-panel__hover">
        {{
          hover
            ? `${formatNumber(hover.from)} 至 ${formatNumber(hover.to)}：${hover.count} 笔`
            : '按单笔已实现盈亏分组'
        }}
      </span>
    </div>

    <div class="histogram-panel__canvas">
      <svg viewBox="0 0 760 260" preserveAspectRatio="none">
        <line x1="0" y1="230" x2="760" y2="230" stroke="rgba(148,163,184,0.22)" />
        <g v-for="(item, index) in bins" :key="item.id">
          <rect
            :x="index * (760 / Math.max(bins.length, 1)) + 10"
            :y="230 - item.height"
            :width="760 / Math.max(bins.length, 1) - 20"
            :height="item.height"
            :fill="item.color"
            fill-opacity="0.88"
            @mouseenter="hover = item"
            @mouseleave="hover = null"
          />
        </g>
      </svg>
    </div>
  </section>
</template>

<style scoped>
.histogram-panel {
  display: grid;
  gap: 12px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 14px;
}

.histogram-panel__header {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
}

.histogram-panel__header h4 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 14px;
}

.histogram-panel__header p,
.histogram-panel__hover {
  margin: 4px 0 0;
  font-size: 11px;
  color: var(--bt-muted, #64748b);
}

.histogram-panel__canvas {
  height: 280px;
}

.histogram-panel__canvas svg {
  width: 100%;
  height: 100%;
}

@media (max-width: 720px) {
  .histogram-panel__header {
    display: grid;
  }
}
</style>

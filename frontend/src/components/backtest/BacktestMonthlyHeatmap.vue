<script setup>
import { computed } from 'vue'

const props = defineProps({
  months: { type: Array, default: () => [] },
})

const rows = computed(() =>
  props.months.map((item) => ({
    ...item,
    label: item.month || '--',
    value: Number(item.returnPct),
    className: heatClass(Number(item.returnPct)),
  })),
)

const stats = computed(() => {
  const values = rows.value.map((item) => item.value).filter(Number.isFinite)
  if (!values.length) return { positive: 0, negative: 0, best: null, worst: null }
  return {
    positive: values.filter((value) => value >= 0).length,
    negative: values.filter((value) => value < 0).length,
    best: Math.max(...values),
    worst: Math.min(...values),
  }
})

function heatClass(value) {
  if (!Number.isFinite(value)) return 'is-empty'
  if (value >= 0.05) return 'is-strong'
  if (value >= 0) return 'is-positive'
  if (value <= -0.05) return 'is-bad'
  return 'is-negative'
}

function formatPercent(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return `${(number * 100).toFixed(2)}%`
}
</script>

<template>
  <section class="monthly-heatmap">
    <div class="monthly-heatmap__header">
      <div>
        <h4>月度收益热力图</h4>
        <p>检查收益是否集中在少数月份，识别连续亏损和稳定性问题。</p>
      </div>
      <div class="monthly-heatmap__stats">
        <span>盈利 {{ stats.positive }}</span>
        <span>亏损 {{ stats.negative }}</span>
        <span>最佳 {{ formatPercent(stats.best) }}</span>
        <span>最差 {{ formatPercent(stats.worst) }}</span>
      </div>
    </div>
    <div class="monthly-heatmap__grid">
      <article v-for="item in rows" :key="item.month" :class="item.className">
        <span>{{ item.label }}</span>
        <strong>{{ formatPercent(item.value) }}</strong>
      </article>
      <div v-if="!rows.length" class="monthly-heatmap__empty">暂无月度收益数据。</div>
    </div>
  </section>
</template>

<style scoped>
.monthly-heatmap {
  display: grid;
  gap: 12px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 14px;
}

.monthly-heatmap__header {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
}

.monthly-heatmap__header h4 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 14px;
}

.monthly-heatmap__header p {
  margin: 4px 0 0;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
}

.monthly-heatmap__stats {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: flex-end;
}

.monthly-heatmap__stats span {
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 5px 7px;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  font-weight: 700;
}

.monthly-heatmap__grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 8px;
}

.monthly-heatmap__grid article {
  display: grid;
  gap: 8px;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  padding: 10px;
  min-height: 72px;
}

.monthly-heatmap__grid article span {
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  font-weight: 700;
}

.monthly-heatmap__grid article strong {
  color: var(--bt-ink, #0f172a);
  font-size: 18px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.monthly-heatmap__grid article.is-strong {
  border-color: #86efac;
  background: #dcfce7;
}

.monthly-heatmap__grid article.is-positive {
  border-color: #bbf7d0;
  background: var(--bt-green-soft, #ecfdf5);
}

.monthly-heatmap__grid article.is-negative {
  border-color: #fecdd3;
  background: var(--bt-red-soft, #fff1f2);
}

.monthly-heatmap__grid article.is-bad {
  border-color: #fb7185;
  background: #ffe4e6;
}

.monthly-heatmap__empty {
  grid-column: 1 / -1;
  border: 1px dashed var(--bt-line, #d7e3dc);
  padding: 14px;
  color: var(--bt-muted, #64748b);
  font-size: 12px;
}

@media (max-width: 900px) {
  .monthly-heatmap__header {
    display: grid;
  }

  .monthly-heatmap__stats {
    justify-content: flex-start;
  }

  .monthly-heatmap__grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>

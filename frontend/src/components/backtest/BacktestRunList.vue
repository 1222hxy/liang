<script setup>
import { displayParameterLabel, displaySourceMode, displayStrategyName } from './backtestDisplay'

defineProps({
  runs: { type: Array, default: () => [] },
  selectedPath: { type: String, default: '' },
})

defineEmits(['select'])

function formatPercent(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return `${(number * 100).toFixed(2)}%`
}

function formatTimeRange(range) {
  if (!range) return '--'
  return `${formatDate(range.start)} 至 ${formatDate(range.end)}`
}

function formatDate(value) {
  if (!value) return '--'
  return new Date(Number(value) * 1000).toISOString().slice(0, 10)
}
</script>

<template>
  <section class="run-list">
    <div class="run-list__header">
      <h3>回测报告</h3>
      <span>{{ runs.length }} 条</span>
    </div>
    <div class="run-list__items">
      <button
        v-for="run in runs"
        :key="run.path"
        class="run-list__item"
        :class="selectedPath === run.path ? 'run-list__item--active' : ''"
        @click="$emit('select', run)"
      >
        <div class="run-list__topline">
          <strong>{{ displayStrategyName({ id: run.strategyId, name: run.strategyName }) }}</strong>
          <span>{{ displayParameterLabel(run.parameterLabel) }}</span>
        </div>
        <div class="run-list__meta">{{ run.symbol }} · {{ run.interval }} · {{ displaySourceMode(run.mode) }}</div>
        <div class="run-list__stats">
          <span>{{ formatPercent(run.totalReturn) }}</span>
          <span>{{ formatPercent(run.maxDrawdown) }} 回撤</span>
          <span>{{ run.tradeCount }} 笔交易</span>
        </div>
        <div class="run-list__range">{{ formatTimeRange(run.timeRange) }}</div>
      </button>
      <div v-if="!runs.length" class="run-list__empty">暂无报告。请先生成分析报告或运行 HFT 回放。</div>
    </div>
  </section>
</template>

<style scoped>
.run-list {
  display: grid;
  gap: 12px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 16px;
}

.run-list__header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  color: var(--bt-text, #334155);
  font-size: 12px;
}

.run-list__header h3 {
  margin: 0;
  font-size: 14px;
  letter-spacing: 0;
}

.run-list__items {
  display: grid;
  gap: 10px;
  max-height: 920px;
  overflow-y: auto;
}

.run-list__item {
  display: grid;
  gap: 6px;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 12px;
  text-align: left;
  color: var(--bt-text, #334155);
}

.run-list__item--active {
  border-color: var(--bt-green-solid, #059669);
  background: var(--bt-green-soft, #ecfdf5);
}

.run-list__topline {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  align-items: center;
  font-size: 13px;
}

.run-list__topline strong {
  color: var(--bt-ink, #0f172a);
}

.run-list__topline span,
.run-list__meta,
.run-list__range {
  font-size: 11px;
  color: var(--bt-muted, #64748b);
}

.run-list__stats {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: var(--bt-green, #047857);
}

.run-list__empty {
  border: 1px dashed var(--bt-line, #d7e3dc);
  padding: 18px;
  color: var(--bt-muted, #64748b);
  font-size: 12px;
  line-height: 1.6;
}
</style>

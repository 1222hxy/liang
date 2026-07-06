<script setup>
import { computed } from 'vue'

const props = defineProps({
  inventory: { type: Object, default: () => ({ hftDatasets: [], rawFeeds: [], binanceKlines: [] }) },
  selectedPath: { type: String, default: '' },
})

defineEmits(['select-dataset'])

const selectedDataset = computed(() =>
  (props.inventory.hftDatasets || []).find((item) => item.path === props.selectedPath) || null,
)

function formatBytes(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  if (number >= 1024 * 1024) return `${(number / (1024 * 1024)).toFixed(2)} MB`
  if (number >= 1024) return `${(number / 1024).toFixed(1)} KB`
  return `${number.toFixed(0)} B`
}

function formatTime(value) {
  if (!value) return '--'
  return new Date(Number(value) * 1000).toISOString().replace('T', ' ').slice(0, 16)
}

function formatNumber(value, digits = 2) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString(undefined, {
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  })
}

function formatInteger(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString(undefined, { maximumFractionDigits: 0 })
}

function klineMeta(item) {
  if (item.symbol && item.interval && item.date) {
    return { symbol: item.symbol, interval: item.interval, date: item.date }
  }
  const match = item.name?.match(/^([A-Z0-9]+)-([0-9a-z]+)-(\d{4}-\d{2}-\d{2})\.zip$/i)
  if (!match) return { symbol: item.symbol || '--', interval: item.interval || '--', date: item.date || '--' }
  return { symbol: match[1], interval: match[2], date: match[3] }
}
</script>

<template>
  <section class="dataset-panel">
    <div class="dataset-panel__header">
      <div>
        <h4>数据集</h4>
        <p>核对回放和报告生成实际使用的本地输入。</p>
      </div>
      <div class="dataset-panel__counts">
        <span>{{ inventory.hftDatasets?.length || 0 }} HFT</span>
        <span>{{ inventory.rawFeeds?.length || 0 }} 原始流</span>
        <span>{{ inventory.binanceKlines?.length || 0 }} Binance 压缩包</span>
      </div>
    </div>

    <div class="dataset-panel__selected">
      <span>当前回放数据集</span>
      <strong>{{ selectedDataset?.name || '未选择数据集' }}</strong>
      <small>{{ selectedDataset?.path || '请在上方控制栏或下方列表选择本地 HFT npz 数据集。' }}</small>
      <small v-if="selectedDataset?.rows">
        {{ formatInteger(selectedDataset.rows) }} 行 · {{ formatTime(selectedDataset.firstTime) }} 至 {{ formatTime(selectedDataset.lastTime) }}
      </small>
    </div>

    <div class="dataset-panel__grid">
      <article class="dataset-panel__group">
        <h5>本地 HFT 数据集</h5>
        <button
          v-for="item in inventory.hftDatasets || []"
          :key="item.path"
          class="dataset-panel__item"
          :class="item.path === selectedPath ? 'dataset-panel__item--active' : ''"
          @click="$emit('select-dataset', item.path)"
        >
          <div>
            <strong>{{ item.name }}</strong>
            <small>{{ formatBytes(item.bytes) }} · {{ formatInteger(item.rows) }} 行</small>
            <small v-if="item.minPrice">价格 {{ formatNumber(item.minPrice, 2) }} - {{ formatNumber(item.maxPrice, 2) }}</small>
          </div>
          <span>{{ item.error ? '错误' : formatTime(item.modified) }}</span>
        </button>
      </article>

      <article class="dataset-panel__group">
        <h5>原始行情流</h5>
        <div v-for="item in inventory.rawFeeds || []" :key="item.path" class="dataset-panel__item dataset-panel__item--static">
          <div>
            <strong>{{ item.name }}</strong>
            <small>{{ formatBytes(item.bytes) }} · {{ formatInteger(item.lineCount) }} 行</small>
          </div>
          <span>{{ item.error ? '错误' : formatTime(item.modified) }}</span>
        </div>
      </article>

      <article class="dataset-panel__group">
        <h5>Binance 下载</h5>
        <div v-for="item in inventory.binanceKlines || []" :key="item.path" class="dataset-panel__item dataset-panel__item--static">
          <div>
            <strong>{{ item.name }}</strong>
            <small>{{ klineMeta(item).symbol }} · {{ klineMeta(item).interval }} · {{ klineMeta(item).date }}</small>
            <small>{{ formatInteger(item.bars) }} 根 K 线 · {{ formatBytes(item.bytes) }}</small>
          </div>
          <span>{{ item.error ? '错误' : formatTime(item.modified) }}</span>
        </div>
      </article>
    </div>
  </section>
</template>

<style scoped>
.dataset-panel {
  display: grid;
  gap: 12px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 14px;
}

.dataset-panel__header {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
}

.dataset-panel__header h4 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 14px;
}

.dataset-panel__header p {
  margin: 4px 0 0;
  font-size: 11px;
  color: var(--bt-muted, #64748b);
}

.dataset-panel__counts {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.dataset-panel__counts span {
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-green-soft, #ecfdf5);
  padding: 5px 8px;
  color: var(--bt-green, #047857);
  font-size: 11px;
  font-weight: 700;
}

.dataset-panel__selected {
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 12px;
}

.dataset-panel__selected span,
.dataset-panel__selected small {
  display: block;
  color: var(--bt-muted, #64748b);
}

.dataset-panel__selected strong {
  display: block;
  margin: 6px 0;
  color: var(--bt-ink, #0f172a);
}

.dataset-panel__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.dataset-panel__group {
  display: grid;
  gap: 8px;
}

.dataset-panel__group h5 {
  margin: 0;
  color: var(--bt-text, #334155);
  font-size: 12px;
}

.dataset-panel__item {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-panel, #ffffff);
  padding: 10px;
  text-align: left;
  color: var(--bt-text, #334155);
}

.dataset-panel__item strong {
  display: block;
  font-size: 12px;
  font-weight: 700;
}

.dataset-panel__item span,
.dataset-panel__item small {
  display: block;
  font-size: 11px;
  color: var(--bt-muted, #64748b);
}

.dataset-panel__item span {
  flex: 0 0 auto;
  text-align: right;
}

.dataset-panel__item--active {
  border-color: var(--bt-green-solid, #059669);
  background: var(--bt-green-soft, #ecfdf5);
}

.dataset-panel__item--static {
  cursor: default;
}

@media (max-width: 1080px) {
  .dataset-panel__grid {
    grid-template-columns: 1fr;
  }

  .dataset-panel__header {
    display: grid;
  }
}
</style>

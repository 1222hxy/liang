<script setup>
defineProps({
  task: { type: Object, default: null },
  events: { type: Array, default: () => [] },
  loading: Boolean,
})

function formatNumber(value, digits = 2) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function formatPercent(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return `${(number * 100).toFixed(2)}%`
}
</script>

<template>
  <section class="runner">
    <div class="runner__header">
      <div>
        <h3>回测运行中</h3>
        <p>{{ task?.message || '等待任务启动。' }}</p>
      </div>
      <div class="runner__state">
        <span>{{ task?.status || 'idle' }}</span>
        <strong>{{ task?.progress ?? 0 }}%</strong>
      </div>
    </div>

    <div class="runner__bar">
      <span :style="{ width: `${task?.progress || 0}%` }" />
    </div>

    <div class="runner__grid">
      <article class="runner__metric">
        <span>当前进度</span>
        <strong>{{ task?.processedBars ?? 0 }} / {{ task?.totalBars ?? 0 }}</strong>
      </article>
      <article class="runner__metric">
        <span>当前权益</span>
        <strong>{{ formatNumber(task?.metric?.equity, 2) }}</strong>
      </article>
      <article class="runner__metric">
        <span>当前收益率</span>
        <strong>{{ formatPercent(task?.metric?.returnPercent) }}</strong>
      </article>
      <article class="runner__metric">
        <span>当前最大回撤</span>
        <strong>{{ formatPercent(task?.metric?.maxDrawdownPercent) }}</strong>
      </article>
      <article class="runner__metric">
        <span>累计手续费</span>
        <strong>{{ formatNumber(task?.metric?.totalFees, 6) }}</strong>
      </article>
      <article class="runner__metric">
        <span>累计滑点成本</span>
        <strong>{{ formatNumber(task?.metric?.totalSlippageCost, 6) }}</strong>
      </article>
      <article class="runner__metric">
        <span>成本 / 净利润</span>
        <strong>{{ formatPercent(task?.metric?.costToProfitRatio) }}</strong>
      </article>
      <article class="runner__metric">
        <span>交易次数</span>
        <strong>{{ task?.metric?.totalTrades ?? '--' }}</strong>
      </article>
    </div>

    <div class="runner__columns">
      <div class="runner__panel">
        <h4>实时日志</h4>
        <div class="runner__logs">
          <div v-for="event in events.filter((item) => item.type === 'log' || item.type === 'error')" :key="`${event.timestamp}-${event.message}`" class="runner__log">
            <span>{{ event.timestamp }}</span>
            <strong>{{ event.level || event.type }}</strong>
            <p>{{ event.message }}</p>
          </div>
          <div v-if="!events.length" class="runner__empty">{{ loading ? '正在等待流式输出...' : '暂无运行日志。' }}</div>
        </div>
      </div>
      <div class="runner__panel">
        <h4>交易事件</h4>
        <div class="runner__trades">
          <div v-for="event in events.filter((item) => item.type === 'trade')" :key="`${event.timestamp}-${event.side}`" class="runner__trade">
            <span>{{ event.side?.toUpperCase() }} {{ event.symbol }}</span>
            <strong>{{ formatNumber(event.quantity, 6) }} @ {{ formatNumber(event.fillPrice, 2) }}</strong>
            <small>手续费 {{ formatNumber(event.fee, 6) }} · 滑点 {{ formatNumber(event.slippageCost, 6) }}</small>
          </div>
          <div v-if="!events.some((item) => item.type === 'trade')" class="runner__empty">暂无交易事件。</div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.runner {
  display: grid;
  gap: 14px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 16px;
}

.runner__header {
  display: flex;
  justify-content: space-between;
  gap: 14px;
}

.runner__header h3,
.runner__panel h4 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
}

.runner__header p {
  margin: 6px 0 0;
  color: var(--bt-muted, #64748b);
  font-size: 12px;
}

.runner__state {
  min-width: 150px;
  text-align: right;
}

.runner__state span {
  display: block;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  font-weight: 700;
}

.runner__state strong {
  color: var(--bt-green, #047857);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 24px;
}

.runner__bar {
  height: 8px;
  overflow: hidden;
  background: var(--bt-line-soft, #e2e8f0);
}

.runner__bar span {
  display: block;
  height: 100%;
  background: var(--bt-green-solid, #059669);
  transition: width 0.2s ease;
}

.runner__grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.runner__metric,
.runner__panel {
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 12px;
}

.runner__metric span {
  display: block;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  font-weight: 700;
}

.runner__metric strong {
  display: block;
  margin-top: 8px;
  color: var(--bt-ink, #0f172a);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 18px;
}

.runner__columns {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.runner__logs,
.runner__trades {
  display: grid;
  gap: 8px;
  margin-top: 10px;
  max-height: 260px;
  overflow-y: auto;
}

.runner__log,
.runner__trade,
.runner__empty {
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-panel, #ffffff);
  padding: 10px;
  font-size: 12px;
}

.runner__log {
  display: grid;
  grid-template-columns: 160px 70px minmax(0, 1fr);
  gap: 8px;
}

.runner__log span,
.runner__log strong,
.runner__trade small {
  color: var(--bt-muted, #64748b);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.runner__log p {
  margin: 0;
  color: var(--bt-text, #334155);
}

.runner__trade span,
.runner__trade strong {
  display: block;
  color: var(--bt-ink, #0f172a);
}

.runner__empty {
  color: var(--bt-muted, #64748b);
}

@media (max-width: 1080px) {
  .runner__grid,
  .runner__columns {
    grid-template-columns: 1fr 1fr;
  }
}

@media (max-width: 720px) {
  .runner__header,
  .runner__log {
    display: grid;
  }

  .runner__grid,
  .runner__columns {
    grid-template-columns: 1fr;
  }

  .runner__state {
    text-align: left;
  }
}
</style>

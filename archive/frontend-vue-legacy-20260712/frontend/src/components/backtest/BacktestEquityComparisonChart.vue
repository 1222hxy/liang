<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ColorType, LineSeries, createChart } from 'lightweight-charts'

const props = defineProps({
  data: { type: Array, default: () => [] },
  title: { type: String, default: '权益曲线对比' },
  subtitle: { type: String, default: '同时展示扣成本前、扣成本后、买入并持有基准和初始资金线。' },
})

const rootEl = ref(null)
const hoverLabel = ref('')
let chart = null
let seriesMap = {}
let resizeObserver = null

const seriesDefs = [
  { key: 'netEquity', label: '扣成本后权益', color: '#047857', width: 3 },
  { key: 'grossEquity', label: '扣成本前权益', color: '#0f766e', width: 2 },
  { key: 'benchmarkEquity', label: '买入持有基准', color: '#2563eb', width: 2 },
  { key: 'initialCapital', label: '初始资金线', color: '#64748b', width: 1 },
]

const legend = computed(() => {
  const last = props.data[props.data.length - 1] || {}
  return seriesDefs.map((item) => ({
    ...item,
    value: formatNumber(last[item.key]),
  }))
})

onMounted(() => {
  buildChart()
  applyData()
})

onUnmounted(() => {
  destroyChart()
})

watch(
  () => props.data,
  () => applyData(),
  { deep: true },
)

function buildChart() {
  if (!rootEl.value || chart) return
  chart = createChart(rootEl.value, {
    autoSize: true,
    layout: {
      textColor: '#475569',
      background: { type: ColorType.Solid, color: '#ffffff' },
      fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace',
      attributionLogo: false,
    },
    grid: {
      vertLines: { color: '#edf2f0' },
      horzLines: { color: '#edf2f0' },
    },
    rightPriceScale: { borderColor: '#d7e3dc' },
    timeScale: {
      borderColor: '#d7e3dc',
      timeVisible: true,
      secondsVisible: false,
    },
    crosshair: {
      vertLine: { color: 'rgba(15, 23, 42, 0.28)', width: 1 },
      horzLine: { color: 'rgba(15, 23, 42, 0.18)', width: 1 },
    },
  })
  seriesMap = Object.fromEntries(
    seriesDefs.map((item) => [
      item.key,
      chart.addSeries(LineSeries, {
        color: item.color,
        lineWidth: item.width,
        lineStyle: item.key === 'initialCapital' ? 2 : 0,
      }),
    ]),
  )
  chart.subscribeCrosshairMove((param) => {
    if (!param?.time) {
      hoverLabel.value = ''
      return
    }
    const net = param.seriesData.get(seriesMap.netEquity)
    const gross = param.seriesData.get(seriesMap.grossEquity)
    const benchmark = param.seriesData.get(seriesMap.benchmarkEquity)
    const label = new Date(Number(param.time) * 1000).toISOString().replace('T', ' ').slice(0, 16)
    hoverLabel.value = `${label}  扣后 ${formatNumber(net?.value)}  扣前 ${formatNumber(gross?.value)}  基准 ${formatNumber(benchmark?.value)}`
  })
  resizeObserver = new ResizeObserver(() => chart?.timeScale().fitContent())
  resizeObserver.observe(rootEl.value)
}

function applyData() {
  if (!chart) buildChart()
  if (!chart) return
  for (const item of seriesDefs) {
    const values = props.data
      .filter((point) => Number.isFinite(Number(point[item.key])))
      .map((point) => ({ time: point.time, value: Number(point[item.key]) }))
    seriesMap[item.key]?.setData(values)
  }
  chart.timeScale().fitContent()
}

function destroyChart() {
  resizeObserver?.disconnect?.()
  resizeObserver = null
  chart?.remove?.()
  chart = null
  seriesMap = {}
}

function formatNumber(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString('zh-CN', { maximumFractionDigits: 2, minimumFractionDigits: 2 })
}
</script>

<template>
  <section class="equity-comparison">
    <div class="equity-comparison__header">
      <div>
        <h4>{{ title }}</h4>
        <p>{{ subtitle }}</p>
      </div>
      <span>{{ hoverLabel || '移动到图表上查看扣成本前后差异' }}</span>
    </div>
    <div class="equity-comparison__legend">
      <div v-for="item in legend" :key="item.key">
        <i :style="{ backgroundColor: item.color }" />
        <span>{{ item.label }}</span>
        <strong>{{ item.value }}</strong>
      </div>
    </div>
    <div ref="rootEl" class="equity-comparison__canvas" />
  </section>
</template>

<style scoped>
.equity-comparison {
  display: grid;
  gap: 12px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 14px;
}

.equity-comparison__header {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
}

.equity-comparison__header h4 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 14px;
}

.equity-comparison__header p,
.equity-comparison__header span {
  margin: 4px 0 0;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
}

.equity-comparison__legend {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.equity-comparison__legend div {
  display: flex;
  align-items: center;
  gap: 7px;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 8px;
  min-width: 0;
}

.equity-comparison__legend i {
  width: 8px;
  height: 8px;
  flex: 0 0 auto;
}

.equity-comparison__legend span {
  color: var(--bt-muted, #64748b);
  font-size: 11px;
}

.equity-comparison__legend strong {
  margin-left: auto;
  color: var(--bt-ink, #0f172a);
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.equity-comparison__canvas {
  height: 340px;
}

@media (max-width: 900px) {
  .equity-comparison__header,
  .equity-comparison__legend {
    display: grid;
    grid-template-columns: 1fr;
  }
}
</style>

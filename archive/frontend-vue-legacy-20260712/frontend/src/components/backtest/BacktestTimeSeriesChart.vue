<script setup>
import { onMounted, onUnmounted, ref, watch } from 'vue'
import {
  AreaSeries,
  CandlestickSeries,
  LineSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
} from 'lightweight-charts'

const props = defineProps({
  title: { type: String, required: true },
  subtitle: { type: String, default: '' },
  mode: { type: String, default: 'line' },
  data: { type: Array, default: () => [] },
  markers: { type: Array, default: () => [] },
  accent: { type: String, default: '#047857' },
  negativeAccent: { type: String, default: '#be123c' },
})

const chartPalette = {
  text: '#475569',
  panel: '#ffffff',
  grid: '#edf2f0',
  line: '#d7e3dc',
  green: '#059669',
  greenDark: '#047857',
  red: '#e11d48',
  redDark: '#be123c',
}

const rootEl = ref(null)
const hoverLabel = ref('')
let chart = null
let series = null
let resizeObserver = null
let markerLayer = null

onMounted(() => {
  buildChart()
  applyData()
})

onUnmounted(() => {
  destroyChart()
})

watch(
  () => [props.data, props.markers, props.mode],
  () => {
    applyData()
  },
  { deep: true },
)

function buildChart() {
  if (!rootEl.value || chart) return
  chart = createChart(rootEl.value, {
    autoSize: true,
    layout: {
      textColor: chartPalette.text,
      background: { type: ColorType.Solid, color: chartPalette.panel },
      fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace',
      attributionLogo: false,
    },
    grid: {
      vertLines: { color: chartPalette.grid },
      horzLines: { color: chartPalette.grid },
    },
    rightPriceScale: {
      borderColor: chartPalette.line,
    },
    timeScale: {
      borderColor: chartPalette.line,
      timeVisible: true,
      secondsVisible: false,
    },
    crosshair: {
      vertLine: { color: 'rgba(15, 23, 42, 0.28)', width: 1 },
      horzLine: { color: 'rgba(15, 23, 42, 0.18)', width: 1 },
    },
  })
  series = addSeries()
  chart.subscribeCrosshairMove((param) => {
    if (!param?.time || !series) {
      hoverLabel.value = ''
      return
    }
    const point = param.seriesData.get(series)
    hoverLabel.value = formatHover(point, param.time)
  })
  resizeObserver = new ResizeObserver(() => {
    chart?.timeScale().fitContent()
  })
  resizeObserver.observe(rootEl.value)
}

function addSeries() {
  if (!chart) return null
  if (props.mode === 'candles') {
    return chart.addSeries(CandlestickSeries, {
      upColor: chartPalette.green,
      downColor: chartPalette.red,
      wickUpColor: chartPalette.greenDark,
      wickDownColor: chartPalette.redDark,
      borderVisible: false,
    })
  }
  if (props.mode === 'area') {
    return chart.addSeries(AreaSeries, {
      lineColor: props.accent,
      topColor: 'rgba(4, 120, 87, 0.20)',
      bottomColor: 'rgba(4, 120, 87, 0.02)',
      lineWidth: 2,
    })
  }
  return chart.addSeries(LineSeries, {
    color: props.accent,
    lineWidth: 2,
  })
}

function applyData() {
  if (!chart) {
    buildChart()
  }
  if (!chart) return
  if (!series || series.seriesType() === undefined) {
    destroyChart()
    buildChart()
  }
  if (!series) return
  series.setData(props.data)
  if (!markerLayer) {
    markerLayer = createSeriesMarkers(series, [])
  }
  const showMarkerText = props.markers.length <= 24
  markerLayer.setMarkers(
    props.markers.map((item) => {
      const style = markerStyle(item)
      return {
        time: item.time,
        position: style.up ? 'belowBar' : 'aboveBar',
        color: style.color,
        shape: style.up ? 'arrowUp' : 'arrowDown',
        text: showMarkerText ? style.text : '',
      }
    }),
  )
  chart.timeScale().fitContent()
}

// Futures markers carry direction (LONG/SHORT) + action (entry/exit); spot
// markers only carry side (BUY/SELL). Colour by direction, arrow by the price
// move the leg represents (long entry / short exit point up).
function markerStyle(item) {
  if (item.direction === 'LONG' || item.direction === 'SHORT') {
    const long = item.direction === 'LONG'
    const entry = item.action !== 'exit'
    const up = entry ? long : !long
    return {
      up,
      color: long ? chartPalette.greenDark : chartPalette.redDark,
      text: (entry ? '开' : '平') + (long ? '多' : '空'),
    }
  }
  const up = item.side === 'BUY'
  return {
    up,
    color: up ? chartPalette.greenDark : chartPalette.redDark,
    text: up ? '买入' : '卖出',
  }
}

function destroyChart() {
  resizeObserver?.disconnect?.()
  resizeObserver = null
  chart?.remove?.()
  chart = null
  series = null
  markerLayer = null
}

function formatHover(point, time) {
  const label = new Date(Number(time) * 1000).toISOString().replace('T', ' ').slice(0, 16)
  if (!point) return label
  if ('close' in point) {
    return `${label}  开 ${point.open?.toFixed(2)}  高 ${point.high?.toFixed(2)}  低 ${point.low?.toFixed(2)}  收 ${point.close?.toFixed(2)}`
  }
  if ('value' in point) {
    return `${label}  ${Number(point.value).toFixed(2)}`
  }
  return label
}
</script>

<template>
  <section class="chart-panel">
    <div class="chart-panel__header">
      <div>
        <h4>{{ title }}</h4>
        <p>{{ subtitle }}</p>
      </div>
      <span class="chart-panel__hover">{{ hoverLabel || '移动到图表上查看数值' }}</span>
    </div>
    <div ref="rootEl" class="chart-panel__canvas" />
  </section>
</template>

<style scoped>
.chart-panel {
  display: grid;
  gap: 8px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 10px 12px 12px;
}

.chart-panel__header {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
}

.chart-panel__header h4 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 13px;
}

.chart-panel__header p,
.chart-panel__hover {
  margin: 4px 0 0;
  font-size: 11px;
  color: var(--bt-muted, #64748b);
}

.chart-panel__canvas {
  height: 260px;
}

@media (max-width: 720px) {
  .chart-panel__header {
    display: grid;
  }
}
</style>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { CandlestickSeries, HistogramSeries, LineSeries, createChart } from 'lightweight-charts'

const props = defineProps({
  candles: { type: Array, default: () => [] },
  height: { type: Number, default: 420 },
  showMA: { type: Boolean, default: true },
  showVolume: { type: Boolean, default: true },
  theme: { type: String, default: 'light' },
})

const emit = defineEmits(['crosshair-move'])

const chartEl = ref(null)
let chart = null
let candleSeries = null
let volumeSeries = null
let ma7Series = null
let ma25Series = null
let ma99Series = null
let resizeObserver = null

const chartColors = computedChartColors()

function computedChartColors() {
  const isDark = props.theme === 'dark'
  return {
    background: isDark ? '#181A20' : '#FFFFFF',
    textColor: isDark ? '#707A8A' : '#707A8A',
    gridColor: isDark ? '#2B3139' : '#F1F3F5',
    borderColor: isDark ? '#333B47' : '#EAECEF',
    upColor: '#0ECB81',
    downColor: '#F6465D',
    ma7Color: '#F0B90B',
    ma25Color: '#EB40B5',
    ma99Color: '#B385F8',
  }
}

function initChart() {
  if (chart || !chartEl.value) return
  const colors = computedChartColors()
  chart = createChart(chartEl.value, {
    autoSize: false,
    height: props.height,
    layout: {
      background: { color: colors.background },
      textColor: colors.textColor,
      fontFamily: 'BinanceNova, Arial, Helvetica Neue, sans-serif',
      attributionLogo: false,
    },
    grid: {
      vertLines: { color: colors.gridColor },
      horzLines: { color: colors.gridColor },
    },
    rightPriceScale: {
      borderColor: colors.borderColor,
      scaleMargins: { top: 0.08, bottom: 0.30 },
    },
    timeScale: {
      borderColor: colors.borderColor,
      timeVisible: true,
      secondsVisible: false,
    },
    crosshair: { mode: 1 },
  })

  candleSeries = chart.addSeries(CandlestickSeries, {
    upColor: colors.upColor,
    downColor: colors.downColor,
    borderUpColor: colors.upColor,
    borderDownColor: colors.downColor,
    wickUpColor: colors.upColor,
    wickDownColor: colors.downColor,
  })

  if (props.showMA) {
    ma7Series = chart.addSeries(LineSeries, {
      color: colors.ma7Color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
    })
    ma25Series = chart.addSeries(LineSeries, {
      color: colors.ma25Color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
    })
    ma99Series = chart.addSeries(LineSeries, {
      color: colors.ma99Color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
    })
  }

  if (props.showVolume) {
    volumeSeries = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: 'volume',
      lastValueVisible: false,
      priceLineVisible: false,
    })
    chart.priceScale('volume').applyOptions({
      scaleMargins: { top: 0.78, bottom: 0 },
      borderVisible: false,
    })
  }

  chart.subscribeCrosshairMove((param) => {
    emit('crosshair-move', param)
  })

  if (props.candles.length) syncData(props.candles)

  resizeObserver = new ResizeObserver(() => {
    if (chart && chartEl.value) {
      chart.resize(chartEl.value.clientWidth, chartEl.value.clientHeight)
    }
  })
  resizeObserver.observe(chartEl.value)
  nextTick(() => {
    if (chart && chartEl.value) {
      chart.resize(chartEl.value.clientWidth, chartEl.value.clientHeight)
    }
  })
}

function destroyChart() {
  resizeObserver?.disconnect()
  resizeObserver = null
  chart?.remove()
  chart = null
  candleSeries = null
  volumeSeries = null
  ma7Series = null
  ma25Series = null
  ma99Series = null
}

function syncData(candles) {
  candleSeries?.setData(candles)
  if (volumeSeries) {
    volumeSeries.setData(candles.map(item => ({
      time: item.time,
      value: Number(item.volume || 0),
      color: item.close >= item.open ? 'rgba(14,203,129,0.7)' : 'rgba(246,70,93,0.7)',
    })))
  }
  if (ma7Series) ma7Series.setData(toMA(candles, 7))
  if (ma25Series) ma25Series.setData(toMA(candles, 25))
  if (ma99Series) ma99Series.setData(toMA(candles, 99))
}

function toMA(candles, period) {
  const values = []
  let sum = 0
  for (let i = 0; i < candles.length; i++) {
    sum += Number(candles[i].close || 0)
    if (i >= period) sum -= Number(candles[i - period].close || 0)
    if (i >= period - 1) values.push({ time: candles[i].time, value: sum / period })
  }
  return values
}

function fitContent() {
  chart?.timeScale().fitContent()
}

watch(() => props.theme, () => {
  if (!chart) return
  const colors = computedChartColors()
  chart.applyOptions({
    layout: { background: { color: colors.background }, textColor: colors.textColor },
    grid: { vertLines: { color: colors.gridColor }, horzLines: { color: colors.gridColor } },
    rightPriceScale: { borderColor: colors.borderColor },
    timeScale: { borderColor: colors.borderColor },
  })
})

watch(() => props.candles, (candles) => {
  if (!chart) return
  syncData(candles)
}, { deep: true })

watch(() => props.height, (h) => {
  if (chart && chartEl.value) chart.resize(chartEl.value.clientWidth, h)
})

onMounted(() => {
  nextTick(initChart)
})

onBeforeUnmount(() => {
  destroyChart()
})

defineExpose({ fitContent, chart: () => chart })
</script>

<template>
  <div ref="chartEl" class="h-full w-full min-w-0" />
</template>

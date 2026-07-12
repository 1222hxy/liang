import { CandlestickSeries, ColorType, createChart, createSeriesMarkers, LineSeries, type IChartApi, type UTCTimestamp } from 'lightweight-charts'
import { useTheme } from 'next-themes'
import { useEffect, useRef } from 'react'
import { useThemePreferences } from '@/app/theme-preferences'
import { chartColor } from '@/lib/chart-color'

export interface ResearchCandle {
  time: number
  open: number
  high: number
  low: number
  close: number
}

export interface ResearchMarker {
  time: number
  action?: string
  label?: string
  side?: string
}

export interface ResearchCustomSeries {
  name: string
  points: Array<{ time: number; value: number }>
}

const CUSTOM_SERIES_COLORS = [
  { css: 'var(--chart-2)', token: '--chart-2', fallback: '#3b82f6' },
  { css: 'var(--chart-3)', token: '--chart-3', fallback: '#8b5cf6' },
  { css: 'var(--chart-4)', token: '--chart-4', fallback: '#d97706' },
  { css: 'var(--chart-5)', token: '--chart-5', fallback: '#dc4c64' },
  { css: 'var(--chart-1)', token: '--chart-1', fallback: '#15966a' },
]

interface ResearchCandlestickChartProps {
  candles: ResearchCandle[]
  markers?: ResearchMarker[]
  customSeries?: ResearchCustomSeries[]
}

export function ResearchCandlestickChart({ candles, markers = [], customSeries = [] }: ResearchCandlestickChartProps) {
  const container = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const { resolvedTheme } = useTheme()
  const { palette } = useThemePreferences()

  useEffect(() => {
    if (!container.current) return
    const styles = window.getComputedStyle(document.documentElement)
    const color = (token: string, fallback: string) => chartColor(styles.getPropertyValue(token), fallback)
    const card = color('--card', resolvedTheme === 'dark' ? '#1f2421' : '#ffffff')
    const mutedForeground = color('--muted-foreground', resolvedTheme === 'dark' ? '#a4ada7' : '#68756c')
    const border = color('--border', resolvedTheme === 'dark' ? '#344038' : '#dfe5df')
    const success = color('--success', '#15966a')
    const destructive = color('--destructive', '#d45461')
    const warning = color('--warning', '#d97706')
    const customHeight = customSeries.length ? 520 : 390
    const instance = createChart(container.current, {
      autoSize: true,
      height: customHeight,
      layout: {
        attributionLogo: false,
        background: { type: ColorType.Solid, color: card },
        textColor: mutedForeground,
        fontFamily: 'Geist Variable, Segoe UI, sans-serif',
      },
      grid: {
        vertLines: { color: border },
        horzLines: { color: border },
      },
      rightPriceScale: { borderColor: border },
      timeScale: { borderColor: border, timeVisible: true, secondsVisible: false },
    })
    const series = instance.addSeries(CandlestickSeries, {
      upColor: success,
      downColor: destructive,
      borderUpColor: success,
      borderDownColor: destructive,
      wickUpColor: success,
      wickDownColor: destructive,
    })
    series.setData(candles.map((item) => ({ ...item, time: item.time as UTCTimestamp })))
    createSeriesMarkers(series, markers.map((item) => ({
      time: item.time as UTCTimestamp,
      position: item.action === 'entry' ? 'belowBar' : 'aboveBar',
      color: item.action === 'entry' ? success : warning,
      shape: item.action === 'entry' ? 'arrowUp' : 'arrowDown',
      text: item.label || (item.action === 'entry' ? 'Entry' : 'Exit'),
    })))
    for (const [index, item] of customSeries.entries()) {
      const paletteColor = CUSTOM_SERIES_COLORS[index % CUSTOM_SERIES_COLORS.length]
      const line = instance.addSeries(LineSeries, {
        color: color(paletteColor.token, paletteColor.fallback),
        lastValueVisible: true,
        lineWidth: 2,
        priceLineVisible: false,
        title: item.name,
      }, 1)
      line.setData(item.points.map((point) => ({
        time: point.time as UTCTimestamp,
        value: point.value,
      })))
    }
    if (customSeries.length) instance.panes()[1]?.setHeight(140)
    instance.timeScale().fitContent()
    chart.current = instance
    return () => { instance.remove(); chart.current = null }
  }, [candles, customSeries, markers, palette, resolvedTheme])

  return (
    <div>
      <div ref={container} className={`${customSeries.length ? 'h-[520px]' : 'h-[390px]'} w-full overflow-hidden rounded-lg`} />
      {customSeries.length ? (
        <div aria-label="自定义研究序列" className="mt-3 flex flex-wrap gap-x-4 gap-y-2 text-xs text-muted-foreground">
          {customSeries.map((item, index) => (
            <span key={item.name} className="inline-flex items-center gap-1.5">
              <span className="size-2 rounded-full" style={{ backgroundColor: CUSTOM_SERIES_COLORS[index % CUSTOM_SERIES_COLORS.length].css }} />
              {item.name}
            </span>
          ))}
        </div>
      ) : null}
      <p className="mt-2 text-right text-[0.65rem] text-muted-foreground">
        Charts by <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer" className="underline underline-offset-2">TradingView</a>
      </p>
    </div>
  )
}

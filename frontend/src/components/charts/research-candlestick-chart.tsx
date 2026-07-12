import { CandlestickSeries, ColorType, createChart, createSeriesMarkers, type IChartApi, type UTCTimestamp } from 'lightweight-charts'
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


export function ResearchCandlestickChart({ candles, markers = [] }: { candles: ResearchCandle[]; markers?: ResearchMarker[] }) {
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
    const instance = createChart(container.current, {
      autoSize: true,
      height: 390,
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
    instance.timeScale().fitContent()
    chart.current = instance
    return () => { instance.remove(); chart.current = null }
  }, [candles, markers, palette, resolvedTheme])

  return (
    <div>
      <div ref={container} className="h-[390px] w-full overflow-hidden rounded-lg" />
      <p className="mt-2 text-right text-[0.65rem] text-muted-foreground">
        Charts by <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer" className="underline underline-offset-2">TradingView</a>
      </p>
    </div>
  )
}

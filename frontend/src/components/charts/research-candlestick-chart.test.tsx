import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ResearchCandlestickChart } from './research-candlestick-chart'

const mocks = vi.hoisted(() => {
  const setData = vi.fn()
  const addSeries = vi.fn(() => ({ setData }))
  const setHeight = vi.fn()
  const fitContent = vi.fn()
  const remove = vi.fn()
  return {
    addSeries,
    createChart: vi.fn(() => ({
      addSeries,
      panes: () => [{}, { setHeight }],
      remove,
      timeScale: () => ({ fitContent }),
    })),
    createSeriesMarkers: vi.fn(),
    fitContent,
    remove,
    setData,
    setHeight,
  }
})

vi.mock('lightweight-charts', () => ({
  CandlestickSeries: 'CandlestickSeries',
  ColorType: { Solid: 'Solid' },
  LineSeries: 'LineSeries',
  createChart: mocks.createChart,
  createSeriesMarkers: mocks.createSeriesMarkers,
}))

vi.mock('next-themes', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }))
vi.mock('@/app/theme-preferences', () => ({
  useThemePreferences: () => ({ palette: 'financial' }),
}))

describe('ResearchCandlestickChart', () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) mock.mockClear()
  })

  it('renders custom report series in one additional pane', () => {
    render(
      <ResearchCandlestickChart
        candles={[{ time: 1_700_000_000, open: 100, high: 102, low: 99, close: 101 }]}
        customSeries={[
          { name: 'signal', points: [{ time: 1_700_000_000, value: 0.75 }] },
          { name: 'threshold', points: [{ time: 1_700_000_000, value: 0.5 }] },
        ]}
      />,
    )

    expect(mocks.addSeries).toHaveBeenCalledTimes(3)
    expect(mocks.addSeries).toHaveBeenNthCalledWith(2, 'LineSeries', expect.objectContaining({ title: 'signal' }), 1)
    expect(mocks.addSeries).toHaveBeenNthCalledWith(3, 'LineSeries', expect.objectContaining({ title: 'threshold' }), 1)
    expect(mocks.setData).toHaveBeenNthCalledWith(2, [{ time: 1_700_000_000, value: 0.75 }])
    expect(mocks.setData).toHaveBeenNthCalledWith(3, [{ time: 1_700_000_000, value: 0.5 }])
    expect(mocks.setHeight).toHaveBeenCalledWith(140)
    expect(screen.getByLabelText('自定义研究序列')).toHaveTextContent('signal')
    expect(screen.getByLabelText('自定义研究序列')).toHaveTextContent('threshold')
  })
})

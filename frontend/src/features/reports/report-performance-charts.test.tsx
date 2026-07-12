import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { formatChartTime, paddedEquityDomain, pnlSemanticColor, ReportPerformanceCharts } from './report-performance-charts'

vi.mock('recharts', () => ({
  Area: () => null,
  AreaChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Bar: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  BarChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  CartesianGrid: () => null,
  Cell: ({ fill }: { fill: string }) => <i data-testid="pnl-cell" data-fill={fill} />,
  Line: () => null,
  LineChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Tooltip: () => null,
  XAxis: () => null,
  YAxis: () => null,
}))

describe('ReportPerformanceCharts', () => {
  it('pads the actual equity range instead of forcing a zero baseline', () => {
    expect(paddedEquityDomain([{ value: 9200 }, { value: 10_000 }])).toEqual([9136, 10_064])
    expect(paddedEquityDomain([{ value: 10_000 }])).toEqual([9900, 10_100])
  })

  it('maps every PnL bar to fixed profit, loss, or muted semantics', () => {
    render(<ReportPerformanceCharts equity={[]} drawdown={[]} pnl={[{ tradeId: 1, pnl: 20 }, { tradeId: 2, pnl: -5 }, { tradeId: 3, pnl: 0 }]} />)
    expect(screen.getAllByTestId('pnl-cell').map((cell) => cell.getAttribute('data-fill'))).toEqual(['var(--success)', 'var(--destructive)', 'var(--muted-foreground)'])
    expect(pnlSemanticColor(Number.NaN)).toBe('var(--muted-foreground)')
  })

  it('formats epoch-second ticks as readable report time', () => {
    expect(formatChartTime(1_700_000_000)).toMatch(/\d{2}.*\d{2}/)
  })
})

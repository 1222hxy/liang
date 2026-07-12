import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { AnalysisRunSummary } from '@/types'
import { ReportsTable } from './reports-table'

function report(overrides: Partial<AnalysisRunSummary> = {}): AnalysisRunSummary {
  return {
    bytes: 2048,
    finalCapital: 11_000,
    id: 'report-alpha',
    initialCapital: 10_000,
    interval: '1h',
    maxDrawdown: 0.08,
    mode: 'backtest',
    modified: Date.parse('2099-01-01T00:00:00Z'),
    name: 'alpha-report',
    parameterLabel: 'Balanced',
    parameterSetId: 'balanced',
    path: 'reports/alpha.json',
    reliabilityScore: 96,
    sharpeRatio: 1.4,
    strategyId: 'alpha',
    strategyName: 'Alpha Strategy',
    symbol: 'BTCUSDT',
    timeRange: { start: '2024-01-02', end: '2024-02-03' },
    totalFees: 4,
    totalReturn: 0.1,
    totalSlippage: 2,
    totalTradingCost: 6,
    tradeCount: 12,
    winRate: 0.6,
    ...overrides,
  }
}

function renderTable(runs: AnalysisRunSummary[], onDelete = vi.fn(), onExport = vi.fn()) {
  render(<MemoryRouter><ReportsTable isLoading={false} onDelete={onDelete} onExport={onExport} runs={runs} /></MemoryRouter>)
  return { onDelete, onExport }
}

describe('ReportsTable', () => {
  it('uses the report time range, and supports sorting and filtering', async () => {
    const user = userEvent.setup()
    renderTable([
      report({ strategyName: 'Beta Strategy', name: 'beta-report', path: 'reports/beta.json', totalReturn: 0.2, timeRange: { start: '2025-01-01', end: '2025-02-01' } }),
      report({ strategyName: 'Alpha Strategy', totalReturn: -0.1 }),
    ])

    expect(screen.getByText('2024-01-02 → 2024-02-03')).toBeInTheDocument()
    expect(screen.queryByText(/2099/)).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '收益' }))
    const table = screen.getByRole('table', { name: '研究报告清单' })
    const bodyRows = within(table).getAllByRole('row').slice(1)
    expect(within(bodyRows[0]).getByRole('link', { name: 'Alpha Strategy' })).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: '收益' })).toHaveAttribute('aria-sort', 'ascending')

    await user.type(screen.getByRole('textbox', { name: '搜索报告' }), 'beta')
    expect(screen.getByText('1 / 2 份报告 · 4.00 KB')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Beta Strategy' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Alpha Strategy' })).not.toBeInTheDocument()
  })

  it('exports both formats and requires confirmation before deletion', async () => {
    const user = userEvent.setup()
    const run = report()
    const { onDelete, onExport } = renderTable([run])

    await user.click(screen.getByRole('button', { name: 'Alpha Strategy 报告操作' }))
    await user.click(await screen.findByText('导出 CSV'))
    expect(onExport).toHaveBeenCalledWith(run, 'csv')

    await user.click(screen.getByRole('button', { name: 'Alpha Strategy 报告操作' }))
    await user.click(await screen.findByText('删除报告'))
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('2024-01-02 → 2024-02-03')
    await user.click(screen.getByRole('button', { name: '取消' }))
    expect(onDelete).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: 'Alpha Strategy 报告操作' }))
    await user.click(await screen.findByText('删除报告'))
    await user.click(screen.getByRole('button', { name: '确认删除' }))
    expect(onDelete).toHaveBeenCalledTimes(1)
    expect(onDelete).toHaveBeenCalledWith(run)
  })
})

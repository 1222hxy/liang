import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/tooltip'
import { ReportDetailPage, reportDetailInternals } from './report-detail-page'

const mocks = vi.hoisted(() => ({
  createValidation: vi.fn(),
  useAnalysisRunQuery: vi.fn(),
  useCreateValidationMutation: vi.fn(),
  useExportAnalysisMutation: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  saveDownload: vi.fn(),
  useAnalysisRunQuery: mocks.useAnalysisRunQuery,
  useCreateValidationMutation: mocks.useCreateValidationMutation,
  useExportAnalysisMutation: mocks.useExportAnalysisMutation,
}))

vi.mock('@/components/charts/research-candlestick-chart', () => ({
  ResearchCandlestickChart: ({ customSeries }: { customSeries: Array<{ name: string }> }) => <div>custom panes: {customSeries.map((item) => item.name).join(', ')}</div>,
}))

vi.mock('recharts', () => {
  const Container = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>
  return { Area: () => null, AreaChart: Container, Bar: Container, BarChart: Container, CartesianGrid: () => null, Cell: () => null, Legend: () => null, Line: () => null, LineChart: Container, ResponsiveContainer: Container, Tooltip: () => null, XAxis: () => null, YAxis: () => null }
})

describe('ReportDetailPage', () => {
  beforeEach(() => {
    mocks.createValidation.mockReset().mockResolvedValue({ backtestId: 'btv_report' })
    mocks.useCreateValidationMutation.mockReturnValue({ isPending: false, mutateAsync: mocks.createValidation })
    mocks.useExportAnalysisMutation.mockReturnValue({ isPending: false, mutateAsync: vi.fn() })
    mocks.useAnalysisRunQuery.mockReturnValue({
      data: {
        configSnapshot: { dataset: { dataSource: 'mock' }, strategy: { strategyId: 'alpha' } },
        costAudit: { totalFees: 2, totalSlippageCost: 1, warnings: ['cost ratio elevated'] },
        engineOrders: [{ engineOrderId: 'engine-1', clientOrderId: 'client-1', side: 'BUY', requestedQuantity: 1, quantity: 1 }],
        generatedAt: '2026-07-12T10:00:00Z',
        reportId: 'report-1',
        riskCapabilityStatus: 'active',
        riskEnforcementStatus: 'enforced',
        riskEvidence: { integritySha256: 'risk-hash' },
        riskEvidenceError: '',
        runtime: { runConfig: { marginMode: 'isolated' }, driver: { kind: 'replay' } },
        series: { custom: { signal: [{ time: 1_700_000_000, value: 0.5 }] }, drawdown: [{ time: 1_700_000_000, value: -0.01 }], equity: [{ time: 1_700_000_000, value: 10_000 }, { time: 1_700_003_600, value: 10_100 }], equityComparison: [{ time: 1_700_000_000, grossEquity: 10_010, netEquity: 10_000 }], exposure: [{ time: 1_700_000_000, value: 0.5 }], leverage: [{ time: 1_700_000_000, value: 2 }], monthlyReturns: [{ month: '2026-07', returnPct: 0.01 }], pnlDistribution: [{ tradeId: 1, pnl: 10 }], price: [{ time: 1_700_000_000, open: 100, high: 102, low: 99, close: 101 }] },
        source: { interval: '1h', symbol: 'BTCUSDT' },
        strategy: { id: 'alpha', name: 'Alpha Strategy' },
        summary: { annualizedReturn: 0.12, finalCapital: 10_100, initialCapital: 10_000, maxDrawdown: 0.01, sharpeRatio: 1.4, totalReturn: 0.01, tradeCount: 1, winRate: 1 },
        trades: [],
        validation: { overfitting: { pbo: 0.2 } },
      },
      error: null,
      isLoading: false,
    })
  })

  it('preserves custom research panes and launches validation through the shared task route', async () => {
    const user = userEvent.setup()
    render(<TooltipProvider><MemoryRouter initialEntries={['/reports/detail?path=report.json']}><Routes><Route path="/reports/detail" element={<ReportDetailPage />} /><Route path="/experiments/:taskId" element={<p>validation task</p>} /></Routes></MemoryRouter></TooltipProvider>)

    await user.click(screen.getByRole('tab', { name: '价格与信号' }))
    expect(await screen.findByText('custom panes: signal')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '稳健性验证' }))
    expect(screen.getByText('稳健性验证证据')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '稳健性验证' }))
    expect(await screen.findByText('validation task')).toBeInTheDocument()
    expect(mocks.createValidation).toHaveBeenCalledWith(expect.objectContaining({ name: 'Alpha Strategy 稳健性验证', configSnapshot: expect.objectContaining({ dataset: { dataSource: 'mock' } }) }))
  })

  it('blocks the unsupported L1-to-bar-validation path', () => {
    expect(reportDetailInternals.l1ValidationReason({ dataSource: 'l1-parquet' }, {})).toContain('暂不支持')
    expect(reportDetailInternals.l1ValidationReason({}, { mode: 'l1-observed-replay' })).toContain('暂不支持')
  })

  it('shows complete summary metrics and execution evidence records', async () => {
    const user = userEvent.setup()
    render(<TooltipProvider><MemoryRouter initialEntries={['/reports/detail?path=report.json']}><Routes><Route path="/reports/detail" element={<ReportDetailPage />} /></Routes></MemoryRouter></TooltipProvider>)
    await user.click(screen.getByRole('tab', { name: '完整概览' }))
    expect(screen.getByText('年化收益')).toBeInTheDocument()
    expect(screen.getByText('Sharpe')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '成交与执行' }))
    await user.click(screen.getByRole('tab', { name: /引擎订单/ }))
    expect(screen.getByText('engine-1')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: '完整成本审计' })).toBeInTheDocument()
  })

  it('opens the experiment wizard with the report snapshot in route state', async () => {
    const user = userEvent.setup()
    function CloneTarget() {
      const location = useLocation()
      const state = location.state as { configSnapshot?: { dataset?: { dataSource?: string } } } | null
      return <p>clone target: {state?.configSnapshot?.dataset?.dataSource}</p>
    }
    render(<TooltipProvider><MemoryRouter initialEntries={['/reports/detail?path=report.json']}><Routes><Route path="/reports/detail" element={<ReportDetailPage />} /><Route path="/experiments/new" element={<CloneTarget />} /></Routes></MemoryRouter></TooltipProvider>)

    await user.click(screen.getByRole('button', { name: '以此配置重跑' }))

    expect(await screen.findByText('clone target: mock')).toBeInTheDocument()
  })

  it('shows unified runtime and canonical risk evidence', async () => {
    const user = userEvent.setup()
    render(<TooltipProvider><MemoryRouter initialEntries={['/reports/detail?path=report.json']}><Routes><Route path="/reports/detail" element={<ReportDetailPage />} /></Routes></MemoryRouter></TooltipProvider>)
    await user.click(screen.getByRole('tab', { name: '复现与原始' }))
    await user.click(screen.getByRole('tab', { name: '运行契约' }))
    expect(screen.getByRole('region', { name: '统一运行契约' })).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '风险证据' }))
    expect(screen.getByRole('region', { name: '规范风险证据' })).toBeInTheDocument()
  })
})

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { rawRiskReportFixture } from '@/test/risk-fixture'
import { RiskReportDetailPage } from './risk-report-detail-page'

vi.mock('@/lib/api', () => ({
  useRiskReportQuery: () => ({ data: rawRiskReportFixture, error: null, isLoading: false }),
}))

vi.mock('recharts', () => {
  const Container = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>
  return { Bar: Container, BarChart: Container, CartesianGrid: () => null, Cell: () => null, Legend: () => null, ResponsiveContainer: Container, Tooltip: () => null, XAxis: () => null, YAxis: () => null }
})

describe('RiskReportDetailPage', () => {
  it('exposes summary, decision rules, ledger records, and the complete raw report', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/risk/reports/detail?path=fixture.json']}><Routes><Route path="/risk/reports/detail" element={<RiskReportDetailPage />} /></Routes></MemoryRouter>)
    expect(screen.getByRole('heading', { name: '风险证据报告' })).toBeInTheDocument()
    expect(screen.getByText('完整风险摘要')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '决定与规则' }))
    expect(screen.getByText('decision-clip')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '预占与账本' }))
    expect(screen.getByText('reservation-clip')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '完整原始报告' }))
    expect(screen.getByRole('region', { name: '完整风险报告' })).toBeInTheDocument()
  })
})

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { riskWorkspaceFixture } from '@/test/risk-fixture'
import { RiskWorkspacePage } from './risk-workspace-page'

const mocks = vi.hoisted(() => ({ useRiskReportsQuery: vi.fn(), useRiskWorkspaceQuery: vi.fn() }))
vi.mock('@/lib/api', () => mocks)

describe('RiskWorkspacePage', () => {
  beforeEach(() => {
    mocks.useRiskReportsQuery.mockReturnValue({ data: { schemaVersion: 1, reports: [] }, error: null, isFetching: false, refetch: vi.fn() })
    mocks.useRiskWorkspaceQuery.mockReturnValue({
      data: riskWorkspaceFixture,
      error: null,
      isFetching: false,
      isLoading: false,
      refetch: vi.fn(),
    })
  })

  it('renders server decisions, modes, and separate dynamic/disaster states', () => {
    render(<MemoryRouter><RiskWorkspacePage /></MemoryRouter>)

    expect(screen.getByText('独立验证阶段')).toBeInTheDocument()
    expect(screen.getAllByText('去杠杆').length).toBeGreaterThan(0)
    expect(screen.getAllByText('清除').length).toBeGreaterThan(0)
    expect(screen.getByText('仅硬门槛')).toBeInTheDocument()
    expect(screen.getAllByText('未保护').length).toBeGreaterThan(0)
    expect(screen.getAllByText('10 → 6')).toHaveLength(2)
    expect(screen.getAllByText('未保护预算').length).toBeGreaterThan(0)
  })

  it('renders a stable empty state when no report exists', () => {
    mocks.useRiskWorkspaceQuery.mockReturnValue({
      data: { schemaVersion: 1, activationStatus: 'staged', available: false, report: null },
      error: null,
      isFetching: false,
      isLoading: false,
      refetch: vi.fn(),
    })
    render(<MemoryRouter><RiskWorkspacePage /></MemoryRouter>)
    expect(screen.getByText('暂无风险证据')).toBeInTheDocument()
  })
})

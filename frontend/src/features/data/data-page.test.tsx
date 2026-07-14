import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DataPage } from './data-page'

const mocks = vi.hoisted(() => ({
  useBacktestStatusQuery: vi.fn(),
  useBarWarehouseSyncMutation: vi.fn(),
  useDatasetsQuery: vi.fn(),
  useL1CollectorQuery: vi.fn(),
  usePrepareDataMutation: vi.fn(),
  useUpdateL1WatchlistMutation: vi.fn(),
  useUploadCsvMutation: vi.fn(),
  useValidateL1DatasetMutation: vi.fn(),
  watchBacktestEvents: vi.fn(),
}))

vi.mock('@/lib/api', () => mocks)

const inventory = { binanceKlines: [], csvKlines: [], hftDatasets: [], l1Datasets: [], rawFeeds: [], warehouseBars: [] }

describe('DataPage', () => {
  beforeEach(() => {
    mocks.useDatasetsQuery.mockReturnValue({ data: { datasets: [], inventory }, error: new Error('inventory unavailable'), isFetching: false, isLoading: false, refetch: vi.fn() })
    mocks.useBacktestStatusQuery.mockReturnValue({ data: undefined })
    mocks.useBarWarehouseSyncMutation.mockReturnValue({ isPending: false, mutateAsync: vi.fn() })
    mocks.useL1CollectorQuery.mockReturnValue({ data: { status: 'stopped', watchlist: [] }, error: null, isError: false })
    mocks.useUploadCsvMutation.mockReturnValue({ data: undefined, isPending: false, mutateAsync: vi.fn() })
    mocks.usePrepareDataMutation.mockReturnValue({ isPending: false, mutateAsync: vi.fn() })
    mocks.useValidateL1DatasetMutation.mockReturnValue({ data: undefined, isPending: false, mutate: vi.fn() })
    mocks.useUpdateL1WatchlistMutation.mockReturnValue({ isPending: false, mutateAsync: vi.fn() })
  })

  it('keeps the inventory error visible alongside the compact empty table', () => {
    render(<DataPage />)

    expect(screen.getByText('无法读取数据清单')).toBeInTheDocument()
    expect(screen.getByText('inventory unavailable')).toBeInTheDocument()
    expect(screen.getByText('没有符合当前筛选条件的数据集。')).toBeInTheDocument()
  })
})

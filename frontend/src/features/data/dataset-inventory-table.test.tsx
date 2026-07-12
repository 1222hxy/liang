import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import type { DatasetInventory, DatasetItem } from '@/types'
import { DatasetInventoryTable, rowsFromDatasetInventory } from './dataset-inventory-table'

function dataset(name: string, overrides: Partial<DatasetItem> = {}): DatasetItem {
  return {
    bytes: 1024,
    interval: '1h',
    modified: 1_700_000_000,
    name,
    path: `research/data/${name}`,
    qualityScore: 95,
    rows: 10,
    status: 'Ready',
    symbol: 'BTCUSDT',
    ...overrides,
  }
}

function inventory(overrides: Partial<DatasetInventory> = {}): DatasetInventory {
  return {
    binanceKlines: [],
    csvKlines: [],
    hftDatasets: [],
    l1Datasets: [],
    rawFeeds: [],
    warehouseBars: [],
    ...overrides,
  }
}

describe('DatasetInventoryTable', () => {
  it('uses every inventory category and scales beyond one hundred rows', () => {
    const manyRows = Array.from({ length: 101 }, (_, index) => dataset(`daily-${index}.zip`))
    const rows = rowsFromDatasetInventory(inventory({
      binanceKlines: manyRows,
      csvKlines: [dataset('custom.csv')],
      l1Datasets: [dataset('book.parquet', { interval: 'tick' })],
      rawFeeds: [dataset('raw.jsonl')],
      warehouseBars: [dataset('BTCUSDT · spot', { source: '1m Parquet warehouse' })],
    }))

    expect(rows).toHaveLength(105)
    expect(new Set(rows.map((row) => row.category))).toEqual(new Set(['warehouseBars', 'binanceKlines', 'csvKlines', 'l1Datasets', 'rawFeeds']))
  })

  it('sorts, filters, and opens long-path details without card expansion', async () => {
    const user = userEvent.setup()
    const longPath = `research/${'nested/'.repeat(12)}alpha.csv`
    const rows = rowsFromDatasetInventory(inventory({
      csvKlines: [
        dataset('zeta.csv', { modified: 1_700_000_100, rows: 20 }),
        dataset('alpha.csv', { modified: 1_700_000_000, path: longPath, rows: 200 }),
      ],
      l1Datasets: [dataset('book.parquet', { interval: 'tick', modified: 1_700_000_200 })],
    }))
    render(<MemoryRouter><DatasetInventoryTable isLoading={false} rows={rows} /></MemoryRouter>)

    expect(screen.getAllByRole('link', { name: '建实验' })[0]).toHaveAttribute('href', expect.stringContaining('/experiments/new?datasetPath='))

    await user.click(screen.getByRole('button', { name: '名称 / 路径' }))
    const table = screen.getByRole('table', { name: '数据集清单' })
    const bodyRows = within(table).getAllByRole('row').slice(1)
    expect(within(bodyRows[0]).getByText('alpha.csv')).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: '名称 / 路径' })).toHaveAttribute('aria-sort', 'ascending')

    await user.click(screen.getByRole('button', { name: '查看 alpha.csv 详情' }))
    expect(await screen.findByRole('dialog')).toHaveTextContent(longPath)
    await user.keyboard('{Escape}')

    await user.type(screen.getByRole('textbox', { name: '搜索数据集' }), 'book')
    expect(screen.getByText('1 / 3 个文件 · 单击表头可排序')).toBeInTheDocument()
    expect(screen.getByText('book.parquet')).toBeInTheDocument()
    expect(screen.queryByText('alpha.csv')).not.toBeInTheDocument()
  })

  it('renders compact loading and empty states', () => {
    const { rerender } = render(<MemoryRouter><DatasetInventoryTable isLoading rows={[]} /></MemoryRouter>)
    expect(screen.getByLabelText('正在加载数据清单')).toBeInTheDocument()

    rerender(<MemoryRouter><DatasetInventoryTable isLoading={false} rows={[]} /></MemoryRouter>)
    expect(screen.getByText('没有符合当前筛选条件的数据集。')).toBeInTheDocument()
  })
})

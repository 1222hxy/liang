import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { UploadCsvResponse } from '@/types'
import { CsvImportResult } from './csv-import-result'

describe('CsvImportResult', () => {
  it('renders the server-provided field mapping and preview rows', () => {
    const result: UploadCsvResponse = {
      dataset: { name: 'custom-btc.csv', path: 'data/csv/klines/BTCUSDT/1h/custom-btc.csv' },
      fieldMapping: { timestamp: 'open_time', open: 'open', close: 'close' },
      inventory: { binanceKlines: [], csvKlines: [], hftDatasets: [], l1Datasets: [], rawFeeds: [], warehouseBars: [] },
      preview: [
        { open_time: '2026-07-01T00:00:00Z', open: 100, close: 105 },
        { open_time: '2026-07-01T01:00:00Z', open: 105, close: 108 },
      ],
      rowCount: 2,
    }

    render(<CsvImportResult result={result} />)

    expect(screen.getByText('custom-btc.csv · 已识别 2 行')).toBeInTheDocument()
    const mapping = screen.getByText('timestamp').parentElement
    expect(mapping).toHaveTextContent('open_time→timestamp')
    const preview = screen.getByRole('table', { name: 'CSV 数据预览' })
    expect(within(preview).getAllByRole('row')).toHaveLength(3)
    expect(within(preview).getByText('108')).toBeInTheDocument()
  })
})

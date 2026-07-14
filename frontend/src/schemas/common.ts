import { z } from 'zod'

export const timeRangeSchema = z
  .object({
    end: z.union([z.string(), z.number()]),
    start: z.union([z.string(), z.number()]),
  })
  .catchall(z.unknown())

export const datasetItemSchema = z
  .object({
    bars: z.number().optional(),
    bytes: z.number().optional(),
    completeness: z.number().optional(),
    datasetVersion: z.string().optional(),
    duplicateBars: z.number().optional(),
    endNs: z.number().nullable().optional(),
    error: z.string().nullable().optional(),
    exchange: z.string().optional(),
    firstTime: z.union([z.string(), z.number()]).nullable().optional(),
    gapCount: z.number().optional(),
    interval: z.string().optional(),
    kind: z.string().optional(),
    lastTime: z.union([z.string(), z.number()]).nullable().optional(),
    marketType: z.string().optional(),
    missingBars: z.number().optional(),
    modified: z.number().optional(),
    name: z.string(),
    ohlcAnomalies: z.number().optional(),
    path: z.string(),
    priceAnomalies: z.number().optional(),
    qualityScore: z.number().optional(),
    rows: z.number().optional(),
    source: z.string().optional(),
    startNs: z.number().nullable().optional(),
    status: z.string().optional(),
    symbol: z.string().optional(),
    volumeAnomalies: z.number().optional(),
  })
  .catchall(z.unknown())

export const datasetInventorySchema = z
  .object({
    binanceKlines: z.array(datasetItemSchema),
    csvKlines: z.array(datasetItemSchema),
    hftDatasets: z.array(datasetItemSchema),
    l1Datasets: z.array(datasetItemSchema),
    rawFeeds: z.array(datasetItemSchema),
    warehouseBars: z.array(datasetItemSchema).default([]),
  })
  .catchall(z.unknown())

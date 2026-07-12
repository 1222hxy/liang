import { z } from 'zod'

import { datasetItemSchema } from './common'

export const l1DatasetsResponseSchema = z
  .object({ datasets: z.array(datasetItemSchema) })
  .catchall(z.unknown())

export const l1DatasetValidationSchema = z
  .object({
    errors: z.array(z.string()),
    files: z.number(),
    gaps: z.array(z.record(z.string(), z.unknown())),
    rows: z.number(),
    schemaVersion: z.string(),
    status: z.string(),
    symbol: z.string(),
  })
  .catchall(z.unknown())

export const l1CollectorStatusSchema = z
  .object({
    lastError: z.string(),
    lastEventNs: z.number(),
    outputRoot: z.string(),
    receiveSequence: z.number(),
    reconnects: z.number(),
    segmentId: z.string(),
    sessionId: z.string(),
    status: z.string(),
    watchlist: z.array(z.string()),
    writerError: z.string(),
    writerQueueDepth: z.number(),
  })
  .catchall(z.unknown())

export const l1WatchlistResponseSchema = z
  .object({ symbols: z.array(z.string()) })
  .catchall(z.unknown())

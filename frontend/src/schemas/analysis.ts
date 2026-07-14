import { z } from 'zod'

import { datasetInventorySchema, datasetItemSchema, timeRangeSchema } from './common'

export const analysisRunSummarySchema = z
  .object({
    bytes: z.number(),
    createdAt: z.union([z.string(), z.number()]).nullable().optional(),
    finalCapital: z.number(),
    id: z.string(),
    initialCapital: z.number(),
    interval: z.string(),
    maxDrawdown: z.number(),
    mode: z.string(),
    modified: z.number(),
    name: z.string(),
    parameterLabel: z.string(),
    parameterSetId: z.string(),
    path: z.string(),
    reliabilityScore: z.number().nullable().optional(),
    sharpeRatio: z.number().nullable().optional(),
    strategyId: z.string(),
    strategyName: z.string(),
    symbol: z.string(),
    timeRange: timeRangeSchema,
    totalFees: z.number(),
    totalReturn: z.number(),
    totalSlippage: z.number(),
    totalTradingCost: z.number(),
    tradeCount: z.number(),
    winRate: z.number().nullable().optional(),
  })
  .catchall(z.unknown())

export const analysisRunsResponseSchema = z
  .object({ runs: z.array(analysisRunSummarySchema) })
  .catchall(z.unknown())

export const analysisCustomSeriesPointSchema = z
  .object({
    time: z.number(),
    value: z.number(),
  })
  .catchall(z.unknown())

export const analysisCustomSeriesSchema = z.record(
  z.string(),
  z.array(analysisCustomSeriesPointSchema),
)

const analysisRecordSchema = z.record(z.string(), z.unknown())
const analysisRecordArraySchema = z.array(analysisRecordSchema)
const analysisNamedRecordSeriesSchema = z.record(z.string(), analysisRecordArraySchema)

const runtimeReportSchema = z.object({
  approximations: z.array(z.string()),
  bundleSha256: z.string(),
  driver: analysisRecordSchema,
  environmentFingerprint: analysisRecordSchema.nullable(),
  runConfig: analysisRecordSchema.nullable(),
}).catchall(z.unknown())

export const analysisSeriesSchema = z
  .object({
    custom: analysisCustomSeriesSchema.optional(),
    drawdown: analysisRecordArraySchema.optional(),
    equity: analysisRecordArraySchema.optional(),
    equityComparison: analysisRecordArraySchema.optional(),
    exposure: analysisRecordArraySchema.optional(),
    funding: analysisRecordArraySchema.optional(),
    indicators: z.union([analysisRecordArraySchema, analysisNamedRecordSeriesSchema]).optional(),
    leverage: analysisRecordArraySchema.optional(),
    liquidations: analysisRecordArraySchema.optional(),
    markers: analysisRecordArraySchema.optional(),
    monthlyReturns: analysisRecordArraySchema.optional(),
    pnlDistribution: analysisRecordArraySchema.optional(),
    price: analysisRecordArraySchema.optional(),
  })
  .catchall(z.unknown())

export const analysisReportSchema = z
  .object({
    configSnapshot: z.record(z.string(), z.unknown()).optional().default({}),
    createdAt: z.union([z.string(), z.number()]).optional(),
    generatedAt: z.union([z.string(), z.number()]).optional(),
    reportId: z.string(),
    riskCapabilityStatus: z.string().optional(),
    riskEnforcementStatus: z.enum(['enforced', 'unavailable', 'invalid']).optional(),
    riskEvidence: analysisRecordSchema.nullable().optional(),
    riskEvidenceError: z.string().optional(),
    runtime: runtimeReportSchema.optional(),
    source: z.record(z.string(), z.unknown()),
    strategy: z.record(z.string(), z.unknown()),
    summary: z
      .object({
        finalCapital: z.number(),
        initialCapital: z.number(),
        maxDrawdown: z.number(),
        totalReturn: z.number(),
        tradeCount: z.number(),
      })
      .catchall(z.unknown()),
    series: analysisSeriesSchema.optional().default({}),
    costAudit: analysisRecordSchema.optional(),
    engineOrders: analysisRecordArraySchema.optional().default([]),
    events: analysisRecordArraySchema.optional().default([]),
    logs: analysisRecordArraySchema.optional().default([]),
    meta: analysisRecordSchema.optional(),
    orderFills: analysisRecordArraySchema.optional().default([]),
    orderLifecycle: analysisRecordArraySchema.optional().default([]),
    orders: analysisRecordArraySchema.optional().default([]),
    positions: analysisRecordArraySchema.optional().default([]),
    trades: analysisRecordArraySchema.optional().default([]),
  })
  .catchall(z.unknown())

export const datasetsResponseSchema = z
  .object({
    datasets: z.array(datasetItemSchema),
    inventory: datasetInventorySchema,
  })
  .catchall(z.unknown())

export const generateAnalysisSampleResponseSchema = z
  .object({
    created: z.array(analysisRunSummarySchema),
    fallbackReason: z.string().nullable(),
    interval: z.string(),
    mode: z.string(),
    symbol: z.string(),
    timeRange: timeRangeSchema,
  })
  .catchall(z.unknown())

export const uploadCsvResponseSchema = z
  .object({
    dataset: datasetItemSchema,
    fieldMapping: z.record(z.string(), z.string()),
    inventory: datasetInventorySchema,
    preview: z.array(z.record(z.string(), z.unknown())),
    rowCount: z.number(),
  })
  .catchall(z.unknown())

export const preparedDataFileSchema = z
  .object({
    bars: z.number(),
    bytes: z.number(),
    date: z.string(),
    modified: z.number(),
    name: z.string(),
    path: z.string(),
  })
  .catchall(z.unknown())

export const prepareDataResponseSchema = z
  .object({
    barCount: z.number(),
    fileCount: z.number(),
    files: z.array(preparedDataFileSchema),
    interval: z.string(),
    inventory: datasetInventorySchema,
    mode: z.string(),
    symbol: z.string(),
    timeRange: timeRangeSchema,
  })
  .catchall(z.unknown())

export const deleteAnalysisRunResponseSchema = z
  .object({
    deleted: z.boolean(),
    name: z.string(),
    path: z.string(),
  })
  .catchall(z.unknown())

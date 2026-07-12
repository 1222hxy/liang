import { z } from 'zod'

export const strategySchema = z
  .object({
    description: z.string(),
    id: z.string(),
    interface: z.string(),
    market: z.string(),
    name: z.string(),
    parameterLabel: z.string(),
    parameterSetId: z.string(),
  })
  .catchall(z.unknown())

export const strategiesResponseSchema = z
  .object({ strategies: z.array(strategySchema) })
  .catchall(z.unknown())

export const localStrategySchema = z
  .object({
    declaredUniverse: z.array(z.string()),
    docstring: z.string(),
    id: z.string(),
    modifiedAt: z.string().nullable(),
    name: z.string(),
    path: z.string(),
    sizeBytes: z.number(),
    sourceSha256: z.string(),
    strategyConfig: z.record(
      z.string(),
      z.union([z.string(), z.number(), z.boolean(), z.null()]),
    ).default({}),
    syntaxError: z
      .object({
        column: z.number().nullable(),
        line: z.number().nullable(),
        message: z.string(),
      })
      .nullable(),
    syntaxOk: z.boolean(),
  })
  .catchall(z.unknown())

export const localStrategiesResponseSchema = z
  .object({ strategies: z.array(localStrategySchema) })
  .catchall(z.unknown())

export const playgroundDefaultsSchema = z.object({
  cost: z.record(z.string(), z.number()),
  execution: z.record(z.string(), z.unknown()),
  futures: z.record(z.string(), z.unknown()).nullable(),
  intervals: z.array(z.enum(['1m', '5m', '15m', '1h', '4h', '1d'])),
  market: z.enum(['spot', 'futures']),
  profile: z.string(),
  risk: z.record(z.string(), z.number()),
}).catchall(z.unknown())

export const strategyRunsResponseSchema = z.object({
  runs: z.array(z.object({
    createdAt: z.string(),
    draft: z.boolean(),
    initialCapital: z.number(),
    interval: z.string(),
    marketType: z.string(),
    range: z.object({ start: z.string(), end: z.string() }),
    runId: z.string(),
    runKind: z.string(),
    scenarioKey: z.string(),
    sourcePath: z.string(),
    sourceSha256: z.string(),
    status: z.string(),
    symbol: z.string(),
    taskId: z.string(),
    updatedAt: z.string(),
  }).catchall(z.unknown())),
}).catchall(z.unknown())

export const backtestTaskCreatedSchema = z
  .object({
    backtestId: z.string(),
    configSnapshotId: z.string(),
    progress: z.number(),
    reportPath: z.string(),
    status: z.string(),
  })
  .catchall(z.unknown())

export const backtestTaskSummarySchema = z
  .object({
    backtestId: z.string(),
    createdAt: z.number(),
    message: z.string(),
    progress: z.number(),
    reportPath: z.string(),
    status: z.string(),
  })
  .catchall(z.unknown())

export const backtestsResponseSchema = z
  .object({ items: z.array(backtestTaskSummarySchema) })
  .catchall(z.unknown())

export const backtestTaskStatusSchema = z
  .object({
    backtestId: z.string(),
    message: z.string(),
    processedBars: z.number(),
    progress: z.number(),
    reportPath: z.string(),
    status: z.string(),
    totalBars: z.number(),
  })
  .catchall(z.unknown())

export const backtestCancelResponseSchema = z
  .object({
    backtestId: z.string(),
    status: z.string(),
  })
  .catchall(z.unknown())

export const backtestDeleteResponseSchema = z
  .object({
    backtestId: z.string(),
    deleted: z.boolean(),
  })
  .catchall(z.unknown())

export const backtestEventSchema = z
  .object({
    backtestId: z.string(),
    timestamp: z.string(),
    type: z.string(),
  })
  .catchall(z.unknown())

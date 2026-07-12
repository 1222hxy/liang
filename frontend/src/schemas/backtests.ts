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

const parameterText = {
  description: z.string().optional(),
  title: z.string().min(1),
}

const bundleParameterSpecSchema = z.discriminatedUnion('type', [
  z.object({
    ...parameterText,
    default: z.number().int(),
    maximum: z.number().int().optional(),
    minimum: z.number().int().optional(),
    step: z.number().int().positive().optional(),
    type: z.literal('integer'),
  }).strict(),
  z.object({
    ...parameterText,
    default: z.number().finite(),
    maximum: z.number().finite().optional(),
    minimum: z.number().finite().optional(),
    step: z.number().positive().finite().optional(),
    type: z.literal('number'),
  }).strict(),
  z.object({
    ...parameterText,
    default: z.boolean(),
    type: z.literal('boolean'),
  }).strict(),
  z.object({
    ...parameterText,
    default: z.string(),
    maxLength: z.number().int().nonnegative().optional(),
    minLength: z.number().int().nonnegative().optional(),
    type: z.literal('string'),
  }).strict(),
  z.object({
    ...parameterText,
    choices: z.array(z.string()).min(1),
    default: z.string(),
    type: z.literal('enum'),
  }).strict(),
])

const bundleManifestSchema = z.object({
  description: z.string(),
  id: z.string(),
  interface: z.literal('ctx-v1'),
  market: z.object({ default: z.enum(['spot', 'futures']), supported: z.array(z.enum(['spot', 'futures'])).min(1) }).strict(),
  name: z.string(),
  parameters: z.record(z.string(), bundleParameterSpecSchema),
  risk: z.object({
    clipPolicy: z.enum(['auto', 'all_or_none']),
    enforcementStatus: z.enum(['declared-only', 'enforced']),
    mode: z.enum(['dynamic', 'guardrail_only']),
  }).strict(),
  schema: z.literal('liang.strategy-bundle'),
  schemaVersion: z.literal(1),
  timeframes: z.object({ default: z.string(), supported: z.array(z.string()).min(1) }).strict(),
  universe: z.object({ configurable: z.boolean(), default: z.array(z.string()).min(1), maxSize: z.number().int().positive(), minSize: z.number().int().positive() }).strict(),
}).strict()

export const localStrategySchema = z
  .object({
    bundlePath: z.string().optional(),
    bundleSha256: z.string().optional(),
    declaredUniverse: z.array(z.string()),
    docstring: z.string(),
    id: z.string(),
    interface: z.string().optional(),
    manifest: bundleManifestSchema.nullable().optional(),
    modifiedAt: z.string().nullable(),
    name: z.string(),
    path: z.string(),
    sizeBytes: z.number(),
    sourceSha256: z.string(),
    sourceKind: z.enum(['bundle', 'legacy-file']).optional(),
    strategyId: z.string().optional(),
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
    ready: z.boolean().optional(),
    diagnostics: z.array(z.record(z.string(), z.unknown())).optional(),
  })
  .catchall(z.unknown())

export const localStrategiesResponseSchema = z
  .object({ schemaVersion: z.literal(2), strategies: z.array(localStrategySchema) })
  .strict()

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
    strategyId: z.string().optional(),
    bundlePath: z.string().optional(),
    bundleSha256: z.string().optional(),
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

import { z } from 'zod'

const nullableNumber = z.number().nullable()
const numberRecord = z.record(z.string(), nullableNumber)
const paramsRecord = z.record(z.string(), z.unknown())

export const validationFoldSchema = z.object({
  foldIndex: z.number(),
  is: numberRecord.optional().default({}),
  isRange: z.tuple([z.number(), z.number()]).optional(),
  oos: numberRecord.optional().default({}),
  oosRange: z.tuple([z.number(), z.number()]).optional(),
  params: paramsRecord.optional().default({}),
}).catchall(z.unknown())

export const validationWalkForwardSchema = z.object({
  folds: z.array(validationFoldSchema).optional().default([]),
  isMetric: z.string().optional(),
  oosConsistency: nullableNumber.optional(),
  oosDecay: nullableNumber.optional(),
  window: z.string().optional(),
}).catchall(z.unknown())

export const validationGridCellSchema = z.object({
  coords: z.array(z.number()).optional().default([]),
  params: paramsRecord.optional().default({}),
  value: nullableNumber,
}).catchall(z.unknown())

export const validationParamSensitivitySchema = z.object({
  axes: z.array(z.string()).optional().default([]),
  grid: z.array(validationGridCellSchema).optional().default([]),
  metric: z.string().optional(),
  plateauScore: nullableNumber.optional(),
  shape: z.array(z.number()).optional().default([]),
}).catchall(z.unknown())

export const validationCostCurveSchema = z.object({
  axis: z.string(),
  cells: z.array(numberRecord).optional().default([]),
  maxDrawdown: z.array(z.number()).optional().default([]),
  sharpe: z.array(z.number()).optional().default([]),
  totalReturn: z.array(z.number()).optional().default([]),
  x: z.array(z.number()).optional().default([]),
}).catchall(z.unknown())

export const validationCostSensitivitySchema = z.object({
  curves: z.array(validationCostCurveSchema).optional().default([]),
}).catchall(z.unknown())

export const validationHistogramSchema = z.object({
  bins: z.array(z.number()),
  counts: z.array(z.number()),
}).catchall(z.unknown())

export const validationQuantilesSchema = z.object({
  p05: nullableNumber.optional(),
  p50: nullableNumber.optional(),
  p95: nullableNumber.optional(),
}).catchall(z.unknown())

export const validationMonteCarloMethodSchema = z.object({
  histograms: z.record(z.string(), validationHistogramSchema).optional().default({}),
}).catchall(z.unknown())

export const validationMonteCarloSchema = z.object({
  iterations: z.number().optional(),
  methods: z.record(z.string(), validationMonteCarloMethodSchema).optional().default({}),
  seed: z.number().optional(),
}).catchall(z.unknown())

export const validationOverfittingSchema = z.object({
  deflatedSharpe: nullableNumber.optional(),
  minTRL: nullableNumber.optional(),
  pbo: nullableNumber.optional(),
  selectedParams: paramsRecord.optional().default({}),
  trials: z.number().optional(),
}).catchall(z.unknown())

export const validationConfigSchema = z.object({
  embargoBars: z.number().optional(),
  folds: z.number().optional(),
  monteCarloIterations: z.number().optional(),
  monteCarloSeed: z.number().optional(),
  paramAxes: z.record(z.string(), z.array(z.unknown())).optional(),
  pboBlocks: z.number().optional(),
  purgeBars: z.number().optional(),
  window: z.string().optional(),
}).catchall(z.unknown())

export const validationSchema = z.object({
  config: validationConfigSchema.optional().default({}),
  costSensitivity: validationCostSensitivitySchema.optional(),
  method: z.string().optional(),
  monteCarlo: validationMonteCarloSchema.optional(),
  overfitting: validationOverfittingSchema.optional(),
  paramSensitivity: validationParamSensitivitySchema.optional(),
  trials: z.number().optional(),
  walkForward: validationWalkForwardSchema.optional(),
}).catchall(z.unknown())

export type ValidationEvidence = z.infer<typeof validationSchema>
export type ValidationCostCurve = z.infer<typeof validationCostCurveSchema>
export type ValidationFold = z.infer<typeof validationFoldSchema>
export type ValidationMonteCarloMethod = z.infer<typeof validationMonteCarloMethodSchema>
export type ValidationParamSensitivity = z.infer<typeof validationParamSensitivitySchema>

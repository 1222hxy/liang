import { z } from 'zod'

const decimalTextSchema = z.string().regex(/^-?(?:0|[1-9]\d*)(?:\.\d+)?$/)

export const riskBudgetSchema = z.object({
  scope: z.enum(['ACCOUNT', 'STRATEGY', 'SYMBOL', 'ORDER']),
  accountId: z.string(),
  strategyId: z.string().nullable(),
  symbol: z.string().nullable(),
  orderId: z.string().nullable(),
  positionRiskAmount: decimalTextSchema,
  reservedRiskAmount: decimalTextSchema,
  unprotectedRiskAmount: decimalTextSchema,
  grossNotionalAmount: decimalTextSchema,
  usedRiskAmount: decimalTextSchema,
  remainingRiskAmount: decimalTextSchema.nullable(),
  dynamicRiskLimitAmount: decimalTextSchema.nullable(),
  hardNotionalLimitAmount: decimalTextSchema.nullable(),
  dataVersion: z.string(),
  updatedAtMs: z.number().int().nonnegative(),
}).catchall(z.unknown())

export const riskDecisionViewSchema = z.object({
  sequence: z.number().int().positive(),
  decisionId: z.string(),
  intentId: z.string(),
  strategyId: z.string(),
  symbol: z.string(),
  outcome: z.enum(['PASS', 'CLIP', 'REJECT']),
  exposurePath: z.enum(['PROTECTED', 'UNPROTECTED', 'REDUCING']),
  riskMode: z.enum(['dynamic', 'guardrail_only']),
  clipPolicy: z.enum(['auto', 'all_or_none']),
  requestedQuantity: decimalTextSchema,
  approvedQuantity: decimalTextSchema,
  requestedRiskAmount: decimalTextSchema,
  approvedRiskAmount: decimalTextSchema,
  reservedRiskAmount: decimalTextSchema,
  reasonCodes: z.array(z.string()),
  decisiveRuleId: z.string().nullable(),
  auditReason: z.string(),
  protectionPlanId: z.string().nullable(),
  reservationId: z.string().nullable(),
  snapshotId: z.string(),
  decidedAtMs: z.number().int().nonnegative(),
}).catchall(z.unknown())

export const riskStateEventSchema = z.object({
  sequence: z.number().int().positive(),
  snapshotId: z.string(),
  previousDynamicLevel: z.enum(['NORMAL', 'CAUTION', 'DELEVERAGE', 'LOCKED']).nullable(),
  dynamicLevel: z.enum(['NORMAL', 'CAUTION', 'DELEVERAGE', 'LOCKED']),
  previousDisasterState: z.enum(['CLEAR', 'HALTED']).nullable(),
  disasterState: z.enum(['CLEAR', 'HALTED']),
  dynamicMultiplier: decimalTextSchema,
  reasonCodes: z.array(z.string()),
  occurredAtMs: z.number().int().nonnegative(),
}).catchall(z.unknown())

const contributionSchema = z.object({
  key: z.string(),
  decisions: z.number().int().nonnegative(),
  requestedRiskAmount: decimalTextSchema,
  approvedRiskAmount: decimalTextSchema,
  reservedRiskAmount: decimalTextSchema,
}).catchall(z.unknown())

export const riskSummarySchema = z.object({
  totalDecisions: z.number().int().nonnegative(),
  passCount: z.number().int().nonnegative(),
  clipCount: z.number().int().nonnegative(),
  rejectCount: z.number().int().nonnegative(),
  decisionClipRatio: decimalTextSchema,
  approvalReductionRatio: decimalTextSchema,
  requestedQuantity: decimalTextSchema,
  approvedQuantity: decimalTextSchema,
  requestedRiskAmount: decimalTextSchema,
  approvedRiskAmount: decimalTextSchema,
  reservedRiskAmount: decimalTextSchema,
  peakReservedRiskAmount: decimalTextSchema,
  peakUnprotectedRiskAmount: decimalTextSchema,
  currentOpenRiskAmount: decimalTextSchema,
  currentRemainingRiskAmount: decimalTextSchema.nullable(),
  activeReservations: z.number().int().nonnegative(),
  unknownReservations: z.number().int().nonnegative(),
  protectedDecisions: z.number().int().nonnegative(),
  unprotectedDecisions: z.number().int().nonnegative(),
  invalidProtectionFallbacks: z.number().int().nonnegative(),
  protectionCoverageClips: z.number().int().nonnegative(),
  reasonFrequencies: z.array(z.object({ reasonCode: z.string(), count: z.number().int().positive() }).catchall(z.unknown())),
  strategyContributions: z.array(contributionSchema),
  symbolContributions: z.array(contributionSchema),
  stateDurations: z.array(z.object({
    dynamicLevel: z.enum(['NORMAL', 'CAUTION', 'DELEVERAGE', 'LOCKED']),
    disasterState: z.enum(['CLEAR', 'HALTED']),
    durationMs: z.number().int().nonnegative(),
  }).catchall(z.unknown())),
}).catchall(z.unknown())

export const riskWorkspaceReportSchema = z.object({
  reportId: z.string(),
  runId: z.string(),
  generatedAtMs: z.number().int().nonnegative(),
  policy: z.object({
    policyId: z.string(),
    policyVersion: z.string(),
    modelVersion: z.string(),
    riskCurrency: z.string(),
  }).catchall(z.unknown()),
  latestSnapshotId: z.string(),
  backend: z.enum(['BAR', 'L1', 'DEMO', 'LIVE']),
  strategies: z.array(z.object({
    strategyId: z.string(),
    riskMode: z.enum(['dynamic', 'guardrail_only']),
    clipPolicy: z.enum(['auto', 'all_or_none']),
    dynamicRiskBudgetAmount: decimalTextSchema.nullable(),
  }).catchall(z.unknown())),
  state: riskStateEventSchema.nullable(),
  summary: riskSummarySchema,
  budgets: z.array(riskBudgetSchema),
  decisions: z.array(riskDecisionViewSchema),
  stateEvents: z.array(riskStateEventSchema),
  backendApproximations: z.array(z.string()),
}).catchall(z.unknown())

export const riskWorkspaceResponseSchema = z.object({
  schemaVersion: z.literal(1),
  activationStatus: z.enum(['staged', 'active']),
  available: z.boolean(),
  report: riskWorkspaceReportSchema.nullable(),
}).superRefine((value, context) => {
  if (value.available !== Boolean(value.report)) {
    context.addIssue({ code: 'custom', message: 'available must match report presence' })
  }
})

export const riskReportListItemSchema = z.object({
  reportId: z.string(),
  runId: z.string(),
  activationStatus: z.enum(['staged', 'active']),
  generatedAtMs: z.number().int().nonnegative(),
  path: z.string(),
  totalDecisions: z.number().int().nonnegative(),
  clipCount: z.number().int().nonnegative(),
  rejectCount: z.number().int().nonnegative(),
}).catchall(z.unknown())

export const riskReportsResponseSchema = z.object({
  schemaVersion: z.literal(1),
  reports: z.array(riskReportListItemSchema),
}).catchall(z.unknown())

const rawRiskObjectSchema = z.record(z.string(), z.unknown())

export const rawRiskReportSchema = z.object({
  schema: z.string(),
  schemaVersion: z.number().int().positive(),
  reportId: z.string(),
  runId: z.string(),
  activationStatus: z.enum(['staged', 'active']),
  generatedAtMs: z.number().int().nonnegative(),
  backendApproximations: z.array(z.string()).default([]),
  budgetSnapshots: z.array(rawRiskObjectSchema).default([]),
  decisions: z.array(rawRiskObjectSchema).default([]),
  ledgerEvents: z.array(rawRiskObjectSchema).default([]),
  policySnapshot: rawRiskObjectSchema,
  reservations: z.array(rawRiskObjectSchema).default([]),
  riskSnapshots: z.array(rawRiskObjectSchema).default([]),
  stateEvents: z.array(rawRiskObjectSchema).default([]),
  summary: rawRiskObjectSchema,
}).catchall(z.unknown())

export type RiskWorkspaceResponse = z.infer<typeof riskWorkspaceResponseSchema>
export type RiskWorkspaceReport = z.infer<typeof riskWorkspaceReportSchema>
export type RiskDecisionView = z.infer<typeof riskDecisionViewSchema>
export type RiskReportListItem = z.infer<typeof riskReportListItemSchema>
export type RawRiskReport = z.infer<typeof rawRiskReportSchema>

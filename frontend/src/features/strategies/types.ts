export type StrategyMarket = "spot" | "futures" | string

export interface StrategyDefinition {
  id: string
  name: string
  description: string
  market?: StrategyMarket
  interface?: string
  parameterSetId?: string
  parameterLabel?: string
  parameters?: Record<string, unknown>
}

export interface StrategiesResponse {
  strategies: StrategyDefinition[]
}

export type StrategyLoader = (
  signal?: AbortSignal,
) => Promise<StrategyDefinition[]>

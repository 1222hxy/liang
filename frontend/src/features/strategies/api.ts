import { backtestsApi } from '@/lib/api'
import type { StrategyLoader } from './types'

/**
 * Uses the centralized API boundary. Its base URL is either injected by the
 * deployment or resolved from the current origin; no host or port is embedded.
 */
export const loadStrategies: StrategyLoader = async (signal) => {
  const payload = await backtestsApi.strategies(signal)
  return payload.strategies
}

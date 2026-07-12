import type { z } from 'zod'
import type { validationWalkForwardSchema } from '@/schemas'

export type ValidationWalkForward = z.infer<typeof validationWalkForwardSchema>

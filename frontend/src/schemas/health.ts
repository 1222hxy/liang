import { z } from 'zod'

export const healthResponseSchema = z
  .object({
    adapterReady: z.boolean(),
    baseUrl: z.string().nullable(),
    credentials: z
      .object({
        apiKey: z.boolean(),
        apiSecret: z.boolean(),
      })
      .catchall(z.unknown()),
    detail: z.string().optional(),
    environment: z.string(),
    mode: z.string(),
    status: z.string(),
    venue: z.string(),
  })
  .catchall(z.unknown())

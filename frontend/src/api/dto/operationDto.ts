import { z } from 'zod';
import { uuid, clockSchema } from './common';

/** Подтверждение приёма команды и состояние длительной операции. */
export const operationAcceptedSchema = z.object({ operation_id: uuid, clock: clockSchema });

export const operationSchema = z.object({
  id: uuid,
  status: z.enum(['pending', 'running', 'succeeded', 'failed']),
  result: z.unknown().nullable(),
  error: z
    .object({ code: z.string(), message: z.string(), details: z.unknown().nullable() })
    .nullable(),
  clock: clockSchema,
});
export type OperationDto = z.infer<typeof operationSchema>;

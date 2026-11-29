import { z } from 'zod';
import { uuid, timestamp, actorSchema } from './common';

/** История бизнес-событий, которую Java подготовила для интерфейса. */
export const historySchema = z.object({
  id: uuid,
  type: z.enum([
    'data_loaded',
    'routes_built',
    'status_changed',
    'assignment_changed',
    'alert_created',
    'alert_resolved',
    'sync_conflict',
  ]),
  created_at: timestamp,
  actor: actorSchema,
  order_id: uuid.nullable(),
  alert_id: uuid.nullable(),
  title: z.string(),
  description: z.string(),
  reason: z.string(),
  changes: z.array(
    z.object({ field: z.string(), before: z.unknown().nullable(), after: z.unknown().nullable() }),
  ),
});

export type HistoryDto = z.infer<typeof historySchema>;

import { z } from 'zod';
import { uuid, timestamp, date, actorSchema } from './common';

/** Алерт и отдельные решения по затронутым заявкам. */
export const resolutionSchema = z.object({ at: timestamp, actor: actorSchema, reason: z.string() });

export const alertSchema = z.object({
  id: uuid,
  source_event_id: uuid,
  service_date: date,
  courier_id: uuid.nullable(),
  kind: z.enum(['delay', 'refusal', 'conflict']),
  scope: z.enum(['order', 'courier_day']),
  severity: z.enum(['warning', 'critical']),
  status: z.enum(['open', 'resolved']),
  reason_code: z.string(),
  reason_text: z.string(),
  created_at: timestamp,
  deadline_at: timestamp,
  resolved_at: timestamp.nullable(),
  resolved_by: uuid.nullable(),
  resolution_reason: z.string().nullable(),
  order_ids: z.array(uuid),
  orders: z.array(
    z.object({
      order_id: uuid,
      status: z.enum(['pending', 'resolved']),
      resolution: resolutionSchema.nullable(),
    }),
  ),
  title: z.string(),
  impact: z.array(z.string()),
  resolution: resolutionSchema.nullable(),
  available_actions: z.array(z.string()),
});

export type AlertDto = z.infer<typeof alertSchema>;

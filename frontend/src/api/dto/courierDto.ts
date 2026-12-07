import { z } from 'zod';
import { uuid, timestamp, integer } from './common';

/** Представитель, смена и общие счётчики его дня. */
export const positionSchema = z.object({ lat: z.number(), lon: z.number(), at: timestamp });

export const courierSchema = z.object({
  id: uuid,
  name: z.string(),
  login: z.string().optional(),
  office_id: uuid,
  shift_start: timestamp,
  shift_end: timestamp,
  position: positionSchema.nullable(),
  is_available: z.boolean(),
  total_orders: integer,
  completed_orders: integer,
  open_alert_count: integer,
  available_actions: z.array(z.string()),
});

export type CourierDto = z.infer<typeof courierSchema>;

import { z } from 'zod';
import { uuid, timestamp, date, long, integer, actorSchema, clockSchema } from './common';
import { alertSchema } from './alertDto';

/** Заявка, назначение и ответ полной карточки. */
export const orderStatusSchema = z.enum([
  'NEW',
  'ASSIGNED',
  'UNASSIGNED',
  'EN_ROUTE',
  'ARRIVED',
  'IN_PROGRESS',
  'COMPLETED',
  'RESCHEDULED',
  'CANCELLED',
]);

export const assignmentSchema = z.object({
  order_id: uuid,
  courier_id: uuid.nullable(),
  route_id: uuid.nullable(),
  plan_version: long,
  source_order_version: long,
  reason_code: z.string(),
  reason_text: z.string(),
  decided_by: z.string(),
  created_at: timestamp,
  courier_name: z.string().nullable(),
  actor: actorSchema,
});

export const orderSchema = z.object({
  id: uuid,
  number: z.string(),
  client_name: z.string(),
  address: z.string(),
  district: z.string().nullable(),
  product: z.string(),
  lat: z.number().min(-90).max(90),
  lon: z.number().min(-180).max(180),
  window_from: timestamp,
  window_to: timestamp,
  service_duration_s: integer,
  status: orderStatusSchema,
  day_status: orderStatusSchema,
  service_date: date,
  version: long,
  assignment: assignmentSchema.nullable(),
  available_actions: z.array(z.string()),
});

export const detailsSchema = z.object({
  order: orderSchema,
  alerts: z.array(alertSchema),
  clock: clockSchema,
});

export type OrderDto = z.infer<typeof orderSchema>;

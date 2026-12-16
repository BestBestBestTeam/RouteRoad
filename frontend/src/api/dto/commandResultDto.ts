import { z } from 'zod';
import { uuid, clockSchema } from './common';
import { orderSchema } from './orderDto';
import { courierSchema } from './courierDto';
import { alertSchema } from './alertDto';

/** Подтверждённые результаты статуса и двух видов отказа. */
export const statusResultSchema = z.object({
  result: z.enum(['APPLIED', 'DUPLICATE']),
  order: orderSchema,
  clock: clockSchema,
});

export const refusalResultSchema = z.object({
  order: orderSchema,
  alert: alertSchema,
  clock: clockSchema,
});

export const dayRefusalResultSchema = z.object({
  courier: courierSchema,
  alert: alertSchema.nullable(),
  affected_order_ids: z.array(uuid),
  clock: clockSchema,
});

export const delayResultSchema = z.object({
  alert_id: uuid.nullable(),
  eta_recalculated: z.boolean(),
});

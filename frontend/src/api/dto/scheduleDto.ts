import { z } from 'zod';
import { date, clockSchema } from './common';
import { orderSchema } from './orderDto';
import { courierSchema } from './courierDto';
import { officeSchema } from './officeDto';
import { routeSchema } from './routeDto';

/** Личное расписание с маршрутом, заявками и офисами. */
export const scheduleSchema = z.object({
  date,
  courier: courierSchema,
  route: routeSchema.nullable(),
  orders: z.array(orderSchema),
  offices: z.array(officeSchema),
  clock: clockSchema,
});
export type ScheduleDto = z.infer<typeof scheduleSchema>;

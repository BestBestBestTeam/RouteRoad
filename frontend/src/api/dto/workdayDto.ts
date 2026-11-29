import { z } from 'zod';
import { date, integer, clockSchema } from './common';
import { officeSchema } from './officeDto';
import { algorithmSchema } from './routeDto';

/** Сводка всего рабочего дня, независимая от страниц списков. */
export const workdaySchema = z.object({
  date,
  counts: z.object({
    orders_total: integer,
    orders_assigned: integer,
    orders_completed: integer,
    couriers_total: integer,
    open_alerts: integer,
  }),
  has_routes: z.boolean(),
  algorithm: algorithmSchema,
  offices: z.array(officeSchema),
  clock: clockSchema,
});
export type WorkdayDto = z.infer<typeof workdaySchema>;

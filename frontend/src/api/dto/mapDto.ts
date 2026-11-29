import { z } from 'zod';
import { uuid, clockSchema } from './common';
import { orderSchema } from './orderDto';
import { courierSchema } from './courierDto';
import { officeSchema } from './officeDto';
import { mapRouteShape } from './routeDto';

/** Сокращённый срез карты: он не заменяет полную карточку заявки. */
export const mapSchema = z.object({
  orders: z.array(
    orderSchema.pick({
      id: true,
      number: true,
      address: true,
      client_name: true,
      lat: true,
      lon: true,
      day_status: true,
    }),
  ),
  couriers: z.array(courierSchema.pick({ id: true, name: true, position: true })),
  offices: z.array(officeSchema),
  routes: z.array(z.object(mapRouteShape)),
  alerts: z.array(z.object({ id: uuid, order_ids: z.array(uuid), courier_id: uuid.nullable() })),
  clock: clockSchema,
});

export type MapDto = z.infer<typeof mapSchema>;

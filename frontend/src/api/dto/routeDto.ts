import { z } from 'zod';
import { uuid, timestamp, date, long, integer } from './common';

/** Маршрут и остановки; неизвестный тип остановки не ломает чтение ответа. */
export const algorithmSchema = z.enum(['greedy', 'ortools']);

export const geometrySchema = z.object({
  type: z.literal('LineString'),
  coordinates: z
    .array(z.tuple([z.number().min(-180).max(180), z.number().min(-90).max(90)]))
    .min(2),
});

export const stopSchema = z.object({
  route_id: uuid,
  sequence: integer,
  type: z.string(),
  order_id: uuid.nullable(),
  office_id: uuid.nullable(),
  arrival_eta: timestamp,
  departure_eta: timestamp,
  distance_from_prev_m: z.number().nonnegative(),
  window_violation_s: integer,
});

export const mapRouteShape = {
  id: uuid,
  courier_id: uuid,
  plan_version: long,
  stops: z.array(stopSchema),
  geometry: geometrySchema.nullable(),
  geometry_kind: z.enum(['straight', 'road']),
};

export const routeSchema = z.object({
  ...mapRouteShape,
  plan_date: date,
  is_active: z.boolean(),
  algorithm: algorithmSchema,
  total_distance_m: z.number().nonnegative(),
  violated_windows: integer,
  created_at: timestamp,
});

export type RouteDto = z.infer<typeof routeSchema>;

export type Algorithm = z.infer<typeof algorithmSchema>;

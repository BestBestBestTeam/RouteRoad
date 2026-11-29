import { z } from 'zod';

/** Общие форматы HTTP: часы, автор и постраничный ответ. */
export const uuid = z.uuid();

export const timestamp = z.iso.datetime({ offset: true });

export const date = z.iso.date();

// Number не сохраняет точность всех значений PostgreSQL bigint, поэтому Long — строка.
export const long = z.string().regex(/^\d+$/, 'Long должен передаваться десятичной строкой');

export const integer = z.number().int().nonnegative();

export const clockSchema = z.object({
  scenario_id: uuid,
  now: timestamp,
  speed: z.number().nonnegative(),
  revision: long,
});

export const actorSchema = z.object({
  id: uuid.nullable(),
  name: z.string(),
  role: z.enum(['dispatcher', 'representative', 'system']),
});

export function pageSchema<T extends z.ZodType>(item: T) {
  return z.object({
    items: z.array(item),
    total: integer,
    page: z.number().int().positive(),
    page_size: z.number().int().positive(),
    clock: clockSchema,
  });
}

export type ClockDto = z.infer<typeof clockSchema>;

export type ActorDto = z.infer<typeof actorSchema>;
export interface PageDto<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  clock: ClockDto;
}

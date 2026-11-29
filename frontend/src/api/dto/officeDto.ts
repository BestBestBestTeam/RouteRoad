import { z } from 'zod';
import { uuid } from './common';

/** Офис и его координаты. */
export const officeSchema = z.object({
  id: uuid,
  name: z.string(),
  address: z.string(),
  lat: z.number(),
  lon: z.number(),
});

export type OfficeDto = z.infer<typeof officeSchema>;

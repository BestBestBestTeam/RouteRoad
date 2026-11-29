import { z } from 'zod';
import { uuid } from './common';

/** Пользователь и CSRF-токен из серверной сессии. */
export const userSchema = z.object({
  id: uuid,
  name: z.string(),
  role: z.enum(['dispatcher', 'representative']),
  courier_id: uuid.nullable(),
  csrf_token: z.string().min(1),
});

export type UserDto = z.infer<typeof userSchema>;

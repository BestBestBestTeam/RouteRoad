import type { LoginCredentials } from '@/types/session';
import { z } from 'zod';
import { userSchema } from './dto';
import { ApiError, clearApiContext, request, setCsrfToken } from './http';
import { mapUser } from './mappers';

function session(dto: z.infer<typeof userSchema>) {
  setCsrfToken(dto.csrf_token);

  return mapUser(dto);
}

let sessionGeneration = 0;

/** Запоздалый профиль не должен вернуть прежнего пользователя или его CSRF-токен. */
function assertCurrent(generation: number) {
  if (generation !== sessionGeneration) {
    throw new DOMException('Сессия изменилась', 'AbortError');
  }
}

export const sessionApi = {
  async me(signal?: AbortSignal) {
    const generation = sessionGeneration;

    try {
      const dto = await request('/me', userSchema, { signal, anonymous: true });

      assertCurrent(generation);

      return session(dto);
    } catch (error) {
      assertCurrent(generation);
      if (error instanceof ApiError && error.status === 401) {
        clearApiContext();

        return null;
      }

      throw error;
    }
  },
  async login(credentials: LoginCredentials) {
    const generation = ++sessionGeneration;

    clearApiContext();
    const dto = await request('/auth/login', userSchema, {
      method: 'POST',
      body: credentials,
      anonymous: true,
    });

    assertCurrent(generation);

    return session(dto);
  },
  async logout() {
    const generation = ++sessionGeneration;

    await request('/auth/logout', z.undefined(), { method: 'POST' });
    assertCurrent(generation);
    clearApiContext();
  },
  async updateProfile(name: string) {
    const generation = sessionGeneration;
    const dto = await request('/me', userSchema, { method: 'PATCH', body: { name } });

    assertCurrent(generation);

    return session(dto);
  },
};

import type { MockReply } from './state';
import { z } from 'zod';
import { mockState, accounts } from './state';
import { fail } from './errors';
import { getMockUser } from './model';

const LOGIN_CSRF_TOKEN = 'mock-csrf-anonymous';

/** Мок входа и CSRF нужен для сценариев UI; это не настоящая серверная защита. */
export function handleSessionRequest(
  request: Request,
  path: string,
  raw: unknown,
): MockReply | undefined {
  const method = request.method;

  if (path === '/me' && method === 'GET' && !mockState.activeAccount) {
    return {
      status: 401,
      headers: { 'X-CSRF-Token': LOGIN_CSRF_TOKEN },
      body: { error: { code: 'UNAUTHENTICATED', message: 'Требуется вход в систему' } },
    };
  }

  if (path === '/auth/login' && method === 'POST') {
    const expectedToken = mockState.activeAccount ? getMockUser().csrf_token : LOGIN_CSRF_TOKEN;

    if (request.headers.get('X-CSRF-Token') !== expectedToken) {
      fail(403, 'INVALID_CSRF', 'Обновите сессию и повторите вход.');
    }

    const credentials = z.object({ login: z.string(), password: z.string() }).parse(raw);

    mockState.activeAccount = accounts.find(
      (a) => a.login === credentials.login && a.password === credentials.password,
    );
    if (!mockState.activeAccount) {
      return fail(401, 'INVALID_CREDENTIALS', 'Неверный логин или пароль.');
    }

    try {
      sessionStorage.setItem('routeroad-mock-user', mockState.activeAccount.id);
    } catch {
      /* В Node нет браузерного хранилища. */
    }

    return { status: 200, body: getMockUser() };
  }

  const current = getMockUser();

  if (path === '/me' && method === 'GET') {
    return { status: 200, body: current };
  }

  if (method !== 'GET' && request.headers.get('X-CSRF-Token') !== current.csrf_token) {
    fail(403, 'CSRF_INVALID', 'Обновите сессию и повторите действие.');
  }

  if (path === '/auth/logout' && method === 'POST') {
    mockState.activeAccount = undefined;
    try {
      sessionStorage.removeItem('routeroad-mock-user');
    } catch {
      /* В Node нет sessionStorage. */
    }

    return { status: 204 };
  }

  if (path === '/me' && method === 'PATCH') {
    const { name } = z.object({ name: z.string().trim().min(2).max(64) }).parse(raw);
    const account = mockState.activeAccount;

    if (account) {
      account.name = name;

      const courier = mockState.couriers.find((item) => item.id === account.courier_id);

      if (courier) {
        courier.name = name;

        for (const order of mockState.orders) {
          if (order.assignment?.courier_id === courier.id) {
            order.assignment.courier_name = name;
          }
        }
      }
    }

    return { status: 200, body: getMockUser() };
  }
}

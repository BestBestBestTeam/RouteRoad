import { z } from 'zod';
import { handleSessionRequest } from './session';
import { handleRead } from './reads';
import { handleCommand } from './commands';
import { getMockUser } from './model';
import { MockFailure, fail } from './errors';
import type { MockReply } from './state';

/** Разбирает HTTP-запрос и переводит ошибки мока в тот же конверт, что ожидается от Java. */
export async function dispatchMock(request: Request, path: string): Promise<MockReply> {
  try {
    const url = new URL(request.url);
    const raw: unknown =
      request.method === 'GET' ? undefined : await request.json().catch(() => undefined);
    const sessionReply = handleSessionRequest(request, path, raw);

    if (sessionReply) {
      return sessionReply;
    }

    const current = getMockUser();

    if (request.method === 'GET') {
      const reply = handleRead(path, url, current);

      if (reply) {
        return reply;
      }
    }

    if (request.method === 'POST') {
      return handleCommand(request, path, raw, current);
    }

    return fail(501, 'MOCK_NOT_IMPLEMENTED', 'Нет мок-обработчика: ' + request.method + ' ' + path);
  } catch (error) {
    if (error instanceof MockFailure) {
      return {
        status: error.status,
        body: { error: { code: error.code, message: error.message, details: null } },
      };
    }

    if (error instanceof z.ZodError) {
      return {
        status: 400,
        body: {
          error: {
            code: 'VALIDATION_ERROR',
            message: 'Проверьте поля запроса.',
            details: error.issues,
          },
        },
      };
    }

    throw error;
  }
}

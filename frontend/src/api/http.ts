import type { z } from 'zod';
import { apiConfig } from '@/config/api';
import type { HttpRequestOptions } from '@/types/http';
import { getRequestContext, notifyUnauthorized } from './context';
import { ApiError } from './errors';

// Совместимые импорты для контейнеров; сама реализация контекста не зависит от React.
export { ApiError, errorMessage } from './errors';
export {
  acceptClock,
  clearApiContext,
  clearWorkdayClock,
  commandContext,
  setCsrfToken,
  setScenarioChangedHandler,
  setUnauthorizedHandler,
} from './context';

/** Один HTTP-путь для Java и MSW: заголовки, отмена, ошибки и проверка DTO. */
export async function request<T>(
  path: string,
  schema: z.ZodType<T>,
  options: HttpRequestOptions = {},
): Promise<T> {
  const method = options.method ?? 'GET';
  const context = getRequestContext();
  const headers = new Headers({ Accept: 'application/json' });

  if (options.body !== undefined) {
    headers.set('Content-Type', 'application/json');
  }

  if (method !== 'GET' && context.csrfToken) {
    headers.set('X-CSRF-Token', context.csrfToken);
  }

  if (options.command) {
    headers.set('Idempotency-Key', options.command.id);
    headers.set('X-Scenario-ID', options.command.scenarioId);
  }

  let response: Response;
  const timeout = AbortSignal.timeout(30_000);
  const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout;

  try {
    response = await fetch(`${apiConfig.baseUrl}${path}`, {
      method,
      cache: 'no-store',
      credentials: 'include',
      headers,
      signal,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch (error) {
    if (options.signal?.aborted || (error instanceof DOMException && error.name === 'AbortError')) {
      throw error;
    }

    if (timeout.aborted) {
      throw new ApiError(0, 'REQUEST_TIMEOUT', 'API не ответил за 30 секунд. Повторите запрос.');
    }

    throw new ApiError(0, 'NETWORK_ERROR', 'Нет связи с API. Проверьте сервер и повторите запрос.');
  }

  // Ответ старой сессии проверяется до обновления данных и CSRF-токена.
  const raw: unknown =
    response.status === 204 ? undefined : await response.json().catch(() => undefined);

  if (options.signal?.aborted) {
    throw new DOMException('Aborted', 'AbortError');
  }

  if (!options.anonymous && context.generation !== getRequestContext().generation) {
    throw new DOMException('Сессия изменилась', 'AbortError');
  }

  if (timeout.aborted) {
    throw new ApiError(0, 'REQUEST_TIMEOUT', 'API не ответил за 30 секунд. Повторите запрос.');
  }

  if (!response.ok) {
    const envelope = raw && typeof raw === 'object' && 'error' in raw ? raw.error : null;
    const failure = envelope && typeof envelope === 'object' ? envelope : {};
    const code =
      'code' in failure && typeof failure.code === 'string'
        ? failure.code
        : `HTTP_${response.status}`;
    const message =
      'message' in failure && typeof failure.message === 'string'
        ? failure.message
        : `API вернул ошибку ${response.status}.`;

    if (response.status === 401 && !options.anonymous) {
      notifyUnauthorized();
    }

    throw new ApiError(
      response.status,
      code,
      message,
      'details' in failure ? failure.details : undefined,
      response.headers,
    );
  }

  // TypeScript не проверяет JSON во время выполнения; здесь это делает Zod.
  const parsed = schema.safeParse(raw);

  if (!parsed.success) {
    throw new ApiError(
      502,
      'INVALID_RESPONSE',
      'Ответ API не соответствует контракту. Подробности доступны в ошибке запроса.',
      parsed.error.issues,
    );
  }

  return parsed.data;
}

export function queryString(values: Record<string, string | number | boolean | undefined>) {
  const params = new URLSearchParams();

  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined) {
      params.set(key, String(value));
    }
  }

  const result = params.toString();

  return result ? `?${result}` : '';
}

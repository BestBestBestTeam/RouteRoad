/** Сохраняем HTTP-статус, код Java и детали, чтобы UI мог отличать конфликт от временного сбоя. */
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
    public responseHeaders?: Headers,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

export function errorMessage(error: unknown): string | undefined {
  if (!error) {
    return undefined;
  }

  return error instanceof Error ? error.message : 'Не удалось выполнить запрос.';
}

/** Ошибки прав, версии и формата DTO повтором запроса не исправляются. */
export function isRetryableApiError(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    (error.status === 0 || (error.status >= 500 && error.code !== 'INVALID_RESPONSE'))
  );
}

export function isNetworkError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 0;
}

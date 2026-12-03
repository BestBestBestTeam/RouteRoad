import type { ApiCommand } from './workdayApi';

export interface HttpRequestOptions {
  method?: 'GET' | 'POST' | 'PATCH';
  body?: unknown;
  signal?: AbortSignal;
  command?: Pick<ApiCommand, 'id' | 'scenarioId'>;
  /** Ожидаемый 401 при входе и проверке сессии обрабатывает sessionApi. */
  anonymous?: boolean;
}

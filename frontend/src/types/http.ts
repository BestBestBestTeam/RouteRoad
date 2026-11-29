import type { ApiCommand } from './workdayApi';

export interface HttpRequestOptions {
  method?: 'GET' | 'POST' | 'PATCH';
  body?: unknown;
  signal?: AbortSignal;
  command?: Pick<ApiCommand, 'id' | 'scenarioId'>;
  /** Вход не требует CSRF; отсутствие сессии в /me не запускает общий выход. */
  anonymous?: boolean;
}

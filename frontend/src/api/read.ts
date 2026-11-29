import type { z } from 'zod';
import type { ClockDto, PageDto } from './dto';
import { acceptClock, request } from './http';
import type { PageResult, PageQuery } from '@/types/workdayQuery';

/** Обновляем модельные часы только из ответа актуального, не отменённого чтения. */
export async function readWithClock<T extends { clock: ClockDto }>(
  path: string,
  schema: z.ZodType<T>,
  signal?: AbortSignal,
): Promise<T> {
  const response = await request(path, schema, { signal });

  if (!signal?.aborted) {
    acceptClock(response.clock);
  }

  return response;
}

/** Переименовываем оболочку страницы; total остаётся серверным, не items.length. */
export function mapPage<TDto, TItem>(
  response: PageDto<TDto>,
  mapItem: (item: TDto) => TItem,
): PageResult<TItem> {
  return {
    items: response.items.map(mapItem),
    total: response.total,
    page: response.page,
    pageSize: response.page_size,
    serverNow: response.clock.now,
    clockSpeed: response.clock.speed,
  };
}

export function buildPageParams(query: PageQuery & { search: string }) {
  return { page: query.page, page_size: query.pageSize, search: query.search || undefined };
}

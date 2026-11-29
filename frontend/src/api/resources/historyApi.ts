import { historySchema, pageSchema } from '../dto';
import { queryString } from '../http';
import { readWithClock, mapPage, buildPageParams } from '../read';
import { mapHistory } from '../mappers';
import type { HistoryQuery } from '@/types/workdayQuery';
import { DEFAULT_HISTORY_QUERY } from '@/utils/workdayQuery';

export const historyApi = {
  /** Запрашивает историю дня или конкретной заявки. */
  async listHistory(
    query: Partial<HistoryQuery> & { orderId?: string } = {},
    signal?: AbortSignal,
  ) {
    const normalizedQuery = { ...DEFAULT_HISTORY_QUERY, ...query };
    const response = await readWithClock(
      '/history' +
        queryString({
          ...buildPageParams(normalizedQuery),
          type:
            normalizedQuery.type === 'all' ? undefined : normalizedQuery.type.replaceAll('-', '_'),
          actor_role: normalizedQuery.actorRole === 'all' ? undefined : normalizedQuery.actorRole,
          order_id: normalizedQuery.orderId,
        }),
      pageSchema(historySchema),
      signal,
    );

    return mapPage(response, mapHistory);
  },
};

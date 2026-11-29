import { useQuery } from '@tanstack/react-query';
import { workdayApi } from '@/api/workdayApi';
import { errorMessage } from '@/api/http';
import type { PageResult } from '@/types/workdayQuery';
import { useSession } from './useSession';

const listKeys = new Map<unknown, string>([
  [workdayApi.listRequests, 'orders'],
  [workdayApi.listRepresentatives, 'couriers'],
  [workdayApi.listHistory, 'history'],
  [workdayApi.listAlerts, 'alerts'],
]);

/** Фильтры и страница входят в ключ: ответы разных списков не заменяют друг друга. */
export function usePagedQuery<Q, T>(
  fetcher: (query: Q, signal?: AbortSignal) => Promise<PageResult<T>>,
  query: Q,
  enabled = true,
) {
  const { data: user } = useSession();
  const key = listKeys.get(fetcher);

  if (!key) {
    throw new Error('Для нового списка укажите уникальный query key.');
  }

  const result = useQuery({
    queryKey: ['workday', user?.id, key, query],
    queryFn: ({ signal }) => fetcher(query, signal),
    enabled: Boolean(user) && enabled,
    refetchInterval: 15_000,
  });

  return {
    data: result.data,
    receivedAt: result.dataUpdatedAt,
    error: errorMessage(result.error),
    loading: result.isLoading,
    refetch: () => void result.refetch(),
  };
}

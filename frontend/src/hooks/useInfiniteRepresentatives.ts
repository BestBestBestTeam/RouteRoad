import { useInfiniteQuery } from '@tanstack/react-query';
import { workdayApi } from '@/api/workdayApi';
import { errorMessage } from '@/api/http';
import type { RepresentativeQuery } from '@/types/workdayQuery';
import { useSession } from './useSession';

/** Смена фильтра открывает новую ленту; ошибка следующей страницы сохраняет старые карточки. */
export function useInfiniteRepresentatives(query: RepresentativeQuery, enabled = true) {
  const { data: user } = useSession();
  const filters = {
    search: query.search,
    availability: query.availability,
    workload: query.workload,
  };
  const result = useInfiniteQuery({
    queryKey: ['workday', user?.id, 'couriers-infinite', filters],
    queryFn: ({ pageParam, signal }) =>
      workdayApi.listRepresentatives({ ...query, page: pageParam, pageSize: 10 }, signal),
    initialPageParam: 1,
    getNextPageParam: (last) =>
      last.page * last.pageSize < last.total && last.items.length ? last.page + 1 : undefined,
    enabled: Boolean(user) && enabled,
  });
  const items = [
    ...new Map(result.data?.pages.flatMap((p) => p.items).map((p) => [p.id, p])).values(),
  ];

  return {
    items,
    total: result.data?.pages[0]?.total ?? 0,
    loading: result.isLoading || result.isFetchingNextPage,
    hasMore: result.hasNextPage,
    error: errorMessage(result.error),
    resetKey: JSON.stringify(filters),
    loadMore: () => {
      if (!result.isFetching && result.hasNextPage) {
        void result.fetchNextPage();
      }
    },
    retry: () => void (result.isFetchNextPageError ? result.fetchNextPage() : result.refetch()),
  };
}

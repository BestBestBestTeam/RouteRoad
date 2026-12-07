import { useQuery } from '@tanstack/react-query';
import { workdayApi } from '@/api/workdayApi';
import { errorMessage } from '@/api/http';
import { useSession } from './useSession';

/** Карточка открывается по ID, даже если её нет на текущей странице списка. */
export function useVisitDetails(id: string | null, enabled = true) {
  const { data: user } = useSession(enabled);
  const result = useQuery({
    queryKey: ['workday', user?.id, 'order', id],
    queryFn: ({ signal }) => workdayApi.getVisitDetails(id ?? '', signal),
    enabled: Boolean(user && id) && enabled,
    refetchInterval: 15_000,
  });

  return {
    details: result.data,
    error: errorMessage(result.error),
    loading: result.isLoading,
    refetch: () => void result.refetch(),
  };
}

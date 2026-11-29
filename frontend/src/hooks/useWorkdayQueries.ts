import { useQuery } from '@tanstack/react-query';
import { workdayApi } from '@/api/workdayApi';
import { useSession } from './useSession';

/** Сводка общая для панели и страниц: одинаковый ключ объединяет их запросы. */
export function useWorkdaySummary() {
  const { data: user } = useSession();

  return useQuery({
    queryKey: ['workday', user?.id, 'summary'],
    queryFn: ({ signal }) => workdayApi.getWorkday(signal),
    enabled: user?.role === 'dispatcher',
    refetchInterval: 15_000,
  });
}

export function useSchedule(id?: string | null) {
  const { data: user } = useSession();
  // undefined означает своё расписание; null откладывает запрос до выбора представителя.
  const courierId = id === undefined ? user?.representativeId : id;

  return useQuery({
    queryKey: ['workday', user?.id, 'schedule', courierId],
    queryFn: ({ signal }) => {
      if (!courierId) {
        throw new Error('Представитель не выбран.');
      }

      return workdayApi.getSchedule(courierId, signal);
    },
    enabled: Boolean(user && courierId),
    refetchInterval: 15_000,
  });
}

export function useWorkdayMap() {
  const { data: user } = useSession();

  return useQuery({
    queryKey: ['workday', user?.id, 'map'],
    queryFn: ({ signal }) => workdayApi.getMap(signal),
    enabled: user?.role === 'dispatcher',
    refetchInterval: 15_000,
  });
}

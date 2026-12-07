import { useQuery } from '@tanstack/react-query';
import { workdayApi } from '@/api/workdayApi';
import { ApiError } from '@/api/errors';
import { mapSchedule } from '@/api/mappers/schedules';
import { offlineReadingEnabled } from '@/config/pwa';
import {
  beginSnapshotWrite,
  clearRepresentativeSnapshot,
  saveRepresentativeSnapshot,
} from '@/offline/representativeSnapshot';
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

export function useSchedule(id?: string | null, enabled = true) {
  const { data: user } = useSession();
  // undefined означает своё расписание; null откладывает запрос до выбора представителя.
  const courierId = id === undefined ? user?.representativeId : id;

  return useQuery({
    queryKey: ['workday', user?.id, 'schedule', courierId],
    queryFn: async ({ signal }) => {
      if (!courierId) {
        throw new Error('Представитель не выбран.');
      }

      if (
        offlineReadingEnabled &&
        user?.role === 'representative' &&
        user.representativeId === courierId
      ) {
        const token = await beginSnapshotWrite();

        try {
          const dto = await workdayApi.getScheduleDto(courierId, signal);

          await saveRepresentativeSnapshot(token, user, dto, signal);

          return mapSchedule(dto);
        } catch (error) {
          if (!signal.aborted && error instanceof ApiError && [403, 404].includes(error.status)) {
            await clearRepresentativeSnapshot();
          }

          throw error;
        }
      }

      return workdayApi.getSchedule(courierId, signal);
    },
    enabled: Boolean(user && courierId) && enabled,
    refetchOnReconnect: !offlineReadingEnabled || user?.role !== 'representative',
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

import { courierSchema, scheduleSchema, pageSchema, dayRefusalResultSchema } from '../dto';
import { queryString, request } from '../http';
import { readWithClock, mapPage, buildPageParams } from '../read';
import { mapRepresentative } from '../mappers';
import { mapSchedule } from '../mappers/schedules';
import type { ApiCommand } from '@/types/workdayApi';
import type { RepresentativeQuery } from '@/types/workdayQuery';
import { DEFAULT_REPRESENTATIVE_QUERY } from '@/utils/workdayQuery';

function getScheduleDto(id: string, signal?: AbortSignal) {
  return readWithClock(`/couriers/${encodeURIComponent(id)}/schedule`, scheduleSchema, signal);
}

export const couriersApi = {
  /** Читает страницу команды с фильтрами доступности и загрузки. */
  async listRepresentatives(query: Partial<RepresentativeQuery> = {}, signal?: AbortSignal) {
    const normalizedQuery = { ...DEFAULT_REPRESENTATIVE_QUERY, ...query };
    const response = await readWithClock(
      '/couriers' +
        queryString({
          ...buildPageParams(normalizedQuery),
          is_available: normalizedQuery.availability === 'available' ? true : undefined,
          has_open_alerts: normalizedQuery.availability === 'needs-help' ? true : undefined,
          workload: normalizedQuery.workload === 'all' ? undefined : normalizedQuery.workload,
        }),
      pageSchema(courierSchema),
      signal,
    );

    return mapPage(response, mapRepresentative);
  },

  getScheduleDto,

  /** Читает расписание выбранного представителя и порядок остановок. */
  async getSchedule(id: string, signal?: AbortSignal) {
    return mapSchedule(await getScheduleDto(id, signal));
  },

  /** Отказ на день не отменяет уже начатую встречу. */
  refuseDay: (
    id: string,
    date: string,
    reason: string,
    command: ApiCommand,
    signal?: AbortSignal,
  ) =>
    request(`/couriers/${id}/refusal`, dayRefusalResultSchema, {
      method: 'POST',
      body: { date, reason, occurred_at: command.occurredAt },
      command,
      signal,
    }),
};

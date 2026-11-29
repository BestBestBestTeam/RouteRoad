import { courierSchema, scheduleSchema, pageSchema, dayRefusalResultSchema } from '../dto';
import { queryString, request } from '../http';
import { readWithClock, mapPage, buildPageParams } from '../read';
import { mapOffice, mapOrder, mapRepresentative, mapRoute } from '../mappers';
import { formatModelTime } from '@/utils/date';
import type { Schedule, ApiCommand } from '@/types/workdayApi';
import type { RepresentativeQuery } from '@/types/workdayQuery';
import { DEFAULT_REPRESENTATIVE_QUERY } from '@/utils/workdayQuery';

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

  /** Читает расписание выбранного представителя и порядок остановок. */
  async getSchedule(id: string, signal?: AbortSignal): Promise<Schedule> {
    const response = await readWithClock(
      `/couriers/${encodeURIComponent(id)}/schedule`,
      scheduleSchema,
      signal,
    );

    return {
      date: response.date,
      representative: mapRepresentative(response.courier),
      shiftStart: formatModelTime(response.courier.shift_start),
      shiftEnd: formatModelTime(response.courier.shift_end),
      route: response.route ? mapRoute(response.route) : null,
      visits: response.orders.map(mapOrder),
      offices: response.offices.map(mapOffice),
    };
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

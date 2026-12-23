import type { ScheduleDto } from '../dto/scheduleDto';
import { mapRepresentative } from './couriers';
import { mapOffice } from './offices';
import { mapOrder } from './orders';
import { mapRoute } from './routes';
import { formatModelTime } from '@/utils/date';
import type { Schedule } from '@/types/workdayApi';

export function mapSchedule(response: ScheduleDto): Schedule {
  const route = response.route ? mapRoute(response.route) : null;
  const positions = new Map(route?.visitIds.map((id, index) => [id, index]));
  const visits = response.orders.map(mapOrder);

  visits.sort(
    (a, b) => (positions.get(a.id) ?? visits.length) - (positions.get(b.id) ?? visits.length),
  );

  return {
    date: response.date,
    representative: mapRepresentative(response.courier),
    shiftStart: formatModelTime(response.courier.shift_start),
    shiftEnd: formatModelTime(response.courier.shift_end),
    route,
    visits,
    offices: response.offices.map(mapOffice),
  };
}

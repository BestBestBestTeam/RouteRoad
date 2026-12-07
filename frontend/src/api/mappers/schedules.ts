import type { ScheduleDto } from '../dto/scheduleDto';
import { mapRepresentative } from './couriers';
import { mapOffice } from './offices';
import { mapOrder } from './orders';
import { mapRoute } from './routes';
import { formatModelTime } from '@/utils/date';
import type { Schedule } from '@/types/workdayApi';

export function mapSchedule(response: ScheduleDto): Schedule {
  return {
    date: response.date,
    representative: mapRepresentative(response.courier),
    shiftStart: formatModelTime(response.courier.shift_start),
    shiftEnd: formatModelTime(response.courier.shift_end),
    route: response.route ? mapRoute(response.route) : null,
    visits: response.orders.map(mapOrder),
    offices: response.offices.map(mapOffice),
  };
}

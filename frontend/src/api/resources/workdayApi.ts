import { workdaySchema, mapSchema } from '../dto';
import { readWithClock } from '../read';
import { startOperation } from '../operations';
import { mapOffice, mapRoute, mapStatus } from '../mappers';
import { formatInitials } from '@/utils/profile';
import { formatVisitNumber } from '@/utils/visitNumber';
import type {
  WorkdaySummary,
  WorkdayMapData,
  ApiCommand,
  PlanningAlgorithm,
} from '@/types/workdayApi';

export const workdayResourceApi = {
  /** Читает общую сводку; сервер считает её по всему дню. */
  async getWorkday(signal?: AbortSignal): Promise<WorkdaySummary> {
    const response = await readWithClock('/workday', workdaySchema, signal);

    return {
      date: response.date,
      counts: {
        total: response.counts.orders_total,
        assigned: response.counts.orders_assigned,
        completed: response.counts.orders_completed,
        attention: response.counts.open_alerts,
      },
      representativesCount: response.counts.couriers_total,
      hasRoutes: response.has_routes,
      algorithm: response.algorithm,
      offices: response.offices.map(mapOffice),
    };
  },

  /** Получает все точки карты отдельным срезом, без обхода страниц заявок. */
  async getMap(signal?: AbortSignal): Promise<WorkdayMapData> {
    const response = await readWithClock('/workday/map', mapSchema, signal);

    return {
      visits: response.orders.map((order) => ({
        id: order.id,
        number: formatVisitNumber(order.number),
        client: order.client_name,
        address: order.address,
        location: { lat: order.lat, lon: order.lon },
        status: mapStatus(order.day_status),
      })),
      representatives: response.couriers.map((courier) => ({
        id: courier.id,
        name: courier.name,
        shortName: courier.name,
        initials: formatInitials(courier.name),
        tone: 'yellow',
      })),
      routes: response.routes.map(mapRoute),
      offices: response.offices.map(mapOffice),
      alerts: response.alerts.map((alert) => ({
        id: alert.id,
        orderIds: alert.order_ids,
        representativeId: alert.courier_id,
      })),
    };
  },

  /** Загрузка сценария и построение плана остаются разными командами. */
  loadRequests: (date: string, command: ApiCommand, signal?: AbortSignal) =>
    startOperation('/demo/scenarios', { date }, command, signal),

  /** Ждёт подтверждённой активации плана, а не только окончания Python-расчёта. */
  buildRoutes: (
    date: string,
    algorithm: PlanningAlgorithm,
    command: ApiCommand,
    signal?: AbortSignal,
  ) => startOperation('/planning-jobs', { date, algorithm }, command, signal),

  /** Возвращает завершённую операцию сброса; свежие GET определят новое поколение. */
  reset: (command: ApiCommand, signal?: AbortSignal) =>
    startOperation('/demo/reset', undefined, command, signal),
};

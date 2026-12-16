import type { OrderDto } from '../dto/orderDto';
import type { Visit } from '@/types/workday';
import { formatModelTime } from '@/utils/date';
import { formatVisitNumber, formatVisitReferences } from '@/utils/visitNumber';

/** Форматируем время для экрана, сохраняя исходные timestamps и версию для команд. */
export function mapStatus(status: OrderDto['status']): Visit['status'] {
  return status.toLowerCase().replaceAll('_', '-') as Visit['status'];
}

export function mapOrder(order: OrderDto): Visit {
  return {
    id: order.id,
    version: order.version,
    availableActions: order.available_actions,
    windowFrom: order.window_from,
    windowTo: order.window_to,
    serviceDate: order.service_date,
    number: formatVisitNumber(order.number),
    client: order.client_name,
    address: order.address,
    district: order.district ?? '',
    location: { lat: order.lat, lon: order.lon },
    time: formatModelTime(order.window_from),
    endTime: formatModelTime(order.window_to),
    duration: order.service_duration_s / 60,
    representativeId: order.assignment?.courier_id ?? null,
    status: mapStatus(order.day_status),
    product: order.product,
    assignment: order.assignment
      ? {
          representativeName: order.assignment.courier_name,
          reasonCode: order.assignment.reason_code,
          reasonText: formatVisitReferences(order.assignment.reason_text),
          assignedAt: order.assignment.created_at,
          assignedBy: order.assignment.actor.name,
        }
      : null,
  };
}

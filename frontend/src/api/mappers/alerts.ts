import type { AlertDto } from '../dto/alertDto';
import type { WorkdayAlert } from '@/types/workday';

/** Решение по группе и решения по отдельным заявкам отображаются независимо. */
export function mapAlert(alert: AlertDto): WorkdayAlert {
  return {
    id: alert.id,
    orderIds: alert.order_ids,
    orders: alert.orders.map((alertOrder) => ({
      orderId: alertOrder.order_id,
      status: alertOrder.status,
      resolution: alertOrder.resolution
        ? {
            resolvedAt: alertOrder.resolution.at,
            actor: alertOrder.resolution.actor,
            reason: alertOrder.resolution.reason,
          }
        : null,
    })),
    availableActions: alert.available_actions,
    representativeId: alert.courier_id,
    kind: alert.kind,
    severity: alert.severity,
    status: alert.status,
    title: alert.title,
    reasonCode: alert.reason_code,
    reasonText: alert.reason_text,
    impact: alert.impact,
    createdAt: alert.created_at,
    deadlineAt: alert.deadline_at,
    resolution: alert.resolution
      ? {
          resolvedAt: alert.resolution.at,
          actor: alert.resolution.actor,
          reason: alert.resolution.reason,
        }
      : null,
  };
}

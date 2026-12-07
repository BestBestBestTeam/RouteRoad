import type { CourierDto } from '../dto/courierDto';
import type { Representative } from '@/types/workday';
import { formatInitials } from '@/utils/profile';

/** Инициалы и короткое имя — оформление; загрузка и доступность приходят из API. */
export function mapRepresentative(courier: CourierDto): Representative {
  return {
    id: courier.id,
    name: courier.name,
    login: courier.login,
    shortName: courier.name
      .split(' ')
      .map((namePart, index) => (index ? namePart.charAt(0) + '.' : namePart))
      .join(' '),
    initials: formatInitials(courier.name),
    tone: 'yellow',
    completed: courier.completed_orders,
    total: courier.total_orders,
    needsHelp: courier.open_alert_count > 0,
    isAvailable: courier.is_available,
    availableActions: courier.available_actions,
  };
}

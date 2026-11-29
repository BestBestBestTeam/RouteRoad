import type { UserDto } from '../dto/sessionDto';
import type { SessionUser } from '@/types/session';
import { formatInitials } from '@/utils/profile';

/** CSRF-токен остаётся внутри HTTP-клиента и не попадает в UI-модель пользователя. */
export function mapUser(user: UserDto): SessionUser {
  return {
    id: user.id,
    name: user.name,
    role: user.role,
    representativeId: user.courier_id,
    initials: formatInitials(user.name),
  };
}

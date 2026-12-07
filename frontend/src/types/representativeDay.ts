import type { SessionUser } from './session';
import type { Schedule } from './workdayApi';

export interface RepresentativeDay {
  user: SessionUser;
  schedule?: Schedule;
  loading: boolean;
  error?: string;
  retry: () => void;
  savedAt?: number;
}

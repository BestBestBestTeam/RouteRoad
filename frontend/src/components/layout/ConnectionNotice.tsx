import { useNetworkOnline } from '@/hooks/useNetworkOnline';
import { useLocation } from 'react-router';
import { offlineReadingEnabled } from '@/config/pwa';

export function ConnectionNotice() {
  const online = useNetworkOnline();
  const { pathname } = useLocation();

  return online || (offlineReadingEnabled && pathname.startsWith('/representative')) ? null : (
    <p role="status" className="sticky top-0 z-50 bg-accent-soft p-3 text-center text-sm">
      Нет соединения. Отправка приостановлена, показанные данные могут быть неактуальны.
    </p>
  );
}

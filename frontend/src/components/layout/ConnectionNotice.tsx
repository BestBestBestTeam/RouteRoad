import { useSyncExternalStore } from 'react';

function subscribe(notify: () => void) {
  window.addEventListener('online', notify);
  window.addEventListener('offline', notify);

  return () => {
    window.removeEventListener('online', notify);
    window.removeEventListener('offline', notify);
  };
}

export function ConnectionNotice() {
  const online = useSyncExternalStore(subscribe, () => navigator.onLine);

  return online ? null : (
    <p role="status" className="sticky top-0 z-50 bg-accent-soft p-3 text-center text-sm">
      Нет соединения. Отправка приостановлена, показанные данные могут быть неактуальны.
    </p>
  );
}

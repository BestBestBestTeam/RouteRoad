import { useEffect, useSyncExternalStore } from 'react';
import { Navigate, Outlet } from 'react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { errorMessage, isNetworkError } from '@/api/errors';
import { mapSchedule } from '@/api/mappers/schedules';
import { useSchedule } from '@/hooks/useWorkdayQueries';
import { useSession } from '@/hooks/useSession';
import { useNetworkOnline } from '@/hooks/useNetworkOnline';
import { RouteFeedback } from '@/components/layout/RouteFeedback';
import { EmptyState } from '@/components/ui/EmptyState';
import { offlineReadingEnabled } from '@/config/pwa';
import {
  readRepresentativeSnapshot,
  snapshotRevision,
  subscribeToSnapshotInvalidation,
} from '@/offline/representativeSnapshot';
import type { RepresentativeDay } from '@/types/representativeDay';

export function RepresentativeRoute() {
  const session = useSession();
  const user = session.data;
  const online = useNetworkOnline();
  const client = useQueryClient();
  const schedule = useSchedule(
    undefined,
    user?.role === 'representative' &&
      (!offlineReadingEnabled || (online && !session.isFetching && !session.isError)),
  );
  const canReadSnapshot = offlineReadingEnabled && user !== null && user?.role !== 'dispatcher';
  const connectionLost = !online || isNetworkError(session.error) || isNetworkError(schedule.error);
  const revision = useSyncExternalStore(subscribeToSnapshotInvalidation, snapshotRevision);
  const snapshot = useQuery({
    queryKey: ['offline', 'representative', revision],
    queryFn: readRepresentativeSnapshot,
    enabled: canReadSnapshot && connectionLost,
    networkMode: 'always',
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  });
  const { refetch: refetchSession } = session;

  useEffect(() => {
    if (!offlineReadingEnabled) {
      return;
    }

    // После возврата сети сначала заново проверяем владельца сессии.
    function reconnect() {
      void refetchSession({ cancelRefetch: false }).then(({ data, isSuccess }) => {
        if (isSuccess && data?.role === 'representative') {
          void client.invalidateQueries({ queryKey: ['workday', data.id, 'schedule'] });
        }
      });
    }

    window.addEventListener('online', reconnect);

    return () => window.removeEventListener('online', reconnect);
  }, [client, refetchSession]);

  // При перепроверке сессии оставляем открытым уже показанный снимок.
  if (canReadSnapshot && (connectionLost || (session.isFetching && snapshot.data))) {
    if (snapshot.isPending) {
      return (
        <RouteFeedback
          loading
          loadingMessage="Открываем сохранённое расписание…"
          retry={() => void snapshot.refetch()}
        />
      );
    }

    const stored = snapshot.data;

    if (!stored || (user && stored.user.id !== user.id)) {
      return (
        <main className="mx-auto max-w-lg p-6">
          <EmptyState
            title="Офлайн · расписание не сохранено"
            description="Подключитесь к интернету, войдите и откройте свой рабочий день."
          />
        </main>
      );
    }

    const day: RepresentativeDay = {
      user: stored.user,
      schedule: mapSchedule(stored.schedule),
      loading: false,
      retry: () => void refetchSession(),
      savedAt: stored.savedAt,
    };

    return <Outlet context={day} />;
  }

  if (session.isPending || session.isError) {
    return (
      <RouteFeedback
        loading={session.isPending}
        error={errorMessage(session.error)}
        retry={() => void refetchSession()}
      />
    );
  }

  if (!user) {
    return <Navigate to="/login" replace />;
  }

  if (user.role !== 'representative') {
    return <Navigate to="/403" replace />;
  }

  const day: RepresentativeDay = {
    user,
    schedule: schedule.data,
    loading: schedule.isLoading,
    error: errorMessage(schedule.error),
    retry: () => void schedule.refetch(),
  };

  return <Outlet context={day} />;
}

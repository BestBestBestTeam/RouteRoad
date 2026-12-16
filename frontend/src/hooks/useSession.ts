import type { LoginCredentials } from '@/types/session';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { sessionApi } from '@/api/sessionApi';
import { clearApiContext } from '@/api/http';
import { useWorkdayStore } from '@/stores/workdayStore';
import { cancelWorkdayCommands } from '@/api/commandLifecycle';
import { offlineReadingEnabled } from '@/config/pwa';
import {
  clearRepresentativeSnapshot,
  discardSnapshotForOtherUser,
} from '@/offline/representativeSnapshot';

export const sessionKey = ['session'] as const;
export function useSession(enabled = true) {
  return useQuery({
    queryKey: sessionKey,
    enabled,
    queryFn: async ({ signal }) => {
      const user = await sessionApi.me(signal);

      if (offlineReadingEnabled && !signal.aborted) {
        if (user) {
          await discardSnapshotForOtherUser(user);
        } else {
          await clearRepresentativeSnapshot();
        }
      }

      return user;
    },
    networkMode: offlineReadingEnabled ? 'always' : 'online',
    // В офлайне открытие новой страницы не должно снова запускать неудавшуюся проверку.
    retryOnMount: !offlineReadingEnabled,
    refetchOnReconnect: offlineReadingEnabled ? 'always' : true,
    staleTime: 60_000,
    retry: false,
  });
}

export function useLogin() {
  const client = useQueryClient();

  return useMutation({
    mutationFn: (credentials: LoginCredentials) => sessionApi.login(credentials),
    onSuccess: async (user) => {
      cancelWorkdayCommands();
      await client.cancelQueries();

      if (offlineReadingEnabled) {
        await clearRepresentativeSnapshot();
      }

      client.removeQueries({ queryKey: ['workday'] });
      useWorkdayStore.getState().resetUi();
      client.setQueryData(sessionKey, user);
    },
  });
}

export function useLogout() {
  const client = useQueryClient();

  return useMutation({
    mutationFn: sessionApi.logout,
    onSuccess: async () => {
      cancelWorkdayCommands();
      await client.cancelQueries();

      if (offlineReadingEnabled) {
        await clearRepresentativeSnapshot();
      }

      // Оставляем активную подписку на сессию, чтобы маршрутизатор увидел выход.
      client.removeQueries({ predicate: (query) => query.queryKey[0] !== sessionKey[0] });
      client.getMutationCache().clear();
      clearApiContext();
      useWorkdayStore.getState().resetUi();
      client.setQueryData(sessionKey, null);
    },
  });
}

export function useUpdateProfile() {
  const client = useQueryClient();

  return useMutation({
    mutationFn: sessionApi.updateProfile,
    onSuccess: async (user) => {
      await client.cancelQueries({ queryKey: sessionKey });
      client.setQueryData(sessionKey, user);
    },
  });
}

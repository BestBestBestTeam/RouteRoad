import type { LoginCredentials } from '@/types/session';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { sessionApi } from '@/api/sessionApi';
import { clearApiContext } from '@/api/http';
import { useWorkdayStore } from '@/stores/workdayStore';
import { cancelWorkdayCommands } from '@/api/commandLifecycle';

export const sessionKey = ['session'] as const;
export function useSession() {
  return useQuery({
    queryKey: sessionKey,
    queryFn: ({ signal }) => sessionApi.me(signal),
    staleTime: 60_000,
    retry: false,
  });
}

export function useLogin() {
  const client = useQueryClient();

  return useMutation({
    mutationFn: async (credentials: LoginCredentials) => {
      clearApiContext();

      return sessionApi.login(credentials);
    },
    onSuccess: async (user) => {
      cancelWorkdayCommands();
      await client.cancelQueries();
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
      client.clear();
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

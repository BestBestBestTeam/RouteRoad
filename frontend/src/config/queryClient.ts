import { QueryClient } from '@tanstack/react-query';
import { ApiError } from '@/api/http';
import { apiConfig } from './api';

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      gcTime: 5 * 60_000,
      retry: (count, error) =>
        !apiConfig.mocking &&
        count < 1 &&
        error instanceof ApiError &&
        (error.status === 0 || (error.status >= 500 && error.code !== 'INVALID_RESPONSE')),
      refetchOnWindowFocus: true,
    },
    mutations: { retry: false },
  },
});

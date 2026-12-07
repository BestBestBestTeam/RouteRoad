import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { AppRouter } from '@/routes/index';
import { QueryClientProvider } from '@tanstack/react-query';
import { queryClient } from '@/config/queryClient';
import { apiConfig } from '@/config/api';
import { clearApiContext, setScenarioChangedHandler, setUnauthorizedHandler } from '@/api/http';
import { cancelWorkdayCommands } from '@/api/commandLifecycle';
import { useWorkdayStore } from '@/stores/workdayStore';
import { offlineReadingEnabled } from '@/config/pwa';
import { clearRepresentativeSnapshot } from '@/offline/representativeSnapshot';
import '@fontsource-variable/inter';
import 'leaflet/dist/leaflet.css';
import '@/styles/global.css';

const root = document.getElementById('root');

if (!root) {
  throw new Error('Не найден корневой элемент приложения');
}

setUnauthorizedHandler(() => {
  if (offlineReadingEnabled) {
    void clearRepresentativeSnapshot();
  }

  cancelWorkdayCommands();
  void queryClient.cancelQueries();
  queryClient.removeQueries({ queryKey: ['workday'] });
  clearApiContext();
  useWorkdayStore.getState().resetUi();
  queryClient.setQueryData(['session'], null);
});
setScenarioChangedHandler(() => {
  if (offlineReadingEnabled) {
    void clearRepresentativeSnapshot();
  }

  cancelWorkdayCommands();
  useWorkdayStore.getState().resetUi();
  void queryClient
    .cancelQueries({ queryKey: ['workday'] })
    .then(() => queryClient.resetQueries({ queryKey: ['workday'] }));
});

async function start(container: HTMLElement) {
  if (apiConfig.mocking) {
    const { startMockApi } = await import('@/api/mock/browser');

    await startMockApi();
  } else if (import.meta.env.DEV && 'serviceWorker' in navigator) {
    const registrations = await navigator.serviceWorker.getRegistrations();

    for (const registration of registrations) {
      const worker = registration.active ?? registration.waiting ?? registration.installing;

      if (worker && new URL(worker.scriptURL).pathname === '/mockServiceWorker.js') {
        await registration.unregister();
      }
    }
  }

  createRoot(container).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <AppRouter />
      </QueryClientProvider>
    </StrictMode>,
  );
}

void start(root).catch((error: unknown) => {
  root.setAttribute('role', 'alert');
  root.textContent = `Не удалось запустить приложение: ${error instanceof Error ? error.message : String(error)}`;
});

import { QueryFeedback } from '@/components/ui/QueryControls';

type Props = {
  loading: boolean;
  error?: string;
  retry: () => void;
  loadingMessage?: string;
};

export function RouteFeedback({
  loading,
  error,
  retry,
  loadingMessage = 'Проверяем сессию…',
}: Props) {
  return (
    <main className="grid min-h-dvh place-items-center px-5 py-6 text-center">
      <QueryFeedback
        loading={loading}
        error={error}
        retry={retry}
        loadingMessage={loadingMessage}
      />
    </main>
  );
}

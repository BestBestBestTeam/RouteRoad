import { Navigate, Outlet } from 'react-router';
import { useSession } from '@/hooks/useSession';
import { errorMessage } from '@/api/http';
import { QueryFeedback } from '@/components/ui/QueryControls';

export function ProtectedRoute({ role }: { role: 'dispatcher' | 'representative' }) {
  const session = useSession();

  if (session.isPending || session.isError) {
    return (
      <main className="mx-auto max-w-lg p-6">
        <QueryFeedback
          loading={session.isPending}
          error={errorMessage(session.error)}
          retry={() => void session.refetch()}
          loadingMessage="Проверяем сессию…"
        />
      </main>
    );
  }

  if (!session.data) {
    return <Navigate to="/login" replace />;
  }

  if (session.data.role !== role) {
    return <Navigate to="/403" replace />;
  }

  return <Outlet />;
}

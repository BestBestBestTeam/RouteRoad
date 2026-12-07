import { Navigate, Outlet } from 'react-router';
import { useSession } from '@/hooks/useSession';
import { errorMessage } from '@/api/http';
import { RouteFeedback } from '@/components/layout/RouteFeedback';

export function ProtectedRoute({ role }: { role: 'dispatcher' | 'representative' }) {
  const session = useSession();

  if (session.isPending || session.isError) {
    return (
      <RouteFeedback
        loading={session.isPending}
        error={errorMessage(session.error)}
        retry={() => void session.refetch()}
      />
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

import { BrowserRouter, Navigate, Route, Routes } from 'react-router';
import { useSession } from '@/hooks/useSession';
import LoginPage from '@/pages/LoginPage';
import DashboardPage from '@/pages/dispatcher/DashboardPage';
import RequestsPage from '@/pages/dispatcher/RequestsPage';
import RepresentativesPage from '@/pages/dispatcher/RepresentativesPage';
import AlertsPage from '@/pages/dispatcher/AlertsPage';
import HistoryPage from '@/pages/dispatcher/HistoryPage';
import SchedulePage from '@/pages/representative/SchedulePage';
import RoutePage from '@/pages/representative/RoutePage';
import ProfilePage from '@/pages/representative/ProfilePage';
import MeetingPage from '@/pages/representative/MeetingPage';
import StatusPage from '@/pages/StatusPage';
import { ProtectedRoute } from '@/routes/ProtectedRoute';
import { RepresentativeRoute } from '@/routes/RepresentativeRoute';
import { DispatcherLayout } from '@/components/layout/DispatcherLayout';
import { RepresentativeLayout } from '@/components/layout/RepresentativeLayout';
import { ConnectionNotice } from '@/components/layout/ConnectionNotice';
import { RouteFeedback } from '@/components/layout/RouteFeedback';
import { offlineReadingEnabled } from '@/config/pwa';
import { errorMessage, isNetworkError } from '@/api/errors';
import { useNetworkOnline } from '@/hooks/useNetworkOnline';

function RoleHome() {
  const session = useSession();
  const online = useNetworkOnline();

  if (
    offlineReadingEnabled &&
    session.data !== null &&
    session.data?.role !== 'dispatcher' &&
    (!online || isNetworkError(session.error))
  ) {
    return <Navigate to="/representative" replace />;
  }

  if (session.isPending || session.isError) {
    return (
      <RouteFeedback
        loading={session.isPending}
        error={errorMessage(session.error)}
        retry={() => void session.refetch()}
      />
    );
  }

  return <Navigate to={session.data ? `/${session.data.role}` : '/login'} replace />;
}

export function AppRouter() {
  return (
    <BrowserRouter>
      <ConnectionNotice />
      <Routes>
        <Route path="/" element={<RoleHome />} />
        <Route path="/login" element={<LoginPage />} />
        <Route element={<ProtectedRoute role="dispatcher" />}>
          <Route path="/dispatcher" element={<DispatcherLayout />}>
            <Route index element={<DashboardPage />} />
            <Route path="requests" element={<RequestsPage />} />
            <Route path="representatives" element={<RepresentativesPage />} />
            <Route path="alerts" element={<AlertsPage />} />
            <Route path="history" element={<HistoryPage />} />
          </Route>
        </Route>
        <Route element={<RepresentativeRoute />}>
          <Route path="/representative" element={<RepresentativeLayout />}>
            <Route index element={<SchedulePage />} />
            <Route path="route" element={<RoutePage />} />
            <Route path="profile" element={<ProfilePage />} />
            <Route path="visits/:orderId" element={<MeetingPage />} />
          </Route>
        </Route>
        <Route path="/403" element={<StatusPage forbidden />} />
        <Route path="*" element={<StatusPage />} />
      </Routes>
    </BrowserRouter>
  );
}

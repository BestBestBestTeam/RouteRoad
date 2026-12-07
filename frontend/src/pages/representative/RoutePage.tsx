import { useNavigate } from 'react-router';
import { useRepresentativeDay } from '@/hooks/useRepresentativeDay';
import { WorkdayMap } from '@/components/map/WorkdayMap';
import { EmptySchedule } from '@/components/representative/EmptySchedule';
import { RouteStops } from '@/components/representative/RouteStops';
import { QueryFeedback } from '@/components/ui/QueryControls';
import { formatServiceDate } from '@/utils/date';

export default function RoutePage() {
  const navigate = useNavigate();
  const day = useRepresentativeDay();
  const data = day.schedule;
  const offline = day.savedAt !== undefined;

  return (
    <section className="px-5 py-6 md:px-8">
      <h1 className="text-[28px] font-semibold tracking-tight">Мой маршрут</h1>
      <QueryFeedback loading={day.loading} error={day.error} retry={day.retry} />
      {data && (
        <>
          <p className="mt-3 text-xs text-muted">{formatServiceDate(data.date)} · Новосибирск</p>
          {!data.route ? (
            <EmptySchedule title="Маршрут ещё не построен" offline={offline} />
          ) : (
            <div
              className={
                offline
                  ? 'mt-6 max-w-3xl'
                  : 'mt-6 grid gap-6 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)] lg:items-start'
              }
            >
              {!offline && (
                <div className="min-w-0 lg:sticky lg:top-6">
                  <WorkdayMap
                    visits={data.visits}
                    routes={[data.route]}
                    offices={data.offices}
                    selectedRepresentativeId={data.representative.id}
                    onOpenVisit={(id) => navigate(`/representative/visits/${id}`)}
                    className="h-[280px] md:h-[440px]"
                    label="Карта моего маршрута"
                  />
                  {data.route.geometry && data.route.geometryKind === 'straight' && (
                    <p className="mt-2 text-xs text-muted">
                      Линии соединяют остановки по порядку. Дорожная геометрия не рассчитана.
                    </p>
                  )}
                </div>
              )}
              <RouteStops stops={data.route.stops} visits={data.visits} offices={data.offices} />
            </div>
          )}
        </>
      )}
    </section>
  );
}

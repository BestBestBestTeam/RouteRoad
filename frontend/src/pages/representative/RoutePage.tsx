import { Link, useNavigate } from 'react-router';
import { useSchedule } from '@/hooks/useWorkdayQueries';
import { errorMessage } from '@/api/http';
import { VisitStatusBadge } from '@/components/workday/VisitStatusBadge';
import { WorkdayMap } from '@/components/map/WorkdayMap';
import { EmptySchedule } from '@/components/representative/EmptySchedule';
import { QueryFeedback } from '@/components/ui/QueryControls';
import { formatServiceDate } from '@/utils/date';
import { formatModelTime } from '@/utils/date';

export default function RoutePage() {
  const navigate = useNavigate();
  const result = useSchedule();
  const data = result.data;

  return (
    <section className="px-5 py-6 md:px-8">
      <h1 className="text-[28px] font-semibold tracking-tight">Мой маршрут</h1>
      <QueryFeedback
        loading={result.isLoading}
        error={errorMessage(result.error)}
        retry={() => void result.refetch()}
      />
      {data && (
        <>
          <p className="mt-3 text-xs text-muted">{formatServiceDate(data.date)} · Новосибирск</p>
          {!data.route ? (
            <EmptySchedule title="Маршрут ещё не построен" />
          ) : (
            <div className="mt-5 md:grid md:grid-cols-[minmax(0,1.2fr)_minmax(280px,1fr)] md:items-start md:gap-6">
              <div className="min-w-0 md:sticky md:top-6">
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
              <section className="mt-6 md:mt-0">
                <h2 className="text-lg font-semibold">Остановки маршрута</h2>
                <ol className="mt-4 space-y-3">
                  {data.route.stops.map((stop, index) => {
                    const visit = data.visits.find((v) => v.id === stop.orderId);
                    const office = data.offices.find((o) => o.id === stop.officeId);

                    return (
                      <li key={index} className="rounded-xl border border-line p-3">
                        {stop.type === 'ORDER' && visit ? (
                          <Link
                            to={`/representative/visits/${visit.id}`}
                            className="block rounded-lg hover:bg-canvas"
                          >
                            <h3 className="font-semibold">
                              {index + 1}. {formatModelTime(stop.arrivalEta)} · Встреча #
                              {visit.number}
                            </h3>
                            <p className="my-2 text-sm text-muted">{visit.address}</p>
                            <VisitStatusBadge visit={visit} />
                          </Link>
                        ) : (
                          <>
                            <h3 className="text-sm font-semibold">
                              {index + 1}. {formatModelTime(stop.arrivalEta)} ·{' '}
                              {stop.type === 'OFFICE'
                                ? (office?.name ?? 'Офис')
                                : 'Остановка маршрута'}
                            </h3>
                            <p className="mt-2 text-xs text-muted">
                              {office?.address ?? 'Подробности остановки пока недоступны.'}
                            </p>
                          </>
                        )}
                      </li>
                    );
                  })}
                </ol>
              </section>
            </div>
          )}
        </>
      )}
    </section>
  );
}

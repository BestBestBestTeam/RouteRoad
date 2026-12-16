import { Link, useNavigate, useParams } from 'react-router';
import { useRepresentativeDay } from '@/hooks/useRepresentativeDay';
import { useVisitDetails } from '@/hooks/useVisitDetails';
import { QueryFeedback } from '@/components/ui/QueryControls';
import { VisitStatusBadge } from '@/components/workday/VisitStatusBadge';
import { Avatar } from '@/components/ui/Avatar';
import { Icon } from '@/components/ui/Icon';
import { WorkdayMap } from '@/components/map/WorkdayMap';
import { isActiveVisit, isRefusedVisit } from '@/utils/workday';
import { VisitActionPanel } from '@/components/representative/VisitActionPanel';

export default function MeetingPage() {
  const { orderId } = useParams<{ orderId: string }>();
  const navigate = useNavigate();
  const day = useRepresentativeDay();
  const user = day.user;
  const offline = day.savedAt !== undefined;
  const result = useVisitDetails(orderId ?? null, !offline);
  const visits = day.schedule?.visits ?? [];
  const routes = day.schedule?.route ? [day.schedule.route] : [];
  const alerts = offline ? [] : (result.details?.alerts ?? []);
  const visit = offline ? visits.find((item) => item.id === orderId) : result.details?.visit;

  if (!visit) {
    return (
      <section className="p-5">
        <Link to="/representative" className="inline-flex min-h-11 items-center">
          Мой день
        </Link>
        {offline ? (
          <p className="mt-4 text-sm text-muted">Этой встречи нет в сохранённом расписании.</p>
        ) : (
          <QueryFeedback
            loading={result.loading}
            error={result.error}
            retry={result.refetch}
            loadingMessage="Загружаем встречу…"
          />
        )}
      </section>
    );
  }

  if (!user.representativeId || visit.representativeId !== user.representativeId) {
    return (
      <section className="px-5 pt-6 pb-6">
        <Link
          to="/representative"
          className="inline-flex min-h-11 items-center gap-2 rounded-xl text-sm"
        >
          <Icon name="back" />
          Мой день
        </Link>
        <h1 className="mt-6 text-2xl font-semibold">Встреча недоступна</h1>
        <p className="mt-3 text-sm leading-relaxed text-muted">
          Эта встреча не назначена вам. Выберите встречу из своего расписания.
        </p>
      </section>
    );
  }

  const orderIds = routes[0]?.visitIds ?? [];
  const position = orderIds.indexOf(visit.id);
  const priorOrderIds = new Set(orderIds.slice(0, Math.max(0, position)));
  const previous = visits.find(
    (item) => priorOrderIds.has(item.id) && isActiveVisit(item) && !isRefusedVisit(item),
  );
  const clientInitials = visit.client
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part.charAt(0))
    .join('');

  return (
    <section className="px-5 pt-6 pb-6 md:px-8" aria-labelledby="visit-heading">
      <header className="flex items-center gap-4">
        <Link
          to="/representative"
          aria-label="Вернуться к моему дню"
          className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-canvas"
        >
          <Icon name="back" />
        </Link>
        <h1 id="visit-heading" className="text-[20px] font-semibold tracking-[-0.3px]">
          {position >= 0 ? `Встреча ${position + 1} по маршруту` : 'Встреча'}
        </h1>
      </header>

      <div className="mt-5 flex items-center justify-between gap-3">
        {isRefusedVisit(visit) ? (
          <span className="text-xs font-medium text-danger">Отказ принят</span>
        ) : (
          <VisitStatusBadge visit={visit} />
        )}
        <p className="text-[11px] text-muted">
          Окно {visit.time}–{visit.endTime}
        </p>
      </div>

      <div
        className={
          offline
            ? 'mt-5'
            : 'md:mt-5 md:grid md:grid-cols-[minmax(0,1.2fr)_minmax(280px,1fr)] md:items-start md:gap-6'
        }
      >
        {!offline && (
          <WorkdayMap
            className="mt-4 h-[260px] rounded-xl md:mt-0 md:h-[480px]"
            visits={visits.filter((item) => item.representativeId === user.representativeId)}
            routes={routes.filter((item) => item.representativeId === user.representativeId)}
            offices={day.schedule?.offices}
            selectedRepresentativeId={user.representativeId}
            selectedVisitId={visit.id}
            refusedVisitIds={visits.filter(isRefusedVisit).map((item) => item.id)}
            alertVisitIds={alerts
              .filter((alert) => alert.status === 'open')
              .flatMap((alert) =>
                alert.orders
                  .filter((item) => item.status === 'pending')
                  .map((item) => item.orderId),
              )}
            onOpenVisit={(id) => {
              if (
                visits.some(
                  (item) => item.id === id && item.representativeId === user.representativeId,
                )
              ) {
                navigate(`/representative/visits/${id}`);
              }
            }}
            label={`Карта встречи: ${visit.address}`}
          />
        )}

        <div>
          <h2 className="mt-5 text-[22px] font-semibold leading-snug tracking-[-0.4px] md:mt-0">
            {visit.address}
          </h2>
          <p className="mt-2 text-[12px] leading-relaxed text-muted">{visit.district}</p>

          <section
            className="mt-5 flex min-h-[83px] items-center gap-3 rounded-2xl bg-canvas px-4 py-4"
            aria-label="Информация о клиенте"
          >
            <Avatar initials={clientInitials} tone="gray" className="size-10" />
            <div className="min-w-0 flex-1">
              <h3 className="text-[16px] font-semibold">{visit.client}</h3>
              <p className="mt-1 text-[12px] text-muted">{visit.product}</p>
            </div>
          </section>

          <dl className="mt-5 grid grid-cols-2 gap-3">
            <div className="rounded-[14px] bg-canvas px-3.5 py-3.5">
              <dt className="text-[11px] text-muted">Временное окно</dt>
              <dd className="mt-2 text-[16px] font-semibold tracking-[-0.3px]">
                {visit.time}–{visit.endTime}
              </dd>
            </div>
            <div className="rounded-[14px] bg-canvas px-3.5 py-3.5">
              <dt className="text-[11px] text-muted">Длительность</dt>
              <dd className="mt-2 text-[16px] font-semibold">{visit.duration} минут</dd>
            </div>
          </dl>

          <QueryFeedback loading={day.loading} error={day.error} retry={day.retry} />
          {!offline && result.error && (
            <QueryFeedback loading={false} error={result.error} retry={result.refetch} />
          )}
          {!offline && !result.error && (
            <VisitActionPanel key={visit.id} visit={visit} previous={previous} />
          )}
          <p className="mt-5 text-xs text-muted">Заявка {visit.number}</p>
        </div>
      </div>
    </section>
  );
}

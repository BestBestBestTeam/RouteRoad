import { Link } from 'react-router';
import { Icon } from '@/components/ui/Icon';
import { VisitStatusBadge } from '@/components/workday/VisitStatusBadge';
import type { Office, RoutePlan, Visit } from '@/types/workday';
import { isRefusedVisit } from '@/utils/workday';
import { formatModelTime } from '@/utils/date';

type Props = {
  stops: RoutePlan['stops'];
  visits: Visit[];
  offices: Office[];
};

const rowClass = 'grid items-start gap-3 rounded-2xl border border-line p-4';

export function RouteStops({ stops, visits, offices }: Props) {
  const visitsById = new Map(visits.map((visit) => [visit.id, visit]));
  const visitPositions = new Map(
    stops.filter((stop) => stop.type === 'ORDER').map((stop, index) => [stop.orderId, index + 1]),
  );
  const officesById = new Map(offices.map((office) => [office.id, office]));

  return (
    <section aria-labelledby="route-stops-heading">
      <h2 id="route-stops-heading" className="text-lg font-semibold">
        Остановки маршрута
      </h2>
      <ol className="mt-4 grid gap-2.5">
        {stops.map((stop, index) => {
          const visit = stop.type === 'ORDER' && stop.orderId ? visitsById.get(stop.orderId) : null;
          const office =
            stop.type === 'OFFICE' && stop.officeId ? officesById.get(stop.officeId) : null;
          const number = (
            <span className="grid size-8 place-items-center rounded-lg bg-canvas text-xs font-semibold tabular-nums text-muted">
              {stop.type === 'ORDER' ? visitPositions.get(stop.orderId) : 'О'}
            </span>
          );
          const time = (
            <time dateTime={stop.arrivalEta} className="text-sm font-medium tabular-nums">
              {formatModelTime(stop.arrivalEta)}
            </time>
          );

          return (
            <li key={index}>
              {visit ? (
                <Link
                  to={`/representative/visits/${visit.id}`}
                  className={`${rowClass} group grid-cols-[auto_minmax(0,1fr)_auto] bg-white transition-colors hover:border-accent hover:bg-accent-soft/45 focus-visible:border-accent focus-visible:bg-accent-soft/45`}
                >
                  {number}
                  <div className="min-w-0">
                    <h3 className="wrap-break-word text-sm font-semibold sm:text-base">
                      {visit.address}
                    </h3>
                    <p className="mt-1 wrap-break-word text-xs text-muted">{visit.client}</p>
                    <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
                      {time}
                      {isRefusedVisit(visit) ? (
                        <span className="text-xs font-medium text-danger">Отказ принят</span>
                      ) : (
                        <VisitStatusBadge visit={visit} />
                      )}
                    </div>
                  </div>
                  <Icon
                    name="chevron"
                    className="mt-1.5 size-4 text-muted group-hover:text-ink group-focus-visible:text-ink"
                  />
                </Link>
              ) : (
                <div className={`${rowClass} grid-cols-[auto_minmax(0,1fr)] bg-canvas/60`}>
                  {number}
                  <div className="min-w-0">
                    <h3 className="wrap-break-word text-sm font-semibold sm:text-base">
                      {office?.name ?? (stop.type === 'OFFICE' ? 'Офис' : 'Остановка маршрута')}
                    </h3>
                    {office && (
                      <p className="mt-1 wrap-break-word text-xs text-muted">{office.address}</p>
                    )}
                    <div className="mt-2">{time}</div>
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}

import { useState, type ReactNode } from 'react';
import { Avatar } from '@/components/ui/Avatar';
import { Button } from '@/components/ui/Button';
import { Dialog } from '@/components/ui/Dialog';
import { inputClass } from '@/components/ui/QueryControls';
import type { HistoryEntry, Representative, Visit, WorkdayAlert } from '@/types/workday';
import { VisitStatusBadge } from '@/components/workday/VisitStatusBadge';
import { formatEventDate } from '@/utils/history';

interface Props {
  visit: Visit;
  canReassign: boolean;
  representatives: Representative[];
  representativeName: string | null;
  history: HistoryEntry[];
  alerts: WorkdayAlert[];
  onClose: () => void;
  onAssign: (id: string, reason: string) => void;
  isSubmitting: boolean;
  error?: string;
  search: string;
  onSearch: (value: string) => void;
  hasMore: boolean;
  onLoadMore: () => void;
  candidatesFeedback: ReactNode;
  historyFeedback: ReactNode;
}
export function ReassignDrawer({
  visit,
  canReassign,
  representatives,
  representativeName,
  history,
  alerts,
  onClose,
  onAssign,
  isSubmitting,
  error,
  search,
  onSearch,
  hasMore,
  onLoadMore,
  candidatesFeedback,
  historyFeedback,
}: Props) {
  const [reason, setReason] = useState('');
  const [selected, setSelected] = useState('');
  const candidates = representatives.filter(
    (representative) => representative.id !== visit.representativeId,
  );
  const candidate = candidates.find((representative) => representative.id === selected);

  return (
    <Dialog drawer title={`Заявка ${visit.number}`} onClose={onClose}>
      <VisitStatusBadge visit={visit} />
      <h3 className="mt-4 text-lg font-semibold">{visit.address}</h3>
      <p className="mt-2 text-sm text-muted">
        {visit.client} · {visit.district}
      </p>
      <div className="mt-5 rounded-2xl bg-accent-soft p-4">
        <p className="font-semibold">
          {visit.time}–{visit.endTime}
        </p>
        <p className="mt-2 text-sm">
          {visit.duration} минут · {visit.product}
        </p>
      </div>
      <section className="mt-5 rounded-2xl border border-line p-4">
        <h3 className="text-sm font-semibold">Текущее назначение</h3>
        <p className="mt-2 text-sm">{representativeName ?? 'Представитель не назначен'}</p>
        <h4 className="mt-4 text-xs font-semibold">Причина назначения</h4>
        <p className="mt-2 text-sm leading-relaxed text-muted">
          {visit.assignment?.reasonText ?? 'Решение о назначении ещё не принято.'}
        </p>
        {visit.assignment && (
          <p className="mt-3 text-xs text-muted">
            {visit.assignment.assignedBy} · {formatEventDate(visit.assignment.assignedAt)}
          </p>
        )}
      </section>
      {alerts
        .filter((alert) => alert.status === 'open')
        .map((alert) => (
          <section key={alert.id} className="mt-4 rounded-xl bg-red-50 p-4 text-sm">
            <h3 className="font-semibold text-danger">{alert.title}</h3>
            <p className="mt-2">{alert.reasonText}</p>
          </section>
        ))}
      {canReassign && (
        <form
          className="mt-6 space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            if (candidate && !isSubmitting) {
              onAssign(candidate.id, reason);
            }
          }}
        >
          <label className="grid gap-2 text-sm">
            Найти нового представителя
            <input
              type="search"
              value={search}
              onChange={(event) => onSearch(event.target.value)}
              className={inputClass}
            />
          </label>
          {candidatesFeedback}
          <fieldset disabled={isSubmitting}>
            <legend className="mb-3 font-semibold">Кому передать заявку</legend>
            <div className="space-y-2">
              {candidates.map((representative) => (
                <label
                  key={representative.id}
                  className="flex cursor-pointer items-center gap-3 rounded-xl border border-line p-3"
                >
                  <Avatar initials={representative.initials} tone={representative.tone} />
                  <span className="flex-1 text-sm">
                    {representative.name}
                    <span className="mt-1 block text-xs text-muted">
                      {representative.completed} из {representative.total} встреч завершены
                    </span>
                  </span>
                  <input
                    type="radio"
                    name="representative"
                    value={representative.id}
                    checked={selected === representative.id}
                    onChange={() => setSelected(representative.id)}
                  />
                </label>
              ))}
            </div>
          </fieldset>
          {hasMore && (
            <Button variant="secondary" onClick={onLoadMore}>
              Ещё представители
            </Button>
          )}
          <label className="grid gap-2 text-sm">
            Причина переназначения
            <textarea
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              maxLength={500}
              rows={3}
              className={inputClass + ' py-3'}
            />
          </label>
          {error && (
            <p role="alert" className="text-sm text-danger">
              {error}
            </p>
          )}
          <Button type="submit" className="w-full" disabled={!candidate || isSubmitting}>
            {isSubmitting ? 'Ожидаем активацию…' : 'Назначить представителя'}
          </Button>
        </form>
      )}
      {!canReassign && (
        <p className="mt-5 text-sm text-muted">
          {alerts.some(
            (a) =>
              a.status === 'open' &&
              a.orders.some((item) => item.orderId === visit.id && item.status === 'pending'),
          )
            ? 'Переназначение по этому алерту сейчас недоступно.'
            : 'Передать заявку можно только при наличии открытого алерта без решения.'}
        </p>
      )}
      <section className="mt-6">
        <h3 className="text-sm font-semibold">История заявки</h3>
        <ol className="my-4 space-y-3">
          {history.map((event) => (
            <li key={event.id} className="border-l-2 border-accent pl-3 text-xs">
              <p className="font-semibold">{event.title}</p>
              <p className="mt-1 text-muted">
                {formatEventDate(event.createdAt)} · {event.actor.name}
              </p>
              <p className="mt-1">{event.reason}</p>
            </li>
          ))}
        </ol>
        {historyFeedback}
      </section>
    </Dialog>
  );
}

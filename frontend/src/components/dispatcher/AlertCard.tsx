import { useIsMutating } from '@tanstack/react-query';
import { workdayApi } from '@/api/workdayApi';
import { useWorkdayCommand } from '@/hooks/useWorkdayCommand';
import { Button } from '@/components/ui/Button';
import { AlertCountdown } from './AlertCountdown';
import { AlertOrderPreview } from './AlertOrderPreview';
import type { WorkdayAlert } from '@/types/workday';
import type { PageResult } from '@/types/workdayQuery';
import { formatEventDate } from '@/utils/history';
import { apiConfig } from '@/config/api';

/** Карточка группы сохраняет отдельный результат каждой заявки и общий срок решения. */
export function AlertCard({
  alert,
  data,
  receivedAt,
  onOpenVisit,
}: {
  alert: WorkdayAlert;
  data: PageResult<WorkdayAlert>;
  receivedAt: number;
  onOpenVisit: (id: string) => void;
}) {
  const auto = useWorkdayCommand(
    (id: string, command, signal) => workdayApi.autoReassign(id, command, signal),
    'Алерт обработан.',
  );
  const busy = useIsMutating({ mutationKey: ['workday-command'] }) > 0;

  return (
    <article className="grid gap-5 rounded-2xl bg-white p-5 lg:grid-cols-[minmax(0,1fr)_260px]">
      <div>
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-lg font-semibold">{alert.title}</h2>
          <span
            className={`rounded-lg px-2 py-1 text-xs ${alert.status === 'resolved' ? 'bg-canvas text-muted' : 'bg-red-50 text-danger'}`}
          >
            {alert.status === 'resolved'
              ? 'Обработано'
              : alert.severity === 'critical'
                ? 'Высокий приоритет'
                : 'Нужна реакция'}
          </span>
        </div>

        <p className="mt-2 text-xs text-muted">{formatEventDate(alert.createdAt)}</p>

        <h3 className="mt-4 text-sm font-semibold">Причина</h3>
        <p className="mt-2 text-sm leading-relaxed">{alert.reasonText}</p>

        <ul className="my-4 list-disc space-y-2 pl-5 text-xs text-muted">
          {alert.impact.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>

        <div className="space-y-3">
          {alert.orders.map((item) => (
            <div key={item.orderId}>
              <p className="mb-1 text-xs text-muted">
                {item.status === 'resolved' ? 'Решение принято' : 'Ожидает решения'}
              </p>
              <AlertOrderPreview id={item.orderId} onOpen={onOpenVisit} />
              {item.resolution && (
                <p className="mt-2 text-xs text-muted">
                  {item.resolution.reason} · {item.resolution.actor.name}
                </p>
              )}
            </div>
          ))}
        </div>

        {alert.resolution && (
          <p className="mt-4 rounded-xl bg-accent-soft p-4 text-sm">
            {alert.resolution.reason} · {alert.resolution.actor.name}
          </p>
        )}
      </div>
      <div className="space-y-3">
        {alert.status === 'open' && !alert.availableActions.length && (
          <p className="text-sm text-muted">Перераспределение сейчас недоступно.</p>
        )}
        {alert.status === 'open' && alert.availableActions.length > 0 && (
          <AlertCountdown
            deadlineAt={alert.deadlineAt}
            serverNow={data.serverNow}
            receivedAt={receivedAt}
            speed={data.clockSpeed}
          />
        )}
        {apiConfig.mocking && alert.availableActions.includes('AUTO_REASSIGN') && (
          <Button className="w-full" disabled={busy} onClick={() => auto.run(alert.id)}>
            {auto.isPending ? 'Перераспределяем…' : 'Распределить автоматически'}
          </Button>
        )}
        {auto.errorText && (
          <p role="alert" className="text-sm text-danger">
            {auto.errorText}
          </p>
        )}
      </div>
    </article>
  );
}

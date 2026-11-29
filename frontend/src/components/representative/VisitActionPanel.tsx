import type { ChangeVisitStatusInput } from '@/types/workdayCommands';
import { VisitHelpDialog } from './VisitHelpDialog';
import { useState } from 'react';
import { useIsMutating } from '@tanstack/react-query';
import { workdayApi } from '@/api/workdayApi';
import { useWorkdayCommand } from '@/hooks/useWorkdayCommand';
import type { Visit } from '@/types/workday';
import { Button } from '@/components/ui/Button';

const statusLabels = {
  EN_ROUTE: 'Выехать на встречу',
  ARRIVED: 'Я прибыл',
  IN_PROGRESS: 'Начать встречу',
  COMPLETED: 'Завершить успешно',
};

export function VisitActionPanel({ visit }: { visit: Visit }) {
  const busy = useIsMutating({ mutationKey: ['workday-command'] }) > 0;
  const status = useWorkdayCommand(
    (input: ChangeVisitStatusInput, command, signal) =>
      workdayApi.setVisitStatus(input.visit, input.status, command, signal),
    'Статус подтверждён.',
  );
  const [dialog, setDialog] = useState<'delay' | 'refuse' | null>(null);

  return (
    <div className="mt-5 space-y-3">
      {Object.entries(statusLabels)
        .filter(([action]) => visit.availableActions.includes(action))
        .map(([action, label]) => (
          <Button
            key={action}
            className="min-h-[52px] w-full"
            disabled={busy}
            onClick={() => status.run({ visit, status: action })}
          >
            {status.isPending ? 'Сохраняем…' : label}
          </Button>
        ))}
      {visit.availableActions.includes('REPORT_DELAY') && (
        <Button
          className="w-full"
          variant="secondary"
          disabled={busy}
          onClick={() => setDialog('delay')}
        >
          Сообщить о задержке
        </Button>
      )}
      {visit.availableActions.includes('REFUSE_ORDER') && (
        <Button
          className="w-full"
          variant="danger"
          disabled={busy}
          onClick={() => setDialog('refuse')}
        >
          Отказаться от встречи
        </Button>
      )}
      {status.errorText && (
        <p role="alert" className="text-sm text-danger">
          {status.errorText}
        </p>
      )}
      {visit.availableActions.length === 0 && (
        <p className="rounded-xl bg-canvas p-4 text-sm text-muted">
          {visit.status === 'completed'
            ? 'Встреча завершена.'
            : 'Доступных действий сейчас нет. Показано подтверждённое состояние.'}
        </p>
      )}
      {dialog && <VisitHelpDialog kind={dialog} visit={visit} onClose={() => setDialog(null)} />}
    </div>
  );
}

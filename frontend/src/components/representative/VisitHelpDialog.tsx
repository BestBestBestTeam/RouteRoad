import type { ReportDelayInput, RefuseVisitInput } from '@/types/workdayCommands';
import { useState } from 'react';
import { workdayApi } from '@/api/workdayApi';
import { useWorkdayCommand } from '@/hooks/useWorkdayCommand';
import type { Visit } from '@/types/workday';
import { Button } from '@/components/ui/Button';
import { Dialog } from '@/components/ui/Dialog';
import { inputClass } from '@/components/ui/QueryControls';

/** Задержка и отказ отправляются как явные команды; форму закрывает подтверждение API. */
export function VisitHelpDialog({
  kind,
  visit,
  onClose,
}: {
  kind: 'delay' | 'refuse';
  visit: Visit;
  onClose: () => void;
}) {
  const [minutes, setMinutes] = useState(10);
  const [reason, setReason] = useState('');
  const delay = useWorkdayCommand(
    (input: ReportDelayInput, command, signal) =>
      workdayApi.reportDelay(input.visit, input.minutes, command, signal),
    'Задержка зарегистрирована.',
  );
  const refusal = useWorkdayCommand(
    (input: RefuseVisitInput, command, signal) =>
      workdayApi.refuseVisit(input.visit, input.reason, command, signal),
    'Отказ зарегистрирован.',
  );
  const mutation = kind === 'delay' ? delay : refusal;

  return (
    <Dialog
      title={kind === 'delay' ? 'Сообщить о задержке' : 'Отказаться от встречи?'}
      onClose={onClose}
    >
      <form
        className="space-y-5"
        onSubmit={(e) => {
          e.preventDefault();
          if (kind === 'delay') {
            delay.run({ visit, minutes }, { onSuccess: onClose });
          } else {
            refusal.run({ visit, reason }, { onSuccess: onClose });
          }
        }}
      >
        <p className="text-sm leading-relaxed text-muted">
          {kind === 'delay'
            ? 'Диспетчер увидит задержку в истории рабочего дня.'
            : 'После отказа продолжить эту встречу будет нельзя. Другие встречи останутся доступны.'}
        </p>
        {kind === 'delay' ? (
          <label className="grid gap-2 text-sm">
            Задержка в минутах
            <input
              type="number"
              min={1}
              max={240}
              step={1}
              required
              value={minutes}
              onChange={(e) => setMinutes(Number(e.target.value))}
              className={inputClass}
            />
          </label>
        ) : (
          <label className="grid gap-2 text-sm">
            Причина отказа
            <textarea
              minLength={3}
              maxLength={500}
              required
              rows={3}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              className={inputClass + ' py-3'}
            />
          </label>
        )}
        {mutation.errorText && (
          <p role="alert" className="text-sm text-danger">
            {mutation.errorText}
          </p>
        )}
        <Button
          type="submit"
          className="w-full"
          variant={kind === 'refuse' ? 'danger' : 'primary'}
          disabled={mutation.isPending || (kind === 'refuse' && reason.trim().length < 3)}
        >
          {mutation.isPending ? 'Ожидаем подтверждение…' : 'Отправить'}
        </Button>
      </form>
    </Dialog>
  );
}

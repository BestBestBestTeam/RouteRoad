import type { BuildRoutesInput } from '@/types/workdayCommands';
import { useState } from 'react';
import { useIsMutating } from '@tanstack/react-query';
import { workdayApi } from '@/api/workdayApi';
import type { PlanningAlgorithm } from '@/types/workdayApi';
import { useWorkdaySummary } from '@/hooks/useWorkdayQueries';
import { useWorkdayCommand } from '@/hooks/useWorkdayCommand';
import { Button } from '@/components/ui/Button';
import { inputClass } from '@/components/ui/QueryControls';
import { apiConfig } from '@/config/api';

export function WorkdayToolbar() {
  const summary = useWorkdaySummary();
  const [algorithm, setAlgorithm] = useState<PlanningAlgorithm | null>(null);
  const load = useWorkdayCommand(
    (date: string, command, signal) => workdayApi.loadRequests(date, command, signal),
    'Заявки загружены.',
  );
  const build = useWorkdayCommand(
    (input: BuildRoutesInput, command, signal) =>
      workdayApi.buildRoutes(input.date, input.algorithm, command, signal),
    'План активирован.',
  );
  const reset = useWorkdayCommand(
    (_p: null, command, signal) => workdayApi.reset(command, signal),
    'Рабочий день очищен.',
    true,
  );
  const busy = useIsMutating({ mutationKey: ['workday-command'] }) > 0;
  const data = summary.data;
  const selected = algorithm ?? data?.algorithm ?? 'greedy';

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3" aria-label="Управление рабочим днём">
        <Button
          variant="secondary"
          disabled={busy || !data || data.counts.total > 0}
          onClick={() => data && load.run(data.date)}
        >
          {load.isPending ? 'Загрузка заявок…' : 'Загрузить заявки'}
        </Button>
        {apiConfig.mocking && (
          <>
            <label className="grid gap-1 text-xs text-muted">
              Алгоритм распределения
              <select
                className={inputClass}
                value={data?.hasRoutes ? data.algorithm : selected}
                disabled={busy || !data || data.hasRoutes}
                onChange={(e) => setAlgorithm(e.target.value as PlanningAlgorithm)}
              >
                <option value="greedy">Жадный алгоритм</option>
                <option value="ortools">OR-Tools</option>
              </select>
            </label>
            <Button
              disabled={busy || !data?.counts.total || data.hasRoutes}
              onClick={() => data && build.run({ date: data.date, algorithm: selected })}
            >
              {build.isPending
                ? 'Строим маршруты…'
                : data?.hasRoutes
                  ? 'Маршруты построены'
                  : 'Построить маршруты'}
            </Button>
          </>
        )}
        <Button
          variant="secondary"
          disabled={!data || reset.isPending}
          onClick={() => reset.run(null)}
        >
          {reset.isPending ? 'Очищаем…' : 'Очистить день'}
        </Button>
      </div>
      {[load, build, reset]
        .filter((m) => m.errorText)
        .map((m, i) => (
          <div
            key={i}
            role="alert"
            className="flex flex-wrap items-center gap-3 text-sm text-danger"
          >
            <p>{m.errorText}</p>
            {m.canRetry && (
              <Button variant="secondary" disabled={busy} onClick={m.retry}>
                Повторить команду
              </Button>
            )}
          </div>
        ))}
    </div>
  );
}

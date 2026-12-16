import { useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ApiError, errorMessage, isRetryableApiError } from '@/api/errors';
import { clearWorkdayClock, commandContext } from '@/api/context';
import {
  cancelWorkdayCommands,
  executeCommandAttempt,
  getCommandGeneration,
} from '@/api/commandLifecycle';
import type { CommandAttempt, CommandCallbacks, CommandExecutor } from '@/types/workdayCommands';
import { useWorkdayStore } from '@/stores/workdayStore';

/** Сравниваем логическое намерение; повтор не получает новый UUID, время или версию. */
function canReuseAttempt<TPayload>(
  attempt: CommandAttempt<TPayload> | null,
  payloadHash: string,
  scenarioId: string,
): attempt is CommandAttempt<TPayload> {
  return Boolean(
    attempt &&
    attempt.hash === payloadHash &&
    attempt.generation === getCommandGeneration() &&
    attempt.command.scenarioId === scenarioId,
  );
}

/** Связывает подтверждённую команду API с обновлением запросов, не дублируя данные в Zustand. */
export function useWorkdayCommand<TPayload>(
  execute: CommandExecutor<TPayload>,
  notice?: string,
  resetsScenario = false,
) {
  const queryClient = useQueryClient();
  const submitting = useRef(false);
  const lastAttempt = useRef<CommandAttempt<TPayload> | null>(null);
  const [prepareError, setPrepareError] = useState<string>();

  const mutation = useMutation({
    mutationKey: ['workday-command'],
    mutationFn: (attempt: CommandAttempt<TPayload>) => executeCommandAttempt(attempt, execute),

    onSuccess: async (_result, attempt) => {
      if (attempt.generation !== getCommandGeneration()) {
        return;
      }

      lastAttempt.current = null;
      await queryClient.cancelQueries({ queryKey: ['workday'] });

      if (resetsScenario) {
        // Ответ старой reset-команды не выбирает поколение: его определят свежие GET.
        clearWorkdayClock();
        useWorkdayStore.getState().resetUi();
        await queryClient.resetQueries({ queryKey: ['workday'] });
      } else {
        await queryClient.invalidateQueries({ queryKey: ['workday'] });
      }

      if (notice && attempt.generation === getCommandGeneration()) {
        useWorkdayStore.getState().setNotice(notice);
      }
    },

    onError: (error) => {
      // После конфликта читаем актуальные права/версию. Само действие заново не применяем.
      if (error instanceof ApiError && (error.status === 409 || error.status === 422)) {
        lastAttempt.current = null;
        void queryClient.invalidateQueries({ queryKey: ['workday'] });
      }
    },

    onSettled: () => {
      submitting.current = false;
    },
  });

  function run(payload: TPayload, callbacks?: CommandCallbacks) {
    // Ref закрывает повторный клик ещё до следующей перерисовки React.
    if (mutation.isPending || submitting.current) {
      return;
    }

    if (!resetsScenario && queryClient.isMutating({ mutationKey: ['workday-command'] }) > 0) {
      return;
    }

    let context: ReturnType<typeof commandContext>;

    try {
      context = commandContext();
      setPrepareError(undefined);
    } catch (error) {
      setPrepareError(errorMessage(error));

      return;
    }

    const payloadHash = JSON.stringify(payload);

    if (!canReuseAttempt(lastAttempt.current, payloadHash, context.scenarioId)) {
      if (resetsScenario) {
        cancelWorkdayCommands();
        void queryClient.cancelQueries({ queryKey: ['workday'] });
      }

      lastAttempt.current = {
        hash: payloadHash,
        payload,
        command: { id: crypto.randomUUID(), ...context },
        generation: getCommandGeneration(),
      };
    }

    submitting.current = true;
    mutation.mutate(lastAttempt.current, callbacks);
  }

  function retry() {
    if (!lastAttempt.current || mutation.isPending || submitting.current) {
      return;
    }

    submitting.current = true;
    mutation.mutate(lastAttempt.current);
  }

  const errorText =
    mutation.error?.name === 'AbortError' ? undefined : errorMessage(mutation.error);

  return {
    isPending: mutation.isPending,
    errorText: prepareError ?? errorText,
    canRetry: isRetryableApiError(mutation.error),
    run,
    retry,
  };
}

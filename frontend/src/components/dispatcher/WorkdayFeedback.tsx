import { useWorkdayStore } from '@/stores/workdayStore';
import { useWorkdaySummary } from '@/hooks/useWorkdayQueries';
import { errorMessage } from '@/api/http';
import { QueryFeedback } from '@/components/ui/QueryControls';

export function WorkdayFeedback() {
  const notice = useWorkdayStore((s) => s.notice);
  const setNotice = useWorkdayStore((s) => s.setNotice);
  const summary = useWorkdaySummary();

  return (
    <>
      <QueryFeedback
        loading={summary.isLoading}
        error={errorMessage(summary.error)}
        retry={() => void summary.refetch()}
      />
      {notice && (
        <div
          role="status"
          className="flex items-center gap-3 rounded-xl bg-accent-soft p-4 text-sm"
        >
          <p className="flex-1">{notice}</p>
          <button
            type="button"
            aria-label="Закрыть сообщение"
            className="min-h-10 px-3"
            onClick={() => setNotice(null)}
          >
            ×
          </button>
        </div>
      )}
    </>
  );
}

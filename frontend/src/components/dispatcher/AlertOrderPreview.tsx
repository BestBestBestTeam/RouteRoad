import { useVisitDetails } from '@/hooks/useVisitDetails';
import { Button } from '@/components/ui/Button';
import { QueryFeedback } from '@/components/ui/QueryControls';

/** Контекст алерта читается по ID и не зависит от загруженной страницы заявок. */
export function AlertOrderPreview({ id, onOpen }: { id: string; onOpen: (id: string) => void }) {
  const result = useVisitDetails(id);
  const visit = result.details?.visit;

  return (
    <div className="rounded-xl border border-line p-3">
      <QueryFeedback loading={result.loading} error={result.error} retry={result.refetch} />

      {visit && (
        <>
          <p className="text-sm font-semibold">
            #{visit.number} · {visit.address}
          </p>
          <p className="mt-2 text-xs text-muted">
            {visit.client} · {visit.time}–{visit.endTime} ·{' '}
            {result.details?.representativeName ?? 'Без назначения'}
          </p>
        </>
      )}

      <Button variant="secondary" className="mt-3" onClick={() => onOpen(id)}>
        Подробнее
      </Button>
    </div>
  );
}

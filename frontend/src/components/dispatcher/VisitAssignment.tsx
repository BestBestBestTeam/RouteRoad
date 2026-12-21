import type { ReassignVisitInput } from '@/types/workdayCommands';
import { useState, type ReactNode } from 'react';
import { useIsMutating } from '@tanstack/react-query';
import { workdayApi } from '@/api/workdayApi';
import { useVisitDetails } from '@/hooks/useVisitDetails';
import { usePagedQuery } from '@/hooks/usePagedQuery';
import { useInfiniteRepresentatives } from '@/hooks/useInfiniteRepresentatives';
import { useWorkdayCommand } from '@/hooks/useWorkdayCommand';
import type { Visit } from '@/types/workday';
import { DEFAULT_HISTORY_QUERY, DEFAULT_REPRESENTATIVE_QUERY } from '@/utils/workdayQuery';
import { Dialog } from '@/components/ui/Dialog';
import { Pagination, QueryFeedback } from '@/components/ui/QueryControls';
import { ReassignDrawer } from './ReassignDrawer';

function AssignmentDetails({ id, onClose }: { id: string; onClose: () => void }) {
  const busy = useIsMutating({ mutationKey: ['workday-command'] }) > 0;
  const result = useVisitDetails(id);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const details = result.details;
  const alert = details?.alerts.find(
    (a) =>
      a.status === 'open' &&
      a.availableActions.includes('REASSIGN') &&
      a.orders.some((o) => o.orderId === id && o.status === 'pending'),
  );
  const canAssign = Boolean(alert && details?.visit.availableActions.includes('REASSIGN'));
  const candidates = useInfiniteRepresentatives(
    { ...DEFAULT_REPRESENTATIVE_QUERY, availability: 'available', search },
    canAssign,
  );
  const history = usePagedQuery(workdayApi.listHistory, {
    ...DEFAULT_HISTORY_QUERY,
    orderId: id,
    page,
  });
  const assign = useWorkdayCommand(
    (input: ReassignVisitInput, command, signal) =>
      workdayApi.reassignVisit(
        input.visit,
        input.alertId,
        input.target,
        input.reason,
        command,
        signal,
      ),
    'Назначение обновлено.',
  );

  if (!details) {
    return (
      <Dialog title="Заявка" onClose={onClose}>
        <QueryFeedback
          loading={result.loading}
          error={result.error}
          retry={result.refetch}
          loadingMessage="Загружаем заявку…"
        />
      </Dialog>
    );
  }

  return (
    <ReassignDrawer
      visit={details.visit}
      canReassign={canAssign}
      representativeName={details.representativeName}
      alerts={details.alerts}
      representatives={candidates.items}
      search={search}
      onSearch={setSearch}
      hasMore={candidates.hasMore}
      onLoadMore={candidates.loadMore}
      candidatesFeedback={
        <QueryFeedback
          loading={candidates.loading}
          error={candidates.error}
          retry={candidates.retry}
        />
      }
      history={history.data?.items ?? []}
      historyFeedback={
        <>
          <QueryFeedback loading={history.loading} error={history.error} retry={history.refetch} />
          {history.data && <Pagination {...history.data} onPage={setPage} />}
        </>
      }
      isSubmitting={busy}
      error={assign.errorText ?? result.error}
      onClose={onClose}
      onAssign={(target, reason) => {
        if (alert) {
          assign.run(
            { visit: details.visit, alertId: alert.id, target, reason },
            { onSuccess: onClose },
          );
        }
      }}
    />
  );
}

export function VisitAssignment({
  children,
}: {
  children: (openVisit: (visit: Visit | string) => void) => ReactNode;
}) {
  const [id, setId] = useState<string | null>(null);

  return (
    <>
      {children((item) => setId(typeof item === 'string' ? item : item.id))}
      {id && <AssignmentDetails key={id} id={id} onClose={() => setId(null)} />}
    </>
  );
}

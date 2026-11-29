import { AlertCard } from '@/components/dispatcher/AlertCard';
import { useState } from 'react';

import { workdayApi } from '@/api/workdayApi';
import { usePagedQuery } from '@/hooks/usePagedQuery';

import { EmptyState } from '@/components/ui/EmptyState';
import { PageHeader } from '@/components/ui/PageHeader';
import { WorkdayFeedback } from '@/components/dispatcher/WorkdayFeedback';
import { VisitAssignment } from '@/components/dispatcher/VisitAssignment';

import { FilterField, inputClass, Pagination, QueryFeedback } from '@/components/ui/QueryControls';

import type { AlertQuery } from '@/types/workdayQuery';
import { DEFAULT_ALERT_QUERY } from '@/utils/workdayQuery';

export default function AlertsPage() {
  const [query, setQuery] = useState<AlertQuery>({ ...DEFAULT_ALERT_QUERY });
  const result = usePagedQuery(workdayApi.listAlerts, query);
  const data = result.data;
  const change = (patch: Partial<AlertQuery>) => setQuery((q) => ({ ...q, ...patch, page: 1 }));

  return (
    <div className="space-y-6 p-4 md:p-6">
      <PageHeader
        title="Требуют внимания"
        description="Причина, затронутые заявки и срок реакции"
      />
      <WorkdayFeedback />
      <div className="grid gap-4 rounded-2xl bg-white p-5 sm:grid-cols-3">
        <FilterField label="Поиск по алертам">
          <input
            type="search"
            className={inputClass}
            value={query.search}
            onChange={(e) => change({ search: e.target.value })}
            placeholder="Заявка, представитель или причина"
          />
        </FilterField>
        <FilterField label="Состояние алерта">
          <select
            className={inputClass}
            value={query.status}
            onChange={(e) => change({ status: e.target.value as AlertQuery['status'] })}
          >
            <option value="all">Все обращения</option>
            <option value="open">Открытые</option>
            <option value="resolved">Обработанные</option>
          </select>
        </FilterField>
        <FilterField label="Важность алерта">
          <select
            className={inputClass}
            value={query.severity}
            onChange={(e) => change({ severity: e.target.value as AlertQuery['severity'] })}
          >
            <option value="all">Любая важность</option>
            <option value="warning">Предупреждение</option>
            <option value="critical">Критический</option>
          </select>
        </FilterField>
      </div>
      <QueryFeedback loading={result.loading} error={result.error} retry={result.refetch} />
      {data && (
        <>
          {data.total === 0 && (
            <EmptyState
              icon="alert"
              title="Нет предупреждений"
              description="Алерты появятся, когда потребуется решение по заявкам."
            />
          )}
          <VisitAssignment>
            {(open) => (
              <div className="space-y-4">
                {data.items.map((alert) => (
                  <AlertCard
                    key={alert.id}
                    alert={alert}
                    data={data}
                    receivedAt={result.receivedAt}
                    onOpenVisit={open}
                  />
                ))}
              </div>
            )}
          </VisitAssignment>
          <Pagination {...data} onPage={(page) => setQuery((q) => ({ ...q, page }))} />
        </>
      )}
    </div>
  );
}

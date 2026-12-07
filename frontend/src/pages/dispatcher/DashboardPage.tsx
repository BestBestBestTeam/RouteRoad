import { useNavigate } from 'react-router';
import { workdayApi } from '@/api/workdayApi';
import { errorMessage } from '@/api/http';
import { DaySummary } from '@/components/dispatcher/DaySummary';
import { DispatcherMap } from '@/components/dispatcher/DispatcherMap';
import { EmptyState } from '@/components/ui/EmptyState';
import { PageHeader } from '@/components/ui/PageHeader';
import { QueryFeedback } from '@/components/ui/QueryControls';
import { WorkdayFeedback } from '@/components/dispatcher/WorkdayFeedback';
import { RepresentativeCards } from '@/components/dispatcher/RepresentativeCards';
import { UpcomingVisits } from '@/components/dispatcher/UpcomingVisits';
import { VisitAssignment } from '@/components/dispatcher/VisitAssignment';
import { WorkdayToolbar } from '@/components/dispatcher/WorkdayToolbar';
import { useWorkdayStore } from '@/stores/workdayStore';
import { useSchedule, useWorkdayMap, useWorkdaySummary } from '@/hooks/useWorkdayQueries';
import { usePagedQuery } from '@/hooks/usePagedQuery';
import { DEFAULT_REQUEST_QUERY, DEFAULT_REPRESENTATIVE_QUERY } from '@/utils/workdayQuery';
import { apiConfig } from '@/config/api';

export default function DashboardPage() {
  const navigate = useNavigate();
  const summary = useWorkdaySummary();
  const map = useWorkdayMap();
  const selected = useWorkdayStore((s) => s.selectedRepresentativeId);
  const select = useWorkdayStore((s) => s.selectRepresentative);
  const search = useWorkdayStore((s) => s.searchQuery);
  const setSearch = useWorkdayStore((s) => s.setSearchQuery);
  const requests = usePagedQuery(workdayApi.listRequests, { ...DEFAULT_REQUEST_QUERY, search });
  const reps = usePagedQuery(workdayApi.listRepresentatives, DEFAULT_REPRESENTATIVE_QUERY);
  const schedule = useSchedule(selected === 'all' ? null : selected);
  const representatives = (map.data?.representatives ?? []).map((r) =>
    schedule.data?.representative.id === r.id ? schedule.data.representative : r,
  );

  return (
    <div className="space-y-6 p-4 md:p-6">
      <PageHeader
        title="Рабочий день"
        description={
          apiConfig.mocking
            ? 'Загрузите заявки и постройте маршруты на сегодня'
            : 'Заявки и представители учебного дня'
        }
      >
        <WorkdayToolbar />
      </PageHeader>
      <WorkdayFeedback />
      {summary.data && <DaySummary counts={summary.data.counts} />}
      {summary.data?.counts.total === 0 && (
        <EmptyState
          title="Рабочий день ещё не подготовлен"
          description={
            apiConfig.mocking
              ? 'Начните с загрузки заявок. Затем постройте маршруты.'
              : 'Загрузите заявки, чтобы увидеть встречи и представителей.'
          }
        />
      )}
      <VisitAssignment>
        {(openVisit) => (
          <div className="grid gap-5 xl:grid-cols-[minmax(0,1.9fr)_minmax(320px,1fr)]">
            <div className="space-y-3">
              <QueryFeedback
                loading={map.isLoading}
                error={errorMessage(map.error)}
                retry={() => void map.refetch()}
              />
              {map.data && (
                <DispatcherMap
                  visits={map.data.visits}
                  representatives={representatives}
                  routes={map.data.routes}
                  offices={map.data.offices}
                  selectedRepresentativeId={selected}
                  alertVisitIds={map.data.alerts.flatMap((a) => a.orderIds)}
                  onOpenVisit={openVisit}
                  onSelect={select}
                  attentionCount={summary.data?.counts.attention ?? 0}
                  onOpenAlerts={() => navigate('/dispatcher/alerts')}
                />
              )}
              <QueryFeedback
                loading={schedule.isLoading}
                error={errorMessage(schedule.error)}
                retry={() => void schedule.refetch()}
              />
            </div>
            <div>
              <QueryFeedback
                loading={requests.loading}
                error={requests.error}
                retry={requests.refetch}
              />
              {requests.data && (
                <UpcomingVisits
                  visits={requests.data.items}
                  representatives={[]}
                  query={search}
                  onQueryChange={setSearch}
                  onSelectVisit={openVisit}
                  title="Заявки на сегодня"
                />
              )}
            </div>
          </div>
        )}
      </VisitAssignment>
      <QueryFeedback loading={reps.loading} error={reps.error} retry={reps.refetch} />
      {reps.data && reps.data.items.length > 0 && (
        <RepresentativeCards
          representatives={reps.data.items}
          countLabel={`Показано ${reps.data.items.length} из ${reps.data.total}`}
          selectedId={selected}
          onSelect={select}
        />
      )}
    </div>
  );
}

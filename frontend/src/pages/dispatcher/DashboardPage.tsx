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
import { VisitAssignment } from '@/components/dispatcher/VisitAssignment';
import { WorkdayToolbar } from '@/components/dispatcher/WorkdayToolbar';
import { useWorkdayStore } from '@/stores/workdayStore';
import { useSchedule, useWorkdayMap, useWorkdaySummary } from '@/hooks/useWorkdayQueries';
import { usePagedQuery } from '@/hooks/usePagedQuery';
import { DEFAULT_REPRESENTATIVE_QUERY } from '@/utils/workdayQuery';
import { getRouteColors } from '@/utils/routeColors';

export default function DashboardPage() {
  const navigate = useNavigate();
  const summary = useWorkdaySummary();
  const map = useWorkdayMap();
  const selected = useWorkdayStore((s) => s.selectedRepresentativeId);
  const select = useWorkdayStore((s) => s.selectRepresentative);
  const reps = usePagedQuery(workdayApi.listRepresentatives, DEFAULT_REPRESENTATIVE_QUERY);
  const schedule = useSchedule(selected === 'all' ? null : selected);
  const representatives = (map.data?.representatives ?? []).map((r) =>
    schedule.data?.representative.id === r.id ? schedule.data.representative : r,
  );
  const routeColors = getRouteColors(map.data?.routes ?? []);

  return (
    <div className="space-y-6 p-4 md:p-6">
      <PageHeader title="Рабочий день" description="Заявки, представители и маршруты на сегодня">
        <WorkdayToolbar />
      </PageHeader>
      <WorkdayFeedback />
      {summary.data && <DaySummary counts={summary.data.counts} />}
      {summary.data?.counts.total === 0 && (
        <EmptyState
          title="Рабочий день ещё не подготовлен"
          description="Начните с загрузки заявок. Затем постройте маршруты."
        />
      )}
      <VisitAssignment>
        {(openVisit) => (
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
                routeColors={routeColors}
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
        )}
      </VisitAssignment>
      <QueryFeedback loading={reps.loading} error={reps.error} retry={reps.refetch} />
      {reps.data && reps.data.items.length > 0 && (
        <RepresentativeCards
          representatives={reps.data.items}
          routeColors={routeColors}
          countLabel={`Показано ${reps.data.items.length} из ${reps.data.total}`}
          selectedId={selected}
          onSelect={select}
        />
      )}
    </div>
  );
}

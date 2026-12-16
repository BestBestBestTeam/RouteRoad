import { useState } from 'react';
import { VisitAssignment } from '@/components/dispatcher/VisitAssignment';
import { VisitsTable } from '@/components/dispatcher/VisitsTable';
import { FilterField, inputClass, Pagination, QueryFeedback } from '@/components/ui/QueryControls';
import { useSchedule } from '@/hooks/useWorkdayQueries';
import { errorMessage } from '@/api/http';
import { DEFAULT_REQUEST_QUERY } from '@/utils/workdayQuery';

export function RepresentativeSchedule({ id }: { id: string }) {
  const schedule = useSchedule(id);
  const representatives = schedule.data ? [schedule.data.representative] : [];
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const term = search.trim().toLocaleLowerCase('ru');
  const matches = (schedule.data?.visits ?? []).filter((visit) =>
    [visit.number, visit.address, visit.client, visit.district, visit.product].some((value) =>
      value.toLocaleLowerCase('ru').includes(term),
    ),
  );
  const pageSize = DEFAULT_REQUEST_QUERY.pageSize;
  const currentPage = Math.min(page, Math.max(1, Math.ceil(matches.length / pageSize)));
  const visits = matches.slice((currentPage - 1) * pageSize, currentPage * pageSize);

  return (
    <section
      className="space-y-4"
      aria-label={`Расписание: ${representatives.find((r) => r.id === id)?.name}`}
    >
      <h2 className="text-lg font-semibold">{representatives.find((r) => r.id === id)?.name}</h2>
      <QueryFeedback
        loading={schedule.isLoading}
        error={errorMessage(schedule.error)}
        retry={() => void schedule.refetch()}
      />
      <FilterField label="Поиск по заявкам представителя">
        <input
          type="search"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(1);
          }}
          className={inputClass}
        />
      </FilterField>
      {schedule.data && (
        <>
          <VisitAssignment>
            {(openVisit) => (
              <VisitsTable
                visits={visits}
                representatives={representatives}
                onSelectVisit={openVisit}
              />
            )}
          </VisitAssignment>
          <Pagination
            total={matches.length}
            page={currentPage}
            pageSize={pageSize}
            onPage={setPage}
          />
        </>
      )}
    </section>
  );
}

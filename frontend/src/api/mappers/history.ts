import type { HistoryDto } from '../dto/historyDto';
import type { HistoryEntry } from '@/types/workday';
import { formatModelTime } from '@/utils/date';
import { formatVisitReferences } from '@/utils/visitNumber';

/** Java уже сформировала причины; JSON изменений переводим только в читаемый текст. */
function displayValue(value: unknown) {
  return value === null
    ? null
    : formatVisitReferences(typeof value === 'string' ? value : JSON.stringify(value));
}

export function mapHistory(entry: HistoryDto): HistoryEntry {
  return {
    id: entry.id,
    type: entry.type.replaceAll('_', '-') as HistoryEntry['type'],
    createdAt: entry.created_at,
    actor: entry.actor,
    visitId: entry.order_id ?? undefined,
    alertId: entry.alert_id ?? undefined,
    title: formatVisitReferences(entry.title),
    description: formatVisitReferences(entry.description),
    reason: formatVisitReferences(entry.reason),
    time: formatModelTime(entry.created_at),
    changes: entry.changes.map((change) => ({
      field: change.field,
      label: change.field,
      before: displayValue(change.before),
      after: displayValue(change.after),
    })),
  };
}

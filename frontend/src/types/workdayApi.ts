import type {
  Visit,
  Representative,
  WorkdayAlert,
  Office,
  RoutePlan,
  MapVisit,
  MapRepresentative,
} from './workday';

export interface VisitDetails {
  visit: Visit;
  representativeName: string | null;
  alerts: WorkdayAlert[];
}
export interface WorkdaySummary {
  date: string;
  counts: { total: number; assigned: number; completed: number; attention: number };
  representativesCount: number;
  hasRoutes: boolean;
  algorithm: PlanningAlgorithm;
  offices: Office[];
}
export interface Schedule {
  date: string;
  representative: Representative;
  shiftStart: string;
  shiftEnd: string;
  route: RoutePlan | null;
  visits: Visit[];
  offices: Office[];
}
export interface WorkdayMapData {
  visits: MapVisit[];
  representatives: MapRepresentative[];
  routes: RoutePlan[];
  offices: Office[];
  alerts: Pick<WorkdayAlert, 'id' | 'orderIds' | 'representativeId'>[];
}

/** Постоянные метаданные одного логического действия, включая его повторы. */
export interface ApiCommand {
  id: string;
  scenarioId: string;
  occurredAt: string;
}
export type PlanningAlgorithm = 'greedy' | 'ortools';

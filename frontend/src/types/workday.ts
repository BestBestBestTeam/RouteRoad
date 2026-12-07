export type VisitStatus =
  | 'new'
  | 'assigned'
  | 'unassigned'
  | 'en-route'
  | 'arrived'
  | 'in-progress'
  | 'completed'
  | 'cancelled'
  | 'rescheduled';

export interface Coordinate {
  lat: number;
  lon: number;
}

export interface Visit {
  id: string;
  version: string;
  availableActions: string[];
  windowFrom: string;
  windowTo: string;
  serviceDate: string;
  number: string;
  client: string;
  address: string;
  district: string;
  location: Coordinate;
  time: string;
  endTime: string;
  duration: number;
  representativeId: string | null;
  status: VisitStatus;
  product: string;
  assignment: AssignmentDetails | null;
}

export interface AssignmentDetails {
  representativeName: string | null;
  reasonCode: string;
  reasonText: string;
  assignedAt: string;
  assignedBy: string;
}

export interface Representative {
  id: string;
  name: string;
  login?: string;
  shortName: string;
  initials: string;
  completed: number;
  total: number;
  tone: 'yellow' | 'purple' | 'mint' | 'red' | 'blue' | 'gray';
  needsHelp?: boolean;
  isAvailable?: boolean;
  availableActions?: string[];
}

export interface Office {
  id: string;
  name: string;
  address: string;
  location: Coordinate;
}

export interface RoutePlan {
  id: string;
  representativeId: string;
  visitIds: string[];
  planVersion: string;
  geometryKind: 'straight' | 'road';
  stops: {
    type: string;
    orderId: string | null;
    officeId: string | null;
    arrivalEta: string;
    departureEta: string;
  }[];
  geometry: {
    type: 'LineString';
    /** GeoJSON: [долгота, широта]; в Leaflet порядок координат обратный. */
    coordinates: [number, number][];
  } | null;
}

export type ActorRole = 'dispatcher' | 'representative' | 'system';

export interface AuditActor {
  id: string | null;
  name: string;
  role: ActorRole;
}

export type HistoryEventType =
  | 'data-loaded'
  | 'routes-built'
  | 'status-changed'
  | 'assignment-changed'
  | 'alert-created'
  | 'alert-resolved'
  | 'sync-conflict';

export interface HistoryChange {
  field: string;
  label: string;
  before: string | null;
  after: string | null;
}

export interface HistoryEntry {
  id: string;
  type: HistoryEventType;
  createdAt: string;
  actor: AuditActor;
  visitId?: string;
  alertId?: string;
  reason: string;
  changes: HistoryChange[];
  title: string;
  description: string;
  /** Короткая подпись времени; полное значение сохраняется в createdAt. */
  time: string;
}

export interface AlertResolution {
  resolvedAt: string;
  actor: AuditActor;
  reason: string;
}

export interface WorkdayAlert {
  id: string;
  representativeId: string | null;
  orderIds: string[];
  orders: { orderId: string; status: 'pending' | 'resolved'; resolution: AlertResolution | null }[];
  availableActions: string[];
  kind: 'delay' | 'refusal' | 'conflict';
  severity: 'warning' | 'critical';
  status: 'open' | 'resolved';
  title: string;
  reasonCode: string;
  reasonText: string;
  impact: string[];
  createdAt: string;
  deadlineAt: string;
  resolution: AlertResolution | null;
}

export type MapVisit = Pick<Visit, 'id' | 'number' | 'client' | 'address' | 'location' | 'status'> &
  Partial<Pick<Visit, 'time' | 'endTime' | 'duration'>>;
export type MapRepresentative = Pick<
  Representative,
  'id' | 'name' | 'shortName' | 'initials' | 'tone'
> &
  Partial<Pick<Representative, 'total' | 'completed'>>;

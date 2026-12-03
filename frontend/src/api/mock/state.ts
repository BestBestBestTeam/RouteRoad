import { createMockFixtures, MOCK_SERVICE_DATE } from './data';
import type {
  AlertDto,
  CourierDto,
  HistoryDto,
  OfficeDto,
  OrderDto,
  RouteDto,
  UserDto,
  Algorithm,
} from '../dto';

/** Стабильные UUID позволяют повторять один и тот же сценарий разработки. */
export function uuid(seed: string) {
  let hash = 2166136261;

  for (const c of seed) {
    hash = Math.imul(hash ^ c.charCodeAt(0), 16777619) >>> 0;
  }

  return `00000000-0000-4000-8000-${hash.toString(16).padStart(12, '0')}`;
}

export const fixture = createMockFixtures();
const representativeId = uuid('alexander');

export const accounts = [
  {
    id: uuid('dispatcher'),
    name: 'Анна Кузнецова',
    role: 'dispatcher' as const,
    courier_id: null,
    login: 'dispatcher',
    password: 'demo',
  },
  {
    id: uuid('representative'),
    name: 'Александр Смирнов',
    role: 'representative' as const,
    courier_id: representativeId,
    login: 'representative',
    password: 'demo',
  },
];
export type Account = (typeof accounts)[number];
export const office: OfficeDto = {
  id: uuid('office-main'),
  name: fixture.office?.name ?? 'Офис',
  address: fixture.office?.address ?? '',
  lat: 55.0304,
  lon: 82.9206,
};

export interface Receipt {
  hash: string;
  status: number;
  body: unknown;
}
export interface Operation {
  id: string;
  status: 'running' | 'succeeded' | 'failed';
  result: unknown;
  error: { code: string; message: string; details: null } | null;
}
export interface MockReply {
  status: number;
  body?: unknown;
  headers?: Record<string, string>;
}
interface MockState {
  activeAccount: Account | undefined;
  taskUser: UserDto | undefined;
  automaticAction: boolean;
  scenarioId: string;
  serviceDate: string;
  origin: number;
  loaded: boolean;
  algorithm: Algorithm;
  planVersion: bigint;
  orders: OrderDto[];
  couriers: CourierDto[];
  routes: RouteDto[];
  alerts: AlertDto[];
  history: HistoryDto[];
  operations: Map<string, Operation>;
  receipts: Map<string, Receipt>;
}

function restoreAccount(): Account | undefined {
  try {
    if (typeof sessionStorage === 'undefined') {
      return undefined;
    }

    return accounts.find((account) => account.id === sessionStorage.getItem('routeroad-mock-user'));
  } catch {
    return undefined;
  }
}

/** Данные мока не сохраняются между перезагрузками; хранится только выбранный мок-пользователь. */
export const mockState: MockState = {
  activeAccount: restoreAccount(),
  taskUser: undefined,
  automaticAction: false,
  scenarioId: crypto.randomUUID(),
  serviceDate: MOCK_SERVICE_DATE,
  origin: Date.now(),
  loaded: false,
  algorithm: 'greedy',
  planVersion: 0n,
  orders: [],
  couriers: [],
  routes: [],
  alerts: [],
  history: [],
  operations: new Map(),
  receipts: new Map(),
};

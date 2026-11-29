import { workdayResourceApi } from './resources/workdayApi';
import { ordersApi } from './resources/ordersApi';
import { couriersApi } from './resources/couriersApi';
import { alertsApi } from './resources/alertsApi';
import { historyApi } from './resources/historyApi';

/** Единый вход для UI. Реализация каждой группы ручек находится в resources/. */
export const workdayApi = {
  ...workdayResourceApi,
  ...ordersApi,
  ...couriersApi,
  ...alertsApi,
  ...historyApi,
};

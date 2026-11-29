import type { RouteDto } from '../dto/routeDto';
import type { MapDto } from '../dto/mapDto';
import type { RoutePlan } from '@/types/workday';

/** Сохраняем серверный порядок остановок; дорожную геометрию браузер не рассчитывает. */
export function mapRoute(route: MapDto['routes'][number] | RouteDto): RoutePlan {
  return {
    id: route.id,
    representativeId: route.courier_id,
    planVersion: route.plan_version,
    geometryKind: route.geometry_kind,
    visitIds: route.stops.flatMap((stop) => (stop.order_id ? [stop.order_id] : [])),
    geometry: route.geometry,
    stops: route.stops.map((stop) => ({
      type: stop.type,
      orderId: stop.order_id,
      officeId: stop.office_id,
      arrivalEta: stop.arrival_eta,
      departureEta: stop.departure_eta,
    })),
  };
}

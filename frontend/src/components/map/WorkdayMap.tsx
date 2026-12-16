import { useMemo, useRef } from 'react';
import type { LatLngTuple, Map as LeafletMap } from 'leaflet';
import { MapContainer, Polyline, ZoomControl } from 'react-leaflet';
import { mapConfig } from '@/config/map';
import { Icon } from '@/components/ui/Icon';
import type { Office, RoutePlan, MapVisit } from '@/types/workday';
import { getRouteColor } from '@/utils/routeColors';
import { MapViewport } from './MapViewport';
import { fitMapViewport } from './viewport';
import { MapTiles } from './MapTiles';
import { OfficeMapMarker, VisitMapMarker } from './MapMarkers';

interface WorkdayMapProps {
  visits: MapVisit[];
  routes?: RoutePlan[];
  routeColors?: ReadonlyMap<string, string>;
  office?: Office | null;
  offices?: Office[];
  selectedRepresentativeId?: string;
  selectedVisitId?: string;
  alertVisitIds?: string[];
  refusedVisitIds?: string[];
  onOpenVisit?: (id: string) => void;
  className?: string;
  label?: string;
}

/** Геометрия приходит через props; карта не знает об источнике данных и не строит маршруты. */
export function WorkdayMap({
  visits,
  routes = [],
  routeColors,
  office = null,
  offices,
  selectedRepresentativeId,
  selectedVisitId,
  alertVisitIds = [],
  refusedVisitIds = [],
  onOpenVisit,
  className = 'h-80',
  label = 'Карта заявок и маршрутов по Новосибирску',
}: WorkdayMapProps) {
  const map = useRef<LeafletMap>(null);
  const visibleOffices = useMemo(() => offices ?? (office ? [office] : []), [offices, office]);
  const alertIds = useMemo(() => new Set(alertVisitIds), [alertVisitIds]);
  const refusedIds = new Set(refusedVisitIds);
  const visitPositions = useMemo(
    () => new Map(routes.flatMap((route) => route.visitIds.map((id, index) => [id, index + 1]))),
    [routes],
  );
  const visibleRoutes = useMemo(
    () =>
      selectedRepresentativeId && selectedRepresentativeId !== 'all'
        ? routes.filter((route) => route.representativeId === selectedRepresentativeId)
        : routes,
    [routes, selectedRepresentativeId],
  );
  const visibleVisits = useMemo(() => {
    // До построения плана назначения ещё нет, поэтому показываем все заявки.
    if (!routes.length || !selectedRepresentativeId || selectedRepresentativeId === 'all') {
      return visits;
    }

    const visitsById = new Map(visits.map((visit) => [visit.id, visit]));

    return visibleRoutes.flatMap((route) =>
      route.visitIds.flatMap((id) => {
        const visit = visitsById.get(id);

        return visit ? [visit] : [];
      }),
    );
  }, [visits, routes.length, selectedRepresentativeId, visibleRoutes]);
  const points = useMemo(() => {
    const positions: LatLngTuple[] = visibleVisits.map((visit) => [
      visit.location.lat,
      visit.location.lon,
    ]);

    for (const item of visibleOffices) {
      positions.push([item.location.lat, item.location.lon]);
    }

    for (const route of visibleRoutes) {
      for (const [lon, lat] of route.geometry?.coordinates ?? []) {
        positions.push([lat, lon]);
      }
    }

    return positions;
  }, [visibleVisits, visibleOffices, visibleRoutes]);
  const selectedVisit = visibleVisits.find((visit) => visit.id === selectedVisitId);
  const selectedPoint: LatLngTuple | undefined = selectedVisit
    ? [selectedVisit.location.lat, selectedVisit.location.lon]
    : undefined;

  return (
    <div
      role="region"
      aria-label={label}
      className={`relative isolate overflow-hidden rounded-2xl bg-canvas ${className}`}
    >
      <MapContainer
        ref={map}
        center={mapConfig.center}
        zoom={mapConfig.zoom}
        minZoom={mapConfig.minZoom}
        maxZoom={mapConfig.maxZoom}
        zoomControl={false}
        keyboard
        scrollWheelZoom
        className="absolute inset-0 size-full font-sans"
      >
        <MapTiles />
        <ZoomControl
          position="topright"
          zoomInTitle="Увеличить карту"
          zoomOutTitle="Уменьшить карту"
        />
        <MapViewport points={points} selectedPoint={selectedPoint} />
        {visibleRoutes.map(
          (route) =>
            route.geometry && (
              <Polyline
                key={route.id}
                positions={route.geometry.coordinates.map(([lon, lat]) => [lat, lon])}
                pathOptions={{
                  color:
                    routeColors?.get(route.representativeId) ??
                    getRouteColor(routes.indexOf(route)),
                  weight: 4,
                  opacity: 0.85,
                }}
              />
            ),
        )}
        {visibleOffices.map((item) => (
          <OfficeMapMarker key={item.id} office={item} />
        ))}
        {visibleVisits.map((visit) => (
          <VisitMapMarker
            key={visit.id}
            visit={visit}
            number={visitPositions.get(visit.id)}
            refused={refusedIds.has(visit.id)}
            selected={visit.id === selectedVisitId}
            hasAlert={alertIds.has(visit.id)}
            onOpen={onOpenVisit}
          />
        ))}
      </MapContainer>
      <button
        type="button"
        aria-label="Показать все точки на карте"
        title="Показать все точки на карте"
        onClick={() => {
          if (map.current) {
            fitMapViewport(map.current, points);
          }
        }}
        className="absolute top-[84px] right-2.5 z-[1000] flex size-[34px] items-center justify-center rounded-sm border-2 border-black/20 bg-white text-ink shadow-sm hover:bg-canvas"
      >
        <Icon name="target" className="size-4" />
      </button>
      <p className="sr-only">
        Стрелки перемещают карту, плюс и минус меняют масштаб. Маркеры доступны с клавиатуры. Линии
        маршрутов получены из API.
      </p>
    </div>
  );
}

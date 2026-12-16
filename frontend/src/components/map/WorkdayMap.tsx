import { useMemo, useRef } from 'react';
import { latLngBounds, type LatLngTuple, type Map as LeafletMap } from 'leaflet';
import { MapContainer, ZoomControl } from 'react-leaflet';
import { mapConfig } from '@/config/map';
import { Icon } from '@/components/ui/Icon';
import type { Office, RoutePlan, MapVisit } from '@/types/workday';
import { MapViewport } from './MapViewport';
import { fitMapViewport } from './viewport';
import { MapTiles } from './MapTiles';
import { OfficeMapMarker, VisitMapMarker } from './MapMarkers';
import { RouteLines } from './RouteLines';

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
  const singleRepresentative = Boolean(
    selectedRepresentativeId && selectedRepresentativeId !== 'all',
  );
  const visibleRoutes = useMemo(
    () =>
      singleRepresentative
        ? routes.filter((route) => route.representativeId === selectedRepresentativeId)
        : routes,
    [routes, selectedRepresentativeId, singleRepresentative],
  );
  const visitPositions = useMemo(
    () =>
      new Map(visibleRoutes.flatMap((route) => route.visitIds.map((id, index) => [id, index + 1]))),
    [visibleRoutes],
  );
  const visibleVisits = useMemo(() => {
    // До построения плана назначения ещё нет, поэтому показываем все заявки.
    if (!routes.length || !singleRepresentative) {
      return visits;
    }

    const visitsById = new Map(visits.map((visit) => [visit.id, visit]));

    return visibleRoutes.flatMap((route) =>
      route.visitIds.flatMap((id) => {
        const visit = visitsById.get(id);

        return visit ? [visit] : [];
      }),
    );
  }, [visits, routes.length, singleRepresentative, visibleRoutes]);
  const lines = useMemo(
    () =>
      visibleRoutes.flatMap((route) => {
        if (!route.geometry) {
          return [];
        }

        const positions = route.geometry.coordinates.map<LatLngTuple>(([lon, lat]) => [lat, lon]);

        return [{ route, positions, bounds: latLngBounds(positions) }];
      }),
    [visibleRoutes],
  );
  const points = useMemo(() => {
    const positions: LatLngTuple[] = visibleVisits.map((visit) => [
      visit.location.lat,
      visit.location.lon,
    ]);

    for (const item of visibleOffices) {
      positions.push([item.location.lat, item.location.lon]);
    }

    // Для подбора масштаба достаточно границ линии, включая объезды между остановками.
    for (const { bounds } of lines) {
      positions.push([bounds.getSouth(), bounds.getWest()], [bounds.getNorth(), bounds.getEast()]);
    }

    return positions;
  }, [visibleVisits, visibleOffices, lines]);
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
        zoomSnap={0.25}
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
        <RouteLines lines={lines} routes={routes} routeColors={routeColors} />
        {visibleOffices.map((item) => (
          <OfficeMapMarker key={item.id} office={item} />
        ))}
        {visibleVisits.map((visit) => (
          <VisitMapMarker
            key={visit.id}
            visit={visit}
            routePosition={singleRepresentative ? visitPositions.get(visit.id) : undefined}
            refused={refusedIds.has(visit.id)}
            selected={visit.id === selectedVisitId}
            hasAlert={alertIds.has(visit.id)}
            onOpen={onOpenVisit}
          />
        ))}
      </MapContainer>
      {lines.length > 0 && (
        <div className="pointer-events-none absolute bottom-6 left-4 z-[500] flex gap-3 rounded-lg bg-white/95 px-2.5 py-1 text-[11px] font-medium shadow-sm">
          {lines.some(({ route }) => route.geometryKind === 'road') && (
            <span className="flex items-center gap-1.5">
              <span className="w-5 rounded-full border-t-[3px]" aria-hidden="true" />
              По дорогам
            </span>
          )}
          {lines.some(({ route }) => route.geometryKind === 'straight') && (
            <span className="flex items-center gap-1.5">
              <span className="w-5 border-t-2 border-dashed" aria-hidden="true" />
              По прямой
            </span>
          )}
        </div>
      )}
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

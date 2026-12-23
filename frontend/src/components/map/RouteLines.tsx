import { useCallback, useMemo, useSyncExternalStore } from 'react';
import type { LatLngTuple } from 'leaflet';
import { Pane, Polyline, useMap } from 'react-leaflet';
import type { RoutePlan } from '@/types/workday';
import { getRouteColor } from '@/utils/routeColors';
import { drawRouteLane, LANE_PROJECTION_ZOOM, prepareRouteLanes } from './routeLanes';

interface RouteLinesProps {
  lines: { route: RoutePlan; positions: LatLngTuple[] }[];
  routes: RoutePlan[];
  routeColors?: ReadonlyMap<string, string>;
}

export function RouteLines({ lines, routes, routeColors }: RouteLinesProps) {
  const map = useMap();
  const subscribeToZoom = useCallback(
    (listener: () => void) => {
      map.on('zoomend', listener);

      return () => {
        map.off('zoomend', listener);
      };
    },
    [map],
  );
  // Первый fitBounds может закончиться до подписки компонента на zoomend.
  const zoom = useSyncExternalStore(subscribeToZoom, () => map.getZoom());

  const lanes = useMemo(() => {
    if (lines.length < 2) {
      return null;
    }

    return prepareRouteLanes(
      lines.map(({ route, positions }) => ({
        id: route.id,
        positions: positions.map((point) => map.project(point, LANE_PROJECTION_ZOOM)),
      })),
    );
  }, [lines, map]);

  const displayedPositions = useMemo(() => {
    if (!lanes) {
      return lines.map(({ positions }) => positions);
    }

    const scale = map.getZoomScale(LANE_PROJECTION_ZOOM, zoom);

    return lanes.map((lane) =>
      drawRouteLane(lane, scale).map<LatLngTuple>(({ x, y }) => {
        const { lat, lng } = map.unproject([x, y], LANE_PROJECTION_ZOOM);

        return [lat, lng];
      }),
    );
  }, [lanes, lines, map, zoom]);

  const weight = lines.length === 1 ? 5 : 4;

  return (
    <>
      <Pane name="route-outlines" style={{ zIndex: 401 }}>
        {lines.map(
          ({ route, positions }, index) =>
            route.geometryKind === 'road' && (
              <Polyline
                key={route.id}
                interactive={false}
                positions={displayedPositions[index] ?? positions}
                smoothFactor={0}
                pathOptions={{ color: '#fff', weight: weight + 3, opacity: 0.9 }}
              />
            ),
        )}
      </Pane>
      <Pane name="route-lines" style={{ zIndex: 402 }}>
        {lines.map(({ route, positions }, index) => {
          const road = route.geometryKind === 'road';
          const color =
            routeColors?.get(route.representativeId) ?? getRouteColor(routes.indexOf(route));

          return (
            <Polyline
              key={route.id}
              interactive={false}
              positions={displayedPositions[index] ?? positions}
              smoothFactor={0}
              pathOptions={{
                color,
                weight: road ? weight : 3,
                opacity: road ? 0.95 : 0.8,
                dashArray: road ? undefined : '7 7',
              }}
            />
          );
        })}
      </Pane>
    </>
  );
}

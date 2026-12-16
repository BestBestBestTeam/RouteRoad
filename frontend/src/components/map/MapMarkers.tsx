import { useEffect, useMemo, useRef } from 'react';
import { divIcon, type Marker as LeafletMarker } from 'leaflet';
import { Marker, Popup } from 'react-leaflet';
import { getVisitStatusLabel } from '@/utils/workday';
import type { Office, MapVisit, VisitStatus } from '@/types/workday';

interface VisitMapMarkerProps {
  visit: MapVisit;
  number?: number;
  refused: boolean;
  selected: boolean;
  hasAlert: boolean;
  onOpen?: (id: string) => void;
}

const markerColors: Record<VisitStatus, string> = {
  new: 'bg-white text-ink',
  unassigned: 'bg-white text-ink',
  assigned: 'bg-accent text-ink',
  'en-route': 'bg-blue-700 text-white',
  arrived: 'bg-violet-700 text-white',
  'in-progress': 'bg-emerald-700 text-white',
  completed: 'bg-gray-500 text-white',
  cancelled: 'bg-gray-500 text-white',
  rescheduled: 'bg-gray-500 text-white',
};

export function VisitMapMarker({
  visit,
  number,
  selected,
  hasAlert,
  refused,
  onOpen,
}: VisitMapMarkerProps) {
  const marker = useRef<LeafletMarker>(null);
  const heading = number === undefined ? 'Встреча' : `Встреча ${number} по маршруту`;
  const status = refused ? 'Отказ принят' : getVisitStatusLabel(visit);
  const label = `${heading}, ${status}, ${visit.address}${hasAlert ? ', есть открытый алерт' : ''}`;
  const color = refused ? 'bg-danger text-white' : markerColors[visit.status];
  const ring = hasAlert ? 'ring-2 ring-danger' : selected ? 'ring-2 ring-ink' : '';
  const icon = useMemo(
    () =>
      divIcon({
        className: hasAlert ? 'route-map-marker route-map-marker-alert' : 'route-map-marker',
        // В HTML попадает только числовой индекс; внешние строки экранирует React.
        html: `<span class="flex size-8 items-center justify-center rounded-full border-2 border-white text-xs font-bold shadow-md ${color} ${ring}">${number ?? '•'}</span>`,
        iconSize: [32, 32],
        iconAnchor: [16, 16],
        popupAnchor: [0, -18],
      }),
    [number, color, ring, hasAlert],
  );

  useEffect(() => {
    marker.current?.getElement()?.setAttribute('aria-label', label);
  }, [label, icon]);

  return (
    <Marker
      ref={marker}
      position={[visit.location.lat, visit.location.lon]}
      icon={icon}
      title={label}
      alt={label}
      keyboard
      eventHandlers={{
        add: () => marker.current?.getElement()?.setAttribute('aria-label', label),
      }}
    >
      <Popup minWidth={180} maxWidth={260} maxHeight={180}>
        <div className="flex min-w-36 flex-col gap-1.5 font-sans text-xs text-ink">
          <strong className="text-sm">{heading}</strong>
          <p className="m-0! font-medium">{status}</p>
          <p className="m-0!">{visit.address}</p>
          <p className="m-0!">{visit.client}</p>
          {hasAlert && (
            <p className="m-0! font-semibold text-danger">Требует внимания диспетчера</p>
          )}
          {visit.time && (
            <p className="m-0!">
              {visit.time}–{visit.endTime} · {visit.duration} мин
            </p>
          )}
          {onOpen && (
            <button
              type="button"
              onClick={() => onOpen(visit.id)}
              className="mt-2 min-h-9 rounded-lg bg-accent px-3 py-1 font-semibold"
            >
              Подробнее
            </button>
          )}
        </div>
      </Popup>
    </Marker>
  );
}

export function OfficeMapMarker({ office }: { office: Office }) {
  const marker = useRef<LeafletMarker>(null);
  const label = `${office.name}: ${office.address}`;
  const icon = useMemo(
    () =>
      divIcon({
        className: 'route-map-office',
        html: '<span class="flex size-9 items-center justify-center rounded-xl border-2 border-white bg-accent font-sans text-sm font-bold text-ink shadow-md">О</span>',
        iconSize: [36, 36],
        iconAnchor: [18, 18],
        popupAnchor: [0, -20],
      }),
    [],
  );

  useEffect(() => {
    marker.current?.getElement()?.setAttribute('aria-label', label);
  }, [label]);

  return (
    <Marker
      ref={marker}
      position={[office.location.lat, office.location.lon]}
      icon={icon}
      title={label}
      alt={label}
      keyboard
      eventHandlers={{ add: () => marker.current?.getElement()?.setAttribute('aria-label', label) }}
    >
      <Popup>
        <strong>{office.name}</strong>
        <p>{office.address}</p>
        <p>Начальная точка дня · получение карт</p>
      </Popup>
    </Marker>
  );
}

import type { RoutePlan } from '@/types/workday';

const palette = ['#c6a900', '#9c83cb', '#3c9c83', '#d17a53', '#5793bd', '#858a96'];

export function getRouteColor(index: number): string {
  return palette[index] ?? `hsl(${(index * 137.508) % 360} 58% 42%)`;
}

export function getRouteColors(routes: RoutePlan[]): Map<string, string> {
  const colors = new Map<string, string>();

  // Индекс берётся из общей карты, чтобы выбор представителя не менял цвет его линии.
  for (const [index, route] of routes.entries()) {
    if (route.geometry) {
      colors.set(route.representativeId, getRouteColor(index));
    }
  }

  return colors;
}

import { useOutletContext } from 'react-router';
import type { RepresentativeDay } from '@/types/representativeDay';

export function useRepresentativeDay() {
  return useOutletContext<RepresentativeDay>();
}

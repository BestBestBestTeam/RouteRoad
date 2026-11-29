import type { OfficeDto } from '../dto/officeDto';
import type { Office } from '@/types/workday';

/** UI хранит координаты объекта вместе, протокол передаёт lat/lon отдельными полями. */
export function mapOffice(office: OfficeDto): Office {
  return {
    id: office.id,
    name: office.name,
    address: office.address,
    location: { lat: office.lat, lon: office.lon },
  };
}

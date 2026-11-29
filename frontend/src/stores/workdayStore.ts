import { create } from 'zustand';

/** Только состояние интерфейса; серверные данные, ошибки и загрузка принадлежат Query. */
interface WorkdayUiState {
  selectedRepresentativeId: string;
  searchQuery: string;
  notice: string | null;
  selectRepresentative: (id: string) => void;
  setSearchQuery: (value: string) => void;
  setNotice: (value: string | null) => void;
  resetUi: () => void;
}
export const useWorkdayStore = create<WorkdayUiState>((set) => ({
  selectedRepresentativeId: 'all',
  searchQuery: '',
  notice: null,
  selectRepresentative: (id) => set({ selectedRepresentativeId: id }),
  setSearchQuery: (searchQuery) => set({ searchQuery }),
  setNotice: (notice) => set({ notice }),
  resetUi: () => set({ selectedRepresentativeId: 'all', searchQuery: '', notice: null }),
}));

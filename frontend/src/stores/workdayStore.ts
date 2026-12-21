import { create } from 'zustand';

/** Только состояние интерфейса; серверные данные, ошибки и загрузка принадлежат Query. */
interface WorkdayUiState {
  selectedRepresentativeId: string;
  notice: string | null;
  selectRepresentative: (id: string) => void;
  setNotice: (value: string | null) => void;
  resetUi: () => void;
}

const NOTICE_DURATION_MS = 5_000;

export const useWorkdayStore = create<WorkdayUiState>((set) => {
  let noticeTimeout: ReturnType<typeof setTimeout> | undefined;

  function clearNoticeTimeout() {
    clearTimeout(noticeTimeout);
    noticeTimeout = undefined;
  }

  return {
    selectedRepresentativeId: 'all',
    notice: null,
    selectRepresentative: (id) => set({ selectedRepresentativeId: id }),
    setNotice: (notice) => {
      clearNoticeTimeout();

      if (notice !== null) {
        noticeTimeout = setTimeout(() => {
          noticeTimeout = undefined;
          set({ notice: null });
        }, NOTICE_DURATION_MS);
      }

      set({ notice });
    },
    resetUi: () => {
      clearNoticeTimeout();
      set({ selectedRepresentativeId: 'all', notice: null });
    },
  };
});

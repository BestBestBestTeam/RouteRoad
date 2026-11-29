import { useState, type RefObject } from 'react';
import { useSession, useUpdateProfile } from '@/hooks/useSession';
import { errorMessage } from '@/api/http';
import { Dialog } from '@/components/ui/Dialog';
import { Button } from '@/components/ui/Button';
import { FilterField, inputClass } from '@/components/ui/QueryControls';

export function ProfileSettings({
  onClose,
  returnFocusRef,
}: {
  onClose: () => void;
  returnFocusRef?: RefObject<HTMLElement | null>;
}) {
  const { data: user } = useSession();
  const updateProfile = useUpdateProfile();
  const [name, setName] = useState(user?.name ?? '');
  const [saved, setSaved] = useState(false);

  return (
    <Dialog title="Настройки профиля" onClose={onClose} returnFocusRef={returnFocusRef}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          updateProfile.mutate(name.trim(), { onSuccess: () => setSaved(true) });
        }}
      >
        <FilterField label="Имя и фамилия">
          <input
            autoComplete="name"
            value={name}
            minLength={2}
            maxLength={64}
            required
            onChange={(e) => {
              setName(e.target.value);
              setSaved(false);
            }}
            className={inputClass}
          />
        </FilterField>
        <p className="text-xs leading-relaxed text-muted">
          Имя будет сохранено в профиле пользователя.
        </p>
        {updateProfile.error && (
          <p role="alert" className="text-sm text-danger">
            {errorMessage(updateProfile.error)}
          </p>
        )}
        {saved && (
          <p role="status" className="text-sm text-success">
            Профиль сохранён
          </p>
        )}
        <Button type="submit" disabled={updateProfile.isPending}>
          {updateProfile.isPending ? 'Сохраняем…' : 'Сохранить'}
        </Button>
      </form>
    </Dialog>
  );
}

import type { RefuseWorkdayInput } from '@/types/workdayCommands';
import { useState } from 'react';
import { useLogout } from '@/hooks/useSession';
import { useRepresentativeDay } from '@/hooks/useRepresentativeDay';
import { useWorkdayCommand } from '@/hooks/useWorkdayCommand';
import { workdayApi } from '@/api/workdayApi';
import { errorMessage } from '@/api/http';
import { Avatar } from '@/components/ui/Avatar';
import { Button } from '@/components/ui/Button';
import { Dialog } from '@/components/ui/Dialog';
import { QueryFeedback, inputClass } from '@/components/ui/QueryControls';
import { formatServiceDate } from '@/utils/date';
import { ProfileSettings } from '@/components/profile/ProfileSettings';

export default function ProfilePage() {
  const [settings, setSettings] = useState(false);
  const [refuse, setRefuse] = useState(false);
  const [reason, setReason] = useState('');
  const day = useRepresentativeDay();
  const user = day.user;
  const data = day.schedule;
  const offline = day.savedAt !== undefined;
  const logout = useLogout();
  const refusal = useWorkdayCommand(
    (input: RefuseWorkdayInput, command, signal) =>
      workdayApi.refuseDay(input.id, input.date, input.reason, command, signal),
    'Отказ от оставшихся встреч принят.',
  );

  return (
    <section className="max-w-3xl px-5 py-6 md:px-8">
      <h1 className="text-[28px] font-semibold tracking-tight">Профиль</h1>
      <div className="mt-6 flex items-center gap-4">
        <Avatar initials={user.initials} className="size-14 text-base" />
        <div>
          <h2 className="text-lg font-semibold">{user.name}</h2>
          <p className="mt-1 text-sm text-muted">Выездной представитель</p>
        </div>
      </div>
      <QueryFeedback loading={day.loading} error={day.error} retry={day.retry} />
      {data && (
        <>
          <section className="mt-6 rounded-2xl bg-canvas p-4">
            <h2 className="font-semibold">Рабочий день</h2>
            <dl className="mt-4 space-y-3 text-sm">
              <div className="flex justify-between">
                <dt>Дата</dt>
                <dd>{formatServiceDate(data.date)}</dd>
              </div>
              <div className="flex justify-between">
                <dt>Смена</dt>
                <dd>
                  {data.shiftStart}–{data.shiftEnd}
                </dd>
              </div>
              <div className="flex justify-between">
                <dt>Завершено</dt>
                <dd>
                  {data.representative.completed} из {data.representative.total}
                </dd>
              </div>
            </dl>
          </section>
          {data.offices.map((office) => (
            <section key={office.id} className="mt-4 rounded-2xl border border-line p-4">
              <h2 className="text-sm font-semibold">{office.name}</h2>
              <p className="mt-3 text-sm">{office.address}</p>
            </section>
          ))}
          {data.representative.isAvailable === false && (
            <p className="mt-4 text-sm text-muted">Новые назначения на сегодня недоступны.</p>
          )}
          {!offline && data.representative.availableActions?.includes('REFUSE_WORKDAY') && (
            <Button className="mt-6 w-full" variant="danger" onClick={() => setRefuse(true)}>
              Отказаться от оставшихся встреч
            </Button>
          )}
        </>
      )}
      {offline ? (
        <p className="mt-6 text-sm text-muted">
          Настройки профиля и выход доступны после подключения к интернету.
        </p>
      ) : (
        <>
          <Button className="mt-6 w-full" onClick={() => setSettings(true)}>
            Настройки профиля
          </Button>
          {settings && <ProfileSettings onClose={() => setSettings(false)} />}
          <Button
            className="mt-4 w-full"
            variant="secondary"
            disabled={logout.isPending}
            onClick={() => logout.mutate()}
          >
            {logout.isPending ? 'Выходим…' : 'Выйти'}
          </Button>
          {logout.error && (
            <p role="alert" className="mt-3 text-sm text-danger">
              {errorMessage(logout.error)}
            </p>
          )}
        </>
      )}
      {!offline && refuse && data && (
        <Dialog title="Отказаться от оставшихся встреч?" onClose={() => setRefuse(false)}>
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              refusal.run(
                { id: data.representative.id, date: data.date, reason },
                { onSuccess: () => setRefuse(false) },
              );
            }}
          >
            <p className="text-sm text-muted">
              Начатую встречу можно завершить. Диспетчер увидит отказ от остальных встреч.
            </p>
            <label className="grid gap-2 text-sm">
              Причина
              <textarea
                className={inputClass + ' py-3'}
                rows={3}
                minLength={3}
                maxLength={500}
                required
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
            </label>
            {refusal.errorText && (
              <p role="alert" className="text-sm text-danger">
                {refusal.errorText}
              </p>
            )}
            <Button
              type="submit"
              disabled={refusal.isPending || reason.trim().length < 3}
              variant="danger"
            >
              {refusal.isPending ? 'Сохраняем…' : 'Подтвердить отказ'}
            </Button>
          </form>
        </Dialog>
      )}
    </section>
  );
}

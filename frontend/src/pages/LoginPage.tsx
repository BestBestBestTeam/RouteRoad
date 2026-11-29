import { useState } from 'react';
import { Navigate } from 'react-router';
import { useLogin, useSession } from '@/hooks/useSession';
import { errorMessage } from '@/api/http';
import { apiConfig } from '@/config/api';
import { Button } from '@/components/ui/Button';
import { FilterField, inputClass, QueryFeedback } from '@/components/ui/QueryControls';

export default function LoginPage() {
  const session = useSession();
  const login = useLogin();
  const [credentials, setCredentials] = useState({ login: '', password: '' });

  if (session.data) {
    return <Navigate to={`/${session.data.role}`} replace />;
  }

  return (
    <main className="grid min-h-dvh place-items-center px-5 py-10">
      <section className="w-full max-w-[440px] rounded-3xl border border-line bg-white p-6 shadow-sm sm:p-8">
        <p className="text-2xl font-bold">RouteRoad</p>
        <h1 className="mt-6 text-2xl font-semibold">Вход в рабочий день</h1>
        <QueryFeedback
          loading={session.isPending}
          error={errorMessage(session.error)}
          retry={() => void session.refetch()}
        />
        {apiConfig.mocking && (
          <div className="mt-4 rounded-xl bg-accent-soft p-4 text-sm">
            <p>Мок API · синтетические данные</p>
            <p className="mt-2 text-xs text-muted">
              Пароль обоих пользователей: demo. День сохраняется до перезагрузки вкладки.
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              {['dispatcher', 'representative'].map((value) => (
                <button
                  key={value}
                  type="button"
                  className="min-h-10 rounded-lg bg-white px-3 text-xs"
                  onClick={() => setCredentials({ login: value, password: 'demo' })}
                >
                  {value === 'dispatcher' ? 'Диспетчер' : 'Представитель'}
                </button>
              ))}
            </div>
          </div>
        )}
        <form
          className="mt-6 space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            login.mutate(credentials);
          }}
        >
          <FilterField label="Логин">
            <input
              className={inputClass}
              autoComplete="username"
              required
              value={credentials.login}
              onChange={(e) => setCredentials({ ...credentials, login: e.target.value })}
            />
          </FilterField>
          <FilterField label="Пароль">
            <input
              type="password"
              className={inputClass}
              autoComplete="current-password"
              required
              value={credentials.password}
              onChange={(e) => setCredentials({ ...credentials, password: e.target.value })}
            />
          </FilterField>
          {login.error && (
            <p role="alert" className="text-sm text-danger">
              {errorMessage(login.error)}
            </p>
          )}
          <Button
            type="submit"
            className="w-full"
            disabled={login.isPending || session.isPending || session.isError}
          >
            {login.isPending ? 'Входим…' : 'Войти'}
          </Button>
        </form>
      </section>
    </main>
  );
}

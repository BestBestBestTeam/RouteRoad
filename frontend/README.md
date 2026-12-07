# RouteRoad · frontend

React / TypeScript, Tailwind, TanStack Query, Zustand, React Router, Leaflet и Lucide.
UI диспетчера и представителя использует HTTP-клиент по [контракту Java](../docs/frontend-api.md).
Для полного сценария на синтетических данных есть режим MSW. PWA, IndexedDB
и офлайн-синхронизация остаются следующим этапом.

## Запуск

Node.js 24.x и npm. Из `frontend`:

```sh
npm ci
npm run dev:mock
```

Открыть **http://127.0.0.1:5173**. Тестовые пользователи: `dispatcher` и
`representative`, пароль обоих — `demo`. Сначала войти диспетчером, загрузить
заявки и построить маршруты. Затем выйти через аватар и войти представителем.
Мок-день общий для ролей одной вкладки, живёт в памяти и очищается при перезагрузке.
Оба алгоритма в моках используют фиксированные назначения и прямые линии.
Подложке карты нужен интернет.

С настоящей Java:

```sh
npm run dev:api
```

`npm run dev` также запускает настоящий API. Vite проксирует `/api` на
`http://127.0.0.1:8081`; другой адрес задаётся `API_PROXY_TARGET` в `.env.local`.
При недоступном сервере показывается ошибка, подмены моками нет.
После смены режима перезапустить Vite и обновить вкладку.

С Java доступны вход, чтение, загрузка учебного дня и сброс. Диспетчер видит
логины подготовленных демо-учёток во вкладке «Представители». Построение
маршрутов и действия по встречам пока доступны в `dev:mock`.

Примеры задержек и ошибок — в [.env.example](.env.example).
**Ctrl+Alt+клик** открывает исходник через Code Inspector; личный редактор
задаётся `CODE_EDITOR=code` или `cursor` в `.env.local`.

## Проверки

```sh
npm run typecheck
npm run lint
npm run format:check
npm run test:api
npm run build
```

`test:api` проверяет HTTP-клиент с теми же MSW-обработчиками без Java и браузера.
`npm run format` применяет Prettier, `npm run preview` показывает production-сборку
без моков. E2E-набора нет; интерфейс проверяется вручную.

## Docker

Стек Nginx, Java, PostgreSQL и генератора Python запускается из корня. Настройка `.env` и команды
описаны в [корневом README](../README.md#запуск-в-docker).

Nginx раздаёт сборку на **http://localhost:8080** и передаёт `/api` в Java на том же
origin. Для HMR с контейнерным backend запустите `npm run dev:api`. При изменении
`BACKEND_PORT` установите соответствующий `API_PROXY_TARGET` в `.env.local`.

## Документация

- [API и TanStack Query: объяснение, разработка, тестирование](docs/api-development.md)
- [Архитектура](docs/frontend-architecture.md)
- [Общие требования и контракты](../README.md#документация)
- [Инструкции и навыки для Codex](AGENTS.md#навыки-проекта). Для автоматического обнаружения навыков `frontend/.agents/skills` открывайте сессию с рабочим каталогом `frontend`.

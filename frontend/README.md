# RouteRoad · frontend

React / TypeScript, Tailwind, TanStack Query, Zustand, React Router, Leaflet и Lucide.
UI диспетчера и представителя использует HTTP-клиент по [контракту Java](docs/frontend-api.md).
Для работы без Java есть отдельный режим MSW. Интеграция с настоящим сервером
ещё не проверена; PWA, IndexedDB и офлайн-синхронизация остаются следующим этапом.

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

Общий [compose.yaml](../compose.yaml) находится в корне RouteRoad. Из корня:

```sh
docker compose up --build -d
docker compose down
```

Nginx раздаёт сборку на **http://localhost:8080**. После изменения исходников
нужна пересборка. Пока Java не включена в Compose и конфигурацию Nginx,
`/api` в контейнере отвечает JSON 503. Моки в production-сборку не входят.

## Документация

- [API и TanStack Query: объяснение, разработка, тестирование](docs/api-development.md)
- [Архитектура](docs/frontend-architecture.md)
- [Сущности и HTTP-контракт для Java](docs/frontend-api.md)
- [MVP](docs/mvp-requirements.md), [синхронизация](docs/status-sync.md)
- [Внутренний контракт Java/Python](docs/entity.md), [решения](docs/decisions.md)

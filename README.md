# RouteRoad

Учебный проект по распределению заявок и построению маршрутов выездных представителей.

## Запуск в Docker

Команды выполняются из корня репозитория. Создайте `.env` из [.env.example](.env.example)
и задайте `DB_PASSWORD` и `ROUTEROAD_PLANNING_CALLBACK_TOKEN` (секрет длиной от 32 символов).
Для существующей БД используйте её текущие `DB_USERNAME`,
`DB_PASSWORD` и при необходимости `DB_PORT`.

```powershell
Copy-Item .env.example .env
```

```sh
docker compose up --build -d
docker compose ps
```

- **Интерфейс и `/api`** доступны на `http://localhost:8080`. Nginx раздаёт сборку и проксирует запросы в Java. При конфликте портов измените `FRONTEND_PORT`.
- **Java** доступна напрямую на `http://127.0.0.1:8081` для Vite и проверки API. `GET /api/health` доступен и через Nginx.
- **Генератор Python** отвечает на `http://127.0.0.1:8000`. Java обращается к нему по `http://routing:8000` внутри Compose.
- **PostgreSQL** слушает `127.0.0.1:5432` по умолчанию. Внутри Compose Java подключается к `postgres:5432`. Flyway применяет миграции при старте Java.

Имя проекта `routeroad` и том `postgres_data` сохранены. В стандартном запуске
Compose использует прежний `routeroad_postgres_data`. `docker compose down`
останавливает стек и сохраняет данные. Для разработки Java вне контейнера
можно запустить только БД командой `docker compose up -d postgres`.

Для учебного дня на новой БД настройте в `.env` первого диспетчера и подготовку
сценария по шаблону. `ROUTEROAD_DEMO_ENABLED=true` разрешает учебные команды
и подключает генератор. Задайте дату и опорное время
с этой же датой, например 09:00 по Новосибирску. После первого запуска можно
отключить bootstrap диспетчера и убрать его пароль из окружения.

Чтобы включить расчёт, задайте `ROUTEROAD_PLANNING_ENABLED=true` в `.env`.
Диспетчер нажимает **«Загрузить заявки»**, выбирает алгоритм и нажимает
**«Построить маршруты»**. После активации плана маршруты появятся на карте
диспетчера и в расписаниях назначенных представителей. Прямые линии на карте
соединяют остановки в порядке маршрута.

Если задан `ROUTEROAD_DEMO_REPRESENTATIVE_PASSWORD`, диспетчер увидит
логины `rep-01`, `rep-02` и т. д. в списке представителей. Они подходят для
входа через обычную форму. **«Очистить день»** удаляет данные дня и учётки
представителей. Для демонстрации действий по встречам используйте `npm run dev:mock`
из `frontend`.

## Документация

- [ТЗ](docs/tz.txt), [видение](docs/vision.md), [требования MVP](docs/mvp-requirements.md) и [решения](docs/decisions.md).
- [HTTP-контракт frontend ↔ Java](docs/backend-frontend.md), [совместная схема и обмен Java ↔ Python](docs/backend-python.md) и [синхронизация статусов](docs/status-sync.md).
- [Frontend](frontend/README.md), [Java](backend/README.md) и [Python](routing-service/README.md).

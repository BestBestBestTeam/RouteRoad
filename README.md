# RouteRoad

Учебный проект по распределению заявок и построению маршрутов выездных представителей.

## Запуск в Docker

Команды выполняются из корня репозитория. Создайте `.env` из [.env.example](.env.example)
и задайте `DB_PASSWORD`. Для существующей БД используйте её текущие `DB_USERNAME`,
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
- **PostgreSQL** слушает `127.0.0.1:5432` по умолчанию. Внутри Compose Java подключается к `postgres:5432`. Flyway применяет миграции при старте Java.

Имя проекта `routeroad` и том `postgres_data` сохранены. В стандартном запуске
Compose использует прежний `routeroad_postgres_data`. `docker compose down`
останавливает стек и сохраняет данные. Для разработки Java вне контейнера
можно запустить только БД командой `docker compose up -d postgres`.

На новой БД подготовьте первого диспетчера через параметры `ROUTEROAD_BOOTSTRAP_DISPATCHER_*`
из шаблона `.env`. После создания аккаунта выключите bootstrap и уберите его пароль
из окружения. Создание аккаунта и загрузка рабочего сценария выполняются отдельно.
На чистой БД чтения рабочего дня возвращают `SCENARIO_NOT_INITIALIZED`.
Для полного демосценария используйте `npm run dev:mock` из `frontend`.

## Документация

- [ТЗ](docs/tz.txt), [видение](docs/vision.md), [требования MVP](docs/mvp-requirements.md) и [решения](docs/decisions.md).
- [HTTP-контракт frontend ↔ Java](docs/frontend-api.md), [совместная схема и обмен Java ↔ Python](docs/entity.md) и [синхронизация статусов](docs/status-sync.md).
- [Frontend](frontend/README.md), [Java](backend/README.md) и [Python](routing-service/README.md).

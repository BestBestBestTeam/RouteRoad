# routing-service

Сервис назначения заявок полевым представителям RouteRoad (Python-сторона,
все данные синтетические). Ядро принимает сценарий дня — офисы, представителей
со сменами и заявки с окнами — и возвращает маршруты и назначения: кто, куда,
когда и почему заявка не назначена.

Два алгоритма на одной модели: `greedy` (дешёвая вставка заявка за заявкой)
и `ortools` (VRPTW через OR-Tools RoutingModel). Числа обоих пересчитывает
общий код (`app/core/common.py`), поэтому остановки, ETA, расстояния и
нарушения окон сходятся с валидатором. Контракт модели и правил —
[docs/contract-python.md](docs/contract-python.md).
Общие документы проекта находятся в корне. Границы Java и Python описаны в
[docs/backend-python.md](../docs/backend-python.md), актуальный HTTP-контракт браузера и Java —
в [docs/backend-frontend.md](../docs/backend-frontend.md).

## Установка

Требуется Python >= 3.11.

```bash
cd routing-service
python -m venv .venv && .venv/Scripts/activate   # Windows
pip install -e ".[dev]"   # пакет + pytest + mypy + fastapi/httpx (для тестов)
pip install -e ".[api]"   # + uvicorn для запуска сервера
```

## Запуск

Быстрые тесты (полная матрица случайных сценариев помечена `slow` и по
умолчанию не прогоняется):

```bash
python -m pytest -q
```

Полный набор случайных сценариев (seeds 1-5 × 3 размера × 3 ширины окон):

```bash
python -m pytest -m slow
```

Проверка типов:

```bash
python -m mypy app
```

Демо — маленький сценарий (2 представителя, 6 заявок), оба алгоритма,
маршруты с временами и метрики в консоль:

```bash
python scripts/demo.py
```

В консоли Windows кириллицу может портить кодовая страница — запускайте
с `PYTHONIOENCODING=utf-8`.

Статистика сложности полных случайных сценариев (только greedy; по ширинам
окон — доля сценариев с неназначенными заявками и нарушениями окон):

```bash
python scripts/scenario_stats.py
```

## Запуск сервера и Docker

Сервер (`POST /generate-scenario`, `GET /health`), локально — из
`routing-service` с активированным venv:

```bash
uvicorn app.api.main:app --host 0.0.0.0 --port 8000
```

Образ: `python:3.12-slim`, пакет ставится с extras `api` и `db` (callback
на Java и тесты с PostgreSQL входят в образ), сервер работает от
непривилегированного пользователя:

```bash
docker build -t routing-service .
docker run --rm -p 8000:8000 routing-service
```

Проверка запущенного сервера:

```bash
curl http://localhost:8000/health

curl -X POST http://localhost:8000/generate-scenario \
  -H "Content-Type: application/json" \
  -d '{"date": "2026-11-09", "seed": 1,
       "config": {"n_orders": 20, "n_couriers": 5,
                  "window_width": "medium", "n_offices": 1,
                  "speed_kmh": 30.0}}'
```

Ответы на неверные данные — `{"error": {"code", "message", "details"}}`
(400 `VALIDATION_ERROR`, 404 `NOT_FOUND`, 500 `INTERNAL_ERROR`).

## Запуск с БД и Java

`POST /assign` читает сценарий из БД, пишет план и зовёт Java
(`POST /plans/ready`). Переменные окружения:

| Переменная | По умолчанию | Назначение |
| --- | --- | --- |
| `ROUTEROAD_DB_HOST` | `postgres` | хост PostgreSQL |
| `ROUTEROAD_DB_PORT` | `5432` | порт |
| `ROUTEROAD_DB_NAME` | `routeroad` | база |
| `ROUTEROAD_DB_USER` | — | обязательна, без неё `/assign` отвечает 503 |
| `ROUTEROAD_DB_PASSWORD` | — | обязательна |
| `ROUTEROAD_ORTOOLS_TIME_LIMIT_S` | `8` | лимит OR-Tools на расчёт, секунды |
| `ROUTEROAD_JAVA_URL` | `http://backend:8080` | база адреса callback (`/plans/ready` добирается сама) |
| `ROUTEROAD_PLANNING_CALLBACK_TOKEN` | — | Bearer-секрет callback, не короче 32 символов |
| `ROUTEROAD_CALLBACK_MODE` | `after_response` | `after_response` — уведомить Java фоновой задачей после ответа `/assign`; `before_response` — до ответа, но после commit |
| `ROUTEROAD_DB_POOL_TIMEOUT_S` | `5` | сколько секунд ждать соединение из пула: недоступная БД даёт `503` через это время, а не через дефолтные 30 |
| `ROUTEROAD_LOG_LEVEL` | `INFO` | уровень логов `app.*` (`DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL`); формат — время, уровень, логгер, вывод в stderr |

Логи настраиваются при импорте приложения (`app/logging_setup.py`): записи
`app.*` пишутся в stderr (рядом со строками uvicorn), уровень `app.*` берётся из
`ROUTEROAD_LOG_LEVEL`. При успешном callback — строка `INFO` с `plan_version` и
числом попыток, при `/assign` — `INFO` с `request_id`, алгоритмом, числом
заказов и временем решения. Секреты в лог не пишутся: при старте показывается
только длина Bearer-секрета. Фильтр `UpgradeNoiseFilter` глушит предупреждения
uvicorn «Unsupported upgrade request.» (Java шлёт на Python `Upgrade: h2c`) —
`--ws none` на них не влияет, поэтому в `CMD` образа его нет.

Миграции применяет Java (Flyway в `backend/`), сам расчётчик миграций не
ведёт. Порядок старта:

1. PostgreSQL (в корневом `compose.yaml` — сервис `postgres`);
2. `backend` — поднимает схему и наполняет сценарий;
3. `routing-service` — `uvicorn app.api.main:app` или образ
   `routeroad-routing` (нужны `ROUTEROAD_DB_*`,
   `ROUTEROAD_JAVA_URL`, `ROUTEROAD_PLANNING_CALLBACK_TOKEN`).

В корневом `compose.yaml` сервису `routing` проброшены не все переменные:
`ROUTEROAD_LOG_LEVEL` и `ROUTEROAD_DB_POOL_TIMEOUT_S` там нет, поэтому в
контейнере действуют значения по умолчанию (`INFO`, `5`). Сквозной прогон всей
связки — `docs/e2e-check.md`.

Сервер стартует и без БД, и без секрета: пул подключается лениво,
`GET /health` и `POST /generate-scenario` работают всегда, а `/assign`
отвечает `503 UNAVAILABLE` (в логе — чего не хватает). Callback — только
уведомление: его неудача (Java недоступна, 4xx) не меняет ответ `/assign`
и не откатывает план, повторная доставка того же `plan_version` безопасна —
Java применяет план идемпотентно по `completed_token`.

```bash
docker build -t routeroad-routing .
docker run --rm -p 8000:8000 \
  -e ROUTEROAD_DB_HOST=postgres -e ROUTEROAD_DB_USER=routeroad \
  -e ROUTEROAD_DB_PASSWORD=secret -e ROUTEROAD_JAVA_URL=http://backend:8080 \
  -e ROUTEROAD_PLANNING_CALLBACK_TOKEN="$ROUTEROAD_CALLBACK_SECRET" \
  routeroad-routing
```

## Структура

```
app/core/
    model.py           — модели Problem/Solution (Pydantic, по контракту)
    time_matrix.py     — времена и расстояния (единственный источник)
    validator.py       — self-валидация решения (11 кодов нарушений)
    common.py          — общее для солверов: остановки, отсечение, тексты
    greedy.py          — солвер дешёвой вставки
    ortools_solver.py  — солвер VRPTW (OR-Tools)
    solver.py          — протокол солвера
app/generator/
    scenario.py        — генератор задачи (Problem): Новосибирск, один seed — один результат
    dto.py             — DTO генератора по контракту и генерация сценария
app/db/
    connection.py      — пул psycopg3 из ROUTEROAD_DB_*
    reading.py         — снимок задачи из БД и сохранённый план (идемпотентность)
    plan_check.py      — проверка решения правилами Java до записи
    writing.py         — транзакция записи плана (advisory lock, guards)
app/logging_setup.py   — логи app.* (ROUTEROAD_LOG_LEVEL) и фильтр upgrade-шума
app/callback.py        — POST /plans/ready на Java (повторы, режимы)
app/api/
    main.py            — FastAPI: /generate-scenario, /health, формат ошибок
    assign.py          — POST /assign: расчёт, запись, callback
docs/
    contract-python.md — контракт ядра (модель, правила, reason codes)
    contract-api.md    — снимок контракта API для разработки ядра
    assign-request.md  — AssignRequest/AssignResponse между Java и расчётчиком
    e2e-check.md       — сквозная проверка Java + PostgreSQL + Python для команды
scripts/
    demo.py            — демо обоих алгоритмов в консоли
    scenario_stats.py  — статистика сложности случайных сценариев
tests/
    factories.py        — фабрики модели
    random_problems.py  — тонкая обёртка над app.generator.scenario
    test_model.py, test_time_matrix.py, test_validator.py,
    test_metrics.py     — модель, матрица, валидатор, метрики
    test_greedy.py, test_ortools.py, test_random.py,
    test_edge_cases.py  — солверы: сценарии, инварианты, границы
    test_generator.py, test_dto.py,
    test_api.py         — генератор, DTO и HTTP API
    db_pg.py            — Docker-PostgreSQL и фикстуры для `-m db`
    test_db_reading.py, test_db_writing.py,
    test_plan_check.py  — слой БД (маркер db)
    test_db_connection.py — настройки БД и таймаут пула (ROUTEROAD_DB_*)
    test_logging_setup.py — уровень логов app.* и фильтр upgrade-шума
    test_api_assign.py, test_db_api_assign.py,
    test_callback.py    — /assign и callback (MockTransport)
Dockerfile              — образ API-сервиса (python:3.12-slim, не от root)
```

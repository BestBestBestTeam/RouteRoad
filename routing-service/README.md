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
[docs/entity.md](../docs/entity.md), актуальный HTTP-контракт браузера и Java —
в [docs/frontend-api.md](../docs/frontend-api.md).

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

## Бенчмарк

Быстрый дымовой прогон (12 прогонов, минуты):

```bash
python -m benchmarks.run --quick
```

Полная сетка: размеры 10x3…100x10, ширины tight/medium/loose, наборы seed
tuning (1-10) и eval (101-130), лимит OR-Tools 5 с и 3 повтора — это часы
работы, поэтому параллельность `--jobs` (каждый процесс заново импортирует
OR-Tools, часть времени — на прогрев):

```bash
python -m benchmarks.run --jobs 8
```

Готовые строки дописываются в `benchmarks/results/runs.csv` по мере прогона;
после обрыва запуск продолжается с того же места:

```bash
python -m benchmarks.run --jobs 8 --resume
```

Пересобрать сводку из готового CSV без прогонов:

```bash
python -m benchmarks.run --summary-only
```

Результаты: `runs.csv` (строка на прогон) и `summary.md` (средние по группам,
победы по сценариям, честное сравнение расстояния, худшие сценарии). Папка
`results` в git не попадает. При изменении формата сводки старый `runs.csv`
не подходит — скрипт скажет «пересчитай прогон».

## Запуск сервера и Docker

Сервер (`POST /generate-scenario`, `GET /health`), локально — из
`routing-service` с активированным venv:

```bash
uvicorn app.api.main:app --host 0.0.0.0 --port 8000
```

Образ: `python:3.12-slim`, пакет ставится с extras `api`, сервер работает
от непривилегированного пользователя:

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
app/api/
    main.py            — FastAPI: /generate-scenario, /health, формат ошибок
benchmarks/
    run.py             — бенчмарк: сетка прогонов, runs.csv, summary.md
docs/
    contract-python.md — контракт ядра (модель, правила, reason codes)
    contract-api.md    — снимок контракта API для разработки ядра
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
Dockerfile              — образ API-сервиса (python:3.12-slim, не от root)
```

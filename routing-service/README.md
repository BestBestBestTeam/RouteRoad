# routing-service

Сервис назначения заявок полевым представителям RouteRoad (Python-сторона,
все данные синтетические). Ядро принимает сценарий дня — офисы, представителей
со сменами и заявки с окнами — и возвращает маршруты и назначения: кто, куда,
когда и почему заявка не назначена.

Два алгоритма на одной модели: `greedy` (дешёвая вставка заявка за заявкой)
и `ortools` (VRPTW через OR-Tools RoutingModel). Числа обоих пересчитывает
общий код (`app/core/common.py`), поэтому остановки, ETA, расстояния и
нарушения окон сходятся с валидатором. Модель, правила расчёта и коды причин описаны в
общих документах проекта в корне репозитория. Границы Java и Python — в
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

### Матрица и точки

По умолчанию время и расстояния считает haversine (прямая), а точки заявок и
офисов берутся из пула на дорогах. На OSRM матрица строится тем же
`app.osrm.matrix`, что и в `POST /assign`, — один экземпляр на сценарий, он же
уходит обоим алгоритмам, всем повторам OR-Tools и `validate_solution`:

```bash
docker compose --profile osrm up -d osrm
python -m benchmarks.run --jobs 8 --matrix osrm \
    --osrm-url http://localhost:5000
```

Один процесс держит в полёте не более одной таблицы OSRM (`OsrmClient` шлёт
блоки 500x500 последовательно), поэтому при `--matrix osrm` число процессов
обрезается до `--osrm-concurrency` (по умолчанию 4): больше одновременных
запросов к одному OSRM не будет, даже если `--jobs` больше.
`--point-source random` — прежние случайные координаты; прогоны на `roads` и
`random` не смешиваются ни в `--resume`, ни в сводке.

Режимы сравниваются между собой в одном `runs.csv` (второй запуск с
`--resume`): тогда в сводке появляется блок «Влияние матрицы» — `assigned`,
`distance_per_assigned_km`, `violated_windows` и `total_violation_s` для каждого
алгоритма на одних и тех же сценариях, `Δ = osrm − haversine`. `matrix` и
`point_source` — колонки CSV и части ключа прогона, поэтому файл до их появления
продолжить нельзя.

Диагностика одного прогона (мощность, разбор по представителям, опоздавшие
остановки) — с теми же `--matrix`, `--osrm-url` и `--point-source`:

```bash
python scripts/inspect_run.py --size 100x10 --width tight --seed 7 \
    --algo ortools --matrix osrm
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

Графики из готового `runs.csv` — только набор eval (matplotlib входит в
dev-зависимости): четыре PNG в `benchmarks/results`, линия — среднее по seed,
полоса — min–max по seed:

```bash
python -m benchmarks.plot
```

`--matrix` и `--point-source` выбирают срез прогонов (по умолчанию
`haversine` и `roads`).

Результаты: `runs.csv` (строка на прогон) и `summary.md` (средние по группам,
влияние матрицы, победы по сценариям, честное сравнение расстояния, худшие
сценарии). Папка `results` в git не попадает. При изменении формата сводки
старый `runs.csv` не подходит — скрипт скажет «пересчитай прогон».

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

В `config` есть `point_source`: `roads` (по умолчанию, точки заявок на реальных
дорогах — см. раздел «Точки заявок на дорогах») или `random` — прежние случайные
координаты.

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

## Матрицы времени и расстояний через OSRM

По умолчанию время и расстояние считаются прямой формулой (haversine).
`ROUTEROAD_MATRIX=osrm` переключает расчётчик на реальные дороги — сервер OSRM
с графом по Новосибирску. Сервер поднимается отдельным профилем compose, граф
готовит скрипт; в репозитории лежат только скрипты и настройки compose, данные
и образы скачиваются при первой подготовке.

### Что скачивается и сколько места нужно

| Что | Откуда | Размер |
| --- | --- | --- |
| выгрузка OSM «Сибирский федеральный округ» | `download.geofabrik.de/.../siberian-fed-district-latest.osm.pbf` | 565,1 МиБ |
| образ OSRM (закреплён дайджестом, это v5.26.0) | `osrm/osrm-backend@sha256:af5d4a83…` | 151 МБ образа, 38,3 МиБ скачиваемого |
| локальный образ `osmium-tool` (строит сам скрипт) | `debian:bookworm-20261123-slim` + apt-пакет `osmium-tool` | 26,9 МиБ скачиваемого, 120 МБ образа |
| `osrm-data/novosibirsk.osm.pbf` — вырезанная рамка | osmium | 11,4 МиБ |
| `osrm-data/novosibirsk.osrm*` — граф (27 файлов) | osrm-extract / partition / customize | 53,7 МиБ |

Всё это попадает в `osrm-data/` в корне репозитория (в `.gitignore`, у нас
630,1 МиБ). Из них 565,1 МиБ — исходная выгрузка: после сборки графа её можно
удалить, но тогда следующая пересборка рамки (`--force`) скачает её заново.
Закладывайте на диск ≈1 ГиБ.

### Подготовка

Нужен только Docker (на компьютер ничего не ставится — osmium и osrm-*
работают контейнерами) и доступ в сеть при первой подготовке.

```bash
# Windows PowerShell
powershell -ExecutionPolicy Bypass -File routing-service\scripts\osrm_prepare.ps1
# Linux, macOS, Git Bash
routing-service/scripts/osrm_prepare.sh
```

Скрипт идемпотентен: каждый этап пропускается, если его файл уже есть
(повторный запуск — 0 с, скачивание не повторяется). Флаги: `--force` /
`-Force` — пересобрать рамку и граф, `--refresh` / `-Refresh` — перескачать
выгрузку, `--yes` / `-Yes` — не спрашивать перед скачиванием (без этих флагов
скрипт сначала печатает размер файла и ждёт ответа). Переменные `OSRM_BBOX`,
`OSRM_DATA_DIR`, `OSRM_PBF_URL`, `OSRM_IMAGE`, `OSMIUM_IMAGE`,
`OSMIUM_BASE_IMAGE` меняют рамку, каталог, источник и образы.

Рамка вырезки — `82.62,54.87,83.22,55.19`: генератор даёт точки в радиусе 12 км
от 55.030, 82.920 (`app/generator/scenario.py`), здесь 17 км — радиус плюс
запас 5 км — он покрывает и привязку OSRM к дорогам у края рамки. Готовой
городской выгрузки Новосибирска нет ни у BBBike, ни у Geofabrik, поэтому
берётся Сибирский ФО и вырезается рамка (`osmium extract
--strategy=complete_ways`, чтобы way не рвался на границе).

Замеренное время подготовки (Docker Desktop, рамка 17 км): выкачка 565,1 МиБ —
≈8 мин (оценка по метке времени файла); `osmium extract` — 43,8 с; `osrm-extract`
+ `osrm-partition` + `osrm-customize` — 16,1 с всего. Пик RAM у контейнеров:
`osrm-extract` 234 МиБ, `osrm-partition` 89 МиБ, `osrm-customize` 49 МиБ.
Повторный запуск скрипта на уже готовых данных — 0 с.

### Запуск и проверка

```bash
docker compose --profile osrm up -d --wait osrm   # 127.0.0.1:${OSRM_PORT:-5000}
docker compose ps                                 # osrm должен быть healthy
curl -s "http://127.0.0.1:5000/table/v1/driving/82.920,55.030;82.979,55.033?annotations=duration,distance"
```

`/table` отвечает `{"code":"Ok", ...}` с матрицами `durations` (секунды) и
`distances` (метры); в `sources`/`destinations` лежат координаты и расстояния
привязки точек к дорогам (на проверке: 8–190 м). Эндпоинт `/status` в
osrm-backend v5.26.0 не работает (400 `InvalidUrl`), поэтому healthcheck в
`compose.yaml` дёргает `/table` на двух точках — заодно проверяется, что граф
загружен. В образе OSRM нет ни `wget`, ни `curl`, ни `nc` (база Debian 9), так
что healthcheck сделан на `bash` и `/dev/tcp`.

Без `--profile osrm` сервис не стартует и ничего не занимает; `docker compose
down` останавливает его наравне с остальными, тома osrm не трогает (данные —
обычная папка `osrm-data/`).

### Версии

Граф OSRM читает только та версия, которая его собрала, поэтому образ
закреплён дайджестом и в `compose.yaml`, и в скриптах:
`osrm/osrm-backend@sha256:af5d4a83fb90086a43b1ae2ca22872e6768766ad5fcbb07a29ff90ec644ee409`
— это v5.26.0 (версионного тега `v5.26.0` на Docker Hub нет, новейший
версионный тег там v5.25.0, а `latest` сейчас указывает на v5.26.0). Образ
`osmium-tool` строится из закреплённого `debian:bookworm-20261123-slim`
(дайджест `sha256:e67eeead736f…`).

### Переменные расчётчика

| Переменная | По умолчанию | Назначение |
| --- | --- | --- |
| `ROUTEROAD_MATRIX` | `haversine` | `haversine` — прямая формула, `osrm` — реальные дороги |
| `ROUTEROAD_OSRM_URL` | `http://osrm:5000` | адрес OSRM; внутри compose так и есть, локально и в `pytest -m osrm` — `http://localhost:5000` |
| `ROUTEROAD_OSRM_TIMEOUT_S` | `10` | таймаут запроса `/table` или `/route`, секунды |
| `OSRM_PORT` | `5000` | порт OSRM на хосте (слушает только `127.0.0.1`) |

Запуск всей системы с дорогами (профиль `osrm` плюс та же переменная в `.env`
или в окружении команды):

```bash
ROUTEROAD_MATRIX=osrm docker compose --profile osrm up -d --build
# PowerShell: $env:ROUTEROAD_MATRIX='osrm'; docker compose --profile osrm up -d --build
```

### Как расчётчик считает по дорогам

`app/osrm/client.py` (HTTP) и `app/osrm/matrix.py` (матрица `TravelTimeMatrix`).
Один `/table` на задачу: таблица строится по всем точкам снимка (офисы и заявки)
до расчёта, дальше из неё только читают — солвер, `validate_solution` и
`check_plan` видят одни и те же числа и в OSRM повторно не ходят. Точек больше
500 (лимит `--max-table-size`) — таблица собирается блоками 250×250.

После проверки решения `app/osrm/geometry.py` запрашивает у того же OSRM
`/route/v1/driving` с `geometries=geojson&overview=full&continue_straight=false`.
Остановки идут в порядке решения, включая заезды в офис. Для маршрута от двух
до 100 остановок нужен один запрос, более длинные разбиваются на части
с общей граничной остановкой. ETA и метрики остаются из матрицы.
Геометрия записывается вместе с планом по [контракту БД](../docs/backend-python.md#route--маршрут-представителя-на-день).
Перед запуском новой версии расчётчика примените миграцию V6 при старте Java.
Чтения карты и расписания не вызывают OSRM. Если линия не получена или повреждена,
`/assign` возвращает `503 UNAVAILABLE` до записи плана.

Правила, о которых стоит помнить при чтении логов и метрик:

* время округляется вверх до целых секунд, расстояние — до целых метров;
* матрица **асимметрична**: туда и обратно разные числа, симметрию никто не
  предполагает;
* нулевое время между разными точками (обе привязались к одному узлу дороги) —
  нормально, не ошибка;
* пары без пути (`null` в ответе OSRM) дают 21600 с и 500000 м плюс `WARNING`
  в лог: расчёт работает дальше и считает такую поездку заведомо плохой;
* OSRM недоступен или ответил ошибкой — `POST /assign` отвечает
  `503 UNAVAILABLE`, и **прямой формулой отказ не подменяется**;
* `ROUTEROAD_MATRIX` с неизвестным значением — предупреждение в лог и работа по
  умолчанию (`haversine`).

При `ROUTEROAD_MATRIX=osrm` в логе `/assign` появляется одна строка INFO про
матрицу: число точек, время запроса, худшая привязка к дорогам, число привязок
дальше 300 м и число пар без пути:

```
матрица osrm: точек=21 привязка_макс=293.9м >100м=1 >300м=0 запрос=0.11 с пар_без_пути=0
```

### Тесты с настоящим OSRM

```bash
docker compose --profile osrm up -d --wait osrm
ROUTEROAD_OSRM_URL=http://localhost:5000 python -m pytest -m osrm
```

Без контейнера эти тесты пропускаются; обычный `pytest -q` их не запускает
(маркер `osrm`). Остальные тесты ходят в `httpx.MockTransport`.

## Точки заявок на дорогах (point_source)

Генератор берёт точки заявок и офисов одним из двух способов — параметр
`point_source` в `generate_problem` и поле `config` запроса
`/generate-scenario`:

- `roads` (по умолчанию) — точки из пула `app/generator/data/road_points.json`:
  координаты стоят на реальной дорожной сети (привязаны к дороге через OSRM
  `/nearest`), адрес заявки — настоящая новосибирская улица из пула плюс номер
  дома 1-120. Смысл: OSRM привязывает точку к ближайшей дороге, и заявка
  «в 900 м от дороги» уезжает в расчёте на чужую улицу — расстояния и окна
  получаются выдуманными. По дорогам таких точек нет вовсе;
- `random` — прежнее поведение: нормальное распределение вокруг центра и улицы
  из короткого списка `STREETS`. Старые прогоны воспроизводятся полностью,
  снимок сценария 20x4 seed 1 лежит в
  `tests/data/scenario_20x4_seed1_random.json`.

Адрес офиса в DTO генератор по-прежнему берёт из `STREETS` (в модели офиса
улицы нет) — у офиса на дорожной точке название улицы может не совпадать с
координатами.

### Пересобрать пул

Пул — данные в репозитории: генератор в OSRM не ходит, файл читается один раз
на процесс. Пересобирается вручную и редко, нужен поднятый OSRM:

```bash
docker compose --profile osrm up -d osrm
python scripts/build_road_points.py        # 20 000 кандидатов, ~2,5 мин
```

Отбор: 20 000 кандидатов — то же нормальное распределение вокруг центра
(55,030/82,920) с теми же параметрами, что у заявок, и тем же отсеком за 12 км;
seed построения `BUILD_SEED` зафиксирован в скрипте. Остаются точки с привязкой
к дороге не дальше 30 м, с непустым названием улицы, в координатах привязки
(то есть на дороге), без дублей (округление до 5 знаков) и только из основной
связной сети: `/table` с опорной точкой (привязанный центр) должен давать время
в обе стороны, не null. Если файл не влезает в 1 МиБ, берётся равномерная
выборка с шагом k.

Заголовок файла хранит дату, seed построения, образ OSRM из compose, рамку и
счётчики отбора — по ним видно, чем собрано. Текущий пул: 3265 точек, 997
улиц, 250 КиБ, 695 точек не дальше 3 км от центра (из них берутся офисы).
`/nearest` под нагрузкой периодически отбивает соединение; скрипт повторяет
такой запрос трижды, но несколько кандидатов (в текущей сборке 85 из 20 000)
теряются, поэтому повторная сборка даёт пул, отличающийся на доли процента.

### Проверить, что точки действительно на дорогах

```bash
python scripts/osrm_coverage_check.py                        # roads
python scripts/osrm_coverage_check.py --point-source random   # старые прогоны
```

Числа прогона (30 seed, 60 заявок x 8 курьеров, 1830 точек, 109 800
упорядоченных пар):

| показатель | roads | random |
|---|---|---|
| пар без пути | 0 | 0 |
| медиана дорога/прямая | 1,394 | 1,478 |
| 90-й / 99-й перцентиль | 1,913 / 3,405 | 2,202 / 4,708 |
| максимум дорога/прямая | 91,4 | 131,7 |
| привязка дальше 100 м | 0,000 % | 27,49 % |
| привязка дальше 300 м | 0,000 % | 12,84 % |
| максимальная привязка | 0,1 м | 1556,1 м |
| скорость, медиана / p90, км/ч | 31,7 / 39,5 | 27,9 / 36,4 |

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
    data/road_points.json — пул точек на дорогах для point_source=roads
app/db/
    connection.py      — пул psycopg3 из ROUTEROAD_DB_*
    reading.py         — снимок задачи из БД и сохранённый план (идемпотентность)
    plan_check.py      — проверка решения правилами Java до записи
    writing.py         — транзакция записи плана (advisory lock, guards)
app/osrm/
    client.py          — HTTP /table и /route, блоки, повторы, OsrmUnavailable
    geometry.py        — геометрия маршрутов проверенного решения
    matrix.py          — OsrmMatrix (TravelTimeMatrix): округление, null-пары, привязки
app/logging_setup.py   — логи app.* (ROUTEROAD_LOG_LEVEL) и фильтр upgrade-шума
app/callback.py        — POST /plans/ready на Java (повторы, режимы)
app/api/
    main.py            — FastAPI: /generate-scenario, /health, формат ошибок
    assign.py          — POST /assign: расчёт, запись, callback
benchmarks/
    run.py             — бенчмарк: сетка прогонов, runs.csv, summary.md
docs/
    e2e-check.md       — сквозная проверка Java + PostgreSQL + Python для команды
Контракты (модель, таблицы, правила расчёта, коды причин, HTTP-ручки) лежат в
корневом [`../docs/`](../docs): backend-python.md, backend-frontend.md,
status-sync.md, decisions.md.
scripts/
    demo.py            — демо обоих алгоритмов в консоли
    scenario_stats.py  — статистика сложности случайных сценариев
    osrm_prepare.sh    — подготовка графа OSRM (bash; Linux/macOS/Git Bash)
    osrm_prepare.ps1   — то же для Windows PowerShell
    build_road_points.py — сборка пула точек на дорогах (нужен OSRM, один раз)
    osrm_coverage_check.py — покрытие вырезки OSRM точками генератора (отчёт числами)
    inspect_run.py     — диагностика одного прогона бенчмарка (матрица и точки
                         — те же флаги, что в benchmarks/run.py)
tests/
    factories.py        — фабрики модели
    random_problems.py  — тонкая обёртка над app.generator.scenario
    test_model.py, test_time_matrix.py, test_validator.py,
    test_metrics.py     — модель, матрица, валидатор, метрики
    test_greedy.py, test_ortools.py, test_random.py,
    test_edge_cases.py  — солверы: сценарии, инварианты, границы
    test_generator.py, test_dto.py,
    test_generator_roads.py — пул точек и режимы point_source
    test_api.py         — генератор, DTO и HTTP API
    data/scenario_20x4_seed1_random.json — снимок старого прогона (random)
    db_pg.py            — Docker-PostgreSQL и фикстуры для `-m db`
    test_db_reading.py, test_db_writing.py,
    test_plan_check.py  — слой БД (маркер db)
    test_db_connection.py — настройки БД и таймаут пула (ROUTEROAD_DB_*)
    test_logging_setup.py — уровень логов app.* и фильтр upgrade-шума
    test_api_assign.py, test_db_api_assign.py,
    test_callback.py    — /assign и callback (MockTransport)
    test_osrm_client.py, test_osrm_matrix.py,
    test_osrm_solvers.py — OSRM: запрос и блоки, матрица, солверы (MockTransport)
    test_osrm_container.py — солверы на настоящем контейнере (маркер osrm)
    test_benchmark.py     — мини-прогон бенчмарка, колонки matrix/point_source
                            (прогон на osrm пропускается без живого OSRM)
Dockerfile              — образ API-сервиса (python:3.12-slim, не от root)
```

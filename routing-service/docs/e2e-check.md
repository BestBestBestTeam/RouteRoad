# Сквозная проверка: Java + PostgreSQL + Python (/assign)

Инструкция для команды: один полный прогон планирования через браузерный API
Java, с проверкой БД и логов Python-расчётчика. Никакого кода писать не нужно —
всё делается командами ниже. Команды даны для bash (Git Bash на Windows тоже);
в портах подставьте свои значения из `.env`.

Проверено 2026-12-12 на ветке `PY-43-assign-endpoint`: greedy и ortools,
идемпотентность, reset, 40 заказов при 1 курьере, отказ секретов callback.

## 0. Что именно проверяется

```
вход диспетчера → загрузка дня (seed) → POST /api/planning-jobs (greedy)
→ план в БД (planning_run/route/route_stop/assignment) → callback Java
/plans/ready → повтор запроса (идемпотентность) → reset → ortools
```

## 1. `.env` в корне репозитория

`.env` должен быть в `.gitignore` (сейчас да, строка 9) — не коммитить и не
вставлять его содержимое в отчёты, MR и чаты. Если секрет всё же засветился —
замените его и пересоздайте контейнеры.

compose.yaml требует часть переменных (`?` в синтаксисе), без них команда
`docker compose` немедленно падает с внятным сообщением.

### Обязательные

| Переменная | Зачем |
| --- | --- |
| `DB_USERNAME` | Пользователь PostgreSQL; compose подставляет его же в `POSTGRES_USER`, в Java (`DB_USERNAME`) и в Python (`ROUTEROAD_DB_USER`). |
| `DB_PASSWORD` | Пароль PostgreSQL; тот же для всех трёх сервисов. |
| `ROUTEROAD_PLANNING_CALLBACK_TOKEN` | Bearer-секрет callback `/plans/ready`. **Не короче 32 символов** и **один и тот же для Java и Python**: compose берёт одну переменную для обоих сервисов, поэтому заводить две разные (с опечаткой) нельзя. Python при секрете короче 32 символов вообще отключает callback, а `/assign` отвечает 503. |

### Обязательные по факту (без них проверка не проходит)

| Переменная | Зачем |
| --- | --- |
| `ROUTEROAD_PLANNING_ENABLED` | `true`. По умолчанию `false` — Java не вызывает расчётчик, `/api/planning-jobs` не работает. |
| `ROUTEROAD_DEMO_ENABLED` | `true`. По умолчанию `false` — `/api/demo/*` отключены. |
| `ROUTEROAD_BOOTSTRAP_SCENARIO_ENABLED` | `true`. **Начальный сценарий обязателен**: все команды Java требуют, что текущий сценарий уже существует, а `POST /api/demo/scenarios` сама его не создаёт. Без bootstrap первый же `/api/workday` даёт `409 SCENARIO_NOT_INITIALIZED`. |
| `ROUTEROAD_BOOTSTRAP_SCENARIO_SERVICE_DATE` | Дата `ГГГГ-ММ-ДД` стартового сценария. Дальнейшие запросы должны использовать **ту же дату**. |
| `ROUTEROAD_BOOTSTRAP_SCENARIO_MODEL_ANCHOR_AT` | Момент старта модельного дня, `ГГГГ-ММ-ДДТЧЧ:ММ:СС+07:00` (зона сценария — `Asia/Novosibirsk`). Дата этой метки должна совпадать с `ROUTEROAD_BOOTSTRAP_SCENARIO_SERVICE_DATE`. |
| `ROUTEROAD_BOOTSTRAP_DISPATCHER_ENABLED` | `true` — создать учётку диспетчера для входа. |
| `ROUTEROAD_BOOTSTRAP_DISPATCHER_LOGIN` / `_PASSWORD` / `_NAME` | Логин, пароль и имя диспетчера. В `_NAME` пробелы — берите значение в кавычки, иначе файл перестанет читаться shell-скриптами. |

### Полезные

| Переменная | Зачем |
| --- | --- |
| `ROUTEROAD_DEMO_GENERATOR_CONFIG` | JSON с параметрами генерации дня: `{"n_orders":20,"n_couriers":4,"window_width":"medium","n_offices":1}`. **Параметры дня берутся отсюда, а не из тела** `POST /api/demo/scenarios` (в теле только `date` и `seed`). Начните с малого дня: 20 заказов / 4 курьера. |
| `ROUTEROAD_DEMO_WORKDAY_START` | Начало рабочего дня, например `09:00`. |
| `ROUTEROAD_DEMO_SPEED` | Скорость модельного времени; `0` — время стоит (для проверки удобно). |
| `ROUTEROAD_ORTOOLS_TIME_LIMIT_S` | Лимит CP-SAT на план, секунд. Для 20 заказов хватает `8`; без него ortools может считать дольше, чем ждёт Java (`ROUTEROAD_PLANNING_READ_TIMEOUT`, по умолчанию 60 s). |
| `ROUTEROAD_CALLBACK_MODE` | `after_response` (по умолчанию) или `before_response`. Для проверки оставьте `after_response`. |
| `ROUTEROAD_MATRIX` | `haversine` (по умолчанию) — время и расстояние прямой формулой; `osrm` — по реальным дорогам (нужен профиль `osrm`, см. п. 2а). |
| `ROUTEROAD_OSRM_URL` | Адрес OSRM для расчётчика. По умолчанию `http://osrm:5000` — так и надо внутри compose. |
| `OSRM_PORT` | Порт OSRM на хосте (по умолчанию `5000`, слушает только `127.0.0.1`). |
| `ROUTEROAD_DEMO_REPRESENTATIVE_PASSWORD` | Пароль представляемых курьеров — нужен, только если входите от имени курьера. |
| `BACKEND_PORT` / `ROUTING_PORT` / `DB_PORT` / `FRONTEND_PORT` | Порты на хосте (все, кроме фронтенда, слушают `127.0.0.1`). Если `8081`/`8000`/`5432` заняты — поставьте свободные, например `18081` / `18000` / `15432`, и подставьте их в команды ниже. |

### Переменные Python в блоке `routing`

`ROUTEROAD_LOG_LEVEL` (по умолчанию `INFO`), `ROUTEROAD_DB_POOL_TIMEOUT_S`
(по умолчанию `5` — через столько недоступная БД даёт `503`),
`ROUTEROAD_MATRIX` и `ROUTEROAD_OSRM_URL` уже проброшены из окружения в
`services.routing.environment` в `compose.yaml`, то есть работают и в
контейнере. `ROUTEROAD_OSRM_TIMEOUT_S` (таймаут запроса к OSRM, по умолчанию
`10` с) в блоке `routing` нет: внутри контейнера действует значение по
умолчанию, а локально (без Docker) переменная работает.

## 2. Порядок запуска

```bash
docker compose config -q          # проверка .env без вывода значений
docker compose up -d --build postgres backend routing
docker compose ps                 # ждём healthy у всех трёх
```

Порядок фиксирован compose: `postgres` → `backend` (поднимает Flyway-миграции)
→ `routing`. `routing` переживает отсутствие БД и секрета: `/health` и
`/generate-scenario` работают всегда, `/assign` отвечает `503`.

Быстрая проверка расчётчика напрямую:

```bash
curl -s "http://127.0.0.1:${ROUTING_PORT:-8000}/health"   # {"status":"ok"}
```

## 2а. Время, расстояние и линии по реальным дорогам (OSRM)

Проверка проходит и без OSRM — по умолчанию `ROUTEROAD_MATRIX=haversine`. Если
хочется посмотреть план на настоящих улицах, нужно один раз подготовить граф и
поднимать систему профилем `osrm`. Данные и образы скачиваются при подготовке
(565 МиБ выгрузка OSM, всего в `osrm-data/` ≈630 МиБ, папка в `.gitignore`);
подробности — README, раздел «OSRM».

```bash
# 1. граф Новосибирска (идемпотентно: повторный запуск — 0 с)
routing-service/scripts/osrm_prepare.sh                 # Windows: osrm_prepare.ps1
# 2. вся система вместе с OSRM
ROUTEROAD_MATRIX=osrm docker compose --profile osrm up -d --build --wait
docker compose --profile osrm ps                        # osrm должен быть healthy
```

Проверить сам OSRM (эндпоинта `/status` в osrm-backend v5.26 нет — healthcheck
тоже дёргает `/table`):

```bash
curl -s "http://127.0.0.1:${OSRM_PORT:-5000}/table/v1/driving/82.920,55.030;82.979,55.033?annotations=duration,distance"
# → {"code":"Ok","durations":[[0,492.6],[412.2,0]],"distances":[...]}
```

Что меняется в проверке:

* в логах `routing` перед строкой `/assign:` появляется строка INFO про матрицу:
  `матрица osrm: точек=… привязка_макс=…м >100м=… >300м=… запрос=… с
  пар_без_пути=…`;
* `total_distance_m` в метриках плана больше, чем при `haversine` (объезд по
  дорогам вместо прямой), а с ним меняются `violated_windows` и число
  неназначенных заявок;
* остановленный OSRM (`docker compose --profile osrm stop osrm`) — `POST
  /assign` отвечает `503 UNAVAILABLE` с текстом про сервер дорог: прямой
  формулой отказ не подменяется; то же, если `ROUTEROAD_MATRIX=osrm`, а профиль
  не поднят;
* после активации сравните `routes[]` из `GET /api/workday/map` и `route` из
  `GET /api/couriers/{id}/schedule`. Для одного маршрута должны совпасть
  `id`, `stops`, `geometry_kind=road` и все координаты `geometry`, включая
  изгибы дорог. Остановка OSRM после активации не мешает чтению плана;
* для сравнения с `haversine` используйте отдельный учебный день с теми же
  параметрами и seed. Переключение переменной не меняет уже активированный план.

## 3. Вход: cookie и CSRF

Java: сессионные cookie + `X-CSRF-Token` (`HttpSessionCsrfTokenRepository`), а
`/api/auth/login` дополнительно требует заголовок `Origin` — без него `403`.

```bash
BASE=http://127.0.0.1:${BACKEND_PORT:-8081}
CJ=cookies.txt; rm -f $CJ

# 1) анонимный /api/me: 401, но в заголовке ответа лежит CSRF-токен
CSRF=$(curl -s -D - -o /dev/null -c $CJ "$BASE/api/me" | tr -d '\r' \
       | awk -F': ' '/^X-CSRF-Token:/{print $2}')
echo "csrf длина=${#CSRF}"                  # токен не печатаем

# 2) вход: Origin + CSRF + cookie
read -rs -p "пароль диспетчера: " PASS; echo     # чтобы не светился в истории
curl -s -o /dev/null -w "%{http_code}\n" -b $CJ -c $CJ \
  -X POST "$BASE/api/auth/login" \
  -H "Content-Type: application/json" -H "Origin: $BASE" \
  -H "X-CSRF-Token: $CSRF" \
  -d "{\"login\":\"$ROUTEROAD_BOOTSTRAP_DISPATCHER_LOGIN\",\"password\":\"$PASS\"}"
# ждём 200
```

Логин берётся из `ROUTEROAD_BOOTSTRAP_DISPATCHER_LOGIN`; `.env` в окружение
shell сам не попадает — загрузите его один раз: `set -a; . ./.env; set +a`
(поэтому значения с пробелами в `.env` должны быть в кавычках).

После входа `/api/me` отдаёт `200` с профилем и `csrf_token` — им и можно
обновлять `CSRF`.

Проверка: `curl -s -b $CJ "$BASE/api/me"` → `200`; без `-b $CJ` → `401`.

## 4. Какой сейчас сценарий и куда писать запросы

```bash
curl -s -b $CJ "$BASE/api/workday?date=$ROUTEROAD_BOOTSTRAP_SCENARIO_SERVICE_DATE" \
  | python -c "import json,sys; d=json.load(sys.stdin); print(d['clock']['scenario_id'])"
```

Это `scenario_id` — его нужно класть в заголовок `X-Scenario-ID` во все
изменяющие запросы. Все команды идут через `api_command` и выполняются
асинхронно: запрос возвращает `202` с `operation_id`, результат —
`GET /api/operations/{operation_id}` (ждать до `succeeded` / `failed`).
Изменяющие запросы несут `Idempotency-Key` (свой UUID на каждую попытку).

`X-Scenario-ID` сверяется с текущим сценарием: после `reset` старый
`scenario_id` больше не подходит — читайте новый из `/api/workday`.

## 5. Загрузка дня

Параметры генерации (`n_orders` и т. д.) читаются из
`ROUTEROAD_DEMO_GENERATOR_CONFIG` — **в теле их быть не должно** (Jackson в Java
падает на неизвестных полях).

```bash
SCENARIO=<scenario_id из п. 4>
DATE=$ROUTEROAD_BOOTSTRAP_SCENARIO_SERVICE_DATE

curl -s -b $CJ -X POST "$BASE/api/demo/scenarios" \
  -H "Content-Type: application/json" -H "X-CSRF-Token: $CSRF" \
  -H "X-Scenario-ID: $SCENARIO" -H "Idempotency-Key: $(python -c 'import uuid;print(uuid.uuid4())')" \
  -d "{\"date\":\"$DATE\",\"seed\":1}"
# → 202 {"operation_id": "..."} → ждать GET /api/operations/...
```

После успеха в БД лежит заказанный день: `service_order` = `n_orders`,
`courier` = `n_couriers`. Если день не того размера — см. п. 8 (`_CONFIG` не
перечитывается на живом контейнере).

## 6. План

```bash
IDEM=$(python -c 'import uuid;print(uuid.uuid4())')
curl -s -b $CJ -X POST "$BASE/api/planning-jobs" \
  -H "Content-Type: application/json" -H "X-CSRF-Token: $CSRF" \
  -H "X-Scenario-ID: $SCENARIO" -H "Idempotency-Key: $IDEM" \
  -d "{\"date\":\"$DATE\",\"algorithm\":\"greedy\"}"   # или "ortools"
```

`202` → ждать операцию → `GET "/api/workday?date=$DATE"`: там число назначенных
заказов, маршрут курьера и `algorithm`. Метрики плана (`solve_time_ms`,
`total_distance_m`, `unassigned_count`, `violated_windows`) видны в БД
(`planning_run.metrics`) и в логе Python (строка INFO про `/assign`, п. 7).

Идемпотентность:

- повтор **с тем же** `Idempotency-Key` → `202` с **тем же** `operation_id`,
  новый расчёт не запускается;
- тот же `request_id` с **новым** ключом → `409 PLAN_ALREADY_ACTIVE`.

## 6а. Частичный перерасчёт: `/reassign` (сквозной прогон пока недоступен)

`POST /reassign` перестраивает остаток дня по одному событию. Тело — те же поля,
что у `/assign` (`request_id`, `now`, `algorithm`, `scope.date`,
`config.speed_kmh`, `config.window_mode`), плюс `event`. Заголовки
`X-Scenario-ID` и `X-Execution-Token`, формат ошибок и callback `/plans/ready` —
те же, что у `/assign`; идемпотентность — по `request_id`. Ответ: `request_id`,
`plan_version`, `changed_couriers`, `assignments_written`, `unassigned`,
`metrics`. `algorithm` принимается `greedy` или `ortools`, перерасчёт всегда
greedy: в БД уходит `GREEDY`, а в логе Python — строка «использован greedy».
Расчёт сделан для всех шести типов события — `501` эндпоинт не отвечает.

Заявки и представители в примерах — из активного плана этого дня (`route`,
`route_stop`, `assignment`); `now` должно быть позже `departure_eta` последних
посещённых остановок. Тело целиком, кроме `event`:

```bash
curl -s -X POST "http://127.0.0.1:${ROUTING_PORT:-8000}/reassign" \
  -H "Content-Type: application/json" \
  -H "X-Scenario-ID: $SCENARIO" -H "X-Execution-Token: $TOKEN" \
  -d "{\"request_id\":\"$(python -c 'import uuid;print(uuid.uuid4())')\",
       \"now\":\"${DATE}T10:15:00Z\",\"algorithm\":\"greedy\",
       \"scope\":{\"date\":\"$DATE\"},
       \"config\":{\"speed_kmh\":30,\"window_mode\":\"soft\"},
       \"event\":$EVENT}"
```

`event` по типам (`order_ids` — заявки именно `courier_id`):

```jsonc
{"type":"CLIENT_CANCELLED","courier_id":"...","order_ids":["..."]}
{"type":"ORDER_REFUSED","courier_id":"...","order_ids":["..."]}
// пустой order_ids = все его ASSIGNED/EN_ROUTE/ARRIVED
{"type":"COURIER_REFUSED","courier_id":"...","order_ids":[]}
{"type":"COURIER_DELAYED","courier_id":"...","order_ids":[],"delay_s":900}
{"type":"AUTO_REASSIGN_REQUEST","courier_id":"...","order_ids":["..."],"by_timeout":true}
{"type":"MANUAL_REASSIGN","courier_id":"...","order_ids":["<одна заявка>"],"target_courier_id":"..."}
```

Что ждать в ответе `200` (`assignments_written` — сколько заявок записано):

- `CLIENT_CANCELLED` — заявки сняты, хвост того же представителя пересобран,
  `changed_couriers` = `[courier_id]`, поставленные — `FREE_WINDOW`;
- `ORDER_REFUSED` — заявки встали другим (`REASSIGNED_AFTER_REFUSAL`), без места
  — `NO_CAPACITY` / `WINDOW_INFEASIBLE`; обратно к `courier_id` не попадут;
- `COURIER_REFUSED` — заявки раздают другим по `window_to`
  (`REASSIGNED_AFTER_REFUSAL`), не влезшие — `DEFER_NEXT_DAY` в `unassigned`;
  `courier_id` в `changed_couriers` всегда, маршрут ему пишется только из
  посещённых и начатых остановок (без них — не пишется);
- `COURIER_DELAYED` — исполнитель тот же, порядок хвоста тот же, `arrival_eta`
  сдвинуты на `delay_s`, новые нарушения окон видны в `window_violation_s`;
  хвост не влезает до `shift_end` → `422 INFEASIBLE`, ничего не записано;
- `AUTO_REASSIGN_REQUEST` — как `ORDER_REFUSED`, но код `AUTO_AFTER_TIMEOUT` при
  `by_timeout: true`; если представитель недоступен, уходят и его остальные
  неназванные заявки, а без места они получают `DEFER_NEXT_DAY`;
- `MANUAL_REASSIGN` — заявка у `target_courier_id` с кодом `MANUAL_DISPATCHER`,
  прежний исполнитель пересобран без неё; нет места в его хвосте → `422`.

Перенесённые заявки идут с `decided_by = DISPATCHER` только при
`MANUAL_REASSIGN`, в остальных случаях — `SYSTEM`.

Сквозной прогон через браузерный API невозможен: Java `/reassign` ещё не
вызывает, команды `REASSIGNMENT` в `api_command` не создаёт и
`InitialPlanValidator` принимает планы только с `run_type = ASSIGN`. Без
действующей команды `REASSIGNMENT` (статус `RUNNING`, токен и аренда живы)
Python правомерно отвечает `409 CONFLICT` с `details.stale`. Когда Java это
доделает, проверять здесь: `planning_run.run_type = 'REASSIGN'` и
`event_type`, `decided_by = 'DISPATCHER'` на переназначенных заявках
(`SYSTEM` — на отмене клиентом), неизменное начало маршрута совпадает с
прочитанным, новые маршруты только у `changed_couriers`, а чужие активные
маршруты не тронуты. Сейчас это закрыто тестами `tests/test_db_reassign.py`
(`pytest -m db`) — там роль Java играют фикстуры, которые пишут активный план и
`PLAN_ACTIVATED` событие.

## 7. Логи и таблицы

Python:

```bash
docker compose logs --since 10m routing | grep -E "/assign|доставлен|routing-service"
docker compose logs -f routing
```

Что должно быть:

- строка запуска: `routing-service: уровень логов INFO, БД postgres:5432/routeroad
  (timeout пула 5.0 с), callback http://backend:8080 (режим after_response,
  секрет 40 симв.)` — **только длина секрета**, самих секретов в логе нет;
- на каждый `/assign`: `INFO ... /assign: request_id=... algorithm=greedy
  orders=20 solve_time_ms=... plan_version=... routes=... assignments=...
  unassigned=...`;
- на успешный callback: `INFO ... callback /plans/ready: план N доставлен за 1
  попыток (HTTP 204)`;
- строк `Unsupported upgrade request.` / `No supported WebSocket library
  detected.` быть **не должно** (см. п. 9).

Java: `docker compose logs --since 10m backend | grep -Ei "warn|error|plans/ready"`.

PostgreSQL (пароль берётся из окружения контейнера, не из командной строки):

```bash
docker compose exec postgres psql -U "$DB_USERNAME" -d routeroad -c "
select scenario_id, service_date, speed from scenario_state;"

docker compose exec postgres psql -U "$DB_USERNAME" -d routeroad -c "
select count(*) as orders from service_order;
select count(*) as couriers from courier;"

docker compose exec postgres psql -U "$DB_USERNAME" -d routeroad -c "
select plan_version, run_type, algorithm, metrics
  from planning_run order by plan_version;"
```

Полезные проверки — «Запись и активация плана» в `../../docs/backend-python.md`.
Учитывайте:
`algorithm` и `run_type` в БД после миграции V4 **заглавными** (`GREEDY`),
а активный маршрут помечен `is_active`, не `status`:

```sql
-- активные маршруты и остановки
select count(*) from route where is_active;
select count(*) from route_stop;
-- назначения: строки без courier_id — заказы, которые некому отдать
select count(*) as total, count(courier_id) as by_courier from assignment;
-- дублей быть не должно (пустой результат)
select plan_version, order_id, count(*) from assignment
 group by 1, 2 having count(*) > 1;
select courier_id, plan_date, count(*) from route
 where is_active group by 1, 2 having count(*) > 1;
-- расстояния активных маршрутов сходятся с total_distance_m метрик плана
select plan_version, sum(total_distance_m), sum(violated_windows)
  from route where is_active group by 1;
-- активный план на курьера только один (уникальный индекс route_active_courier_date_key)
```

## 8. Reset и второй алгоритм

`POST /api/demo/reset` вызывается **без тела вообще**: даже `{}` даёт
`400 INVALID_REQUEST` («Тело запроса не требуется»).

```bash
curl -s -b $CJ -X POST "$BASE/api/demo/reset" \
  -H "X-CSRF-Token: $CSRF" -H "X-Scenario-ID: $SCENARIO" \
  -H "Idempotency-Key: $(python -c 'import uuid;print(uuid.uuid4())')" -w "\n%{http_code}\n"
```

После reset: новый `scenario_id` (перечитать в `/api/workday`), заказы/курьеры
и строки `planning_run` очищены, а `plan_version` продолжает расти — это
нормально. Затем п. 5–6 с `"algorithm":"ortools"`.

Особый случай (проверка «частичного» плана): поставьте
`ROUTEROAD_DEMO_GENERATOR_CONFIG={"n_orders":40,"n_couriers":1,...}`, перезапусть
`backend`, и посчитайте greedy — план примет 4 назначенных заказа из 40,
остальные уйдут в `unassigned`; Java таких планов не отвергает (вопрос к продукту
открыт).

## 9. Чего в логах быть не должно

Java ходит на Python как HTTP/2-клиент и шлёт `Upgrade: h2c`. uvicorn на каждый
такой заголовок писал два `WARNING` («Unsupported upgrade request.», «No
supported WebSocket library detected.»). Флаг `--ws none` на это не влияет (в
`--help` такого значения нет, и шум остаётся), поэтому эти две строки глушит
фильтр в `app/logging_setup.py`. Если они вернулись — образ, скорее всего, не
пересобран: `docker compose up -d --build routing`.

## 10. Уборка

```bash
docker compose down            # тома НЕ трогать: база остаётся
docker compose down -v         # только по явной команде — удалит postgres_data
```

## 11. Типовые отказы

| Симптом | Причина | Что делать |
| --- | --- | --- |
| `403` на `POST /api/auth/login` | нет заголовка `Origin` | добавить `Origin: $BASE` |
| `403` «CSRF»/`Invalid CSRF token` на изменяющем запросе | нет `X-CSRF-Token` или сессия/токен сменились | взять токен заново (п. 3), не перепутать cookie-файл |
| `401` на `GET /api/me` | нет сессионной cookie | `-b $CJ -c $CJ` на всех запросах |
| `409 SCENARIO_NOT_INITIALIZED` | bootstrap-сценарий не создан: `ROUTEROAD_BOOTSTRAP_SCENARIO_*` не заданы или дата/якорь не совпали | задать, `docker compose up -d --force-recreate backend` |
| `409` про `X-Scenario-ID` (рассогласование сценария) | старый `scenario_id` после `reset` | перечитать из `/api/workday` |
| `400 INVALID_REQUEST` на `POST /api/demo/reset` | передали тело, хотя бы `{}` | слать без тела |
| `400 INVALID_REQUEST` на `POST /api/demo/scenarios` | параметры генерации в теле | параметры только в `ROUTEROAD_DEMO_GENERATOR_CONFIG` |
| день не того размера / `n_orders` не тот | `ROUTEROAD_DEMO_GENERATOR_CONFIG` не задан или задан после запуска | задать и пересоздать `backend` (env читается при старте) |
| `/api/planning-jobs` недоступен/ошибка | `ROUTEROAD_PLANNING_ENABLED` ≠ `true` | задать, пересоздать `backend` |
| `/assign` → `503` с текстом про `ROUTEROAD_PLANNING_CALLBACK_TOKEN` | секрета нет или он короче 32 символов | задать `ROUTEROAD_PLANNING_CALLBACK_TOKEN` |
| `/assign` → `503` «база данных недоступна» через ~5 с | PostgreSQL не поднята/недоступна | `docker compose ps`; 5 с — это `ROUTEROAD_DB_POOL_TIMEOUT_S`, чтобы `/assign` не вис 30 с |
| `/assign` висит десятки секунд и потом `503` | старый образ без таймаута пула | `docker compose up -d --build routing` |
| `401 UNAUTHENTICATED` в логах Java на `/plans/ready` | секреты Java и Python различаются | один и тот же `ROUTEROAD_PLANNING_CALLBACK_TOKEN` в `.env` |
| `404 NOT_FOUND` на `/plans/ready` | план уже удалён `reset`-ом (или `plan_version` не тот) | нормальная реакция на устаревший callback; пересчитать |
| `409 PLAN_ALREADY_ACTIVE` | новый `Idempotency-Key` для уже посчитанного `request_id` | взять новый `request_id` (то есть новый запрос) |
| `202` с тем же `operation_id` | повтор с тем же `Idempotency-Key` | так и должно быть |
| callback повторяется в логах Python (`attempt 2/3`) | Java отвечает 5xx/429 или недоступна | смотреть `docker compose logs backend` |
| в логах Python «Unsupported upgrade request.» | фильтр не применился: не пересобран образ | `--build routing` |
| ortools быстрее отдаёт хуже/медленнее greedy | лимит CP-SAT | `ROUTEROAD_ORTOOLS_TIME_LIMIT_S` |
| много `unassigned` | мало курьеров / узкие окна | больше `n_couriers`, `window_width: wide`, `violated_windows: soft` |
| `docker compose` падает про `Set DB_USERNAME in the root .env` | `.env` нет или там нет обязательных переменных | заполнить `.env` (п. 1) |

## 12. Что делать с найденным

Найденные расхождения (кто чинит): параметры генерации не из тела и
обязательный bootstrap — документация/процедура; `reset` без тела — текст
контракта; планы с 90% `unassigned` без предупреждений — вопрос к продукту/Java;
уровень логов, `upgrade`-шум и 5 с вместо 30 с — Python (сделано в этом шаге);
`planning_run` очищается, а `plan_version` растёт — только заметка.
Если что-то из этого повторится в прогоне — пишите в MR/задачу, приложив фрагмент
логов (без секретов) и `docker compose ps`.

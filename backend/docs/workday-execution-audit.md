# Аудит выполнения рабочего дня — 20.12.2026

Основа: актуальные `docs/backend-frontend.md`, `docs/backend-python.md`,
`docs/status-sync.md` и код ветки main (`b85a0b3` до изменений аудита).
Java 25; production Python, frontend, Compose и миграции V1–V6 не изменялись.

## Изменяющие HTTP-операции frontend-контракта

Пути приведены с `/api`. «HTTP-тесты» — запросы к настоящему Java-серверу
или Spring Security/MVC в существующих тестах; настоящий Python указан отдельно.

| Endpoint | Реализован | Проверен | Требует Python | Что осталось |
|---|---|---|---|---|
| POST /auth/register | Да | Maven, PostgreSQL, HTTP-тесты | Нет | — |
| POST /auth/login | Да | Maven, PostgreSQL, реальный HTTP | Нет | — |
| PATCH /me | Да | Maven, PostgreSQL, HTTP-тесты | Нет | Имя представителя синхронизируется с courier.name |
| POST /auth/logout | Да, Spring Security | HTTP-тесты | Нет | — |
| POST /planning-jobs | Да | PostgreSQL, настоящий Greedy и OR-Tools | /assign | P01–P03 остаются открытыми |
| POST /orders/{id}/status | Да | PostgreSQL, реальный HTTP | Нет | Пакетный /sync — отдельный этап |
| POST /orders/{id}/refusal | Да | PostgreSQL, реальный HTTP | Нет для регистрации отказа | Последующее распределение требует /reassign |
| POST /couriers/{id}/refusal | Да | PostgreSQL, реальный HTTP | Нет для регистрации отказа | Последующее распределение требует /reassign |
| POST /orders/{id}/delay | Да | PostgreSQL, реальный HTTP без перерасчёта; контрактный сервер с перерасчётом | Только при enabled=true | Настоящий /reassign |
| POST /orders/{id}/reassignment | Java-часть | PostgreSQL и контрактный HTTP-сервер | Да, /reassign | Настоящий Python endpoint и сквозные проверки |
| POST /alerts/{id}/auto-reassignment | Нет | Не выполнялся | Да, /reassign | Java-операция, scheduler дедлайнов и интеграция |
| POST /demo/scenarios | Да | PostgreSQL, настоящий генератор | /generate-scenario | — |
| POST /demo/reset | Да | PostgreSQL, реальный HTTP | Нет | Межсервисная защита writer ограничена P01–P03 |
| POST /couriers/{id}/position | Добавлен | PostgreSQL, реальный HTTP | Нет | Автоматическое движение не реализуется |
| POST /sync | Нет | Не выполнялся | Нет для базовых переходов статуса | Пакетная обработка, восстановление цепочек и аудит конфликтов |

Внутренний `POST /plans/ready` существует; защищён секретом, проверяется тестами
callback и настоящим Python. Это не публичная бизнес-команда браузера.

GET API: `/health`, `/me`, `/workday`, `/workday/map`, `/orders`, `/orders/{id}`,
`/couriers`, `/couriers/{id}/schedule`, `/alerts`, `/history`, `/operations/{id}`.
Права этих ручек сохранены. Сценарные GET и собственное расписание представителя
проверены на реально сгенерированных/активированных данных.

## Подтверждённые дефекты и исправления

1. POST статуса не принимал контрактный `previous_action_id`: поле терялось для
   идемпотентности. Поле теперь читается и сохраняется. Прямой запрос может продолжить
   уже подтверждённый переход того же автора, заявки и поколения с исходной версией
   цепочки. Неизвестный/неподходящий предшественник — `OFFLINE_CHAIN_INVALID`,
   постороннее изменение версии — `VERSION_CONFLICT`. Отсутствие и null равнозначны.
2. `blockedByPrevious` удалял `COMPLETED` у уже начатой встречи. Исправлено:
   `IN_PROGRESS` можно завершить, в том числе после отказа на день. Отказ от
   конкретной заявки по-прежнему блокирует её действия.
3. Два старых теста сравнивали расписание с сортировкой общего списка по номеру
   либо исключали отказанную первую остановку. Состав проверяется без зависимости
   от сортировки списка; порядок всех остановок отдельно проверяется строго.
   Отказанная встреча остаётся в расписании, но не блокирует следующую.
4. Полный прогон исчерпывал PostgreSQL max_connections из-за кэшированных
   Spring-контекстов с минимальными пулами по десять соединений. Только для тестов
   установлены maximum-pool-size=4 и minimum-idle=0. Production-пул не менялся.

Изменения состояния, версия, события и квитанция команды выполняются под общим
барьером, в одной транзакции. Отдельный тест отказа writer подтверждает rollback
статуса, версии и api_command. Повторы статуса не создают повторных событий.
Проверки текущего назначения, поколения, активного аккаунта и версии сохранены.
Доступность представителя не используется как признак отсутствия назначений.

## Позиция и модельные часы

Позиция обновляется только своим активным представителем через серверную сессию.
Проверяются координаты, поколение и модельное время. Более старый timestamp либо
тот же timestamp не перезаписывает измерение; ответ остаётся 204. Чужой UUID — 403,
неверные координаты — 400, недопустимое время — 409. Позиция не запускает движение,
не изменяет заявки и не вызывает Python. Данные едины для карты, списка и расписания.

`ScenarioClockService.changeSpeed` — внутренняя транзакционная операция dispatcher:
speed=0 останавливает часы, speed>0 запускает/ускоряет их. Старые anchors используются
для вычисления now в одном реальном моменте, затем записываются новые anchors.
При действительном изменении скорости растёт revision; повтор той же скорости
не меняет настройки. Состояние хранится в scenario_state и используется прежним
ScenarioClockQuery. Тесты проверяют непрерывность, паузу, повтор, права, поколение,
сохранение в PostgreSQL и восстановление вычисления из сохранённых anchors.

**Блокер публичного API часов:** в актуальном frontend-контракте есть Clock,
speed и revision, но нет HTTP-команды часов. Новый URL/DTO не вводился без
согласования. Требуется определить HTTP-команду и подключить её к идемпотентности;
внутренняя операция уже готова. Проверки через HTTP управления часами пока нет.

## Алерты, геометрия, конфигурация

Одиночный отказ сохраняет подтверждённое назначение, блокирует действия и создаёт
один alert/alert_order. Повтор с тем же ключом возвращает сохранённый результат.
Отказ на день делает представителя недоступным; незавершённые неначатые встречи
включаются в групповой алерт, уже покрытые открытым отказом не дублируются.
Начатая встреча сохраняет завершение и сообщение о задержке. Дедлайн — 600 модельных
секунд; элементы остаются PENDING до решения. Ручная передача закрывает элемент
и, если все элементы решены, заголовок только после успешной активации.

При выключенном перерасчёте задержка честно возвращает eta_recalculated=false,
alert_id=null. Отсутствующий Python /reassign не заменяется фиктивным результатом.
Автоматический дедлайн-обработчик и auto-reassignment ещё не реализованы.

V1–V6 применены на чистой тестовой PostgreSQL, Hibernate validate успешен.
Проверены отклонения V6: пустой/одноточечный массив, координаты вне диапазонов,
неполные/лишние компоненты, null/строки/объекты вместо чисел и пар.
Существующие тесты подтверждают road/straight и nullable-геометрию карты/расписания.
Настоящий OSRM в этом аудите не запускался: road проверен сохранённой геометрией.

Генерация с point_source=random и roads воспроизводима. В возвращённой конфигурации
шесть полей генерации и нет algorithm; algorithm независимо хранится Java.
Синхронизация app_user.name/courier.name покрыта PostgreSQL-тестами.
Общий Compose успешно запускает новый отдельный проект; существующая конфигурация
не редактировалась. OSRM остаётся необязательным профилем.

## Реальные проверки и результаты

Изолированные среды: PostgreSQL rr_audit на порту 55439 и отдельный Compose-проект
rr-workday-audit с новым томом и портами 18089/18099/55440. Рабочая БД не подключалась.

Настоящий Python: 2026-11-09, seed=42, шесть заявок, два представителя, random.
После reset исходные OrderView совпали полностью; старые сессии представителей
получили 401, dispatcher сохранил доступ. Повтор planning/reset вернул прежнюю
операцию. Генератор отдельно проверен для обоих источников точек.

| Метрика | Greedy | OR-Tools |
|---|---:|---:|
| Назначено | 6 | 6 |
| Неназначено | 0 | 0 |
| Использованных представителей | 1 | 2 |
| Расстояние, м | 63390 | 39914 |
| Нарушения окон | 0 | 0 |
| solve_time_ms | 0 | 8005 |
| plan_version | "1" | "2" |

Реальные HTTP: позиция 204; EN_ROUTE→ARRIVED→IN_PROGRESS→COMPLETED;
повтор статуса DUPLICATE; задержка без Python-перерасчёта; одиночный и дневной
отказы; генерация/reset; GET API обоих ролей. В финальной БД OR-Tools: офис 1,
представители 2, заявки 6, planning_run 1, маршруты 2, остановки 8, назначения 6.
Все заявки ASSIGNED, version=2; source_order_version=1; activation_seq=2.
Журнал сохранил две загрузки, два первоначальных планирования и reset.

Полный Maven clean verify с PostgreSQL: **591 тест, 0 failures, 0 errors, 0 skipped**.
Обычный Maven clean verify: **269 успешно, 272 PostgreSQL-проверки пропущены**
(541 зарегистрированный тест, failures/errors=0). Spotless и Checkstyle успешны,
git diff --check чистый. Математические алгоритмы Python не изменялись.

## P01–P03: не исправлены

Существующие regression bodies test_assign_integration_guards выполнены напрямую
с настоящим writer в отдельном Python-контейнере, для каждого случая создана новая
временная БД V1–V6. Это воспроизведение дефектов, а не шесть успешных защитных тестов.

- **P01:** после ожидания барьера и истечения lease writer записал план:
  now() остаётся временем начала транзакции; нужен clock_timestamp() после lock.
- **P02:** изменённая config при известном request_id получила сохранённый ответ
  вместо конфликта. Полный семантический запрос нужен и на быстром пути, и в writer.
- **P03:** четыре проверки воспроизведены: чужое scenario_id команды, изменённый
  calculation, отключённый автор, автор-representative. Writer принял все варианты.
  Нужны проверки разрешённого расчёта и активного dispatcher в транзакции записи.

Следовательно, обычная генерация и первоначальное планирование работоспособны;
полная защита конкурентной межсервисной записи и production-готовность не заявляются.
Следующие задачи: согласовать HTTP часов; реализовать Java auto-reassignment и
дедлайны вместе с настоящим /reassign; отдельно реализовать /sync и аудит офлайн-конфликтов.

## Изменённые файлы

Новые:

- `src/main/java/com/routeroad/couriers/api/CourierPositionController.java`
- `src/main/java/com/routeroad/couriers/application/service/CourierPositionService.java`
- `src/main/java/com/routeroad/scenario/application/service/ScenarioClockService.java`
- `src/test/java/com/routeroad/ScenarioClockServiceTests.java`
- `docs/workday-execution-audit.md`

Изменены:

- `README.md`
- `src/main/java/com/routeroad/auth/infrastructure/security/SecurityConfiguration.java`
- `src/main/java/com/routeroad/couriers/infrastructure/entity/CourierEntity.java`
- `src/main/java/com/routeroad/execution/api/MeetingController.java`
- `src/main/java/com/routeroad/execution/application/service/MeetingService.java`
- `src/main/java/com/routeroad/orders/domain/RepresentativeOrderActions.java`
- `src/main/java/com/routeroad/scenario/application/service/ScenarioClockQuery.java`
- `src/test/java/com/routeroad/CourierSchedulePostgresTests.java`
- `src/test/java/com/routeroad/CourierScheduleRepositoryPostgresTests.java`
- `src/test/java/com/routeroad/InitialPlanningPostgresTests.java`
- `src/test/java/com/routeroad/ReadActionsPostgresTests.java`
- `src/test/java/com/routeroad/RepresentativeOrderActionsTests.java`
- `src/test/resources/application.properties`

Коммитов и push нет. Исходное рабочее дерево было чистым; все изменения этого
аудита находятся только в backend. Временные HTTP-скрипты и протоколы проверок
сохранены отдельно в `/private/tmp/routeroad-workday-*`.

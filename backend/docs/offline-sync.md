# Офлайн-синхронизация представителя

POST /api/sync поддерживает конкурирующие продолжения цепочки и подтверждённое
завершение до отмены. Оба случая возвращают результат элемента в HTTP 200.
Контракты frontend/backend, Java/Python, миграции, frontend, Python и Compose не менялись.
Незакоммиченные изменения предыдущего этапа сохранены.

## HTTP-контракт

`POST /api/sync`, активный представитель, серверная сессия, CSRF, X-Scenario-ID.
Idempotency-Key пачки не требуется: каждый client_action_id является ключом действия.

```json
{
  "actions": [{
    "client_action_id": "<UUID>",
    "order_id": "<UUID>",
    "status": "EN_ROUTE",
    "occurred_at": "2026-11-09T01:00:00Z",
    "base_version": "2",
    "previous_action_id": null,
    "reason": null
  }]
}
```

Поддерживаются четыре перехода представителя: EN_ROUTE, ARRIVED, IN_PROGRESS,
COMPLETED. Непредусмотренный переход существующего OrderStatus даёт
INVALID_STATUS_TRANSITION; неизвестное значение enum/повреждённое тело — HTTP 400.
Задержки и отказы отправляются отдельными онлайн-командами. Пустая actions допустима.

Ответ HTTP 200: `{results: SyncItemResult[], clock: Clock}`.
SyncItemResult имеет ровно `{client_action_id, result, order, reason}`.
result — APPLIED/DUPLICATE/CONFLICT. При успехе reason=null, при конфликте — один
из существующих SyncConflictReason. OrderView и Clock переиспользуются; Long — строки.
Без сессии 401, dispatcher 403; отсутствующий/неверный CSRF 403. Старый сценарий
активного аккаунта — 409 SCENARIO_RESET; старая сессия удалённого/деактивированного
представителя — 401. Неверный UUID, числовая base_version, неизвестные поля — 400.

## Переиспользованные компоненты

- BusinessCommandService, CommandStore/JpaCommandStore, CommandRequestHasher,
  ApiCommandEntity/Repository и существующая уникальность автора и ключа.
- MeetingService для владения, времени, зависимостей, версии и переходов;
  MeetingWriter для UPDATE с version-предикатом.
- RepresentativeOrderActions и текущие подтверждённые назначения для порядка
  остановок, отказов и защиты уже начатой встречи. SQL выбора назначения не менялся.
- ScenarioMutationGuard, ScenarioClockQuery, существующие real Clock и транзакции.
- BusinessEventWriter, OFFLINE_ACTION_CONFLICT и готовое чтение sync_conflict в истории.
- Существующие OrderView, Actor, Clock и механизмы сессий, CSRF, Origin.

В MeetingService разделены чистая проверка prepareStatus и запись applyStatus.
Валидационное отклонение можно сохранить без UPDATE; ошибка writer не маскируется
под бизнес-конфликт и откатывает всё действие. Общий StatusCommandService используется
и прямым POST статуса, и /sync. Внутренних HTTP-вызовов к Java нет.

## Порядок обработки

1. MVC проверяет структуру всей пачки до бизнес-операций. Один ID с разным содержанием
   внутри пачки отклоняется 409; одинаковые повторения не создают второго эффекта.
2. SyncActionPlan обнаруживает циклы без рекурсии и упорядочивает доставку по зависимостям.
   Сортировка по occurred_at не заменяет previous_action_id. Ответ сохраняет порядок входа.
3. Под общим барьером проверяются активный автор, роль, содержание всех известных ключей,
   поколение и известные внешние предшественники. Неизвестная внешняя ссылка определяется
   этим снимком, а не гонкой с последующим появлением другой команды.
4. Каждое действие передаётся существующему механизму коротких команд. В одной
   READ COMMITTED-транзакции под барьером заново проверяются полномочия, поколение,
   idempotency, владение и версия. Внешних вызовов нет.
5. Допустимое действие обновляет статус/version и сохраняет STATUS_CHANGED + SUCCEEDED.
   Окончательный отказ сохраняет FAILED + OFFLINE_ACTION_CONFLICT без изменения заявки.
6. После бизнес-конфликта независимые действия продолжаются. Потомок окончательного
   отказа — DEPENDENCY_CONFLICT. Циклы, чужая заявка/поколение предшественника и
   повреждённые ссылки — OFFLINE_CHAIN_INVALID. Выполняющийся предшественник даёт
   временный 503, без FAILED и аудита окончательного отказа.
7. Отдельная readOnly/REPEATABLE_READ-транзакция формирует ответ с текущими доступными
   OrderView и одним Clock. Старый снимок из квитанции не раскрывает нового исполнителя.

Бизнес-конфликт не откатывает всю пачку. Ошибка транспорта/БД прекращает запрос:
уже подтверждённые действия остаются, клиент повторяет те же ID. Неподтверждённое
действие откатывается целиком. Это не фоновая операция; PENDING-очередь для /sync не создаётся.

## Версии и идемпотентность

ORDER_STATUS имеет одинаковое logical-содержание для онлайн- и офлайн-доставки.
Идентификаторы пакета/HTTP-пути не включаются в команду. Отсутствие previous_action_id
равнозначно null. Исходная base_version цепочки не заменяется текущей версией.
У следующего шага ожидаемая версия берётся из сохранённого результата предшественника
того же автора, заявки и поколения. Время следующего шага не предшествует предыдущему.
Постороннее повышение версии не скрывается этим механизмом.

Успешный повтор — DUPLICATE; версия и события не меняются. Отказ терминален:
повтор возвращает CONFLICT с прежней причиной. Изменение содержания — 409
IDEMPOTENCY_KEY_REUSED. Успешная онлайн-команда с потерянным ответом распознаётся
в /sync по тому же client_action_id. Данные хранятся в PostgreSQL, не в памяти JVM.

Проверены одновременные онлайн/офлайн-запросы и два одинаковых пакета. PostgreSQL
advisory barrier сериализует изменение, WHERE version защищает UPDATE, уникальность
api_command остаётся последней защитой ключа. Reset между действиями не позволяет
оставшимся действиям писать в новое поколение, даже при повторении UUID представителей.

## Конфликты и история

- CANCELLED сохраняется для обычного недопустимого продолжения и равного времени отмены.
- Подтверждённый новый исполнитель после прежнего собственного назначения:
  ASSIGNMENT_CHANGED, order=null. Историческая принадлежность проверяется только
  по действительно активированным решениям, не по произвольной строке Python.
- Чужая/отсутствующая/перенесённая на другой день заявка: ORDER_UNAVAILABLE, order=null.
- Принятый отказ: REFUSAL_ALREADY_ACCEPTED; IN_PROGRESS после отказа на день можно завершить.
- Посторонняя версия: VERSION_CONFLICT. Неверный переход или актуальный порядок
  остановок: INVALID_STATUS_TRANSITION. Обновлённый маршрут проверяется заново.
- Недопустимое модельное время: INVALID_OCCURRED_AT. WINDOW_CHANGED зарезервирован
  контрактом; операции изменения окон этим этапом не добавлены.

Конфликт не создаёт алерт и не запускает Python. OFFLINE_ACTION_CONFLICT сохраняет
исторический actor, client_action_ids, command_ids, reason_code и attempt с исходными
параметрами. Для отсутствующей/чужой заявки order_id события=null; requested_order_id
содержит только присланный клиентом UUID. Событие не выдумывает changes статуса.
Повтор конфликта не создаёт второе событие.

occurred_at успешного перехода — присланное модельное время; created_at события и
created_at/updated_at команды — модельный момент обработки. Для INVALID_OCCURRED_AT
событие описывает отказ в модельный момент обработки; некорректное исходное время
сохранено в attempt. Это позволяет сохранить и вне-календарный Instant без ошибки SQL.
Технические received_at/recorded_at находятся только в execution JSONB, используют
реальные часы и не входят в logical/hash. Lease/retry продолжают использовать real Clock.

## Конкурирующие продолжения

SyncActionPlan ставит в очередь готовые шаги по их позиции в пакете. Как только
предшественник обработан, его дети участвуют в том же выборе. Повтор одного ID
с тем же содержимым не создаёт ещё одну ветвь. Ответ сохраняет исходный порядок.

В транзакции каждого шага MeetingService получает ожидаемую версию из квитанции
общего предшественника. Если B и C допустимы после A, применение B меняет эту версию.
C получает VERSION_CONFLICT, зависимый от C шаг получает DEPENDENCY_CONFLICT.
Отклонение B не меняет версию и позволяет применить C. Более точные причины, например
смена исполнителя, сохраняют приоритет. Между конкурентными запросами победителя
определяет первый успешный переход под общей блокировкой. Повтор проверяется до
нового перехода по сохранённому результату.

## Завершение до отмены

Сначала проверяются доступ, поколение, модельный день и зависимость. Для текущей
CANCELLED версии V исключение возможно только для COMPLETED. Квитанция предшественника
или исходная base_version при отсутствии ссылки должна указывать на V−1.
ServiceOrderRepository.confirmedCancellationTime сопоставляет следующие данные.

- PLAN_ACTIVATED до или в момент начала встречи и тот же подтверждённый план в
  карточке при старте и сейчас.
- STATUS_CHANGED ARRIVED → IN_PROGRESS с переходом V−2 → V−1 и успешная
  ORDER_STATUS того же автора, сценария и заявки. При переданном previous_action_id
  требуется именно эта квитанция. Исполнитель должен совпадать.
- Последующая отмена IN_PROGRESS → CANCELLED с переходом V−1 → V.
  История должна однозначно подтверждать эту пару событий.

Завершение не может предшествовать последнему подтверждённому переходу представителя
и должно быть строго раньше created_at отмены. Отказ от заявки блокирует исключение.
MeetingWriter выполняет один UPDATE с проверкой V непосредственно в COMPLETED
версии V+1. История отмены сохраняется. Повтор возвращает DUPLICATE.
При отсутствии доказательств, равенстве времени или более позднем завершении
сохраняются CANCELLED и окончательный ORDER_CANCELLED с одним событием конфликта.

В [фактических ответах Tomcat](offline-sync-branch-responses.json) приведены три
ответа HTTP 200 с тестовыми данными PostgreSQL. В branches после конкурирующих
ARRIVED один шаг отклонён, его потомок заблокирован, другая заявка успешно начата.
В before_cancellation переход с версии 9 на 10 подтверждён. В cancellation_preserved
версия 6 не изменилась. Ключи верхнего уровня файла служат подписями примеров.

## Реальные HTTP-примеры и перезапуск предыдущего прогона

Полные фактические запросы, OrderView, ответы и HistoryEntry сохранены в
[offline-sync-http-examples.json](offline-sync-http-examples.json).

В отдельном Compose-проекте rr-workday-audit с новым томом и портами
18089/18099/55440 выполнены реальная генерация и первоначальный Greedy.
Затем первый шаг доставлен через /sync, второй — обычным POST статуса.
Python остановлен, JVM перезапущена, выполнен новый login и повторена полная цепочка.
Результат: DUPLICATE, DUPLICATE, APPLIED, APPLIED. Итоговый COMPLETED имеет version="6"
при исходной "2". Повтор всей цепочки вернул четыре DUPLICATE без нового повышения версии.

Управляемое независимое изменение другой тестовой заявки вызвало VERSION_CONFLICT
и DEPENDENCY_CONFLICT. В истории ровно два sync_conflict; повтор их не продублировал.
GET workday/orders/detail/couriers/schedule/map/alerts/history остались работоспособны.
Синхронизация выполнялась при недоступном Python; новых plans/routes/alerts она не создавала.

Контрольный SQL после последней проверки: ORDER_STATUS — 4 SUCCEEDED и 2 FAILED;
STATUS_CHANGED — 4, OFFLINE_ACTION_CONFLICT — 2; COMPLETED/version="6" — одна
заявка. Ещё одна ASSIGNED/version="3" отражает управляемое независимое изменение.
В БД остался один исходный planning_run и один маршрут, алертов 0; Flyway 1–6 success=true.

## Проверки и сохранность

Unit: зависимости вне порядка доставки, цикл и потомок, повтор ID, цепочка из 10000
действий без рекурсии. PostgreSQL/настоящий Tomcat: успешные цепочки, повторы,
онлайн→sync, большие строковые версии, неправильные тела, права/CSRF, неизвестные
ссылки, отклонённый/чужой предшественник, отмена, перенос, переназначение, текущий
порядок маршрута, отказ на день, сохранность начала/завершения, timestamps, история,
rollback обоих writers, конкурентные пакеты, reset между шагами и старые аккаунты.

Использовались только собственные временные PostgreSQL/Compose: порт 55439,
приватные схемы sync_test_… и базы rr_sync_final (первый прогон) и rr_sync_branch_2012 (доработка).
Обновлённая очистка старого ReadActionsLiveHttpPostgresTests учитывает случайные
UUID новых событий/квитанций и правильный порядок FK; исходные digests всех
13 таблиц, Flyway history и sequence после очистки проверяются по-прежнему.
Постоянная БД не подключалась. Итоги Maven и git diff --check приведены в отчёте задачи.

Финальные прогоны на Java 25:

- `./mvnw clean verify`: 274 успешно, 313 PostgreSQL-проверок пропущено, failures/errors=0.
- `ROUTEROAD_REPOSITORY_TESTS=true ./mvnw clean verify`: **644 успешно, failures/errors/skipped=0**.
- Flyway V1–V6: успешная чистая миграция и повторный запуск; Hibernate ddl-auto=validate успешен.
- Spotless и Checkstyle успешны; git diff --check чистый.

Новые тесты составляют 5 unit-проверок графа и 48 PostgreSQL/HTTP-проверок. В сравнении
с прогоном из 633 тестов добавлено 11 проверок. Три проверки прежних временных
ответов заменены проверками согласованных исходов. Проверены конкурирующие
пакеты, онлайн-предшественник, отклонение первого продолжения, повтор, отсутствие
старта или версии отмены, изменение плана в квитанции, посторонняя версия,
завершение до, в момент и после отмены. Успех проверен с previous_action_id и
с версией уже полученной карточки IN_PROGRESS.

## Файлы текущего этапа

Созданы:

- `src/main/java/com/routeroad/execution/api/SyncController.java`
- `src/main/java/com/routeroad/execution/api/dto/SyncRequest.java`
- `src/main/java/com/routeroad/execution/api/dto/SyncAction.java`
- `src/main/java/com/routeroad/execution/api/dto/SyncResult.java`
- `src/main/java/com/routeroad/execution/api/dto/SyncItemResult.java`
- `src/main/java/com/routeroad/execution/domain/SyncConflictReason.java`
- `src/main/java/com/routeroad/execution/application/service/StatusCommandService.java`
- `src/main/java/com/routeroad/execution/application/service/SyncActionPlan.java`
- `src/main/java/com/routeroad/execution/application/service/SyncService.java`
- `src/main/java/com/routeroad/execution/application/service/SyncResultReader.java`
- `src/test/java/com/routeroad/SyncActionPlanTests.java`
- `src/test/java/com/routeroad/OfflineSyncPostgresTests.java`
- `docs/offline-sync.md`
- `docs/offline-sync-http-examples.json`
- `docs/offline-sync-branch-responses.json`

Расширены:

- `src/main/java/com/routeroad/shared/application/service/BusinessCommandService.java`
- `src/main/java/com/routeroad/execution/api/MeetingController.java`
- `src/main/java/com/routeroad/execution/application/service/MeetingService.java`
- `src/main/java/com/routeroad/orders/infrastructure/repository/ServiceOrderRepository.java`
- `src/main/java/com/routeroad/auth/infrastructure/security/SecurityConfiguration.java`
- `src/test/java/com/routeroad/ReadActionsLiveHttpPostgresTests.java`
- `README.md`

Прежние незакоммиченные файлы позиции, часов, аудита рабочего дня и их тестов
не удалялись. Вне backend исходники проекта не менялись; commit/push не выполнялись.

## Ограничения

Команды отмены клиентом пока нет. В тестах реальный HTTP-путь до IN_PROGRESS
дополнен транзакционной фикстурой отмены. Будущая команда должна записать
историю статуса и версии. Если таких данных нет либо начало встречи осталось
неподтверждённым, исключение не применяется. Промежуточные статусы задним числом
не восстанавливаются.

Публичные часы, auto-reassignment, интеграция /reassign, Python writer и полноценный
клиентский outbox этим этапом не реализовывались. P01–P03 Python остаются вне этого этапа.

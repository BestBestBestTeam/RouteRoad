-- A V3-only fixture with every legacy enum value and references across all 13 tables.
INSERT INTO office(id, name, address, lat, lon)
VALUES (md5('office')::uuid, 'Office', 'Address', 55, 82);

INSERT INTO courier(id, name, office_id, shift_start, shift_end, is_available)
VALUES (md5('courier')::uuid, 'Courier', md5('office')::uuid, '2099-11-09 09:00Z', '2099-11-09 18:00Z', true);

INSERT INTO service_order(id, number, client_name, address, product, lat, lon, window_from, window_to,
                          service_duration_s, status, service_date, version)
VALUES (md5('order')::uuid, 'legacy-1', 'Client', 'Address', 'Card', 55, 82,
        '2099-11-09 09:00Z', '2099-11-09 18:00Z', 600, 'ASSIGNED', '2099-11-09', 9007199254740993);

INSERT INTO app_user(id, login, password_hash, name, role, courier_id) VALUES
    (md5('dispatcher')::uuid, 'dispatcher', 'fixture hash', 'Dispatcher', 'dispatcher', NULL),
    (md5('representative')::uuid, 'representative', 'fixture hash', 'Representative', 'representative', md5('courier')::uuid);

INSERT INTO scenario_state(scenario_id, config, service_date, model_anchor_at, real_anchor_at, speed, revision)
VALUES (md5('scenario')::uuid, '{"algorithm":"ortools"}', '2099-11-09',
        '2099-11-09 09:00Z', '2099-11-09 09:00Z', 0, 17);

INSERT INTO planning_run(plan_version, request_id, run_type, algorithm, plan_date, model_now, created_at, metrics)
SELECT n, md5('run' || n)::uuid, 'ASSIGN', algorithm, '2099-11-09', '2099-11-09 09:00Z', '2099-11-09 09:00Z',
       '{"total_distance_m":0,"violated_windows":0,"unassigned_count":0,"solve_time_ms":1}'
FROM (VALUES (7, 'greedy'), (8, 'ortools')) AS runs(n, algorithm);

INSERT INTO route(id, courier_id, plan_date, plan_version, is_active, algorithm, total_distance_m, violated_windows, created_at)
SELECT md5('route' || plan_version)::uuid, md5('courier')::uuid, plan_date, plan_version,
       plan_version = 7, algorithm, 0, 0, created_at
FROM planning_run;

INSERT INTO route_stop(route_id, sequence, type, office_id, arrival_eta, departure_eta, distance_from_prev_m, window_violation_s)
VALUES (md5('route7')::uuid, 1, 'OFFICE', md5('office')::uuid, '2099-11-09 09:00Z', '2099-11-09 09:00Z', 0, 0);

INSERT INTO assignment(order_id, plan_version, courier_id, route_id, source_order_version, reason_code, reason_text, decided_by, created_at)
VALUES (md5('order')::uuid, 7, md5('courier')::uuid, md5('route7')::uuid, 9007199254740993,
        'OPTIMIZED', 'Confirmed legacy decision', 'DISPATCHER', '2099-11-09 09:00Z');

INSERT INTO business_event(id, type, service_date, order_id, courier_id, actor_id, occurred_at, created_at, reason, payload)
VALUES (md5('event')::uuid, 'PLAN_ACTIVATED', '2099-11-09', md5('order')::uuid, md5('courier')::uuid,
        md5('dispatcher')::uuid, '2099-11-09 09:00Z', '2099-11-09 09:00Z', 'Confirmed legacy decision',
        jsonb_build_object('plan_version', '7', 'order_ids', jsonb_build_array(md5('order')::uuid),
                           'actor', jsonb_build_object('id', md5('dispatcher')::uuid, 'role', 'dispatcher', 'name', 'Historical name')));

INSERT INTO alert(id, source_event_id, service_date, courier_id, kind, scope, severity, reason_code, reason_text, created_at, deadline_at)
VALUES (md5('open')::uuid, md5('event')::uuid, '2099-11-09', md5('courier')::uuid,
        'delay', 'order', 'warning', 'DELAY', 'Open', '2099-11-09 09:00Z', '2099-11-09 09:10Z');

INSERT INTO alert(id, source_event_id, service_date, kind, scope, severity, status, reason_code, reason_text,
                  created_at, deadline_at, resolved_at, resolved_by, resolution_reason)
SELECT md5(kind)::uuid, md5('event')::uuid, '2099-11-09', kind, 'courier_day', 'critical', 'resolved', 'RESOLUTION',
       'Resolved', '2099-11-09 09:00Z', '2099-11-09 09:10Z', '2099-11-09 09:04Z', md5('dispatcher')::uuid, 'Done'
FROM (VALUES ('refusal'), ('conflict')) AS kinds(kind);

INSERT INTO alert_order(alert_id, order_id) VALUES (md5('open')::uuid, md5('order')::uuid);
INSERT INTO alert_order(alert_id, order_id, status, resolved_at, resolved_by)
VALUES (md5('refusal')::uuid, md5('order')::uuid, 'resolved', '2099-11-09 09:04Z', md5('dispatcher')::uuid);

INSERT INTO api_command(id, scenario_id, actor_id, idempotency_key, type, request_hash, request, status, result, error, created_at, updated_at)
SELECT md5(status)::uuid, md5('scenario')::uuid, md5('dispatcher')::uuid, md5('key' || status)::uuid,
       'LEGACY', 'hash', '{"algorithm":"greedy","role":"dispatcher"}', status,
       CASE WHEN status = 'succeeded' THEN '{"status":"resolved"}'::jsonb END,
       CASE WHEN status = 'failed' THEN '{"code":"FAIL","message":"Failure","details":{"status":"open"}}'::jsonb END,
       '2099-11-09 09:00Z', '2099-11-09 09:00Z'
FROM (VALUES ('pending'), ('running'), ('succeeded'), ('failed')) AS states(status);

SELECT setval('planning_run_plan_version_seq', 8, true);

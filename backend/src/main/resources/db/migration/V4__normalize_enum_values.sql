-- These columns have closed sets of lowercase values enforced by V1–V3.
-- Replace the dependent checks and index in the same transaction as the data changes.
ALTER TABLE alert
    DROP CONSTRAINT alert_kind_check,
    DROP CONSTRAINT alert_scope_check,
    DROP CONSTRAINT alert_severity_check,
    DROP CONSTRAINT alert_status_check,
    DROP CONSTRAINT alert_resolution_check;

ALTER TABLE alert_order
    DROP CONSTRAINT alert_order_status_check,
    DROP CONSTRAINT alert_order_resolution_check;

ALTER TABLE app_user
    DROP CONSTRAINT app_user_role_check,
    DROP CONSTRAINT app_user_role_courier_check;

ALTER TABLE api_command DROP CONSTRAINT api_command_status_check;
ALTER TABLE planning_run DROP CONSTRAINT planning_run_algorithm_check;
ALTER TABLE route DROP CONSTRAINT route_algorithm_check;
DROP INDEX alert_pending_deadline_idx;

UPDATE alert SET kind = upper(kind COLLATE "C"), scope = upper(scope COLLATE "C"),
    severity = upper(severity COLLATE "C"), status = upper(status COLLATE "C");
UPDATE alert_order SET status = upper(status COLLATE "C");
UPDATE app_user SET role = upper(role COLLATE "C");
UPDATE api_command SET status = upper(status COLLATE "C");
UPDATE planning_run SET algorithm = upper(algorithm COLLATE "C");
UPDATE route SET algorithm = upper(algorithm COLLATE "C");

ALTER TABLE alert
    ALTER COLUMN status SET DEFAULT 'OPEN',
    ADD CONSTRAINT alert_kind_check CHECK (kind IN ('DELAY', 'REFUSAL', 'CONFLICT')),
    ADD CONSTRAINT alert_scope_check CHECK (scope IN ('ORDER', 'COURIER_DAY')),
    ADD CONSTRAINT alert_severity_check CHECK (severity IN ('WARNING', 'CRITICAL')),
    ADD CONSTRAINT alert_status_check CHECK (status IN ('OPEN', 'RESOLVED')),
    ADD CONSTRAINT alert_resolution_check CHECK (
        (status = 'OPEN' AND resolved_at IS NULL AND resolved_by IS NULL AND resolution_reason IS NULL)
        OR (status = 'RESOLVED' AND resolved_at IS NOT NULL)
    );

ALTER TABLE alert_order
    ALTER COLUMN status SET DEFAULT 'PENDING',
    ADD CONSTRAINT alert_order_status_check CHECK (status IN ('PENDING', 'RESOLVED')),
    ADD CONSTRAINT alert_order_resolution_check CHECK (
        (status = 'PENDING' AND resolved_at IS NULL AND resolved_by IS NULL AND resolution_reason IS NULL)
        OR (status = 'RESOLVED' AND resolved_at IS NOT NULL)
    );

ALTER TABLE app_user
    ADD CONSTRAINT app_user_role_check CHECK (role IN ('DISPATCHER', 'REPRESENTATIVE')),
    ADD CONSTRAINT app_user_role_courier_check CHECK (
        (role = 'REPRESENTATIVE' AND courier_id IS NOT NULL)
        OR (role = 'DISPATCHER' AND courier_id IS NULL)
    );

ALTER TABLE api_command
    ALTER COLUMN status SET DEFAULT 'PENDING',
    ADD CONSTRAINT api_command_status_check CHECK (status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED'));

ALTER TABLE planning_run
    ADD CONSTRAINT planning_run_algorithm_check CHECK (algorithm IN ('GREEDY', 'ORTOOLS'));

ALTER TABLE route
    ADD CONSTRAINT route_algorithm_check CHECK (algorithm IN ('GREEDY', 'ORTOOLS'));

CREATE INDEX alert_pending_deadline_idx ON alert (deadline_at) WHERE status = 'OPEN';

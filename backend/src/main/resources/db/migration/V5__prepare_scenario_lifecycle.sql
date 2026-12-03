-- Keep durable command authors while detaching retired representatives from scenario data.
ALTER TABLE app_user ADD COLUMN enabled boolean NOT NULL DEFAULT true;
ALTER TABLE app_user DROP CONSTRAINT app_user_role_courier_check;
ALTER TABLE app_user ADD CONSTRAINT app_user_role_courier_check CHECK (
    (role = 'DISPATCHER' AND courier_id IS NULL)
    OR (role = 'REPRESENTATIVE' AND (
        (enabled AND courier_id IS NOT NULL)
        OR (NOT enabled AND courier_id IS NULL)
    ))
);

ALTER TABLE business_event ADD COLUMN activation_seq bigint;
CREATE SEQUENCE business_event_activation_seq AS bigint
    START WITH 1 INCREMENT BY 1 NO CYCLE CACHE 1;
ALTER SEQUENCE business_event_activation_seq OWNED BY business_event.activation_seq;

-- Preserve the old deterministic winner. This does not reconstruct historical commit order.
WITH ordered AS (
    SELECT id, row_number() OVER (ORDER BY created_at ASC, id ASC) AS ordinal
    FROM business_event WHERE type = 'PLAN_ACTIVATED'
)
UPDATE business_event e SET activation_seq = ordered.ordinal
FROM ordered WHERE ordered.id = e.id;

SELECT setval('business_event_activation_seq'::regclass,
    COALESCE(max(activation_seq), 1), max(activation_seq) IS NOT NULL)
FROM business_event;

ALTER TABLE business_event ADD CONSTRAINT business_event_activation_check CHECK (
    (type = 'PLAN_ACTIVATED' AND activation_seq IS NOT NULL AND activation_seq > 0)
    OR (type <> 'PLAN_ACTIVATED' AND activation_seq IS NULL)
);
ALTER TABLE business_event ADD CONSTRAINT business_event_activation_key UNIQUE (activation_seq);
CREATE INDEX business_event_activation_idx ON business_event (service_date, activation_seq DESC)
    WHERE type = 'PLAN_ACTIVATED';

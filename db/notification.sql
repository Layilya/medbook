-- Схема базы notification_db (сервис notification-service).
-- Применяется сервисом при старте под advisory lock; скрипт идемпотентен (IF NOT EXISTS).

CREATE TABLE IF NOT EXISTS notifications (
    id         BIGSERIAL PRIMARY KEY,
    event_id   UUID   NOT NULL UNIQUE,   -- дедупликация повторных доставок
    event_type TEXT   NOT NULL,
    patient_id BIGINT NOT NULL,
    channel    TEXT   NOT NULL DEFAULT 'email',
    recipient  TEXT   NOT NULL,
    message    TEXT   NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS notifications_patient_idx ON notifications (patient_id, created_at DESC);

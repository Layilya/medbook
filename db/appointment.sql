-- Схема базы appointment_db (сервис appointment-service).
-- Применяется сервисом при старте под advisory lock; скрипт идемпотентен (IF NOT EXISTS).

CREATE TABLE IF NOT EXISTS slots (
    id           BIGSERIAL PRIMARY KEY,
    doctor_id    INT  NOT NULL,
    doctor_name  TEXT NOT NULL,
    clinic       TEXT,
    starts_at    TIMESTAMPTZ NOT NULL,
    duration_min INT  NOT NULL CHECK (duration_min BETWEEN 5 AND 240),
    status       TEXT NOT NULL DEFAULT 'free' CHECK (status IN ('free', 'booked')),
    UNIQUE (doctor_id, starts_at)
);
CREATE INDEX IF NOT EXISTS slots_doctor_time_idx ON slots (doctor_id, starts_at);

CREATE TABLE IF NOT EXISTS appointments (
    id            BIGSERIAL PRIMARY KEY,
    slot_id       BIGINT NOT NULL REFERENCES slots(id),
    patient_id    BIGINT NOT NULL,
    patient_email TEXT   NOT NULL,
    doctor_id     INT    NOT NULL,
    doctor_name   TEXT   NOT NULL,
    clinic        TEXT,
    starts_at     TIMESTAMPTZ NOT NULL,
    status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'cancelled')),
    comment       TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    cancelled_at  TIMESTAMPTZ
);
-- Вторая линия защиты инварианта: на уровне БД невозможно две активные записи на один слот
CREATE UNIQUE INDEX IF NOT EXISTS appointments_one_active_per_slot
    ON appointments (slot_id) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS appointments_patient_idx ON appointments (patient_id, starts_at);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    patient_id      BIGINT NOT NULL,
    key             TEXT   NOT NULL,
    request_hash    TEXT   NOT NULL,
    response_status INT,
    response_body   JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (patient_id, key)
);

CREATE TABLE IF NOT EXISTS outbox (
    id           BIGSERIAL PRIMARY KEY,
    event_id     UUID  NOT NULL UNIQUE,
    event_type   TEXT  NOT NULL,
    payload      JSONB NOT NULL,
    request_id   TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS outbox_unpublished_idx ON outbox (id) WHERE published_at IS NULL;

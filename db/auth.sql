-- Схема базы auth_db (сервис auth-service).
-- Применяется сервисом при старте под advisory lock; скрипт идемпотентен (IF NOT EXISTS).

CREATE TABLE IF NOT EXISTS users (
    id            BIGSERIAL PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    full_name     TEXT NOT NULL,
    phone         TEXT,
    role          TEXT NOT NULL DEFAULT 'patient' CHECK (role IN ('patient', 'admin')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Схема базы catalog_db (сервис catalog-service).
-- Применяется сервисом при старте под advisory lock; скрипт идемпотентен (IF NOT EXISTS).

CREATE TABLE IF NOT EXISTS specialties (
    id   SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS clinics (
    id      SERIAL PRIMARY KEY,
    name    TEXT NOT NULL UNIQUE,
    address TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS doctors (
    id               SERIAL PRIMARY KEY,
    full_name        TEXT NOT NULL,
    specialty_id     INT  NOT NULL REFERENCES specialties(id),
    clinic_id        INT  NOT NULL REFERENCES clinics(id),
    experience_years INT  NOT NULL DEFAULT 0 CHECK (experience_years >= 0),
    is_active        BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS doctors_specialty_idx ON doctors (specialty_id);

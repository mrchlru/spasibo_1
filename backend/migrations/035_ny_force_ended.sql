-- Жёсткое завершение новогоднего ивента: без 14-дневной плашки и без кнопки в профиле.
ALTER TABLE ny_event_settings
    ADD COLUMN IF NOT EXISTS force_ended BOOLEAN NOT NULL DEFAULT FALSE;

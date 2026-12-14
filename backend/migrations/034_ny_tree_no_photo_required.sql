-- Миграция: ёлка без обязательного фото участника
-- Дата: 2026-12-09

ALTER TABLE ny_participants
    ALTER COLUMN photo_key DROP NOT NULL;

ALTER TABLE ny_participants
    ALTER COLUMN photo_uploaded_at DROP NOT NULL;

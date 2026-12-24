-- Фиксируем списанные спасибки в момент покупки.
ALTER TABLE purchases
    ADD COLUMN IF NOT EXISTS price_paid INTEGER NULL;

ALTER TABLE notification_channel_routes ADD COLUMN telegram_calendar_lead_minutes INTEGER
    CHECK (telegram_calendar_lead_minutes IN (0, 5, 15, 30, 60));

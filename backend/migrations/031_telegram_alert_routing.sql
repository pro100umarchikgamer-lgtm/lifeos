CREATE TABLE IF NOT EXISTS notification_channel_routes (
    user_id TEXT PRIMARY KEY REFERENCES inbox_settings(user_id) ON DELETE CASCADE,
    tasks TEXT NOT NULL CHECK (tasks IN ('web','telegram','both','off')),
    calendar TEXT NOT NULL CHECK (calendar IN ('web','telegram','both','off')),
    finances TEXT NOT NULL CHECK (finances IN ('web','telegram','both','off')),
    enabled_at BIGINT NOT NULL,
    scanned_until BIGINT NOT NULL,
    budget_scanned_at BIGINT NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS telegram_alert_consents (
    user_id TEXT PRIMARY KEY REFERENCES telegram_pilot_links(user_id) ON DELETE CASCADE,
    since_at BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS telegram_alert_queue (
    user_id TEXT NOT NULL REFERENCES telegram_alert_consents(user_id) ON DELETE CASCADE,
    category TEXT NOT NULL CHECK (category IN ('tasks','calendar','finances')),
    source_id TEXT NOT NULL,
    revision BIGINT NOT NULL,
    occurrence BIGINT NOT NULL,
    expires_at BIGINT NOT NULL,
    next_attempt BIGINT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL CHECK (state IN ('queued','sent','failed','cancelled')),
    PRIMARY KEY (user_id,category,source_id,occurrence)
);

CREATE INDEX IF NOT EXISTS telegram_alert_due ON telegram_alert_queue(state,next_attempt);

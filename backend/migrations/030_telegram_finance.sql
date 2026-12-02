CREATE TABLE IF NOT EXISTS telegram_finance_settings (
    user_id TEXT PRIMARY KEY REFERENCES telegram_pilot_links(user_id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('quick','detailed')),
    automatic INTEGER NOT NULL CHECK (automatic IN (0,1)),
    default_account TEXT,
    payment_accounts TEXT NOT NULL,
    timezone TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telegram_finance_drafts (
    user_id TEXT PRIMARY KEY REFERENCES telegram_finance_settings(user_id) ON DELETE CASCADE,
    id TEXT NOT NULL UNIQUE,
    source_digest TEXT NOT NULL,
    expires_at BIGINT NOT NULL,
    revision BIGINT NOT NULL,
    payload BYTEA NOT NULL
);

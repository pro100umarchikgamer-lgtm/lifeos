-- A proof remains consumed through logout, unlink, and account erasure.
-- Clearing either reference removes that launch's authority immediately.
CREATE TABLE IF NOT EXISTS telegram_mini_launches (
    digest TEXT PRIMARY KEY,
    session_hash TEXT UNIQUE REFERENCES web_sessions(hash) ON DELETE SET NULL,
    user_id TEXT REFERENCES telegram_pilot_links(user_id) ON DELETE SET NULL,
    expires_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS telegram_mini_expiry ON telegram_mini_launches(expires_at);
CREATE INDEX IF NOT EXISTS telegram_mini_link ON telegram_mini_launches(user_id);

CREATE TABLE IF NOT EXISTS telegram_pilot_links (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    device_id TEXT NOT NULL REFERENCES devices(id),
    bot_name TEXT NOT NULL,
    sender_id BIGINT NOT NULL,
    linked_at BIGINT NOT NULL,
    locale TEXT NOT NULL,
    UNIQUE (bot_name, sender_id)
);

CREATE TABLE IF NOT EXISTS telegram_pilot_invites (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    session_hash TEXT NOT NULL REFERENCES web_sessions(hash) ON DELETE CASCADE,
    bot_name TEXT NOT NULL,
    digest TEXT NOT NULL UNIQUE,
    expires_at BIGINT NOT NULL,
    locale TEXT NOT NULL,
    sender_id BIGINT,
    claim_update BIGINT,
    attempts BIGINT NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
    UNIQUE (bot_name, sender_id)
);

-- Idempotency survives unlink and account erasure. No title, account or chat ID.
CREATE TABLE IF NOT EXISTS telegram_pilot_receipts (
    digest TEXT PRIMARY KEY,
    reply TEXT NOT NULL,
    locale TEXT NOT NULL
);

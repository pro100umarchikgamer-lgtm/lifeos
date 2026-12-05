-- Independent grants, scoped to the lifetime of the verified chat link.
CREATE TABLE IF NOT EXISTS telegram_chat_access (
    user_id TEXT PRIMARY KEY REFERENCES telegram_pilot_links(user_id) ON DELETE CASCADE,
    planning_key TEXT,
    finance_key TEXT,
    CHECK (planning_key IS NOT NULL OR finance_key IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS telegram_login_identities (
    client_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    user_id TEXT NOT NULL UNIQUE REFERENCES account_credentials(user_id) ON DELETE CASCADE,
    PRIMARY KEY (client_id, subject)
);

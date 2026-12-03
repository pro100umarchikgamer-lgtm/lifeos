-- Empty until the first approved transition to paid access.
CREATE TABLE IF NOT EXISTS family_billing_cutoff (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    activated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS family_legacy_workspaces (
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    cutoff INTEGER NOT NULL REFERENCES family_billing_cutoff(singleton) CHECK (cutoff=1)
);

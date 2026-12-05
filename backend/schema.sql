PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS account_erasure_ledger(user_id TEXT PRIMARY KEY,erased_at BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,salt TEXT NOT NULL,verified INTEGER NOT NULL DEFAULT 0,created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS verification(hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY,name TEXT NOT NULL,creator_id TEXT NOT NULL REFERENCES users(id),kind TEXT NOT NULL CHECK(kind IN ('personal','family')),revision INTEGER NOT NULL DEFAULT 1,dissolved INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS memberships(workspace_id TEXT NOT NULL REFERENCES workspaces(id),user_id TEXT NOT NULL REFERENCES users(id),role TEXT NOT NULL CHECK(role IN ('parent','adult','child','owner')),profile_id TEXT,revision INTEGER NOT NULL DEFAULT 1,active INTEGER NOT NULL DEFAULT 1,PRIMARY KEY(workspace_id,user_id));
CREATE TABLE IF NOT EXISTS profiles(id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL REFERENCES workspaces(id),name TEXT NOT NULL,permissions TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 1,archived INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS invitations(hash TEXT PRIMARY KEY,workspace_id TEXT NOT NULL REFERENCES workspaces(id),email TEXT NOT NULL,role TEXT NOT NULL,profile_id TEXT REFERENCES profiles(id),issued_by TEXT NOT NULL REFERENCES users(id),expires_at INTEGER NOT NULL,used_by TEXT);
CREATE TABLE IF NOT EXISTS parent_changes(id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL REFERENCES workspaces(id),target_id TEXT NOT NULL,new_role TEXT NOT NULL,requested_by TEXT NOT NULL,approved_by TEXT,revision INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL REFERENCES workspaces(id),owner_id TEXT NOT NULL REFERENCES users(id),kind TEXT NOT NULL,visibility TEXT NOT NULL CHECK(visibility IN ('private','shared')),audience TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 1,deleted INTEGER NOT NULL DEFAULT 0,seq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS erased_financial_stubs(record_id TEXT PRIMARY KEY REFERENCES records(id),erased_at BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY REFERENCES records(id),title TEXT NOT NULL,completed INTEGER NOT NULL,assignment TEXT NOT NULL,assignees TEXT NOT NULL,review INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY REFERENCES records(id),body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY REFERENCES records(id),name TEXT NOT NULL,currency TEXT NOT NULL,opening_minor INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS transactions(id TEXT PRIMARY KEY REFERENCES records(id),kind TEXT NOT NULL,amount_minor INTEGER NOT NULL,currency TEXT NOT NULL,date TEXT NOT NULL,label TEXT NOT NULL,account_id TEXT,category TEXT CHECK(category IS NULL OR category IN ('food','transport','shopping','housing','health','leisure','education','transfers','other')));
CREATE TABLE IF NOT EXISTS transfers(id TEXT PRIMARY KEY REFERENCES records(id),from_id TEXT NOT NULL,to_id TEXT NOT NULL,sent_minor INTEGER NOT NULL,received_minor INTEGER NOT NULL,date TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS budgets(id TEXT PRIMARY KEY REFERENCES records(id),name TEXT NOT NULL,currency TEXT NOT NULL,limit_minor INTEGER NOT NULL,period TEXT NOT NULL,start_on TEXT NOT NULL,end_on TEXT,rollover TEXT NOT NULL,participants TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY REFERENCES records(id),title TEXT NOT NULL,schedule TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shopping(id TEXT PRIMARY KEY REFERENCES records(id),name TEXT NOT NULL,items TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY REFERENCES records(id),profile_id TEXT NOT NULL REFERENCES profiles(id),amount_minor INTEGER NOT NULL,currency TEXT NOT NULL,label TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'pending',movement_id TEXT REFERENCES records(id));
CREATE TABLE IF NOT EXISTS grants(record_id TEXT NOT NULL REFERENCES records(id),user_id TEXT NOT NULL REFERENCES users(id),can_edit INTEGER NOT NULL,PRIMARY KEY(record_id,user_id));
CREATE TABLE IF NOT EXISTS operations(user_id TEXT NOT NULL REFERENCES users(id),id TEXT NOT NULL,digest TEXT NOT NULL,result TEXT NOT NULL,PRIMARY KEY(user_id,id));
CREATE TABLE IF NOT EXISTS changes(seq INTEGER PRIMARY KEY AUTOINCREMENT,workspace_id TEXT NOT NULL REFERENCES workspaces(id),record_id TEXT,actor_id TEXT NOT NULL,operation_id TEXT NOT NULL,kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS auth_limits(key TEXT PRIMARY KEY,count INTEGER NOT NULL,until_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS scoped_records ON records(workspace_id,seq);
CREATE TABLE IF NOT EXISTS task_progress(task_id TEXT NOT NULL REFERENCES tasks(id),profile_id TEXT NOT NULL REFERENCES profiles(id),completed INTEGER NOT NULL DEFAULT 0,approved INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(task_id,profile_id));
CREATE TABLE IF NOT EXISTS password_recovery(hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS account_state(user_id TEXT PRIMARY KEY REFERENCES users(id),disabled_until BIGINT NOT NULL DEFAULT 0,deleted_at BIGINT NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),family_id TEXT NOT NULL UNIQUE,label TEXT NOT NULL,created_at BIGINT NOT NULL,last_seen_at BIGINT NOT NULL,revoked_at BIGINT NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS session_devices(hash TEXT PRIMARY KEY REFERENCES sessions(hash) ON DELETE CASCADE,device_id TEXT NOT NULL REFERENCES devices(id));
CREATE TABLE IF NOT EXISTS refresh_tokens(hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),device_id TEXT NOT NULL REFERENCES devices(id),family_id TEXT NOT NULL,expires_at BIGINT NOT NULL,used_at BIGINT NOT NULL DEFAULT 0,revoked_at BIGINT NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS device_user_active ON devices(user_id,revoked_at);
CREATE INDEX IF NOT EXISTS refresh_family ON refresh_tokens(family_id);
CREATE TABLE IF NOT EXISTS staff(id TEXT PRIMARY KEY,user_id TEXT NOT NULL UNIQUE REFERENCES users(id),roles TEXT NOT NULL,mfa_secret BYTEA NOT NULL,last_counter BIGINT NOT NULL DEFAULT -1,active BIGINT NOT NULL DEFAULT 1,revision BIGINT NOT NULL DEFAULT 1,created_at BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS control_sessions(hash TEXT PRIMARY KEY,staff_id TEXT NOT NULL REFERENCES staff(id),created_at BIGINT NOT NULL,last_seen_at BIGINT NOT NULL,expires_at BIGINT NOT NULL,agent_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS staff_invitations(hash TEXT PRIMARY KEY,email TEXT NOT NULL,roles TEXT NOT NULL,issued_by TEXT NOT NULL REFERENCES staff(id),expires_at BIGINT NOT NULL,used_at BIGINT NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS staff_recovery(hash TEXT PRIMARY KEY,staff_id TEXT NOT NULL REFERENCES staff(id),used_at BIGINT NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS control_audit(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT NOT NULL UNIQUE,actor_id TEXT NOT NULL,subject_id TEXT,action TEXT NOT NULL,before_value TEXT NOT NULL,after_value TEXT NOT NULL,reason TEXT NOT NULL,created_at BIGINT NOT NULL,request_id TEXT NOT NULL,previous_hash TEXT NOT NULL,entry_hash TEXT NOT NULL,format_version BIGINT NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS control_audit_notes(entry_id TEXT PRIMARY KEY REFERENCES control_audit(id),subject_id TEXT,actor_id TEXT NOT NULL,note BYTEA NOT NULL,expires_at BIGINT NOT NULL);
CREATE INDEX IF NOT EXISTS control_audit_notes_expiry ON control_audit_notes(expires_at);
CREATE TABLE IF NOT EXISTS plan_catalog(version BIGINT PRIMARY KEY,body TEXT NOT NULL,created_at BIGINT NOT NULL,actor_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entitlement_grants(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),tier TEXT NOT NULL CHECK(tier IN ('Plus','Premium')),source TEXT NOT NULL CHECK(source IN ('manual','promo')),starts_at BIGINT NOT NULL,valid_until BIGINT,revoked_at BIGINT NOT NULL DEFAULT 0,reason TEXT NOT NULL,actor_id TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS user_grants ON entitlement_grants(user_id,revoked_at,valid_until);
CREATE TABLE IF NOT EXISTS entitlement_overrides(user_id TEXT NOT NULL REFERENCES users(id),feature TEXT NOT NULL,enabled BIGINT NOT NULL,valid_until BIGINT,reason TEXT NOT NULL,actor_id TEXT NOT NULL,PRIMARY KEY(user_id,feature));
CREATE TABLE IF NOT EXISTS provider_purchases(source TEXT NOT NULL,reference_hash TEXT NOT NULL,user_id TEXT NOT NULL REFERENCES users(id),product_id TEXT NOT NULL,tier TEXT NOT NULL CHECK(tier IN ('Plus','Premium')),state TEXT NOT NULL,valid_until BIGINT NOT NULL,revision BIGINT NOT NULL,trial_until BIGINT,updated_at BIGINT NOT NULL,PRIMARY KEY(source,reference_hash));
CREATE TABLE IF NOT EXISTS provider_events(source TEXT NOT NULL,event_id TEXT NOT NULL,digest TEXT NOT NULL,reference_hash TEXT NOT NULL,received_at BIGINT NOT NULL,result TEXT NOT NULL,PRIMARY KEY(source,event_id));
CREATE TABLE IF NOT EXISTS service_holds(user_id TEXT NOT NULL REFERENCES users(id),service TEXT NOT NULL,until_at BIGINT NOT NULL,reason TEXT NOT NULL,actor_id TEXT NOT NULL,PRIMARY KEY(user_id,service));
CREATE TABLE IF NOT EXISTS support_tickets(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),category TEXT NOT NULL,subject TEXT NOT NULL,state TEXT NOT NULL,priority TEXT NOT NULL,created_at BIGINT NOT NULL,updated_at BIGINT NOT NULL,email_notify BIGINT NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS support_messages(id TEXT PRIMARY KEY,ticket_id TEXT NOT NULL REFERENCES support_tickets(id),actor_id TEXT NOT NULL,is_staff BIGINT NOT NULL,body TEXT NOT NULL,created_at BIGINT NOT NULL);
CREATE INDEX IF NOT EXISTS support_user ON support_tickets(user_id,updated_at);
CREATE TABLE IF NOT EXISTS feature_flags(name TEXT PRIMARY KEY,body TEXT NOT NULL,revision BIGINT NOT NULL,actor_id TEXT NOT NULL,updated_at BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS flag_proposals(id TEXT PRIMARY KEY,actor_id TEXT NOT NULL,body TEXT NOT NULL,digest TEXT NOT NULL,expires_at BIGINT NOT NULL,used_at BIGINT NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS web_sessions(hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),device_id TEXT NOT NULL REFERENCES devices(id),created_at BIGINT NOT NULL,last_seen_at BIGINT NOT NULL,expires_at BIGINT NOT NULL,agent_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS email_changes(hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),email TEXT NOT NULL,expires_at BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS deletion_jobs(id TEXT PRIMARY KEY,user_id TEXT NOT NULL UNIQUE REFERENCES users(id),requested_at BIGINT NOT NULL,due_at BIGINT NOT NULL,state TEXT NOT NULL,last_error TEXT);
CREATE TABLE IF NOT EXISTS ownership_transfers(id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL REFERENCES workspaces(id),from_id TEXT NOT NULL REFERENCES users(id),to_id TEXT NOT NULL REFERENCES users(id),expires_at BIGINT NOT NULL,accepted_at BIGINT NOT NULL DEFAULT 0);

CREATE TRIGGER IF NOT EXISTS control_audit_no_update BEFORE UPDATE ON control_audit BEGIN SELECT RAISE(ABORT,'control_audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS control_audit_no_delete BEFORE DELETE ON control_audit BEGIN SELECT RAISE(ABORT,'control_audit is append-only'); END;
CREATE TABLE IF NOT EXISTS account_mfa(user_id TEXT PRIMARY KEY REFERENCES users(id),secret BYTEA NOT NULL,last_counter BIGINT NOT NULL DEFAULT -1);
CREATE TABLE IF NOT EXISTS account_recovery(hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),used_at BIGINT NOT NULL DEFAULT 0);


CREATE TABLE IF NOT EXISTS early_access (
 id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE,
 state TEXT NOT NULL CHECK(state IN ('unverified','pending','approved','rejected','cancelled')),
 created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
 consent_version TEXT NOT NULL, verified_at BIGINT NOT NULL DEFAULT 0,
 verification_hash TEXT, verification_until BIGINT NOT NULL DEFAULT 0,
 management_hash TEXT, management_until BIGINT NOT NULL DEFAULT 0,
 invitation_hash TEXT, invitation_until BIGINT NOT NULL DEFAULT 0,
 revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS early_access_queue ON early_access(state,created_at,id);

CREATE TABLE IF NOT EXISTS early_access_limits (key TEXT PRIMARY KEY, count INTEGER NOT NULL, until_at BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS owner_setup (
 hash TEXT PRIMARY KEY, email TEXT NOT NULL, expires_at BIGINT NOT NULL,
 used_at BIGINT NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS login_challenges(hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),scope TEXT NOT NULL,agent_hash TEXT NOT NULL,credential_version TEXT NOT NULL,expires_at BIGINT NOT NULL,attempts BIGINT NOT NULL DEFAULT 0,used_at BIGINT NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS google_identities (
 subject TEXT PRIMARY KEY, user_id TEXT NOT NULL UNIQUE REFERENCES users(id),
 created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS account_credentials (
 user_id TEXT PRIMARY KEY REFERENCES users(id), has_password BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS account_reauth_grants(hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),auth_hash TEXT NOT NULL,credential_version TEXT NOT NULL,expires_at BIGINT NOT NULL);
CREATE INDEX IF NOT EXISTS account_reauth_expiry ON account_reauth_grants(expires_at);
CREATE TABLE IF NOT EXISTS oauth_challenges (
 hash TEXT PRIMARY KEY, client TEXT NOT NULL, agent_hash TEXT NOT NULL,
 binding_hash TEXT NOT NULL, payload BYTEA NOT NULL,
 user_id TEXT REFERENCES users(id), expires_at BIGINT NOT NULL,
 used_at BIGINT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS oauth_challenges_expiry ON oauth_challenges(expires_at);

CREATE TABLE IF NOT EXISTS oauth_web_results (
 hash TEXT PRIMARY KEY, agent_hash TEXT NOT NULL, binding_hash TEXT NOT NULL,
 payload BYTEA NOT NULL, expires_at BIGINT NOT NULL
);
-- Additive, opt-in Web Push. Provider endpoints/keys and queued content are encrypted.
CREATE TABLE IF NOT EXISTS web_push_keys (
 id TEXT PRIMARY KEY CHECK(id='v1'), secret BYTEA NOT NULL,
 public_key TEXT NOT NULL, created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS web_push_subscriptions (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
 device_id TEXT NOT NULL REFERENCES devices(id), endpoint_hash TEXT NOT NULL,
 secret BYTEA NOT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
 enabled BIGINT NOT NULL CHECK(enabled IN (0,1)), lead_minutes BIGINT NOT NULL CHECK(lead_minutes IN (5,15,30,60)),
 priority TEXT NOT NULL CHECK(priority IN ('high','normal')), timezone TEXT NOT NULL, error_code TEXT,
 scanned_until BIGINT NOT NULL DEFAULT 0,
 enabled_at BIGINT NOT NULL DEFAULT 0,
 UNIQUE(user_id,device_id,endpoint_hash)
);
CREATE INDEX IF NOT EXISTS web_push_active ON web_push_subscriptions(enabled,id);
CREATE TABLE IF NOT EXISTS web_push_deliveries (
 id TEXT PRIMARY KEY, subscription_id TEXT NOT NULL REFERENCES web_push_subscriptions(id) ON DELETE CASCADE,
 event_id TEXT REFERENCES records(id), event_revision BIGINT, occurrence_at BIGINT,
 created_at BIGINT NOT NULL, state TEXT NOT NULL CHECK(state IN ('queued','sending','accepted','displayed','suppressed','failed','cancelled')),
 attempts BIGINT NOT NULL DEFAULT 0, next_attempt BIGINT NOT NULL, leased_until BIGINT NOT NULL DEFAULT 0,
 expires_at BIGINT NOT NULL, payload BYTEA NOT NULL, receipt_hash TEXT NOT NULL,
 accepted_at BIGINT, displayed_at BIGINT, error_code TEXT,
 UNIQUE(subscription_id,event_id,occurrence_at)
);
CREATE INDEX IF NOT EXISTS web_push_queue ON web_push_deliveries(state,next_attempt,leased_until);
CREATE INDEX IF NOT EXISTS web_push_subscription_history ON web_push_deliveries(subscription_id,created_at);

-- Account-scoped history. No push provider, delivery or auth tables are replaced.
CREATE TABLE IF NOT EXISTS inbox_notifications (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
 source_key TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('reminder','test')),
 title TEXT NOT NULL, body TEXT NOT NULL, link TEXT NOT NULL DEFAULT '',
 created_at BIGINT NOT NULL, starts_at BIGINT NOT NULL, expires_at BIGINT NOT NULL,
 read_at BIGINT NOT NULL DEFAULT 0, dismissed_at BIGINT NOT NULL DEFAULT 0,
 presented_at BIGINT NOT NULL DEFAULT 0,
 UNIQUE(user_id,source_key)
);
CREATE INDEX IF NOT EXISTS inbox_user_history ON inbox_notifications(user_id,created_at,id);
CREATE TABLE IF NOT EXISTS announcements (
 id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,
 presentation TEXT NOT NULL CHECK(presentation IN ('inbox','banner','fullscreen')),
 audience TEXT NOT NULL CHECK(audience IN ('users','all')),
 link TEXT NOT NULL DEFAULT '', starts_at BIGINT NOT NULL, expires_at BIGINT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('draft','published','cancelled')),
 revision BIGINT NOT NULL DEFAULT 1, created_at BIGINT NOT NULL,
 published_at BIGINT NOT NULL DEFAULT 0, cancelled_at BIGINT NOT NULL DEFAULT 0,
 created_by TEXT NOT NULL REFERENCES staff(id)
);
CREATE INDEX IF NOT EXISTS announcement_history ON announcements(state,published_at,id);
-- Draft users audiences are explicit. All audiences are frozen by INSERT SELECT
-- at publication so later signups/verification never receive an older campaign.
CREATE TABLE IF NOT EXISTS announcement_recipients (
 announcement_id TEXT NOT NULL REFERENCES announcements(id) ON DELETE CASCADE,
 user_id TEXT NOT NULL REFERENCES users(id), PRIMARY KEY(announcement_id,user_id)
);
CREATE INDEX IF NOT EXISTS announcement_recipient_user ON announcement_recipients(user_id,announcement_id);
CREATE TABLE IF NOT EXISTS announcement_states (
 announcement_id TEXT NOT NULL REFERENCES announcements(id) ON DELETE CASCADE,
 user_id TEXT NOT NULL REFERENCES users(id), read_at BIGINT NOT NULL DEFAULT 0,
 dismissed_at BIGINT NOT NULL DEFAULT 0, presented_at BIGINT NOT NULL DEFAULT 0,
 PRIMARY KEY(announcement_id,user_id)
);

-- Optional read-only budget alerts evaluated on inbox refresh, without push.
CREATE TABLE IF NOT EXISTS inbox_settings (
 user_id TEXT PRIMARY KEY REFERENCES users(id),
 budget_enabled BIGINT NOT NULL DEFAULT 0 CHECK(budget_enabled IN (0,1)),
 budget_thresholds TEXT NOT NULL DEFAULT '[50,80,100]', timezone TEXT NOT NULL DEFAULT 'UTC'
);
CREATE TABLE IF NOT EXISTS budget_inbox_notifications (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), source_key TEXT NOT NULL,
 title TEXT NOT NULL, body TEXT NOT NULL, link TEXT NOT NULL DEFAULT '',
 created_at BIGINT NOT NULL, starts_at BIGINT NOT NULL, expires_at BIGINT NOT NULL,
 read_at BIGINT NOT NULL DEFAULT 0, dismissed_at BIGINT NOT NULL DEFAULT 0,
 presented_at BIGINT NOT NULL DEFAULT 0, UNIQUE(user_id,source_key)
);
CREATE INDEX IF NOT EXISTS budget_inbox_user_history ON budget_inbox_notifications(user_id,created_at,id);

CREATE TABLE IF NOT EXISTS control_handoffs (
 hash TEXT PRIMARY KEY,
 parent_hash TEXT NOT NULL REFERENCES web_sessions(hash) ON DELETE CASCADE,
 agent_hash TEXT NOT NULL,
 expires_at BIGINT NOT NULL,
 used_at BIGINT NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS control_admissions (
 hash TEXT PRIMARY KEY,
 parent_hash TEXT NOT NULL REFERENCES web_sessions(hash) ON DELETE CASCADE,
 agent_hash TEXT NOT NULL,
 expires_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS control_handoffs_expiry ON control_handoffs(expires_at);
CREATE INDEX IF NOT EXISTS control_admissions_expiry ON control_admissions(expires_at);

-- Dedup metadata outlives capped visible history through the budget period.
CREATE TABLE IF NOT EXISTS budget_inbox_sources (
 user_id TEXT NOT NULL REFERENCES users(id), source_key TEXT NOT NULL,
 expires_at BIGINT NOT NULL, PRIMARY KEY(user_id,source_key)
);
CREATE INDEX IF NOT EXISTS budget_inbox_source_expiry ON budget_inbox_sources(user_id,expires_at);

CREATE TABLE IF NOT EXISTS record_recovery_requests (
 id TEXT PRIMARY KEY,
 user_id TEXT NOT NULL REFERENCES users(id),
 workspace_id TEXT NOT NULL REFERENCES workspaces(id),
 record_id TEXT NOT NULL REFERENCES records(id),
 kind TEXT NOT NULL,
 record_revision BIGINT NOT NULL,
 consent_hash TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('pending','approved','rejected','cancelled','completed')),
 revision BIGINT NOT NULL DEFAULT 1,
 created_at BIGINT NOT NULL,
 expires_at BIGINT NOT NULL,
 approved_at BIGINT NOT NULL DEFAULT 0,
 approved_by TEXT,
 completed_at BIGINT NOT NULL DEFAULT 0,
 decision_reason TEXT NOT NULL DEFAULT '',
 grant_hash TEXT NOT NULL DEFAULT '',
 grant_expires_at BIGINT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS record_recovery_user ON record_recovery_requests(user_id,created_at,id);
CREATE INDEX IF NOT EXISTS record_recovery_queue ON record_recovery_requests(created_at,id);

CREATE TABLE IF NOT EXISTS referral_codes (
 user_id TEXT PRIMARY KEY REFERENCES users(id), code TEXT NOT NULL UNIQUE,
 created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS referral_aliases (
 user_id TEXT PRIMARY KEY REFERENCES users(id), display_name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS referral_attributions (
 invitee_id TEXT PRIMARY KEY REFERENCES users(id),
 referrer_id TEXT REFERENCES users(id), confirmed_at BIGINT NOT NULL,
 CHECK(referrer_id IS NULL OR referrer_id<>invitee_id)
);
CREATE INDEX IF NOT EXISTS referral_referrer ON referral_attributions(referrer_id,confirmed_at,invitee_id);

CREATE TABLE IF NOT EXISTS task_reminders (
 task_id TEXT PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
 revision INTEGER NOT NULL CHECK(revision>0), schedule TEXT,
 reminder INTEGER NOT NULL CHECK(reminder IN(0,1)), updated_at INTEGER NOT NULL,
 updated_by TEXT NOT NULL REFERENCES users(id), CHECK(reminder=0 OR schedule IS NOT NULL)
);

-- Personal display order only: opaque live record IDs, never finance payloads.
CREATE TABLE IF NOT EXISTS user_layout_preferences (
 user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
 kind TEXT NOT NULL CHECK(kind IN ('account','budget')),
 order_ids TEXT NOT NULL DEFAULT '[]',
 revision BIGINT NOT NULL CHECK(revision>0),
 PRIMARY KEY(user_id,workspace_id,kind)
);

CREATE TABLE IF NOT EXISTS record_erasure_ledger (
 record_id TEXT PRIMARY KEY, erased_at BIGINT NOT NULL CHECK(erased_at>0)
);
CREATE TABLE IF NOT EXISTS record_erasure_intents (
 record_id TEXT PRIMARY KEY REFERENCES records(id),
 user_id TEXT NOT NULL REFERENCES users(id), operation_id TEXT NOT NULL,
 record_revision BIGINT NOT NULL CHECK(record_revision>0), consent_hash TEXT NOT NULL,
 erased_at BIGINT NOT NULL CHECK(erased_at>0), operation_digest TEXT NOT NULL,
 UNIQUE(user_id,operation_id)
);

-- Optional account metadata; never inferred from private workspace records.
CREATE TABLE IF NOT EXISTS account_identity (
 user_id TEXT PRIMARY KEY REFERENCES users(id), display_name TEXT NOT NULL,
 search_name TEXT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS staff_permission_restrictions (
 staff_id TEXT NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
 permission TEXT NOT NULL, PRIMARY KEY(staff_id,permission)
);
CREATE TABLE IF NOT EXISTS staff_invitation_restrictions (
 invitation_hash TEXT NOT NULL REFERENCES staff_invitations(hash) ON DELETE CASCADE,
 permission TEXT NOT NULL, PRIMARY KEY(invitation_hash,permission)
);
CREATE TABLE IF NOT EXISTS support_recovery_cases (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
 ticket_id TEXT REFERENCES support_tickets(id),
 kind TEXT NOT NULL CHECK(kind IN ('access','records')),
 state TEXT NOT NULL CHECK(state IN ('waiting_owner','confirmed','closed','cancelled')),
 revision BIGINT NOT NULL DEFAULT 1, created_at BIGINT NOT NULL,
 expires_at BIGINT NOT NULL, confirmed_at BIGINT NOT NULL DEFAULT 0,
 updated_at BIGINT NOT NULL, created_by TEXT NOT NULL REFERENCES staff(id)
);
CREATE INDEX IF NOT EXISTS recovery_case_target ON support_recovery_cases(user_id,created_at,id);
CREATE INDEX IF NOT EXISTS recovery_case_queue ON support_recovery_cases(created_at,id);

-- Future cohorts are separate from the unchanged all/users audience snapshots.
CREATE TABLE IF NOT EXISTS announcement_targeting (
 announcement_id TEXT PRIMARY KEY REFERENCES announcements(id) ON DELETE CASCADE,
 mode TEXT NOT NULL CHECK(mode='newcomers'),
 no_expiry BIGINT NOT NULL DEFAULT 0 CHECK(no_expiry IN (0,1)),
 cohort_at BIGINT NOT NULL DEFAULT 0
);
-- Only existing accounts tied in the publication second need exact exclusions.
CREATE TABLE IF NOT EXISTS announcement_cohort_exclusions (
 announcement_id TEXT NOT NULL REFERENCES announcements(id) ON DELETE CASCADE,
 user_id TEXT NOT NULL REFERENCES users(id),
 PRIMARY KEY(announcement_id,user_id)
);
CREATE INDEX IF NOT EXISTS announcement_cohort_user ON announcement_cohort_exclusions(user_id,announcement_id);
-- Retain the consumed welcome after its campaign expires or is reclaimed.
CREATE TABLE IF NOT EXISTS newcomer_welcome_claims (
 user_id TEXT PRIMARY KEY REFERENCES users(id),
 announcement_id TEXT REFERENCES announcements(id) ON DELETE SET NULL,
 claimed_at BIGINT NOT NULL
);

CREATE INDEX IF NOT EXISTS users_created_history ON users(created_at,id);

CREATE INDEX IF NOT EXISTS newcomer_welcome_announcement ON newcomer_welcome_claims(announcement_id,user_id);

-- Control publishing: 026_public_pages.sql
CREATE TABLE IF NOT EXISTS public_page_revisions (
 page TEXT NOT NULL, locale TEXT NOT NULL, revision BIGINT NOT NULL CHECK(revision>0),
 source_generation TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('draft','published','restored')),
 from_revision BIGINT CHECK(from_revision>=0 AND from_revision<revision),
 content TEXT NOT NULL, created_at BIGINT NOT NULL,
 author_id TEXT NOT NULL REFERENCES staff(id),
 PRIMARY KEY(page,locale,revision)
);

CREATE TABLE IF NOT EXISTS public_page_states (
 page TEXT NOT NULL, locale TEXT NOT NULL, version BIGINT NOT NULL CHECK(version>0),
 draft_revision BIGINT CHECK(draft_revision>0 AND draft_revision<=version),
 published_revision BIGINT CHECK(published_revision>0 AND published_revision<=version),
 PRIMARY KEY(page,locale),
 FOREIGN KEY(page,locale,draft_revision) REFERENCES public_page_revisions(page,locale,revision),
 FOREIGN KEY(page,locale,published_revision) REFERENCES public_page_revisions(page,locale,revision)
);

CREATE TABLE IF NOT EXISTS public_page_media (
 id TEXT PRIMARY KEY, data BYTEA NOT NULL, mime TEXT NOT NULL CHECK(mime='image/webp'),
 width BIGINT NOT NULL CHECK(width>0), height BIGINT NOT NULL CHECK(height>0),
 created_at BIGINT NOT NULL, author_id TEXT NOT NULL REFERENCES staff(id)
);

CREATE TABLE IF NOT EXISTS public_page_revision_media (
 page TEXT NOT NULL, locale TEXT NOT NULL, revision BIGINT NOT NULL,
 media_id TEXT NOT NULL REFERENCES public_page_media(id),
 PRIMARY KEY(page,locale,revision,media_id),
 FOREIGN KEY(page,locale,revision) REFERENCES public_page_revisions(page,locale,revision)
);

CREATE INDEX IF NOT EXISTS public_page_media_visibility
 ON public_page_revision_media(media_id,page,locale,revision);


-- Control publishing: 027_android_releases.sql
CREATE TABLE IF NOT EXISTS android_releases (
 id TEXT PRIMARY KEY,
 state TEXT NOT NULL CHECK(state IN ('draft','uploaded','validated','rejected','published','cancelled')),
 revision BIGINT NOT NULL CHECK(revision>=1),
 bytes BIGINT, apk_sha256 TEXT, package_name TEXT, certificate_sha256 TEXT,
 version_name TEXT, version_code BIGINT, error TEXT,
 created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, published_at BIGINT,
 created_by TEXT NOT NULL REFERENCES staff(id)
);
CREATE INDEX IF NOT EXISTS android_release_history ON android_releases(state,updated_at,id);
CREATE UNIQUE INDEX IF NOT EXISTS android_published_version ON android_releases(version_code) WHERE state='published';
CREATE UNIQUE INDEX IF NOT EXISTS android_published_digest ON android_releases(apk_sha256) WHERE state='published';
CREATE TABLE IF NOT EXISTS android_release_current (
 singleton BIGINT PRIMARY KEY CHECK(singleton=1),
 release_id TEXT NOT NULL REFERENCES android_releases(id)
);
-- Committed cancellation survives a worker exit between DB commit and unlink.
CREATE TABLE IF NOT EXISTS android_release_cleanup (
 release_id TEXT PRIMARY KEY REFERENCES android_releases(id)
);

CREATE TABLE IF NOT EXISTS telegram_pilot_links (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    bot_id BIGINT NOT NULL,
    sender_id BIGINT NOT NULL,
    linked_at BIGINT NOT NULL,
    locale TEXT NOT NULL,
    UNIQUE (bot_id, sender_id)
);

CREATE TABLE IF NOT EXISTS telegram_pilot_invites (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    session_hash TEXT NOT NULL REFERENCES web_sessions(hash) ON DELETE CASCADE,
    bot_id BIGINT NOT NULL,
    digest TEXT NOT NULL UNIQUE,
    expires_at BIGINT NOT NULL,
    locale TEXT NOT NULL,
    sender_id BIGINT,
    claim_message_digest TEXT,
    attempts BIGINT NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
    UNIQUE (bot_id, sender_id)
);

-- Idempotency survives unlink and account erasure. No title, account or chat ID.
CREATE TABLE IF NOT EXISTS telegram_pilot_receipts (
    digest TEXT PRIMARY KEY,
    reply TEXT NOT NULL,
    locale TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telegram_login_identities (
    client_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    user_id TEXT NOT NULL UNIQUE REFERENCES account_credentials(user_id) ON DELETE CASCADE,
    PRIMARY KEY (client_id, subject)
);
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
CREATE TABLE IF NOT EXISTS notification_channel_routes (
    user_id TEXT PRIMARY KEY REFERENCES inbox_settings(user_id) ON DELETE CASCADE,
    tasks TEXT NOT NULL CHECK (tasks IN ('web','telegram','both','off')),
    calendar TEXT NOT NULL CHECK (calendar IN ('web','telegram','both','off')),
    finances TEXT NOT NULL CHECK (finances IN ('web','telegram','both','off')),
    enabled_at BIGINT NOT NULL,
    scanned_until BIGINT NOT NULL,
    budget_scanned_at BIGINT NOT NULL DEFAULT 0,
    telegram_calendar_lead_minutes INTEGER CHECK (telegram_calendar_lead_minutes IN (0, 5, 15, 30, 60))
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
-- Empty until the first approved transition to paid access.
CREATE TABLE IF NOT EXISTS family_billing_cutoff (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    activated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS family_legacy_workspaces (
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    cutoff INTEGER NOT NULL REFERENCES family_billing_cutoff(singleton) CHECK (cutoff=1)
);
-- Independent grants, scoped to the lifetime of the verified chat link.
CREATE TABLE IF NOT EXISTS telegram_chat_access (
    user_id TEXT PRIMARY KEY REFERENCES telegram_pilot_links(user_id) ON DELETE CASCADE,
    planning_key TEXT,
    finance_key TEXT,
    CHECK (planning_key IS NOT NULL OR finance_key IS NOT NULL)
);

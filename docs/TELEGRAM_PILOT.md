# Telegram pilot

## What a participant can do

During the open test, anyone with a verified active ULADIM account can connect Telegram for free. Participants will receive at least two months’ notice before the integration moves to the second subscription tier. Open **Profile → Notifications → Telegram** on the website, read the account access notice, create a link, and start the bot in its private chat. Copy the eight-digit code and enter it in the same ULADIM session that issued the link. The invite expires in ten minutes and permits five incorrect attempts. Creating a new link cancels the previous one. After confirmation, open ULADIM from the bot to enter the linked account directly.

After confirmation, send `/task <text>` in a new message. The worker writes a normal private task using the same validation, operation receipt and sync as Web. It requires exactly one active personal workspace owned by the user, regardless of the space displayed in Web. The reply links to ULADIM and omits the task title. Use **Disconnect Telegram** or `/disconnect` to unlink. Revoking the issuing device or all account sessions also unlinks it.

The integration uses the Telegram chat identifier and the submitted text to create the task. The task is stored as a ULADIM record. Telegram handles its own copy of the chat. Disconnecting removes the ULADIM binding and pending invite. Account erasure removes those associations. Opaque update digests and result categories remain to prevent replay. They contain no title, account ID or chat ID.

## Operator setup and rollback

1. Run the normal backend migrations through `033_telegram_mini_sessions.sql` before deploying the new API. The linking, finance, notification and Mini App tables all have SQLite parity for development. Keep PostgreSQL and existing restore safeguards in use.
2. Leave `TELEGRAM_PILOT_ENABLED=false` until release approval. Set `TELEGRAM_PILOT_BOT` to the public username without `@`, `TELEGRAM_PILOT_BOT_ID` to the immutable public numeric ID from `getMe`, and `TELEGRAM_PILOT_AUDIENCE=open` for the public test. For a restricted rollout, use the default `allowlist` audience and list exact account UUIDs in `TELEGRAM_PILOT_ALLOWLIST`. An empty allowlist in that mode disables the integration. Pass the same values to Web and the worker. Website registration has its own `REGISTRATION_MODE` setting.
3. Supply the worker-only `TELEGRAM_PILOT_TOKEN_FILE` path as a private, service-owned regular file, mode 0400 or 0600. The API container and clients need no bot token. Keep the file and its contents out of command-line arguments, source, logs and screenshots.
4. Run one supervised instance of `python -m backend.telegram_worker` with the same normal backend settings and restore journals as Web. It opens no port. It uses a separate PostgreSQL singleton lock and verifies both the immutable bot ID and the current bot username before polling. Configure the supervisor to avoid a restart loop after a permanent credential or poll conflict. An old webhook or second poller requires operator investigation.
5. The operator should run the release checks with an explicitly authorised isolated test account. A valid claim sets a localized private-chat menu button for the same HTTPS ULADIM app. No user ID, invite, task title or session credential is included in that URL.

For an immediate stop, shut down the worker and set the flag false in both processes before restarting Web. Existing tasks stay in the database. To require fresh consent after a rollback, remove only pilot bindings and invites under the same PostgreSQL mutation lock and keep the durable update receipts:

```sql
BEGIN;
SELECT pg_advisory_xact_lock(748934510);
DELETE FROM telegram_pilot_invites;
DELETE FROM telegram_pilot_links;
COMMIT;
```

These are operator rollback instructions for a stopped worker. A binary rollback can leave the additive tables present. Already acknowledged tasks remain ordinary sync records. Telegram controls retention of upstream messages, including the period it will queue updates while the worker is offline.

The optional [Compose override](../deploy/hostinger/compose.telegram-pilot.yaml) is merged
after the live stack's reviewed runtime overrides. Its worker profile is inactive
by default. Start the worker explicitly after applying migrations and reviewing
the merged configuration. Keep the provisioned API and mail erasure settings.
Account erasure always requires its independent journal and root ACK channel.
The default override also requires the independent record journal and root ACK
channel. Point its four erasure source variables at the existing host files and
ACK directories. Each ACK directory must supply its own root-owned `sync.sock`
and be traversable by UID 10001. Keep journal file permissions private. Use the
same resources as API and mail. The example paths do not provision files,
sockets or storage.

On a deployment where permanent record erasure has never been provisioned, a
reviewed, deployment-specific worker override may explicitly set
`RECORD_ERASURE_REQUIRED=false` and omit both record paths and their mounts.
Keep the account journal and ACK channel. The worker checks for any recorded
erasure or pending intent before reading its token or starting Telegram
transport. After provisioning record erasure, keep both record paths and
`RECORD_ERASURE_REQUIRED=true`, including on restores.

A root administrator places the bot token file under a root-controlled directory
and mounts the file read-only into the worker alone. The file itself must be
owned by UID 10001 with mode `0600` and must be a regular file. The worker has
its own egress network and exposes no ports. There is no automatic restart after
a terminal credential, privacy configuration, or bot conflict error.
Use the current stack's normal Compose file arguments followed by
`-f deploy/hostinger/compose.telegram-pilot.yaml` and validate with
`--profile telegram-pilot config --quiet` before enabling anything.

Durable message identity uses the numeric bot ID, private actor, message ID and
Telegram server timestamp. A message or `/disconnect` stamped in the same second
as web confirmation is ambiguous. The bot asks the user to wait a second and
send it again. Messages stamped before confirmation cannot act on the link.
The device FK in migration 028 cascades on deletion so the pre-pilot backend can
still delete a linked device during account erasure after an application rollback.

## Mini App Web parity

The bot’s menu and inline buttons open `/app?telegram=1` with the selected language and destination. Native Telegram and Telegram Web send signed launch data to the same customer API. ULADIM verifies Telegram’s production Ed25519 signature, the configured numeric bot ID and the launch timestamp, then resolves the signed numeric user ID through the active code-confirmed chat link. This uses the device that originally completed the site login and site confirmation. Enabling or disabling account MFA invalidates that link. Linking again requires a current ordinary authenticated session.

Each verified launch can be exchanged once. The Mini App holds its short-lived customer credential in memory and sends it only on customer API requests. The ordinary website keeps its existing Strict cookie and the Mini App uses the account selected by Telegram even if the browser is signed into a different ULADIM account. Closing and reopening from the bot supplies a fresh launch. Signing out of the Mini App ends that session. Disconnecting Telegram, revoking the linked device, or revoking all sessions invalidates previously opened Mini Apps. Existing credential and ownership checks still apply to protected actions. Staff access remains on the ordinary site.

Telegram Web can frame only the Mini App document. A first visit without a linked account leads to the ordinary website for setup. Google account management and Google-only deletion reauthentication also use the ordinary site. A separate browser cookie jar may require its own sign-in.

Older chat messages also contain plain `/app` links, which open the ordinary website. During the open beta, the website sign-in screen and a Mini App launch without usable Telegram proof offer “Open the Mini App in Telegram”. The link opens the bot via `start=uladim_open`. Start the bot if prompted, then tap its new Web App button. The bot also refreshes the chat menu for an active paired account. Opening a plain link never grants a Mini App session.

| Real Web surface | Mini App behavior | Automated evidence |
|---|---|---|
| Login and account session | The paired account opens directly. CSRF, account status, device revocation and sensitive-action checks remain active. | Signed synthetic launches, alternate browser account, concurrent exchange, logout, expiry, unlink/relink and MFA lifecycle. |
| Today and tasks | Same personal and selected space screens, editor, and write model. | Real task captured through the bot service appears after Web sync. Editor Back preserves a draft and allows explicit discard. |
| Calendar and notes | Same navigation, views and data. | Calendar opens, imported note is saved and visible. |
| Finance and statements | Same views, parser and review. Browser fallback leads to Operations. | CSV file chooser and preview, safe fallback URL. Existing Web tests cover exact ledger saves and retry. |
| Personal import | Same parser and sync. Browser fallback opens the import panel. | File chooser and saved synthetic text upload. |
| Family | Same permission checks and selected space. Chat capture ignores family selection. | Family screen, ordinary navigation and core tests that keep task writes out of family. |
| Profile, notifications and devices | Same account and settings. Finance and notification delivery each retain separate consent. | Original-session code confirmation, account-specific settings, native chat handoff and browser fallback. |
| Security and deletion | Same reauthentication and scope. Browser handoff for Google. | Security and deletion screens open without mutations. Google handoff carries no provider proof. |
| Viewport, safe area and close | Native insets are bounded visual hints. Back uses the app's dialog guards. | Native event simulation in Chromium and WebKit, keyboard geometry, safe areas, dirty editor Back and root close. |
| Files opened outside the WebView | Explicit browser fallback for imports. The OS determines which browser opens links. | Verify outgoing URLs are same-origin and omit Telegram data and credentials. |

The browser tests simulate Telegram window events and use loopback HTTPS. A real iPhone/iPad test remains necessary for the installed Telegram menu, Apple keyboard, native file/download UI and Safari selection. Browser-level 2FA and statement-save coverage uses the existing ULADIM suites.

```sh
python -m unittest backend.tests.test_telegram_pilot backend.tests.test_telegram_mini -v
python -m tool.check_telegram_pilot_browser --engine chromium
python -m tool.check_telegram_pilot_browser --engine webkit
```

For PostgreSQL test coverage, set `LIFEOS_TEST_DATABASE_URL` to an isolated database named `lifeos_test`. No Telegram account or secret is used by these tests.

## Optional Telegram Login for the Web

Telegram Login is a separate opt-in under **Profile → Security**. It is available
only to an existing verified ULADIM account with a working ULADIM password.
Connecting requires the password and the second factor when enabled. A
Google-only account can set a password using **Forgot password?** with its
existing verified email, then sign back in and connect Telegram. Telegram
sign-in is available from the public **Sign in** page and from the Web app.
When required, the Telegram MFA challenge is usable only with the active
Telegram Login configuration.
Disconnecting Telegram Login requires reauthentication, removes the provider
association, and signs out the existing sessions.

The callback to register for this Web origin is
`https://getuladim.space/account/api/telegram-login/callback`. Set the two
`TELEGRAM_LOGIN_CLIENT_*` values only on the API. Use the OIDC pair issued for the
approved redirect URL. Empty values keep Telegram Login disabled. The worker
still receives its Bot API token through its separate file.

For a private linking preview, set `TELEGRAM_LOGIN_PREVIEW_USER_ID` on the API
to the canonical UUID of one verified ULADIM account. The selected account can
link and unlink in **Profile → Security**. The public Telegram sign-in button
and sign-in endpoints remain disabled until this preview setting is removed.

To open ordinary website sign-in, keep the same OIDC client ID and secret on
the API and clear `TELEGRAM_LOGIN_PREVIEW_USER_ID`. Existing links use that
client ID and the Telegram subject in both modes. Keep these records in place.
Unfinished preview authorizations expire and users can start the flow again.
In BotFather, the registered redirect must exactly match the callback above
and the signing algorithm must be RS256. The public account configuration
then reports `telegram_login_enabled: true`. A linked user who has enabled
two-factor authentication still completes their second factor before getting
a website session. An unlinked user signs in by an existing method and enables
Telegram under **Profile → Security**. Matching email or phone information
does not link accounts. Restore the original preview UUID to restrict access
again if the provider check fails.

The server requests only `openid`, verifies the signed provider subject,
consumes one-use state with PKCE and nonce, and checks that the original Web
session can still link an identity. The browser OIDC flow identifies its user by the verified provider subject. The separate Mini App exchange verifies Telegram’s signed launch data and the existing chat link. An ordinary browser opened for account setup or Google-specific actions uses the website’s own sign-in session.

Run `python3 -m unittest backend.tests.test_telegram_login -v` with synthetic
provider responses. Complete a live provider check only after entering approved
credentials and redirect allowlists. See the [official Telegram Login
documentation](https://core.telegram.org/bots/telegram-login).

## Financial capture in the private chat

After linking the chat, open **Profile → Notifications → Telegram → Finances in
Telegram** and grant separate consent. Select **Quick** with an owned personal
account, or **Detailed** with accounts marked as cash or card. Dates use the
timezone from the browser that saved these settings. The chat accepts Russian,
Uzbek and English input. Prefix a task with `/task` while finance capture is on.

A missing direction opens **Expense / Income**. Explicit signs define the
suggested direction. An unclear or contradictory entry requires review. An
ambiguous amount or currency is never rounded or guessed. Quick save requires an
explicit option and an existing, owned account matching the explicitly stated
currency. The amount is represented in exact minor units. Detailed capture
continues through category, payment type, account and review. A draft expires
after ten minutes. Resolving a button advances the draft once. Turning off
capture or unlinking the chat discards it. The integration uses the regular
private financial operation and Web sync. Negated entries and entries for
earlier periods do not create a draft or write to the ledger. The worker
checks that the chat link and finance consent still apply before sending a
preview. Telegram processes messages and previews in the connected chat.

## Daily chat commands

Use `/task text` to create a task. Unrecognized messages do not create tasks.
Finance text still follows the existing finance-capture settings. From the
connected chat, **Open ULADIM** launches the signed Mini App and opens the linked
account. `/start uladim_open` displays that button again.

In **Profile → Notifications → Telegram → Chat access**, you can allow:
- **Tasks, notes and calendar.** `/tasks` shows up to six outstanding personal
  tasks. To finish a task, tap its numbered button. Buttons expire within ten
  minutes or when the task changes. `/note text` saves a private note. `/notes`
  shows the latest notes. `/calendar` shows upcoming events over seven days in
  the Inbox time zone, or UTC if no time zone has been saved.
- **Balances and latest transactions.** `/balance` shows amounts per personal
  account. `/transactions` shows recent expenses, income and transfers between your accounts. This permission
  is separate from permission to record financial entries.

Both settings start off. These commands use only records you own in your
private personal space. Telegram retains chat messages already delivered.
Revoking access blocks new reads and completion buttons. Unlinking the chat
clears both permissions. Remove any previously delivered messages in Telegram.

For replies to these commands, the worker saves a reservation before calling
Telegram and rechecks the current link, workspace and consent before sending.
A confirmed rate limit or refused connection can retry. After a timeout or
other unknown result, the worker keeps the reservation and acknowledges the
update on replay without sending again. A crash after reservation can leave
the chat without an answer. This avoids a duplicate if Telegram had accepted
the message just before the crash. The note stays saved. Send a new read
command to see current records if a reply is missing.

`/event`, `/family`, `/import`, `/export`, `/profile`, `/devices`, `/theme`
and `/settings` open the corresponding section of the signed Mini App. Event
creation, shared tasks, family changes and editing financial entries use the
regular interface. The Mini App profile links to Control where available.

## Notification delivery channels

**Profile → Notifications → Telegram → Where to send notifications** routes
tasks, calendar and budget alerts separately. Choose browser, Telegram, both,
or history only. Delivery to the chat requires a separate opt-in for that
linked chat. A browser still needs its usual permission and subscription.
Finance alerts also require the budget thresholds setting to be enabled.

The existing scheduler creates one Inbox history entry per source. It can
schedule a Telegram-only reminder without a browser subscription. The Telegram
worker sends generic text and the ULADIM link, with no record names, amounts,
dates or workspace IDs. For calendar alerts sent to both channels, Telegram
uses the latest active browser subscription's time zone to match floating and
all-day occurrences. If no browser subscription is active, it uses the Inbox
time zone selected from the device that saved the settings. An explicit
Telegram lead time applies to timed events independently of the browser's lead
time. Without an explicit lead, Telegram uses the active browser subscription's
lead time in both-channel mode, or the event start if none is active. Enabling
Telegram budget alerts records already reached thresholds
in history without sending them to the chat. Each queued budget delivery
rechecks that same threshold against current accessible expenses. Turning a
category off cancels unsent Telegram alerts. Unlinking the chat clears its
queue. Permanently erasing a source record clears its queued deliveries.

The worker records its send attempt before contacting Telegram. A confirmed
429 can retry within the original expiry. A timeout or other unknown outcome
ends the attempt to avoid sending a duplicate.

On the VPS, use the exact accepted backend image for the worker. If Docker's
default pools are exhausted, set an explicitly allocated, non-overlapping
egress subnet in the reviewed operational override before starting the service.

# Telegram pilot

## What a participant can do

From the bot's private chat, select **Telegram settings in ULADIM** to open **Profile → Notifications → Telegram** in the Mini App. The same panel is available on the website. Sign in with a verified, active ULADIM account. In an open test every such participant can connect their own chat. Telegram access is free during the open test. Participants will receive at least two months’ notice before it moves to the second subscription tier. The panel explains what Telegram processes. Create a link and start the bot in the private chat. Return to the ULADIM window where you created the link and enter the eight-digit code. Only the original session can confirm it. The invite expires in ten minutes and allows five incorrect attempts. Creating a new link cancels the previous one.

After confirmation, send a new message or `/task <text>`. The worker writes a normal private task using the same validation, operation receipt and sync as Web. It requires exactly one active personal workspace owned by the user, regardless of the space displayed in Web. The reply links to ULADIM and omits the task title. Use **Disconnect Telegram** or `/disconnect` to unlink. Revoking the issuing device or all account sessions also unlinks it.

The bot passes the chat identifier and the submitted text to the task integration. The task is stored as a ULADIM record. Telegram handles its own copy of the chat. Disconnecting removes the ULADIM binding and pending invite. Account erasure removes those associations. Opaque update digests and result categories remain to prevent replay. They contain no title, account ID or chat ID.

## Operator setup and rollback

1. Apply the normal additive backend migration `028_telegram_pilot.sql`. It has SQLite parity for development. Keep PostgreSQL and existing restore safeguards in use.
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
by default. Start the worker explicitly only after migration 028 and a review of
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

The native menu points to `/app?telegram=1&lang=<locale>`. The settings button in the chat opens the same Mini App at the notifications panel. The code message has a native copy button. Participants enter the code in the original window and can then reopen the Mini App with the adjacent launch button. The first-party bridge sends native window events and opens the validated bot invitation in the Telegram chat. ULADIM uses the ordinary password and 2FA session. Google sign-in and Google account management open the ordinary site in a browser, and Google-only deletion reauthentication follows the same rule. A new browser cookie jar may require sign-in. The bridge does not exchange credentials or read Telegram identity data. Embedded third-party frames remain forbidden.

| Real Web surface | Mini App behavior | Automated evidence |
|---|---|---|
| Login and account session | Same password, 2FA, CSRF and session. Google goes to the ordinary browser. | Real synthetic password login, session check, forged launch data has no authority, sanitized browser handoff. |
| Today and tasks | Same personal and selected space screens, editor, and write model. | Real task captured through the bot service appears after Web sync. Editor Back preserves a draft and allows explicit discard. |
| Calendar and notes | Same navigation, views and data. | Calendar opens, imported note is saved and visible. |
| Finance and statements | Same views, parser and review. Browser fallback leads to Operations. | CSV file chooser and preview, safe fallback URL. Existing Web tests cover exact ledger saves and retry. |
| Personal import | Same parser and sync. Browser fallback opens the import panel. | File chooser and saved synthetic text upload. |
| Family | Same permission checks and selected space. Chat capture ignores family selection. | Family screen, ordinary navigation and core tests that keep task writes out of family. |
| Profile, notifications and devices | Same account and settings. Telegram capture is a distinct opt-in. | First-run Mini App button, password sign-in to the requested panel, native chat handoff, confirmation in the original session and browser fallback. |
| Security and deletion | Same reauthentication and scope. Browser handoff for Google. | Security and deletion screens open without mutations. Google handoff carries no provider proof. |
| Viewport, safe area and close | Native insets are bounded visual hints. Back uses the app's dialog guards. | Native event simulation in Chromium and WebKit, keyboard geometry, safe areas, dirty editor Back and root close. |
| Files opened outside the WebView | Explicit browser fallback for imports. The OS determines which browser opens links. | Verify outgoing URLs are same-origin and omit Telegram data and credentials. |

The browser tests simulate Telegram window events and use loopback HTTPS. A real iPhone/iPad test remains necessary for the installed Telegram menu, Apple keyboard, native file/download UI and Safari selection. Browser-level 2FA and statement-save coverage uses the existing ULADIM suites.

```sh
python -m unittest backend.tests.test_telegram_pilot -v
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

The server requests only `openid`, verifies the signed provider subject,
consumes one-use state with PKCE and nonce, and checks that the original Web
session can still link an identity. ULADIM does not use names, addresses,
nicknames, phone numbers or Mini App `initData` to look up accounts. The Mini App
opens the ordinary browser sign-in or Security screen. A separate browser cookie
jar may require signing in again.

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

## Notification delivery channels

**Profile → Notifications → Telegram → Where to send notifications** routes
tasks, calendar and budget alerts separately. Choose browser, Telegram, both,
or history only. Delivery to the chat requires a separate opt-in for that
linked chat. A browser still needs its usual permission and subscription.
Finance alerts also require the budget thresholds setting to be enabled.

The existing scheduler creates one Inbox history entry per source. It can
schedule a Telegram-only reminder without a browser subscription. The Telegram
worker sends generic text and the ULADIM link, with no record names, amounts,
dates or workspace IDs. For calendar alerts sent to both channels, the
Telegram scheduler uses the latest active browser subscription's time zone and
lead time. Enabling Telegram budget alerts records already reached thresholds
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

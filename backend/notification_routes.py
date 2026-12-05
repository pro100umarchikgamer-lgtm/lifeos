"""Account alert channels with separately revocable access to a private Telegram chat."""
from .budget_inbox import BudgetInbox
from .service import Failure, require, token_hash

CATEGORIES = ('tasks','calendar','finances')
ROUTES = ('web','telegram','both','off')
TELEGRAM_ROUTES = frozenset({'telegram', 'both'})
DEFAULTS = {'tasks':'web','calendar':'web','finances':'off'}
CALENDAR_LEADS = frozenset({5, 15, 30, 60})
TELEGRAM_CALENDAR_LEADS = CALENDAR_LEADS | {0}
TELEGRAM_TEST_SOURCE = 'uladim:test-notification'
TELEGRAM_TEST_COOLDOWN = 60
TELEGRAM_TEST_EXPIRY = 300


def route_for(db, uid, category):
    row = db.execute('SELECT * FROM notification_channel_routes WHERE user_id=?',(uid,)).fetchone()
    return row[category] if row else DEFAULTS[category]


def allows(db, uid, category, channel):
    return route_for(db,uid,category) in (channel,'both')


def active_browser_calendar_preferences(db, uid):
    return db.execute("""SELECT s.lead_minutes,s.timezone FROM web_push_subscriptions s
        JOIN devices d ON d.id=s.device_id AND d.user_id=s.user_id
        WHERE s.user_id=? AND s.enabled=1 AND d.revoked_at=0
        ORDER BY s.updated_at DESC,s.id LIMIT 1""",(uid,)).fetchone()


def main_category(record):
    return {'task':'tasks','event':'calendar','budget':'finances'}[record['kind']]


def queue_telegram(db, uid, category, source_id, revision, occurrence, now, *, due_at=None):
    if not allows(db,uid,category,'telegram'):
        return
    consent = db.execute('SELECT since_at FROM telegram_alert_consents WHERE user_id=?',(uid,)).fetchone()
    if consent is None or (occurrence if due_at is None else due_at) < consent['since_at']:
        return
    db.execute("""INSERT INTO telegram_alert_queue(user_id,category,source_id,revision,occurrence,expires_at,next_attempt,state)
        VALUES(?,?,?,?,?,?,?,'queued') ON CONFLICT(user_id,category,source_id,occurrence)
        DO UPDATE SET revision=excluded.revision WHERE telegram_alert_queue.state='queued'""",
        (uid,category,source_id,revision,occurrence,now+3600,now))


class NotificationRoutes:
    def __init__(self, pilot):
        self.pilot = pilot
        self.backend = pilot.backend

    def settings(self, actor, body=None):
        uid = actor['id']
        with self.backend.transaction(account_id=uid) as db:
            now = int(self.backend.clock())
            self.pilot._authorize_web(db,actor,now)
            row = db.execute('SELECT * FROM notification_channel_routes WHERE user_id=?',(uid,)).fetchone()
            routes = {key:row[key] for key in CATEGORIES} if row else DEFAULTS.copy()
            lead = row['telegram_calendar_lead_minutes'] if row else None
            inbox = db.execute('SELECT timezone FROM inbox_settings WHERE user_id=?',(uid,)).fetchone()
            inbox_timezone = inbox['timezone'] if inbox else None
            link = db.execute('SELECT * FROM telegram_pilot_links WHERE bot_id=? AND user_id=?',
                              (self.pilot.bot_id,uid)).fetchone()
            linked = bool(link and self.pilot.active_chat_actor(db,link))
            opted_in = linked and db.execute('SELECT 1 FROM telegram_alert_consents WHERE user_id=?',
                                              (uid,)).fetchone() is not None
            if body is not None:
                candidate, consent = body.get('routes'), body.get('telegram_opt_in')
                lead = body.get('telegram_calendar_lead_minutes', lead)
                require(set(body)<={'routes','telegram_opt_in','telegram_calendar_lead_minutes','device_timezone'}
                        and type(consent) is bool
                        and isinstance(candidate,dict) and set(candidate)==set(CATEGORIES)
                        and all(value in ROUTES for value in candidate.values())
                        and (lead is None or type(lead) is int and lead in TELEGRAM_CALENDAR_LEADS),
                        'notification_routing_invalid')
                require(not consent or linked, 'telegram_not_linked',403)
                # Keep paused preferences and allow revoking consent. A new
                # Telegram route must be able to deliver when it is saved.
                require(consent or not any(candidate[key] in TELEGRAM_ROUTES and candidate[key] != routes[key]
                                           for key in CATEGORIES), 'telegram_route_inactive', 409)
                if inbox is None:
                    seed = {'timezone':body['device_timezone']} if 'device_timezone' in body else {}
                    inbox_timezone = BudgetInbox(self.backend).settings(db,uid,seed)['timezone']
                db.execute("""INSERT INTO notification_channel_routes
                    (user_id,tasks,calendar,finances,enabled_at,scanned_until,telegram_calendar_lead_minutes)
                    VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(user_id) DO UPDATE SET tasks=excluded.tasks,calendar=excluded.calendar,
                    finances=excluded.finances,telegram_calendar_lead_minutes=excluded.telegram_calendar_lead_minutes""",
                    (uid,*(candidate[key] for key in CATEGORIES),now,now,lead))
                if consent:
                    db.execute('INSERT INTO telegram_alert_consents VALUES(?,?) ON CONFLICT(user_id) DO NOTHING',(uid,now))
                    if candidate['finances'] in TELEGRAM_ROUTES and (not opted_in or routes['finances'] not in TELEGRAM_ROUTES):
                        BudgetInbox(self.backend).baseline_telegram(db,actor,now)
                    for category in CATEGORIES:
                        if candidate[category] not in TELEGRAM_ROUTES:
                            db.execute("UPDATE telegram_alert_queue SET state='cancelled' WHERE user_id=? AND category=? AND state='queued'",
                                       (uid,category))
                else:
                    db.execute('DELETE FROM telegram_alert_consents WHERE user_id=?',(uid,))
                routes,opted_in = candidate,consent
            browser = active_browser_calendar_preferences(db,uid)
            return {'routes':routes,'telegram_opt_in':opted_in,'telegram_linked':linked,
                    'telegram_calendar_lead_minutes':lead,'inbox_timezone':inbox_timezone,
                    'browser_calendar_timezone':browser['timezone'] if browser else None}

    def test(self, actor):
        uid = actor['id']
        with self.backend.transaction(account_id=uid) as db:
            now = int(self.backend.clock())
            self.pilot._authorize_web(db, actor, now)
            link = db.execute('SELECT * FROM telegram_pilot_links WHERE bot_id=? AND user_id=?',
                              (self.pilot.bot_id, uid)).fetchone()
            require(link and self.pilot.active_chat_actor(db, link), 'telegram_not_linked', 409)
            require(db.execute('SELECT 1 FROM telegram_alert_consents WHERE user_id=?', (uid,)).fetchone(),
                    'telegram_test_requires_route', 409)
            category = next((name for name in CATEGORIES if allows(db, uid, name, 'telegram')), None)
            require(category, 'telegram_test_requires_route', 409)

            limit_key = token_hash('telegram-alert-test:' + uid)
            prior = db.execute('SELECT until_at FROM auth_limits WHERE key=?', (limit_key,)).fetchone()
            require(prior is None or prior['until_at'] <= now, 'rate_limited', 429)
            db.execute('INSERT INTO auth_limits VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET until_at=excluded.until_at',
                       (limit_key, now + TELEGRAM_TEST_COOLDOWN))
            # A test uses a real enabled route without referencing a user record.
            # Its source cannot be a record UUID or a budget occurrence key.
            db.execute("""INSERT INTO telegram_alert_queue
                (user_id,category,source_id,revision,occurrence,expires_at,next_attempt,state)
                VALUES(?,?,?,?,?,?,?,'queued')""",
                (uid, category, TELEGRAM_TEST_SOURCE, 0, now, now + TELEGRAM_TEST_EXPIRY, now))
        return {'state':'queued'}

    def deliver(self, send):
        if not self.pilot.settings.telegram_pilot_ready():
            return False
        with self.backend.connect() as db:
            now = int(self.backend.clock())
            row = db.execute("""SELECT q.* FROM telegram_alert_queue q JOIN telegram_pilot_links t ON t.user_id=q.user_id
                WHERE q.state='queued' AND q.next_attempt<=? AND t.bot_id=? ORDER BY q.next_attempt,q.user_id,q.source_id LIMIT 1""",
                (now,self.pilot.bot_id)).fetchone()
        if row is None:
            return False
        key = tuple(row[field] for field in ('user_id','category','source_id','occurrence'))
        clause = 'user_id=? AND category=? AND source_id=? AND occurrence=? AND state=\'queued\''
        with self.backend.delivery_transaction(row['user_id']) as db:
            current = db.execute('SELECT * FROM telegram_alert_queue WHERE '+clause,key).fetchone()
            if current is None:
                return True
            now = int(self.backend.clock())
            if current['next_attempt'] > now:
                return True
            if current['expires_at'] <= now:
                db.execute("UPDATE telegram_alert_queue SET state='cancelled' WHERE "+clause,key)
                return True

            # Commit a terminal reservation before provider I/O. A crash or
            # ambiguous result cannot leave a retryable job for another worker.
            db.execute("UPDATE telegram_alert_queue SET state='failed',attempts=attempts+1 WHERE "+clause,key)
            db.commit()
            self.backend.begin_delivery_snapshot(db)
            attempts = current['attempts'] + 1
            claimed = "user_id=? AND category=? AND source_id=? AND occurrence=? AND state='failed' AND attempts=?"
            claim = (*key,attempts)
            if not db.execute('SELECT 1 FROM telegram_alert_queue WHERE '+claimed,claim).fetchone():
                return True
            link = db.execute('SELECT * FROM telegram_pilot_links WHERE bot_id=? AND user_id=?',
                              (self.pilot.bot_id,current['user_id'])).fetchone()
            actor = self.pilot.active_chat_actor(db,link) if link else None
            now = int(self.backend.clock())
            if (actor is None or current['expires_at']<=now or not allows(db,actor['id'],current['category'],'telegram')
                    or not self._source_available(db,actor,current,now)):
                db.execute("UPDATE telegram_alert_queue SET state='cancelled' WHERE "+claimed,claim)
                return True
            from .telegram_worker import TransportError

            try:
                kind = 'test' if current['source_id'] == TELEGRAM_TEST_SOURCE else current['category']
                send(link['sender_id'],link['locale'],kind)
            except TransportError as error:
                if error.terminal:
                    raise
                retry_at = int(self.backend.clock()) + max(1,error.wait)
                if error.category == 'rate_limited' and attempts < 4 and retry_at < current['expires_at']:
                    db.execute("UPDATE telegram_alert_queue SET state='queued',next_attempt=? WHERE "+claimed,
                               (retry_at,*claim))
            else:
                db.execute("UPDATE telegram_alert_queue SET state='sent' WHERE "+claimed,claim)
        return True

    def _source_available(self, db, actor, job, now):
        if job['source_id'] == TELEGRAM_TEST_SOURCE:
            return True
        if job['category'] == 'finances':
            # Old queue rows had only the budget UUID, which cannot prove
            # a specific period and threshold. They cannot be delivered.
            if job['source_id'].count(':') != 3:
                return False
            _, reached = BudgetInbox(self.backend).reached(db,actor,now)
            source = reached.get(job['source_id'])
            return bool(source and source[0]['revision'] == job['revision'])
        expected = {'tasks':'task','calendar':'event'}[job['category']]
        row = db.execute('SELECT * FROM records WHERE id=? AND kind=? AND deleted=0',
                         (job['source_id'],expected)).fetchone()
        if row is None:
            return False
        try:
            if expected=='task':
                from .task_reminders import TaskReminders
                TaskReminders(self.backend).authorize_delivery(db,actor,row,{'event_revision':job['revision']})
            else:
                space = self.backend._workspace(db,actor,row['workspace_id'])
                if not self.backend._readable(db,actor,space,row):
                    return False
                if row['revision']!=job['revision']:
                    return False
        except Failure:
            return False
        return True

BUDGET_ALERT = {
    'ru':'Проверьте состояние бюджетов в ULADIM.',
    'en':'Check your budgets in ULADIM.',
    'uz-Latn':'ULADIMda budjetlaringizni tekshiring.',
}

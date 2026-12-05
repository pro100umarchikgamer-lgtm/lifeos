"""Explicit private-chat commands over the existing personal workspace."""
import base64
import datetime as dt
import hmac
import json
import secrets
import uuid
from dataclasses import replace
from zoneinfo import ZoneInfo

from .service import Failure, require
from .telegram_finance_parse import _THREE_DIGITS, _ZERO_DIGITS
from .telegram_pilot import Reply, TASK_NAMESPACE
from .web_push import occurrences

READ = {'/tasks': 'tasks', '/notes': 'notes', '/calendar': 'calendar',
        '/balance': 'accounts', '/transactions': 'ledger'}
OPEN = {'/event': 'calendar', '/import': 'import', '/export': 'export', '/family': 'family',
        '/profile': 'profile', '/devices': 'devices', '/theme': 'appearance', '/admin': 'profile',
        '/settings': 'settings', '/done': 'tasks'}
CAP = 6
MAX_FINANCE_ROWS = 5000
MAX_EVENTS = 300
BUCKET_SECONDS = 300
COPY = {
    'ru': {
        'commands': 'Задача: /task текст. Список задач: /tasks. Заметка: /note текст, список: /notes. События: /calendar. Личные финансы: /balance и /transactions.',
        'open': 'Продолжите в мини-приложении ULADIM.',
        'denied': 'Разрешите этот доступ в ULADIM: Профиль → Уведомления → Telegram → Доступ из чата.',
        'done': 'Задача отмечена выполненной.',
        'stale': 'Эта кнопка устарела. Отправьте /tasks, чтобы обновить список.',
        'note': 'Заметка сохранена в личном пространстве.',
        'note_help': 'Отправьте /note и текст одним сообщением.',
        'save_failed': 'Сохранить запись не удалось. Откройте её раздел в ULADIM.',
        'limit': 'Для полного списка откройте этот раздел в ULADIM.',
        'empty': 'Здесь пока нет записей.',
        'tasks': 'Мои незавершённые задачи',
        'notes': 'Мои последние заметки',
        'calendar': 'Мои события на 7 дней',
        'accounts': 'Балансы моих счетов',
        'ledger': 'Мои последние операции',
        'finish': 'Выполнить',
        'transfer': 'Перевод',
    },
    'en': {
        'commands': 'New task: /task text. Task list: /tasks. New note: /note text, list: /notes. Events: /calendar. Personal finances: /balance and /transactions.',
        'open': 'Continue in the ULADIM Mini App.',
        'denied': 'Allow this access in ULADIM under Profile → Notifications → Telegram → Chat access.',
        'done': 'Task marked complete.',
        'stale': 'This button has expired. Send /tasks to refresh your list.',
        'note': 'Note saved to your personal workspace.',
        'note_help': 'Send /note and the note text in a single message.',
        'save_failed': 'Could not save the record. Open its section in ULADIM.',
        'limit': 'Open this section in ULADIM for the full list.',
        'empty': 'There are no records here yet.',
        'tasks': 'My incomplete tasks',
        'notes': 'My latest notes',
        'calendar': 'My events for the next 7 days',
        'accounts': 'My account balances',
        'ledger': 'My latest transactions',
        'finish': 'Complete',
        'transfer': 'Transfer',
    },
    'uz-Latn': {
        'commands': 'Yangi vazifa: /task matn. Vazifalar: /tasks. Yangi qayd: /note matn, ro‘yxat: /notes. Voqealar: /calendar. Shaxsiy moliya: /balance va /transactions.',
        'open': 'ULADIM mini ilovasida davom eting.',
        'denied': 'ULADIMda Profil → Bildirishnomalar → Telegram → Chatdan foydalanish bo‘limida ruxsat bering.',
        'done': 'Vazifa bajarildi deb belgilandi.',
        'stale': 'Bu tugma eskirgan. Ro‘yxatni yangilash uchun /tasks yuboring.',
        'note': 'Qayd shaxsiy makoningizga saqlandi.',
        'note_help': '/note buyrug‘i va qayd matnini bitta xabarda yuboring.',
        'save_failed': 'Yozuvni saqlab bo‘lmadi. ULADIMda tegishli bo‘limni oching.',
        'limit': 'To‘liq ro‘yxat uchun ULADIMda bu bo‘limni oching.',
        'empty': 'Hozircha yozuvlar yo‘q.',
        'tasks': 'Bajarilmagan vazifalarim',
        'notes': 'So‘nggi qaydlarim',
        'calendar': 'Keyingi 7 kunlik voqealarim',
        'accounts': 'Hisoblarim qoldig‘i',
        'ledger': 'So‘nggi amallarim',
        'finish': 'Bajarildi',
        'transfer': 'O‘tkazma',
    },
}


def snippet(text, limit=140):
    text = ' '.join(''.join(char for char in text if char.isprintable() or char.isspace()).split())
    return text[:limit - 1] + '…' if len(text) > limit else text


def amount(minor, currency):
    digits = 0 if currency in _ZERO_DIGITS else 3 if currency in _THREE_DIGITS else 2
    major, fraction = divmod(abs(minor), 10**digits)
    formatted = f'{major:,}'.replace(',', ' ')
    if digits:
        formatted += f'.{fraction:0{digits}d}'
    return ('−' if minor < 0 else '') + formatted + ' ' + currency


class TelegramChat:
    def __init__(self, pilot):
        self.pilot = pilot
        self.backend = pilot.backend

    @staticmethod
    def _grant(db, uid):
        return db.execute('SELECT * FROM telegram_chat_access WHERE user_id=?', (uid,)).fetchone()

    def settings(self, actor, body=None):
        uid = actor['id']
        if body is not None:
            require(set(body) == {'planning', 'finance_read'} and all(type(value) is bool for value in body.values()),
                    'invalid_fields')
        with self.backend.transaction(account_id=uid if body is not None else None) as db:
            self.pilot._authorize_web(db, actor, int(self.backend.clock()))
            link = db.execute('SELECT * FROM telegram_pilot_links WHERE user_id=? AND bot_id=?',
                              (uid, self.pilot.bot_id)).fetchone()
            require(link and self.pilot.active_chat_actor(db, link), 'telegram_not_linked', 409)
            row = self._grant(db, uid)
            keys = [row['planning_key'], row['finance_key']] if row else [None, None]
            if body is not None:
                keys = [(key or secrets.token_urlsafe(24)) if body[name] else None
                        for name, key in zip(('planning', 'finance_read'), keys)]
                if any(keys):
                    db.execute('INSERT INTO telegram_chat_access VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET '
                               'planning_key=excluded.planning_key,finance_key=excluded.finance_key', (uid, *keys))
                else:
                    db.execute('DELETE FROM telegram_chat_access WHERE user_id=?', (uid,))
            return dict(zip(('planning', 'finance_read'), map(bool, keys)))

    @staticmethod
    def reply(sender, locale, key, destination=None):
        return Reply(sender, 'chat_action', locale, description=COPY[locale][key], destination=destination)

    def _receipt_digest(self, update_digest, command, access):
        # The receipt stores an outcome, never the chat content or grant.
        # When a binding, personal workspace or consent changes, the new
        # authorization cannot retrieve a reply made under the old one.
        return self.pilot._mac('daily-chat-reply', update_digest, command, *access).hex()

    def _remember_reply(self, db, update_digest, command, access, sender, locale, section, outcome):
        digest = self._receipt_digest(update_digest, command, access)
        db.execute('INSERT INTO telegram_pilot_receipts VALUES(?,?,?)',
                   (digest, outcome, locale))
        return self._make_reply(sender, locale, section, access, digest, outcome)

    def _make_reply(self, sender, locale, section, access, digest, outcome):
        delivery = (digest, access)
        if outcome == 'panel':
            return Reply(sender, 'chat_action', locale, destination=section, chat_panel=True, chat_delivery=delivery)
        return replace(self.reply(sender, locale, outcome, section), chat_delivery=delivery)

    def replay(self, db, message, update_digest):
        command = message.text.split(maxsplit=1)[0] if message.text.strip() else ''
        section = 'notes' if command == '/note' else READ.get(command)
        if section is None:
            return None
        link = self.pilot._link_for_sender(db, message.sender)
        if not link or not self.pilot.active_chat_actor(db, link):
            return None
        uid = link['user_id']
        scope = 'finance_key' if section in ('accounts', 'ledger') else 'planning_key'
        grant = self._grant(db, uid)
        if not grant or not grant[scope]:
            return None
        workspace = self.pilot.owned_personal_workspace(db, uid)
        if workspace is None:
            return None
        access = (uid, link['device_id'], workspace, scope, grant[scope])
        digest = self._receipt_digest(update_digest, command, access)
        receipt = db.execute('SELECT reply,locale FROM telegram_pilot_receipts WHERE digest=?',
                             (digest,)).fetchone()
        if not receipt:
            return None
        return self._make_reply(message.sender, receipt['locale'], section, access, digest, receipt['reply'])

    def command(self, db, link, message, command, argument, receipt_digest):
        sender, locale, uid = message.sender, link['locale'], link['user_id']
        if command in OPEN:
            return self.reply(sender, locale, 'open', OPEN[command])
        if command not in READ and command != '/note':
            return self.reply(sender, locale, 'commands', 'home')
        if reason := self.pilot._before_link(message, link):
            return reason
        actor = self.pilot.active_chat_actor(db, link)
        if actor is None:
            return 'unlinked'
        section = READ.get(command, 'notes')
        scope = 'finance_key' if section in ('accounts', 'ledger') else 'planning_key'
        grant = self._grant(db, uid)
        if not grant or not grant[scope]:
            return self.reply(sender, locale, 'denied', 'settings')
        workspace = self.pilot.owned_personal_workspace(db, uid)
        if workspace is None:
            return 'workspace_required'
        access = (uid, link['device_id'], workspace, scope, grant[scope])
        if command != '/note':
            return self._remember_reply(db, receipt_digest, command, access, sender, locale, section, 'panel')
        if not argument or any(char == '\x00' or 0xd800 <= ord(char) <= 0xdfff for char in argument):
            return self.reply(sender, locale, 'note_help', 'notes')
        key = self.pilot._origin_key(message)
        operation = {
            'id': str(uuid.uuid5(TASK_NAMESPACE, 'note-operation:'+key)),
            'record_id': str(uuid.uuid5(TASK_NAMESPACE, 'note:'+key)),
            'action': 'record.put', 'revision': 0, 'kind': 'note', 'visibility': 'private',
            'audience': [], 'data': {'body': argument},
        }
        accepted = self.pilot.commit_record(db, actor, workspace, operation)
        return self._remember_reply(db, receipt_digest, command, access, sender, locale, section,
                                    'note' if accepted else 'save_failed')

    def send_reply(self, reply, send):
        from .telegram_worker import TransportError

        receipt, (uid, device, workspace, scope, key) = reply.chat_delivery
        delivery = self.pilot._mac('daily-chat-delivery', receipt).hex()
        error = None
        with self.backend.delivery_transaction(uid) as db:
            claim = db.execute('INSERT INTO telegram_pilot_receipts VALUES(?,?,?) ON CONFLICT(digest) DO NOTHING',
                               (delivery, 'sending', reply.locale))
            if not claim.rowcount:
                return
            # Reserve before I/O. Keep the reservation after an unknown outcome
            # so an update replay cannot send a second possibly delivered reply.
            db.commit()
            self.backend.begin_delivery_snapshot(db)
            # Recheck inside the current privacy transaction, including on a
            # retry and after SQLite released its write lock at the commit.
            link = self.pilot._link_for_sender(db, reply.chat_id)
            if not link or (link['user_id'], link['device_id']) != (uid, device):
                return
            if not self.pilot.active_chat_actor(db, link) or self.pilot.owned_personal_workspace(db, uid) != workspace:
                return
            grant = self._grant(db, uid)
            if not grant or grant[scope] != key:
                return
            try:
                self.backend._workspace(db, {'id': uid, 'verified': 1}, workspace)
            except Failure:
                return
            if reply.chat_panel:
                lines, buttons = self._panel(db, uid, workspace, key, reply)
                copy = COPY[reply.locale]
                description = '\n'.join((copy[reply.destination], '', *(lines or [copy['empty']])))
                reply = replace(reply, description=description, buttons=buttons)
            try:
                accepted = send(reply)
            except TransportError as failure:
                if failure.category in ('rate_limited', 'rate_limit_pause', 'not_sent'):
                    db.execute('DELETE FROM telegram_pilot_receipts WHERE digest=?', (delivery,))
                error = failure
            else:
                outcome = 'rejected' if accepted is False else 'sent'
                db.execute('UPDATE telegram_pilot_receipts SET reply=? WHERE digest=?', (outcome, delivery))
        if error is not None:
            raise error

    @staticmethod
    def _tasks(db, uid, workspace):
        return db.execute('''SELECT r.id,r.revision,t.title FROM records r JOIN tasks t ON t.id=r.id
            WHERE r.workspace_id=? AND r.owner_id=? AND r.kind='task' AND r.deleted=0
            AND r.visibility='private' AND t.completed=0
            ORDER BY r.seq DESC,r.id LIMIT ?''', (workspace, uid, CAP)).fetchall()

    def _token(self, uid, device, key, row, bucket):
        digest = self.pilot._mac('task-button', uid, device, key, row['id'], row['revision'], bucket)
        return 't_' + base64.urlsafe_b64encode(digest).decode('ascii').rstrip('=')

    def complete(self, db, link, callback, locale):
        uid = link['user_id']
        actor = self.pilot.active_chat_actor(db, link)
        grant = self._grant(db, uid)
        workspace = self.pilot.owned_personal_workspace(db, uid)
        stale = self.reply(callback.sender, locale, 'stale', 'tasks')
        if not actor or not grant or not grant['planning_key'] or workspace is None:
            return stale
        bucket = int(self.backend.clock()) // BUCKET_SECONDS
        for row in self._tasks(db, uid, workspace):
            if any(hmac.compare_digest(callback.token, self._token(uid, link['device_id'], grant['planning_key'], row, when))
                   for when in (bucket, bucket - 1)):
                record = db.execute('SELECT * FROM records WHERE id=?', (row['id'],)).fetchone()
                data = self.backend._data(db, record)['data']
                operation = {
                    'id': str(uuid.uuid5(TASK_NAMESPACE, 'finish:'+callback.token)), 'record_id': row['id'],
                    'action': 'record.put', 'revision': row['revision'], 'kind': 'task', 'visibility': 'private',
                    'audience': [], 'data': {**data, 'completed': 1},
                }
                accepted = self.pilot.commit_record(db, actor, workspace, operation)
                return self.reply(callback.sender, locale, 'done' if accepted else 'save_failed', 'tasks')
        return stale

    def _panel(self, db, uid, workspace, key, reply):
        section, copy = reply.destination, COPY[reply.locale]
        if section == 'tasks':
            rows = self._tasks(db, uid, workspace)
            link = self.pilot._link_for_sender(db, reply.chat_id)
            bucket = int(self.backend.clock()) // BUCKET_SECONDS
            return ([f"{i}. {snippet(row['title'])}" for i, row in enumerate(rows, 1)],
                    tuple((f"{copy['finish']} {i}", self._token(uid, link['device_id'], key, row, bucket))
                          for i, row in enumerate(rows, 1)))
        if section == 'notes':
            rows = db.execute('''SELECT n.body FROM records r JOIN notes n ON n.id=r.id
                WHERE r.workspace_id=? AND r.owner_id=? AND r.kind='note' AND r.deleted=0
                AND r.visibility='private' ORDER BY r.seq DESC,r.id LIMIT ?''', (workspace, uid, CAP))
            return [snippet(row['body']) for row in rows], ()
        if section == 'calendar':
            return self._calendar(db, uid, workspace, copy), ()
        if section == 'accounts':
            return self._balances(db, uid, workspace, copy), ()
        return self._ledger(db, uid, workspace, copy), ()

    def _calendar(self, db, uid, workspace, copy):
        rows = db.execute('''SELECT e.title,e.schedule FROM records r JOIN events e ON e.id=r.id
            WHERE r.workspace_id=? AND r.owner_id=? AND r.kind='event' AND r.deleted=0 AND r.visibility='private'
            ORDER BY r.seq LIMIT ?''', (workspace, uid, MAX_EVENTS + 1)).fetchall()
        if len(rows) > MAX_EVENTS:
            return [copy['limit']]
        settings = db.execute('SELECT timezone FROM inbox_settings WHERE user_id=?', (uid,)).fetchone()
        zone = settings['timezone'] if settings else 'UTC'
        now = int(self.backend.clock())
        local = dt.datetime.fromtimestamp(now, ZoneInfo(zone))
        start = int(local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        end = int((local.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=7)).timestamp())
        entries = []
        for row in rows:
            schedule = json.loads(row['schedule'])
            for stamp, day in occurrences(schedule, zone, start if schedule['allDay'] else now, end - 1):
                label = day if schedule['allDay'] else dt.datetime.fromtimestamp(stamp, ZoneInfo(zone)).strftime('%Y-%m-%d %H:%M')
                entries.append((stamp, label, snippet(row['title'])))
        return ([zone, *(f'{label} · {title}' for _, label, title in sorted(entries)[:CAP])]
                if entries else [])

    @staticmethod
    def _balances(db, uid, workspace, copy):
        query = """SELECT r.id,a.name,a.currency,a.opening_minor FROM records r JOIN accounts a ON a.id=r.id
                    WHERE r.workspace_id=? AND r.owner_id=? AND r.kind='account' AND r.deleted=0
                    AND r.visibility='private' ORDER BY r.seq,r.id LIMIT 25"""
        accounts = db.execute(query, (workspace, uid)).fetchall()
        if len(accounts) > 24:
            return [copy['limit']]
        balances = {row['id']: row['opening_minor'] for row in accounts}
        if not balances:
            return []
        movements = db.execute('''SELECT r.kind,t.kind AS direction,t.account_id,t.amount_minor,
            x.from_id,x.to_id,x.sent_minor,x.received_minor FROM records r
            LEFT JOIN transactions t ON t.id=r.id LEFT JOIN transfers x ON x.id=r.id
            WHERE r.workspace_id=? AND r.owner_id=? AND r.deleted=0 AND r.visibility='private'
              AND r.kind IN ('transaction','transfer') LIMIT ?''',
            (workspace, uid, MAX_FINANCE_ROWS + 1)).fetchall()
        if len(movements) > MAX_FINANCE_ROWS:
            return [copy['limit']]
        for row in movements:
            if row['account_id'] in balances:
                balances[row['account_id']] += row['amount_minor'] if row['direction'] == 'income' else -row['amount_minor']
            if row['from_id'] in balances:
                balances[row['from_id']] -= row['sent_minor']
            if row['to_id'] in balances:
                balances[row['to_id']] += row['received_minor']
        return [f"{snippet(row['name'], 96)} · {amount(balances[row['id']], row['currency'])}" for row in accounts]

    @staticmethod
    def _ledger(db, uid, workspace, copy):
        rows = db.execute('''SELECT r.kind AS record_kind,t.kind,t.amount_minor,t.currency,t.label,
            COALESCE(t.date,x.date) AS date,x.sent_minor,x.received_minor,
            source.currency AS sent_currency,destination.currency AS received_currency
            FROM records r
            LEFT JOIN transactions t ON t.id=r.id LEFT JOIN transfers x ON x.id=r.id
            LEFT JOIN records sr ON sr.id=x.from_id AND sr.owner_id=r.owner_id AND sr.workspace_id=r.workspace_id
                AND sr.visibility='private' AND sr.deleted=0
            LEFT JOIN records dr ON dr.id=x.to_id AND dr.owner_id=r.owner_id AND dr.workspace_id=r.workspace_id
                AND dr.visibility='private' AND dr.deleted=0
            LEFT JOIN accounts source ON source.id=sr.id LEFT JOIN accounts destination ON destination.id=dr.id
            WHERE r.workspace_id=? AND r.owner_id=? AND r.deleted=0 AND r.visibility='private'
            AND (r.kind='transaction' OR (r.kind='transfer' AND source.id IS NOT NULL AND destination.id IS NOT NULL))
            ORDER BY COALESCE(t.date,x.date) DESC,r.seq DESC,r.id LIMIT ?''', (workspace, uid, CAP))
        lines = []
        for row in rows:
            if row['record_kind'] == 'transfer':
                detail = (f"{copy['transfer']} · −{amount(row['sent_minor'], row['sent_currency'])}"
                          f" → +{amount(row['received_minor'], row['received_currency'])}")
            else:
                sign = '+' if row['kind'] == 'income' else '−'
                detail = sign + amount(row['amount_minor'], row['currency'])
                if row['label']:
                    detail += ' · ' + snippet(row['label'])
            lines.append(row['date'] + ' · ' + detail)
        return lines

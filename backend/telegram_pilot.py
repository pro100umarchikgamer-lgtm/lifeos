"""Opt-in, write-only capture from Telegram into a personal workspace."""
import hashlib
import hmac
import re
import secrets
import uuid
from dataclasses import dataclass, replace

from .request_locale import current_locale
from .service import Failure, require, token_hash

INVITE_SECONDS = 600
MAX_ATTEMPTS = 5
OPEN_APP_START = 'uladim_open'
INVITE_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
CONFIRMATION = re.compile(r'[0-9]{8}')
CHAT_ACTION = re.compile(r'[ft]_[A-Za-z0-9_-]{43}')
TASK_NAMESPACE = uuid.UUID('67a6ea57-80fc-41a2-8b26-8165bfac3e4c')


def forget_in(db, uid, device_id=None):
    """Called under the existing mutation lock by disconnect, revoke and erase."""
    if device_id is None:
        db.execute('DELETE FROM telegram_pilot_links WHERE user_id=?', (uid,))
        db.execute('DELETE FROM telegram_pilot_invites WHERE user_id=?', (uid,))
    else:
        db.execute('DELETE FROM telegram_pilot_links WHERE user_id=? AND device_id=?', (uid, device_id))
        db.execute('DELETE FROM telegram_pilot_invites WHERE user_id=? AND session_hash IN '
                   '(SELECT hash FROM web_sessions WHERE device_id=?)', (uid, device_id))


def locale_for(value):
    key = value.lower().split('-', 1)[0] if isinstance(value, str) else ''
    return {'ru': 'ru', 'uz': 'uz-Latn'}.get(key, 'en')


def positive_id(value):
    # Telegram documents IDs with at most 52 significant bits.
    return type(value) is int and 0 < value < 2**52


@dataclass(frozen=True)
class PrivateMessage:
    message_id: int
    sender: int
    sent_at: int
    text: str
    locale: str

    @classmethod
    def parse(cls, update):
        if not isinstance(update, dict) or not positive_id(update.get('update_id')):
            return None
        message = update.get('message')
        if not isinstance(message, dict) or any(key in message for key in (
                'sender_chat', 'via_bot', 'forward_origin', 'forward_date', 'business_connection_id')):
            return None
        chat, sender = message.get('chat'), message.get('from')
        if not isinstance(chat, dict) or not isinstance(sender, dict):
            return None
        chat_id, uid, date = chat.get('id'), sender.get('id'), message.get('date')
        message_id, text = message.get('message_id'), message.get('text')
        if (chat.get('type') != 'private' or sender.get('is_bot') is not False
                or not positive_id(uid) or not positive_id(chat_id) or uid != chat_id
                or not positive_id(message_id) or not positive_id(date) or not isinstance(text, str) or len(text) > 4096):
            return None
        return cls(message_id, uid, date, text.strip(), locale_for(sender.get('language_code')))


@dataclass(frozen=True)
class PrivateCallback:
    query_id: str
    message_id: int
    sender: int
    token: str
    locale: str

    @classmethod
    def parse(cls, update, bot_id):
        query = update.get('callback_query')
        if not isinstance(query, dict):
            return None
        sender, message = query.get('from'), query.get('message')
        if not isinstance(sender, dict) or not isinstance(message, dict):
            return None
        chat, author = message.get('chat'), message.get('from')
        uid, raw, qid = sender.get('id'), query.get('data'), query.get('id')
        if (not isinstance(chat,dict) or not isinstance(author,dict) or chat.get('type')!='private'
                or not positive_id(uid) or not positive_id(chat.get('id')) or chat['id']!=uid or sender.get('is_bot') is not False
                or author.get('id')!=bot_id or author.get('is_bot') is not True
                or not positive_id(message.get('message_id'))
                or not isinstance(qid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',qid)
                or not isinstance(raw,str) or not CHAT_ACTION.fullmatch(raw)):
            return None
        return cls(qid, message['message_id'], uid, raw, locale_for(sender.get('language_code')))


@dataclass(frozen=True)
class Reply:
    chat_id: int
    kind: str
    locale: str
    code: str = ''
    callback_id: str = ''
    description: str = ''
    buttons: tuple = ()
    finance_preview: tuple | None = None
    help_connected: bool = False
    callback_message_id: int = 0
    destination: str | None = None
    chat_panel: bool = False
    chat_delivery: tuple | None = None


class TelegramPilot:
    def __init__(self, backend, settings):
        self.backend = backend
        self.settings = settings
        self.bot = settings.telegram_pilot_bot
        self.bot_id = settings.telegram_pilot_bot_id
        from .telegram_finance import TelegramFinance
        from .notification_routes import NotificationRoutes
        from .telegram_chat import TelegramChat

        self.finance = TelegramFinance(self)
        self.alerts = NotificationRoutes(self)
        self.chat = TelegramChat(self)

    def _mac(self, purpose, *parts):
        material = ':'.join(('telegram-pilot-v1', purpose, str(self.bot_id), *map(str, parts)))
        return hmac.new(self.settings.rate_limit_key.encode(), material.encode(), hashlib.sha256).digest()

    def _origin_key(self, message):
        return f'{self.bot_id}:{message.sender}:{message.message_id}:{message.sent_at}'

    def _message_digest(self, message):
        return self._mac('message', message.sender, message.message_id, message.sent_at).hex()

    @staticmethod
    def _before_link(message, link):
        if message.sent_at < link['linked_at']:
            return 'stale'
        if message.sent_at == link['linked_at']:
            # Telegram's server timestamp has only second-level precision.
            return 'retry_after_link'
        return ''

    def _code(self, invite):
        digest = self._mac('confirmation', invite['digest'], invite['sender_id'], invite['claim_message_digest'])
        return f'{int.from_bytes(digest[:8], "big") % 100_000_000:08d}'

    def _web_session(self, db, uid, session_hash, now):
        self.backend._account_available(db, uid)
        row = db.execute(
            'SELECT w.device_id FROM web_sessions w JOIN devices d ON d.id=w.device_id AND d.user_id=w.user_id '
            'JOIN users u ON u.id=w.user_id WHERE w.hash=? AND w.user_id=? AND w.expires_at>? '
            'AND d.revoked_at=0 AND u.verified=1', (session_hash, uid, now)).fetchone()
        require(row is not None, 'unauthorized', 401)
        return row['device_id']

    def _authorize_web(self, db, actor, now):
        require(self.settings.telegram_available(actor['id']), 'not_found', 404)
        return self._web_session(db, actor['id'], actor['_auth_hash'], now)

    def _linked(self, db, uid):
        return db.execute('SELECT 1 FROM telegram_pilot_links WHERE user_id=?', (uid,)).fetchone()

    def _invite_for_web(self, db, actor, now):
        return db.execute(
            'SELECT * FROM telegram_pilot_invites WHERE user_id=? AND session_hash=? AND bot_id=? AND expires_at>?',
            (actor['id'], actor['_auth_hash'], self.bot_id, now)).fetchone()

    def status(self, actor):
        now = int(self.backend.clock())
        with self.backend.connect() as db:
            self._authorize_web(db, actor, now)
            if self._linked(db, actor['id']):
                return {'state': 'linked'}
            invite = self._invite_for_web(db, actor, now)
            if invite:
                return {'state': 'pending' if invite['sender_id'] is not None else 'invited'}
            return {'state': 'disconnected'}

    def invite(self, actor):
        uid = actor['id']
        raw = secrets.token_urlsafe(32)
        with self.backend.transaction() as db:
            now = int(self.backend.clock())
            self._authorize_web(db, actor, now)
            require(not self._linked(db, uid), 'telegram_already_linked', 409)
            db.execute('DELETE FROM telegram_pilot_invites WHERE user_id=?', (uid,))
            db.execute(
                'INSERT INTO telegram_pilot_invites(user_id,session_hash,bot_id,digest,expires_at,locale) '
                'VALUES(?,?,?,?,?,?)',
                (uid, actor['_auth_hash'], self.bot_id, token_hash(raw), now + INVITE_SECONDS, locale_for(current_locale())))
        return {'state': 'invited', 'link': f'https://t.me/{self.bot}?start={raw}', 'expires_in': INVITE_SECONDS}

    def confirm(self, actor, code):
        uid = actor['id']
        matched = False
        with self.backend.transaction() as db:
            now = int(self.backend.clock())
            device = self._authorize_web(db, actor, now)
            require(not self._linked(db, uid), 'telegram_already_linked', 409)
            invite = self._invite_for_web(db, actor, now)
            if invite and invite['sender_id'] is not None:
                matched = bool(isinstance(code, str) and CONFIRMATION.fullmatch(code)
                               and hmac.compare_digest(self._code(invite), code))
                if matched:
                    require(not self._link_for_sender(db, invite['sender_id']), 'telegram_already_linked', 409)
                    db.execute('INSERT INTO telegram_pilot_links VALUES(?,?,?,?,?,?)',
                               (uid, device, self.bot_id, invite['sender_id'], now, invite['locale']))
                if matched or invite['attempts'] + 1 >= MAX_ATTEMPTS:
                    db.execute('DELETE FROM telegram_pilot_invites WHERE user_id=?', (uid,))
                else:
                    db.execute('UPDATE telegram_pilot_invites SET attempts=attempts+1 WHERE user_id=?', (uid,))
        # An incorrect proof must commit its attempt before responding.
        require(matched, 'telegram_confirmation_invalid', 400)
        return {'state': 'linked'}

    def disconnect(self, actor):
        with self.backend.transaction(account_id=actor['id']) as db:
            self._authorize_web(db, actor, int(self.backend.clock()))
            forget_in(db, actor['id'])
        return {'state': 'disconnected'}

    def sweep(self):
        with self.backend.transaction() as db:
            now = int(self.backend.clock())
            db.execute('DELETE FROM telegram_pilot_invites WHERE expires_at<=?', (now,))
            self.finance.sweep_in(db, now)

    def _link_for_sender(self, db, sender):
        return db.execute('SELECT * FROM telegram_pilot_links WHERE bot_id=? AND sender_id=?',
                          (self.bot_id, sender)).fetchone()

    def _claim(self, db, message, raw, now):
        if not INVITE_TOKEN.fullmatch(raw):
            return 'invite_invalid', message.locale
        invite = db.execute(
            'SELECT * FROM telegram_pilot_invites WHERE digest=? AND bot_id=? AND expires_at>? AND sender_id IS NULL',
            (token_hash(raw), self.bot_id, now)).fetchone()
        if not invite or not self.settings.telegram_available(invite['user_id']):
            return 'invite_invalid', message.locale
        try:
            self._web_session(db, invite['user_id'], invite['session_hash'], now)
        except Failure:
            return 'invite_invalid', message.locale
        if self._linked(db, invite['user_id']) or self._link_for_sender(db, message.sender):
            return 'invite_invalid', message.locale
        db.execute('DELETE FROM telegram_pilot_invites WHERE bot_id=? AND sender_id=? AND expires_at<=?',
                   (self.bot_id, message.sender, now))
        if db.execute('SELECT 1 FROM telegram_pilot_invites WHERE bot_id=? AND sender_id=?',
                      (self.bot_id, message.sender)).fetchone():
            return 'invite_invalid', message.locale
        db.execute('UPDATE telegram_pilot_invites SET sender_id=?,claim_message_digest=? WHERE digest=?',
                   (message.sender, self._message_digest(message), invite['digest']))
        return 'code', invite['locale']

    def _replay_code(self, db, message, now):
        invite = db.execute(
            'SELECT * FROM telegram_pilot_invites WHERE bot_id=? AND sender_id=? AND claim_message_digest=? AND expires_at>?',
            (self.bot_id, message.sender, self._message_digest(message), now)).fetchone()
        if not invite or not self.settings.telegram_available(invite['user_id']):
            return ''
        try:
            self._web_session(db, invite['user_id'], invite['session_hash'], now)
        except Failure:
            return ''
        return self._code(invite)

    def active_chat_actor(self, db, link):
        uid = link['user_id']
        if not self.settings.telegram_available(uid):
            return None
        actor = db.execute(
            'SELECT u.id,u.verified FROM users u JOIN devices d ON d.user_id=u.id '
            'WHERE d.id=? AND d.revoked_at=0 AND u.id=? AND u.verified=1',
            (link['device_id'], uid)).fetchone()
        if not actor:
            return None
        try:
            self.backend._account_available(db, uid)
        except Failure:
            return None
        return actor

    @staticmethod
    def owned_personal_workspace(db, uid):
        spaces = db.execute(
            "SELECT w.id FROM workspaces w JOIN memberships m ON m.workspace_id=w.id "
            "WHERE w.creator_id=? AND w.kind='personal' AND w.dissolved=0 AND m.user_id=? "
            "AND m.role='owner' AND m.active=1 ORDER BY w.id LIMIT 2", (uid, uid)).fetchall()
        return spaces[0]['id'] if len(spaces) == 1 else None


    def _capture(self, db, message, link, title):
        uid = link['user_id']
        if not self.settings.telegram_available(uid):
            return 'unlinked'
        if reason := self._before_link(message, link):
            return reason
        actor = self.active_chat_actor(db, link)
        if actor is None:
            return 'unlinked'
        if not 0 < len(title) <= 2000 or '\x00' in title or any(0xd800 <= ord(c) <= 0xdfff for c in title):
            return 'invalid_task'
        workspace = self.owned_personal_workspace(db, uid)
        if workspace is None:
            return 'workspace_required'

        key = self._origin_key(message)
        operation = {
            'id': str(uuid.uuid5(TASK_NAMESPACE, 'operation:'+key)),
            'record_id': str(uuid.uuid5(TASK_NAMESPACE, 'task:'+key)),
            'action': 'record.put', 'revision': 0, 'kind': 'task', 'visibility': 'private',
            'audience': [], 'data': {'title': title, 'completed': 0, 'assignment': 'any',
                                     'assignees': [], 'review': 0},
        }
        return 'created' if self.commit_record(db, actor, workspace, operation) else 'capture_rejected'

    def commit_record(self, db, actor, workspace, operation):
        db.execute('SAVEPOINT telegram_capture')
        try:
            receipt = self.backend._record_operation(actor, workspace, operation, connection=db)
            require(receipt['status'] == 'accepted' and receipt['id'] == operation['id']
                    and receipt['record_id'] == operation['record_id']
                    and receipt['revision'] == operation['revision'] + 1, 'telegram_record_not_accepted')
        except Failure:
            db.execute('ROLLBACK TO SAVEPOINT telegram_capture')
            accepted = False
        else:
            accepted = True
        db.execute('RELEASE SAVEPOINT telegram_capture')
        return accepted

    def _reply_for(self, db, message, now, receipt_digest):
        parts = message.text.split(maxsplit=1)
        command = parts[0] if parts else ''
        argument = parts[1] if len(parts) == 2 else ''
        if command == '/start' and argument and argument != OPEN_APP_START:
            return self._claim(db, message, argument, now)
        link = self._link_for_sender(db, message.sender)
        locale = link['locale'] if link else message.locale
        if command == '/disconnect':
            if link:
                if reason := self._before_link(message, link):
                    return reason, locale
                forget_in(db, link['user_id'])
            db.execute('DELETE FROM telegram_pilot_invites WHERE bot_id=? AND sender_id=?',
                       (self.bot_id, message.sender))
            return 'disconnected', locale
        if not link:
            return ('help' if command in ('/start', '/help') else 'unlinked'), locale
        if command in ('/start', '/help'):
            return ('finance_help' if self.finance.enabled_in(db, link) else 'help'), locale
        if command == '/task':
            return self._capture(db, message, link, argument), locale
        if (command == '/finance' or not command.startswith('/')) and self.finance.enabled_in(db, link):
            if reason := self._before_link(message, link):
                return reason, locale
            text = argument if command == '/finance' else message.text
            return self.finance.capture(db, link, receipt_digest, self._origin_key(message), text, message.sent_at), locale
        if command == '/finance':
            return 'finance_disabled', locale
        if not self.active_chat_actor(db, link):
            return 'unlinked', locale
        return self.chat.command(db, link, message, command, argument, receipt_digest), locale

    def send_finance_preview(self, reply, send):
        if reply.finance_preview is None:
            return
        uid, device, digest = reply.finance_preview
        # Same subject lock as Web disconnect, removal, and finance opt-out.
        # Hold it through Telegram accepting the message, without the PG
        # ordered mutation lock over the network.
        with self.backend.delivery_transaction(uid) as db:
            link = self._link_for_sender(db, reply.chat_id)
            if not link or (link['user_id'], link['device_id']) != (uid, device):
                return
            current = self.finance.present(db, link, digest, reply.locale)
            if current is not None and current == (reply.description, reply.buttons):
                send(reply)

    def process(self, update):
        if not self.settings.telegram_pilot_ready():
            return None
        if not isinstance(update,dict) or not positive_id(update.get('update_id')):
            return None
        message = PrivateMessage.parse(update)
        callback = PrivateCallback.parse(update,self.bot_id) if not message else None
        if not (message or callback):
            return None
        sender = (message or callback).sender
        receipt_digest = (self._message_digest(message) if message
                          else self._mac('callback',sender,callback.query_id).hex())
        disconnecting = message and message.text.split(maxsplit=1)[:1] == ['/disconnect']
        disconnect_link = None
        if disconnecting:
            with self.backend.connect() as db:
                disconnect_link = self._link_for_sender(db, sender)
        # Acquire the subject lock before the ordered mutation lock for chat
        # disconnect too. Never apply an old snapshot to a replacement link.
        with self.backend.transaction(account_id=disconnect_link['user_id'] if disconnect_link else None) as db:
            if disconnecting:
                current = self._link_for_sender(db, sender)
                if (current['device_id'] if current else None) != (disconnect_link['device_id'] if disconnect_link else None):
                    return None
            now = int(self.backend.clock())
            previous = db.execute('SELECT reply,locale FROM telegram_pilot_receipts WHERE digest=?',
                                  (receipt_digest,)).fetchone()
            if previous:
                kind, locale = previous['reply'], previous['locale']
                if kind == 'help':
                    if callback:
                        return None
                    if message.text.split(maxsplit=1)[:1] not in (['/start'], ['/help']):
                        return self.chat.replay(db, message, receipt_digest)
            elif message:
                kind, locale = self._reply_for(db,message,now,receipt_digest)
            else:
                link = self._link_for_sender(db,sender)
                locale = link['locale'] if link else callback.locale
                if link and callback.token.startswith('t_'):
                    kind = self.chat.complete(db, link, callback, locale)
                else:
                    kind = self.finance.choose(db,link,callback.token,receipt_digest) if link else 'unlinked'
            if isinstance(kind, Reply):
                # Avoid retaining private text, callback tokens or consent IDs
                # in receipts. The fallback is understood by previous workers.
                db.execute('INSERT INTO telegram_pilot_receipts VALUES(?,?,?)', (receipt_digest, 'help', locale))
                return replace(kind, callback_id=callback.query_id if callback else '')
            if not previous:
                db.execute('INSERT INTO telegram_pilot_receipts VALUES(?,?,?)', (receipt_digest,kind,locale))
            code = self._replay_code(db, message, now) if kind=='code' and message else ''
            if kind=='code' and not code:
                kind = 'invite_invalid'
            presentation, preview = None, None
            if kind=='finance_draft':
                link = self._link_for_sender(db,sender)
                if link:
                    presentation = self.finance.present(db,link,receipt_digest,locale)
                if presentation:
                    preview = (link['user_id'],link['device_id'],receipt_digest)
                else:
                    kind = 'finance_expired'
            # Keep the durable reply kind stable across worker upgrades and rollbacks.
            help_connected = False
            if kind in ('help', 'finance_help'):
                link = self._link_for_sender(db, sender)
                help_connected = link is not None and self.active_chat_actor(db,link) is not None
                if not help_connected:
                    kind = 'help'
                elif previous:
                    kind = 'finance_help' if self.finance.enabled_in(db,link) else 'help'
            description, buttons = presentation or ('', ())
            return Reply(sender,kind,locale,code,callback.query_id if callback else '',description,buttons,preview,
                         help_connected=help_connected, callback_message_id=callback.message_id if callback else 0)

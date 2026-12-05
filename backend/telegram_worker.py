"""Optional single worker for the Telegram pilot. No listening socket."""
import contextlib
from http.client import HTTPException
import json
import logging
import os
import re
import stat
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .telegram_pilot import TelegramPilot, positive_id

log = logging.getLogger('lifeos.telegram')
WORKER_LOCK = 748934552
POLL_SECONDS = 20
BATCH_SIZE = 20
MAX_RESPONSE = 512 * 1024
MAX_PROVIDER_WAIT = 300
TOKEN = re.compile(r'[0-9]{5,20}:[A-Za-z0-9_-]{30,80}')
MINI_APP_DESTINATIONS = {
    'home': ({}, {'ru': 'Открыть ULADIM', 'en': 'Open ULADIM', 'uz-Latn': 'ULADIMni ochish'}),
    'settings': ({'view': 'account', 'section': 'notifications'}, {
        'ru': 'Настройки Telegram в ULADIM', 'en': 'Telegram settings in ULADIM',
        'uz-Latn': 'ULADIMda Telegram sozlamalari',
    }),
    'tasks': ({'view': 'tasks'}, {
        'ru': 'Открыть задачи', 'en': 'Open tasks', 'uz-Latn': 'Vazifalarni ochish',
    }),
    'calendar': ({'view': 'calendar'}, {
        'ru': 'Открыть календарь', 'en': 'Open calendar', 'uz-Latn': 'Taqvimni ochish',
    }),
    'ledger': ({'view': 'money', 'section': 'ledger'}, {
        'ru': 'Операции', 'en': 'Transactions', 'uz-Latn': 'Amallar',
    }),
    'notes': ({'view': 'notes'}, {'ru': 'Открыть заметки', 'en': 'Open notes', 'uz-Latn': 'Qaydlarni ochish'}),
    'accounts': ({'view': 'money', 'section': 'accounts'}, {
        'ru': 'Открыть счета', 'en': 'Open accounts', 'uz-Latn': 'Hisoblarni ochish',
    }),
    'import': ({'view': 'account', 'section': 'personal-import'}, {
        'ru': 'Импорт записей', 'en': 'Import records', 'uz-Latn': 'Yozuvlarni import qilish',
    }),
    'export': ({'view': 'account', 'section': 'data-export'}, {
        'ru': 'Скачать копию записей', 'en': 'Download records', 'uz-Latn': 'Yozuvlarni yuklab olish',
    }),
    'family': ({'view': 'account', 'section': 'family'}, {
        'ru': 'Открыть семью', 'en': 'Open family', 'uz-Latn': 'Oilani ochish',
    }),
    'profile': ({'view': 'account', 'section': 'profile'}, {
        'ru': 'Открыть профиль', 'en': 'Open profile', 'uz-Latn': 'Profilni ochish',
    }),
    'devices': ({'view': 'account', 'section': 'devices'}, {
        'ru': 'Открыть устройства', 'en': 'Open devices', 'uz-Latn': 'Qurilmalarni ochish',
    }),
    'appearance': ({'view': 'account', 'section': 'appearance'}, {
        'ru': 'Открыть оформление', 'en': 'Open appearance', 'uz-Latn': 'Ko‘rinishni ochish',
    }),
    'finances': ({'view': 'money', 'section': 'budgets'}, {
        'ru': 'Открыть бюджеты', 'en': 'Open budgets', 'uz-Latn': 'Budjetlarni ochish',
    }),
}

COPY = {
    'ru': {
        'finance_help': 'Для записи операции отправьте сумму и валюту, например «кофе 300 ₽». Для задачи отправьте одно сообщение «/task Позвонить врачу». Для отключения отправьте /disconnect.',
        'finance_saved': 'Операция сохранена в личных финансах.',
        'finance_cancelled': 'Черновик отменён.',
        'finance_expired': 'Эта кнопка или черновик больше не действуют. Отправьте новую запись.',
        'finance_disabled': 'Откройте в ULADIM «Профиль → Уведомления → Telegram». В разделе «Финансы в Telegram» включите «Разрешить запись финансов из чата».',
        'finance_format': 'Отправьте сумму и валюту, например «−350 ₽». Для задачи отправьте «/task Позвонить врачу» одним сообщением.',
        'finance_accounts': 'Подходящий личный счёт недоступен. Проверьте настройки в ULADIM.',
        'finance_rejected': 'Операцию не удалось сохранить. Проверьте счёт в ULADIM.',
        'copy_code': 'Скопировать код',
        'beta': 'Во время открытого теста Telegram бесплатен. О переходе на второй тариф предупредим минимум за два месяца.',
        'code': 'Код подключения: {code}\n\nВведите его в том окне ULADIM, где создали ссылку. После подтверждения нажмите «Открыть ULADIM» здесь в чате. Никому не передавайте код.',
        'help': 'Откройте настройки кнопкой ниже. Войдите или создайте аккаунт в мини-приложении ULADIM. В разделе Telegram нажмите «Создать ссылку», откройте по ней бота и введите восемь цифр из чата в том же окне ULADIM.',
        'help_connected': 'Чат подключён. Для задачи отправьте «/task Позвонить врачу». Список: /tasks, заметки: /notes, события: /calendar. Баланс: /balance, операции: /transactions. Для отключения отправьте /disconnect.',
        'unlinked': 'Подключите чат через «Профиль → Уведомления → Telegram» в ULADIM.',
        'invite_invalid': 'Приглашение недоступно. Проверьте подключение в ULADIM. Если чат ещё не подключён, нажмите «Создать ссылку».',
        'created': 'Задача добавлена в личное пространство.',
        'disconnected': 'Связь с ULADIM отключена.',
        'stale': 'Отправьте сообщение заново после подключения.',
        'retry_after_link': 'Подождите секунду после подключения и отправьте сообщение или команду ещё раз.',
        'invalid_task': 'Отправьте команду и название задачи одним сообщением, например «/task Позвонить врачу». В названии может быть до 2000 символов.',
        'workspace_required': 'Для записи нужно одно собственное личное пространство в ULADIM.',
        'capture_rejected': 'Задачу не удалось добавить. Откройте ULADIM и проверьте личное пространство.',
    },
    'en': {
        'finance_help': 'Send an amount and currency for a transaction, such as “coffee 300 RUB”. For a task, send one message like “/task Call the doctor”. Send /disconnect to unlink the chat.',
        'finance_saved': 'Saved to your personal finances.',
        'finance_cancelled': 'Draft cancelled.',
        'finance_expired': 'This button or draft has expired. Send a new entry.',
        'finance_disabled': 'Open Profile → Notifications → Telegram in ULADIM. Under Finances in Telegram, turn on Allow finance capture from chat.',
        'finance_format': 'Send an amount and currency, such as “−350 RUB”. For a task, send “/task Call the doctor” in one message.',
        'finance_accounts': 'A matching personal account is unavailable. Check ULADIM settings.',
        'finance_rejected': 'Could not save the transaction. Check the account in ULADIM.',
        'copy_code': 'Copy code',
        'beta': 'Telegram is free during the open test. We will give at least two months’ notice before moving it to the second subscription tier.',
        'code': 'Connection code: {code}\n\nEnter it in the ULADIM window where you created the link. Then tap “Open ULADIM” here in the chat. Keep the code private.',
        'help': 'Use the button below to open settings. Sign in or create an account in the ULADIM Mini App. Under Telegram, select Create link, open the bot from that link, and enter the eight digits from the chat in the same ULADIM window.',
        'help_connected': 'This chat is connected. Create a task with “/task Call the doctor”. Tasks: /tasks, notes: /notes, events: /calendar. Balance: /balance, transactions: /transactions. Send /disconnect to unlink the chat.',
        'unlinked': 'Connect this chat under Profile → Notifications → Telegram in ULADIM.',
        'invite_invalid': 'This invitation is unavailable. Check your connection in ULADIM. If the chat is still unlinked, select Create link.',
        'created': 'Task added to your personal workspace.',
        'disconnected': 'Disconnected from ULADIM.',
        'stale': 'Send a new message now that the chat is connected.',
        'retry_after_link': 'Wait one second after connecting, then send the message or command again.',
        'invalid_task': 'Send the command and task title in one message, such as “/task Call the doctor”. The title can be up to 2,000 characters.',
        'workspace_required': 'Task capture requires exactly one personal workspace you own in ULADIM.',
        'capture_rejected': 'The task could not be added. Open ULADIM and check your personal workspace.',
    },
    'uz-Latn': {
        'finance_help': 'Moliyaviy amal uchun «Qahva 15 000 UZS» kabi summa va valyutani yuboring. Vazifa uchun «/task Shifokorga qo‘ng‘iroq qilish» kabi bitta xabar yuboring. Uzish uchun /disconnect yuboring.',
        'finance_saved': 'Shaxsiy moliyaga saqlandi.',
        'finance_cancelled': 'Qoralama bekor qilindi.',
        'finance_expired': 'Tugma yoki qoralama muddati tugadi. Yangi yozuv yuboring.',
        'finance_disabled': 'ULADIMda Profil → Bildirishnomalar → Telegram bo‘limini oching. «Telegramda moliya» ostidagi «Chatdan moliyaviy yozuvga ruxsat berish» sozlamasini yoqing.',
        'finance_format': '«−350 UZS» kabi summa va valyutani yuboring. Vazifa uchun «/task Shifokorga qo‘ng‘iroq qilish»ni bitta xabarda yuboring.',
        'finance_accounts': 'Mos shaxsiy hisob topilmadi. ULADIM sozlamalarini tekshiring.',
        'finance_rejected': 'Amalni saqlab bo‘lmadi. ULADIMda hisobni tekshiring.',
        'copy_code': 'Kodni nusxalash',
        'beta': 'Ochiq sinov davomida Telegram bepul. Ikkinchi tarifga o‘tishdan kamida ikki oy oldin xabar beramiz.',
        'code': 'Ulash kodi: {code}\n\nKodni havola yaratilgan ULADIM oynasiga kiriting. Tasdiqlagach, shu chatda «ULADIMni ochish»ni bosing. Kodni hech kimga bermang.',
        'help': 'Quyidagi tugma orqali sozlamalarni oching. ULADIM mini ilovasiga kiring yoki hisob yarating. Telegram bo‘limida «Havola yaratish»ni bosing, botni havola orqali oching va chatdagi sakkiz xonali kodni ULADIMning o‘sha oynasiga kiriting.',
        'help_connected': 'Chat ulangan. «/task Shifokorga qo‘ng‘iroq qilish» xabarini yuboring. Vazifalar: /tasks, qaydlar: /notes, voqealar: /calendar. Qoldiq: /balance, amallar: /transactions. Uzish uchun /disconnect yuboring.',
        'unlinked': 'Bu chatni ULADIMdagi Profil → Bildirishnomalar → Telegram bo‘limida ulang.',
        'invite_invalid': 'Taklifdan foydalanib bo‘lmaydi. Ulanishni ULADIMda tekshiring. Chat hali ulanmagan bo‘lsa, «Havola yaratish»ni bosing.',
        'created': 'Vazifa shaxsiy makoningizga qo‘shildi.',
        'disconnected': 'ULADIM bilan aloqa uzildi.',
        'stale': 'Chat ulangandan keyin yangi xabar yuboring.',
        'retry_after_link': 'Ulangandan keyin bir soniya kuting, so‘ng xabar yoki buyruqni qayta yuboring.',
        'invalid_task': 'Buyruq va vazifa nomini bitta xabarda yuboring, masalan, «/task Shifokorga qo‘ng‘iroq qilish». Nom 2000 belgidan oshmasin.',
        'workspace_required': 'Vazifa yozish uchun ULADIMda sizga tegishli bitta shaxsiy makon kerak.',
        'capture_rejected': 'Vazifa qo‘shilmadi. ULADIMni ochib, shaxsiy makoningizni tekshiring.',
    },
}


class TransportError(Exception):
    """A known category with no provider text, payload or URL."""
    def __init__(self, category, *, wait=0, terminal=False):
        super().__init__(category)
        self.category = category
        self.wait = wait
        self.terminal = terminal


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_token(path):
    if not path:
        raise TransportError('token_file', terminal=True)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as file:
            meta = os.fstat(file.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid() or meta.st_mode & 0o077 or meta.st_size > 128:
                raise TransportError('token_file', terminal=True)
            raw = file.read(128).strip().decode('ascii')
    except (OSError, UnicodeError):
        raise TransportError('token_file', terminal=True) from None
    if not TOKEN.fullmatch(raw):
        raise TransportError('token_file', terminal=True)
    return raw


class TelegramAPI:
    def __init__(self, token, opener=None):
        self.token = token
        self.opener = opener or build_opener(ProxyHandler({}), NoRedirect())

    @staticmethod
    def _payload(stream):
        raw = stream.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise TransportError('protocol')
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise TransportError('protocol')
        return value

    @staticmethod
    def _check(method, status, payload):
        if status == 401:
            raise TransportError('unauthorized', terminal=True)
        if status == 409:
            raise TransportError('conflict', terminal=True)
        if status == 429:
            parameters = payload.get('parameters')
            wait = parameters.get('retry_after') if isinstance(parameters, dict) else None
            wait = max(1, wait) if type(wait) is int else 30
            if wait > MAX_PROVIDER_WAIT:
                raise TransportError('rate_limit_pause', terminal=True)
            raise TransportError('rate_limited', wait=wait)
        if method == 'editMessageText' and status == 400:
            description = payload.get('description')
            if isinstance(description, str) and 'message is not modified' in description.lower():
                raise TransportError('message_unchanged')
            raise TransportError('edit_unavailable')
        if method in ('sendMessage', 'editMessageText', 'setChatMenuButton', 'answerCallbackQuery') and status in (400, 403):
            raise TransportError('reply_unavailable')
        if 300 <= status < 500:
            raise TransportError('provider_rejected', terminal=True)
        raise TransportError('provider_unavailable')

    def call(self, method, body):
        if method not in ('getMe', 'getUpdates', 'sendMessage', 'editMessageText', 'setChatMenuButton', 'answerCallbackQuery'):
            raise TransportError('invalid_method', terminal=True)
        request = Request(
            f'https://api.telegram.org/bot{self.token}/{method}',
            data=json.dumps(body).encode(),
            headers={'Content-Type': 'application/json'}, method='POST')
        try:
            try:
                with self.opener.open(request, timeout=28 if method == 'getUpdates' else 8) as response:
                    payload = self._payload(response)
            except HTTPError as error:
                with error:
                    payload = {}
                    if error.code == 429 or (error.code == 400 and method == 'editMessageText'):
                        try:
                            payload = self._payload(error)
                        except (ValueError, OSError, HTTPException, TransportError, RecursionError):
                            pass
                self._check(method, error.code, payload)
        except (ConnectionRefusedError, URLError) as error:
            reason = error.reason if isinstance(error, URLError) else error
            if method == 'sendMessage' and isinstance(reason, ConnectionRefusedError):
                raise TransportError('not_sent') from None
            raise TransportError('network_or_protocol') from None
        except (OSError, HTTPException, ValueError, RecursionError):
            raise TransportError('network_or_protocol') from None
        if payload.get('ok') is not True or 'result' not in payload:
            code = payload.get('error_code')
            self._check(method, code if type(code) is int else 502, payload)
        return payload['result']


class Poller:
    def __init__(self, api, pilot, guard, sleep=time.sleep):
        self.api, self.pilot, self.guard, self.sleep = api, pilot, guard, sleep
        self.offset = None
        self.identity_checked = False
        self.sweep_at = 0

    def _check_identity(self):
        info = self.api.call('getMe', {})
        if (not isinstance(info, dict) or info.get('is_bot') is not True
                or not positive_id(info.get('id')) or info['id'] != self.pilot.bot_id
                or not isinstance(info.get('username'), str)
                or info['username'].lower() != self.pilot.bot):
            raise TransportError('wrong_bot', terminal=True)
        self.identity_checked = True

    def step(self):
        self.guard()
        if not self.identity_checked:
            self._check_identity()
        now = time.monotonic()
        if now >= self.sweep_at:
            self.pilot.sweep()
            self.sweep_at = now + 600
        params = {'timeout': POLL_SECONDS, 'limit': BATCH_SIZE, 'allowed_updates': ['message','callback_query']}
        if self.offset is not None:
            params['offset'] = self.offset
        if self.pilot.alerts.deliver(self._send_alert):
            params['timeout'] = 0
        batch = self.api.call('getUpdates', params)
        if (not isinstance(batch, list) or len(batch) > BATCH_SIZE
                or any(not isinstance(item, dict) or not positive_id(item.get('update_id')) for item in batch)):
            raise TransportError('protocol')
        # An empty successful response has acknowledged the old offset. Do not
        # retain a high watermark across Telegram's idle update-ID reset.
        if not batch:
            self.offset = None
        for update in sorted(batch, key=lambda item: item['update_id']):
            self.guard()
            reply = self.pilot.process(update)
            if reply is not None:
                self._send(reply)
            # Telegram confirms this only on the next poll. After restart an
            # unconfirmed update replays its already-committed receipt.
            self.offset = update['update_id'] + 1

    def _mini_app_button(self, destination, locale):
        route, labels = MINI_APP_DESTINATIONS[destination]
        locale = locale if locale in labels else 'en'
        query = urlencode({'telegram': '1', 'lang': locale, **route})
        return {'text': labels[locale], 'web_app': {'url': self.pilot.settings.site_origin + '/app?' + query}}

    def _send_alert(self, chat_id, locale, category):
        from .notification_copy import message
        from .notification_routes import BUDGET_ALERT

        keys = {'tasks':'system_task_reminder','calendar':'system_calendar_reminder',
                'test':'system_test_notification'}
        summary = BUDGET_ALERT.get(locale,BUDGET_ALERT['en']) if category=='finances' else message(keys[category],locale)
        body = {
            'chat_id':chat_id,
            'text':'ULADIM · ' + summary,
            'link_preview_options':{'is_disabled':True},
        }
        if category != 'test':
            body['reply_markup'] = {'inline_keyboard': [[self._mini_app_button(category,locale)]]}
        self.api.call('sendMessage', body)

    def _send(self, reply):
        if reply.chat_delivery:
            self.pilot.chat.send_reply(reply, self._send_message)
            return
        if reply.kind == 'finance_draft':
            self.pilot.send_finance_preview(reply, self._send_message)
            return
        self._send_message(reply)

    def _send_message(self, reply):
        if reply.callback_id:
            try:
                answer = {'callback_query_id': reply.callback_id}
                if reply.kind == 'finance_expired':
                    answer['text'] = COPY[reply.locale]['finance_expired']
                self.api.call('answerCallbackQuery', answer)
            except TransportError as error:
                if error.category!='reply_unavailable':
                    raise
            if reply.kind == 'finance_expired':
                return  # A newer choice can already be visible in this message.
        copy_key = 'help_connected' if reply.kind == 'help' and reply.help_connected else reply.kind
        text = reply.description or COPY[reply.locale][copy_key].format(code=reply.code)
        if copy_key == 'help' and self.pilot.settings.telegram_pilot_audience == 'open':
            text += '\n\n' + COPY[reply.locale]['beta']
        launcher = self._mini_app_button('home',reply.locale)
        body = {'chat_id': reply.chat_id, 'text': text, 'link_preview_options': {'is_disabled': True}}
        rows = []
        if reply.destination:
            rows = [[{'text': label, 'callback_data': value}] for label, value in reply.buttons]
            rows.append([self._mini_app_button(reply.destination, reply.locale)])
        elif reply.buttons:
            # The last action always cancels the draft. Keep it separate from
            # choices and put longer account names on their own row.
            choices = [{'text': label, 'callback_data': value} for label, value in reply.buttons]
            for button in choices[:-1]:
                if (rows and len(rows[-1]) == 1 and len(rows[-1][0]['text']) <= 12
                        and len(button['text']) <= 12):
                    rows[-1].append(button)
                else:
                    rows.append([button])
            rows.append([choices[-1]])
        elif copy_key == 'code':
            rows = [[{'text': COPY[reply.locale]['copy_code'], 'copy_text': {'text': reply.code}}], [launcher]]
        elif copy_key in ('help', 'unlinked', 'invite_invalid', 'finance_disabled', 'finance_accounts',
                          'finance_rejected'):
            rows = [[self._mini_app_button('settings', reply.locale)]]
        elif copy_key in ('help_connected', 'finance_help'):
            rows = [[launcher], [self._mini_app_button('tasks', reply.locale),
                                 self._mini_app_button('ledger', reply.locale)]]
        elif copy_key in ('workspace_required', 'capture_rejected'):
            rows = [[launcher]]
        elif copy_key in ('created', 'finance_saved'):
            destination = 'tasks' if copy_key == 'created' else 'ledger'
            rows = [[self._mini_app_button(destination, reply.locale)]]
        if rows:
            body['reply_markup'] = {'inline_keyboard': rows}
        try:
            if reply.callback_message_id and reply.kind in ('finance_draft', 'finance_saved', 'finance_cancelled',
                                                           'finance_rejected'):
                try:
                    self.api.call('editMessageText', {**body, 'message_id': reply.callback_message_id})
                    return
                except TransportError as error:
                    if error.category == 'message_unchanged':
                        return
                    if error.category != 'edit_unavailable':
                        raise
            self.api.call('sendMessage', body)
        except TransportError as error:
            if error.category != 'reply_unavailable':
                raise
            # The task receipt is durable even if the chat blocks the reply.
            log.warning('telegram_reply_unavailable')
            return False
        if reply.kind == 'code' or reply.help_connected:
            try:
                self.api.call('setChatMenuButton', {'chat_id': reply.chat_id,
                                                   'menu_button': {'type': 'web_app', **launcher}})
            except TransportError as error:
                if error.category != 'reply_unavailable':
                    raise
                log.warning('telegram_menu_unavailable')
        return True

    def run(self):
        failures = 0
        while True:
            try:
                self.step()
                failures = 0
            except TransportError as error:
                if error.terminal:
                    raise
                failures += 1
                log.warning('telegram_retry category=%s', error.category)
                self.sleep(error.wait or min(30, 2**min(failures, 5)))
            except Exception:
                failures += 1
                log.warning('telegram_retry category=storage_or_runtime')
                self.sleep(min(30, 2**min(failures, 5)))


@contextlib.contextmanager
def singleton(backend):
    # Held on one reserved connection, never in the global mutation transaction.
    db = backend.connect()
    acquired = False
    try:
        acquired = db.execute('SELECT pg_try_advisory_lock(?) AS locked', (WORKER_LOCK,)).fetchone()['locked']
        if not acquired:
            raise TransportError('worker_conflict', terminal=True)

        def guard():
            try:
                db.execute('SELECT 1')
            except Exception:
                raise TransportError('worker_lock_lost', terminal=True) from None

        yield guard
    finally:
        if acquired:
            try:
                db.execute('SELECT pg_advisory_unlock(?)', (WORKER_LOCK,))
            except Exception:
                pass
        db.close()


def main():
    from cryptography.fernet import Fernet
    from .config import Settings

    logging.basicConfig(level=logging.INFO)
    logging.getLogger('psycopg.pool').setLevel(logging.CRITICAL)
    backend = None
    try:
        settings = Settings.load()
        if not settings.telegram_pilot_ready():
            log.info('telegram_pilot_disabled')
            return 0
        if not (settings.account_erasure_ledger and settings.account_erasure_ack_socket):
            raise TransportError('erasure_config', terminal=True)
        record_configured = (settings.record_erasure_ledger and settings.record_erasure_ack_socket
                             and settings.record_erasure_required)
        record_unprovisioned = (not settings.record_erasure_ledger and not settings.record_erasure_ack_socket
                                and os.environ.get('RECORD_ERASURE_REQUIRED') == 'false')
        if not (record_configured or record_unprovisioned):
            raise TransportError('erasure_config', terminal=True)
        from .postgres import PostgresBackend

        backend = PostgresBackend(settings.database_url, Fernet(settings.email_queue_key.encode()), pool_size=2)
        with singleton(backend) as guard:
            from .account_erasure import initialize
            from .record_erasure import initialize as initialize_records
            if record_unprovisioned:
                # A restored account erasure can clear pending record intents.
                # Check for unprovisioned record history before replaying it.
                initialize_records(backend)
            initialize(backend, settings.account_erasure_ledger, settings.account_erasure_ack_socket)
            if record_configured:
                initialize_records(backend, settings.record_erasure_ledger, settings.record_erasure_ack_socket,
                                   settings.record_erasure_required)
            token = read_token(os.environ.get('TELEGRAM_PILOT_TOKEN_FILE'))
            Poller(TelegramAPI(token), TelegramPilot(backend, settings), guard).run()
    except TransportError as error:
        log.error('telegram_worker_stopped category=%s', error.category)
        return 1
    except Exception:
        log.error('telegram_worker_stopped category=startup_or_storage')
        return 1
    finally:
        if backend is not None:
            backend.close()


if __name__ == '__main__':
    raise SystemExit(main())

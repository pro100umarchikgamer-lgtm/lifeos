"""Optional single worker for the Telegram pilot. No listening socket."""
import contextlib
from http.client import HTTPException
import json
import logging
import os
import re
import stat
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .telegram_pilot import TelegramPilot, positive_id

log = logging.getLogger('lifeos.telegram')
WORKER_LOCK = 748934552
POLL_SECONDS = 20
BATCH_SIZE = 20
MAX_RESPONSE = 512 * 1024
MAX_PROVIDER_WAIT = 300
TOKEN = re.compile(r'[0-9]{5,20}:[A-Za-z0-9_-]{30,80}')
OPEN_ULADIM = {'ru': 'Открыть ULADIM', 'en': 'Open ULADIM', 'uz-Latn': 'ULADIMni ochish'}

COPY = {
    'ru': {
        'finance_help': 'Для финансов отправьте сумму и валюту, например «кофе 300 ₽». Чтобы создать задачу, начните сообщение с /task.',
        'finance_saved': 'Операция сохранена в личных финансах.',
        'finance_cancelled': 'Черновик отменён.',
        'finance_expired': 'Эта кнопка или черновик больше не действуют. Отправьте новую запись.',
        'finance_disabled': 'Включите запись финансов в настройках ULADIM.',
        'finance_format': 'Отправьте сумму и валюту, например «−350 ₽». Для задачи используйте /task.',
        'finance_accounts': 'Подходящий личный счёт недоступен. Проверьте настройки в ULADIM.',
        'finance_rejected': 'Операцию не удалось сохранить. Проверьте счёт в ULADIM.',
        'code': 'Код ULADIM: {code}. Введите его в той же вкладке ULADIM. Никому не пересылайте код.',
        'help': 'Подключите Telegram в настройках ULADIM. Затем отправьте текст или /task Текст. /disconnect отключает связь.',
        'unlinked': 'Подключите этот чат в настройках ULADIM.',
        'invite_invalid': 'Приглашение недоступно. Создайте новое в ULADIM.',
        'created': 'Задача добавлена в личное пространство.',
        'disconnected': 'Связь с ULADIM отключена.',
        'stale': 'Отправьте сообщение заново после подключения.',
        'retry_after_link': 'Подождите секунду после подключения и отправьте сообщение или команду ещё раз.',
        'invalid_task': 'Введите название задачи длиной до 2000 символов.',
        'workspace_required': 'Для записи нужно одно собственное личное пространство в ULADIM.',
        'capture_rejected': 'Задачу не удалось добавить. Откройте ULADIM и проверьте личное пространство.',
    },
    'en': {
        'finance_help': 'Send an amount and currency, such as “coffee 300 RUB”. To add a task, start with /task.',
        'finance_saved': 'Saved to your personal finances.',
        'finance_cancelled': 'Draft cancelled.',
        'finance_expired': 'This button or draft has expired. Send a new entry.',
        'finance_disabled': 'Turn on finance capture in ULADIM settings.',
        'finance_format': 'Send an amount and currency, such as “−350 RUB”. Use /task for a task.',
        'finance_accounts': 'A matching personal account is unavailable. Check ULADIM settings.',
        'finance_rejected': 'Could not save the transaction. Check the account in ULADIM.',
        'code': 'ULADIM code: {code}. Enter it in the same ULADIM tab. Do not share this code.',
        'help': 'Connect Telegram in ULADIM settings. Then send text or /task Text. Use /disconnect to unlink.',
        'unlinked': 'Connect this chat in ULADIM settings.',
        'invite_invalid': 'This invitation is unavailable. Create a new one in ULADIM.',
        'created': 'Task added to your personal workspace.',
        'disconnected': 'Disconnected from ULADIM.',
        'stale': 'Send a new message now that the chat is connected.',
        'retry_after_link': 'Wait one second after connecting, then send the message or command again.',
        'invalid_task': 'Enter a task title of up to 2,000 characters.',
        'workspace_required': 'Task capture requires exactly one personal workspace you own in ULADIM.',
        'capture_rejected': 'The task could not be added. Open ULADIM and check your personal workspace.',
    },
    'uz-Latn': {
        'finance_help': '«Kofe 300 UZS» kabi summa va valyutani yuboring. Vazifa qo‘shish uchun /task bilan boshlang.',
        'finance_saved': 'Shaxsiy moliyaga saqlandi.',
        'finance_cancelled': 'Qoralama bekor qilindi.',
        'finance_expired': 'Tugma yoki qoralama muddati tugadi. Yangi yozuv yuboring.',
        'finance_disabled': 'ULADIM sozlamalarida moliyaviy yozuvlarni yoqing.',
        'finance_format': '«−350 UZS» kabi summa va valyutani yuboring. Vazifa uchun /task ishlating.',
        'finance_accounts': 'Mos shaxsiy hisob topilmadi. ULADIM sozlamalarini tekshiring.',
        'finance_rejected': 'Amalni saqlab bo‘lmadi. ULADIMda hisobni tekshiring.',
        'code': 'ULADIM kodi: {code}. Uni ULADIMning o‘sha varag‘ida kiriting. Kodni hech kimga yubormang.',
        'help': 'ULADIM sozlamalarida Telegramni ulang. So‘ng matn yoki /task Matn yuboring. Uzish uchun /disconnect yuboring.',
        'unlinked': 'Bu chatni ULADIM sozlamalarida ulang.',
        'invite_invalid': 'Taklif yaroqsiz. ULADIMda yangi taklif yarating.',
        'created': 'Vazifa shaxsiy makoningizga qo‘shildi.',
        'disconnected': 'ULADIM bilan aloqa uzildi.',
        'stale': 'Chat ulangandan keyin yangi xabar yuboring.',
        'retry_after_link': 'Ulangandan keyin bir soniya kuting, so‘ng xabar yoki buyruqni qayta yuboring.',
        'invalid_task': '2000 belgigacha bo‘lgan vazifa nomini kiriting.',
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
        if method in ('sendMessage', 'setChatMenuButton', 'answerCallbackQuery') and status in (400, 403):
            raise TransportError('reply_unavailable')
        if 300 <= status < 500:
            raise TransportError('provider_rejected', terminal=True)
        raise TransportError('provider_unavailable')

    def call(self, method, body):
        if method not in ('getMe', 'getUpdates', 'sendMessage', 'setChatMenuButton', 'answerCallbackQuery'):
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
                    if error.code == 429:
                        try:
                            payload = self._payload(error)
                        except (ValueError, OSError, HTTPException, TransportError, RecursionError):
                            pass
                self._check(method, error.code, payload)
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

    def _send_alert(self, chat_id, locale, category):
        from .notification_copy import message
        from .notification_routes import BUDGET_ALERT

        keys = {'tasks':'system_task_reminder','calendar':'system_calendar_reminder'}
        body = BUDGET_ALERT.get(locale,BUDGET_ALERT['en']) if category=='finances' else message(keys[category],locale)
        self.api.call('sendMessage', {
            'chat_id':chat_id,
            'text':'ULADIM · '+body+'\n'+self.pilot.settings.site_origin+'/app',
            'link_preview_options':{'is_disabled':True},
        })

    def _send(self, reply):
        if reply.kind == 'finance_draft':
            self.pilot.send_finance_preview(reply, self._send_message)
            return
        self._send_message(reply)

    def _send_message(self, reply):
        if reply.callback_id:
            try:
                self.api.call('answerCallbackQuery', {'callback_query_id':reply.callback_id})
            except TransportError as error:
                if error.category!='reply_unavailable':
                    raise
        text = reply.description or COPY[reply.locale][reply.kind].format(code=reply.code)
        if reply.kind in ('created', 'help', 'unlinked', 'workspace_required', 'capture_rejected',
                          'finance_saved', 'finance_accounts', 'finance_rejected'):
            text += '\n' + self.pilot.settings.site_origin + '/app'
        web_app = {'url': self.pilot.settings.site_origin + '/app?telegram=1&lang=' + reply.locale}
        launcher = {'text': OPEN_ULADIM[reply.locale], 'web_app': web_app}
        body = {'chat_id': reply.chat_id, 'text': text, 'link_preview_options': {'is_disabled': True}}
        if reply.buttons:
            body['reply_markup'] = {'inline_keyboard': [
                [{'text':label,'callback_data':value}] for label,value in reply.buttons
            ]}
        elif reply.kind in ('help', 'code', 'created'):
            body['reply_markup'] = {'inline_keyboard': [[launcher]]}
        try:
            self.api.call('sendMessage', body)
        except TransportError as error:
            if error.category != 'reply_unavailable':
                raise
            # The task receipt is durable even if the chat blocks the reply.
            log.warning('telegram_reply_unavailable')
            return
        if reply.kind == 'code':
            try:
                self.api.call('setChatMenuButton', {'chat_id': reply.chat_id,
                                                   'menu_button': {'type': 'web_app', **launcher}})
            except TransportError as error:
                if error.category != 'reply_unavailable':
                    raise
                log.warning('telegram_menu_unavailable')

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

"""Private Telegram financial capture settings and canonical write boundary."""
from datetime import datetime
from dataclasses import replace
from base64 import urlsafe_b64encode
import hmac
import json
import re
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .service import Failure, TRANSACTION_CATEGORIES, canonical, minor, require
from .telegram_finance_parse import (_AMOUNT, _CURRENCY, _PREFIX_SIGN, _THREE_DIGITS, _ZERO_DIGITS,
                                     _connected_currencies, parse_finance_text, parse_payment_hint,
                                     payment_needs_review)

MODES = ('quick', 'detailed')
PAYMENT_TYPES = ('cash', 'card')
DIRECTIONS = ('expense', 'income')
DRAFT_SECONDS = 600
ACCOUNT_LIMIT = 24
NAMESPACE = uuid.UUID('82684e1b-4d38-4c2f-9adc-35dd025aa620')


class TelegramFinance:
    def __init__(self, pilot):
        self.pilot = pilot
        self.backend = pilot.backend

    def _accounts(self, db, uid, workspace):
        if workspace is None:
            return {}
        rows = db.execute(
            "SELECT a.id,a.name,a.currency FROM accounts a JOIN records r ON r.id=a.id "
            "WHERE r.workspace_id=? AND r.owner_id=? AND r.kind='account' AND r.deleted=0 "
            "AND r.visibility='private' ORDER BY a.name,a.id", (workspace,uid)).fetchall()
        return {row['id']:dict(row) for row in rows}

    @staticmethod
    def _preferences(db, uid):
        row = db.execute('SELECT * FROM telegram_finance_settings WHERE user_id=?', (uid,)).fetchone()
        if row is None:
            return {'enabled':False, 'mode':'detailed', 'automatic':False, 'default_account':None,
                    'payment_accounts':{}, 'timezone':'UTC'}
        return {'enabled':True, 'mode':row['mode'], 'automatic':bool(row['automatic']),
                'default_account':row['default_account'], 'payment_accounts':json.loads(row['payment_accounts']),
                'timezone':row['timezone']}

    def settings(self, actor, body=None):
        uid = actor['id']
        with self.backend.transaction(account_id=uid if body is not None else None) as db:
            self.pilot._authorize_web(db, actor, int(self.backend.clock()))
            linked = db.execute('SELECT 1 FROM telegram_pilot_links WHERE user_id=? AND bot_id=?',
                                (uid, self.pilot.bot_id)).fetchone()
            require(linked is not None, 'telegram_not_linked', 403)
            workspace = self.pilot.owned_personal_workspace(db, uid)
            accounts = self._accounts(db, uid, workspace)
            preferences = self._preferences(db, uid)
            if body is not None:
                preferences = self._configure(db, uid, accounts, preferences, body)
            preferences['accounts'] = list(accounts.values())
            return preferences

    def _configure(self, db, uid, accounts, prior, body):
        require(set(body) <= set(prior) and type(body.get('enabled')) is bool, 'invalid_fields')
        value = {**prior, **body}
        if not value['enabled']:
            db.execute('DELETE FROM telegram_finance_settings WHERE user_id=?', (uid,))
            return self._preferences(db, uid)
        account, payments, mode = value['default_account'], value['payment_accounts'], value['mode']
        automatic, timezone = value['automatic'], value['timezone']
        require(mode in MODES and type(automatic) is bool and (account is None or isinstance(account,str) and account in accounts)
                and isinstance(payments,dict) and len(payments) <= ACCOUNT_LIMIT
                and all(name in accounts and kind in PAYMENT_TYPES for name,kind in payments.items())
                and (payments or mode == 'quick' and account is not None)
                and (not automatic or mode == 'quick' and account is not None)
                and isinstance(timezone,str) and 0 < len(timezone) <= 100, 'telegram_finance_settings')
        try:
            ZoneInfo(timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise Failure('telegram_finance_settings') from None
        if value != prior:
            db.execute('DELETE FROM telegram_finance_drafts WHERE user_id=?', (uid,))
        db.execute('INSERT INTO telegram_finance_settings VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET '
                   'mode=excluded.mode,automatic=excluded.automatic,default_account=excluded.default_account,'
                   'payment_accounts=excluded.payment_accounts,timezone=excluded.timezone',
                   (uid,mode,int(automatic),account,canonical(payments),timezone))
        return value

    @staticmethod
    def _draft(capture, account, preferences, when):
        require(capture.direction in (*DIRECTIONS, None)
                and isinstance(capture.memo,str) and len(capture.memo) <= 2000
                and '\x00' not in capture.memo and not any(0xd800<=ord(c)<=0xdfff for c in capture.memo),
                'invalid_input')
        minor(capture.amount_minor)
        explicit = capture.currency
        require(explicit is None or isinstance(explicit,str) and re.fullmatch(r'[A-Z]{3}',explicit), 'invalid_currency')
        currency = explicit or (account['currency'] if account else None)
        matching = account if account and account['currency']==currency else None
        return {'kind':capture.direction, 'currency':currency, 'amount_minor':capture.amount_minor,
                'label':capture.memo, 'category':None, 'account_id':matching['id'] if matching else None,
                'date':datetime.fromtimestamp(when,ZoneInfo(preferences['timezone'])).date().isoformat()}

    @staticmethod
    def _signed_direction(text):
        # The parser flags wording that contradicts a sign. Keep the numerical
        # sign as the suggested direction and still require manual review.
        currencies = list(_CURRENCY.finditer(text))
        for amount in _AMOUNT.finditer(text):
            start, _, _ = _connected_currencies(text,*amount.span(),currencies)
            prefix = _PREFIX_SIGN.search(text[:start]) if start < amount.start() else None
            sign = (amount['sign'] or (prefix[1] if prefix else '')).strip()
            if sign in ('+','-','−'):
                return 'income' if sign=='+' else 'expense'
        return None

    @staticmethod
    def _quick_step(data, payment):
        if data['account_id']:
            return 'confirm'
        return 'account' if payment else 'payment'

    def capture(self, db, link, source_digest, origin_key, text, when):
        preferences = self._preferences(db, link['user_id'])
        actor = self.pilot.active_chat_actor(db, link)
        if actor is None or not preferences['enabled']:
            return 'finance_disabled'
        workspace = self.pilot.owned_personal_workspace(db, actor['id'])
        accounts = self._accounts(db, actor['id'], workspace)
        if not accounts:
            return 'finance_accounts'
        account = accounts.get(preferences['default_account'])
        available_currencies = {accounts[aid]['currency'] for aid in preferences['payment_accounts'] if aid in accounts}
        fallback = account['currency'] if account else next(iter(available_currencies)) if len(available_currencies)==1 else None
        quick = preferences['mode']=='quick'
        hint = parse_payment_hint(text) if quick else None
        payment = hint if hint in PAYMENT_TYPES else None
        if hint == 'ambiguous' or (
                payment and (account is None or preferences['payment_accounts'].get(account['id']) != payment)):
            # A different or unresolved payment method supplies no reliable default currency.
            account, fallback = None, None
        capture = parse_finance_text(text,default_currency=fallback)
        flags = set(capture.flags)
        if capture.status=='not_finance' or flags - {'direction_inferred','currency_from_default',
                                                     'missing_direction','conflicting_direction'}:
            return 'finance_format'
        if 'conflicting_direction' in flags:
            if not (direction := self._signed_direction(text)):
                return 'finance_format'
            capture = replace(capture,direction=direction)
        if quick and capture.direction == 'expense' and payment_needs_review(text):
            hint, payment, account = 'ambiguous', None, None
            if 'currency_from_default' in flags:
                return 'finance_format'
        try:
            data = self._draft(capture, account, preferences, when)
        except (Failure, OverflowError, ValueError):
            return 'finance_format'
        draft_id = str(uuid.uuid5(NAMESPACE, 'draft:'+origin_key))
        if (capture.status == 'finance' and data['kind'] and capture.currency and data['account_id']
                and quick and preferences['automatic'] and hint != 'ambiguous' and flags <= {'direction_inferred'}):
            return self.save(db, actor, workspace, accounts, draft_id, data)
        if not data['kind']:
            step = 'direction'
        else:
            step = self._quick_step(data,payment) if quick else 'category'
        payload = self._encrypt({'step':step,'data':data,'payment':payment})
        now = int(self.backend.clock())
        db.execute('INSERT INTO telegram_finance_drafts VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET '
                   'id=excluded.id,source_digest=excluded.source_digest,expires_at=excluded.expires_at,'
                   'revision=excluded.revision,payload=excluded.payload WHERE telegram_finance_drafts.id<>excluded.id',
                   (actor['id'], draft_id, source_digest, now + DRAFT_SECONDS, 0, payload))
        return 'finance_draft'

    def enabled_in(self, db, link):
        return self._preferences(db, link['user_id'])['enabled']

    def sweep_in(self, db, now):
        db.execute('DELETE FROM telegram_finance_drafts WHERE expires_at<=?', (now,))

    def _encrypt(self, state):
        return self.backend.cipher.encrypt(canonical(state).encode())

    def _context(self, db, link):
        actor = self.pilot.active_chat_actor(db, link)
        if actor is None:
            return None
        workspace = self.pilot.owned_personal_workspace(db, actor['id'])
        accounts = self._accounts(db, actor['id'], workspace)
        now = int(self.backend.clock())
        row = db.execute('SELECT * FROM telegram_finance_drafts WHERE user_id=? AND expires_at>?',
                         (actor['id'], now)).fetchone()
        if row is None:
            return None
        state = json.loads(self.backend.cipher.decrypt(bytes(row['payload'])))
        preferences = self._preferences(db, actor['id'])
        options = self._options(state, preferences, accounts)
        return actor, workspace, accounts, row, state, preferences, options

    @staticmethod
    def _options(state, preferences, accounts):
        step, currency = state['step'], state['data']['currency']
        if step == 'direction':
            values = DIRECTIONS
        elif step == 'category':
            values = sorted(TRANSACTION_CATEGORIES - {'transfers'})
        elif step in ('payment','account'):
            preferred = preferences['payment_accounts']
            choices = {aid:kind for aid,kind in preferred.items() if aid in accounts
                       and (currency is None or accounts[aid]['currency']==currency)}
            if step == 'payment':
                values = [kind for kind in PAYMENT_TYPES if kind in choices.values()]
            else:
                values = [aid for aid,kind in choices.items() if kind==state['payment']]
        else:
            values = ['save'] if state['data']['account_id'] in accounts else []
        return (*values, 'cancel')

    def _action(self, draft, option):
        digest = self.pilot._mac('finance-choice', draft['id'], draft['revision'], option)
        return 'f_'+urlsafe_b64encode(digest).decode().rstrip('=')

    def present(self, db, link, source_digest, locale):
        context = self._context(db, link)
        if not context:
            return None
        _, _, accounts, draft, state, _, options = context
        if not hmac.compare_digest(draft['source_digest'], source_digest):
            return None
        labels = FINANCE_CHOICES.get(locale, FINANCE_CHOICES['en'])
        step, data = state['step'], state['data']
        description = labels[step]
        if step=='confirm':
            account = accounts.get(data['account_id'])
            if account and account['currency']==data['currency']:
                currency = data['currency']
                scale = 0 if currency in _ZERO_DIGITS else 3 if currency in _THREE_DIGITS else 2
                units, fraction = divmod(data['amount_minor'],10**scale)
                separator = '.' if locale=='en' else ','
                amount = f"{units:,}".replace(',',' ')
                if scale:
                    amount += separator+f'{fraction:0{scale}d}'
                description = '\n'.join((description, labels[data['kind']]+' · '+amount+' '+data['currency'],
                                         account['name'][:64], data['label'][:240])).rstrip()
            else:
                options = ('cancel',)
                description = labels['unavailable']
        if len(options) == 1 and step in ('payment','account'):
            description = labels['unavailable']
        buttons = tuple((labels.get(option) or accounts[option]['name'][:48], self._action(draft,option))
                        for option in options)
        return description, buttons

    def choose(self, db, link, raw, receipt_digest):
        context = self._context(db, link)
        if not context:
            return 'finance_expired'
        actor, workspace, accounts, draft, state, preferences, options = context
        choice = next((option for option in options if hmac.compare_digest(self._action(draft,option),raw)),None)
        if choice is None:
            return 'finance_expired'
        if choice in ('save','cancel'):
            result = self.save(db,actor,workspace,accounts,draft['id'],state['data']) if choice=='save' else 'finance_cancelled'
            db.execute('DELETE FROM telegram_finance_drafts WHERE user_id=?',(actor['id'],))
            return result
        data = state['data']
        if state['step']=='direction':
            data['kind'] = choice
            state['step'] = 'category' if preferences['mode']=='detailed' else self._quick_step(data,state['payment'])
        elif state['step']=='category':
            data['category'] = choice
            state['step'] = 'payment'
        elif state['step']=='payment':
            state.update(step='account', payment=choice)
        elif state['step']=='account':
            data.update(account_id=choice, currency=accounts[choice]['currency'])
            state['step'] = 'confirm'
        # A retry may present only the step it originally advanced. A later
        # message or callback can already have replaced this private draft.
        db.execute('UPDATE telegram_finance_drafts SET revision=revision+1,payload=?,source_digest=? WHERE user_id=?',
                   (self._encrypt(state),receipt_digest,actor['id']))
        return 'finance_draft'

    def save(self, db, actor, workspace, accounts, draft_id, data):
        account = accounts.get(data['account_id'])
        if not account or account['currency'] != data['currency'] or data['kind'] not in DIRECTIONS:
            return 'finance_accounts'
        op = {'id':str(uuid.uuid5(NAMESPACE,'op:'+draft_id)), 'record_id':str(uuid.uuid5(NAMESPACE,'record:'+draft_id)),
              'action':'record.put','kind':'transaction','visibility':'private','audience':[],'revision':0,'data':data}
        db.execute('SAVEPOINT telegram_finance')
        try:
            result = self.backend._record_operation(actor, workspace, op, connection=db)
            require(result['status']=='accepted' and result['id']==op['id']
                    and result['record_id']==op['record_id'] and result['revision']==1, 'telegram_finance_not_accepted')
        except Failure:
            db.execute('ROLLBACK TO SAVEPOINT telegram_finance')
            state = 'finance_rejected'
        else:
            state = 'finance_saved'
        db.execute('RELEASE SAVEPOINT telegram_finance')
        return state

FINANCE_CHOICES = {
    'ru': dict(direction='Выберите тип операции', category='Выберите категорию', payment='Как вы заплатили или получили деньги?',
               account='Выберите счёт', confirm='Проверьте операцию', unavailable='Подходящего счёта нет. Проверьте настройки в ULADIM.',
               expense='Расход', income='Доход', cash='Наличные', card='Карта', save='Сохранить', cancel='Отменить',
               food='Еда', transport='Транспорт', shopping='Покупки', housing='Дом', health='Здоровье',
               leisure='Досуг', education='Образование', other='Другое'),
    'en': dict(direction='Choose the transaction type', category='Choose a category', payment='How did you pay or receive the money?',
               account='Choose an account', confirm='Review the transaction', unavailable='No matching account. Check your ULADIM settings.',
               expense='Expense', income='Income', cash='Cash', card='Card', save='Save', cancel='Cancel',
               food='Food', transport='Transport', shopping='Shopping', housing='Home', health='Health',
               leisure='Leisure', education='Education', other='Other'),
    'uz-Latn': dict(direction='Amal turini tanlang', category='Toifani tanlang', payment='Pul qanday to‘landi yoki olindi?',
                    account='Hisobni tanlang', confirm='Amalni tekshiring', unavailable='Mos hisob yo‘q. ULADIM sozlamalarini tekshiring.',
                    expense='Xarajat', income='Daromad', cash='Naqd pul', card='Karta', save='Saqlash', cancel='Bekor qilish',
                    food='Ovqat', transport='Transport', shopping='Xaridlar', housing='Uy', health='Sog‘liq',
                    leisure='Hordiq', education='Ta’lim', other='Boshqa'),
}

"""Parse a chat capture without choosing an account or changing the ledger."""

from dataclasses import dataclass
import re
from typing import Literal

from .service import MAX_MINOR


Direction = Literal['income', 'expense']
CaptureStatus = Literal['finance', 'not_finance', 'needs_clarification']


@dataclass(frozen=True)
class FinanceCapture:
    status: CaptureStatus
    memo: str
    direction: Direction | None = None
    currency: str | None = None
    amount_minor: int | None = None
    flags: tuple[str, ...] = ()


# Keep precision aligned with the Web money editor. Codes recognized in free
# text follow its currency fallback picker, including all 0/3-decimal codes.
_ZERO_DIGITS = frozenset('JPY KRW VND CLP ISK PYG UGX XAF XOF'.split())
_THREE_DIGITS = frozenset('BHD JOD KWD OMR TND IQD LYD'.split())
_ISO_CODES = '''AED AFN ALL AMD ARS AUD AZN BAM BDT BGN BHD BND BOB BRL BWP BYN
CAD CHF CLP CNY COP CRC CZK DKK DZD EGP EUR GBP GEL GHS HKD HUF IDR ILS INR IQD ISK
JOD JPY KES KGS KHR KRW KWD KZT LAK LBP LKR LYD MAD MDL MKD MNT MOP MUR MXN MYR NGN
NOK NPR NZD OMR PEN PHP PKR PLN PYG QAR RON RSD RUB SAR SEK SGD THB TJS TMT TND TRY
TWD TZS UAH UGX USD UYU UZS VND XAF XOF ZAR'''.split()
_CURRENCY_WORDS = {
    'RUB': r'рублей|рубля|рубль|руб\.?|rubles?|rub',
    'UZS': r'с[ўу]м(?:ов|а|лар)?|so[ʻ‘’\'ʼ]?m(?:lar)?|uzs',
    'USD': r'доллар(?:ов|а)?|долл\.?|dollars?|usd',
    'EUR': r'евро|euros?|eur',
    'JPY': r'[ий]ен(?:а|ы)?|yen|jpy',
    'KWD': r'kwd',
}
_CURRENCY = re.compile(
    r'(?P<symbol>[₽$€¥])|(?<![^\W\d])(?:'
    + '|'.join(f'(?P<{code}>(?i:{words}))' for code, words in _CURRENCY_WORDS.items())
    + r'|(?P<iso>' + '|'.join(_ISO_CODES) + r'))(?![^\W\d])'
)
_SYMBOLS = {'₽': 'RUB', '€': 'EUR', '$': 'USD', '¥': 'JPY'}
_SPACES = ' \u00a0\u202f\u2009'
_AMOUNT = re.compile(rf'(?P<sign>[+−-][{_SPACES}]*)?(?P<number>[0-9]+(?:[{_SPACES}.,]+[0-9]+)*)')
_PREFIX_SIGN = re.compile(rf'(?<![\w+−-])([+−-])[{_SPACES}]*$')
_NUMERIC_DATE = re.compile(
    r'(?<!\d)(?:[0-9]{4}[-/.][0-9]{1,2}[-/.][0-9]{1,2}|'
    r'[0-9]{1,2}[/-][0-9]{1,2}(?:[/-][0-9]{2,4})?|'
    r'[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{2,4}|[0-9]{1,2}:[0-9]{2})(?!\d)'
)


def _words(alternatives: str) -> re.Pattern[str]:
    return re.compile(r'(?<!\w)(?:' + alternatives + r')(?!\w)', re.IGNORECASE)


_CASH_PAYMENT = (r'наличными|наличн(?:ые|ых)|наличк(?:а|ой|у)|(?:(?:in|with)\s+)?cash|'
                 r'naqd(?:ga|\s+pul(?:ga)?)?|нақд(?:га|\s+пул(?:га)?)?')
# Match agreeing adjectives and possessives, regardless of the card's description.
_RU_CARD_MODIFIERS = r'(?:(?:[а-яё]+(?:ой|ей|ою|ею|ую|юю)|его|е[её]|их)\s+)*'
_EN_CARD = r'(?:(?:a|the|my|your)\s+)?(?:(?:debit|credit)\s+)?card'
_CARD_PAYMENT = (rf'{_RU_CARD_MODIFIERS}(?:картой|картою|карточкой)|'
                 rf'(?:на|по|с|со|через)\s+{_RU_CARD_MODIFIERS}(?:карт[уеы]|карточк[уеи])|'
                 rf'(?:by|with|on|to|from|via)\s+{_EN_CARD}|'
                 r'karta(?:da|dan|ga|\s+(?:orqali|bilan))|kartam(?:ga|dan|da)|'
                 r'карта(?:да|дан|га|\s+(?:орқали|билан))|картам(?:га|дан|да)')
_PAYMENT_HINT = _words(
    rf'(?P<negative>(?:не|not|no|without)\s+(?:{_CASH_PAYMENT}|{_CARD_PAYMENT})|'
    rf'(?:{_CASH_PAYMENT}|{_CARD_PAYMENT})\s+(?:emas|эмас)|'
    rf'без\s+(?:наличных|{_RU_CARD_MODIFIERS}(?:карты|карточки))|(?:not|no|without)\s+{_EN_CARD})|'
    rf'(?P<cash>{_CASH_PAYMENT})|(?P<card>{_CARD_PAYMENT})'
)
_PAYMENT_REVIEW_CUES = _words(
    r'не|ни|нет|без|или|либо|вместо|но|(?<=,)\s*а|'
    r'возможно|вероятно|наверное|кажется|похоже|может|неуверен\w*|'
    r"no|not|without|neither|nor|instead|rather\s+than|or|but|maybe|perhaps|probably|possibly|"
    r"unsure|uncertain|i\s+(?:think|guess)|[a-z]+n['’]t|"
    r"emas|yo[ʻ‘’'ʼ]?q|yoki|yoxud|ammo|lekin|balki|ehtimol|shekilli|bilmayman|"
    r'эмас|йўқ|йуқ|ёки|ёхуд|аммо|лекин|балки|эҳтимол|шекилли|билмайман'
)
_PAYMENT_REFERENCE = _words(
    r'карт(?:а|у|е|ы|ой|ою|ами|ах)|карточк\w*|наличн\w*|наличк\w*|'
    r'сч[её]т(?:а|у|ом|е|ов|ами|ах)?|кошел[её]к|кошельк\w*|'
    r'cards?|cash|wallets?|accounts?|karta\w*|hisob\w*|hamyon\w*|naqd\w*|'
    r'карта\w*|ҳисоб\w*|ҳамён\w*|нақд\w*'
)


def parse_payment_hint(text: str) -> Literal['cash', 'card', 'ambiguous'] | None:
    """Recognize payment wording without deriving an account, amount, or currency."""
    hints = {match.lastgroup for match in _PAYMENT_HINT.finditer(text)}
    if not hints:
        return None
    if len(hints) > 1 or 'negative' in hints:
        return 'ambiguous'
    return 'cash' if 'cash' in hints else 'card'


def payment_needs_review(text: str) -> bool:
    """Detect qualified or unresolved payment wording independently of the selected hint."""
    if '?' in text or _PAYMENT_REVIEW_CUES.search(text):
        return True
    remainder, matches = _PAYMENT_HINT.subn(' ', text)
    return matches > 1 or bool(_PAYMENT_REFERENCE.search(remainder))


_INCOME = _words(
    r'доходы?|зарплат[ауы]|заработал[аи]?|получил[аи]?|income|salary|paycheck|earned|'
    r'daromad|kirim|maosh|oylik|pul oldim|даромад|кирим|маош|ойлик|пул олдим'
)
_EXPENSE = _words(
    r'расходы?|потратил[аи]?|заплатил[аи]?|оплатил[аи]?|купил[аи]?|expense|spent|paid|bought|'
    r'xarajat|chiqim|to[ʻ‘’\'ʼ]?ladim|sarfladim|sotib oldim|харажат|чиқим|тўладим|сарфладим|сотиб олдим'
)
_BARE_EXPENSE = _words(
    r'кофе|coffee|qahva|қаҳва|такси|taxi|taksi|обед|lunch|tushlik|тушлик|'
    r'проезд|продукты|бензин|non|нон'
)
_TRANSFER = _words(r'перевод(?:ы)?|перев[её]л[аи]?|перевести|transfer(?:red|s)?|o[ʻ‘’\'ʼ]?tkazma|ўтказма')
_REFUND = _words(r'возврат|вернул[аи]?|refund(?:ed|s)?|chargeback|qaytarim|qaytarildi|қайтарим|қайтарилди')
_PLAN = _words(
    r'план(?:ирую)?|надо|нужно|купить|заплатить|потратить|оплатить|позвонить|'
    r'plan(?:ned)?|need to|will|budget|buy|to pay|reja|kerak|sotib olish|'
    r'to[ʻ‘’\'ʼ]?lash|режа|керак|сотиб олиш|тўлаш'
)
_NOT_A_RECORD = _words(
    r'не (?:записывай|добавляй|сохраняй)|сколько стоит|проверь|'
    r'do not (?:record|save)|don[’\']t (?:record|save)|how much|'
    r'yozma|saqlama|qancha turadi|ёзма|сақлама|қанча туради|'
    r'не\s+(?:(?:был[аио]?|стал[аи]?|мог(?:ла|ли)?)\s+)?'
    r'(?:(?:по)?трат\w*|заплат\w*|плат\w*|оплат\w*|куп\w*|покуп\w*|получ\w*|зарабат\w*|заработ\w*)|'
    r"(?:did|do|does|have|has|had|was|were|would|could|will)\s+not|"
    r"(?:didn|don|doesn|haven|hasn|hadn|wasn|weren|wouldn|couldn|won|can)[’']t|never|"
    r"not\s+(?:spent|paid|bought|earned|received)|(?:не|not)(?=\s+[+−-]?\s*[0-9])|"
    r"to[ʻ‘’'ʼ]?lamad\w*|sarflamad\w*|olmad\w*|ishlamad\w*|"
    r"тўламад\w*|сарфламад\w*|олмад\w*|ишламад\w*"
)
_DATE_WORDS = _words(
    r'вчера|сегодня|завтра|позавчера|послезавтра|yesterday|today|tomorrow|'
    r'kecha|bugun|ertaga|кеча|бугун|эртага|'
    r'в (?:понедельник|вторник|среду|четверг|пятницу|субботу|воскресенье)|'
    r'(?:on|last|next) (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|'
    r'(?:прошл\w+|позапрошл\w+|минувш\w+)\s+(?:недел\w*|месяц\w*|год\w*)|'
    r'(?:недел\w*|месяц\w*|год\w*|дн\w*)\s+назад|'
    r'(?:last|previous)\s+(?:week|month|year)|(?:days?|weeks?|months?|years?)\s+ago|'
    r"o[ʻ‘’'ʼ]?tgan\s+(?:hafta\w*|oy\w*|yil\w*)|ўтган\s+(?:ҳафта\w*|ой\w*|йил\w*)|"
    r'(?:kun|hafta|oy|yil)\s+(?:oldin|avval)|(?:кун|ҳафта|ой|йил)\s+(?:олдин|аввал)'
)
_SHORT_DATE = re.compile(r'(?:0?[1-9]|[12][0-9]|3[01])\.(?:0?[1-9]|1[0-2])')


def _connected_currencies(text: str, start: int, end: int,
                          currencies: list[re.Match[str]]) -> tuple[int, int, list[re.Match[str]]]:
    paired = []
    for currency in reversed(currencies):
        if currency.end() <= start and not text[currency.end():start].strip(_SPACES):
            start = currency.start()
            paired.append(currency)
    for currency in currencies:
        if currency.start() >= end and not text[end:currency.start()].strip(_SPACES):
            end = currency.end()
            paired.append(currency)
    return start, end, paired


def _currency_value(currencies: list[re.Match[str]], default: str | None) -> tuple[str | None, str | None]:
    codes = {match['iso'] or match.lastgroup for match in currencies if match.lastgroup != 'symbol'}
    symbols = {match['symbol'] for match in currencies if match.lastgroup == 'symbol'}
    codes.update(_SYMBOLS[symbol] for symbol in symbols - {'$', '¥'})
    for symbol in symbols & {'$', '¥'}:
        if _SYMBOLS[symbol] not in codes and default != _SYMBOLS[symbol]:
            return None, 'ambiguous_currency'
        codes.add(_SYMBOLS[symbol])
    if len(codes) > 1:
        return None, 'conflicting_currency'
    if codes:
        return codes.pop(), None
    if default is None:
        return None, 'missing_currency'
    return default, 'currency_from_default'


def _minor_digits(number: str, currency: str) -> tuple[int | None, str | None]:
    scale = 0 if currency in _ZERO_DIGITS else 3 if currency in _THREE_DIGITS else 2
    separators = set(number) & {'.', ','}
    integer, fraction = number, ''
    if len(separators) == 2:
        decimal = '.' if number.rfind('.') > number.rfind(',') else ','
        integer, fraction = number.rsplit(decimal, 1)
        if decimal in integer:
            return None, 'invalid_grouping'
    elif separators:
        separator = next(iter(separators))
        if number.count(separator) == 1:
            integer, fraction = number.split(separator)
            if re.fullmatch(r'[1-9][0-9]{0,2}', integer) and re.fullmatch(r'[0-9]{3}', fraction):
                return None, 'ambiguous_separator'
    if fraction and not re.fullmatch(r'[0-9]+', fraction):
        return None, 'invalid_grouping'
    if len(fraction) > scale:
        return None, 'amount_precision'
    grouping = {char for char in integer if not char.isascii() or not char.isdigit()}
    if grouping:
        if not grouping.issubset(set(_SPACES)) and len(grouping) > 1:
            return None, 'invalid_grouping'
        pattern = re.escape(''.join(grouping))
        if not re.fullmatch(rf'[1-9][0-9]{{0,2}}(?:[{pattern}][0-9]{{3}})+', integer):
            return None, 'invalid_grouping'
        integer = re.sub(rf'[{pattern}]', '', integer)
    digits = (integer + fraction.ljust(scale, '0')).lstrip('0')
    if not digits or len(digits) > len(str(MAX_MINOR)) or int(digits) > MAX_MINOR:
        return None, 'invalid_amount'
    return int(digits), None


def parse_finance_text(text: str, *, default_currency: str | None = None,
                       direction_hint: Direction | None = None) -> FinanceCapture:
    """Classify free text. Only a ``finance`` result is complete for review/saving."""
    if direction_hint not in (None, 'income', 'expense'):
        raise ValueError('Invalid finance direction hint')
    if default_currency is not None:
        default_currency = default_currency.strip().upper()
        if not re.fullmatch(r'[A-Z]{3}', default_currency):
            raise ValueError('Invalid default currency')
    currencies = list(_CURRENCY.finditer(text))
    dates = list(_NUMERIC_DATE.finditer(text))
    amounts = []
    for amount in _AMOUNT.finditer(text):
        if any(amount.start() < date.end() and date.start() < amount.end() for date in dates):
            continue
        start, end, paired = _connected_currencies(text, *amount.span(), currencies)
        previous = text[start - 1] if start else ''
        joined_amounts = bool(amount['sign'] and previous.isdigit())
        if (((previous.isalnum() or previous == '_') and not joined_amounts)
                or (end < len(text) and (text[end].isalnum() or text[end] == '_'))):
            continue
        sign = (amount['sign'] or '').strip()
        prefix = _PREFIX_SIGN.search(text[:start]) if start < amount.start() else None
        if prefix:
            start = prefix.start()
        amounts.append((amount, start, end, paired, sign, prefix[1] if prefix else ''))

    income, expense = bool(_INCOME.search(text)), bool(_EXPENSE.search(text))
    transfer, refund = bool(_TRANSFER.search(text)), bool(_REFUND.search(text))
    memo = text.strip()
    bare_expense = False
    if len(amounts) == 1:
        _, start, end, _, _, _ = amounts[0]
        memo = (text[:start] + text[end:]).strip()
        bare_expense = bool(_BARE_EXPENSE.fullmatch(_DATE_WORDS.sub('', memo).strip(' .,:')))
    number_only = len(amounts) == 1 and not memo
    if not (currencies or direction_hint or income or expense or transfer or refund or bare_expense or number_only
            or any(sign or prefix for _, _, _, _, sign, prefix in amounts)):
        return FinanceCapture('not_finance', text)

    flags = []
    if transfer:
        flags.append('transfer')
    if refund:
        flags.append('refund')
    if _PLAN.search(text):
        flags.append('planned')
    if '?' in text or _NOT_A_RECORD.search(text):
        flags.append('not_a_record_request')
    if len(memo) > 2000:
        flags.append('memo_too_long')
    if dates or _DATE_WORDS.search(text):
        flags.append('date')
    if len(amounts) != 1:
        flags.append('missing_amount' if not amounts else 'multiple_amounts')
        return FinanceCapture('needs_clarification', text, flags=tuple(flags))

    amount, start, _, paired, sign, prefix = amounts[0]
    directions = {direction_hint} - {None}
    if income or '+' in (sign, prefix):
        directions.add('income')
    if expense or {'−', '-'} & {sign, prefix}:
        directions.add('expense')
    direction = next(iter(directions)) if len(directions) == 1 else None
    if len(directions) > 1:
        flags.append('conflicting_direction')
    elif direction is None and not (transfer or refund):
        if bare_expense:
            direction = 'expense'
            flags.append('direction_inferred')
        else:
            flags.append('missing_direction')
    if (sign and prefix) or (start and text[start - 1] in '+−-'):
        flags.append('invalid_amount')
    if not (sign or prefix or paired) and _SHORT_DATE.fullmatch(amount['number']) and 'date' not in flags:
        flags.append('date')
    if len(paired) != len(currencies):
        flags.append('unpaired_currency')
    currency, currency_flag = _currency_value(paired, default_currency)
    if currency_flag:
        flags.append(currency_flag)
    amount_minor, amount_flag = _minor_digits(amount['number'], currency) if currency else (None, None)
    if amount_flag:
        flags.append(amount_flag)
    safe_flags = {'direction_inferred', 'currency_from_default'}
    status = 'needs_clarification' if set(flags) - safe_flags else 'finance'
    return FinanceCapture(status, memo, direction, currency, amount_minor, tuple(flags))

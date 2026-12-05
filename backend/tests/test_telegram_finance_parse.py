import unittest

from backend.service import MAX_MINOR
from backend.telegram_finance_parse import parse_finance_text, parse_payment_hint, payment_needs_review


class TelegramFinanceParseTests(unittest.TestCase):
    def test_payment_hint_detects_complete_forms_in_supported_languages(self):
        cases = {
            'cash':('−350 рублей НАЛИЧНЫМИ','paid 350 EUR in cash','+25 000 UZS naqd pul','10 000 сўм нақдга'),
            'card':('+350 рублей на карту','−350 ₽ карточкой','−350 ₽ моей банковской картой',
                    '−350 RUB с моей зарплатной карты','paid 350 EUR with my debit card',
                    '+25 000 UZS kartamga','−10 000 сўм карта орқали'),
            'ambiguous':('−350 ₽ наличными или картой','−350 ₽ не наличными','−350 ₽ без карты',
                         '−350 RUB не моей банковской картой','−350 RUB не моей зарплатной картой',
                         '−350 RUB не своей личной картой','−350 RUB не с моей карты',
                         '−350 RUB не через чужую виртуальную карту','−350 RUB без вашей новой карточки',
                         '−350 RUB с моей личной карты или наличными',
                         '−350 EUR not by card','−350 EUR without a card','−350 EUR not in cash',
                         '−350 UZS naqd pul emas','−350 UZS карта орқали эмас'),
            None:('кофе 300 ₽','кофе 350 рублей','buy a birthday card','карта лояльности','cashback','cardboard',
                  'банкнота наличнымислово','kartadagi')
        }
        for expected, messages in cases.items():
            for message in messages:
                with self.subTest(message=message):
                    self.assertEqual(parse_payment_hint(message),expected)

    def test_payment_review_covers_cues_and_unresolved_references(self):
        for message in ('−350 RUB не своей, а чужой картой', '−350 EUR without my prepaid card',
                        '−350 UZS kartam bilan emas', '−350 UZS картам билан эмас',
                        '−350 RUB с резервного счёта', '−350 EUR by card, from my credit card',
                        '−350 UZS karta orqali yoki hamyondan', '−350 UZS карта орқали?'):
            with self.subTest(message=message):
                self.assertTrue(payment_needs_review(message))
        for message in ('кофе 300 ₽', '−350 RUB моей зарплатной картой', '−350 EUR by card',
                        '−350 UZS карта орқали', 'coffee 300 EUR cardboard sleeve'):
            with self.subTest(message=message):
                self.assertFalse(payment_needs_review(message))

    def test_russian_captures(self):
        examples = (
            ('кофе 300 рублей', 'expense', 'RUB', 30000, 'кофе'),
            ('Кофе 300', 'expense', 'RUB', 30000, 'Кофе'),
            ('−350', 'expense', 'RUB', 35000, ''),
            ('зарплата +50 000 ₽', 'income', 'RUB', 5000000, 'зарплата'),
            ('проезд 70,50руб.', 'expense', 'RUB', 7050, 'проезд'),
            ('+₽350 Премия', 'income', 'RUB', 35000, 'Премия'),
        )
        for message, direction, currency, minor, memo in examples:
            with self.subTest(message=message):
                capture = parse_finance_text(message, default_currency='RUB')
                self.assertEqual(capture.status, 'finance')
                self.assertEqual((capture.direction, capture.currency, capture.amount_minor, capture.memo),
                                 (direction, currency, minor, memo))

    def test_words_in_english_and_both_uzbek_scripts(self):
        examples = (
            ('paid €7,50 Lunch', 'expense', 'EUR', 750),
            ('salary 50 EUR', 'income', 'EUR', 5000),
            ('+75 000,50 сўм', 'income', 'UZS', 7500050),
            ('Maosh 80 000 so‘m', 'income', 'UZS', 8000000),
            ('тўладим 10 000 сўм', 'expense', 'UZS', 1000000),
            ("To'ladim 20\u00a0000 UZS", 'expense', 'UZS', 2000000),
            ('Маош 30\u202f000 сўм', 'income', 'UZS', 3000000),
        )
        for message, direction, currency, minor in examples:
            with self.subTest(message=message):
                capture = parse_finance_text(message)
                self.assertEqual(capture.status, 'finance')
                self.assertEqual((capture.direction, capture.currency, capture.amount_minor),
                                 (direction, currency, minor))

    def test_exact_precision_grouping_and_limit(self):
        accepted = (
            ('+1,234.56 EUR', 123456), ('+1.234,56 EUR', 123456),
            ('+1 234\u202f567,89 EUR', 123456789), ('+1,234,567 JPY', 1234567),
            ('+0.123 KWD', 123), ('+2 000.123 KWD', 2000123), ('+9999999999999,99 RUB', MAX_MINOR),
        )
        rejected = (
            ('12 34 RUB', 'invalid_grouping'), ('1  234 RUB', 'invalid_grouping'),
            ('1,23,456 EUR', 'invalid_grouping'), ('1 234,567.89 EUR', 'invalid_grouping'),
            ('1.1 JPY', 'amount_precision'), ('1.1234 KWD', 'amount_precision'),
            ('1,234 EUR', 'ambiguous_separator'), ('+1,234 KWD', 'ambiguous_separator'),
            ('0 RUB', 'invalid_amount'),
            ('+10000000000000 RUB', 'invalid_amount'),
        )
        for message, minor in accepted:
            with self.subTest(message=message):
                capture = parse_finance_text(message)
                self.assertEqual(capture.status, 'finance')
                self.assertEqual(capture.amount_minor, minor)
        for message, reason in rejected:
            with self.subTest(message=message):
                capture = parse_finance_text(message)
                self.assertEqual(capture.status, 'needs_clarification')
                self.assertIn(reason, capture.flags)
                self.assertIsNone(capture.amount_minor)

    def test_currency_and_direction_require_evidence(self):
        self.assertIn('missing_currency', parse_finance_text('кофе 300').flags)
        self.assertIn('ambiguous_currency', parse_finance_text('coffee $5').flags)
        self.assertIn('ambiguous_currency', parse_finance_text('coffee $5', default_currency='CAD').flags)
        self.assertIn('conflicting_currency', parse_finance_text('€20 RUB').flags)
        for capture in (parse_finance_text('coffee $5', default_currency='usd'),
                        parse_finance_text('USD $5 coffee')):
            self.assertEqual((capture.status, capture.currency, capture.amount_minor), ('finance', 'USD', 500))
        hinted = parse_finance_text('300', default_currency='RUB', direction_hint='income')
        self.assertEqual((hinted.status, hinted.direction), ('finance', 'income'))
        self.assertIn('currency_from_default', hinted.flags)
        self.assertIn('conflicting_direction', parse_finance_text('−30 ₽', direction_hint='income').flags)
        for message in ('350', 'подарок 500 ₽', 'gift USD 500', 'sovg‘a 500 UZS'):
            with self.subTest(message=message):
                capture = parse_finance_text(message, default_currency='RUB')
                self.assertEqual(capture.status, 'needs_clarification')
                self.assertIsNone(capture.direction)
                self.assertIn('missing_direction', capture.flags)

    def test_ambiguous_intent_is_never_complete(self):
        examples = (
            ('зарплата −350 RUB', 'conflicting_direction'),
            ('расход и доход 350 рублей', 'conflicting_direction'),
            ('кофе 350 ₽ и 400 ₽', 'multiple_amounts'),
            ('−350+400 ₽', 'multiple_amounts'),
            ('перевод 350 RUB', 'transfer'), ('refund 350 EUR', 'refund'),
            ('купить кофе за 300 ₽', 'planned'), ('reja 30 UZS', 'planned'),
            ('кофе 300 рублей 2026-12-01', 'date'), ('кофе 300 вчера', 'date'),
            ('coffee €3 last Monday', 'date'), ('кофе 12.12', 'date'),
            ('кофе +--350 RUB', 'invalid_amount'),
            ('кофе 1 тыс. рублей', 'unpaired_currency'),
            ('ты заплатил 350 рублей?', 'not_a_record_request'),
            ('не записывай расход 500 ₽', 'not_a_record_request'),
            ('+' + '1 ₽ ' + 'a' * 2001, 'memo_too_long'),
        )
        for message, reason in examples:
            with self.subTest(message=message):
                capture = parse_finance_text(message, default_currency='RUB')
                self.assertEqual(capture.status, 'needs_clarification')
                self.assertIn(reason, capture.flags)

    def test_plain_tasks_keep_their_text(self):
        for message in ('позвонить маме в 3', 'купить 2 лампы', 'кофе с мамой в 3',
                        'meet at 12:30', 'yangi 2 chiroq sotib olish', 'встреча 2026-12-01'):
            with self.subTest(message=message):
                capture = parse_finance_text(message, default_currency='RUB')
                self.assertEqual((capture.status, capture.memo), ('not_finance', message))

    def test_memo_preserves_case_punctuation_and_whitespace(self):
        capture = parse_finance_text('КофЕ:  Двойной!\n+50 000 RUB\nс сахаром')
        self.assertEqual(capture.memo, 'КофЕ:  Двойной!\n\nс сахаром')

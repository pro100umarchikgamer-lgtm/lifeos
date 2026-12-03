"""Daily commands use personal records and honor the current chat grant."""
import datetime as dt
from unittest import TestCase, skipUnless
from uuid import uuid4

from backend.tests import test_telegram_pilot as fixture
from backend.telegram_pilot import TelegramPilot
from backend.telegram_worker import Poller


class ChatScenarios(fixture.PilotFixture):
    def set_access(self, planning=True, finance_read=False):
        return self.request(self.owner, 'telegram/chat-access', 'POST',
                            {'planning': planning, 'finance_read': finance_read})

    def put(self, actor, workspace, kind, data, visibility='private'):
        record = str(uuid4())
        operation = {'id': str(uuid4()), 'action': 'record.put', 'record_id': record,
                     'revision': 0, 'kind': kind, 'visibility': visibility, 'audience': [], 'data': data}
        result = self.backend.batch(actor, workspace, [operation])['results'][0]
        self.assertEqual(result['status'], 'accepted', result)
        return record

    def message(self, number, text):
        return self.pilot.process(self.update(number, text))

    def render(self, reply):
        sent = []
        self.pilot.chat.send_panel(reply, sent.append)
        self.assertEqual(len(sent), 1)
        return sent[0]

    def callback(self, number, token, sender=fixture.SENDER):
        return {'update_id': number, 'callback_query': {
            'id': f'callback-{number}', 'data': token, 'from': {'id': sender, 'is_bot': False},
            'message': {'message_id': 25, 'chat': {'type': 'private', 'id': sender},
                        'from': {'id': self.pilot.bot_id, 'is_bot': True}},
        }}

    def test_opt_in_task_list_and_completion_exclude_family_and_other_account(self):
        self.link()
        self.assertEqual(self.request(self.owner, 'telegram/chat-access')[1],
                         {'planning': False, 'finance_read': False})
        self.assertEqual(self.message(2, '/tasks').destination, 'settings')
        self.assertEqual(self.set_access(), (200, {'planning': True, 'finance_read': False}))
        family = self.workspace(self.owner, 'family')
        data = {'title': 'Задача в семье', 'completed': 0, 'assignment': 'any', 'assignees': [], 'review': 0}
        self.put(self.owner, family, 'task', data)
        self.put(self.other, self.other_personal, 'task', {**data, 'title': 'Чужая задача'})
        self.assertEqual(self.message(3, '/task Проверить счёт').kind, 'created')
        reply = self.render(self.message(4, '/tasks'))
        self.assertIn('Проверить счёт', reply.description)
        self.assertNotIn('Задача в семье', reply.description)
        self.assertNotIn('Чужая задача', reply.description)
        self.assertEqual(len(reply.buttons), 1)
        token = reply.buttons[0][1]
        self.link(self.other, sender=fixture.OTHER_SENDER, number=5)
        denied = self.pilot.process(self.callback(6, token, fixture.OTHER_SENDER))
        self.assertNotIn('отмечена', denied.description)
        update = self.callback(7, token)
        self.assertIn('отмечена выполненной', self.pilot.process(update).description)
        restarted = TelegramPilot(self.backend, self.settings)
        self.assertIsNone(restarted.process(update))
        self.assertIn('устарела', restarted.process(self.callback(8, token)).description)
        self.assertEqual(self.tasks()[0]['data']['completed'], 1)
        self.assertEqual(self.tasks(self.owner, family)[0]['data']['completed'], 0)

    def test_optout_unlink_and_new_grant_invalidate_deferred_chat_data_and_buttons(self):
        self.link()
        self.set_access()
        self.message(2, '/task Secret')
        deferred = self.message(3, '/tasks')
        token = self.render(deferred).buttons[0][1]
        self.set_access(planning=False, finance_read=True)
        sent = []
        self.pilot.chat.send_panel(deferred, sent.append)
        self.assertEqual(sent, [])
        self.assertIn('устарела', self.pilot.process(self.callback(4, token)).description)
        self.set_access(planning=True, finance_read=True)
        self.pilot.chat.send_panel(deferred, sent.append)
        self.assertEqual(sent, [])
        self.assertIn('устарела', self.pilot.process(self.callback(5, token)).description)
        post_consent = self.message(6, '/tasks')
        token = self.render(post_consent).buttons[0][1]
        self.now += 601
        self.assertIn('устарела', self.pilot.process(self.callback(7, token)).description)
        self.assertEqual(self.message(8, '/disconnect').kind, 'disconnected')
        self.pilot.chat.send_panel(post_consent, sent.append)
        self.assertEqual(sent, [])
        self.link(number=9)
        self.assertEqual(self.request(self.owner, 'telegram/chat-access')[1],
                         {'planning': False, 'finance_read': False})
        self.assertEqual(self.tasks()[0]['data']['completed'], 0)

    def test_private_note_calendar_and_unknown_text(self):
        self.link()
        self.set_access()
        ambiguous = self.update(2, 'Возможно завтра')
        self.assertIn('/task', self.pilot.process(ambiguous).description)
        self.assertIsNone(self.pilot.process(ambiguous))
        self.assertEqual(self.tasks(), [])
        note = self.update(3, '/note Қайд №1')
        self.assertIn('сохранена', self.pilot.process(note).description)
        self.assertIsNone(self.pilot.process(note))
        notes = self.render(self.message(4, '/notes'))
        self.assertEqual(notes.description.count('Қайд №1'), 1)
        local = dt.datetime.fromtimestamp(self.now+3600, dt.timezone.utc).replace(tzinfo=None)
        self.put(self.owner, self.personal, 'event', {'title': 'Личная встреча',
            'schedule': {'localStart': local.isoformat(timespec='minutes'), 'timezone': 'UTC',
                         'allDay': False, 'repeat': 'none', 'interval': 1, 'until': None}})
        self.assertIn('Личная встреча', self.render(self.message(5, '/calendar')).description)
        self.assertEqual(self.message(6, '/event Завтра').destination, 'calendar')
        self.assertEqual(self.message(7, '/family').destination, 'family')

    def test_finance_read_is_separate_and_uses_exact_integer_balances(self):
        self.link()
        self.set_access()
        self.assertEqual(self.message(2, '/balance').destination, 'settings')
        self.set_access(planning=False, finance_read=True)
        self.assertEqual(self.message(3, '/tasks').destination, 'settings')
        self.assertEqual(self.message(4, '/finance 500 RUB').kind, 'finance_disabled')
        account = self.put(self.owner, self.personal, 'account',
                           {'name': 'Личный', 'currency': 'RUB', 'opening_minor': 100001})
        for kind, amount in (('income', 50000), ('expense', 351)):
            self.put(self.owner, self.personal, 'transaction',
                     {'kind': kind, 'amount_minor': amount, 'currency': 'RUB', 'date': '2027-01-15',
                      'label': 'Синтетическая операция', 'account_id': account})
        self.put(self.other, self.other_personal, 'account',
                 {'name': 'Чужой', 'currency': 'EUR', 'opening_minor': 999999})
        euros = self.put(self.owner, self.personal, 'account',
                         {'name': 'Евро', 'currency': 'EUR', 'opening_minor': 25})
        self.put(self.owner, self.personal, 'transfer',
                 {'from_id': account, 'to_id': euros, 'sent_minor': 2000, 'received_minor': 19, 'date': '2027-01-16'})
        balance = self.render(self.message(5, '/balance')).description
        self.assertIn('1 476.50 RUB', balance)
        self.assertIn('0.44 EUR', balance)
        self.assertNotIn('Чужой', balance)
        ledger = self.render(self.message(6, '/transactions')).description
        self.assertIn('−3.51 RUB', ledger)
        self.assertIn('+500.00 RUB', ledger)
        self.assertIn('−20.00 RUB → +0.19 EUR', ledger)
        self.assertEqual(self.request(self.owner, 'telegram/chat-access', 'POST', {},
                                      csrf=False)[0], 403)

    def test_worker_sends_typed_mini_app_buttons_for_linked_start_and_secondary_commands(self):
        self.link()
        api_calls = []
        class Transport:
            def call(self, method, body):
                api_calls.append((method, body))

        worker = Poller(Transport(), self.pilot, lambda: None)
        worker._send(self.message(2, '/start uladim_open'))
        worker._send(self.message(3, '/import'))
        worker._send(self.message(4, '/export'))
        sent = [body for method, body in api_calls if method == 'sendMessage']
        launchers = [body['reply_markup']['inline_keyboard'][0][0] for body in sent]
        root = self.pilot.settings.site_origin + '/app?telegram=1&lang=ru'
        self.assertEqual([button['web_app']['url'] for button in launchers],
                         [root, root+'&view=account&section=personal-import',
                          root+'&view=account&section=data-export'])
        menus = [body['menu_button'] for method, body in api_calls if method == 'setChatMenuButton']
        self.assertEqual(menus, [{'type': 'web_app', **launchers[0]}])


class ChatSQLiteTests(ChatScenarios, TestCase):
    setUp = fixture.TelegramSQLiteTests.setUp


@skipUnless(fixture.DSN, 'Requires isolated lifeos_test PostgreSQL')
class ChatPostgresTests(ChatScenarios, TestCase):
    setUp = fixture.TelegramPostgresTests.setUp

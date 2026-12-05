"""Daily commands use personal records and honor the current chat grant."""
import datetime as dt
from unittest.mock import patch
from unittest import TestCase, skipUnless
from uuid import uuid4

from backend.tests import test_telegram_pilot as fixture
from backend.telegram_pilot import TelegramPilot
from backend.telegram_worker import Poller, TransportError


class RetryTransport:
    def __init__(self, update, failure='rate_limited', *, accepted_before_failure=False):
        self.update = update
        self.sent = []
        self.offsets = []
        self.attempts = 0
        self.failure = failure
        self.accepted_before_failure = accepted_before_failure

    def call(self, method, body):
        if method == 'getMe':
            return {'id': fixture.BOT_ID, 'username': fixture.BOT, 'is_bot': True}
        if method == 'getUpdates':
            self.offsets.append(body.get('offset'))
            return [self.update] if body.get('offset', 0) <= self.update['update_id'] else []
        if method != 'sendMessage':
            raise AssertionError(method)
        self.attempts += 1
        if self.failure:
            failure, self.failure = self.failure, None
            if self.accepted_before_failure:
                self.sent.append(body['text'])
            raise TransportError(failure)
        self.sent.append(body['text'])


class ProcessInterrupted(BaseException):
    pass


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
        self.pilot.chat.send_reply(reply, sent.append)
        self.assertEqual(len(sent), 1)
        return sent[0]

    def callback(self, number, token, sender=fixture.SENDER):
        return {'update_id': number, 'callback_query': {
            'id': f'callback-{number}', 'data': token, 'from': {'id': sender, 'is_bot': False},
            'message': {'message_id': 25, 'chat': {'type': 'private', 'id': sender},
                        'from': {'id': self.pilot.bot_id, 'is_bot': True}},
        }}

    def fail_once(self, update, category='rate_limited'):
        transport = RetryTransport(update, category)
        worker = Poller(transport, self.pilot, lambda: None)
        with self.assertRaisesRegex(TransportError, category):
            worker.step()
        self.assertIsNone(worker.offset)
        self.assertEqual(transport.sent, [])
        return transport

    def retry_after_restart(self, transport):
        worker = Poller(transport, TelegramPilot(self.backend, self.settings), lambda: None)
        worker.step()
        expected_offset = transport.update['update_id'] + 1
        self.assertEqual(worker.offset, expected_offset)
        attempts = transport.attempts
        worker.step()
        self.assertEqual(transport.offsets[-2:], [None, expected_offset])
        self.assertIsNone(worker.offset)
        self.assertEqual(transport.attempts, attempts)

    def test_success_or_unknown_result_is_not_resent_on_restart(self):
        self.link()
        self.set_access(finance_read=True)
        cases = ((None, False, 1), ('network_or_protocol', True, 1), ('network_or_protocol', False, 0))
        for index, (failure, accepted, expected) in enumerate(cases):
            note = f'Синтетическая заметка {index}'
            for row, command in enumerate(('/note ' + note, '/tasks', '/balance')):
                with self.subTest(failure=failure, accepted=accepted, command=command):
                    transport = RetryTransport(self.update(2 + index * 3 + row, command), failure,
                                               accepted_before_failure=accepted)
                    worker = Poller(transport, self.pilot, lambda: None)
                    if failure:
                        with self.assertRaisesRegex(TransportError, failure):
                            worker.step()
                        self.assertIsNone(worker.offset)
                    else:
                        worker.step()
                        self.assertEqual(transport.offsets, [None])
                    self.retry_after_restart(transport)
                    self.assertEqual((transport.attempts, len(transport.sent)), (1, expected))
            notes = [r['data']['body'] for r in self.backend.pull(self.owner, self.personal, 0)['records']
                     if r['kind'] == 'note']
            self.assertEqual(notes.count(note), 1)

    def test_permissions_checked_again_after_processing_before_provider_send(self):
        self.link()
        self.set_access(finance_read=True)
        for scenario, rebind in enumerate((False, True)):
            for index, command in enumerate(('/tasks', '/balance', '/note Синтетический черновик')):
                with self.subTest(command=command, rebind=rebind):
                    number = 2 + scenario * 10 + index
                    transport = self.fail_once(self.update(number, command))
                    restarted = TelegramPilot(self.backend, self.settings)
                    worker = Poller(transport, restarted, lambda: None)
                    original_send = worker._send

                    def change_access_then_send(reply):
                        if rebind:
                            self.assertEqual(self.request(self.owner, 'telegram/disconnect', 'POST')[0], 200)
                            self.link(number=100 + number)
                            self.set_access(finance_read=True)
                        else:
                            self.assertEqual(self.set_access(planning=False, finance_read=False)[0], 200)
                        original_send(reply)

                    with patch.object(worker, '_send', change_access_then_send):
                        worker.step()
                    worker.step()
                    self.assertEqual(transport.offsets[-1], number + 1)
                    self.assertEqual((transport.attempts, transport.sent), (1, []))
                    self.set_access(finance_read=True)

    def test_process_interrupted_after_provider_accepts_before_local_success(self):
        self.link()
        self.set_access(finance_read=True)
        for number, command in enumerate(('/note Записать один раз', '/tasks', '/balance'), 2):
            with self.subTest(command=command):
                transport = RetryTransport(self.update(number, command), None)
                worker = Poller(transport, self.pilot, lambda: None)
                send = worker._send_message

                def interrupt_after_acceptance(reply):
                    send(reply)
                    raise ProcessInterrupted()

                with patch.object(worker, '_send_message', interrupt_after_acceptance):
                    with self.assertRaises(ProcessInterrupted):
                        worker.step()
                self.assertIsNone(worker.offset)
                self.retry_after_restart(transport)
                self.assertEqual((transport.attempts, len(transport.sent)), (1, 1))
        notes = [r['data']['body'] for r in self.backend.pull(self.owner, self.personal, 0)['records']
                 if r['kind'] == 'note']
        self.assertEqual(notes, ['Записать один раз'])

    def test_note_reply_reaches_chat_after_worker_restart_without_another_write(self):
        self.link()
        self.set_access()
        for number, failure in enumerate(('rate_limited', 'not_sent'), 2):
            transport = self.fail_once(self.update(number, f'/note Синтетический план {number}'), failure)
            self.retry_after_restart(transport)
            self.assertEqual(transport.sent, ['Заметка сохранена в личном пространстве.'])
        notes = [r['data']['body'] for r in self.backend.pull(self.owner, self.personal, 0)['records']
                 if r['kind'] == 'note']
        self.assertCountEqual(notes, ['Синтетический план 2', 'Синтетический план 3'])

    def test_tasks_and_balance_retry_only_for_the_original_live_grant_and_link(self):
        self.link()
        self.set_access(finance_read=True)
        family = self.workspace(self.owner, 'family')
        for workspace, label in ((self.personal, 'Личные данные'), (family, 'Семейные данные')):
            self.put(self.owner, workspace, 'task',
                     {'title': label, 'completed': 0, 'assignment': 'any', 'assignees': [], 'review': 0})
            self.put(self.owner, workspace, 'account', {'name': label, 'currency': 'RUB', 'opening_minor': 123456})
        for index, command in enumerate(('/tasks', '/balance')):
            with self.subTest(command=command):
                transport = self.fail_once(self.update(2 + index, command))
                self.retry_after_restart(transport)
                self.assertEqual(len(transport.sent), 1, transport.sent)
                self.assertIn('Личные данные', transport.sent[0])
                self.assertNotIn('Семейные данные', transport.sent[0])

        revoked = [self.fail_once(self.update(4 + index, command))
                   for index, command in enumerate(('/tasks', '/balance'))]
        self.set_access(planning=False, finance_read=False)
        for transport in revoked:
            self.retry_after_restart(transport)
            self.assertEqual(transport.sent, [])
        self.set_access(finance_read=True)
        for transport in revoked:
            self.retry_after_restart(transport)
            self.assertEqual(transport.sent, [])
        replacement = self.fail_once(self.update(6, '/balance'))
        self.assertEqual(self.request(self.owner, 'telegram/disconnect', 'POST')[0], 200)
        self.link(number=8)
        self.set_access(finance_read=True)
        self.retry_after_restart(replacement)
        self.assertEqual(replacement.sent, [])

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
        self.pilot.chat.send_reply(deferred, sent.append)
        self.assertEqual(sent, [])
        self.assertIn('устарела', self.pilot.process(self.callback(4, token)).description)
        self.set_access(planning=True, finance_read=True)
        self.pilot.chat.send_reply(deferred, sent.append)
        self.assertEqual(sent, [])
        self.assertIn('устарела', self.pilot.process(self.callback(5, token)).description)
        post_consent = self.message(6, '/tasks')
        token = self.render(post_consent).buttons[0][1]
        self.now += 601
        self.assertIn('устарела', self.pilot.process(self.callback(7, token)).description)
        self.assertEqual(self.message(8, '/disconnect').kind, 'disconnected')
        self.pilot.chat.send_reply(post_consent, sent.append)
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
        self.assertIn('сохранена', self.pilot.process(note).description)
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

"""Customer workspace export uses the same authority in Web and Mini App."""
from uuid import uuid4
import json
import unittest
from unittest.mock import patch

from backend.tests import test_telegram_pilot as fixture
from backend.tests.test_telegram_mini import MiniScenarios


class ExportScenarios(fixture.PilotFixture):
    install_test_key = MiniScenarios.install_test_key
    proof = MiniScenarios.proof
    api = MiniScenarios.api
    exchange = MiniScenarios.exchange

    def put(self, actor, workspace, kind, value, visibility='private'):
        record = str(uuid4())
        operation = {'id': str(uuid4()), 'action': 'record.put', 'record_id': record,
                     'revision': 0, 'kind': kind, 'visibility': visibility,
                     'audience': [], 'data': value}
        self.assertEqual(self.backend.batch(actor, workspace, [operation])['results'][0]['status'], 'accepted')
        return record

    def export(self, actor, workspace, section='all', **kwargs):
        return self.request(actor, 'export', 'POST', {'workspace_id': workspace, 'section': section}, **kwargs)

    def test_personal_export_is_read_only_scoped_and_preserves_integer_money(self):
        note = self.put(self.owner, self.personal, 'note', {'body': 'Записка о поездке'})
        account = self.put(self.owner, self.personal, 'account',
                           {'name': 'Тестовый счёт', 'currency': 'RUB', 'opening_minor': 999999999999998})
        self.put(self.other, self.other_personal, 'note', {'body': 'Чужая записка'})
        status, payload = self.export(self.owner, self.personal)
        self.assertEqual(status, 200, payload)
        value = json.loads(payload)
        self.assertEqual((value['format'], value['version'], value['workspace']['kind']), ('uladim-export', 1, 'personal'))
        entries = {row['id']: row for row in value['records']}
        self.assertEqual(set(entries), {note, account})
        self.assertEqual(entries[note], {'id': note, 'kind': 'note', 'data': {'body': 'Записка о поездке'}})
        self.assertEqual(entries[account]['data']['opening_minor'], '999999999999998')
        self.assertEqual(json.loads(self.export(self.owner, self.personal, 'notes')[1])['records'], [entries[note]])
        self.assertEqual(self.export(None, self.personal)[0], 401)
        self.assertEqual(self.export(self.pending, self.personal)[0], 403)
        self.assertEqual(self.export(self.owner, self.other_personal)[0], 403)
        self.assertEqual(self.export(self.owner, self.personal, csrf=False)[0], 403)

    def test_family_export_excludes_peer_data_and_stops_after_membership_is_revoked(self):
        family = self.workspace(self.owner, 'family')
        invitation = self.backend.family(self.owner, {'id': str(uuid4()), 'workspace_id': family,
            'action': 'invite.create', 'role': 'adult', 'email': self.other['email']})['invitation']
        self.backend.accept(self.other, {'id': str(uuid4()), 'invitation': invitation})
        self.put(self.owner, family, 'note', {'body': 'Записка родителя'}, 'shared')
        record = self.put(self.other, family, 'note', {'body': 'Моя семейная записка'}, 'shared')
        status, value = self.export(self.other, family)
        self.assertEqual(status, 200, value)
        exported = json.loads(value)['records']
        self.assertEqual([row['id'] for row in exported], [record])
        self.assertNotIn('Записка родителя', value.decode())
        owner_status, owner_file = self.export(self.owner, family)
        self.assertEqual(owner_status, 200, owner_file)
        self.assertEqual([row['data']['body'] for row in json.loads(owner_file)['records']], ['Записка родителя'])
        self.assertNotIn(record, owner_file.decode())
        self.backend.family(self.owner, {'id': str(uuid4()), 'workspace_id': family, 'action': 'member.remove',
                                         'user_id': self.other['id'], 'revision': 1})
        self.assertEqual(self.export(self.other, family)[0], 403)

    def test_signed_export_uses_only_the_linked_account_and_requires_csrf(self):
        self.install_test_key()
        self.link()
        other_cookie = self.credentials[self.other['id']][0]
        _, auth, _ = self.exchange(self.proof(), cookie=other_cookie)
        body = {'workspace_id': self.personal, 'section': 'all'}
        credentials = {'credential': auth['session_token'], 'csrf': auth['csrf'], 'cookie': other_cookie}
        self.assertEqual(self.api('export', body, **{**credentials, 'csrf': None})[0], 403)
        self.assertEqual(self.api('export', {**body, 'workspace_id': self.other_personal}, **credentials)[0], 403)
        status, value, headers = self.api('export', body, **credentials)
        self.assertEqual(status, 200, value)
        self.assertEqual(dict(headers)['Cache-Control'], 'no-store')
        self.assertIn('attachment;', dict(headers)['Content-Disposition'])
        self.assertEqual(json.loads(value)['records'], [])
        self.assertEqual(self.request(self.owner, 'telegram/disconnect', 'POST')[0], 200)
        self.assertEqual(self.api('export', body, **credentials)[0], 401)

    def test_export_neither_follows_foreign_account_links_nor_includes_recycled_records(self):
        family = self.workspace(self.owner, 'family')
        invitation = self.backend.family(self.owner, {'id': str(uuid4()), 'workspace_id': family,
            'action': 'invite.create', 'role': 'adult', 'email': self.other['email']})['invitation']
        self.backend.accept(self.other, {'id': str(uuid4()), 'invitation': invitation})
        foreign_account = self.put(self.owner, family, 'account',
                                   {'name': 'Чужой семейный счёт', 'currency': 'RUB', 'opening_minor': 0}, 'shared')
        incoming = self.put(self.other, family, 'transaction', {'kind': 'income', 'amount_minor': 100,
            'currency': 'RUB', 'date': '2027-01-15', 'label': 'Моя квитанция', 'account_id': foreign_account}, 'shared')
        deleted = self.put(self.other, family, 'note', {'body': 'Из корзины'})
        removal = {'id': str(uuid4()), 'action': 'record.delete', 'record_id': deleted, 'revision': 1}
        self.assertEqual(self.backend.batch(self.other, family, [removal])['results'][0]['status'], 'accepted')
        status, value = self.export(self.other, family)
        self.assertEqual(status, 200, value)
        records = json.loads(value)['records']
        self.assertEqual([row['id'] for row in records], [incoming])
        self.assertIsNone(records[0]['data']['account_id'])
        self.assertNotIn(foreign_account, value.decode())
        self.assertNotIn('Из корзины', value.decode())

    def test_oversized_selection_returns_error_and_can_be_retried_with_a_section(self):
        self.put(self.owner, self.personal, 'note', {'body': 'Пример заметки'})
        self.put(self.owner, self.personal, 'account', {'name': 'Кошелёк', 'currency': 'RUB', 'opening_minor': 0})
        with patch('backend.record_export.MAX_EXPORT_ROWS', 1):
            self.assertEqual(self.export(self.owner, self.personal), (413, {'error': 'export_limit'}))
            status, payload = self.export(self.owner, self.personal, 'notes')
        self.assertEqual(status, 200, payload)
        self.assertEqual([row['kind'] for row in json.loads(payload)['records']], ['note'])

    def page(self, actor, workspace, section='notes', cursor=None):
        body = {'workspace_id': workspace, 'section': section}
        if cursor is not None:
            body['cursor'] = cursor
        return self.request(actor, 'export/page', 'POST', body)

    def test_paged_export_recovers_all_5101_large_notes_in_order(self):
        record_ids = [str(uuid4()) for _ in range(5101)]
        notes = 'Ж' * 1450
        with self.backend.transaction() as db:
            for record in record_ids:
                seq = self.backend._audit(db, self.personal, self.owner, str(uuid4()), 'record.put', record)
                db.execute("INSERT INTO records VALUES(?,?,?,'note','private','[]',1,0,?)",
                           (record, self.personal, self.owner['id'], seq))
                db.execute('INSERT INTO notes VALUES(?,?)', (record, notes))
        self.assertGreater(len(notes.encode()) * len(record_ids), 12 * 1024 * 1024)
        output, cursor, metadata = [], None, None
        while True:
            status, page = self.page(self.owner, self.personal, cursor=cursor)
            self.assertEqual(status, 200, page)
            if metadata is None:
                metadata = page['metadata']
            self.assertEqual(page['metadata'], metadata)
            self.assertLessEqual(len(page['records']), 256)
            self.assertLess(len(json.dumps(page, ensure_ascii=False).encode()), 530_000)
            self.assertTrue(all(row['data']['body'] == notes for row in page['records']))
            output.extend(row['id'] for row in page['records'])
            cursor = page['next_cursor']
            if not cursor:
                break
        self.assertEqual(output, record_ids)

    def test_pages_recheck_session_workspace_revision_and_expiry(self):
        family = self.workspace(self.owner, 'family')
        invitation = self.backend.family(self.owner, {'id': str(uuid4()), 'workspace_id': family,
            'action': 'invite.create', 'role': 'adult', 'email': self.other['email']})['invitation']
        self.backend.accept(self.other, {'id': str(uuid4()), 'invitation': invitation})
        for title in ('Моя заметка', 'Ещё одна заметка'):
            self.put(self.other, family, 'note', {'body': title})
        with patch('backend.record_export.PAGE_ROWS', 1):
            status, first = self.page(self.other, family)
            self.assertEqual(status, 200)
            cursor = first['next_cursor']
            self.assertTrue(cursor)
            self.assertEqual(self.page(self.other, family, 'all', cursor)[0], 400)
            self.assertEqual(self.page(self.owner, family, cursor=cursor)[0], 400)
            self.assertEqual(self.page(self.other, family, cursor=cursor[:-2]+'AA')[0], 400)
            self.assertEqual(self.page(self.other, family, cursor=cursor)[1]['records'][0]['data']['body'],
                             'Ещё одна заметка')
            self.put(self.other, family, 'note', {'body': 'Добавлена между порциями'})
            self.assertEqual(self.page(self.other, family, cursor=cursor),
                             (409, {'error': 'export_snapshot_changed'}))
            cursor = self.page(self.other, family)[1]['next_cursor']
            self.now += 1801
            self.assertEqual(self.page(self.other, family, cursor=cursor)[0], 409)
            cursor = self.page(self.other, family)[1]['next_cursor']
            self.backend.family(self.owner, {'id': str(uuid4()), 'workspace_id': family,
                'action': 'member.remove', 'user_id': self.other['id'], 'revision': 1})
            self.assertEqual(self.page(self.other, family, cursor=cursor)[0], 403)


class ExportSQLiteTests(ExportScenarios, unittest.TestCase):
    setUp = fixture.TelegramSQLiteTests.setUp


@unittest.skipUnless(fixture.DSN, 'Requires isolated lifeos_test PostgreSQL')
class ExportPostgresTests(ExportScenarios, unittest.TestCase):
    setUp = fixture.TelegramPostgresTests.setUp

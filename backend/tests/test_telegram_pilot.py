"""Telegram pilot regressions. All identities, transport and content are synthetic."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from cryptography.fernet import Fernet

from backend.account_erasure import erase_in
from backend.config import Settings
from backend.service import Backend, token_hash
from backend.telegram_pilot import INVITE_SECONDS, TelegramPilot
from backend.telegram_worker import Poller, TelegramAPI, TransportError, read_token, singleton
from backend.web import Web


PASSWORD = 'Synthetic-Task-Verification-73'
BOT = 'uladim_fixture_bot'
BOT_ID = 1_101_011_001
SENDER = 1_231_231_231
OTHER_SENDER = 1_232_232_232


class PilotFixture:
    def prepare(self):
        self.now = 1800000000
        self.backend.clock = lambda: self.now
        self.mail = {}
        self.backend._deliver = lambda db,email,code,purpose: self.mail.__setitem__(email,code)
        self.credentials = {}
        self.settings = Settings.load({
            'DATABASE_URL':'postgresql://unused/test','EMAIL_QUEUE_KEY':Fernet.generate_key().decode(),
            'RATE_LIMIT_KEY':'synthetic-telegram-pilot-pepper-'+'x'*20,
            'SMTP_HOST':'localhost','SMTP_TLS':'none','EMAIL_FROM':'fixture@example.test',
        })
        self.web = Web(self.backend, self.settings)
        self.owner = self.create_user('pilot-one@example.test')
        self.other = self.create_user('pilot-two@example.test')
        self.pending = self.create_user('pilot-pending@example.test', verified=False)
        self.personal = self.workspace(self.owner)
        self.other_personal = self.workspace(self.other)
        self.enable()

    def enable(self):
        self.settings = replace(self.settings, telegram_pilot_enabled=True, telegram_pilot_bot=BOT, telegram_pilot_bot_id=BOT_ID,
                                telegram_pilot_allowlist=(self.owner['id'],self.other['id'],self.pending['id']))
        self.web = Web(self.backend,self.settings)
        self.pilot = TelegramPilot(self.backend,self.settings)

    def create_user(self,email,verified=True):
        session=self.backend.register(email,PASSWORD)
        actor=self.backend.authenticate(session['token'])
        if verified:
            self.backend.verify(actor,self.mail[email])
        actor=self.backend.authenticate(session['token'])
        self.credentials[actor['id']]=self.browser(session)
        return actor

    def browser(self,session):
        result,headers=self.web.customer_session(session,'telegram-fixture',[])
        cookie=next(value.split(';')[0] for name,value in headers if name=='Set-Cookie')
        return cookie,result['csrf']

    def workspace(self,actor,kind='personal'):
        wid=str(uuid4())
        self.backend.family(actor,{'id':str(uuid4()),'action':'workspace.create','workspace_id':wid,
                                   'kind':kind,'name':'Synthetic workspace'})
        return wid

    def request(self,actor,action='telegram',method='GET',body=None,credentials=None,csrf=True,origin=None,query=''):
        env={'HTTP_HOST':'getuladim.space','PATH_INFO':'/account/api/'+action,'REQUEST_METHOD':method,
             'HTTP_USER_AGENT':'telegram-fixture','QUERY_STRING':query,
             'HTTP_ORIGIN':self.settings.site_origin if origin is None else origin}
        if actor:
            cookie,proof=credentials or self.credentials[actor['id']]
            env['HTTP_COOKIE']=cookie
            if csrf:
                env['HTTP_X_CSRF_TOKEN']=proof
        from backend.service import Failure
        try:
            return 200,self.web.request(env,body or {})[0]
        except Failure as error:
            return error.status,{'error':error.code}

    def issue(self,actor):
        status,result=self.request(actor,'telegram/invite','POST')
        self.assertEqual(status,200,result)
        self.assertEqual(result['expires_in'],INVITE_SECONDS)
        link=urlsplit(result['link'])
        self.assertEqual((link.scheme,link.hostname,link.path),('https','t.me','/'+BOT))
        raw=parse_qs(link.query)['start'][0]
        self.assertEqual(len(raw),43)
        return raw

    def update(self,number,text,sender=SENDER,**fields):
        message={'message_id':number,'date':self.now,'text':text,'chat':{'type':'private','id':sender},
                 'from':{'id':sender,'is_bot':False,'language_code':'uz-Latn'}}
        message.update(fields)
        return {'update_id':number,'message':message}

    def consent(self,actor,code,**args):
        return self.request(actor,'telegram/confirm','POST',{'code':code},**args)

    def link(self,actor=None,sender=SENDER,number=1):
        actor=actor or self.owner
        reply=self.pilot.process(self.update(number,'/start '+self.issue(actor),sender))
        self.assertEqual(reply.kind,'code')
        self.assertEqual(self.consent(actor,reply.code),(200,{'state':'linked'}))
        self.now+=1
        return reply

    def tasks(self,actor=None,workspace=None):
        response=self.request(actor or self.owner,'sync',query='workspace='+str(workspace or self.personal))
        self.assertEqual(response[0],200,response)
        return [record for record in response[1]['records'] if record['kind']=='task' and not record['deleted']]

    def authorized_actor(self,actor):
        return {**actor,'_auth_hash':token_hash(self.credentials[actor['id']][0].partition('=')[2])}


class PilotScenarios(PilotFixture):
    def test_default_off_empty_allowlist_unauthorized_unverified_and_csrf(self):
        self.assertEqual(self.request(None)[0],401)
        self.assertEqual(self.request(self.owner,'telegram/invite','POST',csrf=False)[0],403)
        self.assertEqual(self.request(self.owner,'telegram/invite','POST',origin='https://other.test')[0],403)
        self.assertEqual(self.request(self.pending,'telegram/invite','POST')[0],401)
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM telegram_pilot_invites').fetchone()[0],0)
        for config in (replace(self.settings,telegram_pilot_enabled=False),
                       replace(self.settings,telegram_pilot_bot_id=0),
                       replace(self.settings,telegram_pilot_allowlist=())):
            self.web=Web(self.backend,config)
            self.assertEqual(self.request(self.owner)[0],404)
            self.assertNotIn('telegram_pilot_available',self.request(self.owner,'session')[1])
            self.assertIsNone(TelegramPilot(self.backend,config).process(self.update(1,'/help')))
        self.assertFalse(Settings.__dataclass_fields__['telegram_pilot_enabled'].default)

    def test_public_audience_allows_verified_participants_with_separate_private_links(self):
        self.settings = replace(self.settings, telegram_pilot_audience='open', telegram_pilot_allowlist=())
        self.web = Web(self.backend, self.settings)
        self.pilot = TelegramPilot(self.backend, self.settings)
        self.assertTrue(self.request(self.other, 'session')[1]['telegram_pilot_available'])
        self.assertNotIn('telegram_pilot_available', self.request(self.pending, 'session')[1])
        self.assertEqual(self.request(self.pending, 'telegram/invite', 'POST')[0], 401)
        self.assertEqual(self.pilot.process(self.update(1, '/task Private')).kind, 'unlinked')
        self.link(self.other, SENDER, 2)
        self.assertEqual(self.pilot.process(self.update(3, '/task Visible to participant')).kind, 'created')
        self.assertEqual(self.pilot.process(self.update(4, 'Unrelated chat', OTHER_SENDER)).kind, 'unlinked')
        self.assertEqual(self.tasks(), [])
        self.assertEqual([r['data']['title'] for r in self.tasks(self.other, self.other_personal)],
                         ['Visible to participant'])
        self.assertEqual(self.request(self.other, 'telegram/disconnect', 'POST')[0], 200)
        self.assertEqual(self.pilot.process(self.update(5, '/task Disconnected')).kind, 'unlinked')

    def test_forwarded_invite_claim_needs_exact_original_session_and_code(self):
        raw=self.issue(self.owner)
        with self.backend.connect() as db:
            stored=dict(db.execute('SELECT * FROM telegram_pilot_invites').fetchone())
            self.assertEqual(stored['digest'],token_hash(raw))
            self.assertNotIn(raw,repr(stored))
        self.assertEqual(self.pilot.process(self.update(1,'/start '+'x'*43)).kind,'invite_invalid')
        self.assertIsNone(self.pilot.process(self.update(2,'/start '+raw,forward_origin={'type':'user'})))
        # A copied URL can make a claim in a different person's private chat.
        claimed=self.update(3,'/start '+raw,OTHER_SENDER)
        proof=self.pilot.process(claimed)
        self.assertEqual(proof.kind,'code')
        self.assertRegex(proof.code,r'^[0-9]{8}$')
        self.assertEqual(TelegramPilot(self.backend,self.settings).process(claimed),proof)
        self.assertEqual(self.request(self.owner)[1],{'state':'pending'})
        self.assertEqual(self.request(self.other)[1],{'state':'disconnected'})
        self.assertEqual(self.pilot.process(self.update(4,'No consent',OTHER_SENDER)).kind,'unlinked')
        self.assertEqual(self.consent(self.other,proof.code)[0],400)
        with self.backend.transaction() as db:
            another_session=self.backend.new_session(db,self.owner['id'],True)
        self.assertEqual(self.consent(self.owner,proof.code,credentials=self.browser(another_session))[0],400)
        wrong='00000000' if proof.code!='00000000' else '11111111'
        self.assertEqual(self.consent(self.owner,wrong)[0],400)
        self.assertEqual(self.consent(self.owner,proof.code)[1],{'state':'linked'})
        self.assertEqual(self.consent(self.owner,proof.code)[0],409)
        self.assertEqual(self.pilot.process(claimed).kind,'invite_invalid')
        self.assertEqual(self.pilot.process(self.update(5,'/start '+raw)).kind,'invite_invalid')
        self.assertEqual(self.request(self.owner,'telegram/invite','POST')[0],409)
        other_invite=self.issue(self.other)
        self.assertEqual(self.pilot.process(self.update(6,'/start '+other_invite,OTHER_SENDER)).kind,'invite_invalid')
        self.assertEqual(self.request(self.owner)[1],{'state':'linked'})
        self.assertEqual(self.request(self.other)[1],{'state':'invited'})

    def test_expiration_attempt_limit_and_new_invite(self):
        raw=self.issue(self.owner)
        self.now+=INVITE_SECONDS
        self.assertEqual(self.pilot.process(self.update(1,'/start '+raw)).kind,'invite_invalid')
        raw=self.issue(self.owner)
        proof=self.pilot.process(self.update(2,'/start '+raw))
        self.assertEqual(proof.kind,'code')
        invalid='01234567' if proof.code!='01234567' else '87654321'
        for _ in range(5):
            self.assertEqual(self.consent(self.owner,invalid)[0],400)
        self.assertEqual(self.consent(self.owner,proof.code)[0],400)
        self.assertEqual(self.pilot.process(self.update(2,'/start '+raw)).kind,'invite_invalid')
        proof=self.pilot.process(self.update(3,'/start '+self.issue(self.owner)))
        self.now+=INVITE_SECONDS
        self.assertEqual(self.consent(self.owner,proof.code)[0],400)
        self.pilot.sweep()
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM telegram_pilot_invites').fetchone()[0],0)

    def test_onboarding_opens_settings_and_connected_help_opens_mini_app(self):
        raw=self.issue(self.owner)
        self.now+=INVITE_SECONDS
        api=Mock()
        poller=Poller(api,self.pilot,lambda:None)
        cases=(('/start','help','ru','Настройки Telegram в ULADIM','Создать ссылку'),
               ('/help','help','en','Telegram settings in ULADIM','eight digits'),
               ('Yangi vazifa','unlinked','uz-Latn','ULADIMda Telegram sozlamalari','Bildirishnomalar'),
               ('/start '+raw,'invite_invalid','ru','Настройки Telegram в ULADIM','Приглашение недоступно'))
        for number,(text,kind,locale,label,phrase) in enumerate(cases,1):
            with self.subTest(kind=kind,locale=locale):
                sender={'id':SENDER,'is_bot':False,'language_code':locale}
                reply=self.pilot.process(self.update(number,text,**{'from':sender}))
                self.assertEqual(reply.kind,kind)
                self.assertFalse(reply.help_connected)
                poller._send(reply)
                method,body=api.call.call_args.args
                self.assertEqual(method,'sendMessage')
                self.assertIn(phrase,body['text'])
                self.assertNotIn(raw,repr(body))
                settings_url=self.settings.site_origin+f'/app?telegram=1&lang={locale}&view=account&section=notifications'
                self.assertEqual(body['reply_markup']['inline_keyboard'],[[{'text':label,'web_app':{'url':settings_url}}]])

        code=self.link(number=5)
        poller._send(code)
        method,body=api.call.call_args_list[-2].args
        self.assertEqual(method,'sendMessage')
        [copy_button], [button] = body['reply_markup']['inline_keyboard']
        self.assertEqual(copy_button['copy_text'], {'text': code.code})
        home_url = self.settings.site_origin+'/app?telegram=1&lang=ru'
        settings_url = home_url+'&view=account&section=notifications'
        self.assertEqual(button['web_app'], {'url': home_url})
        self.assertNotIn(code.code, home_url)
        method,body=api.call.call_args.args
        self.assertEqual(method,'setChatMenuButton')
        self.assertEqual(body['menu_button']['web_app'],{'url':self.settings.site_origin+'/app?telegram=1&lang=ru'})
        open_command = '/start uladim_open'
        reply=self.pilot.process(self.update(6,open_command))
        self.assertEqual(reply.kind,'help')
        self.assertTrue(reply.help_connected)
        poller._send(reply)
        method,body=api.call.call_args_list[-2].args
        self.assertEqual(method,'sendMessage')
        self.assertIn('Чат подключён',body['text'])
        self.assertIn('/task Позвонить врачу',body['text'])
        [button], [tasks, ledger] = body['reply_markup']['inline_keyboard']
        self.assertEqual(button['web_app'], {'url': home_url})
        self.assertEqual(tasks['web_app'], {'url': home_url+'&view=tasks'})
        self.assertEqual(ledger['web_app'], {'url': home_url+'&view=money&section=ledger'})
        self.assertNotIn(self.settings.site_origin, body['text'])
        self.assertEqual(api.call.call_args.args, ('setChatMenuButton', {
            'chat_id': SENDER, 'menu_button': {'type': 'web_app', **button}}))

        reply=self.pilot.process(self.update(7,'/finance 350'))
        self.assertEqual(reply.kind,'finance_disabled')
        poller._send(reply)
        button,=api.call.call_args.args[1]['reply_markup']['inline_keyboard'][0]
        self.assertEqual(button['web_app'],{'url':settings_url})
        self.assertEqual(self.tasks(),[])

    def test_private_unicode_capture_in_web_sync_ignores_selected_family_and_replays(self):
        self.link()
        family=self.workspace(self.owner,'family')
        # The ordinary Web cursor is on family before the bot message arrives.
        self.assertEqual(self.tasks(workspace=family),[])
        title='Qo‘ng‘iroq qilish 🗓️ — уточнить время'
        update=self.update(2,'/task '+title)
        receipt=self.pilot.process(update)
        self.assertEqual(receipt.kind,'created')
        self.assertEqual(TelegramPilot(self.backend,self.settings).process(update),receipt)
        self.assertEqual(self.tasks(workspace=family),[])
        self.assertEqual(self.tasks(self.other,self.other_personal),[])
        task,=self.tasks()
        self.assertEqual(task['visibility'],'private')
        self.assertEqual(task['workspace_id'],self.personal)
        self.assertEqual(task['data']['title'],title)
        self.assertEqual(task['data']['completed'],0)
        self.assertEqual(task['audience'],[])
        self.assertEqual(self.pilot.process(self.update(3,'/task Yana bir vazifa')).kind,'created')
        self.assertEqual(len(self.tasks()),2)

    def test_invalid_chats_bad_title_and_ambiguous_workspace_do_not_write(self):
        self.link()
        self.assertIsNone(self.pilot.process(self.update(2,'group',chat={'type':'group','id':SENDER})))
        self.assertIsNone(self.pilot.process(self.update(3,'mismatch',chat={'type':'private','id':OTHER_SENDER})))
        self.assertIsNone(self.pilot.process(self.update(4,'bot',**{'from':{'id':SENDER,'is_bot':True}})))
        self.assertIsNone(self.pilot.process({'update_id':5,'edited_message':{}}))
        self.assertEqual(self.pilot.process(self.update(6,'/task')).kind,'invalid_task')
        self.assertEqual(self.pilot.process(self.update(7,'/task a\x00b')).kind,'invalid_task')
        self.assertEqual(self.pilot.process(self.update(8,'/task ' + 'x'*2001)).kind,'invalid_task')
        self.workspace(self.owner)
        self.assertEqual(self.pilot.process(self.update(9,'/task Ambiguous')).kind,'workspace_required')
        self.assertEqual(self.tasks(),[])

    def test_disable_revocation_erase_and_disconnect_preserve_only_prior_capture(self):
        self.link()
        created=self.update(2,'/task Предыдущая задача')
        self.assertEqual(self.pilot.process(created).kind,'created')
        stopped=TelegramPilot(self.backend,replace(self.settings,telegram_pilot_enabled=False))
        self.assertIsNone(stopped.process(self.update(3,'No write after disable')))
        self.assertEqual(self.request(self.owner,'telegram/disconnect','POST')[1],{'state':'disconnected'})
        self.assertEqual(self.pilot.process(self.update(4,'No write after unlink')).kind,'unlinked')
        self.assertEqual(self.pilot.process(created).kind,'created')
        self.link(number=5)
        self.assertEqual(self.pilot.process(self.update(6,'/disconnect')).kind,'disconnected')
        self.assertEqual(self.request(self.owner)[1],{'state':'disconnected'})
        self.link(number=7)
        with self.backend.transaction() as db:
            db.execute('INSERT INTO account_state VALUES(?,?,0)',(self.owner['id'],self.now+60))
        self.assertEqual(self.pilot.process(self.update(8,'Disabled account')).kind,'unlinked')
        self.now+=61
        self.assertEqual(len(self.tasks()),1)
        with self.backend.transaction() as db:
            self.backend.revoke_all_in(db,self.owner['id'])
        self.assertEqual(self.pilot.process(self.update(9,'Revoked browser origin')).kind,'unlinked')
        self.assertEqual(self.request(self.owner)[0],401)
        with self.backend.transaction() as db:
            erase_in(self.backend,db,self.other['id'],self.now)
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM telegram_pilot_links').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM telegram_pilot_invites').fetchone()[0],0)
            rows=db.execute('SELECT * FROM telegram_pilot_receipts').fetchall()
        self.assertTrue(rows)
        self.assertEqual(set(dict(rows[0])),{'digest','reply','locale'})

    def test_legacy_device_delete_cascades_active_telegram_link(self):
        self.link()
        with self.backend.transaction() as db:
            link = db.execute('SELECT device_id FROM telegram_pilot_links WHERE user_id=?',
                              (self.owner['id'],)).fetchone()
            device = link['device_id']
            for table in ('web_sessions', 'session_devices', 'refresh_tokens'):
                db.execute('DELETE FROM '+table+' WHERE device_id=?', (device,))
            # A rolled-back backend knows nothing about Telegram links.
            db.execute('DELETE FROM devices WHERE id=?', (device,))
            self.assertIsNone(db.execute('SELECT 1 FROM telegram_pilot_links WHERE device_id=?',
                                         (device,)).fetchone())
        self.assertEqual(self.pilot.process(self.update(2, 'After legacy deletion')).kind, 'unlinked')

    def test_private_message_replay_and_update_id_reuse(self):
        self.link()
        original = self.update(2, '/task First task', message_id=20)
        reply = self.pilot.process(original)
        self.assertEqual(reply.kind, 'created')
        restarted = TelegramPilot(self.backend, self.settings)
        self.assertEqual(restarted.process({**original, 'update_id': 123}), reply)
        self.assertEqual(len(self.tasks()), 1)
        self.now += 8 * 86400
        self.assertEqual(restarted.process(self.update(2, '/task Second task', message_id=21)).kind, 'created')
        self.assertEqual(restarted.process(original), reply)
        self.assertEqual({task['data']['title'] for task in self.tasks()}, {'First task', 'Second task'})

    def test_link_second_requires_retry_for_tasks_and_disconnect(self):
        linked_at = self.now
        self.link()
        self.assertEqual(self.pilot.process(self.update(2, '/task Old message', date=linked_at-1)).kind, 'stale')
        first = self.update(3, '/task Fast first task', date=linked_at)
        self.assertEqual(self.pilot.process(first).kind, 'retry_after_link')
        self.assertEqual(self.pilot.process(self.update(4, '/disconnect', date=linked_at)).kind, 'retry_after_link')
        self.assertEqual(self.pilot.process(first).kind, 'retry_after_link')
        self.assertEqual(self.request(self.owner)[1], {'state':'linked'})
        self.assertEqual(self.tasks(), [])
        self.assertEqual(self.pilot.process(self.update(5, '/task Fast first task')).kind, 'created')
        self.assertEqual(self.pilot.process(self.update(6, '/disconnect')).kind, 'disconnected')
        self.assertEqual(len(self.tasks()), 1)

    def test_nonaccepted_domain_receipt_rolls_back_partial_write(self):
        self.link()
        original=self.backend._record_operation
        def reject(*args,**kwargs):
            result=original(*args,**kwargs)
            return {**result,'status':'conflict'}
        with patch.object(self.backend,'_record_operation',side_effect=reject):
            self.assertEqual(self.pilot.process(self.update(2,'/task No partial result')).kind,'capture_rejected')
        self.assertEqual(self.tasks(),[])

    def test_unlink_and_capture_share_the_existing_serialized_lock(self):
        self.link()
        start=Event()
        release=Event()
        unlink_started=Event()
        original=self.backend._record_operation
        def capture(*args,**kwargs):
            start.set()
            self.assertTrue(release.wait(5))
            return original(*args,**kwargs)
        def unlink():
            unlink_started.set()
            return self.pilot.disconnect(self.authorized_actor(self.owner))
        with patch.object(self.backend,'_record_operation',side_effect=capture), ThreadPoolExecutor(2) as pool:
            try:
                first=pool.submit(self.pilot.process,self.update(2,'/task Before unlink'))
                self.assertTrue(start.wait(5))
                second=pool.submit(unlink)
                self.assertTrue(unlink_started.wait(5))
                self.assertFalse(second.done())
            finally:
                release.set()
            self.assertEqual(first.result(5).kind,'created')
            self.assertEqual(second.result(5),{'state':'disconnected'})
        self.assertEqual(self.pilot.process(self.update(3,'After unlink')).kind,'unlinked')
        self.assertEqual(len(self.tasks()),1)

    def test_restart_after_failed_ack_reuses_receipt_without_reposting_task(self):
        self.link()
        update=self.update(2,'/task Sensitive synthetic title')
        class FakeApi:
            def __init__(self,fail=False):
                self.calls=[]
                self.fail=fail
            def call(self,method,body):
                self.calls.append((method,body))
                if method=='getMe':
                    return {'id':BOT_ID,'username':BOT,'is_bot':True}
                if method=='getUpdates':
                    return [update] if 'offset' not in body else []
                if self.fail:
                    raise TransportError('network_or_protocol')
                return {}
        first=FakeApi(fail=True)
        with self.assertRaises(TransportError):
            Poller(first,self.pilot,lambda:None).step()
        self.assertEqual(len(self.tasks()),1)
        second=FakeApi()
        worker=Poller(second,TelegramPilot(self.backend,self.settings),lambda:None)
        worker.step()
        worker.step()
        self.assertEqual(second.calls[-1][1]['offset'],3)
        self.assertIsNone(worker.offset)
        self.assertEqual(len(self.tasks()),1)
        self.assertNotIn(update['message']['text'],repr(second.calls))
        self.assertIn(self.settings.site_origin+'/app',repr(second.calls))


class TelegramSQLiteTests(PilotScenarios,unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.backend=Backend(Path(self.folder.name)/'telegram.db',deliver=lambda e,c:None)
        self.backend.cipher=Fernet(Fernet.generate_key())
        self.prepare()

    def start_worker(self, record_settings, expected_status):
        from backend.telegram_worker import main

        env = {
            'DATABASE_URL':self.settings.database_url, 'EMAIL_QUEUE_KEY':self.settings.email_queue_key,
            'RATE_LIMIT_KEY':self.settings.rate_limit_key, 'SMTP_HOST':'localhost', 'SMTP_TLS':'none',
            'EMAIL_FROM':'fixture@example.test', 'TELEGRAM_PILOT_ENABLED':'true', 'TELEGRAM_PILOT_BOT':BOT,
            'TELEGRAM_PILOT_BOT_ID':str(BOT_ID), 'TELEGRAM_PILOT_ALLOWLIST':self.owner['id'],
            'ACCOUNT_ERASURE_LEDGER':'/fixture/account.jsonl', 'ACCOUNT_ERASURE_ACK_SOCKET':'/fixture/account.sock',
            'TELEGRAM_PILOT_TOKEN_FILE':'/fixture/token', **record_settings,
        }
        backend = SimpleNamespace(connect=self.backend.connect, close=Mock())
        driver = SimpleNamespace(PostgresBackend=Mock(return_value=backend))

        def read_after_initialization(path):
            account_initialize.assert_called_once_with(backend, env['ACCOUNT_ERASURE_LEDGER'],
                                                       env['ACCOUNT_ERASURE_ACK_SOCKET'])
            self.assertTrue(hasattr(backend, 'record_erasure_ready'))
            self.assertEqual(path, env['TELEGRAM_PILOT_TOKEN_FILE'])
            return 'synthetic-token'

        with (
            patch.dict(os.environ, env, clear=True),
            patch.dict(sys.modules, {'backend.postgres':driver}),
            patch('backend.telegram_worker.singleton', return_value=nullcontext(lambda:None)),
            patch('backend.account_erasure.initialize') as account_initialize,
            patch('backend.telegram_worker.read_token', side_effect=read_after_initialization) as read_token,
            patch('backend.telegram_worker.TelegramAPI') as transport,
            patch('backend.telegram_worker.Poller') as poller,
        ):
            status = main()
            self.assertEqual(0 if status is None else status, expected_status)
        if expected_status == 0:
            read_token.assert_called_once()
            transport.assert_called_once_with('synthetic-token')
            poller.return_value.run.assert_called_once()
            backend.close.assert_called_once()
        else:
            account_initialize.assert_not_called()
            read_token.assert_not_called()
            transport.assert_not_called()
            poller.assert_not_called()
        return backend

    def test_worker_starts_with_explicit_unprovisioned_record_erasure_and_no_history(self):
        backend = self.start_worker({'RECORD_ERASURE_REQUIRED':'false'}, 0)
        self.assertFalse(backend.record_erasure_ready)

    def test_worker_requires_record_configuration_or_explicit_unprovisioned_mode(self):
        for overrides in (
            {},
            {'RECORD_ERASURE_REQUIRED':'true'},
            {'RECORD_ERASURE_REQUIRED':'False'},
            {'RECORD_ERASURE_REQUIRED':'false', 'RECORD_ERASURE_LEDGER':'/fixture/record.jsonl'},
            {'RECORD_ERASURE_REQUIRED':'false', 'RECORD_ERASURE_ACK_SOCKET':'/fixture/record.sock'},
            {'RECORD_ERASURE_REQUIRED':'false', 'RECORD_ERASURE_LEDGER':'/fixture/record.jsonl',
             'RECORD_ERASURE_ACK_SOCKET':'/fixture/record.sock'},
            {'RECORD_ERASURE_REQUIRED':'false', 'ACCOUNT_ERASURE_LEDGER':''},
            {'RECORD_ERASURE_REQUIRED':'false', 'ACCOUNT_ERASURE_ACK_SOCKET':''},
        ):
            with self.subTest(overrides=overrides), self.assertLogs('lifeos.telegram', level='ERROR'):
                self.start_worker(overrides, 1)

    def test_worker_refuses_unprovisioned_mode_when_record_erasure_has_history(self):
        self.link()
        self.assertEqual(self.pilot.process(self.update(2, '/task Synthetic task')).kind, 'created')
        rid = self.tasks()[0]['id']
        with self.backend.transaction() as db:
            db.execute('INSERT INTO record_erasure_ledger VALUES(?,?)', (rid,self.now))
        with self.assertLogs('lifeos.telegram', level='ERROR'):
            self.start_worker({'RECORD_ERASURE_REQUIRED':'false'}, 1)

        with self.backend.transaction() as db:
            db.execute('DELETE FROM record_erasure_ledger WHERE record_id=?', (rid,))
            db.execute('INSERT INTO record_erasure_intents VALUES(?,?,?,?,?,?,?)',
                       (rid,self.owner['id'],str(uuid4()),1,'a'*64,self.now,'b'*64))
        with self.assertLogs('lifeos.telegram', level='ERROR'):
            self.start_worker({'RECORD_ERASURE_REQUIRED':'false'}, 1)

    def test_worker_with_provisioned_record_erasure_keeps_canonical_channel_sync(self):
        with patch('backend.record_erasure.synchronize') as synchronize:
            backend = self.start_worker({
                'RECORD_ERASURE_REQUIRED':'true', 'RECORD_ERASURE_LEDGER':'/fixture/record.jsonl',
                'RECORD_ERASURE_ACK_SOCKET':'/fixture/record.sock',
            }, 0)
        synchronize.assert_called_once_with(backend)
        self.assertEqual(backend.record_erasure_ledger_path, '/fixture/record.jsonl')
        self.assertEqual(backend.record_erasure_ack_socket, '/fixture/record.sock')


DSN=os.environ.get('LIFEOS_TEST_DATABASE_URL','')
@unittest.skipUnless(DSN,'Requires isolated lifeos_test PostgreSQL')
class TelegramPostgresTests(PilotScenarios,unittest.TestCase):
    def setUp(self):
        if urlsplit(DSN).path!='/lifeos_test':
            raise RuntimeError('Refusing non-test database')
        import psycopg
        from psycopg import sql
        from backend.postgres import PostgresBackend
        schema='telegram_test_'+uuid4().hex
        def schema_change(action):
            with psycopg.connect(DSN,autocommit=True) as db:
                db.execute(sql.SQL(action).format(sql.Identifier(schema)))
        schema_change('CREATE SCHEMA {}')
        self.addCleanup(schema_change,'DROP SCHEMA {} CASCADE')
        self.backend=PostgresBackend(DSN,Fernet(Fernet.generate_key()),schema=schema,migrate=True)
        self.addCleanup(self.backend.close)
        self.prepare()

    def test_optional_worker_lock_excludes_a_second_instance(self):
        with singleton(self.backend) as guard:
            guard()
            with self.assertRaisesRegex(TransportError,'worker_conflict'):
                with singleton(self.backend):
                    pass
        with singleton(self.backend) as guard:
            guard()


class TelegramTransportTests(unittest.TestCase):
    fake_token='123456789:'+'a'*35

    def test_send_transport_distinguishes_refused_connection_from_unknown_timeout(self):
        class Opener:
            def __init__(self, reason):
                self.reason = reason

            def open(self, request, timeout):
                raise URLError(self.reason)

        for reason, expected in ((ConnectionRefusedError(), 'not_sent'), (TimeoutError(), 'network_or_protocol')):
            with self.subTest(expected=expected), self.assertRaisesRegex(TransportError, expected):
                TelegramAPI(self.fake_token, Opener(reason)).call('sendMessage', {})

    def test_provider_errors_retries_and_bounds_never_expose_provider_details(self):
        class Opener:
            def __init__(self,code,payload):
                self.code,self.payload=code,payload
            def open(self,request,timeout):
                self.timeout=timeout
                raise HTTPError(request.full_url,self.code,'private provider detail',{},
                                io.BytesIO(json.dumps(self.payload).encode()))
        for status,category,terminal,wait in (
                (401,'unauthorized',True,0),(409,'conflict',True,0),(429,'rate_limited',False,12),
                (502,'provider_unavailable',False,0)):
            opener=Opener(status,{'description':'private provider detail','parameters':{'retry_after':12}})
            with self.assertRaises(TransportError) as raised:
                TelegramAPI(self.fake_token,opener).call('getUpdates',{})
            error=raised.exception
            self.assertEqual((str(error),error.terminal,error.wait),(category,terminal,wait))
            self.assertEqual(opener.timeout,28)
            self.assertNotIn(self.fake_token,str(error))
        with self.assertRaisesRegex(TransportError,'rate_limit_pause'):
            TelegramAPI(self.fake_token,Opener(429,{'parameters':{'retry_after':3600}})).call('getUpdates',{})

    def test_replayed_telegram_edit_is_distinct_from_an_uneditable_message(self):
        for status, description, expected in (
                (400, 'Bad Request: message is not modified: identical keyboard', 'message_unchanged'),
                (400, 'Bad Request: message to edit not found', 'edit_unavailable'),
                (403, 'Forbidden', 'reply_unavailable')):
            with self.subTest(expected=expected), self.assertRaisesRegex(TransportError, expected):
                TelegramAPI._check('editMessageText', status, {'description': description})

    def test_worker_rejects_different_numeric_bot_even_with_matching_name(self):
        class WrongBot:
            def call(self, method, body):
                if method != 'getMe':
                    raise AssertionError('Worker must stop before reading messages')
                return {'id': BOT_ID+1, 'username': BOT, 'is_bot': True}
        context = SimpleNamespace(bot=BOT, bot_id=BOT_ID)
        with self.assertRaisesRegex(TransportError, 'wrong_bot'):
            Poller(WrongBot(), context, lambda: None).step()

    def test_enabled_worker_refuses_missing_erasure_channels_before_credentials(self):
        from backend.telegram_worker import main
        env = {
            'DATABASE_URL':'postgresql://unused/test','EMAIL_QUEUE_KEY':Fernet.generate_key().decode(),
            'RATE_LIMIT_KEY':'synthetic-telegram-pilot-pepper-'+'x'*20,
            'SMTP_HOST':'localhost','SMTP_TLS':'none','EMAIL_FROM':'fixture@example.test',
            'TELEGRAM_PILOT_ENABLED':'true','TELEGRAM_PILOT_BOT':BOT,
            'TELEGRAM_PILOT_BOT_ID':str(BOT_ID),'TELEGRAM_PILOT_ALLOWLIST':str(uuid4()),
        }
        with patch.dict(os.environ, env, clear=True), self.assertLogs('lifeos.telegram', level='ERROR') as logs:
            self.assertEqual(main(), 1)
        self.assertEqual(logs.output, ['ERROR:lifeos.telegram:telegram_worker_stopped category=erasure_config'])

    def test_worker_honors_retry_after_then_stops_on_conflict(self):
        delays=[]
        class NoNetwork:
            def call(self,method,body):
                if not delays:
                    raise TransportError('rate_limited',wait=12)
                raise TransportError('conflict',terminal=True)
        worker=Poller(NoNetwork(),None,lambda:None,sleep=delays.append)
        with self.assertLogs('lifeos.telegram',level='WARNING') as logs:
            with self.assertRaisesRegex(TransportError,'conflict'):
                worker.run()
        self.assertEqual(delays,[12])
        self.assertEqual(logs.output,['WARNING:lifeos.telegram:telegram_retry category=rate_limited'])

    def test_secret_file_rejects_symlink_or_permission_leak(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'fixture.secret'
            path.write_text(self.fake_token+'\n')
            path.chmod(0o600)
            self.assertEqual(read_token(path),self.fake_token)
            link=path.with_name('pointer')
            link.symlink_to(path)
            with self.assertRaisesRegex(TransportError,'token_file'):
                read_token(link)
            path.chmod(0o640)
            with self.assertRaisesRegex(TransportError,'token_file'):
                read_token(path)


if __name__ == '__main__':
    unittest.main()

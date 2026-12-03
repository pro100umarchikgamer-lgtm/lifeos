"""Run the same authorization/recovery suite against a real, disposable PostgreSQL DB."""
import io
import os
import threading
import unittest
import uuid
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
import psycopg
from psycopg import sql
from cryptography.fernet import Fernet
import test_family_backend as fixtures
from test_account_sessions import SessionScenarios
from test_control import ControlScenarios
from test_transaction_categories import TransactionCategoryScenarios
from backend.postgres import PostgresBackend
from backend.mail import deliver_one
from backend.production import Application
from backend.config import Settings
from backend.import_sqlite import import_server
from backend.service import Backend,Failure

DSN=os.environ.get('LIFEOS_TEST_DATABASE_URL','')

@unittest.skipUnless(DSN,'Requires isolated lifeos_test PostgreSQL database')
class PostgresTests(TransactionCategoryScenarios,SessionScenarios,fixtures.FamilyBackendTests):
    def setUp(self):
        if urlsplit(DSN).path!='/lifeos_test':raise RuntimeError('Tests refuse a non-test database')
        self.schema='test_'+uuid.uuid4().hex
        with psycopg.connect(DSN,autocommit=True) as db:
            db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.drop_schema)
        self.mail={};self.cipher=Fernet(Fernet.generate_key())
        self.backend=PostgresBackend(DSN,self.cipher,schema=self.schema,migrate=True)
        self.addCleanup(self.backend.close)
        deliver=self.backend._deliver
        def capture(db,email,code,purpose):
            deliver(db,email,code,purpose)
            self.mail[email]=code
        self.backend._deliver=capture
        self.p1=self.user('one@example.test');self.p2=self.user('two@example.test');self.child=self.user('child@example.test')
        self.wid=fixtures.uid();self.backend.family(self.p1,self.op('workspace.create',kind='family',name='Family'))
        invite=self.backend.family(self.p1,self.op('invite.create',email=self.p2['email'],role='parent',profile_id=None))
        self.backend.accept(self.p2,{'id':fixtures.uid(),'invitation':invite['invitation']})
    def drop_schema(self):
        with psycopg.connect(DSN,autocommit=True) as db:
            db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
    def settings(self):
        return Settings.load({'DATABASE_URL':DSN,'EMAIL_QUEUE_KEY':Fernet.generate_key().decode(),
            'RATE_LIMIT_KEY':'synthetic-test-only-key-123456789012345','SMTP_HOST':'127.0.0.1',
            'SMTP_TLS':'none','EMAIL_FROM':'LifeOS <test@example.test>'})
    def test_category_postgres_upgrade_preserves_legacy_transaction_and_is_repeatable(self):
        operation = self.category_operation()
        operation['data'].pop('category')
        self.assertEqual(self.category_write(operation)['status'], 'accepted')
        with self.backend.transaction() as db:
            db.execute('ALTER TABLE transactions DROP COLUMN category')
            db.execute("DELETE FROM schema_migrations WHERE version='012_transaction_categories.sql'")
        for _ in range(2):
            self.backend.migrate()
            self.assertEqual(self.category_record(operation['record_id'])['data'], operation['data'])
            with self.backend.connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) AS n FROM schema_migrations WHERE version='012_transaction_categories.sql'").fetchone()['n'], 1)
    def test_application_database_role_has_no_admin_privileges(self):
        with self.backend.connect() as db:
            row=db.execute('SELECT rolsuper,rolcreatedb,rolcreaterole FROM pg_roles WHERE rolname=current_user').fetchone()
            self.assertEqual(list(row.values()),[False,False,False])
    def test_server_import_preserves_uuid_history_and_refuses_overwrite(self):
        target_schema='import_'+uuid.uuid4().hex
        with psycopg.connect(DSN,autocommit=True) as db:db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(target_schema)))
        target=PostgresBackend(DSN,self.cipher,schema=target_schema,migrate=True)
        try:
            with tempfile.TemporaryDirectory() as folder:
                source=Path(folder)/'old.db';mail={}
                old=Backend(source,deliver=lambda email,code:mail.update({email:code}))
                result=old.register('migration@example.test','a-valid-long-passphrase')
                actor=old.authenticate(result['token']);old.verify(actor,mail[actor['email']]);actor=old.authenticate(result['token'])
                wid=fixtures.uid();old.family(actor,{'id':fixtures.uid(),'workspace_id':wid,'action':'workspace.create','name':'Preserved','kind':'personal'})
                operation={'id':fixtures.uid(),'record_id':fixtures.uid(),'action':'record.put','revision':0,'kind':'account','visibility':'private','audience':[],
                    'data':{'name':'History','currency':'RUB','opening_minor':999999999999998}}
                self.assertEqual(old.batch(actor,wid,[operation])['results'][0]['status'],'accepted')
                # Historical SQL storage can contain the full signed 64-bit range.
                # Import must preserve it without reinterpreting an old operation receipt.
                with old.connect() as db:db.execute('UPDATE accounts SET opening_minor=? WHERE id=?',(9223372036854775806,operation['record_id']))
                preview=import_server(target,source);self.assertEqual(preview['users'],1)
                self.assertEqual(import_server(target,source,True),preview)
                imported=target.authenticate(result['token']);self.assertEqual(imported['id'],actor['id'])
                row=target.pull(imported,wid,0)['records'][0]
                self.assertEqual(row['id'],operation['record_id']);self.assertEqual(row['data']['opening_minor'],9223372036854775806)
                self.assertEqual(target.batch(imported,wid,[operation]),old.batch(actor,wid,[operation]))
                with self.assertRaises(Failure):import_server(target,source,True)
        finally:
            target.close()
            with psycopg.connect(DSN,autocommit=True) as db:db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(target_schema)))
    def test_mail_queue_encrypted_retry_and_restart(self):
        with self.backend.connect() as db:
            row=db.execute('SELECT * FROM email_jobs ORDER BY id LIMIT 1').fetchone()
            self.assertNotIn(b'example.test',bytes(row['payload']))
        def failure(*args):raise OSError('provider secret must not be stored')
        self.assertTrue(deliver_one(self.backend,self.settings(),failure))
        with self.backend.connect() as db:
            failed=db.execute('SELECT * FROM email_jobs WHERE attempts=1').fetchone()
            self.assertEqual(failed['last_error'],'OSError')
            db.execute('UPDATE email_jobs SET next_attempt=0 WHERE id=?',(failed['id'],))
        recovered=PostgresBackend(DSN,self.cipher,schema=self.schema)
        try:
            sent=[]
            self.assertTrue(deliver_one(recovered,self.settings(),lambda settings,message:sent.append(message)))
            self.assertEqual(len(sent),1)
            with recovered.connect() as db:
                self.assertEqual(db.execute('SELECT payload FROM email_jobs WHERE id=?',(failed['id'],)).fetchone()['payload'],b'')
        finally:recovered.close()
    def test_parallel_writers_and_migration_integrity(self):
        errors=[]
        def put(i):
            try:self.put(self.p1,'note',{'body':str(i)})
            except Exception as error:errors.append(error)
        threads=[threading.Thread(target=put,args=(i,)) for i in range(6)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(20)
        self.assertFalse(any(thread.is_alive() for thread in threads));self.assertEqual(errors,[])
        response=self.backend.pull(self.p2,self.wid,0)
        self.assertEqual(len(response['records']),6)
        self.backend.migrate()
        with self.backend.connect() as db:db.execute("UPDATE schema_migrations SET digest='tampered' WHERE version='001_core.sql'")
        with self.assertRaises(RuntimeError):self.backend.migrate()
    def test_https_proxy_rate_limits_and_health(self):
        app=Application(self.backend,self.settings())
        def request(path,remote='172.30.30.2',forwarded='https'):
            result=[]
            app({'REQUEST_METHOD':'GET','PATH_INFO':path,'REMOTE_ADDR':remote,
                'HTTP_X_FORWARDED_PROTO':forwarded,'HTTP_X_FORWARDED_FOR':'198.51.100.8',
                'HTTP_AUTHORIZATION':'Bearer '+self.p1['token'],'wsgi.input':io.BytesIO()},
                lambda status,headers:result.append(status))
            return int(result[0].split()[0])
        self.assertEqual(request('/health/ready','127.0.0.1','http'),200)
        self.assertEqual(request('/v1/me','198.51.100.4'),426)
        self.assertEqual(request('/v1/me'),200)
        for i in range(240):last=request('/v1/me')
        self.assertEqual(last,429)

    def test_browser_assets_have_a_bounded_budget_separate_from_api_and_login(self):
        app = Application(self.backend, self.settings())
        now = int(self.backend.clock())
        self.backend.clock = lambda: now

        def request(path, method='GET'):
            response = []
            env = {'REQUEST_METHOD': method, 'PATH_INFO': path, 'HTTP_HOST': 'getuladim.space',
                   'REMOTE_ADDR': '172.30.30.2', 'HTTP_X_FORWARDED_PROTO': 'https',
                   'HTTP_ORIGIN': 'https://getuladim.space', 'HTTP_X_FORWARDED_FOR': '198.51.100.77',
                   'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': '2', 'wsgi.input': io.BytesIO(b'{}')}
            body = b''.join(app(env, lambda status, _headers: response.append(int(status.split()[0]))))
            return response[0], body

        shell = '/app/assets/telegram-shell.js'
        status, content = request(shell)
        self.assertEqual(status, 200)
        self.assertIn(b'UladimTelegram', content)
        # Simulate many cold tabs on one IP without reading hundreds of bundles.
        with self.backend.transaction() as db:
            db.execute('UPDATE http_limits SET count=1198')
        self.assertEqual(request('/assets/design.css', 'HEAD'), (200, b''))
        self.assertEqual(request('/app/assets/app.js')[0], 200)
        self.assertEqual(request(shell)[0], 429)
        self.assertEqual(request('/account/api/config')[0], 200)

        # Only known read-only paths use the asset budget. This file-looking
        # path and the POST to a real asset still consume ordinary API capacity.
        self.assertEqual(request('/app/assets/unknown.js')[0], 404)
        self.assertEqual(request(shell, 'POST')[0], 404)
        with self.backend.transaction() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM http_limits WHERE count=3').fetchone()[0], 1)
            db.execute('UPDATE http_limits SET count=239 WHERE count=3')
        self.assertEqual(request('/account/api/config')[0], 200)
        self.assertEqual(request('/account/api/config')[0], 429)
        for _ in range(30):
            self.assertEqual(request('/account/api/telegram-mini/session', 'POST')[0], 400)
        self.assertEqual(request('/account/api/telegram-mini/session', 'POST')[0], 429)

    def test_concurrent_http_clients_share_rate_counter_without_failures(self):
        app=Application(self.backend,self.settings());statuses=[]
        def request():
            app({'REQUEST_METHOD':'GET','PATH_INFO':'/v1/me','REMOTE_ADDR':'172.30.30.2',
                'HTTP_X_FORWARDED_PROTO':'https','HTTP_X_FORWARDED_FOR':'198.51.100.9',
                'HTTP_AUTHORIZATION':'Bearer '+self.p1['token'],'wsgi.input':io.BytesIO()},
                lambda status,headers:statuses.append(int(status.split()[0])))
        threads=[threading.Thread(target=request) for i in range(12)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(15)
        self.assertEqual(statuses,[200]*12)


@unittest.skipUnless(DSN,'Requires isolated lifeos_test PostgreSQL database')
class PostgresControlTests(ControlScenarios, unittest.TestCase):
    drop_schema = PostgresTests.drop_schema
    user = fixtures.FamilyBackendTests.user
    op = fixtures.FamilyBackendTests.op

    def setUp(self):
        PostgresTests.setUp(self)
        self.setup_control()

import test_control_web as webfixtures
from backend.control import Control, totp

@unittest.skipUnless(DSN,'Requires isolated lifeos_test PostgreSQL database')
class PostgresControlWebTests(webfixtures.WebControlTests):
    drop_schema = PostgresTests.drop_schema
    user = fixtures.FamilyBackendTests.user
    op = fixtures.FamilyBackendTests.op

    def setUp(self):
        PostgresTests.setUp(self)
        self.owner_user,self.user2=self.p1,self.p2
        self.control=Control(self.backend)
        self.enrollment=self.control.bootstrap(self.owner_user['email'])
        self.now=int(self.backend.clock());self.backend.clock=lambda:self.now
        self.staff_login=self.control.login(self.owner_user['email'],'a-valid-long-passphrase',totp(self.enrollment['totp_secret'],self.now//30),'fixture')
        self.owner=self.control.authenticate(self.staff_login['token'],'fixture')
        self.settings=PostgresTests.settings(self)
        self.app=Application(self.backend,self.settings)
        self.setup_admission()

from test_account_lifecycle import LifecycleScenarios

@unittest.skipUnless(DSN,'Requires isolated lifeos_test PostgreSQL database')
class PostgresLifecycleTests(LifecycleScenarios, unittest.TestCase):
    drop_schema = PostgresTests.drop_schema
    user = fixtures.FamilyBackendTests.user
    op = fixtures.FamilyBackendTests.op

    def setUp(self):
        PostgresTests.setUp(self)
        self.setup_lifecycle()

from test_customer_mfa import MFAScenarios
from test_login_flow import LoginFlowScenarios

@unittest.skipUnless(DSN,'Requires isolated lifeos_test PostgreSQL database')
class PostgresLoginFlowTests(LoginFlowScenarios, unittest.TestCase):
    drop_schema = PostgresTests.drop_schema
    user = fixtures.FamilyBackendTests.user
    op = fixtures.FamilyBackendTests.op

    def setUp(self):
        PostgresTests.setUp(self)
        self.actor = self.p1
        self.password = 'a-valid-long-passphrase'
        self.setup_flow()

@unittest.skipUnless(DSN,'Requires isolated lifeos_test PostgreSQL database')
class PostgresCustomerMFATests(MFAScenarios, unittest.TestCase):
    drop_schema = PostgresTests.drop_schema
    user = fixtures.FamilyBackendTests.user
    op = fixtures.FamilyBackendTests.op
    def setUp(self):
        PostgresTests.setUp(self)
        self.setup_mfa()

from test_auth_attempt_limits import AddressLimitScenarios

@unittest.skipUnless(DSN,'Requires isolated lifeos_test PostgreSQL database')
class PostgresAddressLimitTests(AddressLimitScenarios, unittest.TestCase):
    drop_schema = PostgresTests.drop_schema
    user = fixtures.FamilyBackendTests.user
    op = fixtures.FamilyBackendTests.op
    def setUp(self):
        PostgresTests.setUp(self)
        self.setup_limits()



from test_early_access import EarlyAccessScenarios
from backend.early_access import EarlyAccess

@unittest.skipUnless(DSN, 'Requires isolated lifeos_test PostgreSQL database')
class PostgresEarlyAccessTests(EarlyAccessScenarios, unittest.TestCase):
    def setUp(self):
        if urlsplit(DSN).path != '/lifeos_test': raise RuntimeError('Tests refuse a non-test database')
        self.schema = 'test_' + uuid.uuid4().hex
        with psycopg.connect(DSN, autocommit=True) as db:
            db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.drop_schema)
        self.now = 1800000000
        self.mail = {}
        self.backend = PostgresBackend(DSN, Fernet(Fernet.generate_key()), schema=self.schema, migrate=True, clock=lambda:self.now)
        self.addCleanup(self.backend.close)
        original = self.backend._deliver
        def capture(db, email, code, purpose):
            original(db, email, code, purpose)
            self.mail[email] = code
        self.backend._deliver = capture
        self.early = EarlyAccess(self.backend)

    def drop_schema(self):
        with psycopg.connect(DSN, autocommit=True) as db:
            db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))


from test_owner_enrollment import OwnerSetupScenarios
from backend.owner_enrollment import OwnerEnrollment
import test_pwa as pwa_fixtures

@unittest.skipUnless(DSN, 'Requires isolated lifeos_test PostgreSQL database')
class PostgresOwnerSetupTests(OwnerSetupScenarios, unittest.TestCase):
    drop_schema = PostgresEarlyAccessTests.drop_schema
    def setUp(self):
        PostgresEarlyAccessTests.setUp(self)
        self.password = 'synthetic-owner-passphrase'
        registered = self.backend.register('owner@example.test', self.password)
        self.actor = self.backend.authenticate(registered['token'])
        self.backend.verify(self.actor, self.mail[self.actor['email']])
        self.actor = self.backend.authenticate(registered['token'])
        self.setup = OwnerEnrollment(self.backend)

@unittest.skipUnless(DSN, 'Requires isolated lifeos_test PostgreSQL database')
class PostgresPWAHTTPTests(pwa_fixtures.PWAHTTPTests):
    drop_schema = PostgresEarlyAccessTests.drop_schema
    def setUp(self):
        PostgresEarlyAccessTests.setUp(self)
        self.prepare_pwa()


import test_security_audit as audit_fixtures

@unittest.skipUnless(DSN, 'Requires isolated lifeos_test PostgreSQL database')
class PostgresSecurityAuditTests(audit_fixtures.SecurityAuditTests):
    drop_schema = PostgresEarlyAccessTests.drop_schema

    def setUp(self):
        PostgresEarlyAccessTests.setUp(self)
        self.prepare_audit()


from test_google_identity import GoogleIdentityScenarios

@unittest.skipUnless(DSN, 'Requires isolated lifeos_test PostgreSQL database')
class PostgresGoogleIdentityTests(GoogleIdentityScenarios, unittest.TestCase):
    drop_schema = PostgresEarlyAccessTests.drop_schema
    def setUp(self):
        PostgresEarlyAccessTests.setUp(self)
        self.prepare_google()

    def test_google_migration_preserves_old_uuid_and_exact_money(self):
        # This schema belongs only to this disposable test, never to production.
        self.assertTrue(self.schema.startswith('test_'))
        session=self.backend.register('retained@example.test','synthetic-retained-password')
        actor=self.backend.authenticate(session['token'])
        self.backend.verify(actor,self.mail[actor['email']])
        actor=self.backend.authenticate(session['token'])
        wid,rid=str(uuid.uuid4()),str(uuid.uuid4())
        self.backend.family(actor,{'id':str(uuid.uuid4()),'workspace_id':wid,'action':'workspace.create','kind':'personal','name':'Retained'})
        self.backend.batch(actor,wid,[{'id':str(uuid.uuid4()),'action':'record.put','record_id':rid,'revision':0,
            'kind':'account','visibility':'private','audience':[],
            'data':{'name':'Retained account','currency':'KWD','opening_minor':123456789012345}}])
        with self.backend.transaction() as db:
            # Rewind the dependent Telegram migration as well when simulating a
            # schema from before the shared password-credentials table existed.
            for name in ('telegram_login_identities','oauth_web_results','oauth_challenges','google_identities','account_credentials'):
                db.execute('DROP TABLE '+name)
            db.execute("DELETE FROM schema_migrations WHERE version IN ('011_google_identity.sql','029_telegram_login.sql')")
        self.backend.migrate()
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT id FROM users WHERE email=?',(actor['email'],)).fetchone()['id'],actor['id'])
            self.assertEqual(db.execute('SELECT opening_minor FROM accounts WHERE id=?',(rid,)).fetchone()['opening_minor'],123456789012345)
            self.assertEqual(db.execute("SELECT COUNT(*) AS n FROM schema_migrations WHERE version='011_google_identity.sql'").fetchone()['n'],1)
            self.assertEqual(db.execute('SELECT COUNT(*) AS n FROM telegram_login_identities').fetchone()['n'],0)


import test_control_admission as admissionfixtures
import test_control_recovery as recoveryfixtures

@unittest.skipUnless(DSN, 'Requires isolated lifeos_test PostgreSQL database')
class PostgresControlAdmissionTests(admissionfixtures.ControlAdmissionTests):
    drop_schema = PostgresEarlyAccessTests.drop_schema

    def make_backend(self, path):
        if urlsplit(DSN).path != '/lifeos_test': raise RuntimeError('Tests refuse a non-test database')
        self.schema='admission_'+uuid.uuid4().hex
        with psycopg.connect(DSN,autocommit=True) as db:
            db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.drop_schema)
        backend=PostgresBackend(DSN,Fernet(Fernet.generate_key()),schema=self.schema,migrate=True,clock=lambda:self.now)
        self.addCleanup(backend.close)
        deliver=backend._deliver
        def capture(db,email,code,purpose):
            deliver(db,email,code,purpose);self.mail[email]=code
        backend._deliver=capture
        return backend

@unittest.skipUnless(DSN, 'Requires isolated lifeos_test PostgreSQL database')
class PostgresControlRecoveryTests(recoveryfixtures.ControlRecoveryTests):
    def setUp(self):
        self.fixture=PostgresControlWebTests(methodName='test_staff_cookie_is_not_a_customer_bearer_and_mfa_required')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)


import test_record_recovery as recordrecoveryfixtures

@unittest.skipUnless(DSN, 'Requires isolated lifeos_test PostgreSQL database')
class PostgresRecordRecoveryTests(recordrecoveryfixtures.RecordRecoveryTests):
    def make_fixture(self):
        return PostgresControlWebTests(methodName='test_staff_cookie_is_not_a_customer_bearer_and_mfa_required')

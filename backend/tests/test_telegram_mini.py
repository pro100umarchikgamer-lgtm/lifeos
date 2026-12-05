"""A signed Telegram launch must authorize exactly one currently paired account."""
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend.service import Failure
from backend.telegram_mini import PROOF_SECONDS, SESSION_SECONDS
from backend.tests import test_telegram_pilot as fixture
from backend.web import Web


class MiniScenarios(fixture.PilotFixture):
    def install_test_key(self):
        self.signer = Ed25519PrivateKey.generate()
        key = patch('backend.telegram_mini.TELEGRAM_PUBLIC_KEY', self.signer.public_key())
        key.start()
        self.addCleanup(key.stop)

    def proof(self, sender=fixture.SENDER, *, bot=fixture.BOT_ID, **extra):
        fields = {'user': json.dumps({'id': sender, 'first_name': 'Test'}),
                  'auth_date': str(self.now), 'query_id': 'launch', **extra}
        text = f'{bot}:WebAppData\n' + '\n'.join(f'{k}={v}' for k, v in sorted(fields.items()))
        signature = base64.urlsafe_b64encode(self.signer.sign(text.encode())).decode().rstrip('=')
        return urlencode({**fields, 'signature': signature, 'hash': 'a' * 64})

    def api(self, action, body=None, *, credential=None, csrf=None, cookie=None, **extra):
        env = {'PATH_INFO': '/account/api/' + action, 'HTTP_HOST': 'getuladim.space',
               'HTTP_ORIGIN': self.settings.site_origin, 'HTTP_USER_AGENT': 'mini-fixture',
               'REQUEST_METHOD': 'GET' if body is None else 'POST', **extra}
        if credential:
            env['HTTP_AUTHORIZATION'] = 'Bearer ' + credential
        if csrf:
            env['HTTP_X_CSRF_TOKEN'] = csrf
        if cookie:
            env['HTTP_COOKIE'] = cookie
        try:
            value, headers = self.web.request(env, body or {})
            return 200, value, headers
        except Failure as error:
            return error.status, {'error': error.code}, []

    def exchange(self, raw, **kw):
        return self.api('telegram-mini/session', {'init_data': raw}, **kw)

    def test_paired_customer_enters_without_password_and_isolated_from_other_sessions(self):
        self.link()
        cookie = self.credentials[self.other['id']][0]
        code, result, headers = self.exchange(self.proof(), cookie=cookie)
        self.assertEqual(code, 200, result)
        self.assertFalse(any(key == 'Set-Cookie' for key, _ in headers))
        self.assertTrue(result['authenticated'])
        self.assertEqual(result['expires_in'], SESSION_SECONDS)
        token = result['session_token']
        code, account, _ = self.api('session', credential=token, cookie=cookie)
        self.assertEqual((code, account['user_id'], account['control_available']), (200, self.owner['id'], False))
        self.assertEqual(account['csrf'], result['csrf'])
        self.assertEqual(self.api('sync', credential=token, QUERY_STRING='workspace='+self.personal)[0], 200)
        self.assertEqual(self.api('telegram/alert-routes', credential=token)[0], 200)
        self.assertEqual(self.api('session', credential=token, HTTP_USER_AGENT='different')[0], 401)
        self.assertEqual(self.api('session', cookie='__Host-uladim_account=' + token)[0], 401)
        for action in ('control/access', 'staff/enrollment', 'staff/confirm'):
            self.assertEqual(self.api(action, {}, credential=token, csrf=result['csrf'])[0], 404)
        self.assertEqual(self.api('session', credential='x'*43, cookie=cookie)[0], 401)
        self.assertEqual(self.api('logout', {}, credential=token)[0], 403)
        with self.assertRaises(Failure):
            self.backend.authenticate(token)
        self.assertEqual(self.api('logout', {}, credential=token, csrf=result['csrf'])[0], 200)
        self.assertEqual(self.api('session', credential=token)[0], 401)
        self.assertEqual(self.request(self.owner)[1], {'state': 'linked'})
        self.assertEqual(self.request(self.other, 'session')[1]['user_id'], self.other['id'])
        self.assertEqual(self.exchange(self.proof())[0], 409)
        self.assertEqual(self.exchange(self.proof(query_id='reopened'))[0], 200)

    def test_existing_chat_pairing_survives_launch_receipts_upgrade(self):
        self.link()
        # Recreate a pre-033 schema in this isolated fixture. Pairing itself
        # was already possible and is unchanged by adding launch receipts.
        postgres = hasattr(self.backend, 'migrate')
        with self.backend.transaction() as db:
            db.execute('DROP TABLE telegram_mini_launches')
            if postgres:
                db.execute("DELETE FROM schema_migrations WHERE version='033_telegram_mini_sessions.sql'")
        if postgres:
            self.backend.migrate()
        else:
            upgrade = Path(__file__).resolve().parents[1] / 'migrations' / '033_telegram_mini_sessions.sql'
            with self.backend.connect() as db:
                db.executescript(upgrade.read_text())
        self.web = Web(self.backend, self.settings)
        self.assertEqual(self.request(self.owner)[1], {'state': 'linked'})
        for query in ('first-after-upgrade', 'next-after-upgrade'):
            status, launch, _ = self.exchange(self.proof(query_id=query))
            self.assertEqual(status, 200, launch)
            status, session, _ = self.api('session', credential=launch['session_token'])
            self.assertEqual((status,session['user_id']), (200,self.owner['id']))

    def test_invalid_unpaired_expired_other_bot_and_modified_proof_do_not_create_authority(self):
        raw = self.proof()
        self.assertEqual(self.exchange(raw)[0:2], (403, {'error': 'telegram_mini_unlinked'}))
        self.link()
        for bad in ('', raw + '&user=x', raw.replace('Test', 'Replaced'),
                    self.proof(bot=fixture.BOT_ID + 1), self.proof(auth_date=str(self.now - PROOF_SECONDS - 1)),
                    self.proof(auth_date=str(self.now + 31)), self.proof(user='{}'), self.proof(user='[' * 5000),
                    self.proof(sender=True), self.proof(user='{"id":123,"is_bot":true}')):
            self.assertEqual(self.exchange(bad)[0:2], (401, {'error': 'telegram_mini_invalid'}))
        self.assertEqual(self.exchange(self.proof(fixture.OTHER_SENDER))[0], 403)
        self.assertEqual(self.exchange(self.proof(), HTTP_ORIGIN='https://invalid.example')[0], 403)
        self.assertEqual(self.exchange(self.proof(), QUERY_STRING='init_data=fixture')[0], 400)
        self.assertEqual(self.api('telegram-mini/session', {'user': fixture.SENDER})[0], 400)
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM telegram_mini_launches').fetchone()[0], 0)

    def test_launch_before_site_confirmation_requires_reopen_only(self):
        before_confirmation = self.proof()
        self.now += 2
        self.link()
        self.assertEqual(self.exchange(before_confirmation)[0:2], (401, {'error': 'telegram_mini_invalid'}))
        self.assertEqual(self.request(self.owner)[1], {'state': 'linked'})
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM telegram_mini_launches').fetchone()[0], 0)
        self.assertEqual(self.exchange(self.proof(query_id='opened-after-confirmation'))[0], 200)

    def test_canonical_replay_and_concurrent_exchange(self):
        self.link()
        proof = self.proof()
        reencoded = urlencode(list(reversed(parse_qsl(proof.replace('hash=' + 'a'*64, 'hash=ignored')))))
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = sorted(pool.map(lambda value: self.exchange(value)[0], [proof, reencoded]))
        self.assertEqual(codes, [200, 409])

    def test_unlink_and_relink_do_not_revive_old_session_or_consumed_launch(self):
        self.link()
        proof = self.proof()
        old = self.exchange(proof)[1]['session_token']
        self.assertEqual(self.request(self.owner, 'telegram/disconnect', 'POST')[0], 200)
        self.assertEqual(self.api('session', credential=old)[0], 401)
        self.link(number=3)
        self.assertEqual(self.api('session', credential=old)[0], 401)
        self.assertEqual(self.exchange(proof)[0], 409)
        fresh = self.exchange(self.proof(query_id='fresh'))[1]['session_token']
        with self.backend.transaction() as db:
            self.backend.revoke_all_in(db, self.owner['id'])
        self.assertEqual(self.api('session', credential=fresh)[0], 401)
        self.assertEqual(self.exchange(self.proof(query_id='revoked'))[0], 403)

    def test_mfa_changes_revoke_link_and_new_pairing_uses_an_mfa_authenticated_device(self):
        from backend.control import totp
        from backend.customer_mfa import CustomerMFA

        self.link()
        old = self.exchange(self.proof())[1]['session_token']
        mfa = CustomerMFA(self.backend)
        setup = mfa.begin(self.owner, fixture.PASSWORD)
        mfa.enable(self.owner, fixture.PASSWORD, setup['enrollment'], totp(setup['totp_secret'], self.now // 30))
        self.assertEqual(self.api('session', credential=old)[0], 401)
        self.assertEqual(self.exchange(self.proof(query_id='after-enrollment'))[0], 403)
        self.assertEqual(self.request(self.owner, 'telegram/invite', 'POST')[0], 401)
        self.assertEqual(self.backend.login(self.owner['email'], fixture.PASSWORD), {'mfa_required': True})
        self.now += 30
        authenticated = self.backend.login(self.owner['email'], fixture.PASSWORD,
                                           totp(setup['totp_secret'], self.now // 30))
        self.credentials[self.owner['id']] = self.browser(authenticated)
        self.link(number=3)
        new = self.exchange(self.proof(query_id='mfa-paired'))[1]['session_token']
        self.assertEqual(self.api('session', credential=new)[1]['user_id'], self.owner['id'])
        with self.backend.transaction() as db:
            db.execute('INSERT INTO account_state(user_id,disabled_until) VALUES(?,?) '
                       'ON CONFLICT(user_id) DO UPDATE SET disabled_until=excluded.disabled_until',
                       (self.owner['id'], self.now + 600))
        self.assertEqual(self.exchange(self.proof(query_id='disabled'))[0], 403)
        self.assertEqual(self.api('session', credential=new)[0], 403)

    def test_public_config_advertises_linked_launch_only_for_ready_open_rollout(self):
        for config, visible in (
                (self.settings, False),
                (replace(self.settings, telegram_pilot_audience='open', telegram_pilot_allowlist=()), True),
                (replace(self.settings, telegram_pilot_audience='open', telegram_pilot_bot_id=0), False)):
            self.web = Web(self.backend, config)
            self.assertEqual(self.api('config')[1].get('telegram_mini_enabled', False), visible)

    def test_scope_revocation_expiry_and_cleanup(self):
        self.link()
        old = self.exchange(self.proof())[1]['session_token']
        self.web = Web(self.backend, replace(self.settings, telegram_pilot_enabled=False))
        self.assertEqual(self.api('session', credential=old)[0], 401)
        self.assertEqual(self.exchange(self.proof(query_id='disabled'))[0], 404)
        self.web = Web(self.backend, self.settings)
        self.now += SESSION_SECONDS
        self.assertEqual(self.api('session', credential=old)[0], 401)
        self.assertEqual(self.exchange(self.proof(query_id='new'))[0], 200)
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM telegram_mini_launches').fetchone()[0], 1)


class MiniSQLiteTests(MiniScenarios, unittest.TestCase):
    def setUp(self):
        fixture.TelegramSQLiteTests.setUp(self)
        self.install_test_key()


@unittest.skipUnless(fixture.DSN, 'Requires isolated lifeos_test PostgreSQL')
class MiniPostgresTests(MiniScenarios, unittest.TestCase):
    def setUp(self):
        fixture.TelegramPostgresTests.setUp(self)
        self.install_test_key()

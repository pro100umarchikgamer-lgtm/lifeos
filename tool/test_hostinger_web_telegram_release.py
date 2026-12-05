"""Release orchestration guards. No Docker writes or network calls in these tests."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
import fcntl
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import io
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch


path = Path(__file__).resolve().parents[1] / 'deploy/hostinger/release-web-telegram.py'
spec = importlib.util.spec_from_file_location('hostinger_web_telegram_release', path)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

REVISION = next(iter(release.CANDIDATES))
SCHEMA = [str(version) for version in range(1, 36)]
ACTIVE = {service: {'Id': service, 'Image': service + '_image'} for service in release.SERVICES}
PLAN = {
    'db': 'db', 'mail': 'mail', 'revision': REVISION,
    'previous': {name: {'id': name + '_image', 'tag': name, 'command': ['compose']}
                 for name in ('api', release.WORKER)},
    'next': {name: {'id': 'candidate', 'command': ['compose']}
             for name in ('api', release.WORKER)},
}


class SwitchTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.checkpoint = Path(stack.enter_context(tempfile.TemporaryDirectory())) / 'checkpoint'
        self.calls = []
        replacements = {
            'verify_ci': lambda revision: self.calls.append('ci'),
            'competing_release': lambda: self.calls.append('check other release'),
            'check_baseline': lambda: ACTIVE,
            'schema': lambda db: SCHEMA if 'migrate' in self.calls else SCHEMA[:32],
            'compose_config': lambda service, active: ['compose'],
            'build': lambda *args: ('candidate-tag', 'candidate'),
            'asset_manifest': lambda revision: {},
            'check_image_assets': lambda *args: self.calls.append('image asset hashes'),
            'check_public_assets': lambda *args: self.calls.append('public asset hashes'),
            'pin_previous': lambda *args: PLAN,
            'ensure_same_containers': lambda active: None,
            'verify_inputs': lambda plan: None,
            'image_label': lambda tag: ('candidate', REVISION),
            'poller_locked': lambda db: False,
            'sql': lambda *args: '0',
            'fresh_backup': lambda *args: self.calls.append('backup'),
            'api_health': lambda: self.calls.append('api health'),
            'worker_health': lambda db: self.calls.append('worker polling'),
            'resume_mail': lambda plan: self.calls.append('resume mail'),
            'observed_revision': lambda service: REVISION,
            'docker': self.docker,
            'up': lambda plan, variant, service: self.calls.append((variant, service)),
            'rollback': lambda plan, expected: self.calls.append('rollback'),
        }
        for name, substitute in replacements.items():
            stack.enter_context(patch.object(release, name, side_effect=substitute))
        stack.enter_context(redirect_stdout(io.StringIO()))

    def docker(self, *args, **kwargs):
        self.calls.append('migrate' if 'migrate' in args else args[0])
        return b''

    def go(self):
        release.release(REVISION, self.checkpoint, SCHEMA)

    def test_candidate_order(self):
        self.go()
        ordered = [item for item in self.calls if item != 'check other release']
        self.assertEqual(ordered, ['ci', 'image asset hashes', 'stop', 'backup', 'migrate', ('next', 'api'),
                                   'api health', 'public asset hashes', ('next', 'telegram-worker'),
                                   'worker polling', 'resume mail'])

    def test_incomplete_ci_never_stops_services(self):
        release.verify_ci.side_effect = release.Blocked('unverified Core push')
        with self.assertRaisesRegex(release.Blocked, 'Core push'):
            self.go()
        self.assertEqual(self.calls, [])

    def test_foreign_release_never_stops_services(self):
        release.competing_release.side_effect = release.Blocked('competing deployment')
        with self.assertRaisesRegex(release.Blocked, 'competing deployment'):
            self.go()
        self.assertNotIn('stop', self.calls)

    def test_unexpected_schema_never_stops_services(self):
        release.schema.side_effect = lambda _: SCHEMA[:34]
        with self.assertRaisesRegex(release.Blocked, 'exact 032'):
            self.go()
        self.assertNotIn('stop', self.calls)
        self.assertFalse(self.checkpoint.exists())

    def test_prior_035_release_requires_a_new_plan(self):
        release.schema.side_effect = lambda _: SCHEMA
        with self.assertRaisesRegex(release.Blocked, 'separate 035'):
            self.go()
        self.assertNotIn('stop', self.calls)

    def test_image_hash_mismatch_does_not_stop_existing_services(self):
        release.check_image_assets.side_effect = release.Blocked('unverified image bytes')
        with self.assertRaisesRegex(release.Blocked, 'unverified image bytes'):
            self.go()
        self.assertNotIn('stop', self.calls)
        release.up.assert_not_called()

    def test_public_hash_mismatch_rolls_back_before_worker_starts(self):
        release.check_public_assets.side_effect = release.Blocked('unexpected public PWA bytes')
        with self.assertRaisesRegex(release.Blocked, 'unexpected public PWA bytes'):
            self.go()
        self.assertIn('rollback', self.calls)
        self.assertNotIn(('next', 'telegram-worker'), self.calls)

    def test_unconfirmed_backup_never_migrates_or_starts_candidate(self):
        release.fresh_backup.side_effect = release.Blocked('archive verification failed')
        with self.assertRaisesRegex(release.Blocked, 'archive verification failed'):
            self.go()
        self.assertIn('rollback', self.calls)
        self.assertNotIn('migrate', self.calls)
        release.up.assert_not_called()

    def test_premature_writes_to_new_tables_block_api_and_worker(self):
        release.sql.side_effect = lambda db, sql: '1' if 'family_billing_cutoff' in sql else '0'
        with self.assertRaisesRegex(release.Blocked, 'new tables already contain data'):
            self.go()
        self.assertIn('rollback', self.calls)
        release.up.assert_not_called()

    def test_api_failure_rolls_back_before_worker_starts(self):
        release.api_health.side_effect = release.Blocked('API readiness failed')
        with self.assertRaisesRegex(release.Blocked, 'API readiness failed'):
            self.go()
        self.assertIn('migrate', self.calls)
        self.assertIn('rollback', self.calls)
        self.assertNotIn(('next', 'telegram-worker'), self.calls)

    def test_worker_failure_rolls_back_the_pair(self):
        release.worker_health.side_effect = release.Blocked('worker lock absent')
        with self.assertRaisesRegex(release.Blocked, 'worker lock absent'):
            self.go()
        self.assertIn(('next', 'telegram-worker'), self.calls)
        self.assertIn('rollback', self.calls)
        self.assertNotIn('resume mail', self.calls)


class PinTests(unittest.TestCase):
    def test_existing_release_lock_blocks_before_docker(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / 'uladim-release.lock'
            with lock.open('a') as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with patch.object(release, 'RELEASE_LOCK', lock), \
                        patch.object(release.os, 'geteuid', return_value=0), \
                        patch.object(release.socket, 'gethostname', return_value=release.HOST), \
                        patch('sys.argv', [str(path), REVISION, '--window-confirmed']), \
                        patch.object(release, 'docker') as docker, \
                        redirect_stderr(io.StringIO()) as output:
                    with self.assertRaises(SystemExit) as blocked:
                        release.main()
                    self.assertEqual(blocked.exception.code, 1)
                    self.assertIn('another process holds the ULADIM release lock', output.getvalue())
                    docker.assert_not_called()

    def test_cd6003d_active_api_rejected_before_switch(self):
        with patch.object(release, 'inspect_service',
                          side_effect=lambda name: {'State': {'Running': True}, 'Image': name + '_image'}), \
                patch.object(release, 'image_label', return_value=('api_image', release.PREVIOUS_PACKAGE_RELEASE)):
            with self.assertRaisesRegex(release.Blocked, 'cd6003d is already active'):
                release.check_baseline()

    def test_built_image_hashes_are_compared(self):
        filename = 'control-publishing.js'
        manifest = {filename: {'bytes': 1, 'sha256': 'a' * 64}}
        path = '/app/backend/webassets/' + filename
        with patch.object(release, 'docker', return_value=('a' * 64 + '  ' + path + '\n').encode()) as docker:
            with redirect_stdout(io.StringIO()):
                release.check_image_assets('synthetic-image-id', manifest)
            self.assertIn(path, docker.call_args.args)
            docker.return_value = ('b' * 64 + '  ' + path + '\n').encode()
            with self.assertRaisesRegex(release.Blocked, 'candidate image assets differ'):
                release.check_image_assets('synthetic-image-id', manifest)

    def test_public_telegram_requires_both_credentials_and_no_preview_owner(self):
        key = 'TELEGRAM_LOGIN_CLIENT_ID'
        secret = 'TELEGRAM_LOGIN_CLIENT_SECRET'
        preview = 'TELEGRAM_LOGIN_PREVIEW_USER_ID'
        self.assertFalse(release.public_telegram({}))
        self.assertFalse(release.public_telegram({key: 'synthetic'}))
        self.assertFalse(release.public_telegram({key: 'synthetic', secret: 'synthetic', preview: 'owner'}))
        self.assertTrue(release.public_telegram({key: 'synthetic', secret: 'synthetic', preview: ''}))

    def test_schema_source_has_all_expected_checksums(self):
        for revision in release.CANDIDATES:
            with self.subTest(revision=revision):
                rows = release.schema_for(revision)
                self.assertEqual(len(rows), 35)
                raw = release.git('show', revision + ':backend/migrations/035_telegram_chat_access.sql')
                self.assertEqual(rows[-1], '035_telegram_chat_access.sql ' + hashlib.sha256(raw).hexdigest())

    def test_local_rollback_keeps_the_additive_schema_and_starts_old_api_first(self):
        actions = []
        with ExitStack() as stack:
            mocks = {
                'competing_release': lambda: None,
                'verify_inputs': lambda plan: None,
                'docker': lambda *a, **k: actions.append(a[0]) or b'',
                'inspect_service': lambda service: ACTIVE[service],
                'schema': lambda db: SCHEMA,
                'image_label': lambda tag: (tag + '_image', None),
                'model': lambda config: {},
                'poller_locked': lambda db: False,
                'up': lambda plan, variant, service: actions.append((variant, service)),
                'api_health': lambda: actions.append('api health'),
                'worker_health': lambda db: actions.append('worker polling'),
                'resume_mail': lambda plan: actions.append('resume mail'),
            }
            for name, substitute in mocks.items():
                stack.enter_context(patch.object(release, name, side_effect=substitute))
            stack.enter_context(redirect_stdout(io.StringIO()))
            release.rollback(PLAN, SCHEMA)
        self.assertEqual(actions, ['ps', 'stop', ('previous', 'api'), 'api health',
                                   ('previous', 'telegram-worker'), 'worker polling', 'resume mail'])


class AssetTests(unittest.TestCase):
    def setUp(self):
        self.payload = b'export const fresh = true;'
        self.paths = []
        self.status = 200
        fixture = self

        class AssetHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                fixture.paths.append((self.path, self.headers.get('Accept-Encoding')))
                self.send_response(fixture.status)
                if fixture.status == 302:
                    self.send_header('Location', '/unreviewed')
                self.send_header('Content-Length', str(len(fixture.payload)))
                self.end_headers()
                self.wfile.write(fixture.payload)

            def log_message(self, *_):
                pass

        server = HTTPServer(('127.0.0.1', 0), AssetHandler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        connection = patch.object(release, 'HTTPSConnection',
                                  side_effect=lambda *a, **k: HTTPConnection(*server.server_address, timeout=2))
        connection.start()
        self.addCleanup(connection.stop)
        self.manifest = {filename: {'bytes': len(self.payload), 'sha256': hashlib.sha256(self.payload).hexdigest()}
                         for filename in set(release.PUBLIC_ASSETS.values())}

    def test_every_public_path_requests_identity_and_exact_revision(self):
        with redirect_stdout(io.StringIO()):
            release.check_public_assets(REVISION, self.manifest)
        self.assertEqual(self.paths, [(f'{path}?release={REVISION}', 'identity') for path in release.PUBLIC_ASSETS])
        self.assertIn('/app/sw.js', release.PUBLIC_ASSETS)
        self.assertIn('/app/assets/sw.js', release.PUBLIC_ASSETS)

    def test_same_size_stale_asset_is_rejected(self):
        self.payload = self.payload.replace(b'true', b'null')
        with self.assertRaisesRegex(release.Blocked, 'SHA-256 mismatch'):
            release.check_public_assets(REVISION, self.manifest)

    def test_redirect_is_rejected_without_fetching_redirect_target(self):
        self.status = 302
        with self.assertRaisesRegex(release.Blocked, 'did not return HTTP 200'):
            release.check_public_assets(REVISION, self.manifest)
        self.assertEqual(len(self.paths), 1)

    def test_exact_candidate_files_include_private_control_asset(self):
        manifest = release.asset_manifest(REVISION)
        raw = release.git('show', REVISION + ':backend/webassets/control-publishing.js')
        self.assertEqual(manifest['control-publishing.js'],
                         {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
        self.assertNotIn('control-publishing.js', release.PUBLIC_ASSETS.values())



if __name__ == '__main__':
    unittest.main()

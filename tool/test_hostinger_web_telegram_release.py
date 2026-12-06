"""Release guards with synthetic Docker inspection and the actual Compose parser."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from copy import deepcopy
import fcntl
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


path = Path(__file__).resolve().parents[1] / 'deploy/hostinger/release-web-telegram.py'
spec = importlib.util.spec_from_file_location('hostinger_web_telegram_release', path)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

PRODUCTION_PROJECT_DIRS = dict(release.PROJECT_DIRS)
REVISION = next(iter(release.CANDIDATES))
SCHEMA = [str(version) for version in range(1, 36)]
ACTIVE = {service: {'Id': service, 'Image': service + '_image',
                    'Config': {'Labels': {release.COMPOSE_LABEL + 'config-hash': 'a' * 64}}}
          for service in release.SERVICES}
DATABASE = {'container': 'db'}
PLAN = {
    'db': 'db', 'mail': 'mail', 'revision': REVISION, 'database_identity': DATABASE,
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
            'database_identity': lambda row: DATABASE,
            'verify_database': lambda expected: None,
            'input_digests': lambda command: {},
            'build': lambda *args: ('candidate-tag', 'candidate'),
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
        self.assertEqual(ordered, ['ci', 'stop', 'backup', 'migrate', ('next', 'api'),
                                   'api health', ('next', 'telegram-worker'), 'worker polling', 'resume mail'])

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
        release.schema.side_effect = lambda _: SCHEMA
        with self.assertRaisesRegex(release.Blocked, 'exact 032'):
            self.go()
        self.assertNotIn('stop', self.calls)
        self.assertFalse(self.checkpoint.exists())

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
                'verify_database': lambda expected: actions.append('verify db'),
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
        self.assertEqual(actions, ['ps', 'verify db', 'stop', ('previous', 'api'), 'api health',
                                   ('previous', 'telegram-worker'), 'worker polling', 'resume mail', 'verify db'])


class MixedTopologyTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        db_dir, app_dir = root / 'etc', root / 'release'
        db_dir.mkdir()
        app_dir.mkdir()
        db_env, app_env = db_dir / 'database.env', db_dir / 'production.env'
        db_env.write_text('DB_TEST_KEY=synthetic_value_keep_private\n')
        app_env.write_text('APP_TEST_KEY=synthetic_value_keep_private\n')
        db_compose, app_compose, worker_compose = [
            folder / file for folder, file in ((db_dir, 'db.yaml'), (app_dir, 'app.yaml'), (app_dir, 'worker.yaml'))
        ]
        db_compose.write_text("""services:
  db:
    image: synthetic-db:032
    environment:
      TEST_SECRET: ${DB_TEST_KEY}
""")
        app_compose.write_text("""services:
  api:
    image: synthetic-api:032
    environment:
      TEST_SECRET: ${APP_TEST_KEY}
  mail:
    image: synthetic-mail:032
""")
        worker_compose.write_text("""services:
  telegram-worker:
    image: synthetic-worker:032
    profiles: [telegram-pilot]
""")
        self.dirs = {service: db_dir if service == 'db' else app_dir for service in release.SERVICES}
        self.rows = deepcopy(ACTIVE)
        self.pg = {
            'database': 'lifeos', 'role': 'postgres', 'transaction_read_only': 'off',
            'in_recovery': False, 'data_directory': '/var/lib/postgresql/data/pgdata',
            'postmaster_epoch': '1000.000000',
        }
        self.volume = {
            'Name': release.DB_VOLUME, 'Driver': 'local', 'Mountpoint': '/synthetic/pgdata',
            'CreatedAt': '2026-12-06T00:00:00Z', 'Labels': {release.COMPOSE_LABEL + 'project': release.PROJECT},
        }
        self.rows['db'].update({
            'Mounts': [{'Destination': str(release.PGDATA_MOUNT), 'Type': 'volume', 'Name': release.DB_VOLUME,
                        'RW': True, 'Driver': 'local', 'Source': self.volume['Mountpoint']}],
            'RestartCount': 0, 'HostConfig': {'RestartPolicy': {'Name': 'unless-stopped', 'MaximumRetryCount': 0}},
        })
        self.schema = SCHEMA[:32]
        self.operations = []
        original_docker = release.docker
        for service, row in self.rows.items():
            env = db_env if service == 'db' else app_env
            files = [db_compose] if service == 'db' else [app_compose]
            if service == release.WORKER:
                files.append(worker_compose)
            command = ['compose', '--project-name', release.PROJECT, '--project-directory', str(self.dirs[service]),
                       '--env-file', str(env)]
            for file in files:
                command.extend(('-f', str(file)))
            command.extend(('--profile', 'telegram-pilot'))
            labels = {
                'project': release.PROJECT, 'service': service, 'project.working_dir': str(self.dirs[service]),
                'project.config_files': ','.join(map(str, files)), 'project.environment_file': str(env),
                'config-hash': release.compose_hash(command, service),
            }
            row.update(Name=f'/{release.PROJECT}-{service}-1',
                       State={'Running': True, 'Status': 'running', 'Paused': False,
                              'Restarting': False, 'StartedAt': '2026-12-06T00:00:00Z'},
                       Config={'Labels': {release.COMPOSE_LABEL + key: value for key, value in labels.items()},
                               'Env': ['PSEUDO_SECRET=synthetic_value_keep_private']})

        def docker(*args, **kwargs):
            if args[0] == 'compose':
                return original_docker(*args, **kwargs)
            self.operations.append(args)
            if args[0] == 'inspect':
                return json.dumps([next(row for row in self.rows.values() if row['Name'] == '/' + args[1])]).encode()
            if args[:2] == ('volume', 'inspect'):
                return json.dumps([self.volume]).encode()
            if args[0] == 'ps':
                return b''
            raise AssertionError('unexpected Docker operation in read-only fixture')

        def sql(db, statement):
            self.assertEqual(db, 'db')
            if 'schema_migrations' in statement:
                return '\n'.join(self.schema)
            if 'pg_locks' in statement:
                self.assertNotIn('pg_try_advisory_lock', statement)
                return 't'
            return json.dumps(self.pg)

        revisions = {'api_image': release.OLD_API, 'telegram-worker_image': release.OLD_WORKER}
        patches = {'PROJECT_DIRS': self.dirs, 'DB_PROJECT_DIR': db_dir, 'ENV_FILE': app_env, 'DB_ENV_FILE': db_env,
                   'docker': docker, 'sql': sql, 'private_file': lambda file: self.assertTrue(file.is_file()),
                   'image_label': lambda image: (image, revisions.get(image)), 'competing_release': lambda: None}
        for name, value in patches.items():
            stack.enter_context(patch.object(release, name, value))

    def topology(self):
        return release.baseline_topology(SCHEMA)

    def test_production_working_dirs_are_role_specific(self):
        original = {'db': Path('/etc/uladim'), 'api': Path('/opt/uladim/releases/c0a7f33'),
                    'mail': Path('/opt/uladim/releases/c0a7f33'),
                    'telegram-worker': Path('/opt/uladim/releases/c0a7f33')}
        self.assertEqual(PRODUCTION_PROJECT_DIRS, original)

    def test_mixed_topology_validates_four_real_compose_hashes_and_readonly_receipt(self):
        _, db, baseline = self.topology()
        self.assertEqual(db['volume']['Name'], 'lifeos_pgdata')
        self.assertFalse(db['postgres']['in_recovery'])
        self.assertEqual(len({row['service_hash'] for row in baseline.values()}), 4)
        self.assertNotEqual(baseline['api']['command'], baseline['telegram-worker']['command'])
        release.verify_inputs({'baseline_compose': baseline, 'previous': {}, 'next': {}})
        with redirect_stdout(io.StringIO()) as stdout:
            release.preflight_receipt(SCHEMA)
        self.assertIn('PASS read-only mixed Compose preflight', stdout.getvalue())
        self.assertNotIn('synthetic_value_keep_private', stdout.getvalue())

    def test_project_role_and_working_directory_substitution_are_rejected(self):
        labels = self.rows['db']['Config']['Labels']
        for field, wrong in (('project', 'foreign'), ('service', 'api'),
                             ('project.working_dir', str(self.dirs['api']))):
            with self.subTest(field=field), patch.dict(labels, {release.COMPOSE_LABEL + field: wrong}):
                with self.assertRaisesRegex(release.Blocked, 'unexpected Compose name, project, role or working_dir for db'):
                    self.topology()

    def test_data_volume_name_and_recreated_volume_are_rejected(self):
        mount = self.rows['db']['Mounts'][0]
        with patch.dict(mount, Name='foreign_pgdata'):
            with self.assertRaisesRegex(release.Blocked, 'unexpected PostgreSQL data volume'):
                self.topology()
        _, db, _ = self.topology()
        with patch.dict(self.volume, CreatedAt='2030-01-01T00:00:00Z'):
            with self.assertRaisesRegex(release.Blocked, 'PostgreSQL container, volume'):
                release.verify_database(db)

    def test_changed_volume_prevents_any_rollback_restart(self):
        _, db, baseline = self.topology()
        plan = {'db': 'db', 'database_identity': db, 'baseline_compose': baseline,
                'previous': {}, 'next': {}}
        with patch.dict(self.volume, CreatedAt='2030-01-01T00:00:00Z'):
            with self.assertRaisesRegex(release.Blocked, 'PostgreSQL container, volume'):
                release.rollback(plan, SCHEMA)
        self.assertFalse(any(call[0] in ('start', 'stop', 'restart') for call in self.operations))

    def test_unlabelled_database_env_is_accepted_only_on_verified_hash(self):
        labels = self.rows['db']['Config']['Labels']
        with patch.dict(labels, {release.COMPOSE_LABEL + 'project.environment_file': ''}):
            self.topology()
            self.dirs['db'].joinpath('database.env').write_text('DB_TEST_KEY=synthetic_changed_value\n')
            with self.assertRaisesRegex(release.Blocked, 'db resolved Compose hash differs'):
                self.topology()

    def test_service_configuration_drift_is_rejected(self):
        labels = self.rows['telegram-worker']['Config']['Labels']
        with patch.dict(labels, {release.COMPOSE_LABEL + 'config-hash': 'f' * 64}):
            with self.assertRaisesRegex(release.Blocked, 'telegram-worker resolved Compose hash differs'):
                self.topology()

    def test_pinned_database_configuration_drift_is_rejected(self):
        _, _, baseline = self.topology()
        db_file = Path(baseline['db']['command'][baseline['db']['command'].index('-f') + 1])
        db_file.write_text(db_file.read_text() + '\n# changed after preflight\n')
        with self.assertRaisesRegex(release.Blocked, 'pinned db Compose configuration changed'):
            release.verify_inputs({'baseline_compose': baseline, 'previous': {}, 'next': {}})

    def test_database_mode_and_restart_are_rejected(self):
        _, db, _ = self.topology()
        with patch.dict(self.pg, in_recovery=True):
            with self.assertRaisesRegex(release.Blocked, 'expected writable primary'):
                release.verify_database(db)
        with patch.dict(self.rows['db']['State'], StartedAt='2030-01-01T00:00:00Z'):
            with self.assertRaisesRegex(release.Blocked, 'uptime or mode changed'):
                release.verify_database(db)

    def test_recreate_refuses_database_even_if_called_explicitly(self):
        with self.assertRaisesRegex(release.Blocked, 'only API and Telegram worker'):
            release.up({}, 'previous', 'db')
        self.assertEqual(self.operations, [])


class ReleaseLockTests(unittest.TestCase):
    def test_second_release_is_blocked_by_shared_lock(self):
        with tempfile.TemporaryDirectory() as root:
            lock = Path(root) / 'uladim-release.lock'
            with lock.open('a') as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with patch.object(release, 'RELEASE_LOCK', lock), \
                        patch.object(release.os, 'geteuid', return_value=0), \
                        patch.object(release.socket, 'gethostname', return_value=release.HOST), \
                        patch.object(release, 'docker', return_value=b'default\n') as docker, \
                        patch('sys.argv', [str(path), REVISION, '--window-confirmed']), \
                        redirect_stderr(io.StringIO()) as output:
                    with self.assertRaises(SystemExit) as stopped:
                        release.main()
                    self.assertEqual(stopped.exception.code, 1)
                    self.assertIn('another process holds the ULADIM release lock', output.getvalue())
                    docker.assert_called_once_with('context', 'show', label='verify local Docker context')


if __name__ == '__main__':
    unittest.main()

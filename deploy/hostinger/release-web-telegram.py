#!/usr/bin/env python3
"""Guarded ULADIM API + Telegram worker release on the existing Hostinger stack."""

import argparse
import fcntl
import hashlib
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tarfile
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


REPO = 'pro100umarchikgamer-lgtm/lifeos'
OLD_API = '7f4c96dddfaab4d925acf1b991496f3c056c41b0'
OLD_WORKER = '2137ac13690d20ed546531733c263e3a30fe29ee'
PREVIOUS_PACKAGE_RELEASE = 'cd6003d9b970654a25a3f8feb44860aa966c4e62'
CANDIDATES = {
    '10a306fe262b26177b1c1b9fb8d978a22259defb': (
        (47557093571, 'web-platform', 'pull_request', 1),
        (47557093466, 'stage1', 'pull_request', 1),
        (47557090991, 'stage1', 'push', 2),
    ),
}
CORE_PUSH_JOB = 145805139732
PUBLIC_HOST = 'getuladim.space'
PUBLIC_ASSETS = {
    '/assets/web.js': 'web.js',
    '/assets/public-pages.js': 'public-pages.js',
    '/assets/public-guide.json': 'public-guide.json',
    '/app/assets/app.js': 'app/app.js',
    '/app/assets/telegram-shell.js': 'app/telegram-shell.js',
    '/app/assets/sw.js': 'app/sw.js',
    '/app/sw.js': 'app/sw.js',
}
PRIVATE_ASSETS = ('control-publishing.js',)
HOST = 'srv2139270'
PROJECT = 'lifeos'
PROJECT_DIR = Path('/opt/uladim/releases/c0a7f33')
ENV_FILE = Path('/etc/uladim/production.env')
RELEASE_LOCK = Path('/run/lock/uladim-release.lock')
CHECKPOINTS = Path('/etc/uladim/checkpoints')
BACKUP_DIRECTORY = Path('/var/backups/uladim')
BACKUP_KEY = '/etc/uladim/backup.key'
BACKUP_POINTER = Path('/var/log/uladim/latest-backup-path')
REPOSITORY = Path(__file__).resolve().parents[2]
REVISION_LABEL = 'org.opencontainers.image.revision'
COMPOSE_LABEL = 'com.docker.compose.'
WORKER = 'telegram-worker'
WORKER_LOCK = 748934552
SERVICES = ('db', 'api', 'mail', WORKER)


class Blocked(RuntimeError):
    """Contains only operator-safe error text."""


def need(condition, reason):
    if not condition:
        raise Blocked(reason)


def run(args, *, label, stdin=None, stdout=subprocess.PIPE, timeout=90):
    # Compose and Docker diagnostics may contain runtime credentials. Print only
    # the fixed operation name and status, never raw arguments or process output.
    try:
        result = subprocess.run(args, stdin=stdin if stdin is not None else subprocess.DEVNULL,
                                stdout=stdout, stderr=subprocess.PIPE, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Blocked(f'{label} failed ({type(exc).__name__})') from None
    need(result.returncode == 0, f'{label} exited {result.returncode}')
    return result.stdout


def docker(*args, **kwargs):
    return run(['docker', *args], **kwargs)


def git(*args):
    return run(['git', '-C', str(REPOSITORY), *args], label='pinned Git source')


def private_file(path):
    need(path.is_file(), f'required runtime file is missing: {path.name}')
    stat = path.stat()
    need(path.is_file() and stat.st_uid == 0 and not stat.st_mode & 0o022,
         'runtime files must be owned by root and protected from writes')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inspect_service(service):
    name = f'{PROJECT}-{service}-1'
    data, = json.loads(docker('inspect', name, label=f'inspect {service}'))
    labels = data['Config']['Labels']
    need(labels.get(COMPOSE_LABEL + 'project') == PROJECT and
         labels.get(COMPOSE_LABEL + 'service') == service and
         labels.get(COMPOSE_LABEL + 'project.working_dir') == str(PROJECT_DIR),
         f'unexpected Compose project for {service}')
    return data


def image_label(image):
    data, = json.loads(docker('image', 'inspect', image, label='inspect pinned image'))
    return data['Id'], (data['Config'].get('Labels') or {}).get(REVISION_LABEL)


def observed_revision(service):
    data = inspect_service(service)
    image_id, revision = image_label(data['Image'])
    need(image_id == data['Image'], f'{service} image identity mismatch')
    return revision


def compose_config(service, data):
    labels = data['Config']['Labels']
    files = [Path(name) for name in labels.get(COMPOSE_LABEL + 'project.config_files', '').split(',')]
    need(files and all(path.is_absolute() for path in files), f'{service} Compose files are unavailable')
    for path in [ENV_FILE, *files]:
        private_file(path)
    command = ['compose', '--project-name', PROJECT, '--project-directory', str(PROJECT_DIR),
               '--env-file', str(ENV_FILE)]
    for path in files:
        command.extend(('-f', str(path)))
    command.extend(('--profile', 'telegram-pilot'))
    actual = docker(*command, 'config', f'--hash={service}', label=f'resolve {service} Compose hash').decode().split()
    need(actual == [service, labels.get(COMPOSE_LABEL + 'config-hash')],
         f'{service} resolved Compose configuration differs from the active container')
    return command


def input_digests(command):
    paths = [Path(command[index + 1]) for index, option in enumerate(command) if option in ('--env-file', '-f')]
    for path in paths:
        private_file(path)
    return {str(path): digest(path) for path in paths}


def verify_inputs(plan):
    for group in ('previous', 'next'):
        for data in plan[group].values():
            need(input_digests(data['command']) == data['config_sha256'],
                 'a pinned Compose input changed; keep maintenance active and re-review')


def model(command):
    return json.loads(docker(*command, 'config', '--format', 'json', label='validate resolved Compose'))['services']


def with_override(command, path):
    return [*command[:-2], '-f', str(path), *command[-2:]]


def write_json(path, value):
    with path.open('x') as out:
        json.dump(value, out, sort_keys=True, indent=2)
        out.write('\n')


def public_telegram(environment):
    return bool(environment.get('TELEGRAM_LOGIN_CLIENT_ID') and
                environment.get('TELEGRAM_LOGIN_CLIENT_SECRET') and
                not environment.get('TELEGRAM_LOGIN_PREVIEW_USER_ID'))


def github_record(path):
    request = Request(f'https://api.github.com/repos/{REPO}/actions/{path}',
                      headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'ULADIM-Work-release'})
    with urlopen(request, timeout=15) as response:
        return json.load(response)


def verify_ci(revision):
    for run_id, workflow, event, attempt in CANDIDATES[revision]:
        row = github_record(f'runs/{run_id}')
        need(row['head_sha'] == revision and row['event'] == event and row['run_attempt'] == attempt and
             row['path'].split('@')[0] == f'.github/workflows/{workflow}.yml' and
             row['status'] == 'completed' and row['conclusion'] == 'success',
             f'exact CI run {run_id} attempt {attempt} has not passed')
    job = github_record(f'jobs/{CORE_PUSH_JOB}')
    need(job['id'] == CORE_PUSH_JOB and job['run_id'] == 47557090991 and job['run_attempt'] == 2 and
         job['head_sha'] == revision and job['name'] == 'checks' and job['status'] == 'completed' and
         job['conclusion'] == 'success', 'the reviewed Core push retry job has not passed')
    print('PASS exact Web, Core PR and Core push attempt 2', flush=True)


def asset_manifest(revision):
    assets = {}
    for file in sorted(set(PUBLIC_ASSETS.values()) | set(PRIVATE_ASSETS)):
        data = git('show', f'{revision}:backend/webassets/{file}')
        assets[file] = {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}
    return assets


def check_image_assets(image_id, assets):
    paths = {f'/app/backend/webassets/{file}': data['sha256'] for file, data in assets.items()}
    response = docker('run', '--pull', 'never', '--rm', '--network', 'none', '--read-only',
                      '--entrypoint', 'sha256sum', image_id, *paths,
                      label='verify candidate image asset hashes')
    actual = {}
    for line in response.decode('ascii').splitlines():
        value, sep, path = line.partition('  ')
        need(bool(sep) and path not in actual, 'candidate image produced an invalid asset inventory')
        actual[path] = value
    need(actual == paths, 'candidate image assets differ from exact Git bytes')
    print(f'PASS SHA-256 for {len(paths)} built assets, including private Control', flush=True)


def check_public_assets(revision, assets):
    # Fixed origin, no redirects and no cookies. An identity response compares
    # directly with the Git blob and reads at most one byte past the known size.
    connection = HTTPSConnection(PUBLIC_HOST, timeout=10)
    path = ''
    try:
        for path, file in PUBLIC_ASSETS.items():
            expected = assets[file]
            connection.request('GET', f'{path}?release={revision}', headers={
                'Cache-Control': 'no-cache', 'Accept-Encoding': 'identity',
            })
            with connection.getresponse() as response:
                need(response.status == 200 and response.getheader('Content-Encoding', 'identity') == 'identity',
                     f'public asset {path} did not return HTTP 200 identity')
                body = response.read(expected['bytes'] + 1)
            need(len(body) == expected['bytes'] and hashlib.sha256(body).hexdigest() == expected['sha256'],
                 f'public asset SHA-256 mismatch: {path}')
    except (OSError, HTTPException) as exc:
        raise Blocked(f'public asset request failed at {path} ({type(exc).__name__})') from None
    finally:
        connection.close()
    print(f'PASS SHA-256 for {len(PUBLIC_ASSETS)} HTTPS routes, including both service worker routes', flush=True)


def schema_for(revision):
    paths = git('ls-tree', '-r', '--name-only', revision, 'backend/migrations/').decode().splitlines()
    need(len(paths) == 35 and [int(Path(p).name.split('_')[0]) for p in paths] == list(range(1, 36)),
         'candidate must contain exactly migrations 001 through 035')
    return [f'{Path(p).name} {hashlib.sha256(git("show", f"{revision}:{p}")).hexdigest()}' for p in paths]


def sql(db_id, statement):
    return docker('exec', db_id, 'psql', '-XqAt', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres',
                  '-d', 'lifeos', '-c', statement, label='read PostgreSQL release guards').decode().strip()


def schema(db_id):
    return sql(db_id, "SELECT version || ' ' || digest FROM schema_migrations ORDER BY version").splitlines()


def poller_locked(db_id):
    # The SELECT connection closes immediately. A successful try-lock proves
    # that another worker does not hold it, without retaining a new lock.
    value = sql(db_id, f'SELECT pg_try_advisory_lock({WORKER_LOCK})')
    need(value in ('t', 'f'), 'cannot determine Telegram polling lock')
    return value == 'f'


def competing_release():
    args = run(['ps', '-eo', 'args='], label='check for a competing deployment').decode().splitlines()
    patterns = (r'(^|[ /])(?:publish-focus-ui|deploy-backend-checkpoint|'
                r'rollback-backend-checkpoint|deploy-control)\.(?:sh|py)(?:\s|$)'
                r'|/opt/uladim/staging/[^ ]*/(?:recover|start)\.py(?:\s|$)')
    need(not any(re.search(patterns, line) for line in args), 'another deployment helper is active')
    units = run(['systemctl', 'list-jobs', '--no-legend', '--no-pager'],
                label='check for active deployment jobs').decode()
    need(not re.search(r'uladim[^\n ]*(?:publish|publication|deploy|release|update)[^\n ]*\.service', units, re.I),
         'another ULADIM deployment job is active')


def check_baseline():
    active = {service: inspect_service(service) for service in SERVICES}
    need(all(row['State']['Running'] for row in active.values()), 'an expected service is stopped')
    for service, revision in (('api', OLD_API), (WORKER, OLD_WORKER)):
        image, actual = image_label(active[service]['Image'])
        need(actual != PREVIOUS_PACKAGE_RELEASE,
             'cd6003d is already active; this release requires a separate 035 → 035 plan')
        need((image, actual) == (active[service]['Image'], revision),
             f'{service} revision differs from the rehearsed baseline')
    db = active['db']
    need(any(m['Destination'] == '/var/lib/postgresql/data' and m.get('Name') == 'lifeos_pgdata'
             for m in db['Mounts']), 'unexpected PostgreSQL volume')
    need(poller_locked(db['Id']), 'the existing Telegram worker polling lock is absent')
    environment = dict(item.split('=', 1) for item in active['api']['Config']['Env'])
    need(not public_telegram(environment), 'current API already advertises Telegram Login; re-review this release')
    return active


def ensure_same_containers(expected):
    for service, row in expected.items():
        current = inspect_service(service)
        need((current['Id'], current['Image']) == (row['Id'], row['Image']),
             f'{service} container changed during preflight')


def build(checkpoint, revision, api_image):
    runtime = checkpoint / 'source'
    runtime.mkdir()
    with tempfile.TemporaryFile(dir=checkpoint) as archive:
        run(['git', '-C', str(REPOSITORY), 'archive', revision, 'backend'],
            label='export exact candidate backend', stdout=archive)
        archive.seek(0)
        with tarfile.open(fileobj=archive) as source:
            source.extractall(runtime, filter='data')
    # Reuse the already deployed dependency layer only where it matches. This
    # is the repository's existing offline checkpoint overlay strategy.
    prior = docker('exec', f'{PROJECT}-api-1', 'cat', '/app/requirements.txt', label='check active dependencies')
    need(prior == (runtime / 'backend/requirements.txt').read_bytes() and
         git('show', f'{OLD_API}:backend/Dockerfile') == (runtime / 'backend/Dockerfile').read_bytes(),
         'candidate needs a separately reviewed dependency image')
    base_tag = 'uladim-work-release:base-' + revision
    target = 'uladim-work-release:candidate-' + revision
    docker('image', 'tag', api_image, base_tag, label='pin the offline build base')
    need(image_label(base_tag)[0] == api_image, 'offline build base changed')
    (runtime / 'Dockerfile.overlay').write_text(
        f'FROM {base_tag}\nCOPY --chown=10001:10001 backend ./backend\nLABEL {REVISION_LABEL}="{revision}"\n')
    docker('build', '--network=none', '--pull=false', '-f', str(runtime / 'Dockerfile.overlay'), '-t', target,
           str(runtime), label='build exact offline API and worker image', timeout=900)
    target_id, target_revision = image_label(target)
    need(target_revision == revision and target_id != api_image, 'candidate image revision does not match')
    docker('run', '--pull', 'never', '--rm', '--network', 'none', '--entrypoint', 'python', target_id,
           '-m', 'backend.check_dependencies', label='validate candidate dependencies')
    return target, target_id


def fresh_backup(checkpoint, active):
    previous = BACKUP_POINTER.read_text().strip() if BACKUP_POINTER.exists() else ''
    started = time.time()
    run(['systemctl', 'start', 'uladim-database-backup.service'],
        label='create fresh encrypted backup', timeout=1800)
    current = BACKUP_POINTER.read_text().strip()
    path = Path(current)
    need(current != previous and path.is_absolute() and path.resolve() == path and
         path.parent == BACKUP_DIRECTORY and path.name.endswith('.pgdump.aesgcm') and
         path.is_file() and path.stat().st_size > 0 and path.stat().st_mtime >= int(started),
         'backup service did not create a fresh protected archive')
    private_file(path)
    checksum = Path(current + '.sha256')
    private_file(checksum)
    value = digest(path)
    need(checksum.read_text().split() == [value, current], 'fresh backup SHA-256 mismatch')
    private_file(Path(BACKUP_KEY))
    with tempfile.TemporaryFile(dir=checkpoint) as plaintext:
        docker('run', '--pull', 'never', '--rm', '--network', 'none', '--user', '0:0', '--read-only',
               '--cap-drop', 'ALL', '--cap-add', 'DAC_OVERRIDE', '--security-opt', 'no-new-privileges',
               '-v', f'{BACKUP_KEY}:/run/backup.key:ro', '-v', f'{current}:/run/backup.gcm:ro',
               '--entrypoint', 'python', active['api']['Image'], '-m', 'backend.backup', 'decrypt',
               '--key-file', '/run/backup.key', '--input', '/run/backup.gcm',
               stdout=plaintext, label='authenticate the whole encrypted backup', timeout=1800)
        plaintext.seek(0)
        inventory = docker('exec', '-i', active['db']['Id'], 'pg_restore', '--list',
                           stdin=plaintext, label='validate the backup PostgreSQL archive', timeout=1800)
    need(b'TABLE DATA public schema_migrations' in inventory, 'fresh backup lacks the required migration inventory')
    write_json(checkpoint / 'backup.json', {'path': current, 'sha256': value})
    print(f'PASS fresh backup SHA-256 {value}', flush=True)


def pin_previous(checkpoint, active, commands, candidate_tag, revision):
    plan = {'revision': revision, 'db': active['db']['Id'], 'mail': active['mail']['Id'],
            'previous': {}, 'next': {}}
    for service in ('api', WORKER):
        before = 'uladim-work-release:' + service + '-before-' + revision
        old_id = active[service]['Image']
        docker('image', 'tag', old_id, before, label=f'pin previous {service}')
        need(image_label(before)[0] == old_id, f'previous {service} image cannot be pinned')
        for variant, tag in (('previous', before), ('next', candidate_tag)):
            path = checkpoint / f'{service}-{variant}.json'
            services = {service: {'image': tag}}
            if service == 'api' and variant == 'next':
                services['migrate'] = {'image': tag}
            write_json(path, {'services': services})
            updated = with_override(commands[service], path)
            previous_model = model(commands[service])
            for name in services:
                previous_model[name]['image'] = tag
            need(model(updated) == previous_model, f'{service} override changes more than image pins')
            plan[variant][service] = {'command': updated, 'tag': tag, 'id': image_label(tag)[0],
                                      'config_sha256': input_digests(updated)}
    next_api = model(plan['next']['api']['command'])
    next_worker = model(plan['next'][WORKER]['command'])
    need(not public_telegram(next_api['api'].get('environment', {})),
         'the effective API configuration would enable public Telegram Login')
    api_env = next_api['api']['environment']
    worker_env = next_worker[WORKER]['environment']
    database = api_env.get('DATABASE_URL', '')
    database_url = urlsplit(database)
    need(database_url.hostname == 'db' and database_url.port == 5432 and database_url.path == '/lifeos' and
         database == next_api['migrate']['environment'].get('DATABASE_URL') == worker_env.get('DATABASE_URL'),
         'API, migrate and worker must share the existing Compose database')
    bot = (api_env.get('TELEGRAM_PILOT_BOT') or '').strip().lower()
    worker_bot = (worker_env.get('TELEGRAM_PILOT_BOT') or '').strip().lower()
    bot_id = api_env.get('TELEGRAM_PILOT_BOT_ID') or ''
    need(bot == worker_bot == 'uladimtasksbot' and
         bot_id == worker_env.get('TELEGRAM_PILOT_BOT_ID') and bot_id.isdecimal(),
         'API and worker bot identity does not match @ULADIMTasksBot')
    write_json(checkpoint / 'plan.json', plan)
    return plan


def up(plan, variant, service):
    pin = plan[variant][service]
    need(image_label(pin['tag'])[0] == pin['id'], f'{variant} {service} image pin changed')
    docker(*pin['command'], 'up', '-d', '--no-deps', '--no-build', '--pull', 'never', '--force-recreate',
           '--wait', '--wait-timeout', '90', service, label=f'start {variant} {service}', timeout=120)
    row = inspect_service(service)
    need(row['Image'] == pin['id'] and row['State']['Running'], f'{variant} {service} did not start pinned')


def api_health():
    probe = ('from urllib.request import urlopen\n'
             'for path in ("live","ready"):\n'
             ' with urlopen("http://127.0.0.1:8000/health/"+path, timeout=4) as r:\n'
             '  assert r.status==200\n')
    docker('exec', f'{PROJECT}-api-1', 'python', '-c', probe, label='check API live and ready')
    settings = inspect_service('api')['Config']['Env']
    need(not public_telegram(dict(pair.split('=', 1) for pair in settings)), 'public Telegram Login became active')


def worker_health(db_id):
    for attempt in range(20):
        row = inspect_service(WORKER)
        need(row['State']['Running'] and row['RestartCount'] == 0, 'worker stopped or restarted')
        if poller_locked(db_id):
            time.sleep(2)
            if inspect_service(WORKER)['State']['Running'] and poller_locked(db_id):
                return
        time.sleep(1)
    raise Blocked('worker did not hold the PostgreSQL polling lock')


def resume_mail(plan):
    need(inspect_service('mail')['Id'] == plan['mail'], 'mail container changed during the release')
    docker('start', plan['mail'], label='resume the same mail container')


def rollback(plan, expected):
    competing_release()
    verify_inputs(plan)
    migrate = docker('ps', '--filter', f'label={COMPOSE_LABEL}project={PROJECT}',
                     '--filter', f'label={COMPOSE_LABEL}service=migrate', '-q', label='check for active migration')
    need(not migrate.strip(), 'a migrate container is still active; keep maintenance in place')
    db_id = plan['db']
    need(inspect_service('db')['Id'] == db_id, 'rollback database container changed')
    database_schema = schema(db_id)
    need(database_schema in (expected[:32], expected), 'schema is outside the rehearsed rollback')
    for service in ('api', WORKER):
        allowed = {plan[variant][service]['id'] for variant in ('previous', 'next')}
        need(inspect_service(service)['Image'] in allowed, f'cannot overwrite a foreign {service} deployment')
        pin = plan['previous'][service]
        need(image_label(pin['tag'])[0] == pin['id'], f'rollback image for {service} is unavailable')
        model(pin['command'])
    docker('stop', f'{PROJECT}-{WORKER}-1', label='stop worker before rollback')
    need(not poller_locked(db_id), 'polling lock is still occupied during rollback')
    up(plan, 'previous', 'api')
    api_health()
    up(plan, 'previous', WORKER)
    worker_health(db_id)
    resume_mail(plan)
    need(schema(db_id) == database_schema, 'database schema changed during image rollback')
    print(f'PASS rollback API {OLD_API} worker {OLD_WORKER}; database unchanged by rollback', flush=True)


def release(revision, checkpoint, expected):
    verify_ci(revision)
    competing_release()
    need(not checkpoint.exists(), 'checkpoint already exists; do not repeat release')
    active = check_baseline()
    db_id = active['db']['Id']
    current_schema = schema(db_id)
    need(current_schema != expected, 'schema is already 035; this requires a separate 035 → 035 plan')
    need(current_schema == expected[:32], 'live schema is not exact 032 with matching digests')
    commands = {service: compose_config(service, active[service]) for service in ('api', WORKER)}
    checkpoint.mkdir(mode=0o700)
    candidate_tag, candidate_id = build(checkpoint, revision, active['api']['Image'])
    assets = asset_manifest(revision)
    check_image_assets(candidate_id, assets)
    write_json(checkpoint / 'asset-sha256.json', assets)
    plan = pin_previous(checkpoint, active, commands, candidate_tag, revision)
    need(all(row['id'] == candidate_id for row in plan['next'].values()), 'candidate image pins disagree')
    competing_release()
    verify_inputs(plan)
    ensure_same_containers(active)
    need(schema(db_id) == expected[:32], 'schema changed during image preparation')
    print('PASS baseline, candidate and rollback image pins', flush=True)

    try:
        docker('stop', active[WORKER]['Id'], active['mail']['Id'], active['api']['Id'],
               label='quiesce the existing DB writers', timeout=120)
        need(not poller_locked(db_id), 'a Telegram worker is still polling')
        need(sql(db_id, "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                 "AND backend_type='client backend' AND pid<>pg_backend_pid()") == '0',
             'another PostgreSQL client is still connected')
        fresh_backup(checkpoint, active)
        competing_release()
        ensure_same_containers(active)
        verify_inputs(plan)
        need(image_label(candidate_tag)[0] == candidate_id, 'migrator image pin changed')
        need(schema(db_id) == expected[:32], 'live schema changed before migration')
        docker(*plan['next']['api']['command'], 'run', '--rm', '--no-deps', '-T', '--pull', 'never', 'migrate',
               label='run the pinned PostgreSQL migrator', timeout=600)
        need(schema(db_id) == expected, 'candidate migration inventory is not exact 035')
        new_rows = sql(db_id, 'SELECT (SELECT count(*) FROM family_billing_cutoff) + '
                       '(SELECT count(*) FROM family_legacy_workspaces) + '
                       '(SELECT count(*) FROM telegram_mini_launches) + '
                       '(SELECT count(*) FROM telegram_chat_access)')
        need(new_rows == '0', 'new tables already contain data in the closed maintenance window')
        print('PASS schema 032 → 035; new tables empty', flush=True)
        up(plan, 'next', 'api')
        api_health()
        check_public_assets(revision, assets)
        up(plan, 'next', WORKER)
        worker_health(db_id)
        resume_mail(plan)
        need(observed_revision('api') == revision and observed_revision(WORKER) == revision,
             'post-switch image revision mismatch')
    except (Blocked, OSError, ValueError, KeyError, TypeError, KeyboardInterrupt):
        print('BLOCKED switch; checking whether the previous pair can safely resume', flush=True)
        rollback(plan, expected)
        raise
    print(f'PASS API {revision} health live/ready; worker {revision} polling; schema 035', flush=True)
    print('PENDING Work public HTTPS and real Telegram smoke checks before accepting release', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('revision', choices=CANDIDATES)
    parser.add_argument('--window-confirmed', action='store_true',
                        help='Work has closed public writes and confirmed no concurrent release')
    parser.add_argument('--rollback', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        need(os.geteuid() == 0 and socket.gethostname().split('.')[0] == HOST, 'wrong Hostinger node or user')
        need(args.window_confirmed, 'Work has not confirmed the exclusive maintenance window')
        with RELEASE_LOCK.open('a') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Blocked('another process holds the ULADIM release lock') from None
            need(not os.environ.get('DOCKER_HOST') and not os.environ.get('DOCKER_CONTEXT') and
                 docker('context', 'show', label='verify local Docker context').strip() == b'default',
                 'Docker must target the local Hostinger engine')
            expected = schema_for(args.revision)
            checkpoint = CHECKPOINTS / ('web-telegram-' + args.revision)
            if args.rollback:
                path = checkpoint / 'plan.json'
                private_file(path)
                plan = json.loads(path.read_text())
                need(plan['revision'] == args.revision, 'rollback plan revision mismatch')
                rollback(plan, expected)
            else:
                release(args.revision, checkpoint, expected)
    except (Blocked, OSError, ValueError, KeyError, TypeError, KeyboardInterrupt) as exc:
        reason = str(exc) if isinstance(exc, Blocked) else type(exc).__name__
        parser.exit(1, f'BLOCKED {reason}\n')


if __name__ == '__main__':
    main()

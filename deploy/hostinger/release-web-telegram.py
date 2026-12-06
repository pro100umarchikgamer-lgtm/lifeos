#!/usr/bin/env python3
"""Guarded ULADIM API + Telegram worker release on the existing Hostinger stack."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import tarfile
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


REPO = 'pro100umarchikgamer-lgtm/lifeos'
OLD_API = '7f4c96dddfaab4d925acf1b991496f3c056c41b0'
OLD_WORKER = '2137ac13690d20ed546531733c263e3a30fe29ee'
CANDIDATES = {
    'cd6003d9b970654a25a3f8feb44860aa966c4e62': (
        (47523200229, 'web-platform', 'pull_request'),
        (47523200241, 'stage1', 'pull_request'),
        (47523198034, 'stage1', 'push'),
    ),
}
HOST = 'srv2139270'
PROJECT = 'lifeos'
APP_PROJECT_DIR = Path('/opt/uladim/releases/c0a7f33')
DB_PROJECT_DIR = Path('/etc/uladim')
ENV_FILE = DB_PROJECT_DIR / 'production.env'
DB_ENV_FILE = DB_PROJECT_DIR / 'database.env'
PUBLICATIONS_DIR = DB_PROJECT_DIR / 'platform-publications'
TELEGRAM_PUBLICATION_DIR = PUBLICATIONS_DIR / 'b90ff5695a90c3dd2373f77b5dbecd724aab406a'
TELEGRAM_ENV_FILE = TELEGRAM_PUBLICATION_DIR / 'telegram-pilot.env'
RELEASE_LOCK = Path('/run/lock/uladim-release.lock')
PGDATA_MOUNT = Path('/var/lib/postgresql/data')
DB_VOLUME = 'lifeos_pgdata'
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
PROJECT_DIRS = {service: DB_PROJECT_DIR if service == 'db' else APP_PROJECT_DIR for service in SERVICES}

# Exact metadata from Work's read-only Compose receipt. Indices are in the
# observed -f order; E3 is permitted only behind E2 on these application roles.
COMPOSE_FILES = (
    DB_PROJECT_DIR / 'compose.database.yaml',
    APP_PROJECT_DIR / 'compose.yaml',
    DB_PROJECT_DIR / 'compose.edge.yaml',
    DB_PROJECT_DIR / 'backend-image.override.json',
    PUBLICATIONS_DIR / 'b1532b7827851b9e2347522636089d36ce73ff11/compose.feedback.override.json',
    PUBLICATIONS_DIR / '89db0a587174f2ff3867186980f91fb88ca824a9/compose.feedback.override.json',
    PUBLICATIONS_DIR / '5713c056c54155d6ae42bd837cb38c8359cc30e6/compose.control-publishing.json',
    PUBLICATIONS_DIR / '63c2ace70d861bca2fd6b475b08a5d49006954c0/compose.today.json',
    PUBLICATIONS_DIR / '8b7d5dd274fd6e57a1c2c718bb2607aa99da6481/compose.focus-tour.json',
    PUBLICATIONS_DIR / '9ba82dfa7188996185ef01501b855184e1741b97/compose.guest-demo.json',
    TELEGRAM_PUBLICATION_DIR / 'compose.telegram-disabled.json',
    TELEGRAM_PUBLICATION_DIR / 'compose.telegram-mini-app-only.json',
    TELEGRAM_PUBLICATION_DIR / 'compose.telegram-worker.json',
    PUBLICATIONS_DIR / '185a430250611780af3a26207f8766f5f7a071c2/compose.telegram-login-preview.json',
    PUBLICATIONS_DIR / '3b37ab89bbcc3d7b533d82122cecbe6bfc85e3a0/compose.telegram-calendar.json',
    PUBLICATIONS_DIR / '6700bf865abc88b385d36f424a4c064288ba84bb/compose.telegram-import.json',
    PUBLICATIONS_DIR / 'ccfcdc52ed3c3d2dde4e870084878059678f7104/compose.telegram-import.json',
    PUBLICATIONS_DIR / (OLD_API + '/compose.telegram-api.json'),
    PUBLICATIONS_DIR / (OLD_WORKER + '/compose.telegram-worker.json'),
)
COMPOSE_FILE_ORDER = {
    'db': (1,),
    'api': (2, 1, *range(3, 19)),
    'mail': (2, 1, *range(3, 12), 15),
    WORKER: (2, 1, *range(3, 18), 19),
}
COMPOSE_PATHS = {
    role: tuple(COMPOSE_FILES[number - 1] for number in order)
    for role, order in COMPOSE_FILE_ORDER.items()
}
ENV_PATHS = {role: (DB_ENV_FILE,) if role == 'db' else (ENV_FILE, TELEGRAM_ENV_FILE) for role in SERVICES}
COMPOSE_OWNERSHIP = {path: (0, 0, 0o600) for path in (*COMPOSE_FILES, DB_ENV_FILE, ENV_FILE, TELEGRAM_ENV_FILE)}
COMPOSE_OWNERSHIP[APP_PROJECT_DIR / 'compose.yaml'] = (0, 987, 0o644)
OBSERVED_COMPOSE_HASHES = {
    'db': 'b6f223f81bcb48f7d602950b6107ea968f56c49b8ae714f21bf93d809e0cffef',
    'api': '8bb0933929531415cb216d2fa69314a0e6e2c620d3e215e0bda168c3aebcdacc',
    'mail': 'fca45b87d22fd31a7aff9a7d528af7c60045276c23c804463541dacc37f7779a',
    WORKER: 'bdc423ec40fa2863f97d3f8ad325e66caf18afe447370992ce9f27a3cfe5acb0',
}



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
    need(data['Name'] == '/' + name and labels.get(COMPOSE_LABEL + 'project') == PROJECT and
         labels.get(COMPOSE_LABEL + 'service') == service and
         labels.get(COMPOSE_LABEL + 'project.working_dir') == str(PROJECT_DIRS[service]),
         f'unexpected Compose name, project, role or working_dir for {service}')
    return data


def image_label(image):
    data, = json.loads(docker('image', 'inspect', image, label='inspect pinned image'))
    return data['Id'], (data['Config'].get('Labels') or {}).get(REVISION_LABEL)


def observed_revision(service):
    data = inspect_service(service)
    image_id, revision = image_label(data['Image'])
    need(image_id == data['Image'], f'{service} image identity mismatch')
    return revision


def compose_hash(command, service):
    fields = docker(*command, 'config', f'--hash={service}', label=f'resolve {service} Compose hash').decode().split()
    need(len(fields) == 2 and fields[0] == service and re.fullmatch('[0-9a-f]{64}', fields[1]),
         f'cannot read resolved {service} Compose hash')
    return fields[1]


def file_identity(info):
    return {
        'device': info.st_dev, 'inode': info.st_ino, 'uid': info.st_uid, 'gid': info.st_gid,
        'mode': stat.S_IMODE(info.st_mode), 'size': info.st_size,
        'mtime_ns': info.st_mtime_ns, 'ctime_ns': info.st_ctime_ns,
    }


def compose_file_fingerprint(path):
    policy = COMPOSE_OWNERSHIP.get(path)
    if policy is None:
        checkpoint = path.parent
        names = {f'{role}-{variant}.json' for role in ('api', WORKER) for variant in ('previous', 'next')}
        need(checkpoint.parent == CHECKPOINTS and
             checkpoint.name in {'web-telegram-' + revision for revision in CANDIDATES} and path.name in names,
             'unexpected Compose input outside the reviewed paths and generated overrides')
        policy = (0, 0, 0o600)
    need(path.is_absolute() and '..' not in path.parts, 'Compose input is not a canonical absolute path')
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    directory = os.open('/', directory_flags)
    try:
        for component in path.parts[1:-1]:
            child = os.open(component, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
    except OSError:
        raise Blocked('Compose input is missing or has a symbolic link or invalid path component') from None
    finally:
        os.close(directory)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        need(stat.S_ISREG(info.st_mode) and (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == policy,
             'Compose input is not a regular file with the reviewed owner and mode')
        observed = file_identity(info)
        checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
        need(observed == file_identity(os.fstat(stream.fileno())), 'Compose input changed during its read')
    return {**observed, 'sha256': checksum}


def input_fingerprints(command):
    paths = [Path(command[index + 1]) for index, option in enumerate(command) if option in ('--env-file', '-f')]
    need(len(paths) == len(set(paths)), 'duplicate Compose input')
    fingerprints = {str(path): compose_file_fingerprint(path) for path in paths}
    identities = {(data['device'], data['inode']) for data in fingerprints.values()}
    need(len(identities) == len(paths), 'duplicate underlying Compose file')
    return fingerprints


def compose_config(service, data):
    labels = data['Config']['Labels']
    env_files, files = ENV_PATHS[service], COMPOSE_PATHS[service]
    # Compare raw strings before pathlib can normalize repeated separators or dots.
    need(labels.get(COMPOSE_LABEL + 'project.environment_file') == ','.join(map(str, env_files)),
         f'{service} Compose environment path list differs from the reviewed order')
    need(labels.get(COMPOSE_LABEL + 'project.config_files') == ','.join(map(str, files)),
         f'{service} Compose config path list differs from the reviewed order')
    observed_hash = labels.get(COMPOSE_LABEL + 'config-hash')
    need(observed_hash == OBSERVED_COMPOSE_HASHES[service],
         f'{service} active Compose config-hash differs from the reviewed receipt')
    command = ['compose', '--project-name', PROJECT, '--project-directory', str(PROJECT_DIRS[service])]
    for path in env_files:
        command.extend(('--env-file', str(path)))
    for path in files:
        command.extend(('-f', str(path)))
    command.extend(('--profile', 'telegram-pilot'))
    fingerprints = input_fingerprints(command)
    need(compose_hash(command, service) == observed_hash,
         f'{service} resolved Compose hash differs from the active container; check its launch files')
    need(input_fingerprints(command) == fingerprints, f'{service} Compose inputs changed during hash verification')
    return {'command': command, 'fingerprints': fingerprints, 'service_hash': observed_hash}


def verify_inputs(plan):
    for service, saved in plan['baseline_compose'].items():
        command, fingerprints = saved['command'], saved['fingerprints']
        need(input_fingerprints(command) == fingerprints and
             compose_hash(command, service) == saved['service_hash'] and input_fingerprints(command) == fingerprints,
             f'the pinned {service} Compose configuration changed; keep maintenance active and re-review')
    for group in ('previous', 'next'):
        for data in plan[group].values():
            need(input_fingerprints(data['command']) == data['fingerprints'],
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


def verify_ci(revision):
    for run_id, workflow, event in CANDIDATES[revision]:
        request = Request(f'https://api.github.com/repos/{REPO}/actions/runs/{run_id}',
                          headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'ULADIM-Work-release'})
        with urlopen(request, timeout=15) as response:
            row = json.load(response)
        need(row['head_sha'] == revision and row['event'] == event and
             row['path'].split('@')[0] == f'.github/workflows/{workflow}.yml' and
             row['status'] == 'completed' and row['conclusion'] == 'success',
             f'exact CI run {run_id} has not passed')
    print('PASS exact Web, Core PR and Core push', flush=True)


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


def database_identity(db):
    mounts = [mount for mount in db['Mounts'] if mount['Destination'] == str(PGDATA_MOUNT)]
    need(len(mounts) == 1 and mounts[0]['Type'] == 'volume' and mounts[0]['Name'] == DB_VOLUME and
         mounts[0]['RW'] is True, 'unexpected PostgreSQL data volume or mount mode')
    mount = mounts[0]
    volume, = json.loads(docker('volume', 'inspect', DB_VOLUME, label='inspect the existing PostgreSQL volume'))
    owner = (volume.get('Labels') or {}).get(COMPOSE_LABEL + 'project', PROJECT)
    need(volume['Name'] == DB_VOLUME and volume['Driver'] == mount['Driver'] and
         volume['Mountpoint'] == mount['Source'] and bool(volume.get('CreatedAt')) and owner == PROJECT,
         'PostgreSQL volume identity differs from its container mount')
    state = db['State']
    need(state['Status'] == 'running' and state['Running'] and not state['Paused'] and
         not state['Restarting'] and bool(state['StartedAt']), 'PostgreSQL container is not steadily running')
    postgres = json.loads(sql(db['Id'], """SELECT json_build_object(
        'database', current_database(), 'role', current_user,
        'transaction_read_only', current_setting('transaction_read_only'),
        'in_recovery', pg_is_in_recovery(), 'data_directory', current_setting('data_directory'),
        'postmaster_epoch', extract(epoch FROM pg_postmaster_start_time())::text)"""))
    data_dir = Path(postgres['data_directory'])
    need(postgres['database'] == 'lifeos' and postgres['role'] == 'postgres' and
         postgres['transaction_read_only'] == 'off' and postgres['in_recovery'] is False and
         data_dir.is_relative_to(PGDATA_MOUNT) and '..' not in data_dir.parts,
         'PostgreSQL is not the expected writable primary on its existing data volume')
    return {
        'container': db['Id'], 'image': db['Image'], 'started_at': state['StartedAt'],
        'restart_count': db['RestartCount'], 'restart_policy': db['HostConfig']['RestartPolicy'],
        'service_hash': db['Config']['Labels'][COMPOSE_LABEL + 'config-hash'],
        'volume': {key: volume[key] for key in ('Name', 'Driver', 'Mountpoint', 'CreatedAt')},
        'mount': {'destination': mount['Destination'], 'writable': mount['RW']},
        'postgres': postgres,
    }


def verify_database(expected):
    need(database_identity(inspect_service('db')) == expected,
         'PostgreSQL container, volume, configuration, uptime or mode changed')


def poller_locked(db_id):
    # Read the existing bigint advisory lock without acquiring it.
    value = sql(db_id, f"""SELECT EXISTS (SELECT FROM pg_locks WHERE locktype='advisory'
        AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
        AND classid=0::oid AND objid={WORKER_LOCK}::oid AND objsubid=1
        AND granted AND mode='ExclusiveLock')""")
    need(value in ('t', 'f'), 'cannot determine Telegram polling lock')
    return value == 't'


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
        need(image_label(active[service]['Image']) == (active[service]['Image'], revision),
             f'{service} revision differs from the rehearsed baseline')
    db = active['db']
    need(poller_locked(db['Id']), 'the existing Telegram worker polling lock is absent')
    environment = dict(item.split('=', 1) for item in active['api']['Config']['Env'])
    need(not public_telegram(environment), 'current API already advertises Telegram Login; re-review this release')
    return active


def baseline_topology(expected):
    active = check_baseline()
    db = database_identity(active['db'])
    need(schema(active['db']['Id']) == expected[:32], 'live schema is not exact 032 with matching digests')
    pinned = {service: compose_config(service, row) for service, row in active.items()}
    ensure_same_containers(active)
    verify_database(db)
    return active, db, pinned


def ensure_same_containers(expected):
    for service, row in expected.items():
        current = inspect_service(service)
        need((current['Id'], current['Image']) == (row['Id'], row['Image']) and
             current['Config']['Labels'] == row['Config']['Labels'],
             f'{service} container or Compose labels changed during preflight')


def preflight_receipt(expected):
    competing_release()
    active, db, pinned = baseline_topology(expected)
    for service, row in active.items():
        command = pinned[service]['command']
        print(json.dumps({
            'service': service, 'name': row['Name'], 'project': PROJECT,
            'container_id': row['Id'], 'image_id': row['Image'],
            'working_dir': str(PROJECT_DIRS[service]),
            'config_files': [command[i + 1] for i, flag in enumerate(command) if flag == '-f'],
            'environment_files': [command[i + 1] for i, flag in enumerate(command) if flag == '--env-file'],
            'compose_config_hash': pinned[service]['service_hash'],
        }, sort_keys=True))
    print(json.dumps({'database': db, 'migrations': 32, 'last': expected[31].split()[0],
                      'verified_api_revision': OLD_API, 'verified_worker_revision': OLD_WORKER}, sort_keys=True))
    print('PASS read-only mixed Compose preflight, exact 032 and existing database', flush=True)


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


def pin_previous(checkpoint, active, db, baseline, candidate_tag, revision):
    plan = {'revision': revision, 'db': active['db']['Id'], 'mail': active['mail']['Id'],
            'database_identity': db, 'baseline_compose': baseline, 'previous': {}, 'next': {}}
    for service in ('api', WORKER):
        before = 'uladim-work-release:' + service + '-before-' + revision
        old_id = active[service]['Image']
        command = baseline[service]['command']
        docker('image', 'tag', old_id, before, label=f'pin previous {service}')
        need(image_label(before)[0] == old_id, f'previous {service} image cannot be pinned')
        for variant, tag in (('previous', before), ('next', candidate_tag)):
            path = checkpoint / f'{service}-{variant}.json'
            services = {service: {'image': tag}}
            if service == 'api' and variant == 'next':
                services['migrate'] = {'image': tag}
            write_json(path, {'services': services})
            updated = with_override(command, path)
            previous_model = model(command)
            for name in services:
                previous_model[name]['image'] = tag
            need(model(updated) == previous_model, f'{service} override changes more than image pins')
            plan[variant][service] = {'command': updated, 'tag': tag, 'id': image_label(tag)[0],
                                      'fingerprints': input_fingerprints(updated)}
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
    need(service in ('api', WORKER), 'only API and Telegram worker may be recreated')
    pin = plan[variant][service]
    need(image_label(pin['tag'])[0] == pin['id'], f'{variant} {service} image pin changed')
    need(input_fingerprints(pin['command']) == pin['fingerprints'],
         f'{variant} {service} Compose inputs changed before recreation')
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
    verify_database(plan['database_identity'])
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
    verify_database(plan['database_identity'])
    need(schema(db_id) == database_schema, 'database schema changed during image rollback')
    print(f'PASS rollback API {OLD_API} worker {OLD_WORKER}; database unchanged by rollback', flush=True)


def release(revision, checkpoint, expected):
    verify_ci(revision)
    competing_release()
    need(not checkpoint.exists(), 'checkpoint already exists; do not repeat release')
    active, db, baseline = baseline_topology(expected)
    db_id = active['db']['Id']
    checkpoint.mkdir(mode=0o700)
    candidate_tag, candidate_id = build(checkpoint, revision, active['api']['Image'])
    plan = pin_previous(checkpoint, active, db, baseline, candidate_tag, revision)
    need(all(row['id'] == candidate_id for row in plan['next'].values()), 'candidate image pins disagree')
    competing_release()
    verify_inputs(plan)
    ensure_same_containers(active)
    verify_database(db)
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
        verify_database(db)
        need(image_label(candidate_tag)[0] == candidate_id, 'migrator image pin changed')
        need(schema(db_id) == expected[:32], 'live schema changed before migration')
        docker(*plan['next']['api']['command'], 'run', '--rm', '--no-deps', '-T', '--pull', 'never', 'migrate',
               label='run the pinned PostgreSQL migrator', timeout=600)
        verify_database(db)
        need(schema(db_id) == expected, 'candidate migration inventory is not exact 035')
        new_rows = sql(db_id, 'SELECT (SELECT count(*) FROM family_billing_cutoff) + '
                       '(SELECT count(*) FROM family_legacy_workspaces) + '
                       '(SELECT count(*) FROM telegram_mini_launches) + '
                       '(SELECT count(*) FROM telegram_chat_access)')
        need(new_rows == '0', 'new tables already contain data in the closed maintenance window')
        print('PASS schema 032 → 035; new tables empty', flush=True)
        up(plan, 'next', 'api')
        api_health()
        up(plan, 'next', WORKER)
        worker_health(db_id)
        resume_mail(plan)
        verify_database(db)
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
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument('--rollback', action='store_true')
    operation.add_argument('--preflight', action='store_true',
                           help='verify the active topology and print a secret-free read-only receipt')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        need(os.geteuid() == 0 and socket.gethostname().split('.')[0] == HOST, 'wrong Hostinger node or user')
        need(not os.environ.get('DOCKER_HOST') and not os.environ.get('DOCKER_CONTEXT') and
             docker('context', 'show', label='verify local Docker context').strip() == b'default',
             'Docker must target the local Hostinger engine')
        checkpoint = CHECKPOINTS / ('web-telegram-' + args.revision)
        if args.preflight:
            need(not checkpoint.exists(), 'checkpoint already exists; review it before any release')
            if RELEASE_LOCK.exists():
                # Reading an existing file and taking a shared lock creates no files.
                with RELEASE_LOCK.open('r') as handle:
                    try:
                        fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    except BlockingIOError:
                        raise Blocked('another process holds the ULADIM release lock') from None
                    preflight_receipt(schema_for(args.revision))
            else:
                preflight_receipt(schema_for(args.revision))
            return
        need(args.window_confirmed, 'Work has not confirmed the exclusive maintenance window')
        with RELEASE_LOCK.open('a') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Blocked('another process holds the ULADIM release lock') from None
            expected = schema_for(args.revision)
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

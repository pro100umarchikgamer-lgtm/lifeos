"""Download a snapshot of the customer's own live records without storing an archive."""
import datetime as dt
import json

from cryptography.fernet import InvalidToken

from .service import canonical, identifier, require

SECTIONS = {
    'tasks': ('task', 'shopping'),
    'calendar': ('event',),
    'notes': ('note',),
    'finance': ('account', 'transaction', 'transfer', 'budget'),
}
MAX_EXPORT_ROWS = 5000
MAX_EXPORT_BYTES = 12 * 1024 * 1024
PAGE_ROWS = 256
PAGE_BYTES = 512 * 1024
CURSOR_SECONDS = 1800


def _selection(backend, db, actor, body):
    workspace = identifier(body['workspace_id'])
    section = body['section']
    require(isinstance(section, str) and (section == 'all' or section in SECTIONS), 'invalid_fields')
    space = backend._workspace(db, actor, workspace)
    kinds = tuple(kind for selected in SECTIONS.values() for kind in selected) if section == 'all' else SECTIONS[section]
    return space, section, kinds


def _metadata(space, section, exported_at):
    return {
        'format': 'uladim-export',
        'version': 1,
        'exported_at': dt.datetime.fromtimestamp(exported_at, dt.timezone.utc).isoformat(timespec='seconds'),
        'workspace': {'name': space['name'], 'kind': space['kind']},
        'section': section,
        'amounts': 'decimal strings in minor units',
    }


def _record(backend, db, row, is_owned_account):
    data = backend._data(db, row)['data']
    for key in ('assignees', 'participants'):
        data.pop(key, None)
    for key in ('account_id', 'from_id', 'to_id'):
        if data.get(key) and not is_owned_account(data[key]):
            data[key] = None
    for key, value in data.items():
        if key.endswith('_minor'):
            data[key] = str(value)
    return {'id': row['id'], 'kind': row['kind'], 'data': data}


def _rows(db, workspace, owner, kinds, limit, seq=-1, record_id=''):
    kind_params = ','.join('?' for _ in kinds)
    return db.execute(f"""SELECT r.* FROM records r
        WHERE r.workspace_id=? AND r.owner_id=? AND r.deleted=0 AND r.kind IN ({kind_params})
        AND (r.seq>? OR (r.seq=? AND r.id>?))
        AND NOT EXISTS (SELECT 1 FROM erased_financial_stubs e WHERE e.record_id=r.id)
        ORDER BY r.seq,r.id LIMIT ?""",
        (workspace, owner, *kinds, seq, seq, record_id, limit)).fetchall()


def export_records(backend, db, actor, body):
    """Keep the single-response contract for already cached Web clients."""
    require(set(body) == {'workspace_id', 'section'}, 'invalid_fields')
    space, section, kinds = _selection(backend, db, actor, body)
    rows = _rows(db, space['id'], actor['id'], kinds, MAX_EXPORT_ROWS + 1)
    require(len(rows) <= MAX_EXPORT_ROWS, 'export_limit', 413)
    owned_accounts = {row['id'] for row in rows if row['kind'] == 'account'}
    metadata = _metadata(space, section, backend.clock())
    start = canonical(metadata)[:-1].encode() + b',"records":['
    size = len(start) + len(b']}')
    records = []
    for row in rows:
        encoded = canonical(_record(backend, db, row, owned_accounts.__contains__)).encode()
        size += len(encoded) + bool(records)
        require(size <= MAX_EXPORT_BYTES, 'export_limit', 413)
        records.append(encoded)
    return start + b','.join(records) + b']}'


def export_page(backend, db, actor, session_hash, body):
    """Bound each request, with fresh access and a consistent audited revision."""
    require(set(body) in ({'workspace_id', 'section'}, {'workspace_id', 'section', 'cursor'}), 'invalid_fields')
    space, section, kinds = _selection(backend, db, actor, body)
    workspace, owner = space['id'], actor['id']
    now = int(backend.clock())
    stamp = db.execute('SELECT COALESCE(MAX(seq),0) FROM changes WHERE workspace_id=?', (workspace,)).fetchone()[0]
    context = ['records-export-page-v1', session_hash, workspace, section]
    start = (-1, '')
    started_at = now
    if 'cursor' in body:
        raw = body['cursor']
        require(isinstance(raw, str) and 0 < len(raw) <= 1024 and raw.isascii(), 'export_cursor_invalid')
        try:
            cursor = json.loads(backend.cipher.decrypt(raw.encode('ascii')))
        except (InvalidToken, ValueError):
            require(False, 'export_cursor_invalid')
        require(isinstance(cursor, list) and len(cursor) == 5 and cursor[0] == context, 'export_cursor_invalid')
        _, revision, started_at, seq, record_id = cursor
        require(0 <= now - started_at < CURSOR_SECONDS, 'export_snapshot_changed', 409)
        require(revision == stamp, 'export_snapshot_changed', 409)
        start = (seq, record_id)

    account_scope = {}

    def is_owned_account(record_id):
        if record_id not in account_scope:
            account_scope[record_id] = bool(db.execute(
                """SELECT 1 FROM records r WHERE r.id=? AND r.workspace_id=? AND r.owner_id=?
                   AND r.kind='account' AND r.deleted=0
                   AND NOT EXISTS (SELECT 1 FROM erased_financial_stubs e WHERE e.record_id=r.id)""",
                (record_id, workspace, owner)).fetchone())
        return account_scope[record_id]

    rows = _rows(db, workspace, owner, kinds, PAGE_ROWS + 1, *start)
    records = []
    size = 0
    for row in rows[:PAGE_ROWS]:
        record = _record(backend, db, row, is_owned_account)
        size += len(canonical(record).encode('utf-8')) + 1
        if records and size > PAGE_BYTES:
            break
        records.append(record)
    next_cursor = None
    if len(records) < len(rows):
        last = rows[len(records) - 1]
        next_cursor = backend.cipher.encrypt(canonical(
            [context, stamp, started_at, last['seq'], last['id']]).encode()).decode('ascii')
    return {'metadata': _metadata(space, section, started_at), 'records': records, 'next_cursor': next_cursor}

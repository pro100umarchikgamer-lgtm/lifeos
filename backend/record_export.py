"""Download a snapshot of the customer's own live records without storing an archive."""
import datetime as dt

from .service import canonical, identifier, require

SECTIONS = {
    'tasks': ('task', 'shopping'),
    'calendar': ('event',),
    'notes': ('note',),
    'finance': ('account', 'transaction', 'transfer', 'budget'),
}
MAX_EXPORT_ROWS = 5000
MAX_EXPORT_BYTES = 12 * 1024 * 1024


def export_records(backend, db, actor, body):
    require(set(body) == {'workspace_id', 'section'}, 'invalid_fields')
    workspace = identifier(body['workspace_id'])
    section = body['section']
    require(isinstance(section, str) and (section == 'all' or section in SECTIONS), 'invalid_fields')
    space = backend._workspace(db, actor, workspace)
    kinds = tuple(kind for selected in SECTIONS.values() for kind in selected) if section == 'all' else SECTIONS[section]
    kind_params = ','.join('?' for _ in kinds)
    rows = db.execute(f"""SELECT r.* FROM records r
        WHERE r.workspace_id=? AND r.owner_id=? AND r.deleted=0 AND r.kind IN ({kind_params})
        AND NOT EXISTS (SELECT 1 FROM erased_financial_stubs e WHERE e.record_id=r.id)
        ORDER BY r.seq,r.id LIMIT ?""",
        (workspace, actor['id'], *kinds, MAX_EXPORT_ROWS + 1)).fetchall()
    require(len(rows) <= MAX_EXPORT_ROWS, 'export_limit', 413)
    owned_accounts = {row['id'] for row in rows if row['kind'] == 'account'}

    metadata = {
        'format': 'uladim-export',
        'version': 1,
        'exported_at': dt.datetime.fromtimestamp(backend.clock(), dt.timezone.utc).isoformat(timespec='seconds'),
        'workspace': {'name': space['name'], 'kind': space['kind']},
        'section': section,
        'amounts': 'decimal strings in minor units',
    }
    start = canonical(metadata)[:-1].encode() + b',"records":['
    size = len(start) + len(b']}')
    records = []
    for row in rows:
        data = backend._data(db, row)['data']
        for key in ('assignees', 'participants'):
            data.pop(key, None)
        for key in ('account_id', 'from_id', 'to_id'):
            if key in data and data[key] not in owned_accounts:
                data[key] = None
        for key, value in data.items():
            if key.endswith('_minor'):
                data[key] = str(value)
        encoded = canonical({'id': row['id'], 'kind': row['kind'], 'data': data}).encode()
        size += len(encoded) + bool(records)
        require(size <= MAX_EXPORT_BYTES, 'export_limit', 413)
        records.append(encoded)
    return start + b','.join(records) + b']}'

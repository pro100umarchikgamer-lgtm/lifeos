"""One server authority for access, independent of distribution and billing.

No production purchase adapter is configured by this release. Manual access is
not a transaction, a store trial or an authorization to charge a payment card.
"""
from dataclasses import dataclass
import json
from pathlib import Path
import uuid

from .service import Failure, canonical, identifier, require, text, token_hash

TIERS = {'Free': 0, 'Plus': 1, 'Premium': 2}
SOURCES = {'google_play', 'rustore', 'web'}
STATES = {'active', 'trial', 'cancelled', 'grace', 'hold', 'paused', 'expired', 'refunded', 'revoked'}
ACTIVE = {'active', 'trial', 'cancelled', 'grace'}
# These are release gates, independent of database catalog edits, grants and
# overrides. Removing them requires a reviewed implementation release.
DISABLED_TIERS = {'Premium'}
DISABLED_FEATURES = {'ai_assistant'}
FREE_FEATURES = {'personal_core', 'family_sync', 'custom_charts',
                 'extended_personalization', 'statement_import', 'advanced_planning'}


def default_catalog():
    return json.loads(Path(__file__).with_name('plans.json').read_text())


def catalog(db):
    row = db.execute('SELECT body FROM plan_catalog ORDER BY version DESC LIMIT 1').fetchone()
    release = default_catalog()
    stored = json.loads(row['body']) if row else None
    # An old schema can have an arbitrarily high revision from owner edits.
    # Upgrade its shape without reusing an already-persisted revision number.
    if stored and stored.get('schema_version') == release['schema_version'] and stored['version'] >= release['version']:
        return stored
    if stored:
        release['version'] = max(release['version'], stored['version'] + 1)
    return release


def validate_catalog(value, previous):
    require(isinstance(value, dict) and set(value) == set(previous))
    require(type(value['version']) is int and value['version'] == previous['version'] + 1, 'revision_conflict', 409)
    require(value['schema_version'] == 2)
    require(value['sales_enabled'] is False, 'payments_unconfigured', 409)
    require(value['approval'] == 'free_preview_release')
    require(value['phase'] == 'free_preview' and value['offers'] == [])
    require(value['disabled_features'] == ['ai_assistant'], 'feature_unavailable', 409)
    require(value['features'] == previous['features'])
    require(isinstance(value['tiers'], dict) and set(value['tiers']) == set(TIERS))
    for tier, plan in value['tiers'].items():
        require(isinstance(plan, dict) and set(plan) == {'features', 'limits', 'price', 'availability'})
        require(plan['availability'] == {'Free': 'available', 'Plus': 'preview', 'Premium': 'unavailable'}[tier], 'tier_unavailable', 409)
        require(isinstance(plan['features'], list) and len(plan['features']) == len(set(plan['features'])) and set(plan['features']) <= set(value['features']))
        require('personal_core' in plan['features'] and plan['price'] is None)
        require(isinstance(plan['limits'], dict) and set(plan['limits']) == {'shared_records'})
        limit = plan['limits']['shared_records']
        require(limit is None or (type(limit) is int and 1 <= limit <= 1000000))
    # Existing offline/personal functionality is never monetized retroactively.
    require(set(previous['tiers']['Free']['features']) <= set(value['tiers']['Free']['features']), 'existing_features_preserved', 409)
    require(FREE_FEATURES <= set(value['tiers']['Free']['features']), 'existing_features_preserved', 409)
    require(value['tiers']['Free']['limits']['shared_records'] is None, 'existing_features_preserved', 409)
    require(not (set(value['tiers']['Free']['features']) & DISABLED_FEATURES), 'feature_unavailable', 409)
    require(not (set(value['tiers']['Plus']['features']) & DISABLED_FEATURES), 'feature_unavailable', 409)


def provider_readiness():
    """No billing SDK, merchant products, credentials or sandbox proof shipped."""
    return {source: {'verification_configured': False, 'purchase_enabled': False,
                     'restore_enabled': False, 'status': 'unconfigured'}
            for source in ('google_play', 'rustore', 'web')}


def family_billing_active(db, current_catalog):
    return bool(current_catalog['sales_enabled'] and db.execute(
        'SELECT 1 FROM family_billing_cutoff WHERE singleton=1').fetchone())


def _account_access(db, uid, now, c):
    identifier(uid)
    grants = db.execute('SELECT id,tier,source,starts_at,valid_until,revoked_at,reason FROM entitlement_grants WHERE user_id=? ORDER BY starts_at DESC,id', (uid,)).fetchall()
    purchases = db.execute('SELECT source,product_id,tier,state,valid_until,trial_until FROM provider_purchases WHERE user_id=? ORDER BY updated_at DESC', (uid,)).fetchall()
    active = [dict(row, basis='grant') for row in grants if row['tier'] not in DISABLED_TIERS and row['starts_at'] <= now and not row['revoked_at'] and (row['valid_until'] is None or row['valid_until'] > now)]
    active += [dict(row, basis='purchase') for row in purchases if row['tier'] not in DISABLED_TIERS and row['state'] in ACTIVE and row['valid_until'] > now]
    chosen = max(active, key=lambda row: (TIERS[row['tier']], row['valid_until'] is None, row['valid_until'] or 0), default=None)
    tier = chosen['tier'] if chosen else 'Free'
    holds = {row['service']: row['until_at'] for row in db.execute('SELECT service,until_at FROM service_holds WHERE user_id=? AND until_at>?', (uid, now)).fetchall()}
    if 'premium' in holds:
        tier = 'Free'
        chosen = None
    plan = c['tiers'][tier]
    flags = {name: name in plan['features'] for name in c['features']}
    for row in db.execute('SELECT feature,enabled,valid_until FROM entitlement_overrides WHERE user_id=?', (uid,)).fetchall():
        if row['feature'] in flags and row['feature'] != 'personal_core' and (row['valid_until'] is None or row['valid_until'] > now):
            flags[row['feature']] = bool(row['enabled'])
    flags['personal_core'] = True
    # Existing preview functionality stays free, even if old saved catalogs or
    # staff overrides predate the new explicit import/planning feature names.
    for feature in FREE_FEATURES:
        flags[feature] = True
    if family_billing_active(db, c):
        flags['family_sync'] = TIERS[tier] >= TIERS['Plus']
    for feature in DISABLED_FEATURES:
        flags[feature] = False
    return {'tier': tier, 'catalog_version': c['version'], 'features': flags, 'limits': plan['limits'],
            'evaluated_at': now, 'phase': 'free_preview', 'catalog': c,
            'unavailable_tiers': sorted(DISABLED_TIERS), 'disabled_features': sorted(DISABLED_FEATURES),
            'purchase_actions': [], 'providers': provider_readiness(),
            'valid_until': chosen['valid_until'] if chosen else None,
            'source': chosen['source'] if chosen else None,
            'billing_managed_by': chosen['source'] if chosen and chosen['basis'] == 'purchase' else None,
            'payment_required': False, 'payments_enabled': False, 'holds': holds,
            'grants': [dict(row) for row in grants], 'purchases': [dict(row) for row in purchases],
            'duplicate_purchase_warning': any(row['tier'] not in DISABLED_TIERS and row['state'] in ACTIVE and row['valid_until'] > now for row in purchases)}


# Count only current verified adults with evidence of accepting an invitation.
# The acceptance audit survives deletion of an already-used invitation.
FAMILY_WITH_PARTNER = """EXISTS (SELECT 1 FROM memberships owner_member
    WHERE owner_member.workspace_id=w.id AND owner_member.user_id=w.creator_id AND owner_member.active=1)
    AND EXISTS (SELECT 1 FROM memberships partner
    JOIN users account ON account.id=partner.user_id AND account.verified=1
    LEFT JOIN account_state state ON state.user_id=partner.user_id
    WHERE partner.workspace_id=w.id AND partner.user_id<>w.creator_id AND partner.active=1
    AND partner.role IN ('parent','adult') AND partner.profile_id IS NULL
    AND COALESCE(state.deleted_at,0)=0 AND COALESCE(state.disabled_until,0)<=?
    AND NOT EXISTS (SELECT 1 FROM deletion_jobs d WHERE d.user_id=partner.user_id AND d.state='erasing')
    AND (EXISTS (SELECT 1 FROM invitations i WHERE i.workspace_id=w.id AND i.used_by=partner.user_id
                 AND i.role IN ('parent','adult'))
         OR EXISTS (SELECT 1 FROM changes c WHERE c.workspace_id=w.id AND c.actor_id=partner.user_id
                    AND c.kind='invite.accept')))"""

def record_family_cutoff(db, prior, published, now):
    """Called under the same ordered transaction as catalog publication and membership changes."""
    if prior['sales_enabled'] or not published['sales_enabled']:
        return
    first = db.execute('INSERT INTO family_billing_cutoff(singleton,activated_at) VALUES(1,?) '
                       'ON CONFLICT(singleton) DO NOTHING RETURNING singleton', (now,)).fetchone()
    if first:
        db.execute("INSERT INTO family_legacy_workspaces(workspace_id,cutoff) "
                   "SELECT w.id,1 FROM workspaces w WHERE w.kind='family' AND w.dissolved=0 AND "
                   + FAMILY_WITH_PARTNER, (now,))


def family_legacy(db, uid, now):
    marker = db.execute('SELECT activated_at FROM family_billing_cutoff WHERE singleton=1').fetchone()
    rows = db.execute("SELECT w.id, g.workspace_id AS preserved, " + FAMILY_WITH_PARTNER + " AS qualifies "
                      "FROM memberships m JOIN workspaces w ON w.id=m.workspace_id "
                      "LEFT JOIN family_legacy_workspaces g ON g.workspace_id=w.id "
                      "WHERE m.user_id=? AND m.active=1 AND w.kind='family' AND w.dissolved=0 ORDER BY w.id",
                      (now,uid)).fetchall()
    return {'activated_at': marker['activated_at'] if marker else None,
            'workspaces': [{'workspace_id': row['id'], 'grandfathered': bool(row['preserved']),
                            'qualifies_now': bool(row['preserved'] if marker else row['qualifies'])}
                           for row in rows]}


def resolve(db, uid, now):
    access = _account_access(db, uid, now, catalog(db))
    access['family_legacy'] = family_legacy(db, uid, now)
    if any(space['grandfathered'] for space in access['family_legacy']['workspaces']):
        access['features']['family_sync'] = True
    return access


def family_available(db, owner_id, workspace_id, now):
    """Workspace access comes from that family's lasting grant or its current owner's plan."""
    c = catalog(db)
    if not family_billing_active(db, c):
        return True
    if workspace_id and db.execute('SELECT 1 FROM family_legacy_workspaces WHERE workspace_id=?',
                                   (workspace_id,)).fetchone():
        return True
    return _account_access(db, owner_id, now, c)['features']['family_sync']


def accessible_spaces(db, rows, now):
    """Filter active membership rows during a paid phase, evaluating each sponsor only once."""
    c = catalog(db)
    if not family_billing_active(db, c):
        return rows
    sponsors = {}
    visible = []
    for row in rows:
        if row['kind'] == 'family' and not row['legacy_workspace']:
            owner = row['creator_id']
            if owner not in sponsors:
                sponsors[owner] = _account_access(db, owner, now, c)['features']['family_sync']
            if not sponsors[owner]:
                continue
        visible.append(row)
    return visible


def grant(db, uid, tier, source, valid_until, reason, actor, now):
    identifier(uid)
    require(tier in {'Plus', 'Premium'} and source in {'manual', 'promo'})
    require(tier not in DISABLED_TIERS, 'tier_unavailable', 409)
    require(valid_until is None or (type(valid_until) is int and now < valid_until <= now + 10 * 366 * 86400))
    text(reason, 500)
    require(db.execute('SELECT 1 FROM users WHERE id=?', (uid,)).fetchone() is not None, 'not_found', 404)
    gid = str(uuid.uuid4())
    db.execute('INSERT INTO entitlement_grants VALUES(?,?,?,?,?,?,0,?,?)', (gid, uid, tier, source, now, valid_until, reason, actor))
    return {'grant_id': gid, 'tier': tier, 'source': source, 'valid_until': valid_until, 'payment_created': False}


@dataclass(frozen=True)
class VerifiedPurchase:
    source: str
    reference: str
    event_id: str
    user_id: str
    product_id: str
    tier: str
    state: str
    valid_until: int
    revision: int
    trial_until: int | None = None


class ProviderAdapter:
    """Implement provider-side verification, not a client 'verified' boolean.

    Network adapters must verify a provider response and authoritative account
    binding before returning VerifiedPurchase. No HTTP route accepts this object.
    """
    source = ''
    # Exact provider product -> tier binding, supplied by trusted server
    # configuration only. Client tier and account claims are never a mapping.
    product_tiers = {}
    def verify(self, notification):
        raise Failure('provider_unconfigured', 503)


def reconcile(backend, adapter, notification):
    require(isinstance(adapter, ProviderAdapter), 'provider_unconfigured', 503)
    event = adapter.verify(notification)
    require(isinstance(event, VerifiedPurchase) and event.source == adapter.source and event.source in SOURCES, 'provider_verification_failed', 403)
    identifier(event.user_id)
    require(isinstance(event.tier, str) and isinstance(event.state, str) and event.tier in {'Plus', 'Premium'} and event.state in STATES)
    require(event.tier not in DISABLED_TIERS, 'tier_unavailable', 409)
    for value in [event.reference, event.event_id, event.product_id]: text(value, 512)
    require(adapter.product_tiers.get(event.product_id) == event.tier, 'provider_product_unconfigured', 409)
    require(type(event.valid_until) is int and event.valid_until > 0 and type(event.revision) is int and event.revision >= 0)
    require(event.trial_until is None or (type(event.trial_until) is int and 0 <= event.trial_until <= event.valid_until))
    digest = token_hash(canonical(event.__dict__))
    reference = token_hash(event.source + ':' + event.reference)
    with backend.transaction() as db:
        backend._account_available(db, event.user_id)
        old = db.execute('SELECT * FROM provider_events WHERE source=? AND event_id=?', (event.source, event.event_id)).fetchone()
        if old:
            require(old['digest'] == digest, 'provider_event_conflict', 409)
            return json.loads(old['result'])
        prior = db.execute('SELECT * FROM provider_purchases WHERE source=? AND reference_hash=?', (event.source, reference)).fetchone()
        require(prior is None or prior['user_id'] == event.user_id, 'purchase_already_bound', 409)
        require(db.execute('SELECT 1 FROM users WHERE id=?', (event.user_id,)).fetchone() is not None, 'not_found', 404)
        applied = prior is None or event.revision > prior['revision']
        if prior and event.revision == prior['revision']:
            require(all(prior[key] == getattr(event, key) for key in ['product_id', 'tier', 'state', 'valid_until', 'trial_until']), 'provider_revision_conflict', 409)
        if applied:
            db.execute('INSERT INTO provider_purchases VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source,reference_hash) DO UPDATE SET product_id=excluded.product_id,tier=excluded.tier,state=excluded.state,valid_until=excluded.valid_until,revision=excluded.revision,trial_until=excluded.trial_until,updated_at=excluded.updated_at',
                       (event.source, reference, event.user_id, event.product_id, event.tier, event.state, event.valid_until, event.revision, event.trial_until, int(backend.clock())))
        result = {'applied': applied, 'source': event.source, 'event_id': event.event_id}
        db.execute('INSERT INTO provider_events VALUES(?,?,?,?,?,?)', (event.source, event.event_id, digest, reference, int(backend.clock()), canonical(result)))
    return result

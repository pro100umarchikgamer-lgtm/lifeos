import copy
import json
import tempfile
import unittest
from pathlib import Path

from cryptography.fernet import Fernet
from backend.control import Control, StaffPrincipal, ROLE_PERMISSIONS, totp
from backend.entitlements import ProviderAdapter, VerifiedPurchase, catalog, reconcile, resolve
from backend.service import Backend, Failure


class FixtureProvider(ProviderAdapter):
    source = 'google_play'
    product_tiers = {'synthetic.plus': 'Plus'}
    def verify(self, event):
        return event


class ControlScenarios:
    def setup_control(self):
        self.control = Control(self.backend)
        self.enrollment = self.control.bootstrap(self.p1['email'])
        self.now = int(self.backend.clock())
        self.backend.clock = lambda: self.now
        session = self.control.login(self.p1['email'], 'a-valid-long-passphrase', totp(self.enrollment['totp_secret'], self.now // 30), 'test-agent')
        self.control_token = session['token']
        self.owner = self.control.authenticate(session['token'], 'test-agent')

    def test_totp_rfc6238_and_staff_session_fail_closed(self):
        # RFC 6238 SHA-1 vector at 59 seconds, reduced to six digits.
        self.assertEqual(totp('GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ', 1), '287082')
        with self.assertRaises(Failure): self.control.login(self.p1['email'], 'a-valid-long-passphrase', totp(self.enrollment['totp_secret'], self.now // 30), 'test-agent')
        with self.assertRaises(Failure): self.control.authenticate(self.control_token, 'different-agent')
        self.now += 901
        with self.assertRaises(Failure): self.control.authenticate(self.control_token, 'test-agent')

    def test_operator_recovery_requires_password_and_one_use_code(self):
        with self.assertRaises(Failure): self.control.recover_staff(self.p1['email'], 'wrong', self.enrollment['recovery_codes'][0])
        recovered = self.control.recover_staff(self.p1['email'], 'a-valid-long-passphrase', self.enrollment['recovery_codes'][0])
        with self.assertRaises(Failure): self.control.authenticate(self.control_token, 'test-agent')
        with self.assertRaises(Failure): self.control.recover_staff(self.p1['email'], 'a-valid-long-passphrase', self.enrollment['recovery_codes'][0])
        self.assertNotEqual(recovered['totp_secret'], self.enrollment['totp_secret'])

    def test_unique_owner_and_no_self_or_peer_escalation(self):
        with self.assertRaises(Failure): self.control.bootstrap(self.p2['email'])
        with self.assertRaises(Failure): self.control.update_staff(self.owner, self.owner.id, ['admin'], True, 1, 'not allowed')
        for role in ['support', 'auditor', 'moderator', 'billing_manager']:
            actor = StaffPrincipal('test', self.p2['id'], (role,))
            with self.assertRaises(Failure): self.control.update_staff(actor, self.owner.id, ['admin'], True, 1, 'not allowed')
        admin = StaffPrincipal('admin', self.p2['id'], ('admin',))
        with self.assertRaises(Failure): self.control.update_staff(admin, self.owner.id, ['admin'], True, 1, 'cannot demote owner')

    def test_grants_are_not_purchases_expire_and_keep_data(self):
        result = self.control.give_access(self.owner, self.p2['id'], 'Plus', 'manual', self.now + 100, 'Closed test access')
        self.assertFalse(result['payment_created'])
        with self.backend.connect() as db:
            active = resolve(db, self.p2['id'], self.now)
            self.assertEqual(active['tier'], 'Plus')
            self.assertEqual(active['purchases'], [])
            self.assertIsNone(active['billing_managed_by'])
            self.assertEqual(resolve(db, self.p2['id'], self.now + 101)['tier'], 'Free')
        self.control.revoke_access(self.owner, result['grant_id'], 'Access ended')
        with self.backend.connect() as db:
            self.assertEqual(resolve(db, self.p2['id'], self.now)['tier'], 'Free')
            self.assertIsNotNone(db.execute('SELECT id FROM users WHERE id=?', (self.p2['id'],)).fetchone())

    def test_role_permission_matrix_and_no_private_content(self):
        for role, permissions in ROLE_PERMISSIONS.items():
            actor = StaffPrincipal('test', self.p2['id'], (role,))
            for permission in {'users.read', 'plans.grant', 'users.moderate', 'staff.manage', 'plans.catalog', 'audit.read'}:
                if permission in permissions:
                    self.control.require(actor, permission)
                else:
                    with self.assertRaises(Failure): self.control.require(actor, permission)
        result = self.control.user(self.owner, self.p2['id'])
        self.assertEqual(set(result), {'user', 'devices', 'entitlements'})
        self.assertNotIn('password_hash', result['user'])
        self.assertNotIn('records', result)

    def test_bans_revoke_sessions_without_deleting_records(self):
        self.assertEqual(self.control.user(self.owner, self.p2['id'])['user']['disabled_until'], 0)
        token = self.backend.login(self.p2['email'], 'a-valid-long-passphrase')['token']
        self.control.moderate(self.owner, self.p2['id'], 'account', self.now + 3600, 'Test abuse restriction')
        moderator = StaffPrincipal('moderator', self.p1['id'], ('moderator',))
        self.assertEqual(self.control.user(moderator, self.p2['id'])['user']['disabled_until'], self.now + 3600)
        auditor = StaffPrincipal('auditor', self.p1['id'], ('auditor',))
        with self.assertRaises(Failure): self.control.user(auditor, self.p2['id'])
        with self.assertRaises(Failure): self.backend.authenticate(token)
        self.control.moderate(self.owner, self.p2['id'], 'account', 0, 'Appeal accepted')
        self.assertEqual(self.control.user(self.owner, self.p2['id'])['user']['disabled_until'], 0)
        result = self.backend.login(self.p2['email'], 'a-valid-long-passphrase')
        self.assertEqual(self.backend.authenticate(result['token'])['id'], self.p2['id'])
        with self.assertRaises(Failure): self.control.moderate(self.owner, self.p1['id'], 'account', self.now + 3600, 'Cannot ban owner')

    def test_append_only_audit_and_versioned_three_tier_catalog(self):
        with self.backend.connect() as db: before = catalog(db)
        after = copy.deepcopy(before)
        after['version'] += 1
        self.control.update_catalog(self.owner, after, 'Review closed test catalog')
        invalid = copy.deepcopy(after)
        invalid['version'] += 1
        invalid['tiers']['Family'] = invalid['tiers']['Premium']
        with self.assertRaises(Failure): self.control.update_catalog(self.owner, invalid, 'fourth tier forbidden')
        with self.backend.transaction() as db:
            with self.assertRaises(Exception): db.execute('DELETE FROM control_audit')
        events = self.control.audit_log(self.owner)['events']
        self.assertTrue(events)
        self.assertNotIn(self.control_token, json.dumps(events))
        self.assertNotIn(self.enrollment['totp_secret'], json.dumps(events))

    def test_provider_replay_binding_out_of_order_refund_and_cross_store(self):
        event = VerifiedPurchase('google_play', 'synthetic-reference', 'event-1', self.p2['id'], 'synthetic.plus', 'Plus', 'active', self.now + 1000, 1)
        provider = FixtureProvider()
        self.assertEqual(reconcile(self.backend, provider, event), reconcile(self.backend, provider, event))
        bound = VerifiedPurchase(**(event.__dict__ | {'event_id': 'steal', 'user_id': self.p1['id']}))
        with self.assertRaises(Failure): reconcile(self.backend, provider, bound)
        with self.backend.connect() as db:
            result = resolve(db, self.p2['id'], self.now)
            self.assertEqual(result['tier'], 'Plus')
            self.assertEqual(result['billing_managed_by'], 'google_play')
            self.assertTrue(result['duplicate_purchase_warning'])
        refund = VerifiedPurchase(**(event.__dict__ | {'event_id': 'refund', 'revision': 3, 'state': 'refunded'}))
        reconcile(self.backend, provider, refund)
        stale = VerifiedPurchase(**(event.__dict__ | {'event_id': 'late-active', 'revision': 2}))
        self.assertFalse(reconcile(self.backend, provider, stale)['applied'])
        with self.backend.connect() as db: self.assertEqual(resolve(db, self.p2['id'], self.now)['tier'], 'Free')
        altered = VerifiedPurchase(**(event.__dict__ | {'state': 'trial'}))
        with self.assertRaises(Failure): reconcile(self.backend, provider, altered)

    def test_ai_is_unavailable_for_grants_overrides_and_legacy_rows(self):
        with self.assertRaises(Failure) as blocked:
            self.control.give_access(self.owner, self.p2['id'], 'Premium', 'manual', None, 'Future AI cannot be enabled')
        self.assertEqual(blocked.exception.code, 'tier_unavailable')
        with self.assertRaises(Failure):
            self.control.override(self.owner, self.p2['id'], 'ai_assistant', True, None, 'Future AI cannot be enabled')
        with self.backend.transaction() as db:
            # Old deployments allowed Premium grants. Retain history, never
            # reinterpret those rows as proof of implemented AI functionality.
            db.execute('INSERT INTO entitlement_grants VALUES(?,?,?,?,?,?,0,?,?)',
                       ('legacy-premium', self.p2['id'], 'Premium', 'manual', self.now - 1, None, 'Legacy test', self.owner.id))
            db.execute('INSERT INTO entitlement_overrides VALUES(?,?,?,?,?,?)',
                       (self.p2['id'], 'ai_assistant', 1, None, 'Legacy test', self.owner.id))
            result = resolve(db, self.p2['id'], self.now)
        self.assertEqual(result['tier'], 'Free')
        self.assertFalse(result['features']['ai_assistant'])
        self.assertEqual(result['unavailable_tiers'], ['Premium'])
        self.assertEqual(result['purchase_actions'], [])
        self.assertTrue(all(result['features'][key] for key in ('statement_import', 'advanced_planning', 'family_sync')))
        self.assertFalse(result['payments_enabled'])

    def test_catalog_cannot_enable_sales_ai_or_remove_current_free_import(self):
        with self.backend.connect() as db: current = catalog(db)
        for mutation in ('sales', 'ai', 'premium', 'import', 'offers', 'limit'):
            updated = copy.deepcopy(current)
            updated['version'] += 1
            if mutation == 'sales': updated['sales_enabled'] = True
            if mutation == 'ai': updated['disabled_features'] = []
            if mutation == 'premium': updated['tiers']['Premium']['availability'] = 'available'
            if mutation == 'import': updated['tiers']['Free']['features'].remove('statement_import')
            if mutation == 'offers': updated['offers'] = [{'product_id': 'invented'}]
            if mutation == 'limit': updated['tiers']['Free']['limits']['shared_records'] = 1
            with self.assertRaises(Failure, msg=mutation):
                self.control.update_catalog(self.owner, updated, 'Forbidden activation fixture')
        with self.backend.transaction() as db:
            db.execute('INSERT INTO plan_catalog VALUES(?,?,?,?)', (1, json.dumps({'version': 1}), self.now, self.owner.id))
            self.assertEqual(catalog(db)['version'], current['version'])
            db.execute('INSERT INTO plan_catalog VALUES(?,?,?,?)', (99, json.dumps({'version': 99}), self.now, self.owner.id))
            upgraded = catalog(db)
        self.assertEqual(upgraded['schema_version'], 2)
        self.assertEqual(upgraded['version'], 100)
        self.assertEqual(upgraded['tiers']['Premium']['availability'], 'unavailable')
        upgraded['version'] += 1
        self.control.update_catalog(self.owner, upgraded, 'Publish compatible upgrade after legacy revisions')

    def test_family_cutoff_preserves_only_accepted_partnerships_and_never_rescans(self):
        from unittest.mock import patch
        from uuid import uuid4

        def operation(actor, wid, action, **fields):
            return self.backend.family(actor, {'id': str(uuid4()), 'workspace_id': wid, 'action': action, **fields})
        def space(actor, kind='family'):
            wid = str(uuid4())
            operation(actor, wid, 'workspace.create', kind=kind, name='Synthetic workspace')
            return wid
        def invite(wid, person, role='adult', profile=None):
            return operation(self.p1, wid, 'invite.create', role=role, email=person['email'], profile_id=profile)['invitation']
        def accept(person, token):
            return self.backend.accept(person, {'id': str(uuid4()), 'invitation': token})
        def status(person):
            with self.backend.connect() as db:
                return resolve(db, person['id'], self.now)['family_legacy']
        def paid_catalog(enabled, reason='Future billing transition fixture'):
            with self.backend.connect() as db:
                value = copy.deepcopy(catalog(db))
            value['version'] += 1
            value['sales_enabled'] = enabled
            features = value['tiers']['Free']['features']
            if enabled:
                features.remove('family_sync')
            else:
                features.append('family_sync')
            # This release blocks billing. Simulate a later reviewed catalog
            # validator so the real publication transaction/authority runs.
            with patch('backend.entitlements.validate_catalog'):
                self.control.update_catalog(self.owner, value, reason)

        third = self.user('future-family-third@example.test')
        active, pending, left, only_child, own = [space(self.p1) for _ in range(5)]
        personal = space(self.p1, 'personal')
        accept(self.p2, invite(active, self.p2))
        blocked = space(self.p1)
        blocked_partner = self.user('unavailable-family-adult@example.test')
        accept(blocked_partner, invite(blocked, blocked_partner))
        self.control.moderate(self.owner, blocked_partner['id'], 'account', self.now+60, 'Test temporary account hold')
        pending_code = invite(pending, third)
        accept(self.p2, invite(left, self.p2, 'parent'))
        operation(self.p2, left, 'workspace.leave', revision=1)
        child_profile = str(uuid4())
        operation(self.p1, only_child, 'child.save', profile_id=child_profile, name='Child', permissions=[], revision=0)
        accept(third, invite(only_child, third, 'child', child_profile))
        initial = status(self.p1)
        self.assertIsNone(initial['activated_at'])
        items = {w['workspace_id']: w for w in initial['workspaces']}
        self.assertTrue(items[active]['qualifies_now'])
        for wid in (pending, left, only_child, own, blocked):
            self.assertFalse(items[wid]['qualifies_now'])
        self.assertNotIn(personal, items)
        self.assertFalse({w['workspace_id'] for w in status(third)['workspaces']} & {active, pending, own})
        self.assertTrue(all(not w['grandfathered'] for w in initial['workspaces']))

        # Giving somebody Plus during the free preview does not start the clock.
        self.control.give_access(self.owner, self.p2['id'], 'Plus', 'promo', self.now + 100, 'Test access')
        self.assertIsNone(status(self.p2)['activated_at'])
        with self.assertRaises(Failure):
            paid_catalog(True, reason='')  # Audit rejects the publication; the cutoff rolls back with it.
        self.assertIsNone(status(self.p1)['activated_at'])
        paid_catalog(True)
        cutoff = self.now
        self.assertEqual(status(self.p1)['activated_at'], cutoff)
        for actor in (self.p1, self.p2):
            self.assertEqual(self.backend.roster(actor, active)['space']['id'], active)
        with self.assertRaises(Failure):
            self.backend.roster(third, active)
        with self.assertRaises(Failure):
            accept(third, pending_code)
        with self.assertRaises(Failure):
            space(self.p1)
        self.assertIn(personal, {s['id'] for s in self.backend.spaces(self.p1)})
        saved = self.backend.batch(self.p1, personal, [{'id': str(uuid4()), 'action': 'record.put',
            'record_id': str(uuid4()), 'revision': 0, 'kind': 'note', 'visibility': 'private',
            'audience': [], 'data': {'body': 'My note'}}])
        self.assertEqual(saved['results'][0]['status'], 'accepted')
        self.assertNotIn(active, {s['id'] for s in self.backend.spaces(third)})
        self.assertNotIn(only_child, {s['id'] for s in self.backend.spaces(third)})

        # The owner's paid entitlement covers accepted members without their own
        # subscription. A later loss of that plan affects only non-legacy families.
        self.control.give_access(self.owner, self.p1['id'], 'Plus', 'manual', self.now+50, 'Family sponsor')
        accept(third, pending_code)
        self.assertEqual(self.backend.roster(third, pending)['space']['id'], pending)
        after = space(self.p1)
        accept(third, invite(after, third, 'parent'))
        self.now += 101
        for wid in (after, pending):
            with self.assertRaises(Failure):
                self.backend.roster(third, wid)
        operation(self.p2, active, 'workspace.leave', revision=1)
        self.assertEqual(self.backend.roster(self.p1, active)['space']['id'], active)
        self.assertNotIn(active, {w['workspace_id'] for w in status(self.p2)['workspaces']})
        with self.assertRaises(Failure):
            self.backend.roster(self.p2, active)

        # Losing a plan must not trap members or prevent an owner from closing
        # an ineligible family. A stored family grant never bypasses a write hold.
        operation(third, after, 'workspace.leave', revision=1)
        operation(self.p1, own, 'workspace.dissolve', revision=1)
        with self.backend.transaction() as db:
            db.execute('INSERT INTO service_holds VALUES(?,?,?,?,?)',
                       (self.p1['id'], 'family_write', self.now+100, 'fixture', self.owner.id))
        with self.assertRaises(Failure):
            invite(active, third)
        with self.backend.transaction() as db:
            db.execute('DELETE FROM service_holds WHERE user_id=?', (self.p1['id'],))
        accept(third, invite(active, third, 'parent'))
        from backend.account_lifecycle import AccountLifecycle
        lifecycle = AccountLifecycle(self.backend)
        transfer = lifecycle.transfer(self.p1, active, third['id'], 'a-valid-long-passphrase')
        lifecycle.accept_transfer(third, transfer['transfer_id'], 'a-valid-long-passphrase')
        self.assertEqual(self.backend.roster(third, active)['space']['creator_id'], third['id'])

        paid_catalog(False)
        paid_catalog(True)
        final = status(self.p1)
        self.assertEqual(final['activated_at'], cutoff)
        items = {w['workspace_id']: w for w in final['workspaces']}
        self.assertTrue(items[active]['grandfathered'])
        self.assertFalse(items[after]['grandfathered'])
        self.assertFalse(items[pending]['grandfathered'])
        self.assertFalse(items[blocked]['grandfathered'])

    def test_provider_requires_configuration_and_server_product_mapping(self):
        with self.assertRaises(Failure) as unconfigured:
            reconcile(self.backend, ProviderAdapter(), {'verified': True, 'tier': 'Premium', 'user_id': self.p2['id']})
        self.assertEqual(unconfigured.exception.code, 'provider_unconfigured')
        event = VerifiedPurchase('google_play', 'synthetic-reference', 'unknown-product', self.p2['id'], 'unconfigured.product', 'Plus', 'active', self.now + 1000, 1)
        with self.assertRaises(Failure): reconcile(self.backend, FixtureProvider(), event)
        ai = VerifiedPurchase(**(event.__dict__ | {'tier': 'Premium'}))
        with self.assertRaises(Failure) as unavailable: reconcile(self.backend, FixtureProvider(), ai)
        self.assertEqual(unavailable.exception.code, 'tier_unavailable')
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) AS n FROM provider_events').fetchone()['n'], 0)

    def test_purchase_lifecycle_expiry_cancellation_restore_and_hold(self):
        event = VerifiedPurchase('google_play', 'synthetic-life', 'active-1', self.p2['id'], 'synthetic.plus', 'Plus', 'active', self.now + 100, 1)
        for revision, state, expected in ((1, 'active', 'Plus'), (2, 'cancelled', 'Plus'), (3, 'hold', 'Free'), (4, 'active', 'Plus'), (5, 'paused', 'Free'), (6, 'grace', 'Plus'), (7, 'revoked', 'Free')):
            value = VerifiedPurchase(**(event.__dict__ | {'event_id': f'lifecycle-{revision}', 'revision': revision, 'state': state}))
            reconcile(self.backend, FixtureProvider(), value)
            with self.backend.connect() as db:
                self.assertEqual(resolve(db, self.p2['id'], self.now)['tier'], expected, state)
                self.assertEqual(resolve(db, self.p2['id'], self.now + 100)['tier'], 'Free')
        self.control.give_access(self.owner, self.p2['id'], 'Plus', 'manual', self.now + 1000, 'Hold fixture')
        self.control.moderate(self.owner, self.p2['id'], 'premium', self.now + 500, 'Temporary access hold')
        with self.backend.connect() as db:
            held = resolve(db, self.p2['id'], self.now)
        self.assertEqual(held['tier'], 'Free')
        self.assertIsNone(held['source'])
        self.assertIsNone(held['valid_until'])


class ControlTests(ControlScenarios, unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.mail = {}
        self.backend = Backend(Path(folder.name) / 'control.db', deliver=lambda e, c: self.mail.update({e: c}))
        self.backend.cipher = Fernet(Fernet.generate_key())
        self.p1, self.p2 = self.user('owner@example.test'), self.user('user@example.test')
        self.setup_control()

    def user(self, email):
        result = self.backend.register(email, 'a-valid-long-passphrase')
        actor = self.backend.authenticate(result['token'])
        self.backend.verify(actor, self.mail[email])
        return self.backend.authenticate(result['token'])

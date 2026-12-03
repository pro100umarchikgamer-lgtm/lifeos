"""Standalone browser Telegram OIDC, separate from the code-paired Mini App session."""
import base64
import hashlib
import hmac
import json
import re
import secrets
from urllib.parse import urlencode
from urllib.request import Request, build_opener, ProxyHandler

import jwt

from .google_identity import NoRedirect
from .login_flow import LoginFlow
from .service import Failure, require, token_hash

ISSUER = 'https://oauth.telegram.org'
AUTHORIZE = ISSUER + '/auth'
TOKEN_URL = ISSUER + '/token'
JWKS = ISSUER + '/.well-known/jwks.json'
FLOW = 'telegram-web'
PREVIEW_FLOW = 'telegram-web-preview'
CALLBACK = '/account/api/telegram-login/callback'
OPAQUE = re.compile(r'[A-Za-z0-9_-]{43}')
BINDING = re.compile(r'(?:v[AP]\.[A-Za-z0-9_-]{40}|[A-Za-z0-9_-]{43})')


class TelegramKeySet(jwt.PyJWKClient):
    def __init__(self, transport):
        super().__init__(JWKS, timeout=8, lifespan=3600, cache_jwk_set=True)
        self.transport = transport

    def fetch_data(self):
        with self.transport.open(Request(JWKS), timeout=self.timeout) as response:
            raw = response.read(65537)
        require(len(raw) <= 65536, 'telegram_login_unavailable', 503)
        keys = json.loads(raw)
        require(isinstance(keys, dict), 'telegram_login_unavailable', 503)
        self.jwk_set_cache.put(keys)
        return keys


class TelegramVerifier:
    def __init__(self):
        self.transport = build_opener(ProxyHandler({}), NoRedirect())
        self.keys = TelegramKeySet(self.transport)

    def exchange(self, code, verifier, client_id, secret, redirect):
        require(isinstance(code, str) and 0 < len(code) <= 4096, 'telegram_login_invalid', 401)
        basic = base64.b64encode(f'{client_id}:{secret}'.encode()).decode('ascii')
        request = Request(TOKEN_URL, data=urlencode({
            'grant_type':'authorization_code', 'code':code, 'redirect_uri':redirect,
            'client_id':client_id, 'code_verifier':verifier,
        }).encode(), headers={'Authorization':'Basic '+basic,
                              'Content-Type':'application/x-www-form-urlencoded'})
        try:
            with self.transport.open(request, timeout=8) as response:
                raw = response.read(65537)
            require(len(raw) <= 65536, 'telegram_login_unavailable', 503)
            token = json.loads(raw).get('id_token')
            require(isinstance(token, str), 'telegram_login_invalid', 401)
            return token
        except Failure:
            raise
        except Exception:
            raise Failure('telegram_login_unavailable', 503) from None

    def verify(self, token, audience):
        require(isinstance(token, str) and 100 < len(token) <= 16384, 'telegram_login_invalid', 401)
        try:
            header = jwt.get_unverified_header(token)
            require(header.get('alg') == 'RS256' and isinstance(header.get('kid'), str)
                    and 0 < len(header['kid']) <= 128 and not header.get('crit'), 'telegram_login_invalid', 401)
            key = self.keys.get_signing_key_from_jwt(token)
            return jwt.decode(token, key.key, algorithms=['RS256'], audience=audience, issuer=ISSUER,
                                   options={'require':['iss','aud','sub','exp','iat','nonce']})
        except Failure:
            raise
        except Exception:
            raise Failure('telegram_login_invalid', 401) from None


class TelegramLogin:
    def __init__(self, backend, settings, verifier=None):
        self.backend, self.settings, self.verifier = backend, settings, verifier
        self.flow = LoginFlow(backend)
        self.preview_user_id = settings.telegram_login_preview_user_id

    @property
    def enabled(self):
        return bool(self.settings.telegram_login_client_id and self.settings.telegram_login_client_secret)

    @property
    def public_enabled(self):
        return self.enabled and not self.preview_user_id

    @property
    def result_provider(self):
        return 'telegram-preview' if self.preview_user_id else 'telegram'

    def link_available(self, actor):
        return self.enabled and (not self.preview_user_id or (
            actor['id'] == self.preview_user_id and actor['verified']))

    @property
    def redirect(self):
        return self.settings.site_origin + CALLBACK

    def _web_active(self, db, actor, now):
        self.backend._account_available(db, actor['id'])
        row = db.execute(
            'SELECT 1 FROM web_sessions w JOIN devices d ON d.id=w.device_id AND d.user_id=w.user_id '
            'JOIN users u ON u.id=w.user_id WHERE w.hash=? AND w.user_id=? AND d.revoked_at=0 '
            'AND u.verified=1 AND w.expires_at>?',
            (actor['_auth_hash'], actor['id'], now)).fetchone()
        require(row is not None, 'unauthorized', 401)

    @staticmethod
    def _password_available(db, uid):
        row=db.execute('SELECT has_password FROM account_credentials WHERE user_id=?', (uid,)).fetchone()
        return row is None or bool(row['has_password'])

    def status(self, actor):
        require(self.link_available(actor), 'not_found', 404)
        with self.backend.connect() as db:
            self._web_active(db, actor, int(self.backend.clock()))
            linked = db.execute('SELECT 1 FROM telegram_login_identities WHERE user_id=?', (actor['id'],)).fetchone()
            return {'linked':bool(linked), 'has_password':self._password_available(db, actor['id'])}

    def _reauth_in(self, db, actor, password, code):
        from .customer_mfa import accept
        self._web_active(db, actor, int(self.backend.clock()))
        # A standalone password and verified account remain usable independently
        # of Telegram. Never turn this opt-in into the last recovery mechanism.
        require(self._password_available(db, actor['id']), 'telegram_login_password_required', 409)
        self.backend.reauthenticate(db, actor, password)
        return accept(self.backend, db, actor['id'], code)

    def start(self, binding, agent, actor=None, body=None):
        require(self.link_available(actor) if actor is not None else self.public_enabled, 'not_found', 404)
        require(isinstance(binding, str) and BINDING.fullmatch(binding), 'telegram_login_invalid',401)
        if actor:
            require(body.get('allow_signin') is True, 'telegram_login_consent_required', 400)
            self.backend.reserve_reauth(actor)
        state, nonce, pkce = (secrets.token_urlsafe(32) for _ in range(3))
        payload = {'nonce_hash': token_hash(nonce), 'pkce':pkce}
        valid = True
        with self.backend.transaction() as db:
            now = int(self.backend.clock())
            if actor:
                valid = self._reauth_in(db, actor, body.get('password'), body.get('code'))
                if valid:
                    who, factor = self.flow._principal(db, actor['id'], False)
                    payload.update(auth_hash=actor['_auth_hash'], version=self.flow._version(who,factor,False))
            if valid:
                client = PREVIEW_FLOW if self.preview_user_id else FLOW
                db.execute('DELETE FROM oauth_challenges WHERE client=? AND expires_at<=?', (client,now))
                db.execute('INSERT INTO oauth_challenges VALUES(?,?,?,?,?,?,?,0)',
                           (token_hash(state), client, token_hash(agent), token_hash(binding),
                            self.backend.cipher.encrypt(json.dumps(payload).encode()), actor['id'] if actor else None, now+300))
        require(valid,'invalid_credentials',401)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(pkce.encode()).digest()).decode().rstrip('=')
        return {'authorization_url': AUTHORIZE+'?'+urlencode({
            'client_id':self.settings.telegram_login_client_id,'redirect_uri':self.redirect,'response_type':'code',
            'scope':'openid','state':state,'nonce':nonce,'code_challenge':challenge,'code_challenge_method':'S256',
        }), 'expires_in':300}

    def finish(self, state, code, agent, binding, cancelled=False):
        uid, payload = self._consume(state, agent, binding)
        if not self.preview_user_id:
            return self._finish(uid, payload, code, agent, cancelled)
        try:
            value = self._finish(uid, payload, code, agent, cancelled)
        except Failure as error:
            value = {'error':error.code}
        return {**value, '_preview_auth_hash':payload['auth_hash']}

    def _consume(self, state, agent, binding):
        require(self.enabled, 'not_found', 404)
        require(isinstance(state,str) and OPAQUE.fullmatch(state) and BINDING.fullmatch(binding), 'telegram_login_invalid',401)
        client = PREVIEW_FLOW if self.preview_user_id else FLOW
        with self.backend.transaction() as db:
            now=int(self.backend.clock())
            row=db.execute('SELECT * FROM oauth_challenges WHERE hash=? AND client=?',(token_hash(state),client)).fetchone()
            require(row and not row['used_at'] and row['expires_at']>now
                    and hmac.compare_digest(row['agent_hash'],token_hash(agent))
                    and hmac.compare_digest(row['binding_hash'],token_hash(binding)), 'telegram_login_invalid',401)
            payload=json.loads(self.backend.cipher.decrypt(bytes(row['payload'])))
            if self.preview_user_id:
                require(row['user_id'] == self.preview_user_id, 'not_found', 404)
                self._web_active(db, {'id':row['user_id'],'_auth_hash':payload['auth_hash']}, now)
            db.execute('UPDATE oauth_challenges SET used_at=?,payload=? WHERE hash=?',(max(1,now),b'',row['hash']))
            return row['user_id'], payload

    def _finish(self, uid, payload, code, agent, cancelled):
        require(not cancelled, 'telegram_login_cancelled', 400)
        client=self.settings.telegram_login_client_id
        if self.verifier is None:
            self.verifier=TelegramVerifier()
        token=self.verifier.exchange(code,payload['pkce'],client,self.settings.telegram_login_client_secret,self.redirect)
        claims=self.verifier.verify(token,client)
        subject=claims.get('sub')
        require(claims.get('iss')==ISSUER and claims.get('aud')==client
                and claims.get('azp',client)==client and isinstance(subject,str) and 1<=len(subject)<=255
                and subject.isascii() and subject.isprintable()
                and isinstance(claims.get('nonce'),str) and hmac.compare_digest(token_hash(claims['nonce']),payload['nonce_hash'])
                and type(claims.get('exp')) is int and type(claims.get('iat')) is int,'telegram_login_invalid',401)
        with self.backend.transaction() as db:
            now=int(self.backend.clock())
            require(claims['exp']>now and now-600<=claims['iat']<=now+30,'telegram_login_invalid',401)
            identity=db.execute('SELECT user_id FROM telegram_login_identities WHERE client_id=? AND subject=?',
                                (client,subject)).fetchone()
            if uid:
                self._web_active(db, {'id':uid,'_auth_hash':payload['auth_hash']}, now)
                who,factor=self.flow._principal(db,uid,False)
                require(hmac.compare_digest(self.flow._version(who,factor,False),payload['version']),
                        'invalid_credentials',401)
                require(self._password_available(db,uid),'telegram_login_password_required',409)
                current=db.execute('SELECT client_id,subject FROM telegram_login_identities WHERE user_id=?',(uid,)).fetchone()
                require((not identity or identity['user_id']==uid)
                        and (not current or (current['client_id'],current['subject'])==(client,subject)),
                        'telegram_login_already_linked',409)
                if not current:
                    # Older application builds already delete this credential
                    # row during account erasure. That also removes the link.
                    db.execute('INSERT INTO account_credentials VALUES(?,1) ON CONFLICT(user_id) DO NOTHING',(uid,))
                    db.execute('INSERT INTO telegram_login_identities VALUES(?,?,?)',(client,subject,uid))
                return {'linked':True}
            require(identity is not None,'telegram_login_unlinked',401)
            uid=identity['user_id']
            user,factor=self.flow._principal(db,uid,False)
            require(user and user['verified'],'telegram_login_unlinked',401)
            return self.flow.customer_in(db,uid,agent,scope='telegram',context=self._mfa_context())

    def authorize_preview_result(self, db, payload, auth_hash, now):
        expected = payload.pop('_preview_auth_hash', '')
        require(hmac.compare_digest(expected, auth_hash), 'not_found', 404)
        self._web_active(db, {'id':self.preview_user_id, '_auth_hash':auth_hash}, now)

    def _mfa_context(self):
        require(self.public_enabled, 'not_found', 404)
        return token_hash(self.settings.telegram_login_client_id + '\0' + self.settings.telegram_login_client_secret)

    def finish_mfa(self, challenge, code, agent):
        def connected(db, uid):
            return db.execute('SELECT 1 FROM telegram_login_identities WHERE client_id=? AND user_id=?',
                              (self.settings.telegram_login_client_id, uid)).fetchone() is not None

        return self.flow.finish(challenge, code, agent, scope='telegram',
                                context=self._mfa_context(), authorize=connected)

    def unlink(self, actor, body):
        require(self.link_available(actor), 'not_found', 404)
        self.backend.reserve_reauth(actor)
        with self.backend.transaction() as db:
            valid=self._reauth_in(db,actor,body.get('password'),body.get('code'))
            if valid:
                db.execute('DELETE FROM telegram_login_identities WHERE user_id=?',(actor['id'],))
                self.backend.revoke_all_in(db,actor['id'])
        require(valid,'invalid_credentials',401)
        return {'unlinked':True, 'signed_out':True}

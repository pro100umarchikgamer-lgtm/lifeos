"""OIDC and existing-session tests. No Telegram calls or real identity data."""
from dataclasses import replace
from pathlib import Path
import tempfile
from time import time
from types import SimpleNamespace
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

from backend.config import Settings
from backend.control import totp
from backend.customer_mfa import CustomerMFA
from backend.login_flow import LoginFlow
from backend.service import Backend, Failure, token_hash
from backend.telegram_login import ISSUER, TelegramVerifier
from backend.web import Web

PASSWORD='Telegram-login-fixture-829'
AGENT='telegram-oidc-fixture'


class Provider:
    def __init__(self):
        self.claims={}
        self.exchanges=[]
    def exchange(self,code,verifier,client,secret,redirect):
        self.exchanges.append((code,verifier,client,redirect))
        return 'synthetic-id-token'
    def verify(self,token,client):
        return dict(self.claims)


class TelegramLoginTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.now=1_800_000_000
        self.mail={}
        self.backend=Backend(Path(self.folder.name)/'oidc.db',deliver=lambda e,c:self.mail.__setitem__(e,c),clock=lambda:self.now)
        self.backend.cipher=Fernet(Fernet.generate_key())
        self.settings=Settings.load({
            'DATABASE_URL':'postgresql://unused/test','EMAIL_QUEUE_KEY':Fernet.generate_key().decode(),
            'RATE_LIMIT_KEY':'x'*48,'SMTP_HOST':'localhost','SMTP_TLS':'none','EMAIL_FROM':'fixture@example.test',
            'TELEGRAM_LOGIN_CLIENT_ID':'1234567890','TELEGRAM_LOGIN_CLIENT_SECRET':'synthetic-oidc-secret-only',
        })
        self.web=Web(self.backend,self.settings)
        self.idp=Provider()
        self.web.telegram_login.verifier=self.idp
        self.owner,self.other=[self.user(email) for email in ('one@example.test','two@example.test')]

    def user(self,email):
        session=self.backend.register(email,PASSWORD)
        actor=self.backend.authenticate(session['token'])
        self.backend.verify(actor,self.mail[email])
        actor=self.backend.authenticate(session['token'])
        payload,headers=self.web.customer_session(session,AGENT,[])
        cookie=next(value.split(';')[0] for key,value in headers if key=='Set-Cookie')
        return {'id':actor['id'],'verified':actor['verified'],'cookie':cookie,'csrf':payload['csrf'],'_auth_hash':token_hash(cookie.split('=',1)[1])}

    def request(self,action,method='POST',body=None,cookie='',csrf='',query='',agent=AGENT):
        return self.web.request({
            'HTTP_HOST':'getuladim.space','PATH_INFO':'/account/api/'+action,'REQUEST_METHOD':method,
            'HTTP_USER_AGENT':agent,'QUERY_STRING':query,'HTTP_ORIGIN':self.settings.site_origin,
            'HTTP_COOKIE':cookie,'HTTP_X_CSRF_TOKEN':csrf,
        },body or {})

    @staticmethod
    def cookie(headers,prefix):
        return next(value.split(';')[0] for name,value in headers if name=='Set-Cookie' and value.startswith(prefix+'='))

    def start(self,subject,user=None,code=None,**claims):
        args={'cookie':user['cookie'],'csrf':user['csrf']} if user else {}
        data={'allow_signin':True,'password':PASSWORD,'code':code} if user else {}
        action='telegram-login/link' if user else 'telegram-login/start'
        value,headers=self.request(action,body=data,**args)
        url=urlsplit(value['authorization_url'])
        query={key:row[0] for key,row in parse_qs(url.query).items()}
        self.assertEqual((url.scheme,url.netloc,url.path),('https','oauth.telegram.org','/auth'))
        self.assertEqual(query['scope'],'openid')
        self.assertEqual(query['code_challenge_method'],'S256')
        self.assertNotEqual(query['nonce'],query['state'])
        self.assertNotIn(self.settings.telegram_login_client_secret,value['authorization_url'])
        binding=self.cookie(headers,'__Host-uladim_tg_binding')
        self.idp.claims={'iss':ISSUER,'aud':self.settings.telegram_login_client_id,'sub':subject,
                        'nonce':query['nonce'],'iat':self.now,'exp':self.now+120, **claims}
        return query['state'],binding

    def callback(self,state,binding,agent=AGENT):
        value,headers=self.request('telegram-login/callback','GET',cookie=binding,agent=agent,
            query=urlencode({'state':state,'code':'synthetic-provider-code'}))
        self.assertEqual(value,b'')
        self.assertIn(('Location','/app?telegramLogin=return'),headers)
        return self.cookie(headers,'__Host-uladim_tg_result')

    def complete(self,binding,result,agent=AGENT):
        return self.request('telegram-login/complete',cookie=binding+'; '+result,agent=agent)

    def finish(self,subject,user=None,code=None,**claims):
        state,binding=self.start(subject,user,code,**claims)
        return self.complete(binding,self.callback(state,binding))

    def test_separate_consent_no_identity_merging_and_replay(self):
        self.assertEqual(self.finish('provider-stable-sub',email='one@example.test')[0]['error'],'telegram_login_unlinked')
        body={'password':PASSWORD,'allow_signin':False}
        for csrf,expected in (('', 'csrf_invalid'),(self.owner['csrf'],'telegram_login_consent_required')):
            with self.assertRaises(Failure) as failed:
                self.request('telegram-login/link',body=body,cookie=self.owner['cookie'],csrf=csrf)
            self.assertEqual(failed.exception.code,expected)
        state,binding=self.start('provider-stable-sub',self.owner,email='two@example.test')
        before=len(self.idp.exchanges)
        wrong=self.callback(state,'__Host-uladim_tg_binding='+'a'*43)
        self.assertEqual(len(self.idp.exchanges),before)
        with self.assertRaises(Failure):
            self.complete(binding,wrong)
        result=self.callback(state,binding)
        self.assertEqual(self.complete(binding,result)[0],{'linked':True})
        with self.assertRaises(Failure):
            self.complete(binding,result)
        self.assertEqual(self.complete(binding,self.callback(state,binding))[0]['error'],'telegram_login_invalid')
        self.assertEqual(self.finish('provider-stable-sub',self.other)[0]['error'],'telegram_login_already_linked')
        self.assertEqual(self.finish('other-sub',self.owner)[0]['error'],'telegram_login_already_linked')
        reply,headers=self.finish('provider-stable-sub',preferred_username='renamed',phone_number='+000synthetic')
        self.assertTrue(reply['authenticated'])
        cookie=self.cookie(headers,self.owner['cookie'].split('=',1)[0])
        self.assertEqual(self.request('session','GET',cookie=cookie)[0]['user_id'],self.owner['id'])
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM telegram_pilot_links').fetchone()[0],0)

    def test_nonce_expiry_and_revoked_original_browser(self):
        self.assertEqual(self.finish('stable',self.owner,nonce='wrong')[0]['error'],'telegram_login_invalid')
        self.assertEqual(self.finish('stable',self.owner,exp=self.now-1)[0]['error'],'telegram_login_invalid')
        state,binding=self.start('stable',self.owner)
        self.request('logout',cookie=self.owner['cookie'],csrf=self.owner['csrf'])
        self.assertEqual(self.complete(binding,self.callback(state,binding))[0]['error'],'unauthorized')
        self.assertEqual(self.finish('stable')[0]['error'],'telegram_login_unlinked')

    def test_mfa_device_revocation_and_last_recovery_guard(self):
        mfa=CustomerMFA(self.backend)
        enroll=mfa.begin(self.owner,PASSWORD)
        seed=enroll['totp_secret']
        mfa.enable(self.owner,PASSWORD,enroll['enrollment'],totp(seed,self.now//30))
        # MFA enrollment revokes other sessions. Sign in by the ordinary flow.
        self.now+=30
        flow=LoginFlow(self.backend)
        begin=flow.begin('one@example.test',PASSWORD,AGENT)
        session=flow.finish(begin['challenge'],totp(seed,self.now//30),AGENT)
        payload,headers=self.web.customer_session(session,AGENT,[])
        self.owner.update(cookie=next(v.split(';')[0] for k,v in headers if k=='Set-Cookie'),csrf=payload['csrf'])
        self.now+=30
        self.assertEqual(self.finish('stable',self.owner,totp(seed,self.now//30))[0],{'linked':True})
        self.now+=30
        login,headers=self.finish('stable')
        self.assertTrue(login['mfa_required'])
        self.assertFalse(any('SameSite=Strict' in value for key,value in headers if key=='Set-Cookie'))
        code = totp(seed,self.now//30)
        with self.assertRaises(Failure) as wrong_scope:
            self.request('login/mfa',body={'challenge':login['challenge'],'code':code})
        self.assertEqual(wrong_scope.exception.code,'invalid_credentials')
        off = replace(self.settings,telegram_login_client_secret='')
        disabled = Web(self.backend,off)
        with self.assertRaises(Failure) as no_provider:
            disabled.request({
                'HTTP_HOST':'getuladim.space','PATH_INFO':'/account/api/telegram-login/mfa',
                'REQUEST_METHOD':'POST','HTTP_ORIGIN':self.settings.site_origin,
                'HTTP_USER_AGENT':AGENT,
            },{'challenge':login['challenge'],'code':code})
        self.assertEqual(no_provider.exception.code,'not_found')
        rotated = Web(self.backend,replace(self.settings,telegram_login_client_secret='another-synthetic-secret'))
        with self.assertRaises(Failure) as obsolete_challenge:
            rotated.telegram_login.finish_mfa(login['challenge'],code,AGENT)
        self.assertEqual(obsolete_challenge.exception.code,'invalid_credentials')
        signed_in,_ = self.request('telegram-login/mfa',body={'challenge':login['challenge'],'code':code})
        self.assertTrue(signed_in['authenticated'])
        with self.assertRaises(Failure):
            self.request('telegram-login/mfa',body={'challenge':login['challenge'],'code':code})
        self.now+=30
        login,_ = self.finish('stable')
        self.assertTrue(login['mfa_required'])
        with self.backend.transaction() as db:
            db.execute('UPDATE account_credentials SET has_password=0 WHERE user_id=?',(self.owner['id'],))
        with self.assertRaises(Failure) as failed:
            self.request('telegram-login/unlink',body={'password':PASSWORD,'code':totp(seed,self.now//30)},
                         cookie=self.owner['cookie'],csrf=self.owner['csrf'])
        self.assertEqual(failed.exception.code,'telegram_login_password_required')
        with self.backend.transaction() as db:
            db.execute('UPDATE account_credentials SET has_password=1 WHERE user_id=?',(self.owner['id'],))
        result,_=self.request('telegram-login/unlink',body={'password':PASSWORD,'code':totp(seed,self.now//30)},
                              cookie=self.owner['cookie'],csrf=self.owner['csrf'])
        self.assertEqual(result,{'unlinked':True,'signed_out':True})
        with self.assertRaises(Failure):
            self.request('telegram-login/mfa',body={'challenge':login['challenge'],'code':totp(seed,self.now//30)})
        self.assertEqual(self.finish('stable')[0]['error'],'telegram_login_unlinked')

    def test_google_only_account_can_establish_password_via_email_recovery(self):
        with self.backend.transaction() as db:
            db.execute('INSERT INTO account_credentials VALUES(?,0)',(self.owner['id'],))
        credentials = {'cookie':self.owner['cookie'],'csrf':self.owner['csrf']}
        body = {'password':PASSWORD,'allow_signin':True}
        with self.assertRaises(Failure) as missing_password:
            self.request('telegram-login/link',body=body,**credentials)
        self.assertEqual(missing_password.exception.code,'telegram_login_password_required')
        email = 'one@example.test'
        self.assertTrue(self.request('recovery',body={'email':email})[0]['recovery_requested'])
        self.assertTrue(self.request('reset',body={'email':email,'code':self.mail[email],'password':PASSWORD})[0]['password_reset'])
        with self.assertRaises(Failure):
            self.request('telegram-login/link',body=body,**credentials)
        payload,headers = self.request('login',body={'email':email,'password':PASSWORD})
        cookie = self.cookie(headers,self.owner['cookie'].split('=',1)[0])
        self.owner.update(cookie=cookie,csrf=payload['csrf'])
        self.assertEqual(self.finish('recovered',self.owner)[0],{'linked':True})

    def test_legacy_password_metadata_cleanup_cascades_provider_identity(self):
        self.assertEqual(self.finish('stable',self.owner)[0],{'linked':True})
        with self.backend.transaction() as db:
            db.execute('DELETE FROM account_credentials WHERE user_id=?', (self.owner['id'],))
            self.assertIsNone(db.execute('SELECT 1 FROM telegram_login_identities WHERE user_id=?',
                                         (self.owner['id'],)).fetchone())
        self.assertEqual(self.finish('stable')[0]['error'],'telegram_login_unlinked')

    def test_pkce_and_jwt_signature_policy(self):
        self.finish('stable',self.owner)
        _,verifier,client,redirect=self.idp.exchanges[-1]
        self.assertEqual(len(verifier),43)
        self.assertEqual(redirect,'https://getuladim.space/account/api/telegram-login/callback')
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        fake_keyring=SimpleNamespace(get_signing_key_from_jwt=lambda _:SimpleNamespace(key=key.public_key()))
        verifier_impl=TelegramVerifier()
        verifier_impl.keys=fake_keyring
        now=int(time())
        claims={'iss':ISSUER,'aud':client,'sub':'subject-1','nonce':'synthetic-nonce','iat':now,'exp':now+90}
        signed=lambda data:jwt.encode(data,key,algorithm='RS256',headers={'kid':'synthetic'})
        self.assertEqual(verifier_impl.verify(signed(claims),client)['sub'],'subject-1')
        for bad in ({**claims,'iss':'https://example.test'},{**claims,'aud':'other'},{**claims,'exp':now-1}):
            with self.assertRaises(Failure):
                verifier_impl.verify(signed(bad),client)

    def test_default_disabled_and_no_bot_configuration_requirement(self):
        disabled=Web(self.backend,replace(self.settings,telegram_login_client_id='',telegram_login_client_secret=''))
        self.assertFalse(disabled.telegram_login.enabled)
        self.assertFalse(self.settings.telegram_pilot_enabled)
        with self.assertRaises(Failure):
            disabled.telegram_login.start('b'*43,AGENT)


if __name__=='__main__':
    unittest.main()

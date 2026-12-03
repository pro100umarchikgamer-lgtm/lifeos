"""Bounded WSGI API behind a trusted HTTPS proxy, with private operational metrics."""
import hashlib
import hmac
import ipaddress
import json
import logging
import time
import uuid
from http import HTTPStatus

from .http_server import dispatch, MAX_BODY
from .service import Failure

log=logging.getLogger('lifeos.api')

def decode_json(raw):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise Failure('duplicate_field')
            result[key]=value
        return result
    value=json.loads(raw,object_pairs_hook=unique)
    if not isinstance(value,dict):raise Failure('invalid_input')
    return value

class Application:
    def __init__(self, backend, settings):
        self.backend,self.settings=backend,settings
        from .web import Web
        from .native_download import NativeDownload
        self.native_download=NativeDownload(getattr(settings, 'native_download_dir', ''))
        self.web=Web(backend,settings,native_download=self.native_download)
        self.google=self.web.google
        self.started=time.time()
        self.networks=[ipaddress.ip_network(v.strip()) for v in settings.trusted_proxy_cidrs.split(',')]
    def trusted(self,environ):
        try:return any(ipaddress.ip_address(environ.get('REMOTE_ADDR','')) in n for n in self.networks)
        except ValueError:return False
    def client(self,environ):
        address=environ.get('REMOTE_ADDR','unknown')
        if self.trusted(environ):
            candidate=environ.get('HTTP_X_FORWARDED_FOR','')
            try:address=str(ipaddress.ip_address(candidate))
            except ValueError:pass
        return address
    def check_registration(self, body):
        # Only new account creation is gated. Existing sessions, account recovery,
        # family permissions and durable sync continue when the allowlist changes.
        if self.settings.registration_mode == 'open': return
        from .early_access import EarlyAccess
        if EarlyAccess(self.backend).invited(body.get('email'), body.get('invitation')): return
        from .owner_enrollment import OwnerEnrollment
        if OwnerEnrollment(self.backend).invited(body.get('email'), body.get('invitation')): return
        email = body.get('email')
        if not isinstance(email, str) or email.casefold() not in self.settings.registration_allowlist:
            raise Failure('registration_closed',403)
    def limit(self,environ,path):
        now=int(self.backend.clock())
        from .web import PUBLIC_ASSET_PATHS
        if (environ.get('REQUEST_METHOD') in ('GET', 'HEAD') and path in PUBLIC_ASSET_PATHS
                and self.web.handles(environ) and not self.web.is_control(environ)):
            # One cold Mini App/Web load fetches around forty bundled files.
            # People sharing a network retain their usual API and sign-in budgets.
            category, maximum = 'assets', 1200
        elif path.startswith(('/v1/auth/', '/control/api/login', '/account/api/login', '/account/api/signup',
                              '/account/api/resend-signup', '/account/api/confirm-signup', '/account/api/recovery',
                              '/account/api/reset', '/early-access/api/', '/account/api/google',
                              '/account/api/telegram-login', '/account/api/telegram-mini/', '/v1/account/google')):
            category, maximum = 'auth', 30
        elif path == '/account/api/export':
            category, maximum = 'record_export', 10
        else:
            category, maximum = 'api', 240
        key=hmac.new(self.settings.rate_limit_key.encode(),(category+'|'+self.client(environ)).encode(),hashlib.sha256).hexdigest()
        # A single autocommit UPSERT avoids repeatable-read serialization failures
        # when two phones behind the same NAT hit the limit counter together.
        db=self.backend.connect()
        try:
            row=db.execute('INSERT INTO http_limits VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET count=CASE WHEN http_limits.until_at<=? THEN 1 ELSE http_limits.count+1 END,until_at=CASE WHEN http_limits.until_at<=? THEN excluded.until_at ELSE http_limits.until_at END RETURNING count',(key,now+60,now,now)).fetchone()
        finally:db.close()
        if row['count']>maximum:raise Failure('rate_limited',429)
    def __call__(self,environ,start_response):
        from .request_locale import request_locale
        with request_locale(environ.get('HTTP_ACCEPT_LANGUAGE','')):
            return self._request(environ,start_response)
    def _request(self,environ,start_response):
        status=200
        headers={'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store',
            'X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'none'; frame-ancestors 'none'",'X-Request-ID':str(uuid.uuid4())}
        cookies=[]
        path=environ.get('PATH_INFO','')
        method=environ.get('REQUEST_METHOD','')
        head = method == 'HEAD'
        if head:
            # HEAD has GET authority and headers, never POST mutation semantics.
            environ = dict(environ, REQUEST_METHOD='GET')
            method = 'GET'
        try:
            control_redeem = self.web.is_control(environ) and path == '/admit' and method == 'POST'
            if self.web.is_control(environ) and not control_redeem:
                environ['uladim.admitted'] = self.web.admitted(environ)
            if head and path in ('/account/api/google/callback','/account/api/telegram-login/callback'):raise Failure('method_not_allowed',405)
            if method not in ('GET','POST'):raise Failure('method_not_allowed',405)
            if path=='/health/live' and method=='GET':value={'status':'ok'}
            elif path=='/health/ready' and method=='GET':
                with self.backend.connect() as db:
                    if not db.execute('SELECT version FROM schema_migrations LIMIT 1').fetchone():
                        raise Failure('schema_not_ready',503)
                value={'status':'ready'}
            elif path=='/metrics' and method=='GET':
                headers['Content-Type']='text/plain; version=0.0.4'
                value=self.metrics()
            else:
                if self.settings.require_https and not (self.trusted(environ) and environ.get('HTTP_X_FORWARDED_PROTO')=='https'):
                    raise Failure('https_required',426)
                is_web=self.web.handles(environ)
                if not is_web and not path.startswith('/v1/'):raise Failure('not_found',404)
                self.limit(environ,path)
                if path.startswith('/download/android/'):
                    from urllib.parse import urlsplit
                    if environ.get('HTTP_HOST', '') != urlsplit(self.settings.site_origin).netloc:
                        raise Failure('not_found', 404)
                    download_env = dict(environ, REQUEST_METHOD='HEAD') if head else environ
                    if path.startswith('/download/android/sha256/'):
                        status, download_headers, body = self.web.android().download_response(download_env)
                    else:
                        # Keep the retained source-based reader and its
                        # configured immutable cache unchanged.
                        status, download_headers, body = self.native_download.response(download_env)
                    headers.update(download_headers)
                    start_response(str(status)+' '+HTTPStatus(status).phrase,list(headers.items()))
                    return body
                body={}
                if control_redeem:
                    from urllib.parse import parse_qs
                    require_type = environ.get('CONTENT_TYPE', '').split(';')[0].strip().lower() == 'application/x-www-form-urlencoded'
                    length = int(environ.get('CONTENT_LENGTH', '0'))
                    if not require_type or not 0 < length <= 512: raise Failure('not_found', 404)
                    try:
                        values = parse_qs(environ['wsgi.input'].read(length).decode('ascii'), strict_parsing=True, max_num_fields=1)
                    except (ValueError, UnicodeError): raise Failure('not_found', 404)
                    if set(values) != {'ticket'} or len(values['ticket']) != 1: raise Failure('not_found', 404)
                    value, web_headers = self.web.redeem_admission(environ, values['ticket'][0])
                    cookies = [(key, value) for key, value in web_headers if key.lower() == 'set-cookie']
                    headers.update({key: value for key, value in web_headers if key.lower() != 'set-cookie'})
                    status = int(headers.pop('X-ULADIM-Status', '200'))
                elif method=='POST' and path == '/control/api/android-releases/upload':
                    # The exact binary route authenticates before its first
                    # stream read; ordinary POSTs retain the small JSON limit.
                    pass
                elif method=='POST':
                    if environ.get('CONTENT_TYPE','').split(';')[0].strip().lower()!='application/json':raise Failure('content_type',415)
                    length=int(environ.get('CONTENT_LENGTH','0'))
                    if not 0<length<=MAX_BODY:raise Failure('body_limit',413)
                    raw=environ['wsgi.input'].read(length)
                    if len(raw)!=length:raise Failure('invalid_input')
                    body=decode_json(raw)
                if control_redeem:
                    pass
                elif is_web:
                    environ['uladim.client'] = self.client(environ)
                    if method == 'POST' and path == '/control/api/android-releases/upload':
                        value,web_headers=self.web.upload_android(environ)
                    else:
                        value,web_headers=self.web.request(environ,body)
                    cookies=[(key,value) for key,value in web_headers if key.lower()=='set-cookie']
                    headers.update({key:value for key,value in web_headers if key.lower()!='set-cookie'})
                    status=int(headers.pop('X-ULADIM-Status', '200'))
                else:
                    if method=='POST' and path in ('/v1/auth/register','/v1/auth/signup'):self.check_registration(body)
                    target=path+('?' +environ['QUERY_STRING'] if environ.get('QUERY_STRING') else '')
                    if path.startswith('/v1/auth/google/') or path.startswith('/v1/account/google'):
                        value=self.google_request(environ, body)
                    elif path in ('/v1/auth/login/start', '/v1/auth/login/finish') and method=='POST':
                        from .login_flow import LoginFlow
                        flow=LoginFlow(self.backend)
                        agent=environ.get('HTTP_USER_AGENT','')[:500]
                        value=flow.begin(body.get('email'),body.get('password'),agent) if path.endswith('/start') else flow.finish(body.get('challenge'),body.get('code'),agent)
                    else:
                        value=dispatch(self.backend,method,target,body,environ.get('HTTP_AUTHORIZATION',''))
        except Failure as error:status=error.status;value={'error':error.code}
        except (ValueError,TypeError,KeyError):status=400;value={'error':'invalid_input'}
        except Exception as error:
            log.error('request_failed class=%s',type(error).__name__)
            status=503;value={'error':'server_unavailable'}
        output=value if isinstance(value,bytes) else (value.encode() if isinstance(value,str) else json.dumps(value,ensure_ascii=False).encode())
        headers['Content-Length']=str(len(output))
        if status==429:headers['Retry-After']='60'
        start_response(str(status)+' '+HTTPStatus(status).phrase,list(headers.items())+cookies)
        return [] if head else [output]
    def google_request(self, env, body):
        path, method = env.get('PATH_INFO'), env.get('REQUEST_METHOD')
        if path == '/v1/auth/google/config' and method == 'GET':
            return {'google_enabled': self.google.enabled,
                    'google_android_clients_configured': bool(self.settings.google_android_client_ids)}
        if path == '/v1/auth/google/start' and method == 'POST':
            return self.google.start('android', env.get('HTTP_USER_AGENT','')[:500], invitation=body.get('invitation'))
        if path == '/v1/auth/google/finish' and method == 'POST':
            return self.google.finish(body.get('challenge'), 'android', env.get('HTTP_USER_AGENT','')[:500], id_token=body.get('id_token'))
        auth = env.get('HTTP_AUTHORIZATION', '')
        token = auth[7:] if auth.startswith('Bearer ') else ''
        actor = self.backend.authenticate(token)
        if path == '/v1/auth/google/reauth/start' and method == 'POST':
            from .service import token_hash
            return self.google.start('android', env.get('HTTP_USER_AGENT','')[:500], actor=actor,
                auth_hash=token_hash(token), purpose='reauth')
        if path == '/v1/account/google' and method == 'GET':
            return self.google.status(actor)
        if path == '/v1/account/google/link' and method == 'POST':
            from .service import token_hash
            return self.google.start('android', env.get('HTTP_USER_AGENT','')[:500], actor=actor,
                password=body.get('password'), code=body.get('code'), auth_hash=token_hash(token))
        if path == '/v1/account/google/unlink' and method == 'POST':
            return self.google.unlink(actor, body.get('password'), body.get('code'))
        raise Failure('not_found',404)

    def metrics(self):
        now=int(self.backend.clock())
        with self.backend.connect() as db:
            queue=db.execute('SELECT COUNT(*) AS pending,COALESCE(MIN(next_attempt),?) AS oldest FROM email_jobs WHERE delivered_at IS NULL AND expires_at>?',(now,now)).fetchone()
            worker=db.execute("SELECT last_seen FROM worker_health WHERE name='mail'").fetchone()
            size=db.execute('SELECT pg_database_size(current_database()) AS bytes').fetchone()['bytes']
        return f'lifeos_uptime_seconds {int(time.time()-self.started)}\nlifeos_email_pending {queue["pending"]}\nlifeos_email_oldest_seconds {max(0,now-queue["oldest"])}\nlifeos_mail_worker_age_seconds {now-worker["last_seen"] if worker else 86400}\nlifeos_database_bytes {size}\n'

def create_app():
    from cryptography.fernet import Fernet
    from .config import Settings
    from .postgres import PostgresBackend
    settings=Settings.load()
    backend=PostgresBackend(settings.database_url,Fernet(settings.email_queue_key.encode()),pool_size=settings.pool_size)
    from .account_erasure import initialize
    initialize(backend, settings.account_erasure_ledger, settings.account_erasure_ack_socket)
    from .record_erasure import initialize as initialize_record_erasure
    initialize_record_erasure(backend,settings.record_erasure_ledger,settings.record_erasure_ack_socket,settings.record_erasure_required)
    return Application(backend,settings)

def main():
    import sys
    from cryptography.fernet import Fernet
    from .config import Settings
    from .postgres import PostgresBackend
    settings=Settings.load()
    backend=PostgresBackend(settings.database_url,Fernet(settings.email_queue_key.encode()))
    try:
        if sys.argv[1:] == ['migrate']:backend.migrate()
        else:raise SystemExit('Usage: python -m backend.production migrate')
    finally:backend.close()

if __name__=='__main__':main()


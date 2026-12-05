"""Same-origin web surfaces with separate customer/staff cookies and server-side authority."""
import hashlib
import hmac
import json
import secrets
from html import escape
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .control import Control
from .control_admission import ControlAdmission, COOKIE as ADMISSION_COOKIE
from .support import Support
from .service import Failure, require, token_hash
from . import entitlements

ASSETS = Path(__file__).with_name('webassets')
CONTROL_COOKIE = '__Host-uladim_control'
ACCOUNT_COOKIE = '__Host-uladim_account'
APP_ASSETS = frozenset({
    'account-deletion.css', 'account-deletion.js', 'app.css', 'app.js', 'appearance-boot.js',
    'appearance-intensity.js', 'apple-touch-icon.png', 'auth-texture.webp', 'domain.js',
    'field-menu.css', 'field-menu.js', 'i18n.js', 'icon-192.png', 'icon-512.png', 'import.js',
    'inbox.css', 'inbox.js', 'index.html', 'install.js', 'layout-order.js', 'locales.json',
    'manifest.webmanifest', 'money.js', 'offline.html', 'offline.js', 'password-policy.js',
    'pdf-lib.mjs', 'pdf-worker.mjs', 'personal-import.js', 'record-erasure.js', 'recovery.css',
    'recovery.js', 'referrals.css', 'referrals.js', 'statement-formats.js', 'statement-pdf.js',
    'statement-worker.js', 'statement-xlsx.js', 'sw.js', 'task-reminders.js', 'telegram-shell.js',
    'translations.json',
})
# Files served on both the public site and the admitted Control surface.
SHARED_WEB_ASSETS = {
    '/assets/public-pages.js': 'public-pages.js',
    '/assets/public-guide.json': 'public-guide.json',
    '/assets/control-publishing.css': 'control-publishing.css',
    '/assets/locales.json': 'app/locales.json',
    '/assets/web.js': 'web.js',
    '/assets/web.css': 'web.css',
    '/assets/design.css': 'design.css',
}
PUBLIC_ASSET_PATHS = (frozenset('/app/assets/' + name for name in APP_ASSETS)
                      | SHARED_WEB_ASSETS.keys() | {'/app/sw.js'})

PUBLIC_PAGE_METADATA = {
    '/': ('ULADIM — задачи, планы и финансы',
          'Задачи, календарь и личные финансы в одном аккаунте. Планируйте дела, ведите бюджет и пользуйтесь семейным пространством.'),
    '/docs': ('Руководство по ULADIM',
              'Начало работы с ULADIM, задачи и события, личные и семейные финансы, импорт и экспорт записей.'),
    '/download': ('Скачать и установить ULADIM',
                  'Скачайте APK для Android или добавьте ULADIM на главный экран iPhone и iPad. Инструкции для телефона, планшета и компьютера.'),
    '/faq': ('Вопросы и ответы · ULADIM',
             'Ответы на вопросы об установке ULADIM, аккаунте, уведомлениях, семейном доступе, импорте и удалении записей.'),
    '/privacy': ('Конфиденциальность · ULADIM',
                 'Какие данные нужны ULADIM, зачем они используются и как управлять своими данными и аккаунтом.'),
}


class Web:
    def __init__(self, backend, settings, *, native_download=None):
        self.backend, self.settings = backend, settings
        from .google_identity import GoogleIdentity
        self.google = GoogleIdentity(backend, settings)
        from .telegram_login import TelegramLogin
        self.telegram_login = TelegramLogin(backend, settings)
        self.control = Control(backend)
        self.admission = ControlAdmission(backend)
        self.support = Support(backend, self.control)
        self.site = getattr(settings, 'site_origin', 'https://getuladim.space')
        self.staff = getattr(settings, 'control_origin', 'https://control.getuladim.space')
        from .web_push import WebPush
        self.push = WebPush(backend, self.site)
        from .native_download import NativeDownload
        self.native_download = native_download or NativeDownload(getattr(settings, 'native_download_dir', ''))
        self._android = None
        self._pages = None

    def android(self):
        if self._android is None:
            from .android_releases import AndroidReleases
            self._android = AndroidReleases(self.backend, self.settings, self.native_download)
        return self._android

    def pages(self):
        if self._pages is None:
            from .public_pages import PublicPages
            self._pages = PublicPages(self.backend)
        return self._pages

    def upload_android(self, env):
        """Authenticate the ordinary Control principal before consuming bytes."""
        require(self.is_control(env) and env.get('uladim.admitted'), 'not_found', 404)
        require(env.get('REQUEST_METHOD') == 'POST' and not env.get('QUERY_STRING'), 'not_found', 404)
        require(env.get('HTTP_ORIGIN') == self.staff, 'origin_forbidden', 403)
        token = self.token(env, True)
        actor = self.control.authenticate(token, env.get('HTTP_USER_AGENT', '')[:500])
        require(actor.user_id == env['uladim.admitted']['user_id'], 'not_found', 404)
        require(hmac.compare_digest(env.get('HTTP_X_CSRF_TOKEN', ''), self.csrf(token)), 'csrf_invalid', 403)
        self.control.require(actor, 'android.upload')
        value = self.android().upload(actor, env)
        return value, [('Content-Type', 'application/json; charset=utf-8'), ('Cache-Control', 'no-store')]

    def is_control(self, env):
        return env.get('HTTP_HOST', '') == urlsplit(self.staff).netloc

    def admitted(self, env):
        cookie = SimpleCookie()
        try: cookie.load(env.get('HTTP_COOKIE', ''))
        except Exception: raise Failure('not_found', 404)
        value = cookie.get(ADMISSION_COOKIE)
        return self.admission.authenticate(value.value if value else '', env.get('HTTP_USER_AGENT', '')[:500])

    def redeem_admission(self, env, ticket):
        require(env.get('HTTP_ORIGIN') == self.site, 'not_found', 404)
        raw, seconds = self.admission.redeem(ticket, env.get('HTTP_USER_AGENT', '')[:500])
        return b'', [('X-ULADIM-Status', '303'), ('Location', '/'), ('Referrer-Policy', 'no-referrer'), ('Set-Cookie', ADMISSION_COOKIE + '=' + raw + '; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=' + str(seconds))]

    def handles(self, env):
        return env.get('HTTP_HOST', '') in (urlsplit(self.site).netloc, urlsplit(self.staff).netloc)

    def landing_platform_links(self, page):
        if self.settings.telegram_pilot_ready():
            return page.replace('<body class="surface-loading">',
                                f'<body class="surface-loading" data-telegram-bot="{escape(self.settings.telegram_pilot_bot)}">', 1)
        return page

    def landing_preview(self, actor, query, headers):
        require(query.get('page') == ['/'], 'not_found', 404)
        revision = self.pages().handle(actor, 'pages/preview', 'GET', {}, query)
        payload = {'locale': revision['locale'], 'content': revision['content'],
                   'registration_open': self.settings.registration_mode == 'open'}
        page = (ASSETS / 'index.html').read_text().replace('__SURFACE__', 'control')
        page = self.landing_platform_links(page)
        # A template keeps authored strings as data. The landing renderer treats
        # them as plain text and resolves media through the authenticated route.
        data = '<template id="landing-preview-data">' + escape(json.dumps(payload)) + '</template>'
        page = page.replace('</body>', data + '</body>', 1)
        headers[0] = ('Content-Type', 'text/html; charset=utf-8')
        return page.encode(), headers

    def csrf(self, token):
        return hmac.new(self.settings.rate_limit_key.encode(), ('csrf:' + token).encode(), hashlib.sha256).hexdigest()

    def cookie(self, token, staff=False, clear=False):
        return ('Set-Cookie', (CONTROL_COOKIE if staff else ACCOUNT_COOKIE) + '=' + token + '; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=' + ('0' if clear else ('28800' if staff else '2592000')))

    def token(self, env, staff):
        cookie = SimpleCookie()
        try: cookie.load(env.get('HTTP_COOKIE', ''))
        except Exception: raise Failure('unauthorized', 401)
        item = cookie.get(CONTROL_COOKIE if staff else ACCOUNT_COOKIE)
        token = item.value if item else ''
        require(len(token) == 43, 'unauthorized', 401)
        return token

    def account(self, token, agent, *, mini=False):
        with self.backend.transaction() as db:
            return self.account_in(db, token, agent, mini=mini)

    def account_in(self, db, token, agent, *, mini):
        now = int(self.backend.clock())
        session_hash = token_hash(token)
        row = db.execute('SELECT w.*,u.email,u.verified,d.revoked_at FROM web_sessions w JOIN users u ON u.id=w.user_id JOIN devices d ON d.id=w.device_id WHERE w.hash=?', (session_hash,)).fetchone()
        require(row and not row['revoked_at'] and row['expires_at'] > now and row['agent_hash'] == token_hash(agent), 'unauthorized', 401)
        if mini:
            # The FK is cleared on unlink, including a disconnect followed by
            # re-pairing the same account and sender inside the same second.
            link = db.execute('SELECT l.device_id,l.bot_id FROM telegram_mini_launches m '
                              'JOIN telegram_pilot_links l ON l.user_id=m.user_id '
                              'WHERE m.session_hash=? AND m.user_id=?',
                              (row['hash'], row['user_id'])).fetchone()
            require(link and row['verified'] and link['device_id'] == row['device_id']
                    and link['bot_id'] == self.settings.telegram_pilot_bot_id
                    and self.settings.telegram_available(row['user_id']), 'unauthorized', 401)
        self.backend._account_available(db, row['user_id'])
        db.execute('UPDATE web_sessions SET last_seen_at=? WHERE hash=?', (now, session_hash))
        db.execute('UPDATE devices SET last_seen_at=? WHERE id=?', (now, row['device_id']))
        return {'id': row['user_id'], 'email': row['email'], 'verified': row['verified'], 'device_id': row['device_id']}

    def request(self, env, body):
        path, method = env.get('PATH_INFO', ''), env.get('REQUEST_METHOD', '')
        staff = self.is_control(env)
        admitted = env.get('uladim.admitted') if staff else None
        if staff:
            require(admitted, 'not_found', 404)
        origin = self.staff if staff else self.site
        headers = [('Content-Type', 'application/json; charset=utf-8'), ('Cache-Control', 'no-store'), ('X-Robots-Tag', 'noindex, nofollow' if staff or path.startswith('/account') else 'index, follow'),
                   ('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"), ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer')]
        if not staff:
            headers = [(key, value.replace("form-action 'self'", "form-action 'self' " + self.staff) if key == 'Content-Security-Policy' else value) for key, value in headers]
        if not staff and method == 'GET' and path == '/robots.txt':
            headers[0] = ('Content-Type', 'text/plain; charset=utf-8')
            return f'User-agent: *\nDisallow:\nSitemap: {self.site}/sitemap.xml\n'.encode(), headers
        if not staff and method == 'GET' and path == '/sitemap.xml':
            headers[0] = ('Content-Type', 'application/xml; charset=utf-8')
            entries = '\n'.join(f'  <url><loc>{escape(self.site + page)}</loc></url>' for page in PUBLIC_PAGE_METADATA)
            xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                   '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                   f'{entries}\n</urlset>\n')
            return xml.encode(), headers
        if not staff and method == 'GET' and (path in ('/app', '/app/') or path.startswith('/app/assets/') or path == '/app/sw.js'):
            query = parse_qs(env.get('QUERY_STRING', ''), keep_blank_values=True)
            mini = (path in ('/app', '/app/') and query.get('telegram') == ['1']
                    and self.settings.telegram_pilot_enabled and self.settings.telegram_pilot_bot
                    and (self.settings.telegram_pilot_allowlist or self.settings.telegram_pilot_ready()))
            return self.app_asset(path, headers, telegram=mini)
        if method == 'GET' and path in SHARED_WEB_ASSETS:
            mime = {'.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json'}[Path(path).suffix]
            headers[0] = ('Content-Type', mime + '; charset=utf-8')
            return (ASSETS / SHARED_WEB_ASSETS[path]).read_bytes(), headers
        if staff and method == 'GET' and path in ('/assets/control-publishing.js', '/assets/control-publishing-copy.json'):
            headers[0] = ('Content-Type', 'application/json; charset=utf-8' if path.endswith('.json') else 'text/javascript; charset=utf-8')
            return (ASSETS / path.rsplit('/', 1)[-1]).read_bytes(), headers
        if not staff and method == 'GET' and path == '/public-pages/document':
            query = parse_qs(env.get('QUERY_STRING', ''), keep_blank_values=True)
            require(set(query) == {'page', 'lang'} and all(len(values) == 1 for values in query.values()), 'invalid_fields')
            return self.pages().public_document(query['page'][0], query['lang'][0]), headers
        if not staff and method == 'GET' and path.startswith('/public-pages/media/'):
            require(not env.get('QUERY_STRING'), 'not_found', 404)
            raw, mime = self.pages().public_media(path[len('/public-pages/media/'):])
            headers[0] = ('Content-Type', mime)
            return raw, headers
        if not staff and method == 'GET' and path == '/download/release.json':
            require(not env.get('QUERY_STRING'), 'not_found', 404)
            value = self.android().public_manifest()
            require(value is not None, 'release_unavailable', 503)
            return value, headers
        # The Control document uses only these shared UI assets. Admission above
        # still gates every Control-host request, including these static files.
        if staff and method == 'GET' and path in {'/app/assets/' + name for name in ('i18n.js', 'translations.json', 'referrals.js', 'referrals.css', 'password-policy.js', 'install.js', 'field-menu.js', 'field-menu.css', 'appearance-boot.js')}:
            return self.app_asset(path, headers)
        if staff and method == 'GET' and path == '/assets/control-workbench.js':
            headers[0] = ('Content-Type', 'text/javascript; charset=utf-8')
            return (ASSETS / 'control-workbench.js').read_bytes(), headers
        prefix = '/control/api/' if staff else '/account/api/'
        if not staff and path.startswith('/early-access/api/'):
            require(method == 'POST', 'method_not_allowed', 405)
            require(env.get('HTTP_ORIGIN') == self.site, 'origin_forbidden', 403)
            from .early_access import EarlyAccess
            applications = EarlyAccess(self.backend)
            action = path.rsplit('/', 1)[-1]
            if action == 'recover':
                from .early_access import CONSENT_VERSION
                return applications.apply(body.get('email'), CONSENT_VERSION, body.get('website', ''), env.get('uladim.client', 'unknown'), existing_only=True), headers
            if action == 'apply':
                return applications.apply(body.get('email'), body.get('consent_version'), body.get('website', ''), env.get('uladim.client', 'unknown')), headers
            if action == 'confirm': return applications.confirm(body.get('email'), body.get('code')), headers
            if action in ('status', 'cancel'): return applications.manage(body.get('management_token'), action == 'cancel'), headers
            raise Failure('not_found', 404)
        if not staff and path == '/account/api/google/callback' and method == 'GET':
            return self.google_callback(env, headers)
        if not staff and path == '/account/api/telegram-login/callback' and method == 'GET':
            return self.telegram_callback(env, headers)
        if method == 'GET' and not path.startswith(prefix):
            allowed = {'/'} if staff else {'/', '/account', '/plans', '/privacy', '/terms', '/support', '/delete-account', '/status', '/download', '/faq', '/early-access', '/docs'}
            require(path in allowed, 'not_found', 404)
            page = (ASSETS / 'index.html').read_text().replace('__SURFACE__', 'control' if staff else 'site')
            if not staff:
                if (path == '/account' and self.telegram_login.enabled
                        and self.telegram_cookie_value(env, 'binding').startswith('vA.')
                        and self.telegram_cookie_value(env, 'result')):
                    # This only selects a view. The result is consumed and
                    # authorized by telegram_complete before login can proceed.
                    page = page.replace('<body class="surface-loading">',
                                        '<body class="surface-loading" data-telegram-return="true">', 1)
                if path == '/':
                    page = self.landing_platform_links(page)
                metadata = PUBLIC_PAGE_METADATA.get(path)
                if metadata:
                    title, description = metadata
                    page = page.replace('<title>ULADIM</title>',
                                        f'<title>{escape(title)}</title>'
                                        f'<meta name="description" content="{escape(description)}">'
                                        f'<link rel="canonical" href="{escape(self.site + path)}">', 1)
                headers = [(key, value.replace("default-src 'none';", "default-src 'none'; manifest-src 'self';") if key == 'Content-Security-Policy' else value) for key, value in headers]
            return page.encode(), [('Content-Type', 'text/html; charset=utf-8')] + headers[1:]
        require(path.startswith(prefix), 'not_found', 404)
        action = path[len(prefix):]
        if method == 'POST':
            require(env.get('HTTP_ORIGIN') == origin, 'origin_forbidden', 403)
        if not staff and action == 'config' and method == 'GET':
            value={'registration_open': self.settings.registration_mode == 'open', 'payments_enabled': False, 'google_enabled': self.google.web_enabled}
            if self.settings.telegram_pilot_ready() and self.settings.telegram_pilot_audience == 'open':
                value['telegram_mini_enabled'] = True
            if self.telegram_login.public_enabled:
                value['telegram_login_enabled']=True
            return value, headers
        if not staff and action in ('google/start', 'google/complete') and method == 'POST':
            if action == 'google/complete': return self.google_complete(env, headers)
            binding=secrets.token_urlsafe(32)
            value=self.google.start('web', env.get('HTTP_USER_AGENT','')[:500], binding, body.get('invitation'))
            return value, headers + [self.google_cookie('binding', binding)]
        if action in ('login', 'login/mfa') and method == 'POST':
            agent = env.get('HTTP_USER_AGENT', '')[:500]
            from .login_flow import LoginFlow
            if staff:
                if action == 'login/mfa':
                    require(isinstance(body.get('challenge'), str) and len(body['challenge']) == 43, 'not_found', 404)
                    with self.backend.connect() as db:
                        pending = db.execute('SELECT user_id FROM login_challenges WHERE hash=?', (token_hash(body.get('challenge', '')),)).fetchone()
                    require(pending and pending['user_id'] == admitted['user_id'], 'not_found', 404)
                else:
                    require(isinstance(body.get('email'), str) and body['email'].casefold() == admitted['email'], 'not_found', 404)
            if action == 'login/mfa':
                result = LoginFlow(self.backend).finish(body.get('challenge'), body.get('code'), agent, staff)
            elif body.get('code'):
                # Compatibility for previously installed clients; same factor rules.
                result = self.control.login(body.get('email'), body.get('password'), body.get('code'), agent) if staff else self.backend.login(body.get('email'), body.get('password'), body.get('code'))
            else:
                result = LoginFlow(self.backend).begin(body.get('email'), body.get('password'), agent, staff)
            if result.get('mfa_required'): return result, headers
            if not staff: return self.customer_session(result, agent, headers, env)
            token=result['token']
            return {'authenticated': True, 'csrf': self.csrf(token)}, headers + [self.cookie(token, True)]
        if not staff and method == 'POST' and action in ('signup', 'confirm-signup', 'resend-signup', 'recovery', 'reset'):
            from .account_lifecycle import AccountLifecycle
            lifecycle = AccountLifecycle(self.backend)
            if action == 'signup':
                # Same exact closed-test gate as Android registration.
                from .production import Application
                Application.check_registration(self, body)
                return lifecycle.signup(body.get('email'), body.get('password')), headers
            if action == 'resend-signup': return lifecycle.resend_signup(body.get('email')), headers
            if action == 'recovery': return self.backend.recover(body.get('email')), headers
            if action == 'reset': return self.backend.reset_password(body.get('email'), body.get('code'), body.get('password')), headers
            result = lifecycle.confirm_signup(body.get('email'), body.get('code'))
            self.backend.logout(result['token'])
            return {'verified': True, 'sign_in_required': True}, headers
        if not staff and action == 'plans' and method == 'GET':
            with self.backend.connect() as db: return entitlements.catalog(db), headers
        if not staff and method == 'POST' and action in ('telegram-login/start','telegram-login/complete','telegram-login/mfa'):
            require(not env.get('QUERY_STRING'), 'invalid_fields')
            if action.endswith('/mfa'):
                require(set(body)=={'challenge','code'}, 'invalid_fields')
                agent = env.get('HTTP_USER_AGENT', '')[:500]
                result = self.telegram_login.finish_mfa(body['challenge'], body['code'], agent)
                return self.customer_session(result, agent, headers, env)
            if action.endswith('/complete'):
                require(not body,'invalid_fields')
                return self.telegram_complete(env, headers)
            require(not body or body=={'surface':'account'}, 'invalid_fields')
            return self.telegram_start(env, headers, surface=body.get('surface'))
        if not staff and action == 'telegram-mini/session' and method == 'POST':
            from .telegram_mini import exchange, SESSION_SECONDS
            require(not env.get('QUERY_STRING') and set(body) == {'init_data'}, 'invalid_fields')
            token = exchange(self.backend, self.settings, body['init_data'], env.get('HTTP_USER_AGENT', '')[:500])
            return {'authenticated': True, 'session_token': token, 'csrf': self.csrf(token),
                    'expires_in': SESSION_SECONDS}, headers
        if not staff and action == 'notifications/receipt' and method == 'POST':
            # Exact same-origin POST above, authenticated by one expiring,
            # delivery-bound random token. The service worker has no CSRF token.
            return self.push.receipt(body), headers
        from .telegram_mini import SESSION_TOKEN
        authorization = env.get('HTTP_AUTHORIZATION', '')
        mini = bool(authorization)
        if mini:
            token = authorization.removeprefix('Bearer ')
            require(not staff and authorization.startswith('Bearer ') and SESSION_TOKEN.fullmatch(token),
                    'unauthorized', 401)
            require(action != 'control/access' and not action.startswith('staff/'), 'not_found', 404)
        else:
            token = self.token(env, staff)
        agent = env.get('HTTP_USER_AGENT', '')[:500]
        if not staff and action in ('export', 'export/page') and method == 'POST':
            from .record_export import export_page, export_records

            require(hmac.compare_digest(env.get('HTTP_X_CSRF_TOKEN', ''), self.csrf(token)), 'csrf_invalid', 403)
            require(not env.get('QUERY_STRING'), 'invalid_fields')
            with self.backend.transaction() as db:
                actor = self.account_in(db, token, agent, mini=mini)
                if action == 'export/page':
                    return export_page(self.backend, db, actor, token_hash(token), body), headers
                snapshot = export_records(self.backend, db, actor, body)
            return snapshot, headers + [('Content-Disposition', 'attachment; filename="ULADIM-records.json"')]
        actor = self.control.authenticate(token, agent) if staff else self.account(token, agent, mini=mini)
        if not staff: actor['_auth_hash'] = token_hash(token)
        if staff: require(actor.user_id == admitted['user_id'], 'not_found', 404)
        if method == 'POST': require(hmac.compare_digest(env.get('HTTP_X_CSRF_TOKEN', ''), self.csrf(token)), 'csrf_invalid', 403)
        if not staff and action == 'control/access' and method == 'POST':
            return {'ticket': self.admission.issue(token, env.get('HTTP_USER_AGENT', '')[:500]), 'control_url': self.staff + '/admit', 'expires_in': 60}, headers
        if not staff and action == 'telegram-login' and method == 'GET':
            require(not env.get('QUERY_STRING'),'invalid_fields')
            return self.telegram_login.status(actor),headers
        if not staff and action in ('telegram-login/link','telegram-login/unlink') and method == 'POST':
            require(not env.get('QUERY_STRING') and set(body) <= {'password','code','allow_signin'},'invalid_fields')
            if action.endswith('/link'):
                return self.telegram_start(env,headers,actor,body)
            require('allow_signin' not in body,'invalid_fields')
            return self.telegram_login.unlink(actor,body),headers+[self.cookie('',clear=True)]
        if not staff and action == 'google' and method == 'GET':
            return self.google.status(actor), headers
        if not staff and action == 'google/link' and method == 'POST':
            binding=secrets.token_urlsafe(32)
            value=self.google.start('web', env.get('HTTP_USER_AGENT','')[:500], binding, actor=actor,
                password=body.get('password'), code=body.get('code'), auth_hash=token_hash(token))
            return value, headers + [self.google_cookie('binding', binding)]
        if not staff and action == 'google/reauth/start' and method == 'POST':
            binding=secrets.token_urlsafe(32)
            value=self.google.start('web', env.get('HTTP_USER_AGENT','')[:500], binding, actor=actor,
                auth_hash=token_hash(token), purpose='reauth')
            return value, headers + [self.google_cookie('binding', binding)]
        if not staff and action == 'google/unlink' and method == 'POST':
            return self.google.unlink(actor, body.get('password'), body.get('code')), headers + [self.cookie('', clear=True)]
        if action == 'session' and method == 'GET':
            if staff:
                from .staff_permissions import authority
                return dict({'staff_id': actor.id, 'user_id': actor.user_id, 'roles': list(actor.roles), 'csrf': self.csrf(token)}, **authority(actor)), headers
            value = {'user_id': actor['id'], 'email': actor['email'], 'verified': bool(actor['verified']), 'csrf': self.csrf(token), 'control_available': not mini and self.admission.available(actor), 'record_recovery_available': bool(actor['verified']), 'interface_flags': self.control.flags(actor['id'])}
            if actor['verified'] and self.settings.telegram_available(actor['id']):
                value['telegram_pilot_available'] = True
            if self.telegram_login.preview_user_id and self.telegram_login.link_available(actor):
                value['telegram_login_available'] = True
            return value, headers
        if action == 'logout' and method == 'POST':
            if mini:
                with self.backend.transaction(account_id=actor['id']) as db:
                    db.execute('DELETE FROM web_sessions WHERE hash=?', (token_hash(token),))
                return {'logged_out': True}, headers
            if staff: self.control.logout(token)
            else:
                with self.backend.transaction(account_id=actor['id']) as db:
                    row = db.execute('SELECT device_id FROM web_sessions WHERE hash=?', (token_hash(token),)).fetchone()
                    if row: self.backend._revoke_device(db, actor['id'], row['device_id'])
                    db.execute('DELETE FROM web_sessions WHERE hash=?', (token_hash(token),))
            return {'logged_out': True}, headers + [self.cookie('', staff, True)]
        query = parse_qs(env.get('QUERY_STRING', ''), keep_blank_values=(
            action in ('layout-order', 'recovery/purge-preview', 'recovery/purge', 'telegram/alert-test')
            or action == 'pages' or action.startswith('pages/')
            or action == 'android-releases' or action.startswith('android-releases/')))
        if staff and method == 'GET' and action == 'pages/preview/landing':
            return self.landing_preview(actor, query, headers)
        if staff and method == 'GET' and action.startswith('pages/media/'):
            require(not env.get('QUERY_STRING'), 'not_found', 404)
            raw, mime = self.pages().preview_media(actor, action[len('pages/media/'):])
            headers[0] = ('Content-Type', mime)
            return raw, headers
        if staff: value = self.staff_action(actor, action, method, body, query)
        else: value = self.account_action(actor, action, method, body, query)
        return value, headers

    def google_cookie(self, name, value, clear=False):
        # Lax is required only for the short-lived cross-site OAuth return binding.
        # The customer session itself remains HttpOnly Secure SameSite=Strict.
        return ('Set-Cookie', '__Host-uladim_google_' + name + '=' + value + '; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=' + ('0' if clear else '300'))

    def google_cookie_value(self, env, name):
        cookie=SimpleCookie()
        try: cookie.load(env.get('HTTP_COOKIE',''))
        except Exception: return ''
        item=cookie.get('__Host-uladim_google_' + name)
        return item.value if item and len(item.value)==43 else ''

    def telegram_cookie(self, name, value, clear=False):
        # A Lax flow cookie reaches the top-level provider callback. The account
        # session cookie stays Strict, and the callback proves no account itself.
        return ('Set-Cookie', '__Host-uladim_tg_' + name + '=' + value
                + '; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=' + ('0' if clear else '300'))

    def telegram_cookie_value(self, env, name):
        cookies=SimpleCookie()
        try: cookies.load(env.get('HTTP_COOKIE',''))
        except Exception: return ''
        item=cookies.get('__Host-uladim_tg_'+name)
        return item.value if item and len(item.value)==43 else ''

    def telegram_start(self, env, headers, actor=None, body=None, *, surface=None):
        # The random binding still has 240 bits of entropy. Its prefix only
        # selects one of the two built-in return surfaces.
        binding=('vA.' if surface=='account' else 'vP.')+secrets.token_urlsafe(30)
        value=self.telegram_login.start(binding,env.get('HTTP_USER_AGENT','')[:500],actor,body)
        return value,headers+[self.telegram_cookie('binding',binding)]

    def telegram_callback(self, env, headers):
        require(self.telegram_login.enabled,'not_found',404)
        query=parse_qs(env.get('QUERY_STRING',''),keep_blank_values=True)
        agent=env.get('HTTP_USER_AGENT','')[:500]
        binding=self.telegram_cookie_value(env,'binding')
        def single(key):
            values=query.get(key,[])
            return values[0] if len(values)==1 else None
        try:
            value=self.telegram_login.finish(single('state'),single('code'),agent,binding,bool(single('error')))
        except Failure as error:
            if self.telegram_login.preview_user_id:
                # Invalid or obsolete state gets a clean URL and no result cookie.
                return b'', headers+[('X-ULADIM-Status','303'),('Location','/app')]
            value={'error':error.code}
        raw,now=secrets.token_urlsafe(32),int(self.backend.clock())
        payload=self.backend.cipher.encrypt(json.dumps({**value, '_provider':self.telegram_login.result_provider}).encode())
        with self.backend.transaction() as db:
            db.execute('DELETE FROM oauth_web_results WHERE expires_at<=?',(now,))
            db.execute('INSERT INTO oauth_web_results VALUES(?,?,?,?,?)',
                       (token_hash(raw),token_hash(agent),token_hash(binding),payload,now+120))
        destination='/account' if binding.startswith('vA.') else '/app?telegramLogin=return'
        return b'',headers+[('X-ULADIM-Status','303'),('Location',destination),
                            self.telegram_cookie('result',raw)]

    def telegram_complete(self, env, headers):
        require(self.telegram_login.enabled,'not_found',404)
        raw=self.telegram_cookie_value(env,'result')
        binding=self.telegram_cookie_value(env,'binding')
        agent=env.get('HTTP_USER_AGENT','')[:500]
        require(raw and binding,'telegram_login_invalid',401)
        preview = self.telegram_login.preview_user_id
        auth_hash = token_hash(self.token(env, False)) if preview else ''
        with self.backend.transaction() as db:
            now = int(self.backend.clock())
            row=db.execute('SELECT * FROM oauth_web_results WHERE hash=?',(token_hash(raw),)).fetchone()
            require(row and row['expires_at']>now
                    and hmac.compare_digest(row['agent_hash'],token_hash(agent))
                    and hmac.compare_digest(row['binding_hash'],token_hash(binding)), 'telegram_login_invalid',401)
            payload=json.loads(self.backend.cipher.decrypt(bytes(row['payload'])))
            require(payload.pop('_provider',None)==self.telegram_login.result_provider,'telegram_login_invalid',401)
            if preview:
                self.telegram_login.authorize_preview_result(db, payload, auth_hash, now)
            db.execute('DELETE FROM oauth_web_results WHERE hash=?',(token_hash(raw),))
            value=payload
        headers=headers+[self.telegram_cookie('result','',True),self.telegram_cookie('binding','',True)]
        if preview or value.get('error') or value.get('mfa_required') or value.get('linked'):
            return value,headers
        return self.customer_session(value,agent,headers,env)

    def customer_session(self, result, agent, headers, env=None):
        # Recheck underlying session: a revoked intermediate result cannot create
        # a new browser session after a password change, deletion or device revoke.
        actor=self.backend.authenticate(result['token'])
        token, now=secrets.token_urlsafe(32), int(self.backend.clock())
        with self.backend.transaction() as db:
            # Replacing this browser's customer login invalidates its previous
            # Control admission without changing customer device/session rules.
            try: previous = self.token(env or {}, False)
            except Failure: previous = ''
            if previous:
                db.execute('DELETE FROM control_admissions WHERE parent_hash=?', (token_hash(previous),))
                db.execute('DELETE FROM control_handoffs WHERE parent_hash=?', (token_hash(previous),))
            db.execute('INSERT INTO web_sessions VALUES(?,?,?,?,?,?,?)', (token_hash(token), actor['id'], result['device_id'], now, now, now+2592000, token_hash(agent)))
            db.execute("UPDATE devices SET label='Web browser' WHERE id=?", (result['device_id'],))
        return {'authenticated':True, 'csrf':self.csrf(token)}, headers+[self.cookie(token)]

    def google_callback(self, env, headers):
        query=parse_qs(env.get('QUERY_STRING',''), keep_blank_values=True)
        binding=self.google_cookie_value(env,'binding')
        agent=env.get('HTTP_USER_AGENT','')[:500]
        def single(key):
            values=query.get(key,[])
            return values[0] if len(values)==1 else None
        try:
            value=self.google.finish(single('state'),'web',agent,binding,
                authorization_code=single('code'),cancelled=bool(single('error')))
        except Failure as error:
            value={'error':error.code}
        raw, now=secrets.token_urlsafe(32),int(self.backend.clock())
        with self.backend.transaction() as db:
            db.execute('DELETE FROM oauth_web_results WHERE expires_at<=?',(now,))
            db.execute('INSERT INTO oauth_web_results VALUES(?,?,?,?,?)',(token_hash(raw),token_hash(agent),token_hash(binding),self.backend.cipher.encrypt(json.dumps(value).encode()),now+120))
        # No token, challenge or code in the next URL, HTML or browser history.
        return b'', headers+[('X-ULADIM-Status','303'),('Location','/app?google=return'), self.google_cookie('result',raw)]

    def google_complete(self, env, headers):
        raw=self.google_cookie_value(env,'result')
        binding=self.google_cookie_value(env,'binding')
        agent=env.get('HTTP_USER_AGENT','')[:500]
        with self.backend.transaction() as db:
            row=db.execute('SELECT * FROM oauth_web_results WHERE hash=?',(token_hash(raw),)).fetchone()
            require(row and row['expires_at']>int(self.backend.clock())
                and hmac.compare_digest(row['agent_hash'],token_hash(agent))
                and hmac.compare_digest(row['binding_hash'],token_hash(binding)), 'google_invalid',401)
            value=json.loads(self.backend.cipher.decrypt(bytes(row['payload'])))
            require('_provider' not in value, 'google_invalid', 401)
            db.execute('DELETE FROM oauth_web_results WHERE hash=?',(token_hash(raw),))
        # Use one clear header to avoid duplicate Set-Cookie collapse in WSGI.
        headers=headers+[self.google_cookie('result','',True)]
        if value.get('error'): return value,headers
        if value.get('mfa_required') or value.get('linked') or value.get('reauth_token'): return value,headers
        # customer_session adds a second Set-Cookie; Application must preserve them.
        return self.customer_session(value,agent,headers,env)

    def staff_action(self, actor, action, method, b, q):
        c = self.control
        if action == 'pages' or action.startswith('pages/'):
            return self.pages().handle(actor, action, method, b, q)
        if action == 'android-releases' or action.startswith('android-releases/'):
            return self.android().handle(actor, action, method, b, q)
        if action == 'permissions' and method == 'GET':
            from .staff_permissions import catalog
            return catalog(actor)
        if action in ('recovery-cases', 'recovery-case', 'recovery-cases/update'):
            from .recovery_cases import RecoveryCases
            cases = RecoveryCases(self.backend)
            if action == 'recovery-cases' and method == 'GET': return cases.listing(actor, q, True)
            if action == 'recovery-cases' and method == 'POST': return cases.create(actor, b)
            if action == 'recovery-case' and method == 'GET':
                require(set(q) == {'id'} and len(q['id']) == 1, 'invalid_fields')
                return cases.read(actor, q['id'][0], True)
            if action == 'recovery-cases/update' and method == 'POST': return cases.update(actor, b)
            raise Failure('not_found', 404)
        if action == 'referrals' and method == 'GET':
            from .referrals import Referrals
            return Referrals(self.backend, self.site).graph(actor, q)
        if action.startswith('announcements'):
            from .inbox import Inbox
            inbox = Inbox(self.backend)
            if action == 'announcements' and method == 'GET': return inbox.announcements(actor)
            if method == 'POST':
                if action == 'announcements': return inbox.compose(actor, b)
                if action == 'announcements/preview': return inbox.compose(actor, b, preview=True)
                if action == 'announcements/publish': return inbox.transition(actor, b)
                if action == 'announcements/cancel': return inbox.transition(actor, b, cancel=True)
            raise Failure('not_found', 404)

        if action == 'record-recovery' and method == 'GET':
            from .record_recovery import RecordRecovery
            require(set(q) <= {'before', 'user_id', 'state'} and all(len(v) == 1 for v in q.values()), 'invalid_fields')
            return RecordRecovery(self.backend).requests(actor, q.get('before', [None])[0], True,
                q.get('user_id', [None])[0], q.get('state', [None])[0])
        if action == 'record-recovery/approve' and method == 'POST':
            from .record_recovery import RecordRecovery
            return RecordRecovery(self.backend).approve(actor, b)
        if method == 'GET':
            if action == 'applications':
                from .early_access import EarlyAccess
                return EarlyAccess(self.backend).list(actor, c, q.get('state', ['pending'])[0], q.get('before', [None])[0])
            if action == 'dashboard': return c.dashboard(actor)
            if action == 'users':
                require(set(q) <= {'search', 'before', 'limit'} and all(len(v) == 1 for v in q.values()), 'invalid_fields')
                raw_limit = q.get('limit', ['50'])[0]
                require(raw_limit.isdecimal() and len(raw_limit) <= 3, 'invalid_cursor')
                return c.users(actor, q.get('search', [''])[0], q.get('before', [None])[0], int(raw_limit))
            if action == 'user': return c.user(actor, q.get('id', [''])[0])
            if action == 'staff': return c.staff_list(actor)
            if action == 'audit': return c.audit_log(actor, int(q['before'][0]) if 'before' in q else None)
            if action == 'support': return self.support.list(actor, True)
            if action == 'thread': return self.support.read(actor, q.get('id', [''])[0], True)
            if action == 'catalog':
                c.require(actor, 'plans.grant')
                with self.backend.connect() as db: return entitlements.catalog(db)
            if action == 'flags':
                c.require(actor, 'flags.manage')
                return c.flags()
        elif method == 'POST':
            if action == 'applications/decide':
                from .early_access import EarlyAccess
                return EarlyAccess(self.backend).decide(actor, c, b.get('id'), b.get('decision'), b.get('revision'), b.get('reason'))
            if action == 'user/recovery': return c.request_recovery(actor, b.get('user_id'), b.get('reason'))
            if action == 'moderate': return c.moderate(actor, b.get('user_id'), b.get('service'), b.get('until_at'), b.get('reason'))
            if action == 'grant': return c.give_access(actor, b.get('user_id'), b.get('tier'), b.get('source'), b.get('valid_until'), b.get('reason'))
            if action == 'revoke-grant': return c.revoke_access(actor, b.get('grant_id'), b.get('reason'))
            if action == 'override': return c.override(actor, b.get('user_id'), b.get('feature'), b.get('enabled'), b.get('valid_until'), b.get('reason'))
            if action == 'catalog': return c.update_catalog(actor, b.get('catalog'), b.get('reason'))
            if action == 'staff/invite': return c.invite_staff(actor, b.get('email'), b.get('roles'), b.get('reason'), b.get('denied_permissions'))
            if action == 'staff/update': return c.update_staff(actor, b.get('staff_id'), b.get('roles'), b.get('active'), b.get('revision'), b.get('reason'), b.get('denied_permissions'))
            if action == 'support/reply': return self.support.reply(actor, b.get('ticket_id'), b.get('message'), b.get('state', 'waiting'), True)
            if action == 'support/triage': return self.support.triage(actor, b.get('ticket_id'), b.get('priority'), b.get('state'), b.get('reason'))
            if action == 'flags/preview': return c.preview_flag(actor, b.get('name'), b.get('enabled'), b.get('rollout'), b.get('revision'), b.get('reason'))
            if action == 'flags/commit': return c.commit_flag(actor, b.get('proposal_id'), b.get('digest'))
        raise Failure('not_found', 404)

    def account_action(self, actor, action, method, b, q):
        if action in ('telegram', 'telegram/invite', 'telegram/confirm', 'telegram/disconnect'):
            from .telegram_pilot import TelegramPilot
            require(not q, 'invalid_fields')
            pilot = TelegramPilot(self.backend, self.settings)
            if action == 'telegram' and method == 'GET':
                return pilot.status(actor)
            if method == 'POST':
                if action == 'telegram/confirm':
                    require(set(b) == {'code'}, 'invalid_fields')
                    return pilot.confirm(actor, b['code'])
                require(not b, 'invalid_fields')
                if action == 'telegram/invite':
                    return pilot.invite(actor)
                if action == 'telegram/disconnect':
                    return pilot.disconnect(actor)
            raise Failure('not_found', 404)
        if action == 'telegram/alert-routes' and method in ('GET','POST'):
            from .telegram_pilot import TelegramPilot

            require(not q, 'invalid_fields')
            return TelegramPilot(self.backend,self.settings).alerts.settings(actor,b if method=='POST' else None)
        if action == 'telegram/alert-test' and method == 'POST':
            from .telegram_pilot import TelegramPilot

            require(not b and not q, 'invalid_fields')
            return TelegramPilot(self.backend,self.settings).alerts.test(actor)
        if action == 'telegram/chat-access' and method in ('GET', 'POST'):
            from .telegram_pilot import TelegramPilot

            require(not q, 'invalid_fields')
            return TelegramPilot(self.backend, self.settings).chat.settings(actor, b if method == 'POST' else None)
        if action == 'telegram/finance' and method in ('GET','POST'):
            from .telegram_pilot import TelegramPilot

            require(not q, 'invalid_fields')
            return TelegramPilot(self.backend,self.settings).finance.settings(actor, b if method=='POST' else None)
        if action == 'identity' and method in ('GET', 'POST'):
            from .account_identity import AccountIdentity
            require(not q, 'invalid_fields')
            return AccountIdentity(self.backend).identity(actor, b if method == 'POST' else None)
        if action in ('recovery-cases', 'recovery-case', 'recovery-cases/confirm'):
            from .recovery_cases import RecoveryCases
            cases = RecoveryCases(self.backend)
            if action == 'recovery-cases' and method == 'GET': return cases.listing(actor, q)
            if action == 'recovery-case' and method == 'GET':
                require(set(q) == {'id'} and len(q['id']) == 1, 'invalid_fields')
                return cases.read(actor, q['id'][0])
            if action == 'recovery-cases/confirm' and method == 'POST':
                require(not q, 'invalid_fields')
                return cases.confirm(actor, b)
            raise Failure('not_found', 404)
        if action == 'layout-order':
            from .layout_preferences import LayoutPreferences
            layouts = LayoutPreferences(self.backend)
            if method == 'GET':
                require(set(q) == {'workspace', 'kind'} and all(len(values) == 1 for values in q.values()), 'invalid_fields')
                return layouts.get(actor, q['workspace'][0], q['kind'][0])
            if method == 'POST':
                require(not q and isinstance(b, dict) and {'workspace_id', 'kind', 'order'} <= set(b) <= {'workspace_id', 'kind', 'order', 'revision'}, 'invalid_fields')
                return layouts.put(actor, b['workspace_id'], b['kind'], b['order'], b.get('revision'))
            raise Failure('not_found', 404)
        if action == 'task-reminders':
            from .task_reminders import TaskReminders
            reminders = TaskReminders(self.backend)
            if method == 'GET':
                require('workspace' in q and set(q) <= {'workspace', 'task_id'} and all(len(values) == 1 for values in q.values()), 'invalid_fields')
                workspace = q['workspace'][0]
                return reminders.get(actor, workspace, q['task_id'][0]) if 'task_id' in q else reminders.list(actor, workspace)
            if method == 'POST':
                require(not q, 'invalid_fields')
                return reminders.save(actor, b)
            raise Failure('not_found', 404)
        if action.startswith('referrals'):
            from .referrals import Referrals
            referrals = Referrals(self.backend, self.site)
            if action == 'referrals' and method == 'GET': return referrals.summary(actor, q)
            require(not q, 'invalid_fields')
            if action == 'referrals/alias' and method == 'GET': return referrals.alias(actor)
            if method == 'POST':
                if action == 'referrals/code': return referrals.create_code(actor, b)
                if action == 'referrals/claim': return referrals.claim(actor, b)
                if action == 'referrals/alias': return referrals.alias(actor, b)
            raise Failure('not_found', 404)
        from .account_lifecycle import AccountLifecycle
        lifecycle = AccountLifecycle(self.backend)
        from .customer_mfa import CustomerMFA
        mfa=CustomerMFA(self.backend)
        if action.startswith('inbox'):
            from .inbox import Inbox
            inbox = Inbox(self.backend)
            if action == 'inbox/settings' and method in ('GET', 'POST'): return inbox.settings(actor, b if method == 'POST' else None)
            if action == 'inbox' and method == 'GET': return inbox.list(actor, q.get('before', [None])[0], int(q.get('limit', ['50'])[0]))
            if method == 'POST' and action in ('inbox/read', 'inbox/dismiss', 'inbox/presented'):
                return inbox.mutate(actor, action.rsplit('/', 1)[-1], b)
            raise Failure('not_found', 404)

        if action == 'trash' and method == 'GET':
            from .record_recovery import RecordRecovery
            return RecordRecovery(self.backend).trash(actor, q.get('workspace', [''])[0], q.get('before', [None])[0], q.get('record', [None])[0])
        if action.startswith('recovery/'):
            if action in ('recovery/purge-preview', 'recovery/purge'):
                from .record_erasure import RecordErasure
                erasure = RecordErasure(self.backend)
                if action == 'recovery/purge-preview' and method == 'GET':
                    require(set(q) == {'record'} and len(q['record']) == 1, 'invalid_fields')
                    return erasure.preview(actor, q['record'][0])
                if action == 'recovery/purge' and method == 'POST':
                    require(not q, 'invalid_fields')
                    return erasure.purge(actor, b)
                raise Failure('not_found', 404)
            from .record_recovery import RecordRecovery
            recovery = RecordRecovery(self.backend)
            if action == 'recovery/requests' and method == 'GET': return recovery.requests(actor, q.get('before', [None])[0])
            handlers = {'recovery/request': recovery.request, 'recovery/prepare': recovery.prepare, 'recovery/commit': recovery.commit, 'recovery/cancel': recovery.cancel}
            if method == 'POST' and action in handlers: return handlers[action](actor, b)
        if action == 'notifications' and method == 'GET': return self.push.status(actor)
        if method == 'POST':
            if action == 'notifications/prepare': return self.push.prepare(actor)
            if action == 'notifications/subscribe': return self.push.subscribe(actor, b)
            if action == 'notifications/unsubscribe': return self.push.unsubscribe(actor)
            if action == 'notifications/test': return self.push.test(actor)
        if method == 'GET':
            if action == 'spaces': return {'spaces': self.backend.spaces(actor)}
            if action == 'roster': return self.backend.roster(actor, q.get('workspace', [''])[0])
            if action == 'sync': return self.backend.pull_incremental(actor, q.get('workspace', [''])[0], int(q.get('cursor', ['0'])[0]), q.get('epoch', [''])[0])
            if action == 'mfa':return mfa.status(actor)
            if action == 'deletion':
                value=lifecycle.deletion_status(actor)
                value['google_reauth_available']=bool(value['google_linked'] and self.google.web_enabled)
                return value
            if action == 'entitlements':
                with self.backend.connect() as db: return entitlements.resolve(db, actor['id'], int(self.backend.clock()))
            if action == 'devices':
                result = self.backend.list_devices(actor, '')
                for device in result['devices']:
                    device['current'] = device['id'] == actor['device_id']
                return result
            if action == 'support': return self.support.list(actor)
            if action == 'thread': return self.support.read(actor, q.get('id', [''])[0])
        elif method == 'POST':
            if action == 'sync': return self.backend.batch(actor, b.get('workspace_id'), b.get('operations'))
            if action == 'family': return self.backend.family(actor, b)
            if action == 'invitations/accept': return self.backend.accept(actor, b)
            if action == 'staff/enrollment':
                from .owner_enrollment import OwnerEnrollment
                if b.get('owner'): return OwnerEnrollment(self.backend).begin(actor, b.get('invitation'), b.get('password'))
                return self.control.prepare_enrollment(actor, b.get('invitation'), b.get('password'))
            if action == 'staff/confirm':
                from .owner_enrollment import OwnerEnrollment
                if b.get('owner'): return OwnerEnrollment(self.backend).finish(actor, b.get('enrollment'), b.get('code'))
                return self.control.finish_enrollment(actor, b.get('enrollment'), b.get('code'))
            if action == 'transfer':return lifecycle.transfer(actor,b.get('workspace_id'),b.get('user_id'),b.get('password'), b.get('reauth_token'), b.get('code'))
            if action == 'accept-transfer':return lifecycle.accept_transfer(actor,b.get('transfer_id'),b.get('password'), b.get('reauth_token'), b.get('code'))
            if action == 'mfa/begin':return mfa.begin(actor,b.get('password'))
            if action == 'mfa/enable':return mfa.enable(actor,b.get('password'),b.get('enrollment'),b.get('code'))
            if action == 'mfa/disable':return mfa.disable(actor,b.get('password'),b.get('code'))
            if action == 'deletion': return lifecycle.request_deletion(actor, b.get('password'), b.get('confirmation'), b.get('reauth_token'), b.get('code'))
            if action == 'cancel-deletion': return lifecycle.cancel_deletion(actor, b.get('password'), b.get('reauth_token'), b.get('code'))
            if action == 'close-family': return lifecycle.close_family(actor, b.get('workspace_id'), b.get('revision'), b.get('password'), b.get('confirmation'), b.get('reauth_token'), b.get('code'))
            if action == 'email': return lifecycle.change_email(actor, b.get('email'), b.get('password'))
            if action == 'confirm-email': return lifecycle.confirm_email(actor, b.get('code'), b.get('password'))
            if action == 'password': return self.backend.password(actor, b.get('old_password'), b.get('new_password'))
            if action == 'devices/revoke': return self.backend.revoke_device(actor, b.get('device_id'), b.get('password'))
            if action == 'logout-all': return self.backend.revoke_all(actor, b.get('password'))
            if action == 'support': return self.support.create(actor, b.get('category'), b.get('subject'), b.get('message'))
            if action == 'support/reply': return self.support.reply(actor, b.get('ticket_id'), b.get('message'), b.get('state', 'open'))
        raise Failure('not_found', 404)

    def app_asset(self, path, headers, *, telegram=False):
        """An explicit static allowlist; no API, cookie or user data is cached."""
        import mimetypes
        root = ASSETS / 'app'
        relative = 'index.html' if path in ('/app', '/app/') else ('sw.js' if path == '/app/sw.js' else path[len('/app/assets/'):])
        require(relative in APP_ASSETS and (root / relative).is_file(), 'not_found', 404)
        mime = {'.js': 'text/javascript', '.mjs': 'text/javascript', '.webmanifest': 'application/manifest+json', '.json': 'application/json'}.get(Path(relative).suffix, mimetypes.guess_type(relative)[0] or 'application/octet-stream')
        result = dict(headers)
        # Telegram WebA and WebK frame the Mini App from the same HTTPS origin.
        frame_ancestors = 'https://web.telegram.org' if telegram and relative == 'index.html' else "'none'"
        result.update({'Content-Type': mime, 'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow',
                       'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors " + frame_ancestors})
        result['Content-Security-Policy'] = result['Content-Security-Policy'].replace("form-action 'self'", "form-action 'self' " + self.staff)
        # Cross-origin same-site form handoff must carry the exact site Origin.
        # no-referrer serializes that Origin as null in Chromium; retain origin
        # only, never a path/query, for the app document.
        if relative == 'index.html': result['Referrer-Policy'] = 'strict-origin'
        if relative == 'sw.js': result['Service-Worker-Allowed'] = '/app'
        raw = (root / relative).read_bytes()
        if relative == 'index.html' and path in ('/app', '/app/'):
            attributes = ' data-telegram-mini="true"' if telegram else ''
            if self.settings.telegram_pilot_audience == 'open' and self.settings.telegram_pilot_ready():
                from .telegram_pilot import OPEN_APP_START

                bot = escape(self.settings.telegram_pilot_bot, quote=True)
                attributes += f' data-telegram-reopen="https://t.me/{bot}?start={OPEN_APP_START}"'
            raw = raw.replace(b'<html lang="ru">', f'<html lang="ru"{attributes}>'.encode(), 1)
        return raw, list(result.items())


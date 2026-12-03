"""Explicit configuration; no cloud SDK, metadata lookup or implicit credentials."""
from dataclasses import dataclass, field
import ipaddress
import os
import re
from cryptography.fernet import Fernet

@dataclass(frozen=True)
class Settings:
    database_url: str
    email_queue_key: str
    rate_limit_key: str
    smtp_host: str
    smtp_port: int
    smtp_tls: str
    smtp_username: str
    smtp_password: str
    email_from: str
    trusted_proxy_cidrs: str = '172.30.30.0/24'
    require_https: bool = True
    pool_size: int = 4
    site_origin: str = 'https://getuladim.space'
    control_origin: str = 'https://control.getuladim.space'
    google_client_id: str = ''
    google_client_secret: str = ''
    google_android_client_ids: tuple[str, ...] = ()
    native_download_dir: str = ''
    native_publish_dir: str = ''
    registration_mode: str = 'closed'
    registration_allowlist: tuple[str, ...] = ()
    account_erasure_ledger: str = ''
    account_erasure_ack_socket: str = ''
    record_erasure_ledger: str = ''
    record_erasure_ack_socket: str = ''
    record_erasure_required: bool = False
    telegram_pilot_enabled: bool = False
    telegram_pilot_bot: str = ''
    telegram_pilot_bot_id: int = 0
    telegram_pilot_allowlist: tuple[str, ...] = ()
    telegram_login_client_id: str = ''
    telegram_login_client_secret: str = field(default='', repr=False)
    telegram_login_preview_user_id: str = ''
    telegram_pilot_audience: str = 'allowlist'

    def telegram_available(self, user_id):
        return self.telegram_pilot_ready() and bool(user_id) and (
            self.telegram_pilot_audience == 'open' or user_id in self.telegram_pilot_allowlist)

    def telegram_pilot_ready(self):
        return bool(self.telegram_pilot_enabled and self.telegram_pilot_bot
                    and self.telegram_pilot_bot_id
                    and (self.telegram_pilot_audience == 'open' or self.telegram_pilot_allowlist))

    @classmethod
    def load(cls, env=None):
        e = os.environ if env is None else env
        if e.get('REQUIRE_HTTPS','true') not in ('true','false'):raise ValueError('Invalid REQUIRE_HTTPS')
        if e.get('RECORD_ERASURE_REQUIRED','false') not in ('true','false'):raise ValueError('Invalid RECORD_ERASURE_REQUIRED')
        if e.get('TELEGRAM_PILOT_ENABLED','false') not in ('true','false'):
            raise ValueError('Invalid TELEGRAM_PILOT_ENABLED')
        bot_id=e.get('TELEGRAM_PILOT_BOT_ID','')
        if bot_id and (not re.fullmatch(r'[1-9][0-9]{0,15}', bot_id) or int(bot_id) >= 2**52):
            raise ValueError('Invalid TELEGRAM_PILOT_BOT_ID')
        def required(name):
            value = e.get(name, '')
            if not value.strip(): raise ValueError('Missing configuration: '+name)
            return value
        value = cls(database_url=required('DATABASE_URL'), email_queue_key=required('EMAIL_QUEUE_KEY'),
            rate_limit_key=required('RATE_LIMIT_KEY'), smtp_host=required('SMTP_HOST'),
            smtp_port=int(e.get('SMTP_PORT','587')), smtp_tls=e.get('SMTP_TLS','starttls'),
            smtp_username=e.get('SMTP_USERNAME',''), smtp_password=e.get('SMTP_PASSWORD',''),
            email_from=required('EMAIL_FROM'), trusted_proxy_cidrs=e.get('TRUSTED_PROXY_CIDRS','172.30.30.0/24'),
            require_https=e.get('REQUIRE_HTTPS','true')=='true', pool_size=int(e.get('DB_POOL_SIZE','4')),
            site_origin=e.get('SITE_ORIGIN','https://getuladim.space'),
            control_origin=e.get('CONTROL_ORIGIN','https://control.getuladim.space'),
            google_client_id=e.get('GOOGLE_OAUTH_CLIENT_ID',''),
            google_client_secret=e.get('GOOGLE_OAUTH_CLIENT_SECRET',''),
            google_android_client_ids=tuple(v.strip() for v in e.get('GOOGLE_OAUTH_ANDROID_CLIENT_IDS','').split(',') if v.strip()),
            native_download_dir=e.get('NATIVE_DOWNLOAD_DIR',''),
            native_publish_dir=e.get('NATIVE_PUBLISH_DIR',''),
            registration_mode=e.get('REGISTRATION_MODE','closed'),
            account_erasure_ledger=e.get('ACCOUNT_ERASURE_LEDGER',''),
            account_erasure_ack_socket=e.get('ACCOUNT_ERASURE_ACK_SOCKET',''),
            record_erasure_ledger=e.get('RECORD_ERASURE_LEDGER',''),
            record_erasure_ack_socket=e.get('RECORD_ERASURE_ACK_SOCKET',''),
            record_erasure_required=e.get('RECORD_ERASURE_REQUIRED','false')=='true',
            telegram_pilot_enabled=e.get('TELEGRAM_PILOT_ENABLED','false')=='true',
            telegram_pilot_bot=e.get('TELEGRAM_PILOT_BOT','').strip().lower(),
            telegram_pilot_bot_id=int(bot_id or '0'),
            telegram_pilot_allowlist=tuple(v.strip() for v in e.get('TELEGRAM_PILOT_ALLOWLIST','').split(',') if v.strip()),
            telegram_pilot_audience=e.get('TELEGRAM_PILOT_AUDIENCE','allowlist'),
            telegram_login_client_id=e.get('TELEGRAM_LOGIN_CLIENT_ID',''),
            telegram_login_client_secret=e.get('TELEGRAM_LOGIN_CLIENT_SECRET',''),
            telegram_login_preview_user_id=e.get('TELEGRAM_LOGIN_PREVIEW_USER_ID',''),
            registration_allowlist=tuple(v.strip().casefold() for v in e.get('REGISTRATION_ALLOWLIST','').split(',') if v.strip()))
        from urllib.parse import urlsplit
        for origin in (value.site_origin,value.control_origin):
            parsed=urlsplit(origin)
            if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment or parsed.netloc!=parsed.hostname:
                raise ValueError('Web origins must be bare HTTPS hostnames')
        if value.site_origin==value.control_origin:raise ValueError('Control requires a separate origin')
        if value.google_client_id and not re.fullmatch(r'[a-zA-Z0-9_-]{8,200}\.apps\.googleusercontent\.com', value.google_client_id):
            raise ValueError('Invalid GOOGLE_OAUTH_CLIENT_ID')
        if value.google_client_secret and not value.google_client_id:
            raise ValueError('Google OAuth secret requires client ID')
        if (len(value.google_android_client_ids) > 8
                or len(set(value.google_android_client_ids)) != len(value.google_android_client_ids)
                or any(not re.fullmatch(r'[a-zA-Z0-9_-]{8,200}\.apps\.googleusercontent\.com', v) for v in value.google_android_client_ids)):
            raise ValueError('GOOGLE_OAUTH_ANDROID_CLIENT_IDS requires up to eight exact client IDs')
        if value.google_android_client_ids and (not value.google_client_id or value.google_client_id in value.google_android_client_ids):
            raise ValueError('Android OAuth clients require a distinct Web client ID')
        if value.native_download_dir:
            from .native_download import safe_root
            if not safe_root(value.native_download_dir): raise ValueError('NATIVE_DOWNLOAD_DIR requires a normalized absolute cache directory')
        if value.native_publish_dir:
            from .native_download import safe_root
            if not safe_root(value.native_publish_dir) or value.native_publish_dir == value.native_download_dir:
                raise ValueError('NATIVE_PUBLISH_DIR requires a separate normalized absolute private directory')
        if bool(value.record_erasure_ledger) != bool(value.record_erasure_ack_socket) or value.record_erasure_required and not value.record_erasure_ledger:
            raise ValueError('Record erasure requires its independent journal and root ACK socket')
        if value.record_erasure_ledger:
            from .native_download import safe_root
            if (not safe_root(value.record_erasure_ledger) or not safe_root(value.record_erasure_ack_socket)
                    or value.record_erasure_ledger==value.account_erasure_ledger
                    or value.record_erasure_ack_socket==value.account_erasure_ack_socket):
                raise ValueError('Record erasure paths must be separate from account erasure')
        if value.telegram_pilot_bot and not re.fullmatch(r'[a-z][a-z0-9_]{1,28}bot', value.telegram_pilot_bot):
            raise ValueError('TELEGRAM_PILOT_BOT requires a Telegram bot username without @')
        if value.telegram_pilot_audience not in ('allowlist', 'open'):
            raise ValueError('TELEGRAM_PILOT_AUDIENCE must be allowlist or open')
        if any(not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', uid) for uid in value.telegram_pilot_allowlist):
            raise ValueError('TELEGRAM_PILOT_ALLOWLIST requires exact account UUIDs')
        if (bool(value.telegram_login_client_id) != bool(value.telegram_login_client_secret)
                or value.telegram_login_client_id and not re.fullmatch(r'[0-9]{5,20}', value.telegram_login_client_id)
                or value.telegram_login_client_secret and not re.fullmatch(r'[A-Za-z0-9_-]{16,256}',value.telegram_login_client_secret)):
            raise ValueError('Telegram Login requires separate OIDC client credentials')
        preview = value.telegram_login_preview_user_id
        if preview and (not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', preview)
                        or preview == '00000000-0000-0000-0000-000000000000'
                        or not value.telegram_login_client_id):
            raise ValueError('Telegram Login preview requires an exact account UUID and OIDC credentials')
        if value.registration_mode not in ('closed','open'): raise ValueError('Invalid REGISTRATION_MODE')
        if any(len(v)>254 or not re.fullmatch(r'[^\s@,]+@[^\s@,]+\.[^\s@,]+',v) or '*' in v for v in value.registration_allowlist):
            raise ValueError('REGISTRATION_ALLOWLIST requires exact email addresses')
        if not value.database_url.startswith(('postgresql://','postgres://')): raise ValueError('PostgreSQL DATABASE_URL required')
        Fernet(value.email_queue_key.encode())
        if len(value.rate_limit_key)<32: raise ValueError('RATE_LIMIT_KEY must contain at least 32 characters')
        if not 1<=value.pool_size<=8 or not 1<=value.smtp_port<=65535: raise ValueError('Invalid resource limits')
        if value.smtp_tls not in ('starttls','ssl','none'): raise ValueError('SMTP_TLS must be starttls or ssl')
        if value.smtp_tls=='none' and value.smtp_host not in ('localhost','127.0.0.1','mailpit'): raise ValueError('Unencrypted SMTP is restricted to isolated local development')
        if '\r' in value.email_from or '\n' in value.email_from or '@' not in value.email_from: raise ValueError('Invalid EMAIL_FROM')
        for cidr in value.trusted_proxy_cidrs.split(','): ipaddress.ip_network(cidr.strip())
        return value

"""One-time, bot-bound Telegram launch proofs for previously paired customers."""
import base64
import binascii
import hashlib
import json
import re
import secrets
from urllib.parse import parse_qsl

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .service import Failure, require, token_hash
from .telegram_pilot import TelegramPilot, positive_id

# Telegram's production key at core.telegram.org/bots/webapps#validating-data-for-third-party-use.
# The API never needs the worker's Bot API token or Telegram's test key.
TELEGRAM_PUBLIC_KEY = Ed25519PublicKey.from_public_bytes(bytes.fromhex(
    'e7bf03a2fa4602af4580703d88dda5bb59f32ed8b02a56c187fe7d34caed242d'))
PROOF_SECONDS = 300
CLOCK_SKEW_SECONDS = 30
SESSION_SECONDS = 3600
SESSION_TOKEN = re.compile(r'tm_[A-Za-z0-9_-]{43}')


def verify_launch(raw, bot_id, now):
    invalid = 'telegram_mini_invalid'
    require(isinstance(raw, str) and 0 < len(raw) <= 16384 and raw.isascii(), invalid, 401)
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True, errors='strict', max_num_fields=40)
        fields = dict(pairs)
        require(len(fields) == len(pairs) and all(re.fullmatch(r'[A-Za-z0-9_]+', key)
                and '\n' not in value and '\r' not in value for key, value in pairs), invalid, 401)
        signature = fields.pop('signature')
        fields.pop('hash', None)  # Not signed by Ed25519, and never an identity or replay key.
        require(re.fullmatch(r'[A-Za-z0-9_-]{86}(?:==)?', signature), invalid, 401)
        signed = (f'{bot_id}:WebAppData\n' + '\n'.join(f'{key}={fields[key]}' for key in sorted(fields))).encode()
        TELEGRAM_PUBLIC_KEY.verify(base64.urlsafe_b64decode(signature.rstrip('=') + '=='), signed)
        require(re.fullmatch(r'[0-9]{1,12}', fields['auth_date']), invalid, 401)
        issued = int(fields['auth_date'])
        require(now - PROOF_SECONDS <= issued <= now + CLOCK_SKEW_SECONDS, invalid, 401)
        user = json.loads(fields['user'])
        require(isinstance(user, dict) and positive_id(user.get('id'))
                and user.get('is_bot', False) is False, invalid, 401)
        return user['id'], issued, hashlib.sha256(signed).hexdigest()
    except (InvalidSignature, ValueError, UnicodeError, KeyError, binascii.Error, RecursionError):
        raise Failure(invalid, 401) from None


def exchange(backend, settings, raw, agent):
    require(settings.telegram_pilot_ready(), 'not_found', 404)
    sender, issued, digest = verify_launch(raw, settings.telegram_pilot_bot_id, int(backend.clock()))
    pilot = TelegramPilot(backend, settings)
    with backend.transaction() as db:
        now = int(backend.clock())
        require(issued >= now - PROOF_SECONDS, 'telegram_mini_invalid', 401)
        link = pilot._link_for_sender(db, sender)
        require(link and pilot.active_chat_actor(db, link), 'telegram_mini_unlinked', 403)
        require(issued >= link['linked_at'], 'telegram_mini_invalid', 401)
        # Transactions serialize with link confirmation, unlink, and other exchanges.
        # Receipts survive logout and unlink for at least as long as a proof is fresh.
        db.execute('DELETE FROM web_sessions WHERE hash IN '
                   '(SELECT session_hash FROM telegram_mini_launches WHERE expires_at<=?)', (now,))
        db.execute('DELETE FROM telegram_mini_launches WHERE expires_at<=?', (now,))
        require(not db.execute('SELECT 1 FROM telegram_mini_launches WHERE digest=?', (digest,)).fetchone(),
                'telegram_mini_replayed', 409)
        token = 'tm_' + secrets.token_urlsafe(32)
        session_hash = token_hash(token)
        expires = now + SESSION_SECONDS
        db.execute('INSERT INTO web_sessions VALUES(?,?,?,?,?,?,?)',
                   (session_hash, link['user_id'], link['device_id'], now, now, expires, token_hash(agent)))
        db.execute('INSERT INTO telegram_mini_launches(digest,session_hash,user_id,expires_at) VALUES(?,?,?,?)',
                   (digest, session_hash, link['user_id'], expires))
    return token

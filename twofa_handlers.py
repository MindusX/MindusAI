"""
twofa_handlers.py - Logique métier 2FA (TOTP RFC 6238, compatible Google Authenticator).

100 % local : aucune API externe, uniquement la bibliothèque standard
(hmac, hashlib, base64, secrets) + `cryptography` (déjà dans requirements.txt)
pour chiffrer le secret au repos + `qrcode` (optionnel) pour le QR code.
"""

import base64
import hashlib
import hmac
import io
import json
import logging
import secrets
import struct
import time
from datetime import datetime, timedelta
from typing import List, Optional, Tuple
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app
from werkzeug.security import check_password_hash, generate_password_hash

from models_core import db, User
from twofa_models import UserTwoFactor

logger = logging.getLogger(__name__)

# ------------------------------------------------------------
# Paramètres TOTP (standards Google Authenticator)
# ------------------------------------------------------------
TOTP_DIGITS = 6
TOTP_PERIOD = 30          # secondes
TOTP_WINDOW = 1           # tolérance ±1 période (décalage d'horloge)
ISSUER = 'Mindus Forge'

BACKUP_CODES_COUNT = 10
MAX_FAILED_ATTEMPTS = 5
LOCK_MINUTES = 5


# ============================================================
# CHIFFREMENT DU SECRET
# ============================================================

def _fernet() -> Fernet:
    """Clé Fernet dérivée de SECRET_KEY (stable tant que SECRET_KEY ne change pas)."""
    base = (current_app.config.get('SECRET_KEY') or 'dev-key-change-in-production').encode()
    key = base64.urlsafe_b64encode(hashlib.sha256(b'mindus-2fa|' + base).digest())
    return Fernet(key)


def _encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def _decrypt(value: str) -> Optional[str]:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except (InvalidToken, ValueError):
        logger.error("2FA: impossible de déchiffrer le secret (SECRET_KEY modifiée ?)")
        return None


# ============================================================
# TOTP
# ============================================================

def generate_secret() -> str:
    """Secret base32 de 160 bits (32 caractères) — format attendu par Google Authenticator."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip('=')


def _hotp(secret_b32: str, counter: int) -> str:
    padded = secret_b32 + '=' * (-len(secret_b32) % 8)
    key = base64.b32decode(padded, casefold=True)
    digest = hmac.new(key, struct.pack('>Q', counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** TOTP_DIGITS)
    return str(code).zfill(TOTP_DIGITS)


def _current_step() -> int:
    return int(time.time() // TOTP_PERIOD)


def verify_totp(secret_b32: str, code: str, last_used_step: int = 0) -> Optional[int]:
    """
    Vérifie un code TOTP. Retourne le time-step accepté, ou None.
    Refuse tout step <= last_used_step (anti-rejeu).
    """
    code = (code or '').strip().replace(' ', '')
    if not (code.isdigit() and len(code) == TOTP_DIGITS):
        return None
    now = _current_step()
    for delta in range(-TOTP_WINDOW, TOTP_WINDOW + 1):
        step = now + delta
        if step <= (last_used_step or 0):
            continue
        if hmac.compare_digest(_hotp(secret_b32, step), code):
            return step
    return None


def build_otpauth_uri(secret_b32: str, account: str) -> str:
    label = quote(f'{ISSUER}:{account}')
    return (
        f'otpauth://totp/{label}?secret={secret_b32}'
        f'&issuer={quote(ISSUER)}&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD}'
    )


def make_qr_svg(data: str) -> Optional[str]:
    """QR code en SVG généré localement. Retourne None si la lib `qrcode` est absente."""
    try:
        import qrcode
        import qrcode.image.svg
        img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
        buf = io.BytesIO()
        img.save(buf)
        return buf.getvalue().decode('utf-8')
    except Exception as e:
        logger.warning(f"2FA: QR code indisponible ({e}) — saisie manuelle de la clé uniquement")
        return None


# ============================================================
# CODES DE SECOURS
# ============================================================

def _generate_backup_codes() -> Tuple[List[str], List[str]]:
    """Retourne (codes_en_clair, codes_hachés). Format XXXXX-XXXXX."""
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    plain, hashed = [], []
    for _ in range(BACKUP_CODES_COUNT):
        raw = ''.join(secrets.choice(alphabet) for _ in range(10))
        code = f'{raw[:5]}-{raw[5:]}'
        plain.append(code)
        hashed.append(generate_password_hash(raw))
    return plain, hashed


def _normalize_backup(code: str) -> str:
    return (code or '').upper().replace('-', '').replace(' ', '').strip()


# ============================================================
# ÉTAT / LECTURE
# ============================================================

def get_record(user_id: int) -> Optional[UserTwoFactor]:
    return UserTwoFactor.query.filter_by(user_id=user_id).first()


def is_2fa_enabled(user_id: int) -> bool:
    try:
        rec = get_record(user_id)
        return bool(rec and rec.is_enabled)
    except Exception as e:
        db.session.rollback()
        logger.error(f"2FA: erreur lecture statut user {user_id}: {e}")
        return False


def get_status(user_id: int) -> dict:
    rec = get_record(user_id)
    if not rec or not rec.is_enabled:
        return {'enabled': False, 'backup_codes_left': 0}
    try:
        left = len(json.loads(rec.backup_codes_json or '[]'))
    except Exception:
        left = 0
    return {
        'enabled': True,
        'backup_codes_left': left,
        'enabled_at': rec.enabled_at.isoformat() if rec.enabled_at else None,
    }


# ============================================================
# ACTIVATION
# ============================================================

def begin_setup(user: User) -> dict:
    """Génère (ou régénère) un secret non activé et retourne les infos d'enrôlement."""
    rec = get_record(user.id)
    if rec and rec.is_enabled:
        raise ValueError('already_enabled')

    secret = generate_secret()
    if rec:
        rec.secret_encrypted = _encrypt(secret)
        rec.failed_attempts = 0
        rec.locked_until = None
        rec.last_used_step = 0
    else:
        rec = UserTwoFactor(user_id=user.id, secret_encrypted=_encrypt(secret), is_enabled=False)
        db.session.add(rec)
    db.session.commit()

    account = user.custom_email or user.email or user.username or f'user{user.id}'
    uri = build_otpauth_uri(secret, account)
    return {'secret': secret, 'otpauth_uri': uri, 'qr_svg': make_qr_svg(uri), 'account': account}


def confirm_setup(user_id: int, code: str) -> Tuple[bool, Optional[str], Optional[List[str]]]:
    """Valide le 1er code et active le 2FA. Retourne (ok, erreur, codes_de_secours)."""
    rec = get_record(user_id)
    if not rec:
        return False, 'not_started', None
    if rec.is_enabled:
        return False, 'already_enabled', None

    locked = _check_lock(rec)
    if locked:
        return False, locked, None

    secret = _decrypt(rec.secret_encrypted)
    if not secret:
        return False, 'server_error', None

    step = verify_totp(secret, code, rec.last_used_step or 0)
    if step is None:
        _register_failure(rec)
        return False, 'invalid_code', None

    plain, hashed = _generate_backup_codes()
    rec.is_enabled = True
    rec.enabled_at = datetime.utcnow()
    rec.last_used_step = step
    rec.backup_codes_json = json.dumps(hashed)
    rec.failed_attempts = 0
    rec.locked_until = None
    db.session.commit()
    logger.info(f"🔐 2FA activé pour user {user_id}")
    return True, None, plain


# ============================================================
# VÉRIFICATION (connexion / désactivation)
# ============================================================

def _check_lock(rec: UserTwoFactor) -> Optional[str]:
    if rec.locked_until and rec.locked_until > datetime.utcnow():
        return 'locked'
    return None


def _register_failure(rec: UserTwoFactor) -> None:
    rec.failed_attempts = (rec.failed_attempts or 0) + 1
    if rec.failed_attempts >= MAX_FAILED_ATTEMPTS:
        rec.locked_until = datetime.utcnow() + timedelta(minutes=LOCK_MINUTES)
        rec.failed_attempts = 0
        logger.warning(f"🔒 2FA: verrouillage temporaire user {rec.user_id}")
    db.session.commit()


def verify_login_code(user_id: int, code: str) -> Tuple[bool, Optional[str]]:
    """
    Vérifie un code TOTP **ou** un code de secours (consommé à l'usage).
    Retourne (ok, erreur) avec erreur ∈ {None, 'invalid_code', 'locked', 'not_enabled', 'server_error'}.
    """
    rec = get_record(user_id)
    if not rec or not rec.is_enabled:
        return False, 'not_enabled'

    if _check_lock(rec):
        return False, 'locked'

    code = (code or '').strip()
    if not code:
        return False, 'invalid_code'

    # 1) TOTP (6 chiffres)
    compact = code.replace(' ', '')
    if compact.isdigit() and len(compact) == TOTP_DIGITS:
        secret = _decrypt(rec.secret_encrypted)
        if not secret:
            return False, 'server_error'
        step = verify_totp(secret, compact, rec.last_used_step or 0)
        if step is not None:
            rec.last_used_step = step
            rec.failed_attempts = 0
            rec.locked_until = None
            db.session.commit()
            return True, None
        _register_failure(rec)
        return False, 'invalid_code'

    # 2) Code de secours
    normalized = _normalize_backup(code)
    if len(normalized) == 10:
        try:
            hashes = json.loads(rec.backup_codes_json or '[]')
        except Exception:
            hashes = []
        for h in hashes:
            if check_password_hash(h, normalized):
                hashes.remove(h)
                rec.backup_codes_json = json.dumps(hashes)
                rec.failed_attempts = 0
                rec.locked_until = None
                db.session.commit()
                logger.info(f"🔐 2FA: code de secours utilisé par user {user_id} ({len(hashes)} restants)")
                return True, None
        _register_failure(rec)
        return False, 'invalid_code'

    _register_failure(rec)
    return False, 'invalid_code'


def disable_2fa(user_id: int, code: str) -> Tuple[bool, Optional[str]]:
    """Désactive le 2FA après vérification d'un code valide."""
    ok, err = verify_login_code(user_id, code)
    if not ok:
        return False, err
    rec = get_record(user_id)
    if rec:
        db.session.delete(rec)
        db.session.commit()
    logger.info(f"🔓 2FA désactivé pour user {user_id}")
    return True, None


def regenerate_backup_codes(user_id: int, code: str) -> Tuple[bool, Optional[str], Optional[List[str]]]:
    """Régénère 10 nouveaux codes de secours (invalide les anciens) après vérification d'un code."""
    ok, err = verify_login_code(user_id, code)
    if not ok:
        return False, err, None
    rec = get_record(user_id)
    plain, hashed = _generate_backup_codes()
    rec.backup_codes_json = json.dumps(hashed)
    db.session.commit()
    return True, None, plain

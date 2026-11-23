"""
email_auth.py
=============
Inscription et connexion par E-MAIL + MOT DE PASSE (en plus de GitHub, GitLab, Bitbucket et Indpns).

Routes
------
  POST /auth/email/register   prénom, nom, e-mail, mot de passe, confirmation, acceptation des conditions
  POST /auth/email/login      e-mail + mot de passe
  POST /auth/email/login/verify   code à 6 chiffres reçu par e-mail (2e étape de la connexion)
  POST /auth/email/login/resend   renvoie un nouveau code (30 s d'attente, 5/heure)
  POST /auth/email/login/cancel   abandonne la connexion en attente
  GET  /auth/email/verify     lien reçu par e-mail (confirme l'adresse, donne les crédits d'essai)
  POST /auth/email/resend     renvoie l'e-mail de vérification (utilisateur connecté)
  POST /auth/email/forgot     envoie un lien de réinitialisation (réponse identique que le compte existe ou non)
  GET/POST /auth/email/reset  choisir un nouveau mot de passe depuis le lien

Sécurité
--------
  - Mot de passe stocké uniquement sous forme d'empreinte salée (werkzeug : pbkdf2-sha256). Jamais en clair, jamais journalisé.
  - Verrouillage de 15 min après 5 échecs (en base : valable pour tous les workers) + limites par IP.
  - Message d'erreur unique « e-mail ou mot de passe incorrect » ; temps de réponse égalisé si le compte n'existe pas.
  - Liens de vérification (7 j) et de réinitialisation (1 h, usage unique : invalidé par le changement de mot de passe) signés.
  - Contrôle de l'en-tête Origin + JSON obligatoire (protection contre les requêtes venues d'autres sites).
  - Champ piège (honeypot) contre les robots ; 4 inscriptions/heure et 10/jour par IP.
  - Pas de fusion automatique avec un compte GitHub/GitLab/... portant la même adresse (prise de contrôle impossible).

Appareil de confiance : après un code réussi (case cochée par défaut), un cookie signé HttpOnly « mf_td » (60 jours,
  TRUSTED_DEVICE_DAYS) évite le code aux connexions suivantes sur CET appareil. Un autre appareil / navigateur / navigation privée /
  cookies effacés => code demandé. Un changement de mot de passe invalide tous les appareils de confiance.

Code de confirmation de connexion (comptes e-mail uniquement) :
  e-mail + mot de passe corrects -> AUCUNE session n'est ouverte ; un code à 6 chiffres est envoyé par e-mail, l'utilisateur le
  recopie sur la page, et seulement alors la session est créée. Les comptes GitHub/GitLab/Bitbucket/Indpns ne sont pas concernés.
  Le code n'est jamais stocké en clair : la session (cookie signé) ne contient qu'une empreinte HMAC liée au compte, à son
  dernier login et à son mot de passe -> usage unique, invalidé par un changement de mot de passe. Les essais ratés sont comptés
  en base (failed_login_count) : 5 erreurs = verrouillage 15 min. Désactivable : EMAIL_LOGIN_CODE=0. Sans e-mails configurés
  (mailer.is_configured() faux), la connexion reste directe.

Crédits d'essai : si l'envoi d'e-mails est configuré (voir mailer.py), les 12 crédits gratuits sont donnés APRÈS la vérification
de l'adresse (sinon des comptes jetables pourraient les multiplier). Sans e-mails configurés, ils sont donnés à l'inscription.
"""
import hashlib
import hmac
import logging
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

import mailer

logger = logging.getLogger(__name__)
email_auth_bp = Blueprint('email_auth', __name__)

PLATFORM = 'email'
PASSWORD_MIN = 10
PASSWORD_MAX = 128
MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
VERIFY_MAX_AGE = 7 * 24 * 3600
RESET_MAX_AGE = 3600
LOGIN_CODE_TTL = 600            # le code est valable 10 minutes
LOGIN_CODE_RESEND_WAIT = 30     # secondes entre deux envois
LOGIN_PENDING_KEY = 'email_login_pending'
TRUSTED_COOKIE = 'mf_td'

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
_NAME_RE = re.compile(r"^[^\W\d_](?:[^\W\d_]|[ .'’\-]){0,59}$", re.UNICODE)
_COMMON_PASSWORDS = {
    'password', 'password1', 'password123', '1234567890', '12345678910', 'qwertyuiop', 'azertyuiop', 'motdepasse',
    'motdepasse1', 'iloveyou123', 'abcdefghij', 'azertyazerty', 'qwertyqwerty', '0123456789', '1q2w3e4r5t', 'letmein1234',
    'welcome1234', 'administrator', 'changeme123', 'passw0rd123', '1111111111', '0000000000', 'mindusforge',
}


# ======================================================================
# FONCTIONS PURES (testées sans base de données)
# ======================================================================
def normalize_email(raw: str) -> Optional[str]:
    email = (raw or '').strip().lower()
    if len(email) > 254 or '..' in email or not _EMAIL_RE.match(email):
        return None
    return email


def clean_name(raw: str) -> Optional[str]:
    name = ' '.join((raw or '').split())
    return name if _NAME_RE.match(name) else None


def check_password(password: str, email: str = '', first: str = '', last: str = '') -> Optional[str]:
    """Retourne None si le mot de passe est accepté, sinon un code d'erreur."""
    pw = password or ''
    if len(pw) < PASSWORD_MIN:
        return 'too_short'
    if len(pw) > PASSWORD_MAX:
        return 'too_long'
    low = pw.lower()
    if len(set(low)) <= 2 or low in _COMMON_PASSWORDS:
        return 'too_common'
    local = (email or '').split('@')[0].lower()
    if (len(local) >= 4 and local in low) or low in {(first or '').lower(), (last or '').lower(), (email or '').lower()}:
        return 'too_similar'
    return None


class RateLimiter:
    """Fenêtre glissante en mémoire (par processus). Complète — sans le remplacer — le verrouillage en base."""

    def __init__(self):
        self._hits: Dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_s: int) -> bool:
        now = time.time()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            if len(self._hits) > 20000:                  # garde-fou mémoire
                for k in [k for k, v in self._hits.items() if not v][:5000]:
                    self._hits.pop(k, None)
            return True


LIMITER = RateLimiter()


def client_ip(headers=None, remote_addr: str = '', hops: Optional[int] = None) -> str:
    """IP du client derrière le(s) proxy(s). TRUSTED_PROXY_HOPS = nombre de proxys de confiance (1 sur Render)."""
    headers = headers if headers is not None else request.headers
    remote_addr = remote_addr or (request.remote_addr or '')
    if hops is None:
        try:
            hops = max(0, int(os.environ.get('TRUSTED_PROXY_HOPS', '1')))
        except ValueError:
            hops = 1
    xff = [p.strip() for p in (headers.get('X-Forwarded-For', '') or '').split(',') if p.strip()]
    if hops and len(xff) >= hops:
        return xff[-hops]
    return remote_addr or 'unknown'


def make_token(secret: str, salt: str, payload: dict) -> str:
    return URLSafeTimedSerializer(secret, salt=salt).dumps(payload)


def read_token(secret: str, salt: str, token: str, max_age: int) -> Optional[dict]:
    try:
        data = URLSafeTimedSerializer(secret, salt=salt).loads(token or '', max_age=max_age)
        return data if isinstance(data, dict) else None
    except (BadSignature, SignatureExpired):
        return None


def password_fingerprint(password_hash: str) -> str:
    """Change à chaque changement de mot de passe : un lien de réinitialisation ne sert donc qu'une fois."""
    return hashlib.sha256((password_hash or '').encode()).hexdigest()[:16]


def origin_allowed(origin: str, host: str, extra_allowed: str = '') -> bool:
    if not origin:
        return True                                      # pas de navigateur (ou navigation directe) : le cookie SameSite=Lax protège déjà
    norm = lambda h: (h or '').lower().split(':')[0].removeprefix('www.')
    o = norm(urlparse(origin).hostname or '')
    allowed = {norm(host)} | {norm(x) for x in extra_allowed.split(',') if x.strip()}
    return o in allowed


def verification_required() -> bool:
    """Vérification d'adresse exigée seulement si on PEUT envoyer des e-mails (sinon personne ne pourrait vérifier)."""
    flag = os.environ.get('EMAIL_SIGNUP_REQUIRE_VERIFICATION', '').strip().lower()
    if flag in ('0', 'false', 'no'):
        return False
    return mailer.is_configured()


def login_code_required() -> bool:
    """Code de confirmation à chaque connexion e-mail, si on PEUT envoyer des e-mails. EMAIL_LOGIN_CODE=0 le désactive."""
    flag = os.environ.get('EMAIL_LOGIN_CODE', '').strip().lower()
    if flag in ('0', 'false', 'no', 'off'):
        return False
    return mailer.is_configured()


def login_code_on_signin() -> bool:
    """Code par e-mail à chaque CONNEXION : désactivé (un e-mail n'est envoyé qu'à la création du compte).
    EMAIL_LOGIN_CODE_ON_SIGNIN=1 le réactive."""
    flag = os.environ.get('EMAIL_LOGIN_CODE_ON_SIGNIN', '').strip().lower()
    return flag in ('1', 'true', 'yes', 'on') and login_code_required()


def change_password_for_user(user_id, current: str, new: str, confirm: str):
    """Changement de mot de passe depuis Paramètres. Retourne (ok, message, http_status)."""
    from models import db, User
    current, new, confirm = current or '', new or '', confirm or ''
    if not current or not new:
        return False, 'Please fill all fields', 400
    if new != confirm:
        return False, 'Passwords do not match', 400
    if not LIMITER.allow(f'chpw:{user_id}', 8, 900):
        return False, 'Too many attempts. Try again in a few minutes.', 429
    try:
        user = db.session.get(User, user_id)
        if not user:
            return False, 'User not found', 404
        if not user.password_hash:
            return False, 'This account signs in with an external provider and has no password to change.', 400
        if len(current) > PASSWORD_MAX or not check_password_hash(user.password_hash, current):
            return False, 'Current password is incorrect', 400
        if new == current:
            return False, 'The new password must be different from the current one', 400
        err = check_password(new, user.email or '', user.first_name or '', user.last_name or '')
        if err:
            msgs = {'too_short': f'Password must be at least {PASSWORD_MIN} characters',
                    'too_long': f'Password must be at most {PASSWORD_MAX} characters',
                    'too_common': 'This password is too common. Choose a stronger one.',
                    'too_similar': 'Password is too similar to your name or email address'}
            return False, msgs.get(err, 'Password not accepted'), 400
        user.password_hash = generate_password_hash(new)
        user.failed_login_count = 0
        user.locked_until = None
        db.session.commit()
        logger.info(f"🔑 Mot de passe modifié depuis Paramètres : user_id={user_id}")
        return True, 'Password changed successfully', 200
    except Exception as e:
        db.session.rollback()
        logger.error(f"change_password_for_user: {type(e).__name__}: {e}")
        return False, 'Server error', 500


def generate_login_code() -> str:
    return f"{secrets.randbelow(10 ** 6):06d}"


def login_fingerprint(user) -> str:
    """Change dès que le compte se connecte ou change de mot de passe : un ancien code ne peut plus servir."""
    last = user.last_login.isoformat() if getattr(user, 'last_login', None) else ''
    return f"{last}|{password_fingerprint(user.password_hash or '')}"


def login_code_digest(secret: str, user_id: int, code: str, expires: int, fingerprint: str) -> str:
    msg = f"{user_id}:{code}:{expires}:{fingerprint}".encode('utf-8')
    return hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()


def mask_email(email: str) -> str:
    local, _, domain = (email or '').partition('@')
    if not domain:
        return ''
    return f"{local[:1]}{'*' * max(2, min(len(local) - 1, 6))}@{domain}"


# ======================================================================
# OUTILS DE ROUTES
# ======================================================================
def _secret() -> str:
    return current_app.config['SECRET_KEY']


def _guard() -> Optional[Tuple]:
    if not origin_allowed(request.headers.get('Origin', ''), request.host, os.environ.get('ALLOWED_ORIGINS', '')):
        return jsonify({'success': False, 'error': 'forbidden_origin'}), 403
    if not request.is_json:
        return jsonify({'success': False, 'error': 'json_required'}), 415
    return None


def _err(code: str, status: int = 400, **extra):
    return jsonify({'success': False, 'error': code, **extra}), status


def _base_url() -> str:
    return (current_app.config.get('OAUTH_REDIRECT_BASE') or request.url_root).rstrip('/')


def _dashboard() -> str:
    return current_app.config.get('DASHBOARD_URL', '/dashboard')


def _after_login(user) -> str:
    """Page d'arrivée après connexion : /suspended pour un compte suspendu, sinon le dashboard."""
    try:
        from account_moderation import login_target
        return login_target(user, _dashboard())
    except Exception:
        return _dashboard()


def _find_user(email: str):
    from models import User
    from sqlalchemy import func
    return User.query.filter(func.lower(User.email) == email, User.platform == PLATFORM).first()


_DUMMY_HASH = None


def _burn_time(password: str) -> None:
    """Même durée de calcul que pour un vrai compte : on ne révèle pas si l'adresse existe."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = generate_password_hash(secrets.token_hex(12))
    check_password_hash(_DUMMY_HASH, password or '')


def _unique_username(first: str, last: str, email: str) -> str:
    from models import User
    base = re.sub(r'[^a-z0-9]+', '', f"{first}{last}".lower()) or re.sub(r'[^a-z0-9]+', '', email.split('@')[0]) or 'user'
    base = base[:24]
    for _ in range(8):
        cand = f"{base}{secrets.randbelow(9000) + 1000}"
        if not User.query.filter_by(username=cand).first():
            return cand
    return f"{base}{secrets.token_hex(3)}"


def _login_blocked(user) -> bool:
    """Compte désactivé ET non suspendu -> connexion refusée. Un compte SUSPENDU peut se connecter : il est ensuite
    redirigé vers /suspended (motif + contact). Une suspension arrivée à échéance est levée ici."""
    try:
        from account_moderation import moderation_before_login, suspension_for_login
        moderation_before_login(user)
        if user.is_active is False:
            return suspension_for_login(user) is None
        return False
    except Exception:
        return user.is_active is False


def _start_session(user) -> None:
    """Même session que la connexion OAuth (le reste du site et le garde 2FA s'appuient dessus)."""
    session.clear()
    session['user_id'] = user.id
    session['user_email'] = user.email
    session['user_name'] = user.name or user.username
    session['user_platform'] = PLATFORM
    session['account_platform'] = PLATFORM
    session['user_avatar'] = user.avatar_url or ''
    session['access_token'] = ''
    session['logged_in'] = True
    session['has_custom_email'] = False
    session.permanent = True
    try:
        from settings_handlers import get_default_settings
        for key, value in get_default_settings().items():
            session.setdefault(key, value)
    except Exception:
        pass
    try:
        from payments_handlers import reset_monthly_quotas
        reset_monthly_quotas(user.id)
    except Exception:
        pass
    try:    # plateforme Git connectée de ce compte (aucune pour un nouveau compte e-mail)
        import git_connection
        git_connection.apply_to_session(user)
    except Exception as e:
        logger.warning(f"plateforme Git non synchronisée: {type(e).__name__}")


def _send_verification(user) -> bool:
    if not mailer.is_configured():
        return False
    token = make_token(_secret(), 'email-verify', {'u': user.id, 'e': (user.email or '').lower()})
    return mailer.send_verification_email(user.email, user.first_name or '', f"{_base_url()}/auth/email/verify?token={token}")


def _grant_trial(user_id: int) -> None:
    try:
        import credits_wallet
        credits_wallet.grant_credits(user_id, credits_wallet.plan_credits('free_tier'), 'signup_free',
                                     idem_key=f"signup:{user_id}")
    except Exception as e:
        logger.error(f"essai gratuit non accordé (user {user_id}): {e}")


def _issue_login_code(user) -> bool:
    """Génère un code, l'envoie par e-mail et mémorise son empreinte (pas le code) dans la session. False si l'envoi échoue."""
    code = generate_login_code()
    expires = int(time.time()) + LOGIN_CODE_TTL
    digest = login_code_digest(_secret(), user.id, code, expires, login_fingerprint(user))
    if not mailer.send_login_code_email(user.email, user.first_name or '', code, LOGIN_CODE_TTL // 60,
                                    logo_url=f"{_base_url()}/static/img/mindus-logo.png"):
        return False
    session[LOGIN_PENDING_KEY] = {'u': user.id, 'h': digest, 'x': expires, 's': int(time.time())}
    session.permanent = False
    session.modified = True
    return True


def _trusted_days() -> int:
    try:
        return max(1, min(365, int(os.environ.get('TRUSTED_DEVICE_DAYS', '60'))))
    except ValueError:
        return 60


def _trusted_ok(user) -> bool:
    """Cet appareil a déjà confirmé un code pour CE compte (et le mot de passe n'a pas changé depuis)."""
    token = request.cookies.get(TRUSTED_COOKIE, '')
    if not token:
        return False
    data = read_token(_secret(), 'trusted-device', token, _trusted_days() * 86400)
    return bool(data and data.get('u') == user.id and data.get('f') == password_fingerprint(user.password_hash or ''))


def _set_trusted(resp, user) -> None:
    https = request.is_secure or request.headers.get('X-Forwarded-Proto', '').split(',')[0].strip() == 'https'
    token = make_token(_secret(), 'trusted-device', {'u': user.id, 'f': password_fingerprint(user.password_hash or '')})
    resp.set_cookie(TRUSTED_COOKIE, token, max_age=_trusted_days() * 86400, httponly=True, secure=https,
                    samesite='Lax', path='/')


# ======================================================================
# INSCRIPTION
# ======================================================================
@email_auth_bp.route('/auth/email/register', methods=['POST'])
def register():
    blocked = _guard()
    if blocked:
        return blocked
    data = request.get_json(silent=True) or {}
    if data.get('website'):                              # champ piège rempli : robot
        return jsonify({'success': True, 'redirect': '/'}), 200

    ip = client_ip()
    if not LIMITER.allow(f'reg-h:{ip}', 4, 3600) or not LIMITER.allow(f'reg-d:{ip}', 10, 86400):
        return _err('rate_limited', 429)

    first = clean_name(data.get('first_name'))
    last = clean_name(data.get('last_name'))
    email = normalize_email(data.get('email'))
    password = data.get('password') or ''
    confirm = data.get('confirm_password') or ''

    fields = {}
    if not first:
        fields['first_name'] = 'invalid_name'
    if not last:
        fields['last_name'] = 'invalid_name'
    if not email:
        fields['email'] = 'invalid_email'
    pw_err = check_password(password, email or '', first or '', last or '')
    if pw_err:
        fields['password'] = pw_err
    elif password != confirm:
        fields['confirm_password'] = 'mismatch'
    if not data.get('accept_terms'):
        fields['accept_terms'] = 'required'
    if fields:
        return _err('validation', 400, fields=fields)

    from models import db, User
    from sqlalchemy.exc import IntegrityError
    try:
        from email_registry import is_taken
        if is_taken(email):                              # n'importe quel compte (e-mail, GitHub, GitLab, Bitbucket, Indpns)
            return _err('email_taken', 409, fields={'email': 'email_taken'})

        needs_verification = verification_required()
        user = User(
            email=email, name=f"{first} {last}", first_name=first, last_name=last,
            username=_unique_username(first, last, email), platform=PLATFORM, platform_id=email,
            password_hash=generate_password_hash(password), email_verified=not needs_verification,
            is_active=True, created_at=datetime.utcnow(), last_login=datetime.utcnow(),
        )
        db.session.add(user)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _err('email_taken', 409, fields={'email': 'email_taken'})
    except Exception as e:
        db.session.rollback()
        logger.error(f"register: {type(e).__name__}: {e}")
        return _err('server_error', 500)

    try:
        from payments_handlers import _ensure_subscription_exists
        _ensure_subscription_exists(user.id, initial_credits=(0 if needs_verification else None))
    except Exception as e:
        logger.error(f"register: abonnement non créé pour user {user.id}: {e}")

    if needs_verification and login_code_required():
        # Inscription par e-mail : pas de session ni d'accès au dashboard tant que le code reçu n'est pas saisi.
        session.clear()
        if not _issue_login_code(user):
            logger.error(f"register: code non envoyé (user {user.id}) : vérifier SMTP_* / MAIL_FROM et les logs « mailer: »")
            return _err('code_send_failed', 503, account_created=True)
        return jsonify({'success': True, 'code_required': True, 'email': mask_email(user.email),
                        'expires_in': LOGIN_CODE_TTL, 'resend_in': LOGIN_CODE_RESEND_WAIT}), 200

    mail_sent = _send_verification(user) if needs_verification else False
    _start_session(user)
    logger.info(f"✅ Compte e-mail créé : user_id={user.id} (vérification {'requise' if needs_verification else 'non requise'})")
    return jsonify({'success': True, 'redirect': _dashboard(), 'verification_required': needs_verification,
                    'verification_sent': mail_sent}), 200


# ======================================================================
# CONNEXION
# ======================================================================
@email_auth_bp.route('/auth/email/login', methods=['POST'])
def login():
    blocked = _guard()
    if blocked:
        return blocked
    data = request.get_json(silent=True) or {}
    email = normalize_email(data.get('email'))
    password = data.get('password') or ''
    ip = client_ip()

    if not LIMITER.allow(f'login-ip:{ip}', 15, 900) or (email and not LIMITER.allow(f'login-em:{email}', 10, 900)):
        return _err('rate_limited', 429)
    if not email or not password or len(password) > PASSWORD_MAX:
        _burn_time(password)
        return _err('invalid_credentials', 401)

    from models import db
    try:
        user = _find_user(email)
        if not user or not user.password_hash:
            _burn_time(password)
            return _err('invalid_credentials', 401)

        now = datetime.utcnow()
        if user.locked_until and user.locked_until > now:
            return _err('locked', 429, retry_after=int((user.locked_until - now).total_seconds()))

        if not check_password_hash(user.password_hash, password):
            user.failed_login_count = int(user.failed_login_count or 0) + 1
            if user.failed_login_count >= MAX_FAILED_LOGINS:
                user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                user.failed_login_count = 0
                logger.warning(f"🔒 Compte verrouillé {LOCK_MINUTES} min après {MAX_FAILED_LOGINS} échecs : user_id={user.id}")
            db.session.commit()
            return _err('invalid_credentials', 401)

        if _login_blocked(user):
            return _err('account_disabled', 403)
        # (compte suspendu : la connexion aboutit, puis le garde de modération envoie l'utilisateur sur /suspended)

        # Aucun e-mail à la connexion (code de confirmation désactivé, voir login_code_on_signin()).
        trusted = bool(login_code_on_signin() and user.email_verified and _trusted_ok(user))
        if login_code_on_signin() and not trusted:
            # Mot de passe correct, mais PAS de session tant que le code reçu par e-mail n'est pas saisi.
            # Le compteur d'échecs n'est pas remis à zéro ici : il compte aussi les mauvais codes.
            session.clear()
            if not _issue_login_code(user):
                return _err('code_send_failed', 503)
            return jsonify({'success': True, 'code_required': True, 'email': mask_email(user.email),
                            'expires_in': LOGIN_CODE_TTL, 'resend_in': LOGIN_CODE_RESEND_WAIT}), 200

        user.failed_login_count = 0
        user.locked_until = None
        user.last_login = now
        db.session.commit()
        _start_session(user)
        resp = jsonify({'success': True, 'redirect': _after_login(user),
                        'verification_required': bool(user.email_verified is False and verification_required())})
        if trusted:
            _set_trusted(resp, user)                     # appareil connu : pas de code, et on prolonge la confiance
        return resp, 200
    except Exception as e:
        db.session.rollback()
        logger.error(f"login: {type(e).__name__}: {e}")
        return _err('server_error', 500)


# ======================================================================
# CODE DE CONFIRMATION DE CONNEXION (2e étape)
# ======================================================================
def _pending_user():
    """(pending, user) de la connexion en attente, ou (None, None)."""
    pending = session.get(LOGIN_PENDING_KEY)
    if not isinstance(pending, dict) or not str(pending.get('u', '')).isdigit():
        return None, None
    from models import db, User
    user = db.session.get(User, int(pending['u']))
    if not user or user.platform != PLATFORM or not user.password_hash or _login_blocked(user):
        return None, None
    return pending, user


@email_auth_bp.route('/auth/email/login/verify', methods=['POST'])
def login_verify():
    blocked = _guard()
    if blocked:
        return blocked
    if not LIMITER.allow(f'code-ip:{client_ip()}', 20, 900):
        return _err('rate_limited', 429)
    pending, user = _pending_user()
    if not user:
        session.pop(LOGIN_PENDING_KEY, None)
        return _err('code_expired', 400)

    now = datetime.utcnow()
    if int(time.time()) > int(pending.get('x', 0)):
        session.pop(LOGIN_PENDING_KEY, None)
        return _err('code_expired', 400)
    if user.locked_until and user.locked_until > now:
        return _err('locked', 429, retry_after=int((user.locked_until - now).total_seconds()))

    code = re.sub(r'\s+', '', str((request.get_json(silent=True) or {}).get('code', '')))
    if not (code.isdigit() and len(code) == 6):
        return _err('invalid_code', 400)

    from models import db
    expected = login_code_digest(_secret(), user.id, code, int(pending['x']), login_fingerprint(user))
    try:
        if not hmac.compare_digest(expected, str(pending.get('h', ''))):
            user.failed_login_count = int(user.failed_login_count or 0) + 1
            if user.failed_login_count >= MAX_FAILED_LOGINS:
                user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                user.failed_login_count = 0
                session.pop(LOGIN_PENDING_KEY, None)
                db.session.commit()
                logger.warning(f"🔒 Compte verrouillé {LOCK_MINUTES} min (codes de connexion erronés) : user_id={user.id}")
                return _err('locked', 429, retry_after=LOCK_MINUTES * 60)
            db.session.commit()
            return _err('invalid_code', 400)

        was_verified = bool(user.email_verified)
        user.email_verified = True                       # recevoir le code prouve que l'adresse est la sienne
        user.failed_login_count = 0
        user.locked_until = None
        user.last_login = now                            # change l'empreinte : ce code ne peut plus resservir
        db.session.commit()
        if not was_verified:
            _grant_trial(user.id)
        _start_session(user)                             # efface aussi l'état « en attente »
        logger.info(f"✅ Connexion confirmée par code : user_id={user.id}")
        resp = jsonify({'success': True, 'redirect': _after_login(user), 'verification_required': False})
        if (request.get_json(silent=True) or {}).get('trust', True):
            _set_trusted(resp, user)                     # « ne plus demander sur cet appareil »
        return resp, 200
    except Exception as e:
        db.session.rollback()
        logger.error(f"login_verify: {type(e).__name__}: {e}")
        return _err('server_error', 500)


@email_auth_bp.route('/auth/email/login/resend', methods=['POST'])
def login_resend():
    blocked = _guard()
    if blocked:
        return blocked
    pending, user = _pending_user()
    if not user:
        session.pop(LOGIN_PENDING_KEY, None)
        return _err('code_expired', 400)
    wait = LOGIN_CODE_RESEND_WAIT - (int(time.time()) - int(pending.get('s', 0)))
    if wait > 0:
        return _err('resend_wait', 429, retry_after=wait)
    if not LIMITER.allow(f'code-resend:{user.id}', 5, 3600) or not LIMITER.allow(f'code-resend-ip:{client_ip()}', 10, 3600):
        return _err('rate_limited', 429)
    if not _issue_login_code(user):
        return _err('code_send_failed', 503)
    return jsonify({'success': True, 'expires_in': LOGIN_CODE_TTL, 'resend_in': LOGIN_CODE_RESEND_WAIT}), 200


@email_auth_bp.route('/auth/email/login/cancel', methods=['POST'])
def login_cancel():
    blocked = _guard()
    if blocked:
        return blocked
    session.pop(LOGIN_PENDING_KEY, None)
    return jsonify({'success': True}), 200


# ======================================================================
# VÉRIFICATION D'ADRESSE
# ======================================================================
@email_auth_bp.route('/auth/email/verify', methods=['GET'])
def verify():
    data = read_token(_secret(), 'email-verify', request.args.get('token', ''), VERIFY_MAX_AGE)
    if not data or not str(data.get('u', '')).isdigit():
        return redirect(url_for('connect', error='invalid_link'))
    from models import db, User
    user = db.session.get(User, int(data['u']))
    if not user or user.platform != PLATFORM or (user.email or '').lower() != data.get('e'):
        return redirect(url_for('connect', error='invalid_link'))
    if not user.email_verified:
        user.email_verified = True
        db.session.commit()
        _grant_trial(user.id)
        logger.info(f"✅ Adresse vérifiée : user_id={user.id}")
    if session.get('user_id') == user.id:
        return redirect(_dashboard())
    return redirect(url_for('connect', verified='1'))


@email_auth_bp.route('/auth/email/resend', methods=['POST'])
def resend_verification():
    blocked = _guard()
    if blocked:
        return blocked
    uid = session.get('user_id')
    if not uid:
        return _err('unauthorized', 401)
    if not mailer.is_configured():
        return _err('mail_not_configured', 503)
    if not LIMITER.allow(f'resend:{uid}', 3, 3600):
        return _err('rate_limited', 429)
    from models import db, User
    user = db.session.get(User, uid)
    if not user or user.platform != PLATFORM:
        return _err('unauthorized', 401)
    if user.email_verified:
        return jsonify({'success': True, 'already_verified': True}), 200
    return jsonify({'success': bool(_send_verification(user))}), 200


# ======================================================================
# MOT DE PASSE OUBLIÉ
# ======================================================================
@email_auth_bp.route('/auth/email/forgot', methods=['POST'])
def forgot():
    blocked = _guard()
    if blocked:
        return blocked
    if not mailer.is_configured():
        return _err('mail_not_configured', 503)
    data = request.get_json(silent=True) or {}
    email = normalize_email(data.get('email'))
    ip = client_ip()
    if not LIMITER.allow(f'forgot-ip:{ip}', 5, 3600) or (email and not LIMITER.allow(f'forgot-em:{email}', 3, 3600)):
        return _err('rate_limited', 429)
    if email:
        try:
            user = _find_user(email)
            if user and user.password_hash and user.is_active is not False:
                token = make_token(_secret(), 'pwd-reset', {'u': user.id, 'f': password_fingerprint(user.password_hash)})
                mailer.send_reset_email(user.email, user.first_name or '', f"{_base_url()}/auth/email/reset?token={token}")
        except Exception as e:
            logger.error(f"forgot: {type(e).__name__}")
    return jsonify({'success': True}), 200          # même réponse que le compte existe ou non


def _reset_user(token: str):
    data = read_token(_secret(), 'pwd-reset', token, RESET_MAX_AGE)
    if not data or not str(data.get('u', '')).isdigit():
        return None
    from models import db, User
    user = db.session.get(User, int(data['u']))
    if not user or user.platform != PLATFORM or not user.password_hash:
        return None
    if password_fingerprint(user.password_hash) != data.get('f'):
        return None                                  # mot de passe déjà changé : lien périmé
    return user


@email_auth_bp.route('/auth/email/reset', methods=['GET', 'POST'])
def reset():
    if request.method == 'GET':
        token = request.args.get('token', '')
        return render_template('reset_password.html', token=token, valid=bool(_reset_user(token))), 200

    blocked = _guard()
    if blocked:
        return blocked
    ip = client_ip()
    if not LIMITER.allow(f'reset-ip:{ip}', 10, 3600):
        return _err('rate_limited', 429)
    data = request.get_json(silent=True) or {}
    user = _reset_user(data.get('token', ''))
    if not user:
        return _err('invalid_link', 400)
    password = data.get('password') or ''
    pw_err = check_password(password, user.email or '', user.first_name or '', user.last_name or '')
    if pw_err:
        return _err('validation', 400, fields={'password': pw_err})
    if password != (data.get('confirm_password') or ''):
        return _err('validation', 400, fields={'confirm_password': 'mismatch'})

    from models import db
    try:
        user.password_hash = generate_password_hash(password)
        user.failed_login_count = 0
        user.locked_until = None
        db.session.commit()
        logger.info(f"🔑 Mot de passe réinitialisé : user_id={user.id}")
        return jsonify({'success': True, 'redirect': url_for('connect', reset='1')}), 200
    except Exception as e:
        db.session.rollback()
        logger.error(f"reset: {type(e).__name__}")
        return _err('server_error', 500)

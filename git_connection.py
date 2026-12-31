"""
git_connection.py
=================
La plateforme Git (GitHub, GitLab ou Bitbucket) qu'un utilisateur a CONNECTÉE à son compte Mindus, pour charger et déployer ses dépôts.

Principes
---------
  - UNE seule plateforme à la fois. Pour en connecter une autre, il faut d'abord déconnecter la première.
  - Indépendant de la façon de se connecter : un compte créé par e-mail + mot de passe, Indpns, GitHub, GitLab ou Bitbucket
    fonctionne pareil. Se connecter avec GitHub/GitLab/Bitbucket connecte automatiquement cette plateforme (si aucune autre n'est connectée).
  - Un compte Git ne peut être lié qu'à UN seul compte Mindus.
  - Jetons stockés CHIFFRÉS (Fernet). Clé : TOKEN_ENCRYPTION_KEY, sinon dérivée de SECRET_KEY.
  - Le reste du site lit la plateforme et le jeton dans la session : apply_to_session() les y place.
        session['account_platform']  = identité du compte (email, github, gitlab, bitbucket, indpns)
        session['user_platform']     = plateforme Git à utiliser pour les dépôts (connectée), sinon l'identité du compte
        session['access_token']      = jeton de cette plateforme

Aucune fonction de ce module ne journalise de jeton.
"""
import base64
import hashlib
import logging
import os
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlencode

import requests

logger = logging.getLogger(__name__)

GIT_PLATFORMS = ('github', 'gitlab', 'bitbucket')
SESSION_VERSION = 2
REFRESH_MARGIN_S = 120


# ======================================================================
# CHIFFREMENT DES JETONS
# ======================================================================
def _fernet():
    """La première clé chiffre ; les suivantes relisent les jetons enregistrés avant l'ajout de TOKEN_ENCRYPTION_KEY."""
    from cryptography.fernet import Fernet, MultiFernet
    keys = []
    explicit = os.environ.get('TOKEN_ENCRYPTION_KEY', '').strip()
    if explicit:
        try:
            keys.append(Fernet(explicit.encode()))
        except ValueError:          # pas au format Fernet : ignorée ici
            pass
    secret = None
    try:
        from flask import current_app
        secret = current_app.config.get('SECRET_KEY')
    except Exception:
        pass
    secret = secret or os.environ.get('SECRET_KEY', '')
    if secret:
        keys.append(Fernet(base64.urlsafe_b64encode(hashlib.sha256((str(secret) + '|git-connection-v1').encode()).digest())))
    if not keys:
        raise RuntimeError('SECRET_KEY ou TOKEN_ENCRYPTION_KEY requis pour chiffrer les jetons Git')
    return MultiFernet(keys)


def encrypt(value: Optional[str]) -> str:
    return _fernet().encrypt((value or '').encode()).decode() if value else ''


def decrypt(value: Optional[str]) -> str:
    """Retourne '' si le jeton est illisible (clé changée) : l'utilisateur devra reconnecter sa plateforme."""
    if not value:
        return ''
    try:
        return _fernet().decrypt(value.encode()).decode()
    except Exception:
        logger.warning("git_connection: jeton illisible (clé de chiffrement modifiée ?) — reconnexion nécessaire")
        return ''


# ======================================================================
# LECTURE
# ======================================================================
def get_connection(user_id: Optional[int]):
    if not user_id:
        return None
    from models import GitConnection
    return GitConnection.query.filter_by(user_id=int(user_id)).first()


def public_view(conn) -> Dict[str, Any]:
    """Ce que le navigateur a le droit de voir : jamais de jeton."""
    if not conn:
        return {'connected': False}
    return {
        'connected': True, 'provider': conn.provider, 'username': conn.provider_username or '',
        'name': conn.provider_name or '', 'avatar_url': conn.avatar_url or '',
        'connected_at': conn.connected_at.isoformat() if conn.connected_at else None,
    }


# ======================================================================
# CONNEXION / DÉCONNEXION
# ======================================================================
def connect(user_id: int, provider: str, info: Dict[str, Any], access_token: str,
            refresh_token: Optional[str] = None, expires_in: Optional[Any] = None, scopes: str = '') -> Tuple[bool, str]:
    """
    Lie une plateforme Git au compte. Retourne (True, 'connected'|'reconnected') ou (False, code d'erreur) :
      unsupported      plateforme inconnue
      disconnect_first une AUTRE plateforme (ou un autre compte de la même plateforme) est déjà connectée
      identity_in_use  ce compte Git est déjà lié à un autre compte Mindus
      no_token / server_error
    """
    from models import db, GitConnection, User
    from sqlalchemy.exc import IntegrityError

    provider = (provider or '').lower()
    if provider not in GIT_PLATFORMS:
        return False, 'unsupported'
    if not access_token:
        return False, 'no_token'
    pid = str((info or {}).get('platform_id') or '').strip()
    if not pid:
        return False, 'no_token'

    exp = None
    try:
        if expires_in:
            exp = datetime.utcnow() + timedelta(seconds=int(expires_in))
    except (TypeError, ValueError):
        exp = None

    try:
        existing = get_connection(user_id)
        if existing:
            if existing.provider != provider or existing.provider_user_id != pid:
                return False, 'disconnect_first'
            existing.access_token_enc = encrypt(access_token)
            if refresh_token:
                existing.refresh_token_enc = encrypt(refresh_token)
            existing.expires_at = exp
            existing.scopes = scopes or existing.scopes
            existing.provider_username = info.get('username') or existing.provider_username
            existing.provider_name = info.get('name') or existing.provider_name
            existing.avatar_url = info.get('avatar_url') or existing.avatar_url
            existing.updated_at = datetime.utcnow()
            db.session.commit()
            return True, 'reconnected'

        taken = GitConnection.query.filter(GitConnection.provider == provider, GitConnection.provider_user_id == pid,
                                           GitConnection.user_id != user_id).first()
        if taken:
            return False, 'identity_in_use'
        owner = User.query.filter(User.platform == provider, User.platform_id == pid, User.id != user_id).first()
        if owner:
            return False, 'identity_in_use'

        db.session.add(GitConnection(
            user_id=user_id, provider=provider, provider_user_id=pid,
            provider_username=(info.get('username') or '')[:200], provider_name=(info.get('name') or '')[:200],
            avatar_url=(info.get('avatar_url') or '')[:500], access_token_enc=encrypt(access_token),
            refresh_token_enc=encrypt(refresh_token) if refresh_token else None, expires_at=exp, scopes=scopes or None,
            connected_at=datetime.utcnow(), updated_at=datetime.utcnow()))
        db.session.commit()
        logger.info(f"🔗 Plateforme {provider} connectée : user_id={user_id}")
        return True, 'connected'
    except IntegrityError:
        db.session.rollback()
        return False, 'identity_in_use'
    except Exception as e:
        db.session.rollback()
        logger.error(f"git_connection.connect: {type(e).__name__}")
        return False, 'server_error'


def _revoke_at_provider(provider: str, token: str) -> None:
    """Révocation du jeton chez le fournisseur (au mieux : ne bloque jamais la déconnexion)."""
    try:
        from handlers import OAUTH_CONFIG
        cfg = OAUTH_CONFIG.get(provider) or {}
        cid, secret = cfg.get('client_id'), cfg.get('client_secret')
        if not (token and cid and secret):
            return
        if provider == 'github':
            requests.delete(f"https://api.github.com/applications/{cid}/grant", auth=(cid, secret), json={'access_token': token},
                            headers={'Accept': 'application/vnd.github+json'}, timeout=8)
        elif provider == 'gitlab':
            requests.post('https://gitlab.com/oauth/revoke', data={'client_id': cid, 'client_secret': secret, 'token': token}, timeout=8)
    except Exception:
        pass


def disconnect(user_id: int) -> Optional[str]:
    """Supprime la connexion. Retourne la plateforme déconnectée (ou None s'il n'y en avait pas)."""
    from models import db, User
    conn = get_connection(user_id)
    if not conn:
        return None
    provider, token = conn.provider, decrypt(conn.access_token_enc)
    try:
        db.session.delete(conn)
        user = User.query.get(user_id)
        if user and user.platform == provider:          # ancien stockage en clair : on l'efface aussi
            user.access_token = ''
            user.refresh_token = ''
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"git_connection.disconnect: {type(e).__name__}")
        raise
    _revoke_at_provider(provider, token)
    logger.info(f"🔌 Plateforme {provider} déconnectée : user_id={user_id}")
    return provider


def revoke_remote(user_id: int) -> bool:
    """Révoque le jeton chez le fournisseur (au mieux), sans toucher à la base. Utilisé avant la suppression d'un compte."""
    conn = get_connection(user_id)
    if not conn:
        return False
    _revoke_at_provider(conn.provider, decrypt(conn.access_token_enc))
    return True


# ======================================================================
# JETON À JOUR (GitLab / Bitbucket : durée de vie courte)
# ======================================================================
def refresh_connection(conn) -> Optional[str]:
    """Renouvelle le jeton avec le refresh_token. Retourne le nouveau jeton, ou None si impossible."""
    from models import db
    try:
        from handlers import OAUTH_CONFIG
        cfg = OAUTH_CONFIG.get(conn.provider) or {}
        refresh = decrypt(conn.refresh_token_enc)
        if not (refresh and cfg.get('client_id') and cfg.get('client_secret')):
            return None
        data = {'grant_type': 'refresh_token', 'refresh_token': refresh,
                'client_id': cfg['client_id'], 'client_secret': cfg['client_secret']}
        kwargs = {'data': data, 'headers': {'Accept': 'application/json'}, 'timeout': 15}
        if conn.provider == 'bitbucket':
            kwargs['auth'] = (cfg['client_id'], cfg['client_secret'])
        resp = requests.post(cfg['token_url'], **kwargs)
        if resp.status_code != 200:
            return None
        body = resp.json()
        new_token = body.get('access_token')
        if not new_token:
            return None
        conn.access_token_enc = encrypt(new_token)
        if body.get('refresh_token'):
            conn.refresh_token_enc = encrypt(body['refresh_token'])
        conn.expires_at = (datetime.utcnow() + timedelta(seconds=int(body['expires_in']))) if body.get('expires_in') else None
        conn.updated_at = datetime.utcnow()
        db.session.commit()
        return new_token
    except Exception as e:
        db.session.rollback()
        logger.warning(f"git_connection.refresh: {type(e).__name__}")
        return None


def current_token(conn) -> str:
    """Jeton utilisable : renouvelé automatiquement s'il expire dans moins de 2 minutes."""
    if not conn:
        return ''
    if conn.expires_at and conn.expires_at - datetime.utcnow() < timedelta(seconds=REFRESH_MARGIN_S):
        fresh = refresh_connection(conn)
        if fresh:
            return fresh
    return decrypt(conn.access_token_enc)


# ======================================================================
# SESSION
# ======================================================================
def apply_to_session(user, login: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Place dans la session la plateforme Git à utiliser pour les dépôts. Appelée après CHAQUE connexion (e-mail ou OAuth),
    après chaque connexion/déconnexion de plateforme, et une fois pour les sessions ouvertes avant cette fonctionnalité.

    `login` (connexion OAuth) : {'platform','token','refresh_token','expires_in','scopes','user_data'}
    Se connecter avec GitHub/GitLab/Bitbucket connecte cette plateforme si AUCUNE n'est déjà connectée ; si une autre l'est,
    elle reste la plateforme des dépôts (on ne change jamais de plateforme sans déconnexion explicite).
    """
    from flask import session
    acct = (getattr(user, 'platform', '') or '').lower()
    conn = get_connection(user.id)

    if conn is None:
        if login and login.get('platform') in GIT_PLATFORMS and login.get('token'):
            connect(user.id, login['platform'], login.get('user_data') or {}, login['token'], login.get('refresh_token'),
                    login.get('expires_in'), login.get('scopes') or '')
            conn = get_connection(user.id)
        elif acct in GIT_PLATFORMS and getattr(user, 'access_token', ''):
            # compte OAuth créé AVANT cette fonctionnalité : on reprend son jeton enregistré
            connect(user.id, acct, {'platform_id': user.platform_id, 'username': user.username, 'name': user.name,
                                    'avatar_url': user.avatar_url}, user.access_token, getattr(user, 'refresh_token', None))
            conn = get_connection(user.id)

    elif login and login.get('platform') == conn.provider and login.get('token'):
        # Reconnexion avec la plateforme déjà connectée (même compte Git) : on remplace le jeton enregistré par le jeton tout neuf
        pid = str((login.get('user_data') or {}).get('platform_id') or '')
        if pid and pid == conn.provider_user_id:
            connect(user.id, conn.provider, login.get('user_data') or {}, login['token'], login.get('refresh_token'),
                    login.get('expires_in'), login.get('scopes') or '')
            conn = get_connection(user.id)

    session['account_platform'] = acct
    session['git_sync'] = SESSION_VERSION
    if conn:
        session['user_platform'] = conn.provider
        session['access_token'] = current_token(conn)
        session['git_connected_platform'] = conn.provider
        session['git_connected_username'] = conn.provider_username or ''
        session['git_token_exp'] = int(conn.expires_at.timestamp()) if conn.expires_at else 0
    else:
        session['user_platform'] = acct
        session['git_connected_platform'] = ''
        session['git_connected_username'] = ''
        session['git_token_exp'] = 0
        if not (login and login.get('token')):           # pas de connexion OAuth en cours : aucun jeton de dépôt
            session['access_token'] = ''
    session.modified = True
    return public_view(conn)


# ======================================================================
# FLUX OAUTH « CONNECTER UNE PLATEFORME »
# ======================================================================
def build_authorize_url(base_url: str, provider: str, state: str) -> Optional[str]:
    from handlers import OAUTH_CONFIG
    cfg = OAUTH_CONFIG.get(provider)
    if provider not in GIT_PLATFORMS or not cfg or not cfg.get('client_id'):
        return None
    params = {'client_id': cfg['client_id'], 'redirect_uri': f"{base_url.rstrip('/')}/auth/{provider}/callback",
              'scope': cfg['scope'], 'state': state, 'response_type': 'code'}
    if not params['scope']:
        params.pop('scope')           # Bitbucket Cloud : permissions définies sur le consumer, jamais dans l'URL
    return f"{cfg['authorize_url']}?{urlencode(params)}"


def complete_connect(user_id: int, provider: str, token_json: Dict[str, Any], user_data: Dict[str, Any]) -> Tuple[bool, str]:
    return connect(user_id, provider, user_data, token_json.get('access_token'), token_json.get('refresh_token'),
                   token_json.get('expires_in'), str(token_json.get('scope') or token_json.get('scopes') or ''))


def consume_connect_purpose(state: Optional[str]) -> bool:
    """
    Vrai si ce retour OAuth appartient au flux « connecter une plateforme » lancé depuis /integrations.
    Le drapeau est TOUJOURS effacé (usage unique), lié au paramètre `state` et valable 15 minutes : un retour sans ce lien
    est traité comme une connexion normale.
    """
    from flask import session
    purpose = session.pop('oauth_purpose', None)
    purpose_state = session.pop('oauth_purpose_state', None)
    started = session.pop('oauth_purpose_ts', 0) or 0
    return bool(purpose == 'connect' and state and purpose_state == state and time.time() - started < 900)


def session_needs_refresh() -> bool:
    from flask import session
    exp = session.get('git_token_exp') or 0
    return bool(exp and session.get('git_connected_platform') and exp - time.time() < REFRESH_MARGIN_S)

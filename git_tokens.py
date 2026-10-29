"""
git_tokens.py — Jeton Git UNIQUE par plateforme (GitHub / GitLab / Bitbucket)
=============================================================================

Un utilisateur peut enregistrer son token Git à DEUX endroits :
  1. Paramètres / Mindus Forge  -> table  user_personal_tokens   (UserPersonalToken)
  2. Page Plugins                -> table  user_plugin_connections (UserPluginConnection)

Ce module fait en sorte que ces deux endroits partagent le MÊME token :
  - un token présent d'un seul côté est recopié automatiquement de l'autre (sync_user_git_tokens)
  - un token enregistré / supprimé d'un côté l'est aussi de l'autre (sync_token_to_*, delete_*)
  - get_token_candidates() donne la liste ordonnée des tokens à essayer pour appeler l'API Git :
        1) token personnel  2) token du plugin  3) token OAuth de connexion

Aucune dépendance « haute » (handlers, routes) : les imports de modèles sont faits à la demande,
pour éviter les imports circulaires.
"""
import logging
from datetime import datetime
from typing import List, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

GIT_PLATFORMS = ('github', 'gitlab', 'bitbucket')

DEFAULT_SCOPES = {
    'github': 'repo,workflow',
    'gitlab': 'api,write_repository',
    'bitbucket': 'account,email,repository,write',
}


def is_git_platform(platform: Optional[str]) -> bool:
    return (platform or '').lower() in GIT_PLATFORMS


# ------------------------------------------------------------------
# Accès bas niveau aux deux tables
# ------------------------------------------------------------------
def _models():
    from models import db, UserPersonalToken
    from plugins_models import UserPluginConnection
    return db, UserPersonalToken, UserPluginConnection


def _clean(token: Optional[str]) -> str:
    return (token or '').strip()


def get_personal_record(user_id: int, platform: str):
    _, UserPersonalToken, _ = _models()
    return UserPersonalToken.query.filter_by(user_id=user_id, platform=platform).first()


def get_plugin_record(user_id: int, platform: str):
    _, _, UserPluginConnection = _models()
    return UserPluginConnection.query.filter_by(user_id=user_id, plugin_slug=platform).first()


def get_personal_token(user_id: int, platform: str) -> str:
    rec = get_personal_record(user_id, platform)
    return _clean(rec.token) if rec else ''


def get_plugin_token(user_id: int, platform: str, active_only: bool = True) -> str:
    """Token du plugin (api_key en priorité, sinon access_token)."""
    rec = get_plugin_record(user_id, platform)
    if not rec:
        return ''
    if active_only and not rec.is_active:
        return ''
    return _clean(rec.api_key or rec.access_token)


# ------------------------------------------------------------------
# Écriture synchronisée
# ------------------------------------------------------------------
def sync_token_to_plugin(user_id: int, platform: str, token: str, scopes: str = '',
                         account_name: Optional[str] = None, reactivate: bool = True) -> bool:
    """Crée / met à jour la connexion plugin avec ce token."""
    token = _clean(token)
    if not token or not is_git_platform(platform):
        return False
    db, _, UserPluginConnection = _models()
    try:
        rec = get_plugin_record(user_id, platform)
        if rec:
            if not rec.is_active and not reactivate:
                return False
            changed = False
            if _clean(rec.api_key) != token:
                rec.api_key = token
                changed = True
            if not rec.is_active:
                rec.is_active = True
                rec.disconnected_at = None
                rec.connected_at = datetime.utcnow()
                changed = True
            if account_name and rec.account_name != account_name:
                rec.account_name = account_name
                changed = True
            if scopes and not rec.scopes:
                rec.scopes = scopes
                changed = True
            if not changed:
                return True
        else:
            db.session.add(UserPluginConnection(
                user_id=user_id, plugin_slug=platform, api_key=token,
                account_name=account_name, scopes=scopes or DEFAULT_SCOPES.get(platform),
                is_active=True,
            ))
        db.session.commit()
        logger.info(f"🔗 Token {platform} synchronisé vers Plugins (user {user_id})")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ sync_token_to_plugin({platform}): {e}")
        return False


def sync_token_to_personal(user_id: int, platform: str, token: str, scopes: str = '') -> bool:
    """Crée / met à jour le token personnel (Paramètres / Forge) avec ce token."""
    token = _clean(token)
    if not token or not is_git_platform(platform):
        return False
    db, UserPersonalToken, _ = _models()
    try:
        rec = get_personal_record(user_id, platform)
        if rec and _clean(rec.token) == token:
            return True
        if not scopes and platform == 'github':
            scopes = fetch_github_scopes(token)   # scopes RÉELS du token (en-tête X-OAuth-Scopes)
        if rec:
            rec.token = token
            rec.scopes = scopes or ''
            rec.created_at = datetime.utcnow()
            rec.last_used = None
        else:
            db.session.add(UserPersonalToken(
                user_id=user_id, platform=platform, token=token,
                scopes=scopes or ('' if platform == 'github' else DEFAULT_SCOPES.get(platform, '')),
                created_at=datetime.utcnow(),
            ))
        db.session.commit()
        logger.info(f"🔗 Token {platform} synchronisé vers Paramètres/Forge (user {user_id})")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ sync_token_to_personal({platform}): {e}")
        return False


def delete_personal(user_id: int, platform: str) -> bool:
    db, _, _ = _models()
    try:
        rec = get_personal_record(user_id, platform)
        if rec:
            db.session.delete(rec)
            db.session.commit()
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ delete_personal({platform}): {e}")
        return False


def deactivate_plugin(user_id: int, platform: str) -> bool:
    db, _, _ = _models()
    try:
        rec = get_plugin_record(user_id, platform)
        if rec and rec.is_active:
            rec.is_active = False
            rec.disconnected_at = datetime.utcnow()
            db.session.commit()
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ deactivate_plugin({platform}): {e}")
        return False


# ------------------------------------------------------------------
# Synchronisation « paresseuse » (aucun appel réseau)
# ------------------------------------------------------------------
def sync_user_git_tokens(user_id: Optional[int]) -> dict:
    """
    Recopie automatiquement un token Git existant d'un côté vers le côté VIDE de l'autre.
    - token personnel seul          -> connexion plugin créée
    - connexion plugin active seule -> token personnel créé
    - les deux présents (même différents) -> RIEN n'est écrasé : chaque token est conservé,
      et get_token_candidates() les essaie tous les deux (un token peut voir des dépôts privés
      que l'autre ne voit pas).
    Une connexion plugin volontairement déconnectée n'est PAS réactivée.
    """
    result = {}
    if not user_id:
        return result
    for platform in GIT_PLATFORMS:
        try:
            pat_rec = get_personal_record(user_id, platform)
            plug_rec = get_plugin_record(user_id, platform)
            pat = _clean(pat_rec.token) if pat_rec else ''
            plug = _clean(plug_rec.api_key or plug_rec.access_token) if (plug_rec and plug_rec.is_active) else ''

            if pat and not plug:
                if sync_token_to_plugin(user_id, platform, pat,
                                        scopes=(pat_rec.scopes or ''), reactivate=False):
                    result[platform] = 'personal->plugin'
            elif plug and not pat:
                if sync_token_to_personal(user_id, platform, plug):
                    result[platform] = 'plugin->personal'
        except Exception as e:
            logger.warning(f"sync_user_git_tokens({platform}) ignoré: {e}")
    return result


# ------------------------------------------------------------------
# Choix du token à utiliser
# ------------------------------------------------------------------
def get_token_candidates(user_id: Optional[int], platform: str,
                         oauth_token: Optional[str] = None) -> List[Tuple[str, str]]:
    """Liste ordonnée et sans doublon de (token, source) : personal > plugin > oauth."""
    out: List[Tuple[str, str]] = []
    seen = set()

    def add(tok, src):
        tok = _clean(tok)
        if tok and tok not in seen:
            seen.add(tok)
            out.append((tok, src))

    if user_id and is_git_platform(platform):
        try:
            add(get_personal_token(user_id, platform), 'personal')
            add(get_plugin_token(user_id, platform), 'plugin')
        except Exception as e:
            logger.warning(f"get_token_candidates({platform}): {e}")
    add(oauth_token, 'oauth')
    return out


def resolve_git_token(user_id: Optional[int], platform: str,
                      oauth_token: Optional[str] = None) -> Tuple[str, str]:
    """Meilleur token disponible -> (token, source) ; ('', '') si aucun."""
    cands = get_token_candidates(user_id, platform, oauth_token)
    return cands[0] if cands else ('', '')


def platforms_with_token(user_id: Optional[int]) -> List[str]:
    """Plateformes Git pour lesquelles l'utilisateur a un token (personnel ou plugin)."""
    found = []
    if not user_id:
        return found
    for p in GIT_PLATFORMS:
        try:
            if get_personal_token(user_id, p) or get_plugin_token(user_id, p):
                found.append(p)
        except Exception:
            pass
    return found


# ------------------------------------------------------------------
# Authentification / nom de compte
# ------------------------------------------------------------------
def git_auth_headers(platform: str, token: str) -> dict:
    """En-têtes d'authentification adaptés à la plateforme (PAT ou OAuth)."""
    platform = (platform or '').lower()
    if platform == 'github':
        return {'Authorization': f'token {token}', 'Accept': 'application/vnd.github.v3+json'}
    if platform == 'gitlab':
        return {'Authorization': f'Bearer {token}'}
    if platform == 'bitbucket':
        if ':' in token:   # mot de passe d'application : « utilisateur:mot_de_passe »
            import base64
            basic = base64.b64encode(token.encode('utf-8')).decode('ascii')
            return {'Authorization': f'Basic {basic}'}
        return {'Authorization': f'Bearer {token}'}
    return {'Authorization': f'Bearer {token}'}


def fetch_account_name(platform: str, token: str) -> Optional[str]:
    """Nom du compte côté plateforme (best effort, 5 s max)."""
    urls = {
        'github': ('https://api.github.com/user', 'login'),
        'gitlab': ('https://gitlab.com/api/v4/user', 'username'),
        'bitbucket': ('https://api.bitbucket.org/2.0/user', 'username'),
    }
    if platform not in urls:
        return None
    try:
        url, key = urls[platform]
        r = requests.get(url, headers=git_auth_headers(platform, token), timeout=5)
        if r.status_code == 200:
            d = r.json()
            return d.get(key) or d.get('display_name')
    except Exception:
        pass
    return None


def fetch_github_scopes(token: str) -> str:
    """Scopes réels d'un token GitHub classique (vide pour un token fine-grained). 5 s max."""
    try:
        r = requests.get('https://api.github.com/user', headers=git_auth_headers('github', token), timeout=5)
        if r.status_code == 200:
            return r.headers.get('X-OAuth-Scopes', '') or ''
    except Exception:
        pass
    return ''

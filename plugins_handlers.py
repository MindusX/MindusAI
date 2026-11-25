"""
plugins_handlers.py
===================
Logique métier du système de plugins.

Fonctions principales :
  - seed_plugin_catalog()          : insère les plugins en DB au démarrage
  - list_plugins()                 : liste tous les plugins actifs
  - list_user_connections()        : connexions actives d'un user
  - get_user_connection()          : récupère la connexion d'un user à une plateforme
  - connect_plugin_with_token()    : enregistre un token API/PAT
  - connect_plugin_with_oauth()    : enregistre un token OAuth
  - disconnect_plugin()            : désactive la connexion
  - validate_token_for_platform()  : valide un token auprès de la plateforme
  - deploy_to_platform()           : déploie un projet
  - adapters par plateforme        : _deploy_vercel, _deploy_netlify, etc.
"""

import json
import logging
from datetime import datetime, timedelta
from typing import Optional

import requests

from models import db
from plugins_models import PluginCatalog, UserPluginConnection
from plugins_config import PLUGINS_CATALOG, get_plugin_config

logger = logging.getLogger(__name__)

# Timeout par défaut pour les appels API externes
DEFAULT_TIMEOUT = 15


# ============================================================
# CATALOGUE : SEED & LIST
# ============================================================

def seed_plugin_catalog() -> int:
    """
    Insère ou met à jour tous les plugins de PLUGINS_CATALOG en DB.
    Appelée au démarrage de l'application (idempotente).

    Returns:
        Nombre de plugins traités.
    """
    processed = 0
    try:
        for slug, cfg in PLUGINS_CATALOG.items():
            existing = PluginCatalog.query.filter_by(slug=slug).first()

            if existing:
                # Mise à jour
                existing.name = cfg['name']
                existing.description = cfg.get('description', '')
                existing.category = cfg.get('category', 'host')
                existing.icon_bg = cfg.get('icon_bg', '#111111')
                existing.icon_fg = cfg.get('icon_fg', '#ffffff')
                existing.logo_key = cfg.get('logo_key')
                existing.is_popular = cfg.get('is_popular', False)
                existing.auth_type = cfg.get('auth_type', 'oauth')
                existing.auth_url = cfg.get('auth_url')
                existing.docs_url = cfg.get('docs_url')
                existing.is_active = True
                existing.updated_at = datetime.utcnow()
            else:
                # Création
                db.session.add(PluginCatalog(
                    slug=slug,
                    name=cfg['name'],
                    description=cfg.get('description', ''),
                    category=cfg.get('category', 'host'),
                    icon_bg=cfg.get('icon_bg', '#111111'),
                    icon_fg=cfg.get('icon_fg', '#ffffff'),
                    logo_key=cfg.get('logo_key'),
                    is_popular=cfg.get('is_popular', False),
                    auth_type=cfg.get('auth_type', 'oauth'),
                    auth_url=cfg.get('auth_url'),
                    docs_url=cfg.get('docs_url'),
                    is_active=True,
                ))
            processed += 1

        db.session.commit()
        logger.info(f"🧩 Plugin catalog seeded : {processed} plugins traités")
        return processed

    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur seed_plugin_catalog: {e}")
        import traceback
        traceback.print_exc()
        return 0


def list_plugins(category: Optional[str] = None) -> list:
    """
    Liste tous les plugins actifs du catalogue.

    Args:
        category: filtre optionnel ('host', 'code', 'deploy', 'db', 'ci')
    """
    try:
        q = PluginCatalog.query.filter_by(is_active=True)
        if category:
            q = q.filter_by(category=category)
        plugins = q.order_by(
            PluginCatalog.is_popular.desc(),
            PluginCatalog.name.asc()
        ).all()
        return [p.to_dict() for p in plugins]
    except Exception as e:
        logger.error(f"❌ Erreur list_plugins: {e}")
        return []


# ============================================================
# CONNEXIONS UTILISATEUR
# ============================================================

def list_user_connections(user_id: int) -> list:
    """Retourne les connexions actives d'un utilisateur."""
    try:
        # 🔗 Un token Git déjà enregistré dans Paramètres/Forge apparaît automatiquement comme connecté
        try:
            import git_tokens
            git_tokens.sync_user_git_tokens(user_id)
        except Exception as sync_err:
            logger.warning(f"Synchronisation tokens Git ignorée: {sync_err}")
        connections = UserPluginConnection.query.filter_by(
            user_id=user_id, is_active=True
        ).order_by(UserPluginConnection.connected_at.desc()).all()
        return [c.to_dict() for c in connections]
    except Exception as e:
        logger.error(f"❌ Erreur list_user_connections: {e}")
        return []


def get_user_connection(user_id: int, slug: str) -> Optional[UserPluginConnection]:
    """
    Récupère la connexion active d'un user à une plateforme.

    Returns:
        UserPluginConnection ou None
    """
    try:
        conn = UserPluginConnection.query.filter_by(
            user_id=user_id, plugin_slug=slug, is_active=True
        ).first()
        if conn is None:
            # 🔗 GitHub / GitLab / Bitbucket : reprise automatique du token enregistré dans Paramètres/Forge
            import git_tokens
            if git_tokens.is_git_platform(slug):
                git_tokens.sync_user_git_tokens(user_id)
                conn = UserPluginConnection.query.filter_by(
                    user_id=user_id, plugin_slug=slug, is_active=True
                ).first()
        return conn
    except Exception as e:
        logger.error(f"❌ Erreur get_user_connection: {e}")
        return None


def get_connection_token(connection: UserPluginConnection) -> Optional[str]:
    """
    Retourne le token à utiliser pour cette connexion.
    Priorité : api_key > access_token.
    """
    if not connection:
        return None
    try:                                  # jeton OAuth : renouvelé automatiquement s'il va expirer (plugin_oauth.py)
        import plugin_oauth
        return plugin_oauth.fresh_access_token(connection)
    except Exception:
        return connection.api_key or connection.access_token


# ============================================================
# CONNEXION : TOKEN API / PAT
# ============================================================

def connect_plugin_with_token(
    user_id: int,
    slug: str,
    token: str,
    account_id: Optional[str] = None,
    account_name: Optional[str] = None,
    scopes: Optional[str] = None,
    validate: bool = True,
) -> dict:
    """
    Enregistre un token API/PAT pour une plateforme.
    Utilisé pour Vercel, Render, GitHub PAT, GitLab PAT, etc.

    Args:
        user_id: ID utilisateur Mindus Forge
        slug: 'vercel', 'render', 'github', ...
        token: token API/PAT fourni par l'utilisateur
        account_id: optionnel (sinon auto-détecté)
        account_name: optionnel (sinon auto-détecté)
        scopes: optionnel (sinon auto-détecté)
        validate: si True, valide le token auprès de la plateforme

    Returns:
        {'success': bool, 'slug': str, 'account_name': str, 'error': str}
    """
    cfg = get_plugin_config(slug)
    if not cfg:
        return {'success': False, 'error': f'Plugin "{slug}" inconnu'}

    token = (token or '').strip()
    if not token or len(token) < 8:
        return {'success': False, 'error': 'Token invalide ou trop court'}

    # Validation optionnelle auprès de la plateforme
    if validate:
        validation = validate_token_for_platform(slug, token)
        if not validation.get('valid'):
            return {
                'success': False,
                'error': validation.get('error', 'Token refusé par la plateforme'),
            }
        if not account_name:
            account_name = validation.get('account_name')
        if not account_id:
            account_id = validation.get('account_id')
        if not scopes:
            scopes = validation.get('scopes')

    # Upsert
    existing = UserPluginConnection.query.filter_by(
        user_id=user_id, plugin_slug=slug
    ).first()

    try:
        if existing:
            existing.api_key = token
            existing.account_id = account_id
            existing.account_name = account_name
            existing.scopes = scopes
            existing.is_active = True
            existing.connected_at = datetime.utcnow()
            existing.disconnected_at = None
        else:
            db.session.add(UserPluginConnection(
                user_id=user_id,
                plugin_slug=slug,
                api_key=token,
                account_id=account_id,
                account_name=account_name,
                scopes=scopes,
                is_active=True,
            ))

        db.session.commit()
        logger.info(
            f"✅ Plugin '{slug}' connecté pour user {user_id} "
            f"(account: {account_name or 'unknown'})"
        )

        # 🔗 Même token utilisé par Paramètres / Mindus Forge (envoi de fichiers, dépôts, Mes projets)
        try:
            import git_tokens
            if git_tokens.is_git_platform(slug):
                git_tokens.sync_token_to_personal(user_id, slug, token, scopes=scopes or '')
        except Exception as sync_err:
            logger.warning(f"Synchronisation vers tokens personnels ignorée ({slug}): {sync_err}")

        return {
            'success': True,
            'slug': slug,
            'account_name': account_name,
            'account_id': account_id,
        }

    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur connect_plugin_with_token: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# CONNEXION : OAUTH
# ============================================================

def connect_plugin_with_oauth(
    user_id: int,
    slug: str,
    access_token: str,
    refresh_token: Optional[str] = None,
    expires_in: Optional[int] = None,
    account_id: Optional[str] = None,
    account_name: Optional[str] = None,
    account_avatar: Optional[str] = None,
    scopes: Optional[str] = None,
) -> dict:
    """
    Enregistre un token OAuth pour une plateforme.
    Utilisé pour Netlify, DigitalOcean, Firebase, etc.
    """
    cfg = get_plugin_config(slug)
    if not cfg:
        return {'success': False, 'error': f'Plugin "{slug}" inconnu'}

    access_token = (access_token or '').strip()
    if not access_token:
        return {'success': False, 'error': 'Access token manquant'}

    expires_at = None
    if expires_in:
        expires_at = datetime.utcnow() + timedelta(seconds=expires_in)

    try:
        existing = UserPluginConnection.query.filter_by(
            user_id=user_id, plugin_slug=slug
        ).first()

        if existing:
            existing.access_token = access_token
            existing.refresh_token = refresh_token
            existing.token_expires_at = expires_at
            existing.account_id = account_id
            existing.account_name = account_name
            existing.account_avatar = account_avatar
            existing.scopes = scopes
            existing.is_active = True
            existing.connected_at = datetime.utcnow()
            existing.disconnected_at = None
        else:
            db.session.add(UserPluginConnection(
                user_id=user_id,
                plugin_slug=slug,
                access_token=access_token,
                refresh_token=refresh_token,
                token_expires_at=expires_at,
                account_id=account_id,
                account_name=account_name,
                account_avatar=account_avatar,
                scopes=scopes,
                is_active=True,
            ))

        db.session.commit()
        logger.info(f"✅ Plugin '{slug}' (OAuth) connecté pour user {user_id}")

        return {'success': True, 'slug': slug, 'account_name': account_name}

    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur connect_plugin_with_oauth: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# DÉCONNEXION
# ============================================================

def disconnect_plugin(user_id: int, slug: str) -> bool:
    """
    Désactive la connexion d'un user à une plateforme.
    Le token est conservé (au cas où), mais is_active=False.
    """
    try:
        conn = UserPluginConnection.query.filter_by(
            user_id=user_id, plugin_slug=slug
        ).first()

        if not conn:
            return False

        conn.is_active = False
        conn.disconnected_at = datetime.utcnow()
        db.session.commit()

        logger.info(f"🔌 Plugin '{slug}' déconnecté pour user {user_id}")

        # 🔗 Déconnecté ici = retiré aussi des Paramètres/Forge (sinon il serait recopié automatiquement)
        try:
            import git_tokens
            if git_tokens.is_git_platform(slug):
                git_tokens.delete_personal(user_id, slug)
        except Exception as sync_err:
            logger.warning(f"Synchronisation suppression ignorée ({slug}): {sync_err}")
        return True

    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur disconnect_plugin: {e}")
        return False


# ============================================================
# VALIDATION DES TOKENS
# ============================================================

def validate_token_for_platform(slug: str, token: str) -> dict:
    """
    Valide un token auprès de la plateforme concernée.

    Returns:
        {
            'valid': bool,
            'account_id': str | None,
            'account_name': str | None,
            'scopes': str | None,
            'error': str | None
        }
    """
    token = (token or '').strip()
    if not token:
        return {'valid': False, 'error': 'Token vide'}

    try:
        if slug == 'github':
            return _validate_github(token)
        elif slug == 'gitlab':
            return _validate_gitlab(token)
        elif slug == 'vercel':
            return _validate_vercel(token)
        elif slug == 'render':
            return _validate_render(token)
        elif slug == 'netlify':
            return _validate_netlify(token)
        elif slug == 'cloudflare':
            return _validate_cloudflare(token)
        elif slug == 'railway':
            return _validate_railway(token)
        elif slug == 'bitbucket':
            return _validate_bitbucket(token)
        elif slug in NEW_PLUGIN_VALIDATORS:
            return NEW_PLUGIN_VALIDATORS[slug](token)
        elif slug in ('openai', 'anthropic'):
            # Validation légère : on accepte si le token a un format plausible
            if len(token) < 20:
                return {'valid': False, 'error': f'{slug}: token trop court'}
            return {'valid': True, 'account_name': f'{slug}-account', 'account_id': None}
        else:
            # Plateforme non validable : on accepte
            logger.info(f"Validation non implémentée pour '{slug}' — token accepté")
            return {'valid': True, 'account_name': None, 'account_id': None}

    except requests.Timeout:
        return {'valid': False, 'error': f'{slug}: timeout réseau'}
    except requests.RequestException as e:
        return {'valid': False, 'error': f'{slug}: erreur réseau ({e})'}
    except Exception as e:
        logger.error(f"❌ Erreur validate_token_for_platform({slug}): {e}")
        return {'valid': False, 'error': str(e)}


# --- Validateurs par plateforme ---

def _validate_github(token: str) -> dict:
    r = requests.get(
        'https://api.github.com/user',
        headers={
            'Authorization': f'token {token}',
            'Accept': 'application/vnd.github.v3+json',
        },
        timeout=DEFAULT_TIMEOUT,
    )
    if r.status_code == 200:
        d = r.json()
        return {
            'valid': True,
            'account_id': str(d.get('id')),
            'account_name': d.get('login'),
            'scopes': r.headers.get('X-OAuth-Scopes', ''),
        }
    return {'valid': False, 'error': f'GitHub: HTTP {r.status_code}'}


def _validate_gitlab(token: str) -> dict:
    r = requests.get(
        'https://gitlab.com/api/v4/user',
        headers={'Authorization': f'Bearer {token}'},
        timeout=DEFAULT_TIMEOUT,
    )
    if r.status_code == 401:
        # certains jetons personnels GitLab ne passent qu'avec l'en-tête PRIVATE-TOKEN
        r = requests.get('https://gitlab.com/api/v4/user', headers={'PRIVATE-TOKEN': token}, timeout=DEFAULT_TIMEOUT)
    if r.status_code == 200:
        d = r.json()
        return {
            'valid': True,
            'account_id': str(d.get('id')),
            'account_name': d.get('username'),
            'scopes': 'api,write_repository',
        }
    return {'valid': False, 'error': f'GitLab: HTTP {r.status_code}'}


def _validate_vercel(token: str) -> dict:
    r = requests.get(
        'https://api.vercel.com/v2/user',
        headers={'Authorization': f'Bearer {token}'},
        timeout=DEFAULT_TIMEOUT,
    )
    if r.status_code == 200:
        d = r.json().get('user', {})
        return {
            'valid': True,
            'account_id': d.get('id'),
            'account_name': d.get('username') or d.get('email'),
        }
    if r.status_code == 403:
        # Token scopé à une team : /v2/user est interdit, on teste /v2/teams
        r2 = requests.get(
            'https://api.vercel.com/v2/teams',
            headers={'Authorization': f'Bearer {token}'},
            timeout=DEFAULT_TIMEOUT,
        )
        if r2.status_code == 200:
            teams = r2.json().get('teams', [])
            if teams:
                return {
                    'valid': True,
                    'account_id': teams[0].get('id'),
                    'account_name': teams[0].get('slug') or teams[0].get('name'),
                }
    return {'valid': False, 'error': f'Vercel: HTTP {r.status_code}'}


def _validate_render(token: str) -> dict:
    r = requests.get(
        'https://api.render.com/v1/owners',
        headers={'Authorization': f'Bearer {token}'},
        timeout=DEFAULT_TIMEOUT,
    )
    if r.status_code == 200:
        owners = r.json() or []
        if owners and len(owners) > 0:
            owner = owners[0].get('owner', {})
            return {
                'valid': True,
                'account_id': owner.get('id'),
                'account_name': owner.get('name') or owner.get('email'),
            }
        return {'valid': True, 'account_name': 'Render Account', 'account_id': None}
    return {'valid': False, 'error': f'Render: HTTP {r.status_code}'}


def _validate_netlify(token: str) -> dict:
    r = requests.get(
        'https://api.netlify.com/api/v1/user',
        headers={'Authorization': f'Bearer {token}'},
        timeout=DEFAULT_TIMEOUT,
    )
    if r.status_code == 200:
        d = r.json()
        return {
            'valid': True,
            'account_id': d.get('id'),
            'account_name': d.get('email') or d.get('full_name'),
        }
    return {'valid': False, 'error': f'Netlify: HTTP {r.status_code}'}


def _validate_cloudflare(token: str) -> dict:
    h = {'Authorization': f'Bearer {token}'}
    r = requests.get('https://api.cloudflare.com/client/v4/user/tokens/verify', headers=h, timeout=DEFAULT_TIMEOUT)
    if r.status_code == 200:
        d = r.json()
        if d.get('success'):
            # Cloudflare Pages a besoin de l'identifiant du COMPTE : on le lit ici (permission « Account Settings: Read »).
            account_id, account_name = None, 'Cloudflare Account'
            try:
                a = requests.get('https://api.cloudflare.com/client/v4/accounts', headers=h,
                                 params={'per_page': 20}, timeout=DEFAULT_TIMEOUT)
                if a.status_code == 200:
                    res = a.json().get('result') or []
                    if res:
                        account_id, account_name = res[0].get('id'), res[0].get('name') or account_name
            except requests.RequestException as e:
                logger.warning(f'Cloudflare: comptes illisibles: {e}')
            return {
                'valid': True,
                'account_name': account_name,
                'account_id': account_id,
            }
    return {'valid': False, 'error': f'Cloudflare: HTTP {r.status_code}'}


def _validate_railway(token: str) -> dict:
    # Railway : vérification via GraphQL
    payload = {'query': '{ me { id name email } }'}
    r = requests.post(
        'https://backboard.railway.app/graphql/v2',
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
        json=payload,
        timeout=DEFAULT_TIMEOUT,
    )
    if r.status_code == 200:
        d = r.json().get('data', {}).get('me', {})
        if d:
            return {
                'valid': True,
                'account_id': d.get('id'),
                'account_name': d.get('name') or d.get('email'),
            }
    return {'valid': False, 'error': f'Railway: HTTP {r.status_code}'}


def _validate_bitbucket(token: str) -> dict:
    """Jeton Bitbucket : « identifiant:jeton_API » (ou mot de passe d'application) -> Basic ; jeton seul (accès au dépôt
    / à l'espace de travail, OAuth) -> Bearer. Même règle que git_tokens.git_auth_headers (utilisée pour les dépôts)."""
    from git_tokens import git_auth_headers
    headers = git_auth_headers('bitbucket', token)
    r = requests.get('https://api.bitbucket.org/2.0/user', headers=headers, timeout=DEFAULT_TIMEOUT)
    if r.status_code == 200:
        d = r.json()
        return {
            'valid': True,
            'account_id': d.get('uuid'),
            'account_name': d.get('username') or d.get('nickname') or d.get('display_name'),
        }
    if r.status_code in (401, 403) and ':' not in token:
        # Un jeton d'accès à un dépôt / un espace de travail n'a pas de « compte » : /user le refuse, mais les dépôts répondent.
        rr = requests.get('https://api.bitbucket.org/2.0/repositories', headers=headers,
                          params={'role': 'member', 'pagelen': 1}, timeout=DEFAULT_TIMEOUT)
        if rr.status_code == 200:
            return {'valid': True, 'account_id': None, 'account_name': 'Bitbucket workspace token'}
    if r.status_code == 401:
        return {'valid': False, 'error': 'Bitbucket: token refused. Use « email:API-token » (Atlassian API token) '
                                         'or a repository / workspace access token.'}
    return {'valid': False, 'error': f'Bitbucket: HTTP {r.status_code}'}


# ============================================================
# VALIDATEURS DES 30 PLUGINS AJOUTÉS (appel léger quand l'API le permet, sinon contrôle du format collé)
# ============================================================
def _bearer_check(label: str, url: str, token: str, name_keys=('email', 'name', 'username'), ok_codes=(200,),
                  extra_headers: dict = None) -> dict:
    headers = {'Authorization': f'Bearer {token}'}
    headers.update(extra_headers or {})
    r = requests.get(url, headers=headers, timeout=DEFAULT_TIMEOUT)
    if r.status_code in ok_codes:
        name = None
        try:
            data = r.json()
            if isinstance(data, dict):
                for k in name_keys:
                    if data.get(k):
                        name = str(data[k])
                        break
        except Exception:
            pass
        return {'valid': True, 'account_name': name or f'{label} account', 'account_id': None}
    if r.status_code in (401, 403):
        return {'valid': False, 'error': f'{label}: clé refusée (HTTP {r.status_code})'}
    return {'valid': False, 'error': f'{label}: HTTP {r.status_code}'}


def _check_pair(label: str, token: str, parts: int, example: str, first_is_email: bool = False) -> dict:
    """Clés « a:b » ou « a:b:c » (identifiant + secret) : on vérifie la forme, la plateforme les contrôlera à l'usage."""
    chunks = [c.strip() for c in token.split(':')]
    if len(chunks) < parts or any(not c for c in chunks[:parts]):
        return {'valid': False, 'error': f'{label}: format attendu {example}'}
    if first_is_email and '@' not in chunks[0]:
        return {'valid': False, 'error': f'{label}: format attendu {example}'}
    return {'valid': True, 'account_name': chunks[0][:60], 'account_id': None}


def _validate_sendgrid(t): return _bearer_check('SendGrid', 'https://api.sendgrid.com/v3/user/account', t, ('type',))
def _validate_groq(t): return _bearer_check('Groq', 'https://api.groq.com/openai/v1/models', t)
def _validate_asana(t):
    r = requests.get('https://app.asana.com/api/1.0/users/me', headers={'Authorization': f'Bearer {t}'}, timeout=DEFAULT_TIMEOUT)
    if r.status_code == 200:
        d = (r.json() or {}).get('data') or {}
        return {'valid': True, 'account_name': d.get('email') or d.get('name'), 'account_id': d.get('gid')}
    return {'valid': False, 'error': f'Asana: clé refusée (HTTP {r.status_code})'}
def _validate_hubspot(t): return _bearer_check('HubSpot', 'https://api.hubapi.com/account-info/v3/details', t, ('portalId',))
def _validate_neon(t): return _bearer_check('Neon', 'https://console.neon.tech/api/v2/projects?limit=1', t)
def _validate_airtable(t): return _bearer_check('Airtable', 'https://api.airtable.com/v0/meta/whoami', t, ('email', 'id'))
def _validate_sentry(t): return _bearer_check('Sentry', 'https://sentry.io/api/0/organizations/', t)


def _validate_resend(t):
    r = requests.get('https://api.resend.com/domains', headers={'Authorization': f'Bearer {t}'}, timeout=DEFAULT_TIMEOUT)
    if r.status_code == 200:
        return {'valid': True, 'account_name': 'Resend account', 'account_id': None}
    if r.status_code in (401, 403) and 'restricted' in (r.text or '').lower():      # clé « envoi seulement » : valide
        return {'valid': True, 'account_name': 'Resend account', 'account_id': None}
    return {'valid': False, 'error': f'Resend: clé refusée (HTTP {r.status_code})'}


def _validate_telegram(t):
    r = requests.get(f'https://api.telegram.org/bot{t}/getMe', timeout=DEFAULT_TIMEOUT)
    if r.status_code == 200 and (r.json() or {}).get('ok'):
        res = (r.json() or {}).get('result') or {}
        return {'valid': True, 'account_name': '@' + str(res.get('username') or 'bot'), 'account_id': str(res.get('id') or '')}
    return {'valid': False, 'error': 'Telegram: token de bot refusé'}


def _validate_gemini(t):
    r = requests.get('https://generativelanguage.googleapis.com/v1beta/models', params={'key': t}, timeout=DEFAULT_TIMEOUT)
    if r.status_code == 200:
        return {'valid': True, 'account_name': 'Gemini API key', 'account_id': None}
    return {'valid': False, 'error': f'Gemini: clé refusée (HTTP {r.status_code})'}


def _validate_twilio(t):
    chunks = t.split(':', 1)
    if len(chunks) != 2 or not chunks[0].startswith('AC'):
        return {'valid': False, 'error': 'Twilio: format attendu AccountSID:AuthToken (le SID commence par AC)'}
    r = requests.get(f'https://api.twilio.com/2010-04-01/Accounts/{chunks[0]}.json', auth=(chunks[0], chunks[1]),
                     timeout=DEFAULT_TIMEOUT)
    if r.status_code == 200:
        return {'valid': True, 'account_name': (r.json() or {}).get('friendly_name') or chunks[0], 'account_id': chunks[0]}
    return {'valid': False, 'error': f'Twilio: identifiants refusés (HTTP {r.status_code})'}


NEW_PLUGIN_VALIDATORS = {
    'sendgrid': _validate_sendgrid, 'resend': _validate_resend, 'telegram': _validate_telegram, 'groq': _validate_groq,
    'gemini': _validate_gemini, 'asana': _validate_asana, 'hubspot': _validate_hubspot, 'neon': _validate_neon,
    'airtable': _validate_airtable, 'sentry': _validate_sentry, 'twilio': _validate_twilio,
    'gmail': lambda t: _check_pair('Gmail', t, 2, 'adresse@gmail.com:mot-de-passe-application', True),
    'outlook': lambda t: _check_pair('Outlook', t, 2, 'adresse@outlook.com:mot-de-passe-application', True),
    'paypal': lambda t: _check_pair('PayPal', t, 2, 'CLIENT-ID:SECRET'),
    'trello': lambda t: _check_pair('Trello', t, 2, 'API-KEY:TOKEN'),
    'jira': lambda t: _check_pair('Jira', t, 2, 'email:API-token', True),
    'shopify': lambda t: _check_pair('Shopify', t, 2, 'ma-boutique.myshopify.com:token'),
    'algolia': lambda t: _check_pair('Algolia', t, 2, 'APPLICATION-ID:ADMIN-API-KEY'),
    'upstash': lambda t: _check_pair('Upstash', t, 2, 'email:API-key', True),
    'cloudinary': lambda t: _check_pair('Cloudinary', t, 3, 'cloud-name:API-key:API-secret'),
    'zapier': lambda t: ({'valid': True, 'account_name': 'Zapier webhook', 'account_id': None}
                         if t.startswith('https://hooks.zapier.com/') else
                         {'valid': False, 'error': 'Zapier: collez l\'URL du webhook (https://hooks.zapier.com/...)'}),
}


# ============================================================
# DÉPLOIEMENT
# ============================================================

def deploy_to_platform(
    user_id: int,
    slug: str,
    files: list,
    project_name: str,
    framework: str = 'static',
) -> dict:
    """
    Déploie un projet vers une plateforme externe.

    Args:
        user_id: ID utilisateur Mindus Forge
        slug: 'vercel', 'netlify', etc.
        files: [{'path': 'index.html', 'content': '...'}, ...]
        project_name: nom du projet (slug URL)
        framework: 'static', 'next', 'react', 'python-flask'...

    Returns:
        {
            'success': bool,
            'url': str,              # URL publique du site
            'deployment_id': str,    # ID du déploiement
            'error': str,            # si échec
        }
    """
    conn = get_user_connection(user_id, slug)
    if not conn:
        return {
            'success': False,
            'error': f'Vous devez d\'abord connecter {slug} dans les plugins',
        }

    token = get_connection_token(conn)
    if not token:
        return {'success': False, 'error': 'Token manquant pour cette plateforme'}

    # Met à jour last_used_at
    try:
        conn.touch()
        db.session.commit()
    except Exception:
        db.session.rollback()

    try:
        if slug == 'vercel':
            return _deploy_vercel(token, files, project_name, framework)
        elif slug == 'netlify':
            return _deploy_netlify(token, files, project_name, framework)
        elif slug == 'render':
            return _deploy_render(user_id, files, project_name, framework)
        elif slug == 'cloudflare':
            return _deploy_cloudflare(token, files, project_name, framework, getattr(conn, 'account_id', None))
        else:
            return {
                'success': False,
                'error': f'Déploiement pour "{slug}" pas encore supporté',
            }

    except requests.Timeout:
        return {'success': False, 'error': f'{slug}: timeout lors du déploiement'}
    except Exception as e:
        logger.error(f"❌ Erreur deploy_to_platform({slug}): {e}")
        import traceback
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


# --- Adaptateurs par plateforme ---

# Mapping des frameworks Mindus Forge -> slugs officiels Vercel
VERCEL_FRAMEWORK_MAP = {
    'static': None,
    'html': None,
    'vanilla': None,
    'next': 'nextjs',
    'nextjs': 'nextjs',
    'react': 'vite',          # un projet React moderne = Vite
    'cra': 'create-react-app',
    'vite': 'vite',
    'vue': 'vue',
    'nuxt': 'nuxtjs',
    'svelte': 'svelte',
    'sveltekit': 'sveltekit-1',
    'angular': 'angular',
    'astro': 'astro',
}


def _vercel_slugify(name: str) -> str:
    """
    Vercel exige : minuscules, [a-z0-9._-], max 100 car., pas de '---'.
    """
    import re
    slug = (name or '').strip().lower()
    slug = re.sub(r'[^a-z0-9._-]+', '-', slug)
    slug = re.sub(r'-{2,}', '-', slug).strip('-._')
    return (slug or 'mindus-site')[:100]


def _vercel_clean_files(files: list) -> list:
    """Normalise les chemins et contenus pour l'API Vercel."""
    cleaned = []
    seen = set()
    for f in files:
        path = str(f.get('path', '')).replace('\\', '/').strip()
        while path.startswith('./') or path.startswith('/'):
            path = path[2:] if path.startswith('./') else path[1:]
        if not path or path in seen:
            continue
        seen.add(path)
        content = f.get('content', '')
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False, indent=2)
        cleaned.append({'file': path, 'data': content, 'encoding': 'utf-8'})
    return cleaned


def _vercel_error_message(r) -> str:
    """Extrait un message lisible d'une réponse d'erreur Vercel."""
    try:
        err = r.json().get('error', {})
        code = err.get('code', '')
        msg = err.get('message', '')
        return f"{code}: {msg}".strip(': ') or r.text[:300]
    except Exception:
        return r.text[:300]


def _vercel_get_team_ids(token: str) -> list:
    """Liste les teams accessibles avec ce token (pour les tokens scopés)."""
    try:
        r = requests.get(
            'https://api.vercel.com/v2/teams',
            headers={'Authorization': f'Bearer {token}'},
            timeout=DEFAULT_TIMEOUT,
        )
        if r.status_code == 200:
            return [t.get('id') for t in r.json().get('teams', []) if t.get('id')]
    except Exception as e:
        logger.warning(f"Vercel: impossible de lister les teams: {e}")
    return []


def _vercel_wait_until_ready(token: str, deployment_id: str, team_id=None,
                             max_wait: int = 55) -> dict:
    """
    Interroge Vercel jusqu'à READY / ERROR / CANCELED (ou timeout).
    Retourne le dict du déploiement (ou {} si indisponible).
    """
    import time
    deadline = time.time() + max_wait
    last = {}
    params = {'teamId': team_id} if team_id else {}
    while time.time() < deadline:
        try:
            r = requests.get(
                f'https://api.vercel.com/v13/deployments/{deployment_id}',
                headers={'Authorization': f'Bearer {token}'},
                params=params,
                timeout=DEFAULT_TIMEOUT,
            )
            if r.status_code == 200:
                last = r.json()
                state = last.get('readyState') or last.get('status')
                if state in ('READY', 'ERROR', 'CANCELED'):
                    return last
        except Exception as e:
            logger.warning(f"Vercel poll: {e}")
        time.sleep(2.5)
    return last


def _deploy_vercel(
    token: str, files: list, project_name: str, framework: str
) -> dict:
    """
    Déploie via l'API Vercel (v13/deployments).

    Corrections par rapport à l'ancienne version :
      - nom de projet nettoyé (règles Vercel)
      - frameworks convertis vers les slugs Vercel (next -> nextjs, ...)
      - chemins de fichiers normalisés + encoding explicite
      - support des tokens scopés à une team (teamId)
      - attente de l'état READY et remontée des erreurs de build
      - URL renvoyée = alias de production (publique), pas l'URL de
        déploiement protégée par l'authentification Vercel
    """
    project_name = _vercel_slugify(project_name)
    framework = (framework or 'static').strip().lower()
    vercel_framework = VERCEL_FRAMEWORK_MAP.get(framework, None)

    vfiles = _vercel_clean_files(files)
    if not vfiles:
        return {'success': False, 'error': 'Vercel: aucun fichier valide à déployer'}

    paths = {f['file'] for f in vfiles}
    if framework in ('static', 'html', 'vanilla') and 'index.html' not in paths:
        return {
            'success': False,
            'error': (
                "Vercel: un site statique doit contenir un fichier "
                "'index.html' à la racine du projet."
            ),
        }

    project_settings = {'framework': vercel_framework}
    if vercel_framework is None:
        # Site statique pur : aucun build
        project_settings.update({
            'buildCommand': None,
            'outputDirectory': None,
            'installCommand': None,
        })

    payload = {
        'name': project_name,
        'files': vfiles,
        'projectSettings': project_settings,
        'target': 'production',
    }
    headers = {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json',
    }
    base_params = {'forceNew': '1', 'skipAutoDetectionConfirmation': '1'}

    def _post(team_id=None):
        params = dict(base_params)
        if team_id:
            params['teamId'] = team_id
        return requests.post(
            'https://api.vercel.com/v13/deployments',
            headers=headers, params=params, json=payload, timeout=60,
        )

    team_id = None
    r = _post()

    # Token scopé à une team : on réessaie avec chaque teamId accessible
    if r.status_code in (400, 401, 403, 404):
        msg = _vercel_error_message(r).lower()
        if r.status_code == 403 or 'team' in msg or 'scope' in msg or 'forbidden' in msg:
            for tid in _vercel_get_team_ids(token)[:3]:
                r2 = _post(tid)
                if r2.status_code in (200, 201):
                    r, team_id = r2, tid
                    break

    if r.status_code not in (200, 201):
        return {
            'success': False,
            'error': f'Vercel: HTTP {r.status_code} — {_vercel_error_message(r)}',
        }

    d = r.json()
    deployment_id = d.get('id')
    state = d.get('readyState') or d.get('status')

    # Attendre la fin du build (les sites statiques sont prêts en quelques secondes)
    if deployment_id and state not in ('READY', 'ERROR', 'CANCELED'):
        final = _vercel_wait_until_ready(token, deployment_id, team_id)
        if final:
            d = final
            state = d.get('readyState') or d.get('status')

    if state in ('ERROR', 'CANCELED'):
        detail = d.get('errorMessage') or (d.get('error') or {}).get('message') or 'build échoué'
        return {
            'success': False,
            'error': f'Vercel: le build a échoué ({state}) — {detail}',
            'deployment_id': deployment_id,
        }

    # URL publique : alias de production en priorité
    aliases = d.get('alias') or []
    public_host = None
    for a in aliases:
        if a.endswith('.vercel.app') and a.startswith(project_name):
            public_host = a
            break
    if not public_host and aliases:
        public_host = aliases[0]
    if not public_host:
        public_host = f'{project_name}.vercel.app'

    url = f'https://{public_host}'
    result = {
        'success': True,
        'url': url,
        'deployment_url': f"https://{d.get('url', '')}" if d.get('url') else None,
        'deployment_id': deployment_id,
        'state': state or 'QUEUED',
        'project_name': project_name,
    }
    if state != 'READY':
        result['note'] = (
            "Le déploiement est créé mais le build n'est pas encore terminé ; "
            "le site sera en ligne dans quelques instants."
        )
    return result


def _deploy_direct(slug: str, token: str, files: list, project_name: str, framework: str = 'static',
                   account_id: str = None) -> dict:
    """Netlify / Cloudflare Pages : mêmes adaptateurs que la page « Deploy a website » (hosting_providers.py).
    Sites statiques uniquement ; un nom déjà pris chez le fournisseur reçoit un suffixe."""
    from hosting_providers import ADAPTERS, ProviderError, NameTakenError, PROVIDER_LABELS, provider_variant_name
    import forge_autofix
    label = PROVIDER_LABELS.get(slug, slug)
    if (framework or 'static').lower() not in ('static', 'html', 'vanilla'):
        return {'success': False, 'error': f"{label} n'héberge ici que des sites statiques (HTML/CSS/JS). Framework demandé : {framework}."}
    clean, _notes = forge_autofix.normalize_files([{'path': f.get('path'), 'content': f.get('content')} for f in files or []])
    if not clean:
        return {'success': False, 'error': 'Aucun fichier à déployer.'}
    try:
        adapter = ADAPTERS[slug](token, account_id) if slug == 'cloudflare' else ADAPTERS[slug](token)
        base = _vercel_slugify(project_name)[:50]
        name = base
        for _attempt in range(4):
            try:
                res = adapter.create_project(name, clean)
                return {'success': True, 'url': res['url'], 'deployment_id': res['service_id'], 'project_name': name}
            except NameTakenError:
                name = provider_variant_name(base)
        return {'success': False, 'error': f"{label} : aucun nom de site disponible pour « {base} »."}
    except ProviderError as e:
        return {'success': False, 'error': str(e)}


def _deploy_netlify(token: str, files: list, project_name: str, framework: str = 'static') -> dict:
    """Netlify : envoi direct des fichiers (archive zip) par l'API, comme sur la page « Deploy a website »."""
    return _deploy_direct('netlify', token, files, project_name, framework)


def _deploy_render(
    user_id: int, files: list, project_name: str, framework: str
) -> dict:
    """
    Render déploie depuis un dépôt Git : hosting_service crée le dépôt GitHub du site,
    le service Render, garde chaque version chez nous et surveille le site.
    """
    from hosting_service import host_project_for_chat
    return host_project_for_chat(user_id, project_name, files, framework)


def _deploy_cloudflare(token: str, files: list, project_name: str, framework: str = 'static',
                       account_id: str = None) -> dict:
    """Cloudflare Pages : envoi direct des fichiers (protocole « wrangler pages deploy »). L'identifiant du compte est
    lu à la connexion du plugin, ou retrouvé automatiquement."""
    return _deploy_direct('cloudflare', token, files, project_name, framework, account_id)

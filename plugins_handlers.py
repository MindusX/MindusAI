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
        return UserPluginConnection.query.filter_by(
            user_id=user_id, plugin_slug=slug, is_active=True
        ).first()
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
    r = requests.get(
        'https://api.cloudflare.com/client/v4/user/tokens/verify',
        headers={'Authorization': f'Bearer {token}'},
        timeout=DEFAULT_TIMEOUT,
    )
    if r.status_code == 200:
        d = r.json()
        if d.get('success'):
            return {
                'valid': True,
                'account_name': 'Cloudflare Account',
                'account_id': None,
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
    r = requests.get(
        'https://api.bitbucket.org/2.0/user',
        headers={'Authorization': f'Bearer {token}'},
        timeout=DEFAULT_TIMEOUT,
    )
    if r.status_code == 200:
        d = r.json()
        return {
            'valid': True,
            'account_id': d.get('uuid'),
            'account_name': d.get('username') or d.get('display_name'),
        }
    return {'valid': False, 'error': f'Bitbucket: HTTP {r.status_code}'}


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
            return _deploy_netlify(token, files, project_name)
        elif slug == 'render':
            return _deploy_render(token, files, project_name, framework)
        elif slug == 'cloudflare':
            return _deploy_cloudflare(token, files, project_name)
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

def _deploy_vercel(
    token: str, files: list, project_name: str, framework: str
) -> dict:
    """Déploie via l'API Vercel (v13/deployments)."""
    payload = {
        'name': project_name,
        'files': [
            {'file': f['path'], 'data': f['content']}
            for f in files
        ],
        'projectSettings': {
            'framework': None if framework == 'static' else framework,
        },
        'target': 'production',
    }
    r = requests.post(
        'https://api.vercel.com/v13/deployments',
        headers={
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json',
        },
        json=payload,
        timeout=60,
    )
    if r.status_code in (200, 201):
        d = r.json()
        return {
            'success': True,
            'url': f"https://{d.get('url', 'unknown')}",
            'deployment_id': d.get('id'),
        }
    return {
        'success': False,
        'error': f'Vercel: HTTP {r.status_code} — {r.text[:300]}',
    }


def _deploy_netlify(token: str, files: list, project_name: str) -> dict:
    """Déploie via l'API Netlify (create site + deploy files)."""
    # 1. Crée un site
    site_resp = requests.post(
        'https://api.netlify.com/api/v1/sites',
        headers={
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json',
        },
        json={'name': project_name},
        timeout=30,
    )
    if site_resp.status_code not in (200, 201):
        return {
            'success': False,
            'error': f'Netlify site creation failed: HTTP {site_resp.status_code}',
        }

    site = site_resp.json()
    site_id = site.get('id')

    # 2. Upload les fichiers
    files_dict = {f['path']: f['content'] for f in files}
    deploy_resp = requests.post(
        f'https://api.netlify.com/api/v1/sites/{site_id}/deploys',
        headers={
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json',
        },
        json={'files': files_dict},
        timeout=60,
    )
    if deploy_resp.status_code in (200, 201):
        d = deploy_resp.json()
        return {
            'success': True,
            'url': d.get('ssl_url') or d.get('url'),
            'deployment_id': d.get('id'),
        }
    return {
        'success': False,
        'error': f'Netlify deploy failed: HTTP {deploy_resp.status_code}',
    }


def _deploy_render(
    token: str, files: list, project_name: str, framework: str
) -> dict:
    """
    Render nécessite un dépôt Git.
    On renvoie donc une erreur explicite pour l'instant.
    """
    return {
        'success': False,
        'error': (
            'Render nécessite un dépôt Git. '
            'Utilisez d\'abord GitHub/GitLab pour pousser le code, '
            'puis connectez Render avec l\'URL du repo.'
        ),
    }


def _deploy_cloudflare(token: str, files: list, project_name: str) -> dict:
    """
    Cloudflare Pages : nécessite l'account ID + project name.
    On renvoie une erreur explicite pour l'instant.
    """
    return {
        'success': False,
        'error': (
            'Cloudflare Pages nécessite un account_id et un project_name. '
            'Configurez-les d\'abord dans les options du plugin.'
        ),
    }

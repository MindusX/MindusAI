"""
chat_tools_handlers.py
======================
Implémentation des tools du chat IA.

Chaque handler retourne un dict standardisé :
{
    'success': bool,
    'data': Any,              # Données de succès (url, files, etc.)
    'error': str | None,      # Message d'erreur (si échec)
    'platform': str | None,   # Nom affichable (Vercel, Render, ...)
    'action_url': str | None, # URL d'action (ex: /plugins#vercel)
    'action_label': str | None, # Label du bouton
}
"""

import logging
from typing import Optional

from prompts_deploy import (
    get_platform_display_name,
    get_platform_specific_prompt,
)

logger = logging.getLogger(__name__)


# ============================================================
# HELPERS INTERNES
# ============================================================

def _error(
    message: str,
    platform: str = None,
    action_url: str = None,
    action_label: str = None,
    code: str = None,
) -> dict:
    """Crée un dict d'erreur standardisé."""
    return {
        'success': False,
        'error': message,
        'platform': get_platform_display_name(platform) if platform else None,
        'action_url': action_url,
        'action_label': action_label,
        'code': code,
        'data': None,
    }


def _ok(data: dict = None, platform: str = None) -> dict:
    """Crée un dict de succès standardisé."""
    return {
        'success': True,
        'data': data or {},
        'error': None,
        'platform': get_platform_display_name(platform) if platform else None,
        'action_url': None,
        'action_label': None,
    }


def _plugins_url(platform: str = None) -> str:
    """URL vers la page plugins (avec ancre si platform fournie)."""
    if platform:
        return f"/plugins#{platform}"
    return "/plugins"


# ============================================================
# HANDLER 1 : deploy_website
# ============================================================

def handle_deploy_website(
    user_id: int,
    platform: str,
    project_name: str,
    files: list,
    framework: str = 'static',
) -> dict:
    """
    Déploie un site web sur une plateforme connectée.
    
    Args:
        user_id: ID utilisateur
        platform: Slug de la plateforme (vercel, netlify, etc.)
        project_name: Nom du projet
        files: Liste de {path, content}
        framework: Framework utilisé
    
    Returns:
        Dict standardisé.
    """
    platform = (platform or '').strip().lower()
    platform_name = get_platform_display_name(platform) if platform else ''
    project_name = (project_name or '').strip()
    framework = _normalize_framework(framework)
    files = _coerce_files(files)

    # ------------------------------------------------------------
    # 1. Validation des inputs
    # ------------------------------------------------------------
    if not platform:
        return _error("Platform is required", code='MISSING_PLATFORM')

    if not project_name:
        return _error(
            "Project name is required",
            platform=platform,
            code='MISSING_PROJECT_NAME',
        )

    if not files or not isinstance(files, list):
        return _error(
            "Files are required (non-empty list)",
            platform=platform,
            code='MISSING_FILES',
        )

    # Validation des fichiers
    for i, f in enumerate(files):
        if not isinstance(f, dict):
            return _error(
                f"File at index {i} is not an object",
                platform=platform,
                code='INVALID_FILE_FORMAT',
            )
        if not f.get('path'):
            return _error(
                f"File at index {i} has no 'path'",
                platform=platform,
                code='MISSING_FILE_PATH',
            )
        if f.get('content') is None:
            return _error(
                f"File at index {i} has no 'content'",
                platform=platform,
                code='MISSING_FILE_CONTENT',
            )

    # ------------------------------------------------------------
    # 2. Vérifier que la plateforme existe dans le catalogue
    # ------------------------------------------------------------
    try:
        from plugins_config import get_plugin_config
        config = get_plugin_config(platform)
        if not config:
            return _error(
                f"Plateforme '{platform}' inconnue",
                code='UNKNOWN_PLATFORM',
            )
    except Exception as e:
        logger.warning(f"Impossible de vérifier la config: {e}")

    # ------------------------------------------------------------
    # 3. Vérifier que l'utilisateur a connecté la plateforme
    # ------------------------------------------------------------
    try:
        from plugins_handlers import get_user_connection
        connection = get_user_connection(user_id, platform)
        if not connection:
            return _error(
                f"{platform_name} n'est pas encore connecté à votre compte",
                platform=platform,
                action_url=_plugins_url(platform),
                action_label=f"Connecter {platform_name}",
                code='NOT_CONNECTED',
            )
    except Exception as e:
        logger.error(f"Erreur vérification connexion: {e}")
        return _error(
            f"Impossible de vérifier la connexion {platform_name}",
            platform=platform,
            code='CONNECTION_CHECK_FAILED',
        )

    # ------------------------------------------------------------
    # 4. Vérifier que le framework est supporté
    # ------------------------------------------------------------
    try:
        supported = config.get('supported_frameworks', [])
        if supported and 'all' not in supported and framework not in supported:
            return _error(
                f"Le framework '{framework}' n'est pas supporté par {platform_name}. "
                f"Frameworks supportés : {', '.join(supported)}",
                platform=platform,
                code='UNSUPPORTED_FRAMEWORK',
            )
    except Exception:
        pass

    # ------------------------------------------------------------
    # 5. Appeler deploy_to_platform()
    # ------------------------------------------------------------
    try:
        from plugins_handlers import deploy_to_platform

        logger.info(
            f"[deploy_website] Déploiement {len(files)} fichiers sur {platform} "
            f"pour user {user_id} (projet: {project_name})"
        )

        result = deploy_to_platform(
            user_id=user_id,
            slug=platform,
            files=files,
            project_name=project_name,
            framework=framework,
        )

        # --------------------------------------------------------
        # 6. Traiter le résultat
        # --------------------------------------------------------
        if result.get('success'):
            url = result.get('url', '')
            deployment_id = result.get('deployment_id', '')

            logger.info(f"[deploy_website] ✅ Succès {platform_name}: {url}")

            return _ok(
                data={
                    'url': url,
                    'deployment_id': deployment_id,
                    'project_name': result.get('project_name') or project_name,
                    'files_count': len(files),
                    'state': result.get('state'),
                    'note': result.get('note'),
                    'deployment_url': result.get('deployment_url'),
                    'platform_display_name': platform_name,
                    'dashboard_url': _get_dashboard_url(platform, deployment_id),
                },
                platform=platform,
            )

        else:
            # --------------------------------------------------
            # Erreur retournée par deploy_to_platform
            # --------------------------------------------------
            error_msg = result.get('error', 'Déploiement échoué')

            # Détecter le type d'erreur pour un message plus clair
            error_code, error_hint = _classify_deploy_error(error_msg, platform)

            logger.warning(
                f"[deploy_website] ❌ Échec {platform_name}: {error_msg} "
                f"(code: {error_code})"
            )

            # Si l'erreur est liée au token, proposer de reconnecter
            action_url = None
            action_label = None
            if error_code in ('INVALID_TOKEN', 'EXPIRED_TOKEN', 'AUTH_FAILED'):
                action_url = _plugins_url(platform)
                action_label = f"Reconnecter {platform_name}"

            full_error = error_msg
            if error_hint:
                full_error = f"{error_msg}\n\n{error_hint}"

            return _error(
                full_error,
                platform=platform,
                action_url=action_url,
                action_label=action_label,
                code=error_code,
            )

    except Exception as e:
        logger.error(f"[deploy_website] Exception: {e}")
        import traceback
        traceback.print_exc()
        return _error(
            f"Erreur interne lors du déploiement sur {platform_name} : {str(e)}",
            platform=platform,
            code='INTERNAL_ERROR',
        )


_FRAMEWORK_ALIASES = {
    '': 'static', 'html': 'static', 'vanilla': 'static', 'website': 'static',
    'html/css/js': 'static', 'html-css-js': 'static', 'plain': 'static',
    'nextjs': 'next', 'next.js': 'next',
    'reactjs': 'react', 'react.js': 'react',
    'vuejs': 'vue', 'vue.js': 'vue',
    'nuxtjs': 'nuxt', 'sveltekit': 'svelte',
}


def _normalize_framework(framework) -> str:
    """Ramène les variantes envoyées par l'IA vers un slug connu."""
    fw = str(framework or 'static').strip().lower()
    return _FRAMEWORK_ALIASES.get(fw, fw)


def _coerce_files(files):
    """
    Certains modèles (Llama/Groq) envoient `files` sous forme de string JSON
    ou de dict {path: content}. On normalise en liste de {path, content}.
    """
    import json as _json
    if isinstance(files, str):
        try:
            files = _json.loads(files)
        except Exception:
            return files
    if isinstance(files, dict):
        if 'path' in files and 'content' in files:
            files = [files]
        else:
            files = [{'path': k, 'content': v} for k, v in files.items()]
    if isinstance(files, list):
        out = []
        for f in files:
            if isinstance(f, dict):
                f = dict(f)
                if 'path' not in f:
                    f['path'] = f.get('name') or f.get('filename') or f.get('file')
                if 'content' not in f:
                    f['content'] = f.get('code') or f.get('data') or f.get('text')
            out.append(f)
        return out
    return files


def _classify_deploy_error(error_msg: str, platform: str) -> tuple:
    """
    Classe une erreur de déploiement pour produire un message clair.
    
    Returns:
        (error_code, hint)
    """
    error_lower = (error_msg or '').lower()
    platform_name = get_platform_display_name(platform)

    if 'token' in error_lower and ('invalid' in error_lower or 'expired' in error_lower):
        return 'INVALID_TOKEN', f"Votre token {platform_name} est invalide ou expiré. Reconnectez-le."

    if 'unauthorized' in error_lower or '401' in error_lower or '403' in error_lower:
        return 'AUTH_FAILED', f"Authentification {platform_name} refusée. Vérifiez votre token."

    if 'build a échoué' in error_lower or 'build failed' in error_lower:
        return 'BUILD_FAILED', (
            f"Le build {platform_name} a échoué. Corrige les fichiers "
            f"(voir le détail ci-dessus) puis redéploie."
        )

    if 'index.html' in error_lower:
        return 'MISSING_INDEX', "Ajoute un fichier index.html à la racine du projet."

    if 'invalid_name' in error_lower or 'project name' in error_lower:
        return 'INVALID_PROJECT_NAME', "Utilise un nom en minuscules, sans espaces (ex: mon-site)."

    if 'timeout' in error_lower:
        return 'TIMEOUT', f"{platform_name} ne répond pas. Réessayez dans quelques instants."

    if 'not support' in error_lower or 'not yet' in error_lower:
        return 'NOT_SUPPORTED', f"Le déploiement direct sur {platform_name} n'est pas encore supporté."

    if 'rate limit' in error_lower or '429' in error_lower:
        return 'RATE_LIMIT', f"Limite de requêtes atteinte sur {platform_name}. Attendez quelques minutes."

    if 'quota' in error_lower:
        return 'QUOTA_EXCEEDED', f"Quota {platform_name} dépassé. Vérifiez votre compte."

    return 'DEPLOY_FAILED', None


def _get_dashboard_url(platform: str, deployment_id: str = '') -> str:
    """Retourne l'URL du dashboard de la plateforme (si connue)."""
    urls = {
        'vercel': 'https://vercel.com/dashboard',
        'netlify': 'https://app.netlify.com',
        'cloudflare': 'https://dash.cloudflare.com',
        'render': 'https://dashboard.render.com',
        'railway': 'https://railway.app/dashboard',
        'flyio': 'https://fly.io/dashboard',
        'firebase': 'https://console.firebase.google.com',
        'heroku': 'https://dashboard.heroku.com/apps',
        'digitalocean': 'https://cloud.digitalocean.com/apps',
        'github': 'https://github.com',
    }
    return urls.get(platform, '')


# ============================================================
# HANDLER 2 : list_connected_platforms
# ============================================================

def handle_list_connected_platforms(user_id: int) -> dict:
    """
    Retourne la liste des plateformes connectées par l'utilisateur.
    """
    try:
        from plugins_handlers import list_user_connections, list_plugins

        connections = list_user_connections(user_id)
        all_plugins = list_plugins()

        connected_slugs = {c['plugin_slug'] for c in connections}
        connected_display = [
            {
                'slug': slug,
                'name': get_platform_display_name(slug),
                'account_name': next(
                    (c.get('account_name') for c in connections if c['plugin_slug'] == slug),
                    None,
                ),
            }
            for slug in connected_slugs
        ]

        available = [
            {
                'slug': p['slug'],
                'name': get_platform_display_name(p['slug']),
                'category': p.get('category'),
            }
            for p in all_plugins
            if p['slug'] not in connected_slugs
        ]

        return _ok(data={
            'connected': connected_display,
            'connected_count': len(connected_display),
            'available': available,
            'available_count': len(available),
            'plugins_url': '/plugins',
        })

    except Exception as e:
        logger.error(f"[list_connected_platforms] Exception: {e}")
        return _error(
            f"Impossible de récupérer les plateformes connectées: {str(e)}",
            code='INTERNAL_ERROR',
        )


# ============================================================
# HANDLER 3 : list_available_platforms
# ============================================================

def handle_list_available_platforms(
    user_id: int,
    category: Optional[str] = None,
) -> dict:
    """
    Retourne toutes les plateformes supportées (connectées ou non).
    """
    try:
        from plugins_handlers import list_plugins

        plugins = list_plugins(category=category)

        formatted = [
            {
                'slug': p['slug'],
                'name': get_platform_display_name(p['slug']),
                'category': p.get('category'),
                'description': p.get('description'),
                'is_popular': p.get('is_popular', False),
                'auth_type': p.get('auth_type'),
                'docs_url': p.get('docs_url'),
            }
            for p in plugins
        ]

        return _ok(data={
            'platforms': formatted,
            'count': len(formatted),
            'category_filter': category,
        })

    except Exception as e:
        logger.error(f"[list_available_platforms] Exception: {e}")
        return _error(
            f"Impossible de lister les plateformes: {str(e)}",
            code='INTERNAL_ERROR',
        )


# ============================================================
# HANDLER 4 : suggest_platform_connection
# ============================================================

def handle_suggest_connection(user_id: int, platform: str) -> dict:
    """
    Suggère la connexion d'une plateforme (retourne le lien + la doc).
    """
    if not platform:
        return _error("Platform is required", code='MISSING_PLATFORM')

    platform_name = get_platform_display_name(platform)

    try:
        from plugins_config import get_plugin_config
        config = get_plugin_config(platform)

        if not config:
            return _error(
                f"Plateforme '{platform}' inconnue",
                code='UNKNOWN_PLATFORM',
            )

        docs_url = config.get('docs_url')
        auth_type = config.get('auth_type', 'api_key')

        return _ok(data={
            'slug': platform,
            'name': platform_name,
            'plugins_url': _plugins_url(platform),
            'docs_url': docs_url,
            'auth_type': auth_type,
            'instructions': get_platform_specific_prompt(platform) or None,
            'message': (
                f"Pour déployer sur {platform_name}, vous devez d'abord "
                f"connecter la plateforme sur {_plugins_url(platform)}"
            ),
        })

    except Exception as e:
        logger.error(f"[suggest_platform_connection] Exception: {e}")
        return _error(
            f"Impossible de suggérer la connexion: {str(e)}",
            platform=platform,
            code='INTERNAL_ERROR',
        )


# ============================================================
# HANDLER 5 : get_platform_status
# ============================================================

def handle_get_platform_status(user_id: int, platform: str) -> dict:
    """
    Vérifie le statut de connexion d'une plateforme.
    """
    if not platform:
        return _error("Platform is required", code='MISSING_PLATFORM')

    platform_name = get_platform_display_name(platform)

    try:
        from plugins_handlers import get_user_connection

        connection = get_user_connection(user_id, platform)

        if not connection:
            return _ok(data={
                'slug': platform,
                'name': platform_name,
                'connected': False,
                'plugins_url': _plugins_url(platform),
            })

        return _ok(data={
            'slug': platform,
            'name': platform_name,
            'connected': True,
            'account_name': connection.account_name,
            'account_id': connection.account_id,
            'scopes': connection.scopes,
            'connected_at': (
                connection.connected_at.isoformat()
                if connection.connected_at else None
            ),
            'is_expired': connection.is_token_expired(),
        })

    except Exception as e:
        logger.error(f"[get_platform_status] Exception: {e}")
        return _error(
            f"Impossible de vérifier le statut: {str(e)}",
            platform=platform,
            code='INTERNAL_ERROR',
        )


# ============================================================
# HANDLER 6 : prepare_deployment
# ============================================================

def handle_prepare_deploy(
    user_id: int,
    platform: str,
    framework: str = 'static',
) -> dict:
    """
    Vérifie qu'un déploiement est possible AVANT la génération des fichiers.
    
    Retourne :
      - Si la plateforme existe
      - Si l'utilisateur l'a connectée
      - Si le framework est supporté
      - Les infos nécessaires pour réussir le déploiement
    """
    if not platform:
        return _error("Platform is required", code='MISSING_PLATFORM')

    platform_name = get_platform_display_name(platform)

    # 1. Vérifier que la plateforme existe
    try:
        from plugins_config import get_plugin_config
        config = get_plugin_config(platform)
        if not config:
            return _error(
                f"Plateforme '{platform}' inconnue",
                code='UNKNOWN_PLATFORM',
            )
    except Exception as e:
        logger.error(f"[prepare_deployment] Erreur config: {e}")
        return _error(
            "Erreur interne de configuration",
            platform=platform,
            code='INTERNAL_ERROR',
        )

    # 2. Vérifier que la plateforme est connectée
    try:
        from plugins_handlers import get_user_connection
        connection = get_user_connection(user_id, platform)
        if not connection:
            return _error(
                f"{platform_name} n'est pas connecté",
                platform=platform,
                action_url=_plugins_url(platform),
                action_label=f"Connecter {platform_name}",
                code='NOT_CONNECTED',
            )

        if connection.is_token_expired():
            return _error(
                f"Le token {platform_name} est expiré",
                platform=platform,
                action_url=_plugins_url(platform),
                action_label=f"Reconnecter {platform_name}",
                code='EXPIRED_TOKEN',
            )
    except Exception as e:
        logger.error(f"[prepare_deployment] Erreur connexion: {e}")
        return _error(
            "Erreur de vérification de connexion",
            platform=platform,
            code='CONNECTION_CHECK_FAILED',
        )

    # 3. Vérifier le framework
    supported = config.get('supported_frameworks', [])
    framework_ok = (
        not supported or 'all' in supported or framework in supported
    )

    return _ok(data={
        'slug': platform,
        'name': platform_name,
        'connected': True,
        'framework': framework,
        'framework_supported': framework_ok,
        'supported_frameworks': supported,
        'account_name': connection.account_name,
        'ready_to_deploy': framework_ok,
        'auth_type': config.get('auth_type'),
        'docs_url': config.get('docs_url'),
        'message': (
            f"✅ {platform_name} est prêt pour le déploiement "
            f"(compte: {connection.account_name or 'inconnu'})"
            if framework_ok else
            f"⚠️ Le framework '{framework}' n'est pas supporté par {platform_name}. "
            f"Supportés : {', '.join(supported)}"
        ),
    }, platform=platform)


# ============================================================
# HANDLER : get_deploy_logs / fix_deployment (logs Render + réparation automatique)
# ============================================================

def _find_hosted_site(user_id: int, project_name: str):
    from models_hosting import HostedSite
    q = HostedSite.query.filter_by(user_id=user_id)
    name = (project_name or '').strip().lower()
    if name:
        site = q.filter(HostedSite.name.ilike(name)).first() or q.filter(HostedSite.name.ilike(f'%{name}%')).first()
        if site:
            return site
        return None
    return q.order_by(HostedSite.updated_at.desc()).first()          # sans nom : le site le plus récent


def handle_get_deploy_logs(user_id: int, project_name: str = '', kind: str = 'all', lines: int = 100) -> dict:
    """Logs actuels d'un site hébergé sur Render (build + application) avec diagnostic de l'erreur."""
    try:
        import deploy_doctor
        site = _find_hosted_site(user_id, project_name)
        if not site:
            return _error("Aucun site hébergé de ce nom. Utilise le nom exact du site (ou laisse vide pour le plus récent).",
                          code='SITE_NOT_FOUND')
        out = deploy_doctor.read_logs(site, user_id, kind=kind if kind in ('all', 'build', 'app') else 'all',
                                      minutes=120, lines=max(20, min(int(lines or 100), 300)))
        rounds = deploy_doctor.recent_rounds(site.id, 4)
        if not out['ok']:
            return _error(out['error'] or 'Logs indisponibles', platform='render', code='LOGS_UNAVAILABLE')
        a = out.get('analysis') or {}
        return _ok(data={
            'site': site.name, 'status': site.status, 'url': site.public_url, 'last_error': site.error_message,
            'diagnosis': {'kind': a.get('kind'), 'summary': a.get('summary'), 'hints': a.get('hints')} if a else None,
            'deploys': out.get('deploys'), 'previous_fix_rounds': rounds,
            'logs': out['logs'][-9000:],
            'tip': "Si le diagnostic montre une erreur de code ou de dépendances, appelle fix_deployment : le système lit les logs, "
                   "corrige, teste en local et redéploie tout seul.",
        }, platform='render')
    except Exception as e:
        logger.error(f"[get_deploy_logs] Exception: {e}", exc_info=True)
        return _error(f"Impossible de lire les logs: {e}", platform='render', code='LOGS_ERROR')


def handle_fix_deployment(user_id: int, project_name: str = '') -> dict:
    """Lance la réparation automatique d'un backend hébergé sur Render (logs -> correction -> test local -> redéploiement)."""
    try:
        from flask import current_app
        import deploy_doctor
        site = _find_hosted_site(user_id, project_name)
        if not site:
            return _error("Aucun site hébergé de ce nom.", code='SITE_NOT_FOUND')
        if (site.provider or '') != 'render' or not site.provider_service_id:
            return _error("La réparation automatique ne fonctionne que pour un backend hébergé chez Render.", code='NOT_RENDER')
        started = deploy_doctor.start_heal(current_app._get_current_object(), site.id, user_id)
        if not started:
            return _ok(data={'site': site.name, 'started': False,
                             'note': 'Une réparation est déjà en cours pour ce site.'}, platform='render')
        return _ok(data={'site': site.name, 'started': True,
                         'note': "Réparation lancée en arrière-plan : le système lit les logs Render, l'IA corrige, le correctif est testé "
                                 "en local puis redéployé, en boucle jusqu'à ce que le site soit en ligne. Suivi : /api/hosting/sites/"
                                 f"{site.id}/doctor (ou rappelle get_deploy_logs dans une minute)."}, platform='render')
    except Exception as e:
        logger.error(f"[fix_deployment] Exception: {e}", exc_info=True)
        return _error(f"Impossible de lancer la réparation: {e}", platform='render', code='FIX_ERROR')


# ============================================================
# EXPORTS
# ============================================================

__all__ = [
    'handle_deploy_website',
    'handle_list_connected_platforms',
    'handle_list_available_platforms',
    'handle_suggest_connection',
    'handle_get_platform_status',
    'handle_prepare_deploy',
    'handle_get_deploy_logs',
    'handle_fix_deployment',
]

"""
plugins_routes.py
=================
Blueprint Flask pour l'API /api/plugins/*.

Routes exposées :
  GET    /api/plugins/list                → catalogue complet
  GET    /api/plugins/connected           → connexions actives de l'user
  POST   /api/plugins/<slug>/connect      → connexion via token API/PAT
  (OAuth « Install » : voir plugin_connect_routes.py — /plugins/connect/<slug>, /api/plugins/oauth/callback/<slug>)
  POST   /api/plugins/<slug>/disconnect   → déconnexion
  GET    /api/plugins/<slug>/status       → état de connexion
  POST   /api/plugins/deploy              → déploiement vers une plateforme
  GET    /api/plugins/deployments         → historique des déploiements (futur)
"""

import logging

from flask import Blueprint, request, jsonify, session

from handlers import login_required
from plugins_handlers import (
    list_plugins,
    list_user_connections,
    get_user_connection,
    connect_plugin_with_token,
    disconnect_plugin,
    deploy_to_platform,
)
from plugins_config import get_plugin_config

logger = logging.getLogger(__name__)

# ============================================================
# BLUEPRINT
# ============================================================
plugins_bp = Blueprint('plugins', __name__, url_prefix='/api/plugins')


# ============================================================
# HELPERS
# ============================================================

def _current_user_id() -> int:
    """Retourne l'ID user courant depuis la session."""
    return session.get('user_id')


def _json_error(message: str, status: int = 400) -> tuple:
    return jsonify({'success': False, 'error': message}), status


def _json_ok(data: dict = None) -> tuple:
    payload = {'success': True}
    if data:
        payload.update(data)
    return jsonify(payload), 200


# ============================================================
# CATALOGUE
# ============================================================

@plugins_bp.route('/list', methods=['GET'])
@login_required
def list_all_plugins():
    """
    Retourne le catalogue complet des plugins disponibles.

    Query params optionnels :
        ?category=host  (filtre par catégorie)
    """
    try:
        category = request.args.get('category')
        plugins = list_plugins(category=category)
        for p in plugins:                                    # indice « quoi coller » pour les clés composées (a:b)
            cfg = get_plugin_config(p.get('slug')) or {}
            if cfg.get('token_help'):
                p['token_help'] = cfg['token_help']
            try:                                              # « Install » en un clic disponible pour cette plateforme ?
                import plugin_oauth
                p['oauth_ready'] = plugin_oauth.is_ready(p.get('slug'))
                p['oauth_available'] = plugin_oauth.is_available(p.get('slug'))
            except Exception:
                p['oauth_ready'] = False
        return _json_ok({'plugins': plugins, 'count': len(plugins)})
    except Exception as e:
        logger.error(f"❌ Erreur list_all_plugins: {e}")
        return _json_error(str(e), 500)


@plugins_bp.route('/<slug>/guide', methods=['GET'])
@login_required
def plugin_guide_route(slug):
    """Guide « Créer ma clé » du plugin : lien direct, étapes, permissions, champs à remplir (traduits selon la langue)."""
    try:
        cfg = get_plugin_config(slug)
        if not cfg:
            return _json_error(f'Plugin "{slug}" inconnu', 404)
        from flask import session
        import plugin_guides
        return _json_ok({'guide': plugin_guides.get_guide(slug, cfg, session.get('language', 'en'))})
    except Exception as e:
        logger.error(f"❌ Erreur plugin_guide_route({slug}): {e}")
        return _json_error(str(e), 500)


# ============================================================
# CONNEXIONS
# ============================================================

@plugins_bp.route('/connected', methods=['GET'])
@login_required
def list_connected_plugins():
    """Retourne les plugins connectés par l'utilisateur courant."""
    try:
        user_id = _current_user_id()
        if not user_id:
            return _json_error('Non authentifié', 401)

        connections = list_user_connections(user_id)
        return _json_ok({
            'connected': connections,
            'count': len(connections),
        })
    except Exception as e:
        logger.error(f"❌ Erreur list_connected_plugins: {e}")
        return _json_error(str(e), 500)


@plugins_bp.route('/<slug>/connect', methods=['POST'])
@login_required
def connect_plugin_route(slug):
    """
    Connecte une plateforme via un token API/PAT.

    Body JSON :
    {
        "token": "xxx",
        "account_name": "optional",     # sinon auto-détecté
        "account_id": "optional",       # sinon auto-détecté
        "validate": true                # optionnel, défaut true
    }
    """
    try:
        user_id = _current_user_id()
        if not user_id:
            return _json_error('Non authentifié', 401)

        # Vérifie que le plugin existe
        cfg = get_plugin_config(slug)
        if not cfg:
            return _json_error(f'Plugin "{slug}" inconnu', 404)

        data = request.get_json() or {}
        import plugin_guides
        token = (data.get('token') or '').strip()
        fields = data.get('fields')
        if isinstance(fields, dict) and fields:                 # champs séparés (email + jeton...) : assemblés ici, dans le bon ordre
            missing = plugin_guides.missing_fields(slug, fields)
            if missing:
                return jsonify({'success': False, 'error': 'Missing: ' + ', '.join(missing),
                                'friendly': {'message': 'Please fill in every field.', 'tips': []}}), 400
            token = plugin_guides.build_token(slug, fields)

        if not token:
            return _json_error('Token requis', 400)

        result = connect_plugin_with_token(
            user_id=user_id,
            slug=slug,
            token=token,
            account_id=data.get('account_id'),
            account_name=data.get('account_name'),
            validate=data.get('validate', True),
        )

        status = 200 if result.get('success') else 400
        if not result.get('success'):
            try:                                                # la raison en mots simples + quoi vérifier
                from flask import session
                fr = plugin_guides.friendly_error(slug, result.get('error') or '', cfg.get('name') or slug)
                lang = session.get('language', 'en')
                if lang != 'en':
                    fr = {'message': plugin_guides._tr(fr['message'], lang), 'tips': [plugin_guides._tr(t, lang) for t in fr['tips']]}
                result['friendly'] = fr
            except Exception:
                pass
        return jsonify(result), status

    except Exception as e:
        logger.error(f"❌ Erreur connect_plugin_route({slug}): {e}")
        import traceback
        traceback.print_exc()
        return _json_error(str(e), 500)


@plugins_bp.route('/<slug>/disconnect', methods=['POST'])
@login_required
def disconnect_plugin_route(slug):
    """Déconnecte une plateforme."""
    try:
        user_id = _current_user_id()
        if not user_id:
            return _json_error('Non authentifié', 401)

        ok = disconnect_plugin(user_id, slug)
        if ok:
            return _json_ok({'slug': slug, 'disconnected': True})
        return _json_error(f'Connexion "{slug}" introuvable', 404)

    except Exception as e:
        logger.error(f"❌ Erreur disconnect_plugin_route({slug}): {e}")
        return _json_error(str(e), 500)


@plugins_bp.route('/<slug>/status', methods=['GET'])
@login_required
def plugin_status_route(slug):
    """Retourne l'état de connexion d'une plateforme."""
    try:
        user_id = _current_user_id()
        if not user_id:
            return _json_error('Non authentifié', 401)

        conn = get_user_connection(user_id, slug)
        if conn:
            return _json_ok({
                'connected': True,
                'connection': conn.to_dict(),
            })
        return _json_ok({'connected': False})

    except Exception as e:
        logger.error(f"❌ Erreur plugin_status_route({slug}): {e}")
        return _json_error(str(e), 500)


# ============================================================
# DÉPLOIEMENT
# ============================================================

@plugins_bp.route('/deploy', methods=['POST'])
@login_required
def deploy_project_route():
    """
    Déploie un projet vers une plateforme connectée.

    Body JSON :
    {
        "platform": "vercel",
        "project_name": "mon-site",
        "framework": "static",
        "files": [
            {"path": "index.html", "content": "<html>...</html>"},
            {"path": "style.css", "content": "body { ... }"}
        ]
    }

    Retourne :
    {
        "success": true,
        "url": "https://mon-site.vercel.app",
        "deployment_id": "dpl_xxx"
    }
    """
    try:
        user_id = _current_user_id()
        if not user_id:
            return _json_error('Non authentifié', 401)

        data = request.get_json() or {}

        platform = (data.get('platform') or '').strip()
        project_name = (data.get('project_name') or '').strip()
        framework = data.get('framework', 'static')
        files = data.get('files') or []

        # Validations
        if not platform:
            return _json_error('"platform" requis', 400)
        if not project_name:
            return _json_error('"project_name" requis', 400)
        if not files or not isinstance(files, list):
            return _json_error('"files" doit être une liste non vide', 400)

        # Valide la structure des fichiers
        for i, f in enumerate(files):
            if not isinstance(f, dict):
                return _json_error(f'files[{i}] doit être un objet', 400)
            if not f.get('path'):
                return _json_error(f'files[{i}].path requis', 400)
            if f.get('content') is None:
                return _json_error(f'files[{i}].content requis', 400)

        # Vérifie que le plugin existe
        cfg = get_plugin_config(platform)
        if not cfg:
            return _json_error(f'Plateforme "{platform}" inconnue', 404)

        # Vérifie que le framework est supporté
        supported = cfg.get('supported_frameworks', [])
        if supported and 'all' not in supported and framework not in supported:
            return _json_error(
                f'Framework "{framework}" non supporté pour {platform}. '
                f'Supportés : {", ".join(supported)}',
                400,
            )

        # Vérifie que l'user est connecté à la plateforme
        conn = get_user_connection(user_id, platform)
        if not conn:
            return _json_error(
                f'Vous devez d\'abord connecter {platform} dans /plugins',
                400,
            )

        # Lance le déploiement
        logger.info(
            f"🚀 Déploiement vers {platform} pour user {user_id} "
            f"({len(files)} fichiers, framework={framework})"
        )
        result = deploy_to_platform(
            user_id=user_id,
            slug=platform,
            files=files,
            project_name=project_name,
            framework=framework,
        )

        if result.get('success'):
            logger.info(
                f"✅ Déploiement {platform} réussi : {result.get('url')}"
            )
            return _json_ok({
                'platform': platform,
                'project_name': project_name,
                'url': result.get('url'),
                'deployment_id': result.get('deployment_id'),
            })

        return _json_error(result.get('error', 'Échec du déploiement'), 400)

    except Exception as e:
        logger.error(f"❌ Erreur deploy_project_route: {e}")
        import traceback
        traceback.print_exc()
        return _json_error(str(e), 500)


# ============================================================
# HISTORIQUE DÉPLOIEMENTS (placeholder pour futur)
# ============================================================

@plugins_bp.route('/deployments', methods=['GET'])
@login_required
def list_deployments_route():
    """
    Retourne l'historique des déploiements de l'utilisateur.
    ⚠️ À implémenter : nécessite une table deployments.
    """
    try:
        user_id = _current_user_id()
        if not user_id:
            return _json_error('Non authentifié', 401)

        # Placeholder : retourne une liste vide pour l'instant
        # (à remplir quand la table deployments sera créée)
        return _json_ok({'deployments': [], 'count': 0})

    except Exception as e:
        logger.error(f"❌ Erreur list_deployments_route: {e}")
        return _json_error(str(e), 500)

@plugins_bp.route('/deploy-from-chat', methods=['POST'])
@login_required
def deploy_from_chat():
    """
    Route fallback si l'IA ne peut pas faire de tool calling.
    Body: {"platform": "vercel", "project_name": "...", "files": [...]}
    """
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'Non authentifié'}), 401

        data = request.get_json() or {}
        
        platform = (data.get('platform') or '').strip()
        project_name = (data.get('project_name') or '').strip()
        files = data.get('files') or []
        framework = data.get('framework', 'static')

        if not platform:
            return jsonify({'success': False, 'error': 'platform requis'}), 400
        if not project_name:
            return jsonify({'success': False, 'error': 'project_name requis'}), 400
        if not files or not isinstance(files, list):
            return jsonify({'success': False, 'error': 'files requis (liste non vide)'}), 400

        # Import protégé : si chat_tools_handlers n'existe pas, on retombe sur l'appel direct
        try:
            from chat_tools_handlers import handle_deploy_website
            result = handle_deploy_website(
                user_id=user_id,
                platform=platform,
                project_name=project_name,
                files=files,
                framework=framework,
            )
        except ImportError:
            # Fallback : appel direct à deploy_to_platform
            logger.warning("chat_tools_handlers non disponible, fallback vers deploy_to_platform")
            conn = get_user_connection(user_id, platform)
            if not conn:
                return jsonify({
                    'success': False,
                    'error': f'Vous devez d\'abord connecter {platform} dans /plugins',
                    'platform': platform,
                    'code': 'NOT_CONNECTED',
                }), 400
            
            deploy_result = deploy_to_platform(
                user_id=user_id,
                slug=platform,
                files=files,
                project_name=project_name,
                framework=framework,
            )
            result = {
                'success': deploy_result.get('success', False),
                'data': {
                    'url': deploy_result.get('url'),
                    'deployment_id': deploy_result.get('deployment_id'),
                } if deploy_result.get('success') else None,
                'error': deploy_result.get('error'),
                'platform': platform,
            }

        status = 200 if result.get('success') else 400
        return jsonify(result), status

    except Exception as e:
        logger.error(f"❌ Erreur deploy_from_chat: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500

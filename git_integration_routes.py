"""
git_integration_routes.py
=========================
Page « Connect your Git platform » et API associée.

  GET  /integrations                    page (connecter / déconnecter GitHub, GitLab ou Bitbucket)
  GET  /integrations/connect/<provider> démarre l'autorisation OAuth (utilise l'URL de retour DÉJÀ déclarée chez chaque fournisseur)
  GET  /api/git/status                  état de la connexion (jamais de jeton)
  POST /api/git/disconnect              déconnecte la plateforme actuelle

Une seule plateforme à la fois : tant qu'une plateforme est connectée, les deux autres sont refusées (code `disconnect_first`).
Le retour OAuth est traité dans routes.py (oauth_callback), lié à ce flux par le paramètre `state`.
"""
import logging
import time
from functools import wraps

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, session

import git_connection as gc

logger = logging.getLogger(__name__)
git_integration_bp = Blueprint('git_integration', __name__)

PROVIDERS = (
    ('github', 'GitHub'),
    ('gitlab', 'GitLab'),
    ('bitbucket', 'Bitbucket'),
)


def _page_login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get('user_id'):
            session['next_url'] = request.path
            return redirect('/connect')
        return fn(*args, **kwargs)
    return wrapper


def _api_login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get('user_id'):
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        return fn(*args, **kwargs)
    return wrapper


def _same_origin() -> bool:
    from email_auth import origin_allowed
    import os
    return origin_allowed(request.headers.get('Origin', ''), request.host, os.environ.get('ALLOWED_ORIGINS', ''))


# ======================================================================
# PAGE + API
# ======================================================================
@git_integration_bp.route('/integrations')
@_page_login_required
def integrations_page():
    return render_template('integrations.html')


@git_integration_bp.route('/api/git/status')
@_api_login_required
def status():
    from models import User
    conn = gc.get_connection(session.get('user_id'))
    user = User.query.get(session.get('user_id'))
    data = gc.public_view(conn)
    data.update({
        'success': True,
        'account_platform': (user.platform if user else session.get('account_platform')) or '',
        'providers': [{'id': pid, 'name': name} for pid, name in PROVIDERS],
    })
    return jsonify(data), 200


@git_integration_bp.route('/api/git/disconnect', methods=['POST'])
@_api_login_required
def disconnect():
    if not _same_origin():
        return jsonify({'success': False, 'error': 'forbidden_origin'}), 403
    from models import User
    uid = session.get('user_id')
    try:
        provider = gc.disconnect(uid)
    except Exception:
        return jsonify({'success': False, 'error': 'server_error'}), 500
    user = User.query.get(uid)
    if user:
        gc.apply_to_session(user)
    return jsonify({'success': True, 'disconnected': provider}), 200


# ======================================================================
# DÉMARRAGE DU FLUX OAUTH
# ======================================================================
@git_integration_bp.route('/integrations/connect/<provider>')
@_page_login_required
def connect_start(provider):
    from handlers import generate_state_token
    provider = (provider or '').lower()
    if provider not in gc.GIT_PLATFORMS:
        abort(404)

    conn = gc.get_connection(session.get('user_id'))
    if conn and conn.provider != provider:
        return redirect('/integrations?error=disconnect_first')      # une seule plateforme à la fois

    state = generate_state_token()
    url = gc.build_authorize_url(current_app.config.get('OAUTH_REDIRECT_BASE') or request.url_root, provider, state)
    if not url:
        return redirect('/integrations?error=not_configured')

    session['oauth_state'] = state
    session['oauth_platform'] = provider
    session['oauth_purpose'] = 'connect'                             # lu (et effacé) par oauth_callback
    session['oauth_purpose_state'] = state
    session['oauth_purpose_ts'] = int(time.time())
    return redirect(url)


# ======================================================================
# SESSION : mise à niveau unique des sessions ouvertes + jeton à jour
# ======================================================================
@git_integration_bp.before_app_request
def _sync_git_session():
    if request.endpoint in (None, 'static') or not session.get('user_id'):
        return None
    try:
        if session.get('git_sync') != gc.SESSION_VERSION:
            from models import User
            user = User.query.get(session['user_id'])
            if user:
                gc.apply_to_session(user)
            else:
                session['git_sync'] = gc.SESSION_VERSION
        elif gc.session_needs_refresh() and time.time() - (session.get('git_refresh_try') or 0) > 60:
            session['git_refresh_try'] = int(time.time())
            conn = gc.get_connection(session['user_id'])
            if conn:
                fresh = gc.current_token(conn)
                if fresh:
                    session['access_token'] = fresh
                    session['git_token_exp'] = int(conn.expires_at.timestamp()) if conn.expires_at else 0
    except Exception as e:
        session['git_sync'] = gc.SESSION_VERSION           # ne jamais boucler ni bloquer la requête
        logger.warning(f"sync session Git ignorée: {type(e).__name__}")
    return None


@git_integration_bp.app_context_processor
def _git_template_context():
    """`git_conn` disponible dans tous les templates (sans requête SQL : lu dans la session)."""
    provider = session.get('git_connected_platform') or ''
    names = dict(PROVIDERS)
    return {'git_conn': {'connected': bool(provider), 'provider': provider, 'provider_name': names.get(provider, ''),
                         'username': session.get('git_connected_username') or ''}}

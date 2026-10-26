"""
twofa_routes.py - Routes 2FA (Google Authenticator / TOTP) + garde de connexion.

Endpoints :
    GET  /api/user/2fa/status        → statut (paramètres)
    POST /api/user/2fa/setup         → génère secret + QR
    POST /api/user/2fa/enable        → confirme avec un 1er code, renvoie les codes de secours
    POST /api/user/2fa/disable       → désactive (code requis)
    POST /api/user/2fa/backup-codes  → régénère les codes de secours (code requis)
    GET/POST /auth/2fa               → page de vérification à la connexion
    POST /auth/2fa/cancel            → annule la connexion en attente

Garde de connexion (before_request) :
    Quel que soit le fournisseur OAuth (GitHub, GitLab, Bitbucket, Indpns), dès qu'une
    session vient d'être établie pour un utilisateur ayant le 2FA actif, la session est
    "mise en attente" (user_id retiré) jusqu'à validation du code. Aucune modification
    des callbacks OAuth n'est nécessaire.

Correctifs :
    - Après un 2FA réussi, l'utilisateur est toujours renvoyé vers une PAGE (dashboard par
      défaut). Une URL d'API (ex. /api/messages/unread-count) mémorisée par erreur dans
      session['next_url'] n'est plus jamais utilisée comme cible de redirection.
    - Pendant l'attente du code 2FA, les appels /api/* sont rejetés (401 JSON) avant
      d'atteindre @login_required, ce qui empêche d'écraser session['next_url'].
    - Fonction de template `twofa_is_enabled()` (utilisée par la bannière du dashboard).
"""

import logging
from urllib.parse import urlparse

from flask import (
    Blueprint, current_app, jsonify, redirect, render_template,
    request, session, url_for,
)

from handlers import login_required
from models_core import db, User
import twofa_handlers as tf

logger = logging.getLogger(__name__)

twofa_bp = Blueprint('twofa', __name__)

# Clés de session posées par les callbacks OAuth, mises de côté pendant la vérification
_SESSION_KEYS = (
    'user_id', 'user_email', 'user_name', 'user_platform', 'user_avatar',
    'access_token', 'logged_in', 'has_custom_email',
)

# API accessibles sans session (clé API / traduction) : jamais interceptées
_PUBLIC_API_PREFIXES = ('/api/v1/', '/api/translate')

_ERRORS = {
    'invalid_code': 'Code invalide. Vérifiez le code affiché dans Google Authenticator.',
    'locked': 'Trop de tentatives. Réessayez dans quelques minutes.',
    'not_enabled': "Le 2FA n'est pas activé.",
    'not_started': 'Démarrez d’abord la configuration.',
    'already_enabled': 'Le 2FA est déjà activé.',
    'server_error': 'Erreur serveur.',
}


def _err(code, status=400):
    return jsonify({'success': False, 'error': code, 'message': _ERRORS.get(code, code)}), status


# Préfixes qui ne sont jamais une destination de navigation valide après connexion
_NON_PAGE_PREFIXES = ('/api/', '/auth/', '/static/', '/admin/api/', '/connect', '/logout')


def _safe_redirect_target(raw):
    """Retourne une URL de redirection sûre : une vraie page du site, sinon le dashboard."""
    default = current_app.config.get('DASHBOARD_URL', '/dashboard')
    if not raw:
        return default
    try:
        parsed = urlparse(str(raw))
    except Exception:
        return default

    # Même site uniquement (pas de redirection ouverte vers un domaine externe)
    if parsed.netloc and parsed.netloc != request.host:
        return default
    path = parsed.path or ''
    if not path.startswith('/') or path.startswith('//'):
        return default

    # Jamais une API / un endpoint JSON (cause du bug {"count":90,"success":true})
    if any(path == p.rstrip('/') or path.startswith(p) for p in _NON_PAGE_PREFIXES):
        return default

    return path + (('?' + parsed.query) if parsed.query else '')


def _json_code():
    data = request.get_json(silent=True) or {}
    return str(data.get('code', '')).strip()


# ============================================================
# API PARAMÈTRES
# ============================================================

@twofa_bp.route('/api/user/2fa/status')
@login_required
def twofa_status():
    st = tf.get_status(session['user_id'])
    return jsonify({'success': True, **st})


@twofa_bp.route('/api/user/2fa/setup', methods=['POST'])
@login_required
def twofa_setup():
    user = User.query.get(session['user_id'])
    if not user:
        return _err('server_error', 404)
    try:
        info = tf.begin_setup(user)
    except ValueError as e:
        return _err(str(e), 409)
    except Exception as e:
        db.session.rollback()
        logger.error(f"2FA setup: {e}")
        return _err('server_error', 500)
    return jsonify({'success': True, **info})


@twofa_bp.route('/api/user/2fa/enable', methods=['POST'])
@login_required
def twofa_enable():
    uid = session['user_id']
    ok, err, codes = tf.confirm_setup(uid, _json_code())
    if not ok:
        return _err(err, 429 if err == 'locked' else 400)
    # La session courante est déjà authentifiée : ne pas redemander le code
    session['twofa_uid'] = uid
    session['twofa_ok'] = True
    session['two_factor_enabled'] = True
    return jsonify({'success': True, 'backup_codes': codes})


@twofa_bp.route('/api/user/2fa/disable', methods=['POST'])
@login_required
def twofa_disable():
    ok, err = tf.disable_2fa(session['user_id'], _json_code())
    if not ok:
        return _err(err, 429 if err == 'locked' else 400)
    session['two_factor_enabled'] = False
    return jsonify({'success': True})


@twofa_bp.route('/api/user/2fa/backup-codes', methods=['POST'])
@login_required
def twofa_backup_codes():
    ok, err, codes = tf.regenerate_backup_codes(session['user_id'], _json_code())
    if not ok:
        return _err(err, 429 if err == 'locked' else 400)
    return jsonify({'success': True, 'backup_codes': codes})


# ============================================================
# PAGE DE VÉRIFICATION À LA CONNEXION
# ============================================================

@twofa_bp.route('/auth/2fa', methods=['GET', 'POST'])
def verify_page():
    pending = session.get('twofa_pending')
    if not pending:
        return redirect(url_for('connect'))

    if request.method == 'GET':
        return render_template('twofa_verify.html')

    code = _json_code() if request.is_json else request.form.get('code', '').strip()
    ok, err = tf.verify_login_code(pending['uid'], code)
    if not ok:
        if request.is_json:
            return _err(err, 429 if err == 'locked' else 400)
        return render_template('twofa_verify.html', error=_ERRORS.get(err, err)), 400

    # Succès : restaurer la session authentifiée
    for key, value in (pending.get('saved') or {}).items():
        session[key] = value
    session.pop('twofa_pending', None)
    session['twofa_uid'] = pending['uid']
    session['twofa_ok'] = True
    session.permanent = True

    target = _safe_redirect_target(session.pop('next_url', None))
    if request.is_json:
        return jsonify({'success': True, 'redirect': target})
    return redirect(target)


@twofa_bp.route('/auth/2fa/cancel', methods=['POST', 'GET'])
def cancel():
    session.clear()
    return redirect(url_for('connect'))


# ============================================================
# GARDE DE CONNEXION
# ============================================================

def init_twofa_guard(app):
    """Installe le before_request qui impose la vérification 2FA."""

    @app.before_request
    def _twofa_guard():
        # Ressources statiques et pages de vérification : jamais bloquées
        if request.endpoint in (None, 'static') or request.path.startswith('/static'):
            return None
        if request.path.startswith('/auth/2fa'):
            return None

        uid = session.get('user_id')
        if not uid:
            # Vérification 2FA en attente : les appels API (polling du dashboard, etc.) ne
            # doivent pas atteindre @login_required, qui mémoriserait leur URL dans
            # session['next_url'] et y redirigerait l'utilisateur après le code 2FA.
            if (session.get('twofa_pending')
                    and request.path.startswith('/api/')
                    and not request.path.startswith(_PUBLIC_API_PREFIXES)):
                return jsonify({'success': False, 'error': '2fa_required',
                                'redirect': '/auth/2fa'}), 401
            return None

        # Déjà vérifié (ou déjà contrôlé : pas de 2FA) pour CET utilisateur
        if session.get('twofa_uid') == uid:
            return None

        try:
            enabled = tf.is_2fa_enabled(uid)
        except Exception as e:
            logger.error(f"2FA guard: {e}")
            return None  # ne pas bloquer le site en cas d'erreur DB

        if not enabled:
            session['twofa_uid'] = uid
            session['twofa_ok'] = False
            return None

        # 2FA actif et non vérifié → mise en attente de la session
        saved = {k: session.get(k) for k in _SESSION_KEYS if k in session}
        for k in _SESSION_KEYS:
            session.pop(k, None)
        session.pop('twofa_uid', None)
        session.pop('twofa_ok', None)
        session['twofa_pending'] = {'uid': uid, 'saved': saved}
        session.modified = True
        logger.info(f"🔐 2FA requis pour user {uid}")

        if request.path.startswith('/api/'):
            return jsonify({'success': False, 'error': '2fa_required', 'redirect': '/auth/2fa'}), 401
        return redirect(url_for('twofa.verify_page'))

    @app.context_processor
    def _twofa_template_helpers():
        """Expose `twofa_is_enabled()` aux templates (bannière du dashboard)."""
        def twofa_is_enabled():
            uid = session.get('user_id')
            if not uid:
                return False
            try:
                return tf.is_2fa_enabled(uid)
            except Exception as e:
                logger.error(f"2FA template helper: {e}")
                return True  # en cas d'erreur, ne pas afficher la bannière
        return {'twofa_is_enabled': twofa_is_enabled}

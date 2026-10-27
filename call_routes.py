"""
Routes pour les appels audio / vidéo - Mindus Forge.

100 % AUTONOME : la signalisation WebRTC passe par ces routes (HTTP + base de
données). Aucun serveur WebSocket / signalisation externe n'est utilisé.

Ce fichier contient :
    - call_bp        : API JSON            (préfixe /api/calls)
    - call_pages_bp  : pages HTML          (/calls et /calls/<uuid>)
      -> enregistré automatiquement avec call_bp (aucune modification de app.py).
    - un pré-chargeur de traductions pour les pages /messages et /calls : les
      textes neufs sont traduits en parallèle (DeepL + cache) avant le rendu,
      afin que la première visite dans une langue ne soit pas lente.
"""

import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import wraps

from flask import Blueprint, request, jsonify, session, render_template, redirect, url_for, current_app

from handlers import login_required
from call_handlers import (
    start_call,
    accept_call,
    reject_call,
    end_call,
    get_call_status,
    get_incoming_calls,
    get_active_call,
    get_call_history,
    post_signals,
    fetch_signals,
    build_ice_config,
    cleanup_stale_calls,
)
from models import db, User

logger = logging.getLogger(__name__)

call_bp = Blueprint('calls', __name__, url_prefix='/api/calls')
call_pages_bp = Blueprint('call_pages', __name__)


# ============================================================
# AUTHENTIFICATION API (JSON 401 au lieu d'une redirection HTML)
# ============================================================
def api_login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get('user_id'):
            return jsonify({'success': False, 'error': 'Not authenticated', 'code': 'auth'}), 401
        return f(*args, **kwargs)
    return wrapper


def _error(message, status, code=None):
    payload = {'success': False, 'error': message}
    if code:
        payload['code'] = code
    return jsonify(payload), status


# ============================================================
# API : DÉMARRER / DÉCROCHER / REFUSER / RACCROCHER
# ============================================================
START_ERRORS = {
    'invalid': ('call_type must be audio or video', 400),
    'self': ('You cannot call yourself', 400),
    'not_found': ('User not found', 404),
    'busy': ('User is already in a call', 409),
    'already_in_call': ('You are already in a call', 409),
    'error': ('Failed to start call', 500),
}


@call_bp.route('/start', methods=['POST'])
@api_login_required
def api_start_call():
    """Body: {callee_id, call_type: 'audio'|'video'}"""
    try:
        caller_id = session.get('user_id')
        data = request.get_json(silent=True) or {}

        callee_id = data.get('callee_id')
        call_type = data.get('call_type', 'video')
        try:
            callee_id = int(callee_id)
        except (TypeError, ValueError):
            return _error('callee_id is required', 400, 'invalid')

        call, err = start_call(caller_id, callee_id, call_type)
        if err:
            message, status = START_ERRORS.get(err, START_ERRORS['error'])
            return _error(message, status, err)

        return jsonify({'success': True, 'call': call})
    except Exception as e:
        logger.error(f"❌ Erreur api_start_call: {e}")
        return _error(str(e), 500)


@call_bp.route('/<uuid:session_uuid>/accept', methods=['POST'])
@api_login_required
def api_accept_call(session_uuid):
    call = accept_call(str(session_uuid), session.get('user_id'))
    if not call:
        return _error('Call not found or already handled', 404, 'gone')
    return jsonify({'success': True, 'call': call})


@call_bp.route('/<uuid:session_uuid>/reject', methods=['POST'])
@api_login_required
def api_reject_call(session_uuid):
    if not reject_call(str(session_uuid), session.get('user_id')):
        return _error('Call not found or already handled', 404, 'gone')
    return jsonify({'success': True})


@call_bp.route('/<uuid:session_uuid>/end', methods=['POST'])
@api_login_required
def api_end_call(session_uuid):
    """Raccroche (ou annule pendant la sonnerie). Utilisable avec sendBeacon."""
    status = end_call(str(session_uuid), session.get('user_id'))
    if not status:
        return _error('Call not found', 404, 'gone')
    return jsonify({'success': True, 'status': status})


@call_bp.route('/<uuid:session_uuid>/status', methods=['GET'])
@api_login_required
def api_get_call_status(session_uuid):
    call = get_call_status(str(session_uuid), session.get('user_id'))
    if not call:
        return _error('Call not found', 404, 'gone')
    return jsonify({'success': True, 'call': call})


# ============================================================
# API : SIGNALISATION WEBRTC (remplace le serveur WebSocket externe)
# ============================================================
@call_bp.route('/<uuid:session_uuid>/signal', methods=['POST'])
@api_login_required
def api_post_signal(session_uuid):
    """
    Envoie des signaux à l'autre participant.
    Body: {"signals": [{"kind": "offer|answer|candidate|media", "payload": {...}}, ...]}
          ou un seul signal {"kind": ..., "payload": ...}
    """
    data = request.get_json(silent=True) or {}
    signals = data.get('signals')
    if signals is None and data.get('kind'):
        signals = [{'kind': data.get('kind'), 'payload': data.get('payload')}]
    if not isinstance(signals, list) or not signals or len(signals) > 100:
        return _error('Invalid signals', 400, 'invalid')

    count, err = post_signals(str(session_uuid), session.get('user_id'), signals)
    if err == 'not_found':
        return _error('Call not found', 404, 'gone')
    if err == 'call_over':
        return _error('Call is over', 410, 'call_over')
    if err:
        return _error('Could not send signal', 400 if err == 'too_many' else 500, err)
    return jsonify({'success': True, 'count': count})


@call_bp.route('/<uuid:session_uuid>/signals', methods=['GET'])
@api_login_required
def api_get_signals(session_uuid):
    """Récupère les signaux (id > after) + l'état courant de l'appel (heartbeat)."""
    after = request.args.get('after', 0, type=int) or 0
    result = fetch_signals(str(session_uuid), session.get('user_id'), after)
    if result is None:
        return _error('Call not found', 404, 'gone')
    result['success'] = True
    return jsonify(result)


@call_bp.route('/ice-config', methods=['GET'])
@api_login_required
def api_ice_config():
    """Configuration STUN/TURN (voir build_ice_config pour les variables d'environnement)."""
    cfg = build_ice_config(session.get('user_id'))
    cfg['success'] = True
    return jsonify(cfg)


# ============================================================
# API : LISTES
# ============================================================
@call_bp.route('/incoming', methods=['GET'])
@api_login_required
def api_get_incoming_calls():
    calls = get_incoming_calls(session.get('user_id'))
    return jsonify({'success': True, 'calls': calls, 'count': len(calls)})


@call_bp.route('/active', methods=['GET'])
@api_login_required
def api_get_active_call():
    return jsonify({'success': True, 'call': get_active_call(session.get('user_id'))})


@call_bp.route('/history', methods=['GET'])
@api_login_required
def api_get_call_history():
    limit = min(request.args.get('limit', 50, type=int) or 50, 100)
    history = get_call_history(session.get('user_id'), limit)
    return jsonify({'success': True, 'history': history, 'count': len(history)})


@call_bp.route('/cleanup', methods=['POST'])
@api_login_required
def api_cleanup_calls():
    """Nettoyage manuel (admin)."""
    from handlers import is_admin_user
    if not is_admin_user(session.get('user_id')):
        return _error('Admin access required', 403)
    cleaned = cleanup_stale_calls()
    return jsonify({'success': True, 'cleaned_count': cleaned})


@call_bp.route('/test', methods=['GET'])
@api_login_required
def api_test_calls():
    return jsonify({'success': True, 'message': 'Calls API is working!', 'user_id': session.get('user_id')})


# ============================================================
# PAGES HTML : /calls et /calls/<uuid>
# ============================================================
def _page_user():
    user_id = session.get('user_id')
    user = User.query.get(user_id) if user_id else None
    return {
        'id': user_id,
        'name': (user.name or user.username) if user else session.get('user_name'),
        'email': user.email if user else session.get('user_email'),
        'username': user.username if user else session.get('username'),
    }


@call_pages_bp.route('/calls')
@call_pages_bp.route('/calls/<call_uuid>')
@login_required
def calls_page(call_uuid=None):
    """Historique des appels. /calls/<uuid> (lien des notifications) ouvre la même page :
    l'écran d'appel entrant s'affiche automatiquement si l'appel sonne encore."""
    try:
        return render_template('calls.html', user=_page_user())
    except Exception as e:
        logger.error(f"❌ Erreur calls_page: {e}")
        return redirect(url_for('dashboard'))


# ============================================================
# PRÉ-CHARGEMENT DES TRADUCTIONS (pages /messages et /calls)
# ============================================================
_PAGE_TEMPLATES = ('messages.html', 'calls.html', '_mf_sidebar.html', 'call_ui.html')
_STRING_RE = re.compile(r'''\b_\(\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*\)''')
_strings_cache = {'mtime': None, 'strings': []}
_warm_attempts = {}            # (lang, texte) -> timestamp du dernier essai
_warm_lock = threading.Lock()
_WARM_RETRY_SECONDS = 600
_WARM_BUDGET_SECONDS = 25


def _collect_page_strings(app):
    folder = os.path.join(app.root_path, app.template_folder or 'templates')
    paths = [os.path.join(folder, name) for name in _PAGE_TEMPLATES]
    mtime = tuple(os.path.getmtime(p) if os.path.exists(p) else 0 for p in paths)
    if _strings_cache['mtime'] == mtime:
        return _strings_cache['strings']

    found = set()
    for path in paths:
        try:
            with open(path, encoding='utf-8') as fh:
                source = fh.read()
        except OSError:
            continue
        for dq, sq in _STRING_RE.findall(source):
            text = (dq or sq).replace('\\"', '"').replace("\\'", "'").strip()
            if text:
                found.add(text)

    _strings_cache['mtime'] = mtime
    _strings_cache['strings'] = sorted(found)
    return _strings_cache['strings']


def warm_page_translations(app, lang):
    """Traduit en parallèle les textes de la messagerie / des appels absents du cache."""
    if not lang or lang == 'en':
        return
    try:
        from translation_service import get_full_translation_dict, get_text_hash, translate_text

        strings = _collect_page_strings(app)
        existing = get_full_translation_dict(lang)
        now = time.time()

        with _warm_lock:
            missing = [
                s for s in strings
                if get_text_hash(s) not in existing
                and now - _warm_attempts.get((lang, s), 0) > _WARM_RETRY_SECONDS
            ]
            for s in missing:
                _warm_attempts[(lang, s)] = now

        if not missing:
            return

        logger.info(f"🌐 Pré-traduction de {len(missing)} textes ({lang}) pour la messagerie")

        def work(text):
            with app.app_context():
                try:
                    translate_text(text, lang)
                except Exception as exc:
                    logger.warning(f"⚠️ Pré-traduction échouée: {exc}")
                finally:
                    db.session.remove()

        executor = ThreadPoolExecutor(max_workers=6)
        futures = [executor.submit(work, s) for s in missing]
        deadline = time.time() + _WARM_BUDGET_SECONDS
        for fut in futures:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            try:
                fut.result(timeout=remaining)
            except Exception:
                break
        executor.shutdown(wait=False)
    except Exception as e:
        logger.warning(f"⚠️ warm_page_translations: {e}")


def _install_page_hooks(state):
    """
    Exécuté une seule fois quand call_bp est enregistré :
      - enregistre les pages /calls
      - installe le pré-chargeur de traductions sur /messages* et /calls*
    """
    app = state.app
    if 'call_pages' not in app.blueprints:
        app.register_blueprint(call_pages_bp)

    @app.before_request
    def _warm_translations_for_messaging_pages():
        if request.method != 'GET' or not session.get('user_id'):
            return None
        path = request.path
        if path in ('/messages', '/calls') or path.startswith('/messages/') or path.startswith('/calls/'):
            warm_page_translations(app, session.get('language', 'en'))
        return None


call_bp.record_once(_install_page_hooks)

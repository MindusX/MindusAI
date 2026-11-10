"""
site_preview.py
===============
APERÇU INTÉGRÉ : l'utilisateur voit son site DANS la plateforme (iframe sous la carte du chat), dès la fin de la
génération, AVANT toute mise en ligne.

  POST /api/chat/site-job/<id>/preview   prépare l'aperçu (site statique : immédiat ; projet avec backend : copie des
                                         pages rendues, 1 à 3 min) -> {status: ready|building|failed, url?, error?}
  GET  /api/chat/site-job/<id>/preview   état de l'aperçu (à interroger en boucle pendant « building »)
  GET  /preview/<jeton>/                 la page d'accueil de l'aperçu
  GET  /preview/<jeton>/<chemin>         un fichier / une page de l'aperçu

SÉCURITÉ
  - Le jeton (signé, valable 2 h) identifie la tâche ET l'utilisateur : il est créé seulement pour le propriétaire.
  - Les pages sont servies avec « Content-Security-Policy: sandbox » SANS allow-same-origin : le code du site n'a
    aucun accès aux cookies, au stockage ni à l'API de Mindus. Un petit script remplace localStorage / sessionStorage
    par une mémoire locale (sinon beaucoup de sites plantent dans un iframe isolé).
  - Projet avec backend : il est démarré UNE SEULE FOIS dans le bac à sable isolé de backend_sandbox ; ses pages sont
    copiées puis le serveur est arrêté. Aucun code généré ne reste en cours d'exécution sur le serveur Mindus.
    Limite honnête : les formulaires, la connexion et les appels API ne fonctionnent qu'une fois le site en ligne.
"""

import base64
import hashlib
import json
import logging
from datetime import datetime
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import time
from typing import Dict, List, Optional, Tuple

from flask import Blueprint, Response, current_app, jsonify, redirect, request, session

from functools import wraps


def login_required(fn):
    """Session Mindus (user_id). Réponse JSON 401 (pas de redirection) : l'interface du chat affiche le message."""
    @wraps(fn)
    def wrapper(*a, **k):
        if not session.get('user_id'):
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        return fn(*a, **k)
    return wrapper


logger = logging.getLogger(__name__)

preview_bp = Blueprint('site_preview', __name__)

PREVIEW_ROOT = os.path.join(tempfile.gettempdir(), 'mindus-preview')
TOKEN_MAX_AGE_S = 2 * 3600
BUILD_STALE_S = 12 * 60
KEEP_DIRS_S = 3 * 3600
_build_slot = threading.Semaphore(1)                 # un seul démarrage de backend à la fois (mémoire du serveur)
_files_cache: Dict[int, Tuple[float, dict]] = {}
_cache_lock = threading.Lock()

# Remplace localStorage / sessionStorage quand le navigateur les refuse (iframe isolé) : le site continue de marcher.
_STORAGE_SHIM = (
    "<script>(function(){function mk(){var d={};return{getItem:function(k){return Object.prototype.hasOwnProperty.call(d,k)?d[k]:null},"
    "setItem:function(k,v){d[k]=String(v)},removeItem:function(k){delete d[k]},clear:function(){d={}},"
    "key:function(i){return Object.keys(d)[i]||null},get length(){return Object.keys(d).length}}}"
    "['localStorage','sessionStorage'].forEach(function(n){try{window[n].getItem('x')}catch(e){"
    "try{Object.defineProperty(window,n,{value:mk(),configurable:true})}catch(e2){}}});})();</script>"
)

_NOT_IN_PREVIEW = (
    "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
    "<body style='font-family:system-ui,sans-serif;padding:24px;color:#334155;line-height:1.5'>"
    "<h3 style='margin:0 0 8px'>This page is not available in the preview</h3>"
    "<p style='margin:0'>It needs the running backend (form, login or data). It will work once the site is online.</p></body>"
)


# ============================================================
# JETON
# ============================================================
def _serializer():
    from itsdangerous import URLSafeTimedSerializer
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='mindus-site-preview')


def make_token(task_id: int, user_id: int) -> str:
    return _serializer().dumps({'t': int(task_id), 'u': int(user_id)})


def read_token(token: str) -> Optional[dict]:
    try:
        data = _serializer().loads(token, max_age=TOKEN_MAX_AGE_S)
        return data if isinstance(data, dict) and 't' in data and 'u' in data else None
    except Exception:
        return None


# ============================================================
# FICHIERS DU PROJET
# ============================================================
def _load_project_files(user_id: int, task_id: int, use_cache: bool = True) -> Tuple[Optional[list], str]:
    """(fichiers, '') ou (None, code d'erreur). Copie en base d'abord, sinon relecture du dépôt Git."""
    now = time.time()
    if use_cache:
        with _cache_lock:
            hit = _files_cache.get(task_id)
            if hit and now - hit[0] < 60 and hit[1].get('u') == user_id:
                return hit[1]['files'], ''
    from models import ForgeTask
    import forge_jobs
    task = ForgeTask.query.filter_by(id=task_id, user_id=user_id).first()
    if not task:
        return None, 'not_found'
    if task.status != 'completed':
        return None, 'not_ready'
    loaded = forge_jobs.load(task_id) or {}
    files = loaded.get('files')
    if not files:
        try:
            from chat_site_builder import files_from_repo
            gh_token = session.get('access_token') if session.get('user_platform') == 'github' else None
            files = files_from_repo(user_id, task, gh_token) or None
        except Exception as e:
            logger.warning(f'[Preview] relecture du dépôt impossible: {e}')
            files = None
    if not files:
        return None, 'no_files'
    with _cache_lock:
        _files_cache[task_id] = (now, {'u': user_id, 'files': files})
        if len(_files_cache) > 40:
            for k in sorted(_files_cache, key=lambda x: _files_cache[x][0])[:20]:
                _files_cache.pop(k, None)
    return files, ''


def _files_hash(files: List[dict]) -> str:
    h = hashlib.sha1()
    for f in sorted(files, key=lambda x: x.get('path', '')):
        h.update((f.get('path', '') + '\0').encode())
        h.update(hashlib.sha1((f.get('content') or '').encode('utf-8', 'replace')).digest())
    return h.hexdigest()[:16]


def _is_static(files: List[dict]) -> bool:
    return any(f.get('path') == 'index.html' for f in files)


# ============================================================
# RÉÉCRITURE DES ADRESSES (le site est servi sous /preview/<jeton>/)
# ============================================================
_ATTR_RX = re.compile(r"""(?i)(\b(?:href|src|action|poster|data-src|data-href)\s*=\s*)(["'])/(?!/)""")
_CSS_URL_RX = re.compile(r"""(?i)url\(\s*(["']?)/(?!/)""")
_SRCSET_RX = re.compile(r"""(?i)(\bsrcset\s*=\s*)(["'])([^"']+)\2""")
_META_REFRESH_RX = re.compile(r"""(?i)(http-equiv\s*=\s*["']refresh["'][^>]*content\s*=\s*["'][^"']*url=)/(?!/)""")


def _rewrite_html(html: str, prefix: str) -> str:
    html = _ATTR_RX.sub(lambda m: f"{m.group(1)}{m.group(2)}{prefix}/", html)
    html = _CSS_URL_RX.sub(lambda m: f"url({m.group(1)}{prefix}/", html)
    html = _META_REFRESH_RX.sub(lambda m: f"{m.group(1)}{prefix}/", html)

    def srcset(m):
        parts = []
        for item in m.group(3).split(','):
            it = item.strip()
            parts.append(prefix + it if it.startswith('/') and not it.startswith('//') else it)
        return f"{m.group(1)}{m.group(2)}{', '.join(parts)}{m.group(2)}"
    html = _SRCSET_RX.sub(srcset, html)
    # le script de remplacement du stockage passe AVANT tous les autres scripts de la page
    if re.search(r'(?i)<head[^>]*>', html):
        return re.sub(r'(?i)(<head[^>]*>)', lambda m: m.group(1) + _STORAGE_SHIM, html, count=1)
    return _STORAGE_SHIM + html


def _rewrite_css(css: str, prefix: str) -> str:
    return _CSS_URL_RX.sub(lambda m: f"url({m.group(1)}{prefix}/", css)


def _guess_type(path: str, declared: str = '') -> str:
    if declared and declared != 'application/octet-stream':
        return declared
    return mimetypes.guess_type(path)[0] or 'application/octet-stream'


def _respond(path: str, ctype: str, body: bytes, prefix: str) -> Response:
    base = ctype.split(';')[0].strip().lower()
    if base in ('text/html', 'application/xhtml+xml'):
        body = _rewrite_html(body.decode('utf-8', 'replace'), prefix).encode('utf-8')
        ctype = 'text/html; charset=utf-8'
    elif base == 'text/css':
        body = _rewrite_css(body.decode('utf-8', 'replace'), prefix).encode('utf-8')
        ctype = 'text/css; charset=utf-8'
    elif base.startswith('text/') or base in ('application/javascript', 'application/json', 'image/svg+xml'):
        ctype = base + '; charset=utf-8'
    resp = Response(body, mimetype=None, content_type=ctype)
    # iframe isolé : pas de cookies, pas d'accès à la page Mindus (pas de allow-same-origin)
    resp.headers['Content-Security-Policy'] = ('sandbox allow-scripts allow-forms allow-popups allow-modals '
                                               'allow-downloads allow-pointer-lock; frame-ancestors \'self\'')
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Robots-Tag'] = 'noindex'
    return resp


# ============================================================
# APERÇU STATIQUE : servi directement depuis les fichiers du projet
# ============================================================
def _static_lookup(files: List[dict], path: str) -> Optional[Tuple[str, bytes]]:
    by_path = {f['path']: f for f in files}
    p = (path or '').strip('/').replace('\\', '/')
    if '..' in p.split('/'):
        return None
    candidates = [p or 'index.html']
    if p:
        candidates += [p + '.html', p.rstrip('/') + '/index.html']
    for c in candidates:
        f = by_path.get(c)
        if f is not None:
            raw = base64.b64decode(f.get('content') or '') if f.get('encoding') == 'base64' else (f.get('content') or '').encode('utf-8')
            return _guess_type(c), raw
    if p and '.' not in p.split('/')[-1] and 'index.html' in by_path:        # application d'une seule page : retour à l'accueil
        f = by_path['index.html']
        return 'text/html', (f.get('content') or '').encode('utf-8')
    return None


# ============================================================
# APERÇU D'UN PROJET AVEC BACKEND : copie des pages rendues
# ============================================================
def _task_dir(task_id: int) -> str:
    return os.path.join(PREVIEW_ROOT, f't{int(task_id)}')


def _read_status(task_id: int) -> dict:
    try:
        with open(os.path.join(_task_dir(task_id), 'status.json'), encoding='utf-8') as fh:
            return json.load(fh)
    except Exception:
        return {}


def _write_status(task_id: int, **data):
    d = _task_dir(task_id)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, 'status.json.tmp')
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(data, fh)
    os.replace(tmp, os.path.join(d, 'status.json'))


def _cleanup_old():
    try:
        now = time.time()
        for name in os.listdir(PREVIEW_ROOT):
            p = os.path.join(PREVIEW_ROOT, name)
            if os.path.isdir(p) and now - os.path.getmtime(p) > KEEP_DIRS_S:
                shutil.rmtree(p, ignore_errors=True)
    except Exception:
        pass


def _store_snapshot(task_id: int, digest: str, snapshot: dict):
    folder = os.path.join(_task_dir(task_id), digest)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder, exist_ok=True)
    manifest = {}
    for i, (path, (ctype, payload)) in enumerate(snapshot.items()):
        if ctype == '__redirect__':
            manifest[path] = {'redirect': payload}
            continue
        name = f'f{i}'
        with open(os.path.join(folder, name), 'wb') as fh:
            fh.write(base64.b64decode(payload))
        manifest[path] = {'type': ctype, 'file': name}
    with open(os.path.join(folder, 'manifest.json'), 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh)


def _build_dynamic(task_id: int, digest: str, files: List[dict]):
    """Thread : démarre le backend dans le bac à sable, copie les pages, enregistre le résultat."""
    try:
        _write_status(task_id, state='building', hash=digest, started=time.time(),
                      message='Waiting for a free test server')
        with _build_slot:
            _write_status(task_id, state='building', hash=digest, started=time.time(),
                          message='Starting your site on a private test server')
            import backend_sandbox
            res = backend_sandbox.run_preview_snapshot(files)
        snap = res.get('snapshot') or {}
        pages = [p for p, v in snap.items() if v[0] != '__redirect__']
        if not pages:
            if res.get('ran'):
                issues = [i.get('message') for i in (res.get('issues') or []) if i.get('level') == 'blocking'][:2]
                why = '; '.join(issues) or 'the site did not answer on its home page'
            else:
                why = res.get('reason') or 'the test server is not available here'
            _write_status(task_id, state='failed', hash=digest, error=f'The preview could not start: {why}')
            return
        _store_snapshot(task_id, digest, snap)
        _write_status(task_id, state='ready', hash=digest, pages=len(pages), finished=time.time(),
                      warnings=[i.get('message') for i in (res.get('issues') or []) if i.get('level') == 'blocking'][:3])
        _cleanup_old()
    except Exception as e:
        logger.error(f'[Preview] tâche {task_id}: {e}', exc_info=True)
        _write_status(task_id, state='failed', hash=digest, error='The preview could not be prepared. Try again.')


def _dynamic_response(task_id: int, path: str, prefix: str) -> Response:
    st = _read_status(task_id)
    if st.get('state') != 'ready':
        return Response(_NOT_IN_PREVIEW, status=404, content_type='text/html; charset=utf-8')
    folder = os.path.join(_task_dir(task_id), st.get('hash', ''))
    try:
        with open(os.path.join(folder, 'manifest.json'), encoding='utf-8') as fh:
            manifest = json.load(fh)
    except Exception:
        return Response(_NOT_IN_PREVIEW, status=404, content_type='text/html; charset=utf-8')
    key = '/' + (path or '').strip('/')
    entry = manifest.get(key) or manifest.get(key + '/')
    if entry is None and key == '/':
        entry = next((v for k, v in manifest.items() if v.get('type', '').startswith('text/html')), None)
    # redirections suivies (3 maximum)
    hops = 0
    while entry and entry.get('redirect') and hops < 3:
        target = '/' + entry['redirect'].split('?')[0].strip('/')
        entry, hops = manifest.get(target), hops + 1
    if not entry or not entry.get('file'):
        return Response(_NOT_IN_PREVIEW, status=404, content_type='text/html; charset=utf-8')
    with open(os.path.join(folder, entry['file']), 'rb') as fh:
        body = fh.read()
    return _respond(key, entry['type'], body, prefix)


# ============================================================
# ROUTES
# ============================================================
def _preview_url(token: str) -> str:
    return f'/preview/{token}/'


def _hosted_preview_state(user_id: int, task_id: int, method: str):
    """L'aperçu EST le site publié (Netlify par défaut, sinon TinyPages) : POST publie, GET lit l'état.
    Retourne None si aucun hébergeur statique n'est disponible (ni compte de l'utilisateur, ni jeton de la plateforme) :
    l'aperçu interne est alors utilisé."""
    from hosting_service import connected_providers, default_static_provider
    from models_hosting import HostedSite
    from models import db
    provider = default_static_provider(connected_providers(user_id))
    if not provider:
        return None
    db.session.expire_all()
    site = HostedSite.query.filter_by(forge_task_id=task_id, user_id=user_id).order_by(HostedSite.id.desc()).first()
    if site is not None and site.status == 'live' and site.public_url:
        return {'success': True, 'status': 'ready', 'mode': 'hosted', 'url': site.public_url, 'external': True}
    if site is not None and site.status in ('reserved', 'deploying'):
        ref = site.updated_at or site.created_at
        if ref and (datetime.utcnow() - ref).total_seconds() < 300:
            return {'success': True, 'status': 'building', 'mode': 'hosted', 'message': 'Publishing your site'}
    if method == 'GET':
        if site is not None and site.status == 'failed':
            return {'success': True, 'status': 'failed', 'mode': 'hosted', 'error': site.error_message or ''}
        return {'success': True, 'status': 'idle', 'mode': 'hosted'}
    from chat_site_builder import start_hosting
    from flask import current_app
    res = start_hosting(current_app._get_current_object(), user_id, task_id, lang=session.get('lang') or 'fr',
                        provider=provider)
    if not res.get('ok'):
        return {'success': True, 'status': 'failed', 'mode': 'hosted', 'error': res.get('error') or ''}
    return {'success': True, 'status': 'building', 'mode': 'hosted', 'message': 'Publishing your site'}


@preview_bp.route('/api/chat/site-job/<int:task_id>/preview', methods=['GET', 'POST'])
@login_required
def site_preview_state(task_id: int):
    """Prépare (POST) ou lit (GET) l'aperçu intégré d'un projet généré."""
    try:
        user_id = int(session.get('user_id'))
        files, err = _load_project_files(user_id, task_id, use_cache=False)
        if files is None:
            code = {'not_found': 404, 'not_ready': 409}.get(err, 410)
            return jsonify({'success': False, 'status': 'failed', 'code': err,
                            'error': 'The project is not ready yet.' if err == 'not_ready' else
                                     'The project files could not be found.'}), code
        token = make_token(task_id, user_id)

        if _is_static(files):
            # L'aperçu EST le site publié en ligne (Netlify par défaut), comme le fait Claude.
            tiny = _hosted_preview_state(user_id, task_id, request.method)
            if tiny is not None:
                return jsonify(tiny)
            return jsonify({'success': True, 'status': 'ready', 'mode': 'static', 'url': _preview_url(token)})

        # --- projet avec backend ---
        import project_inspector
        fixed, _note = project_inspector.ensure_entrypoint([dict(f) for f in files])
        plan = project_inspector.inspect_project(fixed)
        if not plan.get('ok'):
            return jsonify({'success': True, 'status': 'failed', 'mode': 'dynamic',
                            'error': plan.get('reason') or 'This project has no start file.'})
        digest = _files_hash(fixed)
        st = _read_status(task_id)
        fresh_build = st.get('state') == 'building' and time.time() - float(st.get('started') or 0) < BUILD_STALE_S
        if st.get('hash') == digest and st.get('state') == 'ready':
            return jsonify({'success': True, 'status': 'ready', 'mode': 'dynamic', 'url': _preview_url(token),
                            'pages': st.get('pages'), 'warnings': st.get('warnings') or []})
        if st.get('hash') == digest and fresh_build:
            return jsonify({'success': True, 'status': 'building', 'mode': 'dynamic', 'message': st.get('message') or ''})
        if request.method == 'GET':
            if st.get('hash') == digest and st.get('state') == 'failed':
                return jsonify({'success': True, 'status': 'failed', 'mode': 'dynamic', 'error': st.get('error') or ''})
            return jsonify({'success': True, 'status': 'idle', 'mode': 'dynamic'})
        # POST : démarrage (un seul fil par tâche)
        _write_status(task_id, state='building', hash=digest, started=time.time(), message='Preparing the preview')
        threading.Thread(target=_build_dynamic, args=(task_id, digest, fixed), daemon=True,
                         name=f'preview-{task_id}').start()
        return jsonify({'success': True, 'status': 'building', 'mode': 'dynamic', 'message': 'Preparing the preview'})
    except Exception as e:
        logger.error(f'[Preview] état tâche {task_id}: {e}', exc_info=True)
        return jsonify({'success': False, 'status': 'failed', 'error': 'The preview could not be prepared.'}), 500


@preview_bp.route('/preview/<token>/', defaults={'path': ''}, methods=['GET'])
@preview_bp.route('/preview/<token>/<path:path>', methods=['GET'])
def serve_preview(token: str, path: str):
    data = read_token(token)
    if not data:
        return Response('<!doctype html><meta charset="utf-8"><body style="font-family:system-ui;padding:24px">'
                        'This preview link has expired. Reopen the preview from the chat.</body>',
                        status=403, content_type='text/html; charset=utf-8')
    task_id, user_id = int(data['t']), int(data['u'])
    prefix = f'/preview/{token}'
    try:
        files, err = _load_project_files(user_id, task_id)
        if files is None:
            return Response(_NOT_IN_PREVIEW, status=404, content_type='text/html; charset=utf-8')
        if _is_static(files):
            hit = _static_lookup(files, path)
            if not hit:
                return Response(_NOT_IN_PREVIEW, status=404, content_type='text/html; charset=utf-8')
            return _respond(path, hit[0], hit[1], prefix)
        return _dynamic_response(task_id, path, prefix)
    except Exception as e:
        logger.error(f'[Preview] service tâche {task_id}: {e}', exc_info=True)
        return Response(_NOT_IN_PREVIEW, status=500, content_type='text/html; charset=utf-8')

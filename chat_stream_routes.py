"""
chat_stream_routes.py — Routes de chat « Agent » pour Mindus Forge.

Ajoute :
  POST /api/gemini/chat/agent/stream        → flux NDJSON d'événements (réflexion, étapes, texte)
                                              accepte JSON  OU  multipart/form-data (fichiers + message)
  POST /api/gemini/chat/message_with_files  → CORRIGE l'erreur « envoi de fichiers avec message »
                                              (cette route n'existait pas côté serveur) ; réponse JSON.

Les routes existantes (/message, /message/stream, …) ne sont pas modifiées.

Persistance :
  - message utilisateur : content = texte tapé ; files_data = JSON des pièces jointes
  - message assistant   : content = réponse finale ; files_data = JSON [{"kind": "meta", thinking, steps…}]
"""

import json
import ai_cost
import logging
import queue
import threading
import uuid
from typing import Any, Dict, List, Optional, Tuple

from flask import Blueprint, Response, current_app, jsonify, request, send_file, session, stream_with_context

from agent_engine import (
    AgentRunner,
    HISTORY_CHAR_BUDGET,
    MAX_FILE_BYTES,
    MAX_FILES,
    attachments_for_storage,
    attachments_to_context,
    detect_lang,
    ingest_many,
    has_readable_content,
    tr,
)
from handlers import (
    get_chat_engine,
    get_conversation_history,
    get_effective_generation_level,
    login_required,
    save_chat_message,
)

logger = logging.getLogger(__name__)

agent_chat_bp = Blueprint('agent_chat', __name__)

_SENTINEL = object()
_HEARTBEAT_SECONDS = 10


# ============================================================
# LECTURE DE LA REQUÊTE
# ============================================================
def _model_id_from(data: Dict[str, Any]) -> Optional[str]:
    for key in ('model_id', 'model'):
        value = data.get(key)
        if value and isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _parse_request() -> Dict[str, Any]:
    """Accepte JSON ou multipart ; retourne un dict normalisé."""
    uploads: List[Tuple[str, bytes]] = []
    if request.mimetype == 'multipart/form-data':
        data = request.form.to_dict()
        for storage in request.files.getlist('files')[:MAX_FILES]:
            if not storage or not storage.filename:
                continue
            raw = storage.stream.read(MAX_FILE_BYTES + 1)
            uploads.append((storage.filename, raw))
    else:
        data = request.get_json(silent=True) or {}

    return {
        'prompt': (data.get('prompt') or '').strip(),
        'context': (data.get('context') or '').strip(),
        'conversation_id': (data.get('conversation_id') or '').strip() or str(uuid.uuid4()),
        'level': data.get('generation_level') or 'fast',
        'model_id': _model_id_from(data),
        'lang': (data.get('lang') or '').strip().lower()[:2] or None,
        'uploads': uploads,
        # Renvoi automatique après une coupure de connexion : le message est déjà enregistré, on ne le duplique pas.
        'resume': str(data.get('resume') or '').strip().lower() in ('1', 'true', 'yes'),
        # Bouton « Oui, créer » de la carte de confirmation : accord explicite de l'utilisateur (validé côté serveur par intent_router)
        'confirmed': data.get('confirmed') or None,
    }


def _browser_lang() -> str:
    header = (request.headers.get('Accept-Language') or '').lower()
    for code in ('fr', 'es', 'en'):
        if header.startswith(code) or f',{code}' in header:
            return code
    return 'fr'


# ============================================================
# HISTORIQUE POUR L'IA
# ============================================================
def _build_ai_history(app, user_id: int, conversation_id: str) -> List[Dict[str, str]]:
    rows = get_conversation_history(app, str(user_id), conversation_id, limit=60)
    messages: List[Dict[str, str]] = []
    for row in rows:
        role = row.get('role')
        content = (row.get('content') or '').strip()
        if role not in ('user', 'assistant') or not content:
            continue
        if role == 'user' and row.get('files_data'):
            try:
                files = json.loads(row['files_data'])
            except Exception:
                files = []
            if isinstance(files, list):
                atts = [f for f in files if isinstance(f, dict) and f.get('kind') != 'meta' and f.get('name')]
                if atts:
                    content += "\n\n" + attachments_to_context(atts, budget=12_000)
        messages.append({'role': role, 'content': content})

    # budget de caractères : on garde les messages les plus récents
    kept: List[Dict[str, str]] = []
    total = 0
    for msg in reversed(messages):
        total += len(msg['content'])
        if total > HISTORY_CHAR_BUDGET and kept:
            break
        kept.append(msg)
    kept.reverse()
    return kept


def _last_site(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Dernière carte « site / projet » de la conversation (sert à modifier ou héberger CE site)."""
    for row in reversed(rows or []):
        if row.get('role') != 'assistant' or not row.get('files_data'):
            continue
        try:
            entries = json.loads(row['files_data'])
        except Exception:
            continue
        if not isinstance(entries, list):
            continue
        for entry in reversed(entries):
            site = entry.get('site') if isinstance(entry, dict) else None
            if isinstance(site, dict) and (site.get('task_id') or site.get('site_id')):
                return {'task_id': site.get('task_id'), 'site_id': site.get('site_id'),
                        'kind': site.get('kind') or 'site', 'status': site.get('status')}
    return None


def _drop_unanswered_tail(app, user_id: int, conversation_id: str, prompt: str) -> bool:
    """
    Reprise après coupure : si le dernier message de la conversation est CE message de l'utilisateur, il est déjà
    enregistré. On retire seulement une éventuelle réponse partielle enregistrée juste après, puis on renvoie True
    (le message ne sera pas enregistré une seconde fois). Sinon False : traitement normal.
    """
    try:
        from models import db, ChatMessage
        rows = (ChatMessage.query.filter_by(user_id=user_id, conversation_id=str(conversation_id))
                .order_by(ChatMessage.timestamp.asc(), ChatMessage.id.asc()).all())
        last_user = None
        for i in range(len(rows) - 1, -1, -1):
            if rows[i].role == 'user':
                last_user = i
                break
        if last_user is None or (rows[last_user].content or '').strip() != (prompt or '').strip():
            return False
        for row in rows[last_user + 1:]:
            if row.role == 'assistant':
                db.session.delete(row)               # réponse partielle d'une connexion coupée : elle sera refaite
        db.session.commit()
        return True
    except Exception as e:
        logger.warning(f"[AgentStream] reprise : nettoyage impossible ({e})")
        try:
            from models import db
            db.session.rollback()
        except Exception:
            pass
        return False


# ============================================================
# TÂCHE D'ARRIÈRE-PLAN : exécute l'agent, pousse les événements, enregistre le résultat
# ============================================================
@ai_cost.tracked('chat', user_param='user_id', ref_param='conversation_id')
def _agent_worker(
    app,
    out_queue: "queue.Queue",
    cancel: threading.Event,
    *,
    engine,
    user_id: int,
    conversation_id: str,
    model_prompt: str,
    history: List[Dict[str, str]],
    attachments: List[Dict[str, Any]],
    level: str,
    model_id: Optional[str],
    lang: str,
    site_ctx: Optional[Dict[str, Any]] = None,
) -> None:
    site_state: Optional[Dict[str, Any]] = None
    plugin_cards: List[Dict[str, Any]] = []        # boutons « Installer le plugin » affichés sous la réponse
    downloads: List[Dict[str, Any]] = []           # archives ZIP créées par l'IA (carte de téléchargement)
    thinking_parts: List[str] = []
    thinking_seconds: Optional[float] = None
    steps: Dict[str, Dict[str, Any]] = {}
    text_parts: List[str] = []
    failed = False
    used_model: Optional[str] = None

    with app.app_context():
        runner = AgentRunner(engine)
        gen = runner.run(
            model_prompt, history, attachments=attachments, generation_level=level,
            model_id=model_id, user_id=user_id, lang=lang, site_ctx=site_ctx,
        )
        try:
            for ev in gen:
                if cancel.is_set():
                    break
                kind = ev.get('type')
                if kind == 'thinking_reset':
                    thinking_parts.clear()                       # la « réflexion » était en fait la réponse : carte vidée
                    thinking_seconds = None
                elif kind == 'thinking_delta':
                    thinking_parts.append(ev.get('text', ''))
                elif kind == 'thinking_end':
                    thinking_seconds = (thinking_seconds or 0) + float(ev.get('seconds') or 0)
                elif kind == 'step':
                    prev = steps.get(ev['id'], {})
                    steps[ev['id']] = {
                        'id': ev['id'], 'label': ev.get('label') or prev.get('label', ''),
                        'state': ev.get('state', 'done'), 'detail': ev.get('detail') or prev.get('detail', ''),
                    }
                elif kind == 'site':
                    site_state = ev.get('site') or site_state
                elif kind == 'plugins':
                    plugin_cards = [p for p in (ev.get('plugins') or []) if isinstance(p, dict)][:4]
                elif kind == 'download':
                    if isinstance(ev.get('file'), dict):
                        downloads.append(ev['file'])
                elif kind == 'text':
                    text_parts.append(ev.get('text', ''))
                elif kind == 'error':
                    failed = True
                elif kind == 'done':
                    used_model = ev.get('model')
                out_queue.put(ev)
        except Exception as e:  # sécurité : ne jamais laisser le flux sans fin
            logger.error(f"[AgentWorker] erreur: {e}", exc_info=True)
            failed = True
            out_queue.put({'type': 'error', 'message': str(e)})
        finally:
            try:
                gen.close()
            except Exception:
                pass

            full_text = ''.join(text_parts)
            if full_text.strip() and not failed:
                meta: List[Dict[str, Any]] = []
                thinking_text = ''.join(thinking_parts).strip()
                if thinking_text or steps or site_state or plugin_cards or downloads:
                    entry = {
                        'kind': 'meta',
                        'thinking': thinking_text[:8000],
                        'thinking_seconds': thinking_seconds,
                        'steps': list(steps.values())[:30],
                        'model': used_model,
                    }
                    if site_state:
                        entry['site'] = site_state          # carte « création de site » (reprise après rechargement)
                    if plugin_cards:
                        entry['plugins'] = plugin_cards     # boutons plugins (restaurés au rechargement)
                    if downloads:
                        entry['downloads'] = [dict(d, files=(d.get('files') or [])[:60]) for d in downloads][:3]
                    meta.append(entry)
                try:
                    save_chat_message(app, str(user_id), conversation_id, 'assistant', full_text,
                                      json.dumps(meta, ensure_ascii=False) if meta else '')
                except Exception as save_err:
                    logger.error(f"[AgentWorker] sauvegarde assistant impossible: {save_err}")
                try:
                    engine._create_chat_notification(user_id, conversation_id, full_text)
                except Exception:
                    pass
                # Discussion encore sans nom (message d'ouverture trop vague, ou premier essai raté) :
                # l'IA la nomme d'après l'échange. Le navigateur relit la liste pour voir le titre.
                try:
                    from conversation_titler import schedule_title_if_unnamed
                    schedule_title_if_unnamed(app, user_id, conversation_id, full_text)
                except Exception as title_err:
                    logger.warning(f"[AgentWorker] nommage de la discussion impossible: {title_err}")
            try:    # un message qui a coûté de l'IA payante est débité en crédits (règle des 4×) ; modèle gratuit = 0
                import ai_cost as _ac, credits_wallet as _cw
                _n = _ac.credits_for_cost(_ac.job_cost_eur())
                if _n > 0 and not failed:
                    _cw.spend_credits(user_id, _n, 'chat', ref=conversation_id, allow_partial=True)
            except Exception as _bill_err:
                logger.debug(f"[AgentWorker] débit du chat ignoré: {_bill_err}")
            out_queue.put(_SENTINEL)


def _start_job(payload: Dict[str, Any]) -> Tuple[Optional["queue.Queue"], Optional[threading.Event], Optional[Response], str]:
    """Valide la requête, enregistre le message utilisateur, lance l'agent. Retourne (queue, cancel, erreur, conv_id)."""
    engine = get_chat_engine()
    if not engine:
        return None, None, (jsonify({'success': False, 'error': 'Chat engine not available'}), 503), ''

    user_id = session.get('user_id')
    if not user_id:
        return None, None, (jsonify({'success': False, 'error': 'User not authenticated'}), 401), ''

    app = current_app._get_current_object()
    conversation_id = payload['conversation_id']
    uploads = payload['uploads']
    prompt = payload['prompt']
    lang = payload['lang'] or (detect_lang(prompt, fallback=_browser_lang()) if prompt else _browser_lang())

    attachments = ingest_many(uploads) if uploads else []

    if not prompt and not attachments:
        return None, None, (jsonify({'success': False, 'error': 'Empty message'}), 400), ''
    if not prompt:
        # Fichiers SANS texte : on ne lance l'IA (et on ne débite rien) que s'il y a quelque chose à lire.
        if not has_readable_content(attachments):
            return None, None, (jsonify({'success': False, 'error': tr(lang, 'nothing_readable'),
                                         'code': 'nothing_readable'}), 400), ''
        prompt = tr(lang, 'default_prompt')

    try:    # plafonds : dépense IA, messages par jour, modèle payant sans crédit
        import credits_wallet
        _ok, _why = credits_wallet.chat_guard(int(user_id), payload.get('model_id'))
        if not _ok:
            return None, None, (jsonify({'success': False, 'error': _why, 'code': 'limit_reached'}), 429), ''
    except Exception as _guard_err:
        logger.debug(f"chat_guard indisponible: {_guard_err}")

    level = get_effective_generation_level(user_id, payload['level'])
    model_prompt = f"{payload['context']}\n\nUser question: {prompt}" if payload['context'] else prompt

    # Reprise automatique après une coupure : le message est déjà enregistré (jamais en double).
    already_saved = bool(payload.get('resume')) and _drop_unanswered_tail(app, user_id, conversation_id, prompt)

    # L'historique est lu AVANT d'enregistrer le message courant (le moteur l'ajoute lui-même).
    history = _build_ai_history(app, user_id, conversation_id)
    if already_saved and history and history[-1].get('role') == 'user' and history[-1].get('content', '').strip() == prompt.strip():
        history = history[:-1]                      # le moteur ajoute lui-même le message courant
    last_site = _last_site(get_conversation_history(app, str(user_id), conversation_id, limit=60))

    if not already_saved:
        stored_files = json.dumps(attachments_for_storage(attachments), ensure_ascii=False) if attachments else ''
        saved = save_chat_message(app, str(user_id), conversation_id, 'user', prompt, stored_files)
        if saved is None:
            return None, None, (jsonify({'success': False, 'error': 'Failed to save message'}), 500), ''

    out_queue: "queue.Queue" = queue.Queue()
    cancel = threading.Event()
    # Session lue dans la requête (le thread de l'agent n'y a pas accès) : sert à créer un site depuis le chat.
    site_ctx = {
        'app': app,
        'access_token': session.get('access_token'),
        'user_platform': session.get('user_platform'),
        'origin': request.host_url.rstrip('/'),
        'cancel': cancel,
        'last_site': last_site,                 # dernier site / projet de cette conversation (modifier, héberger)
        'confirmed': payload.get('confirmed'),  # accord explicite donné par le bouton de la carte (sinon None)
    }
    # Nouvelle discussion : l'IA lui donne un vrai nom PENDANT qu'elle répond (annoncé au navigateur par un
    # événement « title »). Un message trop vague (« bonjour ») est nommé après la réponse (voir _agent_worker).
    if not history and not already_saved:
        try:
            from conversation_titler import needs_answer_context, schedule_title

            def _push_title(title, _q=out_queue, _cid=conversation_id):
                _q.put({'type': 'title', 'conversation_id': _cid, 'title': title})

            if not needs_answer_context(prompt):
                schedule_title(app, int(user_id), conversation_id, prompt, '', on_title=_push_title)
        except Exception as title_err:
            logger.warning(f"[AgentStream] nommage de la discussion impossible: {title_err}")

    thread = threading.Thread(
        target=_agent_worker,
        args=(app, out_queue, cancel),
        kwargs=dict(
            engine=engine, user_id=int(user_id), conversation_id=conversation_id, model_prompt=model_prompt,
            history=history, attachments=attachments, level=level, model_id=payload['model_id'], lang=lang,
            site_ctx=site_ctx,
        ),
        daemon=True,
        name=f"agent-{conversation_id[:8]}",
    )
    thread.start()
    return out_queue, cancel, None, conversation_id


# ============================================================
# ROUTES
# ============================================================
@agent_chat_bp.route('/api/gemini/chat/agent/stream', methods=['POST'])
@login_required
def agent_stream():
    """Flux NDJSON : une ligne JSON par événement (voir agent_engine.py)."""
    try:
        payload = _parse_request()
        out_queue, cancel, error, conversation_id = _start_job(payload)
        if error is not None:
            return error

        def generate():
            try:
                while True:
                    try:
                        item = out_queue.get(timeout=_HEARTBEAT_SECONDS)
                    except queue.Empty:
                        yield json.dumps({'type': 'ping'}) + "\n"
                        continue
                    if item is _SENTINEL:
                        break
                    yield json.dumps(item, ensure_ascii=False) + "\n"
            finally:
                # Déconnexion du client (bouton Stop, onglet fermé) → on arrête la génération.
                cancel.set()

        return Response(
            stream_with_context(generate()),
            mimetype='application/x-ndjson; charset=utf-8',
            headers={
                'Cache-Control': 'no-cache, no-transform',
                'X-Accel-Buffering': 'no',
                'X-Conversation-Id': conversation_id,
            },
        )
    except Exception as e:
        logger.error(f"Error in agent_stream: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


def _api_login_required(fn):
    """Comme login_required, mais répond 401 en JSON (une redirection HTML ferait « télécharger » la page de connexion)."""
    from functools import wraps

    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get('user_id'):
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        return fn(*args, **kwargs)
    return wrapper


@agent_chat_bp.route('/api/chat/zip/<token>', methods=['GET'])
@_api_login_required
def download_chat_zip(token):
    """Télécharge une archive ZIP créée par l'IA dans le chat (uniquement par son propriétaire, valable 24 h)."""
    try:
        import zip_builder
        found = zip_builder.locate(int(session.get('user_id') or 0), token)
        if not found:
            return jsonify({'success': False, 'error': 'expired',
                            'message': 'This archive has expired or does not exist. Ask the AI to create it again.'}), 410
        path, name = found
        resp = send_file(path, mimetype='application/zip', as_attachment=True, download_name=name)
        resp.headers['Cache-Control'] = 'private, no-store'
        resp.headers['X-Content-Type-Options'] = 'nosniff'
        return resp
    except Exception as e:
        logger.error(f"download_chat_zip: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Download failed'}), 500


@agent_chat_bp.route('/api/chat/site-job/<int:task_id>', methods=['GET'])
@login_required
def site_job_status(task_id: int):
    """État de la carte « création de site » d'une conversation (reprise après rechargement de la page)."""
    try:
        from chat_site_builder import snapshot, _mark_seen
        user_id = session.get('user_id')
        snap = snapshot(task_id, int(user_id))
        if snap is None:
            return jsonify({'success': False, 'error': 'Task not found'}), 404
        state, final = snap
        if final:
            _mark_seen(task_id, int(user_id))
        return jsonify({'success': True, 'site': state, 'final': final})
    except Exception as e:
        logger.error(f"Error in site_job_status: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@agent_chat_bp.route('/api/chat/site-job/<int:task_id>/cancel', methods=['POST'])
@login_required
def site_job_cancel(task_id: int):
    """Bouton « Stop » de la carte : arrête une mise à jour de dépôt en cours. Avant le commit, rien n'est écrit dans le dépôt."""
    try:
        import repo_editor
        from chat_site_builder import snapshot
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        res = repo_editor.cancel_edit(int(user_id), task_id)
        snap = snapshot(task_id, int(user_id))
        body = {'success': bool(res['stopped']), 'stopped': bool(res['stopped']), 'too_late': bool(res['too_late'])}
        if snap:
            body['site'], body['final'] = snap
        if res['too_late']:
            body['error'] = 'Too late: the commit was already written in your repository.'
        elif res['none']:
            body['error'] = 'This update is not running anymore.'
        return jsonify(body)
    except Exception as e:
        logger.error(f"Error in site_job_cancel: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@agent_chat_bp.route('/api/chat/edit-job/<int:job_id>', methods=['GET'])
@login_required
def edit_job_status(job_id: int):
    """État de la carte « modification d'un site » (suivi et reprise après rechargement de la page)."""
    try:
        from chat_site_builder import snapshot_edit, _mark_edit_seen
        user_id = session.get('user_id')
        snap = snapshot_edit(job_id, int(user_id))
        if snap is None:
            return jsonify({'success': False, 'error': 'Update not found'}), 404
        state, final = snap
        if final:
            _mark_edit_seen(job_id, int(user_id))
        return jsonify({'success': True, 'site': state, 'final': final})
    except Exception as e:
        logger.error(f"Error in edit_job_status: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@agent_chat_bp.route('/api/chat/site-job/<int:task_id>/host', methods=['POST'])
@login_required
def site_job_host(task_id: int):
    """
    Bouton vert « Héberger » de la carte : le SYSTÈME met en ligne le site déjà généré (aucun appel au modèle).
    Corps JSON optionnel : {"provider": "render|vercel|netlify|cloudflare", "name": "mon-site"}.
    Renvoie tout de suite (202) l'état de la carte ; le navigateur suit ensuite la mise en ligne par GET /site-job/<id>.
    """
    try:
        from chat_site_builder import start_hosting
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        data = request.get_json(silent=True) or {}
        github_token = session.get('access_token') if session.get('user_platform') == 'github' else None
        result = start_hosting(
            current_app._get_current_object(), int(user_id), task_id, lang=_browser_lang(),
            github_token=github_token, provider=(data.get('provider') or None), name=(str(data.get('name') or '').strip() or None),
        )
        if not result.get('ok'):
            body = {'success': False, 'code': result.get('code'), 'error': result.get('error')}
            if result.get('connect'):
                body['connect'] = result['connect']          # plugins à connecter : affichés sous le bouton « Héberger »
            return jsonify(body), result.get('status', 400)
        return jsonify({'success': True, 'site': result['site'], 'final': result['final']}), 202
    except Exception as e:
        logger.error(f"Error in site_job_host: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@agent_chat_bp.route('/api/gemini/chat/message_with_files', methods=['POST'])
@login_required
def message_with_files():
    """
    Route historique appelée par l'ancien frontend (« message + fichiers »).
    Elle n'existait pas → l'envoi échouait. Réponse JSON complète (non streamée).
    """
    try:
        payload = _parse_request()
        out_queue, cancel, error, conversation_id = _start_job(payload)
        if error is not None:
            return error

        text_parts: List[str] = []
        failure: Optional[str] = None
        while True:
            item = out_queue.get()
            if item is _SENTINEL:
                break
            if item.get('type') == 'text':
                text_parts.append(item.get('text', ''))
            elif item.get('type') == 'error':
                failure = item.get('message') or 'AI Error'

        response_text = ''.join(text_parts)
        if failure and not response_text:
            return jsonify({'success': False, 'error': failure}), 500
        return jsonify({'success': True, 'response': response_text, 'conversation_id': conversation_id})
    except Exception as e:
        logger.error(f"Error in message_with_files: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500

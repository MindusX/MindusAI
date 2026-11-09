"""
forge_jobs.py
=============
État DURABLE des générations Forge : battement de cœur, progression visible par l'utilisateur,
points de sauvegarde (texte déjà écrit par l'IA, fichiers générés) et reprise après interruption.

  register()          à la création de la tâche (demande + options, sans token)
  start_heartbeat()   un « battement » toutes les 10 s tant que le travail tourne ; s'il s'arrête
                      (serveur redémarré), la tâche devient « périmée » et le superviseur la reprend
  progress()          volume de code écrit + texte partiel (sauvegarde espacée)
  checkpoint_files()  fichiers générés : la reprise ne régénère jamais ce qui existe déjà
  claim_stale()       réclame (de façon atomique entre workers) les tâches périmées
  steps               ÉTAPES visibles (ce que l'IA et le système font : écrire, tester, regarder, corriger,
                      enregistrer, mettre en ligne...) : ensure_steps() / step() / set_result()
"""

import json
import logging
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import text

from models import db
from models_hosting import ForgeTaskState

logger = logging.getLogger(__name__)

HEARTBEAT_EVERY_S = 10
STALE_AFTER_S = 60            # aucun battement depuis 60 s -> le travail est considéré perdu
PARTIAL_SAVE_EVERY_S = 6
MAX_PARTIAL_CHARS = 400_000
MAX_ATTEMPTS = 3              # reprises automatiques maximum par tâche

_last_partial = {}            # task_id -> (horodatage, nb de caractères)  (par processus)


# ------------------------------------------------------------------
# Étapes visibles (la carte « Deploy a website » les affiche telles quelles)
# ------------------------------------------------------------------
# state : todo | now | done | failed | skipped
_STEP_LABELS = {
    'read':    'Reading your repository',
    'analyze': 'Analyzing the structure and the code',
    'write':   'The AI is writing the code',
    'check':   'Checking the code, files and links',
    'open':    'Opening it in a browser (computer and phone)',
    'look':    'The AI is looking at the result',
    'fix':     'Fixing anything that looks wrong',
    'test':    'Running the backend on a test server',
    'save':    'Saving your code to your Git repository',
    'host':    'Putting it online',
    'live':    'Testing the live site',
}


def steps_for(kind: str = 'generate', hosting: bool = False) -> list:
    """Liste initiale des étapes. kind : 'generate' (nouveau projet) ou 'edit_repo' (dépôt existant)."""
    if kind == 'edit_repo':
        keys = ['read', 'analyze', 'write', 'check', 'open', 'look', 'fix', 'test', 'save']
        labels = dict(_STEP_LABELS, write='Rewriting only the files that need to change',
                      save='Committing the changes to your repository')
    else:
        keys = ['write', 'check', 'open', 'look', 'fix', 'test', 'save'] + (['host', 'live'] if hosting else [])
        labels = dict(_STEP_LABELS, write='The AI is writing your project')
    return [{'key': k, 'label': labels[k], 'state': 'todo', 'detail': ''} for k in keys]


def apply_step(steps: list, key: str, state: str, detail: str = None) -> list:
    """Change l'état d'une étape (fonction pure, testable). Une étape inconnue est ajoutée à la fin."""
    for s in steps:
        if s['key'] == key:
            s['state'] = state
            if detail is not None:
                s['detail'] = str(detail)[:300]
            return steps
    steps.append({'key': key, 'label': _STEP_LABELS.get(key, key), 'state': state, 'detail': str(detail or '')[:300]})
    return steps


def finalize_steps(steps: list, failed: bool) -> list:
    """Fin de tâche : plus aucune étape ne reste « en cours ». Réussie : les étapes non faites -> skipped."""
    for s in steps:
        if s['state'] == 'now':
            s['state'] = 'failed' if failed else 'done'
        elif s['state'] == 'todo' and not failed:
            s['state'] = 'skipped'
    return steps


def _now():
    return datetime.utcnow()


def _safe(fn):
    """Le suivi ne doit JAMAIS faire échouer une génération."""
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:
            try:
                db.session.rollback()
            except Exception:
                pass
            logger.warning(f'forge_jobs.{fn.__name__}: {e}')
            return None
    wrapper.__name__ = fn.__name__
    return wrapper


# ------------------------------------------------------------------
# Écriture
# ------------------------------------------------------------------
@_safe
def register(task_id: int, user_id: int, params: dict, hosting: bool, kind: str = 'generate'):
    st = ForgeTaskState.query.get(task_id)
    if st is None:
        st = ForgeTaskState(task_id=task_id, user_id=user_id)
        db.session.add(st)
    st.params_json = json.dumps(params, ensure_ascii=False)
    st.hosting = bool(hosting)
    st.kind = kind or 'generate'
    st.steps_json = json.dumps(steps_for(st.kind, bool(hosting)), ensure_ascii=False)
    st.phase, st.detail = 'queued', 'Waiting to start'
    st.heartbeat_at = st.started_at = _now()
    db.session.commit()


def _update(task_id: int, **vals):
    vals['heartbeat_at'] = _now()
    ForgeTaskState.query.filter_by(task_id=task_id).update(vals)
    db.session.commit()


@_safe
def set_phase(task_id: int, phase: str, detail: str = None):
    _update(task_id, phase=phase, detail=(detail or '')[:300])


@_safe
def ensure_steps(task_id: int, defs: list = None):
    """Crée la liste d'étapes si elle n'existe pas encore (reprise après redémarrage : on la garde telle quelle)."""
    st = ForgeTaskState.query.get(task_id)
    if st is None or st.steps_json:
        return
    st.steps_json = json.dumps(defs or steps_for(st.kind or 'generate', bool(st.hosting)), ensure_ascii=False)
    db.session.commit()


@_safe
def step(task_id: int, key: str, state: str, detail: str = None):
    """Met à jour UNE étape visible. Le suivi ne fait jamais échouer le travail (décorateur _safe)."""
    db.session.expire_all()
    st = ForgeTaskState.query.get(task_id)
    if st is None:
        return
    steps = json.loads(st.steps_json) if st.steps_json else steps_for(st.kind or 'generate', bool(st.hosting))
    st.steps_json = json.dumps(apply_step(steps, key, state, detail), ensure_ascii=False)
    st.heartbeat_at = _now()
    db.session.commit()


def reporter(task_id: int):
    """Fonction (clé, état, détail) à donner à forge_verifier / repo_editor pour alimenter la carte."""
    return lambda key, state, detail=None: step(task_id, key, state, detail)


@_safe
def set_result(task_id: int, result: dict):
    """Résultat final affiché à l'utilisateur (résumé en langage clair, fichiers touchés, lien du commit...)."""
    _update(task_id, result_json=json.dumps(result, ensure_ascii=False))


@_safe
def progress(task_id: int, chars: int, n: int = 0):
    """Appelé pendant que l'IA écrit : volume de code déjà produit."""
    note = 'The AI is writing the code' if not n else 'The AI is finishing the code'
    vals = {'phase': 'generating', 'chars': int(chars), 'detail': note}
    st = ForgeTaskState.query.get(task_id)
    if st is not None and st.steps_json:                       # la carte montre aussi le volume de code écrit
        steps = json.loads(st.steps_json)
        cur = next((x for x in steps if x['key'] == 'write'), None)
        if cur is None or cur['state'] in ('todo', 'now'):
            kb = max(1, int(chars) // 1024)
            vals['steps_json'] = json.dumps(apply_step(steps, 'write', 'now', f'{kb} KB written so far'
                                                       + (' · finishing' if n else '')), ensure_ascii=False)
    _update(task_id, **vals)


@_safe
def save_partial(task_id: int, partial: str):
    """Texte déjà produit par l'IA (sauvegardé toutes les quelques secondes) : permet de
    CONTINUER après une interruption au lieu de tout recommencer."""
    now = time.time()
    last = _last_partial.get(task_id)
    if last and now - last[0] < PARTIAL_SAVE_EVERY_S:
        return
    _last_partial[task_id] = (now, len(partial))
    _update(task_id, partial_text=partial[:MAX_PARTIAL_CHARS], chars=len(partial))


@_safe
def checkpoint_files(task_id: int, files: list, project_name: str = None):
    _update(task_id, files_json=json.dumps(files, ensure_ascii=False), project_name=(project_name or None),
            partial_text=None)
    _last_partial.pop(task_id, None)


@_safe
def mark_charged(task_id: int):
    _update(task_id, charged=True)


@_safe
def mark_seen(task_id: int, user_id: int):
    ForgeTaskState.query.filter_by(task_id=task_id, user_id=user_id).update({'seen': True})
    db.session.commit()


@_safe
def finish(task_id: int):
    """Sortie normale de la tâche (réussie ou échouée) : elle ne sera plus jamais reprise."""
    from models import ForgeTask
    task = ForgeTask.query.get(task_id)
    failed = bool(task and task.status == 'failed')
    extra = {}
    try:
        st = ForgeTaskState.query.get(task_id)
        if st is not None and st.steps_json:
            extra['steps_json'] = json.dumps(finalize_steps(json.loads(st.steps_json), failed), ensure_ascii=False)
    except Exception as e:
        logger.warning(f'forge_jobs.finish (étapes): {e}')
    _update(task_id, phase='failed' if failed else 'done',
            detail=(task.error_message[:300] if failed and task.error_message else None),
            partial_text=None, **extra)
    _last_partial.pop(task_id, None)


# ------------------------------------------------------------------
# Lecture
# ------------------------------------------------------------------
def load(task_id: int):
    """Dict {params, partial_text, files, project_name, charged, attempts, hosting} ou None."""
    try:
        st = ForgeTaskState.query.get(task_id)
        if st is None:
            return None
        return {
            'params': json.loads(st.params_json or '{}'),
            'partial_text': st.partial_text,
            'files': json.loads(st.files_json) if st.files_json else None,
            'project_name': st.project_name,
            'charged': bool(st.charged),
            'attempts': st.attempts or 0,
            'hosting': bool(st.hosting),
            'kind': st.kind or 'generate',
            'result': json.loads(st.result_json) if st.result_json else None,
            'user_id': st.user_id,
        }
    except Exception as e:
        logger.warning(f'forge_jobs.load: {e}')
        return None


def progress_dict(task_id: int):
    """Ce que la page affiche pendant que l'IA travaille (aucun code)."""
    try:
        db.session.expire_all()
        st = ForgeTaskState.query.get(task_id)
        if st is None:
            return None
        try:
            steps = json.loads(st.steps_json) if st.steps_json else None
        except ValueError:
            steps = None
        try:
            result = json.loads(st.result_json) if st.result_json else None
        except ValueError:
            result = None
        return {
            'phase': st.phase, 'detail': st.detail, 'chars': st.chars or 0,
            'kind': st.kind or 'generate', 'steps': steps, 'result': result,
            'resumed': (st.attempts or 0) > 0,
            'started_at': st.started_at.isoformat() if st.started_at else None,
            'heartbeat_at': st.heartbeat_at.isoformat() if st.heartbeat_at else None,
        }
    except Exception as e:
        logger.warning(f'forge_jobs.progress_dict: {e}')
        return None


# ------------------------------------------------------------------
# Battement de cœur
# ------------------------------------------------------------------
def start_heartbeat(app, kind: str, ident: int) -> threading.Event:
    """Démarre un battement toutes les HEARTBEAT_EVERY_S secondes. Retourne l'événement d'arrêt
    (appeler .set() quand le travail est terminé). kind : 'forge' (tâche) ou 'edit' (mise à jour)."""
    stop = threading.Event()

    def _loop():
        while not stop.wait(HEARTBEAT_EVERY_S):
            try:
                with app.app_context():
                    if kind == 'forge':
                        db.session.execute(text('UPDATE forge_task_state SET heartbeat_at=:n WHERE task_id=:i'),
                                           {'n': _now(), 'i': ident})
                    else:
                        db.session.execute(text("UPDATE site_edit_jobs SET updated_at=:n "
                                                "WHERE id=:i AND status='running'"), {'n': _now(), 'i': ident})
                    db.session.commit()
            except Exception as e:
                logger.warning(f'heartbeat {kind}#{ident}: {e}')
                try:
                    db.session.rollback()
                except Exception:
                    pass

    threading.Thread(target=_loop, daemon=True, name=f'heartbeat-{kind}-{ident}').start()
    return stop


# ------------------------------------------------------------------
# Reprise : réclamation atomique des tâches périmées
# ------------------------------------------------------------------
def claim_stale_generations(limit: int = 10) -> list:
    """Retourne les task_id réclamés par CE processus (un seul worker peut réclamer une tâche)."""
    cutoff = _now() - timedelta(seconds=STALE_AFTER_S)
    rows = db.session.execute(text("""
        SELECT s.task_id FROM forge_task_state s
        JOIN forge_tasks t ON t.id = s.task_id
        WHERE s.heartbeat_at < :c AND s.attempts < :m
          AND ( t.status IN ('pending', 'processing')
                OR (t.status = 'completed' AND s.hosting = TRUE AND s.phase IN ('saving', 'hosting')) )
        ORDER BY s.task_id LIMIT :l
    """), {'c': cutoff, 'm': MAX_ATTEMPTS, 'l': limit}).fetchall()

    claimed = []
    for (tid,) in rows:
        res = db.session.execute(text("""
            UPDATE forge_task_state SET heartbeat_at = :n, attempts = attempts + 1
            WHERE task_id = :i AND heartbeat_at < :c
        """), {'n': _now(), 'i': tid, 'c': cutoff})
        db.session.commit()
        if res.rowcount == 1:
            claimed.append(tid)
    return claimed


def fail_exhausted() -> int:
    """Tâches interrompues trop de fois : on les termine proprement (message clair, aucun crédit)."""
    cutoff = _now() - timedelta(seconds=STALE_AFTER_S)
    rows = db.session.execute(text("""
        SELECT s.task_id FROM forge_task_state s JOIN forge_tasks t ON t.id = s.task_id
        WHERE s.heartbeat_at < :c AND s.attempts >= :m AND t.status IN ('pending', 'processing')
    """), {'c': cutoff, 'm': MAX_ATTEMPTS}).fetchall()
    n = 0
    msg = ("La génération a été interrompue plusieurs fois par un redémarrage du serveur. "
           "Aucun crédit n'a été utilisé : relancez-la.")
    for (tid,) in rows:
        db.session.execute(text("UPDATE forge_tasks SET status='failed', error_message=:m, completed_at=:n "
                                "WHERE id=:i AND status IN ('pending','processing')"),
                           {'m': msg, 'n': _now(), 'i': tid})
        db.session.execute(text("UPDATE forge_task_state SET phase='failed', detail=:m WHERE task_id=:i"),
                           {'m': msg[:300], 'i': tid})
        db.session.commit()
        n += 1
    return n


def fail_orphans(older_than_min: int = 45) -> int:
    """Anciennes tâches 'pending/processing' SANS état durable (créées avant cette version) :
    on les termine, sinon la page afficherait « Generating… » indéfiniment."""
    cutoff = _now() - timedelta(minutes=older_than_min)
    res = db.session.execute(text("""
        UPDATE forge_tasks SET status='failed', completed_at=:n,
               error_message='La génération a été interrompue (redémarrage du serveur). Aucun crédit utilisé : relancez-la.'
        WHERE status IN ('pending','processing') AND created_at < :c
          AND id NOT IN (SELECT task_id FROM forge_task_state)
    """), {'n': _now(), 'c': cutoff})
    db.session.commit()
    return res.rowcount or 0


# ------------------------------------------------------------------
# Reprise des mises à jour de sites (Edit)
# ------------------------------------------------------------------
def claim_stale_edits(limit: int = 10) -> list:
    cutoff = _now() - timedelta(seconds=STALE_AFTER_S)
    rows = db.session.execute(text("""
        SELECT id FROM site_edit_jobs
        WHERE status = 'running' AND updated_at < :c AND COALESCE(attempts, 0) < :m
        ORDER BY id LIMIT :l
    """), {'c': cutoff, 'm': MAX_ATTEMPTS, 'l': limit}).fetchall()
    claimed = []
    for (jid,) in rows:
        res = db.session.execute(text("""
            UPDATE site_edit_jobs SET updated_at = :n, attempts = COALESCE(attempts, 0) + 1
            WHERE id = :i AND status = 'running' AND updated_at < :c
        """), {'n': _now(), 'i': jid, 'c': cutoff})
        db.session.commit()
        if res.rowcount == 1:
            claimed.append(jid)
    return claimed


def fail_exhausted_edits() -> int:
    cutoff = _now() - timedelta(seconds=STALE_AFTER_S)
    res = db.session.execute(text("""
        UPDATE site_edit_jobs SET status = 'failed',
               error = 'La mise à jour a été interrompue plusieurs fois par un redémarrage du serveur. Votre site n''a pas été modifié : relancez-la.'
        WHERE status = 'running' AND updated_at < :c AND COALESCE(attempts, 0) >= :m
    """), {'c': cutoff, 'm': MAX_ATTEMPTS})
    db.session.commit()
    return res.rowcount or 0

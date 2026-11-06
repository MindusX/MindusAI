"""
forge_supervisor.py
===================
Reprise automatique du travail interrompu par un redémarrage du serveur.

Contexte : une génération (ou une mise à jour de site) tourne dans un thread. Si le serveur redémarre
(déploiement Render, recyclage d'un worker Gunicorn...), le thread disparaît. Chaque travail en cours
« bat » toutes les 10 s dans la base (forge_jobs.start_heartbeat). Ce superviseur, toutes les 20 s :

  1. cherche les travaux sans battement depuis 60 s (donc perdus) ;
  2. les RÉCLAME de façon atomique (un seul worker les reprend) ;
  3. les relance : la génération reprend là où elle en était (texte déjà écrit, fichiers déjà générés),
     la mise à jour d'un site reprend à la publication si la nouvelle version était déjà enregistrée ;
  4. termine proprement ceux qui ont été interrompus trop de fois (message clair, aucun crédit utilisé).

Plusieurs workers lancent ce superviseur : un verrou PostgreSQL (advisory lock) garantit qu'un seul
exécute un cycle à la fois, et la réclamation atomique évite tout doublon.
"""

import logging
import os
import threading
import time

from sqlalchemy import text

from models import db
import forge_jobs

logger = logging.getLogger(__name__)

LOCK_KEY = 727_002
CYCLE_EVERY_S = 20
_started = False


def _resume_generation(app, task_id: int):
    st = forge_jobs.load(task_id)
    if not st:
        return
    p = st['params']
    from hosting_service import resolve_github_token
    if st.get('kind') == 'edit_repo' or p.get('mode') == 'edit_repo':
        import repo_editor
        logger.warning(f"♻️ supervisor: reprise de la modification de dépôt {task_id} (reprise n°{st['attempts']})")
        threading.Thread(target=repo_editor.run_repo_edit,
                         args=(app, task_id, resolve_github_token(st['user_id']), True),
                         daemon=True, name=f'repo-edit-resume-{task_id}').start()
        return
    from handlers import get_forge_engine
    engine = get_forge_engine()
    if not engine:
        logger.error(f'supervisor: moteur Forge indisponible, tâche {task_id} non reprise')
        return
    # pas de session : token personnel (plugin). Le token GitHub ne vaut QUE pour GitHub ; GitLab / Bitbucket
    # retrouvent leur propre token dans le moteur.
    token = resolve_github_token(st['user_id']) if (p.get('platform') or 'github') == 'github' else None
    logger.warning(f"♻️ supervisor: reprise de la génération {task_id} (reprise n°{st['attempts']})")
    threading.Thread(
        target=engine.execute_forge_async,
        args=(app, task_id, p.get('prompt', ''), p.get('platform', 'github'),
              p.get('repository_name', 'temp'), token),
        kwargs={'workspace': p.get('workspace'), 'project_context': p.get('project_context'),
                'branch': p.get('branch') or 'main', 'generation_level': p.get('generation_level') or 'fast',
                'host_site': p.get('host_site'), 'model_id': p.get('model_id'), 'resume': True,
                'provider': p.get('provider'), 'static_site': p.get('static_site')},
        daemon=True, name=f'forge-resume-{task_id}',
    ).start()


def _resume_edit(app, job_id: int):
    from site_editor import _run_edit
    from hosting_service import resolve_github_token
    from models_hosting import SiteEditJob
    job = SiteEditJob.query.get(job_id)
    if not job:
        return
    logger.warning(f'♻️ supervisor: reprise de la mise à jour {job_id} (reprise n°{job.attempts})')
    threading.Thread(
        target=_run_edit, args=(app, job_id, resolve_github_token(job.user_id), job.model_id, True),
        daemon=True, name=f'edit-resume-{job_id}',
    ).start()


def run_cycle(app) -> dict:
    out = {'generations': 0, 'edits': 0, 'failed': 0}
    for tid in forge_jobs.claim_stale_generations():
        _resume_generation(app, tid)
        out['generations'] += 1
    for jid in forge_jobs.claim_stale_edits():
        _resume_edit(app, jid)
        out['edits'] += 1
    out['failed'] += forge_jobs.fail_exhausted()
    out['failed'] += forge_jobs.fail_exhausted_edits()
    out['failed'] += forge_jobs.fail_orphans()
    return out


def _loop(app):
    time.sleep(15)          # laisse l'application finir de démarrer ; une reprise survient donc très vite après un redémarrage
    while True:
        conn = None
        try:
            with app.app_context():
                conn = db.engine.connect()
                got = conn.execute(text('SELECT pg_try_advisory_lock(:k)'), {'k': LOCK_KEY}).scalar()
                if got:
                    try:
                        r = run_cycle(app)
                        if any(r.values()):
                            logger.info(f'forge supervisor: {r}')
                    finally:
                        conn.execute(text('SELECT pg_advisory_unlock(:k)'), {'k': LOCK_KEY})
        except Exception as e:
            logger.error(f'❌ forge supervisor: {e}')
            try:
                db.session.rollback()
            except Exception:
                pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        time.sleep(CYCLE_EVERY_S)


def start_supervisor(app):
    """Démarre le superviseur une seule fois par processus."""
    global _started
    if _started or os.environ.get('FORGE_SUPERVISOR', '1') == '0':
        return
    _started = True
    threading.Thread(target=_loop, args=(app,), daemon=True, name='forge-supervisor').start()
    logger.info(f'🛟 forge supervisor démarré (cycle {CYCLE_EVERY_S}s, reprise après {forge_jobs.STALE_AFTER_S}s sans battement)')

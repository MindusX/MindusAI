"""
deploy_doctor.py
================
Le système (et l'IA) VOIENT les logs de Render pendant le déploiement et corrigent chaque erreur
jusqu'à ce que le site soit réellement en ligne.

  watch_and_heal(...)   appelé par hosting_service._run_deploy juste après l'envoi chez Render :
        boucle  SUIVRE le déploiement (statut + logs de build et d'application, affichés en direct)
                -> en ligne ET la page répond ?  terminé
                -> échec (build raté, démarrage raté, erreur 500...) : DIAGNOSTIC des logs
                   -> incident passager de Render : on relance simplement
                   -> erreur dans le code / les dépendances : l'IA corrige, le correctif est TESTÉ EN LOCAL
                      (backend_repair), enregistré comme nouvelle version, poussé, et on recommence à suivre
        jusqu'à FORGE_DEPLOY_FIX_ROUNDS tentatives (défaut 5) ou FORGE_DEPLOY_FIX_BUDGET_S (défaut 2400 s).
        Si la MÊME erreur revient après une correction, on s'arrête avec un message précis (pas de boucle infinie).

  heal_site(app, site_id, user_id)   même chose à la demande (bouton / outil du chat « fix_deployment ») sur un site existant.
  read_logs(site, user_id, ...)      lit les logs actuels d'un site chez Render (outil du chat « get_deploy_logs », route API).

Chaque tour est enregistré dans la table deploy_logs (diagnostic + fin des logs) : l'interface et l'IA du chat peuvent
les relire à tout moment.

Tout ce qui est affiché à l'utilisateur pendant le déploiement passe par `say(message)` (anglais clair).
"""

import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional

import requests

import log_analyzer
import render_logs
from hosting_providers import ProviderError

logger = logging.getLogger(__name__)

POLL_S = 6
CRASH_GRACE_S = 12            # le crash doit être confirmé sur 2 relevés espacés avant d'être déclaré
POST_LIVE_WATCH_S = 40        # après « live » : on surveille encore les logs et la page
NO_DEPLOY_WAIT_S = 90         # un déploiement doit apparaître chez Render dans ce délai


class HealFailed(ProviderError):
    """Le déploiement n'a pas pu être mis en ligne, même après correction. Le message dit pourquoi."""


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def _short(txt, n=160) -> str:
    return re.sub(r'\s+', ' ', str(txt or '')).strip()[:n]


def enabled() -> bool:
    return os.environ.get('FORGE_DEPLOY_DOCTOR', '1').strip().lower() not in ('0', 'false', 'no', 'off')


# ============================================================
# SUIVI D'UN DÉPLOIEMENT
# ============================================================
class _Buffer:
    """Logs vus pendant le suivi (plafonnés) + identifiants déjà lus."""

    def __init__(self):
        self.lines: List[Dict] = []
        self.seen: set = set()

    def add(self, entries: List[Dict]):
        self.lines += entries
        if len(self.lines) > 3000:
            self.lines = self.lines[-3000:]

    def text(self, types=None) -> str:
        sel = [e for e in self.lines if not types or e['type'] in types]
        return '\n'.join(e['message'] for e in sel)

    def tail(self, n=140) -> str:
        sel = [e for e in self.lines if e['message'].strip()][-n:]
        return '\n'.join(f"[{e['type'] or 'log'}] {e['message']}" for e in sel)


def _public_status(url: str) -> Optional[int]:
    try:
        r = requests.get(url, timeout=20, allow_redirects=True, headers={'User-Agent': 'MindusForge-HealthCheck/1.0'})
        routing = {str(k).lower(): str(v).lower() for k, v in r.headers.items()}.get('x-render-routing', '')
        if 'no-server' in routing:
            return 503
        return r.status_code
    except requests.RequestException:
        return None


def watch_deploy(rl: 'render_logs.RenderLogs', public_url: str, since: datetime, say: Callable, deadline: float,
                 paths: List[str]) -> Dict:
    """
    Suit UN déploiement jusqu'à son issue. Retourne :
      {'state': 'live'|'failed'|'timeout', 'status', 'deploy_id', 'logs': texte, 'analysis': diagnostic|None}
    """
    buf = _Buffer()
    started = time.time()
    deploy = None
    crash_first = None
    live_since = None
    last_msg = ''

    def show(msg):
        nonlocal last_msg
        if msg and msg != last_msg:
            last_msg = msg
            say(msg)

    while time.time() < deadline:
        # ---- 1. quel déploiement ? (le plus récent depuis l'envoi : un nouveau remplace un ancien annulé) ----
        d = rl.latest_deploy(since)
        if d is None:
            if time.time() - started > NO_DEPLOY_WAIT_S:
                return {'state': 'failed', 'status': 'not_started', 'deploy_id': None, 'logs': buf.tail(),
                        'analysis': {'kind': 'platform', 'summary': 'Render did not start a deployment', 'exception': '',
                                     'trace': '', 'files': [], 'hints': [], 'signature': 'nodeploy', 'transient': True}}
            time.sleep(POLL_S)
            continue
        deploy = d
        status = d['status']

        # ---- 2. nouveaux logs (build + application) ----
        try:
            fresh = rl.new_logs(since, buf.seen)
        except Exception as e:                               # la lecture des logs ne doit jamais casser le suivi
            logger.warning(f'deploy_doctor: lecture des logs impossible: {e}')
            fresh = []
        buf.add(fresh)
        last = render_logs.last_line(fresh)
        if status in ('build_in_progress', 'created'):
            show(f'Render is building: {last}' if last else 'Render is building your site')
        elif status in ('update_in_progress', 'pre_deploy_in_progress'):
            show(f'Render is starting your app: {last}' if last else 'Render is starting your app')

        app_text = buf.text(('app',)) or ''
        # ---- 3. échec déclaré par Render ----
        if status in render_logs.STATUS_FAILED:
            time.sleep(3)                                    # laisse les derniers logs arriver
            try:
                buf.add(rl.new_logs(since, buf.seen))
            except Exception:
                pass
            return {'state': 'failed', 'status': status, 'deploy_id': d['id'], 'logs': buf.tail(),
                    'analysis': log_analyzer.analyze(buf.text(), paths)}

        # ---- 4. crash visible dans les logs : inutile d'attendre le délai de Render (jusqu'à 15 min) ----
        if status in render_logs.STATUS_RUNNING or status == 'live':
            if log_analyzer.crash_detected(app_text):
                if crash_first is None:
                    crash_first = time.time()
                    show('An error appeared in the logs: checking it')
                elif time.time() - crash_first >= CRASH_GRACE_S:
                    return {'state': 'failed', 'status': status, 'deploy_id': d['id'], 'logs': buf.tail(),
                            'analysis': log_analyzer.analyze(buf.text(), paths)}
            else:
                crash_first = None

        # ---- 5. en ligne : la page répond-elle vraiment, sans erreur dans les logs ? ----
        if status in render_logs.STATUS_LIVE:
            live_since = live_since or time.time()
            waited = time.time() - live_since
            code = _public_status(public_url) if public_url else None
            crashed = log_analyzer.crash_detected(app_text)
            if code is not None and code < 500 and not crashed:
                return {'state': 'live', 'status': status, 'deploy_id': d['id'], 'logs': buf.tail(), 'analysis': None}
            if code is not None and code >= 500 and waited >= 20:
                try:
                    buf.add(rl.new_logs(since, buf.seen))
                except Exception:
                    pass
                a = log_analyzer.analyze(buf.text(('app',)) or buf.text(), paths)
                a['summary'] = f'the live site answers HTTP {code}: ' + a['summary']
                return {'state': 'failed', 'status': status, 'deploy_id': d['id'], 'logs': buf.tail(), 'analysis': a}
            if waited > POST_LIVE_WATCH_S + 60:
                a = log_analyzer.analyze(buf.text(), paths)
                a['summary'] = 'the service is marked live but the address does not answer correctly'
                return {'state': 'failed', 'status': status, 'deploy_id': d['id'], 'logs': buf.tail(), 'analysis': a}
            show('Render says the site is live: testing the address')
        time.sleep(POLL_S)

    a = log_analyzer.analyze(buf.text(), paths) if buf.lines else None
    return {'state': 'timeout', 'status': (deploy or {}).get('status', ''), 'deploy_id': (deploy or {}).get('id'),
            'logs': buf.tail(), 'analysis': a}


# ============================================================
# ENREGISTREMENT DES TOURS (relisibles par l'interface et par l'IA du chat)
# ============================================================
def _record(site_id: int, version: int, round_no: int, result: Dict, action: str):
    try:
        from models import db
        from models_hosting import DeployLog
        a = result.get('analysis') or {}
        row = DeployLog(site_id=site_id, version=version, round_no=round_no, deploy_id=result.get('deploy_id'),
                        status=result.get('state') or result.get('status'), kind=a.get('kind'),
                        summary=_short(a.get('summary') or ('live' if result.get('state') == 'live' else ''), 500),
                        action=_short(action, 400), log_text=(result.get('logs') or '')[-60000:])
        db.session.add(row)
        db.session.commit()
    except Exception as e:
        logger.warning(f'deploy_doctor: enregistrement du tour impossible: {e}')
        try:
            from models import db
            db.session.rollback()
        except Exception:
            pass


# ============================================================
# CORRECTION
# ============================================================
def _make_ask_ai(model_id: Optional[str]):
    try:
        from handlers import get_forge_engine
        engine = get_forge_engine()
        if engine:
            return engine.make_ask_ai(model_id)
    except Exception as e:
        logger.error(f'deploy_doctor: moteur IA indisponible: {e}')
    return None


def _task_context(site) -> Dict:
    """Demande d'origine et modèle choisi (depuis la tâche Forge qui a créé le site), si elles existent."""
    ctx = {'brief': f'Backend project « {site.name} »', 'model_id': None}
    try:
        if site.forge_task_id:
            import forge_jobs
            st = forge_jobs.load(site.forge_task_id) or {}
            p = st.get('params') or {}
            ctx['brief'] = p.get('prompt') or ctx['brief']
            ctx['model_id'] = p.get('model_id')
    except Exception:
        pass
    return ctx


def _deploy_files_for(files: List[dict]):
    """Plan + fichiers prêts pour Render (gunicorn, Procfile...) à partir des fichiers du projet."""
    import project_inspector
    plan = project_inspector.inspect_project(files)
    if not plan.get('ok'):
        return plan, files
    return plan, project_inspector.deploy_files(files, plan)


def _fix_files(files: List[dict], analysis: Dict, logs: str, ctx: Dict, ask_ai, say) -> Optional[tuple]:
    """L'IA corrige à partir des logs ; le correctif est testé en local avant d'être poussé. (fichiers, résumé) ou None."""
    import backend_repair
    import known_fixes
    from forge_edit_core import EditProblem
    det_files, det_notes = known_fixes.apply_known_fixes(files, logs or '')     # erreur connue : correction directe, sans IA
    if det_notes:
        say(f'Known error fixed automatically: {_short(det_notes[0], 110)}')
        return det_files, '; '.join(det_notes)
    try:
        new_files, summary, touched = backend_repair.repair_from_logs(files, analysis, logs, ctx['brief'], ask_ai)
    except EditProblem as e:
        say(f'The AI could not produce a reliable fix: {_short(e, 90)}')
        return None
    if not touched:
        say('The AI found nothing it could safely change')
        return None
    say(f"The AI fixed {len(touched)} file(s): {_short(summary, 90)}. Testing the fix on a local test server")
    try:
        t = backend_repair.test_and_repair(
            new_files, ctx['brief'], ask_ai, report=lambda k, s, d=None: say(f'Local test: {_short(d, 110)}') if d else None,
            max_rounds=2, budget_s=420)
        if t.get('ran'):
            new_files = t['files']
            if t.get('blocking'):
                say('The local test still finds a problem; sending the best version anyway')
    except Exception as e:
        logger.warning(f'deploy_doctor: test local du correctif impossible: {e}')
    return new_files, summary


# ============================================================
# BOUCLE PRINCIPALE : SUIVRE -> DIAGNOSTIQUER -> CORRIGER -> POUSSER -> SUIVRE
# ============================================================
def watch_and_heal(app, site, adapter, user_files: List[dict], plan: dict, version: int, say: Callable,
                   since: datetime, public_url: str) -> Dict:
    """
    Appelé APRÈS l'envoi de la version `version` à Render. `user_files` = fichiers du projet (sans les ajouts de
    démarrage). Retourne {'version': dernière version déployée, 'rounds': n, 'fixed': [résumés]} quand le site est en ligne ;
    lève HealFailed (message précis) sinon. Les nouvelles versions sont enregistrées (site_versions) : rollback possible.
    """
    from hosting_service import save_version
    from models import db

    rounds = _env_int('FORGE_DEPLOY_FIX_ROUNDS', 5)
    budget = _env_int('FORGE_DEPLOY_FIX_BUDGET_S', 2400)
    wait_each = _env_int('HEALTH_TIMEOUT_DYNAMIC_S', 900)
    t0 = time.time()
    rl = render_logs.RenderLogs(adapter, site.provider_service_id)
    ctx = _task_context(site)
    ask_ai = None
    fixed: List[str] = []
    last_sig, repeats, transient_retries = None, 0, 0
    files = user_files
    paths = [f['path'] for f in files]

    for rnd in range(1, rounds + 2):
        say(f'Waiting for Render (attempt {rnd})' if rnd > 1 else 'Following the deployment on Render')
        res = watch_deploy(rl, public_url, since, say, min(time.time() + wait_each, t0 + budget), paths)
        _record(site.id, version, rnd, res, 'watch')
        if res['state'] == 'live':
            if fixed:
                say(f'Your site is live after {len(fixed)} automatic fix(es)')
            return {'version': version, 'rounds': rnd, 'fixed': fixed}

        a = res.get('analysis') or log_analyzer.analyze(res.get('logs') or '', paths)
        summary = a.get('summary') or 'unknown error'
        say(f'Render problem found: {_short(summary, 120)}')
        site.error_message = _short(f'Render: {summary}', 900)
        db.session.commit()

        out_of_time = time.time() >= t0 + budget
        if rnd > rounds or out_of_time:
            raise HealFailed(f"Render could not start the site after {rnd - 1} automatic fix attempt(s). Last error: {summary}")

        # incident passager de la plateforme : on relance sans toucher au code
        if a.get('transient') and transient_retries < 2:
            transient_retries += 1
            say('This looks like a temporary Render problem: deploying again')
            since = datetime.utcnow()
            rl.trigger_deploy(clear_cache=transient_retries > 1)
            _record(site.id, version, rnd, {'state': 'retry', 'analysis': a, 'logs': ''}, 'redeploy (temporary problem)')
            continue

        # la même erreur après une correction : l'IA tourne en rond
        if a['signature'] == last_sig:
            repeats += 1
            if repeats >= 2:
                raise HealFailed(f'The same error came back after the AI fixed it twice: {summary}')
        else:
            repeats = 0
        last_sig = a['signature']

        # ---- l'IA lit les logs et corrige ----
        if ask_ai is None:
            ask_ai = _make_ask_ai(ctx['model_id'])
        if ask_ai is None:
            raise HealFailed(f'The AI is not available to fix the problem. Error: {summary}')
        say(f'The AI is reading the Render logs to fix the problem (fix {rnd}/{rounds})')
        got = _fix_files(files, a, res.get('logs') or '', ctx, ask_ai, say)
        if not got:
            raise HealFailed(f'The AI could not fix the problem automatically. Error: {summary}')
        new_files, fix_summary = got
        files = new_files
        paths = [f['path'] for f in files]
        fixed.append(fix_summary or 'automatic fix')

        # ---- nouvelle version, poussée chez Render ----
        ver = save_version(site, files, note=f'dynamic: auto-fix from Render logs (round {rnd})')
        version = ver.version
        plan2, to_push = _deploy_files_for(files)
        if not plan2.get('ok'):
            raise HealFailed(plan2.get('reason') or 'The project is no longer recognized as a backend after the fix.')
        say('Sending the fixed files to Render')
        since = datetime.utcnow()
        if plan2.get('start_cmd') != plan.get('start_cmd') or plan2.get('build_cmd') != plan.get('build_cmd'):
            rl.update_commands(plan2.get('build_cmd'), plan2.get('start_cmd'))
            plan = {**plan, 'start_cmd': plan2.get('start_cmd'), 'build_cmd': plan2.get('build_cmd')}
        adapter.deploy(site, to_push)
        _record(site.id, version, rnd, {'state': 'pushed', 'analysis': a, 'logs': ''}, f'fix pushed: {fix_summary}')
    raise HealFailed('Render could not start the site.')


# ============================================================
# À LA DEMANDE : LIRE LES LOGS / RÉPARER UN SITE EXISTANT
# ============================================================
def _adapter_for(site, user_id: int):
    from hosting_service import _build_adapter, resolve_github_token
    if (site.provider or '') != 'render' or not site.provider_service_id:
        raise ProviderError('Only sites hosted on Render have readable logs.')
    return _build_adapter('render', user_id, resolve_github_token(user_id))


def read_logs(site, user_id: int, kind: str = 'all', minutes: int = 60, lines: int = 120) -> Dict:
    """Logs actuels du site chez Render + diagnostic. {'ok', 'logs', 'analysis', 'deploys', 'error'}."""
    try:
        adapter = _adapter_for(site, user_id)
    except Exception as e:
        return {'ok': False, 'error': str(e), 'logs': '', 'analysis': None, 'deploys': []}
    rl = render_logs.RenderLogs(adapter, site.provider_service_id)
    types = {'build': ('build',), 'app': ('app',)}.get(kind, ('build', 'app'))
    text = rl.tail(minutes=max(5, min(minutes, 24 * 60)), types=types, lines=max(20, min(lines, 400)))
    deploys = [{'id': d['id'], 'status': d['status'], 'created': d['created'].isoformat() if d['created'] else None}
               for d in rl.deploys(4)]
    if not text and rl.last_error:
        return {'ok': False, 'error': rl.last_error, 'logs': '', 'analysis': None, 'deploys': deploys}
    paths = []
    try:
        from models_hosting import SiteVersion
        v = SiteVersion.query.filter_by(site_id=site.id, version=site.current_version).first()
        paths = [f['path'] for f in v.files()] if v else []
    except Exception:
        pass
    a = log_analyzer.analyze(text, paths) if text else None
    if a:
        a = {k: v for k, v in a.items() if k != 'trace'} | {'trace': a.get('trace', '')[-1500:]}
    return {'ok': True, 'error': '', 'logs': text, 'analysis': a, 'deploys': deploys}


_running: Dict[int, float] = {}
_lock = threading.Lock()


def _heal_thread(app, site_id: int, user_id: int):
    with app.app_context():
        from models import db
        from models_hosting import HostedSite, SiteVersion
        try:
            site = HostedSite.query.get(site_id)
            if not site:
                return
            adapter = _adapter_for(site, user_id)
            ver = SiteVersion.query.filter_by(site_id=site_id, version=site.current_version).first() or \
                SiteVersion.query.filter_by(site_id=site_id).order_by(SiteVersion.version.desc()).first()
            if not ver:
                raise HealFailed('No saved version for this site.')
            files = ver.files()
            plan, to_push = _deploy_files_for(files)
            if not plan.get('ok'):
                raise HealFailed(plan.get('reason') or 'Not a backend project.')

            def say(msg):
                logger.info(f'doctor[{site.name}]: {msg}')
                site.error_message = _short(msg, 900)
                try:
                    db.session.commit()
                except Exception:
                    db.session.rollback()

            site.status = 'deploying'
            db.session.commit()
            since = datetime.utcnow()
            rl = render_logs.RenderLogs(adapter, site.provider_service_id)
            say('Redeploying and reading the Render logs')
            rl.trigger_deploy()
            out = watch_and_heal(app, site, adapter, files, plan, ver.version, say, since, site.public_url)
            site.status, site.health_ok, site.error_message = 'live', True, None
            site.current_version = out['version']
            site.last_health_at = datetime.utcnow()
            site.consecutive_failures = 0
            db.session.commit()
        except Exception as e:
            logger.error(f'deploy_doctor: réparation du site {site_id} échouée: {e}')
            try:
                db.session.rollback()
                site = HostedSite.query.get(site_id)
                if site:
                    site.status = 'failed'
                    site.health_ok = False
                    site.error_message = _short(str(e), 900)
                    db.session.commit()
            except Exception:
                pass
        finally:
            with _lock:
                _running.pop(site_id, None)


def start_heal(app, site_id: int, user_id: int) -> bool:
    """Lance la réparation d'un site en arrière-plan. False si une réparation est déjà en cours pour ce site."""
    with _lock:
        if site_id in _running and time.time() - _running[site_id] < 3000:
            return False
        _running[site_id] = time.time()
    threading.Thread(target=_heal_thread, args=(app, site_id, user_id), daemon=True, name=f'doctor-{site_id}').start()
    return True


def recent_rounds(site_id: int, limit: int = 10) -> List[Dict]:
    try:
        from models_hosting import DeployLog
        rows = DeployLog.query.filter_by(site_id=site_id).order_by(DeployLog.id.desc()).limit(limit).all()
        return [r.to_dict() for r in rows]
    except Exception:
        return []

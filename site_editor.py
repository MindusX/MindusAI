"""
site_editor.py
==============
Mise à jour d'un site existant par l'IA (bouton « Edit ») et suppression définitive (bouton « Delete »).

MISE À JOUR  (thread en arrière-plan, progression en base : table site_edit_jobs)
  1. Lecture du dépôt GitHub du site (à défaut : dernière version enregistrée chez nous).
  2. Analyse de la structure ; sur un gros projet, l'IA choisit d'abord les fichiers utiles.
  3. L'IA réécrit UNIQUEMENT les fichiers concernés (prompts : site_editor_prompts.py).
     Format par balises <<<FILE: chemin>>> (plus de JSON à échapper) ; si le modèle atteint sa
     limite de sortie, la réponse est POURSUIVIE automatiquement : un gros projet n'est plus coupé.
     Le travail tourne en arrière-plan : l'utilisateur peut quitter le site, la tâche continue.
  4. Contrôles : fichiers complets (pas de « ... »), CSS/JSON/HTML cohérents,
     aucun lien cassé nouveau, index.html présent. Si un contrôle échoue : une 2e tentative
     avec le motif du refus ; sinon on s'arrête SANS rien toucher.
  4b. TEST DE BOUT EN BOUT (forge_verifier.py) : le site modifié est ouvert dans un vrai navigateur
     (ordinateur + téléphone), l'IA REGARDE les captures, corrige si besoin. Les défauts qui existaient déjà
     avant la modification ne bloquent pas. Si un défaut NOUVEAU subsiste : on s'arrête SANS rien toucher.
  5. Nouvelle version enregistrée -> dépôt GitHub écrasé -> redéploiement Render.
     Si le redéploiement échoue, la version précédente est restaurée. Puis test de l'adresse publique.
  6. Crédits : débités UNE FOIS, après succès, selon la complexité (forge_credits.py).

SUPPRESSION  : service Render -> dépôt GitHub (mindus-site-*) -> notre base. Relançable.
"""

import json
import logging
import posixpath
import re
import threading
from datetime import datetime

from models import db
from models_hosting import HostedSite, SiteVersion, SiteEditJob
from hosting_providers import ProviderError
from hosting_service import _build_adapter, _run_deploy, save_version, clean_files, resolve_github_token
import forge_jobs
import chunked_edit
from site_editor_prompts import (
    SITE_EDIT_SYSTEM_PROMPT, SITE_SELECT_SYSTEM_PROMPT,
    build_edit_user_message, build_select_user_message,
    upgrade_system_prompt, DYNAMIC_PROJECT_EDIT_NOTE,
)
# Briques pures partagées (lecture de la réponse de l'IA, contrôles, fusion) : voir forge_edit_core.py
from forge_edit_core import (
    EditProblem, parse_json as _parse_json, parse_response as _parse_response, merge_changes, diff_files,
)

logger = logging.getLogger(__name__)

CONTEXT_BUDGET_CHARS = 120_000     # au-delà : l'IA choisit d'abord les fichiers utiles
MAX_SELECTED_FILES = 12
MAX_AI_ATTEMPTS = 3
AI_MAX_TOKENS = 32000              # plafonné par chaque modèle ; la suite vient par continuation
AI_CALL_TIMEOUT = 420

STEP_DEFS = [
    ('read',    'Reading your project on GitHub'),
    ('analyze', 'Analyzing the structure and the code'),
    ('write',   'Rewriting only the files that need to change'),
    ('check',   'Checking that nothing is broken'),
    ('open',    'Opening the updated site in a browser (computer and phone)'),
    ('look',    'The AI is looking at the result'),
    ('fix',     'Fixing anything that looks wrong'),
    ('publish', 'Replacing your site with the new version'),
    ('live',    'Testing the live site'),
]


class EditFailed(Exception):
    """L'échec est définitif : rien n'a été modifié chez l'utilisateur."""


# ============================================================
# SUIVI DE PROGRESSION (en base)
# ============================================================
class _Reporter:
    def __init__(self, job_id: int):
        self.job_id = job_id

    def _job(self):
        db.session.expire_all()
        return SiteEditJob.query.get(self.job_id)

    def step(self, key: str, state: str, detail: str = None):
        try:
            job = self._job()
            steps = json.loads(job.steps_json or '[]')
            for s in steps:
                if s['key'] == key:
                    s['state'] = state
                    if detail is not None:
                        s['detail'] = detail
            job.steps_json = json.dumps(steps, ensure_ascii=False)
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.warning(f'site_editor: suivi non enregistré ({key}): {e}')

    def finish(self, status: str, summary: str = None, error: str = None, **fields):
        try:
            job = self._job()
            job.status = status
            if summary is not None:
                job.summary = summary
            if error is not None:
                job.error = error[:1500]
            for k, v in fields.items():
                setattr(job, k, v)
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.error(f'site_editor: fin de tâche non enregistrée: {e}')


def fresh_steps() -> list:
    return [{'key': k, 'label': label, 'state': 'todo', 'detail': ''} for k, label in STEP_DEFS]


def start_edit(app, site_id: int, user_id: int, instructions: str, github_token: str,
               model_id: str = None) -> SiteEditJob:
    """Crée la tâche puis lance le travail en arrière-plan."""
    site = HostedSite.query.get(site_id)
    job = SiteEditJob(
        site_id=site_id, user_id=user_id, instructions=instructions.strip()[:4000],
        status='running', steps_json=json.dumps(fresh_steps()), base_version=site.current_version,
        model_id=model_id, attempts=0, seen=False,
    )
    db.session.add(job)
    db.session.commit()
    threading.Thread(
        target=_run_edit, args=(app, job.id, github_token, model_id), daemon=True,
    ).start()
    return job


# ============================================================
# LECTURE DU PROJET
# ============================================================
def _load_project(site: HostedSite, user_id: int, github_token: str):
    """(fichiers, source) — source = 'github' ou 'saved'."""
    try:
        adapter = _build_adapter(site.provider, user_id, github_token)
        files = adapter.read_repo_files(site.repo_full_name)
        if files:
            return files, 'github'
    except ProviderError as e:
        logger.warning(f'site_editor: lecture GitHub impossible, version enregistrée utilisée: {e}')
    except Exception as e:
        logger.warning(f'site_editor: lecture GitHub en erreur: {e}')

    ver = SiteVersion.query.filter_by(site_id=site.id, version=site.current_version).first()
    if ver:
        return ver.files(), 'saved'
    raise EditFailed("Impossible de lire votre projet (GitHub injoignable et aucune version enregistrée).")


def _is_binary(f: dict) -> bool:
    return f.get('encoding') == 'base64'


def _describe_structure(text_files: list, binaries: list) -> str:
    def n(*ext):
        return sum(1 for f in text_files if f['path'].lower().endswith(ext))
    parts = []
    if n('.html', '.htm'): parts.append(f"{n('.html', '.htm')} page(s)")
    if n('.css'): parts.append(f"{n('.css')} style(s)")
    if n('.js', '.mjs'): parts.append(f"{n('.js', '.mjs')} script(s)")
    other = len(text_files) - n('.html', '.htm', '.css', '.js', '.mjs')
    if other: parts.append(f"{other} other file(s)")
    if binaries: parts.append(f"{len(binaries)} image/font file(s)")
    return ', '.join(parts) or 'no files'


# ============================================================
# APPELS IA
# ============================================================
def friendly_ai_error(errs) -> str:
    """Message lisible à la place du JSON brut du fournisseur."""
    raw = ' | '.join(str(e) for e in (errs or []))
    low = raw.lower()
    if '413' in low or 'too large' in low or 'tokens per minute' in low:
        return ("Le projet est trop volumineux pour la limite par requête des modèles gratuits (Groq : quelques milliers de jetons "
                "par minute). Réessayez dans une minute, ou choisissez un autre modèle dans le sélecteur (Gemini accepte de gros projets).")
    if '429' in low or 'rate limit' in low or 'quota' in low:
        return "Les modèles gratuits sont momentanément saturés (quota atteint). Réessayez dans une minute ou changez de modèle."
    if '401' in low or '403' in low:
        return "Une clé API est refusée par le fournisseur : vérifiez-la dans les variables d'environnement."
    return "L'IA n'a pas pu répondre : " + (errs[0][:300] if errs else 'erreur inconnue')


def _ask_ai(messages: list, model_id: str, require, progress_cb=None, max_tokens: int = AI_MAX_TOKENS) -> str:
    from handlers import get_forge_engine
    engine = get_forge_engine()
    if not engine:
        raise EditFailed("Le moteur IA n'est pas disponible.")
    errs = []
    text = engine._call_via_model_catalog(
        messages, model_id=model_id, max_tokens=max_tokens, timeout=AI_CALL_TIMEOUT,
        error_out=errs, require=require, progress_cb=progress_cb,
    )
    if not text:
        raise EditFailed(friendly_ai_error(errs))
    return text


def _ask_ai_safe(messages: list, model_id: str, require) -> str:
    """Comme _ask_ai mais retourne '' au lieu de lever (utilisé par la boucle de correction)."""
    try:
        return _ask_ai(messages, model_id, require=require)
    except EditFailed as e:
        logger.warning(f'site_editor: correction impossible: {e}')
        return ''


def _select_relevant(text_files: list, instructions: str, model_id: str) -> list:
    """Gros projet : l'IA choisit d'abord les fichiers à lire en entier."""
    manifest = [{'path': f['path'], 'size': len(f['content']),
                 'head': re.sub(r'\s+', ' ', f['content'][:200])} for f in text_files]
    messages = [
        {'role': 'system', 'content': SITE_SELECT_SYSTEM_PROMPT},
        {'role': 'user', 'content': build_select_user_message(instructions, manifest)},
    ]
    paths = {f['path'] for f in text_files}
    try:
        data = _parse_json(_ask_ai(messages, model_id, require=('"relevant"',), max_tokens=4000))
        chosen = [p for p in (data.get('relevant') or []) if p in paths][:MAX_SELECTED_FILES]
        if chosen:
            return chosen
    except (EditProblem, EditFailed) as e:
        logger.warning(f'site_editor: sélection de fichiers ignorée: {e}')
    # Repli : les petits fichiers HTML/CSS/JS d'abord, dans la limite du budget.
    ranked = sorted((f for f in text_files if f['path'].lower().endswith(('.html', '.htm', '.css', '.js'))),
                    key=lambda f: len(f['content']))
    chosen, used = [], 0
    for f in ranked:
        if used + len(f['content']) > CONTEXT_BUDGET_CHARS:
            continue
        chosen.append(f['path']); used += len(f['content'])
    return chosen[:MAX_SELECTED_FILES * 2]


# ============================================================
# CONTRÔLES ET FUSION  (déplacés dans forge_edit_core.py)
# ============================================================
def _merge(text_files: list, binaries: list, ai: dict, instructions: str, require_index: bool = True,
           convert: bool = False) -> dict:
    """Applique la réponse de l'IA. Lève EditProblem si quelque chose ne va pas.
    require_index=False : projet avec backend (pas de index.html à la racine).
    convert=True        : transformation d'un site statique en site dynamique -> le résultat doit être démarrable."""
    merged = merge_changes(text_files, binaries, ai, instructions, require_index=require_index)
    if convert:
        import project_inspector
        cur = merged['current']
        if 'index.html' in cur:
            raise EditProblem("index.html doit être SUPPRIMÉ de la racine (déplace la page dans templates/index.html) : "
                              "un projet dynamique démarre avec app.py")
        probe = [{'path': p, 'content': c} for p, c in cur.items()] + [dict(b) for b in binaries]
        plan = project_inspector.inspect_project(probe)
        if not plan.get('ok'):
            raise EditProblem("le projet dynamique ne peut pas démarrer : " + str(plan.get('reason') or
                              "app.py (objet « app ») et requirements.txt sont obligatoires"))
    return merged


def _wants_upgrade(instructions: str) -> bool:
    try:
        from request_planner import wants_backend_upgrade
        return bool(wants_backend_upgrade(instructions))
    except Exception:
        return False


def _dyn_note(files: list) -> str:
    """Note de version « dynamic:{...} » : variables d'environnement à renseigner (lue par la carte du chat)."""
    try:
        import project_inspector
        from chat_site_builder import _dynamic_note
        plan = project_inspector.inspect_project(files)
        if plan.get('ok'):
            return _dynamic_note(project_inspector.env_summary(plan))
    except Exception as e:
        logger.warning(f'site_editor: note du projet dynamique indisponible: {e}')
    return ''


# ============================================================
# TÂCHE PRINCIPALE
# ============================================================
def _publish_and_finish(app, rep, job_id, site_id, version_number, base_version, user_id,
                        github_token, summary, info):
    """Publie la nouvelle version (GitHub + hébergement) et conclut la tâche.
    Utilisé aussi à la REPRISE : si le serveur a redémarré pendant la publication, il ne reste
    qu'à terminer celle-ci (la version est déjà enregistrée, l'IA n'est pas relancée)."""
    rep.step('publish', 'now', 'Updating GitHub and your hosting')
    db.session.expire_all()
    site = HostedSite.query.get(site_id)
    if not (site.status == 'live' and site.current_version == version_number):
        _run_deploy(app, site_id, version_number, user_id, github_token)
        db.session.expire_all()
        site = HostedSite.query.get(site_id)

    if site.status == 'live' and site.current_version == version_number:
        credits_used = info.get('credits_used')
        if credits_used is None:                      # débité UNE seule fois, même après une reprise
            try:
                from forge_credits import charge_credits
                credits_used = charge_credits(user_id, info.get('cost', 1), action='site_edit').get('charged', 0)
            except Exception as e:
                logger.warning(f'site_editor: crédits non débités: {e}')
                credits_used = 0
            info['credits_used'] = credits_used
            SiteEditJob.query.filter_by(id=job_id).update({'changed_json': json.dumps(info)})
            db.session.commit()
        rep.step('publish', 'done', f"Version {version_number} is live"
                 + (f" · {credits_used} credit(s) used" if credits_used else ''))
        try:
            import forge_verifier
            rep.step('live', 'now', 'Opening the public address')
            lv = forge_verifier.check_live(site.public_url, tries=3, wait_s=8)
            rep.step('live', 'done' if lv['ok'] else 'failed',
                     'The live site answers correctly' if lv['ok'] else '; '.join(lv['problems'])[:200])
        except Exception as le:
            rep.step('live', 'skipped', 'Live test unavailable')
            logger.warning(f'site_editor: test du site en ligne impossible: {le}')
        rep.finish('done', summary=summary or 'Your site has been updated.', changed_json=json.dumps(info))
        return

    # Échec de publication : on remet la version précédente.
    reason = (site.error_message or 'Deployment failed')[:300]
    rep.step('publish', 'failed', reason)
    restored = False
    if base_version:
        _run_deploy(app, site_id, base_version, user_id, github_token)
        db.session.expire_all()
        back = HostedSite.query.get(site_id)
        restored = bool(back and back.status == 'live' and back.current_version == base_version)
    raise EditFailed("La mise à jour n'a pas pu être publiée (" + reason + "). " +
                     ("Votre version précédente a été restaurée." if restored else
                      "La restauration de la version précédente a aussi échoué : relancez un déploiement."))


def _run_edit(app, job_id: int, github_token: str, model_id: str = None, resume: bool = False):
    with app.app_context():
        rep = _Reporter(job_id)
        heartbeat = forge_jobs.start_heartbeat(app, 'edit', job_id)   # prouve que le travail est vivant
        try:
            job = SiteEditJob.query.get(job_id)
            site = HostedSite.query.get(job.site_id)
            user_id, instructions = job.user_id, job.instructions
            try:
                import ai_cost
                ai_cost.begin(user_id, 'site_edit', ref=job_id)
            except Exception:
                pass
            site_id, base_version = site.id, (job.base_version or site.current_version)
            model_id = model_id or job.model_id
            github_token = github_token or resolve_github_token(user_id)     # reprise : pas de session
            if not site.provider_service_id or not site.repo_full_name:
                raise EditFailed("Ce site n'est pas (encore) hébergé : rien à mettre à jour.")

            if resume and job.new_version and job.changed_json:
                # La nouvelle version est déjà enregistrée : on termine seulement la publication.
                info = json.loads(job.changed_json)
                logger.info(f'site_editor: reprise de la publication (tâche {job_id}, v{job.new_version})')
                _publish_and_finish(app, rep, job_id, site_id, job.new_version, base_version, user_id,
                                    github_token, job.summary, info)
                return
            if resume:
                # Interruption pendant le travail de l'IA : on repart proprement (rien n'a été modifié chez l'utilisateur).
                job.steps_json = json.dumps(fresh_steps())
                job.error = None
                db.session.commit()

            # ---- 1. lecture ----
            rep.step('read', 'now')
            files, source = _load_project(site, user_id, github_token)
            text_files = [f for f in files if not _is_binary(f)]
            binaries = [f for f in files if _is_binary(f)]
            rep.step('read', 'done',
                     f"{len(files)} files found" if source == 'github'
                     else f"{len(files)} files (GitHub unreachable: last saved version used)")

            # Site statique -> site DYNAMIQUE (backend) : demandé par l'utilisateur (« ajoute un backend, l'inscription... »).
            # Projet qui a déjà un backend (pas de index.html) : on le modifie comme tel. Même service, même adresse.
            has_index = any(f['path'] == 'index.html' for f in text_files)
            convert = has_index and _wants_upgrade(instructions)
            dynamic = convert or not has_index
            url_changes = False
            if convert:
                from hosting_service import connected_providers
                if 'render' not in connected_providers(user_id):
                    raise EditFailed("Un site avec backend ne peut être hébergé que sur Render : connectez Render dans Plugins "
                                     "puis relancez la demande. Votre site n'a pas été modifié.")
                url_changes = (site.provider != 'render')

            # ---- 2. analyse ----
            rep.step('analyze', 'now')
            total = sum(len(f['content']) for f in text_files)
            if total <= CONTEXT_BUDGET_CHARS:
                provided_paths = [f['path'] for f in text_files]
                detail = _describe_structure(text_files, binaries)
            else:
                provided_paths = _select_relevant(text_files, instructions, model_id)
                detail = f"{_describe_structure(text_files, binaries)} · large project: reading {len(provided_paths)} relevant files"
            rep.step('analyze', 'done', detail)

            provided = [f for f in text_files if f['path'] in set(provided_paths)]
            not_provided = [(f['path'], len(f['content'])) for f in text_files if f['path'] not in set(provided_paths)]
            if convert:
                system_prompt = upgrade_system_prompt()
            elif dynamic:
                from repo_editor import REPO_EDIT_SYSTEM_PROMPT
                system_prompt = REPO_EDIT_SYSTEM_PROMPT + "\n\n" + DYNAMIC_PROJECT_EDIT_NOTE
            else:
                system_prompt = SITE_EDIT_SYSTEM_PROMPT
            messages = [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': build_edit_user_message(
                    instructions, provided, not_provided, [f['path'] for f in binaries])},
            ]

            # ---- 3 + 4. écriture puis contrôles (2 tentatives) ----
            merged, problem = None, None
            for attempt in range(1, MAX_AI_ATTEMPTS + 1):
                rep.step('write', 'now', 'Second try, fixing a problem' if attempt > 1 else 'The AI is working on your request')
                rep.step('check', 'todo', '')
                call_msgs = list(messages)
                if problem:
                    call_msgs.append({'role': 'user', 'content':
                        f"Ta réponse précédente a été REFUSÉE par les contrôles automatiques : {problem}. "
                        f"Recommence en respectant strictement les règles et le format à balises <<<FILE: chemin>>> ... <<<END FILE>>> (fichiers complets, sans JSON)."})
                def _progress(chars, n, _rep=rep):
                    # Appelé à chaque suite : montre l'avancement et prouve que la tâche est vivante.
                    kb = max(1, chars // 1024)
                    _rep.step('write', 'now', f"The AI is writing your project… ({kb} KB so far)")

                ai = None
                try:
                    text = _ask_ai(call_msgs, model_id, require=('<<<FILE:', '<<<SUMMARY>>>', '"files"'),
                                   progress_cb=_progress)
                except EditFailed as ask_err:
                    if not chunked_edit.is_size_error(str(ask_err)):
                        raise
                    # Projet trop gros pour UNE requête (limite du modèle gratuit) : plusieurs petites requêtes en arrière-plan
                    rep.step('write', 'now', 'Large project for this AI model: working in several small steps')

                    def _ask_small(m, req, _mid=model_id):
                        try:
                            return _ask_ai(m, _mid, require=req)
                        except EditFailed as e2:
                            logger.warning(f'site_editor: étape refusée: {e2}')
                            return ''
                    try:
                        ai = chunked_edit.run_chunked(text_files, instructions, _ask_small, _parse_response,
                                                      lambda t: rep.step('write', 'now', t), is_site=not dynamic)
                        text = 'chunked'
                    except Exception as ce_err:
                        logger.warning(f'site_editor: découpage en étapes impossible: {ce_err}')
                        raise ask_err
                try:
                    ai = ai if ai is not None else _parse_response(text)
                    rep.step('write', 'done', 'Answer received')
                    rep.step('check', 'now')
                    merged = _merge(text_files, binaries, ai, instructions, require_index=not dynamic, convert=convert)
                    break
                except EditProblem as e:
                    problem = str(e)
                    logger.warning(f'site_editor: tentative {attempt} refusée: {problem}')
            if merged is None:
                rep.step('check', 'failed', problem or '')
                raise EditFailed("L'IA n'a pas produit une mise à jour fiable (" + (problem or 'raison inconnue') +
                                 "). Votre site n'a pas été modifié.")

            # ---- 4b. test de bout en bout + yeux de l'IA + correction (avant toute publication) ----
            try:
                import forge_verifier
                if forge_verifier.enabled() and (merged['changed'] or merged['created'] or merged['deleted']):
                    originals_map = {f['path']: f['content'] for f in text_files}
                    candidate = [{'path': p, 'content': c} for p, c in merged['current'].items()] + [dict(b) for b in binaries]
                    vres = forge_verifier.verify_and_repair(
                        candidate, instructions,
                        ask_ai=lambda m, req: _ask_ai_safe(m, model_id, req),
                        report=rep.step, model_id=model_id, kind=('code' if dynamic else 'web'),
                        baseline_files=[dict(f) for f in files])
                    if not vres['passed']:
                        raise EditFailed("The updated site did not pass the automated tests, even after the AI tried to "
                                         "fix it (" + (vres.get('message') or 'unknown problem') +
                                         "). Your site was not modified.")
                    new_current = {f['path']: f['content'] for f in vres['files'] if not _is_binary(f)}
                    if new_current != merged['current']:
                        d = diff_files(originals_map, new_current)
                        merged.update(current=new_current, changed=d['changed'], created=d['created'], deleted=d['deleted'])
                else:
                    for k in ('open', 'look', 'fix'):
                        rep.step(k, 'skipped', 'Automatic tests are turned off' if not forge_verifier.enabled() else 'Nothing to test')
            except EditFailed:
                raise
            except Exception as ve:                          # un bug du vérificateur ne bloque jamais une mise à jour
                logger.error(f'site_editor: vérification ignorée (tâche {job_id}): {ve}', exc_info=True)

            touched = merged['changed'] + merged['created'] + merged['deleted']
            if not touched:
                rep.step('check', 'done', 'No change was needed')
                rep.step('publish', 'skipped', 'Nothing to publish')
                rep.finish('done', summary=merged['summary'] or 'No change was needed on your site.',
                           changed_json=json.dumps({'changed': [], 'created': [], 'deleted': [],
                                                    'kept': len(files)}))
                return

            kept = len(files) - len(merged['changed']) - len(merged['deleted'])
            rep.step('check', 'done',
                     f"{len(merged['changed'])} modified, {len(merged['created'])} new, "
                     f"{len(merged['deleted'])} removed · {kept} untouched")

            # ---- 5. publication ----
            final_files = clean_files(
                [{'path': p, 'content': c} for p, c in merged['current'].items()]
                + [dict(b) for b in binaries],
                require_index=not dynamic,
            )
            rep.step('publish', 'now', 'Saving the new version')
            site = HostedSite.query.get(site_id)
            version_note = (_dyn_note(final_files) if dynamic else '') or ('AI update: ' + (merged['summary'] or instructions))[:250]
            version = save_version(site, final_files, note=version_note)
            if url_changes:
                merged['summary'] = ((merged['summary'] or '') + "\n\nNote : un backend ne tourne que sur Render, l'adresse du site a donc changé "
                                     "(the address changed because the backend runs on Render).").strip()
            written = merged['changed'] + merged['created']
            try:
                from forge_credits import estimate_credits
                cost = estimate_credits(len(written), sum(len(merged['current'][p]) for p in written))
            except Exception:
                cost = 1
            info = {'changed': merged['changed'], 'created': merged['created'],
                    'deleted': merged['deleted'], 'kept': kept, 'cost': cost}
            # Enregistré AVANT de publier : si le serveur redémarre, la reprise n'a plus qu'à publier.
            SiteEditJob.query.filter_by(id=job_id).update(
                {'new_version': version.version, 'summary': merged['summary'] or None,
                 'changed_json': json.dumps(info)})
            db.session.commit()

            _publish_and_finish(app, rep, job_id, site_id, version.version, base_version, user_id,
                                github_token, merged['summary'], info)
            return

        except EditFailed as e:
            logger.warning(f'site_editor: tâche {job_id} échouée: {e}')
            rep.finish('failed', error=str(e))
        except Exception as e:
            logger.error(f'site_editor: erreur inattendue tâche {job_id}: {e}', exc_info=True)
            try:
                db.session.rollback()
            except Exception:
                pass
            rep.finish('failed', error=f"Erreur inattendue : {e}")
        finally:
            try:
                import ai_cost
                ai_cost.end()
            except Exception:
                pass
            heartbeat.set()


# ============================================================
# SUPPRESSION DÉFINITIVE
# ============================================================
def delete_site(site: HostedSite, user_id: int, github_token: str) -> dict:
    """
    Supprime chez Render puis chez nous (le dépôt Git est conservé). Si une étape distante échoue, on s'arrête :
    le site reste visible dans « My sites » et on peut relancer la suppression.
    """
    remote = {'service': 'none', 'repo': 'none', 'errors': []}
    has_remote = bool(site.provider_service_id or site.repo_full_name)

    if has_remote:
        try:
            adapter = _build_adapter(site.provider or 'render', user_id, github_token)
            remote = adapter.delete_project(site)
        except ProviderError as e:
            remote['errors'].append(str(e))
        except Exception as e:
            remote['errors'].append(f'Erreur inattendue : {e}')

    if remote['errors']:
        try:
            if remote.get('service') in ('deleted', 'already_gone'):
                site.provider_service_id = None       # déjà supprimé chez Render : on ne le re-tentera pas
            site.status = 'failed'
            site.health_ok = False
            site.error_message = ('Suppression incomplète : ' + ' '.join(remote['errors']))[:1000]
            db.session.commit()
        except Exception:
            db.session.rollback()
        return {'success': False, 'remote': remote, 'error': ' '.join(remote['errors'])}

    name = site.name
    db.session.delete(site)
    db.session.commit()
    logger.info(f'🗑️ site {name} supprimé (Render: {remote["service"]}, dépôt conservé)')
    return {'success': True, 'name': name, 'remote': remote}

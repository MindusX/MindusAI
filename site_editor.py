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
  5. Nouvelle version enregistrée -> dépôt GitHub écrasé -> redéploiement Render.
     Si le redéploiement échoue, la version précédente est restaurée.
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
from site_editor_prompts import (
    SITE_EDIT_SYSTEM_PROMPT, SITE_SELECT_SYSTEM_PROMPT,
    build_edit_user_message, build_select_user_message,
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
    ('publish', 'Replacing your site with the new version'),
]


class EditProblem(Exception):
    """La proposition de l'IA est refusée (message = motif, réutilisé pour la 2e tentative)."""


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
        raise EditFailed("L'IA n'a pas pu répondre : " + (errs[0][:400] if errs else 'erreur inconnue'))
    return text


def _parse_json(text: str) -> dict:
    t = (text or '').strip()
    i, j = t.find('{'), t.rfind('}')
    if i < 0 or j <= i:
        raise EditProblem("la réponse ne contient pas de JSON")
    try:
        data = json.loads(t[i:j + 1])
    except json.JSONDecodeError as e:
        raise EditProblem(f"JSON invalide ({e.msg}) : la réponse a peut-être été coupée, "
                          f"renvoie moins de fichiers ou des fichiers plus courts")
    if not isinstance(data, dict):
        raise EditProblem("la réponse n'est pas un objet JSON")
    return data


_FILE_BLOCK_RE = re.compile(r'<<<FILE:[ \t]*(.+?)[ \t]*>>>[ \t]*\r?\n(.*?)\r?\n?<<<END FILE>>>', re.S)
_DELETE_RE = re.compile(r'<<<DELETE:[ \t]*(.+?)[ \t]*>>>')
_SUMMARY_RE = re.compile(r'<<<SUMMARY>>>\s*(.*?)\s*(?:<<<END SUMMARY>>>|<<<FILE:|<<<DELETE:|$)', re.S)


def _parse_response(text: str) -> dict:
    """Réponse de l'IA -> {'summary', 'files': [{path, content}], 'deleted': [...]}.
    Format normal : balises <<<FILE: chemin>>> ... <<<END FILE>>> (aucun échappement possible à rater).
    Par tolérance, un ancien JSON {"summary","files","deleted"} reste accepté."""
    t = (text or '').strip()
    if '<<<FILE:' not in t and '<<<SUMMARY>>>' not in t:
        return _parse_json(t)

    starts = re.findall(r'<<<FILE:[ \t]*(.+?)[ \t]*>>>', t)
    blocks = _FILE_BLOCK_RE.findall(t)
    if len(blocks) < len(starts):
        done = {p.strip() for p, _ in blocks}
        cut = [p for p in starts if p.strip() not in done]
        raise EditProblem(f"la réponse a été coupée avant la fin de {cut[0] if cut else 'un fichier'} "
                          f"(balise <<<END FILE>>> manquante) ; renvoie les fichiers complets")
    summary = ''
    m = _SUMMARY_RE.search(t)
    if m:
        summary = m.group(1).strip()
    return {
        'summary': summary,
        'files': [{'path': p.strip(), 'content': c} for p, c in blocks],
        'deleted': [d.strip() for d in _DELETE_RE.findall(t)],
    }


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
# CONTRÔLES ET FUSION
# ============================================================
_PLACEHOLDER_RE = re.compile(
    r'(?i)^\s*(//|/\*|\*|#|<!--)\s*.*(rest of|the rest|reste d|unchanged|inchang|existing (code|styles?|content)|'
    r'(code|styles?|contenu) existant|same as (before|above)|identique|\.\.\.\s*(truncated|tronqu))'
)
_REMOVAL_RE = re.compile(r'(?i)(supprim|retir|enl[eè]v|delete|remove|simplif|r[ée]duis|raccourci|shorten|vide)')
_REF_RE = re.compile(r'''(?:href|src)\s*=\s*["']([^"'#?]+?)(?:[?#][^"']*)?["']''', re.I)
_REF_EXT = ('.html', '.htm', '.css', '.js', '.mjs', '.json', '.svg', '.png', '.jpg', '.jpeg', '.gif',
            '.webp', '.ico', '.woff', '.woff2', '.pdf')


def _norm_path(p) -> str:
    path = str(p or '').strip().replace('\\', '/').lstrip('/')
    if not path or '..' in path.split('/') or path.startswith('.git'):
        raise EditProblem(f"chemin interdit ou vide : « {p} »")
    return path


def _missing_refs(path: str, content: str, all_paths: set) -> set:
    """Fichiers locaux référencés par une page HTML mais absents du projet."""
    if not path.lower().endswith(('.html', '.htm')):
        return set()
    missing = set()
    base = posixpath.dirname(path)
    for ref in _REF_RE.findall(content):
        ref = ref.strip()
        if re.match(r'(?i)^(https?:|//|mailto:|tel:|data:|javascript:)', ref):
            continue
        if not ref.lower().endswith(_REF_EXT):
            continue
        target = posixpath.normpath(ref.lstrip('/') if ref.startswith('/') else posixpath.join(base, ref))
        if target not in all_paths:
            missing.add(target)
    return missing


def _check_file(path: str, old, new: str, allow_shrink: bool):
    if not isinstance(new, str) or not new.strip():
        raise EditProblem(f"{path} est vide")
    low = path.lower()
    if old is not None:
        old_lines = set(old.splitlines())
        for line in new.splitlines():
            if line not in old_lines and _PLACEHOLDER_RE.search(line):
                raise EditProblem(f"{path} contient un raccourci du type « reste inchangé » ; "
                                  f"renvoie le fichier COMPLET")
        if not allow_shrink and len(old) >= 1500 and len(new) < 0.35 * len(old):
            raise EditProblem(f"{path} est beaucoup plus court que l'original ({len(new)} contre {len(old)} "
                              f"caractères) : il semble tronqué ; renvoie le fichier COMPLET")
    if low.endswith(('.html', '.htm')) and ((old is not None and '</html>' in old.lower()) or path == 'index.html'):
        if '</html>' not in new.lower():
            raise EditProblem(f"{path} est incomplet (balise </html> manquante)")
    if low.endswith('.css') and new.count('{') != new.count('}'):
        raise EditProblem(f"{path} a des accolades non équilibrées")
    if low.endswith('.json'):
        try:
            json.loads(new)
        except ValueError:
            raise EditProblem(f"{path} n'est pas un JSON valide")


def _merge(text_files: list, binaries: list, ai: dict, instructions: str) -> dict:
    """Applique la réponse de l'IA. Lève EditProblem si quelque chose ne va pas."""
    originals = {f['path']: f['content'] for f in text_files}
    binary_paths = {f['path'] for f in binaries}
    allow_shrink = bool(_REMOVAL_RE.search(instructions or ''))

    ai_files = ai.get('files') or []
    if not isinstance(ai_files, list):
        raise EditProblem('« files » doit être une liste')
    deleted_in = ai.get('deleted') or []
    if not isinstance(deleted_in, list):
        raise EditProblem('« deleted » doit être une liste')

    current = dict(originals)
    changed, created, deleted = [], [], []
    seen = set()
    for item in ai_files:
        if not isinstance(item, dict):
            raise EditProblem('élément de « files » invalide')
        path = _norm_path(item.get('path'))
        if path in seen:
            raise EditProblem(f'fichier renvoyé deux fois : {path}')
        seen.add(path)
        if path in binary_paths:
            raise EditProblem(f'{path} est un fichier binaire : ne le renvoie pas')
        new = item.get('content')
        old = originals.get(path)
        if isinstance(new, str):
            if old is not None and new.rstrip('\r\n') == old.rstrip('\r\n'):
                continue                               # identique : rien à faire
            if new and not new.endswith('\n') and (old is None or old.endswith('\n')):
                new += '\n'                            # fin de fichier propre
        _check_file(path, old, new, allow_shrink)
        current[path] = new
        (created if old is None else changed).append(path)

    for d in deleted_in:
        path = _norm_path(d)
        if path == 'index.html':
            raise EditProblem('index.html ne peut pas être supprimé')
        if path in current:
            del current[path]
            deleted.append(path)

    if 'index.html' not in current:
        raise EditProblem('index.html doit rester à la racine du projet')

    # Aucun NOUVEAU lien cassé (les liens déjà cassés avant la mise à jour ne sont pas notre affaire).
    all_new = set(current) | binary_paths
    all_old = set(originals) | binary_paths
    for path in changed + created:
        before = _missing_refs(path, originals.get(path, ''), all_old) if path in originals else set()
        broken = _missing_refs(path, current[path], all_new) - before
        if broken:
            raise EditProblem(f"{path} référence des fichiers qui n'existent pas : {', '.join(sorted(broken))}. "
                              f"Crée-les ou corrige les liens")

    return {'current': current, 'changed': changed, 'created': created, 'deleted': deleted,
            'summary': str(ai.get('summary') or '').strip()}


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
                credits_used = charge_credits(user_id, info.get('cost', 1)).get('charged', 0)
            except Exception as e:
                logger.warning(f'site_editor: crédits non débités: {e}')
                credits_used = 0
            info['credits_used'] = credits_used
            SiteEditJob.query.filter_by(id=job_id).update({'changed_json': json.dumps(info)})
            db.session.commit()
        rep.step('publish', 'done', f"Version {version_number} is live"
                 + (f" · {credits_used} credit(s) used" if credits_used else ''))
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
            messages = [
                {'role': 'system', 'content': SITE_EDIT_SYSTEM_PROMPT},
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

                text = _ask_ai(call_msgs, model_id, require=('<<<FILE:', '<<<SUMMARY>>>', '"files"'),
                               progress_cb=_progress)
                try:
                    ai = _parse_response(text)
                    rep.step('write', 'done', 'Answer received')
                    rep.step('check', 'now')
                    merged = _merge(text_files, binaries, ai, instructions)
                    break
                except EditProblem as e:
                    problem = str(e)
                    logger.warning(f'site_editor: tentative {attempt} refusée: {problem}')
            if merged is None:
                rep.step('check', 'failed', problem or '')
                raise EditFailed("L'IA n'a pas produit une mise à jour fiable (" + (problem or 'raison inconnue') +
                                 "). Votre site n'a pas été modifié.")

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
                + [dict(b) for b in binaries]
            )
            rep.step('publish', 'now', 'Saving the new version')
            site = HostedSite.query.get(site_id)
            version = save_version(site, final_files,
                                   note=('AI update: ' + (merged['summary'] or instructions))[:250])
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
            heartbeat.set()


# ============================================================
# SUPPRESSION DÉFINITIVE
# ============================================================
def delete_site(site: HostedSite, user_id: int, github_token: str) -> dict:
    """
    Supprime chez Render, sur GitHub, puis chez nous. Si une étape distante échoue, on s'arrête :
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
    logger.info(f'🗑️ site {name} supprimé (Render: {remote["service"]}, GitHub: {remote["repo"]})')
    return {'success': True, 'name': name, 'remote': remote}

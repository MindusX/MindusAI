"""
chat_site_builder.py
====================
Génération de sites web DEPUIS LE CHAT de Mindus Forge.

Quand l'utilisateur écrit dans le chat « crée-moi un site vitrine pour mon restaurant » (avec ou sans
« et héberge-le »), le chat ne colle pas du code dans la conversation : il lance LA MÊME tâche que la page
« Deploy a website » (ForgeTask + forge_engine.execute_forge_async) :

    IA écrit le projet -> contrôle du code -> ouverture dans un navigateur -> l'IA regarde -> corrections
    -> enregistrement dans le dépôt Git -> (si demandé) mise en ligne -> test du site en ligne

et affiche ces étapes EN DIRECT dans la conversation, puis le lien du site.

Les messages qui ne demandent pas la création d'un site passent dans le chat normal, sans changement.

MISE EN LIGNE PAR LE BOUTON (sans passer par le modèle) :
    La carte affiche un bouton vert « Héberger » quand le site est prêt. Le clic appelle
    POST /api/chat/site-job/<id>/host -> start_hosting() : le SYSTÈME relit les fichiers déjà générés (état durable),
    réserve un nom (celui donné par l'IA, ou demandé par l'utilisateur), déploie, teste l'adresse publique.
    Aucun appel à l'IA : « et héberge-le » écrit dans le chat n'est plus nécessaire.

Événements produits (flux NDJSON du chat) :
    {'type': 'site', 'site': {...état de la carte...}, 'final': bool}
    {'type': 'text', 'text': '...'}              (phrase de lancement, puis résumé final avec le lien)

État de la carte (identique en direct et en reprise) :
    {task_id, status: running|live|done|failed, stage: writing|deploying|None, hosting: bool,
     steps: [{key,label,state(todo|now|done|failed|skipped),detail}], url, name, repo_url, error,
     can_host: bool (le bouton « Héberger » est proposé), host_failed: bool (la mise en ligne a échoué, le code est sauf)}
"""

import logging
import re
import threading
import time
from datetime import datetime
from typing import Any, Dict, Generator, List, Optional, Tuple

logger = logging.getLogger(__name__)

POLL_EVERY_S = 2.0
MAX_WAIT_S = 45 * 60            # au-delà, le chat arrête de suivre (la tâche continue côté serveur)
NO_HOSTING_GRACE_S = 25         # même délai de grâce que la page « Deploy a website »
LIVE_TEST_GRACE_S = 120         # le test final de l'adresse publique peut durer quelques secondes
GIT_PLATFORMS = ('github', 'gitlab', 'bitbucket')
HEARTBEAT_FRESH_S = 90          # un travail qui « bat » depuis moins de 90 s est encore vivant
HOST_BUSY_STALE_S = 20 * 60     # un déploiement « en cours » depuis plus de 20 min est considéré perdu : on peut relancer


# ============================================================
# 1. DÉTECTION D'INTENTION (prudente : en cas de doute -> chat normal)
# ============================================================
_SITE_NOUN = (
    r"(?:site\s+(?:web|internet|vitrine|statique|e-?commerce)|site\b|web\s*site|websites?|landing\s*pages?|page\s+web|"
    r"page\s+d'accueil|page\s+vitrine|portfolio|boutique\s+en\s+ligne|online\s+(?:store|shop)|e-?shop|"
    r"sitio\s+web|p[áa]gina\s+web|tienda\s+en\s+l[íi]nea|blog)"
)
_CREATE_VERB = (
    r"(?:cr[ée]+(?:r|e|ez|ons)?|g[ée]n[èe]re(?:r|z)?|fais|fait|faire|fabrique(?:r)?|construi(?:s|re|t)?|"
    r"d[ée]veloppe(?:r|z)?|r[ée]alise(?:r|z)?|monte(?:r)?|mets?\s+en\s+place|"
    r"build|create|generate|make|develop|design|set\s*up|"
    r"crea|crear|crees|genera|generar|haz|hazme|construye|construir|desarrolla)"
)
# Question d'explication : « comment créer un site ? » reste une conversation normale.
_QUESTION = re.compile(
    r"(?i)^\s*(?:comment|pourquoi|c['’]est quoi|qu['’]est[- ]ce|quelle? (?:est|sont)|quel(?:le)?s? sont|combien|"
    r"explique|expliquer|peux-tu m['’]expliquer|how (?:do|can|to|does|much|long)|why|what(?:'s| is| are)|explain|"
    r"c[óo]mo|por qu[ée]|qu[ée] es|cu[áa]nto)\b"
)
# Besoin qui dépasse un site statique (backend, base de données, framework) -> chat normal.
_NOT_STATIC = re.compile(
    r"(?i)\b(flask|django|fastapi|express|node(?:\.?js)?|laravel|symfony|wordpress|php|spring|rails|"
    r"react|vue|angular|next(?:\.?js)?|svelte|nuxt|mongo(?:db)?|postgres(?:ql)?|mysql|sqlite|firebase|"
    r"backend|back-end|api\s+rest|base\s+de\s+donn[ée]es|database|application\s+mobile|mobile\s+app|android|ios)\b"
)


# Le message parle d'un site qui existe déjà (résumé, analyse, correction...) : conversation normale.
_NOT_CREATION = re.compile(
    r"(?i)\b(r[ée]sum\w*|analys\w*|critique\w*|avis|review|summari[sz]\w*|summary|traduis\w*|translate|"
    r"corrig\w*|r[ée]par\w*|fix|debug\w*|modifi\w*|am[ée]liore\w*|improve|edit)\b"
)
_DEMONSTRATIVE = re.compile(r"(?i)\b(?:ce|cet|cette|ces|this|that|these|those|este|esta|ese|esa)\s*$")


def wants_site_creation(prompt: str, attachments: Optional[list] = None) -> bool:
    """True si le message demande clairement de CRÉER un site web (statique) neuf."""
    text = (prompt or '').strip()
    if not text or len(text) > 4000 or attachments:
        return False
    if '```' in text:                       # du code collé : conversation normale
        return False
    if _QUESTION.search(text):
        return False
    if _NOT_STATIC.search(text):
        return False
    if _NOT_CREATION.search(text):            # résumer, analyser, corriger... un site existant
        return False
    # un verbe de création, puis (dans la même phrase, à 70 caractères max) un nom de site
    rx = re.compile(rf"(?is)\b{_CREATE_VERB}\b(?P<mid>[^.!?\n]{{0,70}}?)\b(?P<noun>{_SITE_NOUN})")
    for m in rx.finditer(text):
        if _DEMONSTRATIVE.search(m.group('mid')):   # « ce site », « this website » = un site qui existe déjà
            continue
        return True
    return False


_NAME_ASK = re.compile(
    r"(?is)\b(?:appel+[ée]e?s?|nomm[ée]e?s?|intitul[ée]e?s?|named|called|llamad[oa]s?|titulad[oa]s?)\s+"
    r"(?:[«\"“'‘]\s*)?([A-Za-zÀ-ÿ0-9][A-Za-zÀ-ÿ0-9 _\-]{1,38}?)\s*(?:[»\"”'’]|[.,;:!?\n]|\s+(?:et|and|y|avec|with|con|pour|for|en|on|sur|chez)\b|$)")


def extract_requested_name(prompt: str) -> str:
    """Nom de site demandé explicitement (« appelé Le Gourmet », « named acme »), sinon ''. L'IA choisit sinon."""
    m = _NAME_ASK.search(prompt or '')
    return re.sub(r'\s+', ' ', m.group(1)).strip() if m else ''


# ============================================================
# 2. ÉTAT DE LA CARTE (fonction pure, testable)
# ============================================================
_DEFAULT_STEPS = ['write', 'check', 'open', 'look', 'fix', 'save']
_DEFAULT_LABELS = {
    'write': 'The AI is writing your project', 'check': 'Checking the code, files and links',
    'open': 'Opening it in a browser (computer and phone)', 'look': 'The AI is looking at the result',
    'fix': 'Fixing anything that looks wrong', 'save': 'Saving your code to your Git repository',
    'host': 'Putting it online', 'live': 'Testing the live site',
}


def _default_steps(wants_hosting: bool) -> List[Dict[str, str]]:
    keys = _DEFAULT_STEPS + (['host', 'live'] if wants_hosting else [])
    return [{'key': k, 'label': _DEFAULT_LABELS[k], 'state': 'todo', 'detail': ''} for k in keys]


def _heartbeat_age(progress: Optional[Dict[str, Any]]) -> Optional[float]:
    """Secondes depuis le dernier « battement » du travail (None si inconnu)."""
    try:
        raw = (progress or {}).get('heartbeat_at')
        if not raw:
            return None
        return max(0.0, (datetime.utcnow() - datetime.fromisoformat(str(raw))).total_seconds())
    except Exception:
        return None


def _build_state(task: Dict[str, Any], progress: Optional[Dict[str, Any]], hosting: Optional[Dict[str, Any]],
                 wants_hosting: bool, completed_age_s: Optional[float]) -> Tuple[Dict[str, Any], bool]:
    """
    Retourne (état de la carte, final). Reproduit la logique de la page « Deploy a website ».
      task     : {id, status, error_message, repository_url}
      progress : forge_jobs.progress_dict (phase, steps, ...) ou None
      hosting  : HostedSite.to_dict() ou None
    """
    pr = progress or {}
    steps = [dict(s) for s in (pr.get('steps') or _default_steps(wants_hosting))]
    phase = pr.get('phase') or 'generating'
    status = task.get('status') or 'pending'

    state: Dict[str, Any] = {
        'task_id': task.get('id'), 'status': 'running', 'stage': 'writing', 'hosting': bool(wants_hosting),
        'steps': steps, 'url': '', 'name': '', 'repo_url': task.get('repository_url') or '', 'error': '',
        'can_host': False, 'host_failed': False,
    }

    if status == 'failed':
        for s in steps:
            if s['state'] == 'now':
                s['state'] = 'failed'
        state.update(status='failed', stage=None, error=task.get('error_message') or 'Generation failed.')
        return state, True

    if status != 'completed':
        state['stage'] = 'deploying' if phase in ('saving', 'hosting') else 'writing'
        return state, False

    # ----- génération terminée -----
    if not wants_hosting and not hosting:
        # Code prêt et enregistré : le bouton vert « Héberger » de la carte le met en ligne (sans l'IA).
        state.update(status='done', stage=None, can_host=True)
        return state, True

    if not hosting:
        if completed_age_s is not None and completed_age_s < NO_HOSTING_GRACE_S:
            state['stage'] = 'deploying'
            return state, False
        state.update(status='failed', stage=None, can_host=True, host_failed=True,
                     error='The code was generated and saved, but hosting did not start. Try again, or check your '
                           'Git and hosting connections in Plugins.')
        return state, True

    state['url'] = hosting.get('public_url') or ''
    state['name'] = hosting.get('name') or ''
    hstatus = hosting.get('status')
    if hstatus == 'live':
        still_testing = bool(pr.get('phase')) and pr.get('phase') not in ('done', 'failed')
        hb_age = _heartbeat_age(pr)
        if hb_age is not None:
            alive = hb_age < HEARTBEAT_FRESH_S                       # le test de l'adresse publique est vivant
        else:
            alive = completed_age_s is None or completed_age_s < LIVE_TEST_GRACE_S
        if still_testing and alive:
            state.update(status='live', stage='deploying')
            return state, False
        state.update(status='live', stage=None)
        return state, True
    if hstatus == 'failed':
        # Le code est sauf (dépôt Git) : seule la mise en ligne a échoué -> le bouton propose de réessayer.
        state.update(status='failed', stage=None, can_host=True, host_failed=True,
                     error=hosting.get('error_message') or 'Deployment failed.')
        return state, True
    state['stage'] = 'deploying'
    return state, False


def build_state(task: Dict[str, Any], progress: Optional[Dict[str, Any]], hosting: Optional[Dict[str, Any]],
                wants_hosting: bool, completed_age_s: Optional[float]) -> Tuple[Dict[str, Any], bool]:
    """Comme _build_state, avec state['final'] posé : le navigateur sait quand arrêter de suivre la tâche."""
    state, final = _build_state(task, progress, hosting, wants_hosting, completed_age_s)
    state['final'] = bool(final)
    return state, final


# ============================================================
# 3. TEXTES DU CHAT (le résumé final est enregistré dans la conversation)
# ============================================================
_TXT = {
    'fr': {
        'start': "Je lance la création de votre site : je suis les étapes en direct ci-dessous.",
        'start_host': "Je lance la création de votre site et sa mise en ligne : je suis les étapes en direct ci-dessous.",
        'live': "✅ Votre site est en ligne : {url}",
        'live_stable': "Lien stable : {stable}",
        'done': "✅ Votre site est prêt. Le code est enregistré dans votre dépôt Git : {repo}",
        'done_norepo': "✅ Votre site est prêt. Le code est enregistré dans votre dépôt Git.",
        'host_hint': "Pour le mettre en ligne, cliquez sur le bouton vert « Héberger » de la carte ci-dessus.",
        'host_failed': "❌ La mise en ligne a échoué : {error}",
        'host_retry': "Votre code est en sécurité dans votre dépôt Git. Cliquez sur « Réessayer l'hébergement » dans la carte.",
        'no_host': "Pour héberger votre site, connectez d'abord Render, Vercel, Netlify ou Cloudflare Pages dans Plugins. Lien : /plugins",
        'not_found': "Ce site est introuvable.",
        'not_ready': "Le site n'est pas encore prêt : attendez la fin de la création.",
        'no_files': "Les fichiers de ce projet ne sont plus disponibles. Relancez la création du site.",
        'not_static': "Ce projet n'est pas un site statique (il n'a pas de fichier index.html à la racine) : il ne peut pas être hébergé ici.",
        'need_github': "Un token GitHub est nécessaire pour héberger sur Render (le dépôt du site est créé automatiquement). Connectez GitHub dans Plugins : /plugins",
        'no_name': "Impossible de réserver un nom pour ce site. Réessayez dans un instant.",
        'failed': "❌ La création du site a échoué : {error}",
        'retry': "Vous pouvez réessayer ou choisir un autre modèle.",
        'no_git': "Pour que je crée votre site, connectez d'abord GitHub, GitLab ou Bitbucket dans Plugins : votre code sera enregistré dans votre dépôt. Lien : /plugins",
        'no_credits': "Vous n'avez plus de crédits Forge. Choisissez une offre pour continuer : /pricing",
        'too_long': "La création continue sur nos serveurs. Retrouvez le résultat dans « Deploy a website » (/deploy-website).",
        'unavailable': "Le moteur de génération de sites n'est pas disponible pour le moment.",
    },
    'en': {
        'start': "I'm starting your website: I follow the steps live below.",
        'start_host': "I'm creating your website and putting it online: I follow the steps live below.",
        'live': "✅ Your site is live: {url}",
        'live_stable': "Stable link: {stable}",
        'done': "✅ Your site is ready. The code is saved in your Git repository: {repo}",
        'done_norepo': "✅ Your site is ready. The code is saved in your Git repository.",
        'host_hint': "To put it online, click the green “Host” button in the card above.",
        'host_failed': "❌ Putting the site online failed: {error}",
        'host_retry': "Your code is safe in your Git repository. Click “Try hosting again” in the card.",
        'no_host': "To host your site, first connect Render, Vercel, Netlify or Cloudflare Pages in Plugins. Link: /plugins",
        'not_found': "This site was not found.",
        'not_ready': "The site is not ready yet: wait until the creation is finished.",
        'no_files': "The files of this project are no longer available. Create the site again.",
        'not_static': "This project is not a static site (it has no index.html at the root): it cannot be hosted here.",
        'need_github': "A GitHub token is needed to host on Render (the site's repository is created automatically). Connect GitHub in Plugins: /plugins",
        'no_name': "Could not reserve a name for this site. Try again in a moment.",
        'failed': "❌ Website creation failed: {error}",
        'retry': "You can try again or choose another model.",
        'no_git': "To create your site, first connect GitHub, GitLab or Bitbucket in Plugins: your code is saved in your repository. Link: /plugins",
        'no_credits': "You have no Forge credits left. Choose a plan to continue: /pricing",
        'too_long': "The creation keeps going on our servers. Find the result in “Deploy a website” (/deploy-website).",
        'unavailable': "The website generation engine is not available right now.",
    },
    'es': {
        'start': "Inicio la creación de su sitio: sigo los pasos en directo más abajo.",
        'start_host': "Inicio la creación de su sitio y su publicación: sigo los pasos en directo más abajo.",
        'live': "✅ Su sitio está en línea: {url}",
        'live_stable': "Enlace estable: {stable}",
        'done': "✅ Su sitio está listo. El código está guardado en su repositorio Git: {repo}",
        'done_norepo': "✅ Su sitio está listo. El código está guardado en su repositorio Git.",
        'host_hint': "Para publicarlo, pulse el botón verde «Alojar» de la tarjeta de arriba.",
        'host_failed': "❌ La publicación falló: {error}",
        'host_retry': "Su código está a salvo en su repositorio Git. Pulse «Reintentar el alojamiento» en la tarjeta.",
        'no_host': "Para alojar su sitio, conecte primero Render, Vercel, Netlify o Cloudflare Pages en Plugins. Enlace: /plugins",
        'not_found': "No se encontró este sitio.",
        'not_ready': "El sitio aún no está listo: espere a que termine la creación.",
        'no_files': "Los archivos de este proyecto ya no están disponibles. Vuelva a crear el sitio.",
        'not_static': "Este proyecto no es un sitio estático (no tiene index.html en la raíz): no se puede alojar aquí.",
        'need_github': "Se necesita un token de GitHub para alojar en Render (el repositorio del sitio se crea automáticamente). Conecte GitHub en Plugins: /plugins",
        'no_name': "No se pudo reservar un nombre para este sitio. Inténtelo de nuevo en un momento.",
        'failed': "❌ La creación del sitio falló: {error}",
        'retry': "Puede intentarlo de nuevo o elegir otro modelo.",
        'no_git': "Para crear su sitio, conecte primero GitHub, GitLab o Bitbucket en Plugins: su código se guarda en su repositorio. Enlace: /plugins",
        'no_credits': "Ya no tiene créditos Forge. Elija un plan para continuar: /pricing",
        'too_long': "La creación continúa en nuestros servidores. Encuentre el resultado en «Deploy a website» (/deploy-website).",
        'unavailable': "El motor de generación de sitios no está disponible por ahora.",
    },
}


def _t(lang: str, key: str, **kw) -> str:
    table = _TXT.get(lang) or _TXT['en']
    text = table.get(key) or _TXT['en'].get(key, key)
    try:
        return text.format(**kw)
    except Exception:
        return text


def final_text(state: Dict[str, Any], lang: str, origin: str = '') -> str:
    """Résumé écrit dans la conversation à la fin (c'est ce qui contient le lien)."""
    status = state.get('status')
    if status == 'live':
        parts = [_t(lang, 'live', url=state.get('url') or '')]
        if state.get('name') and origin:
            parts.append(_t(lang, 'live_stable', stable=f"{origin}/s/{state['name']}"))
        if state.get('repo_url'):
            parts.append(f"Git : {state['repo_url']}")
        return '\n\n'.join(parts)
    if status == 'done':
        body = _t(lang, 'done', repo=state['repo_url']) if state.get('repo_url') else _t(lang, 'done_norepo')
        return body + '\n\n' + _t(lang, 'host_hint')
    err = re.sub(r'\s+', ' ', str(state.get('error') or '')).strip()[:300]
    if state.get('host_failed'):
        return _t(lang, 'host_failed', error=err) + '\n\n' + _t(lang, 'host_retry')
    return _t(lang, 'failed', error=err) + '\n\n' + _t(lang, 'retry')


# ============================================================
# 4. ACCÈS AUX DONNÉES (base de données)
# ============================================================
def _completed_age(task) -> Optional[float]:
    ts = getattr(task, 'completed_at', None)
    if not ts:
        return None
    return max(0.0, (datetime.utcnow() - ts).total_seconds())


def snapshot(task_id: int, user_id: int, wants_hosting: Optional[bool] = None) -> Optional[Tuple[Dict[str, Any], bool]]:
    """Lit la tâche en base et retourne (état de la carte, final). None si la tâche n'existe pas / n'est pas à l'utilisateur."""
    from models import db, ForgeTask
    import forge_jobs
    try:
        db.session.expire_all()
        task = ForgeTask.query.filter_by(id=task_id, user_id=user_id).first()
        if not task:
            return None
        if wants_hosting is None:
            loaded = forge_jobs.load(task_id) or {}
            wants_hosting = bool(loaded.get('hosting'))
        progress = forge_jobs.progress_dict(task_id)
        hosting = None
        try:
            from models_hosting import HostedSite
            site = (HostedSite.query.filter_by(forge_task_id=task_id).order_by(HostedSite.id.desc()).first())
            hosting = site.to_dict() if site else None
        except Exception as e:
            logger.warning(f"[ChatSite] état hébergement indisponible: {e}")
        task_d = {'id': task.id, 'status': task.status, 'error_message': task.error_message,
                  'repository_url': task.repository_url}
        # Un site existe pour cette tâche (mise en ligne demandée dans le texte OU bouton « Héberger ») :
        # la carte suit la mise en ligne, même si la tâche avait été lancée sans hébergement.
        return build_state(task_d, progress, hosting, bool(wants_hosting) or bool(hosting), _completed_age(task))
    except Exception as e:
        logger.warning(f"[ChatSite] snapshot impossible: {e}")
        return None


# ============================================================
# 5. LANCEMENT DE LA TÂCHE (même logique que POST /forge/generate)
# ============================================================
def _pick_platform(user_id: int, prompt: str, site_ctx: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """Plateforme Git à utiliser et le token OAuth de session si c'est la plateforme de connexion."""
    from handlers import get_user_pat_token
    login_platform = (site_ctx.get('user_platform') or '').lower()
    session_token = site_ctx.get('access_token')

    order: List[str] = []
    for p in GIT_PLATFORMS:                                   # plateforme nommée dans la demande
        if re.search(rf"(?i)\b{p}\b", prompt or ''):
            order.append(p)
    if login_platform in GIT_PLATFORMS and login_platform not in order:
        order.append(login_platform)
    order += [p for p in GIT_PLATFORMS if p not in order]

    for p in order:
        if p == login_platform and session_token:
            return p, session_token
        try:
            if get_user_pat_token(user_id, p):
                return p, None
        except Exception:
            continue
    return None, None


def _conversation_context(history: List[Dict[str, str]]) -> str:
    """Les dernières demandes de l'utilisateur (courtes) : le site tient compte de ce qui a été dit avant."""
    users = [h.get('content', '') for h in (history or []) if h.get('role') == 'user' and h.get('content')]
    users = [re.sub(r'\s+', ' ', u).strip()[:400] for u in users[-3:]]
    return ('Éléments déjà précisés dans la conversation : ' + ' | '.join(users)) if users else ''


def start_task(app, user_id: int, prompt: str, history: List[Dict[str, str]], level: str, model_id: Optional[str],
               site_ctx: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Crée et lance la tâche. Retourne ({'task_id', 'wants_hosting'}, None) ou (None, code_erreur).
    Codes : 'no_git' | 'no_credits' | 'unavailable' | 'error:<message>'
    """
    from models import db, ForgeTask
    from handlers import enforce_generation_level, get_forge_engine
    from hosting_intent import detect_hosting_intent, detect_provider
    import forge_jobs

    platform, access_token = _pick_platform(user_id, prompt, site_ctx)
    if not platform:
        return None, 'no_git'

    from payments_handlers import get_user_credits
    if get_user_credits(user_id) <= 0:
        return None, 'no_credits'

    forge_engine = get_forge_engine()
    if not forge_engine:
        return None, 'unavailable'

    effective_level = enforce_generation_level(user_id, level or 'fast')
    wants_hosting = bool(detect_hosting_intent(prompt))
    provider = detect_provider(prompt) if wants_hosting else None
    if provider:
        try:
            from hosting_providers import available_providers
            if provider not in available_providers():
                provider = None
        except Exception:
            provider = None
    project_context = _conversation_context(history)
    asked_name = extract_requested_name(prompt)
    if asked_name:
        project_context = (project_context + ' ' if project_context else '') + (
            f"Nom du projet demandé par l'utilisateur : « {asked_name} » : utilise-le (minuscules et tirets) "
            f"dans la balise <<<PROJECT: ...>>>.")

    try:
        task = ForgeTask(user_id=user_id, platform=platform, repository_name='temp', status='pending',
                         created_at=datetime.utcnow(), updated_at=datetime.utcnow())
        db.session.add(task)
        db.session.commit()
        task_id = task.id
        try:
            forge_jobs.register(task_id, user_id, {
                'prompt': prompt, 'platform': platform, 'repository_name': 'temp',
                'project_context': project_context, 'branch': 'main', 'workspace': None,
                'generation_level': effective_level, 'host_site': wants_hosting, 'model_id': model_id,
                'provider': provider, 'static_site': True, 'site_name': asked_name or '',
            }, hosting=wants_hosting)
        except Exception as e:
            logger.warning(f"[ChatSite] état durable non enregistré: {e}")

        thread = threading.Thread(
            target=forge_engine.execute_forge_async,
            args=(app, task_id, prompt, platform, 'temp', access_token),
            kwargs={'workspace': None, 'project_context': project_context, 'branch': 'main',
                    'generation_level': effective_level, 'host_site': wants_hosting,
                    'model_id': model_id, 'provider': provider,
                    'static_site': True},          # toujours un site statique : le bouton « Héberger » le mettra en ligne
            daemon=True, name=f"chat-site-{task_id}",
        )
        thread.start()
        logger.info(f"[ChatSite] tâche {task_id} lancée depuis le chat (user {user_id}, hébergement={wants_hosting})")
        return {'task_id': task_id, 'wants_hosting': wants_hosting}, None
    except Exception as e:
        logger.error(f"[ChatSite] lancement impossible: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return None, f'error:{e}'


# ============================================================
# 5b. MISE EN LIGNE PAR LE BOUTON « Héberger » (le SYSTÈME agit seul : aucun appel au modèle)
# ============================================================
_hosting_lock = threading.Lock()
_hosting_now: set = set()        # tâches dont la mise en ligne tourne dans CE processus (anti double-clic)


def _refuse(code: str, lang: str, status: int) -> Dict[str, Any]:
    return {'ok': False, 'code': code, 'status': status, 'error': _t(lang, code)}


def _accepted(task_id: int, user_id: int, lang: str) -> Dict[str, Any]:
    snap = snapshot(task_id, user_id)
    if snap is None:
        return _refuse('not_found', lang, 404)
    state, final = snap
    return {'ok': True, 'site': state, 'final': final}


def _mark_hosting_durable(task_id: int) -> None:
    """La tâche devient « génération + mise en ligne » dans l'état durable : si le serveur redémarre pendant la
    mise en ligne, le superviseur la reprend et la termine (forge_jobs.claim_stale_generations)."""
    from models import db
    try:
        import json
        from models_hosting import ForgeTaskState
        st = ForgeTaskState.query.get(task_id)
        if st is None:
            return
        params = json.loads(st.params_json or '{}')
        params['host_site'] = True
        st.params_json = json.dumps(params, ensure_ascii=False)
        st.hosting = True
        st.phase, st.detail = 'hosting', 'Putting your site online'
        st.heartbeat_at = datetime.utcnow()
        db.session.commit()
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        logger.warning(f"[ChatSite] état durable (hébergement) non mis à jour: {e}")


def _hosting_worker(app, user_id: int, task_id: int, site_id: int, version: int, github_token: str) -> None:
    """Thread : déploie le site, teste l'adresse publique et alimente les étapes de la carte."""
    with app.app_context():
        import forge_jobs
        from models import db
        from models_hosting import HostedSite
        from hosting_service import _run_deploy, PROVIDER_LABELS
        heartbeat = forge_jobs.start_heartbeat(app, 'forge', task_id)       # prouve que le travail est vivant
        try:
            _run_deploy(app, site_id, version, user_id, github_token)       # synchrone : on est déjà dans un thread
            db.session.expire_all()
            site = HostedSite.query.get(site_id)
            if site is not None and site.status == 'live' and site.public_url:
                forge_jobs.step(task_id, 'host', 'done',
                                f'Your site is online on {PROVIDER_LABELS.get(site.provider, site.provider)}')
                forge_jobs.step(task_id, 'live', 'now', 'Opening the public address')
                try:
                    import forge_verifier
                    lv = forge_verifier.check_live(site.public_url)
                    forge_jobs.step(task_id, 'live', 'done' if lv['ok'] else 'failed',
                                    'The live site answers correctly' if lv['ok'] else '; '.join(lv['problems'])[:200])
                except Exception as le:
                    forge_jobs.step(task_id, 'live', 'skipped', 'Live test unavailable')
                    logger.warning(f"[ChatSite] test du site en ligne impossible: {le}")
            else:
                forge_jobs.step(task_id, 'host', 'failed',
                                ((site.error_message if site else '') or 'Deployment failed')[:200])
        except Exception as e:
            logger.error(f"[ChatSite] hébergement tâche {task_id} en erreur: {e}", exc_info=True)
            try:
                db.session.rollback()
                site = HostedSite.query.get(site_id)
                if site is not None and site.status != 'live':
                    site.status = 'failed'
                    site.error_message = str(e)[:1000]
                    db.session.commit()
                forge_jobs.step(task_id, 'host', 'failed', str(e)[:200])
            except Exception:
                pass
        finally:
            heartbeat.set()
            forge_jobs.finish(task_id)                       # plus rien « en cours » : la carte devient finale
            with _hosting_lock:
                _hosting_now.discard(task_id)


def start_hosting(app, user_id: int, task_id: int, lang: str = 'en', github_token: Optional[str] = None,
                  provider: Optional[str] = None, name: Optional[str] = None) -> Dict[str, Any]:
    """
    Clic sur le bouton vert « Héberger » : met en ligne le site DÉJÀ généré, sans repasser par l'IA.
      {'ok': True,  'site': état de la carte, 'final': bool}
      {'ok': False, 'code': ..., 'status': HTTP, 'error': message dans la langue de l'utilisateur}
    Idempotent : site déjà en ligne ou déjà en cours -> renvoie simplement l'état ; site échoué -> réessai (même nom).
    """
    from models import db, ForgeTask
    import forge_jobs
    from models_hosting import HostedSite
    from hosting_service import (clean_files, connected_providers, reserve_available_name, resolve_github_token,
                                 save_version, PROVIDER_LABELS)

    started = False
    claimed = False
    try:
        db.session.expire_all()
        task = ForgeTask.query.filter_by(id=task_id, user_id=user_id).first()
        if not task:
            return _refuse('not_found', lang, 404)
        if task.status != 'completed':
            return _refuse('not_ready', lang, 409)

        site = HostedSite.query.filter_by(forge_task_id=task_id).order_by(HostedSite.id.desc()).first()
        if site is not None and site.user_id != user_id:
            return _refuse('not_found', lang, 404)
        if site is not None and site.status == 'live':
            return _accepted(task_id, user_id, lang)                       # déjà en ligne
        if site is not None and site.status in ('reserved', 'deploying'):
            ref = site.updated_at or site.created_at or datetime.utcnow()
            if (datetime.utcnow() - ref).total_seconds() < HOST_BUSY_STALE_S:
                return _accepted(task_id, user_id, lang)                   # déjà en cours : pas de doublon

        with _hosting_lock:
            if task_id in _hosting_now:
                return _accepted(task_id, user_id, lang)
            _hosting_now.add(task_id)
            claimed = True

        loaded = forge_jobs.load(task_id) or {}
        if not loaded.get('files'):
            return _refuse('no_files', lang, 410)
        try:
            files = clean_files(loaded['files'])
        except ValueError:
            return _refuse('not_static', lang, 422)

        params = loaded.get('params') or {}
        connected = connected_providers(user_id)
        wanted = (provider or params.get('provider') or '').strip().lower()
        chosen = wanted if wanted in connected else (connected[0] if connected else None)
        if not chosen:
            return _refuse('no_host', lang, 400)
        token = resolve_github_token(user_id, github_token)
        if chosen == 'render' and not token:
            return _refuse('need_github', lang, 400)

        # ---- le nom : celui demandé, sinon celui donné par l'IA, sinon le nom du dépôt ----
        name_hint = (name or params.get('site_name') or loaded.get('project_name') or task.repository_name or 'site')
        if site is not None:                                               # réessai : même site, même nom
            if site.provider != chosen:
                site.provider, site.provider_service_id, site.provider_project_name = chosen, None, None
                site.repo_full_name, site.public_url = None, None
            site.status, site.error_message = 'reserved', None
            db.session.commit()
        else:
            site = reserve_available_name(user_id, name_hint, chosen)
            if not site:
                return _refuse('no_name', lang, 503)
            site.forge_task_id = task_id
            db.session.commit()

        ver = save_version(site, files, note='Hébergement depuis la carte du chat')

        # ---- état visible + durable, PUIS le thread (la carte passe tout de suite en « mise en ligne ») ----
        label = PROVIDER_LABELS.get(chosen, chosen)
        _mark_hosting_durable(task_id)
        forge_jobs.step(task_id, 'host', 'now', f'Creating your site on {label} and building it' +
                        (' (1 to 3 min)' if chosen == 'render' else ' (a few seconds)'))
        forge_jobs.step(task_id, 'live', 'todo', '')
        threading.Thread(target=_hosting_worker, args=(app, user_id, task_id, site.id, ver.version, token),
                         daemon=True, name=f'chat-host-{task_id}').start()
        started = True
        logger.info(f"[ChatSite] hébergement tâche {task_id} lancé par le bouton (site {site.name}, {chosen})")
        return _accepted(task_id, user_id, lang)
    except Exception as e:
        logger.error(f"[ChatSite] start_hosting tâche {task_id}: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return {'ok': False, 'code': 'error', 'status': 500, 'error': re.sub(r'\s+', ' ', str(e))[:300]}
    finally:
        if claimed and not started:
            with _hosting_lock:
                _hosting_now.discard(task_id)


# ============================================================
# 6. FLUX D'ÉVÉNEMENTS POUR LE CHAT
# ============================================================
def run_site_job(app, user_id: int, prompt: str, history: List[Dict[str, str]], lang: str, level: str,
                 model_id: Optional[str], site_ctx: Dict[str, Any],
                 cancel: Optional[threading.Event] = None) -> Generator[Dict[str, Any], None, None]:
    """Lance la tâche puis émet l'état de la carte à chaque changement, jusqu'au lien final."""
    origin = (site_ctx.get('origin') or '').rstrip('/')

    started, err = start_task(app, user_id, prompt, history, level, model_id, site_ctx)
    if not started:
        code = (err or 'unavailable').split(':', 1)[0]
        message = _t(lang, code) if code in ('no_git', 'no_credits', 'unavailable') else _t(lang, 'failed',
                                                                                          error=(err or '')[6:300])
        yield {'type': 'text', 'text': message}
        return

    task_id, wants_hosting = started['task_id'], started['wants_hosting']
    yield {'type': 'text', 'text': _t(lang, 'start_host' if wants_hosting else 'start') + '\n\n'}

    last_key = None
    t0 = time.time()
    while True:
        snap = snapshot(task_id, user_id, wants_hosting)
        if snap:
            state, final = snap
            key = repr((state['status'], state['stage'], state['url'], state['error'],
                        [(s['key'], s['state'], s['detail']) for s in state['steps']]))
            if key != last_key:
                last_key = key
                yield {'type': 'site', 'site': state, 'final': final}
            if final:
                _mark_seen(task_id, user_id)
                yield {'type': 'text', 'text': final_text(state, lang, origin)}
                return
        if cancel is not None and cancel.is_set():
            return                                       # l'utilisateur a quitté : la tâche continue sur le serveur
        if time.time() - t0 > MAX_WAIT_S:
            yield {'type': 'text', 'text': _t(lang, 'too_long')}
            return
        time.sleep(POLL_EVERY_S)


def _mark_seen(task_id: int, user_id: int) -> None:
    """Le résultat a été montré dans le chat : la page « Deploy a website » ne le re-propose pas."""
    try:
        import forge_jobs
        forge_jobs.mark_seen(task_id, user_id)
    except Exception as e:
        logger.debug(f"[ChatSite] mark_seen: {e}")

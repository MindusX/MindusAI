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

import json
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
EDIT_STALE_S = 15 * 60          # une modification de site sans nouvelle depuis 15 min est considérée interrompue
_GENERIC_REPOS = {'', 'temp', 'tmp', 'test', 'project', 'mindus_project', 'mindus-project'}


# ============================================================
# 1. DÉTECTION D'INTENTION (prudente : en cas de doute -> chat normal)
# ============================================================
_SITE_NOUN = (
    r"(?:site\s+(?:web|internet|vitrine|statique|e-?commerce)|site\b|web\s*site|websites?|landing\s*pages?|page\s+web|"
    r"page\s+d'accueil|page\s+vitrine|portfolio|boutique\s+en\s+ligne|online\s+(?:store|shop)|e-?shop|"
    r"sitio\s+web|p[áa]gina\s+web|tienda\s+en\s+l[íi]nea|blog|"
    r"plateformes?(?:\s+web)?|platforms?|web\s*apps?|(?:application|appli)\s+web|app\s+web|mini[- ]?sites?|microsites?|"
    r"vitrine|plataforma(?:\s+web)?|aplicaci[óo]n\s+web)"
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


def _is_file_request(text: str) -> bool:
    """« Crée-moi un PDF / Excel / PowerPoint ... » : c'est un FICHIER (FileStudio), jamais un site ni un projet de code."""
    try:
        import filestudio_tools
        return filestudio_tools.looks_like_file_request(text)
    except Exception:
        return False


def wants_site_creation(prompt: str, attachments: Optional[list] = None) -> bool:
    """True si le message demande clairement de CRÉER un site web (statique) neuf."""
    text = (prompt or '').strip()
    if _is_file_request(text):
        return False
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


# Création d'un PROJET (application, API, backend, site avec framework...) : même système de génération et même
# dépôt Git, mais pas hébergeable ici (le bouton « Héberger » ne concerne que les sites statiques).
_PROJECT_NOUN = (
    r"(?:projets?|projects?|proyectos?|applications?|applis?|apps?|api|backend|back-end|bot|logiciels?|software|saas|"
    r"crm|erp|dashboard|tableau\s+de\s+bord)"
)
# « crée un script / une fonction / un exemple » = une demande de code dans la conversation, pas un projet.
_SNIPPET_ASK = re.compile(
    r"(?i)\b(script|fonction|function|snippet|exemple|example|classe|class|regex|requ[êe]te|query|commande|command|"
    r"algorithme|algorithm|ejemplo|funci[óo]n)\b")


_PROJECT_ONLY = re.compile(r"(?i)\b(api|backend|back-end|bot|saas|crm|erp|logiciels?|software|dashboard|tableau\s+de\s+bord)\b")


def wants_project_creation(prompt: str, attachments: Optional[list] = None) -> bool:
    """True si le message demande clairement de CRÉER un projet (application, API, site avec framework...)."""
    text = (prompt or '').strip()
    if _is_file_request(text):
        return False
    if not text or len(text) > 4000 or attachments or '```' in text:
        return False
    if _QUESTION.search(text) or _NOT_CREATION.search(text) or _SNIPPET_ASK.search(text):
        return False
    rx = re.compile(rf"(?is)\b{_CREATE_VERB}\b(?P<mid>[^.!?\n]{{0,70}}?)\b(?P<noun>{_PROJECT_NOUN}|{_SITE_NOUN})")
    for m in rx.finditer(text):
        if _DEMONSTRATIVE.search(m.group('mid')):
            continue
        return True
    return False


_EDIT_VERB = re.compile(
    r"(?i)\b(modifi\w*|chang\w*|remplac\w*|ajout\w*|rajout\w*|supprim\w*|enl[èe]v\w*|retir\w*|mets?|mettre|rends?|rendre|"
    r"corrig\w*|am[ée]lior\w*|agrandi\w*|r[ée]dui\w*|d[ée]place\w*|traduis\w*|renomm\w*|"
    r"update|change|add|remove|replace|make|fix|improve|translate|rename|move|"
    r"cambia\w*|a[ñn]ade\w*|quita\w*|modifica\w*|pon\w*|haz\w*)\b")
_EDIT_TARGET = re.compile(
    r"(?i)\b(couleurs?|colou?rs?|titre|title|texte|text|bouton|button|image|photo|logo|police|font|fond|background|menu|"
    r"section|page|header|footer|pied|contact|formulaire|form|prix|price|tarifs?|style|design|th[èe]me|theme|langue|"
    r"language|mobile|responsive|animation|lien|link|site|plateforme|platform|nav\w*|carte|card|galerie|gallery|"
    r"t[ée]moignages?|testimonials?|faq|banni[èe]re|banner|hero|slogan|description|contenu|content|favicon|ic[ôo]ne|icon|"
    r"t[íi]tulo|texto|bot[óo]n|imagen|color|fondo|p[áa]gina|sitio|plataforma)\b")
_HOST_FOLLOWUP = re.compile(
    r"(?i)(h[ée]berge\w*|h[ée]bergez|mets?[- ]?(?:le|la|l['’])?\s*en\s+ligne|mettre\s+(?:le\s+|la\s+)?en\s+ligne|publie\w*|"
    r"d[ée]ploie\w*|host\s+(?:it|this|my)|deploy\s+(?:it|this|my)|put\s+(?:it|this)\s+(?:online|live)|"
    r"publish\s+(?:it|this)|aloja\w*|publica\w*)")


def wants_hosting_followup(prompt: str, last_site: Optional[Dict[str, Any]]) -> bool:
    """« héberge-le », « mets-le en ligne » après la création d'un site dans cette conversation = bouton « Héberger »."""
    if not last_site:
        return False
    text = (prompt or '').strip()
    if not text or len(text) > 160 or '```' in text or _QUESTION.search(text) or text.endswith('?'):
        return False
    if wants_site_creation(text):                 # « crée un autre site et héberge-le » = une création
        return False
    return bool(_HOST_FOLLOWUP.search(text))


def wants_site_edit(prompt: str, last_site: Optional[Dict[str, Any]], attachments: Optional[list] = None) -> bool:
    """True si le message demande de MODIFIER le site créé plus tôt dans cette conversation."""
    if not last_site:
        return False
    text = (prompt or '').strip()
    if not text or len(text) > 600 or attachments or '```' in text:      # un long texte = une demande d'explication, pas une retouche
        return False
    if _QUESTION.search(text) or text.endswith('?'):
        return False
    return bool(_EDIT_VERB.search(text) and _EDIT_TARGET.search(text))


# MISE À JOUR D'UN SITE EXISTANT : quand un site/projet existe déjà dans la conversation, une demande « ajoute / mets à jour /
# transforme / rends dynamique... » MODIFIE CE SITE (même dépôt, même adresse). Elle ne crée jamais un nouveau projet,
# sauf si l'utilisateur dit clairement « un NOUVEAU site / un autre projet / de zéro ».
_UPDATE_STRONG = re.compile(
    r"(?i)(\bmet(?:s|t\w*)?\s+(?:\S+\s+){0,3}?[àa]\s*jour|mise\s+[àa]\s+jour|\bmaj\b|\bup\s*date\w*|\bupgrade\w*|\btransform\w*|"
    r"\bconvert\w*|\bmigr\w*|\bpasse\w*\s+(?:le\s+|la\s+)?(?:site\s+|projet\s+)?en\s+dynamique|"
    r"\brends?\b[^.!?\n]{0,30}\bdynamiques?\b|\brendre\b[^.!?\n]{0,30}\bdynamiques?\b|\bmake\s+(?:it|this|the\s+\w+)\s+dynamic|"
    r"actualiza\w*|cambia\w*\s+a\s+din[áa]mico)")
_UPDATE_ADD = re.compile(
    r"(?i)(\bajout\w*|\brajout\w*|\bint[ée]gr\w*|\bimpl[ée]ment\w*|\bimplement\w*|\badd\b|a[ñn]ad\w*|agrega\w*|"
    r"\bil\s+faut\b|\bfaut\s+(?:ajouter|mettre)\b|\bi\s+need\s+you\s+to\b)")
_UPDATE_MODIFY = re.compile(r"(?i)(\bmodifi(?:e|er|ez|ons|cation|cations)\b|\bmodify\b|\bextend\b|\benrichi(?:s|r|ssez)?\b)")
_NEW_SITE = re.compile(
    r"(?i)(\b(?:nouveau|nouvelle|nouveaux|autre|autres|second|seconde|deuxi[èe]me|another|new|different|otro|otra|nuevo|nueva)\s+"
    r"(?:\S+\s+){0,2}(?:site|projet|project|application|app|appli|plateforme|platform|sitio|proyecto)\b|"
    r"\b(?:de\s+z[ée]ro|from\s+scratch|desde\s+cero)\b)")
_EXISTING_REF = re.compile(
    r"(?i)\b(?:le|la|ce|cet|cette|mon|ma|notre|ton|ta|the|this|my|our|el|este|esta|mi)\s+(?:\S+\s+)?"
    r"(?:site|projet|project|app|application|appli|plateforme|platform|sitio|proyecto)\b")


def wants_update_existing(prompt: str, last_site: Optional[Dict[str, Any]], attachments: Optional[list] = None) -> bool:
    """True si le message demande de METTRE À JOUR / ÉTENDRE le site ou projet déjà créé dans cette conversation
    (y compris « ajoute un backend, l'inscription, la connexion et un dashboard »)."""
    if not last_site:
        return False
    text = (prompt or '').strip()
    if not text or len(text) > 2500 or attachments or '```' in text:
        return False
    if _QUESTION.search(text) or text.endswith('?'):
        return False
    if _NEW_SITE.search(text):
        return False
    if _UPDATE_STRONG.search(text):
        return True
    if _UPDATE_ADD.search(text):
        # « ajoute X » / « il faut ajouter un backend... » : modification du site existant, sauf si le message décrit
        # CLAIREMENT un autre site à créer (verbe de création + nom de site, sans référence au site existant).
        return bool(_EXISTING_REF.search(text)) or not wants_site_creation(text)
    if _UPDATE_MODIFY.search(text):
        return bool(_EXISTING_REF.search(text)) or (len(text) <= 200 and not (wants_site_creation(text) or wants_project_creation(text)))
    return False


def classify_request(prompt: str, attachments: Optional[list] = None, history: Optional[list] = None,
                     last_site: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Que veut l'utilisateur ? -> {'kind': 'host' | 'edit' | 'create' | None, 'static': bool}
    En cas de doute -> None : conversation normale (jamais de projet lancé par erreur).
    """
    if wants_hosting_followup(prompt, last_site):
        return {'kind': 'host', 'static': True}
    # Code demandé directement dans l'interface (« donne-moi le code », « dans le chat », « sans dépôt ») :
    # conversation normale, le code est écrit dans la réponse et RIEN n'est poussé dans un dépôt Git.
    try:
        from request_planner import wants_code_in_chat, detect_needs, needs_backend
        if wants_code_in_chat(prompt):
            try:
                from hosting_intent import detect_hosting_intent
                wants_online = bool(detect_hosting_intent(prompt))   # « génère et héberge » = création + mise en ligne
            except Exception:
                wants_online = False
            if not wants_online:
                return {'kind': None, 'static': True, 'reason': 'code_in_chat'}
    except Exception as e:
        logger.warning(f"[ChatSite] planificateur indisponible: {e}")
        detect_needs = needs_backend = None
    # Un site existe déjà dans la conversation et la demande le fait évoluer : on le MODIFIE (même dépôt, même adresse),
    # on ne crée surtout pas un nouveau projet.
    if wants_update_existing(prompt, last_site, attachments):
        return {'kind': 'edit', 'static': False, 'reason': 'update_existing'}
    # DYNAMIQUE PAR DÉFAUT : statique seulement si l'utilisateur le demande explicitement.
    try:
        from request_planner import explicit_static
    except Exception:
        explicit_static = lambda _p: False                   # noqa: E731
    # Le choix EXPLICITE de l'utilisateur gagne : « statique » = statique, même avec comptes / dashboard (simulés dans le
    # navigateur). Il n'est refusé que si une technologie serveur est citée (Flask, base de données...).
    if wants_site_creation(prompt, attachments):
        return {'kind': 'create', 'static': bool(explicit_static(prompt)), 'static_explicit': bool(explicit_static(prompt))}
    if wants_project_creation(prompt, attachments):
        return {'kind': 'create', 'static': bool(explicit_static(prompt)), 'static_explicit': bool(explicit_static(prompt))}
    if wants_site_edit(prompt, last_site, attachments):
        return {'kind': 'edit', 'static': True}
    return {'kind': None, 'static': True}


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
                 wants_hosting: bool, completed_age_s: Optional[float],
                 static: bool = True) -> Tuple[Dict[str, Any], bool]:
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
        'kind': 'site' if static else 'project',                    # un projet (application...) n'est pas hébergeable ici
        'poll_url': f"/api/chat/site-job/{task.get('id')}",         # où le navigateur suit cette carte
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
        state.update(status='done', stage=None, can_host=bool(static))
        return state, True

    if not hosting:
        if completed_age_s is not None and completed_age_s < NO_HOSTING_GRACE_S:
            state['stage'] = 'deploying'
            return state, False
        state.update(status='failed', stage=None, can_host=bool(static), host_failed=True,
                     error='The code was generated and saved, but hosting did not start. Try again, or check your '
                           'Git and hosting connections in Plugins.')
        return state, True

    state['url'] = hosting.get('public_url') or ''
    state['name'] = hosting.get('name') or ''
    hstatus = hosting.get('status')
    _em = hosting.get('error_message') or ''
    state['private_note'] = _em if (hstatus == 'live' and 'privé' in _em) else ''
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
        state.update(status='failed', stage=None, can_host=bool(static), host_failed=True,
                     error=hosting.get('error_message') or 'Deployment failed.')
        return state, True
    state['stage'] = 'deploying'
    return state, False


def build_state(task: Dict[str, Any], progress: Optional[Dict[str, Any]], hosting: Optional[Dict[str, Any]],
                wants_hosting: bool, completed_age_s: Optional[float],
                static: bool = True) -> Tuple[Dict[str, Any], bool]:
    """Comme _build_state, avec state['final'] posé : le navigateur sait quand arrêter de suivre la tâche."""
    state, final = _build_state(task, progress, hosting, wants_hosting, completed_age_s, static)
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
        'no_host': "Pour héberger votre site, connectez d'abord TinyPages, Render, Vercel, Netlify ou Cloudflare Pages dans Plugins. Lien : /plugins",
        'not_found': "Ce site est introuvable.",
        'not_ready': "Le site n'est pas encore prêt : attendez la fin de la création.",
        'no_files': "Je n'ai pas pu relire les fichiers de ce projet (ni en base, ni dans votre dépôt Git). Vérifiez que votre compte Git est connecté dans Plugins, puis réessayez.",
        'not_static': "Ce projet n'est pas un site statique (il n'a pas de fichier index.html à la racine) : il ne peut pas être hébergé ici.",
        'need_github': "Un token GitHub est nécessaire pour héberger sur Render (le dépôt du site est créé automatiquement). Connectez GitHub dans Plugins : /plugins",
        'no_name': "Impossible de réserver un nom pour ce site. Réessayez dans un instant.",
        'start_project': "Je lance la création de votre projet : je suis les étapes en direct ci-dessous.",
        'start_edit': "Je modifie votre site avec le même système : je suis les étapes en direct ci-dessous.",
        'start_host_followup': "Je mets votre site en ligne : je suis les étapes en direct ci-dessous.",
        'done_project': "✅ Votre projet est prêt. Le code est enregistré dans votre dépôt Git : {repo}",
        'done_project_norepo': "✅ Votre projet est prêt. Le code est enregistré dans votre dépôt Git.",
        'dyn_hint': "Ce projet a un backend : le bouton « Héberger » le met en ligne sur Render (3 à 10 minutes la première fois). Vous renseignerez ensuite vos clés dans Render.",
        'dyn_env': "⚙️ À renseigner dans Render, onglet Environment : {names}.\n🖥️ Tableau de bord Render : {url}",
        'dyn_env_none': "🖥️ Tableau de bord Render : {url}",
        'dynamic_needs_render': "Un projet avec backend ne peut être hébergé que sur Render. Connectez Render dans Plugins, puis cliquez de nouveau sur « Héberger ».",
        'backend_unsupported': "Je ne peux pas héberger ce projet automatiquement : {reason}",
        'edit_done': "✅ Votre site est mis à jour : {url}",
        'edit_failed': "❌ La modification a échoué : {error}\n\nVotre site n'a pas été modifié.",
        'edit_busy': "Une mise à jour est déjà en cours pour ce site. Attendez qu'elle se termine.",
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
        'no_host': "To host your site, first connect TinyPages, Render, Vercel, Netlify or Cloudflare Pages in Plugins. Link: /plugins",
        'not_found': "This site was not found.",
        'not_ready': "The site is not ready yet: wait until the creation is finished.",
        'no_files': "I could not read this project's files (neither in the database nor in your Git repository). Check that your Git account is connected in Plugins, then try again.",
        'not_static': "This project is not a static site (it has no index.html at the root): it cannot be hosted here.",
        'need_github': "A GitHub token is needed to host on Render (the site's repository is created automatically). Connect GitHub in Plugins: /plugins",
        'no_name': "Could not reserve a name for this site. Try again in a moment.",
        'start_project': "I'm starting your project: I follow the steps live below.",
        'start_edit': "I'm updating your site with the same system: I follow the steps live below.",
        'start_host_followup': "I'm putting your site online: I follow the steps live below.",
        'done_project': "✅ Your project is ready. The code is saved in your Git repository: {repo}",
        'done_project_norepo': "✅ Your project is ready. The code is saved in your Git repository.",
        'dyn_hint': "This project has a backend: the “Host” button puts it online on Render (3 to 10 minutes the first time). You will then enter your keys in Render.",
        'dyn_env': "⚙️ To fill in on Render, Environment tab: {names}.\n🖥️ Render dashboard: {url}",
        'dyn_env_none': "🖥️ Render dashboard: {url}",
        'dynamic_needs_render': "A project with a backend can only be hosted on Render. Connect Render in Plugins, then click “Host” again.",
        'backend_unsupported': "I cannot host this project automatically: {reason}",
        'edit_done': "✅ Your site is updated: {url}",
        'edit_failed': "❌ The update failed: {error}\n\nYour site was not modified.",
        'edit_busy': "An update is already running for this site. Wait for it to finish.",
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
        'no_host': "Para alojar su sitio, conecte primero TinyPages, Render, Vercel, Netlify o Cloudflare Pages en Plugins. Enlace: /plugins",
        'not_found': "No se encontró este sitio.",
        'not_ready': "El sitio aún no está listo: espere a que termine la creación.",
        'no_files': "No pude leer los archivos de este proyecto (ni en la base de datos ni en su repositorio Git). Compruebe que su cuenta Git está conectada en Plugins e inténtelo de nuevo.",
        'not_static': "Este proyecto no es un sitio estático (no tiene index.html en la raíz): no se puede alojar aquí.",
        'need_github': "Se necesita un token de GitHub para alojar en Render (el repositorio del sitio se crea automáticamente). Conecte GitHub en Plugins: /plugins",
        'no_name': "No se pudo reservar un nombre para este sitio. Inténtelo de nuevo en un momento.",
        'start_project': "Inicio la creación de su proyecto: sigo los pasos en directo más abajo.",
        'start_edit': "Modifico su sitio con el mismo sistema: sigo los pasos en directo más abajo.",
        'start_host_followup': "Publico su sitio: sigo los pasos en directo más abajo.",
        'done_project': "✅ Su proyecto está listo. El código está guardado en su repositorio Git: {repo}",
        'done_project_norepo': "✅ Su proyecto está listo. El código está guardado en su repositorio Git.",
        'dyn_hint': "Este proyecto tiene backend: el botón «Alojar» lo publica en Render (3 a 10 minutos la primera vez). Luego introducirá sus claves en Render.",
        'dyn_env': "⚙️ A rellenar en Render, pestaña Environment: {names}.\n🖥️ Panel de Render: {url}",
        'dyn_env_none': "🖥️ Panel de Render: {url}",
        'dynamic_needs_render': "Un proyecto con backend solo se puede alojar en Render. Conecte Render en Plugins y pulse «Alojar» de nuevo.",
        'backend_unsupported': "No puedo alojar este proyecto automáticamente: {reason}",
        'edit_done': "✅ Su sitio está actualizado: {url}",
        'edit_failed': "❌ La modificación falló: {error}\n\nSu sitio no fue modificado.",
        'edit_busy': "Ya hay una actualización en curso para este sitio. Espere a que termine.",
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
        if state.get('private_note'):
            parts.append('⚠️ ' + state['private_note'])
        if state.get('dynamic') and state.get('dashboard_url'):          # backend : variables à renseigner chez Render
            names = ', '.join(state.get('env_required') or [])
            parts.append(_t(lang, 'dyn_env', names=names, url=state['dashboard_url']) if names
                         else _t(lang, 'dyn_env_none', url=state['dashboard_url']))
        return '\n\n'.join(parts)
    if status == 'done':
        if state.get('kind') == 'project':               # application / API : code dans Git ; « Héberger » si backend reconnu
            body = (_t(lang, 'done_project', repo=state['repo_url']) if state.get('repo_url')
                    else _t(lang, 'done_project_norepo'))
            return body + ('\n\n' + _t(lang, 'dyn_hint') if state.get('can_host') else '')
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


_dyn_cache: Dict[int, bool] = {}


def _dynamic_note(summary: Dict[str, Any]) -> str:
    """« dynamic:{json} » pour la colonne note (255 caractères max) : on retire des noms de variables tant que ça dépasse."""
    names = list(summary.get('env_required') or [])
    while True:
        note = 'dynamic:' + json.dumps({'env_required': names}, separators=(',', ':'))
        if len(note) <= 250 or not names:
            return note[:255]
        names.pop()


def _add_dynamic_info(state: Dict[str, Any], task_id: int, task, hosting: Optional[Dict[str, Any]], loaded: Dict[str, Any]) -> None:
    """Projet avec backend : le bouton « Héberger » apparaît s'il est hébergeable sur Render ; une fois hébergé,
    la carte porte la liste des variables à renseigner et le lien du tableau de bord Render."""
    try:
        if state.get('status') in ('done', 'failed') and not state.get('url'):
            ok = _dyn_cache.get(task_id)
            if ok is None:
                import project_inspector
                files = loaded.get('files') or []
                params = loaded.get('params') or {}
                if not files and params.get('mode') == 'edit_repo' and params.get('static_site') is False:
                    ok = True                      # modification d'un projet avec backend : les fichiers sont dans le dépôt Git
                    _dyn_cache[task_id] = True
                else:
                    ok = bool(files) and project_inspector.is_dynamic(files)
                    if files:
                        _dyn_cache[task_id] = ok
            if ok and (state.get('status') == 'done' or state.get('host_failed')):
                state['can_host'] = True
        if hosting and hosting.get('provider_service_id') and hosting.get('provider') == 'render':
            from models_hosting import SiteVersion
            ver = (SiteVersion.query.filter_by(site_id=hosting.get('id')).order_by(SiteVersion.version.desc()).first()
                   if hosting.get('id') else None)
            note = (getattr(ver, 'note', '') or '') if ver else ''
            if note.startswith('dynamic:'):
                info = json.loads(note[len('dynamic:'):])
                state['dynamic'] = True
                state['env_required'] = info.get('env_required') or []
                state['dashboard_url'] = f"https://dashboard.render.com/web/{hosting['provider_service_id']}"
    except Exception as e:
        logger.debug(f"[ChatSite] infos de projet dynamique indisponibles: {e}")


def snapshot(task_id: int, user_id: int, wants_hosting: Optional[bool] = None) -> Optional[Tuple[Dict[str, Any], bool]]:
    """Lit la tâche en base et retourne (état de la carte, final). None si la tâche n'existe pas / n'est pas à l'utilisateur."""
    from models import db, ForgeTask
    import forge_jobs
    try:
        db.session.expire_all()
        task = ForgeTask.query.filter_by(id=task_id, user_id=user_id).first()
        if not task:
            return None
        loaded = forge_jobs.load(task_id) or {}
        static = bool((loaded.get('params') or {}).get('static_site', True))
        if wants_hosting is None:
            wants_hosting = bool(loaded.get('hosting'))
        progress = forge_jobs.progress_dict(task_id)
        hosting = None
        try:
            from models_hosting import HostedSite
            site = (HostedSite.query.filter_by(forge_task_id=task_id).order_by(HostedSite.id.desc()).first())
            hosting = site.to_dict() if site else None
            if hosting:
                hosting['provider_service_id'] = site.provider_service_id      # lien du tableau de bord Render
        except Exception as e:
            logger.warning(f"[ChatSite] état hébergement indisponible: {e}")
        task_d = {'id': task.id, 'status': task.status, 'error_message': task.error_message,
                  'repository_url': task.repository_url}
        # Un site existe pour cette tâche (mise en ligne demandée dans le texte OU bouton « Héberger ») :
        # la carte suit la mise en ligne, même si la tâche avait été lancée sans hébergement.
        state, final = build_state(task_d, progress, hosting, bool(wants_hosting) or bool(hosting), _completed_age(task), static)
        if state.get('kind') == 'project':
            _add_dynamic_info(state, task_id, task, hosting, loaded)
        if loaded.get('kind') == 'edit_repo':                      # mise à jour d'un dépôt existant : bouton « Stop » tant que ça tourne
            state['repo_edit'] = True
            state['repo'] = (loaded.get('params') or {}).get('repository') or ''
            state['cancellable'] = not final
            try:
                import repo_editor
                if final and (task.error_message or '').startswith(repo_editor.CANCEL_MARK):
                    state['cancelled'] = True
                    state['error'] = (task.error_message or '').replace(repo_editor.CANCEL_MARK, '').strip()
            except Exception:
                pass
        return state, final
    except Exception as e:
        logger.warning(f"[ChatSite] snapshot impossible: {e}")
        return None


# ============================================================
# 5. LANCEMENT DE LA TÂCHE (même logique que POST /forge/generate)
# ============================================================
def _pick_platform(user_id: int, prompt: str, site_ctx: Dict[str, Any],
                   prefer: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
    """Plateforme Git à utiliser et le token OAuth de session si c'est la plateforme de connexion."""
    from handlers import get_user_pat_token
    login_platform = (site_ctx.get('user_platform') or '').lower()
    session_token = site_ctx.get('access_token')

    order: List[str] = []
    if prefer in GIT_PLATFORMS:                               # modification : le dépôt est déjà chez cette plateforme
        order.append(prefer)
    for p in GIT_PLATFORMS:                                   # plateforme nommée dans la demande
        if re.search(rf"(?i)\b{p}\b", prompt or '') and p not in order:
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


def _render_files_for_edit(files: List[Dict[str, Any]], limit: int = 60000) -> str:
    """Fichiers actuels du site, au format <<<FILE>>> que le moteur de génération comprend."""
    parts, total = [], 0
    for f in files or []:
        path, content = f.get('path'), f.get('content')
        if not path or not isinstance(content, str):
            continue
        chunk = f"<<<FILE: {path}>>>\n{content}\n<<<END FILE>>>\n"
        if total + len(chunk) > limit:
            break
        parts.append(chunk)
        total += len(chunk)
    return ''.join(parts)


# ============================================================
# 5c. PROJETS DÉJÀ GÉNÉRÉS : relecture du dépôt et modification (même moteur que « Edit repository »)
# ============================================================
def _repo_full_name(task) -> str:
    """« owner/dépôt » d'une tâche : lu dans l'adresse du dépôt, sinon le nom seul."""
    url = (getattr(task, 'repository_url', '') or '').strip()
    m = re.match(r"https?://[^/]+/(.+?)(?:\.git)?/?$", url)
    return m.group(1) if m else (getattr(task, 'repository_name', '') or '').strip()


def files_from_repo(user_id: int, task, github_token: Optional[str] = None, max_files: int = 300) -> List[Dict[str, Any]]:
    """
    Relit les fichiers du projet DEPUIS LE DÉPÔT GIT quand la copie enregistrée en base manque. [] si impossible.
    Le dépôt est la source de vérité : ce que l'IA a généré y est déjà enregistré.
    """
    try:
        import repo_editor
        platform = (task.platform or 'github').lower()
        full = _repo_full_name(task)
        if not full:
            return []
        gh, _tok, full, info = repo_editor._open_repo(platform, user_id, github_token, full)   # essaie chaque jeton
        full = info.get('full_name') or full
        branch = info.get('default_branch') or 'main'
        sha = gh.ensure_branch(full, branch, branch)
        entries = gh.tree(full, sha)
        texts = [e for e in entries if repo_editor._is_text_candidate(e)][:max_files]
        files = repo_editor._fetch(gh, full, texts)
        files += repo_editor._fetch_assets(gh, full, entries)
        return files
    except Exception as e:
        logger.warning(f"[ChatSite] relecture du dépôt impossible: {e}")
        return []


def task_has_files(task_id: int) -> bool:
    import forge_jobs
    loaded = forge_jobs.load(int(task_id)) or {}
    return bool(loaded.get('files'))


def start_repo_edit(app, user_id: int, prompt: str, last: Dict[str, Any], site_ctx: Dict[str, Any],
                    model_id: Optional[str], dynamic: bool = False) -> Tuple[Optional[int], Optional[str]]:
    """
    Modifie le projet (dépôt Git) créé plus tôt dans cette conversation, avec le moteur « Edit repository » :
    lecture du dépôt, réécriture des seuls fichiers concernés, tests, UN commit. Fonctionne pour un projet avec backend
    comme pour un site, même si la copie des fichiers en base n'existe plus.
    Retourne (task_id, None) ou (None, code_erreur) : 'not_found' | 'edit_busy' | 'no_git' | 'no_credits' | 'unavailable' | 'error:...'
    """
    from models import db, ForgeTask
    import forge_jobs
    from models_hosting import ForgeTaskState
    old = ForgeTask.query.filter_by(id=int(last.get('task_id') or 0), user_id=user_id).first()
    if old is None:
        return None, 'not_found'
    repo_full = _repo_full_name(old)
    if not repo_full:
        return None, 'no_files'
    try:
        import repo_assistant
        if repo_assistant.is_protected(repo_full):         # dépôt de la plateforme : jamais déduit de la conversation
            return None, 'protected'
    except Exception:
        pass
    platform = (old.platform or 'github').lower()
    _, session_token = _pick_platform(user_id, prompt, site_ctx, prefer=platform)
    token = session_token if platform == 'github' else None
    try:
        from payments_handlers import get_user_credits
        if get_user_credits(user_id) <= 0:
            return None, 'no_credits'
        running = (db.session.query(ForgeTask.id).join(ForgeTaskState, ForgeTaskState.task_id == ForgeTask.id)
                   .filter(ForgeTask.user_id == user_id, ForgeTaskState.kind == 'edit_repo',
                           ForgeTask.status.in_(['pending', 'processing'])).first())
        if running:
            return None, 'edit_busy'
        orig = forge_jobs.load(old.id) or {}
        static = bool((orig.get('params') or {}).get('static_site', last.get('kind') != 'project'))
        instructions = (prompt or '').strip()[:4000]
        if dynamic:
            # Transformation en site dynamique : le projet n'est plus un site statique (la carte proposera « Héberger » sur Render).
            static = False
            try:
                from site_editor_prompts import DYNAMIC_UPGRADE_RULES
                instructions = ((prompt or '').strip()[:1500] + '\n\n' + DYNAMIC_UPGRADE_RULES)[:7000]
            except Exception as rules_err:
                logger.warning(f"[ChatSite] règles de transformation indisponibles: {rules_err}")
        task = ForgeTask(user_id=user_id, platform=platform, repository_name=repo_full.split('/')[-1],
                         repository_url=old.repository_url, status='pending',
                         created_at=datetime.utcnow(), updated_at=datetime.utcnow())
        db.session.add(task)
        db.session.commit()
        forge_jobs.register(task.id, user_id, {
            'mode': 'edit_repo', 'platform': platform, 'repository': repo_full, 'branch': '',
            'instructions': instructions, 'model_id': model_id,
            'static_site': static, 'edit_of': old.id,
        }, hosting=False, kind='edit_repo')
        import repo_editor
        threading.Thread(target=repo_editor.run_repo_edit, args=(app, task.id, token),
                         daemon=True, name=f'chat-repo-edit-{task.id}').start()
        logger.info(f"[ChatSite] modification du dépôt {repo_full} lancée depuis le chat (tâche {task.id})")
        return task.id, None
    except Exception as e:
        logger.error(f"[ChatSite] modification du dépôt impossible: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return None, f'error:{e}'


def start_repo_edit_direct(app, user_id: int, instructions: str, repo: Dict[str, Any],
                           model_id: Optional[str]) -> Tuple[Optional[int], Optional[str]]:
    """Met à jour un dépôt Git DÉSIGNÉ (hors site créé dans la conversation) avec le moteur « Edit repository ».
    Retourne (task_id, None) ou (None, code_erreur) : 'edit_busy' | 'no_credits' | 'error:...'"""
    from models import db, ForgeTask
    import forge_jobs
    from models_hosting import ForgeTaskState
    try:
        from payments_handlers import get_user_credits
        if get_user_credits(user_id) <= 0:
            return None, 'no_credits'
        running = (db.session.query(ForgeTask.id).join(ForgeTaskState, ForgeTaskState.task_id == ForgeTask.id)
                   .filter(ForgeTask.user_id == user_id, ForgeTaskState.kind == 'edit_repo',
                           ForgeTask.status.in_(['pending', 'processing'])).first())
        if running:
            return None, 'edit_busy'
        full, platform = repo['full'], (repo.get('platform') or 'github').lower()
        task = ForgeTask(user_id=user_id, platform=platform, repository_name=full.split('/')[-1],
                         repository_url=repo.get('url'), status='pending',
                         created_at=datetime.utcnow(), updated_at=datetime.utcnow())
        db.session.add(task)
        db.session.commit()
        forge_jobs.register(task.id, user_id, {
            'mode': 'edit_repo', 'platform': platform, 'repository': full, 'branch': '',
            'instructions': (instructions or '').strip()[:7000], 'model_id': model_id,
            'static_site': False, 'edit_of': None,
        }, hosting=False, kind='edit_repo')
        import repo_editor
        threading.Thread(target=repo_editor.run_repo_edit, args=(app, task.id, None),
                         daemon=True, name=f'chat-repo-edit-{task.id}').start()
        logger.info(f"[ChatSite] mise à jour du dépôt {full} lancée depuis le chat (tâche {task.id})")
        return task.id, None
    except Exception as e:
        logger.error(f"[ChatSite] mise à jour du dépôt impossible: {e}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return None, f'error:{e}'


def _planner_ask(forge_engine):
    """Appel court (modèle rapide, 25 s max) qui rédige le cahier des charges. Retourne '' si aucun modèle ne répond."""
    def ask(messages):
        try:
            return forge_engine._call_via_model_catalog(
                messages, model_id=None, max_tokens=1800, timeout=25, error_out=[], require=None,
                max_continuations=0, fast_sites=True, total_budget=28, max_models=3) or ''
        except Exception as e:
            logger.warning(f"[ChatSite] cahier des charges: modèle indisponible ({e})")
            return ''
    return ask


def _forge_worker(app, forge_engine, task_id, prompt, platform, repo_param, access_token, project_context,
                  level, wants_hosting, model_id, provider, static, enhance) -> None:
    """
    Thread de la tâche. 1) le SYSTÈME transforme la demande en cahier des charges professionnel ;
    2) le moteur de génération reçoit ce cahier des charges + la demande d'origine.
    Si la rédaction échoue ou tarde, un gabarit déterministe prend le relais : la génération ne dépend jamais d'elle.
    """
    context = project_context
    if enhance:
        try:
            with app.app_context():
                import forge_jobs
                import prompt_enhancer
                forge_jobs.set_phase(task_id, 'generating', 'The AI is planning your project')
                res = prompt_enhancer.build_spec(prompt, enhance.get('mode') or 'static', enhance.get('needs') or [],
                                                 enhance.get('lang') or 'fr', _planner_ask(forge_engine), enhance.get('hint') or '')
                context = ((project_context + '\n\n') if project_context else '') + res['spec']
                logger.info(f"[ChatSite] tâche {task_id}: cahier des charges ({res['source']}, {len(res['spec'])} car.)")
        except Exception as e:
            logger.warning(f"[ChatSite] tâche {task_id}: cahier des charges ignoré ({e})")
    forge_engine.execute_forge_async(
        app, task_id, prompt, platform, repo_param, access_token,
        workspace=None, project_context=context, branch='main', generation_level=level, host_site=wants_hosting,
        model_id=model_id, provider=provider, static_site=static)    # site statique : le bouton « Héberger » le mettra en ligne


def start_task(app, user_id: int, prompt: str, history: List[Dict[str, str]], level: str, model_id: Optional[str],
               site_ctx: Dict[str, Any], static: bool = True,
               edit_of: Optional[int] = None, brief: str = '',
               passes: Optional[List[str]] = None,
               enhance: Optional[Dict[str, Any]] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Crée et lance la tâche (même moteur que POST /forge/generate).
      static  : True = site statique (hébergeable par le bouton) ; False = projet complet (application, API...).
      edit_of : id d'une tâche précédente -> MODIFICATION de ce site (mêmes fichiers, même dépôt Git).
    Retourne ({'task_id', 'wants_hosting', 'static'}, None) ou (None, code_erreur).
    Codes : 'no_git' | 'no_credits' | 'unavailable' | 'no_files' | 'error:<message>'
    """
    from models import db, ForgeTask
    from handlers import enforce_generation_level, get_forge_engine
    from hosting_intent import detect_hosting_intent, detect_provider
    import forge_jobs

    base = None
    if edit_of:
        old = ForgeTask.query.filter_by(id=int(edit_of), user_id=user_id).first()
        loaded = forge_jobs.load(int(edit_of)) or {}
        if old is not None and not loaded.get('files'):
            loaded['files'] = files_from_repo(user_id, old, site_ctx.get('access_token') if (site_ctx.get('user_platform') or '').lower() == 'github' else None) or None
        if old is None or not loaded.get('files'):
            return None, 'no_files'
        base = {'platform': old.platform, 'repo': (old.repository_name or '').strip(),
                'files': loaded['files'], 'name': loaded.get('project_name') or ''}
        static = True                                           # on ne modifie ici que des sites statiques

    platform, access_token = _pick_platform(user_id, prompt, site_ctx, prefer=(base or {}).get('platform'))
    if not platform:
        return None, 'no_git'

    from payments_handlers import get_user_credits
    if get_user_credits(user_id) <= 0:
        return None, 'no_credits'

    forge_engine = get_forge_engine()
    if not forge_engine:
        return None, 'unavailable'

    effective_level = enforce_generation_level(user_id, level or 'fast')
    # « crée et mets en ligne » : création + mise en ligne dans la MÊME demande, site statique OU projet avec backend
    # (le moteur répare le point d'entrée puis héberge le backend sur Render).
    wants_hosting = base is None and bool(detect_hosting_intent(prompt))
    provider = detect_provider(prompt) if wants_hosting else None
    if provider:
        try:
            from hosting_providers import available_providers
            if provider not in available_providers():
                provider = None
        except Exception:
            provider = None

    project_context = _conversation_context(history)
    if brief and not base:                                   # pile technique décidée par le planificateur
        project_context = (project_context + '\n' if project_context else '') + brief
    asked_name = '' if base else extract_requested_name(prompt)
    if asked_name:
        project_context = (project_context + ' ' if project_context else '') + (
            f"Nom du projet demandé par l'utilisateur : « {asked_name} » : utilise-le (minuscules et tirets) "
            f"dans la balise <<<PROJECT: ...>>>.")
    repo_param = 'temp'
    if base:
        # Modification : le dépôt existant est réutilisé tel quel (le moteur ne le renomme pas).
        if base['repo'] and base['repo'].lower() not in _GENERIC_REPOS:
            repo_param = base['repo']
        project_context = (
            "MODIFICATION D'UN SITE EXISTANT. Voici ses fichiers actuels. Applique UNIQUEMENT la modification demandée "
            "par l'utilisateur, ne change rien d'autre, et renvoie le projet COMPLET mis à jour (tous les fichiers, y "
            "compris ceux qui ne changent pas).\n"
            + (f"<<<PROJECT: {base['name']}>>>\n" if base['name'] else '')
            + _render_files_for_edit(base['files']))

    try:
        task = ForgeTask(user_id=user_id, platform=platform, repository_name=repo_param, status='pending',
                         created_at=datetime.utcnow(), updated_at=datetime.utcnow())
        db.session.add(task)
        db.session.commit()
        task_id = task.id
        try:
            forge_jobs.register(task_id, user_id, {
                'prompt': prompt, 'platform': platform, 'repository_name': repo_param,
                'project_context': project_context, 'branch': 'main', 'workspace': None,
                'generation_level': effective_level, 'host_site': wants_hosting, 'model_id': model_id,
                'provider': provider, 'static_site': bool(static), 'site_name': asked_name or '',
                'edit_of': int(edit_of) if edit_of else None,
                'passes': list(passes or []),
            }, hosting=wants_hosting)
        except Exception as e:
            logger.warning(f"[ChatSite] état durable non enregistré: {e}")

        thread = threading.Thread(
            target=_forge_worker,
            args=(app, forge_engine, task_id, prompt, platform, repo_param, access_token, project_context,
                  effective_level, wants_hosting, model_id, provider, bool(static),
                  (enhance if (enhance and base is None) else None)),
            daemon=True, name=f"chat-site-{task_id}",
        )
        thread.start()
        logger.info(f"[ChatSite] tâche {task_id} lancée depuis le chat (user {user_id}, statique={static}, "
                    f"modification={bool(base)}, hébergement={wants_hosting})")
        return {'task_id': task_id, 'wants_hosting': wants_hosting, 'static': bool(static)}, None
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


_CONNECT_OPTIONS = {
    'no_host': ['netlify', 'vercel', 'cloudflare', 'render', 'tiiny'],
    'need_github': ['github'],
    'no_git': ['github', 'gitlab', 'bitbucket'],
    'dynamic_needs_render': ['render'],
}
_CONNECT_NAMES = {'tiiny': 'TinyPages', 'render': 'Render', 'vercel': 'Vercel', 'netlify': 'Netlify', 'cloudflare': 'Cloudflare Pages',
                  'github': 'GitHub', 'gitlab': 'GitLab', 'bitbucket': 'Bitbucket'}


def connect_info(code: str) -> Optional[Dict[str, Any]]:
    """Plugins à connecter pour résoudre ce refus (None si le refus n'a rien à voir avec une connexion)."""
    slugs = _CONNECT_OPTIONS.get(code)
    if not slugs:
        return None
    return {'plugins': [{'slug': s, 'name': _CONNECT_NAMES.get(s, s), 'url': f'/plugins?connect={s}'} for s in slugs]}


def _refuse(code: str, lang: str, status: int, **detail) -> Dict[str, Any]:
    out = {'ok': False, 'code': code, 'status': status, 'error': _t(lang, code, **detail)}
    info = connect_info(code)
    if info:
        out['connect'] = info
    return out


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


def _hosting_worker(app, user_id: int, task_id: int, site_id: int, version: int, github_token: str, dynamic: bool = False) -> None:
    """Thread : déploie le site, teste l'adresse publique et alimente les étapes de la carte."""
    with app.app_context():
        import forge_jobs
        from models import db
        from models_hosting import HostedSite
        from hosting_service import _run_deploy, PROVIDER_LABELS
        heartbeat = forge_jobs.start_heartbeat(app, 'forge', task_id)       # prouve que le travail est vivant

        # Ce que le système fait PENDANT la mise en ligne : affiché sous l'étape « Putting it online » de la carte.
        _last = {'msg': '', 'at': 0.0}

        def report(message: str) -> None:
            now = time.time()
            if not message or message == _last['msg']:
                return
            if 'waiting for it to answer' in message and now - _last['at'] < 8:
                return                                      # le compteur d'attente : une écriture toutes les 8 s au plus
            _last['msg'], _last['at'] = message, now
            forge_jobs.step(task_id, 'host', 'now', message)

        try:
            _run_deploy(app, site_id, version, user_id, github_token, report=report)   # synchrone : déjà dans un thread
            try:
                db.session.rollback()                  # connexion éventuellement fermée pendant l'attente : on repart d'une neuve
            except Exception:
                pass
            db.session.expire_all()
            site = HostedSite.query.get(site_id)
            if site is not None and site.status == 'live' and site.public_url:
                forge_jobs.step(task_id, 'host', 'done',
                                f'Your site is online on {PROVIDER_LABELS.get(site.provider, site.provider)}')
                forge_jobs.step(task_id, 'live', 'now', 'Opening the public address')
                try:
                    if dynamic:                       # le test visuel des pages est prévu pour un site statique
                        forge_jobs.step(task_id, 'live', 'done', 'The backend answers')
                        raise RuntimeError('skip-static-live-check')
                    import forge_verifier
                    lv = forge_verifier.check_live(site.public_url)
                    forge_jobs.step(task_id, 'live', 'done' if lv['ok'] else 'failed',
                                    'The live site answers correctly' if lv['ok'] else '; '.join(lv['problems'])[:200])
                except Exception as le:
                    if str(le) != 'skip-static-live-check':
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
        # Cette tâche est une MODIFICATION d'un projet déjà réservé / hébergé : on réutilise CE site (même nom, même adresse)
        # au lieu d'en créer un second.
        adopted = False
        if site is None:
            prev = _hosted_site_in_chain(task_id, user_id)
            if prev is not None:
                site, adopted = prev, True
        if site is not None and site.status == 'live' and not adopted:
            return _accepted(task_id, user_id, lang)                       # déjà en ligne
        if site is not None and site.status in ('reserved', 'deploying'):
            ref = site.updated_at or site.created_at or datetime.utcnow()
            if (datetime.utcnow() - ref).total_seconds() < HOST_BUSY_STALE_S:
                if adopted:
                    return _refuse('edit_busy', lang, 409)                 # le site d'origine est déjà en cours de déploiement
                return _accepted(task_id, user_id, lang)                   # déjà en cours : pas de doublon

        with _hosting_lock:
            if task_id in _hosting_now:
                return _accepted(task_id, user_id, lang)
            _hosting_now.add(task_id)
            claimed = True

        loaded = forge_jobs.load(task_id) or {}
        raw_files = loaded.get('files')
        if not raw_files:                                                  # copie absente : on relit le dépôt Git
            raw_files = files_from_repo(user_id, task, github_token) or None
            if raw_files:
                try:
                    forge_jobs.checkpoint_files(task_id, raw_files, loaded.get('project_name'))   # on la rétablit
                except Exception as heal_err:
                    logger.warning(f"[ChatSite] copie des fichiers non rétablie: {heal_err}")
        if not raw_files:
            return _refuse('no_files', lang, 410)
        dynamic, plan = False, None
        try:
            files = clean_files(raw_files)
        except ValueError:
            # Pas de index.html : projet avec backend (Flask, FastAPI, Django, Node) ? Alors service web sur Render.
            try:
                import project_inspector
                files = clean_files(raw_files, require_index=False)
                plan = project_inspector.inspect_project(files)
            except ValueError:
                return _refuse('not_static', lang, 422)
            if not plan.get('ok'):
                # Projet créé sans point d'entrée : le système ajoute lui-même le fichier de démarrage manquant.
                fixed, fix_note = project_inspector.ensure_entrypoint(files)
                if fix_note:
                    files = fixed
                    plan = project_inspector.inspect_project(files)
                    try:
                        forge_jobs.checkpoint_files(task_id, files, loaded.get('project_name'))
                    except Exception as heal_err:
                        logger.warning(f"[ChatSite] fichiers réparés non enregistrés: {heal_err}")
                    logger.info(f"[ChatSite] tâche {task_id}: point d'entrée réparé avant l'hébergement ({fix_note})")
            if not plan.get('ok'):
                return _refuse('backend_unsupported', lang, 422, reason=plan.get('reason') or '')
            dynamic = True

        params = loaded.get('params') or {}
        connected = connected_providers(user_id)
        if dynamic:                                                        # un backend ne tourne que sur Render
            if 'render' not in connected:
                return _refuse('dynamic_needs_render', lang, 400)
            chosen = 'render'
        else:
            wanted = (provider or params.get('provider') or '').strip().lower()
            if adopted and not provider and site is not None and site.provider in connected:
                wanted = site.provider                                     # même fournisseur = même adresse
            chosen = wanted if wanted in connected else (connected[0] if connected else None)
        if not chosen:
            return _refuse('no_host', lang, 400)
        token = resolve_github_token(user_id, github_token)
        if chosen == 'render' and not token:
            return _refuse('need_github', lang, 400)

        # ---- le nom : celui demandé, sinon celui donné par l'IA, sinon le nom du dépôt ----
        name_hint = (name or params.get('site_name') or loaded.get('project_name') or task.repository_name or 'site')
        if site is not None:                                               # réessai / mise à jour : même site, même nom
            if site.provider != chosen:
                site.provider, site.provider_service_id, site.provider_project_name = chosen, None, None
                site.repo_full_name, site.public_url = None, None
            site.status, site.error_message = 'reserved', None
            if adopted:
                site.forge_task_id = task_id                               # la carte de cette modification suit ce site
            db.session.commit()
        else:
            site = reserve_available_name(user_id, name_hint, chosen)
            if not site:
                return _refuse('no_name', lang, 503)
            site.forge_task_id = task_id
            db.session.commit()

        note = 'Hébergement depuis la carte du chat'
        if dynamic:                                                        # résumé SANS secret : variables à renseigner
            import project_inspector
            note = _dynamic_note(project_inspector.env_summary(plan))
        ver = save_version(site, files, note=note)

        # ---- état visible + durable, PUIS le thread (la carte passe tout de suite en « mise en ligne ») ----
        label = PROVIDER_LABELS.get(chosen, chosen)
        _mark_hosting_durable(task_id)
        forge_jobs.step(task_id, 'host', 'now', (f'Creating your backend on {label} and starting it (3 to 10 min)' if dynamic else
                        f'Creating your site on {label} and building it' +
                        (' (1 to 3 min)' if chosen == 'render' else ' (a few seconds)')))
        forge_jobs.step(task_id, 'live', 'todo', '')
        threading.Thread(target=_hosting_worker, args=(app, user_id, task_id, site.id, ver.version, token, dynamic),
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
# 6. MODIFICATION D'UN SITE EN LIGNE (même système que « Update with AI » de la page des sites)
# ============================================================
def _edit_state(d: Dict[str, Any], site: Dict[str, Any], site_id: int, task_id: Optional[int]) -> Tuple[Dict[str, Any], bool]:
    """État de la carte pour une modification (fonction pure). d = SiteEditJob.to_dict(), site = HostedSite.to_dict()."""
    status = d.get('status')
    final = status in ('done', 'failed')
    steps = [dict(x) for x in (d.get('steps') or [])]
    if status == 'failed':
        for x in steps:
            if x.get('state') == 'now':
                x['state'] = 'failed'
    state = {
        'task_id': task_id, 'site_id': site_id, 'edit_job_id': d.get('id'), 'kind': 'edit',
        'status': 'live' if status == 'done' else ('failed' if status == 'failed' else 'running'),
        'stage': None if final else 'writing', 'hosting': True, 'steps': steps,
        'url': (site or {}).get('public_url') or '', 'name': (site or {}).get('name') or '', 'repo_url': '',
        'error': (d.get('error') or '') if status == 'failed' else '', 'summary': d.get('summary') or '',
        'can_host': False, 'host_failed': False, 'final': final,
        'poll_url': f"/api/chat/edit-job/{d.get('id')}",
    }
    return state, final


def _dynamic_fields(site) -> Dict[str, Any]:
    """Site avec backend hébergé sur Render : variables à renseigner + lien du tableau de bord (même format que la création)."""
    try:
        if site is None or site.provider != 'render' or not site.provider_service_id:
            return {}
        from models_hosting import SiteVersion
        ver = SiteVersion.query.filter_by(site_id=site.id, version=site.current_version).first()
        note = (getattr(ver, 'note', '') or '') if ver else ''
        if note.startswith('dynamic:'):
            info = json.loads(note[len('dynamic:'):])
            return {'dynamic': True, 'env_required': info.get('env_required') or [],
                    'dashboard_url': f"https://dashboard.render.com/web/{site.provider_service_id}"}
    except Exception as e:
        logger.debug(f"[ChatSite] infos dynamiques de la modification indisponibles: {e}")
    return {}


def snapshot_edit(job_id: int, user_id: int) -> Optional[Tuple[Dict[str, Any], bool]]:
    """Lit la modification en base -> (état de la carte, final). None si elle n'existe pas / n'est pas à l'utilisateur."""
    from models import db
    try:
        from models_hosting import HostedSite, SiteEditJob
        db.session.expire_all()
        job = SiteEditJob.query.filter_by(id=job_id, user_id=user_id).first()
        if not job:
            return None
        site = HostedSite.query.get(job.site_id)
        d = job.to_dict()
        ref = job.updated_at or job.created_at
        if d.get('status') == 'running' and ref and (datetime.utcnow() - ref).total_seconds() > EDIT_STALE_S:
            d['status'], d['error'] = 'failed', "The update was interrupted. Your site was not modified."
        state, final = _edit_state(d, site.to_dict() if site else {}, job.site_id, getattr(site, 'forge_task_id', None))
        if final and state.get('status') == 'live':
            state.update(_dynamic_fields(site))
        return state, final
    except Exception as e:
        logger.warning(f"[ChatSite] snapshot modification impossible: {e}")
        return None


def edit_final_text(state: Dict[str, Any], lang: str) -> str:
    if state.get('status') == 'failed':
        err = re.sub(r'\s+', ' ', str(state.get('error') or '')).strip()[:300]
        return _t(lang, 'edit_failed', error=err)
    text = _t(lang, 'edit_done', url=state.get('url') or '')
    summary = re.sub(r'\s+', ' ', str(state.get('summary') or '')).strip()[:500]
    return text + (('\n\n' + summary) if summary else '')


def _mark_edit_seen(job_id: int, user_id: int) -> None:
    try:
        from models import db
        from models_hosting import SiteEditJob
        SiteEditJob.query.filter_by(id=job_id, user_id=user_id).update({'seen': True})
        db.session.commit()
    except Exception as e:
        logger.debug(f"[ChatSite] mark_edit_seen: {e}")


# ============================================================
# 7. FLUX D'ÉVÉNEMENTS POUR LE CHAT
# ============================================================
def _state_key(state: Dict[str, Any]) -> str:
    return repr((state.get('status'), state.get('stage'), state.get('url'), state.get('error'),
                 [(x.get('key'), x.get('state'), x.get('detail')) for x in state.get('steps', [])]))


def _follow(snap_fn, text_fn, seen_fn, lang: str, cancel: Optional[threading.Event]) -> Generator[Dict[str, Any], None, None]:
    """Émet l'état de la carte à chaque changement puis le texte final. snap_fn() -> (état, final) | None."""
    last_key = None
    t0 = time.time()
    while True:
        snap = snap_fn()
        if snap:
            state, final = snap
            key = _state_key(state)
            if key != last_key:
                last_key = key
                yield {'type': 'site', 'site': state, 'final': final}
            if final:
                seen_fn()
                yield {'type': 'text', 'text': text_fn(state)}
                return
        if cancel is not None and cancel.is_set():
            return                                       # l'utilisateur a quitté : la tâche continue sur le serveur
        if time.time() - t0 > MAX_WAIT_S:
            yield {'type': 'text', 'text': _t(lang, 'too_long')}
            return
        time.sleep(POLL_EVERY_S)


def _github_token(site_ctx: Dict[str, Any]) -> Optional[str]:
    return site_ctx.get('access_token') if (site_ctx.get('user_platform') or '').lower() == 'github' else None


def _hosted_site_for_card(last: Dict[str, Any], user_id: int):
    """Site hébergé de la dernière carte de la conversation : par tâche, sinon par identifiant de site (carte de modification)."""
    site = _hosted_site_for_task((last or {}).get('task_id'), user_id)
    if site is None and (last or {}).get('site_id'):
        try:
            from models_hosting import HostedSite
            site = HostedSite.query.filter_by(id=int(last['site_id']), user_id=user_id).first()
        except Exception as e:
            logger.warning(f"[ChatSite] site hébergé introuvable (id): {e}")
    return site


def _hosted_site_in_chain(task_id: int, user_id: int):
    """Site déjà hébergé pour une tâche ANTÉRIEURE de la même chaîne de modifications (edit_of -> edit_of ...).
    Sert à garder la MÊME adresse : une modification ne crée jamais un second site."""
    try:
        import forge_jobs
        from models_hosting import HostedSite
        seen, cur = set(), int(task_id)
        for _ in range(12):
            if cur in seen:
                break
            seen.add(cur)
            params = (forge_jobs.load(cur) or {}).get('params') or {}
            parent = params.get('edit_of')
            if not parent:
                return None
            parent = int(parent)
            site = (HostedSite.query.filter_by(forge_task_id=parent, user_id=user_id)
                    .order_by(HostedSite.id.desc()).first())
            if site is not None:
                return site
            cur = parent
    except Exception as e:
        logger.warning(f"[ChatSite] chaîne de modifications illisible: {e}")
    return None


def _hosted_site_for_task(task_id: Optional[int], user_id: int):
    if not task_id:
        return None
    try:
        from models_hosting import HostedSite
        return (HostedSite.query.filter_by(forge_task_id=int(task_id), user_id=user_id)
                .order_by(HostedSite.id.desc()).first())
    except Exception as e:
        logger.warning(f"[ChatSite] site hébergé introuvable: {e}")
        return None


def _run_host_followup(app, user_id: int, prompt: str, lang: str, site_ctx: Dict[str, Any], last: Dict[str, Any],
                       origin: str, cancel) -> Generator[Dict[str, Any], None, None]:
    """« héberge-le » écrit dans le chat : exactement le bouton vert « Héberger » (le système agit, pas le modèle)."""
    task_id = last.get('task_id')
    if not task_id:
        yield {'type': 'text', 'text': _t(lang, 'not_found')}
        return
    task_id = int(task_id)
    try:
        from hosting_intent import detect_provider
        provider = detect_provider(prompt) or None
    except Exception:
        provider = None
    res = start_hosting(app, user_id, task_id, lang=lang, github_token=_github_token(site_ctx), provider=provider)
    if not res.get('ok'):
        yield {'type': 'text', 'text': res.get('error') or _t(lang, 'unavailable')}
        return
    yield {'type': 'text', 'text': _t(lang, 'start_host_followup') + '\n\n'}
    yield from _follow(lambda: snapshot(task_id, user_id), lambda st: final_text(st, lang, origin),
                       lambda: _mark_seen(task_id, user_id), lang, cancel)


def _run_hosted_edit(app, user_id: int, prompt: str, lang: str, model_id: Optional[str], site_ctx: Dict[str, Any],
                     site, cancel) -> Generator[Dict[str, Any], None, None]:
    """Modification d'un site DÉJÀ EN LIGNE : nouvelle version testée, puis remplacement du site (site_editor)."""
    from models_hosting import SiteEditJob
    from hosting_service import resolve_github_token
    try:
        from payments_handlers import get_user_credits
        if get_user_credits(user_id) <= 0:
            yield {'type': 'text', 'text': _t(lang, 'no_credits')}
            return
    except Exception as e:
        logger.warning(f"[ChatSite] crédits non vérifiés: {e}")
    token = resolve_github_token(user_id, _github_token(site_ctx))
    if site.provider == 'render' and not token:
        yield {'type': 'text', 'text': _t(lang, 'need_github')}
        return
    busy = SiteEditJob.query.filter_by(site_id=site.id, status='running').order_by(SiteEditJob.id.desc()).first()
    if busy is not None:
        ref = busy.updated_at or busy.created_at or datetime.utcnow()
        if (datetime.utcnow() - ref).total_seconds() < EDIT_STALE_S:
            yield {'type': 'text', 'text': _t(lang, 'edit_busy')}
            return
    from site_editor import start_edit
    job = start_edit(app, site.id, user_id, prompt, token, model_id)
    yield {'type': 'text', 'text': _t(lang, 'start_edit') + '\n\n'}
    yield from _follow(lambda: snapshot_edit(job.id, user_id), lambda st: edit_final_text(st, lang),
                       lambda: _mark_edit_seen(job.id, user_id), lang, cancel)


def run_project_request(app, user_id: int, prompt: str, history: List[Dict[str, str]], lang: str, level: str,
                        model_id: Optional[str], site_ctx: Dict[str, Any], decision: Dict[str, Any],
                        cancel: Optional[threading.Event] = None) -> Generator[Dict[str, Any], None, None]:
    """
    Le chat utilise le système de génération de projet : créer (site statique ou projet), modifier (site déjà créé
    dans cette conversation) ou mettre en ligne (« héberge-le »). Émet l'état de la carte jusqu'au résultat final.
    """
    origin = (site_ctx.get('origin') or '').rstrip('/')
    kind = decision.get('kind')
    last = site_ctx.get('last_site') or {}

    if kind == 'host':
        yield from _run_host_followup(app, user_id, prompt, lang, site_ctx, last, origin, cancel)
        return

    if kind == 'edit_repo_confirm':
        repo = decision.get('repo') or {}
        ask = (f"Veux-tu que je mette à jour le dépôt **{repo.get('full')}** avec cette demande : « {decision.get('prompt', '')[:300]} » ?\n\n"
               f"Cela créera un commit dans ce dépôt. Réponds **oui** pour lancer la mise à jour, ou précise le nom du dépôt à modifier."
               if lang == 'fr' else
               f"Do you want me to update the repository **{repo.get('full')}** with this request: “{decision.get('prompt', '')[:300]}”?\n\n"
               f"This will create a commit in that repository. Reply **yes** to start, or tell me which repository to change.")
        if decision.get('protected'):
            ask = ((f"⚠️ **{repo.get('full')}** est le dépôt de la plateforme Mindus elle-même : un commit dedans la redéploie sur Render. "
                    if lang == 'fr' else
                    f"⚠️ **{repo.get('full')}** is the Mindus platform's own repository: a commit there redeploys it on Render. ") + ask)
        yield {'type': 'text', 'text': ask}
        return

    if kind == 'cancel_edit':
        try:
            import repo_editor
            res = repo_editor.cancel_edit(user_id)
        except Exception as e:
            logger.warning(f"[ChatSite] arrêt impossible: {e}")
            res = {'stopped': [], 'too_late': [], 'none': True}
        if res['stopped']:
            msg = ("✅ Mise à jour arrêtée. **Rien n'a été modifié** dans ton dépôt." if lang == 'fr'
                   else "✅ Update stopped. **Nothing was changed** in your repository.")
        elif res['too_late']:
            msg = ("Trop tard : le commit était déjà écrit dans le dépôt. Tu peux l'annuler sur GitHub (Commits → Revert)." if lang == 'fr'
                   else "Too late: the commit was already written. You can undo it on GitHub (Commits → Revert).")
        else:
            msg = "Aucune mise à jour de dépôt n'est en cours." if lang == 'fr' else "No repository update is running."
        yield {'type': 'text', 'text': msg}
        return

    if kind == 'edit_repo':
        repo = decision.get('repo') or {}
        new_id, rerr = start_repo_edit_direct(app, user_id, prompt, repo, model_id)
        if not new_id:
            code = (rerr or 'unavailable').split(':', 1)[0]
            known = ('no_credits', 'edit_busy')
            yield {'type': 'text', 'text': _t(lang, code) if code in known else _t(lang, 'failed', error=(rerr or '')[6:300])}
            return
        yield {'type': 'text', 'text': f"Mise à jour du dépôt **{repo.get('full')}** en cours…\n\n" if lang == 'fr'
               else f"Updating repository **{repo.get('full')}**…\n\n"}
        yield from _follow(lambda: snapshot(new_id, user_id), lambda st: final_text(st, lang, origin),
                           lambda: _mark_seen(new_id, user_id), lang, cancel)
        return

    edit_of = None
    if kind == 'edit':
        # MISE À JOUR : jamais un nouveau projet. Site déjà en ligne -> même service, MÊME adresse (voir _run_hosted_edit).
        site = _hosted_site_for_card(last, user_id)
        if site is not None and site.status == 'live':
            yield from _run_hosted_edit(app, user_id, prompt, lang, model_id, site_ctx, site, cancel)
            return
        try:
            from request_planner import wants_backend_upgrade
            wants_dynamic = bool(wants_backend_upgrade(prompt)) and last.get('kind') != 'project'
        except Exception:
            wants_dynamic = False
        # Projet avec backend, transformation en site dynamique, ou copie des fichiers absente de la base :
        # on modifie le DÉPÔT Git (source de vérité). La carte propose ensuite « Héberger » (même nom si déjà réservé).
        if last.get('task_id') and (last.get('kind') == 'project' or wants_dynamic or not task_has_files(last['task_id'])):
            new_id, rerr = start_repo_edit(app, user_id, prompt, last, site_ctx, model_id, dynamic=wants_dynamic)
            if not new_id:
                code = (rerr or 'unavailable').split(':', 1)[0]
                known = ('no_git', 'no_credits', 'unavailable', 'no_files', 'edit_busy', 'not_found')
                if code == 'protected':
                    yield {'type': 'text', 'text': (
                        "Je n'ai rien modifié : le projet de cette conversation est le dépôt de la plateforme Mindus elle-même. "
                        "Pour le modifier, écris son nom ou son adresse dans ta demande et je te demanderai confirmation."
                        if lang == 'fr' else
                        "I changed nothing: the project in this conversation is the Mindus platform's own repository. "
                        "To change it, write its name or address in your request and I will ask you to confirm.")}
                    return
                yield {'type': 'text', 'text': _t(lang, code) if code in known else _t(lang, 'failed', error=(rerr or '')[6:300])}
                return
            try:
                from models import ForgeTask
                _t_new = ForgeTask.query.get(new_id)
                _target = _repo_full_name(_t_new) if _t_new else ''
            except Exception:
                _target = ''
            yield {'type': 'text', 'text': _t(lang, 'start_edit') + (f" (**{_target}**)" if _target else '') + '\n\n'}
            yield from _follow(lambda: snapshot(new_id, user_id), lambda st: final_text(st, lang, origin),
                               lambda: _mark_seen(new_id, user_id), lang, cancel)
            return
        edit_of = last.get('task_id')       # pas encore en ligne : on régénère à partir du code actuel, dans le même dépôt

    static = bool(decision.get('static', True))
    brief, passes, enhance = '', None, None
    if kind == 'create':
        try:
            import request_planner as rp
            extra = [(site_ctx.get('user_platform') or '').lower()] if site_ctx.get('user_platform') else []
            # Choix explicite « statique » dans les derniers messages : prioritaire sur le plan et sur la reformulation de l'IA
            # (on lit les VRAIS mots de l'utilisateur, pas la reformulation de l'IA qui peut oublier « statique »)
            _users = [(h.get('content') or '') for h in (history or []) if h.get('role') == 'user'][-4:]
            _current = (site_ctx.get('user_prompt') or prompt or '')
            locked = bool(decision.get('mode_locked'))         # type (site statique / application) décidé par l'IA : on ne le recalcule pas
            _choice = None if locked else rp.static_choice(_users + [_current])
            if decision.get('static') and decision.get('static_explicit'):
                _choice = True
            if _choice is True and not rp.explicit_static(prompt) and 'STATIQUE' not in prompt:
                prompt = (prompt.rstrip() + " (Site STATIQUE : HTML, CSS et JavaScript uniquement, sans backend.)")[:4000]
            plan = rp.plan_request(prompt, connected=rp.connected_slugs(user_id, extra), lang=lang,
                                   force_mode=(('static' if static else 'project') if locked else None))
            if plan['mode'] in ('static', 'project'):
                static = plan['mode'] == 'static'
                brief, passes = plan.get('brief') or '', plan.get('passes')
                hint = ', '.join(dict.fromkeys((plan.get('satisfied') or {}).values()))
                enhance = {'mode': plan['mode'], 'needs': plan.get('needs') or [], 'lang': lang, 'hint': hint}
            guide = rp.guide_text(plan, lang)
            if guide:
                yield {'type': 'text', 'text': guide + '\n\n'}
        except Exception as plan_err:
            logger.warning(f"[ChatSite] plan de la demande indisponible: {plan_err}")
    started, err = start_task(app, user_id, prompt, history, level, model_id, site_ctx, static=static, edit_of=edit_of,
                              brief=brief, passes=passes, enhance=enhance)
    if not started:
        code = (err or 'unavailable').split(':', 1)[0]
        known = ('no_git', 'no_credits', 'unavailable', 'no_files')
        message = _t(lang, code) if code in known else _t(lang, 'failed', error=(err or '')[6:300])
        yield {'type': 'text', 'text': message}
        return

    task_id, wants_hosting = started['task_id'], started['wants_hosting']
    if edit_of:
        start_key = 'start_edit'
    elif not static:
        start_key = 'start_project'
    else:
        start_key = 'start_host' if wants_hosting else 'start'
    yield {'type': 'text', 'text': _t(lang, start_key) + '\n\n'}
    yield from _follow(lambda: snapshot(task_id, user_id, wants_hosting), lambda st: final_text(st, lang, origin),
                       lambda: _mark_seen(task_id, user_id), lang, cancel)


def run_site_job(app, user_id: int, prompt: str, history: List[Dict[str, str]], lang: str, level: str,
                 model_id: Optional[str], site_ctx: Dict[str, Any],
                 cancel: Optional[threading.Event] = None) -> Generator[Dict[str, Any], None, None]:
    """Compatibilité : création d'un site statique (ancien point d'entrée)."""
    yield from run_project_request(app, user_id, prompt, history, lang, level, model_id, site_ctx,
                                   {'kind': 'create', 'static': True}, cancel)


def _mark_seen(task_id: int, user_id: int) -> None:
    """Le résultat a été montré dans le chat : la page « Deploy a website » ne le re-propose pas."""
    try:
        import forge_jobs
        forge_jobs.mark_seen(task_id, user_id)
    except Exception as e:
        logger.debug(f"[ChatSite] mark_seen: {e}")

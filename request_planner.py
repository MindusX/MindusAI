"""
request_planner.py
==================
Cerveau de décision du chat Mindus Forge. Il lit la demande de l'utilisateur et répond à 3 questions :

  1. OÙ va le code ?
       'chat'    -> le code est écrit dans la conversation (jamais poussé dans un dépôt Git)
       'static'  -> site statique (HTML/CSS/JS) : carte + dépôt Git + bouton « Héberger »
       'project' -> projet avec backend (base de données, comptes, paiement, dashboard...) : carte + dépôt Git
  2. De QUOI a besoin le projet ? (base de données, comptes, paiement, e-mail, SMS, stockage, IA...)
  3. Que MANQUE-T-IL côté plugins de l'utilisateur ? -> texte de guidage avec liens directs /plugins?connect=<slug>

Fonctions pures (testables sans base de données) ; seule `connected_slugs()` lit la base.
"""

import logging
import os
import re
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

# ============================================================
# 1. CODE DANS LE CHAT ou PROJET DANS UN DÉPÔT ?
# ============================================================
# L'utilisateur demande explicitement de NE PAS toucher à un dépôt.
_NO_REPO = re.compile(
    r"(?i)(sans\s+(?:d[ée]p[ôo]t|repo\b|repository|github|gitlab|bitbucket|push|pousser|projet)|"
    r"(?:ne|n')\s*(?:le\s+|la\s+|l')?\s*(?:push\w*|pouss\w*|envoie\w*|enregistre\w*)\s+pas|pas\s+de\s+(?:d[ée]p[ôo]t|repo\b|push)|"
    r"without\s+(?:a\s+)?(?:repo\b|repository|github|gitlab|bitbucket|pushing|push)|don'?t\s+(?:push|commit|save\s+it\s+to)|"
    r"sin\s+(?:repositorio|repo\b|github|push))")

# L'utilisateur demande explicitement un dépôt / un projet Git.
_REPO_ASK = re.compile(
    r"(?i)(dans\s+(?:mon|un|le|ton|mes)\s+(?:d[ée]p[ôo]t|repo\b|repository|github|gitlab|bitbucket)|"
    r"(?:sur|vers|to|on|en)\s+(?:github|gitlab|bitbucket)\b|\b(?:push|pousse\w*|commit\w*)\b|"
    r"(?:cr[ée]+\w*|create|make|crea\w*)\s+(?:un\s+|a\s+|el\s+)?(?:nouveau\s+|new\s+|nuevo\s+)?(?:d[ée]p[ôo]t|repo\b|repository|repositorio)|"
    r"\b(?:d[ée]p[ôo]t|repository|repositorio)\b)")

# L'utilisateur veut VOIR / RECEVOIR du code dans la conversation.
_CODE_IN_CHAT = re.compile(
    r"(?i)(?:"
    r"(?:donne|donnes|[ée]cris|[ée]crire|montre|montrer|affiche|afficher|fournis|envoie|g[ée]n[èe]re|fais|faire|"
    r"give|write|show|print|send|generate|d[aá]me|dame|escribe|muestra|genera)"
    r"(?:[- ]?(?:moi|nous|me|us))?\s+(?:juste\s+|seulement\s+|only\s+|just\s+|simplement\s+)?"
    r"(?:(?:le|la|les|un|une|du|des|ce|cette|the|a|an|some|this|el|la|los|un|una)\s+)?"
    r"(?:(?:petit|petite|simple|complet|compl[èe]te|full|complete|short|small)\s+)?"
    r"(?:code|codes|script|snippet|fonction|function|composant|component|classe|class|fichier|file)\b"
    r"|\b(?:juste|seulement|uniquement|just|only|solo)\s+(?:le\s+|the\s+|el\s+)?(?:code|snippet)\b"
    r"|\b(?:dans|in)\s+(?:le|la|l['’]|the)\s*(?:chat|conversation|interface|discussion)\b"
    r"|\bici\s+m[êe]me\b|\bright\s+here\b|\ben\s+el\s+chat\b"
    r")")

# Sujets « code seul » même sans verbe explicite : « un script python pour trier une liste ».
_SNIPPET_NOUN = re.compile(
    r"(?i)\b(script|snippet|fonction|function|regex|requ[êe]te\s+sql|sql\s+query|algorithme|algorithm|"
    r"classe|class|composant|component|hook|commande|command|one-?liner|bout\s+de\s+code)\b")


def wants_code_in_chat(prompt: str) -> bool:
    """
    True si l'utilisateur veut du code ÉCRIT DANS LA CONVERSATION (aucun dépôt touché).
    Règles, par priorité :
      1. « sans dépôt / ne le push pas »                       -> chat
      2. dépôt demandé explicitement (« sur GitHub », « push ») -> pas chat (projet dans le dépôt)
      3. « donne-moi le code », « dans le chat », « juste le code » -> chat
    """
    text = (prompt or '').strip()
    if not text:
        return False
    if _NO_REPO.search(text):
        return True
    if _REPO_ASK.search(text):
        return False
    if _CODE_IN_CHAT.search(text):
        return True
    return False


# ============================================================
# 2. BESOINS DU PROJET (capacités)
# ============================================================
# capacité -> (regex de détection, exige un BACKEND ?)
_CAPS: Dict[str, Any] = {
    'database': (re.compile(
        r"(?i)\b(base\s+de\s+donn[ée]es|database|bdd|\bsql\b|postgres(?:ql)?|mysql|mongo(?:db)?|sqlite|supabase|neon|"
        r"stock(?:er|age)\s+(?:les\s+)?donn[ée]es|enregistr\w+\s+(?:les\s+)?(?:utilisateurs|commandes|donn[ée]es|clients|r[ée]servations)|"
        r"base\s+de\s+datos|persist\w+)\b"), True),
    'auth': (re.compile(
        r"(?i)\b(login|log\s*in|connexion\s+(?:des\s+)?utilisateurs?|inscription|sign\s*(?:in|up)|s['’]inscrire|authentification|"
        r"authentication|comptes?\s+utilisateurs?|user\s+accounts?|mot\s+de\s+passe|password|register|espace\s+membre|member\s+area|"
        r"inicio\s+de\s+sesi[óo]n|registro)\b"), True),
    'admin': (re.compile(
        r"(?i)\b(dashboard|tableau\s+de\s+bord|back-?office|panneau\s+d['’]admin\w*|admin(?:istration)?\s+panel|espace\s+admin|"
        r"panel\s+de\s+administraci[óo]n|crm|erp|saas)\b"), True),
    'payments': (re.compile(
        r"(?i)\b(paiements?|payer|payment|stripe|paypal|checkout|abonnements?|subscriptions?|panier|cart|e-?commerce|"
        r"boutique\s+en\s+ligne|online\s+(?:store|shop)|pago|tienda\s+en\s+l[íi]nea)\b"), True),
    'email': (re.compile(
        r"(?i)\b(e-?mails?|mails?|newsletter|gmail|smtp|sendgrid|resend|mailgun|outlook|correo)\b"), True),
    'sms': (re.compile(r"(?i)\b(sms|whatsapp|twilio|telegram|notifications?\s+push)\b"), True),
    'storage': (re.compile(
        r"(?i)\b(upload\w*|t[ée]l[ée]vers\w+|stockage\s+(?:de\s+)?(?:fichiers|images|photos|vid[ée]os)|file\s+storage|"
        r"cloudinary|s3|r2|images?\s+des\s+utilisateurs|photos?\s+de\s+profil|avatar\s+upload)\b"), True),
    'ai': (re.compile(
        r"(?i)\b(chatbot|chat\s*bot|assistant\s+ia|ai\s+assistant|intelligence\s+artificielle|openai|gpt|llm|groq|gemini|"
        r"claude|mistral|g[ée]n[ée]ration\s+d['’]images?\s+par\s+ia)\b"), True),
    'calendar': (re.compile(
        r"(?i)\b(calendrier|calendar|rendez-?vous|appointments?|bookings?|r[ée]servations?|google\s+calendar|agenda)\b"), True),
    'realtime': (re.compile(
        r"(?i)\b(temps\s+r[ée]el|real-?time|websockets?|chat\s+en\s+direct|live\s+chat|notifications?\s+en\s+direct)\b"), True),
    'analytics': (re.compile(r"(?i)\b(analytics|statistiques\s+de\s+visites?|suivi\s+des\s+visiteurs|tracking|sentry|posthog)\b"), False),
    'backend': (re.compile(
        r"(?i)\b(backend|back-end|api\s+rest|api\b|serveur|server-side|flask|django|fastapi|express|node(?:\.?js)?|laravel|"
        r"symfony|php|spring|rails)\b"), True),
}

# capacité -> plugins (slugs du catalogue) qui la satisfont, du plus recommandé au moins recommandé
CAP_PROVIDERS: Dict[str, List[str]] = {
    'database':  ['neon', 'supabase', 'postgres', 'mongodb', 'turso', 'upstash', 'airtable', 'firebase'],
    'auth':      ['supabase', 'clerk', 'auth0', 'firebase'],
    'admin':     ['neon', 'supabase', 'postgres', 'mongodb'],
    'payments':  ['stripe', 'paypal'],
    'email':     ['gmail', 'resend', 'sendgrid', 'mailgun', 'outlook'],
    'sms':       ['twilio', 'telegram'],
    'storage':   ['cloudinary', 'r2', 'aws', 'supabase'],
    'ai':        ['groq', 'gemini', 'openai', 'anthropic'],
    'calendar':  ['google_calendar'],
    'realtime':  ['supabase', 'firebase', 'upstash'],
    'analytics': ['posthog', 'sentry'],
}
# La capacité « backend » ne demande aucun plugin : elle décide seulement que le projet n'est pas statique.

CAP_LABELS = {
    'fr': {'database': 'une base de données', 'auth': 'les comptes utilisateurs', 'admin': 'un tableau de bord (données)',
           'payments': 'les paiements', 'email': "l'envoi d'e-mails", 'sms': "l'envoi de SMS / messages",
           'storage': 'le stockage de fichiers', 'ai': "l'intelligence artificielle", 'calendar': 'le calendrier / les rendez-vous',
           'realtime': 'le temps réel', 'analytics': 'les statistiques', 'backend': 'un backend'},
    'en': {'database': 'a database', 'auth': 'user accounts', 'admin': 'a dashboard (data)', 'payments': 'payments',
           'email': 'sending emails', 'sms': 'SMS / messaging', 'storage': 'file storage', 'ai': 'AI',
           'calendar': 'calendar / bookings', 'realtime': 'real time', 'analytics': 'analytics', 'backend': 'a backend'},
    'es': {'database': 'una base de datos', 'auth': 'las cuentas de usuario', 'admin': 'un panel (datos)', 'payments': 'los pagos',
           'email': 'el envío de correos', 'sms': 'SMS / mensajes', 'storage': 'el almacenamiento de archivos', 'ai': 'la IA',
           'calendar': 'el calendario / reservas', 'realtime': 'el tiempo real', 'analytics': 'las estadísticas', 'backend': 'un backend'},
}

PLUGIN_NAMES = {
    'neon': 'Neon', 'supabase': 'Supabase', 'postgres': 'PostgreSQL', 'mongodb': 'MongoDB', 'turso': 'Turso',
    'upstash': 'Upstash Redis', 'airtable': 'Airtable', 'firebase': 'Firebase', 'clerk': 'Clerk', 'auth0': 'Auth0',
    'stripe': 'Stripe', 'paypal': 'PayPal', 'gmail': 'Gmail', 'resend': 'Resend', 'sendgrid': 'SendGrid',
    'mailgun': 'Mailgun', 'outlook': 'Outlook', 'twilio': 'Twilio', 'telegram': 'Telegram', 'cloudinary': 'Cloudinary',
    'r2': 'Cloudflare R2', 'aws': 'AWS', 'groq': 'Groq', 'gemini': 'Gemini', 'openai': 'OpenAI', 'anthropic': 'Anthropic',
    'google_calendar': 'Google Calendar', 'posthog': 'PostHog', 'sentry': 'Sentry',
    'render': 'Render', 'vercel': 'Vercel', 'netlify': 'Netlify', 'cloudflare': 'Cloudflare Pages', 'railway': 'Railway',
    'flyio': 'Fly.io', 'heroku': 'Heroku', 'digitalocean': 'DigitalOcean',
    'github': 'GitHub', 'gitlab': 'GitLab', 'bitbucket': 'Bitbucket',
}

STATIC_HOSTS = ['netlify', 'vercel', 'cloudflare', 'render', 'tiiny']
BACKEND_HOSTS = ['render', 'railway', 'flyio', 'heroku', 'digitalocean']
GIT_SLUGS = ['github', 'gitlab', 'bitbucket']


# ------------------------------------------------------------
# DYNAMIQUE PAR DÉFAUT : un site n'est statique que si l'utilisateur le DEMANDE explicitement
# ------------------------------------------------------------
_STATIC_ASK = re.compile(
    r"(?i)(\bstatiques?\b|\bstatic\b|\best[áa]tic[oa]s?\b|"
    r"sans\s+(?:back-?end|serveur|base\s+de\s+donn[ée]es|php)|\bno\s+back-?end\b|"
    r"without\s+(?:a\s+)?(?:back-?end|server|database)|sin\s+(?:back-?end|servidor|base\s+de\s+datos)|"
    r"\bhtml\s*(?:/|,|\+|et|and|y)\s*css|\bhtml\s+(?:pur|simple)\b|\bpure\s+html\b|\bjuste\s+(?:du\s+)?html\b|"
    r"\bonly\s+html\b|\buniquement\s+(?:en\s+)?html\b)")
# « pas statique », « not static », « non statique » : c'est le contraire
_NOT_STATIC_ASK = re.compile(
    r"(?i)\b(?:pas|non|not|no|n['’]est\s+pas|isn['’]?t|jamais)\s+(?:un\s+|a\s+)?(?:simple\s+)?(?:site\s+)?(?:statiques?|static)\b")

# Demandes qui exigent clairement un backend (utilisé pour transformer un site existant)
_STRONG_BACKEND = re.compile(
    r"(?i)(back-?end|base\s+de\s+donn[ée]es|database|\bdynamiques?\b|\bdynamic\b|"
    r"\bst[oa]ck?er\b|\bstocker\b|enregistr\w+\s+(?:les\s+)?donn[ée]es|base\s+de\s+datos|\bserveur\b|\bserver-side\b)")
_COSMETIC = re.compile(
    r"(?i)\b(couleurs?|colou?rs?|texte|text|titre|title|police|font|style|bouton|button|image|photo|logo|fond|"
    r"background|marge|margin|espacement|spacing|ic[ôo]ne|icon|taille|size|traduis\w*|translate)\b")


# Langage, framework ou type de programme qui n'est PAS un site web statique : « un projet Python », « une API Flask »,
# « un bot Discord », « un outil en ligne de commande »... -> projet complet (dynamique), jamais un site HTML/CSS/JS.
# (« java » ne doit pas attraper « javascript » ; « go » seul est trop ambigu : on exige « golang » ou « projet go ».)
_NON_WEB_PROJECT = re.compile(
    r"(?i)(\bpython\d?\b|\bpy\b|\bjava\b(?!\s*script)|\bkotlin\b|\bgolang\b|\bgo\s+(?:project|app|projet|application|programme|program)\b|"
    r"\brust\b|\bc\+\+|\bc#|\.net\b|\bruby\b|\bswift\b|\bphp\b|\bdjango\b|\bflask\b|\bfastapi\b|\bexpress\b|\blaravel\b|"
    r"\bspring\b|\brails\b|\bnode(?:\.?js)?\b|\bdocker(?:file)?\b|\bbash\b|\bshell\s+script\b|\bcli\b|\bligne\s+de\s+commande\b|"
    r"\bcommand[-\s]line\b|\bscript\b|\bbot\b|\bapi\b|\bdaemon\b|\bmicro-?services?\b|\bapplication\s+(?:de\s+)?bureau\b|\bdesktop\s+app\w*)")


def wants_non_web_project(prompt: str) -> bool:
    """True si la demande vise un projet dans un langage/programme serveur ou en ligne de commande (pas un site statique)."""
    text = _NEG_TECH.sub(' ', prompt or '') if '_NEG_TECH' in globals() else (prompt or '')
    return bool(_NON_WEB_PROJECT.search(text)) and not wants_static(prompt)


def wants_static(prompt: str) -> bool:
    """True SEULEMENT si l'utilisateur demande explicitement un site statique (HTML/CSS/JS, sans backend)."""
    text = prompt or ''
    if _NOT_STATIC_ASK.search(text):
        return False
    return bool(_STATIC_ASK.search(text))


# Technologies SERVEUR : si l'utilisateur les cite (sans les nier), « statique » ne peut pas être respecté.
_SERVER_TECH = re.compile(
    r"(?i)\b(flask|django|fastapi|express|node(?:\.?js)?|laravel|symfony|php|spring|rails|back-?end|api\s+rest|"
    r"base\s+de\s+donn[ée]es|database|base\s+de\s+datos|mongo(?:db)?|postgres(?:ql)?|mysql|sqlite)\b")
# « sans backend », « without database »... : une négation n'est pas une demande de backend
_NEG_TECH = re.compile(
    r"(?i)\b(?:sans|without|sin|no|pas\s+de|aucun\w*)\s+(?:de\s+|d['’]\s*|un\s+|une\s+|a\s+)?"
    r"(?:back-?end|serveur|server|base\s+de\s+donn[ée]es|database|base\s+de\s+datos|php|flask|django|node(?:\.?js)?)\b")
# Demande explicite de dynamique / backend
_DYNAMIC_ASK = re.compile(
    r"(?i)\b(?:dynamiques?|dynamic|din[áa]mic[oa]s?)\b|\bback-?end\b|base\s+de\s+donn[ée]es|\bdatabase\b|\bflask\b|\bdjango\b|"
    r"\bfastapi\b|\bnode(?:\.?js)?\b|\bexpress\b|\blaravel\b|\bphp\b|api\s+rest")


def explicit_static(text: str) -> bool:
    """True si l'utilisateur demande EXPLICITEMENT un site statique ET ne cite aucune technologie serveur.
    Ce choix explicite est prioritaire : comptes, quiz, tableau de bord... sont alors simulés dans le navigateur."""
    t = text or ''
    if not wants_static(t):
        return False
    return not _SERVER_TECH.search(_NEG_TECH.sub(' ', t))


def static_choice(texts: Iterable[str]) -> Optional[bool]:
    """Dernier choix explicite de l'utilisateur dans la conversation (textes du plus ancien au plus récent) :
    True = statique, False = dynamique / backend, None = aucun choix exprimé."""
    for t in reversed([x for x in (texts or []) if isinstance(x, str) and x.strip()]):
        if explicit_static(t):
            return True
        if _NOT_STATIC_ASK.search(t) or _DYNAMIC_ASK.search(_NEG_TECH.sub(' ', t)):
            return False
    return None


def wants_backend_upgrade(prompt: str) -> bool:
    """True si la demande (modification d'un site existant) exige un backend : stockage de données, comptes,
    tableau de bord, « dynamique »... Une simple retouche visuelle (couleur, texte...) n'en fait pas partie."""
    text = prompt or ''
    if _STRONG_BACKEND.search(text):
        return True
    caps = set(detect_needs(text))
    if caps & {'database', 'backend'}:
        return True
    if caps & {'auth', 'admin'} and not _COSMETIC.search(text):
        return True
    return False


def detect_needs(prompt: str) -> List[str]:
    """Capacités détectées dans la demande (ordre stable)."""
    text = prompt or ''
    return [cap for cap, (rx, _b) in _CAPS.items() if rx.search(text)]


def needs_backend(needs: Iterable[str]) -> bool:
    """Un site qui doit stocker, authentifier, payer, envoyer... n'est PAS un site statique."""
    return any(_CAPS[c][1] for c in needs if c in _CAPS)


# ============================================================
# 3. LECTURE DES PLUGINS CONNECTÉS
# ============================================================
def connected_slugs(user_id: int, extra: Optional[Iterable[str]] = None) -> List[str]:
    """Slugs des plugins actifs de l'utilisateur (+ `extra` : ex. la plateforme de connexion GitHub de la session)."""
    out: List[str] = list(extra or [])
    for _slug, _envs in (('netlify', ('NETLIFY_AUTH_TOKEN', 'NETLIFY_API_TOKEN', 'NETLIFY_TOKEN')), ('tiiny', ('TIINY_API_KEY',))):
        if any((os.environ.get(_e) or '').strip() for _e in _envs):
            out.append(_slug)                       # hébergement fourni par la plateforme (jeton sur Render)
    try:
        from plugins_handlers import list_user_connections
        for c in list_user_connections(int(user_id)):
            slug = c.get('plugin_slug')
            if slug and slug not in out:
                out.append(slug)
    except Exception as e:
        logger.warning(f"[Planner] plugins connectés illisibles: {e}")
    return out


# ============================================================
# 4. PLAN COMPLET
# ============================================================
def _lang(lang: str) -> str:
    return lang if lang in ('fr', 'en', 'es') else 'en'


def plan_request(prompt: str, connected: Optional[Iterable[str]] = None, lang: str = 'fr',
                 force_mode: Optional[str] = None) -> Dict[str, Any]:
    """
    Retourne :
      {'mode': 'chat' | 'static' | 'project',
       'needs': [...], 'satisfied': {cap: slug}, 'missing': [{'cap','label','options':[{'slug','name'}]}],
       'host_missing': bool, 'git_missing': bool, 'passes': [...], 'brief': str}
    `connected` = slugs des plugins de l'utilisateur ; None = on ne vérifie pas (pas de liste de manquants).
    """
    lang = _lang(lang)
    if wants_code_in_chat(prompt):
        return {'mode': 'chat', 'needs': [], 'satisfied': {}, 'missing': [], 'host_missing': False,
                'git_missing': False, 'passes': [], 'brief': ''}

    needs = detect_needs(prompt)
    if 'admin' in needs and 'database' not in needs:      # un dashboard a besoin de données : même question que « base de données »
        needs.insert(needs.index('admin') + 1, 'database')
    # STATIQUE PAR DÉFAUT (hébergé sur Netlify par défaut). Un projet avec backend n'est créé que si l'utilisateur le demande
    # EXPLICITEMENT (backend, Flask, base de données, serveur...). Comptes, tableau de bord, paiement, quiz... sont
    # simulés côté navigateur dans un site statique.
    no_backend = re.search(r"(?i)\b(sans|without|sin|no|pas\s+de)\s+(?:de\s+)?(?:back-?end|serveur|server|base\s+de\s+donn[ée]es|database)", prompt or '')
    explicit_backend = (bool(_STRONG_BACKEND.search(prompt or '')) or bool(set(needs) & {'backend', 'database'})
                        or wants_non_web_project(prompt)) \
        and not no_backend and not wants_static(prompt)
    mode = 'project' if explicit_backend else 'static'
    if force_mode in ('static', 'project'):       # décidé par l'IA (comprise dans la langue de l'utilisateur) : les mots-clés ne le changent plus
        mode = force_mode
    if mode == 'static':
        needs = []
    default_dynamic = False
    plan: Dict[str, Any] = {'mode': mode, 'needs': needs, 'satisfied': {}, 'missing': [],
                            'host_missing': False, 'git_missing': False, 'default_dynamic': default_dynamic}

    if connected is not None:
        have = set(connected)
        for cap in needs:
            options = CAP_PROVIDERS.get(cap)
            if not options or cap == 'admin':
                continue
            hit = next((s for s in options if s in have), None)
            if hit:
                plan['satisfied'][cap] = hit
            else:
                plan['missing'].append({
                    'cap': cap, 'label': CAP_LABELS[lang].get(cap, cap),
                    'options': [{'slug': s, 'name': PLUGIN_NAMES.get(s, s)} for s in options[:3]]})
        plan['git_missing'] = not any(s in have for s in GIT_SLUGS)
        hosts = STATIC_HOSTS if mode == 'static' else BACKEND_HOSTS
        plan['host_missing'] = not any(s in have for s in hosts)

    plan['passes'] = build_passes(prompt, mode, needs)
    plan['brief'] = build_brief(plan)
    return plan


# ------------------------------------------------------------
# Génération en plusieurs passes (l'utilisateur ne voit qu'UNE génération)
# ------------------------------------------------------------
def build_passes(prompt: str, mode: str, needs: List[str]) -> List[str]:
    """
    Découpage logique d'un gros projet en passes. Chaque passe est un ordre court donné au moteur ;
    le moteur enchaîne les passes en arrière plan et fusionne les fichiers (même carte, même progression).
      static  -> 1 passe
      project -> 2 à 4 passes : socle / backend+données / pages / finitions
    """
    if mode != 'project':
        return ['site']
    passes = ['foundation']                       # structure, configuration, modèles, README, .env.example
    if any(c in needs for c in ('database', 'auth', 'admin', 'payments', 'email', 'sms', 'storage', 'ai', 'calendar', 'realtime', 'backend')):
        passes.append('backend')                  # routes, base de données, authentification, intégrations
    passes.append('frontend')                     # pages, dashboard, styles, scripts
    if len(needs) >= 4:
        passes.append('polish')                   # liaison front/back, validations, gestion d'erreurs
    return passes


def build_brief(plan: Dict[str, Any]) -> str:
    """Consigne ajoutée au prompt du moteur : pile technique cohérente avec les plugins connectés."""
    if plan.get('mode') != 'project':
        return ''
    lines = ["PLAN TECHNIQUE (décidé par le système, à respecter) :",
             "- Projet avec backend : Python Flask + SQLAlchemy, structure claire (app.py, models.py, routes/, templates/, static/).",
             "- Aucune clé secrète dans le code : tout passe par os.environ / os.getenv et un fichier .env.example.",
             "- Fournis un README court (installation, variables d'environnement, démarrage) et requirements.txt."]
    try:
        from backend_repair import BACKEND_RULES
        lines.append(BACKEND_RULES)            # évite à la source les erreurs de démarrage classiques (API supprimées, versions...)
    except Exception:
        pass
    sat = plan.get('satisfied') or {}
    if sat.get('database') in ('neon', 'postgres', 'supabase'):
        lines.append("- Base de données : PostgreSQL via DATABASE_URL (SQLAlchemy).")
    elif sat.get('database') == 'mongodb':
        lines.append("- Base de données : MongoDB via MONGODB_URI (pymongo).")
    elif 'database' in (plan.get('needs') or []):
        lines.append("- Base de données : PostgreSQL via DATABASE_URL (SQLAlchemy), SQLite en secours local.")
    for cap, slug in sat.items():
        if cap in ('email', 'payments', 'sms', 'storage', 'ai', 'calendar', 'auth') and slug:
            lines.append(f"- {CAP_LABELS['fr'].get(cap, cap).capitalize()} : utilise {PLUGIN_NAMES.get(slug, slug)} (clé via variable d'environnement).")
    if True:                                   # tout projet généré est dynamique : même socle pour tous
        lines.append("- SITE DYNAMIQUE PAR DÉFAUT : en plus des pages publiques demandées, fournis des comptes utilisateurs "
                     "(inscription, connexion, déconnexion ; mots de passe hachés avec werkzeug.security ; sessions Flask), "
                     "les données stockées en base via SQLAlchemy, et un TABLEAU DE BORD affiché automatiquement après "
                     "l'inscription ou la connexion (page protégée : redirection vers /login si non connecté).")
        lines.append("- Base : DATABASE_URL (PostgreSQL) si définie, sinon SQLite locale en secours. Corrige le préfixe "
                     "« postgres:// » en « postgresql:// ». Crée les tables au démarrage (db.create_all()).")
        lines.append("- Le fichier d'entrée est app.py avec un objet « app » (gunicorn app:app) ; PAS de index.html à la racine : "
                     "les pages sont dans templates/ et les fichiers CSS/JS dans static/.")
    if 'admin' in (plan.get('needs') or []):
        lines.append("- Dashboard prêt à l'emploi : tableau de bord responsive avec cartes de chiffres, tableaux et formulaires fonctionnels.")
    return '\n'.join(lines)


# ============================================================
# 5. TEXTE DE GUIDAGE (affiché dans le chat AVANT le lancement)
# ============================================================
_G = {
    'fr': {
        'intro_project': "Votre demande a besoin d'un **projet avec backend** (pas d'un simple site statique).",
        'intro_dynamic': "Je crée un **site dynamique** (backend, base de données, comptes et tableau de bord). Écrivez « site statique » si vous préférez un simple site HTML/CSS/JS.",
        'intro_static': "Votre demande est un **site statique** : il sera prêt à héberger en un clic.",
        'ok': "✅ Déjà connecté : {items}.",
        'missing': "Pour {cap}, connectez {opts}.",
        'git': "⚠️ Aucun dépôt Git connecté : connectez GitHub, GitLab ou Bitbucket (/plugins?connect=github).",
        'host_static': "Pour mettre le site en ligne, connectez TinyPages, Render, Vercel, Netlify ou Cloudflare Pages (/plugins?connect=render).",
        'host_backend': "Pour mettre le backend en ligne, connectez Render, Railway ou Fly.io (/plugins?connect=railway).",
        'go': "Je lance la création maintenant ; vous pourrez connecter ces plugins pendant ou après la génération.",
    },
    'en': {
        'intro_project': "Your request needs a **project with a backend** (not just a static site).",
        'intro_dynamic': "I'm creating a **dynamic site** (backend, database, accounts and dashboard). Write “static site” if you prefer a simple HTML/CSS/JS site.",
        'intro_static': "Your request is a **static site**: it will be ready to host in one click.",
        'ok': "✅ Already connected: {items}.",
        'missing': "For {cap}, connect {opts}.",
        'git': "⚠️ No Git repository connected: connect GitHub, GitLab or Bitbucket (/plugins?connect=github).",
        'host_static': "To put the site online, connect TinyPages, Render, Vercel, Netlify or Cloudflare Pages (/plugins?connect=render).",
        'host_backend': "To put the backend online, connect Render, Railway or Fly.io (/plugins?connect=railway).",
        'go': "I'm starting now; you can connect these plugins during or after the generation.",
    },
    'es': {
        'intro_project': "Tu solicitud necesita un **proyecto con backend** (no solo un sitio estático).",
        'intro_dynamic': "Creo un **sitio dinámico** (backend, base de datos, cuentas y panel). Escribe «sitio estático» si prefieres un sitio HTML/CSS/JS simple.",
        'intro_static': "Tu solicitud es un **sitio estático**: estará listo para alojar con un clic.",
        'ok': "✅ Ya conectado: {items}.",
        'missing': "Para {cap}, conecta {opts}.",
        'git': "⚠️ Ningún repositorio Git conectado: conecta GitHub, GitLab o Bitbucket (/plugins?connect=github).",
        'host_static': "Para publicar el sitio, conecta TinyPages, Render, Vercel, Netlify o Cloudflare Pages (/plugins?connect=render).",
        'host_backend': "Para publicar el backend, conecta Render, Railway o Fly.io (/plugins?connect=railway).",
        'go': "Empiezo ahora; puedes conectar estos plugins durante o después de la generación.",
    },
}


def guide_text(plan: Dict[str, Any], lang: str = 'fr') -> str:
    """Texte court de guidage. Vide si le projet est un site statique simple sans rien à signaler."""
    lang = _lang(lang)
    g = _G[lang]
    if plan.get('mode') == 'chat':
        return ''
    parts: List[str] = []
    if plan['mode'] == 'project':
        parts.append(g['intro_dynamic'] if plan.get('default_dynamic') else g['intro_project'])
    sat = plan.get('satisfied') or {}
    if sat:
        parts.append(g['ok'].format(items=', '.join(f"{PLUGIN_NAMES.get(s, s)}" for s in dict.fromkeys(sat.values()))))
    for m in plan.get('missing') or []:
        opts = ' / '.join(f"[{o['name']}](/plugins?connect={o['slug']})" for o in m['options'])
        parts.append(g['missing'].format(cap=m['label'], opts=opts))
    if plan.get('git_missing'):
        parts.append(g['git'])
    if plan.get('host_missing'):
        parts.append(g['host_static'] if plan['mode'] == 'static' else g['host_backend'])
    if len(parts) <= (1 if plan['mode'] == 'project' else 0):
        return ''                                   # rien d'utile à dire : on ne bavarde pas
    if plan['mode'] == 'static' and not (plan.get('missing') or plan.get('git_missing') or plan.get('host_missing')):
        return ''
    parts.append(g['go'])
    return '\n\n'.join(parts)

"""
plugin_suggestions.py
=====================
Quand l'utilisateur demande une action qui exige l'accès à un service (Gmail, Slack, Notion, Stripe, Google Sheets...)
et que ce plugin n'est PAS connecté, l'IA ne doit ni inventer un accès, ni répondre « je ne peux pas » sans issue :
l'interface affiche un BOUTON « Installer le plugin » (même flux que /plugins?connect=<slug>).

Deux mécanismes se complètent :

1. L'IA décide (principal)
   Le système lui indique quels plugins pertinents NE SONT PAS connectés (hint_for_model). Si la demande exige vraiment
   d'agir sur le compte de l'utilisateur, l'IA termine sa réponse par la balise  [[plugin:slug]]  (ou plusieurs :
   [[plugin:slack,notion]]). La balise n'est JAMAIS affichée : PluginTagFilter la retire du flux, et le système
   transforme les slugs valides en événement « plugins » -> boutons dans le chat.

2. Filet de sécurité déterministe (strong_needs)
   Signal très net (verbe d'action + nom du service, hors question de programmation) : le bouton s'affiche même si le
   modèle a oublié la balise.

Rien ici n'écrit en base ni n'appelle un service externe : lecture seule des connexions de l'utilisateur.
"""

import logging
import re
from typing import Dict, Iterable, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

MAX_BUTTONS = 3

# slug du catalogue -> expression qui reconnaît le service dans un message (multilingue, volontairement stricte)
_ALIASES: Dict[str, str] = {
    'gmail': r"gmail|google\s*mail|mail\s+google",
    'outlook': r"outlook|hotmail|office\s*365\s*mail",
    'slack': r"slack",
    'discord': r"discord",
    'telegram': r"telegram",
    'notion': r"notion",
    'linear': r"linear\.app|\blinear\b",
    'trello': r"trello",
    'asana': r"asana",
    'jira': r"\bjira\b",
    'airtable': r"airtable",
    'hubspot': r"hubspot",
    'shopify': r"shopify",
    'zapier': r"zapier",
    'stripe': r"stripe",
    'paypal': r"paypal",
    'twilio': r"twilio",
    'sendgrid': r"sendgrid",
    'resend': r"\bresend\b",
    'mailgun': r"mailgun",
    'google_calendar': r"google\s*calendar|agenda\s+google|calendrier\s+google|google\s*agenda",
    'google_drive': r"google\s*drive",
    'google_sheets': r"google\s*sheets?|google\s*sheet|feuille\s+google|tableur\s+google",
    'github': r"github",
    'gitlab': r"gitlab",
    'bitbucket': r"bitbucket",
    'vercel': r"vercel",
    'netlify': r"netlify",
    'render': r"\brender\.com\b|\bsur\s+render\b|\bon\s+render\b",
    'cloudflare': r"cloudflare",
    'railway': r"railway",
    'flyio': r"fly\.io|\bflyio\b",
    'firebase': r"firebase",
    'heroku': r"heroku",
    'digitalocean': r"digital\s*ocean",
    'docker': r"docker\s*hub|dockerhub",
    'aws': r"\baws\b|amazon\s+web\s+services|\bs3\b\s+bucket",
    'supabase': r"supabase",
    'mongodb': r"mongo\s*db|mongodb\s+atlas",
    'postgres': r"postgres(?:ql)?",
    'neon': r"neon\.tech|\bneon\s+(?:db|database|postgres)",
    'cloudinary': r"cloudinary",
    'clerk': r"\bclerk\b",
    'auth0': r"auth0",
    'openai': r"openai\s+api|api\s+openai",
    'anthropic': r"anthropic\s+api|api\s+anthropic",
}

# verbes qui demandent à l'IA d'AGIR sur un compte / un service (et non d'écrire du code qui l'utilise)
_ACTION_VERB = re.compile(
    r"(?i)\b(envoie\w*|envoyer|send\w*|poste\w*|post|publi\w+|publish\w*|lis|lire|lit|read|ajoute\w*|ajouter|add|"
    r"cr[ée]e\w*|create|synchronis\w*|sync\w*|r[ée]cup[èe]re\w*|fetch\w*|import\w*|export\w*|acc[èe]de\w*|access\w*|"
    r"d[ée]ploie\w*|deploy\w*|pousse\w*|push\w*|v[ée]rifie\w*|check\w*|liste\w*|list|affiche\w*|montre\w*|show|ouvre\w*|open|"
    r"met[st]?\s+[àa]\s+jour|update|supprime\w*|delete|remove|automatis\w*|automate|notifi\w*|notify|programme\w*|schedule|"
    r"consulte\w*|regarde\w*|look\s+at|connecte\w*|connect|branche\w*|link|rembourse\w*|refund|factur\w*|invoice|"
    r"mets?\s+(?:[^.?!]{0,30}?)\s*(?:dans|sur|in|on|to))\b")

# l'utilisateur parle de CODE qui utilise le service : ce n'est pas une demande d'accès à son compte
_CODE_CONTEXT = re.compile(
    r"(?i)\b(api|sdk|code|script|biblioth[èe]que|library|module|package|int[ée]gr\w+|integrat\w+|webhook|endpoint|"
    r"tutoriel|tutorial|exemple|example|function|fonction|class|classe|d[ée]veloppe\w*|program\w*|application|app)\b")

_QUESTION_OPENER = re.compile(
    r"(?i)^\s*(?:comment|pourquoi|c['’]est quoi|qu['’]est[- ]ce|explique\w*|how (?:do|can|to|does)|why|what(?:'s| is| are)|"
    r"explain|c[óo]mo|por qu[ée])\b")

_POSSESSIVE = re.compile(r"(?i)\b(mon|ma|mes|my|mi|mis|meu|minha)\b")

_ASK_PLUGINS = re.compile(
    r"(?i)(install\w*|ajout\w*|connect\w*|activ\w*|add|enable|set\s*up|configur\w*)\s+(?:un\s+|le\s+|les\s+|des\s+|a\s+|the\s+)?plugins?"
    r"|plugins?\s+(?:disponibles?|available)|quels?\s+plugins|which\s+plugins|what\s+plugins")

_TAG = re.compile(r"\[\[\s*plugins?\s*:\s*([A-Za-z0-9_,\s\-]+?)\s*\]\]")


# ------------------------------------------------------------------
# Catalogue et connexions
# ------------------------------------------------------------------
def _catalog() -> Dict[str, dict]:
    try:
        from plugins_config import PLUGINS_CATALOG
        return PLUGINS_CATALOG
    except Exception as e:
        logger.warning(f"[Plugins] catalogue indisponible: {e}")
        return {}


def valid_slug(slug: str) -> bool:
    return bool(slug) and slug in _catalog()


def connected_slugs(user_id: Optional[int]) -> Set[str]:
    """Slugs des plugins actifs de l'utilisateur (vide en cas d'erreur : on préfère proposer le bouton)."""
    if not user_id:
        return set()
    try:
        from plugins_handlers import list_user_connections
        return {c.get('plugin_slug') for c in list_user_connections(int(user_id)) if c.get('plugin_slug')}
    except Exception as e:
        logger.warning(f"[Plugins] connexions illisibles: {e}")
        return set()


def catalog_hint() -> str:
    """Liste compacte « slug = Nom » donnée au modèle pour qu'il n'invente aucun slug."""
    cat = _catalog()
    keys = [s for s in _ALIASES if s in cat]
    return ', '.join(f"{s}={cat[s].get('name', s)}" for s in keys)


def card(slug: str, reason: str = '') -> Optional[Dict[str, str]]:
    cfg = _catalog().get(slug)
    if not cfg:
        return None
    return {
        'slug': slug,
        'name': cfg.get('name') or slug,
        'description': cfg.get('description') or '',
        'category': cfg.get('category') or '',
        'icon_bg': cfg.get('icon_bg') or '#111113',
        'icon_fg': cfg.get('icon_fg') or '#ffffff',
        'url': f"/plugins?connect={slug}",
        'reason': reason,
    }


# ------------------------------------------------------------------
# Détection
# ------------------------------------------------------------------
def mentioned(text: str) -> List[str]:
    """Services nommés dans le texte (ordre d'apparition)."""
    found: List[Tuple[int, str]] = []
    cat = _catalog()
    for slug, rx in _ALIASES.items():
        if slug not in cat:
            continue
        m = re.search(rf"(?i)(?:{rx})", text or '')
        if m:
            found.append((m.start(), slug))
    return [s for _, s in sorted(found)]


def candidates(prompt: str, history: Optional[List[Dict[str, str]]], user_id: Optional[int]) -> List[str]:
    """Plugins NON connectés pertinents pour ce message (le message courant, sinon le précédent de l'utilisateur)."""
    slugs = mentioned(prompt)
    if not slugs:
        users = [h.get('content') or '' for h in (history or []) if h.get('role') == 'user']
        if users and len((prompt or '').strip()) < 60:          # « oui », « fais-le » : le sujet est dans le message d'avant
            slugs = mentioned(users[-1])
    if not slugs:
        return []
    have = connected_slugs(user_id)
    return [s for s in slugs if s not in have][:MAX_BUTTONS]


def strong_needs(prompt: str, history: Optional[List[Dict[str, str]]], user_id: Optional[int]) -> List[str]:
    """Filet de sécurité : demande d'ACTION sur un service non connecté, sans contexte de programmation."""
    text = (prompt or '').strip()
    if not text or len(text) > 500 or '```' in text or _QUESTION_OPENER.search(text):
        return []
    cands = candidates(text, history, user_id)
    if not cands:
        return []
    if _CODE_CONTEXT.search(text):
        return []
    if _ACTION_VERB.search(text) or _POSSESSIVE.search(text):
        return cands
    return []


def wants_plugin_page(prompt: str) -> bool:
    """« Quels plugins sont disponibles ? », « je veux installer un plugin »."""
    return bool(_ASK_PLUGINS.search(prompt or ''))


def generic_card() -> Dict[str, str]:
    return {'slug': '', 'name': 'Plugins', 'description': '', 'category': '', 'icon_bg': '#111113', 'icon_fg': '#ffffff',
            'url': '/plugins?from=chat', 'reason': ''}


def hint_for_model(cands: Iterable[str]) -> str:
    """Contexte donné au modèle (pas affiché à l'utilisateur)."""
    cat = _catalog()
    rows = [f"{s} ({cat[s].get('name', s)})" for s in cands if s in cat]
    if not rows:
        return ''
    return (
        "[CONTEXTE PLUGINS — ne le mentionne pas] Services cités par l'utilisateur et NON connectés à son compte : "
        + ', '.join(rows) + ". Tu n'as AUCUN accès à ces services : n'invente aucune action ni aucun résultat. "
        "Si sa demande exige d'agir sur son compte (envoyer, lire, publier, déployer, synchroniser...), réponds en 1 à 3 phrases : "
        "dis honnêtement que tu n'y as pas accès tant que le plugin n'est pas installé, explique ce que tu pourras faire une fois "
        "connecté, puis termine par la balise [[plugin:slug]] (un seul slug de la liste ci-dessus, ou plusieurs séparés par des virgules). "
        "La plateforme remplace la balise par un bouton « Installer le plugin ». Si l'utilisateur veut seulement du code ou une "
        "explication, réponds normalement et n'ajoute pas de balise."
    )


# ------------------------------------------------------------------
# Balise [[plugin:slug]] dans la réponse du modèle
# ------------------------------------------------------------------
def extract_tags(text: str) -> List[str]:
    out: List[str] = []
    for m in _TAG.finditer(text or ''):
        for part in re.split(r"[,\s]+", m.group(1)):
            slug = part.strip().lower().replace('-', '_')
            if slug and valid_slug(slug) and slug not in out:
                out.append(slug)
    return out


def strip_tags(text: str) -> str:
    return re.sub(r"[ \t]*\n?[ \t]*" + _TAG.pattern, '', text or '').rstrip()


class PluginTagFilter:
    """Filtre de flux : retire les balises [[plugin:...]] (même coupées entre deux morceaux) et les mémorise."""

    def __init__(self):
        self._buf = ''
        self.slugs: List[str] = []

    def _remember(self, chunk: str):
        for s in extract_tags(chunk):
            if s not in self.slugs:
                self.slugs.append(s)

    def feed(self, piece: str) -> str:
        self._buf += piece or ''
        out = ''
        while self._buf:
            start = self._buf.find('[')
            if start < 0:
                out, self._buf = out + self._buf, ''
                break
            out += self._buf[:start]
            self._buf = self._buf[start:]
            m = _TAG.match(self._buf)
            if m:                                           # balise complète : retirée
                self._remember(m.group(0))
                self._buf = self._buf[m.end():]
                continue
            # début possible de balise (« [ », « [[ », « [[plug »...) : on attend la suite, sauf si c'est impossible
            if len(self._buf) < 60 and re.match(r"\[(?:\[(?:\s*p(?:l(?:u(?:g(?:i(?:ns?)?)?)?)?)?(?:\s*:[^\]]*(?:\](?:\])?)?)?)?)?$", self._buf, re.I):
                break
            out, self._buf = out + self._buf[0], self._buf[1:]    # pas une balise : on laisse passer le « [ »
        return out

    def flush(self) -> str:
        rest, self._buf = self._buf, ''
        return rest


def cards_for(slugs: Iterable[str], user_id: Optional[int], reasons: Optional[Dict[str, str]] = None) -> List[Dict[str, str]]:
    """Cartes à afficher : slugs valides, jamais un plugin déjà connecté, sans doublon."""
    have = connected_slugs(user_id)
    out: List[Dict[str, str]] = []
    for s in slugs:
        if s in have or any(c['slug'] == s for c in out):
            continue
        c = card(s, (reasons or {}).get(s, ''))
        if c:
            out.append(c)
    return out[:MAX_BUTTONS]


_ACCESS_WORDS = re.compile(
    r"(?i)\b(mon\s+compte|mes\s+comptes|my\s+account|plugins?|connecte\w*|connect|acc[èe]s|access|int[ée]gration|integration|"
    r"agenda|calendrier|calendar|emails?|e-mails?|mails?|messages?\s+(?:slack|discord)|paiements?|payments?)\b")


def access_words(prompt: str) -> bool:
    """Le message parle d'accès / de connexion à un service : on donne alors au modèle la liste complète des slugs."""
    return bool(_ACCESS_WORDS.search(prompt or ''))

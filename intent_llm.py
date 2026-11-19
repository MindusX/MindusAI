"""
intent_llm.py — comprendre ce que veut l'utilisateur, dans N'IMPORTE QUELLE langue.
======================================================================================

Pourquoi ce module
------------------
Des règles à base de mots-clés (« zip », « python », « puis-je »...) ne peuvent pas couvrir toutes les langues, toutes les
fautes de frappe ni toutes les façons de demander. Chaque règle ajoutée corrigeait un cas et en cassait un autre.

Principe de fiabilité
---------------------
1. COMPRENDRE = le modèle. Un classifieur court lit la conversation et le dernier message (toute langue) et répond par un
   JSON : chat / create / edit / host / zip, style de réponse, type de projet (site statique ou application), plugins utiles.
2. ÉCHEC SÛR. Réponse absente, invalide, trop lente, intention inconnue -> « chat » : le système ne fait RIEN d'irréversible
   et l'IA répond simplement. Un doute ne lance jamais une action.
3. CONFIRMER AVANT D'AGIR. Créer un projet ou mettre un site en ligne ne part jamais d'une simple interprétation : une carte
   « Créer / Non, juste discuter » s'affiche (sauf si l'utilisateur vient d'accepter une proposition de l'assistant, ou clique).
   Une erreur du modèle coûte donc un clic, jamais un dépôt créé ou un site publié par surprise.

Ce module ne décide pas lui-même : il renvoie des données normalisées à intent_router.decide().
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

TIMEOUT_S = 10
MAX_PROMPT = 2500
INTENTS = ('chat', 'create', 'edit', 'host', 'zip')
PROVIDERS = ('render', 'vercel', 'netlify', 'cloudflare')

_SYSTEM = """You are the intent router of an AI coding assistant that can (a) just talk, (b) CREATE a new project in a Git repository, (c) EDIT the project already created in this conversation, (d) PUT a created site ONLINE, (e) pack files into a downloadable ZIP archive.
The user's messages can be in ANY language, with typos, slang or voice-dictation mistakes. Understand the meaning, not the keywords.
Answer with ONE JSON object and nothing else:
{"intent":"chat|create|edit|host|zip","style":"talk|code","project_type":"website|app|null","host":false,"provider":null,"accepted":false,"plugins":[],"request":"","confirm_text":""}

intent:
- chat: everything that is not an explicit order to build/modify/publish/zip. This includes questions ("can I code an app?", "is it possible to...", "how do I...", "what is..."), explanations, opinions, small snippets or functions shown in the conversation, and any doubt. A question about whether something is POSSIBLE is always chat.
- create: the user orders you to build a NEW site / application / project NOW (a repository will be created). Not for questions, not for short code snippets.
- edit: change, extend or fix the site/project ALREADY created in this conversation (only valid if the context says one exists).
- host: put the site already created in this conversation online (only valid if one exists).
- zip: the user wants a downloadable ZIP/archive of files (the code from this conversation, an existing project, or new files). If they ask for a NEW project "in a zip" / "as an archive", intent is zip (not create).
style (used when intent is chat): "talk" = answer in plain prose, no code (questions, possibilities, explanations, advice, how-to unless they ask for code); "code" = the user wants code written in the answer.
project_type (when intent is create): "website" = a static web site (showcase, portfolio, landing page, blog, simple front-end in HTML/CSS/JS); "app" = anything that needs a server or a runtime: a Python/Java/Go/PHP/Node/etc. program, an API, a bot, a CLI tool, a desktop/back-end app, anything with a database, accounts or server logic. If the user explicitly says static -> website; explicitly dynamic/backend or names a server-side language/framework -> app. Software or a program (VPN, bot, script, scraper, game server...) is an app, not a website.
host: true if the user also asks (or accepted) to put it online. provider: render|vercel|netlify|cloudflare if named, else null.
accepted: true ONLY if the last user message is a short acceptance (yes, ok, go ahead, do it, vas-y, sí, 好, نعم... in any language) answering a proposal the assistant made in its previous message to create / host / zip something. Otherwise false.
plugins: slugs taken ONLY from the provided "Not connected services" list, and ONLY when the user wants YOU to act on their account in that service (send, read, publish, sync, deploy...). Not when they just want code or an explanation about the service. Otherwise [].
request: for create/edit/zip, the COMPLETE standalone task in the user's language, rebuilt from the whole conversation (subject, name, style, constraints, language/framework), no vague pronouns. Empty for chat/host.
confirm_text: for create/host only: ONE short sentence in the user's language that restates what will be created or put online and asks the user to confirm. Empty otherwise.
When in real doubt: intent "chat", style "talk".

Examples (message -> JSON):
"Est-ce que je peux me coder une application ?" -> {"intent":"chat","style":"talk","project_type":null,"host":false,"provider":null,"accepted":false,"plugins":[],"request":"","confirm_text":""}
"Can I build a mobile app with you?" -> {"intent":"chat","style":"talk",...}
"Crée-moi un site vitrine pour mon restaurant à Lyon" -> {"intent":"create","style":"talk","project_type":"website","host":false,...,"request":"Un site vitrine pour un restaurant à Lyon","confirm_text":"Je crée un site vitrine pour votre restaurant à Lyon. On y va ?"}
"Généré moi une project python pour un vpn prés a l'emploi dans un zip" -> {"intent":"zip","style":"talk","project_type":"app",...,"request":"Un projet Python de VPN prêt à l'emploi (code, requirements.txt, README) à fournir dans une archive ZIP","confirm_text":""}
"génère un projet flask avec login" -> {"intent":"create","project_type":"app",...}
"écris-moi une fonction python qui trie une liste" -> {"intent":"chat","style":"code",...}
"c'est quoi un zip ?" -> {"intent":"chat","style":"talk",...}
"mets-le en ligne sur vercel" (a site exists) -> {"intent":"host","host":true,"provider":"vercel",...}
"change la couleur du bouton en bleu" (a site exists) -> {"intent":"edit","request":"Changer la couleur du bouton en bleu",...}
"oui vas-y" after the assistant offered to create a Python bot -> {"intent":"create","project_type":"app","accepted":true,"request":"...complete bot description..."}
"envoie ce résumé sur mon Slack" (slack is in the not-connected list) -> {"intent":"chat","style":"talk","plugins":["slack"],...}
"comment utiliser l'API Stripe en Node ?" -> {"intent":"chat","style":"talk","plugins":[],...}"""


def _digest(history: Optional[List[Dict[str, str]]], limit: int = 6, width: int = 450) -> str:
    rows = []
    for h in (history or [])[-limit:]:
        role = 'User' if h.get('role') == 'user' else 'Assistant'
        flat = re.sub(r"\s+", " ", (h.get('content') or '')).strip()[:width]
        rows.append(f"{role}: {flat}")
    return '\n'.join(rows)


def worth_classifying(prompt: str, attachments: Optional[list]) -> bool:
    """Seuls des critères STRUCTURELS (aucun mot-clé, aucune langue) : rien à classer, ou contenu collé trop long."""
    text = (prompt or '').strip()
    return bool(text) and len(text) <= MAX_PROMPT and not attachments and '```' not in text


def _json_from(raw: str) -> Optional[Dict[str, Any]]:
    raw = re.sub(r"(?is)<think>.*?(?:</think>|$)", '', raw or '')
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def normalize(data: Dict[str, Any], prompt: str, history: Optional[List[Dict[str, str]]],
              last_site: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Données du modèle -> valeurs sûres. Tout ce qui est incohérent retombe sur « chat »."""
    intent = str(data.get('intent') or 'chat').strip().lower()
    if intent not in INTENTS:
        intent = 'chat'
    if intent in ('edit', 'host') and not last_site:          # rien à modifier / héberger dans cette conversation
        intent = 'chat'
    style = 'code' if str(data.get('style') or '').strip().lower() == 'code' else 'talk'
    ptype = str(data.get('project_type') or '').strip().lower()
    ptype = ptype if ptype in ('website', 'app') else ('website' if intent == 'create' else '')
    provider = str(data.get('provider') or '').strip().lower()
    provider = provider if provider in PROVIDERS else None
    request = re.sub(r'\s+', ' ', str(data.get('request') or '')).strip()[:3500]
    confirm_text = re.sub(r'\s+', ' ', str(data.get('confirm_text') or '')).strip()[:300]

    # « accepted » n'est cru que pour un message COURT qui répond à un message de l'assistant (un « oui » ne fait pas 300 caractères)
    has_assistant = any(h.get('role') == 'assistant' and (h.get('content') or '').strip() for h in (history or []))
    accepted = bool(data.get('accepted')) and has_assistant and len((prompt or '').strip()) <= 120

    plugins: List[str] = []
    try:
        import plugin_suggestions as ps
        for s in (data.get('plugins') or []) if isinstance(data.get('plugins'), list) else []:
            slug = str(s or '').strip().lower().replace('-', '_')
            if slug and ps.valid_slug(slug) and slug not in plugins:
                plugins.append(slug)
    except Exception:
        plugins = []
    return {'intent': intent, 'style': style, 'project_type': ptype, 'host': bool(data.get('host')), 'provider': provider,
            'accepted': accepted, 'plugins': plugins[:3], 'request': request, 'confirm_text': confirm_text}


def classify(prompt: str, history: Optional[List[Dict[str, str]]], last_site: Optional[Dict[str, Any]],
             user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Décision sémantique, ou None si le modèle n'a pas pu répondre (l'appelant applique alors son repli sûr)."""
    try:
        from handlers import get_forge_engine
        engine = get_forge_engine()
        if not engine:
            return None
        listing = ''
        try:
            import plugin_suggestions as ps
            have = ps.connected_slugs(user_id)
            cat = ps._catalog()
            listing = ', '.join(f"{s}={cat[s].get('name', s)}" for s in ps._ALIASES if s in cat and s not in have)
        except Exception:
            listing = ''
        block = (f"Context: a site/project has already been created in this conversation: {'YES' if last_site else 'NO'}.\n"
                 f"Not connected services (slugs): {listing or 'none'}\n\n"
                 f"Recent conversation:\n{_digest(history) or '(new conversation)'}\n\n"
                 f"LAST user message:\n{(prompt or '').strip()[:MAX_PROMPT]}")
        raw = engine._call_via_model_catalog(
            [{'role': 'system', 'content': _SYSTEM}, {'role': 'user', 'content': block}],
            model_id=None, max_tokens=500, timeout=TIMEOUT_S, error_out=[], require=None,
            max_continuations=0, fast_sites=True, total_budget=TIMEOUT_S + 4, max_models=3) or ''
    except Exception as e:
        logger.warning(f"[IntentLLM] classifieur indisponible: {e}")
        return None
    data = _json_from(raw)
    if not data:
        logger.info("[IntentLLM] réponse illisible : repli sûr")
        return None
    return normalize(data, prompt, history, last_site)

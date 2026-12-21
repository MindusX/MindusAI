"""
intent_router.py
================
Le SYSTÈME décide, pas le modèle de chat.

Avant, une demande comme « Donc crée et mètre le en ligne sur render » ou un simple « Oui » passait à l'IA du chat,
qui répondait par une question ou écrivait un appel d'outil en texte. Ici, chaque message passe par trois étages :

  1. classify_request()  (chat_site_builder) : règles strictes et rapides (verbe + nom de site, « héberge-le »...).
  2. règles CONTEXTUELLES : verbe de création + mot d'hébergement sans nom de site (« crée et mets-le en ligne
     sur render »), ou confirmation courte (« oui », « ok », « vas-y ») après une proposition de l'assistant.
  3. CLASSIFIEUR IA court (une seule petite requête, 12 s max) pour tout ce qui reste ambigu : n'importe quelle
     langue, n'importe quelle formulation, fautes de frappe. Il renvoie aussi la demande REFORMULÉE de façon
     autonome, pour que « oui » ou « fais-le » ne perdent pas le sujet.

En cas de doute ou de panne du classifieur : conversation normale (jamais de site créé par erreur).

route(...) retourne le même dictionnaire que classify_request :
    {'kind': 'create' | 'host' | 'edit' | None, 'static': bool, 'prompt': <demande à exécuter, optionnelle>}
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_PROMPT = 4000
LLM_TIMEOUT_S = 12

# ------------------------------------------------------------------
# Vocabulaire multilingue (volontairement large : le classifieur IA tranche ensuite)
# ------------------------------------------------------------------
_CREATE_ANY = re.compile(
    r"(?i)\b(cr[ée]+\w*|g[ée]n[èe]r\w*|fai[st]?|faire|fabriqu\w*|construi\w*|d[ée]velopp\w*|r[ée]alis\w*|monte\w*|"
    r"lance\w*|build\w*|creat\w*|generat\w*|make|develop\w*|design\w*|launch\w*|set\s*up|"
    r"crea\w*|genera\w*|haz\w*|hazme|construy\w*|desarroll\w*|"
    r"cri[ae]\w*|gera\w*|faz\w*|constru\w*|"
    r"erstell\w*|bau\w*|generier\w*|"
    r"costru\w*|realizza\w*)\b")

_HOST_ANY = re.compile(
    r"(?i)(en\s+ligne|online|\blive\b|h[ée]berg\w*|\bhost\w*|d[ée]ploi\w*|\bdeploy\w*|publi[ée]\w*|\bpublish\w*|"
    r"\bpubli\w*|aloj\w*|despleg\w*|hospe\w*|\bm[eèé]t+\w*\s+(?:\S+\s+){0,3}?en\s+ligne|en\s+l[íi]nea|em\s+linha|"
    r"\brender\b|\bvercel\b|\bnetlify\b|cloudflare|pages\.dev|onrender)")

_PROVIDER_RX = re.compile(r"(?i)\b(render|vercel|netlify|cloudflare)\b")

_QUESTION_START = re.compile(
    r"(?i)^\s*(?:comment|pourquoi|c['’]est quoi|qu['’]est[- ]ce|combien|explique\w*|how (?:do|can|to|does|much)|why|"
    r"what(?:'s| is| are)|explain|c[óo]mo|por qu[ée]|qu[ée] es|cu[áa]nto)\b")

_CONFIRM = re.compile(
    r"(?i)^\W*(oui|ouais|ouai|ok|okay|d['’]?accord|dac|vas[- ]?y|allez[- ]?y|go|let'?s go|yes|yep|yeah|yup|sure|"
    r"please|do it|go ahead|proceed|s[ií]|claro|dale|vale|sim|ja|certo|bien s[ûu]r|carr[ée]ment|fais[- ]le|fais[- ]?le)"
    r"\W*(?:s'il (?:te|vous) pla[iî]t|stp|svp|please|merci)?\W*$")

_PROPOSAL_IN_ASSISTANT = re.compile(
    r"(?i)(souhaitez-vous|voulez-vous|veux-tu|souhaites-tu|dois-je|shall i|should i|do you want|would you like|"
    r"quieres que|desea|deseas|[?？]\s*$)")
_TOPIC_IN_ASSISTANT = re.compile(
    r"(?i)(d[ée]ploi|h[ée]berg|github|d[ée]p[ôo]t|repo|render|vercel|netlify|cloudflare|site|projet|application|"
    r"deploy|host|repository|project|app\b|crear|cr[ée]er|create|build)")

_NOT_STATIC = re.compile(
    r"(?i)\b(flask|django|fastapi|express|node(?:\.?js)?|laravel|symfony|wordpress|php|spring|rails|react|vue|"
    r"angular|next(?:\.?js)?|svelte|nuxt|mongo(?:db)?|postgres(?:ql)?|mysql|sqlite|backend|back-end|api\s+rest|"
    r"base\s+de\s+donn[ée]es|database|application\s+mobile|mobile\s+app|android|ios)\b")

_NON_LATIN = re.compile(r"[\u0400-\u04FF\u0590-\u06FF\u0900-\u097F\u0E00-\u0E7F\u3040-\u30FF\u3400-\u9FFF\uAC00-\uD7AF]")


# ------------------------------------------------------------------
# Aides
# ------------------------------------------------------------------
def _last(history: List[Dict[str, str]], role: str) -> str:
    for h in reversed(history or []):
        if h.get('role') == role and (h.get('content') or '').strip():
            return h['content'].strip()
    return ''


def _earlier_user_messages(history: List[Dict[str, str]], n: int = 6) -> List[str]:
    users = [(h.get('content') or '').strip() for h in (history or []) if h.get('role') == 'user']
    users = [u for u in users if u]
    return users[-n:]


_FILLER = re.compile(r"(?i)\b(donc|alors|le|la|les|l|moi|me|et|puis|sur|en|ligne|please|s'il|te|plait|plaît|now|it|the|and|then|on|"
                     r"y|a|au|aux|de|du|des|un|une|mon|ma|mes|site|web|projet|project|app|application)\b")


def _is_order_only(u: str) -> bool:
    """« Donc crée et mets-le en ligne sur render » : un ordre, sans sujet (le sujet est plus haut dans la conversation)."""
    rest = _FILLER.sub(' ', _PROVIDER_RX.sub(' ', _HOST_ANY.sub(' ', _CREATE_ANY.sub(' ', u))))
    return len(re.sub(r"[^A-Za-zÀ-ÿ]", '', rest)) < 15


def _subject_request(history: List[Dict[str, str]]) -> str:
    """La demande de fond de l'utilisateur (ce qu'il veut construire), pas les ordres courts du type « mets-le en ligne »."""
    users = [u for u in _earlier_user_messages(history, 8) if len(u) >= 12 and not _CONFIRM.match(u)]
    if not users:
        return ''
    substantial = [u for u in users if len(u) >= 40 and not _is_order_only(u)]
    if substantial:                       # la plus récente demande détaillée
        best = substantial[-1]
    else:                                 # sinon la plus longue des dernières
        best = max(users[-3:], key=len)
    return re.sub(r'\s+', ' ', best)[:900]


def _explicit_static(text: str) -> bool:
    """DYNAMIQUE PAR DÉFAUT : un site n'est statique que si l'utilisateur le demande explicitement."""
    try:
        from request_planner import explicit_static
        return bool(explicit_static(text))
    except Exception:
        return False


def _static_for(text: str, history: List[Dict[str, str]], extra: str = '') -> bool:
    """Le dernier choix EXPLICITE de l'utilisateur est « statique » ? On lit ses vrais mots (messages récents + message
    courant), pas seulement la reformulation de l'IA : « oui » après « je veux un projet static » reste statique."""
    try:
        from request_planner import static_choice
        texts = _earlier_user_messages(history, 4) + ([extra] if extra else []) + [text or '']
        return static_choice(texts) is True
    except Exception:
        return False


_STATIC_MARK = "(Site STATIQUE : HTML, CSS et JavaScript uniquement, sans backend.)"


def _compose_prompt(base: str, current: str, host: bool, provider: Optional[str], static: bool = False) -> str:
    """Demande autonome envoyée à la génération. La consigne d'hébergement est placée EN TÊTE pour que
    la détection « héberge-le » ne soit jamais annulée par une négation voisine. Si l'utilisateur a demandé un
    site STATIQUE, c'est écrit dans la demande (la reformulation ne doit jamais perdre ce choix)."""
    parts = []
    if host:
        parts.append(f"Héberge-le en ligne sur {provider}." if provider else "Héberge-le en ligne.")
    base = (base or '').strip()
    cur = (current or '').strip()
    if base and cur and base.lower() not in cur.lower() and not _CONFIRM.match(cur):
        parts.append(base)
        parts.append(f"Précision de l'utilisateur : {cur}")
    else:
        parts.append(base or cur)
    out = ' '.join(p for p in parts if p)
    if static and not _explicit_static(out):
        out = f"{out} {_STATIC_MARK}"
    return out[:MAX_PROMPT]


def _provider_from(*texts: str) -> Optional[str]:
    for t in texts:
        m = _PROVIDER_RX.search(t or '')
        if m:
            return m.group(1).lower()
    return None


# ------------------------------------------------------------------
# Question « est-ce que tu peux créer un projet ? » : c'est une QUESTION, pas un ordre
# ------------------------------------------------------------------
_CAP_OPENER = re.compile(r"""(?ix)^\W*(?:
    est[-\s]?ce\s+qu(?:e|['’])\s*(?:tu|vous|il|elle|l['’]ia|ça|ca|on)?\s*(?:peu[xt]|pouvez|sai[ts]|savez|arrives?|arrivez|est\s+capable)
  | (?:peu[xt]|pouvez|sais|savez)[-\s]+(?:tu|vous|il|elle)\b
  | (?:tu|vous|il|elle)\s+(?:peu[xt]|pouvez|sais|savez)\b
  | (?:es[-\s]tu|[êe]tes[-\s]vous)\s+capable
  | est[-\s]il\s+possible | c['’]est\s+possible
  | can\s+(?:you|u|it)\b | could\s+you | are\s+you\s+able | is\s+it\s+possible | do\s+you\s+(?:know\s+how|support)
  | puedes | podr[ií]as | eres\s+capaz | es\s+posible
  | kannst\s+du | k[öo]nnen\s+sie
)""")

# Mots « vides » d'une demande sans sujet : une fois retirés, il ne reste (presque) rien -> aucun sujet précisé.
_BARE_WORDS = re.compile(
    r"(?i)\b(est|ce|ça|ca|que|qu|tu|vous|il|elle|on|l|ia|peux|peut|pouvez|sais|savez|arrives?|arrivez|capable|possible|c|es|"
    r"de|d|me|moi|m|nous|svp|stp|merci|please|can|you|could|u|it|are|able|is|to|a|an|the|do|know|how|puedes|podr[ií]as|"
    r"un|une|des|du|le|la|les|projets?|projects?|proyectos?|sites?|sitios?|web|applications?|applis?|apps?|encore|aussi|"
    r"nouveau|nouvelle|new)\b")


def _is_bare(text: str, limit: int = 5) -> bool:
    """Aucun sujet précis : « crée-moi un projet », « est-ce que tu peux me créer un projet ? ».
    limit = nombre de lettres « utiles » tolérées (un type comme « statique » compte : c'est déjà un ordre précis)."""
    rest = _BARE_WORDS.sub(' ', _CREATE_ANY.sub(' ', text or ''))
    return len(re.sub(r"[^A-Za-zÀ-ÿ]", '', rest)) <= limit


CAPABILITY_STEER = (
    "[CONSIGNE SYSTÈME — ne la mentionne pas] L'utilisateur demande si tu peux créer un projet, ou n'a pas encore dit "
    "QUOI créer. Réponds NORMALEMENT, dans sa langue, en 3 à 6 lignes : oui, la plateforme peut créer le projet "
    "(code, dépôt Git, et mise en ligne s'il le souhaite). N'écris AUCUN code, ne lance RIEN, ne génère aucun projet. "
    "Propose les types possibles : site statique (HTML/CSS/JS, simple et rapide à mettre en ligne), site dynamique avec "
    "backend (Flask/FastAPI, base de données, comptes), API ou application. Termine par UNE seule question : quel type "
    "de projet veut-il, et pour quel sujet ? (il peut aussi donner un nom et demander la mise en ligne)."
)


def capability_question(prompt: str, history: List[Dict[str, str]], last_site: Optional[Dict[str, Any]],
                        attachments: Optional[list]) -> Optional[Dict[str, Any]]:
    """« Est-ce que tu peux me créer un projet ? » ou « crée un projet » SANS sujet : conversation normale (l'IA répond
    et propose les types de projet), la génération ne démarre pas. Retourne None si c'est un vrai ordre."""
    text = (prompt or '').strip()
    if not text or len(text) > 160 or attachments or '```' in text or last_site:
        return None
    if not (_CREATE_ANY.search(text) and re.search(
            r"(?i)\b(projets?|projects?|proyectos?|sites?|sitios?|web|applications?|applis?|apps?)\b", text)):
        return None
    opener = bool(_CAP_OPENER.search(text))
    # forme interrogative (« est-ce que tu peux… ») : question tant qu'aucun vrai sujet n'est donné ;
    # forme impérative (« crée un projet ») : ordre dès qu'un type ou un sujet est précisé
    if not _is_bare(text, 9 if opener else 5):
        return None                                   # un sujet est donné (« …pour mon restaurant ») : c'est un ordre
    if opener:
        return {'kind': None, 'static': True, 'reason': 'capability_question', 'steer': CAPABILITY_STEER}
    if _HOST_ANY.search(text) or _subject_request(history):
        return None                                   # « crée et mets-le en ligne » : le sujet est plus haut (règles suivantes)
    return {'kind': None, 'static': True, 'reason': 'needs_details', 'steer': CAPABILITY_STEER}


# ------------------------------------------------------------------
# Étage 2 : règles contextuelles
# ------------------------------------------------------------------
def contextual_rules(prompt: str, history: List[Dict[str, str]], last_site: Optional[Dict[str, Any]],
                     attachments: Optional[list]) -> Optional[Dict[str, Any]]:
    text = (prompt or '').strip()
    if not text or len(text) > 600 or attachments or '```' in text:
        return None
    if _QUESTION_START.search(text) or text.endswith('?'):
        return None

    # A) « crée et mets-le en ligne sur render » : verbe de création + mot d'hébergement, sans nom de site.
    if _CREATE_ANY.search(text) and _HOST_ANY.search(text) and not last_site:
        base = _subject_request(history)
        if base or re.search(r"(?i)\b(site|web|app|application|projet|project|page|portfolio)\b", text):
            static = _static_for(text, history, base)
            provider = _provider_from(text, base)
            return {'kind': 'create', 'static': static, 'static_explicit': static, 'reason': 'create+host',
                    'prompt': _compose_prompt(base, text, static, provider, static=static)}

    # B) confirmation courte (« oui ») après une proposition de l'assistant sur un site / un déploiement.
    if _CONFIRM.match(text):
        assistant = _last(history, 'assistant')
        if assistant and _PROPOSAL_IN_ASSISTANT.search(assistant[-400:]) and _TOPIC_IN_ASSISTANT.search(assistant[-600:]):
            base = _subject_request(history)
            if base:
                wants_host = bool(_HOST_ANY.search(assistant[-600:] + ' ' + base))
                static = _static_for(text, history, base)
                provider = _provider_from(assistant[-600:], base)
                if last_site:
                    return None                         # une carte existe déjà : l'étage 1 / le chat gère
                return {'kind': 'create', 'static': static, 'static_explicit': static, 'reason': 'confirm',
                        'prompt': _compose_prompt(base, '', wants_host and static, provider, static=static)}
    return None


# ------------------------------------------------------------------
# Étage 3 : classifieur IA court
# ------------------------------------------------------------------
_LLM_SYSTEM = (
    "Tu es un routeur d'intention. Lis la conversation et le DERNIER message de l'utilisateur (n'importe quelle "
    "langue, fautes de frappe possibles). Réponds UNIQUEMENT par un objet JSON, sans texte autour :\n"
    '{"intent":"create_site|create_project|host|edit|chat","host":true|false,"provider":"render|vercel|netlify|'
    'cloudflare|null","static":true|false,"request":"..."}\n'
    "- create_site : l'utilisateur veut qu'on CRÉE maintenant un site web (vitrine, portfolio, landing...), "
    "avec ou sans mise en ligne. Un « oui »/« ok »/« vas-y » qui répond à une proposition de création ou de déploiement "
    "de l'assistant compte aussi.\n"
    "- create_project : application, API, backend, site avec framework ou base de données à créer maintenant.\n"
    "- host : mettre en ligne un site déjà créé dans la conversation.\n"
    "- edit : modifier, mettre à jour, compléter ou transformer (ajouter un backend, des comptes, un dashboard...) un site ou "
    "projet DÉJÀ créé dans la conversation. Ce n'est JAMAIS create_*, même si le message contient « crée » ou « backend », "
    "sauf si l'utilisateur demande clairement un NOUVEAU site / un autre projet.\n"
    "- chat : tout le reste (question, explication, code à afficher dans la conversation, discussion, doute).\n"
    "host = true si l'utilisateur demande aussi (ou a accepté) la mise en ligne / l'hébergement / le déploiement. "
    "provider = la plateforme nommée, sinon null. static = true UNIQUEMENT si l'utilisateur demande explicitement un site "
    "statique (HTML/CSS/JS sans backend) ; sinon false (les sites sont dynamiques par défaut).\n"
    "request = la demande COMPLÈTE et autonome à exécuter, reformulée dans la langue de l'utilisateur à partir de toute "
    "la conversation (sujet du site, nom, style, contraintes), sans pronoms vagues. Vide si intent = chat.\n"
    "En cas de doute réel : chat."
)


def _history_digest(history: List[Dict[str, str]], limit: int = 8, width: int = 500) -> str:
    rows = []
    for h in (history or [])[-limit:]:
        role = 'Utilisateur' if h.get('role') == 'user' else 'Assistant'
        flat = re.sub(r"\s+", " ", (h.get('content') or '')).strip()[:width]
        rows.append(f"{role}: {flat}")
    return '\n'.join(rows)


def _worth_asking(prompt: str, history: List[Dict[str, str]]) -> bool:
    """Préfiltre : on n'appelle le classifieur que si le message peut vraiment être une demande d'action."""
    text = (prompt or '').strip()
    if not text or len(text) > 700 or '```' in text:
        return False
    if _CONFIRM.match(text):
        return bool(_last(history, 'assistant'))
    if _NON_LATIN.search(text):
        return True                                   # langues que les règles ne couvrent pas : l'IA décide
    if _CREATE_ANY.search(text) or _HOST_ANY.search(text):
        return True
    return bool(re.search(r"(?i)\b(site|web|app|application|projet|project|portfolio|landing|page|sitio|p[áa]gina)\b", text)
                and len(text) < 300)


def llm_classify(prompt: str, history: List[Dict[str, str]], last_site: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    try:
        from handlers import get_forge_engine
        engine = get_forge_engine()
        if not engine:
            return None
        has_site = 'oui' if last_site else 'non'
        user_block = (f"Un site/projet a déjà été créé dans cette conversation : {has_site}.\n\n"
                      f"Conversation récente :\n{_history_digest(history)}\n\n"
                      f"DERNIER message de l'utilisateur :\n{(prompt or '').strip()[:700]}")
        raw = engine._call_via_model_catalog(
            [{'role': 'system', 'content': _LLM_SYSTEM}, {'role': 'user', 'content': user_block}],
            model_id=None, max_tokens=400, timeout=LLM_TIMEOUT_S, error_out=[], require=None,
            max_continuations=0, fast_sites=True, total_budget=LLM_TIMEOUT_S + 4, max_models=3) or ''
    except Exception as e:
        logger.warning(f"[Intent] classifieur indisponible: {e}")
        return None
    raw = re.sub(r"(?is)<think>.*?(?:</think>|$)", '', raw)
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _from_llm(data: Dict[str, Any], prompt: str, history: List[Dict[str, str]],
              last_site: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    intent = str(data.get('intent') or 'chat').strip().lower()
    host = bool(data.get('host'))
    provider = str(data.get('provider') or '').strip().lower()
    provider = provider if provider in ('render', 'vercel', 'netlify', 'cloudflare') else None
    request = re.sub(r'\s+', ' ', str(data.get('request') or '')).strip()
    if intent in ('create_site', 'create_project'):
        # Un site existe déjà et la demande le fait évoluer : on le MET À JOUR, on ne crée pas un nouveau projet.
        if last_site:
            try:
                from chat_site_builder import wants_update_existing
                if wants_update_existing(prompt, last_site):
                    return {'kind': 'edit', 'static': False, 'reason': 'update_existing', 'prompt': request or None}
            except Exception:
                pass
        # Le choix « statique » vaut pour un SITE comme pour un PROJET (avant : seulement create_site -> « projet static »
        # devenait dynamique). On se fie aux vrais mots de l'utilisateur ; l'IA seule n'est crue que pour les langues
        # que les règles ne lisent pas (arabe, chinois, russe...).
        static = _static_for(prompt, history, request) or (
            bool(data.get('static')) and bool(_NON_LATIN.search(prompt or '')) and not _NOT_STATIC.search(request or ''))
        base = request or _subject_request(history) or prompt
        return {'kind': 'create', 'static': static, 'static_explicit': static, 'reason': 'llm',
                'prompt': _compose_prompt(base, '', host and static, provider, static=static)}
    if intent == 'host' and last_site:
        return {'kind': 'host', 'static': True, 'reason': 'llm'}
    if intent == 'edit' and last_site:
        return {'kind': 'edit', 'static': False, 'reason': 'llm', 'prompt': request or None}
    return None


# ------------------------------------------------------------------
# Point d'entrée
# ------------------------------------------------------------------
_STOP = re.compile(r"(?i)^\W*(stop|stoppe\w*|arr[eê]te\w*|annule\w*|cancel|abort|interromp\w*|halt)\b")


def route(prompt: str, attachments: Optional[list], history: Optional[List[Dict[str, str]]],
          last_site: Optional[Dict[str, Any]], user_id: Optional[int] = None,
          structural_only: bool = False, allow_llm: bool = True) -> Optional[Dict[str, Any]]:
    """Routeur À RÈGLES (ancienne méthode). Depuis decide(), il ne sert plus que :
       - structural_only=True : arrêt (« stop ») et dépôt Git NOMMÉ dans le message (adresse, owner/nom) -> sinon None ;
       - sinon (repli) : quand le classifieur IA est indisponible, avec allow_llm=False."""
    history = history or []
    from chat_site_builder import classify_request

    # 0) ARRÊT : « stop », « arrête », « annule » alors qu'une mise à jour de dépôt tourne -> on l'arrête (rien n'est écrit)
    if user_id and not attachments and _STOP.match((prompt or '').strip()) and len((prompt or '').strip()) <= 80:
        try:
            import repo_editor
            if repo_editor.running_edit_ids(int(user_id)):
                return {'kind': 'cancel_edit', 'static': False, 'reason': 'stop_request'}
        except Exception as e:
            logger.warning(f"[Intent] arrêt: vérification impossible: {e}")

    if not structural_only:
        # 0 ter) « est-ce que tu peux créer un projet ? » / « crée un projet » sans sujet : l'IA répond et propose, rien ne démarre
        cap = capability_question(prompt, history, last_site, attachments)
        if cap:
            logger.info(f"[Intent] {cap['reason']} : conversation normale (aucune création lancée)")
            return cap

        # 0 quater) « puis-je me coder une application ? » / « est-il possible de… » : une QUESTION, pas un ordre.
        try:
            from question_intent import possibility_question
            poss = possibility_question(prompt, history, last_site, attachments)
            if poss:
                logger.info("[Intent] question de possibilité : réponse en texte, aucun code ni génération")
                return poss
        except Exception as e:
            logger.warning(f"[Intent] détection des questions de possibilité en échec: {e}")

    def _repo_decision():
        """« mets à jour le dépôt X » : le SYSTÈME lance la mise à jour (ou demande confirmation). None si ce n'est pas une telle demande."""
        if not user_id or attachments:
            return None
        try:
            import repo_assistant
            upd = repo_assistant.detect_repo_update(int(user_id), prompt, history)
            if upd:
                logger.info(f"[Intent] mise à jour du dépôt {upd['repo']['full']} demandée dans la conversation")
                if upd.get('confirm_needed'):
                    return {'kind': 'edit_repo_confirm', 'static': False, 'repo': upd['repo'], 'prompt': upd.get('request') or prompt,
                            'protected': bool(upd.get('protected')), 'reason': 'repo_update_confirm'}
                return {'kind': 'edit_repo', 'static': False, 'repo': upd['repo'], 'prompt': upd['instructions'],
                        'reason': 'repo_update'}
        except Exception as e:
            logger.warning(f"[Intent] détection mise à jour de dépôt en échec: {e}")
        return None

    # 0 bis) un dépôt est NOMMÉ dans le message (adresse GitHub, owner/nom) : il passe AVANT « le dernier site de la conversation »
    explicit = None
    if user_id and not attachments:
        try:
            import repo_assistant
            explicit = repo_assistant.explicit_repo_in_message(int(user_id), prompt)
        except Exception:
            explicit = None
        if explicit:
            dec = _repo_decision()
            if dec:
                return dec

    if structural_only:
        return None

    # 1) règles strictes
    decision = classify_request(prompt, attachments, history, last_site)
    if decision.get('kind'):
        # Sécurité : une demande de modification qui nomme un dépôt ne doit JAMAIS partir sur un autre dépôt (le dernier de la conversation).
        if explicit and decision.get('kind') in ('edit', 'create', 'host'):
            logger.info(f"[Intent] dépôt nommé {explicit.get('full_name')} : confirmation au lieu de « {decision.get('kind')} » implicite")
            return {'kind': 'edit_repo_confirm', 'static': False,
                    'repo': {'full': explicit.get('full_name') or explicit.get('name'), 'platform': (explicit.get('platform') or 'github').lower(),
                             'url': explicit.get('url')},
                    'prompt': (prompt or '')[:400], 'reason': 'explicit_repo_guard'}
        return decision
    if decision.get('reason') == 'code_in_chat':        # « donne-moi le code ici » : on respecte
        return decision

    # 1 bis) « mets à jour le site / le dépôt X » alors qu'on parle d'un dépôt Git de l'utilisateur
    dec = _repo_decision()
    if dec:
        return dec

    # 2) règles contextuelles
    try:
        ctx = contextual_rules(prompt, history, last_site, attachments)
        if ctx:
            logger.info(f"[Intent] règle contextuelle: {ctx.get('reason')}")
            return ctx
    except Exception as e:
        logger.warning(f"[Intent] règles contextuelles en échec: {e}")

    # 3) classifieur IA (ambigu, autre langue, faute de frappe...)
    if allow_llm and not attachments and _worth_asking(prompt, history):
        data = llm_classify(prompt, history, last_site)
        if data:
            out = _from_llm(data, prompt, history, last_site)
            if out:
                logger.info(f"[Intent] classifieur IA: {data.get('intent')} (hébergement={data.get('host')})")
                return out
    return decision


# ======================================================================
# decide() — POINT D'ENTRÉE : le modèle comprend, le système confirme avant d'agir
# ======================================================================
def _action_decision(action: str, static: bool, host: bool, provider: Optional[str], request: str,
                     prompt: str, last_site: Optional[Dict[str, Any]], reason: str, locked: bool = True) -> Optional[Dict[str, Any]]:
    """Décision EXÉCUTABLE (création ou mise en ligne), après accord de l'utilisateur."""
    if action == 'host':
        return {'kind': 'host', 'static': True, 'reason': reason} if last_site else None
    if action == 'create':
        base = request or prompt
        return {'kind': 'create', 'static': static, 'static_explicit': static and locked, 'mode_locked': locked, 'reason': reason,
                'prompt': _compose_prompt(base, '', host and static, provider, static=static)}
    return None


def _sanitize_confirmed(raw: Any) -> Optional[Dict[str, Any]]:
    """Valide la charge « confirmed » envoyée par le bouton de la carte (jamais fiable telle quelle)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return None
    if not isinstance(raw, dict):
        return None
    action = str(raw.get('action') or '').strip().lower()
    if action not in ('create', 'host'):
        return None
    provider = str(raw.get('provider') or '').strip().lower()
    return {'action': action, 'static': bool(raw.get('static')), 'host': bool(raw.get('host')),
            'provider': provider if provider in ('render', 'vercel', 'netlify', 'cloudflare') else None,
            'request': re.sub(r'\s+', ' ', str(raw.get('request') or '')).strip()[:3500],
            'locked': bool(raw.get('locked'))}


def decide(prompt: str, attachments: Optional[list], history: Optional[List[Dict[str, str]]],
           last_site: Optional[Dict[str, Any]], user_id: Optional[int] = None,
           confirmed: Any = None) -> Dict[str, Any]:
    """
    Que doit faire le système ? Retourne une décision :
      {'kind': None, 'style': 'talk'|'code', 'plugins': [...]}      -> l'IA répond (aucune action)
      {'kind': 'confirm_action', 'action': 'create'|'host', ...}    -> carte « Créer ? » (aucune action tant qu'on n'a pas cliqué)
      {'kind': 'create'|'host'|'edit'|'zip', ...}                   -> action (accord explicite, ou action sans risque)
      + les décisions structurelles de route() (arrêt, dépôt nommé).
    Règle d'or : au moindre doute -> {'kind': None} (l'IA répond, rien n'est lancé).
    """
    history = history or []

    # 0) bouton de la carte cliqué : l'accord est explicite
    ok = _sanitize_confirmed(confirmed)
    if ok:
        dec = _action_decision(ok['action'], ok['static'], ok['host'], ok['provider'], ok['request'], prompt, last_site, 'confirmed',
                               locked=ok['locked'])
        if dec:
            logger.info(f"[Intent] confirmé par bouton : {ok['action']}")
            return dec

    # 0 bis) demande de FICHIER (PDF, Excel, PowerPoint, graphique...) : conversation normale, l'IA utilise FileStudio.
    #        Jamais la carte « Créer ce site ? », même si le sujet du document est une plateforme ou une application.
    try:
        import filestudio_tools
        if not attachments and filestudio_tools.looks_like_file_request(prompt):
            logger.info("[Intent] demande de fichier -> FileStudio (aucune création de projet)")
            return {'kind': None, 'style': 'talk', 'plugins': [], 'reason': 'file_request'}
    except Exception as e:
        logger.debug(f"[Intent] détection fichier indisponible: {e}")

    # 1) décisions STRUCTURELLES (sans langue ni mot-clé) : arrêt d'une mise à jour, dépôt Git nommé
    try:
        structural = route(prompt, attachments, history, last_site, user_id=user_id, structural_only=True)
    except Exception as e:
        logger.warning(f"[Intent] règles structurelles en échec: {e}")
        structural = None
    if structural and structural.get('kind'):
        return structural

    # 2) COMPRENDRE : le modèle lit le message (toute langue)
    sem = None
    try:
        import intent_llm
        if intent_llm.worth_classifying(prompt, attachments):
            data = intent_llm.classify(prompt, history, last_site, user_id)
            sem = data
    except Exception as e:
        logger.warning(f"[Intent] classifieur sémantique en échec: {e}")

    if sem is None:
        # 3) REPLI (modèle indisponible / pas de texte à classer) : anciennes règles, SANS les actions lourdes automatiques :
        #    une création ou une mise en ligne passe quand même par la carte de confirmation.
        try:
            legacy = route(prompt, attachments, history, last_site, user_id=user_id, allow_llm=False) or {'kind': None}
        except Exception as e:
            logger.warning(f"[Intent] repli en échec: {e}")
            legacy = {'kind': None}
        if not legacy.get('kind'):
            try:
                import zip_builder
                if not attachments and zip_builder.wants_zip(prompt):
                    return {'kind': 'zip', 'static': True, 'reason': 'fallback_zip', 'prompt': prompt}
            except Exception:
                pass
        return _gate(legacy, prompt, last_site, from_legacy=True)

    intent = sem['intent']
    logger.info(f"[Intent] compris par l'IA : {intent} (type={sem['project_type'] or '-'}, accepté={sem['accepted']}, plugins={sem['plugins']})")

    # dépôt Git nommé dans le message : jamais d'action implicite sur « le dernier site de la conversation »
    if intent in ('create', 'edit', 'host') and user_id and not attachments:
        try:
            import repo_assistant
            explicit = repo_assistant.explicit_repo_in_message(int(user_id), prompt)
        except Exception:
            explicit = None
        if explicit:
            return {'kind': 'edit_repo_confirm', 'static': False,
                    'repo': {'full': explicit.get('full_name') or explicit.get('name'), 'platform': (explicit.get('platform') or 'github').lower(),
                             'url': explicit.get('url')},
                    'prompt': (prompt or '')[:400], 'reason': 'explicit_repo_guard'}

    if intent == 'zip':                    # sans risque : un fichier temporaire, aucun dépôt, aucune mise en ligne
        return {'kind': 'zip', 'static': True, 'reason': 'llm', 'prompt': sem['request'] or prompt}
    if intent == 'edit':
        return {'kind': 'edit', 'static': False, 'reason': 'llm', 'prompt': sem['request'] or None}
    if intent in ('create', 'host'):
        static = sem['project_type'] != 'app'
        if sem['accepted']:                # l'utilisateur vient d'accepter la proposition de l'assistant
            dec = _action_decision(intent, static, sem['host'], sem['provider'], sem['request'], prompt, last_site, 'llm_accepted')
            if dec:
                return dec
        return {'kind': 'confirm_action', 'static': static, 'action': intent, 'host': sem['host'], 'provider': sem['provider'],
                'project_type': 'app' if not static else 'website', 'request': sem['request'] or (prompt or '')[:600],
                'text': sem['confirm_text'], 'reason': 'llm_confirm', 'locked': True}
    return {'kind': None, 'static': True, 'reason': 'llm_chat', 'style': sem['style'], 'plugins': sem['plugins']}


def _gate(decision: Dict[str, Any], prompt: str, last_site: Optional[Dict[str, Any]], from_legacy: bool = False) -> Dict[str, Any]:
    """Filet de sécurité : une décision de création / hébergement issue des règles passe par la carte de confirmation."""
    if not decision or decision.get('kind') not in ('create', 'host'):
        return decision or {'kind': None}
    if decision.get('reason') in ('confirm', 'confirmed', 'llm_accepted') or decision.get('confirmed'):
        return decision
    kind = decision['kind']
    static = bool(decision.get('static', True))
    return {'kind': 'confirm_action', 'static': static, 'action': kind, 'host': kind == 'host', 'provider': None,
            'project_type': 'website' if static else 'app', 'request': (decision.get('prompt') or prompt or '')[:600],
            'text': '', 'reason': 'legacy_confirm', 'locked': False}

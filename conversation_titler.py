"""
conversation_titler.py
======================
Donne un VRAI nom à chaque nouvelle discussion (au lieu de recopier le début du premier message).

Fonctionnement
  1. À l'envoi du premier message d'une nouvelle discussion, un thread demande à un modèle rapide
     (même chemin que le reste de Forge : model_catalog, clés dans les variables d'environnement)
     un titre court (2 à 6 mots), dans la langue de l'utilisateur.
  2. Si le message est trop vague (« bonjour », « salut »…), on attend la réponse de l'IA et on
     nomme la discussion d'après l'échange complet.
  3. Si aucun modèle ne répond, un titre de secours est construit à partir du message
     (sans formules de politesse, 6 mots maximum) : une discussion n'a jamais de titre brut coupé.
  4. Le titre n'est écrit QUE si la discussion porte encore le nom par défaut : un nom choisi par
     l'utilisateur (« Rename ») n'est jamais écrasé.

API
  is_placeholder(title)                         True si le titre est le nom par défaut
  fallback_title(message)                       titre de secours, sans appel réseau
  needs_answer_context(message)                 True si le message seul ne suffit pas à nommer la discussion
  generate_title(user_msg, assistant_msg='')    titre IA, sinon titre de secours
  schedule_title(app, user_id, conversation_id, user_msg, assistant_msg='', on_title=None)
                                                lance le travail en arrière-plan (dédoublonné)
"""

import logging
import re
import threading
from typing import Callable, Optional

logger = logging.getLogger(__name__)

PLACEHOLDER = 'Nouvelle discussion'
_PLACEHOLDERS = {'', 'nouvelle discussion', 'nouvelle conversation', 'new chat', 'new conversation',
                 'nuevo chat', 'nueva conversación', 'nueva conversacion'}
MAX_TITLE_CHARS = 60
MAX_TITLE_WORDS = 7

_inflight = set()                    # (user_id, conversation_id) en cours de nommage
_inflight_lock = threading.Lock()

_SYSTEM = (
    "Tu écris le titre d'une discussion dans une application de chat.\n"
    "Règles strictes :\n"
    "- 2 à 6 mots, 60 caractères maximum.\n"
    "- Même langue que le message de l'utilisateur.\n"
    "- Il décrit le SUJET ou l'objectif (ex. « Site vitrine pour restaurant », « Erreur import forge_engine »), "
    "pas la forme de la demande.\n"
    "- Pas de guillemets, pas de point final, pas d'emoji, pas de Markdown.\n"
    "- N'écris jamais « Conversation sur », « Discussion à propos de », « Title: ».\n"
    "- Réponds UNIQUEMENT par le titre, sur une seule ligne."
)

# Formules de politesse / de remplissage retirées du titre de secours (début de message).
_LEAD_FILLER = re.compile(
    r"^\s*(?:(?:bonjour|bonsoir|salut|coucou|hello|hi|hey|hola|buenas)\b[\s,!.:-]*)*"
    r"(?:(?:s'il (?:te|vous) pla[iî]t|svp|stp|please|por favor)[\s,]*)?"
    r"(?:(?:peux[- ]tu|pouvez[- ]vous|pourrais[- ]tu|pourriez[- ]vous|can you|could you|would you|puedes|podr[ií]as)\s+(?:(?:me|moi|nous|please)\s+)?)?"
    r"(?:(?:je (?:voudrais|veux|souhaite|aimerais|cherche à)|j'aimerais|j'ai besoin (?:de|d')|i (?:want|need|would like)(?: to)?|"
    r"quiero|necesito|me gustar[ií]a)\s+)?"
    r"(?:(?:m'|me |moi )?(?:aider|help)\s+(?:(?:me|moi|nous|us)\s+)?(?:(?:à|a|to|with|avec)\s+)?)?",
    re.IGNORECASE,
)
_GREETING_ONLY = re.compile(
    r"^\s*(?:bonjour|bonsoir|salut|coucou|hello|hi|hey|hola|buenas|yo|test|ok|merci|thanks|"
    r"[çc]a va|comment [çc]a va|how are you)[\s!.?,]*$", re.IGNORECASE)
_URL = re.compile(r"https?://\S+")
_CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)


_TRAILING_STOP = {
    'de', 'du', 'des', 'd', 'le', 'la', 'les', 'un', 'une', 'et', 'ou', 'à', 'a', 'au', 'aux', 'en', 'sur', 'pour',
    'avec', 'sans', 'dans', 'par', 'que', 'qui', 'mon', 'ma', 'mes', 'ton', 'ta', 'tes', 'ce', 'cet', 'cette',
    'the', 'an', 'of', 'to', 'in', 'on', 'for', 'with', 'and', 'or', 'from', 'my', 'your', 'about', 'that',
    'el', 'los', 'las', 'una', 'y', 'o', 'con', 'para', 'por', 'del', 'al', 'mi', 'tu',
}


def _trim_dangling(words: list) -> list:
    """Retire les mots de liaison laissés en fin de titre par la coupe (« Site de VPN avec » -> « Site de VPN »)."""
    out = list(words)
    while len(out) > 2 and re.sub(r"[^\w]", '', out[-1].lower().split("'")[-1]) in _TRAILING_STOP:
        out.pop()
    return out


# ------------------------------------------------------------------
# Utilitaires purs (testables sans base ni réseau)
# ------------------------------------------------------------------
def is_placeholder(title: Optional[str]) -> bool:
    return (title or '').strip().lower() in _PLACEHOLDERS


def _words(text: str) -> list:
    return [w for w in re.split(r"\s+", (text or '').strip()) if w]


def clean_title(raw: str) -> str:
    """Nettoie la réponse d'un modèle : une ligne, sans guillemets / Markdown / préfixe, 7 mots max."""
    text = (raw or '').strip()
    if not text:
        return ''
    text = _CODE_FENCE.sub(' ', text)
    text = text.splitlines()[0] if text.splitlines() else text
    text = re.sub(r"^\s*(?:titre|title|título|titulo|nom|name)\s*[:：-]\s*", '', text, flags=re.IGNORECASE)
    text = re.sub(r"[*`#>]+", '', text)
    text = re.sub(r"(?<!\w)_+|_+(?!\w)", '', text)          # _emphase_ retirée, forge_engine conservé
    text = text.strip().strip('"\'«»“”‘’').strip()
    text = re.sub(r"[\s.:;,!?…-]+$", '', text)
    words = _words(text)
    if len(words) > MAX_TITLE_WORDS:
        text = ' '.join(_trim_dangling(words[:MAX_TITLE_WORDS]))
    if len(text) > MAX_TITLE_CHARS:
        text = text[:MAX_TITLE_CHARS].rsplit(' ', 1)[0].strip() or text[:MAX_TITLE_CHARS]
    if re.search(r"(?i)(je ne peux pas|i can'?t|as an ai|en tant qu['’]ia|je suis désolé|i'm sorry)", text):
        return ''
    return text[:1].upper() + text[1:] if text else ''


def needs_answer_context(message: str) -> bool:
    """Un message trop court ou une simple salutation ne permet pas de nommer la discussion."""
    text = _URL.sub(' ', _CODE_FENCE.sub(' ', message or '')).strip()
    if not text or _GREETING_ONLY.match(text):
        return True
    return len(_words(text)) < 3


def fallback_title(message: str) -> str:
    """Titre de secours sans réseau : premier sujet de la phrase, sans politesse, 6 mots maximum."""
    text = _URL.sub(' ', _CODE_FENCE.sub(' ', message or ''))
    text = re.sub(r"\s+", ' ', text).strip()
    if not text:
        return PLACEHOLDER
    first = re.split(r"(?<=[.!?…])\s+|\n", text, maxsplit=1)[0]
    stripped = _LEAD_FILLER.sub('', first).strip(" ,;:-–—")
    if len(_words(stripped)) < 2:                      # tout a été retiré : on garde la phrase d'origine
        stripped = first.strip()
    words = _trim_dangling(_words(stripped)[:6])
    title = ' '.join(words)
    title = re.sub(r"[\s.:;,!?…-]+$", '', title)
    if not title:
        return PLACEHOLDER
    return title[:1].upper() + title[1:MAX_TITLE_CHARS]


# ------------------------------------------------------------------
# Appel du modèle
# ------------------------------------------------------------------
def _ask_model(messages: list) -> str:
    try:
        from handlers import get_forge_engine
        engine = get_forge_engine()
        if engine is None:
            return ''
        return engine._call_via_model_catalog(
            messages, model_id=None, max_tokens=60, timeout=12, error_out=[], require=None,
            max_continuations=0, fast_sites=True, total_budget=16, max_models=3) or ''
    except Exception as e:
        logger.warning(f"[Titler] modèle indisponible: {e}")
        return ''


def generate_title(user_message: str, assistant_message: str = '') -> str:
    """Titre IA ; si le modèle ne répond pas ou répond mal, titre de secours."""
    user_part = (_CODE_FENCE.sub(' [code] ', user_message or '')).strip()[:1200]
    context = f"Message de l'utilisateur :\n{user_part}"
    answer_part = (_CODE_FENCE.sub(' [code] ', assistant_message or '')).strip()[:600]
    if answer_part:
        context += f"\n\nDébut de la réponse de l'assistant :\n{answer_part}"
    raw = _ask_model([{'role': 'system', 'content': _SYSTEM}, {'role': 'user', 'content': context}])
    title = clean_title(raw)
    if title and not is_placeholder(title):
        return title
    base = fallback_title(user_message)
    if is_placeholder(base) and assistant_message:
        base = fallback_title(assistant_message)
    return base


# ------------------------------------------------------------------
# Écriture en base + travail d'arrière-plan
# ------------------------------------------------------------------
def apply_title(app, user_id, conversation_id: str, title: str) -> bool:
    """Écrit le titre SEULEMENT si la discussion porte encore le nom par défaut."""
    if not title or is_placeholder(title):
        return False
    try:
        from models import db, ChatSession
        with app.app_context():
            uid = int(user_id)
            sess = ChatSession.query.filter_by(user_id=uid, session_uuid=str(conversation_id)).first()
            if sess is None or not is_placeholder(sess.title):
                return False                         # introuvable, ou déjà nommée (par l'IA ou par l'utilisateur)
            sess.title = title[:255]
            db.session.commit()
            logger.info(f"[Titler] discussion {str(conversation_id)[:8]} nommée : {title}")
            return True
    except Exception as e:
        logger.warning(f"[Titler] écriture du titre impossible: {e}")
        try:
            from models import db
            db.session.rollback()
        except Exception:
            pass
        return False


def schedule_title(app, user_id, conversation_id: str, user_message: str, assistant_message: str = '',
                   on_title: Optional[Callable[[str], None]] = None) -> bool:
    """Lance le nommage en arrière-plan. Retourne False si un nommage est déjà en cours pour cette discussion."""
    key = (int(user_id), str(conversation_id))
    with _inflight_lock:
        if key in _inflight:
            return False
        _inflight.add(key)

    def run():
        try:
            title = generate_title(user_message, assistant_message)
            if apply_title(app, user_id, conversation_id, title) and on_title:
                try:
                    on_title(title)
                except Exception:
                    pass
        except Exception as e:
            logger.warning(f"[Titler] échec du nommage: {e}")
        finally:
            with _inflight_lock:
                _inflight.discard(key)

    threading.Thread(target=run, daemon=True, name=f'titler-{str(conversation_id)[:8]}').start()
    return True


def schedule_title_if_unnamed(app, user_id, conversation_id: str, assistant_message: str = '',
                              on_title: Optional[Callable[[str], None]] = None) -> bool:
    """Après la réponse de l'IA : si la discussion porte encore le nom par défaut, la nomme d'après l'échange.
    Ne fait rien (et n'appelle aucun modèle) si elle a déjà un nom."""
    try:
        from models import ChatMessage, ChatSession
        with app.app_context():
            uid = int(user_id)
            sess = ChatSession.query.filter_by(user_id=uid, session_uuid=str(conversation_id)).first()
            if sess is None or not is_placeholder(sess.title):
                return False
            first_user = (ChatMessage.query.filter_by(user_id=uid, conversation_id=str(conversation_id), role='user')
                          .order_by(ChatMessage.timestamp.asc()).first())
            user_text = (first_user.content if first_user and first_user.content else '') or ''
        if not user_text.strip() and not (assistant_message or '').strip():
            return False
        return schedule_title(app, user_id, conversation_id, user_text, assistant_message, on_title=on_title)
    except Exception as e:
        logger.warning(f"[Titler] nommage après réponse impossible: {e}")
        return False

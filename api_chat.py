"""
api_chat.py — Chat via l'API publique Mindus Forge (POST /api/v1/chat/...) avec des LIMITES RÉELLES PAR MODÈLE.

Objectif : qu'un utilisateur puisse discuter avec l'IA par clé API SANS JAMAIS te faire perdre d'argent.

────────────────────────────────────────────────────────────────────────────
GARDE-FOUS (appliqués dans cet ordre, avant le moindre appel payant)
────────────────────────────────────────────────────────────────────────────
 1. Modèle autorisé : connu du catalogue, pas bloqué (o1-preview l'est par défaut : ses « jetons de réflexion »
    ne sont pas plafonnables), disponible chez le fournisseur.
 2. Compte : un modèle PAYANT demande des crédits (solde ≥ 1) et un abonnement en règle. Un compte gratuit
    n'utilise que les modèles gratuits (ou ses crédits d'essai).
 3. Taille : entrée plafonnée en jetons PAR MODÈLE (TIER_LIMITS / MODEL_OVERRIDES) ; sortie plafonnée par modèle.
 4. Cadence : requêtes/minute par utilisateur ET par modèle ; requêtes/jour par modèle ; requêtes/jour au total
    (comptes gratuits ≠ comptes payants).
 5. Budget en euros : plafond du jour pour toute l'API, plafond du jour par utilisateur, plafond d'un seul appel
    (+ les plafonds généraux de ai_cost.check_budget).
 6. Pire cas : coût MAXIMAL de l'appel (entrée estimée + sortie maximale) calculé avant l'envoi. Si les crédits de
    l'utilisateur ne le couvrent pas × AI_TARGET_MARGIN_MULT, la sortie est RÉDUITE jusqu'à ce que ça passe ;
    sinon l'appel est refusé (402). On ne lance donc jamais un appel que l'utilisateur ne peut pas payer.
 7. Simultanéité : au plus 2 appels en cours par utilisateur et 8 en tout (par processus) → pas de dépassement
    en rafale avant que le débit ne soit enregistré.
 8. Repli : si le modèle demandé tombe en panne, on bascule SEULEMENT vers un modèle gratuit ou au pire cas
    ≤ celui du modèle demandé. Jamais vers un modèle plus cher.

Après la réponse : le coût réel est enregistré (ai_cost, action « api_chat ») et débité en crédits :
    max(crédit minimum du modèle, ai_cost.credits_for_cost(coût réel))   → chaque crédit rapporte ≥ 4× son coût IA.
Un modèle gratuit ne débite rien.

────────────────────────────────────────────────────────────────────────────
RÉGLAGES (variables d'environnement Render, toutes facultatives)
────────────────────────────────────────────────────────────────────────────
  API_CHAT_LIMITS_JSON               {"gpt-4o": {"rpm": 5, "daily": 50, "max_input_tokens": 8000, "max_output_tokens": 1024}}
  API_CHAT_BLOCKED_MODELS            o1-preview            (liste séparée par des virgules)
  API_CHAT_DEFAULT_MODEL             (vide = modèle par défaut du catalogue)
  API_CHAT_DAILY_BUDGET_EUR          10      plafond global du jour pour le chat API (0 = aucun)
  API_CHAT_USER_DAILY_BUDGET_EUR     2       plafond du jour par utilisateur payant
  API_CHAT_FREE_DAILY_BUDGET_EUR     0.2     plafond du jour par compte gratuit
  API_CHAT_MAX_REQUEST_COST_EUR      0.20    coût maximal d'UN appel (pire cas)
  API_CHAT_FREE_DAILY_REQUESTS       30      appels/jour, compte gratuit (tous modèles confondus)
  API_CHAT_PAID_DAILY_REQUESTS       1000    appels/jour, compte payant
  API_CHAT_USER_CONCURRENCY          2       appels simultanés par utilisateur
  API_CHAT_MAX_CONCURRENT            8       appels simultanés au total (par processus)
  API_CHAT_TIMEOUT_SECONDS           60      délai maximal d'un appel fournisseur
  API_CHAT_TOTAL_TIMEOUT_SECONDS     75      délai maximal, nouvelles tentatives comprises
  PROVIDER_MAX_ATTEMPTS              3       essais par modèle (pannes passagères seulement)
  PROVIDER_MAX_WAIT_SECONDS          20      attente maximale entre deux essais (au-delà : réponse 429 immédiate)
  GROQ_TPM_LIMIT                     8000    jetons/minute de votre compte Groq (borne la taille des requêtes ; 0 = aucune)
  MINDUS_API_REASONING_EFFORT        low     raisonnement GPT-OSS pour le chat API (low | medium | high)

⚠️ Les compteurs « par minute » et « simultanés » sont gardés en mémoire, par processus gunicorn (comme les
quotas de api_public_routes). Les compteurs « par jour » et les budgets viennent de la base (ai_cost_log).
"""
import json
import logging
import math
import os
import threading
import time
import uuid
from collections import deque
from datetime import datetime

import ai_cost
import provider_call

logger = logging.getLogger(__name__)

# ============================================================
# CONSTANTES
# ============================================================
ACTION = 'api_chat'                 # nom de l'action dans ai_cost_log et credit_ledger (admin : « API Chat »)
CHARS_PER_TOKEN_SAFE = 3.0          # estimation PRUDENTE des jetons d'entrée (ai_cost utilise 3,5)
MIN_OUTPUT_TOKENS = 64
DEFAULT_OUTPUT_TOKENS = 1024
MAX_MESSAGES = 40
MAX_SYSTEM_CHARS = 4000
MAX_MESSAGE_CHARS = 100_000
DEFAULT_SYSTEM_PROMPT = (
    "You are the AI assistant of Mindus Forge. Answer accurately and concisely, in the language of the user. "
    "If you are unsure, say so instead of guessing."
)


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


def _env_int(name, default):
    try:
        return int(float(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return int(default)


# ============================================================
# LIMITES PAR MODÈLE
# ============================================================
# Valeurs par palier. rpm = requêtes/minute/utilisateur/modèle ; daily = requêtes/jour/utilisateur/modèle.
# Pire cas d'UN appel (tarifs ai_cost) : gpt-4o-mini ≈ 0,005 € · claude-haiku ≈ 0,03 € · gpt-4o ≈ 0,06 € ·
# claude-sonnet ≈ 0,07 € · claude-opus ≈ 0,13 €  → tous sous API_CHAT_MAX_REQUEST_COST_EUR (0,20 €).
TIER_LIMITS = {
    'free':      {'max_input_tokens': 12000, 'max_output_tokens': 2048, 'rpm': 10, 'daily': 100},
    'fast':      {'max_input_tokens': 24000, 'max_output_tokens': 2048, 'rpm': 20, 'daily': 300},
    'versatile': {'max_input_tokens': 16000, 'max_output_tokens': 2048, 'rpm': 10, 'daily': 150},
    'powerful':  {'max_input_tokens': 6000,  'max_output_tokens': 1024, 'rpm': 3,  'daily': 25},
}

# Réglages propres à un modèle (prioritaires sur le palier).
MODEL_OVERRIDES = {
    'indpnsai':         {'max_input_tokens': 2000, 'max_output_tokens': 1024, 'rpm': 6, 'daily': 100},  # petit modèle auto-hébergé (4 096 de contexte)
    'claude-haiku-4.5': {'max_input_tokens': 16000},     # tarif d'entrée élevé pour un modèle « fast »
    'claude-opus-4.1':  {'max_input_tokens': 6000, 'max_output_tokens': 1024, 'rpm': 3, 'daily': 20},
}

_LIMIT_KEYS = ('max_input_tokens', 'max_output_tokens', 'rpm', 'daily')


def blocked_models():
    raw = os.environ.get('API_CHAT_BLOCKED_MODELS', 'o1-preview')
    return {m.strip() for m in raw.split(',') if m.strip()}


def _json_overrides():
    raw = os.environ.get('API_CHAT_LIMITS_JSON', '').strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        out = {}
        for mid, vals in (data or {}).items():
            if isinstance(vals, dict):
                out[str(mid)] = {k: int(v) for k, v in vals.items() if k in _LIMIT_KEYS and int(v) > 0}
        return out
    except Exception as e:
        logger.warning(f"API_CHAT_LIMITS_JSON illisible, ignoré : {e}")
        return {}


def limits_for(model):
    """Limites effectives d'un modèle du catalogue : palier → réglage du modèle → API_CHAT_LIMITS_JSON → bornes techniques."""
    tier = model.get('tier') or ('free' if model.get('is_free') else 'versatile')
    lim = dict(TIER_LIMITS.get(tier, TIER_LIMITS['versatile']))
    lim.update(MODEL_OVERRIDES.get(model.get('id'), {}))
    lim.update(_json_overrides().get(model.get('id'), {}))
    ctx = int(model.get('context_window') or 8192)
    catalog_out = int(model.get('max_tokens') or 2048)
    lim['max_output_tokens'] = max(MIN_OUTPUT_TOKENS, min(lim['max_output_tokens'], catalog_out, ctx // 2))
    lim['max_input_tokens'] = max(256, min(lim['max_input_tokens'], ctx - lim['max_output_tokens']))
    # Groq limite les JETONS PAR MINUTE (8 000 pour GPT-OSS) : une requête « entrée + sortie » plus grosse
    # est toujours refusée (HTTP 413), même si la fenêtre de contexte du modèle est bien plus grande.
    tpm = _env_int('GROQ_TPM_LIMIT', 8000)
    if tpm > 0 and provider_call.is_groq_gpt_oss(model):
        lim['max_output_tokens'] = max(MIN_OUTPUT_TOKENS, min(lim['max_output_tokens'], tpm // 3))
        lim['max_input_tokens'] = max(256, min(lim['max_input_tokens'], tpm - lim['max_output_tokens'] - 256))
    return lim


def public_limits(model):
    """Forme exposée par GET /models (champ « api_limits »)."""
    lim = limits_for(model)
    return {
        'chat_enabled': model.get('id') not in blocked_models(),
        'max_input_tokens': lim['max_input_tokens'],
        'max_output_tokens': lim['max_output_tokens'],
        'requests_per_minute': lim['rpm'],
        'requests_per_day': lim['daily'],
        'min_credits_per_request': 0 if model.get('is_free') else max(1, int(model.get('credit_cost') or 1)),
    }


# ============================================================
# ERREUR MÉTIER
# ============================================================
class ChatLimitError(Exception):
    """Refus (limite, crédits, taille, panne…). Traduit en réponse JSON par la route."""

    def __init__(self, status, code, message, details=None, retry_after=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.retry_after = retry_after


# ============================================================
# ESTIMATIONS
# ============================================================
def est_tokens(text):
    return int(math.ceil(len(text or '') / CHARS_PER_TOKEN_SAFE))


def messages_tokens(messages):
    return sum(est_tokens(m.get('content', '')) + 4 for m in messages)


def fit_history(history, budget_tokens):
    """Garde les messages d'historique les plus récents qui tiennent dans le budget ; commence toujours par un message « user »."""
    kept, total = [], 0
    for m in reversed(history or []):
        cost = est_tokens(m.get('content', '')) + 4
        if total + cost > budget_tokens:
            break
        kept.append(m)
        total += cost
    kept.reverse()
    while kept and kept[0].get('role') != 'user':
        kept.pop(0)
    return kept


def worst_case_cost(model, in_tokens, out_tokens):
    """Coût MAXIMAL en € d'un appel (entrée estimée + sortie au plafond). 0 pour un modèle gratuit."""
    return ai_cost.compute_cost_eur(model.get('provider'), model.get('provider_model'), int(in_tokens), int(out_tokens))[0]


def fit_output_to_budget(model, in_tokens, max_out, balance_credits, cost_cap_eur, check_credits=True):
    """
    Plus grande sortie ≤ max_out dont le pire cas respecte : le plafond d'un appel ET les crédits disponibles
    (au tarif ×AI_TARGET_MARGIN_MULT). Retourne (sortie, raison) ; raison ∈ {None, 'credits', 'request_cost'}.
    sortie == 0 → impossible, `raison` dit pourquoi.
    """
    if model.get('is_free'):
        return max_out, None
    out, reduced_by = max_out, None
    while out >= MIN_OUTPUT_TOKENS:
        cost = worst_case_cost(model, in_tokens, out)
        over_cost = cost_cap_eur > 0 and cost > cost_cap_eur
        over_credits = check_credits and ai_cost.credits_for_cost(cost) > balance_credits
        if not over_cost and not over_credits:
            return out, reduced_by
        if reduced_by is None:
            reduced_by = 'request_cost' if over_cost else 'credits'
        out = int(out * 0.75)
    cost_min = worst_case_cost(model, in_tokens, MIN_OUTPUT_TOKENS)
    if cost_cap_eur > 0 and cost_min > cost_cap_eur:
        return 0, 'request_cost'
    return 0, 'credits'


# ============================================================
# COMPTEURS EN MÉMOIRE : requêtes/minute et appels simultanés
# ============================================================
_RPM_LOCK = threading.Lock()
_RPM = {}                    # (user_id, model_id) -> deque[timestamps]
_FLIGHT_LOCK = threading.Lock()
_FLIGHT_USER = {}            # user_id -> appels en cours
_FLIGHT_TOTAL = [0]


def rpm_hit(user_id, model_id, limit):
    """Enregistre un appel. Retourne (autorisé, secondes_avant_nouvel_essai)."""
    now = time.time()
    with _RPM_LOCK:
        if len(_RPM) > 5000:
            for k in [k for k, d in _RPM.items() if not d or d[-1] < now - 60]:
                _RPM.pop(k, None)
        dq = _RPM.setdefault((user_id, model_id), deque())
        while dq and dq[0] <= now - 60:
            dq.popleft()
        if len(dq) >= limit:
            return False, max(1, int(dq[0] + 60 - now) + 1)
        dq.append(now)
        return True, 0


def acquire_slot(user_id):
    per_user = max(1, _env_int('API_CHAT_USER_CONCURRENCY', 2))
    total = max(1, _env_int('API_CHAT_MAX_CONCURRENT', 8))
    with _FLIGHT_LOCK:
        if _FLIGHT_USER.get(user_id, 0) >= per_user:
            return False, 'user'
        if _FLIGHT_TOTAL[0] >= total:
            return False, 'global'
        _FLIGHT_USER[user_id] = _FLIGHT_USER.get(user_id, 0) + 1
        _FLIGHT_TOTAL[0] += 1
        return True, None


def release_slot(user_id):
    with _FLIGHT_LOCK:
        n = _FLIGHT_USER.get(user_id, 0) - 1
        if n <= 0:
            _FLIGHT_USER.pop(user_id, None)
        else:
            _FLIGHT_USER[user_id] = n
        _FLIGHT_TOTAL[0] = max(0, _FLIGHT_TOTAL[0] - 1)


# ============================================================
# COMPTEURS EN BASE (ai_cost_log) : requêtes et dépense du jour
# ============================================================
def usage_today(user_id=None, provider_model=None):
    """(nombre d'appels, dépense en €) du jour UTC pour l'action api_chat. user_id=None → toute l'API."""
    try:
        from models import db
        from sqlalchemy import text
        midnight = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        sql = "SELECT COUNT(*), COALESCE(SUM(cost_eur), 0) FROM ai_cost_log WHERE action = :a AND created_at >= :t"
        params = {'a': ACTION, 't': midnight}
        if user_id is not None:
            sql += " AND user_id = :u"
            params['u'] = user_id
        if provider_model:
            sql += " AND model = :m"
            params['m'] = provider_model
        row = db.session.execute(text(sql), params).one()
        return int(row[0] or 0), float(row[1] or 0.0)
    except Exception as e:
        logger.debug(f"api_chat.usage_today ignoré : {e}")
        return 0, 0.0


# ============================================================
# VALIDATION DES ENTRÉES
# ============================================================
def clean_messages(raw):
    """Valide une liste [{role, content}] → (système, messages de conversation). Lève ValueError (message lisible)."""
    if not isinstance(raw, list) or not raw:
        raise ValueError('"messages" must be a non-empty array of {role, content} objects')
    if len(raw) > MAX_MESSAGES:
        raise ValueError(f'"messages" is limited to {MAX_MESSAGES} items')
    system_parts, convo = [], []
    for i, m in enumerate(raw):
        if not isinstance(m, dict):
            raise ValueError(f'messages[{i}] must be an object')
        role = str(m.get('role') or '').strip().lower()
        content = m.get('content')
        if role not in ('system', 'user', 'assistant'):
            raise ValueError(f'messages[{i}].role must be "system", "user" or "assistant"')
        if not isinstance(content, str) or not content.strip():
            raise ValueError(f'messages[{i}].content must be a non-empty string')
        if len(content) > MAX_MESSAGE_CHARS:
            raise ValueError(f'messages[{i}].content is longer than {MAX_MESSAGE_CHARS} characters')
        if role == 'system':
            system_parts.append(content.strip())
        else:
            convo.append({'role': role, 'content': content})
    if not convo or convo[-1]['role'] != 'user':
        raise ValueError('The last message must have role "user"')
    system = '\n\n'.join(system_parts)[:MAX_SYSTEM_CHARS] if system_parts else None
    return system, convo


def clean_user_text(content):
    if not isinstance(content, str) or not content.strip():
        raise ValueError('"content" is required (non-empty string)')
    if len(content) > MAX_MESSAGE_CHARS:
        raise ValueError(f'"content" is longer than {MAX_MESSAGE_CHARS} characters')
    return content


def validate_params(max_tokens, temperature):
    if max_tokens is not None:
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1:
            raise ValueError('"max_tokens" must be a positive integer')
    if temperature is not None:
        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or not (0 <= temperature <= 1.5):
            raise ValueError('"temperature" must be a number between 0 and 1.5')
    return max_tokens, temperature


# ============================================================
# APPEL FOURNISSEUR (avec repli limité aux modèles gratuits ou moins chers)
# ============================================================
def _get_engine():
    from handlers import get_chat_engine
    return get_chat_engine()


def _candidates(engine, requested, in_tokens, out_tokens, blocked):
    """Modèles à essayer : le demandé d'abord, puis le repli SANS jamais dépasser son pire cas."""
    import model_catalog
    ref_cost = worst_case_cost(requested, in_tokens, out_tokens)
    out, seen = [], set()
    try:
        chain = engine._get_provider_chain(requested['id']) or []
    except Exception:
        chain = []
    ids = [requested['id']] + [c.get('id') for c in chain if c.get('id')]
    for cid in ids:
        if cid in seen or cid in blocked:
            continue
        seen.add(cid)
        m = model_catalog.get_model_by_id(cid)
        if not m:
            continue
        if cid != requested['id']:
            if not m.get('is_free') and worst_case_cost(m, in_tokens, out_tokens) > ref_cost:
                continue                       # jamais de repli vers un modèle plus cher
        lim = limits_for(m)
        if in_tokens > lim['max_input_tokens'] and cid != requested['id']:
            continue                           # le repli doit aussi respecter SES limites d'entrée
        if in_tokens + MIN_OUTPUT_TOKENS > int(m.get('context_window') or 8192):
            continue
        out.append(m)
    return out


def _provider_error(failure, model):
    """Échec du fournisseur → erreur API précise. Aucun de ces cas n'est débité."""
    details = {'model': model['id'], 'provider_status': failure.provider_status}
    free = ' You were not charged.'
    if failure.kind == 'rate_limit':
        wait = max(1, int(math.ceil(failure.retry_after or 30)))
        # Attente courte : le client (dont l'Action GitHub) réessaie seul. Attente longue : quota épuisé.
        code = 'MODEL_RATE_LIMITED' if wait <= 65 else 'PROVIDER_QUOTA_EXCEEDED'
        return ChatLimitError(429, code, f'The AI provider rate limit was reached. Retry in {wait}s.' + free,
                              details=details, retry_after=wait)
    status, code, message = {
        'too_large': (413, 'INPUT_TOO_LARGE', 'The request is too large for the AI provider limit. Shorten the input.'),
        'bad_request': (500, 'PROVIDER_REQUEST_REJECTED', 'The AI provider rejected the request.'),
        'config': (500, 'PROVIDER_CONFIG_ERROR', 'The AI model is not correctly configured on the platform.'),
        'timeout': (504, 'PROVIDER_TIMEOUT', 'The AI provider took too long to answer. Try again shortly.'),
        'empty': (502, 'PROVIDER_EMPTY_RESPONSE', 'The AI provider returned no usable answer. Try again.'),
        'generation': (502, 'PROVIDER_EMPTY_RESPONSE', 'The AI provider returned no usable answer. Try again.'),
        'not_configured': (503, 'MODEL_UNAVAILABLE', 'No model is available for this request right now.'),
    }.get(failure.kind, (502, 'PROVIDER_ERROR', 'The AI provider could not answer right now. Try again shortly.'))
    return ChatLimitError(status, code, message + free, details=details)


def _call_provider(engine, candidates, full_messages, max_out, temperature, timeout):
    """Retourne (texte, usage, finish_reason, modèle_utilisé, sortie_max_appliquée) ou lève ChatLimitError."""
    deadline = time.monotonic() + max(10.0, _env_float('API_CHAT_TOTAL_TIMEOUT_SECONDS', 75.0))
    first_failure = None
    for i, m in enumerate(candidates):
        lim = limits_for(m)
        out = max(MIN_OUTPUT_TOKENS, min(max_out, lim['max_output_tokens']))
        temp = min(temperature, 1.0) if m.get('provider') == 'anthropic' else temperature
        try:
            text, usage, finish = provider_call.call(
                engine, m, full_messages, max_tokens=out, temperature=temp, timeout=timeout,
                deadline=deadline, has_fallback=i + 1 < len(candidates))
            return text, usage, finish, m, out
        except provider_call.ProviderFailure as e:
            first_failure = first_failure or (e, m)       # on rapporte la cause sur le modèle demandé
    failure, model = first_failure or (provider_call.ProviderFailure('not_configured'), candidates[0])
    logger.error(f"[API_CHAT] tous les modèles ont échoué ({model['id']}: {failure.kind}, "
                 f"HTTP fournisseur {failure.provider_status})")
    raise _provider_error(failure, model)


# ============================================================
# POINT D'ENTRÉE
# ============================================================
def chat(user_id, *, messages, system=None, model_id=None, max_tokens=None, temperature=None,
         ref=None, history=None, persist=None, request_id=None):
    """
    Exécute un échange de chat pour `user_id`. Retourne un dict (voir « payload »).
    Lève ChatLimitError pour tout refus. N'écrit en base (coût, crédits, historique) QU'APRÈS une réponse réussie.

      messages : messages à envoyer (dernier = « user »)
      history  : (mode session) anciens messages, ajoutés tant qu'ils tiennent dans la limite d'entrée du modèle
      persist  : fonction(texte_utilisateur, texte_assistant) appelée après le succès
    """
    import model_catalog
    import credits_wallet

    max_tokens, temperature = validate_params(max_tokens, temperature)
    temperature = 0.7 if temperature is None else float(temperature)

    # ---- 1. Modèle ----
    wanted = (model_id or '').strip() or os.environ.get('API_CHAT_DEFAULT_MODEL', '').strip() or model_catalog.get_effective_default_id()
    model = model_catalog.get_model_by_id(wanted)
    if not model:
        raise ChatLimitError(400, 'UNKNOWN_MODEL', f'Unknown model "{wanted}". See GET /api/v1/models for the list.',
                             details={'model': wanted})
    blocked = blocked_models()
    if model['id'] in blocked:
        raise ChatLimitError(403, 'MODEL_NOT_ALLOWED', f'Model "{model["id"]}" is not available through the chat API.',
                             details={'model': model['id']})
    if not model_catalog.is_model_available(model['id']):
        raise ChatLimitError(503, 'MODEL_UNAVAILABLE', f'Model "{model["id"]}" is temporarily unavailable. Try another model.',
                             details={'model': model['id']}, retry_after=30)
    is_free = bool(model.get('is_free'))
    lim = limits_for(model)

    # ---- 2. Compte, crédits, abonnement ----
    try:
        bypass = bool(credits_wallet._skip(user_id, 'forge_generate'))
    except Exception:
        bypass = False
    sub = None
    balance, plan = 0, 'free_tier'
    try:
        sub = credits_wallet._get_subscription(user_id)
        balance = int(sub.forge_credits or 0) if sub else 0
        plan = (sub.plan_type if sub else None) or 'free_tier'
    except Exception as e:
        logger.error(f"[API_CHAT] abonnement illisible user={user_id}: {e}")
        raise ChatLimitError(503, 'ACCOUNT_UNAVAILABLE', 'Your account could not be checked. Try again shortly.', retry_after=10)
    is_paid_plan = plan != 'free_tier'
    if not bypass and not is_free:
        if is_paid_plan and sub is not None and not sub.is_in_good_standing():
            raise ChatLimitError(403, 'SUBSCRIPTION_INACTIVE', 'Your subscription is not active. Renew it to use premium models.')
        if balance < max(1, int(model.get('credit_cost') or 1)):
            raise ChatLimitError(402, 'INSUFFICIENT_CREDITS',
                                 'This model needs credits. Add credits or choose a free model (GET /api/v1/models).',
                                 details={'model': model['id'], 'credits_available': balance})

    # ---- 3. Taille de l'entrée ----
    system_text = (system or DEFAULT_SYSTEM_PROMPT)[:MAX_SYSTEM_CHARS]
    base = [{'role': 'system', 'content': system_text}] + list(messages)
    in_tokens = messages_tokens(base)
    if in_tokens > lim['max_input_tokens']:
        raise ChatLimitError(413, 'INPUT_TOO_LARGE',
                             f'The input is too large for {model["id"]} (about {in_tokens} tokens, limit {lim["max_input_tokens"]}).',
                             details={'estimated_input_tokens': in_tokens, 'max_input_tokens': lim['max_input_tokens'],
                                      'model': model['id']})
    if history:
        kept = fit_history(history, lim['max_input_tokens'] - in_tokens)
        base = [base[0]] + kept + list(messages)
        in_tokens = messages_tokens(base)

    # ---- 4. Sortie demandée ----
    out_requested = min(max_tokens or DEFAULT_OUTPUT_TOKENS, lim['max_output_tokens'])

    # ---- 5. Cadence et plafonds du jour ----
    if not bypass:
        free_total = max(1, _env_int('API_CHAT_FREE_DAILY_REQUESTS', 30))
        paid_total = max(1, _env_int('API_CHAT_PAID_DAILY_REQUESTS', 1000))
        day_total = paid_total if is_paid_plan else free_total
        n_all, _ = usage_today(user_id)
        if n_all >= day_total:
            raise ChatLimitError(429, 'DAILY_LIMIT', f'Daily chat API limit reached ({day_total} requests). It resets at 00:00 UTC.'
                                 + ('' if is_paid_plan else ' Upgrade your plan for a higher limit.'),
                                 details={'limit_per_day': day_total}, retry_after=_seconds_to_midnight())
        n_model, _ = usage_today(user_id, model.get('provider_model'))
        if n_model >= lim['daily']:
            raise ChatLimitError(429, 'MODEL_DAILY_LIMIT',
                                 f'Daily limit for {model["id"]} reached ({lim["daily"]} requests). Try another model or wait until 00:00 UTC.',
                                 details={'model': model['id'], 'limit_per_day': lim['daily']}, retry_after=_seconds_to_midnight())
        ok, retry = rpm_hit(user_id, model['id'], lim['rpm'])
        if not ok:
            raise ChatLimitError(429, 'MODEL_RATE_LIMITED',
                                 f'Too many requests for {model["id"]} ({lim["rpm"]} per minute). Retry in {retry}s.',
                                 details={'model': model['id'], 'limit_per_minute': lim['rpm'], 'retry_after_seconds': retry},
                                 retry_after=retry)
        ok_budget, why = ai_cost.check_budget(user_id)
        if not ok_budget:
            raise ChatLimitError(429, 'BUDGET_EXCEEDED', why, retry_after=_seconds_to_midnight())
        global_cap = _env_float('API_CHAT_DAILY_BUDGET_EUR', 10.0)
        if global_cap > 0 and usage_today(None)[1] >= global_cap:
            logger.error(f"🚨 Plafond global du chat API atteint ({global_cap} €/jour)")
            raise ChatLimitError(503, 'SERVICE_AT_CAPACITY', 'The chat API is temporarily at capacity. Try again later.',
                                 retry_after=3600)
        user_cap = _env_float('API_CHAT_USER_DAILY_BUDGET_EUR', 2.0) if is_paid_plan else _env_float('API_CHAT_FREE_DAILY_BUDGET_EUR', 0.2)
        if user_cap > 0 and usage_today(user_id)[1] >= user_cap:
            raise ChatLimitError(429, 'USER_BUDGET_EXCEEDED', 'Your daily chat API budget is used up. It resets at 00:00 UTC.',
                                 retry_after=_seconds_to_midnight())

    # ---- 6. Pire cas : la sortie est réduite jusqu'à ce que les crédits couvrent l'appel ----
    cost_cap = _env_float('API_CHAT_MAX_REQUEST_COST_EUR', 0.20)
    out_applied, reduced_by = fit_output_to_budget(model, in_tokens, out_requested, balance, cost_cap, check_credits=not bypass)
    if out_applied <= 0:
        if reduced_by == 'request_cost':
            raise ChatLimitError(413, 'REQUEST_TOO_COSTLY',
                                 'This request is too large for this model. Shorten the input or choose a cheaper model.',
                                 details={'model': model['id'], 'estimated_input_tokens': in_tokens})
        raise ChatLimitError(402, 'INSUFFICIENT_CREDITS',
                             'Not enough credits for a request this size. Shorten the input, choose a cheaper model or add credits.',
                             details={'model': model['id'], 'credits_available': balance, 'estimated_input_tokens': in_tokens})

    # ---- 7. Simultanéité ----
    got, who = acquire_slot(user_id)
    if not got:
        raise ChatLimitError(429 if who == 'user' else 503, 'TOO_MANY_CONCURRENT_REQUESTS' if who == 'user' else 'SERVER_BUSY',
                             'Too many requests in progress. Wait for one to finish.' if who == 'user' else
                             'The server is busy. Retry in a few seconds.', retry_after=3)

    started = time.time()
    began = False
    try:
        engine = _get_engine()
        if not engine:
            raise ChatLimitError(503, 'CHAT_UNAVAILABLE', 'The chat engine is not available. Try again shortly.', retry_after=30)
        cands = _candidates(engine, model, in_tokens, out_applied, blocked)
        if not cands:
            raise ChatLimitError(503, 'MODEL_UNAVAILABLE', 'No model is available for this request right now.', retry_after=30)
        timeout = max(10.0, _env_float('API_CHAT_TIMEOUT_SECONDS', 60.0))

        text, usage, finish, used, out_used = _call_provider(engine, cands, base, out_applied, temperature, timeout)

        # ---- 8. Coût réel + débit en crédits (règle ×AI_TARGET_MARGIN_MULT) ----
        ai_cost.begin(user_id, ACTION, ref=ref or request_id)
        began = True
        cost = ai_cost.record_call(used.get('provider'), used.get('provider_model'),
                                   sum(len(m['content']) for m in base), text, usage=usage)
        used_free = bool(used.get('is_free'))
        credits_due = 0 if used_free else max(max(1, int(used.get('credit_cost') or 1)), ai_cost.credits_for_cost(cost))
        charged, balance_after = 0, balance
        if credits_due:
            res = credits_wallet.spend_credits(user_id, credits_due, ACTION, ref=ref or request_id, allow_partial=True)
            charged = int(res.get('charged') or 0)
            balance_after = res.get('balance') if res.get('balance') is not None else max(0, balance - charged)
            if not res.get('ok') and not res.get('skipped'):
                logger.warning(f"[API_CHAT] débit incomplet user={user_id}: dû {credits_due}, débité {charged}")

        p_tok = int((usage or {}).get('prompt_tokens') or in_tokens)
        c_tok = int((usage or {}).get('completion_tokens') or est_tokens(text))
        _log_usage(user_id, used, True, int((time.time() - started) * 1000), p_tok + c_tok)

        if persist:
            try:
                persist(messages[-1]['content'], text)
            except Exception as e:
                logger.error(f"[API_CHAT] historique non enregistré : {e}")

        payload = {
            'id': 'msg_' + uuid.uuid4().hex[:20],
            'model': used['id'],
            'requested_model': model['id'],
            'content': text,
            'finish_reason': finish,
            'usage': {'prompt_tokens': p_tok, 'completion_tokens': c_tok, 'total_tokens': p_tok + c_tok},
            'billing': {'credits_charged': charged, 'credits_remaining': balance_after},
            'limits': {
                'max_input_tokens': lim['max_input_tokens'],
                'max_output_tokens': out_used,
                'requests_per_minute': lim['rpm'],
                'requests_per_day': lim['daily'],
            },
        }
        if out_applied < out_requested:
            payload['limits']['output_reduced_by'] = reduced_by or 'credits'
        if max_tokens and max_tokens > lim['max_output_tokens']:
            payload['limits']['requested_max_tokens'] = max_tokens
        return payload
    except ChatLimitError:
        _log_usage(user_id, model, False, int((time.time() - started) * 1000), 0)
        raise
    finally:
        if began:
            ai_cost.end()
        release_slot(user_id)


# ============================================================
# OUTILS
# ============================================================
def _seconds_to_midnight():
    now = datetime.utcnow()
    return max(60, 86400 - (now.hour * 3600 + now.minute * 60 + now.second))


def _log_usage(user_id, model, success, ms, tokens):
    """Ligne dans api_usage_logs (alimente GET /usage, feature « api_chat »). Ne lève jamais."""
    try:
        from models import db, ApiUsageLog
        db.session.add(ApiUsageLog(provider_name=str(model.get('provider') or 'unknown')[:50],
                                   model_used=str(model.get('provider_model') or model.get('id') or '')[:100],
                                   success=bool(success), response_time_ms=ms, tokens_used=int(tokens or 0),
                                   user_id=user_id, feature=ACTION, created_at=datetime.utcnow()))
        db.session.commit()
    except Exception as e:
        try:
            from models import db
            db.session.rollback()
        except Exception:
            pass
        logger.debug(f"api_usage_logs non écrit : {e}")

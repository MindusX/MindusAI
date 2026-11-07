"""
model_catalog.py
================
SOURCE DE VÉRITÉ UNIQUE pour tous les modèles IA disponibles dans Mindus Forge.

Ce fichier remplace à terme :
  - PROVIDERS_CONFIG (dans chat_engine.py)
  - api_providers_handlers.call_with_fallback (dans forge_engine.py)

Il est utilisé par :
  - chat_engine.py (chat + streaming)
  - forge_engine.py (génération de code)
  - routes.py (validation du model_id envoyé par le frontend)
  - mindus_forge.html (génération du menu déroulant)

Structure d'un modèle :
    {
        'id':                ID envoyé par le frontend (ex: 'gpt-4o-mini')
        'display_name':      Nom affiché à l'utilisateur (ex: 'GPT-4o mini')
        'provider':          Slug du provider (openai | anthropic | groq | google | openrouter | deepseek | indpns)
        'provider_model':    Nom technique utilisé par l'API du provider
        'is_free':           True si le modèle est gratuit
        'supports_streaming':True si le streaming SSE est supporté
        'supports_tools':    True si le function calling est supporté
        'tier':              'fast' | 'versatile' | 'powerful' (affichage UI)
        'credit_cost':       Coût en crédits Forge (1 = standard)
        'max_tokens':        Limite de tokens en sortie
        'context_window':    Fenêtre de contexte (info UI)
        'fallback_last':     (optionnel) True = modèle lent/léger : jamais utilisé en secours avant les autres,
                             uniquement s'il est choisi explicitement ou par défaut
    }

⚠️ AJOUTER UN MODÈLE = AJOUTER UNE LIGNE DANS MODEL_CATALOG.
"""

import logging
import os

logger = logging.getLogger(__name__)


# ============================================================
# CONFIGURATION DES PROVIDERS (URL + VARIABLE D'ENV)
# ============================================================
PROVIDERS = {
    'openai': {
        'name': 'OpenAI',
        'base_url': 'https://api.openai.com/v1',
        'env_key': 'OPENAI_API_KEY',
        'auth_header': 'Authorization',
        'auth_prefix': 'Bearer',
        'extra_headers': {},
        'chat_path': '/chat/completions',
    },
    'anthropic': {
        'name': 'Anthropic',
        'base_url': 'https://api.anthropic.com/v1',
        'env_key': 'ANTHROPIC_API_KEY',
        'auth_header': 'x-api-key',
        'auth_prefix': '',
        'extra_headers': {
            'anthropic-version': '2023-06-01',
            # Anthropic expose une couche OpenAI-compatible
            'anthropic-beta': 'openai-compatibility-2024-01-01',
        },
        'chat_path': '/chat/completions',
    },
    'groq': {
        'name': 'Groq',
        'base_url': 'https://api.groq.com/openai/v1',
        'env_key': 'GROQ_API_KEY',
        'auth_header': 'Authorization',
        'auth_prefix': 'Bearer',
        'extra_headers': {},
        'chat_path': '/chat/completions',
    },
    'openrouter': {
        'name': 'OpenRouter',
        'base_url': 'https://openrouter.ai/api/v1',
        'env_key': 'DEEPSEEK_API_KEY',  # historique : clé OpenRouter stockée sous ce nom
        'auth_header': 'Authorization',
        'auth_prefix': 'Bearer',
        'extra_headers': {
            'HTTP-Referer': 'https://mindushub.onrender.com',
            'X-Title': 'Mindus Forge',
        },
        'chat_path': '/chat/completions',
    },
    'google': {
        # Google AI Studio (Gemini API) — palier GRATUIT avec limites de requêtes.
        # Clé gratuite : https://aistudio.google.com/apikey
        'name': 'Google AI Studio',
        'base_url': 'https://generativelanguage.googleapis.com/v1beta/openai',
        'env_key': 'GEMINI_API_KEY',
        'auth_header': 'Authorization',
        'auth_prefix': 'Bearer',
        'extra_headers': {},
        'chat_path': '/chat/completions',
    },
    'indpns': {
        # IndpnsAI = Space Hugging Face « ERNESTMIND 2.5 » (Qwen2.5-Coder 1.5B, CPU), API compatible OpenAI.
        # L'URL du Space vient de INDPNSAI_BASE_URL (pas d'URL en dur) ; la clé INDPNSAI_API_KEY est la même
        # que API_KEY dans les secrets du Space. La clé est facultative (si le Space n'a pas d'API_KEY).
        'name': 'IndpnsAI (Hugging Face)',
        'base_url': '',
        'base_url_env': 'INDPNSAI_BASE_URL',
        'env_key': 'INDPNSAI_API_KEY',
        'key_optional': True,
        'auth_header': 'Authorization',
        'auth_prefix': 'Bearer',
        'extra_headers': {},
        'chat_path': '/chat/completions',
    },
    'deepseek': {
        'name': 'DeepSeek',
        'base_url': 'https://api.deepseek.com/v1',
        'env_key': 'DEEPSEEK_DIRECT_API_KEY',
        'auth_header': 'Authorization',
        'auth_prefix': 'Bearer',
        'extra_headers': {},
        'chat_path': '/chat/completions',
    },
}


# ============================================================
# CATALOGUE DES MODÈLES
# ============================================================
# Ordre dans la liste = ordre d'affichage dans le menu UI (par tier).
# L'ordre de fallback est calculé automatiquement (voir get_fallback_chain).
# ------------------------------------------------------------------

MODEL_CATALOG = [

    # ============================================================
    # TIER "fast" — modèles rapides et économiques
    # ============================================================
    {
        'id': 'gpt-4o-mini',
        'display_name': 'GPT-4o mini',
        'provider': 'openai',
        'provider_model': 'gpt-4o-mini',
        'is_free': False,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'fast',
        'credit_cost': 1,
        'max_tokens': 16384,
        'context_window': 128000,
    },
    {
        'id': 'claude-haiku-4.5',
        'display_name': 'Claude Haiku 4.5',
        'provider': 'anthropic',
        'provider_model': 'claude-haiku-4-5',
        'is_free': False,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'fast',
        'credit_cost': 1,
        'max_tokens': 8192,
        'context_window': 200000,
    },
    {
        'id': 'gemini-2.5-flash',
        'display_name': 'Gemini 2.5 Flash',
        'provider': 'openrouter',
        'provider_model': 'google/gemini-2.5-flash',
        'is_free': False,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'fast',
        'credit_cost': 1,
        'max_tokens': 8192,
        'context_window': 1000000,
    },
    {
        'id': 'gpt-4.1-mini',
        'display_name': 'GPT-4.1 mini',
        'provider': 'openai',
        'provider_model': 'gpt-4.1-mini',
        'is_free': False,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'fast',
        'credit_cost': 1,
        'max_tokens': 16384,
        'context_window': 1000000,
    },

    # ============================================================
    # TIER "versatile" — modèles polyvalents (défaut)
    # ============================================================
    {
        'id': 'gpt-4o',
        'display_name': 'GPT-4o',
        'provider': 'openai',
        'provider_model': 'gpt-4o',
        'is_free': False,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'versatile',
        'credit_cost': 1,
        'max_tokens': 16384,
        'context_window': 128000,
    },
    {
        'id': 'claude-sonnet-4.5',
        'display_name': 'Claude Sonnet 4.5',
        'provider': 'anthropic',
        'provider_model': 'claude-sonnet-4-5',
        'is_free': False,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'versatile',
        'credit_cost': 1,
        'max_tokens': 8192,
        'context_window': 200000,
    },
    {
        'id': 'gemini-2.5-pro',
        'display_name': 'Gemini 2.5 Pro',
        'provider': 'openrouter',
        'provider_model': 'google/gemini-2.5-pro',
        'is_free': False,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'versatile',
        'credit_cost': 1,
        'max_tokens': 8192,
        'context_window': 2000000,
    },
    {
        'id': 'gpt-4.1',
        'display_name': 'GPT-4.1',
        'provider': 'openai',
        'provider_model': 'gpt-4.1',
        'is_free': False,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'versatile',
        'credit_cost': 1,
        'max_tokens': 32768,
        'context_window': 1000000,
    },

    # ============================================================
    # TIER "powerful" — modèles les plus puissants
    # ============================================================
    {
        'id': 'claude-opus-4.1',
        'display_name': 'Claude Opus 4.1',
        'provider': 'anthropic',
        'provider_model': 'claude-opus-4-1',
        'is_free': False,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'powerful',
        'credit_cost': 2,
        'max_tokens': 8192,
        'context_window': 200000,
    },
    {
        'id': 'o1-preview',
        'display_name': 'o1-preview',
        'provider': 'openai',
        'provider_model': 'o1-preview',
        'is_free': False,
        'supports_streaming': False,  # o1 ne supporte pas le streaming SSE
        'supports_tools': False,      # o1 ne supporte pas le function calling
        'tier': 'powerful',
        'credit_cost': 2,
        'max_tokens': 32768,
        'context_window': 128000,
    },

    # ============================================================
    # TIER "free" — modèles gratuits (Google AI Studio + Groq + DeepSeek)
    # ============================================================
    # Ces modèles ne servent PAS au tool calling (déploiement) mais
    # excellent en génération de code pure — ce qui est notre cas
    # d'usage principal depuis la refonte du système de déploiement.
    # ------------------------------------------------------------------
    # --- Google AI Studio : palier gratuit limité (clé GEMINI_API_KEY) ---
    # Les quotas exacts (requêtes/minute, requêtes/jour) sont visibles dans
    # https://aistudio.google.com/rate-limit et peuvent changer.
    # --- IndpnsAI : notre propre modèle (Hugging Face Space, Qwen2.5-Coder 1.5B Q4_K_M, CPU) ---
    # Modèle PAR DÉFAUT de Mindus Forge. Léger : max 2048 tokens par appel (les générations longues
    # continuent par continuation automatique), pas de tool calling. Si le Space est endormi, injoignable
    # ou trop lent, la chaîne de secours passe aux autres modèles (voir get_fallback_chain).
    {
        'id': 'indpnsai',
        'display_name': 'IndpnsAI',
        'provider': 'indpns',
        'provider_model': 'ernestmind-qwen-1.5b',
        'is_free': True,
        'supports_streaming': True,
        'supports_tools': False,
        'tier': 'free',
        'credit_cost': 0,
        'max_tokens': 2048,
        'context_window': int(os.environ.get('INDPNSAI_CONTEXT', '4096') or 4096),
        'fallback_last': True,
    },
    {
        'id': 'free-gemini-2.5-flash',
        'display_name': 'Gemini 2.5 Flash (Free)',
        'provider': 'google',
        'provider_model': 'gemini-2.5-flash',
        'is_free': True,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'free',
        'credit_cost': 0,
        'max_tokens': 8192,
        'context_window': 1000000,
    },
    {
        'id': 'free-gemini-2.5-flash-lite',
        'display_name': 'Gemini 2.5 Flash-Lite (Free)',
        'provider': 'google',
        'provider_model': 'gemini-2.5-flash-lite',
        'is_free': True,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'free',
        'credit_cost': 0,
        'max_tokens': 8192,
        'context_window': 1000000,
    },
    # ------------------------------------------------------------------
    # GROQ — modèles ACTIFS (vérifié sur console.groq.com/docs/deprecations, nov. 2026).
    # RETIRÉS par Groq (l'API répond 400 « model_decommissioned ») : llama-3.3-70b-versatile et
    # llama-3.1-8b-instant (16/08/2026), mixtral-8x7b-32768, gemma2-9b-it, qwen-2.5-coder-32b.
    # Leurs anciens identifiants restent acceptés via LEGACY_MODEL_ALIASES (plus bas).
    # Plan gratuit : 30 requêtes/min, 1 000 requêtes/jour par modèle.
    # ------------------------------------------------------------------
    {
        'id': 'groq-gpt-oss-120b',
        'display_name': 'GPT-OSS 120B (Groq)',
        'provider': 'groq',
        'provider_model': 'openai/gpt-oss-120b',
        'is_free': True,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'free',
        'credit_cost': 0,
        'max_tokens': 8192,
        'context_window': 131072,
    },
    {
        'id': 'groq-gpt-oss-20b',
        'display_name': 'GPT-OSS 20B (Groq)',
        'provider': 'groq',
        'provider_model': 'openai/gpt-oss-20b',
        'is_free': True,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'free',
        'credit_cost': 0,
        'max_tokens': 8192,
        'context_window': 131072,
    },
    {
        'id': 'groq-qwen3.6-27b',
        'display_name': 'Qwen 3.6 27B (Groq)',
        'provider': 'groq',
        'provider_model': 'qwen/qwen3.6-27b',
        'is_free': True,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'free',
        'credit_cost': 0,
        'max_tokens': 8192,
        'context_window': 131072,
    },
    {
        'id': 'free-deepseek-chat',
        'display_name': 'DeepSeek Chat (Free)',
        'provider': 'deepseek',
        'provider_model': 'deepseek-chat',
        'is_free': True,
        'supports_streaming': True,
        'supports_tools': True,
        'tier': 'free',
        'credit_cost': 0,
        'max_tokens': 8192,
        'context_window': 64000,
    },
]


# ============================================================
# INDEX (construits une seule fois au chargement)
# ============================================================
_MODELS_BY_ID = {m['id']: m for m in MODEL_CATALOG}
_MODELS_BY_TIER = {}
for _m in MODEL_CATALOG:
    _MODELS_BY_TIER.setdefault(_m['tier'], []).append(_m)

# Anciens identifiants (modèles Groq retirés) → modèle actuel équivalent.
# Garde les conversations / réglages déjà enregistrés fonctionnels.
LEGACY_MODEL_ALIASES = {
    'free-llama-3.3-70b':      'groq-gpt-oss-120b',
    'free-mixtral-8x7b':       'groq-gpt-oss-20b',
    'free-gemma-2-9b':         'groq-gpt-oss-20b',
    'free-qwen-2.5-coder-32b': 'groq-qwen3.6-27b',
}

DEFAULT_MODEL_ID = 'indpnsai'          # modèle par défaut = IndpnsAI
BACKUP_DEFAULT_ID = 'gpt-4o'           # ancien défaut : utilisé si IndpnsAI n'est pas prêt
FALLBACK_MODEL_ID = 'groq-gpt-oss-120b'



# ============================================================
# SÉLECTION ADMIN (ai_model_settings) — import paresseux, jamais bloquant
# ============================================================
def _admin_active_chain():
    """
    None  → aucune sélection admin : comportement d'origine.
    list  → modèles imposés par l'admin (1 seul = mode unique, plusieurs = bascule automatique).
    """
    try:
        import ai_model_settings
        return ai_model_settings.get_active_chain()
    except Exception as e:  # le module de sélection ne doit jamais casser l'IA
        logger.debug(f"ai_model_settings indisponible : {e}")
        return None


def _admin_allows(model_id: str) -> bool:
    try:
        import ai_model_settings
        return ai_model_settings.is_allowed(model_id)
    except Exception:
        return True

# ============================================================
# HELPERS — LECTURE DU CATALOGUE
# ============================================================

def get_model_by_id(model_id: str) -> dict:
    """
    Retourne le modèle correspondant à `model_id`, ou None.
    
    Args:
        model_id: ID du modèle (ex: 'gpt-4o-mini', 'groq-gpt-oss-120b')
    
    Returns:
        dict du modèle ou None si inconnu.
    """
    if not model_id:
        return None
    return _MODELS_BY_ID.get(model_id) or _MODELS_BY_ID.get(LEGACY_MODEL_ALIASES.get(model_id))


def get_models_by_tier(tier: str) -> list:
    """Retourne tous les modèles d'un tier ('fast' | 'versatile' | 'powerful' | 'free')."""
    return list(_MODELS_BY_TIER.get(tier, []))


def get_free_models() -> list:
    """Retourne tous les modèles gratuits."""
    return [m for m in MODEL_CATALOG if m.get('is_free')]


def get_all_models() -> list:
    """Retourne tous les modèles (pour l'API /api/models)."""
    return list(MODEL_CATALOG)


def get_default_model() -> dict:
    """Retourne le modèle par défaut (IndpnsAI)."""
    return get_model_by_id(DEFAULT_MODEL_ID) or MODEL_CATALOG[0]


def get_effective_default_id() -> str:
    """Défaut réellement utilisable maintenant : IndpnsAI s'il est prêt, sinon l'ancien défaut, sinon un modèle dispo."""
    forced = _admin_active_chain()
    if forced is not None:
        return forced[0]['id'] if forced else DEFAULT_MODEL_ID
    for mid in (DEFAULT_MODEL_ID, BACKUP_DEFAULT_ID, FALLBACK_MODEL_ID):
        if get_model_by_id(mid) and is_model_available(mid):
            return mid
    available = get_available_models()
    return available[0]['id'] if available else DEFAULT_MODEL_ID


# ============================================================
# HELPERS — CONFIGURATION PROVIDER
# ============================================================

def _dynamic_base_url(provider_slug: str) -> str:
    """URL de base d'un provider dont l'adresse vient de l'environnement (IndpnsAI)."""
    if provider_slug == 'indpns':
        try:
            from indpns_keepalive import get_api_url
            return get_api_url()
        except Exception:
            url = (os.environ.get('INDPNSAI_BASE_URL') or '').strip().rstrip('/')
            if url.endswith('/v1'):
                url = url[:-3]
            return f'{url}/v1' if url else ''
    return ''


def _provider_ready(provider_slug: str) -> bool:
    """Santé temps réel (uniquement IndpnsAI ; les autres providers sont toujours considérés prêts)."""
    if provider_slug == 'indpns':
        try:
            from indpns_keepalive import is_ready
            return bool(is_ready())
        except Exception:
            return True      # module absent : on ne bloque pas, la requête tentera sa chance
    return True


def get_provider_config(model_id: str) -> dict:
    """
    Retourne la configuration du provider pour un modèle donné :
    {
        'name': 'openai',
        'base_url': 'https://api.openai.com/v1',
        'env_key': 'OPENAI_API_KEY',
        'api_key': 'sk-...',  # lu depuis os.environ
        'auth_header': 'Authorization',
        'auth_prefix': 'Bearer',
        'extra_headers': {},
        'chat_url': 'https://api.openai.com/v1/chat/completions',
        'provider_model': 'gpt-4o-mini',
        'is_available': True | False,
    }
    
    Returns:
        dict ou {} si le provider est inconnu.
    """
    model = get_model_by_id(model_id)
    if not model:
        return {}

    provider_slug = model['provider']
    provider_cfg = PROVIDERS.get(provider_slug)
    if not provider_cfg:
        logger.warning(f"Provider inconnu : {provider_slug} (modèle {model_id})")
        return {}

    api_key = os.environ.get(provider_cfg['env_key'], '').strip()

    # URL dynamique (IndpnsAI : variable d'environnement) ou fixe (autres providers)
    base_url = provider_cfg['base_url']
    if provider_cfg.get('base_url_env'):
        base_url = _dynamic_base_url(provider_slug)

    if provider_cfg.get('key_optional'):
        configured = bool(base_url)           # la clé est facultative, l'URL est obligatoire
    else:
        configured = bool(api_key)
    # Un provider "léger" (IndpnsAI) peut être endormi / pas encore chargé : on le saute tout de suite
    available = configured and _provider_ready(provider_slug)

    return {
        'name': provider_slug,
        'base_url': base_url,
        'env_key': provider_cfg['env_key'],
        'api_key': api_key,
        'auth_header': provider_cfg['auth_header'],
        'auth_prefix': provider_cfg['auth_prefix'],
        'extra_headers': dict(provider_cfg['extra_headers']),
        'chat_url': f"{base_url}{provider_cfg['chat_path']}",
        'provider_model': model['provider_model'],
        'is_configured': configured,
        'is_available': available,
    }


def is_model_available(model_id: str) -> bool:
    """True si le provider du modèle a une clé API configurée."""
    cfg = get_provider_config(model_id)
    return bool(cfg.get('is_available'))


def get_available_models() -> list:
    """Retourne uniquement les modèles dont le provider est configuré."""
    return [m for m in MODEL_CATALOG if is_model_available(m['id'])]


# ============================================================
# HELPERS — FALLBACK CHAIN
# ============================================================

def get_fallback_chain(model_id: str, ignore_admin: bool = False) -> list:
    """
    Retourne la chaîne de fallback pour un modèle donné.
    
    Ordre :
      1. Le modèle demandé (s'il est disponible)
      2. Les autres modèles du même tier
      3. Le modèle par défaut (gpt-4o)
      4. Les modèles gratuits (fallback final économique)
    
    Chaque élément de la liste est un dict du modèle.
    Les modèles dont le provider n'a pas de clé API sont EXCLUS.
    
    Args:
        model_id: ID du modèle demandé
        ignore_admin: True = chaîne de SECOURS qui ignore la sélection admin. Utilisée seulement quand
                      tous les modèles imposés par l'admin viennent d'échouer (ex. un modèle retiré chez le
                      fournisseur -> HTTP 404) : le chat doit alors continuer avec un modèle qui marche.
    
    Returns:
        list[dict] — au moins 1 modèle si au moins un provider est configuré.
    """
    # Sélection admin : elle PRIME sur le choix de l'utilisateur et sur la chaîne d'origine.
    #   1 modèle   → on reste sur lui, sans aucun secours
    #   plusieurs  → ordre de priorité de l'admin, un modèle épuisé est sauté automatiquement
    forced = None if ignore_admin else _admin_active_chain()
    if forced is not None:
        if not forced:
            logger.error("❌ Les modèles choisis par l'admin ne sont pas utilisables (clé API manquante ?)")
        return list(forced)

    requested = get_model_by_id(model_id)
    chain = []
    seen = set()

    def _try_add(m, allow_last=False):
        # Les modèles 'fallback_last' (IndpnsAI) ne servent de secours qu'en toute fin de chaîne
        if not m or m['id'] in seen:
            return
        if m.get('fallback_last') and not allow_last:
            return
        if is_model_available(m['id']):
            chain.append(m)
            seen.add(m['id'])

    # 1. Modèle demandé (même 'fallback_last' : c'est un choix explicite ou le défaut)
    _try_add(requested, allow_last=True)

    # 1 bis. IndpnsAI (notre modèle, gratuit) = premier secours, avant les modèles payants/externes
    _try_add(get_model_by_id(DEFAULT_MODEL_ID), allow_last=True)

    # 2. Même tier
    if requested:
        for m in get_models_by_tier(requested['tier']):
            _try_add(m)

    # 3. Modèle par défaut (+ ancien défaut)
    _try_add(get_model_by_id(DEFAULT_MODEL_ID))
    _try_add(get_model_by_id(BACKUP_DEFAULT_ID))

    # 4. Modèles gratuits (fallback économique)
    for m in get_free_models():
        _try_add(m)

    # 5. Tous les autres modèles disponibles
    for m in MODEL_CATALOG:
        _try_add(m)

    # 6. En dernier recours : les modèles légers (IndpnsAI)
    for m in MODEL_CATALOG:
        _try_add(m, allow_last=True)

    if not chain:
        logger.error(
            "❌ Aucun modèle disponible : aucune clé API n'est configurée. "
            "Définissez au moins OPENAI_API_KEY, ANTHROPIC_API_KEY, "
            "GROQ_API_KEY, GEMINI_API_KEY, DEEPSEEK_API_KEY ou DEEPSEEK_DIRECT_API_KEY."
        )

    return chain


# ============================================================
# HELPERS — SÉRIALISATION POUR LE FRONTEND
# ============================================================

def to_public_dict(model: dict) -> dict:
    """
    Retourne une version "safe" du modèle pour l'API /api/models.
    Ne révèle NI la clé API NI le nom technique du provider.
    """
    if not model:
        return {}
    data = {
        'id': model['id'],
        'display_name': model['display_name'],
        'tier': model['tier'],
        'is_free': model['is_free'],
        'supports_streaming': model['supports_streaming'],
        'supports_tools': model['supports_tools'],
        'credit_cost': model['credit_cost'],
        'context_window': model['context_window'],
        'is_available': is_model_available(model['id']) and _admin_allows(model['id']),
    }
    if model.get('provider') == 'indpns':
        # État temps réel du Space (sans URL ni clé)
        try:
            from indpns_keepalive import status as _indpns_status
            st = _indpns_status()
            data['runtime'] = {k: st.get(k) for k in ('configured', 'reachable', 'loaded', 'loading', 'ready')}
        except Exception:
            pass
    return data


def get_public_models_grouped() -> dict:
    """
    Retourne les modèles groupés par tier pour le frontend :
    {
        'fast': [...],
        'versatile': [...],
        'powerful': [...],
        'free': [...],
        'default_id': 'indpnsai',   # = défaut réellement utilisable (sinon 'gpt-4o')
        'available_count': 12,
        'total_count': 16,
    }
    """
    return {
        'fast': [to_public_dict(m) for m in get_models_by_tier('fast')],
        'versatile': [to_public_dict(m) for m in get_models_by_tier('versatile')],
        'powerful': [to_public_dict(m) for m in get_models_by_tier('powerful')],
        'free': [to_public_dict(m) for m in get_models_by_tier('free')],
        'default_id': get_effective_default_id(),
        'available_count': len(get_available_models()),
        'total_count': len(MODEL_CATALOG),
    }


# ============================================================
# HELPERS — VALIDATION
# ============================================================

def resolve_model_id(model_id: str, fallback: str = None) -> str:
    """
    Valide un model_id et retourne un ID utilisable.
    
    - Si model_id est valide et disponible → retourne tel quel.
    - Sinon → retourne `fallback` s'il est valide, sinon DEFAULT_MODEL_ID,
      sinon le premier modèle disponible.
    
    Args:
        model_id: ID à valider (peut être None, '', ou invalide)
        fallback: ID de secours (par défaut DEFAULT_MODEL_ID)
    
    Returns:
        Un model_id valide et disponible (ou le premier disponible en dernier recours).
    """
    # Cas 0 : sélection admin → le premier modèle de la chaîne imposée
    forced = _admin_active_chain()
    if forced is not None:
        if forced:
            return forced[0]['id']
        logger.error("❌ Aucun modèle utilisable parmi la sélection admin")
        return DEFAULT_MODEL_ID

    # Cas 1 : model_id valide et disponible
    if model_id and get_model_by_id(model_id) and is_model_available(model_id):
        return model_id

    # Cas 2 : fallback valide et disponible
    if fallback and get_model_by_id(fallback) and is_model_available(fallback):
        return fallback

    # Cas 3 : DEFAULT_MODEL_ID valide et disponible
    if get_model_by_id(DEFAULT_MODEL_ID) and is_model_available(DEFAULT_MODEL_ID):
        return DEFAULT_MODEL_ID

    # Cas 3 bis : ancien défaut (IndpnsAI endormi / pas configuré), puis modèle gratuit de secours
    for backup in (BACKUP_DEFAULT_ID, FALLBACK_MODEL_ID):
        if get_model_by_id(backup) and is_model_available(backup):
            return backup

    # Cas 4 : premier modèle disponible
    available = get_available_models()
    if available:
        return available[0]['id']

    # Cas 5 : rien n'est disponible (ne devrait pas arriver en prod)
    logger.error(
        f"❌ Aucun modèle disponible pour résoudre model_id='{model_id}'. "
        f"Vérifiez les variables d'environnement."
    )
    return DEFAULT_MODEL_ID


# ============================================================
# LOG AU DÉMARRAGE
# ============================================================

def log_catalog_status():
    """Log l'état du catalogue au démarrage (utile pour le debug Render)."""
    available = get_available_models()
    total = len(MODEL_CATALOG)
    free_count = len(get_free_models())

    logger.info("=" * 60)
    logger.info("📚 MODEL CATALOG — État au démarrage")
    logger.info("=" * 60)
    logger.info(f"   Total modèles : {total}")
    logger.info(f"   Modèles gratuits : {free_count}")
    logger.info(f"   Providers configurés : {len(available)}/{total} modèles disponibles")

    by_provider = {}
    for m in available:
        by_provider.setdefault(m['provider'], 0)
        by_provider[m['provider']] += 1

    for prov, count in sorted(by_provider.items()):
        logger.info(f"      ✅ {prov:12s} : {count} modèle(s)")

    missing = [p for p in PROVIDERS if p not in by_provider]
    for prov in missing:
        env_key = PROVIDERS[prov].get('base_url_env') or PROVIDERS[prov]['env_key']
        logger.info(f"      ⚠️  {prov:12s} : ❌ désactivé ({env_key} manquante)")

    logger.info(f"   Défaut : {DEFAULT_MODEL_ID} (utilisable maintenant : {get_effective_default_id()})")
    logger.info(f"   Fallback final : {FALLBACK_MODEL_ID}")
    logger.info("=" * 60)


# ============================================================
# EXÉCUTION DIRECTE (debug)
# ============================================================
if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    log_catalog_status()
    print("\n" + "=" * 60)
    print("Chaîne de fallback pour 'gpt-4o' :")
    for m in get_fallback_chain('gpt-4o'):
        print(f"   → {m['id']:32s} ({m['provider']})")
    print("\n" + "=" * 60)
    print("Modèles gratuits :")
    for m in get_free_models():
        print(f"   • {m['id']:32s} {m['display_name']}")

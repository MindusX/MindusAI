"""
api_public_routes.py — API publique v1 de Mindus Forge (authentifiable par clé API).

Préfixe : /api/v1
Auth    : Header  "Authorization: Bearer mf_xxxxx"

────────────────────────────────────────────────────────────────────────────
COMMENT ÇA MARCHE
────────────────────────────────────────────────────────────────────────────
Chaque route est déclarée avec le décorateur @endpoint(...). Ce décorateur fait
DEUX choses à la fois :
    1. il enregistre la route Flask (avec contrôle de clé API + scopes + quota) ;
    2. il enregistre la documentation de la route dans API_REGISTRY.

API_REGISTRY est ensuite utilisé par :
    • GET /api/v1/openapi.json          → spécification OpenAPI 3.0 (importable
                                          dans Postman, Insomnia, Swagger UI…)
    • la page /documentation            → référence générée depuis ce JSON
    • la page /api-keys (testeur)       → liste des endpoints testables
Ajouter un endpoint = écrire UNE fonction avec @endpoint(...). La doc et le
testeur se mettent à jour tout seuls.

────────────────────────────────────────────────────────────────────────────
SCOPES (hiérarchiques)
────────────────────────────────────────────────────────────────────────────
    read   → lecture seule
    write  → read + création / modification / suppression de ses propres données
    admin  → write + gestion des clés API

────────────────────────────────────────────────────────────────────────────
QUOTAS (par clé, fenêtre glissante d'une minute)
────────────────────────────────────────────────────────────────────────────
    Plan gratuit : 60 req/min  ·  Plan payant : 300 req/min  ·  VIP : 600 req/min
    En-têtes : X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Reset
    Dépassement : HTTP 429 + en-tête Retry-After.
    ⚠️ Les compteurs sont gardés en mémoire, par processus serveur (gunicorn).

────────────────────────────────────────────────────────────────────────────
FORMAT DE RÉPONSE
────────────────────────────────────────────────────────────────────────────
    Succès : {"success": true, "data": {...}, "meta": {"key_id", "scopes", "user_id", "request_id", ...}}
    Erreur : {"success": false, "error": "...", "code": "...", "details": {...}, "request_id": "..."}

Enregistrement dans app.py (inchangé) :
    from api_public_routes import api_public_bp
    app.register_blueprint(api_public_bp)
"""

import logging
import os
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta
from functools import wraps

from flask import Blueprint, request, jsonify, g

from api_keys_handlers import validate_api_key

logger = logging.getLogger(__name__)

# ============================================================
# CONSTANTES
# ============================================================
API_VERSION = 'v1'
API_PREFIX = '/api/v1'
VALID_SCOPES = ('read', 'write', 'admin')

# Un scope supérieur inclut les scopes inférieurs.
_SCOPE_HIERARCHY = {
    'admin': {'admin', 'write', 'read'},
    'write': {'write', 'read'},
    'read': {'read'},
}

RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_FREE = 60
RATE_LIMIT_PAID = 300
RATE_LIMIT_VIP = 600

MAX_PAGE_SIZE = 100

api_public_bp = Blueprint('api_public', __name__, url_prefix=API_PREFIX)

# Registre de documentation (alimenté par @endpoint)
API_REGISTRY = []

# Ordre + description des groupes dans la doc
API_TAGS = [
    ('Meta', 'Health, key introspection and the machine-readable spec.'),
    ('Account', 'Profile, credits, models and usage of the account that owns the key.'),
    ('API Keys', 'List, create and revoke API keys programmatically.'),
    ('Notifications', 'Read and manage in-app notifications.'),
    ('Tasks', 'Code generation tasks (Forge) created from the platform.'),
    ('Chat', 'Talk to the AI through the API, with per-model limits; manage chat conversations.'),
    ('Sites', 'Websites hosted through Mindus Forge.'),
    ('Explore', 'Public repositories shared in the Explore Hub.'),
]


# ============================================================
# ERREURS
# ============================================================
class ApiValidationError(Exception):
    """Erreur de validation d'un paramètre ou du body (→ HTTP 400)."""

    def __init__(self, message, code='VALIDATION_ERROR', details=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details


# ============================================================
# HELPERS : RÉPONSES STANDARDISÉES
# ============================================================
def api_success(data, meta=None, status_code=200):
    """Réponse standardisée en cas de succès."""
    meta = dict(meta or {})

    if getattr(g, 'api_key', None):
        meta.setdefault('key_id', g.api_key.id)
        meta.setdefault('scopes', _parse_scopes(g.api_key.scopes))
    if getattr(g, 'api_user', None):
        meta.setdefault('user_id', g.api_user.id)
    if getattr(g, 'request_id', None):
        meta.setdefault('request_id', g.request_id)

    return jsonify({'success': True, 'data': data, 'meta': meta}), status_code


def api_error(message, status_code=400, error_code=None, details=None, meta=None):
    """Réponse standardisée en cas d'erreur."""
    payload = {'success': False, 'error': message}
    if error_code:
        payload['code'] = error_code
    if details:
        payload['details'] = details
    if meta:
        payload['meta'] = meta
    if getattr(g, 'request_id', None):
        payload['request_id'] = g.request_id
    return jsonify(payload), status_code


# ============================================================
# HELPERS : PARSING
# ============================================================
def _parse_scopes(scopes_field):
    """'read,write' → ['read', 'write'] ; None → []"""
    if not scopes_field:
        return []
    if isinstance(scopes_field, (list, tuple)):
        return [str(s).strip() for s in scopes_field if str(s).strip()]
    return [s.strip() for s in str(scopes_field).split(',') if s.strip()]


def _effective_scopes(scopes):
    """Étend les scopes selon la hiérarchie (admin ⊇ write ⊇ read)."""
    out = set()
    for s in scopes:
        out |= _SCOPE_HIERARCHY.get(s, {s})
    return out


def _extract_bearer_token():
    """Extrait la clé depuis 'Authorization: Bearer mf_xxx'."""
    auth_header = request.headers.get('Authorization', '')
    if not auth_header:
        return None
    parts = auth_header.split()
    if len(parts) != 2 or parts[0].lower() != 'bearer':
        return None
    return parts[1].strip() or None


def _iso(dt):
    return (dt.isoformat() + 'Z') if dt else None


def _int_arg(name, default, minimum=0, maximum=None):
    """Lit un paramètre de query entier, borné."""
    raw = request.args.get(name)
    if raw is None or raw == '':
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ApiValidationError(
            f'Query parameter "{name}" must be an integer', details={'field': name, 'received': raw}
        )
    if value < minimum or (maximum is not None and value > maximum):
        bounds = f'>= {minimum}' + (f' and <= {maximum}' if maximum is not None else '')
        raise ApiValidationError(
            f'Query parameter "{name}" must be {bounds}', details={'field': name, 'received': value}
        )
    return value


def _bool_arg(name, default=False):
    raw = request.args.get(name)
    if raw is None or raw == '':
        return default
    return str(raw).strip().lower() in ('1', 'true', 'yes', 'on')


def _page_args(default_limit=20):
    return _int_arg('limit', default_limit, 1, MAX_PAGE_SIZE), _int_arg('offset', 0, 0, 10_000_000)


def _page_meta(limit, offset, total):
    return {
        'pagination': {
            'limit': limit,
            'offset': offset,
            'total': total,
            'has_more': offset + limit < total,
        }
    }


def _json_body(required=True):
    """Retourne le body JSON (dict). Lève ApiValidationError sinon."""
    data = request.get_json(silent=True)
    if data is None and not required:
        return {}
    if not isinstance(data, dict):
        raise ApiValidationError(
            'Request body must be a JSON object (Content-Type: application/json)',
            code='INVALID_JSON',
        )
    return data


# ============================================================
# QUOTAS (fenêtre glissante, en mémoire)
# ============================================================
_RL_LOCK = threading.Lock()
_RL_BUCKETS = {}  # key_id -> deque[timestamps]


def _rate_limit_for_plan(plan_type):
    plan = plan_type or 'free_tier'
    if plan.startswith('vip_'):
        return RATE_LIMIT_VIP
    if plan == 'free_tier':
        return RATE_LIMIT_FREE
    return RATE_LIMIT_PAID


def _rate_check(key_id, limit):
    """
    Enregistre un appel pour cette clé et indique si le quota est respecté.
    Retourne (allowed, remaining, reset_epoch, retry_after_seconds).
    """
    now = time.time()
    with _RL_LOCK:
        if len(_RL_BUCKETS) > 5000:  # nettoyage des clés inactives
            for k in [k for k, d in _RL_BUCKETS.items() if not d or d[-1] < now - RATE_LIMIT_WINDOW_SECONDS]:
                _RL_BUCKETS.pop(k, None)

        bucket = _RL_BUCKETS.setdefault(key_id, deque())
        while bucket and bucket[0] <= now - RATE_LIMIT_WINDOW_SECONDS:
            bucket.popleft()

        if len(bucket) >= limit:
            reset = int(bucket[0] + RATE_LIMIT_WINDOW_SECONDS)
            retry = max(1, int(bucket[0] + RATE_LIMIT_WINDOW_SECONDS - now) + 1)
            return False, 0, reset, retry

        bucket.append(now)
        return True, limit - len(bucket), int(bucket[0] + RATE_LIMIT_WINDOW_SECONDS), 0


def _plan_type_for(user_id):
    try:
        from models import Subscription
        sub = Subscription.query.filter_by(user_id=user_id).first()
        return (sub.plan_type if sub else None) or 'free_tier'
    except Exception as e:  # pragma: no cover
        logger.warning(f"[API_V1] plan lookup failed: {e}")
        return 'free_tier'


# ============================================================
# DÉCORATEUR : @api_key_required
# ============================================================
def api_key_required(scopes=None):
    """
    Protège une route par clé API.

        @api_key_required()                    # toute clé valide
        @api_key_required(scopes=['read'])     # scope read (ou write / admin)

    Effets de bord : g.api_user, g.api_key, g.rate_limit ; met à jour last_used.

    Erreurs : 401 MISSING_API_KEY / INVALID_API_KEY / USER_NOT_FOUND
              403 KEY_INACTIVE / INSUFFICIENT_SCOPE
              429 RATE_LIMITED
    """
    required = list(scopes or [])

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            raw_key = _extract_bearer_token()

            if not raw_key:
                logger.warning(f"[API_KEY_AUTH] Requête sans Bearer token sur {request.path} depuis {request.remote_addr}")
                return api_error(
                    'Missing API key. Provide it via header: Authorization: Bearer mf_xxxxx',
                    status_code=401, error_code='MISSING_API_KEY',
                )

            user_dict = validate_api_key(None, raw_key)
            if not user_dict:
                logger.warning(f"[API_KEY_AUTH] Clé invalide ou expirée sur {request.path} depuis {request.remote_addr}")
                return api_error('Invalid or revoked API key', status_code=401, error_code='INVALID_API_KEY')

            from models import User, ApiKey
            import hashlib

            api_user = User.query.get(user_dict.get('id'))
            if not api_user:
                return api_error('User not found for this API key', status_code=401, error_code='USER_NOT_FOUND')

            hashed_key = hashlib.sha256(raw_key.encode()).hexdigest()
            api_key = ApiKey.query.filter_by(hashed_key=hashed_key).first()
            if not api_key:
                return api_error('API key record not found', status_code=401, error_code='KEY_RECORD_NOT_FOUND')

            if api_key.status != 'active':
                return api_error(
                    f'API key is not active (status: {api_key.status})',
                    status_code=403, error_code='KEY_INACTIVE',
                )

            key_scopes = _parse_scopes(api_key.scopes)
            granted = _effective_scopes(key_scopes)
            missing = [s for s in required if s not in granted]
            if missing:
                logger.warning(f"[API_KEY_AUTH] Clé {api_key.id} manque {missing}. Présents: {key_scopes}")
                return api_error(
                    f'Insufficient scopes. Missing: {", ".join(missing)}',
                    status_code=403, error_code='INSUFFICIENT_SCOPE',
                    details={'required': required, 'present': key_scopes, 'missing': missing},
                )

            g.api_user = api_user
            g.api_key = api_key

            # ---- Quota ----
            limit = _rate_limit_for_plan(_plan_type_for(api_user.id))
            allowed, remaining, reset, retry_after = _rate_check(api_key.id, limit)
            g.rate_limit = {'limit': limit, 'remaining': remaining, 'reset': reset}
            if not allowed:
                resp, status = api_error(
                    f'Rate limit exceeded ({limit} requests per minute). Retry in {retry_after}s.',
                    status_code=429, error_code='RATE_LIMITED',
                    details={'limit_per_minute': limit, 'retry_after_seconds': retry_after},
                )
                resp.headers['Retry-After'] = str(retry_after)
                return resp, status

            return f(*args, **kwargs)

        return decorated_function

    return decorator


# ============================================================
# HOOKS DU BLUEPRINT : request-id + en-têtes de quota
# ============================================================
@api_public_bp.before_request
def _bp_before_request():
    g.request_id = 'req_' + uuid.uuid4().hex[:16]


@api_public_bp.after_request
def _bp_after_request(response):
    rid = getattr(g, 'request_id', None)
    if rid:
        response.headers['X-Request-Id'] = rid
    rl = getattr(g, 'rate_limit', None)
    if rl:
        response.headers['X-RateLimit-Limit'] = str(rl['limit'])
        response.headers['X-RateLimit-Remaining'] = str(rl['remaining'])
        response.headers['X-RateLimit-Reset'] = str(rl['reset'])
    response.headers.setdefault('Cache-Control', 'no-store')
    return response


# ============================================================
# DÉCORATEUR : @endpoint (route Flask + documentation)
# ============================================================
def _to_flask_rule(path, params):
    """'/tasks/{task_uuid}' → '/tasks/<task_uuid>' (ou <int:id> si integer)."""
    types = {p['name']: p.get('type', 'string') for p in (params or []) if p.get('in') == 'path'}
    rule = path
    for name, typ in types.items():
        conv = 'int:' if typ == 'integer' else ''
        rule = rule.replace('{' + name + '}', '<' + conv + name + '>')
    return rule


def endpoint(method, path, *, tag, summary, description='', scope=None, auth=True,
             params=None, body=None, response=None, status=200, paginated=False,
             errors=(), testable=False):
    """
    Déclare une route de l'API publique ET sa documentation.

    method      : 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE'
    path        : chemin relatif à /api/v1, style OpenAPI  ex: '/tasks/{task_uuid}'
    tag         : groupe dans la doc (voir API_TAGS)
    scope       : None | 'read' | 'write' | 'admin'   (ignoré si auth=False)
    params      : [{'name','in':'query'|'path','type','description','required','default','enum'}]
    body        : {'required': bool, 'fields': [{'name','type','required','description'}], 'example': {...}}
    response    : exemple du champ "data" de la réponse
    paginated   : ajoute meta.pagination à l'exemple
    errors      : codes HTTP supplémentaires possibles (ex: (404,))
    testable    : exposé dans le testeur de la page /api-keys
    """
    def deco(fn):
        view = api_key_required(scopes=[scope] if scope else [])(fn) if auth else fn
        api_public_bp.add_url_rule(
            _to_flask_rule(path, params), endpoint=fn.__name__, view_func=view, methods=[method]
        )
        API_REGISTRY.append({
            'id': fn.__name__,
            'method': method,
            'path': path,
            'tag': tag,
            'summary': summary,
            'description': description,
            'scope': scope if auth else None,
            'auth': auth,
            'params': params or [],
            'body': body,
            'response': response,
            'status': status,
            'paginated': paginated,
            'errors': list(errors),
            'testable': testable,
        })
        return fn

    return deco


def _P(name, where, typ, description, required=False, default=None, enum=None):
    """Raccourci pour décrire un paramètre."""
    p = {'name': name, 'in': where, 'type': typ, 'description': description, 'required': required}
    if default is not None:
        p['default'] = default
    if enum:
        p['enum'] = enum
    return p


_LIMIT = _P('limit', 'query', 'integer', f'Page size (1–{MAX_PAGE_SIZE}).', default=20)
_OFFSET = _P('offset', 'query', 'integer', 'Number of items to skip.', default=0)

_SAMPLE_KEY = {
    'id': 5, 'name': 'Production server', 'scopes': ['read', 'write'], 'status': 'active',
    'created_at': '2026-01-01T09:30:00Z', 'last_used': '2026-06-04T12:00:00Z',
}


# ============================================================
# ░░ META ░░
# ============================================================
@endpoint(
    'GET', '/status', tag='Meta', auth=False, testable=False,
    summary='Service status',
    description='Public health check — no API key needed. Returns 503 when a dependency is degraded. '
                'Safe to poll from an uptime monitor.',
    response={'status': 'operational', 'api_version': 'v1', 'database': 'ok', 'timestamp': '2026-06-04T12:34:56.789Z'},
    errors=(503,),
)
def service_status():
    db_state = 'ok'
    try:
        from models import db
        from sqlalchemy import text
        db.session.execute(text('SELECT 1'))
    except Exception as e:
        logger.error(f"[API_V1_STATUS] DB check failed: {e}")
        db_state = 'degraded'

    payload = {
        'status': 'operational' if db_state == 'ok' else 'degraded',
        'api_version': API_VERSION,
        'database': db_state,
        'timestamp': datetime.utcnow().isoformat() + 'Z',
    }
    return api_success(payload, status_code=200 if db_state == 'ok' else 503)


@endpoint(
    'GET', '/ping', tag='Meta', testable=True,
    summary='Check that your key works',
    description='Smallest authenticated call. No scope required — any active key succeeds.',
    response={'message': 'pong', 'timestamp': '2026-06-04T12:34:56.789Z', 'server': 'mindus-forge', 'api_version': 'v1'},
)
def ping():
    return api_success({
        'message': 'pong',
        'timestamp': datetime.utcnow().isoformat() + 'Z',
        'server': 'mindus-forge',
        'api_version': API_VERSION,
    })


@endpoint(
    'GET', '/key', tag='Meta', testable=True,
    summary='Inspect the current key',
    description='Returns the metadata of the key used for this request: scopes, status and your current '
                'per-minute quota. The secret itself is never returned.',
    response={**_SAMPLE_KEY, 'rate_limit': {'limit_per_minute': 300, 'remaining': 299, 'reset_at': 1780576560}},
)
def current_key():
    k = g.api_key
    rl = getattr(g, 'rate_limit', {}) or {}
    return api_success({
        'id': k.id,
        'name': k.name,
        'scopes': _parse_scopes(k.scopes),
        'status': k.status,
        'created_at': _iso(k.created_at),
        'last_used': _iso(k.last_used),
        'rate_limit': {
            'limit_per_minute': rl.get('limit'),
            'remaining': rl.get('remaining'),
            'reset_at': rl.get('reset'),
        },
    })


# ============================================================
# ░░ ACCOUNT ░░
# ============================================================
@endpoint(
    'GET', '/me', tag='Account', scope='read', testable=True,
    summary='Get your profile',
    description='Returns the account that owns the API key.',
    response={
        'id': 12, 'name': 'John Doe', 'username': 'johndoe', 'email': 'john@example.com',
        'platform': 'github', 'avatar_url': 'https://avatars.example.com/u/12',
        'plan_type': 'pro_tier', 'is_vip': False, 'member_since': '2025-01-15T10:00:00Z',
    },
)
def me():
    user = g.api_user

    plan_type = 'free_tier'
    is_vip = False
    try:
        from models import Subscription
        sub = Subscription.query.filter_by(user_id=user.id).first()
        if sub:
            plan_type = sub.plan_type or 'free_tier'
            is_vip = plan_type.startswith('vip_') if plan_type else False
    except Exception as e:
        logger.warning(f"[API_V1_ME] Impossible de charger subscription: {e}")

    public_email = user.custom_email or user.email or None
    if public_email and '@users.noreply.github.com' in public_email:
        public_email = None

    return api_success({
        'id': user.id,
        'name': user.name or user.username or 'User',
        'username': user.username,
        'email': public_email,
        'platform': user.platform,
        'avatar_url': user.avatar_url,
        'plan_type': plan_type,
        'is_vip': is_vip,
        'member_since': _iso(user.created_at),
    })


@endpoint(
    'GET', '/credits', tag='Account', scope='read', testable=True,
    summary='Get your credits and quotas',
    description='Forge credits plus the remaining AI Site and CV analysis quotas of your plan.',
    response={
        'forge_credits': 42, 'plan_type': 'pro_tier', 'plan_status': 'active', 'is_vip': False,
        'ai_site_remaining': 15, 'cv_analysis_remaining': 8,
    },
)
def credits():
    user = g.api_user

    forge_credits = 0
    plan_type = 'free_tier'
    plan_status = 'active'
    is_vip = False
    ai_site_remaining = 0
    cv_analysis_remaining = 0

    try:
        from models import Subscription
        sub = Subscription.query.filter_by(user_id=user.id).first()
        if sub:
            forge_credits = sub.forge_credits or 0
            plan_type = sub.plan_type or 'free_tier'
            plan_status = sub.plan_status or 'active'
            is_vip = plan_type.startswith('vip_') if plan_type else False
            try:    # portefeuille unique : actions encore payables avec le solde
                import credits_wallet
                ai_site_remaining = int(forge_credits) // credits_wallet.action_cost('ai_site')
                cv_analysis_remaining = int(forge_credits) // credits_wallet.action_cost('cv_analysis')
            except Exception:
                ai_site_remaining = cv_analysis_remaining = 0
    except Exception as e:
        logger.warning(f"[API_V1_CREDITS] Impossible de charger subscription: {e}")

    return api_success({
        'forge_credits': forge_credits,
        'plan_type': plan_type,
        'plan_status': plan_status,
        'is_vip': is_vip,
        'ai_site_remaining': ai_site_remaining,
        'cv_analysis_remaining': cv_analysis_remaining,
    })


@endpoint(
    'GET', '/models', tag='Account', scope='read', testable=True,
    summary='List AI models',
    description='AI models exposed by the platform, with tier, credit cost, context window and live availability. '
                '`api_limits` gives the chat API limits of each model (input/output tokens, requests per minute and per day). '
                'Provider names and secrets are never exposed.',
    params=[
        _P('tier', 'query', 'string', 'Only return models of this tier.', enum=['fast', 'versatile', 'powerful', 'free']),
        _P('available', 'query', 'boolean', 'When true, hide models that are currently unavailable.', default=False),
    ],
    response={
        'models': [{
            'id': 'gpt-4o', 'display_name': 'GPT-4o', 'tier': 'versatile', 'is_free': False,
            'supports_streaming': True, 'supports_tools': True, 'credit_cost': 2,
            'context_window': 128000, 'is_available': True,
            'api_limits': {
                'chat_enabled': True, 'max_input_tokens': 16000, 'max_output_tokens': 2048,
                'requests_per_minute': 10, 'requests_per_day': 150, 'min_credits_per_request': 1,
            },
        }],
        'default_id': 'indpnsai', 'total': 1,
    },
)
def list_models():
    tier = (request.args.get('tier') or '').strip().lower()
    only_available = _bool_arg('available', False)
    if tier and tier not in ('fast', 'versatile', 'powerful', 'free'):
        raise ApiValidationError('Query parameter "tier" must be one of: fast, versatile, powerful, free',
                                 details={'field': 'tier', 'received': tier})
    try:
        from model_catalog import get_all_models, to_public_dict, get_effective_default_id
        import api_chat
        models = []
        for raw_model in get_all_models():
            item = to_public_dict(raw_model)
            item['api_limits'] = api_chat.public_limits(raw_model)     # limites du chat API pour ce modèle
            models.append(item)
        default_id = get_effective_default_id()
    except Exception as e:
        logger.error(f"[API_V1_MODELS] {e}")
        return api_error('Model catalog is unavailable', status_code=500, error_code='INTERNAL_ERROR')

    if tier:
        models = [m for m in models if m.get('tier') == tier]
    if only_available:
        models = [m for m in models if m.get('is_available')]

    return api_success({'models': models, 'default_id': default_id, 'total': len(models)})


@endpoint(
    'GET', '/usage', tag='Account', scope='read', testable=True,
    summary='Get your AI usage',
    description='Aggregated AI calls made on your behalf over a rolling window: totals, tokens, a breakdown by '
                'feature and a per-day series.',
    params=[_P('days', 'query', 'integer', 'Window size in days (1–90).', default=30)],
    response={
        'window_days': 30, 'requests': 128, 'successful': 125, 'failed': 3, 'tokens': 84210,
        'by_feature': [{'feature': 'chat', 'requests': 90, 'tokens': 60100}],
        'by_day': [{'date': '2026-06-03', 'requests': 14, 'tokens': 9020}],
    },
)
def usage():
    days = _int_arg('days', 30, 1, 90)
    user = g.api_user
    since = datetime.utcnow() - timedelta(days=days)

    try:
        from models import db, ApiUsageLog
        from sqlalchemy import func

        base = [ApiUsageLog.user_id == user.id, ApiUsageLog.created_at >= since]
        total = db.session.query(func.count(ApiUsageLog.id)).filter(*base).scalar() or 0
        ok = db.session.query(func.count(ApiUsageLog.id)).filter(*base, ApiUsageLog.success.is_(True)).scalar() or 0
        tokens = db.session.query(func.coalesce(func.sum(ApiUsageLog.tokens_used), 0)).filter(*base).scalar() or 0

        by_feature = (
            db.session.query(
                ApiUsageLog.feature, func.count(ApiUsageLog.id), func.coalesce(func.sum(ApiUsageLog.tokens_used), 0)
            ).filter(*base).group_by(ApiUsageLog.feature).order_by(func.count(ApiUsageLog.id).desc()).all()
        )
        day_col = func.date(ApiUsageLog.created_at)
        by_day = (
            db.session.query(day_col, func.count(ApiUsageLog.id), func.coalesce(func.sum(ApiUsageLog.tokens_used), 0))
            .filter(*base).group_by(day_col).order_by(day_col.asc()).all()
        )
    except Exception as e:
        logger.error(f"[API_V1_USAGE] user={user.id}: {e}")
        return api_error('Failed to compute usage', status_code=500, error_code='INTERNAL_ERROR')

    return api_success({
        'window_days': days,
        'requests': int(total),
        'successful': int(ok),
        'failed': int(total) - int(ok),
        'tokens': int(tokens),
        'by_feature': [{'feature': f or 'other', 'requests': int(c), 'tokens': int(t)} for f, c, t in by_feature],
        'by_day': [{'date': str(d), 'requests': int(c), 'tokens': int(t)} for d, c, t in by_day],
    })


# ============================================================
# ░░ API KEYS ░░
# ============================================================
@endpoint(
    'GET', '/keys', tag='API Keys', scope='read', testable=True,
    summary='List your API keys',
    description='Metadata of every key you own. The secret is never returned — it is only shown once, at creation.',
    response={'keys': [_SAMPLE_KEY], 'total': 1},
)
def list_keys():
    user = g.api_user
    try:
        from models import ApiKey
        keys = ApiKey.query.filter_by(user_id=user.id).order_by(ApiKey.created_at.desc()).all()
        payload = [{
            'id': k.id,
            'name': k.name,
            'scopes': _parse_scopes(k.scopes),
            'status': k.status,
            'created_at': _iso(k.created_at),
            'last_used': _iso(k.last_used),
        } for k in keys]
        return api_success({'keys': payload, 'total': len(payload)})
    except Exception as e:
        logger.error(f"[API_V1_KEYS] Erreur listing keys pour user {user.id}: {e}")
        return api_error('Failed to list API keys', status_code=500, error_code='INTERNAL_ERROR')


@endpoint(
    'POST', '/keys', tag='API Keys', scope='admin', status=201,
    summary='Create an API key',
    description='Creates a new key. The raw secret is returned **once** in `data.key` — store it immediately. '
                'Requires an `admin` key. Use it to rotate keys automatically.',
    body={
        'required': True,
        'fields': [
            {'name': 'name', 'type': 'string', 'required': True, 'description': 'Label shown in the dashboard (1–100 characters).'},
            {'name': 'scopes', 'type': 'string[]', 'required': False,
             'description': 'Any of "read", "write", "admin". Defaults to ["read"].'},
        ],
        'example': {'name': 'CI pipeline', 'scopes': ['read', 'write']},
    },
    response={**_SAMPLE_KEY, 'name': 'CI pipeline', 'key': 'mf_Q2x…(shown once)…'},
)
def create_key():
    from api_keys_handlers import generate_api_key, create_api_key_in_baserow

    body = _json_body()
    name = str(body.get('name') or '').strip()
    if not name or len(name) > 100:
        raise ApiValidationError('"name" is required (1–100 characters)', details={'field': 'name'})

    raw_scopes = body.get('scopes', ['read'])
    scopes = _parse_scopes(raw_scopes)
    invalid = [s for s in scopes if s not in VALID_SCOPES]
    if invalid or not scopes:
        raise ApiValidationError(
            f'"scopes" must be a non-empty list of: {", ".join(VALID_SCOPES)}',
            details={'field': 'scopes', 'invalid': invalid, 'allowed': list(VALID_SCOPES)},
        )
    scopes_csv = ','.join(s for s in VALID_SCOPES if s in scopes)

    raw_key, hashed_key = generate_api_key('mf')
    record = create_api_key_in_baserow(None, g.api_user.id, name, hashed_key, scopes_csv)
    if not record:
        return api_error('Failed to create the API key', status_code=500, error_code='INTERNAL_ERROR')

    return api_success({
        'id': record.get('id'),
        'name': name,
        'scopes': scopes_csv.split(','),
        'status': 'active',
        'created_at': record.get('Date_Creation'),
        'last_used': None,
        'key': raw_key,
    }, status_code=201)


@endpoint(
    'DELETE', '/keys/{key_id}', tag='API Keys', scope='admin', errors=(404,),
    params=[_P('key_id', 'path', 'integer', 'ID of the key to revoke.', required=True)],
    summary='Revoke an API key',
    description='Permanently deletes one of your keys. Applications using it lose access immediately. '
                'Deleting the key used for this very request is allowed.',
    response={'id': 5, 'deleted': True, 'was_current_key': False},
)
def delete_key(key_id):
    from models import ApiKey
    from api_keys_handlers import delete_api_key_in_baserow

    target = ApiKey.query.filter_by(id=key_id, user_id=g.api_user.id).first()
    if not target:
        return api_error('API key not found', status_code=404, error_code='NOT_FOUND', details={'key_id': key_id})

    was_current = target.id == g.api_key.id
    if not delete_api_key_in_baserow(None, key_id):
        return api_error('Failed to delete the API key', status_code=500, error_code='INTERNAL_ERROR')

    return api_success({'id': key_id, 'deleted': True, 'was_current_key': was_current})


# ============================================================
# ░░ NOTIFICATIONS ░░
# ============================================================
def _notif_payload(n):
    return {
        'id': n.id,
        'type': n.type,
        'title': n.title,
        'message': n.message,
        'link': n.link,
        'is_read': bool(n.is_read),
        'created_at': _iso(n.created_at),
        'read_at': _iso(n.read_at),
    }


_SAMPLE_NOTIF = {
    'id': 87, 'type': 'api_key_created', 'title': 'New API key created',
    'message': 'Your API key "CI pipeline" was created.', 'link': '/api-keys',
    'is_read': False, 'created_at': '2026-06-04T12:00:00Z', 'read_at': None,
}


@endpoint(
    'GET', '/notifications', tag='Notifications', scope='read', testable=True, paginated=True,
    summary='List notifications',
    description='Your notifications, newest first.',
    params=[
        _P('unread', 'query', 'boolean', 'Only return unread notifications.', default=False),
        _P('type', 'query', 'string', 'Filter by notification type, e.g. `api_key_created`.'),
        _LIMIT, _OFFSET,
    ],
    response={'notifications': [_SAMPLE_NOTIF], 'unread_count': 3},
)
def list_notifications():
    from models import Notification

    limit, offset = _page_args()
    q = Notification.query.filter_by(user_id=g.api_user.id)
    if _bool_arg('unread', False):
        q = q.filter_by(is_read=False)
    ntype = (request.args.get('type') or '').strip()
    if ntype:
        q = q.filter_by(type=ntype)

    total = q.count()
    rows = q.order_by(Notification.created_at.desc()).offset(offset).limit(limit).all()
    unread = Notification.query.filter_by(user_id=g.api_user.id, is_read=False).count()

    return api_success(
        {'notifications': [_notif_payload(n) for n in rows], 'unread_count': unread},
        meta=_page_meta(limit, offset, total),
    )


@endpoint(
    'POST', '/notifications/read', tag='Notifications', scope='write', testable=True,
    summary='Mark notifications as read',
    description='Pass either `ids` (up to 100) or `all: true`.',
    body={
        'required': True,
        'fields': [
            {'name': 'ids', 'type': 'integer[]', 'required': False, 'description': 'Notification IDs to mark as read.'},
            {'name': 'all', 'type': 'boolean', 'required': False, 'description': 'Mark every unread notification as read.'},
        ],
        'example': {'ids': [87, 88]},
    },
    response={'updated': 2, 'unread_count': 1},
)
def mark_notifications_read():
    from models import db, Notification

    body = _json_body()
    uid = g.api_user.id
    now = datetime.utcnow()

    if body.get('all') is True:
        q = Notification.query.filter_by(user_id=uid, is_read=False)
    else:
        ids = body.get('ids')
        if not isinstance(ids, list) or not ids or len(ids) > 100 or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
            raise ApiValidationError('Provide "ids" (1–100 integers) or "all": true', details={'field': 'ids'})
        q = Notification.query.filter(Notification.user_id == uid, Notification.is_read.is_(False), Notification.id.in_(ids))

    try:
        updated = q.update({'is_read': True, 'read_at': now}, synchronize_session=False)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"[API_V1_NOTIF_READ] user={uid}: {e}")
        return api_error('Failed to update notifications', status_code=500, error_code='INTERNAL_ERROR')

    unread = Notification.query.filter_by(user_id=uid, is_read=False).count()
    return api_success({'updated': updated, 'unread_count': unread})


@endpoint(
    'DELETE', '/notifications/{notification_id}', tag='Notifications', scope='write', errors=(404,),
    params=[_P('notification_id', 'path', 'integer', 'Notification ID.', required=True)],
    summary='Delete a notification',
    response={'id': 87, 'deleted': True},
)
def delete_notification(notification_id):
    from models import db, Notification

    n = Notification.query.filter_by(id=notification_id, user_id=g.api_user.id).first()
    if not n:
        return api_error('Notification not found', status_code=404, error_code='NOT_FOUND',
                         details={'notification_id': notification_id})
    try:
        db.session.delete(n)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"[API_V1_NOTIF_DELETE] {e}")
        return api_error('Failed to delete the notification', status_code=500, error_code='INTERNAL_ERROR')
    return api_success({'id': notification_id, 'deleted': True})


# ============================================================
# ░░ TASKS (Forge) ░░
# ============================================================
_TASK_STATUSES = ['pending', 'running', 'completed', 'failed']


def _task_payload(t):
    return {
        'task_uuid': t.task_uuid,
        'project_name': t.project_name,
        'description': t.description,
        'platform': t.platform,
        'repository_name': t.repository_name,
        'repository_url': t.repository_url,
        'status': t.status,
        'error_message': t.error_message,
        'files_count': t.files_count or 0,
        'created_at': _iso(t.created_at),
        'updated_at': _iso(t.updated_at),
        'completed_at': _iso(t.completed_at),
    }


_SAMPLE_TASK = {
    'task_uuid': '3f1c9a52-7d0e-4b1a-9c55-2f6a1e0d8b21', 'project_name': 'Portfolio',
    'description': 'Personal portfolio website', 'platform': 'github', 'repository_name': 'portfolio',
    'repository_url': 'https://github.com/johndoe/portfolio', 'status': 'completed', 'error_message': None,
    'files_count': 14, 'created_at': '2026-06-03T08:00:00Z', 'updated_at': '2026-06-03T08:02:11Z',
    'completed_at': '2026-06-03T08:02:11Z',
}


@endpoint(
    'GET', '/tasks', tag='Tasks', scope='read', testable=True, paginated=True,
    summary='List generation tasks',
    description='Code generation tasks started from your account, newest first.',
    params=[
        _P('status', 'query', 'string', 'Filter by task status. Common values: pending, running, completed, failed.'),
        _LIMIT, _OFFSET,
    ],
    response={'tasks': [_SAMPLE_TASK]},
)
def list_tasks():
    from models import ForgeTask

    limit, offset = _page_args()
    q = ForgeTask.query.filter_by(user_id=g.api_user.id)
    status_filter = (request.args.get('status') or '').strip().lower()
    if status_filter:
        q = q.filter(ForgeTask.status == status_filter)

    total = q.count()
    rows = q.order_by(ForgeTask.created_at.desc()).offset(offset).limit(limit).all()
    return api_success({'tasks': [_task_payload(t) for t in rows]}, meta=_page_meta(limit, offset, total))


@endpoint(
    'GET', '/tasks/{task_uuid}', tag='Tasks', scope='read', testable=True, errors=(404,),
    params=[_P('task_uuid', 'path', 'string', 'Task UUID, as returned by `GET /tasks`.', required=True)],
    summary='Get a generation task',
    description='Use it to poll the progress of a task until `status` is `completed` or `failed`.',
    response=_SAMPLE_TASK,
)
def get_task(task_uuid):
    from models import ForgeTask

    t = ForgeTask.query.filter_by(task_uuid=task_uuid, user_id=g.api_user.id).first()
    if not t:
        return api_error('Task not found', status_code=404, error_code='NOT_FOUND', details={'task_uuid': task_uuid})
    return api_success(_task_payload(t))


# ============================================================
# ░░ CHAT ░░
# ============================================================
def _session_payload(s, message_count=None):
    out = {
        'session_uuid': s.session_uuid,
        'title': s.title,
        'is_active': bool(s.is_active),
        'created_at': _iso(s.created_at),
        'updated_at': _iso(s.updated_at),
    }
    if message_count is not None:
        out['message_count'] = message_count
    return out


_SAMPLE_SESSION = {
    'session_uuid': '9d2b6c1e-41aa-4f0e-8a3b-0c7f5e2d1a90', 'title': 'Refactor auth module',
    'is_active': True, 'created_at': '2026-06-02T10:00:00Z', 'updated_at': '2026-06-02T10:42:00Z',
}


@endpoint(
    'GET', '/chat/sessions', tag='Chat', scope='read', testable=True, paginated=True,
    summary='List chat sessions',
    description='Your AI chat conversations, most recently updated first.',
    params=[_LIMIT, _OFFSET],
    response={'sessions': [_SAMPLE_SESSION]},
)
def list_chat_sessions():
    from models import ChatSession

    limit, offset = _page_args()
    q = ChatSession.query.filter_by(user_id=g.api_user.id)
    total = q.count()
    rows = q.order_by(ChatSession.updated_at.desc()).offset(offset).limit(limit).all()
    return api_success({'sessions': [_session_payload(s) for s in rows]}, meta=_page_meta(limit, offset, total))


@endpoint(
    'POST', '/chat/sessions', tag='Chat', scope='write', testable=True, status=201,
    summary='Create a chat session',
    description='Creates an empty conversation you can then continue from the web app.',
    body={
        'required': False,
        'fields': [{'name': 'title', 'type': 'string', 'required': False,
                    'description': 'Conversation title (max 255 characters).'}],
        'example': {'title': 'Plan the v2 migration'},
    },
    response=_SAMPLE_SESSION,
)
def create_chat_session():
    from models import db, ChatSession

    body = _json_body(required=False)
    title = str(body.get('title') or '').strip()[:255] or 'New conversation'
    try:
        s = ChatSession(user_id=g.api_user.id, title=title)
        db.session.add(s)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"[API_V1_CHAT_CREATE] {e}")
        return api_error('Failed to create the session', status_code=500, error_code='INTERNAL_ERROR')
    return api_success(_session_payload(s), status_code=201)


def _load_session(session_uuid):
    from models import ChatSession
    return ChatSession.query.filter_by(session_uuid=session_uuid, user_id=g.api_user.id).first()


@endpoint(
    'GET', '/chat/sessions/{session_uuid}', tag='Chat', scope='read', testable=True, errors=(404,),
    params=[
        _P('session_uuid', 'path', 'string', 'Session UUID.', required=True),
        _P('limit', 'query', 'integer', 'Max messages to return (1–200).', default=100),
        _P('order', 'query', 'string', 'Message order by time.', default='asc', enum=['asc', 'desc']),
    ],
    summary='Get a chat session with its messages',
    description='Attachments are not inlined; `has_files` tells you whether a message carried files.',
    response={**_SAMPLE_SESSION, 'message_count': 2, 'messages': [
        {'id': 301, 'role': 'user', 'content': 'How do I split this module?', 'has_files': False,
         'timestamp': '2026-06-02T10:01:00Z'},
        {'id': 302, 'role': 'assistant', 'content': 'Start by extracting the token helpers…', 'has_files': False,
         'timestamp': '2026-06-02T10:01:08Z'},
    ]},
)
def get_chat_session(session_uuid):
    from models import ChatMessage

    s = _load_session(session_uuid)
    if not s:
        return api_error('Chat session not found', status_code=404, error_code='NOT_FOUND',
                         details={'session_uuid': session_uuid})

    limit = _int_arg('limit', 100, 1, 200)
    order = (request.args.get('order') or 'asc').lower()
    if order not in ('asc', 'desc'):
        raise ApiValidationError('Query parameter "order" must be "asc" or "desc"', details={'field': 'order'})

    q = ChatMessage.query.filter_by(user_id=g.api_user.id, conversation_id=str(s.session_uuid))
    total = q.count()
    col = ChatMessage.timestamp.asc() if order == 'asc' else ChatMessage.timestamp.desc()
    rows = q.order_by(col).limit(limit).all()

    payload = _session_payload(s, message_count=total)
    payload['messages'] = [{
        'id': m.id,
        'role': m.role,
        'content': m.content,
        'has_files': bool(m.files_data),
        'timestamp': _iso(m.timestamp),
    } for m in rows]
    return api_success(payload)


@endpoint(
    'PATCH', '/chat/sessions/{session_uuid}', tag='Chat', scope='write', errors=(404,),
    params=[_P('session_uuid', 'path', 'string', 'Session UUID.', required=True)],
    summary='Rename a chat session',
    body={
        'required': True,
        'fields': [{'name': 'title', 'type': 'string', 'required': True, 'description': 'New title (1–255 characters).'}],
        'example': {'title': 'Auth module refactor — final'},
    },
    response={**_SAMPLE_SESSION, 'title': 'Auth module refactor — final'},
)
def rename_chat_session(session_uuid):
    from models import db

    s = _load_session(session_uuid)
    if not s:
        return api_error('Chat session not found', status_code=404, error_code='NOT_FOUND',
                         details={'session_uuid': session_uuid})

    title = str(_json_body().get('title') or '').strip()
    if not title or len(title) > 255:
        raise ApiValidationError('"title" is required (1–255 characters)', details={'field': 'title'})
    try:
        s.title = title
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"[API_V1_CHAT_RENAME] {e}")
        return api_error('Failed to rename the session', status_code=500, error_code='INTERNAL_ERROR')
    return api_success(_session_payload(s))


@endpoint(
    'DELETE', '/chat/sessions/{session_uuid}', tag='Chat', scope='write', errors=(404,),
    params=[_P('session_uuid', 'path', 'string', 'Session UUID.', required=True)],
    summary='Delete a chat session',
    description='Deletes the session **and all its messages**. This cannot be undone.',
    response={'session_uuid': '9d2b6c1e-41aa-4f0e-8a3b-0c7f5e2d1a90', 'deleted': True, 'messages_deleted': 12},
)
def delete_chat_session(session_uuid):
    from models import db, ChatMessage

    s = _load_session(session_uuid)
    if not s:
        return api_error('Chat session not found', status_code=404, error_code='NOT_FOUND',
                         details={'session_uuid': session_uuid})
    try:
        removed = ChatMessage.query.filter_by(
            user_id=g.api_user.id, conversation_id=str(s.session_uuid)
        ).delete(synchronize_session=False)
        db.session.delete(s)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"[API_V1_CHAT_DELETE] {e}")
        return api_error('Failed to delete the session', status_code=500, error_code='INTERNAL_ERROR')
    return api_success({'session_uuid': session_uuid, 'deleted': True, 'messages_deleted': removed})


# ------------------------------------------------------------
# Chat : envoyer un message à l'IA (limites par modèle : voir api_chat.py)
# ------------------------------------------------------------
_CHAT_LIMITS_NOTE = (
    'Every model has its own limits (see `api_limits` in `GET /models`): input and output tokens, requests per minute and '
    'per day. Premium models consume credits after the answer, based on the real cost; free models never do. '
    'If your credits cannot cover a long answer, `max_tokens` is lowered automatically (see `limits.output_reduced_by`). '
    'A failed call is never charged.'
)
_SAMPLE_CHAT_REPLY = {
    'id': 'msg_5f1c0a9d2b7e4c3a8d10', 'model': 'gpt-4o-mini', 'requested_model': 'gpt-4o-mini',
    'content': 'A Python decorator is a function that wraps another function to extend its behaviour…',
    'finish_reason': 'stop',
    'usage': {'prompt_tokens': 42, 'completion_tokens': 118, 'total_tokens': 160},
    'billing': {'credits_charged': 1, 'credits_remaining': 39},
    'limits': {'max_input_tokens': 24000, 'max_output_tokens': 1024, 'requests_per_minute': 20, 'requests_per_day': 300},
}


def _chat_error(e):
    resp, status = api_error(e.message, status_code=e.status, error_code=e.code, details=e.details)
    if e.retry_after:
        resp.headers['Retry-After'] = str(int(e.retry_after))
    return resp, status


def _chat_options(body):
    """Lit et valide model / max_tokens / temperature / system du body JSON."""
    import api_chat
    model = body.get('model')
    if model is not None and not isinstance(model, str):
        raise ApiValidationError('"model" must be a string', details={'field': 'model'})
    system = body.get('system')
    if system is not None and not isinstance(system, str):
        raise ApiValidationError('"system" must be a string', details={'field': 'system'})
    try:
        api_chat.validate_params(body.get('max_tokens'), body.get('temperature'))
    except ValueError as e:
        raise ApiValidationError(str(e))
    return model, system, body.get('max_tokens'), body.get('temperature')


@endpoint(
    'POST', '/chat/sessions/{session_uuid}/messages', tag='Chat', scope='write', errors=(402, 404, 413, 502, 503),
    params=[_P('session_uuid', 'path', 'string', 'Session UUID (create one with POST /chat/sessions).', required=True)],
    summary='Send a message in a session',
    description='Sends your message to the AI and returns the answer. The conversation history of the session is '
                'included automatically (as much as fits the model input limit), and both messages are saved, so the '
                'conversation also appears in the web app. ' + _CHAT_LIMITS_NOTE,
    body={
        'required': True,
        'fields': [
            {'name': 'content', 'type': 'string', 'required': True, 'description': 'Your message (max 100 000 characters).'},
            {'name': 'model', 'type': 'string', 'required': False,
             'description': 'Model id from GET /models. Defaults to the platform default model.'},
            {'name': 'max_tokens', 'type': 'integer', 'required': False,
             'description': 'Maximum answer length in tokens (default 1024, capped per model).'},
            {'name': 'temperature', 'type': 'number', 'required': False, 'description': 'Creativity, 0 to 1.5 (default 0.7).'},
            {'name': 'system', 'type': 'string', 'required': False,
             'description': 'Optional instructions for the AI (max 4 000 characters).'},
        ],
        'example': {'content': 'Explain Python decorators in two sentences.', 'model': 'gpt-4o-mini', 'max_tokens': 300},
    },
    response={**_SAMPLE_CHAT_REPLY, 'session_uuid': '9d2b6c1e-41aa-4f0e-8a3b-0c7f5e2d1a90'},
)
def send_chat_message(session_uuid):
    import api_chat
    from flask import current_app
    from handlers import get_conversation_history, save_chat_message

    s = _load_session(session_uuid)
    if not s:
        return api_error('Chat session not found', status_code=404, error_code='NOT_FOUND',
                         details={'session_uuid': session_uuid})
    body = _json_body()
    try:
        text = api_chat.clean_user_text(body.get('content'))
    except ValueError as e:
        raise ApiValidationError(str(e), details={'field': 'content'})
    model, system, max_tokens, temperature = _chat_options(body)

    app = current_app._get_current_object()
    uid = g.api_user.id
    rows = get_conversation_history(app, str(uid), str(s.session_uuid), limit=60)
    history = [{'role': r['role'], 'content': (r.get('content') or '').strip()}
               for r in rows if r.get('role') in ('user', 'assistant') and (r.get('content') or '').strip()]

    def persist(user_text, assistant_text):
        save_chat_message(app, str(uid), str(s.session_uuid), 'user', user_text)
        save_chat_message(app, str(uid), str(s.session_uuid), 'assistant', assistant_text)
        try:    # première question : elle sert de titre tant que la conversation n'en a pas
            from models import db, ChatSession
            row = ChatSession.query.filter_by(user_id=uid, session_uuid=str(s.session_uuid)).first()
            if row and (row.title or '') in ('New conversation', 'Nouvelle discussion', ''):
                row.title = user_text.strip().replace('\n', ' ')[:60]
                db.session.commit()
        except Exception:
            pass

    try:
        payload = api_chat.chat(uid, messages=[{'role': 'user', 'content': text}], system=system, model_id=model,
                                max_tokens=max_tokens, temperature=temperature, ref=str(s.session_uuid),
                                history=history, persist=persist, request_id=getattr(g, 'request_id', None))
    except api_chat.ChatLimitError as e:
        return _chat_error(e)
    payload['session_uuid'] = str(s.session_uuid)
    return api_success(payload)


@endpoint(
    'POST', '/chat/completions', tag='Chat', scope='write', errors=(402, 413, 502, 503, 504),
    summary='Chat completion (no session)',
    description='Stateless chat: you send the whole conversation in `messages` and get one answer. Nothing is saved. '
                'Use it for server-side integrations; use the session endpoint to keep a history. ' + _CHAT_LIMITS_NOTE,
    body={
        'required': True,
        'fields': [
            {'name': 'messages', 'type': 'object[]', 'required': True,
             'description': 'Array of {role, content}, role = "system" | "user" | "assistant" (max 40). The last one must be "user".'},
            {'name': 'model', 'type': 'string', 'required': False,
             'description': 'Model id from GET /models. Defaults to the platform default model.'},
            {'name': 'max_tokens', 'type': 'integer', 'required': False,
             'description': 'Maximum answer length in tokens (default 1024, capped per model).'},
            {'name': 'temperature', 'type': 'number', 'required': False, 'description': 'Creativity, 0 to 1.5 (default 0.7).'},
        ],
        'example': {'model': 'gpt-4o-mini', 'max_tokens': 300, 'messages': [
            {'role': 'system', 'content': 'You answer in one sentence.'},
            {'role': 'user', 'content': 'What is a Python decorator?'}]},
    },
    response=_SAMPLE_CHAT_REPLY,
)
def chat_completions():
    import api_chat

    body = _json_body()
    try:
        system, convo = api_chat.clean_messages(body.get('messages'))
    except ValueError as e:
        raise ApiValidationError(str(e), details={'field': 'messages'})
    model, body_system, max_tokens, temperature = _chat_options(body)
    try:
        payload = api_chat.chat(g.api_user.id, messages=convo, system=system or body_system, model_id=model,
                                max_tokens=max_tokens, temperature=temperature,
                                request_id=getattr(g, 'request_id', None))
    except api_chat.ChatLimitError as e:
        return _chat_error(e)
    return api_success(payload)


# ============================================================
# ░░ SITES ░░
# ============================================================
def _site_payload(s):
    d = s.to_dict()
    return {
        'id': d['id'],
        'name': d['name'],
        'status': d['status'],
        'public_url': d['public_url'],
        'reserved_address': d['reserved_address'],
        'provider': d['provider'],
        'current_version': d['current_version'],
        'health_ok': d['health_ok'],
        'last_health_at': d['last_health_at'],
        'error_message': d['error_message'],
        'created_at': d['created_at'],
        'updated_at': d['updated_at'],
    }


_SAMPLE_SITE = {
    'id': 7, 'name': 'portfolio', 'status': 'live', 'public_url': 'https://portfolio.onrender.com',
    'reserved_address': 'https://portfolio.example.com', 'provider': 'render', 'current_version': 3,
    'health_ok': True, 'last_health_at': '2026-06-04T11:55:00Z', 'error_message': None,
    'created_at': '2026-05-20T09:00:00Z', 'updated_at': '2026-06-03T14:20:00Z',
}


@endpoint(
    'GET', '/sites', tag='Sites', scope='read', testable=True, paginated=True,
    summary='List your hosted sites',
    params=[
        _P('status', 'query', 'string', 'Filter by status.', enum=['reserved', 'deploying', 'live', 'failed']),
        _LIMIT, _OFFSET,
    ],
    response={'sites': [_SAMPLE_SITE]},
)
def list_sites():
    from models_hosting import HostedSite

    limit, offset = _page_args()
    q = HostedSite.query.filter_by(user_id=g.api_user.id)
    st = (request.args.get('status') or '').strip().lower()
    if st:
        if st not in ('reserved', 'deploying', 'live', 'failed'):
            raise ApiValidationError('Query parameter "status" must be one of: reserved, deploying, live, failed',
                                     details={'field': 'status', 'received': st})
        q = q.filter_by(status=st)

    total = q.count()
    rows = q.order_by(HostedSite.created_at.desc()).offset(offset).limit(limit).all()
    return api_success({'sites': [_site_payload(s) for s in rows]}, meta=_page_meta(limit, offset, total))


@endpoint(
    'GET', '/sites/{site_id}', tag='Sites', scope='read', testable=True, errors=(404,),
    params=[_P('site_id', 'path', 'integer', 'Site ID.', required=True)],
    summary='Get a hosted site',
    description='Deployment state and health of one site.',
    response=_SAMPLE_SITE,
)
def get_site(site_id):
    from models_hosting import HostedSite

    s = HostedSite.query.filter_by(id=site_id, user_id=g.api_user.id).first()
    if not s:
        return api_error('Site not found', status_code=404, error_code='NOT_FOUND', details={'site_id': site_id})
    return api_success(_site_payload(s))


# ============================================================
# ░░ EXPLORE ░░
# ============================================================
def _repo_payload(r):
    return {
        'id': r.id,
        'repo_name': r.repo_name,
        'platform': r.platform,
        'html_url': r.html_url,
        'clone_url': r.clone_url,
        'description': r.description,
        'tech_stack': r.tech_stack,
        'files_count': r.files_count or 0,
        'is_official': bool(r.is_official),
        'author': (r.user.username or r.user.name) if getattr(r, 'user', None) else 'Explore Hub',
        'created_at': _iso(r.created_at),
    }


@endpoint(
    'GET', '/explore/repositories', tag='Explore', scope='read', testable=True, paginated=True,
    summary='Search the Explore Hub',
    description='Public repositories shared by the community and by Mindus Forge.',
    params=[
        _P('q', 'query', 'string', 'Search in repository name and description.'),
        _P('platform', 'query', 'string', 'Exact platform, e.g. `github`, `gitlab`.'),
        _P('tech_stack', 'query', 'string', 'Technology contained in the stack label, e.g. `Flask`.'),
        _P('official', 'query', 'boolean', 'Only repositories published by Mindus Forge.', default=False),
        _LIMIT, _OFFSET,
    ],
    response={'repositories': [{
        'id': 21, 'repo_name': 'flask-starter', 'platform': 'github',
        'html_url': 'https://github.com/mindus/flask-starter', 'clone_url': 'https://github.com/mindus/flask-starter.git',
        'description': 'Opinionated Flask starter', 'tech_stack': 'Python, Flask', 'files_count': 38,
        'is_official': True, 'author': 'Explore Hub', 'created_at': '2026-04-02T09:00:00Z',
    }]},
)
def explore_repositories():
    from models import SharedRepository

    limit, offset = _page_args()
    q = SharedRepository.query

    term = (request.args.get('q') or '').strip()[:100]
    if term:
        like = f'%{term}%'
        q = q.filter((SharedRepository.repo_name.ilike(like)) | (SharedRepository.description.ilike(like)))
    platform = (request.args.get('platform') or '').strip().lower()
    if platform:
        q = q.filter(SharedRepository.platform == platform)
    tech = (request.args.get('tech_stack') or '').strip()[:60]
    if tech:
        q = q.filter(SharedRepository.tech_stack.ilike(f'%{tech}%'))
    if _bool_arg('official', False):
        q = q.filter(SharedRepository.is_official.is_(True))

    total = q.count()
    rows = q.order_by(SharedRepository.created_at.desc()).offset(offset).limit(limit).all()
    return api_success({'repositories': [_repo_payload(r) for r in rows]}, meta=_page_meta(limit, offset, total))


# ============================================================
# ░░ OPENAPI ░░
# ============================================================
_JSON = 'application/json'
_STATUS_TEXT = {
    200: 'OK', 201: 'Created', 400: 'Invalid request', 401: 'Missing or invalid API key',
    402: 'Insufficient credits', 403: 'Forbidden (inactive key or missing scope)', 404: 'Resource not found',
    413: 'Input too large for this model', 429: 'Rate limit or daily model limit exceeded',
    500: 'Server error', 502: 'AI provider error (you were not charged)', 503: 'Service degraded or at capacity',
}
_TYPE_MAP = {'string': 'string', 'integer': 'integer', 'boolean': 'boolean', 'number': 'number', 'object': 'object'}


def _schema_for(type_name):
    if type_name.endswith('[]'):
        return {'type': 'array', 'items': _schema_for(type_name[:-2])}
    return {'type': _TYPE_MAP.get(type_name, 'string')}


def _example_meta(ep):
    meta = {'key_id': 5, 'scopes': ['read'], 'user_id': 12, 'request_id': 'req_9f3c1a2b7d4e8a01'}
    if ep['paginated']:
        meta['pagination'] = {'limit': 20, 'offset': 0, 'total': 42, 'has_more': True}
    return meta


def build_openapi(server_url):
    """Construit la spécification OpenAPI 3.0 à partir de API_REGISTRY."""
    paths = {}
    for ep in API_REGISTRY:
        parameters = []
        for p in ep['params']:
            schema = _schema_for(p.get('type', 'string'))
            if 'default' in p:
                schema['default'] = p['default']
            if 'enum' in p:
                schema['enum'] = p['enum']
            parameters.append({
                'name': p['name'], 'in': p['in'], 'required': p['in'] == 'path' or bool(p.get('required')),
                'description': p.get('description', ''), 'schema': schema,
            })

        responses = {
            str(ep['status']): {
                'description': _STATUS_TEXT.get(ep['status'], 'Success'),
                'content': {_JSON: {
                    'schema': {'$ref': '#/components/schemas/Envelope'},
                    'example': {'success': True, 'data': ep['response'], 'meta': _example_meta(ep)},
                }},
            }
        }
        codes = set(ep['errors'])
        if ep['auth']:
            codes |= {401, 429}
            if ep['scope']:
                codes.add(403)
        for code in sorted(codes):
            responses[str(code)] = {
                'description': _STATUS_TEXT.get(code, 'Error'),
                'content': {_JSON: {'schema': {'$ref': '#/components/schemas/Error'}}},
            }

        op = {
            'operationId': ep['id'],
            'tags': [ep['tag']],
            'summary': ep['summary'],
            'description': ep['description'],
            'security': [{'bearerAuth': []}] if ep['auth'] else [],
            'responses': responses,
            'x-required-scope': ep['scope'],
            'x-testable': ep['testable'],
        }
        if parameters:
            op['parameters'] = parameters
        if ep['body']:
            props = {f['name']: {**_schema_for(f['type']), 'description': f.get('description', '')} for f in ep['body']['fields']}
            required = [f['name'] for f in ep['body']['fields'] if f.get('required')]
            schema = {'type': 'object', 'properties': props}
            if required:
                schema['required'] = required
            op['requestBody'] = {
                'required': bool(ep['body'].get('required')),
                'content': {_JSON: {'schema': schema, 'example': ep['body'].get('example')}},
            }
        paths.setdefault(ep['path'], {})[ep['method'].lower()] = op

    return {
        'openapi': '3.0.3',
        'info': {
            'title': 'Mindus Forge API',
            'version': '1.0.0',
            'description': (
                'Programmatic access to your Mindus Forge account. Authenticate every request with '
                '`Authorization: Bearer mf_…`. Scopes are hierarchical (admin ⊇ write ⊇ read). '
                f'Quotas: {RATE_LIMIT_FREE}/min (free), {RATE_LIMIT_PAID}/min (paid), {RATE_LIMIT_VIP}/min (VIP) per key.'
            ),
        },
        'servers': [{'url': server_url}],
        'tags': [{'name': n, 'description': d} for n, d in API_TAGS],
        'paths': paths,
        'components': {
            'securitySchemes': {'bearerAuth': {'type': 'http', 'scheme': 'bearer', 'bearerFormat': 'mf_…'}},
            'schemas': {
                'Envelope': {
                    'type': 'object',
                    'properties': {
                        'success': {'type': 'boolean', 'example': True},
                        'data': {'type': 'object'},
                        'meta': {'type': 'object'},
                    },
                },
                'Error': {
                    'type': 'object',
                    'properties': {
                        'success': {'type': 'boolean', 'example': False},
                        'error': {'type': 'string'},
                        'code': {'type': 'string', 'example': 'INSUFFICIENT_SCOPE'},
                        'details': {'type': 'object'},
                        'request_id': {'type': 'string'},
                    },
                },
            },
        },
    }


def _public_base_url():
    env = (os.environ.get('PUBLIC_BASE_URL') or '').strip().rstrip('/')
    if env:
        return env
    host = (request.host or '').split(':')[0].lower()
    if host in ('localhost', '127.0.0.1', '0.0.0.0') or host.endswith('.local'):
        proto = request.headers.get('X-Forwarded-Proto', request.scheme)
        return f'{proto}://{request.host}'
    # URL de production officielle de Mindus Forge
    return 'https://forge.indpns.com'


@endpoint(
    'GET', '/openapi.json', tag='Meta', auth=False,
    summary='OpenAPI specification',
    description='Machine-readable OpenAPI 3.0 description of this API. Import it into Postman, Insomnia, '
                'Swagger UI or generate a typed client with openapi-generator.',
    response={'openapi': '3.0.3', 'info': {'title': 'Mindus Forge API', 'version': '1.0.0'}, '…': '…'},
)
def openapi_spec():
    spec = build_openapi(_public_base_url() + API_PREFIX)
    resp = jsonify(spec)
    resp.headers['Cache-Control'] = 'public, max-age=300'
    return resp


def registry_with_full_paths():
    """Version prête pour le testeur : chemins complets (/api/v1/...)."""
    return [{**ep, 'full_path': API_PREFIX + ep['path']} for ep in API_REGISTRY]


# ============================================================
# HANDLERS D'ERREUR DU BLUEPRINT
# ============================================================
@api_public_bp.errorhandler(ApiValidationError)
def _bp_validation_error(e):
    return api_error(e.message, status_code=400, error_code=e.code, details=e.details)


@api_public_bp.errorhandler(404)
def _bp_404(e):
    return api_error('Endpoint not found', status_code=404, error_code='NOT_FOUND', details={'path': request.path})


@api_public_bp.errorhandler(405)
def _bp_405(e):
    return api_error('Method not allowed', status_code=405, error_code='METHOD_NOT_ALLOWED',
                     details={'method': request.method, 'path': request.path})


@api_public_bp.errorhandler(500)
def _bp_500(e):
    logger.error(f"[API_V1] Erreur 500 sur {request.path}: {e}")
    return api_error('Internal server error', status_code=500, error_code='INTERNAL_ERROR')

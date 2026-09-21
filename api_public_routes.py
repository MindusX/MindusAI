"""
api_public_routes.py — Endpoints publics v1 authentifiables par clé API.

Ce blueprint expose les endpoints que les utilisateurs peuvent tester
depuis la page /api-keys via le proxy de test.

Préfixe : /api/v1
Auth    : Header "Authorization: Bearer mf_xxxxx"

Format de réponse standardisé :
    {
        "success": true,
        "data": {...},
        "meta": {
            "key_id": 5,
            "scopes": ["read"],
            "user_id": 12
        }
    }

Endpoints exposés :
    GET /api/v1/ping      → Vérifie que la clé est valide (pas de scope requis)
    GET /api/v1/me        → Retourne les infos de l'utilisateur (scope: read)
    GET /api/v1/credits   → Retourne les crédits Forge (scope: read)
    GET /api/v1/keys      → Liste les clés API de l'utilisateur (scope: read)

⚠️ IMPORTANT :
    - Ce fichier ne modifie AUCUN autre fichier.
    - Il doit être enregistré dans app.py :
        from api_public_routes import api_public_bp
        app.register_blueprint(api_public_bp)
    - Il utilise les modèles existants (User, ApiKey, Subscription).
    - Il utilise la fonction existante validate_api_key() de api_keys_handlers.py
"""

import logging
from datetime import datetime
from functools import wraps

from flask import Blueprint, request, jsonify, g

from api_keys_handlers import validate_api_key

# ============================================================
# LOGGER
# ============================================================
logger = logging.getLogger(__name__)


# ============================================================
# BLUEPRINT
# ============================================================
api_public_bp = Blueprint('api_public', __name__, url_prefix='/api/v1')


# ============================================================
# HELPERS : RÉPONSES STANDARDISÉES
# ============================================================

def api_success(data, meta=None, status_code=200):
    """
    Réponse standardisée en cas de succès.
    
    Format :
        {
            "success": true,
            "data": {...},
            "meta": {
                "key_id": 5,
                "scopes": ["read"],
                "user_id": 12
            }
        }
    """
    if meta is None:
        meta = {}
    
    # Enrichir le meta avec les infos de la clé courante (si présentes dans g)
    if hasattr(g, 'api_key') and g.api_key:
        meta.setdefault('key_id', g.api_key.id)
        meta.setdefault('scopes', _parse_scopes(g.api_key.scopes))
    if hasattr(g, 'api_user') and g.api_user:
        meta.setdefault('user_id', g.api_user.id)
    
    return jsonify({
        'success': True,
        'data': data,
        'meta': meta,
    }), status_code


def api_error(message, status_code=400, error_code=None, details=None, meta=None):
    """
    Réponse standardisée en cas d'erreur.
    
    Format :
        {
            "success": false,
            "error": "Invalid API key",
            "code": "INVALID_API_KEY",
            "details": {...},
            "meta": {...}
        }
    """
    if meta is None:
        meta = {}
    
    payload = {
        'success': False,
        'error': message,
    }
    if error_code:
        payload['code'] = error_code
    if details:
        payload['details'] = details
    if meta:
        payload['meta'] = meta
    
    return jsonify(payload), status_code


# ============================================================
# HELPERS : PARSING
# ============================================================

def _parse_scopes(scopes_field):
    """
    Convertit le champ 'scopes' stocké en DB (string CSV) en liste.
    Ex: "read,write" → ["read", "write"]
        "read"       → ["read"]
        None         → []
    """
    if not scopes_field:
        return []
    if isinstance(scopes_field, list):
        return [str(s).strip() for s in scopes_field if str(s).strip()]
    # String CSV
    return [s.strip() for s in str(scopes_field).split(',') if s.strip()]


def _extract_bearer_token():
    """
    Extrait la clé API depuis le header Authorization: Bearer mf_xxx
    
    Returns:
        str | None : la clé brute ou None si absente
    """
    auth_header = request.headers.get('Authorization', '')
    if not auth_header:
        return None
    
    parts = auth_header.split()
    if len(parts) != 2:
        return None
    
    scheme, token = parts[0], parts[1]
    if scheme.lower() != 'bearer':
        return None
    
    return token.strip() or None


# ============================================================
# DÉCORATEUR : @api_key_required
# ============================================================

def api_key_required(scopes=None):
    """
    Décorateur pour protéger une route par clé API.
    
    Usage :
        @api_key_required()                 # Toute clé valide
        @api_key_required(scopes=['read'])  # Nécessite le scope 'read'
        @api_key_required(scopes=['read', 'write'])  # Nécessite 'read' ET 'write'
    
    Effets de bord :
        - Injecte g.api_user (instance User)
        - Injecte g.api_key  (instance ApiKey)
        - Met à jour last_used via validate_api_key()
    
    Réponses d'erreur :
        401 INVALID_API_KEY        → clé absente ou invalide
        403 INSUFFICIENT_SCOPE     → scopes manquants
    """
    if scopes is None:
        scopes = []
    
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            # 1. Extraire la clé du header
            raw_key = _extract_bearer_token()
            
            if not raw_key:
                logger.warning(
                    f"[API_KEY_AUTH] Requête sans Bearer token sur {request.path} "
                    f"depuis {request.remote_addr}"
                )
                return api_error(
                    'Missing API key. Provide it via header: Authorization: Bearer mf_xxxxx',
                    status_code=401,
                    error_code='MISSING_API_KEY',
                )
            
            # 2. Valider la clé (utilise la fonction existante)
            #    Cette fonction met aussi à jour last_used automatiquement.
            user_dict = validate_api_key(None, raw_key)
            
            if not user_dict:
                logger.warning(
                    f"[API_KEY_AUTH] Clé invalide ou expirée sur {request.path} "
                    f"depuis {request.remote_addr}"
                )
                return api_error(
                    'Invalid or revoked API key',
                    status_code=401,
                    error_code='INVALID_API_KEY',
                )
            
            # 3. Charger les objets SQLAlchemy (pour pouvoir lire scopes, id, etc.)
            from models import User, ApiKey
            import hashlib
            
            user_id = user_dict.get('id')
            api_user = User.query.get(user_id)
            if not api_user:
                return api_error(
                    'User not found for this API key',
                    status_code=401,
                    error_code='USER_NOT_FOUND',
                )
            
            # Retrouver la clé via son hash
            hashed_key = hashlib.sha256(raw_key.encode()).hexdigest()
            api_key = ApiKey.query.filter_by(hashed_key=hashed_key).first()
            if not api_key:
                return api_error(
                    'API key record not found',
                    status_code=401,
                    error_code='KEY_RECORD_NOT_FOUND',
                )
            
            # 4. Vérifier que la clé est bien active
            if api_key.status != 'active':
                logger.warning(
                    f"[API_KEY_AUTH] Clé {api_key.id} non active (status={api_key.status})"
                )
                return api_error(
                    f'API key is not active (status: {api_key.status})',
                    status_code=403,
                    error_code='KEY_INACTIVE',
                )
            
            # 5. Vérifier les scopes requis
            user_scopes = _parse_scopes(api_key.scopes)
            missing_scopes = [s for s in scopes if s not in user_scopes]
            
            if missing_scopes:
                logger.warning(
                    f"[API_KEY_AUTH] Clé {api_key.id} manque les scopes {missing_scopes}. "
                    f"Présents: {user_scopes}"
                )
                return api_error(
                    f'Insufficient scopes. Missing: {", ".join(missing_scopes)}',
                    status_code=403,
                    error_code='INSUFFICIENT_SCOPE',
                    details={
                        'required': scopes,
                        'present': user_scopes,
                        'missing': missing_scopes,
                    }
                )
            
            # 6. Injecter dans g pour les handlers
            g.api_user = api_user
            g.api_key = api_key
            
            logger.info(
                f"[API_KEY_AUTH] OK — key_id={api_key.id} user_id={api_user.id} "
                f"scopes={user_scopes} endpoint={request.path}"
            )
            
            return f(*args, **kwargs)
        
        return decorated_function
    return decorator


# ============================================================
# ENDPOINT 1 : GET /api/v1/ping
# ============================================================

@api_public_bp.route('/ping', methods=['GET'])
@api_key_required()  # Aucun scope requis → juste vérifier que la clé est valide
def ping():
    """
    Endpoint de test minimaliste.
    
    Permet à l'utilisateur de vérifier que sa clé fonctionne,
    sans avoir besoin d'un scope particulier.
    
    Réponse :
        {
            "success": true,
            "data": {
                "message": "pong",
                "timestamp": "2026-06-04T12:34:56.789Z",
                "server": "mindus-forge",
                "api_version": "v1"
            },
            "meta": {
                "key_id": 5,
                "scopes": ["read"],
                "user_id": 12
            }
        }
    """
    return api_success({
        'message': 'pong',
        'timestamp': datetime.utcnow().isoformat() + 'Z',
        'server': 'mindus-forge',
        'api_version': 'v1',
    })


# ============================================================
# ENDPOINT 2 : GET /api/v1/me
# ============================================================

@api_public_bp.route('/me', methods=['GET'])
@api_key_required(scopes=['read'])
def me():
    """
    Retourne les informations de l'utilisateur lié à la clé API.
    
    Nécessite le scope 'read'.
    
    Réponse :
        {
            "success": true,
            "data": {
                "id": 12,
                "name": "John Doe",
                "username": "johndoe",
                "email": "john@example.com",
                "platform": "github",
                "avatar_url": "https://...",
                "plan_type": "pro_tier",
                "is_vip": false,
                "member_since": "2025-01-15T10:00:00Z"
            },
            "meta": {
                "key_id": 5,
                "scopes": ["read"],
                "user_id": 12
            }
        }
    """
    user = g.api_user
    
    # Charger le plan (subscription) si dispo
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
    
    # Email public : on ne montre custom_email que s'il est configuré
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
        'member_since': user.created_at.isoformat() + 'Z' if user.created_at else None,
    })


# ============================================================
# ENDPOINT 3 : GET /api/v1/credits
# ============================================================

@api_public_bp.route('/credits', methods=['GET'])
@api_key_required(scopes=['read'])
def credits():
    """
    Retourne les crédits Forge de l'utilisateur.
    
    Nécessite le scope 'read'.
    
    Réponse :
        {
            "success": true,
            "data": {
                "forge_credits": 42,
                "plan_type": "pro_tier",
                "plan_status": "active",
                "is_vip": false,
                "ai_site_remaining": 15,
                "cv_analysis_remaining": 8
            },
            "meta": {...}
        }
    """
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
            
            # Utiliser les méthodes existantes du modèle
            try:
                ai_site_remaining = sub.get_ai_site_remaining()
            except Exception:
                ai_site_remaining = 0
            try:
                cv_analysis_remaining = sub.get_cv_analysis_remaining()
            except Exception:
                cv_analysis_remaining = 0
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


# ============================================================
# ENDPOINT 4 : GET /api/v1/keys
# ============================================================

@api_public_bp.route('/keys', methods=['GET'])
@api_key_required(scopes=['read'])
def list_keys():
    """
    Liste TOUTES les clés API actives de l'utilisateur.
    
    ⚠️ La clé brute n'est JAMAIS retournée (seulement les métadonnées).
    
    Nécessite le scope 'read'.
    
    Réponse :
        {
            "success": true,
            "data": {
                "keys": [
                    {
                        "id": 5,
                        "name": "Production Server",
                        "scopes": ["read", "write"],
                        "status": "active",
                        "created_at": "2026-01-01T00:00:00Z",
                        "last_used": "2026-06-04T12:00:00Z"
                    }
                ],
                "total": 1
            },
            "meta": {...}
        }
    """
    user = g.api_user
    
    try:
        from models import ApiKey
        keys = ApiKey.query.filter_by(user_id=user.id).order_by(ApiKey.created_at.desc()).all()
        
        keys_payload = []
        for k in keys:
            keys_payload.append({
                'id': k.id,
                'name': k.name,
                'scopes': _parse_scopes(k.scopes),
                'status': k.status,
                'created_at': k.created_at.isoformat() + 'Z' if k.created_at else None,
                'last_used': k.last_used.isoformat() + 'Z' if k.last_used else None,
            })
        
        return api_success({
            'keys': keys_payload,
            'total': len(keys_payload),
        })
        
    except Exception as e:
        logger.error(f"[API_V1_KEYS] Erreur listing keys pour user {user.id}: {e}")
        return api_error(
            'Failed to list API keys',
            status_code=500,
            error_code='INTERNAL_ERROR',
        )


# ============================================================
# HANDLERS D'ERREUR DU BLUEPRINT
# ============================================================

@api_public_bp.errorhandler(404)
def _bp_404(e):
    return api_error(
        'Endpoint not found',
        status_code=404,
        error_code='NOT_FOUND',
        details={'path': request.path},
    )


@api_public_bp.errorhandler(405)
def _bp_405(e):
    return api_error(
        'Method not allowed',
        status_code=405,
        error_code='METHOD_NOT_ALLOWED',
        details={'method': request.method, 'path': request.path},
    )


@api_public_bp.errorhandler(500)
def _bp_500(e):
    logger.error(f"[API_V1] Erreur 500 sur {request.path}: {e}")
    return api_error(
        'Internal server error',
        status_code=500,
        error_code='INTERNAL_ERROR',
    )

"""
model_routes.py
===============
Blueprint Flask pour exposer le catalogue de modèles au frontend.

Routes exposées :
    GET /api/models                → tous les modèles groupés par tier
    GET /api/models/<model_id>     → détails d'un modèle (public)
    GET /api/models/available      → uniquement les modèles disponibles

Ces routes sont PUBLIQUES (pas de login requis) car :
  - Le catalogue ne contient aucune donnée sensible
  - La page /pricing peut afficher les modèles sans login
  - Le frontend peut pré-remplir le menu avant même la connexion

⚠️ À enregistrer dans app.py → register_blueprints() :
    from model_routes import models_bp
    app.register_blueprint(models_bp)
"""

import logging

from flask import Blueprint, jsonify, request

from model_catalog import (
    get_public_models_grouped,
    to_public_dict,
    get_model_by_id,
    get_available_models,
    get_model_by_id,
    log_catalog_status,
)

logger = logging.getLogger(__name__)

# ============================================================
# BLUEPRINT
# ============================================================
models_bp = Blueprint('models', __name__, url_prefix='/api/models')


# ============================================================
# HELPERS
# ============================================================

def _json_ok(data: dict) -> tuple:
    payload = {'success': True}
    payload.update(data or {})
    return jsonify(payload), 200


def _json_error(message: str, status: int = 400, code: str = None) -> tuple:
    payload = {'success': False, 'error': message}
    if code:
        payload['code'] = code
    return jsonify(payload), status


# ============================================================
# ROUTES
# ============================================================

@models_bp.route('', methods=['GET'])
@models_bp.route('/', methods=['GET'])
def list_models():
    """
    Retourne le catalogue complet des modèles, groupés par tier.

    Réponse :
    {
        "success": true,
        "models": {
            "fast":      [ {id, display_name, tier, is_free, ...}, ... ],
            "versatile": [ ... ],
            "powerful":  [ ... ],
            "free":      [ ... ],
            "default_id": "gpt-4o",
            "available_count": 12,
            "total_count": 16
        }
    }

    Query params optionnels :
        ?tier=fast       → retourne uniquement les modèles de ce tier
        ?available=1     → retourne uniquement les modèles disponibles
    """
    try:
        tier_filter = request.args.get('tier')
        available_only = request.args.get('available', '').lower() in ('1', 'true', 'yes')

        grouped = get_public_models_grouped()

        # Filtre par tier
        if tier_filter:
            if tier_filter not in ('fast', 'versatile', 'powerful', 'free'):
                return _json_error(
                    f"Tier invalide : '{tier_filter}'. "
                    f"Valeurs acceptées : fast, versatile, powerful, free",
                    400,
                    'INVALID_TIER',
                )
            return _json_ok({
                'tier': tier_filter,
                'models': grouped.get(tier_filter, []),
            })

        # Filtre "disponible uniquement"
        if available_only:
            flat = []
            for tier_list in (grouped['fast'], grouped['versatile'],
                              grouped['powerful'], grouped['free']):
                flat.extend([m for m in tier_list if m.get('is_available')])
            return _json_ok({
                'models': flat,
                'count': len(flat),
            })

        return _json_ok({'models': grouped})

    except Exception as e:
        logger.error(f"❌ Erreur list_models : {e}")
        import traceback
        traceback.print_exc()
        return _json_error(str(e), 500, 'INTERNAL_ERROR')


@models_bp.route('/available', methods=['GET'])
def list_available_models():
    """
    Retourne uniquement les modèles dont le provider a une clé API configurée.
    Utile pour savoir en un appel ce qui est réellement utilisable.
    """
    try:
        available = get_available_models()
        return _json_ok({
            'models': [to_public_dict(m) for m in available],
            'count': len(available),
        })
    except Exception as e:
        logger.error(f"❌ Erreur list_available_models : {e}")
        return _json_error(str(e), 500, 'INTERNAL_ERROR')


@models_bp.route('/<model_id>', methods=['GET'])
def get_model_details(model_id):
    """
    Retourne les détails publics d'un modèle spécifique.

    Réponse :
    {
        "success": true,
        "model": {id, display_name, tier, is_free, ...}
    }
    """
    try:
        model = get_model_by_id(model_id)
        if not model:
            return _json_error(
                f"Modèle '{model_id}' inconnu",
                404,
                'MODEL_NOT_FOUND',
            )

        return _json_ok({'model': to_public_dict(model)})

    except Exception as e:
        logger.error(f"❌ Erreur get_model_details({model_id}) : {e}")
        return _json_error(str(e), 500, 'INTERNAL_ERROR')


# ============================================================
# INIT (log au chargement du blueprint)
# ============================================================
try:
    log_catalog_status()
except Exception as e:
    logger.warning(f"⚠️ Impossible de logger l'état du catalogue : {e}")


__all__ = ['models_bp']

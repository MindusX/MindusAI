"""
Routes Admin pour la gestion des providers API et des clés.
Accessible uniquement aux administrateurs authentifiés.
AJOUT: Route /keys/direct pour ajout sans test.
AJOUT: Route /keys/<int:key_id>/test pour tester une clé existante.
"""

from flask import Blueprint, request, jsonify, session
import logging

from handlers import admin_required
from api_providers_handlers import (
    get_all_providers,
    get_provider_by_id,
    create_provider,
    update_provider,
    delete_provider,
    add_api_key,
    add_api_key_direct,
    update_api_key,
    delete_api_key,
    test_api_key,
    get_fallback_chain,
    update_fallback_chain,
    get_providers_with_keys,
    health_check_all_providers,
    get_api_usage_stats,
    call_with_fallback
)
from models import ApiProviderKey, ApiProvider

logger = logging.getLogger(__name__)

admin_api_bp = Blueprint('admin_api', __name__, url_prefix='/admin/api')


# ============================================================
# ROUTES PROVIDERS
# ============================================================

@admin_api_bp.route('/providers', methods=['GET'])
@admin_required
def api_get_providers():
    """Récupère tous les providers API."""
    try:
        include_inactive = request.args.get('include_inactive', 'false').lower() == 'true'
        providers = get_all_providers(include_inactive)
        return jsonify({'success': True, 'providers': providers})
    except Exception as e:
        logger.error(f"Erreur api_get_providers: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/providers', methods=['POST'])
@admin_required
def api_create_provider():
    """Crée un nouveau provider API."""
    try:
        data = request.get_json()
        
        required = ['name', 'display_name', 'base_url', 'default_model']
        for field in required:
            if field not in data:
                return jsonify({'success': False, 'error': f'Missing field: {field}'}), 400
        
        result = create_provider(
            name=data['name'],
            display_name=data['display_name'],
            base_url=data['base_url'],
            default_model=data['default_model'],
            priority=data.get('priority', 10),
            description=data.get('description')
        )
        
        return jsonify(result), 200 if result.get('success') else 400
        
    except Exception as e:
        logger.error(f"Erreur api_create_provider: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/providers/<int:provider_id>', methods=['PUT'])
@admin_required
def api_update_provider(provider_id):
    """Met à jour un provider existant."""
    try:
        data = request.get_json()
        result = update_provider(provider_id, data)
        return jsonify(result), 200 if result.get('success') else 400
        
    except Exception as e:
        logger.error(f"Erreur api_update_provider: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/providers/<int:provider_id>', methods=['DELETE'])
@admin_required
def api_delete_provider(provider_id):
    """Supprime (désactive) un provider."""
    try:
        result = delete_provider(provider_id)
        return jsonify(result), 200 if result.get('success') else 400
        
    except Exception as e:
        logger.error(f"Erreur api_delete_provider: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES CLÉS API
# ============================================================

@admin_api_bp.route('/providers/<int:provider_id>/keys', methods=['GET'])
@admin_required
def api_get_provider_keys(provider_id):
    """Récupère toutes les clés d'un provider."""
    try:
        from models import ApiProviderKey
        keys = ApiProviderKey.query.filter_by(provider_id=provider_id).order_by(ApiProviderKey.created_at.desc()).all()
        return jsonify({'success': True, 'keys': [k.to_dict() for k in keys]})
    except Exception as e:
        logger.error(f"Erreur api_get_provider_keys: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/providers/<int:provider_id>/keys', methods=['POST'])
@admin_required
def api_add_provider_key(provider_id):
    """Ajoute une clé API pour un provider (avec test)."""
    try:
        data = request.get_json()
        
        if 'key_value' not in data:
            return jsonify({'success': False, 'error': 'key_value required'}), 400
        
        admin_id = session.get('user_id')
        
        result = add_api_key(
            provider_id=provider_id,
            key_value=data['key_value'],
            admin_id=admin_id,
            expires_days=data.get('expires_days')
        )
        
        return jsonify(result), 200 if result.get('success') else 400
        
    except Exception as e:
        logger.error(f"Erreur api_add_provider_key: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/keys/direct', methods=['POST'])
@admin_required
def api_add_key_direct():
    """
    Ajoute une clé API SANS test (force add).
    Utilisé quand le test échoue à cause de problèmes d'encodage.
    Body: {provider_id, key_value, expires_days}
    """
    try:
        data = request.get_json()
        
        if 'provider_id' not in data or 'key_value' not in data:
            return jsonify({'success': False, 'error': 'provider_id and key_value required'}), 400
        
        admin_id = session.get('user_id')
        expires_days = data.get('expires_days')
        
        # Valider expires_days si fourni
        if expires_days:
            try:
                expires_days = int(expires_days)
                if expires_days < 1 or expires_days > 3650:  # Max 10 ans
                    expires_days = 365
            except (ValueError, TypeError):
                expires_days = None
        
        result = add_api_key_direct(
            provider_id=data['provider_id'],
            key_value=data['key_value'],
            admin_id=admin_id,
            expires_days=expires_days
        )
        
        return jsonify(result), 200 if result.get('success') else 400
        
    except Exception as e:
        logger.error(f"Erreur api_add_key_direct: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/keys/<int:key_id>', methods=['PUT'])
@admin_required
def api_update_key(key_id):
    """Met à jour une clé API existante."""
    try:
        data = request.get_json()
        
        if 'key_value' not in data:
            return jsonify({'success': False, 'error': 'key_value required'}), 400
        
        result = update_api_key(key_id, data['key_value'])
        return jsonify(result), 200 if result.get('success') else 400
        
    except Exception as e:
        logger.error(f"Erreur api_update_key: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/keys/<int:key_id>', methods=['DELETE'])
@admin_required
def api_delete_key(key_id):
    """Supprime (désactive) une clé API."""
    try:
        result = delete_api_key(key_id)
        return jsonify(result), 200 if result.get('success') else 400
        
    except Exception as e:
        logger.error(f"Erreur api_delete_key: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/keys/test', methods=['POST'])
@admin_required
def api_test_key():
    """Teste une clé API sans la sauvegarder."""
    try:
        data = request.get_json()
        
        if 'provider_id' not in data or 'key_value' not in data:
            return jsonify({'success': False, 'error': 'provider_id and key_value required'}), 400
        
        result = test_api_key(data['provider_id'], data['key_value'])
        return jsonify(result), 200
        
    except Exception as e:
        logger.error(f"Erreur api_test_key: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# NOUVELLE ROUTE: TESTER UNE CLÉ EXISTANTE
# ============================================================

@admin_api_bp.route('/keys/<int:key_id>/test', methods=['GET'])
@admin_required
def api_test_existing_key(key_id):
    """
    Teste une clé API existante en base de données.
    Récupère la clé déchiffrée et la test.
    """
    try:
        # Récupérer la clé
        key = ApiProviderKey.query.get(key_id)
        
        if not key:
            return jsonify({'success': False, 'error': 'Key not found'}), 404
        
        # Récupérer le provider associé
        provider = ApiProvider.query.get(key.provider_id)
        
        if not provider:
            return jsonify({'success': False, 'error': 'Provider not found'}), 404
        
        # Déchiffrer la clé
        try:
            from api_providers_handlers import decrypt_api_key
            key_value = decrypt_api_key(key.key_encrypted, key.key_iv)
        except Exception as e:
            logger.error(f"Erreur déchiffrement clé {key_id}: {e}")
            return jsonify({'success': False, 'error': f'Erreur déchiffrement: {str(e)}'}), 500
        
        # Tester la clé
        result = test_api_key(provider.id, key_value)
        
        if result.get('success'):
            # Mettre à jour last_used
            key.last_used = datetime.utcnow()
            key.usage_count = (key.usage_count or 0) + 1
            db.session.commit()
            logger.info(f"✅ Clé {key_id} testée avec succès")
        else:
            logger.warning(f"❌ Clé {key_id} invalide: {result.get('error')}")
        
        return jsonify(result), 200
        
    except Exception as e:
        logger.error(f"Erreur api_test_existing_key: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES FALLBACK CHAIN
# ============================================================

@admin_api_bp.route('/fallback', methods=['GET'])
@admin_required
def api_get_fallback():
    """Récupère la chaîne de fallback actuelle."""
    try:
        chain = get_fallback_chain()
        return jsonify({'success': True, 'fallback_chain': chain})
    except Exception as e:
        logger.error(f"Erreur api_get_fallback: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/fallback', methods=['POST'])
@admin_required
def api_update_fallback():
    """Met à jour la chaîne de fallback."""
    try:
        data = request.get_json()
        
        if 'provider_ids' not in data:
            return jsonify({'success': False, 'error': 'provider_ids required'}), 400
        
        result = update_fallback_chain(data['provider_ids'])
        return jsonify(result), 200 if result.get('success') else 400
        
    except Exception as e:
        logger.error(f"Erreur api_update_fallback: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES STATISTIQUES ET HEALTH CHECK
# ============================================================

@admin_api_bp.route('/providers/with-keys', methods=['GET'])
@admin_required
def api_get_providers_with_keys():
    """Récupère tous les providers avec leurs clés (vue détaillée)."""
    try:
        providers = get_providers_with_keys()
        return jsonify({'success': True, 'providers': providers})
    except Exception as e:
        logger.error(f"Erreur api_get_providers_with_keys: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/health', methods=['GET'])
@admin_required
def api_health_check():
    """Vérifie la santé de tous les providers."""
    try:
        result = health_check_all_providers()
        return jsonify(result), 200 if result.get('success') else 500
    except Exception as e:
        logger.error(f"Erreur api_health_check: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/stats/usage', methods=['GET'])
@admin_required
def api_get_usage_stats():
    """Récupère les statistiques d'utilisation des API."""
    try:
        days = request.args.get('days', 7, type=int)
        result = get_api_usage_stats(days)
        return jsonify(result), 200 if result.get('success') else 500
    except Exception as e:
        logger.error(f"Erreur api_get_usage_stats: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/test-call', methods=['POST'])
@admin_required
def api_test_call():
    """Teste un appel API avec la fallback chain."""
    try:
        data = request.get_json()
        message = data.get('message', 'Hello, world!')
        
        messages = [{"role": "user", "content": message}]
        
        result = call_with_fallback(messages, feature='admin_test')
        return jsonify(result), 200 if result.get('success') else 500
        
    except Exception as e:
        logger.error(f"Erreur api_test_call: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

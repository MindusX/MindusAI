"""
Routes Admin pour la gestion des providers API, des clés,
et des LICENCES (AppSumo / Trial).
Accessible uniquement aux administrateurs authentifiés.

AJOUT: Route /keys/direct pour ajout sans test.
AJOUT: Route /keys/<int:key_id>/test pour tester une clé existante.
🆕 AJOUT: Routes pour la gestion des licences (/licenses/*)
"""

from flask import Blueprint, request, jsonify, session, Response
import logging
from datetime import datetime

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
from models import ApiProviderKey, ApiProvider, db

# ============================================================
# 🆕 IMPORT DES HANDLERS DE LICENCES
# ============================================================
from license_handlers import (
    create_licenses_batch,
    get_all_licenses,
    get_license_stats,
    export_licenses_to_csv,
    delete_license,
    reset_license,
    get_license_usage_report,
    create_license_admin_notification
)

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


# ============================================================
# 🆕🆕🆕 ROUTES LICENCES (AppSumo / Trial)
# ============================================================

@admin_api_bp.route('/licenses/generate', methods=['POST'])
@admin_required
def api_generate_licenses():
    """
    Génère un lot de licences (500 par défaut).
    
    Request body (optionnel):
        count: int (défaut: 500, max: 10000)
        assigned_plan: str (optionnel: vip_solo, vip_pro, vip_enterprise)
    
    Returns:
        JSON: Résultat de la génération
    """
    try:
        data = request.get_json() or {}
        count = data.get('count', 500)
        assigned_plan = data.get('assigned_plan')
        
        # Limiter à 10000 pour éviter les abus
        if count > 10000:
            return jsonify({
                'success': False,
                'error': 'Le nombre maximum est de 10000 licences par lot'
            }), 400
        
        if count < 1:
            return jsonify({
                'success': False,
                'error': 'Le nombre minimum est de 1 licence'
            }), 400
        
        # Générer les licences
        result = create_licenses_batch(count, assigned_plan)
        
        if result['success']:
            # Notifier les administrateurs
            try:
                from handlers import get_authorized_admins
                admins = get_authorized_admins()
                admin_ids = [a['user_id'] for a in admins if a.get('user_id')]
                
                if admin_ids:
                    create_license_admin_notification(admin_ids, result['created'])
                    logger.info(f"🔔 {len(admin_ids)} admins notifiés pour la génération de {result['created']} licences")
            except Exception as notif_error:
                logger.warning(f"⚠️ Erreur notification admin: {notif_error}")
            
            return jsonify({
                'success': True,
                'generated': result['generated'],
                'created': result['created'],
                'message': result['message'],
                'assigned_plan': assigned_plan
            }), 200
        else:
            return jsonify(result), 500
            
    except Exception as e:
        logger.error(f"❌ Erreur api_generate_licenses: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/licenses', methods=['GET'])
@admin_required
def api_list_licenses():
    """
    Liste les licences avec pagination.
    
    Query params:
        page: int (défaut: 1)
        per_page: int (défaut: 20, max: 100)
        status: str (all, unused, used) - défaut: all
    
    Returns:
        JSON: Liste des licences avec pagination
    """
    try:
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        status = request.args.get('status', 'all')
        
        # Limiter per_page pour éviter les surcharges
        per_page = min(per_page, 100)
        
        # Valider le statut
        if status not in ['all', 'unused', 'used']:
            status = 'all'
        
        status_filter = None if status == 'all' else status
        result = get_all_licenses(page, per_page, status_filter)
        
        if result['success']:
            return jsonify(result), 200
        else:
            return jsonify(result), 500
            
    except Exception as e:
        logger.error(f"❌ Erreur api_list_licenses: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/licenses/stats', methods=['GET'])
@admin_required
def api_get_license_stats():
    """
    Récupère les statistiques des licences.
    
    Returns:
        JSON: Statistiques (total, used, unused, usage_rate)
    """
    try:
        stats = get_license_stats()
        return jsonify({'success': True, 'stats': stats}), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_license_stats: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/licenses/export', methods=['GET'])
@admin_required
def api_export_licenses_csv():
    """
    Exporte les licences au format CSV (format AppSumo compatible).
    
    Query params:
        status: str (all, unused, used) - défaut: all
    
    Returns:
        CSV: Fichier CSV avec une colonne 'code'
    """
    try:
        status = request.args.get('status', 'all')
        
        # Valider le statut
        if status not in ['all', 'unused', 'used']:
            status = 'all'
        
        result = export_licenses_to_csv(status)
        
        if not result['success']:
            return jsonify(result), 500
        
        filename = f"licenses_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.csv"
        
        return Response(
            result['csv_content'],
            mimetype='text/csv',
            headers={
                'Content-Disposition': f'attachment; filename={filename}',
                'Content-Type': 'text/csv; charset=utf-8'
            }
        )
        
    except Exception as e:
        logger.error(f"❌ Erreur api_export_licenses_csv: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/licenses/<int:license_id>', methods=['DELETE'])
@admin_required
def api_delete_license(license_id):
    """
    Supprime une licence spécifique.
    
    Returns:
        JSON: Résultat de la suppression
    """
    try:
        result = delete_license(license_id)
        
        if result['success']:
            return jsonify(result), 200
        else:
            return jsonify(result), 404
            
    except Exception as e:
        logger.error(f"❌ Erreur api_delete_license: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/licenses/<int:license_id>/reset', methods=['POST'])
@admin_required
def api_reset_license(license_id):
    """
    Réinitialise une licence (la rend disponible à nouveau).
    
    Returns:
        JSON: Résultat de la réinitialisation
    """
    try:
        result = reset_license(license_id)
        
        if result['success']:
            return jsonify(result), 200
        else:
            return jsonify(result), 404
            
    except Exception as e:
        logger.error(f"❌ Erreur api_reset_license: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/licenses/report', methods=['GET'])
@admin_required
def api_get_license_report():
    """
    Génère un rapport d'utilisation des licences.
    
    Returns:
        JSON: Rapport détaillé avec statistiques avancées
    """
    try:
        result = get_license_usage_report()
        
        if result['success']:
            return jsonify(result), 200
        else:
            return jsonify(result), 500
            
    except Exception as e:
        logger.error(f"❌ Erreur api_get_license_report: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/licenses/check/<code>', methods=['GET'])
@admin_required
def api_check_license(code):
    """
    Vérifie un code de licence (admin seulement).
    
    Args:
        code: Code de la licence à vérifier
    
    Returns:
        JSON: Informations sur la licence
    """
    try:
        from license_handlers import get_license_by_code
        
        license_record = get_license_by_code(code)
        
        if not license_record:
            return jsonify({
                'success': False,
                'error': 'Code non trouvé'
            }), 404
        
        # Enrichir avec les informations utilisateur
        license_dict = license_record.to_dict()
        if license_record.user_id:
            from models import User
            user = User.query.get(license_record.user_id)
            if user:
                license_dict['user_name'] = user.name or user.username
                license_dict['user_email'] = user.custom_email or user.email
        
        return jsonify({
            'success': True,
            'license': license_dict
        }), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur api_check_license: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/licenses/bulk-delete', methods=['POST'])
@admin_required
def api_bulk_delete_licenses():
    """
    Supprime plusieurs licences en une seule opération.
    
    Request body:
        license_ids: List[int] - IDs des licences à supprimer
    
    Returns:
        JSON: Résultat de l'opération
    """
    try:
        data = request.get_json()
        license_ids = data.get('license_ids', [])
        
        if not license_ids:
            return jsonify({
                'success': False,
                'error': 'Aucun ID de licence fourni'
            }), 400
        
        if len(license_ids) > 100:
            return jsonify({
                'success': False,
                'error': 'Maximum 100 licences par suppression groupée'
            }), 400
        
        deleted_count = 0
        errors = []
        
        for license_id in license_ids:
            try:
                result = delete_license(license_id)
                if result['success']:
                    deleted_count += 1
                else:
                    errors.append(f"ID {license_id}: {result.get('error', 'Erreur inconnue')}")
            except Exception as e:
                errors.append(f"ID {license_id}: {str(e)}")
        
        return jsonify({
            'success': True,
            'deleted_count': deleted_count,
            'total_requested': len(license_ids),
            'errors': errors if errors else None
        }), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur api_bulk_delete_licenses: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 💳 PORTEFEUILLE DE CRÉDITS + COÛT IA RÉEL (admin)
# ============================================================

@admin_api_bp.route('/ai-cost-report', methods=['GET'])
@admin_required
def ai_cost_report_route():
    """
    Coût IA réel par action, nombre de travaux, crédits facturés et MARGE réelle (multiple du coût).
    `margin_multiple` doit rester ≥ AI_TARGET_MARGIN_MULT (4 par défaut) ; sinon augmente ACTION_MIN_CREDITS
    ou baisse le coût (modèle moins cher, moins de boucles de réparation). ?days=30
    """
    try:
        import ai_cost
        days = request.args.get('days', 30, type=int)
        return jsonify({'success': True, 'report': ai_cost.cost_report(days)}), 200
    except Exception as e:
        logger.error(f"Erreur ai-cost-report: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/wallet/<int:user_id>', methods=['GET'])
@admin_required
def wallet_ledger_route(user_id):
    """Solde et 100 derniers mouvements de crédits d'un utilisateur (support, litiges)."""
    try:
        import credits_wallet
        from models_wallet import CreditLedger
        rows = (CreditLedger.query.filter_by(user_id=user_id)
                .order_by(CreditLedger.created_at.desc()).limit(100).all())
        return jsonify({
            'success': True, 'user_id': user_id, 'balance': credits_wallet.get_balance(user_id),
            'ledger': [{'delta': r.delta, 'balance_after': r.balance_after, 'kind': r.kind, 'reason': r.reason,
                        'ref': r.ref, 'at': r.created_at.isoformat() if r.created_at else None} for r in rows],
        }), 200
    except Exception as e:
        logger.error(f"Erreur wallet ledger: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/wallet/grant', methods=['POST'])
@admin_required
def wallet_grant_route():
    """Offre des crédits à un utilisateur (essai pour un prospect, geste commercial). Journalisé."""
    try:
        import credits_wallet
        data = request.get_json(silent=True) or {}
        user_id = int(data.get('user_id') or 0)
        amount = int(data.get('amount') or 0)
        if user_id <= 0 or not (0 < amount <= 5000):
            return jsonify({'success': False, 'error': 'user_id requis et amount entre 1 et 5000'}), 400
        res = credits_wallet.grant_credits(user_id, amount, 'admin_grant',
                                           ref=str(session.get('user_id')), meta={'note': str(data.get('note', ''))[:200]})
        return jsonify({'success': bool(res.get('ok')), 'balance': res.get('balance'), 'granted': res.get('granted')}), 200
    except Exception as e:
        logger.error(f"Erreur wallet grant: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 💰 ACHATS DES UTILISATEURS + ARGENT ENCAISSÉ (onglet « Purchases » du dashboard admin)
# ============================================================

def _purchase_filters():
    days = request.args.get('days', type=int)
    days = days if days and days > 0 else None
    source = (request.args.get('source') or 'all').lower()
    kind = (request.args.get('kind') or 'all').lower()
    if source not in ('all', 'tranzak', 'stripe'):
        source = 'all'
    if kind not in ('all', 'subscription', 'credit_pack'):
        kind = 'all'
    return days, source, kind, (request.args.get('search') or '').strip()[:100]


@admin_api_bp.route('/purchases/summary', methods=['GET'])
@admin_required
def purchases_summary_route():
    """Argent encaissé en tout (par devise, source, mois), meilleurs clients, coût réel de l'IA et net estimé."""
    try:
        import admin_purchases
        days = request.args.get('days', type=int)
        return jsonify({'success': True, 'summary': admin_purchases.summary(days if days and days > 0 else None)}), 200
    except Exception as e:
        logger.error(f"Erreur purchases summary: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/purchases', methods=['GET'])
@admin_required
def purchases_list_route():
    """Tous les achats, plus récents d'abord. Filtres : days, source (tranzak|stripe), kind (subscription|credit_pack), search."""
    try:
        import admin_purchases
        days, source, kind, search = _purchase_filters()
        page = max(1, request.args.get('page', 1, type=int))
        per_page = min(100, max(1, request.args.get('per_page', 25, type=int)))
        rows = admin_purchases.collect(days=days, source=source, kind=kind, search=search)
        total = len(rows)
        chunk = rows[(page - 1) * per_page: page * per_page]
        pages = max(1, (total + per_page - 1) // per_page)
        return jsonify({
            'success': True, 'purchases': [admin_purchases.serialize(r) for r in chunk],
            'pagination': {'current_page': page, 'per_page': per_page, 'total': total, 'total_pages': pages,
                           'has_prev': page > 1, 'has_next': page < pages},
        }), 200
    except Exception as e:
        logger.error(f"Erreur purchases list: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_api_bp.route('/purchases/export.csv', methods=['GET'])
@admin_required
def purchases_export_route():
    """Export CSV des achats (mêmes filtres que la liste) pour la comptabilité."""
    try:
        import csv
        import io
        import admin_purchases
        days, source, kind, search = _purchase_filters()
        rows = admin_purchases.collect(days=days, source=source, kind=kind, search=search)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['date', 'source', 'type', 'item', 'user_id', 'name', 'email', 'amount', 'currency',
                    'credits', 'method', 'reference', 'estimated'])

        def safe(v):    # un tableur ne doit jamais exécuter une cellule venue d'un nom ou d'un e-mail
            v = '' if v is None else str(v)
            return ("'" + v) if v[:1] in ('=', '+', '-', '@') else v

        for r in rows:
            d = admin_purchases.serialize(r)
            w.writerow([d['date'], d['source'], d['kind'], safe(d['item']), d['user_id'], safe(d['user_name']),
                        safe(d['user_email']), d['amount'], d['currency'], d['credits'] or '', d['method'] or '',
                        safe(d['reference']), 'yes' if d['estimated'] else 'no'])
        return Response(buf.getvalue(), mimetype='text/csv',
                        headers={'Content-Disposition': 'attachment; filename=mindus-purchases.csv'})
    except Exception as e:
        logger.error(f"Erreur purchases export: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ✉️ E-MAILS PARTAGÉS PAR PLUSIEURS COMPTES (avant la règle « un e-mail = un compte »)
# ============================================================

@admin_api_bp.route('/duplicate-emails', methods=['GET'])
@admin_required
def duplicate_emails_route():
    """
    Adresses utilisées par plusieurs comptes. Tant qu'il en reste, l'index unique PostgreSQL n'est pas créé (le contrôle applicatif
    protège quand même les nouveaux comptes). Fusionne ou désactive ces comptes, puis redémarre l'application.
    """
    try:
        import email_registry
        groups = email_registry.duplicate_groups()
        return jsonify({'success': True, 'count': len(groups), 'duplicates': groups}), 200
    except Exception as e:
        logger.error(f"Erreur duplicate-emails: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# FILESTUDIO : vérification de disponibilité (admin)
# ============================================================

@admin_api_bp.route('/filestudio/health', methods=['GET'])
@admin_required
def api_filestudio_health():
    """État du service FileStudio (joignable ? jeton accepté ?). Ne renvoie jamais le jeton."""
    try:
        import filestudio_tools
        status = filestudio_tools.diagnostics() if request.args.get('deep') else filestudio_tools.health()
        status.pop('url', None)
        return jsonify({'success': True, **status})
    except Exception:
        logger.exception("Erreur api_filestudio_health")
        return jsonify({'success': False, 'error': 'Vérification impossible'}), 500

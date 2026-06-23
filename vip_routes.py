"""
Routes VIP pour les codes d'accès exclusifs.
Version complète avec support :
- Variable d'environnement VIP_ACCESS_CODE (fallback)
- Table vip_codes (codes générés par l'admin)
- Vérification en base de données en priorité
"""

from flask import Blueprint, request, jsonify, session, current_app
from functools import wraps
import logging
import os
from datetime import datetime, timedelta
import secrets
import string

from models import db, Subscription, VipCode
from handlers import login_required

logger = logging.getLogger(__name__)

vip_bp = Blueprint('vip', __name__, url_prefix='/api/vip')


# ============================================================
# CONFIGURATION
# ============================================================

def get_vip_access_code() -> str:
    """
    Récupère le code VIP depuis les variables d'environnement.
    Configurez VIP_ACCESS_CODE dans Render (Environment Variables)
    """
    return os.environ.get('VIP_ACCESS_CODE', 'MINDUS-VIP-2026-SECRET')


# ============================================================
# CRÉDITS PAR PLAN VIP
# ============================================================

VIP_CREDITS_MAP = {
    'vip_solo': 500,
    'vip_pro': 2000,
    'vip_enterprise': 10000
}

VALID_PLANS = ['vip_solo', 'vip_pro', 'vip_enterprise']


# ============================================================
# FONCTIONS UTILITAIRES
# ============================================================

def verify_vip_code_in_db(code: str) -> dict:
    """
    Vérifie si un code VIP existe dans la table vip_codes.
    
    Returns:
        {
            'valid': bool,
            'plan_type': str or None,
            'message': str,
            'vip_code_record': VipCode or None
        }
    """
    try:
        code_upper = code.strip().upper()
        vip_code = VipCode.query.filter_by(code=code_upper).first()
        
        if not vip_code:
            return {
                'valid': False,
                'plan_type': None,
                'message': 'Code not found in database',
                'vip_code_record': None
            }
        
        # Vérifier si le code a expiré
        if vip_code.expires_at and datetime.utcnow() > vip_code.expires_at:
            return {
                'valid': False,
                'plan_type': None,
                'message': 'Code has expired',
                'vip_code_record': vip_code
            }
        
        # Vérifier si le code a atteint son nombre maximum d'utilisations
        if vip_code.used_count >= vip_code.max_uses:
            return {
                'valid': False,
                'plan_type': None,
                'message': 'Code has been used too many times',
                'vip_code_record': vip_code
            }
        
        # Vérifier que le plan_type est valide
        if vip_code.plan_type not in VALID_PLANS:
            return {
                'valid': False,
                'plan_type': None,
                'message': f'Invalid plan type: {vip_code.plan_type}',
                'vip_code_record': vip_code
            }
        
        return {
            'valid': True,
            'plan_type': vip_code.plan_type,
            'message': 'Code verified successfully',
            'vip_code_record': vip_code
        }
        
    except Exception as e:
        logger.error(f"Erreur verify_vip_code_in_db: {e}")
        return {
            'valid': False,
            'plan_type': None,
            'message': str(e),
            'vip_code_record': None
        }


def verify_vip_code_complete(code: str) -> dict:
    """
    Vérifie un code VIP en priorité dans la base de données,
    puis dans la variable d'environnement en fallback.
    
    Returns:
        {
            'valid': bool,
            'plan_type': str or None,
            'source': 'db' or 'env' or None,
            'message': str,
            'vip_code_record': VipCode or None
        }
    """
    # 1. Vérifier d'abord dans la base de données
    db_result = verify_vip_code_in_db(code)
    
    if db_result['valid']:
        return {
            'valid': True,
            'plan_type': db_result['plan_type'],
            'source': 'db',
            'message': 'Code verified from database',
            'vip_code_record': db_result['vip_code_record']
        }
    
    # 2. Fallback: vérifier dans la variable d'environnement
    env_code = get_vip_access_code()
    
    if code == env_code:
        return {
            'valid': True,
            'plan_type': None,  # L'utilisateur devra choisir son plan
            'source': 'env',
            'message': 'Code verified from environment variable',
            'vip_code_record': None
        }
    
    # 3. Code invalide
    return {
        'valid': False,
        'plan_type': None,
        'source': None,
        'message': db_result['message'] if db_result['message'] else 'Invalid VIP code',
        'vip_code_record': None
    }


def mark_vip_code_as_used(code: str, user_id: int) -> bool:
    """
    Marque un code VIP comme utilisé (incrémente used_count).
    """
    try:
        code_upper = code.strip().upper()
        vip_code = VipCode.query.filter_by(code=code_upper).first()
        
        if not vip_code:
            return False
        
        vip_code.used_count += 1
        vip_code.last_used_at = datetime.utcnow()
        vip_code.last_used_by = user_id
        db.session.commit()
        
        logger.info(f"✅ Code VIP marqué comme utilisé: {code_upper} par user {user_id}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur mark_vip_code_as_used: {e}")
        return False


# ============================================================
# ROUTES VIP
# ============================================================

@vip_bp.route('/verify', methods=['POST'])
@login_required
def verify_vip_code():
    """
    Vérifie si un code VIP est valide.
    Priorité: base de données (vip_codes) → variable d'environnement (fallback)
    """
    try:
        data = request.get_json()
        code = data.get('code', '').strip()
        
        if not code:
            return jsonify({'success': False, 'error': 'Code required'}), 400
        
        # Vérifier le code (DB puis ENV)
        result = verify_vip_code_complete(code)
        
        if result['valid']:
            # Si le code vient de la DB, on retourne le plan_type associé
            if result['source'] == 'db':
                plan_type = result['plan_type']
                return jsonify({
                    'success': True,
                    'message': 'Code verified successfully!',
                    'source': 'db',
                    'plan_type': plan_type,
                    'plans': {
                        plan_type: {
                            'name': plan_type.replace('vip_', '').upper(),
                            'credits': VIP_CREDITS_MAP.get(plan_type, 0),
                            'api_calls': 50 if 'solo' in plan_type else (200 if 'pro' in plan_type else 1000)
                        }
                    },
                    'plan_types': [plan_type]
                })
            else:
                # Code de l'environnement: l'utilisateur choisit son plan
                return jsonify({
                    'success': True,
                    'message': 'Code verified successfully!',
                    'source': 'env',
                    'plan_types': VALID_PLANS,
                    'plans': {
                        'vip_solo': {'name': 'VIP Solo', 'credits': 500, 'api_calls': 50},
                        'vip_pro': {'name': 'VIP Pro', 'credits': 2000, 'api_calls': 200},
                        'vip_enterprise': {'name': 'VIP Enterprise', 'credits': 10000, 'api_calls': 1000}
                    }
                })
        else:
            return jsonify({'success': False, 'error': result['message']}), 400
        
    except Exception as e:
        logger.error(f"Erreur vérification code VIP: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@vip_bp.route('/activate', methods=['POST'])
@login_required
def activate_vip_plan():
    """
    Active un plan VIP pour l'utilisateur après vérification du code.
    Priorité: base de données (vip_codes) → variable d'environnement (fallback)
    """
    try:
        data = request.get_json()
        code = data.get('code', '').strip()
        selected_plan = data.get('plan', '').strip().lower()
        
        if not code:
            return jsonify({'success': False, 'error': 'Code required'}), 400
        
        if not selected_plan:
            return jsonify({'success': False, 'error': 'Plan selection required'}), 400
        
        # Vérifier que le plan est valide
        if selected_plan not in VALID_PLANS:
            return jsonify({
                'success': False, 
                'error': f'Invalid plan. Must be one of: {", ".join(VALID_PLANS)}'
            }), 400
        
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        # 1. Vérifier d'abord dans la base de données
        db_result = verify_vip_code_in_db(code)
        
        if db_result['valid']:
            # Le code DB doit correspondre au plan sélectionné
            if db_result['plan_type'] != selected_plan:
                return jsonify({
                    'success': False,
                    'error': f'This code is for {db_result["plan_type"]} plan, not {selected_plan}'
                }), 400
            
            # Marquer le code comme utilisé
            mark_vip_code_as_used(code, user_id)
            
            # Récupérer les crédits pour le plan
            credits = VIP_CREDITS_MAP.get(selected_plan, 500)
            
            # Activer le plan
            subscription = activate_subscription(user_id, selected_plan, credits)
            
            if subscription:
                return jsonify({
                    'success': True,
                    'message': f'🎉 VIP {selected_plan.replace("vip_", "").upper()} plan activated successfully!',
                    'plan_type': selected_plan,
                    'plan_name': selected_plan.replace('vip_', '').upper(),
                    'credits': credits,
                    'vip_activated_at': subscription.vip_activated_at.isoformat() if subscription.vip_activated_at else None,
                    'source': 'db'
                })
            else:
                return jsonify({'success': False, 'error': 'Failed to activate subscription'}), 500
        
        # 2. Fallback: vérifier dans la variable d'environnement
        env_code = get_vip_access_code()
        
        if code == env_code:
            # Récupérer les crédits pour le plan sélectionné
            credits = VIP_CREDITS_MAP.get(selected_plan, 500)
            
            # Activer le plan
            subscription = activate_subscription(user_id, selected_plan, credits)
            
            if subscription:
                return jsonify({
                    'success': True,
                    'message': f'🎉 VIP {selected_plan.replace("vip_", "").upper()} plan activated successfully!',
                    'plan_type': selected_plan,
                    'plan_name': selected_plan.replace('vip_', '').upper(),
                    'credits': credits,
                    'vip_activated_at': subscription.vip_activated_at.isoformat() if subscription.vip_activated_at else None,
                    'source': 'env'
                })
            else:
                return jsonify({'success': False, 'error': 'Failed to activate subscription'}), 500
        
        # 3. Code invalide
        return jsonify({'success': False, 'error': 'Invalid VIP code'}), 400
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur activation VIP: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


def activate_subscription(user_id: int, plan_type: str, credits: int):
    """
    Active un abonnement VIP pour un utilisateur (fonction utilitaire).
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if subscription:
            old_plan = subscription.plan_type
            subscription.plan_type = plan_type
            subscription.plan_status = 'active'
            subscription.forge_credits = credits
            subscription.vip_activated_at = datetime.utcnow()
            subscription.updated_at = datetime.utcnow()
            logger.info(f"✅ VIP upgrade: user {user_id} from {old_plan} to {plan_type} (+{credits} credits)")
        else:
            subscription = Subscription(
                user_id=user_id,
                plan_type=plan_type,
                plan_status='active',
                forge_credits=credits,
                vip_activated_at=datetime.utcnow(),
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.session.add(subscription)
            logger.info(f"✅ VIP subscription created for user {user_id}: {plan_type} (+{credits} credits)")
        
        db.session.commit()
        return subscription
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur activate_subscription: {e}")
        return None


@vip_bp.route('/status', methods=['GET'])
@login_required
def get_vip_status():
    """
    Récupère le statut VIP de l'utilisateur.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            return jsonify({
                'success': True,
                'is_vip': False,
                'plan_type': 'free_tier',
                'forge_credits': 10,
                'vip_activated_at': None
            })
        
        is_vip = subscription.plan_type in VALID_PLANS
        
        return jsonify({
            'success': True,
            'is_vip': is_vip,
            'plan_type': subscription.plan_type,
            'plan_name': subscription.plan_type.replace('vip_', '').upper() if is_vip else 'Free',
            'forge_credits': subscription.forge_credits,
            'vip_activated_at': subscription.vip_activated_at.isoformat() if subscription.vip_activated_at else None,
            'credits_per_month': VIP_CREDITS_MAP.get(subscription.plan_type, 0) if is_vip else 1
        })
        
    except Exception as e:
        logger.error(f"Erreur récupération statut VIP: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES ADMIN (pour la gestion des codes)
# ============================================================

def generate_random_code(prefix: str = "VIP", length: int = 12) -> str:
    """Génère un code aléatoire."""
    chars = string.ascii_uppercase + string.digits
    random_part = ''.join(secrets.choice(chars) for _ in range(length))
    return f"{prefix}-{random_part[:4]}-{random_part[4:8]}-{random_part[8:12]}"


@vip_bp.route('/info', methods=['GET'])
def get_vip_info():
    """
    Route publique pour obtenir des informations sur les plans VIP.
    """
    return jsonify({
        'success': True,
        'plans': {
            'vip_solo': {
                'name': 'VIP Solo',
                'credits_per_month': 500,
                'api_calls_per_month': 50,
                'features': [
                    '500 Forge credits / month',
                    '50 API calls / month',
                    'Priority support',
                    '10 active repositories',
                    'Advanced AI models'
                ]
            },
            'vip_pro': {
                'name': 'VIP Pro',
                'credits_per_month': 2000,
                'api_calls_per_month': 200,
                'features': [
                    '2000 Forge credits / month',
                    '200 API calls / month',
                    '24/7 priority support',
                    'Unlimited repositories',
                    'Advanced AI + Custom models',
                    'Team collaboration'
                ]
            },
            'vip_enterprise': {
                'name': 'VIP Enterprise',
                'credits_per_month': 10000,
                'api_calls_per_month': 1000,
                'features': [
                    '10000 Forge credits / month',
                    '1000 API calls / month',
                    'Dedicated support',
                    'Unlimited repositories',
                    'Custom AI training',
                    'SSO & SAML',
                    'SLA guarantee'
                ]
            }
        },
        'how_to_get_code': 'Contact support@mindusforge.com to get your VIP access code'
    })

"""
Routes VIP pour les codes d'accès exclusifs.
Version simplifiée avec variable d'environnement VIP_ACCESS_CODE.
"""

from flask import Blueprint, request, jsonify, session, current_app
from functools import wraps
import logging
import os
from datetime import datetime, timedelta
import secrets
import string

from models import db, Subscription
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
# ROUTES VIP
# ============================================================

@vip_bp.route('/verify', methods=['POST'])
@login_required
def verify_vip_code():
    """
    Vérifie si un code VIP est valide en comparant avec la variable d'environnement.
    """
    try:
        data = request.get_json()
        code = data.get('code', '').strip()
        
        if not code:
            return jsonify({'success': False, 'error': 'Code required'}), 400
        
        vip_code_env = get_vip_access_code()
        
        if code == vip_code_env:
            return jsonify({
                'success': True,
                'message': 'Code verified successfully!',
                'plan_types': VALID_PLANS,
                'plans': {
                    'vip_solo': {'name': 'VIP Solo', 'credits': 500, 'api_calls': 50},
                    'vip_pro': {'name': 'VIP Pro', 'credits': 2000, 'api_calls': 200},
                    'vip_enterprise': {'name': 'VIP Enterprise', 'credits': 10000, 'api_calls': 1000}
                }
            })
        else:
            return jsonify({'success': False, 'error': 'Invalid VIP code'}), 400
        
    except Exception as e:
        logger.error(f"Erreur vérification code VIP: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@vip_bp.route('/activate', methods=['POST'])
@login_required
def activate_vip_plan():
    """
    Active un plan VIP pour l'utilisateur après vérification du code.
    """
    try:
        data = request.get_json()
        code = data.get('code', '').strip()
        selected_plan = data.get('plan', '').strip().lower()
        
        if not code:
            return jsonify({'success': False, 'error': 'Code required'}), 400
        
        if not selected_plan:
            return jsonify({'success': False, 'error': 'Plan selection required'}), 400
        
        # Vérifier que le code correspond à la variable d'environnement
        vip_code_env = get_vip_access_code()
        
        if code != vip_code_env:
            return jsonify({'success': False, 'error': 'Invalid VIP code'}), 400
        
        # Vérifier que le plan est valide
        if selected_plan not in VALID_PLANS:
            return jsonify({
                'success': False, 
                'error': f'Invalid plan. Must be one of: {", ".join(VALID_PLANS)}'
            }), 400
        
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        # Récupérer les crédits pour le plan sélectionné
        credits = VIP_CREDITS_MAP.get(selected_plan, 500)
        
        # Mettre à jour ou créer l'abonnement
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if subscription:
            old_plan = subscription.plan_type
            subscription.plan_type = selected_plan
            subscription.plan_status = 'active'
            subscription.forge_credits = credits
            subscription.vip_activated_at = datetime.utcnow()
            subscription.updated_at = datetime.utcnow()
            logger.info(f"✅ VIP upgrade: user {user_id} from {old_plan} to {selected_plan} (+{credits} credits)")
        else:
            subscription = Subscription(
                user_id=user_id,
                plan_type=selected_plan,
                plan_status='active',
                forge_credits=credits,
                vip_activated_at=datetime.utcnow(),
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.session.add(subscription)
            logger.info(f"✅ VIP subscription created for user {user_id}: {selected_plan} (+{credits} credits)")
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': f'🎉 VIP {selected_plan.replace("vip_", "").upper()} plan activated successfully!',
            'plan_type': selected_plan,
            'plan_name': selected_plan.replace('vip_', '').upper(),
            'credits': credits,
            'vip_activated_at': subscription.vip_activated_at.isoformat() if subscription.vip_activated_at else None
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur activation VIP: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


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
                'forge_credits': 1,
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
# ROUTES ADMIN (Optionnelles - pour générer des codes spécifiques)
# ============================================================

def generate_random_code(prefix: str = "VIP", length: int = 12) -> str:
    """Génère un code aléatoire (pour les codes uniques si besoin)."""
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

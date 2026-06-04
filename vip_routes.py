"""
Routes VIP pour les codes d'accès exclusifs.
"""

from flask import Blueprint, request, jsonify, session, current_app
from functools import wraps
import logging
from datetime import datetime
import secrets
import string

from models import db, User, Subscription, VipCode
from handlers import login_required

logger = logging.getLogger(__name__)

vip_bp = Blueprint('vip', __name__, url_prefix='/api/vip')


# ============================================================
# GÉNÉRATION DE CODES VIP (ADMIN UNIQUEMENT)
# ============================================================

def generate_vip_code(prefix: str = "VIP", length: int = 12) -> str:
    """Génère un code VIP aléatoire."""
    chars = string.ascii_uppercase + string.digits
    random_part = ''.join(secrets.choice(chars) for _ in range(length))
    return f"{prefix}-{random_part[:4]}-{random_part[4:8]}-{random_part[8:12]}"


def create_vip_code(plan_type: str, max_uses: int = 1, expires_days: int = 30) -> dict:
    """Crée un nouveau code VIP (fonction admin)."""
    try:
        code = generate_vip_code()
        expires_at = datetime.utcnow() + timedelta(days=expires_days)
        
        vip_code = VipCode(
            code=code,
            plan_type=plan_type,
            max_uses=max_uses,
            expires_at=expires_at
        )
        db.session.add(vip_code)
        db.session.commit()
        
        return {'code': code, 'plan_type': plan_type, 'expires_at': expires_at}
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur création code VIP: {e}")
        return None


# ============================================================
# ROUTES VIP
# ============================================================

@vip_bp.route('/verify', methods=['POST'])
@login_required
def verify_vip_code():
    """
    Vérifie si un code VIP est valide.
    """
    try:
        data = request.get_json()
        code = data.get('code', '').strip().upper()
        
        if not code:
            return jsonify({'success': False, 'error': 'Code required'}), 400
        
        vip_code = VipCode.query.filter_by(code=code).first()
        
        if not vip_code:
            return jsonify({'success': False, 'error': 'Invalid VIP code'}), 400
        
        if vip_code.is_expired():
            return jsonify({'success': False, 'error': 'VIP code has expired'}), 400
        
        if vip_code.used_count >= vip_code.max_uses:
            return jsonify({'success': False, 'error': 'VIP code has already been used'}), 400
        
        return jsonify({
            'success': True,
            'message': 'Code verified',
            'plan_type': vip_code.plan_type,
            'max_uses': vip_code.max_uses,
            'used_count': vip_code.used_count
        })
        
    except Exception as e:
        logger.error(f"Erreur vérification code VIP: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@vip_bp.route('/activate', methods=['POST'])
@login_required
def activate_vip_plan():
    """
    Active un plan VIP pour l'utilisateur.
    """
    try:
        data = request.get_json()
        code = data.get('code', '').strip().upper()
        selected_plan = data.get('plan', '').strip().lower()
        
        if not code:
            return jsonify({'success': False, 'error': 'Code required'}), 400
        
        if not selected_plan:
            return jsonify({'success': False, 'error': 'Plan selection required'}), 400
        
        valid_plans = ['vip_solo', 'vip_pro', 'vip_enterprise']
        if selected_plan not in valid_plans:
            return jsonify({'success': False, 'error': f'Invalid plan. Must be one of: {valid_plans}'}), 400
        
        vip_code = VipCode.query.filter_by(code=code).first()
        
        if not vip_code:
            return jsonify({'success': False, 'error': 'Invalid VIP code'}), 400
        
        if vip_code.is_expired():
            return jsonify({'success': False, 'error': 'VIP code has expired'}), 400
        
        if vip_code.used_count >= vip_code.max_uses:
            return jsonify({'success': False, 'error': 'VIP code has already been used'}), 400
        
        # Vérifier que le code correspond au plan sélectionné
        if vip_code.plan_type != selected_plan:
            return jsonify({
                'success': False, 
                'error': f'This code is for {vip_code.plan_type} plan, not {selected_plan}'
            }), 400
        
        user_id = session.get('user_id')
        
        # Mapping des crédits par plan VIP
        vip_credits_map = {
            'vip_solo': 500,
            'vip_pro': 2000,
            'vip_enterprise': 10000
        }
        
        credits = vip_credits_map.get(selected_plan, 100)
        
        # Mettre à jour ou créer l'abonnement
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if subscription:
            old_plan = subscription.plan_type
            subscription.plan_type = selected_plan
            subscription.plan_status = 'active'
            subscription.forge_credits = credits
            subscription.vip_activated_at = datetime.utcnow()
            subscription.updated_at = datetime.utcnow()
            logger.info(f"VIP upgrade: user {user_id} from {old_plan} to {selected_plan}")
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
            logger.info(f"VIP subscription created for user {user_id}: {selected_plan}")
        
        # Incrémenter le compteur d'utilisation du code
        vip_code.used_count += 1
        vip_code.last_used_at = datetime.utcnow()
        vip_code.last_used_by = user_id
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': f'VIP {selected_plan} plan activated successfully!',
            'plan_type': selected_plan,
            'credits': credits
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur activation VIP: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@vip_bp.route('/create', methods=['POST'])
def create_vip_code_admin():
    """
    Route ADMIN pour créer des codes VIP.
    À protéger avec un token admin en production.
    """
    try:
        data = request.get_json()
        admin_token = data.get('admin_token', '')
        
        # TODO: Remplacer par une vraie vérification admin
        if admin_token != os.environ.get('ADMIN_SECRET_KEY', 'super_secret_admin_key'):
            return jsonify({'success': False, 'error': 'Unauthorized'}), 403
        
        plan_type = data.get('plan_type', 'vip_pro')
        max_uses = data.get('max_uses', 1)
        expires_days = data.get('expires_days', 30)
        
        result = create_vip_code(plan_type, max_uses, expires_days)
        
        if result:
            return jsonify({'success': True, 'vip_code': result})
        else:
            return jsonify({'success': False, 'error': 'Failed to create code'}), 500
            
    except Exception as e:
        logger.error(f"Erreur création code VIP: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

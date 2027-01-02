"""
Routes VIP pour les codes d'accès exclusifs et les LICENCES (AppSumo / Trial).
Version complète avec support :
- Variable d'environnement VIP_ACCESS_CODE (fallback)
- Table vip_codes (codes générés par l'admin)
- Vérification en base de données en priorité
- Vérification stricte de l'email assigné à un code
- Messages d'erreur génériques (ne révèlent pas l'email)
- Notification de sécurité lors d'une tentative non autorisée
AJOUT: Routes pour la validation des licences (AppSumo / Trial)
AJOUT: Gestion des licences utilisateur
PHASE 3 : INTÉGRATION AVEC LES QUOTAS AI SITE + CV ANALYSIS
"""

from flask import Blueprint, request, jsonify, session, current_app
from functools import wraps
import logging
import os
from datetime import datetime, timedelta
import secrets
import string
import hmac
import credits_wallet

from models import db, Subscription, VipCode, User
from handlers import login_required
from notification_handlers import create_vip_security_notification

# ============================================================
# IMPORT DES HANDLERS DE LICENCES
# ============================================================
from license_handlers import (
    validate_license_for_user,
    is_license_available_for_user,
    get_licenses_by_user,
    get_license_by_code
)

# ============================================================
# PHASE 3 : IMPORT DE LA FONCTION D'APPLICATION DES QUOTAS
# ============================================================
from payments_handlers import _apply_plan_quotas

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
    # Aucune valeur par défaut : sans variable d'environnement, ce code d'accès est DÉSACTIVÉ.
    return os.environ.get('VIP_ACCESS_CODE', '').strip()


def _env_code_matches(code: str) -> bool:
    env_code = get_vip_access_code()
    return bool(env_code) and hmac.compare_digest((code or '').encode(), env_code.encode())


# ============================================================
# CRÉDITS PAR PLAN VIP
# ============================================================

# Cadeau UNIQUE de crédits (plus de « crédits par mois » ni d'illimité) : N mois du plan correspondant.
VIP_CREDITS_MAP = {p: credits_wallet.plan_credits(p) * credits_wallet.VIP_MONTHS_OF_CREDITS
                   for p in ('vip_solo', 'vip_pro', 'vip_enterprise')}

VALID_PLANS = ['vip_solo', 'vip_pro', 'vip_enterprise']


# ============================================================
# QUANTITÉS DE CRÉDITS EXPOSÉES AUX PAGES (une seule source de vérité : credits_wallet.py)
# ============================================================

def build_credit_cfg() -> dict:
    """
    Quantités de crédits réellement appliquées par le backend. Les pages /vip et /admin les lisent ici :
    plus aucun chiffre écrit en dur dans les templates. Si credits_wallet.py (ou la variable d'environnement
    VIP_MONTHS_OF_CREDITS / LICENSE_MONTHS_OF_CREDITS) change, les pages suivent sans autre modification.
    """
    vip_months = int(credits_wallet.VIP_MONTHS_OF_CREDITS)
    lic_months = int(credits_wallet.LICENSE_MONTHS_OF_CREDITS)
    plans = {}
    for plan in VALID_PLANS:
        monthly = int(credits_wallet.plan_credits(plan))
        plans[plan] = {
            'monthly': monthly,                      # crédits par mois du plan
            'vip_gift': monthly * vip_months,        # donnés par un code VIP
            'license_gift': monthly * lic_months,    # donnés par une licence
        }
    return {
        'plans': plans,
        'vip_months': vip_months,
        'license_months': lic_months,
        'free_tier': int(credits_wallet.PLAN_CREDITS.get('free_tier', 0)),
        'paid_plans': {k: int(v) for k, v in credits_wallet.PLAN_CREDITS.items()
                       if k not in VALID_PLANS and k != 'free_tier'},
        'packs': {k: {'name': v.get('name'), 'credits': int(v.get('credits', 0)), 'price_cents': int(v.get('price_cents', 0))}
                  for k, v in credits_wallet.PACKS.items()},
        'actions': {k: int(v) for k, v in credits_wallet.ACTION_MIN_CREDITS.items()},
        'rollover_cap_mult': int(credits_wallet.PLAN_ROLLOVER_CAP_MULT),
    }


@vip_bp.app_context_processor
def _inject_credit_cfg():
    """Rend `credit_cfg` et `credit_fmt` disponibles dans TOUS les templates (vip.html, admin_dashboard.html...)."""
    try:
        cfg = build_credit_cfg()
    except Exception as e:      # ne jamais casser une page pour un affichage
        logger.error(f"credit_cfg indisponible: {e}")
        cfg = {'plans': {p: {'monthly': 0, 'vip_gift': 0, 'license_gift': 0} for p in VALID_PLANS},
               'vip_months': 0, 'license_months': 0, 'free_tier': 0, 'paid_plans': {}, 'packs': {},
               'actions': {}, 'rollover_cap_mult': 0}
    return {'credit_cfg': cfg, 'credit_fmt': lambda n: f"{int(n or 0):,}"}


# ============================================================
# FONCTIONS UTILITAIRES
# ============================================================

def get_client_ip() -> str:
    """
    Récupère l'adresse IP du client depuis la requête.
    """
    try:
        if request.headers.get('X-Forwarded-For'):
            ip = request.headers.get('X-Forwarded-For').split(',')[0].strip()
        elif request.headers.get('X-Real-IP'):
            ip = request.headers.get('X-Real-IP')
        else:
            ip = request.remote_addr
        return ip
    except Exception:
        return 'unknown'


def verify_vip_code_in_db(code: str, user_email: str = None) -> dict:
    """
    Vérifie si un code VIP existe dans la table vip_codes.
    Vérifie également l'assignation à un email spécifique.
    Envoie une notification de sécurité si un utilisateur non autorisé tente d'utiliser le code.
    """
    try:
        code_upper = code.strip().upper()
        vip_code = VipCode.query.filter_by(code=code_upper).first()
        
        if not vip_code:
            return {
                'valid': False,
                'plan_type': None,
                'message': 'Invalid VIP code',
                'vip_code_record': None
            }
        
        logger.info(f"Vérification code VIP: {code_upper}")
        logger.info(f"   assigned_email: {vip_code.assigned_email}")
        logger.info(f"   user_email: {user_email}")
        
        # Vérifier si le code a expiré
        if vip_code.expires_at and datetime.utcnow() > vip_code.expires_at:
            return {
                'valid': False,
                'plan_type': None,
                'message': 'VIP code has expired',
                'vip_code_record': vip_code
            }
        
        # Vérifier si le code a atteint son nombre maximum d'utilisations
        if vip_code.used_count >= vip_code.max_uses:
            return {
                'valid': False,
                'plan_type': None,
                'message': 'VIP code has already been used',
                'vip_code_record': vip_code
            }
        
        # ============================================================
        # VÉRIFICATION STRICTE DE L'ASSIGNATION À UN EMAIL
        # AVEC NOTIFICATION DE SÉCURITÉ
        # ============================================================
        if vip_code.assigned_email:
            logger.info(f"   Code assigné à: {vip_code.assigned_email}")
            
            if not user_email:
                logger.warning(f"   Aucun email fourni pour l'utilisateur")
                
                owner_user = User.query.filter(
                    db.or_(
                        User.email == vip_code.assigned_email,
                        User.custom_email == vip_code.assigned_email
                    )
                ).first()
                
                if owner_user:
                    create_vip_security_notification(
                        user_id=owner_user.id,
                        code=code_upper,
                        attempted_email='unknown (not logged in)',
                        attempted_ip=get_client_ip()
                    )
                    logger.warning(f"Security notification sent to owner: {owner_user.id} ({owner_user.email})")
                else:
                    logger.warning(f"Owner user not found for email: {vip_code.assigned_email}")
                
                return {
                    'valid': False,
                    'plan_type': None,
                    'message': 'This code is assigned to another user account',
                    'vip_code_record': vip_code
                }
            
            if vip_code.assigned_email.lower() != user_email.lower():
                logger.warning(f"   Email ne correspond pas: {user_email} != {vip_code.assigned_email}")
                
                owner_user = User.query.filter(
                    db.or_(
                        User.email == vip_code.assigned_email,
                        User.custom_email == vip_code.assigned_email
                    )
                ).first()
                
                if owner_user:
                    create_vip_security_notification(
                        user_id=owner_user.id,
                        code=code_upper,
                        attempted_email=user_email,
                        attempted_ip=get_client_ip()
                    )
                    logger.warning(f"Security notification sent to owner: {owner_user.id} ({owner_user.email})")
                else:
                    logger.warning(f"Owner user not found for email: {vip_code.assigned_email}")
                
                return {
                    'valid': False,
                    'plan_type': None,
                    'message': 'This code is assigned to another user account',
                    'vip_code_record': vip_code
                }
            
            logger.info(f"   Email correspond: {user_email}")
        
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
            'message': 'Error verifying code',
            'vip_code_record': None
        }


def verify_vip_code_complete(code: str, user_email: str = None) -> dict:
    """
    Vérifie un code VIP en priorité dans la base de données,
    puis dans la variable d'environnement en fallback.
    """
    # 1. Vérifier d'abord dans la base de données (avec l'email)
    db_result = verify_vip_code_in_db(code, user_email)
    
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
    
    if _env_code_matches(code):
        return {
            'valid': True,
            'plan_type': None,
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
        
        logger.info(f"Code VIP marqué comme utilisé: {code_upper} par user {user_id}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur mark_vip_code_as_used: {e}")
        return False


def activate_subscription(user_id: int, plan_type: str, credits: int, source: str = 'vip_code',
                          period_key: str = 'once'):
    """
    Active un plan VIP / licence : options du plan + cadeau FINI de crédits ajouté au portefeuille.

    Idempotent : la clé (source, utilisateur, plan, period_key) empêche de redemander le même cadeau en boucle
    (avant, le solde était simplement remplacé ; maintenant on ajoute, donc il faut ce garde-fou).
    Pour une licence : source='license' et period_key=<code de licence>.
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()

        if subscription:
            old_plan = subscription.plan_type
            subscription.plan_type = plan_type
            subscription.plan_status = 'active'
            subscription.vip_activated_at = datetime.utcnow()
            subscription.updated_at = datetime.utcnow()
            logger.info(f"VIP upgrade: user {user_id} from {old_plan} to {plan_type}")
        else:
            subscription = Subscription(
                user_id=user_id,
                plan_type=plan_type,
                plan_status='active',
                forge_credits=0,
                vip_activated_at=datetime.utcnow(),
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.session.add(subscription)
            logger.info(f"VIP subscription created for user {user_id}: {plan_type}")

        _apply_plan_quotas(subscription, plan_type, period_key=str(period_key), reason=source,
                           credits_override=int(credits or 0))

        db.session.commit()
        return subscription

    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur activate_subscription: {e}")
        return None


# ============================================================
# ROUTES VIP (EXISTANTES)
# ============================================================

@vip_bp.route('/verify', methods=['POST'])
@login_required
def verify_vip_code():
    """
    Vérifie si un code VIP est valide.
    Priorité: base de données (vip_codes) → variable d'environnement (fallback)
    AVEC VÉRIFICATION DE L'EMAIL ASSIGNÉ
    AVEC NOTIFICATION DE SÉCURITÉ
    """
    try:
        data = request.get_json()
        code = data.get('code', '').strip()
        
        if not code:
            return jsonify({'success': False, 'error': 'Code required'}), 400
        
        user_id = session.get('user_id')
        user_email = None
        
        if user_id:
            user = User.query.get(user_id)
            if user:
                user_email = user.custom_email or user.email
                logger.info(f"Vérification VIP - Utilisateur: {user_id}, Email: {user_email}")
        
        result = verify_vip_code_complete(code, user_email)
        
        if result['valid']:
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
                return jsonify({
                    'success': True,
                    'message': 'Code verified successfully!',
                    'source': 'env',
                    'plan_types': VALID_PLANS,
                    'plans': {
                        'vip_solo': {'name': 'VIP Solo', 'credits': VIP_CREDITS_MAP['vip_solo'], 'api_calls': 50},
                        'vip_pro': {'name': 'VIP Pro', 'credits': VIP_CREDITS_MAP['vip_pro'], 'api_calls': 200},
                        'vip_enterprise': {'name': 'VIP Enterprise', 'credits': VIP_CREDITS_MAP['vip_enterprise'], 'api_calls': 1000}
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
    AVEC VÉRIFICATION STRICTE DE L'EMAIL ASSIGNÉ
    AVEC NOTIFICATION DE SÉCURITÉ
    PHASE 3 : Applique les quotas AI Site + CV Analysis via _apply_plan_quotas()
    """
    try:
        data = request.get_json()
        code = data.get('code', '').strip()
        selected_plan = data.get('plan', '').strip().lower()
        
        if not code:
            return jsonify({'success': False, 'error': 'Code required'}), 400
        
        if not selected_plan:
            return jsonify({'success': False, 'error': 'Plan selection required'}), 400
        
        if selected_plan not in VALID_PLANS:
            return jsonify({
                'success': False, 
                'error': f'Invalid plan. Must be one of: {", ".join(VALID_PLANS)}'
            }), 400
        
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        user = User.query.get(user_id)
        if not user:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        
        user_email = user.custom_email or user.email
        logger.info(f"Activation VIP - Utilisateur: {user_id}, Email: {user_email}")
        logger.info(f"Code: {code}, Plan sélectionné: {selected_plan}")
        
        # ============================================================
        # 1. VÉRIFIER D'ABORD DANS LA BASE DE DONNÉES AVEC L'EMAIL
        # ============================================================
        db_result = verify_vip_code_in_db(code, user_email)
        
        if db_result['valid']:
            if db_result['plan_type'] != selected_plan:
                return jsonify({
                    'success': False,
                    'error': 'This code is for a different plan'
                }), 400
            
            mark_vip_code_as_used(code, user_id)
            
            credits = VIP_CREDITS_MAP.get(selected_plan, 0)
            subscription = activate_subscription(user_id, selected_plan, credits, source='vip_code', period_key=code)
            
            if subscription:
                assigned_info = f" (assigné à {db_result['vip_code_record'].assigned_email})" if db_result['vip_code_record'].assigned_email else ""
                logger.info(f"VIP activé pour user {user_id} avec code {code}{assigned_info}")
                return jsonify({
                    'success': True,
                    'message': f'VIP {selected_plan.replace("vip_", "").upper()} plan activated successfully!',
                    'plan_type': selected_plan,
                    'plan_name': selected_plan.replace('vip_', '').upper(),
                    'credits': credits,
                    'credits_balance': subscription.forge_credits,
                    'vip_activated_at': subscription.vip_activated_at.isoformat() if subscription.vip_activated_at else None,
                    'source': 'db'
                })
            else:
                return jsonify({'success': False, 'error': 'Failed to activate subscription'}), 500
        
        # ============================================================
        # 2. FALLBACK: VÉRIFIER DANS LA VARIABLE D'ENVIRONNEMENT
        # ============================================================
        env_code = get_vip_access_code()
        
        if _env_code_matches(code):
            credits = VIP_CREDITS_MAP.get(selected_plan, 0)
            subscription = activate_subscription(user_id, selected_plan, credits, source='vip_env', period_key='once')
            
            if subscription:
                logger.info(f"VIP activé pour user {user_id} avec code ENV")
                return jsonify({
                    'success': True,
                    'message': f'VIP {selected_plan.replace("vip_", "").upper()} plan activated successfully!',
                    'plan_type': selected_plan,
                    'plan_name': selected_plan.replace('vip_', '').upper(),
                    'credits': credits,
                    'credits_balance': subscription.forge_credits,
                    'vip_activated_at': subscription.vip_activated_at.isoformat() if subscription.vip_activated_at else None,
                    'source': 'env'
                })
            else:
                return jsonify({'success': False, 'error': 'Failed to activate subscription'}), 500
        
        # ============================================================
        # 3. CODE INVALIDE
        # ============================================================
        return jsonify({'success': False, 'error': db_result.get('message', 'Invalid VIP code')}), 400
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur activation VIP: {e}")
        import traceback
        traceback.print_exc()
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
                'forge_credits': credits_wallet.PLAN_CREDITS['free_tier'],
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
            'credits_gift': VIP_CREDITS_MAP.get(subscription.plan_type, 0) if is_vip else 0
        })
        
    except Exception as e:
        logger.error(f"Erreur récupération statut VIP: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@vip_bp.route('/info', methods=['GET'])
def get_vip_info():
    """
    Route publique pour obtenir des informations sur les plans VIP.
    """
    return jsonify({
        'success': True,
        'plans': {
            plan: {
                'name': plan.replace('_', ' ').upper(),
                'credits_one_time_gift': VIP_CREDITS_MAP[plan],
                'api_calls_per_month': calls,
                'features': [
                    f"{VIP_CREDITS_MAP[plan]} credits (one-time gift, usable on every tool)",
                    'No watermark',
                ] + extra,
            }
            for plan, calls, extra in (
                ('vip_solo', 50, []),
                ('vip_pro', 200, ['Premium templates']),
                ('vip_enterprise', 1000, ['Premium templates', 'Custom domain']),
            )
        },
        'how_to_get_code': 'Use the contact form at https://forge.indpns.com/contact to get your VIP access code'
    })


# ============================================================
# ROUTES LICENCES (AppSumo / Trial) - UTILISATEUR
# ============================================================

@vip_bp.route('/validate-license', methods=['POST'])
@login_required
def validate_license():
    """
    Valide une licence pour l'utilisateur connecté.
    Utilisé sur la page VIP pour activer une licence AppSumo / Trial.
    
    Règles :
    - Super Admin : toujours autorisé (même si déjà utilisé)
    - Utilisateur standard : vérifie que la licence est disponible
    
    PHASE 3 : Applique les quotas AI Site + CV Analysis si un plan est fourni.
    
    Request body:
        code: str - Code de la licence
        plan: str (optionnel) - Plan à assigner (vip_solo, vip_pro, vip_enterprise)
    
    Returns:
        JSON: Résultat de la validation
    """
    try:
        data = request.get_json()
        code = data.get('code', '').strip().upper()
        plan = data.get('plan')
        
        if not code:
            return jsonify({'success': False, 'error': 'Code requis'}), 400
        
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'Utilisateur non authentifié'}), 401
        
        if plan and plan not in VALID_PLANS:
            return jsonify({
                'success': False,
                'error': f'Plan invalide. Choisissez parmi: {", ".join(VALID_PLANS)}'
            }), 400
        
        logger.info(f"Validation de licence - Utilisateur: {user_id}, Code: {code}, Plan: {plan}")
        
        result = validate_license_for_user(user_id, code, plan)
        
        if result['success']:
            session['has_valid_license'] = True
            session['license_code'] = code
            session.modified = True
            
            # ============================================================
            # PHASE 3 : SI UN PLAN EST FOURNI, ACTIVER L'ABONNEMENT
            # AVEC TOUS LES QUOTAS (via activate_subscription qui appelle
            # _apply_plan_quotas())
            # ============================================================
            if plan:
                credits = credits_wallet.plan_credits(plan) * credits_wallet.LICENSE_MONTHS_OF_CREDITS
                subscription = activate_subscription(user_id, plan, credits, source='license', period_key=code)
                
                if subscription:
                    logger.info(f"Abonnement {plan} activé pour user {user_id} via licence {code}")
                    logger.info(f"   Solde de crédits: {subscription.forge_credits}")
            
            return jsonify({
                'success': True,
                'message': result['message'],
                'license': result.get('license'),
                'is_super_admin': result.get('is_super_admin', False),
                'plan_activated': plan if plan else None,
                'credits_granted': credits if plan and subscription else None,
                'credits_balance': subscription.forge_credits if plan and subscription else None
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': result['error']
            }), 400
        
    except Exception as e:
        logger.error(f"Erreur validate_license: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@vip_bp.route('/check-license', methods=['POST'])
@login_required
def check_license():
    """
    Vérifie la disponibilité d'un code de licence sans l'activer.
    Utilisé pour la pré-vérification sur la page VIP.
    
    Request body:
        code: str - Code de la licence
    
    Returns:
        JSON: Disponibilité du code
    """
    try:
        data = request.get_json()
        code = data.get('code', '').strip().upper()
        
        if not code:
            return jsonify({'success': False, 'error': 'Code requis'}), 400
        
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'Utilisateur non authentifié'}), 401
        
        result = is_license_available_for_user(user_id, code)
        
        return jsonify(result), 200
        
    except Exception as e:
        logger.error(f"Erreur check_license: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@vip_bp.route('/my-licenses', methods=['GET'])
@login_required
def get_my_licenses():
    """
    Récupère toutes les licences de l'utilisateur connecté.
    
    Returns:
        JSON: Liste des licences de l'utilisateur
    """
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'Utilisateur non authentifié'}), 401
        
        licenses = get_licenses_by_user(user_id)
        
        return jsonify({
            'success': True,
            'licenses': licenses,
            'count': len(licenses)
        }), 200
        
    except Exception as e:
        logger.error(f"Erreur get_my_licenses: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@vip_bp.route('/license-info/<code>', methods=['GET'])
@login_required
def get_license_info(code):
    """
    Récupère les informations d'une licence par son code.
    
    Args:
        code: Code de la licence
    
    Returns:
        JSON: Informations sur la licence
    """
    try:
        code_upper = code.strip().upper()
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'Utilisateur non authentifié'}), 401
        
        license_record = get_license_by_code(code_upper)
        
        if not license_record:
            return jsonify({
                'success': False,
                'error': 'Licence non trouvée'
            }), 404
        
        from handlers import is_super_admin
        if license_record.user_id != user_id and not is_super_admin(user_id):
            return jsonify({
                'success': False,
                'error': 'Accès non autorisé à cette licence'
            }), 403
        
        license_dict = license_record.to_dict()
        
        if license_record.user_id:
            user = User.query.get(license_record.user_id)
            if user:
                license_dict['user_name'] = user.name or user.username
                license_dict['user_email'] = user.custom_email or user.email
        
        return jsonify({
            'success': True,
            'license': license_dict
        }), 200
        
    except Exception as e:
        logger.error(f"Erreur get_license_info: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES ADMIN (pour la gestion des codes VIP)
# ============================================================

def generate_random_code(prefix: str = "VIP", length: int = 12) -> str:
    """Génère un code aléatoire."""
    chars = string.ascii_uppercase + string.digits
    random_part = ''.join(secrets.choice(chars) for _ in range(length))
    return f"{prefix}-{random_part[:4]}-{random_part[4:8]}-{random_part[8:12]}"


# ============================================================
# ROUTES ADMIN LICENCES (via le blueprint VIP)
# ============================================================

@vip_bp.route('/admin/licenses/generate', methods=['POST'])
@login_required
def admin_generate_licenses():
    """
    Génère des licences (version admin via le blueprint VIP).
    Accessible uniquement aux Super Admins.
    """
    try:
        from handlers import is_super_admin
        user_id = session.get('user_id')
        
        if not is_super_admin(user_id):
            return jsonify({
                'success': False,
                'error': 'Accès réservé aux Super Administrateurs'
            }), 403
        
        data = request.get_json() or {}
        count = data.get('count', 500)
        assigned_plan = data.get('assigned_plan')
        
        if count > 10000:
            return jsonify({
                'success': False,
                'error': 'Le nombre maximum est de 10000 licences par lot'
            }), 400
        
        from license_handlers import create_licenses_batch
        result = create_licenses_batch(count, assigned_plan)
        
        return jsonify(result), 200 if result['success'] else 500
        
    except Exception as e:
        logger.error(f"Erreur admin_generate_licenses: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

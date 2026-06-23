"""
Handlers pour la gestion des paiements Stripe.
Version compatible avec stripe 5.5.0 - COMPLÈTE ET FONCTIONNELLE
AVEC SUPPORT VIP CODES
AVEC SUPPORT DE L'ASSIGNATION DES CODES VIP À UN EMAIL UTILISATEUR.
"""

import os
import logging
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple, Any
from flask import current_app

from models import db, User, Subscription, VipCode

logger = logging.getLogger(__name__)

# ============================================================
# IMPORTATION ET INITIALISATION DE STRIPE
# ============================================================

stripe = None

def init_stripe():
    """Initialise Stripe avec la clé API."""
    global stripe
    
    if stripe is not None:
        return stripe
    
    try:
        import stripe as stripe_module
        
        api_key = os.environ.get('STRIPE_SECRET_KEY')
        if api_key:
            stripe_module.api_key = api_key
            logger.info(f"✅ Stripe initialisé avec succès (clé: {api_key[:15]}...)")
            stripe = stripe_module
            return stripe
        else:
            logger.error("❌ STRIPE_SECRET_KEY non configurée")
            return None
            
    except ImportError as e:
        logger.error(f"❌ Impossible d'importer Stripe: {e}")
        return None


# ============================================================
# CONFIGURATION DES PLANS
# ============================================================

PLAN_FORGE_CREDITS = {
    'free_tier': 10,
    'solo_web': 100,
    'pro_web': 500,
    'api_dev': 2000,
    'api_scale': 10000,
    # Plans VIP
    'vip_solo': 500,
    'vip_pro': 2000,
    'vip_enterprise': 10000,
}

PLAN_API_LIMITS = {
    'free_tier': 0,
    'solo_web': 0,
    'pro_web': 0,
    'api_dev': 100,
    'api_scale': 500,
    'vip_solo': 50,
    'vip_pro': 200,
    'vip_enterprise': 1000,
}

PLAN_AMOUNTS = {
    'solo_web': 2999,
    'pro_web': 7999,
    'api_dev': 19999,
    'api_scale': 49999,
    # Plans VIP (prix spéciaux)
    'vip_solo': 0,
    'vip_pro': 0,
    'vip_enterprise': 0,
}

PLAN_NAMES = {
    'solo_web': 'Solo Web',
    'pro_web': 'Pro Web',
    'api_dev': 'API Developer',
    'api_scale': 'API Scale',
    'vip_solo': 'VIP Solo',
    'vip_pro': 'VIP Pro',
    'vip_enterprise': 'VIP Enterprise',
}


# ============================================================
# GESTION DES CLIENTS STRIPE
# ============================================================

def get_or_create_stripe_customer(user_id: int) -> Optional[str]:
    """Récupère ou crée un client Stripe."""
    try:
        stripe_client = init_stripe()
        if not stripe_client:
            logger.error("Stripe non disponible")
            return None
        
        user = User.query.get(user_id)
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé")
            return None
        
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if subscription and subscription.stripe_customer_id:
            logger.info(f"Client Stripe existant: {subscription.stripe_customer_id}")
            return subscription.stripe_customer_id
        
        customer_email = user.email or user.custom_email or f"user_{user_id}@mindusforge.com"
        if customer_email and '@users.noreply.github.com' in customer_email:
            customer_email = f"user_{user_id}@mindusforge.com"
        
        customer_data = {
            'email': customer_email,
            'metadata': {
                'user_id': user_id,
                'platform': user.platform or 'unknown'
            }
        }
        
        if user.name:
            customer_data['name'] = user.name
        
        logger.info(f"Création client Stripe pour user {user_id}")
        customer = stripe_client.Customer.create(**customer_data)
        
        if not subscription:
            subscription = Subscription(user_id=user_id)
            db.session.add(subscription)
        
        subscription.stripe_customer_id = customer.id
        db.session.commit()
        
        logger.info(f"✅ Client Stripe créé: {customer.id}")
        return customer.id
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur création client Stripe: {str(e)}")
        return None


def get_stripe_customer_id(user_id: int) -> Optional[str]:
    """Récupère l'ID du client Stripe."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if subscription and subscription.stripe_customer_id:
            return subscription.stripe_customer_id
        return None
    except Exception as e:
        logger.error(f"Erreur récupération customer ID: {str(e)}")
        return None


# ============================================================
# SESSIONS DE PAIEMENT
# ============================================================

def create_checkout_session(
    user_id: int,
    plan_type: str,
    success_url: str,
    cancel_url: str
) -> Optional[Dict[str, Any]]:
    """Crée une session de paiement Stripe Checkout."""
    try:
        stripe_client = init_stripe()
        if not stripe_client:
            logger.error("Stripe non disponible")
            return None
        
        if plan_type not in PLAN_AMOUNTS:
            logger.error(f"Plan invalide: {plan_type}")
            return None
        
        # Les plans VIP sont gratuits (code secret)
        if plan_type.startswith('vip_'):
            return {
                'session_id': 'vip_free',
                'url': None,
                'is_vip': True
            }
        
        customer_id = get_or_create_stripe_customer(user_id)
        if not customer_id:
            logger.error("Impossible de créer/récupérer le client Stripe")
            return None
        
        amount = PLAN_AMOUNTS[plan_type]
        plan_name = PLAN_NAMES[plan_type]
        
        checkout_session = stripe_client.checkout.Session.create(
            customer=customer_id,
            payment_method_types=['card'],
            line_items=[{
                'price_data': {
                    'currency': 'eur',
                    'product_data': {
                        'name': f'Mindus Forge - {plan_name}',
                        'description': f'Abonnement mensuel au plan {plan_name}',
                    },
                    'unit_amount': amount,
                    'recurring': {
                        'interval': 'month',
                    },
                },
                'quantity': 1,
            }],
            mode='subscription',
            success_url=success_url,
            cancel_url=cancel_url,
            metadata={
                'user_id': user_id,
                'plan_type': plan_type
            }
        )
        
        logger.info(f"✅ Session Checkout créée: {checkout_session.id}")
        
        return {
            'session_id': checkout_session.id,
            'url': checkout_session.url,
            'is_vip': False
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur création session Checkout: {str(e)}")
        return None


def create_payment_intent(user_id: int, plan_type: str, email: str = None, name: str = None) -> Optional[Dict[str, Any]]:
    """Crée un Payment Intent pour paiement direct."""
    try:
        stripe_client = init_stripe()
        if not stripe_client:
            return None
        
        if plan_type not in PLAN_AMOUNTS:
            return None
        
        # Les plans VIP sont gratuits
        if plan_type.startswith('vip_'):
            return {
                'client_secret': 'vip_free',
                'payment_intent_id': 'vip_free',
                'amount': 0,
                'is_vip': True
            }
        
        customer_id = get_or_create_stripe_customer(user_id)
        if not customer_id:
            return None
        
        amount = PLAN_AMOUNTS[plan_type]
        plan_name = PLAN_NAMES[plan_type]
        
        intent = stripe_client.PaymentIntent.create(
            amount=amount,
            currency='eur',
            customer=customer_id,
            metadata={
                'user_id': user_id,
                'plan_type': plan_type,
                'plan_name': plan_name
            },
            receipt_email=email,
            description=f'Mindus Forge - {plan_name} Subscription'
        )
        
        logger.info(f"✅ Payment Intent créé: {intent.id}")
        
        return {
            'client_secret': intent.client_secret,
            'payment_intent_id': intent.id,
            'amount': amount,
            'is_vip': False
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur création Payment Intent: {str(e)}")
        return None


# ============================================================
# PORTAIL CLIENT
# ============================================================

def get_billing_portal_url(user_id: int, return_url: str) -> Optional[str]:
    """Génère l'URL du portail client Stripe."""
    try:
        stripe_client = init_stripe()
        if not stripe_client:
            return None
        
        customer_id = get_stripe_customer_id(user_id)
        if not customer_id:
            logger.error(f"Aucun client Stripe pour user {user_id}")
            return None
        
        portal_session = stripe_client.billing_portal.Session.create(
            customer=customer_id,
            return_url=return_url,
        )
        
        logger.info(f"✅ Portail client créé pour user {user_id}")
        return portal_session.url
        
    except Exception as e:
        logger.error(f"❌ Erreur création portail client: {str(e)}")
        return None


# ============================================================
# GESTION DES ABONNEMENTS
# ============================================================

def activate_subscription(
    user_id: int,
    stripe_subscription_id: str,
    plan_type: str,
    current_period_start: datetime,
    current_period_end: datetime
) -> bool:
    """Active un abonnement pour un utilisateur."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            subscription = Subscription(user_id=user_id)
            db.session.add(subscription)
        
        old_plan = subscription.plan_type
        old_credits = subscription.forge_credits
        
        subscription.stripe_subscription_id = stripe_subscription_id
        subscription.plan_type = plan_type
        subscription.plan_status = 'active'
        subscription.current_period_start = current_period_start
        subscription.current_period_end = current_period_end
        subscription.canceled_at = None
        
        new_credits = PLAN_FORGE_CREDITS.get(plan_type, 100)
        subscription.forge_credits = new_credits
        subscription.api_calls_count = 0
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(f"✅ Abonnement activé: {old_plan} -> {plan_type}, crédits: {old_credits} -> {new_credits}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur activation abonnement: {str(e)}")
        return False


def renew_subscription_monthly(user_id: int) -> bool:
    """Renouvelle l'abonnement mensuel."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            logger.error(f"Aucun abonnement pour user {user_id}")
            return False
        
        if subscription.plan_type == 'free_tier':
            return True
        
        # Pour les plans VIP, on conserve les mêmes crédits
        if subscription.plan_type.startswith('vip_'):
            monthly_credits = PLAN_FORGE_CREDITS.get(subscription.plan_type, 100)
            subscription.forge_credits = monthly_credits
            subscription.updated_at = datetime.utcnow()
            db.session.commit()
            logger.info(f"🔄 Renouvellement VIP: +{monthly_credits} crédits")
            return True
        
        monthly_credits = PLAN_FORGE_CREDITS.get(subscription.plan_type, 100)
        subscription.forge_credits = monthly_credits
        subscription.api_calls_count = 0
        subscription.plan_status = 'active'
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(f"🔄 Renouvellement mensuel: +{monthly_credits} crédits")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur renouvellement: {str(e)}")
        return False


def cancel_subscription(user_id: int) -> bool:
    """Annule l'abonnement d'un utilisateur."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            return False
        
        old_plan = subscription.plan_type
        old_status = subscription.plan_status
        
        subscription.plan_type = 'free_tier'
        subscription.plan_status = 'canceled'
        subscription.forge_credits = PLAN_FORGE_CREDITS.get('free_tier', 10)
        subscription.api_calls_count = 0
        subscription.canceled_at = datetime.utcnow()
        subscription.stripe_subscription_id = None
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(f"❌ Abonnement annulé: {old_plan} ({old_status}) -> free_tier")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur annulation: {str(e)}")
        return False


def handle_payment_failure(user_id: int, failure_reason: str = 'past_due') -> bool:
    """Gère un échec de paiement."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            return False
        
        old_status = subscription.plan_status
        subscription.plan_status = failure_reason
        subscription.forge_credits = 0
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.warning(f"⚠️ Échec paiement: {old_status} -> {failure_reason}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur gestion échec: {str(e)}")
        return False


# ============================================================
# INFORMATIONS ABONNEMENT
# ============================================================

def get_subscription_info(user_id: int) -> Optional[Dict[str, Any]]:
    """Récupère les informations d'abonnement."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            subscription = Subscription(
                user_id=user_id,
                plan_type='free_tier',
                plan_status='active',
                forge_credits=PLAN_FORGE_CREDITS.get('free_tier', 10)
            )
            db.session.add(subscription)
            db.session.commit()
            logger.info(f"📋 Abonnement gratuit créé pour user {user_id}")
        
        result = subscription.to_dict()
        
        # Ajouter des informations supplémentaires pour les plans VIP
        if subscription.plan_type.startswith('vip_'):
            result['is_vip'] = True
            result['vip_activated_at'] = subscription.vip_activated_at.isoformat() if subscription.vip_activated_at else None
        else:
            result['is_vip'] = False
        
        return result
        
    except Exception as e:
        logger.error(f"❌ Erreur récupération abonnement: {str(e)}")
        return None


def get_user_credits(user_id: int) -> int:
    """Récupère le nombre de crédits restants."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if not subscription:
            return 10
        return subscription.forge_credits
    except Exception as e:
        logger.error(f"Erreur récupération crédits: {str(e)}")
        return 0


# ============================================================
# VÉRIFICATION D'ACCÈS
# ============================================================

def has_access_to_forge(user_id: int) -> bool:
    """Vérifie si l'utilisateur a des crédits Forge."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            subscription = Subscription(
                user_id=user_id,
                plan_type='free_tier',
                plan_status='active',
                forge_credits=PLAN_FORGE_CREDITS.get('free_tier', 10)
            )
            db.session.add(subscription)
            db.session.commit()
        
        return subscription.forge_credits > 0 and subscription.is_in_good_standing()
        
    except Exception as e:
        logger.error(f"Erreur vérification Forge: {str(e)}")
        return False


def has_access_to_api(user_id: int) -> bool:
    """Vérifie si l'utilisateur a accès à l'API."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            return False
        
        api_plans = ['api_dev', 'api_scale', 'vip_pro', 'vip_enterprise']
        
        if subscription.plan_type not in api_plans:
            return False
        
        if not subscription.is_in_good_standing():
            return False
        
        plan_limit = PLAN_API_LIMITS.get(subscription.plan_type, 0)
        return subscription.api_calls_count < plan_limit
        
    except Exception as e:
        logger.error(f"Erreur vérification API: {str(e)}")
        return False


def use_forge_credit(user_id: int) -> bool:
    """Utilise un crédit Forge."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            return False
        
        if not subscription.is_in_good_standing():
            logger.warning(f"User {user_id} en défaut de paiement")
            return False
        
        if subscription.forge_credits <= 0:
            logger.warning(f"User {user_id} n'a plus de crédits")
            return False
        
        subscription.forge_credits -= 1
        subscription.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"💳 Crédit utilisé, restant: {subscription.forge_credits}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur utilisation crédit: {str(e)}")
        return False


def increment_api_calls_count(user_id: int) -> bool:
    """Incrémente le compteur d'appels API."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            return False
        
        if not subscription.is_in_good_standing():
            return False
        
        plan_limit = PLAN_API_LIMITS.get(subscription.plan_type, 0)
        
        if plan_limit == 0:
            return False
        
        if subscription.api_calls_count >= plan_limit:
            return False
        
        subscription.api_calls_count += 1
        subscription.updated_at = datetime.utcnow()
        db.session.commit()
        
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur incrémentation API: {str(e)}")
        return False


# ============================================================
# GESTION DES CODES VIP AVEC ASSIGNED_EMAIL
# ============================================================

def generate_vip_code(prefix: str = "VIP", length: int = 12) -> str:
    """Génère un code VIP aléatoire."""
    import secrets
    import string
    chars = string.ascii_uppercase + string.digits
    random_part = ''.join(secrets.choice(chars) for _ in range(length))
    return f"{prefix}-{random_part[:4]}-{random_part[4:8]}-{random_part[8:12]}"


def create_vip_code(
    plan_type: str, 
    max_uses: int = 1, 
    expires_days: int = 30,
    assigned_email: str = None
) -> Optional[Dict]:
    """
    Crée un nouveau code VIP (fonction admin).
    
    Args:
        plan_type: Type de plan VIP ('vip_solo', 'vip_pro', 'vip_enterprise')
        max_uses: Nombre maximum d'utilisations (défaut: 1)
        expires_days: Nombre de jours avant expiration (défaut: 30)
        assigned_email: Email de l'utilisateur assigné (optionnel)
    
    Returns:
        Dictionnaire avec les informations du code ou None
    """
    try:
        code = generate_vip_code()
        expires_at = datetime.utcnow() + timedelta(days=expires_days) if expires_days else None
        
        vip_code = VipCode(
            code=code,
            plan_type=plan_type,
            max_uses=max_uses,
            expires_at=expires_at,
            assigned_email=assigned_email  # NOUVEAU: stockage de l'email assigné
        )
        db.session.add(vip_code)
        db.session.commit()
        
        logger.info(f"✅ Code VIP créé: {code} (plan: {plan_type}, assigné à: {assigned_email or 'aucun'})")
        
        return {
            'code': code,
            'plan_type': plan_type,
            'max_uses': max_uses,
            'expires_at': expires_at.isoformat() if expires_at else None,
            'assigned_email': assigned_email  # NOUVEAU: retourné dans la réponse
        }
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur création code VIP: {e}")
        return None


def verify_vip_code(code: str, user_email: str = None) -> Tuple[bool, Optional[Dict], str]:
    """
    Vérifie si un code VIP est valide.
    Vérifie également si le code est assigné à l'utilisateur.
    
    Args:
        code: Le code VIP à vérifier
        user_email: Email de l'utilisateur connecté (pour vérifier l'assignation)
    
    Returns:
        Tuple (is_valid, info_dict, message)
    """
    try:
        code_upper = code.strip().upper()
        vip_code = VipCode.query.filter_by(code=code_upper).first()
        
        if not vip_code:
            return False, None, "Invalid VIP code"
        
        if vip_code.is_expired():
            return False, None, "VIP code has expired"
        
        if vip_code.used_count >= vip_code.max_uses:
            return False, None, "VIP code has already been used"
        
        # ============================================================
        # VÉRIFIER L'ASSIGNATION À UN EMAIL SPÉCIFIQUE
        # ============================================================
        if vip_code.assigned_email:
            if not user_email:
                return False, None, "This code is assigned to a specific user. Please log in."
            
            if vip_code.assigned_email.lower() != user_email.lower():
                return False, None, f"This code is assigned to {vip_code.assigned_email}"
        
        return True, {
            'plan_type': vip_code.plan_type,
            'max_uses': vip_code.max_uses,
            'used_count': vip_code.used_count,
            'expires_at': vip_code.expires_at.isoformat() if vip_code.expires_at else None,
            'assigned_email': vip_code.assigned_email,
            'is_restricted': vip_code.assigned_email is not None
        }, "Code verified"
        
    except Exception as e:
        logger.error(f"❌ Erreur vérification code VIP: {e}")
        return False, None, str(e)


def activate_vip_plan(user_id: int, code: str, selected_plan: str) -> Tuple[bool, str, Optional[Dict]]:
    """
    Active un plan VIP pour un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
        code: Code VIP
        selected_plan: Plan sélectionné
    
    Returns:
        Tuple (success, message, info_dict)
    """
    try:
        # Récupérer l'utilisateur pour son email
        user = User.query.get(user_id)
        if not user:
            return False, "User not found", None
        
        user_email = user.custom_email or user.email
        
        code_upper = code.strip().upper()
        vip_code = VipCode.query.filter_by(code=code_upper).first()
        
        if not vip_code:
            return False, "Invalid VIP code", None
        
        if vip_code.is_expired():
            return False, "VIP code has expired", None
        
        if vip_code.used_count >= vip_code.max_uses:
            return False, "VIP code has already been used", None
        
        # ============================================================
        # VÉRIFIER L'ASSIGNATION À L'EMAIL DE L'UTILISATEUR
        # ============================================================
        if vip_code.assigned_email:
            if not user_email:
                return False, "This code is assigned to a specific user. Please set your email first.", None
            
            if vip_code.assigned_email.lower() != user_email.lower():
                return False, f"This code is assigned to {vip_code.assigned_email}", None
        
        if vip_code.plan_type != selected_plan:
            return False, f"This code is for {vip_code.plan_type} plan, not {selected_plan}", None
        
        # Crédits selon le plan
        credits = PLAN_FORGE_CREDITS.get(selected_plan, 100)
        
        # Mettre à jour ou créer l'abonnement
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if subscription:
            old_plan = subscription.plan_type
            subscription.plan_type = selected_plan
            subscription.plan_status = 'active'
            subscription.forge_credits = credits
            subscription.vip_activated_at = datetime.utcnow()
            subscription.updated_at = datetime.utcnow()
            logger.info(f"✅ VIP upgrade: user {user_id} from {old_plan} to {selected_plan}")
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
            logger.info(f"✅ VIP subscription created for user {user_id}: {selected_plan}")
        
        # Incrémenter le compteur d'utilisation du code
        vip_code.used_count += 1
        vip_code.last_used_at = datetime.utcnow()
        vip_code.last_used_by = user_id
        
        db.session.commit()
        
        return True, f"VIP {selected_plan} plan activated successfully!", {
            'plan_type': selected_plan,
            'credits': credits,
            'vip_activated_at': subscription.vip_activated_at.isoformat() if subscription.vip_activated_at else None,
            'assigned_email': vip_code.assigned_email
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur activation VIP: {e}")
        return False, str(e), None


# ============================================================
# WEBHOOKS
# ============================================================

def handle_stripe_webhook(payload: bytes, sig_header: str, webhook_secret: str) -> Tuple[bool, str]:
    """Gère les webhooks Stripe."""
    try:
        stripe_client = init_stripe()
        if not stripe_client:
            return False, "Stripe not available"
        
        try:
            event = stripe_client.Webhook.construct_event(
                payload, sig_header, webhook_secret
            )
        except ValueError as e:
            logger.error(f"Payload invalide: {e}")
            return False, "Invalid payload"
        except Exception as e:
            logger.error(f"Erreur signature: {e}")
            return False, "Signature verification failed"
        
        event_type = event['type']
        event_data = event['data']['object']
        
        logger.info(f"📨 Webhook reçu: {event_type}")
        
        if event_type == 'checkout.session.completed':
            user_id = int(event_data.get('metadata', {}).get('user_id', 0))
            plan_type = event_data.get('metadata', {}).get('plan_type', 'solo_web')
            subscription_id = event_data.get('subscription')
            
            if user_id and subscription_id:
                stripe_sub = stripe_client.Subscription.retrieve(subscription_id)
                
                current_period_start = datetime.fromtimestamp(stripe_sub['current_period_start'])
                current_period_end = datetime.fromtimestamp(stripe_sub['current_period_end'])
                
                activate_subscription(
                    user_id=user_id,
                    stripe_subscription_id=subscription_id,
                    plan_type=plan_type,
                    current_period_start=current_period_start,
                    current_period_end=current_period_end
                )
        
        elif event_type == 'invoice.paid':
            subscription_id = event_data.get('subscription')
            
            if subscription_id:
                subscription = Subscription.query.filter_by(stripe_subscription_id=subscription_id).first()
                if subscription:
                    renew_subscription_monthly(subscription.user_id)
        
        elif event_type == 'invoice.payment_failed':
            subscription_id = event_data.get('subscription')
            
            if subscription_id:
                subscription = Subscription.query.filter_by(stripe_subscription_id=subscription_id).first()
                if subscription:
                    handle_payment_failure(subscription.user_id, 'past_due')
        
        elif event_type == 'customer.subscription.deleted':
            subscription_id = event_data.get('id')
            
            if subscription_id:
                db_subscription = Subscription.query.filter_by(stripe_subscription_id=subscription_id).first()
                if db_subscription:
                    cancel_subscription(db_subscription.user_id)
        
        return True, f"Webhook {event_type} traité"
        
    except Exception as e:
        logger.error(f"❌ Erreur webhook: {str(e)}")
        return False, str(e)


# ============================================================
# FONCTIONS DE TEST
# ============================================================

def test_stripe_connection() -> bool:
    """Teste la connexion à Stripe."""
    try:
        stripe_client = init_stripe()
        if not stripe_client:
            print("❌ Stripe non disponible")
            return False
        
        balance = stripe_client.Balance.retrieve()
        print(f"✅ Connexion Stripe réussie!")
        return True
        
    except Exception as e:
        print(f"❌ Erreur connexion Stripe: {e}")
        return False


# ============================================================
# FONCTIONS ADMIN POUR CODES VIP
# ============================================================

def get_all_vip_codes() -> list:
    """Récupère tous les codes VIP (fonction admin)."""
    try:
        codes = VipCode.query.order_by(VipCode.created_at.desc()).all()
        return [c.to_dict() for c in codes]
    except Exception as e:
        logger.error(f"Erreur récupération codes VIP: {e}")
        return []


def get_vip_codes_by_email(email: str) -> list:
    """
    Récupère tous les codes VIP assignés à un email spécifique.
    """
    try:
        email_lower = email.lower().strip()
        codes = VipCode.query.filter(
            db.func.lower(VipCode.assigned_email) == email_lower
        ).order_by(VipCode.created_at.desc()).all()
        return [c.to_dict() for c in codes]
    except Exception as e:
        logger.error(f"Erreur récupération codes VIP par email: {e}")
        return []


def delete_vip_code(code_id: int) -> bool:
    """Supprime un code VIP (fonction admin)."""
    try:
        vip_code = VipCode.query.get(code_id)
        if vip_code:
            db.session.delete(vip_code)
            db.session.commit()
            return True
        return False
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur suppression code VIP: {e}")
        return False

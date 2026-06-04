"""
Handlers pour la gestion des paiements Stripe.
Logique métier: création de sessions checkout, webhooks, gestion des abonnements.
CORRECTION MAJEURE: Initialisation correcte de Stripe avec gestion d'erreur.
"""

import os
import logging
from datetime import datetime
from typing import Dict, Optional, Tuple, Any
from flask import current_app

from models import db, User, Subscription

logger = logging.getLogger(__name__)

# ============================================================
# IMPORTATION ET INITIALISATION DE STRIPE
# ============================================================

# Variable globale pour Stripe
_stripe_module = None

def get_stripe():
    """
    Importe et initialise Stripe au moment de l'appel.
    Évite les problèmes d'importation circulaire.
    """
    global _stripe_module
    
    if _stripe_module is not None:
        return _stripe_module
    
    try:
        import stripe as stripe_module
        
        # Définir la clé API
        api_key = os.environ.get('STRIPE_SECRET_KEY')
        if api_key:
            stripe_module.api_key = api_key
            logger.info(f"✅ Stripe initialisé avec succès (clé: {api_key[:12]}...)")
        else:
            logger.error("❌ STRIPE_SECRET_KEY non configurée dans les variables d'environnement")
            return None
        
        _stripe_module = stripe_module
        return _stripe_module
        
    except ImportError as e:
        logger.error(f"❌ Impossible d'importer Stripe: {e}")
        return None
    except Exception as e:
        logger.error(f"❌ Erreur lors de l'initialisation de Stripe: {e}")
        return None


# ============================================================
# CONFIGURATION DES PLANS ET PRIX
# ============================================================

PLAN_FORGE_CREDITS = {
    'free_tier': 1,
    'solo_web': 100,
    'pro_web': 500,
    'api_dev': 2000,
    'api_scale': 10000,
}

PLAN_API_LIMITS = {
    'free_tier': 0,
    'solo_web': 0,
    'pro_web': 0,
    'api_dev': 100,
    'api_scale': 500,
}

PLAN_AMOUNTS = {
    'solo_web': 2999,   # 29.99 EUR
    'pro_web': 7999,    # 79.99 EUR
    'api_dev': 19999,   # 199.99 EUR
    'api_scale': 49999, # 499.99 EUR
}

PLAN_NAMES = {
    'solo_web': 'Solo Web',
    'pro_web': 'Pro Web',
    'api_dev': 'API Developer',
    'api_scale': 'API Scale'
}


def get_or_create_stripe_customer(user_id: int) -> Optional[str]:
    """
    Récupère ou crée un client Stripe pour l'utilisateur.
    """
    try:
        stripe_client = get_stripe()
        if not stripe_client:
            logger.error("Stripe non disponible")
            return None
        
        # Vérifier que la clé API est configurée
        if not stripe_client.api_key:
            logger.error("STRIPE_SECRET_KEY non configurée")
            return None
        
        user = User.query.get(user_id)
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé")
            return None
        
        # Vérifier si un client Stripe existe déjà
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if subscription and subscription.stripe_customer_id:
            logger.info(f"Client Stripe existant pour user {user_id}")
            return subscription.stripe_customer_id
        
        # Préparer les données du client
        customer_email = user.email or user.custom_email or f"user_{user_id}@mindusforge.com"
        
        # Éviter les emails noreply GitHub
        if customer_email and '@users.noreply.github.com' in customer_email:
            customer_email = f"user_{user_id}@mindusforge.com"
        
        customer_data = {
            'email': customer_email,
            'metadata': {
                'user_id': user_id,
                'platform': user.platform or 'unknown',
                'username': user.username or ''
            }
        }
        
        if user.name:
            customer_data['name'] = user.name
        
        logger.info(f"Création client Stripe pour user {user_id} avec email {customer_email}")
        
        # Créer le client Stripe
        customer = stripe_client.Customer.create(**customer_data)
        
        if not subscription:
            subscription = Subscription(user_id=user_id)
            db.session.add(subscription)
        
        subscription.stripe_customer_id = customer.id
        db.session.commit()
        
        logger.info(f"✅ Client Stripe créé pour user {user_id}: {customer.id}")
        return customer.id
        
    except stripe_client.error.AuthenticationError as e:
        logger.error(f"❌ Erreur d'authentification Stripe: {e}")
        logger.error("   Vérifiez que votre STRIPE_SECRET_KEY est correcte")
        return None
    except stripe_client.error.APIConnectionError as e:
        logger.error(f"❌ Erreur de connexion à Stripe: {e}")
        return None
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur création client Stripe: {str(e)}")
        import traceback
        traceback.print_exc()
        return None


def create_checkout_session(
    user_id: int,
    plan_type: str,
    success_url: str,
    cancel_url: str
) -> Optional[Dict[str, Any]]:
    """
    Crée une session de paiement Stripe Checkout.
    
    Args:
        user_id: ID de l'utilisateur
        plan_type: Type de plan ('solo_web', 'pro_web', 'api_dev', 'api_scale')
        success_url: URL de redirection en cas de succès
        cancel_url: URL de redirection en cas d'annulation
    
    Returns:
        Dictionnaire contenant l'URL de la session et l'ID de session
    """
    try:
        stripe_client = get_stripe()
        if not stripe_client:
            logger.error("Stripe non disponible")
            return None
        
        if not stripe_client.api_key:
            logger.error("STRIPE_SECRET_KEY non configurée")
            return None
        
        if plan_type not in PLAN_AMOUNTS:
            logger.error(f"Plan invalide: {plan_type}")
            return None
        
        customer_id = get_or_create_stripe_customer(user_id)
        if not customer_id:
            logger.error(f"Impossible de créer/récupérer le client Stripe")
            return None
        
        amount = PLAN_AMOUNTS[plan_type]
        plan_name = PLAN_NAMES[plan_type]
        
        logger.info(f"Création session Checkout: user={user_id}, plan={plan_type}, amount={amount/100}€")
        
        # Créer la session Checkout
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
                'user_id': str(user_id),
                'plan_type': plan_type,
                'plan_name': plan_name
            }
        )
        
        logger.info(f"✅ Session Checkout créée: {checkout_session.id}")
        
        return {
            'session_id': checkout_session.id,
            'url': checkout_session.url
        }
        
    except stripe_client.error.AuthenticationError as e:
        logger.error(f"❌ Erreur d'authentification Stripe: {e}")
        return None
    except stripe_client.error.InvalidRequestError as e:
        logger.error(f"❌ Requête invalide Stripe: {e}")
        return None
    except Exception as e:
        logger.error(f"❌ Erreur création session Checkout: {str(e)}")
        import traceback
        traceback.print_exc()
        return None


def get_billing_portal_url(user_id: int, return_url: str) -> Optional[str]:
    """Génère l'URL du portail client Stripe."""
    try:
        stripe_client = get_stripe()
        if not stripe_client:
            return None
        
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription or not subscription.stripe_customer_id:
            logger.error(f"Aucun client Stripe trouvé pour user {user_id}")
            return None
        
        portal_session = stripe_client.billing_portal.Session.create(
            customer=subscription.stripe_customer_id,
            return_url=return_url,
        )
        
        logger.info(f"Portail client créé pour user {user_id}")
        return portal_session.url
        
    except Exception as e:
        logger.error(f"Erreur création portail client: {str(e)}")
        return None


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
        
        logger.info(
            f"✅ Abonnement activé pour user {user_id}: "
            f"{old_plan} -> {plan_type}, crédits: {old_credits} -> {new_credits}"
        )
        
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur activation abonnement: {str(e)}")
        return False


def renew_subscription_monthly(user_id: int) -> bool:
    """Renouvelle l'abonnement mensuel."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            logger.error(f"Aucun abonnement trouvé pour user {user_id}")
            return False
        
        if subscription.plan_type == 'free_tier':
            return True
        
        monthly_credits = PLAN_FORGE_CREDITS.get(subscription.plan_type, 100)
        subscription.forge_credits = monthly_credits
        subscription.api_calls_count = 0
        subscription.plan_status = 'active'
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(f"🔄 Renouvellement mensuel user {user_id}: +{monthly_credits} crédits")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur renouvellement: {str(e)}")
        return False


def handle_payment_failure(user_id: int, failure_reason: str = 'payment_failed') -> bool:
    """Gère un échec de paiement."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            return False
        
        old_status = subscription.plan_status
        
        if failure_reason == 'past_due':
            subscription.plan_status = 'past_due'
        else:
            subscription.plan_status = 'unpaid'
        
        subscription.forge_credits = 0
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.warning(f"⚠️ ÉCHEC PAIEMENT user {user_id}: {old_status} -> {subscription.plan_status}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur gestion échec paiement: {str(e)}")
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
        subscription.forge_credits = PLAN_FORGE_CREDITS.get('free_tier', 1)
        subscription.api_calls_count = 0
        subscription.canceled_at = datetime.utcnow()
        subscription.stripe_subscription_id = None
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(f"❌ Abonnement annulé user {user_id}: {old_plan} ({old_status}) -> free_tier")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur annulation abonnement: {str(e)}")
        return False


def get_subscription_info(user_id: int) -> Optional[Dict[str, Any]]:
    """Récupère les informations d'abonnement."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            subscription = Subscription(
                user_id=user_id,
                plan_type='free_tier',
                plan_status='active',
                forge_credits=PLAN_FORGE_CREDITS.get('free_tier', 1)
            )
            db.session.add(subscription)
            db.session.commit()
            logger.info(f"📋 Abonnement gratuit créé pour user {user_id}")
        
        return subscription.to_dict()
        
    except Exception as e:
        logger.error(f"Erreur récupération abonnement: {str(e)}")
        return None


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
        
        logger.info(f"💳 Crédit utilisé user {user_id}, restant: {subscription.forge_credits}")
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


def has_access_to_forge(user_id: int) -> bool:
    """Vérifie si l'utilisateur a des crédits Forge."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            subscription = Subscription(
                user_id=user_id,
                plan_type='free_tier',
                plan_status='active',
                forge_credits=PLAN_FORGE_CREDITS.get('free_tier', 1)
            )
            db.session.add(subscription)
            db.session.commit()
        
        return subscription.has_forge_credits()
        
    except Exception as e:
        logger.error(f"Erreur vérification accès: {str(e)}")
        return False


def has_access_to_api(user_id: int) -> bool:
    """Vérifie si l'utilisateur a accès à l'API."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            subscription = Subscription(
                user_id=user_id,
                plan_type='free_tier',
                plan_status='active',
                forge_credits=PLAN_FORGE_CREDITS.get('free_tier', 1)
            )
            db.session.add(subscription)
            db.session.commit()
        
        api_plans = ['api_dev', 'api_scale']
        
        if subscription.plan_type not in api_plans:
            return False
        
        if not subscription.is_in_good_standing():
            return False
        
        plan_limit = PLAN_API_LIMITS.get(subscription.plan_type, 0)
        return subscription.api_calls_count < plan_limit
        
    except Exception as e:
        logger.error(f"Erreur vérification API: {str(e)}")
        return False


def handle_stripe_webhook(payload: bytes, sig_header: str, webhook_secret: str) -> Tuple[bool, str]:
    """Gère les webhooks Stripe."""
    try:
        stripe_client = get_stripe()
        if not stripe_client:
            return False, "Stripe not available"
        
        # Vérifier la signature
        try:
            event = stripe_client.Webhook.construct_event(
                payload, sig_header, webhook_secret
            )
        except ValueError as e:
            logger.error(f"Payload invalide: {e}")
            return False, "Invalid payload"
        except stripe_client.error.SignatureVerificationError as e:
            logger.error(f"Signature invalide: {e}")
            return False, "Invalid signature"
        
        event_type = event['type']
        event_data = event['data']['object']
        
        logger.info(f"📨 Webhook reçu: {event_type}")
        
        if event_type == 'checkout.session.completed':
            user_id = int(event_data.get('metadata', {}).get('user_id', 0))
            plan_type = event_data.get('metadata', {}).get('plan_type', 'solo_web')
            subscription_id = event_data.get('subscription')
            
            if user_id and subscription_id:
                # Récupérer les détails de l'abonnement Stripe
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
        logger.error(f"Erreur traitement webhook: {str(e)}")
        return False, str(e)


# ============================================================
# FONCTION DE TEST
# ============================================================

def test_stripe_connection() -> bool:
    """Teste la connexion à Stripe."""
    try:
        stripe_client = get_stripe()
        if not stripe_client:
            print("❌ Stripe non disponible")
            return False
        
        # Tester la connexion avec une requête simple
        balance = stripe_client.Balance.retrieve()
        print(f"✅ Connexion Stripe réussie! Balance disponible: {balance}")
        return True
        
    except Exception as e:
        print(f"❌ Erreur de connexion Stripe: {e}")
        return False

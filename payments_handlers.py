"""
Handlers pour la gestion des paiements Stripe.
Logique métier: création de sessions checkout, webhooks, gestion des abonnements.
Version complète avec gestion des défauts de paiement.
CORRECTION: Initialisation correcte du client Stripe.
"""

import os
import logging
import stripe
from datetime import datetime
from typing import Dict, Optional, Tuple, Any
from flask import current_app

from models import db, User, Subscription

logger = logging.getLogger(__name__)

# ============================================================
# INITIALISATION CORRIGÉE DE STRIPE
# ============================================================

def init_stripe() -> bool:
    """
    Initialise Stripe avec la clé API.
    Retourne True si la clé est configurée correctement.
    """
    stripe_api_key = os.environ.get('STRIPE_SECRET_KEY')
    if not stripe_api_key:
        logger.error("STRIPE_SECRET_KEY non configurée dans les variables d'environnement")
        return False
    
    stripe.api_key = stripe_api_key
    logger.info(f"Stripe initialisé (clé: {stripe_api_key[:8]}...)")
    return True


def get_stripe_client():
    """
    Retourne le module stripe initialisé.
    """
    if not stripe.api_key:
        init_stripe()
    return stripe


# Initialisation au chargement du module
init_stripe()


# ============================================================
# CONFIGURATION DES PLANS ET PRIX
# ============================================================

# Mapping des plans vers leurs Price IDs Stripe
# À configurer dans le Dashboard Stripe
PLAN_PRICE_IDS = {
    'solo_web': os.environ.get('STRIPE_PRICE_SOLO_WEB', 'price_solo_web'),
    'pro_web': os.environ.get('STRIPE_PRICE_PRO_WEB', 'price_pro_web'),
    'api_dev': os.environ.get('STRIPE_PRICE_API_DEV', 'price_api_dev'),
    'api_scale': os.environ.get('STRIPE_PRICE_API_SCALE', 'price_api_scale'),
}

# Prix en centimes pour les plans (fallback si Price IDs non configurés)
PLAN_AMOUNTS = {
    'solo_web': 2999,   # 29.99 EUR
    'pro_web': 7999,    # 79.99 EUR
    'api_dev': 19999,   # 199.99 EUR
    'api_scale': 49999, # 499.99 EUR
}

# Noms des plans pour affichage
PLAN_NAMES = {
    'solo_web': 'Solo Web',
    'pro_web': 'Pro Web', 
    'api_dev': 'API Developer',
    'api_scale': 'API Scale'
}

# Crédits Forge mensuels par plan
PLAN_FORGE_CREDITS = {
    'free_tier': 1,      # 1 crédit gratuit à vie
    'solo_web': 100,     # 100 générations/mois
    'pro_web': 500,      # 500 générations/mois
    'api_dev': 2000,     # 2000 générations/mois
    'api_scale': 10000,  # 10000 générations/mois
}

# Limitations des plans API
PLAN_API_LIMITS = {
    'free_tier': 0,      # Pas d'accès API
    'solo_web': 0,       # Pas d'accès API (interface web uniquement)
    'pro_web': 0,        # Pas d'accès API (interface web uniquement)
    'api_dev': 100,      # 100 appels API/mois
    'api_scale': 500,    # 500 appels API/mois
}


def get_or_create_stripe_customer(user_id: int) -> Optional[str]:
    """
    Récupère ou crée un client Stripe pour l'utilisateur.
    Retourne le stripe_customer_id.
    """
    try:
        # Vérifier que Stripe est initialisé
        if not stripe.api_key:
            if not init_stripe():
                logger.error("Impossible d'initialiser Stripe")
                return None
        
        # Récupérer l'utilisateur
        user = User.query.get(user_id)
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé")
            return None
        
        # Vérifier si un client Stripe existe déjà
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if subscription and subscription.stripe_customer_id:
            logger.info(f"Client Stripe existant pour user {user_id}: {subscription.stripe_customer_id}")
            return subscription.stripe_customer_id
        
        # Créer un nouveau client Stripe
        customer_data = {
            'email': user.email or f"user_{user_id}@mindusforge.com",
            'metadata': {
                'user_id': user_id,
                'platform': user.platform or 'unknown'
            }
        }
        
        if user.name:
            customer_data['name'] = user.name
        
        customer = stripe.Customer.create(**customer_data)
        
        # Sauvegarder l'ID dans la base
        if not subscription:
            subscription = Subscription(user_id=user_id)
            db.session.add(subscription)
        
        subscription.stripe_customer_id = customer.id
        db.session.commit()
        
        logger.info(f"Client Stripe créé pour user {user_id}: {customer.id}")
        return customer.id
        
    except stripe.error.AuthenticationError as e:
        logger.error(f"Erreur d'authentification Stripe: {e}. Vérifiez votre clé API.")
        return None
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur création client Stripe pour user {user_id}: {str(e)}")
        return None


def create_checkout_session(
    user_id: int,
    plan_type: str,
    success_url: str,
    cancel_url: str
) -> Optional[Dict[str, Any]]:
    """
    Crée une session de paiement Stripe Checkout pour un abonnement.
    """
    try:
        # Vérifier que Stripe est initialisé
        if not stripe.api_key:
            if not init_stripe():
                logger.error("Impossible d'initialiser Stripe")
                return None
        
        # Vérifier que le plan est valide
        if plan_type not in PLAN_PRICE_IDS and plan_type not in PLAN_AMOUNTS:
            logger.error(f"Plan invalide: {plan_type}")
            return None
        
        # Récupérer ou créer le client Stripe
        customer_id = get_or_create_stripe_customer(user_id)
        if not customer_id:
            logger.error(f"Impossible de créer/récupérer le client Stripe pour user {user_id}")
            return None
        
        # Configurer la ligne de paiement
        price_id = PLAN_PRICE_IDS.get(plan_type)
        
        line_items = []
        
        if price_id and price_id != f'price_{plan_type}':
            # Utiliser un Price ID préconfiguré
            line_items.append({
                'price': price_id,
                'quantity': 1,
            })
        else:
            # Fallback: créer un prix à la volée
            amount = PLAN_AMOUNTS.get(plan_type, 2999)
            plan_name = PLAN_NAMES.get(plan_type, plan_type)
            
            line_items.append({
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
            })
        
        # Créer la session Checkout
        checkout_session = stripe.checkout.Session.create(
            customer=customer_id,
            payment_method_types=['card'],
            line_items=line_items,
            mode='subscription',
            success_url=success_url,
            cancel_url=cancel_url,
            subscription_data={
                'metadata': {
                    'user_id': user_id,
                    'plan_type': plan_type
                }
            },
            metadata={
                'user_id': user_id,
                'plan_type': plan_type
            }
        )
        
        logger.info(f"Session Checkout créée pour user {user_id} plan {plan_type}: {checkout_session.id}")
        
        return {
            'session_id': checkout_session.id,
            'url': checkout_session.url
        }
        
    except stripe.error.AuthenticationError as e:
        logger.error(f"Erreur d'authentification Stripe: {e}")
        return None
    except Exception as e:
        logger.error(f"Erreur création session Checkout pour user {user_id}: {str(e)}")
        return None


def get_billing_portal_url(user_id: int, return_url: str) -> Optional[str]:
    """
    Génère l'URL du portail client Stripe pour la gestion de l'abonnement.
    """
    try:
        if not stripe.api_key:
            if not init_stripe():
                return None
        
        # Récupérer l'abonnement de l'utilisateur
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription or not subscription.stripe_customer_id:
            logger.error(f"Aucun client Stripe trouvé pour user {user_id}")
            return None
        
        portal_session = stripe.billing_portal.Session.create(
            customer=subscription.stripe_customer_id,
            return_url=return_url,
        )
        
        logger.info(f"Portail client créé pour user {user_id}")
        return portal_session.url
        
    except Exception as e:
        logger.error(f"Erreur création portail client pour user {user_id}: {str(e)}")
        return None


def activate_subscription(
    user_id: int,
    stripe_subscription_id: str,
    plan_type: str,
    current_period_start: datetime,
    current_period_end: datetime
) -> bool:
    """
    Active un abonnement pour un utilisateur.
    Met à jour la base de données et crédite les crédits Forge.
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            subscription = Subscription(user_id=user_id)
            db.session.add(subscription)
        
        # Ancien plan pour logging
        old_plan = subscription.plan_type
        old_credits = subscription.forge_credits
        
        # Mettre à jour l'abonnement
        subscription.stripe_subscription_id = stripe_subscription_id
        subscription.plan_type = plan_type
        subscription.plan_status = 'active'
        subscription.current_period_start = current_period_start
        subscription.current_period_end = current_period_end
        subscription.canceled_at = None
        
        # Crédits selon le plan
        new_credits = PLAN_FORGE_CREDITS.get(plan_type, 100)
        subscription.forge_credits = new_credits
        
        subscription.api_calls_count = 0
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(
            f"Abonnement activé pour user {user_id}: "
            f"{old_plan} -> {plan_type}, "
            f"crédits: {old_credits} -> {subscription.forge_credits}"
        )
        
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur activation abonnement pour user {user_id}: {str(e)}")
        return False


def renew_subscription_monthly(user_id: int) -> bool:
    """Renouvelle l'abonnement mensuel."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            logger.error(f"Aucun abonnement trouvé pour user {user_id}")
            return False
        
        # Ne renouveler que les plans payants actifs
        if subscription.plan_type == 'free_tier':
            return True
        
        # Réinitialiser les crédits selon le plan
        monthly_credits = PLAN_FORGE_CREDITS.get(subscription.plan_type, 100)
        subscription.forge_credits = monthly_credits
        subscription.api_calls_count = 0
        subscription.plan_status = 'active'
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(f"Renouvellement mensuel pour user {user_id}: +{monthly_credits} crédits")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur renouvellement abonnement pour user {user_id}: {str(e)}")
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
        
        logger.warning(
            f"⚠️ ÉCHEC DE PAIEMENT pour user {user_id}: "
            f"{old_status} -> {subscription.plan_status}"
        )
        
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur gestion échec paiement user {user_id}: {str(e)}")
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
        
        logger.info(f"Abonnement annulé pour user {user_id}: {old_plan} ({old_status}) -> free_tier")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur annulation abonnement user {user_id}: {str(e)}")
        return False


def get_subscription_info(user_id: int) -> Optional[Dict[str, Any]]:
    """Récupère les informations d'abonnement d'un utilisateur."""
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
            logger.info(f"Abonnement gratuit créé pour user {user_id}")
        
        return subscription.to_dict()
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur récupération info abonnement user {user_id}: {str(e)}")
        return None


def use_forge_credit(user_id: int) -> bool:
    """Utilise un crédit Forge pour un utilisateur."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            return False
        
        if not subscription.is_in_good_standing():
            logger.warning(f"Utilisateur {user_id} en défaut de paiement")
            return False
        
        if subscription.forge_credits <= 0:
            logger.warning(f"Utilisateur {user_id} n'a plus de crédits Forge")
            return False
        
        subscription.forge_credits -= 1
        subscription.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"Crédit Forge utilisé pour user {user_id}, restant: {subscription.forge_credits}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur utilisation crédit Forge user {user_id}: {str(e)}")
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
        logger.error(f"Erreur incrémentation API user {user_id}: {str(e)}")
        return False


def handle_stripe_webhook(payload: bytes, sig_header: str, webhook_secret: str) -> Tuple[bool, str]:
    """Gère les webhooks Stripe."""
    try:
        if not stripe.api_key:
            init_stripe()
        
        try:
            event = stripe.Webhook.construct_event(
                payload, sig_header, webhook_secret
            )
        except ValueError as e:
            logger.error(f"Payload invalide: {e}")
            return False, "Invalid payload"
        except stripe.error.SignatureVerificationError as e:
            logger.error(f"Signature invalide: {e}")
            return False, "Invalid signature"
        
        event_type = event['type']
        event_data = event['data']['object']
        
        logger.info(f"Webhook reçu: {event_type}")
        
        if event_type == 'checkout.session.completed':
            session_data = event_data
            user_id = int(session_data.get('metadata', {}).get('user_id', 0))
            plan_type = session_data.get('metadata', {}).get('plan_type', 'solo_web')
            subscription_id = session_data.get('subscription')
            
            if user_id and subscription_id:
                stripe_sub = stripe.Subscription.retrieve(subscription_id)
                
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
            invoice_data = event_data
            subscription_id = invoice_data.get('subscription')
            
            if subscription_id:
                subscription = Subscription.query.filter_by(stripe_subscription_id=subscription_id).first()
                if subscription:
                    renew_subscription_monthly(subscription.user_id)
        
        elif event_type == 'invoice.payment_failed':
            invoice_data = event_data
            subscription_id = invoice_data.get('subscription')
            
            if subscription_id:
                subscription = Subscription.query.filter_by(stripe_subscription_id=subscription_id).first()
                if subscription:
                    handle_payment_failure(subscription.user_id, 'past_due')
        
        elif event_type == 'customer.subscription.deleted':
            subscription_data = event_data
            subscription_id = subscription_data.get('id')
            
            if subscription_id:
                db_subscription = Subscription.query.filter_by(stripe_subscription_id=subscription_id).first()
                if db_subscription:
                    cancel_subscription(db_subscription.user_id)
        
        return True, f"Webhook {event_type} traité avec succès"
        
    except Exception as e:
        logger.error(f"Erreur traitement webhook: {str(e)}")
        return False, str(e)


def has_access_to_forge(user_id: int) -> bool:
    """Vérifie si l'utilisateur a le droit d'utiliser la fonction Forge."""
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
        logger.error(f"Erreur vérification accès Forge user {user_id}: {str(e)}")
        return False


def has_access_to_api(user_id: int) -> bool:
    """Vérifie si l'utilisateur a le droit d'utiliser l'API."""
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
        logger.error(f"Erreur vérification accès API user {user_id}: {str(e)}")
        return False

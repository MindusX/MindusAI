"""
Handlers pour la gestion des paiements Stripe.
Logique métier: création de sessions checkout, webhooks, gestion des abonnements.
Version complète avec gestion des défauts de paiement.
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

# Crédits Forge mensuels par plan
PLAN_FORGE_CREDITS = {
    'free_tier': 1,      # 1 crédit gratuit à vie
    'solo_web': 10,      # 10 générations/mois
    'pro_web': 50,       # 50 générations/mois
    'api_dev': 100,      # 100 appels API/mois
    'api_scale': 500,    # 500 appels API/mois
}

# Limitations des plans API
PLAN_API_LIMITS = {
    'free_tier': 0,      # Pas d'accès API
    'solo_web': 0,       # Pas d'accès API (interface web uniquement)
    'pro_web': 0,        # Pas d'accès API (interface web uniquement)
    'api_dev': 100,      # 100 appels API/mois
    'api_scale': 500,    # 500 appels API/mois
}


def get_stripe_client() -> stripe.StripeClient:
    """
    Initialise et retourne le client Stripe avec la clé API.
    Utilise la clé secrète depuis les variables d'environnement.
    """
    stripe_api_key = os.environ.get('STRIPE_SECRET_KEY')
    if not stripe_api_key:
        logger.error("STRIPE_SECRET_KEY non configurée dans les variables d'environnement")
        raise ValueError("Stripe secret key is not configured")
    
    stripe.api_key = stripe_api_key
    return stripe


def get_or_create_stripe_customer(user_id: int) -> Optional[str]:
    """
    Récupère ou crée un client Stripe pour l'utilisateur.
    Retourne le stripe_customer_id.
    """
    try:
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
        stripe_client = get_stripe_client()
        
        customer_data = {
            'email': user.email or f"user_{user_id}@mindusforge.com",
            'metadata': {
                'user_id': user_id,
                'platform': user.platform or 'unknown'
            }
        }
        
        if user.name:
            customer_data['name'] = user.name
        
        customer = stripe_client.Customer.create(**customer_data)
        
        # Sauvegarder l'ID dans la base
        if not subscription:
            subscription = Subscription(user_id=user_id)
            db.session.add(subscription)
        
        subscription.stripe_customer_id = customer.id
        db.session.commit()
        
        logger.info(f"Client Stripe créé pour user {user_id}: {customer.id}")
        return customer.id
        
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
    
    Args:
        user_id: ID de l'utilisateur
        plan_type: Type de plan ('solo_web', 'pro_web', 'api_dev', 'api_scale')
        success_url: URL de redirection en cas de succès
        cancel_url: URL de redirection en cas d'annulation
    
    Returns:
        Dictionnaire contenant l'URL de la session et l'ID de session
    """
    try:
        # Vérifier que le plan est valide
        if plan_type not in PLAN_PRICE_IDS:
            logger.error(f"Plan invalide: {plan_type}")
            return None
        
        price_id = PLAN_PRICE_IDS[plan_type]
        
        # Récupérer ou créer le client Stripe
        customer_id = get_or_create_stripe_customer(user_id)
        if not customer_id:
            logger.error(f"Impossible de créer/récupérer le client Stripe pour user {user_id}")
            return None
        
        stripe_client = get_stripe_client()
        
        # Créer la session Checkout
        checkout_session = stripe_client.checkout.Session.create(
            customer=customer_id,
            payment_method_types=['card'],
            line_items=[{
                'price': price_id,
                'quantity': 1,
            }],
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
        
    except Exception as e:
        logger.error(f"Erreur création session Checkout pour user {user_id}: {str(e)}")
        return None


def get_billing_portal_url(user_id: int, return_url: str) -> Optional[str]:
    """
    Génère l'URL du portail client Stripe pour la gestion de l'abonnement.
    
    Args:
        user_id: ID de l'utilisateur
        return_url: URL de retour après la gestion dans le portail
    
    Returns:
        URL du portail Stripe
    """
    try:
        # Récupérer l'abonnement de l'utilisateur
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription or not subscription.stripe_customer_id:
            logger.error(f"Aucun client Stripe trouvé pour user {user_id}")
            return None
        
        stripe_client = get_stripe_client()
        
        portal_session = stripe_client.billing_portal.Session.create(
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
        
        # Crédits selon le plan (cumulables avec les crédits existants)
        new_credits = PLAN_FORGE_CREDITS.get(plan_type, 0)
        
        # Pour les plans payants, on remplace les crédits (reset mensuel)
        # Pour le plan gratuit, on garde les crédits existants (offre à vie)
        if plan_type == 'free_tier':
            # Ne pas écraser les crédits existants, seulement ajouter si c'est la première fois
            if subscription.forge_credits == 0:
                subscription.forge_credits = new_credits
        else:
            # Pour les plans payants, on applique le quota mensuel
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
    """
    Renouvelle l'abonnement mensuel.
    Réinitialise ou ajoute les crédits Forge.
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            logger.error(f"Aucun abonnement trouvé pour user {user_id}")
            return False
        
        # Ne renouveler que les plans payants actifs
        if subscription.plan_type == 'free_tier':
            logger.info(f"Plan gratuit pour user {user_id}, pas de renouvellement nécessaire")
            return True
        
        # Réinitialiser les crédits selon le plan
        monthly_credits = PLAN_FORGE_CREDITS.get(subscription.plan_type, 0)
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
    """
    Gère un échec de paiement.
    Passe le statut à 'past_due' ou 'unpaid' et bloque les crédits.
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            logger.error(f"Aucun abonnement trouvé pour user {user_id}")
            return False
        
        # Sauvegarder l'ancien statut
        old_status = subscription.plan_status
        
        # Mettre à jour le statut selon la gravité
        if failure_reason == 'past_due':
            subscription.plan_status = 'past_due'
        else:
            subscription.plan_status = 'unpaid'
        
        # Bloquer les crédits à 0
        subscription.forge_credits = 0
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.warning(
            f"⚠️ ÉCHEC DE PAIEMENT pour user {user_id}: "
            f"{old_status} -> {subscription.plan_status}, "
            f"crédits bloqués, raison: {failure_reason}"
        )
        
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur gestion échec paiement user {user_id}: {str(e)}")
        return False


def cancel_subscription(user_id: int) -> bool:
    """
    Annule l'abonnement d'un utilisateur.
    Repasse en plan gratuit avec 0 crédits.
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            logger.error(f"Aucun abonnement trouvé pour user {user_id}")
            return False
        
        # Conserver l'historique de l'ancien plan pour audit
        old_plan = subscription.plan_type
        old_status = subscription.plan_status
        
        # Réinitialiser au plan gratuit
        subscription.plan_type = 'free_tier'
        subscription.plan_status = 'canceled'
        subscription.forge_credits = PLAN_FORGE_CREDITS.get('free_tier', 1)
        subscription.api_calls_count = 0
        subscription.canceled_at = datetime.utcnow()
        subscription.stripe_subscription_id = None
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(
            f"Abonnement annulé pour user {user_id}: "
            f"{old_plan} ({old_status}) -> free_tier (canceled)"
        )
        
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur annulation abonnement user {user_id}: {str(e)}")
        return False


def get_subscription_info(user_id: int) -> Optional[Dict[str, Any]]:
    """
    Récupère les informations d'abonnement d'un utilisateur.
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            # Créer un abonnement gratuit par défaut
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
    """
    Utilise un crédit Forge pour un utilisateur.
    Retourne True si l'opération a réussi.
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            logger.error(f"Aucun abonnement trouvé pour user {user_id}")
            return False
        
        # Vérifier que l'abonnement est en règle
        if not subscription.is_in_good_standing():
            logger.warning(f"Utilisateur {user_id} en défaut de paiement (status: {subscription.plan_status})")
            return False
        
        # Vérifier et utiliser un crédit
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
    """
    Incrémente le compteur d'appels API pour un utilisateur.
    Retourne True si l'appel est autorisé (dans la limite), False sinon.
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            logger.error(f"Aucun abonnement trouvé pour user {user_id}")
            return False
        
        # Vérifier que l'abonnement est en règle
        if not subscription.is_in_good_standing():
            logger.warning(f"Utilisateur {user_id} en défaut de paiement - appel API bloqué")
            return False
        
        # Vérifier la limite selon le plan
        plan_limit = PLAN_API_LIMITS.get(subscription.plan_type, 0)
        
        if plan_limit == 0:
            logger.warning(f"Plan {subscription.plan_type} n'autorise pas les appels API")
            return False
        
        if subscription.api_calls_count >= plan_limit:
            logger.warning(f"Utilisateur {user_id} a dépassé sa limite API ({subscription.api_calls_count}/{plan_limit})")
            return False
        
        subscription.api_calls_count += 1
        subscription.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"Appel API compté pour user {user_id}, total: {subscription.api_calls_count}/{plan_limit}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur incrémentation API user {user_id}: {str(e)}")
        return False


def handle_stripe_webhook(payload: bytes, sig_header: str, webhook_secret: str) -> Tuple[bool, str]:
    """
    Gère les webhooks Stripe.
    
    Args:
        payload: Corps brut de la requête
        sig_header: En-tête Stripe-Signature
        webhook_secret: Secret du webhook Stripe
    
    Returns:
        Tuple (succès, message)
    """
    try:
        stripe_client = get_stripe_client()
        
        # Vérifier la signature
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
        
        # ============================================================
        # TRAITEMENT DES ÉVÉNEMENTS STRIPE
        # ============================================================
        
        if event_type == 'checkout.session.completed':
            # Paiement réussi - Activer l'abonnement
            session_data = event_data
            user_id = int(session_data.get('metadata', {}).get('user_id', 0))
            plan_type = session_data.get('metadata', {}).get('plan_type', 'solo_web')
            subscription_id = session_data.get('subscription')
            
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
            else:
                logger.error(f"Données manquantes dans checkout.session.completed: user_id={user_id}, subscription_id={subscription_id}")
        
        elif event_type == 'invoice.paid':
            # Facture payée - Renouvellement réussi
            invoice_data = event_data
            subscription_id = invoice_data.get('subscription')
            
            if subscription_id:
                # Trouver l'utilisateur associé à cet abonnement Stripe
                subscription = Subscription.query.filter_by(stripe_subscription_id=subscription_id).first()
                if subscription:
                    renew_subscription_monthly(subscription.user_id)
                else:
                    logger.error(f"Abonnement Stripe {subscription_id} non trouvé en base")
        
        elif event_type == 'invoice.payment_failed':
            # Échec de paiement - Passer en past_due
            invoice_data = event_data
            subscription_id = invoice_data.get('subscription')
            
            if subscription_id:
                subscription = Subscription.query.filter_by(stripe_subscription_id=subscription_id).first()
                if subscription:
                    handle_payment_failure(subscription.user_id, 'past_due')
                else:
                    logger.error(f"Abonnement Stripe {subscription_id} non trouvé en base")
        
        elif event_type == 'customer.subscription.updated':
            # Mise à jour de l'abonnement
            subscription_data = event_data
            subscription_id = subscription_data.get('id')
            status = subscription_data.get('status')
            
            if subscription_id:
                db_subscription = Subscription.query.filter_by(stripe_subscription_id=subscription_id).first()
                if db_subscription:
                    new_status = None
                    
                    if status == 'past_due':
                        new_status = 'past_due'
                        handle_payment_failure(db_subscription.user_id, 'past_due')
                    elif status == 'unpaid':
                        new_status = 'unpaid'
                        handle_payment_failure(db_subscription.user_id, 'unpaid')
                    elif status == 'canceled':
                        cancel_subscription(db_subscription.user_id)
                    elif status == 'active':
                        if db_subscription.plan_status in ['past_due', 'unpaid']:
                            # Réactivation après résolution du paiement
                            db_subscription.plan_status = 'active'
                            db_subscription.updated_at = datetime.utcnow()
                            db.session.commit()
                            logger.info(f"Abonnement réactivé pour user {db_subscription.user_id}")
        
        elif event_type == 'customer.subscription.deleted':
            # Abonnement annulé
            subscription_data = event_data
            subscription_id = subscription_data.get('id')
            
            if subscription_id:
                db_subscription = Subscription.query.filter_by(stripe_subscription_id=subscription_id).first()
                if db_subscription:
                    cancel_subscription(db_subscription.user_id)
        
        elif event_type == 'customer.subscription.trial_will_end':
            # Fin de période d'essai (si implémentée)
            logger.info(f"Fin d'essai proche pour abonnement {event_data.get('id')}")
        
        return True, f"Webhook {event_type} traité avec succès"
        
    except Exception as e:
        logger.error(f"Erreur traitement webhook: {str(e)}")
        return False, str(e)


def has_access_to_forge(user_id: int) -> bool:
    """
    Vérifie si l'utilisateur a le droit d'utiliser la fonction Forge.
    Conditions: abonnement en règle ET crédits disponibles.
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            # Créer un abonnement gratuit par défaut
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
    """
    Vérifie si l'utilisateur a le droit d'utiliser l'API.
    Conditions: abonnement en règle ET plan API.
    """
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
        
        # Vérifier que le plan est un plan API
        api_plans = ['api_dev', 'api_scale']
        
        if subscription.plan_type not in api_plans:
            return False
        
        # Vérifier que l'abonnement est en règle
        if not subscription.is_in_good_standing():
            return False
        
        # Vérifier la limite
        plan_limit = PLAN_API_LIMITS.get(subscription.plan_type, 0)
        return subscription.api_calls_count < plan_limit
        
    except Exception as e:
        logger.error(f"Erreur vérification accès API user {user_id}: {str(e)}")
        return False

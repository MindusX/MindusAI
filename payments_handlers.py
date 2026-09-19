"""
Handlers pour la gestion des paiements Stripe.
Version compatible avec stripe 5.5.0 - COMPLÈTE ET FONCTIONNELLE
AVEC SUPPORT VIP CODES
AVEC SUPPORT DE L'ASSIGNATION DES CODES VIP À UN EMAIL UTILISATEUR.
🆕🆕🆕 PHASE 2 : Ajout des quotas AI Site Generator + CV Analysis
🆕🆕🆕 PHASE 2 : Ajout des packs de crédits one-shot (cumulables)
🆕🆕🆕 PHASE 2 : Reset mensuel automatique des quotas
🆕🆕🆕 PHASE 6+ : BYPASS SUPER ADMIN (via variables d'environnement)
"""

import os
import logging
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple, Any, List
from flask import current_app

from models import db, User, Subscription, VipCode, CreditPack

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
# 🆕🆕🆕 BYPASS SUPER ADMIN (SYSTEM CONTROL)
# ============================================================
# Permet au Super Admin (identifié par ADMIN_EMAIL) de bypasser
# les quotas pour tester librement les 3 systèmes.
#
# Variables d'environnement à configurer sur Render :
#   - ADMIN_EMAIL                        (obligatoire pour identifier le Super Admin)
#   - BYPASS_ALL_QUOTAS_FOR_SUPER_ADMIN  (true/false, défaut: true)
#   - BYPASS_FORGE_QUOTAS                (true/false, défaut: false)
#   - BYPASS_AI_SITE_QUOTAS              (true/false, défaut: false)
#   - BYPASS_CV_ANALYSIS_QUOTAS          (true/false, défaut: false)
# ============================================================

def _env_bool(key: str, default: bool = False) -> bool:
    """Lit une variable d'environnement booléenne."""
    value = os.environ.get(key, str(default)).strip().lower()
    return value in ('true', '1', 'yes', 'on', 'enabled')


def is_super_admin(user_id: int) -> bool:
    """
    🆕 Vérifie si un user_id correspond au Super Admin défini par ADMIN_EMAIL.
    
    Returns:
        True si le user_id correspond à l'email ADMIN_EMAIL
    """
    try:
        if not user_id:
            return False
        
        super_admin_email = os.environ.get('ADMIN_EMAIL', '').strip().lower()
        if not super_admin_email:
            return False
        
        user = User.query.get(user_id)
        if not user:
            return False
        
        user_email = (user.custom_email or user.email or '').strip().lower()
        return user_email == super_admin_email
        
    except Exception as e:
        logger.error(f"❌ Erreur is_super_admin: {e}")
        return False


def _is_bypass_all_enabled() -> bool:
    """Vérifie si le bypass global pour Super Admin est activé."""
    return _env_bool('BYPASS_ALL_QUOTAS_FOR_SUPER_ADMIN', default=True)


def _is_bypass_forge_enabled() -> bool:
    """Vérifie si le bypass global Forge est activé (pour tous les users)."""
    return _env_bool('BYPASS_FORGE_QUOTAS', default=False)


def _is_bypass_ai_site_enabled() -> bool:
    """Vérifie si le bypass global AI Site est activé (pour tous les users)."""
    return _env_bool('BYPASS_AI_SITE_QUOTAS', default=False)


def _is_bypass_cv_analysis_enabled() -> bool:
    """Vérifie si le bypass global CV Analysis est activé (pour tous les users)."""
    return _env_bool('BYPASS_CV_ANALYSIS_QUOTAS', default=False)


def should_skip_quota_consumption(user_id: int, system: str = 'forge') -> bool:
    """
    🆕 Fonction centrale qui détermine si on doit SKIP la consommation
    de crédit pour un système donné.
    
    Règles (par priorité) :
    1. Si BYPASS_<SYSTEM>_QUOTAS=true → skip pour TOUS les users
    2. Si BYPASS_ALL_QUOTAS_FOR_SUPER_ADMIN=true ET user est Super Admin → skip
    3. Sinon → ne pas skip (consommation normale)
    
    Args:
        user_id: ID de l'utilisateur
        system: 'forge' | 'ai_site' | 'cv_analysis'
    
    Returns:
        True si on doit skip la consommation, False sinon
    """
    try:
        # Règle 1 : Bypass global par système (pour tous les users)
        if system == 'forge' and _is_bypass_forge_enabled():
            logger.info(f"🎛️ [BYPASS-FORGE] Bypass GLOBAL activé - skip pour user {user_id}")
            return True
        
        if system == 'ai_site' and _is_bypass_ai_site_enabled():
            logger.info(f"🎛️ [BYPASS-AI-SITE] Bypass GLOBAL activé - skip pour user {user_id}")
            return True
        
        if system == 'cv_analysis' and _is_bypass_cv_analysis_enabled():
            logger.info(f"🎛️ [BYPASS-CV] Bypass GLOBAL activé - skip pour user {user_id}")
            return True
        
        # Règle 2 : Bypass Super Admin (pour le Super Admin uniquement)
        if _is_bypass_all_enabled() and is_super_admin(user_id):
            logger.info(f"👑 [BYPASS-SUPER-ADMIN] Skip {system} pour Super Admin {user_id}")
            return True
        
        return False
        
    except Exception as e:
        logger.error(f"❌ Erreur should_skip_quota_consumption: {e}")
        return False


def get_system_control_status() -> Dict[str, Any]:
    """
    🆕 Retourne l'état actuel du système de bypass.
    Utilisé par l'admin dashboard pour afficher l'état.
    
    Returns:
        {
            'super_admin_email': str,
            'bypass_all_for_super_admin': bool,
            'bypass_forge_global': bool,
            'bypass_ai_site_global': bool,
            'bypass_cv_analysis_global': bool,
        }
    """
    return {
        'super_admin_email': os.environ.get('ADMIN_EMAIL', '(non configuré)'),
        'bypass_all_for_super_admin': _is_bypass_all_enabled(),
        'bypass_forge_global': _is_bypass_forge_enabled(),
        'bypass_ai_site_global': _is_bypass_ai_site_enabled(),
        'bypass_cv_analysis_global': _is_bypass_cv_analysis_enabled(),
    }


# ============================================================
# CONFIGURATION DES PLANS EXISTANTS (Forge Credits + API)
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
# 🆕🆕🆕 CONFIGURATION DES QUOTAS AI SITE GENERATOR
# ============================================================
# Nombre de générations de mini-sites IA par mois selon le plan
# Une valeur de -1 signifie "illimité"
# ============================================================

PLAN_AI_GENERATIONS = {
    'free_tier': 0,          # 0/mois, mais 1 one-shot via bonus initial
    'solo_web': 5,           # 5/mois
    'pro_web': 20,           # 20/mois
    'api_dev': 50,           # 50/mois
    'api_scale': -1,         # Illimité
    # Plans VIP
    'vip_solo': 10,          # 10/mois
    'vip_pro': 50,           # 50/mois
    'vip_enterprise': -1,    # Illimité
}


# ============================================================
# 🆕🆕🆕 CONFIGURATION DES QUOTAS CV ANALYSIS
# ============================================================
# Nombre d'analyses CV par mois selon le plan
# Une valeur de -1 signifie "illimité"
# ============================================================

PLAN_CV_ANALYSIS = {
    'free_tier': 0,          # 0/mois
    'solo_web': 5,           # 5/mois
    'pro_web': 50,           # 50/mois
    'api_dev': 200,          # 200/mois
    'api_scale': -1,         # Illimité
    # Plans VIP
    'vip_solo': 10,          # 10/mois
    'vip_pro': -1,           # Illimité
    'vip_enterprise': -1,    # Illimité
}


# ============================================================
# 🆕🆕🆕 CONFIGURATION DES OPTIONS DÉBLOQUÉES PAR PLAN
# ============================================================

PLAN_FEATURES = {
    'free_tier': {
        'remove_watermark': False,
        'custom_domain_allowed': False,
        'premium_templates_access': False,
    },
    'solo_web': {
        'remove_watermark': True,
        'custom_domain_allowed': False,
        'premium_templates_access': False,
    },
    'pro_web': {
        'remove_watermark': True,
        'custom_domain_allowed': False,
        'premium_templates_access': True,
    },
    'api_dev': {
        'remove_watermark': True,
        'custom_domain_allowed': True,
        'premium_templates_access': True,
    },
    'api_scale': {
        'remove_watermark': True,
        'custom_domain_allowed': True,
        'premium_templates_access': True,
    },
    # Plans VIP
    'vip_solo': {
        'remove_watermark': True,
        'custom_domain_allowed': False,
        'premium_templates_access': False,
    },
    'vip_pro': {
        'remove_watermark': True,
        'custom_domain_allowed': False,
        'premium_templates_access': True,
    },
    'vip_enterprise': {
        'remove_watermark': True,
        'custom_domain_allowed': True,
        'premium_templates_access': True,
    },
}


# ============================================================
# 🆕🆕🆕 CATALOGUE DES PACKS DE CRÉDITS ONE-SHOT
# ============================================================
# Les packs sont CUMULABLES et s'ajoutent au quota mensuel.
# Ordre de consommation : quota mensuel d'abord, puis bonus (packs).
# ============================================================

PACKS_CATALOG = {
    # ============================================================
    # PACKS AI SITE GENERATOR
    # ============================================================
    'ai_site_5': {
        'name': 'Pack Découverte',
        'description': '5 générations AI Site',
        'category': 'ai_site',
        'credits': 5,
        'price_cents': 900,      # 9€
        'price_eur': 9.00,
        'currency': 'EUR',
        'badge': None,
    },
    'ai_site_20': {
        'name': 'Pack Pro',
        'description': '20 générations AI Site',
        'category': 'ai_site',
        'credits': 20,
        'price_cents': 2900,     # 29€
        'price_eur': 29.00,
        'currency': 'EUR',
        'badge': 'POPULAIRE',
    },
    'ai_site_50': {
        'name': 'Pack Business',
        'description': '50 générations AI Site',
        'category': 'ai_site',
        'credits': 50,
        'price_cents': 5900,     # 59€
        'price_eur': 59.00,
        'currency': 'EUR',
        'badge': 'MEILLEUR PRIX',
    },
    
    # ============================================================
    # PACKS CV ANALYSIS
    # ============================================================
    'cv_analysis_20': {
        'name': 'Pack Recruteur',
        'description': '20 analyses de CV',
        'category': 'cv_analysis',
        'credits': 20,
        'price_cents': 1900,     # 19€
        'price_eur': 19.00,
        'currency': 'EUR',
        'badge': None,
    },
    'cv_analysis_100': {
        'name': 'Pack Équipe',
        'description': '100 analyses de CV',
        'category': 'cv_analysis',
        'credits': 100,
        'price_cents': 7900,     # 79€
        'price_eur': 79.00,
        'currency': 'EUR',
        'badge': 'POPULAIRE',
    },
    'cv_analysis_500': {
        'name': 'Pack Entreprise',
        'description': '500 analyses de CV',
        'category': 'cv_analysis',
        'credits': 500,
        'price_cents': 29900,    # 299€
        'price_eur': 299.00,
        'currency': 'EUR',
        'badge': 'MEILLEUR PRIX',
    },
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
# 🆕🆕🆕 UTILITAIRES POUR LES QUOTAS AI SITE + CV ANALYSIS
# ============================================================

def _ensure_subscription_exists(user_id: int) -> Optional[Subscription]:
    """
    S'assure qu'un abonnement existe pour l'utilisateur.
    Le crée avec les valeurs par défaut si absent.
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if not subscription:
            subscription = Subscription(
                user_id=user_id,
                plan_type='free_tier',
                plan_status='active',
                forge_credits=PLAN_FORGE_CREDITS.get('free_tier', 10),
                # Quotas AI Site
                ai_site_generations_monthly=PLAN_AI_GENERATIONS.get('free_tier', 0),
                ai_site_generations_used=0,
                ai_site_generations_reset_at=datetime.utcnow() + timedelta(days=30),
                ai_site_generations_lifetime=0,
                ai_site_generations_bonus=1,  # 1 one-shot pour Free
                # Quotas CV Analysis
                cv_analysis_monthly=PLAN_CV_ANALYSIS.get('free_tier', 0),
                cv_analysis_used=0,
                cv_analysis_reset_at=datetime.utcnow() + timedelta(days=30),
                cv_analysis_lifetime=0,
                cv_analysis_bonus=0,
                # Features
                remove_watermark=False,
                custom_domain_allowed=False,
                premium_templates_access=False,
            )
            db.session.add(subscription)
            db.session.commit()
            logger.info(f"📋 Abonnement créé pour user {user_id} (plan free_tier)")
        return subscription
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur _ensure_subscription_exists: {e}")
        return None


def _is_unlimited(value: int) -> bool:
    """Vérifie si un quota est illimité (valeur -1)."""
    return value == -1


def reset_monthly_quotas(user_id: int) -> bool:
    """
    🆕 Reset les quotas mensuels si un nouveau mois est détecté.
    Appelée au login ET avant chaque action IA pour double sécurité.
    
    Returns:
        True si un reset a été effectué, False sinon
    """
    try:
        subscription = _ensure_subscription_exists(user_id)
        if not subscription:
            return False
        
        now = datetime.utcnow()
        reset_ai = False
        reset_cv = False
        
        # Vérifier reset AI Site
        if subscription.ai_site_generations_reset_at and now > subscription.ai_site_generations_reset_at:
            logger.info(f"🔄 Reset mensuel AI Site pour user {user_id}")
            logger.info(f"   Ancien: {subscription.ai_site_generations_used}/{subscription.ai_site_generations_monthly}")
            subscription.ai_site_generations_used = 0
            subscription.ai_site_generations_reset_at = now + timedelta(days=30)
            reset_ai = True
        
        # Vérifier reset CV Analysis
        if subscription.cv_analysis_reset_at and now > subscription.cv_analysis_reset_at:
            logger.info(f"🔄 Reset mensuel CV Analysis pour user {user_id}")
            logger.info(f"   Ancien: {subscription.cv_analysis_used}/{subscription.cv_analysis_monthly}")
            subscription.cv_analysis_used = 0
            subscription.cv_analysis_reset_at = now + timedelta(days=30)
            reset_cv = True
        
        if reset_ai or reset_cv:
            subscription.updated_at = now
            db.session.commit()
            return True
        
        return False
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur reset_monthly_quotas: {e}")
        return False


# ============================================================
# 🆕🆕🆕 QUOTAS AI SITE GENERATOR
# ============================================================

def get_ai_site_quota(user_id: int) -> Dict[str, Any]:
    """
    🆕 Récupère les quotas AI Site de l'utilisateur.
    Effectue un reset automatique si nécessaire.
    
    🎛️ BYPASS : Si Super Admin avec bypass activé, retourne un quota illimité.
    """
    try:
        # 🎛️ VÉRIFIER LE BYPASS EN PREMIER
        if should_skip_quota_consumption(user_id, 'ai_site'):
            logger.info(f"🎛️ [GET-AI-SITE-QUOTA] Bypass actif pour user {user_id} - retour illimité")
            return {
                'monthly': -1,
                'used': 0,
                'bonus': 0,
                'remaining': 999999,
                'is_unlimited': True,
                'reset_at': None,
                'lifetime': 0,
                'bypass_active': True,
            }
        
        subscription = _ensure_subscription_exists(user_id)
        if not subscription:
            return {
                'monthly': 0, 'used': 0, 'bonus': 0, 'remaining': 0,
                'is_unlimited': False, 'reset_at': None, 'lifetime': 0,
            }
        
        # Reset auto si nécessaire
        reset_monthly_quotas(user_id)
        
        # Recharger après reset
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        monthly = subscription.ai_site_generations_monthly or 0
        used = subscription.ai_site_generations_used or 0
        bonus = subscription.ai_site_generations_bonus or 0
        is_unlimited = _is_unlimited(monthly)
        
        if is_unlimited:
            remaining = 999999
        else:
            monthly_remaining = max(0, monthly - used)
            remaining = monthly_remaining + bonus
        
        return {
            'monthly': monthly,
            'used': used,
            'bonus': bonus,
            'remaining': remaining,
            'is_unlimited': is_unlimited,
            'reset_at': subscription.ai_site_generations_reset_at.isoformat() if subscription.ai_site_generations_reset_at else None,
            'lifetime': subscription.ai_site_generations_lifetime or 0,
            'bypass_active': False,
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_ai_site_quota: {e}")
        return {
            'monthly': 0, 'used': 0, 'bonus': 0, 'remaining': 0,
            'is_unlimited': False, 'reset_at': None, 'lifetime': 0,
        }


def can_generate_ai_site(user_id: int) -> bool:
    """
    🆕 Vérifie si l'utilisateur peut générer un AI Site.
    Effectue un reset automatique si nécessaire.
    
    🎛️ BYPASS : Si Super Admin avec bypass activé, retourne True toujours.
    """
    try:
        # 🎛️ VÉRIFIER LE BYPASS EN PREMIER
        if should_skip_quota_consumption(user_id, 'ai_site'):
            logger.info(f"🎛️ [CAN-GENERATE-AI-SITE] Bypass actif pour user {user_id} - autorisé")
            return True
        
        subscription = _ensure_subscription_exists(user_id)
        if not subscription:
            return False
        
        # Vérifier que l'abonnement est en règle
        if not subscription.is_in_good_standing():
            logger.warning(f"⛔ User {user_id} n'est pas en règle (status: {subscription.plan_status})")
            return False
        
        # Reset auto
        reset_monthly_quotas(user_id)
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        # Illimité ?
        if _is_unlimited(subscription.ai_site_generations_monthly):
            return True
        
        # Vérifier quota mensuel restant
        monthly_remaining = max(0, 
            (subscription.ai_site_generations_monthly or 0) - 
            (subscription.ai_site_generations_used or 0)
        )
        if monthly_remaining > 0:
            return True
        
        # Vérifier bonus
        if (subscription.ai_site_generations_bonus or 0) > 0:
            return True
        
        logger.info(f"⚠️ User {user_id} n'a plus de générations AI Site")
        return False
        
    except Exception as e:
        logger.error(f"❌ Erreur can_generate_ai_site: {e}")
        return False


def consume_ai_generation(user_id: int) -> bool:
    """
    🆕 Consomme 1 génération AI Site.
    Ordre : quota mensuel d'abord, puis bonus (packs).
    
    🎛️ BYPASS : Si Super Admin avec bypass activé, ne consomme rien.
    """
    try:
        # 🎛️ VÉRIFIER LE BYPASS EN PREMIER
        if should_skip_quota_consumption(user_id, 'ai_site'):
            logger.info(f"🎛️ [CONSUME-AI-SITE] Bypass actif pour user {user_id} - PAS de consommation")
            return True
        
        subscription = _ensure_subscription_exists(user_id)
        if not subscription:
            return False
        
        reset_monthly_quotas(user_id)
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        # Illimité ? On incrémente juste le lifetime
        if _is_unlimited(subscription.ai_site_generations_monthly):
            subscription.ai_site_generations_lifetime = (subscription.ai_site_generations_lifetime or 0) + 1
            subscription.updated_at = datetime.utcnow()
            db.session.commit()
            logger.info(f"💳 Génération AI Site consommée (illimité) - user {user_id}")
            return True
        
        # Consommer quota mensuel d'abord
        monthly_remaining = max(0,
            (subscription.ai_site_generations_monthly or 0) - 
            (subscription.ai_site_generations_used or 0)
        )
        
        if monthly_remaining > 0:
            subscription.ai_site_generations_used = (subscription.ai_site_generations_used or 0) + 1
            subscription.ai_site_generations_lifetime = (subscription.ai_site_generations_lifetime or 0) + 1
            subscription.updated_at = datetime.utcnow()
            db.session.commit()
            logger.info(f"💳 Génération AI Site consommée (mensuel) - user {user_id} "
                       f"({subscription.ai_site_generations_used}/{subscription.ai_site_generations_monthly})")
            return True
        
        # Sinon consommer un bonus
        if (subscription.ai_site_generations_bonus or 0) > 0:
            subscription.ai_site_generations_bonus -= 1
            subscription.ai_site_generations_lifetime = (subscription.ai_site_generations_lifetime or 0) + 1
            subscription.updated_at = datetime.utcnow()
            db.session.commit()
            logger.info(f"💳 Génération AI Site consommée (bonus) - user {user_id} "
                       f"(bonus restant: {subscription.ai_site_generations_bonus})")
            return True
        
        logger.warning(f"⚠️ Impossible de consommer AI Site - user {user_id} n'a plus de crédits")
        return False
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur consume_ai_generation: {e}")
        return False


# ============================================================
# 🆕🆕🆕 QUOTAS CV ANALYSIS
# ============================================================

def get_cv_analysis_quota(user_id: int) -> Dict[str, Any]:
    """
    🆕 Récupère les quotas CV Analysis de l'utilisateur.
    Effectue un reset automatique si nécessaire.
    
    🎛️ BYPASS : Si Super Admin avec bypass activé, retourne un quota illimité.
    """
    try:
        # 🎛️ VÉRIFIER LE BYPASS EN PREMIER
        if should_skip_quota_consumption(user_id, 'cv_analysis'):
            logger.info(f"🎛️ [GET-CV-QUOTA] Bypass actif pour user {user_id} - retour illimité")
            return {
                'monthly': -1,
                'used': 0,
                'bonus': 0,
                'remaining': 999999,
                'is_unlimited': True,
                'reset_at': None,
                'lifetime': 0,
                'bypass_active': True,
            }
        
        subscription = _ensure_subscription_exists(user_id)
        if not subscription:
            return {
                'monthly': 0, 'used': 0, 'bonus': 0, 'remaining': 0,
                'is_unlimited': False, 'reset_at': None, 'lifetime': 0,
            }
        
        reset_monthly_quotas(user_id)
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        monthly = subscription.cv_analysis_monthly or 0
        used = subscription.cv_analysis_used or 0
        bonus = subscription.cv_analysis_bonus or 0
        is_unlimited = _is_unlimited(monthly)
        
        if is_unlimited:
            remaining = 999999
        else:
            monthly_remaining = max(0, monthly - used)
            remaining = monthly_remaining + bonus
        
        return {
            'monthly': monthly,
            'used': used,
            'bonus': bonus,
            'remaining': remaining,
            'is_unlimited': is_unlimited,
            'reset_at': subscription.cv_analysis_reset_at.isoformat() if subscription.cv_analysis_reset_at else None,
            'lifetime': subscription.cv_analysis_lifetime or 0,
            'bypass_active': False,
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_cv_analysis_quota: {e}")
        return {
            'monthly': 0, 'used': 0, 'bonus': 0, 'remaining': 0,
            'is_unlimited': False, 'reset_at': None, 'lifetime': 0,
        }


def can_analyze_cv(user_id: int) -> bool:
    """
    🆕 Vérifie si l'utilisateur peut analyser un CV.
    
    🎛️ BYPASS : Si Super Admin avec bypass activé, retourne True toujours.
    """
    try:
        # 🎛️ VÉRIFIER LE BYPASS EN PREMIER
        if should_skip_quota_consumption(user_id, 'cv_analysis'):
            logger.info(f"🎛️ [CAN-ANALYZE-CV] Bypass actif pour user {user_id} - autorisé")
            return True
        
        subscription = _ensure_subscription_exists(user_id)
        if not subscription:
            return False
        
        if not subscription.is_in_good_standing():
            return False
        
        reset_monthly_quotas(user_id)
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if _is_unlimited(subscription.cv_analysis_monthly):
            return True
        
        monthly_remaining = max(0,
            (subscription.cv_analysis_monthly or 0) - 
            (subscription.cv_analysis_used or 0)
        )
        if monthly_remaining > 0:
            return True
        
        if (subscription.cv_analysis_bonus or 0) > 0:
            return True
        
        logger.info(f"⚠️ User {user_id} n'a plus d'analyses CV")
        return False
        
    except Exception as e:
        logger.error(f"❌ Erreur can_analyze_cv: {e}")
        return False


def consume_cv_analysis(user_id: int) -> bool:
    """
    🆕 Consomme 1 analyse CV.
    Ordre : quota mensuel d'abord, puis bonus (packs).
    
    🎛️ BYPASS : Si Super Admin avec bypass activé, ne consomme rien.
    """
    try:
        # 🎛️ VÉRIFIER LE BYPASS EN PREMIER
        if should_skip_quota_consumption(user_id, 'cv_analysis'):
            logger.info(f"🎛️ [CONSUME-CV] Bypass actif pour user {user_id} - PAS de consommation")
            return True
        
        subscription = _ensure_subscription_exists(user_id)
        if not subscription:
            return False
        
        reset_monthly_quotas(user_id)
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if _is_unlimited(subscription.cv_analysis_monthly):
            subscription.cv_analysis_lifetime = (subscription.cv_analysis_lifetime or 0) + 1
            subscription.updated_at = datetime.utcnow()
            db.session.commit()
            logger.info(f"💳 Analyse CV consommée (illimité) - user {user_id}")
            return True
        
        monthly_remaining = max(0,
            (subscription.cv_analysis_monthly or 0) - 
            (subscription.cv_analysis_used or 0)
        )
        
        if monthly_remaining > 0:
            subscription.cv_analysis_used = (subscription.cv_analysis_used or 0) + 1
            subscription.cv_analysis_lifetime = (subscription.cv_analysis_lifetime or 0) + 1
            subscription.updated_at = datetime.utcnow()
            db.session.commit()
            logger.info(f"💳 Analyse CV consommée (mensuel) - user {user_id} "
                       f"({subscription.cv_analysis_used}/{subscription.cv_analysis_monthly})")
            return True
        
        if (subscription.cv_analysis_bonus or 0) > 0:
            subscription.cv_analysis_bonus -= 1
            subscription.cv_analysis_lifetime = (subscription.cv_analysis_lifetime or 0) + 1
            subscription.updated_at = datetime.utcnow()
            db.session.commit()
            logger.info(f"💳 Analyse CV consommée (bonus) - user {user_id} "
                       f"(bonus restant: {subscription.cv_analysis_bonus})")
            return True
        
        logger.warning(f"⚠️ Impossible de consommer analyse CV - user {user_id}")
        return False
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur consume_cv_analysis: {e}")
        return False


# ============================================================
# 🆕🆕🆕 ATTRIBUTION DES QUOTAS SELON LE PLAN
# ============================================================

def _apply_plan_quotas(subscription: Subscription, plan_type: str) -> None:
    """
    🆕 Applique les quotas du plan à un abonnement.
    Utilisé par activate_subscription(), renew_subscription_monthly(),
    activate_vip_plan() et validate_license_for_user().
    """
    try:
        # Forge Credits (existant)
        subscription.forge_credits = PLAN_FORGE_CREDITS.get(plan_type, 10)
        
        # AI Site Quotas
        ai_monthly = PLAN_AI_GENERATIONS.get(plan_type, 0)
        subscription.ai_site_generations_monthly = ai_monthly
        subscription.ai_site_generations_used = 0
        subscription.ai_site_generations_reset_at = datetime.utcnow() + timedelta(days=30)
        
        # CV Analysis Quotas
        cv_monthly = PLAN_CV_ANALYSIS.get(plan_type, 0)
        subscription.cv_analysis_monthly = cv_monthly
        subscription.cv_analysis_used = 0
        subscription.cv_analysis_reset_at = datetime.utcnow() + timedelta(days=30)
        
        # Features
        features = PLAN_FEATURES.get(plan_type, {})
        subscription.remove_watermark = features.get('remove_watermark', False)
        subscription.custom_domain_allowed = features.get('custom_domain_allowed', False)
        subscription.premium_templates_access = features.get('premium_templates_access', False)
        
        logger.info(f"📊 Quotas appliqués pour plan {plan_type}:")
        logger.info(f"   💰 Forge Credits: {subscription.forge_credits}")
        logger.info(f"   🎨 AI Site: {ai_monthly if ai_monthly != -1 else 'illimité'}/mois")
        logger.info(f"   📄 CV Analysis: {cv_monthly if cv_monthly != -1 else 'illimité'}/mois")
        logger.info(f"   🚫 Watermark: {'OFF' if subscription.remove_watermark else 'ON'}")
        logger.info(f"   🌐 Custom Domain: {'OUI' if subscription.custom_domain_allowed else 'NON'}")
        logger.info(f"   ⭐ Premium Templates: {'OUI' if subscription.premium_templates_access else 'NON'}")
        
    except Exception as e:
        logger.error(f"❌ Erreur _apply_plan_quotas: {e}")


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
# 🆕🆕🆕 PACKS DE CRÉDITS - CHECKOUT & CRÉATION
# ============================================================

def create_credit_pack_checkout(
    user_id: int,
    pack_type: str,
    success_url: str,
    cancel_url: str
) -> Optional[Dict[str, Any]]:
    """
    🆕 Crée une session Stripe Checkout pour acheter un pack de crédits.
    Mode 'payment' (pas 'subscription') car c'est un one-shot.
    """
    try:
        stripe_client = init_stripe()
        if not stripe_client:
            logger.error("Stripe non disponible")
            return None
        
        if pack_type not in PACKS_CATALOG:
            logger.error(f"Pack invalide: {pack_type}")
            return None
        
        pack = PACKS_CATALOG[pack_type]
        
        customer_id = get_or_create_stripe_customer(user_id)
        if not customer_id:
            logger.error("Impossible de créer/récupérer le client Stripe")
            return None
        
        checkout_session = stripe_client.checkout.Session.create(
            customer=customer_id,
            payment_method_types=['card'],
            line_items=[{
                'price_data': {
                    'currency': pack['currency'].lower(),
                    'product_data': {
                        'name': f"Mindus Forge - {pack['name']}",
                        'description': pack['description'],
                    },
                    'unit_amount': pack['price_cents'],
                },
                'quantity': 1,
            }],
            mode='payment',
            success_url=success_url,
            cancel_url=cancel_url,
            metadata={
                'user_id': user_id,
                'pack_type': pack_type,
                'pack_category': pack['category'],
                'credits': pack['credits'],
                'type': 'credit_pack',
            }
        )
        
        logger.info(f"✅ Session Checkout Pack créée: {checkout_session.id} ({pack_type})")
        
        return {
            'session_id': checkout_session.id,
            'url': checkout_session.url,
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur création Checkout Pack: {str(e)}")
        return None


def add_credit_pack_to_user(
    user_id: int,
    pack_type: str,
    stripe_payment_intent_id: str = None,
    amount_paid_cents: int = None
) -> bool:
    """
    🆕 Ajoute les crédits d'un pack à l'utilisateur après paiement réussi.
    """
    try:
        if pack_type not in PACKS_CATALOG:
            logger.error(f"Pack invalide: {pack_type}")
            return False
        
        pack = PACKS_CATALOG[pack_type]
        subscription = _ensure_subscription_exists(user_id)
        if not subscription:
            logger.error(f"Impossible de créer/récupérer subscription pour user {user_id}")
            return False
        
        # Créer l'enregistrement CreditPack
        credit_pack = CreditPack(
            user_id=user_id,
            pack_type=pack_type,
            pack_category=pack['category'],
            credits_added=pack['credits'],
            credits_consumed=0,
            stripe_payment_intent_id=stripe_payment_intent_id,
            amount_paid_cents=amount_paid_cents or pack['price_cents'],
            currency=pack['currency'],
            is_used=False,
            created_at=datetime.utcnow()
        )
        db.session.add(credit_pack)
        
        # Ajouter au bonus correspondant
        if pack['category'] == 'ai_site':
            subscription.ai_site_generations_bonus = (
                (subscription.ai_site_generations_bonus or 0) + pack['credits']
            )
            logger.info(f"💳 +{pack['credits']} crédits AI Site bonus pour user {user_id}")
        elif pack['category'] == 'cv_analysis':
            subscription.cv_analysis_bonus = (
                (subscription.cv_analysis_bonus or 0) + pack['credits']
            )
            logger.info(f"💳 +{pack['credits']} crédits CV Analysis bonus pour user {user_id}")
        else:
            logger.error(f"Catégorie de pack inconnue: {pack['category']}")
            return False
        
        subscription.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"✅ Pack {pack_type} ajouté avec succès à user {user_id}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur add_credit_pack_to_user: {e}")
        return False


def get_packs_catalog() -> List[Dict[str, Any]]:
    """🆕 Retourne le catalogue des packs disponibles."""
    catalog = []
    for pack_type, pack in PACKS_CATALOG.items():
        catalog.append({
            'pack_type': pack_type,
            'name': pack['name'],
            'description': pack['description'],
            'category': pack['category'],
            'credits': pack['credits'],
            'price_eur': pack['price_eur'],
            'price_cents': pack['price_cents'],
            'currency': pack['currency'],
            'badge': pack['badge'],
            'price_per_credit': round(pack['price_eur'] / pack['credits'], 2),
        })
    return catalog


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
        subscription.api_calls_count = 0
        
        _apply_plan_quotas(subscription, plan_type)
        
        subscription.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"✅ Abonnement activé: {old_plan} -> {plan_type}")
        logger.info(f"   💰 Forge credits: {old_credits} -> {subscription.forge_credits}")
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
        
        _apply_plan_quotas(subscription, subscription.plan_type)
        
        subscription.plan_status = 'active'
        subscription.api_calls_count = 0
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(f"🔄 Renouvellement mensuel: plan {subscription.plan_type}")
        logger.info(f"   💰 Forge credits: +{subscription.forge_credits}")
        logger.info(f"   🎨 AI Site: reset à {subscription.ai_site_generations_monthly}/mois")
        logger.info(f"   📄 CV Analysis: reset à {subscription.cv_analysis_monthly}/mois")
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
        
        _apply_plan_quotas(subscription, 'free_tier')
        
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
        subscription = _ensure_subscription_exists(user_id)
        if not subscription:
            return None
        
        result = subscription.to_dict()
        
        if subscription.plan_type.startswith('vip_'):
            result['is_vip'] = True
            result['vip_activated_at'] = subscription.vip_activated_at.isoformat() if subscription.vip_activated_at else None
        else:
            result['is_vip'] = False
        
        result['ai_site_quota'] = get_ai_site_quota(user_id)
        result['cv_analysis_quota'] = get_cv_analysis_quota(user_id)
        
        return result
        
    except Exception as e:
        logger.error(f"❌ Erreur récupération abonnement: {str(e)}")
        return None


def get_user_credits(user_id: int) -> int:
    """Récupère le nombre de crédits Forge restants."""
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
        # 🎛️ VÉRIFIER LE BYPASS EN PREMIER
        if should_skip_quota_consumption(user_id, 'forge'):
            logger.info(f"🎛️ [HAS-ACCESS-FORGE] Bypass actif pour user {user_id} - autorisé")
            return True
        
        subscription = _ensure_subscription_exists(user_id)
        if not subscription:
            return False
        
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
    """
    Utilise un crédit Forge.
    
    🎛️ BYPASS : Si Super Admin avec bypass activé, ne consomme rien.
    """
    try:
        # 🎛️ VÉRIFIER LE BYPASS EN PREMIER
        if should_skip_quota_consumption(user_id, 'forge'):
            logger.info(f"🎛️ [USE-FORGE-CREDIT] Bypass actif pour user {user_id} - PAS de consommation")
            return True
        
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
        # 🎛️ VÉRIFIER LE BYPASS
        if should_skip_quota_consumption(user_id, 'forge'):
            return True
        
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
# GESTION DES CODES VIP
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
    """Crée un nouveau code VIP (fonction admin)."""
    try:
        code = generate_vip_code()
        expires_at = datetime.utcnow() + timedelta(days=expires_days) if expires_days else None
        
        vip_code = VipCode(
            code=code,
            plan_type=plan_type,
            max_uses=max_uses,
            expires_at=expires_at,
            assigned_email=assigned_email
        )
        db.session.add(vip_code)
        db.session.commit()
        
        logger.info(f"✅ Code VIP créé: {code} (plan: {plan_type}, assigné à: {assigned_email or 'aucun'})")
        
        return {
            'code': code,
            'plan_type': plan_type,
            'max_uses': max_uses,
            'expires_at': expires_at.isoformat() if expires_at else None,
            'assigned_email': assigned_email
        }
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur création code VIP: {e}")
        return None


def verify_vip_code(code: str, user_email: str = None) -> Tuple[bool, Optional[Dict], str]:
    """Vérifie si un code VIP est valide."""
    try:
        code_upper = code.strip().upper()
        vip_code = VipCode.query.filter_by(code=code_upper).first()
        
        if not vip_code:
            return False, None, "Invalid VIP code"
        
        if vip_code.is_expired():
            return False, None, "VIP code has expired"
        
        if vip_code.used_count >= vip_code.max_uses:
            return False, None, "VIP code has already been used"
        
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
    """Active un plan VIP pour un utilisateur."""
    try:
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
        
        if vip_code.assigned_email:
            if not user_email:
                return False, "This code is assigned to a specific user. Please set your email first.", None
            
            if vip_code.assigned_email.lower() != user_email.lower():
                return False, f"This code is assigned to {vip_code.assigned_email}", None
        
        if vip_code.plan_type != selected_plan:
            return False, f"This code is for {vip_code.plan_type} plan, not {selected_plan}", None
        
        subscription = _ensure_subscription_exists(user_id)
        if not subscription:
            return False, "Failed to create/load subscription", None
        
        old_plan = subscription.plan_type
        subscription.plan_type = selected_plan
        subscription.plan_status = 'active'
        subscription.vip_activated_at = datetime.utcnow()
        
        _apply_plan_quotas(subscription, selected_plan)
        
        vip_code.used_count += 1
        vip_code.last_used_at = datetime.utcnow()
        vip_code.last_used_by = user_id
        
        db.session.commit()
        
        logger.info(f"✅ VIP upgrade: user {user_id} de {old_plan} vers {selected_plan}")
        
        return True, f"VIP {selected_plan} plan activated successfully!", {
            'plan_type': selected_plan,
            'credits': subscription.forge_credits,
            'ai_site_quota': subscription.ai_site_generations_monthly,
            'cv_analysis_quota': subscription.cv_analysis_monthly,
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
            metadata = event_data.get('metadata', {})
            session_type = metadata.get('type', 'subscription')
            
            if session_type == 'credit_pack':
                user_id = int(metadata.get('user_id', 0))
                pack_type = metadata.get('pack_type')
                payment_intent_id = event_data.get('payment_intent')
                amount_total = event_data.get('amount_total', 0)
                
                if user_id and pack_type:
                    logger.info(f"💳 Webhook: achat pack {pack_type} pour user {user_id}")
                    success = add_credit_pack_to_user(
                        user_id=user_id,
                        pack_type=pack_type,
                        stripe_payment_intent_id=payment_intent_id,
                        amount_paid_cents=amount_total
                    )
                    if success:
                        logger.info(f"✅ Pack {pack_type} ajouté avec succès")
                    else:
                        logger.error(f"❌ Échec ajout pack {pack_type}")
                else:
                    logger.error(f"❌ Métadonnées manquantes pour pack")
            
            else:
                user_id = int(metadata.get('user_id', 0))
                plan_type = metadata.get('plan_type', 'solo_web')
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
        
        elif event_type == 'payment_intent.succeeded':
            metadata = event_data.get('metadata', {})
            if metadata.get('type') == 'credit_pack':
                user_id = int(metadata.get('user_id', 0))
                pack_type = metadata.get('pack_type')
                payment_intent_id = event_data.get('id')
                amount = event_data.get('amount', 0)
                
                if user_id and pack_type:
                    logger.info(f"💳 Payment Intent: pack {pack_type} pour user {user_id}")
                    add_credit_pack_to_user(
                        user_id=user_id,
                        pack_type=pack_type,
                        stripe_payment_intent_id=payment_intent_id,
                        amount_paid_cents=amount
                    )
        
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
    """Récupère tous les codes VIP assignés à un email spécifique."""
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

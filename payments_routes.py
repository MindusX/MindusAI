"""
Routes pour la gestion des paiements Stripe.
Blueprint Flask pour les sessions Checkout, webhooks et portail client.
Version corrigée pour utiliser les bonnes fonctions de payments_handlers.
"""

from functools import wraps
from flask import Blueprint, request, jsonify, session, current_app, url_for, redirect
import logging
from datetime import datetime

from handlers import login_required
from payments_handlers import (
    create_checkout_session,
    get_billing_portal_url,
    handle_stripe_webhook,
    get_subscription_info,
    use_forge_credit,
    has_access_to_forge,
    has_access_to_api,
    get_or_create_stripe_customer,
    PLAN_FORGE_CREDITS,
    PLAN_API_LIMITS,
    test_stripe_connection
)
from models import db, Subscription

logger = logging.getLogger(__name__)

# Création du Blueprint
payments_bp = Blueprint('payments', __name__, url_prefix='/payments')


# ============================================================
# DÉCORATEUR DE PROTECTION POUR FORGE
# ============================================================

def require_forge_credits(f):
    """
    Décorateur vérifiant que l'utilisateur a des crédits Forge disponibles.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        if not has_access_to_forge(user_id):
            subscription = Subscription.query.filter_by(user_id=user_id).first()
            
            if subscription and not subscription.is_in_good_standing():
                return jsonify({
                    'success': False,
                    'error': 'Payment required. Your subscription is past due.',
                    'code': 'PAYMENT_REQUIRED',
                    'status': subscription.plan_status,
                    'billing_portal_url': url_for('payments.billing_portal', _external=True)
                }), 402
            else:
                return jsonify({
                    'success': False,
                    'error': 'No forge credits remaining. Please upgrade your plan.',
                    'code': 'INSUFFICIENT_CREDITS',
                    'credits_remaining': subscription.forge_credits if subscription else 0,
                    'upgrade_url': url_for('payments.pricing_page', _external=True)
                }), 402
        
        return f(*args, **kwargs)
    return decorated_function


def require_api_access(f):
    """Décorateur vérifiant que l'utilisateur a accès à l'API."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        if not has_access_to_api(user_id):
            subscription = Subscription.query.filter_by(user_id=user_id).first()
            
            if subscription and subscription.plan_type not in ['api_dev', 'api_scale']:
                return jsonify({
                    'success': False,
                    'error': 'API access requires an API plan.',
                    'code': 'API_PLAN_REQUIRED',
                    'current_plan': subscription.plan_type,
                    'upgrade_url': url_for('payments.pricing_page', _external=True)
                }), 403
            elif subscription and not subscription.is_in_good_standing():
                return jsonify({
                    'success': False,
                    'error': 'Payment required. Your subscription is past due.',
                    'code': 'PAYMENT_REQUIRED',
                    'status': subscription.plan_status,
                    'billing_portal_url': url_for('payments.billing_portal', _external=True)
                }), 402
            else:
                plan_limit = PLAN_API_LIMITS.get(subscription.plan_type, 0) if subscription else 0
                return jsonify({
                    'success': False,
                    'error': f'API call limit reached ({subscription.api_calls_count}/{plan_limit})',
                    'code': 'API_LIMIT_REACHED',
                    'calls_used': subscription.api_calls_count if subscription else 0,
                    'calls_limit': plan_limit,
                    'upgrade_url': url_for('payments.pricing_page', _external=True)
                }), 429
        
        return f(*args, **kwargs)
    return decorated_function


# ============================================================
# ROUTES DE GESTION DES PAIEMENTS
# ============================================================

@payments_bp.route('/checkout', methods=['POST'])
@login_required
def checkout():
    """Crée une session Stripe Checkout pour un abonnement."""
    try:
        data = request.get_json()
        
        if not data or 'plan_type' not in data:
            return jsonify({
                'success': False,
                'error': 'plan_type is required'
            }), 400
        
        plan_type = data['plan_type']
        user_id = session.get('user_id')
        
        valid_plans = ['solo_web', 'pro_web', 'api_dev', 'api_scale']
        if plan_type not in valid_plans:
            return jsonify({
                'success': False,
                'error': f'Invalid plan_type. Must be one of: {valid_plans}'
            }), 400
        
        base_url = current_app.config.get('BASE_URL', 'https://mindusforge.com')
        success_url = data.get('success_url') or f"{base_url}/payments/payment-success?plan={plan_type}"
        cancel_url = data.get('cancel_url') or f"{base_url}/payments/payment-cancel?plan={plan_type}"
        
        result = create_checkout_session(
            user_id=user_id,
            plan_type=plan_type,
            success_url=success_url,
            cancel_url=cancel_url
        )
        
        if not result:
            return jsonify({
                'success': False,
                'error': 'Failed to create checkout session'
            }), 500
        
        return jsonify({
            'success': True,
            'session_id': result['session_id'],
            'url': result['url']
        })
        
    except Exception as e:
        logger.error(f"Erreur dans checkout: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@payments_bp.route('/stripe-config', methods=['GET'])
def stripe_config():
    """Retourne la clé publique Stripe pour le frontend."""
    publishable_key = current_app.config.get('STRIPE_PUBLISHABLE_KEY', '')
    logger.info(f"Stripe config request - clé présente: {bool(publishable_key)}")
    return jsonify({
        'success': True,
        'publishable_key': publishable_key,
        'is_configured': bool(publishable_key)
    })


@payments_bp.route('/test-stripe', methods=['GET'])
def test_stripe():
    """Route de test pour vérifier la connexion Stripe."""
    result = test_stripe_connection()
    return jsonify({
        'success': result,
        'message': 'Stripe connection successful' if result else 'Stripe connection failed'
    })


@payments_bp.route('/webhook', methods=['POST'])
def webhook():
    """Webhook Stripe pour les notifications de paiement."""
    payload = request.get_data(as_text=False)
    sig_header = request.headers.get('Stripe-Signature', '')
    webhook_secret = current_app.config.get('STRIPE_WEBHOOK_SECRET')
    
    if not webhook_secret:
        logger.warning("STRIPE_WEBHOOK_SECRET non configurée")
        return jsonify({'error': 'Webhook secret not configured'}), 500
    
    success, message = handle_stripe_webhook(payload, sig_header, webhook_secret)
    
    if success:
        return jsonify({'status': 'success', 'message': message}), 200
    else:
        return jsonify({'status': 'error', 'message': message}), 400


@payments_bp.route('/portal', methods=['GET'])
@login_required
def billing_portal():
    """Redirige l'utilisateur vers le portail client Stripe."""
    try:
        user_id = session.get('user_id')
        return_url = request.args.get('return_url', url_for('dashboard', _external=True))
        
        portal_url = get_billing_portal_url(user_id, return_url)
        
        if not portal_url:
            return jsonify({
                'success': False,
                'error': 'No active subscription found'
            }), 404
        
        return redirect(portal_url)
        
    except Exception as e:
        logger.error(f"Erreur dans billing_portal: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@payments_bp.route('/subscription', methods=['GET'])
@login_required
def get_subscription():
    """Récupère les informations d'abonnement de l'utilisateur."""
    try:
        user_id = session.get('user_id')
        subscription_info = get_subscription_info(user_id)
        
        if not subscription_info:
            return jsonify({
                'success': False,
                'error': 'Failed to retrieve subscription info'
            }), 500
        
        return jsonify({
            'success': True,
            'subscription': subscription_info
        })
        
    except Exception as e:
        logger.error(f"Erreur dans get_subscription: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@payments_bp.route('/credits', methods=['GET'])
@login_required
def get_credits():
    """Récupère le nombre de crédits Forge restants."""
    try:
        user_id = session.get('user_id')
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            subscription = Subscription(
                user_id=user_id,
                plan_type='free_tier',
                plan_status='active',
                forge_credits=1
            )
            db.session.add(subscription)
            db.session.commit()
        
        plan_limit = PLAN_API_LIMITS.get(subscription.plan_type, 0)
        
        return jsonify({
            'success': True,
            'forge_credits': subscription.forge_credits,
            'plan_type': subscription.plan_type,
            'plan_status': subscription.plan_status,
            'api_calls_used': subscription.api_calls_count,
            'api_calls_limit': plan_limit,
            'is_in_good_standing': subscription.is_in_good_standing()
        })
        
    except Exception as e:
        logger.error(f"Erreur dans get_credits: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@payments_bp.route('/use-credit', methods=['POST'])
@login_required
@require_forge_credits
def use_credit():
    """Utilise un crédit Forge."""
    try:
        user_id = session.get('user_id')
        
        success = use_forge_credit(user_id)
        
        if success:
            subscription = Subscription.query.filter_by(user_id=user_id).first()
            return jsonify({
                'success': True,
                'credits_remaining': subscription.forge_credits if subscription else 0
            })
        else:
            return jsonify({
                'success': False,
                'error': 'Failed to use forge credit'
            }), 500
            
    except Exception as e:
        logger.error(f"Erreur dans use_credit: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@payments_bp.route('/pricing', methods=['GET'])
def pricing_page():
    """Page des tarifs (redirection vers la page statique)."""
    base_url = current_app.config.get('BASE_URL', 'https://mindusforge.com')
    return redirect(f"{base_url}/pricing")


@payments_bp.route('/plans', methods=['GET'])
def get_plans():
    """Récupère la liste des plans disponibles."""
    plans = {
        'free_tier': {
            'name': 'Gratuit',
            'price_monthly': 0,
            'forge_credits': 1,
            'api_calls': 0,
            'features': [
                '1 génération Forge',
                'Chat illimité avec IA',
                'Support communautaire'
            ]
        },
        'solo_web': {
            'name': 'Solo Web',
            'price_monthly': 29.99,
            'forge_credits': 100,
            'api_calls': 0,
            'features': [
                '100 générations Forge / mois',
                'Chat illimité avec IA',
                'Support prioritaire',
                '1 repository actif'
            ]
        },
        'pro_web': {
            'name': 'Pro Web',
            'price_monthly': 79.99,
            'forge_credits': 500,
            'api_calls': 0,
            'features': [
                '500 générations Forge / mois',
                'Chat illimité avec IA',
                'Support prioritaire',
                '5 repositories actifs',
                'Prompt Enhancer IA'
            ]
        },
        'api_dev': {
            'name': 'API Developer',
            'price_monthly': 199.99,
            'forge_credits': 2000,
            'api_calls': 100,
            'features': [
                '2000 générations Forge / mois',
                '100 appels API / mois',
                'Support technique dédié',
                'Repositories illimités'
            ]
        },
        'api_scale': {
            'name': 'API Scale',
            'price_monthly': 499.99,
            'forge_credits': 10000,
            'api_calls': 500,
            'features': [
                '10000 générations Forge / mois',
                '500 appels API / mois',
                'Support 24/7',
                'SLA garanti 99.9%',
                'SSO'
            ]
        }
    }
    
    return jsonify({
        'success': True,
        'plans': plans
    })


@payments_bp.route('/payment-success', methods=['GET'])
def payment_success():
    """Page de confirmation de paiement réussi."""
    plan = request.args.get('plan', '')
    session_id = request.args.get('session_id', '')
    
    return jsonify({
        'success': True,
        'message': f'Payment successful for plan {plan}',
        'plan': plan,
        'session_id': session_id
    })


@payments_bp.route('/payment-cancel', methods=['GET'])
def payment_cancel():
    """Page d'annulation de paiement."""
    plan = request.args.get('plan', '')
    
    return jsonify({
        'success': False,
        'message': f'Payment canceled for plan {plan}',
        'plan': plan
    }), 400


@payments_bp.route('/webhook-test', methods=['POST'])
def webhook_test():
    """Endpoint de test pour les webhooks (développement uniquement)."""
    if current_app.config.get('ENV') == 'production':
        return jsonify({'error': 'Not available in production'}), 403
    
    payload = request.get_json()
    logger.info(f"Webhook test received: {payload}")
    
    return jsonify({'status': 'test_success', 'received': True}), 200

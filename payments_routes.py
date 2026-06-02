"""
Routes pour la gestion des paiements Stripe.
Blueprint Flask pour les sessions Checkout, webhooks et portail client.
Version complète avec routes supplémentaires pour payment page.
"""

from functools import wraps
from flask import Blueprint, request, jsonify, session, current_app, url_for, redirect, render_template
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
    get_stripe_client,
    PLAN_FORGE_CREDITS,
    PLAN_API_LIMITS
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
    Bloque l'accès si l'abonnement est en défaut de paiement ou sans crédits.
    Retourne une erreur HTTP 402 (Payment Required) en cas d'échec.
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
        
        # Vérifier l'accès à la Forge
        if not has_access_to_forge(user_id):
            subscription = Subscription.query.filter_by(user_id=user_id).first()
            
            if subscription and not subscription.is_in_good_standing():
                # Défaut de paiement
                return jsonify({
                    'success': False,
                    'error': 'Payment required. Your subscription is past due. Please update your payment method.',
                    'code': 'PAYMENT_REQUIRED',
                    'status': subscription.plan_status,
                    'billing_portal_url': url_for('payments.billing_portal', _external=True)
                }), 402
            else:
                # Plus de crédits
                return jsonify({
                    'success': False,
                    'error': 'No forge credits remaining. Please upgrade your plan or wait for monthly renewal.',
                    'code': 'INSUFFICIENT_CREDITS',
                    'credits_remaining': subscription.forge_credits if subscription else 0,
                    'upgrade_url': url_for('payments.pricing_page', _external=True)
                }), 402
        
        return f(*args, **kwargs)
    return decorated_function


def require_api_access(f):
    """
    Décorateur vérifiant que l'utilisateur a accès à l'API.
    Similaire à require_forge_credits mais pour les endpoints API.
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
        
        # Vérifier l'accès à l'API
        if not has_access_to_api(user_id):
            subscription = Subscription.query.filter_by(user_id=user_id).first()
            
            if subscription and subscription.plan_type not in ['api_dev', 'api_scale']:
                return jsonify({
                    'success': False,
                    'error': 'API access requires an API plan. Please upgrade your subscription.',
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
                    'error': f'API call limit reached ({subscription.api_calls_count}/{plan_limit}). Please upgrade your plan or wait for monthly renewal.',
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
    """
    Crée une session Stripe Checkout pour un abonnement.
    Body: { "plan_type": "solo_web" }
    """
    try:
        data = request.get_json()
        
        if not data or 'plan_type' not in data:
            return jsonify({
                'success': False,
                'error': 'plan_type is required'
            }), 400
        
        plan_type = data['plan_type']
        user_id = session.get('user_id')
        
        # Vérifier que le plan est valide
        valid_plans = ['solo_web', 'pro_web', 'api_dev', 'api_scale']
        if plan_type not in valid_plans:
            return jsonify({
                'success': False,
                'error': f'Invalid plan_type. Must be one of: {valid_plans}'
            }), 400
        
        # URLs de redirection personnalisables
        base_url = current_app.config.get('BASE_URL', 'https://mindusforge.com')
        success_url = data.get('success_url') or f"{base_url}/payments/payment-success?plan={plan_type}"
        cancel_url = data.get('cancel_url') or f"{base_url}/payments/payment-cancel?plan={plan_type}"
        
        # Créer la session Checkout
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


@payments_bp.route('/create-payment-intent', methods=['POST'])
@login_required
def create_payment_intent():
    """
    Crée un Payment Intent Stripe pour un paiement direct (sans Checkout).
    Body: { "plan_type": "solo_web", "email": "user@example.com", "name": "John Doe" }
    """
    try:
        data = request.get_json()
        plan_type = data.get('plan_type', 'solo_web')
        email = data.get('email')
        name = data.get('name')
        user_id = session.get('user_id')
        
        # Mapping des plans vers les prix en centimes
        plan_prices = {
            'solo_web': 2999,   # 29.99 EUR
            'pro_web': 7999,    # 79.99 EUR
            'api_dev': 19999,   # 199.99 EUR
            'api_scale': 49999  # 499.99 EUR
        }
        
        amount = plan_prices.get(plan_type, 2999)
        
        # Récupérer ou créer le client Stripe
        customer_id = get_or_create_stripe_customer(user_id)
        
        if not customer_id:
            return jsonify({'success': False, 'error': 'Failed to create Stripe customer'}), 500
        
        stripe_client = get_stripe_client()
        
        # Description du plan
        plan_names = {
            'solo_web': 'Solo Web',
            'pro_web': 'Pro Web',
            'api_dev': 'API Developer',
            'api_scale': 'API Scale'
        }
        
        # Créer le Payment Intent
        intent = stripe_client.PaymentIntent.create(
            amount=amount,
            currency='eur',
            customer=customer_id,
            metadata={
                'user_id': str(user_id),
                'plan_type': plan_type,
                'plan_name': plan_names.get(plan_type, plan_type),
                'email': email or session.get('user_email', ''),
                'name': name or session.get('user_name', '')
            },
            receipt_email=email or session.get('user_email', ''),
            description=f'Mindus Forge - {plan_names.get(plan_type, plan_type)} Subscription'
        )
        
        logger.info(f"Payment Intent créé pour user {user_id}: {intent.id}")
        
        return jsonify({
            'success': True,
            'client_secret': intent.client_secret,
            'payment_intent_id': intent.id,
            'amount': amount,
            'currency': 'eur'
        })
        
    except Exception as e:
        logger.error(f"Erreur création Payment Intent: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@payments_bp.route('/stripe-config', methods=['GET'])
def stripe_config():
    """
    Retourne la clé publique Stripe pour le frontend.
    Route publique (sans authentification).
    """
    return jsonify({
        'success': True,
        'publishable_key': current_app.config.get('STRIPE_PUBLISHABLE_KEY', ''),
        'is_configured': bool(current_app.config.get('STRIPE_PUBLISHABLE_KEY'))
    })


@payments_bp.route('/payment-page', methods=['GET'])
def payment_page():
    """
    Affiche la page de paiement pour un plan spécifique.
    Query params: ?plan=solo_web
    """
    plan = request.args.get('plan', 'solo_web')
    valid_plans = ['solo_web', 'pro_web', 'api_dev', 'api_scale']
    
    if plan not in valid_plans:
        plan = 'solo_web'
    
    # Passer la clé publique Stripe au template
    stripe_publishable_key = current_app.config.get('STRIPE_PUBLISHABLE_KEY', '')
    
    return render_template('payment.html', 
                          plan=plan, 
                          stripe_key=stripe_publishable_key,
                          base_url=current_app.config.get('BASE_URL', ''))


@payments_bp.route('/checkout-redirect', methods=['GET'])
def checkout_redirect():
    """
    Redirige vers Stripe Checkout après sélection du plan.
    Query params: ?plan=solo_web
    """
    plan = request.args.get('plan', 'solo_web')
    valid_plans = ['solo_web', 'pro_web', 'api_dev', 'api_scale']
    
    if plan not in valid_plans:
        return redirect(url_for('payments.pricing_page'))
    
    # Si l'utilisateur n'est pas connecté, stocker le plan et rediriger vers login
    if not session.get('user_id'):
        session['pending_plan'] = plan
        session['redirect_after_login'] = url_for('payments.checkout_redirect', plan=plan)
        return redirect(url_for('connect'))
    
    base_url = current_app.config.get('BASE_URL', 'https://mindusforge.com')
    success_url = f"{base_url}/payments/payment-success?plan={plan}"
    cancel_url = f"{base_url}/payments/payment-cancel?plan={plan}"
    
    result = create_checkout_session(
        user_id=session.get('user_id'),
        plan_type=plan,
        success_url=success_url,
        cancel_url=cancel_url
    )
    
    if result and result.get('url'):
        return redirect(result['url'])
    else:
        return redirect(url_for('payments.pricing_page'))


@payments_bp.route('/webhook', methods=['POST'])
def webhook():
    """
    Webhook Stripe pour les notifications de paiement.
    Route publique (sans authentification session).
    """
    payload = request.get_data(as_text=False)
    sig_header = request.headers.get('Stripe-Signature', '')
    webhook_secret = current_app.config.get('STRIPE_WEBHOOK_SECRET')
    
    if not webhook_secret:
        logger.error("STRIPE_WEBHOOK_SECRET non configurée")
        return jsonify({'error': 'Webhook secret not configured'}), 500
    
    success, message = handle_stripe_webhook(payload, sig_header, webhook_secret)
    
    if success:
        return jsonify({'status': 'success', 'message': message}), 200
    else:
        return jsonify({'status': 'error', 'message': message}), 400


@payments_bp.route('/portal', methods=['GET'])
@login_required
def billing_portal():
    """
    Redirige l'utilisateur vers le portail client Stripe.
    """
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
    """
    Récupère les informations d'abonnement de l'utilisateur courant.
    """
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
    """
    Récupère le nombre de crédits Forge restants.
    """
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
    """
    Utilise un crédit Forge.
    Route interne pour décrémenter le compteur après une génération.
    """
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
    """
    Page des tarifs (redirection vers la page statique).
    """
    base_url = current_app.config.get('BASE_URL', 'https://mindusforge.com')
    return redirect(f"{base_url}/pricing")


@payments_bp.route('/plans', methods=['GET'])
def get_plans():
    """
    Récupère la liste des plans disponibles avec leurs caractéristiques.
    """
    plans = {
        'free_tier': {
            'name': 'Gratuit',
            'price_monthly': 0,
            'price_yearly': 0,
            'forge_credits': 1,
            'api_calls': 0,
            'features': [
                '1 génération Forge (push Git)',
                'Chat illimité avec IA',
                'Accès aux dépôts publics',
                'Support communautaire'
            ]
        },
        'solo_web': {
            'name': 'Solo Web',
            'price_monthly': 29.99,
            'price_yearly': 299.99,
            'forge_credits': 100,
            'api_calls': 0,
            'features': [
                '100 générations Forge / mois',
                'Chat illimité avec IA',
                'Accès aux dépôts publics/privés',
                'Support prioritaire',
                'Export de projets',
                '1 repository actif'
            ]
        },
        'pro_web': {
            'name': 'Pro Web',
            'price_monthly': 79.99,
            'price_yearly': 799.99,
            'forge_credits': 500,
            'api_calls': 0,
            'features': [
                '500 générations Forge / mois',
                'Chat illimité avec IA',
                'Accès aux dépôts publics/privés',
                'Support prioritaire',
                'Export de projets',
                '5 repositories actifs',
                'Prompt Enhancer IA'
            ]
        },
        'api_dev': {
            'name': 'API Developer',
            'price_monthly': 199.99,
            'price_yearly': 1999.99,
            'forge_credits': 2000,
            'api_calls': 100,
            'features': [
                '2000 générations Forge / mois',
                '100 appels API / mois',
                'Chat illimité avec IA',
                'Accès complet à l\'API REST',
                'Support technique dédié',
                'Webhooks personnalisés',
                'Repositories illimités'
            ]
        },
        'api_scale': {
            'name': 'API Scale',
            'price_monthly': 499.99,
            'price_yearly': 4999.99,
            'forge_credits': 10000,
            'api_calls': 500,
            'features': [
                '10000 générations Forge / mois',
                '500 appels API / mois',
                'Chat illimité avec IA',
                'Accès complet à l\'API REST',
                'Support technique dédié 24/7',
                'Webhooks personnalisés',
                'SLA garanti 99.9%',
                'SSO',
                'On-premise possible'
            ]
        }
    }
    
    return jsonify({
        'success': True,
        'plans': plans
    })


@payments_bp.route('/webhook-test', methods=['POST'])
def webhook_test():
    """
    Endpoint de test pour les webhooks Stripe (sans vérification de signature).
    À utiliser uniquement en développement.
    """
    if current_app.config.get('ENV') == 'production':
        return jsonify({'error': 'Not available in production'}), 403
    
    payload = request.get_json()
    logger.info(f"Webhook test received: {payload}")
    
    event_type = payload.get('type') if payload else None
    
    if event_type == 'checkout.session.completed':
        logger.info("TEST: Checkout session completed")
    elif event_type == 'invoice.paid':
        logger.info("TEST: Invoice paid")
    elif event_type == 'invoice.payment_failed':
        logger.info("TEST: Payment failed")
    
    return jsonify({'status': 'test_success', 'received': True}), 200


# ============================================================
# ROUTES DE GESTION DES SESSIONS DE PAIEMENT PENDING
# ============================================================

@payments_bp.route('/pending-plan', methods=['GET'])
def get_pending_plan():
    """
    Récupère le plan en attente après login.
    """
    pending_plan = session.pop('pending_plan', None)
    redirect_url = session.pop('redirect_after_login', None)
    
    return jsonify({
        'success': True,
        'pending_plan': pending_plan,
        'redirect_url': redirect_url
    })


@payments_bp.route('/payment-success', methods=['GET'])
def payment_success():
    """
    Page de confirmation de paiement réussi.
    """
    plan = request.args.get('plan', '')
    session_id = request.args.get('session_id', '')
    
    return render_template('payment_success.html', 
                          plan=plan,
                          session_id=session_id)


@payments_bp.route('/payment-cancel', methods=['GET'])
def payment_cancel():
    """
    Page d'annulation de paiement.
    """
    plan = request.args.get('plan', '')
    session_id = request.args.get('session_id', '')
    
    return render_template('payment_cancel.html', 
                          plan=plan,
                          session_id=session_id)

@payments_bp.route('/credits', methods=['GET'])
@login_required
def credits_page():
    """Affiche la page de gestion des crédits."""
    return render_template('credits.html')


@payments_bp.route('/confirm-subscription', methods=['POST'])
@login_required
def confirm_subscription():
    """
    Confirme l'abonnement après un paiement réussi.
    Met à jour les crédits et le statut dans la base.
    """
    try:
        data = request.get_json()
        plan_type = data.get('plan', 'solo_web')
        session_id = data.get('session_id', '')
        user_id = session.get('user_id')
        
        # Mettre à jour l'abonnement dans la base
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            subscription = Subscription(user_id=user_id)
            db.session.add(subscription)
        
        # Crédits selon le plan
        plan_credits = {
            'solo_web': 100,
            'pro_web': 500,
            'api_dev': 2000,
            'api_scale': 10000
        }
        
        subscription.plan_type = plan_type
        subscription.plan_status = 'active'
        subscription.forge_credits = plan_credits.get(plan_type, 100)
        subscription.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(f"Subscription confirmed for user {user_id}: {plan_type}")
        
        return jsonify({
            'success': True,
            'message': 'Subscription confirmed successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error confirming subscription: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@payments_bp.route('/feedback/cancel-payment', methods=['POST'])
def cancel_payment_feedback():
    """
    Enregistre le feedback d'annulation de paiement.
    """
    try:
        data = request.get_json()
        reason = data.get('reason')
        other_text = data.get('other_text')
        
        # Logger le feedback
        logger.info(f"Payment cancellation feedback: reason={reason}, other={other_text}")
        
        # Optionnel: sauvegarder en base de données
        # feedback = PaymentFeedback(reason=reason, other_text=other_text, ...)
        # db.session.add(feedback)
        # db.session.commit()
        
        return jsonify({'success': True})
        
    except Exception as e:
        logger.error(f"Error saving feedback: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

"""
Routes Admin - Interface d'administration Mindus Forge
Sécurisée avec CODE D'ACCÈS ADMIN (variable d'environnement).
Gestion des utilisateurs, codes VIP, statistiques, configuration,
ET GESTION COMPLÈTE DES MESSAGES UTILISATEURS (CONTACT MESSAGES)
AVEC SUPPORT DE L'ASSIGNATION DES CODES VIP À UN EMAIL UTILISATEUR.
AVEC GESTION DES ALERTES DE SÉCURITÉ VIP.
🆕🆕🆕 NOUVEAU: GESTION DES PROFILS UTILISATEURS (INITIALISATION AUTO)
🆕🆕🆕🆕 NOUVEAU: GESTION DES CLÉS API (LISTE, STATS, RÉVOCATION, SUPPRESSION)
🆕🆕🆕🆕🆕 NOUVEAU: GESTION COMPLÈTE DES JOBS (VOIR CODE SOURCE + TÉLÉCHARGER ZIP)
"""

from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, Response, current_app
from functools import wraps
import logging
import os
import io
import zipfile
import json
import re
from datetime import datetime, timedelta
import csv
from io import StringIO

from handlers import (
    admin_required,
    is_admin_user,
    is_authorized_admin,
    is_super_admin,
    verify_admin_access_code,
    create_admin_session,
    is_admin_session_valid,
    get_admin_users,
    update_user_by_admin,
    delete_user_by_admin,
    suspend_user,
    get_admin_stats,
    add_authorized_admin,
    remove_authorized_admin,
    get_authorized_admins,
    remove_authorized_admin_by_email
)
from models import (
    db, User, Subscription, VipCode, AuthorizedAdmin, ContactMessage,
    Notification, UserProfile,
    ApiKey,           # 🆕 Nécessaire pour la gestion des clés API
    JobOffer,         # 🆕 Nécessaire pour la gestion des jobs
    JobSiteTemplate,  # 🆕 Nécessaire pour accéder au code généré par l'IA
)

logger = logging.getLogger(__name__)

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


def rollback_db_session():
    """Fonction utilitaire pour nettoyer les transactions PostgreSQL avortées."""
    try:
        db.session.rollback()
    except Exception:
        pass


def super_admin_required(f):
    """Décorateur pour les routes réservées au SUPER ADMIN."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        try:
            rollback_db_session()
        except:
            pass
        
        user_id = session.get('user_id')
        
        if not user_id:
            return redirect(url_for('connect'))
        
        if not is_super_admin(user_id):
            logger.warning(f"⛔ Tentative d'accès super admin par user {user_id}")
            return jsonify({'success': False, 'error': 'Accès réservé au super administrateur'}), 403
        
        return f(*args, **kwargs)
    return decorated_function


def slugify(text):
    """Convertit une chaîne en slug safe pour nom de fichier."""
    if not text:
        return 'untitled'
    text = str(text).lower().strip()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[-\s]+', '-', text)
    return text[:60] or 'untitled'


# ==================== ROUTES HTML ====================

@admin_bp.route('/login', methods=['GET', 'POST'])
def admin_login_page():
    """
    Page de connexion admin.
    L'admin doit entrer le code d'accès stocké dans ADMIN_ACCESS_CODE.
    """
    try:
        rollback_db_session()
    except:
        pass
    
    user_id = session.get('user_id')
    
    if not user_id:
        return redirect(url_for('connect'))
    
    # Vérifier que l'utilisateur est un admin autorisé
    if not is_authorized_admin(user_id):
        admin_email = os.environ.get('ADMIN_EMAIL', 'non configuré')
        error_msg = f"⛔ ACCÈS REFUSÉ - Email autorisé: {admin_email}"
        logger.warning(f"⛔ Accès refusé à /admin/login pour user {user_id}")
        return render_template('admin_login.html', error=error_msg, denied=True)
    
    # Si déjà connecté, rediriger vers le dashboard
    if is_admin_session_valid(user_id):
        return redirect(url_for('admin.admin_dashboard'))
    
    if request.method == 'POST':
        access_code = request.form.get('access_code', '').strip()
        
        if not access_code:
            return render_template('admin_login.html', error="Code d'accès requis")
        
        if not os.environ.get('ADMIN_ACCESS_CODE', '').strip():
            logger.error("❌ ADMIN_ACCESS_CODE n'est pas défini dans les variables d'environnement")
            return render_template(
                'admin_login.html',
                error="ADMIN_ACCESS_CODE n'est pas configuré sur le serveur (variables d'environnement)."
            )

        # Vérifier le code d'accès
        if verify_admin_access_code(access_code):
            if create_admin_session(user_id):
                logger.info(f"✅ Admin connecté avec code d'accès - user {user_id}")
                return redirect(url_for('admin.admin_dashboard'))
            else:
                return render_template('admin_login.html', error="Erreur création session")
        else:
            logger.warning(f"⚠️ Tentative de connexion admin avec code incorrect - user {user_id}")
            return render_template('admin_login.html', error="Code d'accès incorrect")
    
    return render_template('admin_login.html')


@admin_bp.route('/logout')
def admin_logout():
    """Déconnexion de la session admin."""
    try:
        rollback_db_session()
    except:
        pass
    
    session.pop('admin_authenticated', None)
    session.pop('admin_authenticated_at', None)
    logger.info("👤 Admin déconnecté")
    return redirect(url_for('dashboard'))


@admin_bp.route('/')
@admin_required
def admin_dashboard():
    """Dashboard admin principal."""
    return render_template('admin_dashboard.html')


# ==================== ROUTES API UTILISATEURS ====================

@admin_bp.route('/api/users', methods=['GET'])
@admin_required
def api_get_users():
    """Récupère la liste des utilisateurs avec pagination."""
    try:
        rollback_db_session()
        
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        search = request.args.get('search', None)
        plan_filter = request.args.get('plan_filter', None)
        
        result = get_admin_users(page, per_page, search, plan_filter)
        # Pour le bouton « Supprimer » : seul le Super Admin peut supprimer, et jamais son propre compte.
        result['current_user_id'] = session.get('user_id')
        result['can_delete_users'] = is_super_admin(session.get('user_id'))
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Erreur API get_users: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/users/<int:user_id>', methods=['PUT'])
@admin_required
def api_update_user(user_id):
    """Met à jour un utilisateur."""
    try:
        rollback_db_session()
        
        data = request.get_json()
        
        if user_id == session.get('user_id') and 'is_admin' in data and not data['is_admin']:
            return jsonify({'success': False, 'error': "Vous ne pouvez pas retirer vos propres droits admin"}), 400
        
        result = update_user_by_admin(user_id, data)
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Erreur API update_user: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/users/<int:user_id>', methods=['DELETE'])
@admin_required
def api_delete_user(user_id):
    """Supprime un utilisateur."""
    try:
        rollback_db_session()
        
        if user_id == session.get('user_id'):
            return jsonify({'success': False, 'error': "Vous ne pouvez pas supprimer votre propre compte"}), 400
        
        result = delete_user_by_admin(user_id)
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Erreur API delete_user: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/users/<int:user_id>/suspend', methods=['POST'])
@admin_required
def api_suspend_user(user_id):
    """Suspend ou réactive un utilisateur."""
    try:
        rollback_db_session()
        
        data = request.get_json()
        suspend = data.get('suspend', False)
        
        if suspend and user_id == session.get('user_id'):
            return jsonify({'success': False, 'error': "Vous ne pouvez pas suspendre votre propre compte"}), 400
        
        result = suspend_user(user_id, suspend)
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Erreur API suspend_user: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/users/<int:user_id>/restrict', methods=['POST'])
@admin_required
def api_restrict_user(user_id):
    """Restreint un utilisateur (blocage complet)."""
    try:
        rollback_db_session()
        
        data = request.get_json()
        restrict = data.get('restrict', False)
        
        if restrict and user_id == session.get('user_id'):
            return jsonify({'success': False, 'error': "Vous ne pouvez pas restreindre votre propre compte"}), 400
        
        user = User.query.get(user_id)
        if not user:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        
        user.is_active = not restrict
        user.is_restricted = restrict
        
        db.session.commit()
        
        status = "restreint" if restrict else "dérestreint"
        logger.info(f"👤 Admin a {status} user {user_id}")
        
        return jsonify({'success': True, 'message': f'User {status} successfully'})
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur API restrict_user: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


# ==================== ROUTES ADMIN MANAGEMENT ====================

@admin_bp.route('/api/admins', methods=['GET'])
@super_admin_required
def api_get_admins():
    """Récupère la liste des administrateurs autorisés."""
    try:
        rollback_db_session()
        admins = get_authorized_admins()
        return jsonify({'success': True, 'admins': admins})
        
    except Exception as e:
        logger.error(f"Erreur API get_admins: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/admins', methods=['POST'])
@super_admin_required
def api_add_admin():
    """Ajoute un nouvel administrateur."""
    try:
        rollback_db_session()
        
        data = request.get_json()
        email = data.get('email', '').strip().lower()
        
        if not email:
            return jsonify({'success': False, 'error': 'Email requis'}), 400
        
        user = User.query.filter(
            db.or_(
                User.email == email,
                User.custom_email == email
            )
        ).first()
        
        if not user:
            return jsonify({'success': False, 'error': f'Aucun utilisateur trouvé avec {email}'}), 404
        
        if add_authorized_admin(user.id, email):
            logger.info(f"✅ Super Admin a ajouté {email}")
            return jsonify({'success': True, 'message': f'{email} ajouté comme administrateur'})
        else:
            return jsonify({'success': False, 'error': 'Cet utilisateur est déjà administrateur'}), 400
        
    except Exception as e:
        logger.error(f"Erreur API add_admin: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/admins/<int:admin_id>', methods=['DELETE'])
@super_admin_required
def api_remove_admin(admin_id):
    """Supprime un administrateur de la liste."""
    try:
        rollback_db_session()
        
        admin_entry = AuthorizedAdmin.query.get(admin_id)
        if not admin_entry:
            return jsonify({'success': False, 'error': 'Administrateur non trouvé'}), 404
        
        super_admin_email = os.environ.get('ADMIN_EMAIL', '')
        if admin_entry.email == super_admin_email:
            return jsonify({'success': False, 'error': 'Vous ne pouvez pas supprimer le Super Administrateur'}), 400
        
        if remove_authorized_admin(admin_id):
            logger.info(f"✅ Super Admin a supprimé {admin_entry.email}")
            return jsonify({'success': True, 'message': 'Administrateur supprimé'})
        else:
            return jsonify({'success': False, 'error': 'Erreur lors de la suppression'}), 500
        
    except Exception as e:
        logger.error(f"Erreur API remove_admin: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/admins/<int:user_id>/make-admin', methods=['POST'])
@super_admin_required
def api_make_admin(user_id):
    """Rend un utilisateur administrateur."""
    try:
        rollback_db_session()
        
        user = User.query.get(user_id)
        if not user:
            return jsonify({'success': False, 'error': 'Utilisateur non trouvé'}), 404
        
        email = user.custom_email or user.email
        
        if add_authorized_admin(user_id, email):
            logger.info(f"✅ Super Admin a promu user {user_id}")
            return jsonify({'success': True, 'message': f'{email} est maintenant administrateur'})
        else:
            return jsonify({'success': False, 'error': 'Cet utilisateur est déjà administrateur'}), 400
        
    except Exception as e:
        logger.error(f"Erreur API make_admin: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/admins/<int:user_id>/remove-admin', methods=['POST'])
@super_admin_required
def api_remove_admin_role(user_id):
    """Retire les droits administrateur."""
    try:
        rollback_db_session()
        
        user = User.query.get(user_id)
        if not user:
            return jsonify({'success': False, 'error': 'Utilisateur non trouvé'}), 404
        
        email = user.custom_email or user.email
        
        super_admin_email = os.environ.get('ADMIN_EMAIL', '')
        if email == super_admin_email:
            return jsonify({'success': False, 'error': 'Vous ne pouvez pas retirer les droits du Super Admin'}), 400
        
        if remove_authorized_admin_by_email(email):
            user.is_admin = False
            user.admin_has_set_password = False
            user.admin_password_hash = None
            db.session.commit()
            
            logger.info(f"✅ Super Admin a retiré les droits admin à {email}")
            return jsonify({'success': True, 'message': f'Droits admin retirés à {email}'})
        else:
            return jsonify({'success': False, 'error': 'Cet utilisateur n\'est pas administrateur'}), 400
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur API remove_admin_role: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


# ==================== ROUTES STATS ET VIP ====================

@admin_bp.route('/api/stats', methods=['GET'])
@admin_required
def api_get_stats():
    """Récupère les statistiques globales."""
    try:
        rollback_db_session()
        stats = get_admin_stats()
        return jsonify(stats)
        
    except Exception as e:
        logger.error(f"Erreur API get_stats: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/vip-codes', methods=['GET'])
@admin_required
def api_get_vip_codes():
    """Récupère tous les codes VIP."""
    try:
        rollback_db_session()
        from payments_handlers import get_all_vip_codes
        codes = get_all_vip_codes()
        return jsonify({'success': True, 'codes': codes})
        
    except Exception as e:
        logger.error(f"Erreur API get_vip_codes: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/vip-codes', methods=['POST'])
@admin_required
def api_create_vip_code():
    """
    Crée un nouveau code VIP.
    Supporte l'assignation à un email utilisateur spécifique.
    Body: {
        plan_type: 'vip_solo' | 'vip_pro' | 'vip_enterprise',
        max_uses: int (default: 1),
        expires_days: int (optional),
        assigned_email: str (optional) - Email de l'utilisateur cible
    }
    """
    try:
        rollback_db_session()
        
        data = request.get_json()
        plan_type = data.get('plan_type', 'vip_solo')
        max_uses = data.get('max_uses', 1)
        expires_days = data.get('expires_days', None)
        assigned_email = data.get('assigned_email', '').strip().lower()
        
        # Valider le plan_type
        valid_plans = ['vip_solo', 'vip_pro', 'vip_enterprise']
        if plan_type not in valid_plans:
            return jsonify({
                'success': False, 
                'error': f'Plan type invalide. Choisissez parmi: {", ".join(valid_plans)}'
            }), 400
        
        # ============================================================
        # VALIDER QUE L'EMAIL EXISTE DANS LA BASE DE DONNÉES
        # ============================================================
        if assigned_email:
            if '@' not in assigned_email or '.' not in assigned_email:
                return jsonify({
                    'success': False,
                    'error': f'Format d\'email invalide: "{assigned_email}"'
                }), 400
            
            user = User.query.filter(
                db.or_(
                    db.func.lower(User.email) == assigned_email,
                    db.func.lower(User.custom_email) == assigned_email
                )
            ).first()
            
            if not user:
                return jsonify({
                    'success': False,
                    'error': f'Utilisateur avec l\'email "{assigned_email}" non trouvé. Vérifiez l\'adresse email.'
                }), 404
            
            # L'activation compare avec custom_email (sinon email) : on assigne cette adresse-là.
            primary_email = (user.custom_email or user.email or '').strip().lower()
            if primary_email and 'noreply' not in primary_email:
                assigned_email = primary_email
            
            logger.info(f"✅ Code VIP sera assigné à l'utilisateur {user.id} ({user.name or user.username}) - {assigned_email}")
        else:
            logger.info(f"ℹ️ Code VIP sans restriction d'email (utilisable par tout le monde)")
        
        # Valider max_uses
        try:
            max_uses = int(max_uses)
            if max_uses < 1:
                max_uses = 1
            if max_uses > 1000:
                max_uses = 1000
        except (ValueError, TypeError):
            max_uses = 1
        
        # Valider expires_days
        if expires_days:
            try:
                expires_days = int(expires_days)
                if expires_days < 1:
                    expires_days = None
            except (ValueError, TypeError):
                expires_days = None
        
        from payments_handlers import create_vip_code
        result = create_vip_code(
            plan_type=plan_type,
            max_uses=max_uses,
            expires_days=expires_days,
            assigned_email=assigned_email if assigned_email else None
        )
        
        if result:
            logger.info(f"✅ Code VIP créé: {result.get('code')} (plan: {plan_type}, assigné à: {assigned_email or 'aucun'})")
            return jsonify({
                'success': True,
                'code': result,
                'message': f'Code VIP généré avec succès {"pour " + assigned_email if assigned_email else "(sans restriction)"}'
            })
        else:
            return jsonify({
                'success': False,
                'error': 'Erreur lors de la création du code VIP'
            }), 500
        
    except Exception as e:
        logger.error(f"❌ Erreur API create_vip_code: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/vip-codes/<int:code_id>', methods=['DELETE'])
@admin_required
def api_delete_vip_code(code_id):
    """Supprime un code VIP."""
    try:
        rollback_db_session()
        from payments_handlers import delete_vip_code
        result = delete_vip_code(code_id)
        return jsonify({'success': result})
        
    except Exception as e:
        logger.error(f"Erreur API delete_vip_code: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


# Format d'adresse accepté pour l'envoi d'un code VIP.
_VIP_EMAIL_RE = re.compile(r"^[^@\s<>,;\"]+@[^@\s<>,;\"]+\.[^@\s<>,;\"]+$")
_VIP_PLAN_LABELS = {'vip_solo': 'VIP Solo', 'vip_pro': 'VIP Pro', 'vip_enterprise': 'VIP Enterprise'}


@admin_bp.route('/api/vip-codes/<int:code_id>/send', methods=['POST'])
@admin_required
def api_send_vip_code(code_id):
    """
    Envoie un code VIP existant par e-mail.
    Body: { email: str (optionnel si le code est assigné), message: str (optionnel, 500 car. max) }
    """
    def fail(error, status=400):
        return jsonify({'success': False, 'error': error}), status

    try:
        rollback_db_session()
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return fail('Invalid request')

        vip_code = VipCode.query.get(code_id)
        if not vip_code:
            return fail('VIP code not found', 404)
        if vip_code.is_expired():
            return fail('This VIP code has expired')
        used = vip_code.used_count or 0
        max_uses = vip_code.max_uses or 1
        if used >= max_uses:
            return fail('This VIP code has already been fully used')

        assigned = (vip_code.assigned_email or '').strip().lower()
        email = str(data.get('email') or assigned).strip().lower()
        if not email or len(email) > 254 or not _VIP_EMAIL_RE.match(email):
            return fail('Please enter a valid email address')
        if email.endswith('@users.noreply.github.com'):
            return fail('This GitHub no-reply address cannot receive emails')
        if assigned and email != assigned:
            return fail(f'This code is reserved for {assigned}: it can only be sent to that address')

        import mailer
        if not mailer.is_configured():
            return fail('Email is not configured on the server: set MAIL_FROM and RESEND_API_KEY, '
                        'BREVO_API_KEY or SMTP_HOST', 503)

        user = User.query.filter(
            db.or_(db.func.lower(User.email) == email, db.func.lower(User.custom_email) == email)
        ).first()
        first_name = ''
        if user:
            full = (user.name or user.username or '').strip()
            first_name = full.split()[0] if full else ''

        import credits_wallet
        credits = credits_wallet.plan_credits(vip_code.plan_type) * credits_wallet.VIP_MONTHS_OF_CREDITS
        base_url = (current_app.config.get('BASE_URL') or request.host_url).rstrip('/')

        sent = mailer.send_vip_code_email(
            email, first_name, vip_code.code,
            _VIP_PLAN_LABELS.get(vip_code.plan_type, vip_code.plan_type),
            credits, f'{base_url}/vip',
            expires_at=vip_code.expires_at,
            remaining_uses=max_uses - used,
            personal=bool(assigned),
            message=str(data.get('message') or ''),
        )
        if not sent:
            return fail('The email could not be sent. Check the server logs (mailer).', 502)

        logger.info(f"📧 Code VIP #{vip_code.id} envoyé à {email} par admin {session.get('user_id')}")
        return jsonify({'success': True, 'sent_to': email, 'message': f'VIP code sent to {email}'})

    except Exception as e:
        logger.error(f"Erreur API send_vip_code: {e}")
        rollback_db_session()
        return fail('Unexpected error while sending the code', 500)


@admin_bp.route('/api/users/search', methods=['GET'])
@admin_required
def api_search_users():
    """
    Recherche des utilisateurs par email ou nom pour l'autocomplétion.
    Utilisé dans le formulaire de création de code VIP.
    Query params: q (search term), limit (default: 10)
    """
    try:
        rollback_db_session()
        
        search_term = request.args.get('q', '').strip().lower()
        limit = request.args.get('limit', 10, type=int)
        limit = min(limit, 50)
        
        if not search_term or len(search_term) < 2:
            return jsonify({'success': True, 'users': []})
        
        search_pattern = f"%{search_term}%"
        users = User.query.filter(
            db.or_(
                db.func.lower(User.email).ilike(search_pattern),
                db.func.lower(User.custom_email).ilike(search_pattern),
                db.func.lower(User.name).ilike(search_pattern),
                db.func.lower(User.username).ilike(search_pattern)
            )
        ).limit(limit).all()
        
        results = []
        for user in users:
            email = user.custom_email or user.email
            if email and '@users.noreply.github.com' in email:
                email = None
            
            results.append({
                'id': user.id,
                'email': email,
                'name': user.name or user.username or 'Utilisateur sans nom',
                'username': user.username,
                'platform': user.platform,
                'avatar_url': user.avatar_url
            })
        
        return jsonify({
            'success': True,
            'users': results,
            'count': len(results)
        })
        
    except Exception as e:
        logger.error(f"Erreur API search_users: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES: ALERTES DE SÉCURITÉ VIP
# ============================================================

@admin_bp.route('/api/security/alerts', methods=['GET'])
@admin_required
def api_security_alerts():
    """
    Récupère toutes les alertes de sécurité VIP pour l'admin dashboard.
    Retourne toutes les notifications de type 'vip_security_alert' avec pagination.
    """
    try:
        rollback_db_session()
        
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        per_page = min(per_page, 100)
        
        query = Notification.query.filter_by(type='vip_security_alert')
        total_count = query.count()
        
        pagination = query.order_by(Notification.created_at.desc()).paginate(
            page=page, per_page=per_page, error_out=False
        )
        
        alerts = []
        for notif in pagination.items:
            alert_dict = notif.to_dict()
            
            owner = User.query.get(notif.user_id)
            if owner:
                alert_dict['owner_email'] = owner.custom_email or owner.email
                alert_dict['owner_name'] = owner.name or owner.username
                alert_dict['owner_id'] = owner.id
            else:
                alert_dict['owner_email'] = 'Unknown'
                alert_dict['owner_name'] = 'Unknown User'
                alert_dict['owner_id'] = None
            
            extra = notif.extra_data or {}
            alert_dict['masked_code'] = extra.get('masked_code', extra.get('code', 'N/A')[-4:] if extra.get('code') else 'N/A')
            alert_dict['attempted_email'] = extra.get('attempted_email', 'Unknown')
            alert_dict['attempted_ip'] = extra.get('attempted_ip', 'N/A')
            
            alerts.append(alert_dict)
        
        total_pages = (total_count + per_page - 1) // per_page if total_count > 0 else 1
        
        return jsonify({
            'success': True,
            'alerts': alerts,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total': total_count,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            }
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur API security_alerts: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/security/alerts/stats', methods=['GET'])
@admin_required
def api_security_alerts_stats():
    """
    Récupère les statistiques des alertes de sécurité VIP.
    """
    try:
        rollback_db_session()
        
        total = Notification.query.filter_by(type='vip_security_alert').count()
        unread = Notification.query.filter_by(type='vip_security_alert', is_read=False).count()
        resolved = Notification.query.filter_by(type='vip_security_alert', is_read=True).count()
        critical = unread
        
        return jsonify({
            'success': True,
            'stats': {
                'total': total,
                'unread': unread,
                'resolved': resolved,
                'critical': critical
            }
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur API security_alerts_stats: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/security/alerts/<int:alert_id>/resolve', methods=['PUT'])
@admin_required
def api_security_alert_resolve(alert_id):
    """
    Marque une alerte de sécurité comme résolue (lue).
    """
    try:
        rollback_db_session()
        
        notification = Notification.query.get(alert_id)
        
        if not notification:
            return jsonify({'success': False, 'error': 'Alert not found'}), 404
        
        if notification.type != 'vip_security_alert':
            return jsonify({'success': False, 'error': 'Not a security alert'}), 400
        
        notification.is_read = True
        notification.read_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"✅ Security alert {alert_id} marked as resolved")
        
        return jsonify({
            'success': True,
            'message': 'Alert marked as resolved'
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur API security_alert_resolve: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/security/alerts/resolve-all', methods=['PUT'])
@admin_required
def api_security_alerts_resolve_all():
    """
    Marque toutes les alertes de sécurité comme résolues (lues).
    """
    try:
        rollback_db_session()
        
        now = datetime.utcnow()
        
        updated = Notification.query.filter_by(
            type='vip_security_alert',
            is_read=False
        ).update({
            'is_read': True,
            'read_at': now
        })
        
        db.session.commit()
        
        logger.info(f"✅ {updated} security alerts marked as resolved")
        
        return jsonify({
            'success': True,
            'message': f'{updated} alerts marked as resolved',
            'updated_count': updated
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur API security_alerts_resolve_all: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES: CONFIGURATION GLOBALE
# ============================================================

@admin_bp.route('/api/settings', methods=['GET', 'PUT'])
@admin_required
def api_settings():
    """Récupère ou met à jour la configuration globale."""
    try:
        rollback_db_session()
    except:
        pass
    
    if request.method == 'GET':
        return jsonify({
            'success': True,
            'settings': {
                'default_credits': 1,
                'maintenance_mode': False,
                'allow_registrations': True,
                'max_repos_per_user': 100,
                'default_api_rate_limit': 60
            }
        })
    else:
        try:
            data = request.get_json()
            logger.info(f"Configuration mise à jour par admin: {data}")
            return jsonify({'success': True})
        except Exception as e:
            logger.error(f"Erreur API update_settings: {e}")
            return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES: GESTION DES MESSAGES UTILISATEURS (CONTACT)
# ============================================================

@admin_bp.route('/api/messages/stats', methods=['GET'])
@admin_required
def api_messages_stats():
    """
    Récupère les statistiques des messages de contact.
    Utilisé par le dashboard admin pour afficher les compteurs.
    """
    try:
        rollback_db_session()
        
        now = datetime.utcnow()
        seven_days_ago = now - timedelta(days=7)
        
        stats = {
            'total': ContactMessage.query.count(),
            'unread': ContactMessage.query.filter_by(status='unread').count(),
            'read': ContactMessage.query.filter_by(status='read').count(),
            'replied': ContactMessage.query.filter_by(status='replied').count(),
            'archived': ContactMessage.query.filter_by(status='archived').count(),
            'spam': ContactMessage.query.filter_by(status='spam').count(),
            'recent_7days': ContactMessage.query.filter(
                ContactMessage.created_at >= seven_days_ago
            ).count()
        }
        
        return jsonify({'success': True, 'stats': stats})
        
    except Exception as e:
        logger.error(f"Erreur API messages_stats: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/messages', methods=['GET'])
@admin_required
def api_messages_list():
    """
    Récupère la liste paginée des messages de contact.
    Supporte la recherche, le filtrage par statut et la pagination.
    """
    try:
        rollback_db_session()
        
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        status = request.args.get('status', 'all')
        search = request.args.get('search', '').strip()
        
        query = ContactMessage.query
        
        if status != 'all':
            query = query.filter_by(status=status)
        
        if search:
            search_term = f"%{search}%"
            query = query.filter(
                db.or_(
                    ContactMessage.name.ilike(search_term),
                    ContactMessage.email.ilike(search_term),
                    ContactMessage.subject.ilike(search_term),
                    ContactMessage.message.ilike(search_term)
                )
            )
        
        pagination = query.order_by(ContactMessage.created_at.desc()).paginate(
            page=page, per_page=per_page, error_out=False
        )
        
        messages = [msg.to_dict() for msg in pagination.items]
        
        return jsonify({
            'success': True,
            'messages': messages,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total': pagination.total,
                'total_pages': pagination.pages,
                'has_next': pagination.has_next,
                'has_prev': pagination.has_prev
            }
        })
        
    except Exception as e:
        logger.error(f"Erreur API messages_list: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/messages/<int:message_id>', methods=['GET'])
@admin_required
def api_message_detail(message_id):
    """
    Récupère les détails d'un message spécifique.
    Si le message est 'unread', le marque automatiquement comme 'read'.
    """
    try:
        rollback_db_session()
        
        message = ContactMessage.query.get(message_id)
        
        if not message:
            return jsonify({'success': False, 'error': 'Message not found'}), 404
        
        if message.status == 'unread':
            message.mark_as_read()
            db.session.commit()
            logger.info(f"📖 Message {message_id} marqué comme lu automatiquement")
        
        return jsonify({
            'success': True,
            'message': message.to_dict()
        })
        
    except Exception as e:
        logger.error(f"Erreur API message_detail: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/messages/<int:message_id>/status', methods=['PUT'])
@admin_required
def api_message_update_status(message_id):
    """
    Met à jour le statut d'un message.
    Body: { "status": "read" | "replied" | "archived" | "spam" | "unread" }
    """
    try:
        rollback_db_session()
        
        data = request.get_json()
        new_status = data.get('status')
        
        if not new_status:
            return jsonify({'success': False, 'error': 'Status is required'}), 400
        
        valid_statuses = ['unread', 'read', 'replied', 'archived', 'spam']
        if new_status not in valid_statuses:
            return jsonify({'success': False, 'error': f'Invalid status. Must be one of: {", ".join(valid_statuses)}'}), 400
        
        message = ContactMessage.query.get(message_id)
        
        if not message:
            return jsonify({'success': False, 'error': 'Message not found'}), 404
        
        old_status = message.status
        message.status = new_status
        
        if new_status == 'read' and not message.read_at:
            message.read_at = datetime.utcnow()
        elif new_status == 'replied':
            message.replied_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(f"📝 Message {message_id} changé de statut: {old_status} -> {new_status}")
        
        return jsonify({
            'success': True,
            'message': 'Status updated successfully',
            'status': new_status
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur API message_update_status: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/messages/<int:message_id>', methods=['DELETE'])
@admin_required
def api_message_delete(message_id):
    """
    Supprime définitivement un message.
    """
    try:
        rollback_db_session()
        
        message = ContactMessage.query.get(message_id)
        
        if not message:
            return jsonify({'success': False, 'error': 'Message not found'}), 404
        
        db.session.delete(message)
        db.session.commit()
        
        logger.info(f"🗑️ Message {message_id} supprimé définitivement")
        
        return jsonify({
            'success': True,
            'message': 'Message deleted successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur API message_delete: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/messages/bulk-delete', methods=['POST'])
@admin_required
def api_messages_bulk_delete():
    """
    Supprime plusieurs messages en une seule requête.
    Body: { "message_ids": [1, 2, 3, ...] }
    """
    try:
        rollback_db_session()
        
        data = request.get_json()
        message_ids = data.get('message_ids', [])
        
        if not message_ids or not isinstance(message_ids, list):
            return jsonify({'success': False, 'error': 'message_ids must be a non-empty list'}), 400
        
        deleted_count = ContactMessage.query.filter(
            ContactMessage.id.in_(message_ids)
        ).delete(synchronize_session=False)
        
        db.session.commit()
        
        logger.info(f"🗑️ {deleted_count} messages supprimés en masse")
        
        return jsonify({
            'success': True,
            'deleted_count': deleted_count,
            'message': f'{deleted_count} message(s) deleted successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur API messages_bulk_delete: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/messages/export', methods=['GET'])
@admin_required
def api_messages_export():
    """
    Exporte les messages en CSV.
    Paramètres optionnels: ?status=read (ou unread, replied, archived, spam)
    """
    try:
        rollback_db_session()
        
        status = request.args.get('status', 'all')
        
        query = ContactMessage.query
        if status != 'all':
            query = query.filter_by(status=status)
        
        messages = query.order_by(ContactMessage.created_at.desc()).all()
        
        if not messages:
            return jsonify({'success': False, 'error': 'No messages to export'}), 404
        
        output = StringIO()
        writer = csv.writer(output)
        
        writer.writerow(['ID', 'Name', 'Email', 'Subject', 'Status', 'Created At', 'Read At', 'Replied At', 'Message'])
        
        for msg in messages:
            writer.writerow([
                msg.id,
                msg.name,
                msg.email,
                msg.subject,
                msg.status,
                msg.created_at.isoformat() if msg.created_at else '',
                msg.read_at.isoformat() if msg.read_at else '',
                msg.replied_at.isoformat() if msg.replied_at else '',
                msg.message.replace('\n', ' ').replace(',', ';')
            ])
        
        output.seek(0)
        
        logger.info(f"📊 {len(messages)} messages exportés en CSV (status: {status})")
        
        return Response(
            output.getvalue(),
            mimetype='text/csv',
            headers={
                'Content-Disposition': f'attachment; filename=messages_export_{datetime.utcnow().strftime("%Y%m%d_%H%M%S")}.csv'
            }
        )
        
    except Exception as e:
        logger.error(f"Erreur API messages_export: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🆕🆕🆕 NOUVELLE ROUTE: INITIALISATION DES PROFILS UTILISATEURS
# ============================================================

@admin_bp.route('/api/init-profiles', methods=['POST'])
@admin_required
def admin_init_profiles():
    """
    Route admin pour créer des profils pour tous les utilisateurs existants.
    Accessible depuis le dashboard admin via un bouton.
    
    Returns:
        JSON avec le nombre de profils créés et rendus publics
    """
    try:
        rollback_db_session()
        
        user_id = session.get('user_id')
        
        # Vérifier les droits admin
        if not is_authorized_admin(user_id):
            logger.warning(f"⛔ Tentative d'accès à init-profiles par user {user_id} non autorisé")
            return jsonify({'success': False, 'error': 'Unauthorized - Admin access required'}), 403
        
        logger.info(f"🔧 Initialisation des profils demandée par admin {user_id}")
        
        # Récupérer tous les utilisateurs actifs
        users = User.query.filter_by(is_active=True).all()
        created_count = 0
        already_existing = 0
        
        for user in users:
            # Vérifier si un profil existe déjà
            profile = UserProfile.query.filter_by(user_id=user.id).first()
            if not profile:
                # Créer un nouveau profil avec des valeurs par défaut
                new_profile = UserProfile(
                    user_id=user.id,
                    is_public=True,
                    headline=user.bio[:100] if user.bio else f"{user.name or user.username}'s Profile",
                    last_active_at=user.last_login or datetime.utcnow(),
                    connections_count=0
                )
                db.session.add(new_profile)
                created_count += 1
            else:
                # S'assurer que le profil est public
                if not profile.is_public:
                    profile.is_public = True
                    db.session.add(profile)
                    already_existing += 1
        
        db.session.commit()
        
        logger.info(f"✅ Profils initialisés: {created_count} créés, {already_existing} déjà existants rendus publics")
        
        return jsonify({
            'success': True,
            'message': f'Profils initialisés avec succès',
            'created': created_count,
            'already_existing': already_existing,
            'total_users': len(users),
            'details': {
                'profiles_created': created_count,
                'profiles_updated_to_public': already_existing,
                'total_users_processed': len(users)
            }
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur lors de l'initialisation des profils: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🆕🆕🆕 NOUVELLE ROUTE: STATISTIQUES DES PROFILS
# ============================================================

@admin_bp.route('/api/profiles/stats', methods=['GET'])
@admin_required
def admin_profiles_stats():
    """
    Récupère les statistiques des profils utilisateurs.
    Utilisé pour afficher le nombre d'utilisateurs avec/sans profil.
    """
    try:
        rollback_db_session()
        
        total_users = User.query.filter_by(is_active=True).count()
        users_with_profile = UserProfile.query.count()
        users_without_profile = total_users - users_with_profile
        
        return jsonify({
            'success': True,
            'stats': {
                'total_users': total_users,
                'users_with_profile': users_with_profile,
                'users_without_profile': users_without_profile
            }
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur API profiles_stats: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🆕🆕🆕🆕 NOUVELLES ROUTES: GESTION DES CLÉS API (ADMIN)
# ============================================================

@admin_bp.route('/api/api-keys', methods=['GET'])
@admin_required
def api_admin_api_keys_list():
    """
    🆕 Liste PAGINÉE de toutes les clés API de tous les utilisateurs.
    
    Query params:
        - page (int, default: 1)
        - per_page (int, default: 20, max: 100)
        - search (str, optional) : filtre par nom de clé, email, ou nom user
        - status (str, optional) : 'active' | 'revoked' | 'all'
        - user_id (int, optional) : filtre par utilisateur spécifique
    """
    try:
        rollback_db_session()
        
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        per_page = min(per_page, 100)
        search = request.args.get('search', '').strip()
        status_filter = request.args.get('status', 'all')
        user_id_filter = request.args.get('user_id', None, type=int)
        
        query = db.session.query(ApiKey, User).join(
            User, ApiKey.user_id == User.id
        )
        
        if status_filter in ('active', 'revoked'):
            query = query.filter(ApiKey.status == status_filter)
        
        if user_id_filter:
            query = query.filter(ApiKey.user_id == user_id_filter)
        
        if search:
            search_pattern = f"%{search}%"
            query = query.filter(
                db.or_(
                    ApiKey.name.ilike(search_pattern),
                    User.email.ilike(search_pattern),
                    User.custom_email.ilike(search_pattern),
                    User.name.ilike(search_pattern),
                    User.username.ilike(search_pattern)
                )
            )
        
        total = query.count()
        offset = (page - 1) * per_page
        rows = query.order_by(ApiKey.created_at.desc()).offset(offset).limit(per_page).all()
        
        api_keys = []
        for api_key, user in rows:
            hashed_prefix = (api_key.hashed_key[:10] + '...') if api_key.hashed_key else 'N/A'
            
            scopes_list = []
            if api_key.scopes:
                scopes_list = [s.strip() for s in str(api_key.scopes).split(',') if s.strip()]
            
            user_email = user.custom_email or user.email
            if user_email and '@users.noreply.github.com' in user_email:
                user_email = None
            
            api_keys.append({
                'id': api_key.id,
                'name': api_key.name,
                'user_id': api_key.user_id,
                'user_email': user_email,
                'user_name': user.name or user.username or 'Unknown',
                'user_platform': user.platform,
                'user_avatar': user.avatar_url,
                'scopes': scopes_list,
                'status': api_key.status,
                'created_at': api_key.created_at.isoformat() + 'Z' if api_key.created_at else None,
                'last_used': api_key.last_used.isoformat() + 'Z' if api_key.last_used else None,
                'hashed_key_prefix': hashed_prefix,
            })
        
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        
        logger.info(
            f"🔑 [ADMIN_API_KEYS] page={page} status={status_filter} "
            f"search='{search}' → {len(api_keys)}/{total} clés"
        )
        
        return jsonify({
            'success': True,
            'api_keys': api_keys,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total': total,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1,
            }
        })
        
    except Exception as e:
        logger.error(f"❌ [ADMIN_API_KEYS] Erreur list: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/api-keys/stats', methods=['GET'])
@admin_required
def api_admin_api_keys_stats():
    """
    🆕 Statistiques globales des clés API.
    """
    try:
        rollback_db_session()
        
        now = datetime.utcnow()
        seven_days_ago = now - timedelta(days=7)
        thirty_days_ago = now - timedelta(days=30)
        
        total_keys = ApiKey.query.count()
        active_keys = ApiKey.query.filter_by(status='active').count()
        revoked_keys = ApiKey.query.filter_by(status='revoked').count()
        
        keys_with_read_only = ApiKey.query.filter(
            ApiKey.scopes.like('%read%'),
            ~ApiKey.scopes.like('%write%'),
            ~ApiKey.scopes.like('%admin%')
        ).count()
        keys_with_write = ApiKey.query.filter(ApiKey.scopes.like('%write%')).count()
        keys_with_admin = ApiKey.query.filter(ApiKey.scopes.like('%admin%')).count()
        
        total_users = User.query.filter_by(is_active=True).count()
        users_with_keys = db.session.query(ApiKey.user_id).distinct().count()
        users_without_keys = max(0, total_users - users_with_keys)
        
        keys_created_last_7_days = ApiKey.query.filter(
            ApiKey.created_at >= seven_days_ago
        ).count()
        keys_created_last_30_days = ApiKey.query.filter(
            ApiKey.created_at >= thirty_days_ago
        ).count()
        keys_used_last_7_days = ApiKey.query.filter(
            ApiKey.last_used >= seven_days_ago
        ).count()
        
        top_users_query = db.session.query(
            ApiKey.user_id,
            db.func.count(ApiKey.id).label('key_count')
        ).group_by(ApiKey.user_id).order_by(
            db.func.count(ApiKey.id).desc()
        ).limit(5).all()
        
        top_users = []
        for user_id, key_count in top_users_query:
            user = User.query.get(user_id)
            if user:
                top_users.append({
                    'user_id': user_id,
                    'user_name': user.name or user.username or 'Unknown',
                    'user_email': user.custom_email or user.email,
                    'key_count': key_count,
                })
        
        recent_keys_query = ApiKey.query.order_by(
            ApiKey.created_at.desc()
        ).limit(5).all()
        
        recent_keys = []
        for k in recent_keys_query:
            user = User.query.get(k.user_id)
            recent_keys.append({
                'id': k.id,
                'name': k.name,
                'user_id': k.user_id,
                'user_name': user.name or user.username if user else 'Unknown',
                'created_at': k.created_at.isoformat() + 'Z' if k.created_at else None,
            })
        
        logger.info(f"📊 [ADMIN_API_KEYS_STATS] {total_keys} clés totales")
        
        return jsonify({
            'success': True,
            'stats': {
                'total_keys': total_keys,
                'active_keys': active_keys,
                'revoked_keys': revoked_keys,
                'keys_with_read_only': keys_with_read_only,
                'keys_with_write': keys_with_write,
                'keys_with_admin': keys_with_admin,
                'users_with_keys': users_with_keys,
                'users_without_keys': users_without_keys,
                'total_users': total_users,
                'keys_created_last_7_days': keys_created_last_7_days,
                'keys_created_last_30_days': keys_created_last_30_days,
                'keys_used_last_7_days': keys_used_last_7_days,
            },
            'top_users': top_users,
            'recent_keys': recent_keys,
        })
        
    except Exception as e:
        logger.error(f"❌ [ADMIN_API_KEYS_STATS] Erreur: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/api-keys/<int:key_id>', methods=['GET'])
@admin_required
def api_admin_api_key_detail(key_id):
    """
    🆕 Détails d'une clé API spécifique.
    """
    try:
        rollback_db_session()
        
        api_key = ApiKey.query.get(key_id)
        if not api_key:
            return jsonify({'success': False, 'error': 'API key not found'}), 404
        
        user = User.query.get(api_key.user_id)
        
        hashed_prefix = (api_key.hashed_key[:10] + '...') if api_key.hashed_key else 'N/A'
        
        scopes_list = []
        if api_key.scopes:
            scopes_list = [s.strip() for s in str(api_key.scopes).split(',') if s.strip()]
        
        user_email = None
        if user:
            user_email = user.custom_email or user.email
            if user_email and '@users.noreply.github.com' in user_email:
                user_email = None
        
        return jsonify({
            'success': True,
            'api_key': {
                'id': api_key.id,
                'name': api_key.name,
                'user': {
                    'id': user.id,
                    'name': user.name or user.username if user else 'Unknown',
                    'email': user_email,
                    'platform': user.platform if user else None,
                    'avatar_url': user.avatar_url if user else None,
                } if user else None,
                'scopes': scopes_list,
                'status': api_key.status,
                'created_at': api_key.created_at.isoformat() + 'Z' if api_key.created_at else None,
                'last_used': api_key.last_used.isoformat() + 'Z' if api_key.last_used else None,
                'hashed_key_prefix': hashed_prefix,
            }
        })
        
    except Exception as e:
        logger.error(f"❌ [ADMIN_API_KEY_DETAIL] Erreur: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/api-keys/<int:key_id>/revoke', methods=['POST'])
@admin_required
def api_admin_api_key_revoke(key_id):
    """
    🆕 Révoque une clé API (soft delete : status='revoked').
    """
    try:
        rollback_db_session()
        
        admin_id = session.get('user_id')
        
        api_key = ApiKey.query.get(key_id)
        if not api_key:
            return jsonify({'success': False, 'error': 'API key not found'}), 404
        
        if api_key.status == 'revoked':
            return jsonify({
                'success': False,
                'error': 'API key is already revoked'
            }), 400
        
        data = request.get_json() or {}
        reason = data.get('reason', '').strip()
        
        old_status = api_key.status
        api_key.status = 'revoked'
        db.session.commit()
        
        logger.warning(
            f"🚫 [ADMIN_REVOKE_KEY] Admin {admin_id} a révoqué la clé {key_id} "
            f"('{api_key.name}', user {api_key.user_id}) — raison: {reason or 'non spécifiée'}"
        )
        
        try:
            from notification_handlers import create_notification
            create_notification(
                user_id=api_key.user_id,
                notification_type='api_key_revoked',
                title='🚫 Votre clé API a été révoquée',
                message=(
                    f'Votre clé API "{api_key.name}" a été révoquée par un administrateur.'
                    + (f' Raison: {reason}' if reason else '')
                ),
                link='/api-keys',
                extra_data={
                    'key_id': key_id,
                    'key_name': api_key.name,
                    'revoked_by': admin_id,
                    'reason': reason,
                }
            )
        except Exception as notif_err:
            logger.warning(f"⚠️ Impossible d'envoyer la notification: {notif_err}")
        
        return jsonify({
            'success': True,
            'message': 'API key revoked successfully',
            'key_id': key_id,
            'new_status': 'revoked',
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ [ADMIN_REVOKE_KEY] Erreur: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/api-keys/<int:key_id>', methods=['DELETE'])
@admin_required
def api_admin_api_key_delete(key_id):
    """
    🆕 Supprime DÉFINITIVEMENT une clé API (hard delete).
    """
    try:
        rollback_db_session()
        
        admin_id = session.get('user_id')
        
        api_key = ApiKey.query.get(key_id)
        if not api_key:
            return jsonify({'success': False, 'error': 'API key not found'}), 404
        
        key_name = api_key.name
        key_user_id = api_key.user_id
        
        db.session.delete(api_key)
        db.session.commit()
        
        logger.warning(
            f"🗑️ [ADMIN_DELETE_KEY] Admin {admin_id} a SUPPRIMÉ définitivement "
            f"la clé {key_id} ('{key_name}', user {key_user_id})"
        )
        
        try:
            from notification_handlers import create_notification
            create_notification(
                user_id=key_user_id,
                notification_type='api_key_deleted',
                title='🗑️ Votre clé API a été supprimée',
                message=f'Votre clé API "{key_name}" a été supprimée définitivement par un administrateur.',
                link='/api-keys',
                extra_data={
                    'key_id': key_id,
                    'key_name': key_name,
                    'deleted_by': admin_id,
                }
            )
        except Exception as notif_err:
            logger.warning(f"⚠️ Impossible d'envoyer la notification: {notif_err}")
        
        return jsonify({
            'success': True,
            'message': 'API key deleted permanently',
            'key_id': key_id,
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ [ADMIN_DELETE_KEY] Erreur: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🆕🆕🆕🆕🆕 NOUVELLES ROUTES: GESTION DES JOBS (ADMIN)
# ============================================================

@admin_bp.route('/api/jobs/all', methods=['GET'])
@admin_required
def api_admin_all_jobs():
    """
    🆕 Liste PAGINÉE de TOUS les jobs (tous users, tous statuts).
    
    Query params:
        - page (int, default: 1)
        - per_page (int, default: 20, max: 100)
        - search (str, optional) : filtre par titre, company, email, ou nom user
        - status (str, optional) : 'pending' | 'validated' | 'rejected' | 'all'
        - has_ai (str, optional) : 'yes' | 'no' | 'all' → jobs avec/sans template IA
    """
    try:
        rollback_db_session()
        
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        per_page = min(per_page, 100)
        search = request.args.get('search', '').strip()
        status_filter = request.args.get('status', 'all')
        has_ai_filter = request.args.get('has_ai', 'all')
        
        query = db.session.query(JobOffer, User).join(
            User, JobOffer.user_id == User.id
        )
        
        # Filtre par statut admin
        if status_filter in ('pending', 'validated', 'rejected'):
            query = query.filter(JobOffer.admin_status == status_filter)
        
        # Filtre par présence de template IA
        if has_ai_filter == 'yes':
            query = query.filter(JobOffer.ai_site_template_id.isnot(None))
        elif has_ai_filter == 'no':
            query = query.filter(JobOffer.ai_site_template_id.is_(None))
        
        # Recherche
        if search:
            search_pattern = f"%{search}%"
            query = query.filter(
                db.or_(
                    JobOffer.title.ilike(search_pattern),
                    JobOffer.company_name.ilike(search_pattern),
                    User.email.ilike(search_pattern),
                    User.custom_email.ilike(search_pattern),
                    User.name.ilike(search_pattern),
                    User.username.ilike(search_pattern)
                )
            )
        
        total = query.count()
        offset = (page - 1) * per_page
        rows = query.order_by(JobOffer.created_at.desc()).offset(offset).limit(per_page).all()
        
        jobs = []
        for job, user in rows:
            # Récupérer le template IA si présent
            template_status = None
            template_id = None
            if job.ai_site_template_id:
                template = JobSiteTemplate.query.get(job.ai_site_template_id)
                if template:
                    template_status = template.generation_status
                    template_id = template.id
            
            user_email = user.custom_email or user.email
            if user_email and '@users.noreply.github.com' in user_email:
                user_email = None
            
            jobs.append({
                'id': job.id,
                'title': job.title,
                'company_name': job.company_name,
                'location': job.location,
                'job_type': job.job_type,
                'is_active': job.is_active,
                'is_premium': job.is_premium,
                'admin_status': job.admin_status or 'pending',
                'views_count': job.views_count or 0,
                'applications_count': job.applications.count() if hasattr(job, 'applications') else 0,
                'has_ai_template': job.ai_site_template_id is not None,
                'ai_template_id': template_id,
                'ai_template_status': template_status,
                'ai_site_enabled': job.ai_site_enabled or False,
                'user_id': job.user_id,
                'user_email': user_email,
                'user_name': user.name or user.username or 'Unknown',
                'user_platform': user.platform,
                'user_avatar': user.avatar_url,
                'created_at': job.created_at.isoformat() + 'Z' if job.created_at else None,
                'updated_at': job.updated_at.isoformat() + 'Z' if job.updated_at else None,
            })
        
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        
        logger.info(
            f"💼 [ADMIN_ALL_JOBS] page={page} status={status_filter} "
            f"has_ai={has_ai_filter} search='{search}' → {len(jobs)}/{total} jobs"
        )
        
        return jsonify({
            'success': True,
            'jobs': jobs,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total': total,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1,
            }
        })
        
    except Exception as e:
        logger.error(f"❌ [ADMIN_ALL_JOBS] Erreur: {e}")
        import traceback
        traceback.print_exc()
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/jobs/all/stats', methods=['GET'])
@admin_required
def api_admin_all_jobs_stats():
    """
    🆕 Statistiques globales des jobs.
    """
    try:
        rollback_db_session()
        
        now = datetime.utcnow()
        seven_days_ago = now - timedelta(days=7)
        
        total_jobs = JobOffer.query.count()
        pending_jobs = JobOffer.query.filter_by(admin_status='pending').count()
        validated_jobs = JobOffer.query.filter_by(admin_status='validated').count()
        rejected_jobs = JobOffer.query.filter_by(admin_status='rejected').count()
        
        with_ai = JobOffer.query.filter(JobOffer.ai_site_template_id.isnot(None)).count()
        without_ai = total_jobs - with_ai
        
        # Templates en cours de génération
        templates_generating = JobSiteTemplate.query.filter_by(
            generation_status='generating'
        ).count()
        templates_completed = JobSiteTemplate.query.filter_by(
            generation_status='completed'
        ).count()
        templates_failed = JobSiteTemplate.query.filter_by(
            generation_status='failed'
        ).count()
        
        # Activité récente
        jobs_created_last_7_days = JobOffer.query.filter(
            JobOffer.created_at >= seven_days_ago
        ).count()
        
        logger.info(f"📊 [ADMIN_ALL_JOBS_STATS] {total_jobs} jobs, {with_ai} avec IA")
        
        return jsonify({
            'success': True,
            'stats': {
                'total_jobs': total_jobs,
                'pending_jobs': pending_jobs,
                'validated_jobs': validated_jobs,
                'rejected_jobs': rejected_jobs,
                'with_ai_template': with_ai,
                'without_ai_template': without_ai,
                'templates_generating': templates_generating,
                'templates_completed': templates_completed,
                'templates_failed': templates_failed,
                'jobs_created_last_7_days': jobs_created_last_7_days,
            }
        })
        
    except Exception as e:
        logger.error(f"❌ [ADMIN_ALL_JOBS_STATS] Erreur: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/admin/api/jobs/<int:job_id>/code', methods=['GET'])
@admin_bp.route('/api/jobs/<int:job_id>/code', methods=['GET'])
@admin_required
def api_admin_job_code(job_id):
    """
    🆕 Récupère le code source (HTML + CSS + Config) d'un job.
    
    Réponse:
        {
            "success": true,
            "job": { "id": 12, "title": "...", "company_name": "..." },
            "template": {
                "id": 5,
                "html": "...",
                "css": "...",
                "config": {...},
                "generation_status": "completed",
                "generation_level": "pro",
                "created_at": "..."
            },
            "has_html": true,
            "has_css": false,
            "html_size": 12345,
            "css_size": 0,
            "files": ["index.html"]   // liste des fichiers qui seront dans le ZIP
        }
    """
    try:
        rollback_db_session()
        
        job = JobOffer.query.get(job_id)
        if not job:
            return jsonify({'success': False, 'error': 'Job not found'}), 404
        
        if not job.ai_site_template_id:
            return jsonify({
                'success': False,
                'error': 'This job has no AI-generated template',
                'code': 'NO_TEMPLATE',
                'job_id': job_id,
            }), 404
        
        template = JobSiteTemplate.query.get(job.ai_site_template_id)
        if not template:
            return jsonify({
                'success': False,
                'error': 'Template not found in database',
                'code': 'TEMPLATE_NOT_FOUND',
            }), 404
        
        html = template.generated_html or ''
        css = template.generated_css or ''
        config = template.generated_config or {}
        
        # Construire la liste des fichiers
        files = ['index.html', 'metadata.json', 'README.md']
        if css and css.strip():
            files.insert(1, 'styles.css')
        
        logger.info(
            f"💻 [ADMIN_JOB_CODE] job={job_id} template={template.id} "
            f"html={len(html)} chars css={len(css)} chars"
        )
        
        return jsonify({
            'success': True,
            'job': {
                'id': job.id,
                'title': job.title,
                'company_name': job.company_name,
                'location': job.location,
                'admin_status': job.admin_status,
                'ai_site_enabled': job.ai_site_enabled,
                'user_id': job.user_id,
            },
            'template': {
                'id': template.id,
                'html': html,
                'css': css,
                'config': config,
                'generation_status': template.generation_status,
                'generation_level': template.generation_level,
                'ai_model_used': template.ai_model_used,
                'tokens_consumed': template.tokens_consumed,
                'generation_time_ms': template.generation_time_ms,
                'created_at': template.created_at.isoformat() + 'Z' if template.created_at else None,
            },
            'has_html': bool(html and html.strip()),
            'has_css': bool(css and css.strip()),
            'html_size': len(html),
            'css_size': len(css),
            'files': files,
        })
        
    except Exception as e:
        logger.error(f"❌ [ADMIN_JOB_CODE] Erreur: {e}")
        import traceback
        traceback.print_exc()
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/jobs/<int:job_id>/download', methods=['GET'])
@admin_required
def api_admin_job_download(job_id):
    """
    🆕 Télécharge un ZIP contenant le code source du job (HTML + CSS + metadata).
    
    Le ZIP s'adapte automatiquement :
        - Si CSS vide → ZIP avec juste index.html + metadata.json + README.md
        - Si CSS présent → ZIP avec index.html + styles.css + metadata.json + README.md
    
    Nom du fichier : job_<id>_<slugified_title>.zip
    """
    try:
        rollback_db_session()
        
        job = JobOffer.query.get(job_id)
        if not job:
            return jsonify({'success': False, 'error': 'Job not found'}), 404
        
        if not job.ai_site_template_id:
            return jsonify({
                'success': False,
                'error': 'This job has no AI-generated template',
                'code': 'NO_TEMPLATE',
            }), 404
        
        template = JobSiteTemplate.query.get(job.ai_site_template_id)
        if not template:
            return jsonify({
                'success': False,
                'error': 'Template not found',
                'code': 'TEMPLATE_NOT_FOUND',
            }), 404
        
        if not template.generated_html or not template.generated_html.strip():
            return jsonify({
                'success': False,
                'error': 'Template has no HTML content',
                'code': 'EMPTY_HTML',
            }), 404
        
        html_content = template.generated_html
        css_content = template.generated_css or ''
        config_content = template.generated_config or {}
        
        # Récupérer le user
        user = User.query.get(job.user_id)
        
        # Construire les métadonnées
        metadata = {
            'job': {
                'id': job.id,
                'title': job.title,
                'company_name': job.company_name,
                'location': job.location,
                'job_type': job.job_type,
                'work_model': job.work_model,
                'admin_status': job.admin_status,
                'ai_site_enabled': job.ai_site_enabled,
                'created_at': job.created_at.isoformat() if job.created_at else None,
                'updated_at': job.updated_at.isoformat() if job.updated_at else None,
            },
            'user': {
                'id': user.id if user else None,
                'name': (user.name or user.username) if user else None,
                'email': (user.custom_email or user.email) if user else None,
            } if user else None,
            'template': {
                'id': template.id,
                'generation_status': template.generation_status,
                'generation_level': template.generation_level,
                'ai_model_used': template.ai_model_used,
                'tokens_consumed': template.tokens_consumed,
                'generation_time_ms': template.generation_time_ms,
                'created_at': template.created_at.isoformat() if template.created_at else None,
                'config': config_content,
            },
            'export': {
                'exported_at': datetime.utcnow().isoformat() + 'Z',
                'exported_by': 'admin',
                'mindus_forge_version': '1.0',
            }
        }
        
        # Construire le README
        readme_content = f"""# Job Site — {job.title} at {job.company_name}

Generated by **Mindus Forge** on {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC

## Job Information

- **Job ID**: {job.id}
- **Title**: {job.title}
- **Company**: {job.company_name}
- **Location**: {job.location}
- **Job Type**: {job.job_type}
- **Work Model**: {job.work_model}
- **Admin Status**: {job.admin_status}
- **AI Site Enabled**: {'Yes' if job.ai_site_enabled else 'No'}
- **Owner**: {(user.name or user.username) if user else 'Unknown'} ({(user.custom_email or user.email) if user else 'no email'})

## Template Information

- **Template ID**: {template.id}
- **Generation Status**: {template.generation_status}
- **Generation Level**: {template.generation_level}
- **AI Model Used**: {template.ai_model_used or 'N/A'}
- **Tokens Consumed**: {template.tokens_consumed or 'N/A'}
- **Generation Time**: {template.generation_time_ms or 'N/A'} ms

## Files

"""
        
        if css_content and css_content.strip():
            readme_content += """- `index.html` — Main HTML page
- `styles.css` — Additional CSS styles (referenced from index.html)
- `metadata.json` — Job + template metadata (machine-readable)
- `README.md` — This file

## How to view

1. Extract the ZIP archive
2. Open `index.html` in your web browser (double-click)
3. The site will render exactly as it appears in production
"""
        else:
            readme_content += """- `index.html` — Main HTML page (contains ALL styles inline)
- `metadata.json` — Job + template metadata (machine-readable)
- `README.md` — This file

## How to view

1. Extract the ZIP archive
2. Open `index.html` in your web browser (double-click)
3. The site will render exactly as it appears in production
"""
        
        readme_content += """
---

_Exported from the Mindus Forge admin dashboard._
"""
        
        # Créer le ZIP en mémoire
        zip_buffer = io.BytesIO()
        
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            # 1. index.html (TOUJOURS)
            zip_file.writestr('index.html', html_content)
            
            # 2. styles.css (SEULEMENT si présent)
            if css_content and css_content.strip():
                zip_file.writestr('styles.css', css_content)
            
            # 3. metadata.json
            zip_file.writestr('metadata.json', json.dumps(metadata, indent=2, ensure_ascii=False))
            
            # 4. README.md
            zip_file.writestr('README.md', readme_content)
        
        zip_buffer.seek(0)
        
        # Nom du fichier
        safe_title = slugify(job.title)
        filename = f"job_{job.id}_{safe_title}.zip"
        
        logger.info(
            f"📦 [ADMIN_JOB_DOWNLOAD] job={job_id} → {filename} "
            f"({len(zip_buffer.getvalue())} bytes)"
        )
        
        return Response(
            zip_buffer.getvalue(),
            mimetype='application/zip',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"',
                'Content-Type': 'application/zip',
                'X-Job-Id': str(job_id),
                'X-Template-Id': str(template.id),
            }
        )
        
    except Exception as e:
        logger.error(f"❌ [ADMIN_JOB_DOWNLOAD] Erreur: {e}")
        import traceback
        traceback.print_exc()
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES: MODÈLES IA DE LA PLATEFORME (sélection + quotas)
# ============================================================

@admin_bp.route('/api/ai-models', methods=['GET'])
@admin_required
def api_ai_models_overview():
    """Catalogue, sélection courante, mode, requêtes restantes par modèle et alertes."""
    rollback_db_session()
    try:
        import ai_model_settings
        return jsonify({'success': True, **ai_model_settings.get_admin_overview()})
    except Exception as e:
        logger.error(f"Erreur api_ai_models_overview: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/ai-models/selection', methods=['PUT'])
@admin_required
def api_ai_models_set_selection():
    """
    Body: {"selected": ["groq-gpt-oss-120b", "groq-gpt-oss-20b"]}
    Ordre = priorité. 1 élément = mode unique, 2+ = bascule automatique, [] = mode auto (historique).
    """
    rollback_db_session()
    try:
        import ai_model_settings
        data = request.get_json(silent=True) or {}
        selected = data.get('selected')
        if not isinstance(selected, list):
            return jsonify({'success': False, 'error': "'selected' doit être une liste"}), 400
        ok, err = ai_model_settings.set_selected_ids(selected, session.get('user_id'))
        if not ok:
            return jsonify({'success': False, 'error': err}), 400
        return jsonify({'success': True, **ai_model_settings.get_admin_overview()})
    except Exception as e:
        logger.error(f"Erreur api_ai_models_set_selection: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/ai-models/<model_id>/limit', methods=['PUT'])
@admin_required
def api_ai_models_set_limit(model_id):
    """Body: {"daily_limit": 1000 | null, "warn_percent": 80}"""
    rollback_db_session()
    try:
        import ai_model_settings
        data = request.get_json(silent=True) or {}
        ok, err = ai_model_settings.set_model_limit(model_id, data.get('daily_limit'), data.get('warn_percent'))
        if not ok:
            return jsonify({'success': False, 'error': err}), 400
        return jsonify({'success': True, **ai_model_settings.get_admin_overview()})
    except Exception as e:
        logger.error(f"Erreur api_ai_models_set_limit: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/ai-models/<model_id>/reset', methods=['POST'])
@admin_required
def api_ai_models_reset(model_id):
    """Remet à zéro le compteur du jour et lève le blocage temporaire d'un modèle."""
    rollback_db_session()
    try:
        import ai_model_settings
        if not ai_model_settings.reset_model_counters(model_id):
            return jsonify({'success': False, 'error': 'Erreur base de données'}), 500
        return jsonify({'success': True, **ai_model_settings.get_admin_overview()})
    except Exception as e:
        logger.error(f"Erreur api_ai_models_reset: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/ai-models/<model_id>/test', methods=['POST'])
@admin_required
def api_ai_models_test(model_id):
    """Envoie une requête de test réelle au modèle et renvoie le résultat (la clé API n'est jamais exposée)."""
    rollback_db_session()
    try:
        import ai_model_settings
        result = ai_model_settings.test_model(model_id)
        return jsonify({'success': True, 'test': result, **ai_model_settings.get_admin_overview()})
    except Exception as e:
        logger.error(f"Erreur api_ai_models_test: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

"""
Routes Admin - Interface d'administration Mindus Forge
Sécurisée avec double authentification (OAuth + mot de passe admin).
Gestion des utilisateurs, codes VIP, statistiques et configuration.
AVEC ROUTE POUR CHANGER LE MOT DE PASSE ADMIN
ET GESTION DES ADMINISTRATEURS (SUPER ADMIN)
CORRECTION: Gestion des transactions PostgreSQL avortées
"""

from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for
from functools import wraps
import logging
import os
from datetime import datetime

from handlers import (
    admin_required, is_admin_user, needs_admin_password_setup,
    set_admin_password, verify_admin_second_factor, create_admin_session,
    get_admin_users, update_user_by_admin, delete_user_by_admin,
    suspend_user, get_admin_stats, is_admin_session_valid,
    verify_admin_password, is_authorized_admin, is_super_admin,
    add_authorized_admin, remove_authorized_admin, get_authorized_admins,
    remove_authorized_admin_by_email
)
from models import db, User, Subscription, VipCode, AuthorizedAdmin

logger = logging.getLogger(__name__)

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


def rollback_db_session():
    """Fonction utilitaire pour nettoyer les transactions PostgreSQL avortées."""
    try:
        db.session.rollback()
    except Exception:
        pass


def super_admin_required(f):
    """
    Décorateur pour les routes réservées au SUPER ADMIN (propriétaire).
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        try:
            rollback_db_session()  # Nettoyer toute transaction avortée
        except:
            pass
        
        user_id = session.get('user_id')
        
        if not user_id:
            return redirect(url_for('connect'))
        
        if not is_super_admin(user_id):
            logger.warning(f"⛔ Tentative d'accès à une fonction super admin par user {user_id}")
            return jsonify({'success': False, 'error': 'Accès réservé au super administrateur'}), 403
        
        return f(*args, **kwargs)
    return decorated_function


def admin_session_required(f):
    """
    Décorateur pour vérifier la session admin.
    Utilisé pour les pages qui nécessitent DÉJÀ d'être admin authentifié.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        try:
            rollback_db_session()
        except:
            pass
        
        user_id = session.get('user_id')
        
        if not user_id:
            return redirect(url_for('connect'))
        
        # Vérifier que l'utilisateur est admin
        if not is_admin_user(user_id):
            # Si pas admin, rediriger vers setup-password pour devenir admin
            return redirect(url_for('admin.admin_setup_password'))
        
        # Vérifier que la session admin est valide (mot de passe déjà entré)
        if not is_admin_session_valid(user_id):
            # Session admin expirée, rediriger vers login admin
            return redirect(url_for('admin.admin_login_page'))
        
        return f(*args, **kwargs)
    return decorated_function


# ==================== ROUTES HTML (ACCESSIBLES SANS SESSION ADMIN) ====================

@admin_bp.route('/setup-password', methods=['GET', 'POST'])
def admin_setup_password():
    """
    Page de configuration du mot de passe admin.
    ⚠️ CRUCIAL: Vérifie d'abord si l'utilisateur est autorisé (ADMIN_EMAIL),
    même s'il est déjà admin.
    """
    try:
        rollback_db_session()
    except:
        pass
    
    user_id = session.get('user_id')
    
    if not user_id:
        return redirect(url_for('connect'))
    
    # ============================================================
    # VÉRIFICATION #1: Seul le propriétaire autorisé peut accéder
    # (MÊME SI DÉJÀ ADMIN !)
    # ============================================================
    if not is_authorized_admin(user_id):
        admin_email = os.environ.get('ADMIN_EMAIL', 'non configuré')
        error_msg = f"""
        ⛔ ACCÈS REFUSÉ ⛔<br><br>
        Cette section est réservée à l'administrateur principal de la plateforme.<br><br>
        <strong>Email autorisé :</strong> {admin_email}<br>
        <strong>Votre email actuel :</strong> Non autorisé<br><br>
        Si vous êtes le propriétaire, vérifiez que votre email correspond à la variable ADMIN_EMAIL dans la configuration.
        """
        logger.warning(f"⛔ Accès refusé à /admin/setup-password pour user {user_id}")
        return render_template('admin_setup_password.html', error=error_msg)
    
    # Si l'utilisateur est déjà admin ET a déjà un mot de passe configuré
    if is_admin_user(user_id) and not needs_admin_password_setup(user_id):
        if is_admin_session_valid(user_id):
            return redirect(url_for('admin.admin_dashboard'))
        else:
            return redirect(url_for('admin.admin_login_page'))
    
    if request.method == 'POST':
        password = request.form.get('password', '').strip()
        confirm_password = request.form.get('confirm_password', '').strip()
        
        if not password:
            return render_template('admin_setup_password.html', error="Le mot de passe est requis")
        
        if password != confirm_password:
            return render_template('admin_setup_password.html', error="Les mots de passe ne correspondent pas")
        
        if len(password) < 6:
            return render_template('admin_setup_password.html', error="Le mot de passe doit contenir au moins 6 caractères")
        
        if set_admin_password(user_id, password):
            logger.info(f"✅ User {user_id} est maintenant admin suite à la création du mot de passe")
            return redirect(url_for('admin.admin_login_page'))
        else:
            return render_template('admin_setup_password.html', error="Erreur lors de la configuration du mot de passe")
    
    return render_template('admin_setup_password.html')


@admin_bp.route('/login', methods=['GET', 'POST'])
def admin_login_page():
    """
    Page de connexion admin (deuxième facteur).
    Accessible à TOUS les utilisateurs qui ont déjà configuré leur mot de passe admin.
    """
    try:
        rollback_db_session()
    except:
        pass
    
    user_id = session.get('user_id')
    
    if not user_id:
        return redirect(url_for('connect'))
    
    # ============================================================
    # VÉRIFICATION: Même pour le login, vérifier l'autorisation
    # ============================================================
    if not is_authorized_admin(user_id):
        admin_email = os.environ.get('ADMIN_EMAIL', 'non configuré')
        error_msg = f"""
        ⛔ ACCÈS REFUSÉ ⛔<br><br>
        Cette section est réservée à l'administrateur principal de la plateforme.<br><br>
        <strong>Email autorisé :</strong> {admin_email}<br>
        <strong>Votre email actuel :</strong> Non autorisé
        """
        logger.warning(f"⛔ Accès refusé à /admin/login pour user {user_id}")
        return render_template('admin_login.html', error=error_msg)
    
    # Vérifier si l'utilisateur est admin
    if not is_admin_user(user_id):
        # Si pas admin, rediriger vers setup-password
        return redirect(url_for('admin.admin_setup_password'))
    
    # Vérifier si l'utilisateur a déjà configuré son mot de passe
    if needs_admin_password_setup(user_id):
        return redirect(url_for('admin.admin_setup_password'))
    
    # Si déjà connecté en admin, rediriger vers dashboard
    if is_admin_session_valid(user_id):
        return redirect(url_for('admin.admin_dashboard'))
    
    if request.method == 'POST':
        password = request.form.get('password', '').strip()
        
        if not password:
            return render_template('admin_login.html', error="Mot de passe requis")
        
        if verify_admin_second_factor(user_id, password):
            if create_admin_session(user_id):
                return redirect(url_for('admin.admin_dashboard'))
            else:
                return render_template('admin_login.html', error="Erreur lors de la création de la session")
        else:
            return render_template('admin_login.html', error="Mot de passe incorrect")
    
    return render_template('admin_login.html')


@admin_bp.route('/logout')
def admin_logout():
    """
    Déconnexion de la session admin.
    """
    try:
        rollback_db_session()
    except:
        pass
    
    session.pop('admin_authenticated', None)
    session.pop('admin_authenticated_at', None)
    return redirect(url_for('dashboard'))


@admin_bp.route('/')
@admin_session_required
def admin_dashboard():
    """
    Dashboard admin principal.
    Nécessite d'être admin ET d'avoir une session admin valide.
    """
    return render_template('admin_dashboard.html')


# ==================== ROUTES API (NÉCESSITENT SESSION ADMIN VALIDE) ====================

@admin_bp.route('/api/users', methods=['GET'])
@admin_required
def api_get_users():
    """Récupère la liste des utilisateurs avec pagination et filtres."""
    try:
        rollback_db_session()
        
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        search = request.args.get('search', None)
        plan_filter = request.args.get('plan_filter', None)
        
        result = get_admin_users(page, per_page, search, plan_filter)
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
    """Met à jour un utilisateur (champs basiques)."""
    try:
        rollback_db_session()
        
        data = request.get_json()
        
        # Empêcher un admin de se retirer ses propres droits admin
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
    """
    RESTREINT un utilisateur (blocage complet).
    Différent de suspendre : l'utilisateur ne peut plus se connecter du tout.
    """
    try:
        rollback_db_session()
        
        data = request.get_json()
        restrict = data.get('restrict', False)
        
        if restrict and user_id == session.get('user_id'):
            return jsonify({'success': False, 'error': "Vous ne pouvez pas restreindre votre propre compte"}), 400
        
        user = User.query.get(user_id)
        if not user:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        
        # Restreindre = désactiver complètement le compte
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


# ==================== ROUTES ADMIN MANAGEMENT (SUPER ADMIN ONLY) ====================

@admin_bp.route('/api/admins', methods=['GET'])
@super_admin_required
def api_get_admins():
    """
    Récupère la liste des administrateurs autorisés.
    Seul le SUPER ADMIN peut accéder à cette route.
    """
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
    """
    Ajoute un nouvel administrateur.
    Body: {"email": "user@example.com"}
    Seul le SUPER ADMIN peut accéder à cette route.
    """
    try:
        rollback_db_session()
        
        data = request.get_json()
        email = data.get('email', '').strip().lower()
        
        if not email:
            return jsonify({'success': False, 'error': 'Email requis'}), 400
        
        # Vérifier que l'utilisateur existe
        user = User.query.filter(
            db.or_(
                User.email == email,
                User.custom_email == email
            )
        ).first()
        
        if not user:
            return jsonify({'success': False, 'error': f'Aucun utilisateur trouvé avec l\'email {email}'}), 404
        
        # Ajouter aux administrateurs autorisés
        if add_authorized_admin(user.id, email):
            logger.info(f"✅ Super Admin a ajouté {email} comme administrateur")
            return jsonify({'success': True, 'message': f'{email} a été ajouté comme administrateur'})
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
    """
    Supprime un administrateur de la liste.
    Seul le SUPER ADMIN peut accéder à cette route.
    """
    try:
        rollback_db_session()
        
        admin_entry = AuthorizedAdmin.query.get(admin_id)
        if not admin_entry:
            return jsonify({'success': False, 'error': 'Administrateur non trouvé'}), 404
        
        # Vérifier qu'on ne supprime pas le Super Admin (propriétaire)
        super_admin_email = os.environ.get('ADMIN_EMAIL', '')
        if admin_entry.email == super_admin_email:
            return jsonify({'success': False, 'error': 'Vous ne pouvez pas supprimer le Super Administrateur principal'}), 400
        
        if remove_authorized_admin(admin_id):
            logger.info(f"✅ Super Admin a supprimé l'administrateur {admin_entry.email}")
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
    """
    Rend un utilisateur administrateur (à partir de son user_id).
    Seul le SUPER ADMIN peut accéder à cette route.
    """
    try:
        rollback_db_session()
        
        user = User.query.get(user_id)
        if not user:
            return jsonify({'success': False, 'error': 'Utilisateur non trouvé'}), 404
        
        email = user.custom_email or user.email
        
        if add_authorized_admin(user_id, email):
            logger.info(f"✅ Super Admin a promu user {user_id} ({email}) comme administrateur")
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
    """
    Retire les droits administrateur à un utilisateur.
    Seul le SUPER ADMIN peut accéder à cette route.
    """
    try:
        rollback_db_session()
        
        user = User.query.get(user_id)
        if not user:
            return jsonify({'success': False, 'error': 'Utilisateur non trouvé'}), 404
        
        email = user.custom_email or user.email
        
        # Empêcher la suppression du Super Admin lui-même
        super_admin_email = os.environ.get('ADMIN_EMAIL', '')
        if email == super_admin_email:
            return jsonify({'success': False, 'error': 'Vous ne pouvez pas retirer les droits du Super Administrateur principal'}), 400
        
        if remove_authorized_admin_by_email(email):
            # Retirer aussi le flag is_admin dans la table users
            user.is_admin = False
            user.admin_has_set_password = False
            user.admin_password_hash = None
            db.session.commit()
            
            logger.info(f"✅ Super Admin a retiré les droits admin à {email}")
            return jsonify({'success': True, 'message': f'Les droits admin ont été retirés à {email}'})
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


# ==================== ROUTES STATS ====================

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
    """Crée un nouveau code VIP."""
    try:
        rollback_db_session()
        
        data = request.get_json()
        plan_type = data.get('plan_type', 'vip_solo')
        max_uses = data.get('max_uses', 1)
        expires_days = data.get('expires_days', None)
        
        if plan_type not in ['vip_solo', 'vip_pro', 'vip_enterprise']:
            return jsonify({'success': False, 'error': 'Plan type invalide'}), 400
        
        code = create_vip_code(plan_type, max_uses, expires_days)
        
        if code:
            return jsonify({'success': True, 'code': code})
        else:
            return jsonify({'success': False, 'error': 'Erreur lors de la création du code'}), 500
        
    except Exception as e:
        logger.error(f"Erreur API create_vip_code: {e}")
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
        result = delete_vip_code(code_id)
        return jsonify({'success': result})
        
    except Exception as e:
        logger.error(f"Erreur API delete_vip_code: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500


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


# ==================== ROUTE POUR CHANGER LE MOT DE PASSE ADMIN ====================

@admin_bp.route('/api/admin/change-password', methods=['POST'])
@admin_required
def api_change_admin_password():
    """Change le mot de passe admin de l'utilisateur connecté."""
    try:
        rollback_db_session()
        
        data = request.get_json()
        current_password = data.get('current_password', '').strip()
        new_password = data.get('new_password', '').strip()
        
        if not current_password or not new_password:
            return jsonify({'success': False, 'error': 'Current and new password required'}), 400
        
        if len(new_password) < 6:
            return jsonify({'success': False, 'error': 'Password must be at least 6 characters'}), 400
        
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        if not is_admin_user(user_id):
            return jsonify({'success': False, 'error': 'User is not an admin'}), 403
        
        user = User.query.get(user_id)
        if not user or not user.admin_password_hash:
            return jsonify({'success': False, 'error': 'No admin password set. Please use setup first.'}), 400
        
        if not verify_admin_password(current_password, user.admin_password_hash):
            return jsonify({'success': False, 'error': 'Current password is incorrect'}), 400
        
        if set_admin_password(user_id, new_password):
            logger.info(f"✅ Admin password changed for user {user_id}")
            return jsonify({'success': True, 'message': 'Admin password updated successfully'})
        else:
            return jsonify({'success': False, 'error': 'Error updating password'}), 500
        
    except Exception as e:
        logger.error(f"Erreur API change_admin_password: {e}")
        try:
            rollback_db_session()
        except:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500

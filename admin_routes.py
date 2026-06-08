"""
Routes Admin - Interface d'administration Mindus Forge
Sécurisée avec double authentification (OAuth + mot de passe admin).
Gestion des utilisateurs, codes VIP, statistiques et configuration.
AVEC ROUTE POUR CHANGER LE MOT DE PASSE ADMIN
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
    verify_admin_password, is_authorized_admin
)
from models import db, User, Subscription, VipCode
from payments_handlers import create_vip_code, get_all_vip_codes, delete_vip_code

logger = logging.getLogger(__name__)

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


def admin_session_required(f):
    """
    Décorateur pour vérifier la session admin.
    Utilisé pour les pages qui nécessitent DÉJÀ d'être admin authentifié.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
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
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        search = request.args.get('search', None)
        plan_filter = request.args.get('plan_filter', None)
        
        result = get_admin_users(page, per_page, search, plan_filter)
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Erreur API get_users: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/users/<int:user_id>', methods=['PUT'])
@admin_required
def api_update_user(user_id):
    """Met à jour un utilisateur."""
    try:
        data = request.get_json()
        
        # Empêcher un admin de se retirer ses propres droits admin
        if user_id == session.get('user_id') and 'is_admin' in data and not data['is_admin']:
            return jsonify({'success': False, 'error': "Vous ne pouvez pas retirer vos propres droits admin"}), 400
        
        result = update_user_by_admin(user_id, data)
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Erreur API update_user: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/users/<int:user_id>', methods=['DELETE'])
@admin_required
def api_delete_user(user_id):
    """Supprime un utilisateur."""
    try:
        if user_id == session.get('user_id'):
            return jsonify({'success': False, 'error': "Vous ne pouvez pas supprimer votre propre compte"}), 400
        
        result = delete_user_by_admin(user_id)
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Erreur API delete_user: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/users/<int:user_id>/suspend', methods=['POST'])
@admin_required
def api_suspend_user(user_id):
    """Suspend ou réactive un utilisateur."""
    try:
        data = request.get_json()
        suspend = data.get('suspend', False)
        
        if suspend and user_id == session.get('user_id'):
            return jsonify({'success': False, 'error': "Vous ne pouvez pas suspendre votre propre compte"}), 400
        
        result = suspend_user(user_id, suspend)
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Erreur API suspend_user: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/stats', methods=['GET'])
@admin_required
def api_get_stats():
    """Récupère les statistiques globales."""
    try:
        stats = get_admin_stats()
        return jsonify(stats)
        
    except Exception as e:
        logger.error(f"Erreur API get_stats: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/vip-codes', methods=['GET'])
@admin_required
def api_get_vip_codes():
    """Récupère tous les codes VIP."""
    try:
        codes = get_all_vip_codes()
        return jsonify({'success': True, 'codes': codes})
        
    except Exception as e:
        logger.error(f"Erreur API get_vip_codes: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/vip-codes', methods=['POST'])
@admin_required
def api_create_vip_code():
    """Crée un nouveau code VIP."""
    try:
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
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/vip-codes/<int:code_id>', methods=['DELETE'])
@admin_required
def api_delete_vip_code(code_id):
    """Supprime un code VIP."""
    try:
        result = delete_vip_code(code_id)
        return jsonify({'success': result})
        
    except Exception as e:
        logger.error(f"Erreur API delete_vip_code: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/settings', methods=['GET', 'PUT'])
@admin_required
def api_settings():
    """Récupère ou met à jour la configuration globale."""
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
        return jsonify({'success': False, 'error': str(e)}), 500

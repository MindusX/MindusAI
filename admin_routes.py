"""
Routes Admin - Interface d'administration Mindus Forge
Sécurisée avec double authentification (OAuth + mot de passe admin).
Gestion des utilisateurs, codes VIP, statistiques et configuration.
AVEC ROUTE POUR CHANGER LE MOT DE PASSE ADMIN
ET POSSIBILITÉ DE PROMOUVOIR N'IMPORTE QUEL UTILISATEUR EN ADMIN
"""

from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for
from functools import wraps
import logging
from datetime import datetime

from handlers import (
    admin_required, is_admin_user, needs_admin_password_setup,
    set_admin_password, verify_admin_second_factor, create_admin_session,
    get_admin_users, update_user_by_admin, delete_user_by_admin,
    suspend_user, get_admin_stats, is_admin_session_valid,
    verify_admin_password, hash_admin_password
)
from models import db, User, Subscription, VipCode
from payments_handlers import create_vip_code, get_all_vip_codes, delete_vip_code

logger = logging.getLogger(__name__)

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


def admin_session_required(f):
    """
    Décorateur pour vérifier la session admin.
    Similaire à admin_required mais pour les pages HTML.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get('user_id')
        
        if not user_id:
            return redirect(url_for('connect'))
        
        if not is_admin_user(user_id):
            return redirect(url_for('dashboard'))
        
        if not is_admin_session_valid(user_id):
            # Session admin expirée, rediriger vers login admin
            return redirect(url_for('admin.admin_login_page'))
        
        return f(*args, **kwargs)
    return decorated_function


# ==================== ROUTES HTML ====================

@admin_bp.route('/setup-password', methods=['GET', 'POST'])
def admin_setup_password():
    """
    Page de configuration du mot de passe admin.
    Accessible uniquement aux utilisateurs admin qui n'ont pas encore défini leur mot de passe.
    """
    user_id = session.get('user_id')
    
    if not user_id:
        return redirect(url_for('connect'))
    
    if not is_admin_user(user_id):
        return redirect(url_for('dashboard'))
    
    # Si déjà configuré, rediriger vers le dashboard admin
    if not needs_admin_password_setup(user_id):
        return redirect(url_for('admin.admin_dashboard'))
    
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
            # Mot de passe défini, rediriger vers la page de connexion admin
            return redirect(url_for('admin.admin_login_page'))
        else:
            return render_template('admin_setup_password.html', error="Erreur lors de la configuration du mot de passe")
    
    return render_template('admin_setup_password.html')


@admin_bp.route('/login', methods=['GET', 'POST'])
def admin_login_page():
    """
    Page de connexion admin (deuxième facteur).
    """
    user_id = session.get('user_id')
    
    if not user_id:
        return redirect(url_for('connect'))
    
    if not is_admin_user(user_id):
        return redirect(url_for('dashboard'))
    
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
    """
    return render_template('admin_dashboard.html')


# ==================== ROUTES API ====================

@admin_bp.route('/api/users', methods=['GET'])
@admin_required
def api_get_users():
    """
    Récupère la liste des utilisateurs avec pagination et filtres.
    Query params: page, per_page, search, plan_filter
    """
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
    """
    Met à jour un utilisateur.
    Permet à un admin de modifier: name, email, plan, credits, status, et droits admin.
    """
    try:
        data = request.get_json()
        
        # EMPÊCHER un admin de se retirer ses propres droits admin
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
    """
    Supprime un utilisateur.
    """
    try:
        # Empêcher la suppression de son propre compte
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
    """
    Suspend ou réactive un utilisateur.
    Body: {"suspend": true/false}
    """
    try:
        data = request.get_json()
        suspend = data.get('suspend', False)
        
        # Empêcher la suspension de son propre compte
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
    """
    Récupère les statistiques globales.
    """
    try:
        stats = get_admin_stats()
        return jsonify(stats)
        
    except Exception as e:
        logger.error(f"Erreur API get_stats: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/vip-codes', methods=['GET'])
@admin_required
def api_get_vip_codes():
    """
    Récupère tous les codes VIP.
    """
    try:
        codes = get_all_vip_codes()
        return jsonify({'success': True, 'codes': codes})
        
    except Exception as e:
        logger.error(f"Erreur API get_vip_codes: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/vip-codes', methods=['POST'])
@admin_required
def api_create_vip_code():
    """
    Crée un nouveau code VIP.
    Body: {"plan_type": "vip_solo", "max_uses": 1, "expires_days": 30}
    """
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
    """
    Supprime un code VIP.
    """
    try:
        result = delete_vip_code(code_id)
        return jsonify({'success': result})
        
    except Exception as e:
        logger.error(f"Erreur API delete_vip_code: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/api/settings', methods=['GET', 'PUT'])
@admin_required
def api_settings():
    """
    Récupère ou met à jour la configuration globale.
    """
    if request.method == 'GET':
        # Pour l'instant, retourner des valeurs par défaut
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
    
    else:  # PUT
        try:
            data = request.get_json()
            # Sauvegarder les paramètres (à implémenter)
            logger.info(f"Configuration mise à jour par admin: {data}")
            return jsonify({'success': True})
        except Exception as e:
            logger.error(f"Erreur API update_settings: {e}")
            return jsonify({'success': False, 'error': str(e)}), 500


# ==================== ROUTE POUR CHANGER LE MOT DE PASSE ADMIN ====================

@admin_bp.route('/api/admin/change-password', methods=['POST'])
@admin_required
def api_change_admin_password():
    """
    Change le mot de passe admin de l'utilisateur connecté.
    Utilisé par la section "Admin Security" dans les paramètres.
    """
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
        
        # Vérifier le mot de passe actuel
        user = User.query.get(user_id)
        if not user or not user.admin_password_hash:
            return jsonify({'success': False, 'error': 'No admin password set. Please use setup first.'}), 400
        
        if not verify_admin_password(current_password, user.admin_password_hash):
            return jsonify({'success': False, 'error': 'Current password is incorrect'}), 400
        
        # Définir le nouveau mot de passe
        if set_admin_password(user_id, new_password):
            logger.info(f"✅ Admin password changed for user {user_id}")
            return jsonify({'success': True, 'message': 'Admin password updated successfully'})
        else:
            return jsonify({'success': False, 'error': 'Error updating password'}), 500
        
    except Exception as e:
        logger.error(f"Erreur API change_admin_password: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

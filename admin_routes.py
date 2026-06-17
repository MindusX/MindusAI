"""
Routes Admin - Interface d'administration Mindus Forge
Sécurisée avec CODE D'ACCÈS ADMIN (variable d'environnement).
Gestion des utilisateurs, codes VIP, statistiques et configuration.
AVEC GESTION DES ADMINISTRATEURS (SUPER ADMIN)
AVEC NOUVEAU BLUEPRINT POUR API PROVIDERS
"""

from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for
from functools import wraps
import logging
import os
from datetime import datetime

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
        return render_template('admin_login.html', error=error_msg)
    
    # Si déjà connecté, rediriger vers le dashboard
    if is_admin_session_valid(user_id):
        return redirect(url_for('admin.admin_dashboard'))
    
    if request.method == 'POST':
        access_code = request.form.get('access_code', '').strip()
        
        if not access_code:
            return render_template('admin_login.html', error="Code d'accès requis")
        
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
    """Crée un nouveau code VIP."""
    try:
        rollback_db_session()
        
        data = request.get_json()
        plan_type = data.get('plan_type', 'vip_solo')
        max_uses = data.get('max_uses', 1)
        expires_days = data.get('expires_days', None)
        
        if plan_type not in ['vip_solo', 'vip_pro', 'vip_enterprise']:
            return jsonify({'success': False, 'error': 'Plan type invalide'}), 400
        
        from payments_handlers import create_vip_code
        code = create_vip_code(plan_type, max_uses, expires_days)
        
        if code:
            return jsonify({'success': True, 'code': code})
        else:
            return jsonify({'success': False, 'error': 'Erreur lors de la création'}), 500
        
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

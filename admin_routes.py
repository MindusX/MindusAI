"""
Routes Admin - Interface d'administration Mindus Forge
Sécurisée avec CODE D'ACCÈS ADMIN (variable d'environnement).
Gestion des utilisateurs, codes VIP, statistiques, configuration,
ET GESTION COMPLÈTE DES MESSAGES UTILISATEURS (CONTACT MESSAGES)
AVEC SUPPORT DE L'ASSIGNATION DES CODES VIP À UN EMAIL UTILISATEUR.
AVEC GESTION DES ALERTES DE SÉCURITÉ VIP.
🆕🆕🆕 NOUVEAU: GESTION DES PROFILS UTILISATEURS (INITIALISATION AUTO)
"""

from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, Response
from functools import wraps
import logging
import os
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
from models import db, User, Subscription, VipCode, AuthorizedAdmin, ContactMessage, Notification, UserProfile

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

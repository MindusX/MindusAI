"""
Routes pour le système de notifications de Mindus Forge.
Endpoints API pour la gestion des notifications utilisateur.
VERSION CORRIGÉE : Utilisation de 'extra_data' au lieu de 'metadata'.
"""

from flask import Blueprint, request, jsonify, session
import logging

from handlers import login_required
from notification_handlers import (
    get_user_notifications,
    get_unread_count,
    mark_notification_as_read,
    mark_all_notifications_as_read,
    delete_notification,
    delete_all_notifications
)
from models import db, Notification

logger = logging.getLogger(__name__)

# Création du Blueprint
notification_bp = Blueprint('notifications', __name__, url_prefix='/api/notifications')


@notification_bp.route('', methods=['GET'])
@login_required
def get_notifications():
    """
    Récupère les notifications de l'utilisateur connecté.
    
    Query params:
        limit: Nombre de notifications (défaut: 20)
        offset: Décalage pour la pagination (défaut: 0)
        unread_only: Filtrer uniquement les non lues (défaut: false)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        limit = request.args.get('limit', 20, type=int)
        offset = request.args.get('offset', 0, type=int)
        unread_only = request.args.get('unread_only', 'false').lower() == 'true'
        
        # Limiter le nombre de notifications pour éviter les surcharges
        limit = min(limit, 100)
        
        result = get_user_notifications(
            user_id=user_id,
            limit=limit,
            offset=offset,
            only_unread=unread_only
        )
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_notifications: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@notification_bp.route('/unread-count', methods=['GET'])
@login_required
def get_unread_count_route():
    """
    Récupère le nombre de notifications non lues pour l'utilisateur connecté.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        count = get_unread_count(user_id)
        
        return jsonify({
            'success': True,
            'count': count
        }), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_unread_count_route: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@notification_bp.route('/<int:notification_id>/read', methods=['PUT'])
@login_required
def mark_as_read(notification_id):
    """
    Marque une notification spécifique comme lue.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        success = mark_notification_as_read(notification_id, user_id)
        
        if success:
            # Récupérer le nouveau compteur pour le frontend
            unread_count = get_unread_count(user_id)
            return jsonify({
                'success': True,
                'message': 'Notification marked as read',
                'unread_count': unread_count
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': 'Notification not found'
            }), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur dans mark_as_read: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@notification_bp.route('/read-all', methods=['PUT'])
@login_required
def mark_all_as_read():
    """
    Marque toutes les notifications de l'utilisateur comme lues.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        updated_count = mark_all_notifications_as_read(user_id)
        
        return jsonify({
            'success': True,
            'message': f'{updated_count} notifications marked as read',
            'updated_count': updated_count,
            'unread_count': 0
        }), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur dans mark_all_as_read: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@notification_bp.route('/<int:notification_id>', methods=['DELETE'])
@login_required
def delete_notification_route(notification_id):
    """
    Supprime une notification spécifique.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        success = delete_notification(notification_id, user_id)
        
        if success:
            unread_count = get_unread_count(user_id)
            return jsonify({
                'success': True,
                'message': 'Notification deleted',
                'unread_count': unread_count
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': 'Notification not found'
            }), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur dans delete_notification_route: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@notification_bp.route('/delete-all', methods=['DELETE'])
@login_required
def delete_all_notifications_route():
    """
    Supprime toutes les notifications de l'utilisateur.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        deleted_count = delete_all_notifications(user_id)
        
        return jsonify({
            'success': True,
            'message': f'{deleted_count} notifications deleted',
            'deleted_count': deleted_count,
            'unread_count': 0
        }), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur dans delete_all_notifications_route: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@notification_bp.route('/test', methods=['POST'])
@login_required
def test_notification():
    """
    Route de test pour créer une notification de démonstration.
    À utiliser uniquement en développement.
    """
    try:
        from notification_handlers import create_notification
        
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        notification = create_notification(
            user_id=user_id,
            notification_type='system',
            title='🔔 Notification de test',
            message='Ceci est une notification de test pour valider le système.',
            link='/dashboard',
            extra_data={'test': True}
        )
        
        if notification:
            return jsonify({
                'success': True,
                'message': 'Test notification created',
                'notification': notification
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': 'Failed to create test notification'
            }), 500
        
    except Exception as e:
        logger.error(f"❌ Erreur dans test_notification: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

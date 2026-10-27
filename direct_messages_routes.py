"""
Routes API pour la messagerie directe (Direct Messages) - Mindus Forge
Endpoints Flask pour la gestion des conversations et messages entre utilisateurs.
"""

from flask import Blueprint, request, jsonify, session
import logging
from datetime import datetime

from handlers import login_required
from direct_messages_handlers import (
    search_users,
    get_or_create_direct_conversation,
    get_user_direct_conversations,
    get_direct_conversation_details,
    delete_direct_conversation_for_user,
    send_direct_message,
    get_conversation_messages,
    mark_conversation_as_read,
    get_unread_direct_message_count,
    get_unread_conversations_count,
    get_sync_state,
    touch_user_presence
)
# ============================================================
# ✅ CORRECTION : Ajout des imports manquants
# ============================================================
from models import db, User, DirectConversation, DirectMessage

logger = logging.getLogger(__name__)

# Création du Blueprint
dm_bp = Blueprint('direct_messages', __name__, url_prefix='/api/messages')


# ============================================================
# ROUTES DE RECHERCHE D'UTILISATEURS
# ============================================================

@dm_bp.route('/users/search', methods=['GET'])
@login_required
def api_search_users():
    """
    Recherche des utilisateurs par nom, username ou email.
    Utilisé pour la fonction "Nouveau message".
    
    Query params:
        q: Terme de recherche (minimum 2 caractères)
        limit: Nombre maximum de résultats (défaut: 20)
    """
    try:
        user_id = session.get('user_id')
        query = request.args.get('q', '').strip()
        limit = request.args.get('limit', 20, type=int)
        limit = min(limit, 50)  # Sécurité
        
        if not query or len(query) < 2:
            return jsonify({'success': True, 'users': [], 'message': 'Minimum 2 characters'})
        
        users = search_users(query, user_id, limit)
        
        return jsonify({
            'success': True,
            'users': users,
            'count': len(users)
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_search_users: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES POUR LES CONVERSATIONS
# ============================================================

@dm_bp.route('/conversations', methods=['GET'])
@login_required
def api_get_conversations():
    """
    Récupère toutes les conversations de l'utilisateur.
    Triées par le dernier message.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        conversations = get_user_direct_conversations(user_id)
        
        return jsonify({
            'success': True,
            'conversations': conversations,
            'count': len(conversations)
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_conversations: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/conversations/start', methods=['POST'])
@login_required
def api_start_conversation():
    """
    Démarre une nouvelle conversation ou en récupère une existante.
    Envoie le premier message.
    
    Body:
        receiver_id: ID du destinataire
        message: Message initial (optionnel)
    """
    try:
        sender_id = session.get('user_id')
        data = request.get_json()
        
        receiver_id = data.get('receiver_id')
        initial_message = data.get('message', '').strip()
        
        if not receiver_id:
            return jsonify({'success': False, 'error': 'receiver_id is required'}), 400
        
        # Empêcher l'auto-envoi
        if int(receiver_id) == sender_id:
            return jsonify({'success': False, 'error': 'You cannot start a conversation with yourself'}), 400
        
        # Vérifier que le destinataire existe
        receiver = User.query.get(receiver_id)
        if not receiver:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        
        # Récupérer ou créer la conversation
        conversation = get_or_create_direct_conversation(sender_id, receiver_id)
        
        if not conversation:
            return jsonify({'success': False, 'error': 'Failed to create conversation'}), 500
        
        # Si un message initial est fourni, l'envoyer
        sent_message = None
        if initial_message:
            sent_message = send_direct_message(sender_id, receiver_id, initial_message)
            
            if not sent_message:
                return jsonify({
                    'success': False, 
                    'error': 'Failed to send message',
                    'conversation': conversation
                }), 500
        
        return jsonify({
            'success': True,
            'conversation': conversation,
            'message': sent_message,
            'message_sent': bool(sent_message)
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_start_conversation: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/conversations/<conversation_uuid>', methods=['GET'])
@login_required
def api_get_conversation(conversation_uuid):
    """
    Récupère les détails d'une conversation spécifique.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        conversation = get_direct_conversation_details(user_id, conversation_uuid)
        
        if not conversation:
            return jsonify({'success': False, 'error': 'Conversation not found'}), 404
        
        return jsonify({
            'success': True,
            'conversation': conversation
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_conversation: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/conversations/<conversation_uuid>', methods=['DELETE'])
@login_required
def api_delete_conversation(conversation_uuid):
    """
    Supprime (soft-delete) une conversation pour l'utilisateur.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        success = delete_direct_conversation_for_user(user_id, conversation_uuid)
        
        if success:
            return jsonify({'success': True, 'message': 'Conversation deleted'})
        else:
            return jsonify({'success': False, 'error': 'Conversation not found'}), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur api_delete_conversation: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES POUR LES MESSAGES
# ============================================================

@dm_bp.route('/conversations/<conversation_uuid>/messages', methods=['GET'])
@login_required
def api_get_messages(conversation_uuid):
    """
    Récupère les messages d'une conversation (paginé avec chargement infini).
    Marque les messages non lus comme lus automatiquement.
    
    Query params:
        limit: Nombre de messages (défaut: 50)
        before_id: ID du message avant lequel récupérer (pour la pagination)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        limit = request.args.get('limit', 50, type=int)
        limit = min(limit, 100)  # Sécurité
        before_id = request.args.get('before_id', type=int)
        
        result = get_conversation_messages(
            conversation_uuid=conversation_uuid,
            user_id=user_id,
            limit=limit,
            before_id=before_id
        )
        
        if not result.get('success'):
            return jsonify(result), 404 if 'not found' in result.get('error', '') else 500
        
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_messages: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/conversations/<conversation_uuid>/messages/send', methods=['POST'])
@login_required
def api_send_message(conversation_uuid):
    """
    Envoie un message dans une conversation existante.
    
    Body:
        content: Contenu du message
    """
    try:
        sender_id = session.get('user_id')
        data = request.get_json()
        
        content = data.get('content', '').strip()
        
        if not content:
            return jsonify({'success': False, 'error': 'Message content is required'}), 400
        
        # Vérifier que la conversation existe et que l'utilisateur est participant
        conversation = get_direct_conversation_details(sender_id, conversation_uuid)
        
        if not conversation:
            return jsonify({'success': False, 'error': 'Conversation not found'}), 404
        
        # ============================================================
        # ✅ CORRECTION : Maintenant DirectConversation est importé
        # ============================================================
        conv_obj = DirectConversation.query.filter_by(
            conversation_uuid=conversation_uuid
        ).first()
        
        if not conv_obj:
            return jsonify({'success': False, 'error': 'Conversation not found'}), 404
        
        receiver_id = conv_obj.get_other_participant(sender_id)
        
        # Envoyer le message
        message = send_direct_message(sender_id, receiver_id, content)
        
        if not message:
            return jsonify({'success': False, 'error': 'Failed to send message'}), 500
        
        return jsonify({
            'success': True,
            'message': message
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_send_message: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/conversations/<conversation_uuid>/read', methods=['POST'])
@login_required
def api_mark_conversation_read(conversation_uuid):
    """
    Marque tous les messages d'une conversation comme lus.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        count = mark_conversation_as_read(user_id, conversation_uuid)
        
        # Récupérer le nouveau total de messages non lus
        total_unread = get_unread_direct_message_count(user_id)
        
        return jsonify({
            'success': True,
            'marked_count': count,
            'total_unread': total_unread
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_mark_conversation_read: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES POUR LES NOTIFICATIONS ET COMPTEURS
# ============================================================

@dm_bp.route('/unread-count', methods=['GET'])
@login_required
def api_get_unread_count():
    """
    Récupère le nombre total de messages non lus pour l'utilisateur.
    Utilisé pour la bulle de notification de la barre de navigation.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        count = get_unread_direct_message_count(user_id)
        
        return jsonify({
            'success': True,
            'count': count
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_unread_count: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/unread-conversations', methods=['GET'])
@login_required
def api_get_unread_conversations_count():
    """
    Récupère le nombre de messages non lus par conversation.
    Utilisé pour afficher les badges sur la liste des conversations.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        unread_map = get_unread_conversations_count(user_id)
        
        return jsonify({
            'success': True,
            'unread_map': unread_map
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_unread_conversations_count: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# SYNCHRONISATION LÉGÈRE + PRÉSENCE
# ============================================================

@dm_bp.route('/sync', methods=['GET'])
@login_required
def api_sync():
    """
    Appelée toutes les quelques secondes par la page messagerie.

    Query params:
        conv:  UUID de la conversation ouverte (optionnel)
        after: id du dernier message déjà affiché dans cette conversation
    """
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401

        result = get_sync_state(
            user_id,
            conversation_uuid=request.args.get('conv') or None,
            after_id=request.args.get('after', 0, type=int) or 0
        )
        return jsonify(result), (200 if result.get('success') else 500)
    except Exception as e:
        logger.error(f"❌ Erreur api_sync: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/presence/ping', methods=['POST'])
@login_required
def api_presence_ping():
    """Heartbeat de présence : permet d'afficher « En ligne » aux autres utilisateurs."""
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'success': False, 'error': 'User not authenticated'}), 401
    return jsonify({'success': bool(touch_user_presence(user_id))})


# ============================================================
# ROUTE DE TEST POUR LA MESSAGERIE
# ============================================================

@dm_bp.route('/test', methods=['GET'])
@login_required
def api_test_dm():
    """
    Route de test pour vérifier que le blueprint est bien enregistré.
    """
    return jsonify({
        'success': True,
        'message': 'Direct Messages API is working!',
        'user_id': session.get('user_id')
    })

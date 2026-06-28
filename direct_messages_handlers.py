"""
Handlers pour la messagerie directe (Direct Messages) - Mindus Forge
Gère la logique métier des conversations et messages entre utilisateurs.
Fonctionnalités: Création de conversations, envoi de messages, lecture, suppression.
"""

import logging
from datetime import datetime
from typing import List, Dict, Optional, Any, Tuple
from sqlalchemy import or_, and_, func, desc, asc, text
from flask import current_app

from models import db, User, DirectConversation, DirectMessage, Notification

logger = logging.getLogger(__name__)


# ============================================================
# FONCTIONS DE RECHERCHE D'UTILISATEURS
# ============================================================

def search_users(query: str, current_user_id: int, limit: int = 20) -> List[Dict[str, Any]]:
    """
    Recherche des utilisateurs par nom, username ou email.
    Exclut l'utilisateur actuel.
    Utilisé pour la fonction "Nouveau message".
    
    Args:
        query: Terme de recherche (minimum 2 caractères)
        current_user_id: ID de l'utilisateur connecté
        limit: Nombre maximum de résultats
    
    Returns:
        Liste des utilisateurs trouvés formatée
    """
    try:
        if not query or len(query.strip()) < 2:
            return []
        
        search_term = f"%{query.strip().lower()}%"
        
        users = User.query.filter(
            User.id != current_user_id,
            User.is_active == True,
            or_(
                func.lower(User.name).like(search_term),
                func.lower(User.username).like(search_term),
                func.lower(User.email).like(search_term),
                func.lower(User.custom_email).like(search_term)
            )
        ).limit(limit).all()
        
        results = []
        for user in users:
            # Déterminer l'email principal
            email = user.custom_email or user.email
            if email and '@users.noreply.github.com' in email:
                email = None
            
            results.append({
                'id': user.id,
                'name': user.name or user.username or 'User',
                'username': user.username,
                'email': email,
                'avatar_url': user.avatar_url,
                'platform': user.platform
            })
        
        logger.info(f"🔍 Recherche utilisateurs: '{query}' -> {len(results)} résultats")
        return results
        
    except Exception as e:
        logger.error(f"❌ Erreur search_users: {e}")
        return []


# ============================================================
# FONCTIONS POUR LES CONVERSATIONS
# ============================================================

def get_or_create_direct_conversation(user1_id: int, user2_id: int) -> Optional[Dict[str, Any]]:
    """
    Récupère une conversation existante entre deux utilisateurs ou en crée une nouvelle.
    Normalise l'ordre des participants pour éviter les duplications.
    
    Args:
        user1_id: ID du premier utilisateur
        user2_id: ID du second utilisateur
    
    Returns:
        Dictionnaire de la conversation ou None en cas d'erreur
    """
    try:
        # Empêcher une conversation avec soi-même
        if user1_id == user2_id:
            logger.warning(f"⚠️ Tentative de conversation avec soi-même: user {user1_id}")
            return None
        
        # Normaliser l'ordre des participants
        if user1_id > user2_id:
            participant1_id, participant2_id = user2_id, user1_id
        else:
            participant1_id, participant2_id = user1_id, user2_id
        
        # Vérifier que les deux utilisateurs existent
        user1 = User.query.get(participant1_id)
        user2 = User.query.get(participant2_id)
        
        if not user1 or not user2:
            logger.error(f"❌ Utilisateur non trouvé: {participant1_id} ou {participant2_id}")
            return None
        
        # Chercher une conversation existante
        conversation = DirectConversation.query.filter_by(
            participant1_id=participant1_id,
            participant2_id=participant2_id
        ).first()
        
        if conversation:
            logger.info(f"📨 Conversation existante trouvée: {conversation.conversation_uuid}")
            return conversation.to_dict()
        
        # Créer une nouvelle conversation
        new_conversation = DirectConversation(
            participant1_id=participant1_id,
            participant2_id=participant2_id,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow()
        )
        
        db.session.add(new_conversation)
        db.session.commit()
        
        logger.info(f"✅ Nouvelle conversation créée: {new_conversation.conversation_uuid}")
        return new_conversation.to_dict()
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur get_or_create_direct_conversation: {e}")
        return None


def get_user_direct_conversations(user_id: int) -> List[Dict[str, Any]]:
    """
    Récupère toutes les conversations d'un utilisateur, triées par le dernier message.
    N'inclut pas les conversations marquées comme supprimées pour cet utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Liste des conversations formatées
    """
    try:
        # Récupérer les conversations où l'utilisateur est participant
        conversations = DirectConversation.query.filter(
            or_(
                and_(
                    DirectConversation.participant1_id == user_id,
                    DirectConversation.participant1_deleted == False
                ),
                and_(
                    DirectConversation.participant2_id == user_id,
                    DirectConversation.participant2_deleted == False
                )
            )
        ).order_by(DirectConversation.updated_at.desc()).all()
        
        results = []
        for conv in conversations:
            # Vérifier que l'autre participant existe encore
            other_id = conv.get_other_participant(user_id)
            other_user = User.query.get(other_id)
            
            if not other_user:
                # Si l'autre utilisateur n'existe plus, marquer comme supprimé
                if conv.participant1_id == user_id:
                    conv.participant1_deleted = True
                else:
                    conv.participant2_deleted = True
                db.session.commit()
                continue
            
            results.append(conv.to_dict(user_id))
        
        logger.info(f"📋 {len(results)} conversations récupérées pour user {user_id}")
        return results
        
    except Exception as e:
        logger.error(f"❌ Erreur get_user_direct_conversations: {e}")
        return []


def get_direct_conversation_details(user_id: int, conversation_uuid: str) -> Optional[Dict[str, Any]]:
    """
    Récupère les détails d'une conversation spécifique.
    Vérifie que l'utilisateur est un participant.
    
    Args:
        user_id: ID de l'utilisateur
        conversation_uuid: UUID de la conversation
    
    Returns:
        Dictionnaire de la conversation ou None
    """
    try:
        conversation = DirectConversation.query.filter_by(
            conversation_uuid=conversation_uuid
        ).first()
        
        if not conversation:
            logger.warning(f"⚠️ Conversation non trouvée: {conversation_uuid}")
            return None
        
        if not conversation.is_participant(user_id):
            logger.warning(f"⚠️ User {user_id} n'est pas participant de {conversation_uuid}")
            return None
        
        # Vérifier si l'utilisateur a supprimé la conversation
        if (conversation.participant1_id == user_id and conversation.participant1_deleted) or \
           (conversation.participant2_id == user_id and conversation.participant2_deleted):
            logger.info(f"ℹ️ Conversation {conversation_uuid} supprimée par user {user_id}")
            return None
        
        return conversation.to_dict(user_id)
        
    except Exception as e:
        logger.error(f"❌ Erreur get_direct_conversation_details: {e}")
        return None


def delete_direct_conversation_for_user(user_id: int, conversation_uuid: str) -> bool:
    """
    Marque une conversation comme supprimée pour un utilisateur (soft delete).
    
    Args:
        user_id: ID de l'utilisateur
        conversation_uuid: UUID de la conversation
    
    Returns:
        True si succès, False sinon
    """
    try:
        conversation = DirectConversation.query.filter_by(
            conversation_uuid=conversation_uuid
        ).first()
        
        if not conversation:
            logger.warning(f"⚠️ Conversation non trouvée: {conversation_uuid}")
            return False
        
        if not conversation.is_participant(user_id):
            logger.warning(f"⚠️ User {user_id} n'est pas participant de {conversation_uuid}")
            return False
        
        # Marquer comme supprimé pour cet utilisateur
        if conversation.participant1_id == user_id:
            conversation.participant1_deleted = True
        else:
            conversation.participant2_deleted = True
        
        db.session.commit()
        
        logger.info(f"🗑️ Conversation {conversation_uuid} supprimée pour user {user_id}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur delete_direct_conversation_for_user: {e}")
        return False


# ============================================================
# FONCTIONS POUR LES MESSAGES
# ============================================================

def send_direct_message(
    sender_id: int,
    receiver_id: int,
    content: str
) -> Optional[Dict[str, Any]]:
    """
    Envoie un message direct entre deux utilisateurs.
    1. Récupère ou crée la conversation.
    2. Crée le nouveau message.
    3. Met à jour les métadonnées de la conversation.
    4. Crée une notification pour le destinataire.
    
    Args:
        sender_id: ID de l'expéditeur
        receiver_id: ID du destinataire
        content: Contenu du message
    
    Returns:
        Dictionnaire du message créé ou None en cas d'erreur
    """
    try:
        if not content or len(content.strip()) == 0:
            logger.warning("⚠️ Tentative d'envoi de message vide")
            return None
        
        if sender_id == receiver_id:
            logger.warning(f"⚠️ Tentative d'auto-envoi de message par user {sender_id}")
            return None
        
        # Vérifier que le destinataire existe
        receiver = User.query.get(receiver_id)
        if not receiver:
            logger.error(f"❌ Destinataire non trouvé: {receiver_id}")
            return None
        
        # Normaliser l'ordre des participants
        if sender_id > receiver_id:
            participant1_id, participant2_id = receiver_id, sender_id
        else:
            participant1_id, participant2_id = sender_id, receiver_id
        
        # Récupérer ou créer la conversation
        conversation = DirectConversation.query.filter_by(
            participant1_id=participant1_id,
            participant2_id=participant2_id
        ).first()
        
        if not conversation:
            conversation = DirectConversation(
                participant1_id=participant1_id,
                participant2_id=participant2_id,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.session.add(conversation)
            db.session.flush()  # Pour obtenir l'ID
        
        # Si la conversation était supprimée par l'expéditeur, la restaurer
        if conversation.participant1_id == sender_id and conversation.participant1_deleted:
            conversation.participant1_deleted = False
        elif conversation.participant2_id == sender_id and conversation.participant2_deleted:
            conversation.participant2_deleted = False
        
        # Créer le message
        new_message = DirectMessage(
            conversation_id=conversation.id,
            sender_id=sender_id,
            content=content.strip(),
            created_at=datetime.utcnow()
        )
        
        db.session.add(new_message)
        
        # Mettre à jour les métadonnées de la conversation
        conversation.last_message_preview = content[:255]
        conversation.last_message_at = datetime.utcnow()
        conversation.updated_at = datetime.utcnow()
        
        # Si le destinataire a lu tous les messages, on réinitialise son last_read
        # pour indiquer qu'il y a de nouveaux messages
        if conversation.participant1_id == receiver_id:
            # Le destinataire est participant1
            conversation.participant1_last_read_at = None
        else:
            # Le destinataire est participant2
            conversation.participant2_last_read_at = None
        
        db.session.commit()
        
        logger.info(f"💬 Message envoyé: {sender_id} -> {receiver_id} (conv: {conversation.conversation_uuid})")
        
        # ============================================================
        # CRÉER UNE NOTIFICATION POUR LE DESTINATAIRE
        # ============================================================
        try:
            from notification_handlers import create_notification
            sender = User.query.get(sender_id)
            sender_name = sender.name or sender.username or 'Un utilisateur'
            
            # Tronquer le message pour la notification
            preview = content[:50] if len(content) > 50 else content
            if len(content) > 50:
                preview += '...'
            
            create_notification(
                user_id=receiver_id,
                notification_type='new_direct_message',
                title=f'💬 Nouveau message de {sender_name}',
                message=preview,
                link=f'/messages/{conversation.conversation_uuid}',
                extra_data={
                    'sender_id': sender_id,
                    'sender_name': sender_name,
                    'conversation_uuid': conversation.conversation_uuid,
                    'message_preview': preview
                }
            )
            logger.info(f"🔔 Notification de message envoyée à user {receiver_id}")
            
        except Exception as notif_error:
            logger.warning(f"⚠️ Erreur création notification: {notif_error}")
        
        return new_message.to_dict(sender_id)
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur send_direct_message: {e}")
        import traceback
        traceback.print_exc()
        return None


def get_conversation_messages(
    conversation_uuid: str,
    user_id: int,
    limit: int = 50,
    before_id: Optional[int] = None
) -> Dict[str, Any]:
    """
    Récupère les messages d'une conversation avec pagination.
    Marque les messages non lus comme lus pour l'utilisateur.
    
    Args:
        conversation_uuid: UUID de la conversation
        user_id: ID de l'utilisateur (pour vérification et marquage)
        limit: Nombre de messages à récupérer
        before_id: ID du message avant lequel récupérer (pour le chargement infini)
    
    Returns:
        Dictionnaire avec les messages et métadonnées de pagination
    """
    try:
        conversation = DirectConversation.query.filter_by(
            conversation_uuid=conversation_uuid
        ).first()
        
        if not conversation:
            logger.warning(f"⚠️ Conversation non trouvée: {conversation_uuid}")
            return {'success': False, 'error': 'Conversation not found', 'messages': []}
        
        if not conversation.is_participant(user_id):
            logger.warning(f"⚠️ User {user_id} n'est pas participant de {conversation_uuid}")
            return {'success': False, 'error': 'Not authorized', 'messages': []}
        
        # Construire la requête
        query = DirectMessage.query.filter_by(
            conversation_id=conversation.id
        )
        
        # Pagination (chargement infini vers le haut)
        if before_id:
            query = query.filter(DirectMessage.id < before_id)
        
        # Récupérer les messages (du plus récent au plus ancien pour la pagination)
        messages = query.order_by(DirectMessage.created_at.desc()).limit(limit).all()
        messages.reverse()  # Remettre dans l'ordre chronologique pour l'affichage
        
        # Vérifier s'il y a plus de messages
        has_more = False
        if messages:
            first_msg_id = messages[0].id
            older_count = DirectMessage.query.filter(
                DirectMessage.conversation_id == conversation.id,
                DirectMessage.id < first_msg_id
            ).count()
            has_more = older_count > 0
        
        # ============================================================
        # MARQUER LES MESSAGES NON LUS COMME LUS
        # ============================================================
        # Un message est non lu s'il n'est pas de l'utilisateur et qu'il est plus récent
        # que son dernier_read_at
        
        if user_id == conversation.participant1_id:
            last_read = conversation.participant1_last_read_at
        else:
            last_read = conversation.participant2_last_read_at
        
        # Récupérer les messages non lus (envoyés par l'autre)
        unread_query = DirectMessage.query.filter(
            DirectMessage.conversation_id == conversation.id,
            DirectMessage.sender_id != user_id
        )
        
        if last_read:
            unread_query = unread_query.filter(DirectMessage.created_at > last_read)
        
        unread_messages = unread_query.all()
        
        if unread_messages:
            # Marquer la conversation comme lue pour cet utilisateur
            now = datetime.utcnow()
            if user_id == conversation.participant1_id:
                conversation.participant1_last_read_at = now
            else:
                conversation.participant2_last_read_at = now
            db.session.commit()
            logger.info(f"📖 {len(unread_messages)} messages marqués comme lus pour user {user_id}")
        
        # Formater les messages
        formatted_messages = [m.to_dict(user_id) for m in messages]
        
        # Récupérer le nom de l'autre participant pour l'affichage
        other_id = conversation.get_other_participant(user_id)
        other_user = User.query.get(other_id)
        
        return {
            'success': True,
            'messages': formatted_messages,
            'conversation': conversation.to_dict(user_id),
            'other_user': {
                'id': other_user.id if other_user else None,
                'name': other_user.name if other_user else 'Unknown User',
                'username': other_user.username if other_user else 'unknown',
                'avatar_url': other_user.avatar_url if other_user else None
            } if other_user else None,
            'pagination': {
                'limit': limit,
                'has_more': has_more,
                'before_id': messages[0].id if messages else None
            },
            'unread_marked_count': len(unread_messages)
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_conversation_messages: {e}")
        import traceback
        traceback.print_exc()
        return {'success': False, 'error': str(e), 'messages': []}


def mark_conversation_as_read(user_id: int, conversation_uuid: str) -> int:
    """
    Marque tous les messages d'une conversation comme lus pour un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
        conversation_uuid: UUID de la conversation
    
    Returns:
        Nombre de messages marqués comme lus
    """
    try:
        conversation = DirectConversation.query.filter_by(
            conversation_uuid=conversation_uuid
        ).first()
        
        if not conversation:
            logger.warning(f"⚠️ Conversation non trouvée: {conversation_uuid}")
            return 0
        
        if not conversation.is_participant(user_id):
            logger.warning(f"⚠️ User {user_id} n'est pas participant de {conversation_uuid}")
            return 0
        
        # Mettre à jour le last_read_at
        now = datetime.utcnow()
        if user_id == conversation.participant1_id:
            conversation.participant1_last_read_at = now
        else:
            conversation.participant2_last_read_at = now
        
        db.session.commit()
        
        # Compter les messages marqués comme lus (pour l'info)
        if user_id == conversation.participant1_id:
            count = DirectMessage.query.filter(
                DirectMessage.conversation_id == conversation.id,
                DirectMessage.sender_id == conversation.participant2_id,
                DirectMessage.created_at <= now
            ).count()
        else:
            count = DirectMessage.query.filter(
                DirectMessage.conversation_id == conversation.id,
                DirectMessage.sender_id == conversation.participant1_id,
                DirectMessage.created_at <= now
            ).count()
        
        logger.info(f"📖 Conversation {conversation_uuid} marquée comme lue pour user {user_id}")
        return count
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur mark_conversation_as_read: {e}")
        return 0


def get_unread_direct_message_count(user_id: int) -> int:
    """
    Récupère le nombre total de messages non lus pour un utilisateur dans toutes ses conversations.
    Utilisé pour la bulle de notification de la barre de navigation.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Nombre total de messages non lus
    """
    try:
        # Récupérer toutes les conversations où l'utilisateur est participant
        conversations = DirectConversation.query.filter(
            or_(
                and_(
                    DirectConversation.participant1_id == user_id,
                    DirectConversation.participant1_deleted == False
                ),
                and_(
                    DirectConversation.participant2_id == user_id,
                    DirectConversation.participant2_deleted == False
                )
            )
        ).all()
        
        total_unread = 0
        
        for conv in conversations:
            total_unread += conv.get_unread_count(user_id)
        
        return total_unread
        
    except Exception as e:
        logger.error(f"❌ Erreur get_unread_direct_message_count: {e}")
        return 0


def get_unread_conversations_count(user_id: int) -> Dict[int, int]:
    """
    Récupère le nombre de messages non lus par conversation pour un utilisateur.
    Utile pour afficher les badges sur la liste des conversations.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Dictionnaire {conversation_id: unread_count}
    """
    try:
        conversations = DirectConversation.query.filter(
            or_(
                and_(
                    DirectConversation.participant1_id == user_id,
                    DirectConversation.participant1_deleted == False
                ),
                and_(
                    DirectConversation.participant2_id == user_id,
                    DirectConversation.participant2_deleted == False
                )
            )
        ).all()
        
        result = {}
        for conv in conversations:
            count = conv.get_unread_count(user_id)
            if count > 0:
                result[conv.conversation_uuid] = count
        
        return result
        
    except Exception as e:
        logger.error(f"❌ Erreur get_unread_conversations_count: {e}")
        return {}

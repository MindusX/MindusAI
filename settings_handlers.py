"""
Handlers pour le système de notifications de Mindus Forge.
Gère la création, la récupération et la gestion des notifications utilisateur.
VERSION CORRIGÉE : Utilisation de 'extra_data' au lieu de 'metadata'.
AVEC NOTIFICATIONS POUR LES CLÉS API ET PROFIL INCOMPLET.
"""

import logging
from datetime import datetime
from typing import Dict, List, Optional, Any
from sqlalchemy import func, desc

from models import db, Notification, User

logger = logging.getLogger(__name__)


def create_notification(
    user_id: int,
    notification_type: str,
    title: str,
    message: str,
    link: Optional[str] = None,
    extra_data: Optional[Dict[str, Any]] = None
) -> Optional[Dict[str, Any]]:
    """
    Crée une nouvelle notification pour un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur destinataire
        notification_type: Type de notification (forge_success, forge_failed, etc.)
        title: Titre de la notification
        message: Corps du message
        link: URL de redirection (optionnel)
        extra_data: Données supplémentaires (optionnel)
    
    Returns:
        Dictionnaire avec les données de la notification ou None en cas d'erreur
    """
    try:
        # Vérifier que l'utilisateur existe
        user = User.query.get(user_id)
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé pour la création de notification")
            return None
        
        # Créer la notification
        notification = Notification(
            user_id=user_id,
            type=notification_type,
            title=title,
            message=message,
            link=link,
            extra_data=extra_data or {},
            is_read=False,
            created_at=datetime.utcnow()
        )
        
        db.session.add(notification)
        db.session.commit()
        
        logger.info(f"✅ Notification créée pour user {user_id}: {notification_type} - {title}")
        
        return notification.to_dict()
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur lors de la création de la notification: {str(e)}")
        return None


def get_user_notifications(
    user_id: int,
    limit: int = 20,
    offset: int = 0,
    only_unread: bool = False
) -> Dict[str, Any]:
    """
    Récupère les notifications d'un utilisateur avec pagination.
    
    Args:
        user_id: ID de l'utilisateur
        limit: Nombre de notifications à récupérer
        offset: Décalage pour la pagination
        only_unread: Si True, ne récupère que les notifications non lues
    
    Returns:
        Dictionnaire avec la liste des notifications et les métadonnées de pagination
    """
    try:
        query = Notification.query.filter_by(user_id=user_id)
        
        if only_unread:
            query = query.filter_by(is_read=False)
        
        total_count = query.count()
        
        notifications = query.order_by(
            desc(Notification.created_at)
        ).offset(offset).limit(limit).all()
        
        return {
            'success': True,
            'notifications': [n.to_dict() for n in notifications],
            'pagination': {
                'total': total_count,
                'limit': limit,
                'offset': offset,
                'has_more': (offset + limit) < total_count
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur lors de la récupération des notifications: {str(e)}")
        return {
            'success': False,
            'error': str(e),
            'notifications': [],
            'pagination': {'total': 0, 'limit': limit, 'offset': offset, 'has_more': False}
        }


def get_unread_count(user_id: int) -> int:
    """
    Récupère le nombre de notifications non lues pour un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Nombre de notifications non lues
    """
    try:
        count = Notification.query.filter_by(
            user_id=user_id,
            is_read=False
        ).count()
        
        return count
        
    except Exception as e:
        logger.error(f"❌ Erreur lors du comptage des notifications non lues: {str(e)}")
        return 0


def mark_notification_as_read(notification_id: int, user_id: int) -> bool:
    """
    Marque une notification comme lue.
    
    Args:
        notification_id: ID de la notification
        user_id: ID de l'utilisateur (pour vérification de propriété)
    
    Returns:
        True si succès, False sinon
    """
    try:
        notification = Notification.query.filter_by(
            id=notification_id,
            user_id=user_id
        ).first()
        
        if not notification:
            logger.warning(f"⚠️ Notification {notification_id} non trouvée pour user {user_id}")
            return False
        
        notification.is_read = True
        notification.read_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"✅ Notification {notification_id} marquée comme lue")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur lors du marquage de la notification: {str(e)}")
        return False


def mark_all_notifications_as_read(user_id: int) -> int:
    """
    Marque toutes les notifications d'un utilisateur comme lues.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Nombre de notifications marquées comme lues
    """
    try:
        now = datetime.utcnow()
        
        updated = Notification.query.filter_by(
            user_id=user_id,
            is_read=False
        ).update({
            'is_read': True,
            'read_at': now
        })
        
        db.session.commit()
        
        logger.info(f"✅ {updated} notifications marquées comme lues pour user {user_id}")
        return updated
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur lors du marquage de toutes les notifications: {str(e)}")
        return 0


def delete_notification(notification_id: int, user_id: int) -> bool:
    """
    Supprime une notification.
    
    Args:
        notification_id: ID de la notification
        user_id: ID de l'utilisateur (pour vérification de propriété)
    
    Returns:
        True si succès, False sinon
    """
    try:
        notification = Notification.query.filter_by(
            id=notification_id,
            user_id=user_id
        ).first()
        
        if not notification:
            logger.warning(f"⚠️ Notification {notification_id} non trouvée pour user {user_id}")
            return False
        
        db.session.delete(notification)
        db.session.commit()
        
        logger.info(f"🗑️ Notification {notification_id} supprimée")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur lors de la suppression de la notification: {str(e)}")
        return False


def delete_all_notifications(user_id: int) -> int:
    """
    Supprime toutes les notifications d'un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Nombre de notifications supprimées
    """
    try:
        deleted = Notification.query.filter_by(user_id=user_id).delete()
        db.session.commit()
        
        logger.info(f"🗑️ {deleted} notifications supprimées pour user {user_id}")
        return deleted
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur lors de la suppression de toutes les notifications: {str(e)}")
        return 0


# ============================================================
# FONCTIONS DE NOTIFICATION SPÉCIFIQUES
# ============================================================

def create_forge_notification(
    user_id: int,
    task_id: int,
    repository_name: str,
    success: bool,
    files_count: int = 0
) -> Optional[Dict[str, Any]]:
    """
    Crée une notification pour une tâche Forge.
    
    Args:
        user_id: ID de l'utilisateur
        task_id: ID de la tâche Forge
        repository_name: Nom du dépôt
        success: Succès ou échec de la tâche
        files_count: Nombre de fichiers générés
    
    Returns:
        Dictionnaire de la notification créée ou None
    """
    if success:
        notification_type = 'forge_success'
        title = '✅ Génération réussie'
        message = f'Votre projet "{repository_name}" a été généré avec succès avec {files_count} fichier(s).'
        link = f'/forge/tasks/{task_id}'
        extra_data = {
            'task_id': task_id,
            'repository_name': repository_name,
            'files_count': files_count,
            'success': True
        }
    else:
        notification_type = 'forge_failed'
        title = '❌ Échec de la génération'
        message = f'La génération du projet "{repository_name}" a échoué. Veuillez réessayer ou contacter le support.'
        link = f'/forge/tasks/{task_id}'
        extra_data = {
            'task_id': task_id,
            'repository_name': repository_name,
            'success': False
        }
    
    return create_notification(
        user_id=user_id,
        notification_type=notification_type,
        title=title,
        message=message,
        link=link,
        extra_data=extra_data
    )


def create_api_key_notification(
    user_id: int,
    key_name: str,
    key_id: int
) -> Optional[Dict[str, Any]]:
    """
    Crée une notification pour la création d'une clé API.
    
    Args:
        user_id: ID de l'utilisateur
        key_name: Nom de la clé API créée
        key_id: ID de la clé API
    
    Returns:
        Dictionnaire de la notification créée ou None
    """
    notification_type = 'api_key_created'
    title = '🔑 Nouvelle clé API créée'
    message = f'Votre clé API "{key_name}" a été créée avec succès.'
    link = '/api-keys'
    extra_data = {
        'key_id': key_id,
        'key_name': key_name,
        'created_at': datetime.utcnow().isoformat()
    }
    
    return create_notification(
        user_id=user_id,
        notification_type=notification_type,
        title=title,
        message=message,
        link=link,
        extra_data=extra_data
    )


# ============================================================
# 🔥 NOUVELLE FONCTION : NOTIFICATION DE PROFIL INCOMPLET
# ============================================================

def create_profile_incomplete_notification(
    user_id: int,
    missing_fields: List[str]
) -> Optional[Dict[str, Any]]:
    """
    Crée une notification pour demander à l'utilisateur de compléter son profil.
    
    Args:
        user_id: ID de l'utilisateur
        missing_fields: Liste des champs manquants (ex: ['email', 'name', 'bio'])
    
    Returns:
        Dictionnaire de la notification créée ou None
    """
    # Construire le message en fonction des champs manquants
    field_names = {
        'email': 'adresse email',
        'name': 'nom',
        'bio': 'biographie',
        'username': 'nom d\'utilisateur',
        'phone': 'numéro de téléphone',
        'location': 'localisation'
    }
    
    missing_labels = [field_names.get(field, field) for field in missing_fields if field in field_names]
    
    if not missing_labels:
        return None
    
    if len(missing_labels) == 1:
        message = f'Veuillez compléter votre {missing_labels[0]} dans les paramètres.'
    else:
        formatted_list = ', '.join(missing_labels[:-1]) + ' et ' + missing_labels[-1]
        message = f'Veuillez compléter votre {formatted_list} dans les paramètres.'
    
    notification_type = 'profile_incomplete'
    title = '👤 Profil incomplet'
    link = '/parametre'
    extra_data = {
        'missing_fields': missing_fields,
        'missing_labels': missing_labels
    }
    
    return create_notification(
        user_id=user_id,
        notification_type=notification_type,
        title=title,
        message=message,
        link=link,
        extra_data=extra_data
    )


def create_contact_message_notification(
    admin_user_ids: List[int],
    message_id: int,
    sender_name: str,
    subject: str
) -> List[Optional[Dict[str, Any]]]:
    """
    Crée des notifications pour les administrateurs lorsqu'un nouveau message de contact est reçu.
    
    Args:
        admin_user_ids: Liste des IDs des administrateurs
        message_id: ID du message de contact
        sender_name: Nom de l'expéditeur
        subject: Sujet du message
    
    Returns:
        Liste des notifications créées
    """
    notifications = []
    
    for admin_id in admin_user_ids:
        notification = create_notification(
            user_id=admin_id,
            notification_type='new_contact_message',
            title='📩 Nouveau message de contact',
            message=f'Message de {sender_name}: "{subject}"',
            link=f'/admin/messages/{message_id}',
            extra_data={
                'message_id': message_id,
                'sender_name': sender_name,
                'subject': subject
            }
        )
        if notification:
            notifications.append(notification)
    
    return notifications


def create_system_notification(
    user_ids: List[int],
    title: str,
    message: str,
    link: Optional[str] = None
) -> List[Optional[Dict[str, Any]]]:
    """
    Crée une notification système pour une liste d'utilisateurs.
    
    Args:
        user_ids: Liste des IDs des utilisateurs
        title: Titre de la notification
        message: Corps du message
        link: URL de redirection (optionnel)
    
    Returns:
        Liste des notifications créées
    """
    notifications = []
    
    for user_id in user_ids:
        notification = create_notification(
            user_id=user_id,
            notification_type='system',
            title=title,
            message=message,
            link=link,
            extra_data={'system': True}
        )
        if notification:
            notifications.append(notification)
    
    return notifications

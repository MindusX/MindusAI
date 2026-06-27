"""
Handlers pour le système de notifications de Mindus Forge.
Gère la création, la récupération et la gestion des notifications utilisateur.
VERSION CORRIGÉE : Utilisation de 'extra_data' au lieu de 'metadata'.
TOUS LES MESSAGES EN ANGLAIS.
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
    Creates a new notification for a user.
    
    Args:
        user_id: ID of the recipient user
        notification_type: Type of notification (forge_success, forge_failed, etc.)
        title: Notification title
        message: Notification message body
        link: Redirect URL (optional)
        extra_data: Additional data (optional)
    
    Returns:
        Dictionary with notification data or None on error
    """
    try:
        # Verify user exists
        user = User.query.get(user_id)
        if not user:
            logger.error(f"User {user_id} not found for notification creation")
            return None
        
        # Create notification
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
        
        logger.info(f"✅ Notification created for user {user_id}: {notification_type} - {title}")
        
        return notification.to_dict()
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Error creating notification: {str(e)}")
        return None


def get_user_notifications(
    user_id: int,
    limit: int = 20,
    offset: int = 0,
    only_unread: bool = False
) -> Dict[str, Any]:
    """
    Retrieves a user's notifications with pagination.
    
    Args:
        user_id: ID of the user
        limit: Number of notifications to retrieve
        offset: Pagination offset
        only_unread: If True, only returns unread notifications
    
    Returns:
        Dictionary with notifications list and pagination metadata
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
        logger.error(f"❌ Error retrieving notifications: {str(e)}")
        return {
            'success': False,
            'error': str(e),
            'notifications': [],
            'pagination': {'total': 0, 'limit': limit, 'offset': offset, 'has_more': False}
        }


def get_all_security_notifications(
    limit: int = 50,
    offset: int = 0
) -> Dict[str, Any]:
    """
    Retrieves all VIP security alerts (admin only).
    Returns all notifications of type 'vip_security_alert' regardless of user.
    
    Args:
        limit: Number of notifications to retrieve
        offset: Pagination offset
    
    Returns:
        Dictionary with notifications list and pagination metadata
    """
    try:
        query = Notification.query.filter_by(type='vip_security_alert')
        
        total_count = query.count()
        
        notifications = query.order_by(
            desc(Notification.created_at)
        ).offset(offset).limit(limit).all()
        
        # Enrich with owner details
        enriched = []
        for n in notifications:
            notif_dict = n.to_dict()
            owner = User.query.get(n.user_id)
            if owner:
                notif_dict['owner_email'] = owner.custom_email or owner.email
                notif_dict['owner_name'] = owner.name or owner.username
            enriched.append(notif_dict)
        
        return {
            'success': True,
            'notifications': enriched,
            'pagination': {
                'total': total_count,
                'limit': limit,
                'offset': offset,
                'has_more': (offset + limit) < total_count
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Error retrieving security notifications: {str(e)}")
        return {
            'success': False,
            'error': str(e),
            'notifications': [],
            'pagination': {'total': 0, 'limit': limit, 'offset': offset, 'has_more': False}
        }


def get_unread_count(user_id: int) -> int:
    """
    Gets the number of unread notifications for a user.
    
    Args:
        user_id: ID of the user
    
    Returns:
        Number of unread notifications
    """
    try:
        count = Notification.query.filter_by(
            user_id=user_id,
            is_read=False
        ).count()
        
        return count
        
    except Exception as e:
        logger.error(f"❌ Error counting unread notifications: {str(e)}")
        return 0


def get_unread_security_count() -> int:
    """
    Gets the number of unread VIP security alerts (for admin dashboard).
    
    Returns:
        Number of unread security alerts
    """
    try:
        count = Notification.query.filter_by(
            type='vip_security_alert',
            is_read=False
        ).count()
        
        return count
        
    except Exception as e:
        logger.error(f"❌ Error counting unread security alerts: {str(e)}")
        return 0


def mark_notification_as_read(notification_id: int, user_id: int) -> bool:
    """
    Marks a notification as read.
    
    Args:
        notification_id: ID of the notification
        user_id: ID of the user (for ownership verification)
    
    Returns:
        True if successful, False otherwise
    """
    try:
        notification = Notification.query.filter_by(
            id=notification_id,
            user_id=user_id
        ).first()
        
        if not notification:
            logger.warning(f"⚠️ Notification {notification_id} not found for user {user_id}")
            return False
        
        notification.is_read = True
        notification.read_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"✅ Notification {notification_id} marked as read")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Error marking notification as read: {str(e)}")
        return False


def mark_security_notification_as_read(notification_id: int) -> bool:
    """
    Marks a security notification as read (admin only, no user check).
    
    Args:
        notification_id: ID of the notification
    
    Returns:
        True if successful, False otherwise
    """
    try:
        notification = Notification.query.get(notification_id)
        
        if not notification:
            logger.warning(f"⚠️ Security notification {notification_id} not found")
            return False
        
        notification.is_read = True
        notification.read_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"✅ Security notification {notification_id} marked as read")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Error marking security notification as read: {str(e)}")
        return False


def mark_all_notifications_as_read(user_id: int) -> int:
    """
    Marks all notifications for a user as read.
    
    Args:
        user_id: ID of the user
    
    Returns:
        Number of notifications marked as read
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
        
        logger.info(f"✅ {updated} notifications marked as read for user {user_id}")
        return updated
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Error marking all notifications as read: {str(e)}")
        return 0


def mark_all_security_alerts_as_read() -> int:
    """
    Marks all VIP security alerts as read (admin only).
    
    Returns:
        Number of notifications marked as read
    """
    try:
        now = datetime.utcnow()
        
        updated = Notification.query.filter_by(
            type='vip_security_alert',
            is_read=False
        ).update({
            'is_read': True,
            'read_at': now
        })
        
        db.session.commit()
        
        logger.info(f"✅ {updated} security alerts marked as read")
        return updated
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Error marking all security alerts as read: {str(e)}")
        return 0


def delete_notification(notification_id: int, user_id: int) -> bool:
    """
    Deletes a notification.
    
    Args:
        notification_id: ID of the notification
        user_id: ID of the user (for ownership verification)
    
    Returns:
        True if successful, False otherwise
    """
    try:
        notification = Notification.query.filter_by(
            id=notification_id,
            user_id=user_id
        ).first()
        
        if not notification:
            logger.warning(f"⚠️ Notification {notification_id} not found for user {user_id}")
            return False
        
        db.session.delete(notification)
        db.session.commit()
        
        logger.info(f"🗑️ Notification {notification_id} deleted")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Error deleting notification: {str(e)}")
        return False


def delete_all_notifications(user_id: int) -> int:
    """
    Deletes all notifications for a user.
    
    Args:
        user_id: ID of the user
    
    Returns:
        Number of notifications deleted
    """
    try:
        deleted = Notification.query.filter_by(user_id=user_id).delete()
        db.session.commit()
        
        logger.info(f"🗑️ {deleted} notifications deleted for user {user_id}")
        return deleted
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Error deleting all notifications: {str(e)}")
        return 0


# ============================================================
# FORGE NOTIFICATIONS
# ============================================================

def create_forge_notification(
    user_id: int,
    task_id: int,
    repository_name: str,
    success: bool,
    files_count: int = 0
) -> Optional[Dict[str, Any]]:
    """
    Creates a notification for a Forge task.
    
    Args:
        user_id: ID of the user
        task_id: ID of the Forge task
        repository_name: Repository name
        success: Success or failure of the task
        files_count: Number of generated files
    
    Returns:
        Notification dictionary or None
    """
    if success:
        notification_type = 'forge_success'
        title = '✅ Generation Successful'
        message = f'Your project "{repository_name}" was generated successfully with {files_count} file(s).'
        link = f'/forge/tasks/{task_id}'
        extra_data = {
            'task_id': task_id,
            'repository_name': repository_name,
            'files_count': files_count,
            'success': True
        }
    else:
        notification_type = 'forge_failed'
        title = '❌ Generation Failed'
        message = f'The generation of project "{repository_name}" failed. Please try again or contact support.'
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


# ============================================================
# CONTACT MESSAGE NOTIFICATIONS
# ============================================================

def create_contact_message_notification(
    admin_user_ids: List[int],
    message_id: int,
    sender_name: str,
    subject: str
) -> List[Optional[Dict[str, Any]]]:
    """
    Creates notifications for administrators when a new contact message is received.
    
    Args:
        admin_user_ids: List of administrator user IDs
        message_id: ID of the contact message
        sender_name: Name of the sender
        subject: Message subject
    
    Returns:
        List of created notifications
    """
    notifications = []
    
    for admin_id in admin_user_ids:
        notification = create_notification(
            user_id=admin_id,
            notification_type='new_contact_message',
            title='📩 New Contact Message',
            message=f'Message from {sender_name}: "{subject}"',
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


# ============================================================
# VIP SECURITY NOTIFICATIONS
# ============================================================

def create_vip_security_notification(
    user_id: int,
    code: str,
    attempted_email: str,
    attempted_ip: str = None
) -> Optional[Dict[str, Any]]:
    """
    Creates a security notification when someone attempts to use a VIP code
    that is assigned to another user.
    
    Args:
        user_id: ID of the legitimate owner of the VIP code
        code: The VIP code that was attempted
        attempted_email: Email of the user who attempted to use the code
        attempted_ip: IP address of the attempt (optional)
    
    Returns:
        Notification dictionary or None
    """
    # Mask the code for security (only show last 4 characters)
    masked_code = code[-4:] if len(code) > 4 else code
    
    notification_type = 'vip_security_alert'
    title = '🔒 VIP Security Alert'
    message = f'An unauthorized attempt to use your VIP code ending in {masked_code} has been detected.'
    link = '/vip'
    extra_data = {
        'code': code,
        'masked_code': masked_code,
        'attempted_email': attempted_email,
        'attempted_ip': attempted_ip,
        'timestamp': datetime.utcnow().isoformat()
    }
    
    logger.warning(f"🚨 VIP SECURITY ALERT: Code {masked_code} attempted by {attempted_email} (owner: user {user_id})")
    if attempted_ip:
        logger.warning(f"   IP: {attempted_ip}")
    
    return create_notification(
        user_id=user_id,
        notification_type=notification_type,
        title=title,
        message=message,
        link=link,
        extra_data=extra_data
    )


# ============================================================
# SYSTEM NOTIFICATIONS
# ============================================================

def create_system_notification(
    user_ids: List[int],
    title: str,
    message: str,
    link: Optional[str] = None
) -> List[Optional[Dict[str, Any]]]:
    """
    Creates a system notification for a list of users.
    
    Args:
        user_ids: List of user IDs
        title: Notification title
        message: Notification message
        link: Redirect URL (optional)
    
    Returns:
        List of created notifications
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


# ============================================================
# PROFILE NOTIFICATIONS
# ============================================================

def create_profile_incomplete_notification(
    user_id: int,
    missing_fields: List[str]
) -> Optional[Dict[str, Any]]:
    """
    Creates a notification when a user's profile is incomplete.
    
    Args:
        user_id: ID of the user
        missing_fields: List of missing field names
    
    Returns:
        Notification dictionary or None
    """
    fields_str = ', '.join(missing_fields)
    message = f'Your profile is incomplete. Please update the following fields: {fields_str}.'
    
    return create_notification(
        user_id=user_id,
        notification_type='profile_incomplete',
        title='📝 Profile Incomplete',
        message=message,
        link='/parametre',
        extra_data={
            'missing_fields': missing_fields
        }
    )


# ============================================================
# API KEY NOTIFICATIONS
# ============================================================

def create_api_key_notification(
    user_id: int,
    key_name: str,
    key_id: int
) -> Optional[Dict[str, Any]]:
    """
    Creates a notification when a new API key is created.
    
    Args:
        user_id: ID of the user
        key_name: Name of the API key
        key_id: ID of the API key
    
    Returns:
        Notification dictionary or None
    """
    return create_notification(
        user_id=user_id,
        notification_type='api_key_created',
        title='🔑 New API Key Created',
        message=f'Your API key "{key_name}" has been created successfully.',
        link='/api-keys',
        extra_data={
            'key_id': key_id,
            'key_name': key_name,
            'created_at': datetime.utcnow().isoformat()
        }
    )


# ============================================================
# SUBSCRIPTION NOTIFICATIONS
# ============================================================

def create_subscription_notification(
    user_id: int,
    plan_type: str,
    action: str,  # 'activated', 'canceled', 'renewed', 'failed'
    details: Optional[Dict] = None
) -> Optional[Dict[str, Any]]:
    """
    Creates a notification for subscription events.
    
    Args:
        user_id: ID of the user
        plan_type: Type of plan
        action: Action performed (activated, canceled, renewed, failed)
        details: Additional details (optional)
    
    Returns:
        Notification dictionary or None
    """
    plan_name = plan_type.replace('_', ' ').title()
    
    if action == 'activated':
        title = '✅ Subscription Activated'
        message = f'Your {plan_name} subscription has been activated successfully.'
    elif action == 'canceled':
        title = '❌ Subscription Canceled'
        message = f'Your {plan_name} subscription has been canceled.'
    elif action == 'renewed':
        title = '🔄 Subscription Renewed'
        message = f'Your {plan_name} subscription has been renewed successfully.'
    elif action == 'failed':
        title = '⚠️ Payment Failed'
        message = f'Your {plan_name} subscription payment failed. Please update your payment method.'
    else:
        title = '📋 Subscription Update'
        message = f'Your {plan_name} subscription has been updated.'
    
    return create_notification(
        user_id=user_id,
        notification_type='subscription_update',
        title=title,
        message=message,
        link='/payments/credits',
        extra_data={
            'plan_type': plan_type,
            'action': action,
            'details': details or {}
        }
    )

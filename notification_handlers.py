 """
Handlers pour le système de notifications de Mindus Forge.
Gère la création, la récupération et la gestion des notifications utilisateur.
VERSION CORRIGÉE : Utilisation de 'extra_data' au lieu de 'metadata'.
TOUS LES MESSAGES EN ANGLAIS.
🆕🆕🆕 AJOUT DES NOTIFICATIONS POUR LES APPELS AUDIO/VIDÉO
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


# ============================================================
# 🆕🆕🆕 CALL NOTIFICATIONS (AUDIO/VIDÉO)
# ============================================================

def create_incoming_call_notification(
    user_id: int,
    call_uuid: str,
    caller_id: int,
    caller_name: str,
    call_type: str = 'video'
) -> Optional[Dict[str, Any]]:
    """
    Creates a notification for an incoming call.
    
    Args:
        user_id: ID of the recipient user (callee)
        call_uuid: UUID of the call session
        caller_id: ID of the caller
        caller_name: Name of the caller
        call_type: 'audio' or 'video'
    
    Returns:
        Notification dictionary or None
    """
    call_type_emoji = '📞' if call_type == 'audio' else '📹'
    
    return create_notification(
        user_id=user_id,
        notification_type='incoming_call',
        title=f'{call_type_emoji} Incoming {call_type} call',
        message=f'{caller_name} is calling you ({call_type})',
        link=f'/calls/{call_uuid}',
        extra_data={
            'call_uuid': call_uuid,
            'caller_id': caller_id,
            'caller_name': caller_name,
            'call_type': call_type,
            'status': 'ringing'
        }
    )


def create_call_accepted_notification(
    user_id: int,
    call_uuid: str,
    callee_name: str
) -> Optional[Dict[str, Any]]:
    """
    Creates a notification when a call is accepted.
    
    Args:
        user_id: ID of the caller
        call_uuid: UUID of the call session
        callee_name: Name of the person who accepted the call
    
    Returns:
        Notification dictionary or None
    """
    return create_notification(
        user_id=user_id,
        notification_type='call_accepted',
        title='✅ Call accepted',
        message=f'{callee_name} has accepted your call.',
        link=f'/calls/{call_uuid}',
        extra_data={
            'call_uuid': call_uuid,
            'callee_name': callee_name,
            'status': 'active'
        }
    )


def create_call_rejected_notification(
    user_id: int,
    call_uuid: str,
    callee_name: str = None
) -> Optional[Dict[str, Any]]:
    """
    Creates a notification when a call is rejected.
    
    Args:
        user_id: ID of the caller
        call_uuid: UUID of the call session
        callee_name: Name of the person who rejected the call (optional)
    
    Returns:
        Notification dictionary or None
    """
    message = 'The recipient has rejected your call.'
    if callee_name:
        message = f'{callee_name} has rejected your call.'
    
    return create_notification(
        user_id=user_id,
        notification_type='call_rejected',
        title='❌ Call rejected',
        message=message,
        link='/calls',
        extra_data={
            'call_uuid': call_uuid,
            'callee_name': callee_name,
            'status': 'rejected'
        }
    )


def create_call_missed_notification(
    user_id: int,
    call_uuid: str,
    caller_name: str,
    call_type: str = 'video'
) -> Optional[Dict[str, Any]]:
    """
    Creates a notification for a missed call.
    
    Args:
        user_id: ID of the callee
        call_uuid: UUID of the call session
        caller_name: Name of the caller
        call_type: 'audio' or 'video'
    
    Returns:
        Notification dictionary or None
    """
    call_type_emoji = '📞' if call_type == 'audio' else '📹'
    
    return create_notification(
        user_id=user_id,
        notification_type='call_missed',
        title=f'{call_type_emoji} Missed {call_type} call',
        message=f'Missed call from {caller_name}',
        link=f'/calls/{call_uuid}',
        extra_data={
            'call_uuid': call_uuid,
            'caller_name': caller_name,
            'call_type': call_type,
            'status': 'missed'
        }
    )


def create_call_ended_notification(
    user_id: int,
    call_uuid: str,
    duration: int,
    ended_by_name: str = None
) -> Optional[Dict[str, Any]]:
    """
    Creates a notification when a call ends.
    
    Args:
        user_id: ID of the user to notify
        call_uuid: UUID of the call session
        duration: Duration of the call in seconds
        ended_by_name: Name of the person who ended the call (optional)
    
    Returns:
        Notification dictionary or None
    """
    duration_str = format_duration(duration)
    message = f'Call ended. Duration: {duration_str}'
    if ended_by_name:
        message = f'Call ended by {ended_by_name}. Duration: {duration_str}'
    
    return create_notification(
        user_id=user_id,
        notification_type='call_ended',
        title='📴 Call ended',
        message=message,
        link='/calls',
        extra_data={
            'call_uuid': call_uuid,
            'duration': duration,
            'duration_formatted': duration_str,
            'ended_by_name': ended_by_name,
            'status': 'ended'
        }
    )


def format_duration(seconds: int) -> str:
    """
    Formats a duration in seconds to a human-readable string.
    
    Args:
        seconds: Duration in seconds
    
    Returns:
        Formatted duration string (e.g., "2m 34s" or "1h 15m 23s")
    """
    if seconds < 60:
        return f"{seconds}s"
    
    minutes = seconds // 60
    remaining_seconds = seconds % 60
    
    if minutes < 60:
        if remaining_seconds == 0:
            return f"{minutes}m"
        return f"{minutes}m {remaining_seconds}s"
    
    hours = minutes // 60
    remaining_minutes = minutes % 60
    
    if remaining_minutes == 0 and remaining_seconds == 0:
        return f"{hours}h"
    elif remaining_seconds == 0:
        return f"{hours}h {remaining_minutes}m"
    return f"{hours}h {remaining_minutes}m {remaining_seconds}s"


# ============================================================
# CHAT NOTIFICATIONS
# ============================================================

def create_chat_notification(
    user_id: int,
    conversation_id: str,
    message_preview: str,
    sender_name: str = None
) -> Optional[Dict[str, Any]]:
    """
    Creates a notification for a new chat message.
    
    Args:
        user_id: ID of the recipient user
        conversation_id: ID of the conversation
        message_preview: Preview of the message
        sender_name: Name of the sender (optional)
    
    Returns:
        Notification dictionary or None
    """
    preview = message_preview[:50] if len(message_preview) > 50 else message_preview
    if len(message_preview) > 50:
        preview += '...'
    
    title = '💬 New message'
    if sender_name:
        title = f'💬 New message from {sender_name}'
    
    return create_notification(
        user_id=user_id,
        notification_type='chat_message',
        title=title,
        message=preview,
        link=f'/mindus_forge/{conversation_id}',
        extra_data={
            'conversation_id': conversation_id,
            'message_preview': message_preview[:200]
        }
    )


# ============================================================
# DIRECT MESSAGE NOTIFICATIONS (GARDÉES POUR COMPATIBILITÉ)
# ============================================================

def create_direct_message_notification(
    user_id: int,
    conversation_uuid: str,
    sender_id: int,
    sender_name: str,
    message_preview: str
) -> Optional[Dict[str, Any]]:
    """
    Creates a notification for a new direct message.
    This is a wrapper that uses the existing direct message notification logic.
    
    Args:
        user_id: ID of the recipient user
        conversation_uuid: UUID of the conversation
        sender_id: ID of the sender
        sender_name: Name of the sender
        message_preview: Preview of the message
    
    Returns:
        Notification dictionary or None
    """
    preview = message_preview[:50] if len(message_preview) > 50 else message_preview
    if len(message_preview) > 50:
        preview += '...'
    
    return create_notification(
        user_id=user_id,
        notification_type='new_direct_message',
        title=f'💬 New message from {sender_name}',
        message=preview,
        link=f'/messages/{conversation_uuid}',
        extra_data={
            'sender_id': sender_id,
            'sender_name': sender_name,
            'conversation_uuid': conversation_uuid,
            'message_preview': preview
        }
    )

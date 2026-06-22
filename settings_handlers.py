"""
Handlers pour la gestion dynamique des paramètres utilisateur.
Récupération et mise à jour via PostgreSQL avec SQLAlchemy.
Version nettoyée - Les fonctions PAT ont été déplacées vers handlers.py
AVEC VÉRIFICATION DE PROFIL ET NOTIFICATIONS.
"""

import logging
from datetime import datetime
from typing import Dict, Optional, Any, List

from models import db, User

logger = logging.getLogger(__name__)


def get_baserow_headers(app):
    """Retourne les en-têtes pour les requêtes (conservé pour compatibilité mais non utilisé)."""
    return {
        'Authorization': f"Token {app.config.get('BASEROW_TOKEN', '')}",
        'Content-Type': 'application/json'
    }


# ============================================================
# FONCTIONS PRINCIPALES POUR LES PARAMÈTRES UTILISATEUR
# ============================================================

def get_user_settings_from_baserow(app, user_id: int) -> Optional[Dict]:
    """
    Récupère tous les paramètres d'un utilisateur depuis PostgreSQL.
    Retourne un dictionnaire simulant l'ancien format Baserow.
    """
    try:
        user = User.query.get(user_id)
        
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé")
            return None
        
        logger.info(f"Paramètres récupérés pour user {user_id}")
        
        return {
            'id': user.id,
            'Email': user.email,
            'Custom_Email': user.custom_email,
            'Email_Configured': user.email_configured,
            'Nom': user.name,
            'Pseudo': user.username,
            'Plateforme': user.platform,
            'ID_Plateforme': user.platform_id,
            'Avatar_URL': user.avatar_url,
            'Profil_URL': user.profile_url,
            'Bio': user.bio,
            'Website': user.website,
            'Company': user.company,
            'Location': user.location,
            'Phone': user.phone,
            'Email_Notifications': user.email_notifications,
            'Push_Notifications': user.push_notifications,
            'Default_Model': user.default_model,
            'Theme': user.theme,
            'Language': user.language,
            'Code_Editor_Theme': user.code_editor_theme,
            'Auto_Save': user.auto_save,
            'Max_Tokens': user.max_tokens,
            'Temperature': user.temperature,
            'Est_Actif': user.is_active,
            'Date_Creation': user.created_at.isoformat() if user.created_at else None,
            'Derniere_Connexion': user.last_login.isoformat() if user.last_login else None,
            'Derniere_Modification_Profile': user.last_login.isoformat() if user.last_login else None,
            'preferred_generation_level': user.preferred_generation_level
        }
            
    except Exception as e:
        logger.error(f"Exception récupération paramètres: {str(e)}")
        return None


def update_user_settings_in_baserow(app, user_id: int, settings: Dict) -> bool:
    """
    Met à jour les paramètres d'un utilisateur dans PostgreSQL.
    """
    try:
        user = User.query.get(user_id)
        
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé pour mise à jour")
            return False
        
        # Mapping des champs entre l'ancien format Baserow et les attributs User
        field_mapping = {
            'Nom': 'name',
            'Bio': 'bio',
            'Website': 'website',
            'Company': 'company',
            'Location': 'location',
            'Phone': 'phone',
            'Email_Notifications': 'email_notifications',
            'Push_Notifications': 'push_notifications',
            'Default_Model': 'default_model',
            'Theme': 'theme',
            'Language': 'language',
            'Code_Editor_Theme': 'code_editor_theme',
            'Auto_Save': 'auto_save',
            'Max_Tokens': 'max_tokens',
            'Temperature': 'temperature',
            'Email': 'email',
            'Custom_Email': 'custom_email',
            'Email_Configured': 'email_configured',
            'Avatar_URL': 'avatar_url',
            'Profil_URL': 'profile_url'
        }
        
        updated_fields = []
        for baserow_field, user_attr in field_mapping.items():
            if baserow_field in settings:
                setattr(user, user_attr, settings[baserow_field])
                updated_fields.append(baserow_field)
        
        # Mettre à jour la date de dernière modification
        user.last_login = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(f"Paramètres mis à jour pour l'utilisateur {user_id}: {updated_fields}")
        return True
            
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception mise à jour paramètres: {str(e)}")
        return False


def get_default_settings() -> Dict:
    """
    Retourne les paramètres par défaut pour un nouvel utilisateur.
    Format compatible avec l'ancien système Baserow.
    """
    return {
        'Bio': '',
        'Website': '',
        'Company': '',
        'Location': '',
        'Phone': '',
        'Email_Notifications': True,
        'Push_Notifications': True,
        'Default_Model': 'openrouter/free',
        'Theme': 'light',
        'Language': 'en',
        'Code_Editor_Theme': 'vs-dark',
        'Auto_Save': True,
        'Max_Tokens': 4096,
        'Temperature': 0.7,
        'Email_Configured': False,
        'Custom_Email': '',
        'Has_Custom_Email': False
    }


# ============================================================
# FONCTIONS POUR LA VÉRIFICATION DE PROFIL
# ============================================================

def check_user_profile_completeness(user_id: int) -> Dict[str, Any]:
    """
    Vérifie si le profil de l'utilisateur est complet.
    Retourne un dictionnaire avec le statut et les champs manquants.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Dictionnaire avec:
            - is_complete: bool
            - missing_fields: List[str]
            - has_email: bool
            - has_name: bool
            - has_bio: bool
            - has_username: bool
    """
    try:
        user = User.query.get(user_id)
        if not user:
            return {
                'is_complete': False,
                'missing_fields': ['user_not_found'],
                'has_email': False,
                'has_name': False,
                'has_bio': False,
                'has_username': False
            }
        
        missing_fields = []
        
        # Vérifier l'email (exclure les noreply GitHub)
        email = user.custom_email or user.email
        has_email = email and '@users.noreply.github.com' not in email and len(email.strip()) > 0
        if not has_email:
            missing_fields.append('email')
        
        # Vérifier le nom
        has_name = user.name and len(user.name.strip()) > 0 and user.name != 'User'
        if not has_name:
            missing_fields.append('name')
        
        # Vérifier la bio
        has_bio = user.bio and len(user.bio.strip()) > 0
        if not has_bio:
            missing_fields.append('bio')
        
        # Vérifier le username
        has_username = user.username and len(user.username.strip()) > 0
        if not has_username:
            missing_fields.append('username')
        
        # Vérifier le téléphone (optionnel)
        has_phone = user.phone and len(user.phone.strip()) > 0
        
        is_complete = len(missing_fields) == 0
        
        return {
            'is_complete': is_complete,
            'missing_fields': missing_fields,
            'has_email': has_email,
            'has_name': has_name,
            'has_bio': has_bio,
            'has_username': has_username,
            'has_phone': has_phone
        }
        
    except Exception as e:
        logger.error(f"Erreur check_user_profile_completeness: {e}")
        return {
            'is_complete': False,
            'missing_fields': ['error'],
            'has_email': False,
            'has_name': False,
            'has_bio': False,
            'has_username': False,
            'has_phone': False
        }


def create_profile_notification_if_needed(user_id: int) -> bool:
    """
    Vérifie le profil et crée une notification si des champs sont manquants.
    Retourne True si une notification a été créée, False sinon.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        True si notification créée, False sinon
    """
    try:
        from notification_handlers import create_profile_incomplete_notification
        
        # Vérifier le profil
        profile_status = check_user_profile_completeness(user_id)
        
        if profile_status['is_complete']:
            logger.info(f"✅ Profil complet pour user {user_id}")
            return False
        
        # Créer la notification
        notification = create_profile_incomplete_notification(
            user_id=user_id,
            missing_fields=profile_status['missing_fields']
        )
        
        if notification:
            logger.info(f"🔔 Notification de profil incomplet créée pour user {user_id}")
            return True
        else:
            logger.warning(f"⚠️ Échec création notification profil pour user {user_id}")
            return False
            
    except Exception as e:
        logger.error(f"Erreur create_profile_notification_if_needed: {e}")
        return False


def clear_profile_notification(user_id: int) -> bool:
    """
    Supprime les notifications de profil incomplet pour un utilisateur.
    À appeler après que l'utilisateur ait complété son profil.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        True si succès, False sinon
    """
    try:
        from models import Notification
        
        deleted = Notification.query.filter_by(
            user_id=user_id,
            type='profile_incomplete'
        ).delete()
        
        db.session.commit()
        
        if deleted > 0:
            logger.info(f"🗑️ {deleted} notifications de profil supprimées pour user {user_id}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur clear_profile_notification: {e}")
        return False

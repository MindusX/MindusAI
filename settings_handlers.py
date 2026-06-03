"""
Handlers pour la gestion dynamique des paramètres utilisateur.
Récupération et mise à jour via PostgreSQL avec SQLAlchemy.
Version avec support des tokens personnels (PAT) pour GitHub, GitLab, Bitbucket
"""

import logging
from datetime import datetime
from typing import Dict, Optional, Any

from models import db, User

logger = logging.getLogger(__name__)


def get_baserow_headers(app):
    """Retourne les en-têtes pour les requêtes (conservé pour compatibilité mais non utilisé)."""
    return {
        'Authorization': f"Token {app.config.get('BASEROW_TOKEN', '')}",
        'Content-Type': 'application/json'
    }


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
            # Informations PAT (sans exposer les tokens eux-mêmes)
            'has_github_pat': bool(user.github_pat_token),
            'github_pat_scopes': user.github_pat_token_scopes,
            'github_pat_created_at': user.github_pat_token_created_at.isoformat() if user.github_pat_token_created_at else None,
            'github_pat_last_used': user.github_pat_token_last_used.isoformat() if user.github_pat_token_last_used else None,
            'has_gitlab_pat': bool(user.gitlab_pat_token),
            'gitlab_pat_scopes': user.gitlab_pat_token_scopes,
            'has_bitbucket_pat': bool(user.bitbucket_pat_token),
            'bitbucket_pat_scopes': user.bitbucket_pat_token_scopes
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


# ==================== FONCTIONS POUR LES TOKENS PERSONNELS (PAT) ====================

def get_github_pat_info(user_id: int) -> Dict:
    """
    Récupère les informations sur le PAT GitHub d'un utilisateur (sans le token).
    """
    try:
        user = User.query.get(user_id)
        if not user:
            return {'has_token': False, 'error': 'User not found'}
        
        return {
            'has_token': bool(user.github_pat_token),
            'scopes': user.github_pat_token_scopes or '',
            'created_at': user.github_pat_token_created_at.isoformat() if user.github_pat_token_created_at else None,
            'last_used': user.github_pat_token_last_used.isoformat() if user.github_pat_token_last_used else None
        }
    except Exception as e:
        logger.error(f"Erreur get_github_pat_info: {e}")
        return {'has_token': False, 'error': str(e)}


def get_gitlab_pat_info(user_id: int) -> Dict:
    """Récupère les informations sur le PAT GitLab d'un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return {'has_token': False, 'error': 'User not found'}
        
        return {
            'has_token': bool(user.gitlab_pat_token),
            'scopes': user.gitlab_pat_token_scopes or '',
            'created_at': user.gitlab_pat_token_created_at.isoformat() if user.gitlab_pat_token_created_at else None,
            'last_used': user.gitlab_pat_token_last_used.isoformat() if user.gitlab_pat_token_last_used else None
        }
    except Exception as e:
        logger.error(f"Erreur get_gitlab_pat_info: {e}")
        return {'has_token': False, 'error': str(e)}


def get_bitbucket_pat_info(user_id: int) -> Dict:
    """Récupère les informations sur le PAT Bitbucket d'un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return {'has_token': False, 'error': 'User not found'}
        
        return {
            'has_token': bool(user.bitbucket_pat_token),
            'scopes': user.bitbucket_pat_token_scopes or '',
            'created_at': user.bitbucket_pat_token_created_at.isoformat() if user.bitbucket_pat_token_created_at else None,
            'last_used': user.bitbucket_pat_token_last_used.isoformat() if user.bitbucket_pat_token_last_used else None
        }
    except Exception as e:
        logger.error(f"Erreur get_bitbucket_pat_info: {e}")
        return {'has_token': False, 'error': str(e)}


def save_github_pat_token(user_id: int, token: str, scopes: str) -> bool:
    """Sauvegarde le PAT GitHub d'un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return False
        
        user.github_pat_token = token
        user.github_pat_token_scopes = scopes
        user.github_pat_token_created_at = datetime.utcnow()
        user.github_pat_token_last_used = None
        db.session.commit()
        
        logger.info(f"PAT GitHub sauvegardé pour user {user_id} (scopes: {scopes})")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur save_github_pat_token: {e}")
        return False


def save_gitlab_pat_token(user_id: int, token: str, scopes: str) -> bool:
    """Sauvegarde le PAT GitLab d'un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return False
        
        user.gitlab_pat_token = token
        user.gitlab_pat_token_scopes = scopes
        user.gitlab_pat_token_created_at = datetime.utcnow()
        user.gitlab_pat_token_last_used = None
        db.session.commit()
        
        logger.info(f"PAT GitLab sauvegardé pour user {user_id}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur save_gitlab_pat_token: {e}")
        return False


def save_bitbucket_pat_token(user_id: int, token: str, scopes: str) -> bool:
    """Sauvegarde le PAT Bitbucket d'un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return False
        
        user.bitbucket_pat_token = token
        user.bitbucket_pat_token_scopes = scopes
        user.bitbucket_pat_token_created_at = datetime.utcnow()
        user.bitbucket_pat_token_last_used = None
        db.session.commit()
        
        logger.info(f"PAT Bitbucket sauvegardé pour user {user_id}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur save_bitbucket_pat_token: {e}")
        return False


def delete_github_pat_token(user_id: int) -> bool:
    """Supprime le PAT GitHub d'un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return False
        
        user.github_pat_token = ''
        user.github_pat_token_scopes = ''
        user.github_pat_token_created_at = None
        user.github_pat_token_last_used = None
        db.session.commit()
        
        logger.info(f"PAT GitHub supprimé pour user {user_id}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur delete_github_pat_token: {e}")
        return False


def delete_gitlab_pat_token(user_id: int) -> bool:
    """Supprime le PAT GitLab d'un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return False
        
        user.gitlab_pat_token = ''
        user.gitlab_pat_token_scopes = ''
        user.gitlab_pat_token_created_at = None
        user.gitlab_pat_token_last_used = None
        db.session.commit()
        
        logger.info(f"PAT GitLab supprimé pour user {user_id}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur delete_gitlab_pat_token: {e}")
        return False


def delete_bitbucket_pat_token(user_id: int) -> bool:
    """Supprime le PAT Bitbucket d'un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return False
        
        user.bitbucket_pat_token = ''
        user.bitbucket_pat_token_scopes = ''
        user.bitbucket_pat_token_created_at = None
        user.bitbucket_pat_token_last_used = None
        db.session.commit()
        
        logger.info(f"PAT Bitbucket supprimé pour user {user_id}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur delete_bitbucket_pat_token: {e}")
        return False

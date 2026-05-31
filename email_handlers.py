"""
Email Handlers - Gestion centralisée des emails utilisateurs
Contient uniquement la logique métier pour la persistance des emails
"""

import logging
from handlers import get_baserow_headers, get_user_full_profile, create_or_update_user

logger = logging.getLogger(__name__)


def get_user_email_from_baserow(app, user_id):
    """
    Récupère l'email d'un utilisateur directement depuis Baserow
    Retourne l'email ou None
    """
    try:
        profile = get_user_full_profile(app, user_id)
        
        if not profile:
            logger.warning(f"Profil Baserow non trouvé pour user_id: {user_id}")
            return None
        
        # Priorité: Custom_Email > Email
        email = profile.get('Custom_Email', '') or profile.get('Email', '')
        
        if email and email != '':
            logger.info(f"Email trouvé dans Baserow pour user {user_id}: {email}")
            return email
        else:
            logger.info(f"Aucun email trouvé dans Baserow pour user {user_id}")
            return None
            
    except Exception as e:
        logger.error(f"Erreur récupération email depuis Baserow: {str(e)}")
        return None


def save_user_email_to_baserow(app, user_id, email, platform, user_data=None):
    """
    Sauvegarde l'email d'un utilisateur dans Baserow
    """
    try:
        if not user_data:
            user_data = {
                'email': email,
                'has_custom_email': True,
                'custom_email': email
            }
        
        updated_user = create_or_update_user(app, user_data, platform)
        
        if updated_user:
            logger.info(f"Email sauvegardé dans Baserow pour user {user_id}: {email}")
            return True
        else:
            logger.error(f"Erreur sauvegarde email dans Baserow pour user {user_id}")
            return False
            
    except Exception as e:
        logger.error(f"Erreur sauvegarde email dans Baserow: {str(e)}")
        return False


def sync_email_to_session(app, session_obj, user_id):
    """
    Synchronise l'email depuis Baserow vers la session
    Met à jour la session avec l'email de Baserow si disponible
    """
    try:
        email = get_user_email_from_baserow(app, user_id)
        
        if email:
            session_obj['user_email'] = email
            session_obj['has_custom_email'] = True
            session_obj.modified = True
            logger.info(f"Session synchronisée avec email Baserow: {email}")
            return True
        else:
            logger.info(f"Aucun email à synchroniser pour user {user_id}")
            return False
            
    except Exception as e:
        logger.error(f"Erreur synchronisation email: {str(e)}")
        return False


def refresh_user_session_email(app, session_obj):
    """
    Rafraîchit l'email dans la session utilisateur depuis Baserow
    À appeler au début de chaque page protégée
    """
    user_id = session_obj.get('user_id')
    
    if not user_id:
        logger.info("Aucun user_id en session")
        return False
    
    current_email = session_obj.get('user_email', '')
    
    # Vérifier si l'email actuel est un noreply (invalide)
    is_noreply = '@users.noreply.github.com' in current_email if current_email else False
    
    # Si email valide déjà présent, ne pas rechanger
    if current_email and not is_noreply and current_email != '':
        logger.info(f"Email déjà valide en session: {current_email}")
        return True
    
    # Sinon, essayer de charger depuis Baserow
    email = get_user_email_from_baserow(app, user_id)
    
    if email:
        session_obj['user_email'] = email
        session_obj['has_custom_email'] = True
        session_obj.modified = True
        logger.info(f"Email chargé depuis Baserow: {email}")
        return True
    
    logger.info(f"Aucun email valide trouvé pour user {user_id}")
    return False


def update_user_email(app, session_obj, user_id, platform, new_email):
    """
    Met à jour l'email dans la session et dans Baserow
    """
    try:
        # 1. Mettre à jour Baserow d'abord
        user_data = {
            'email': new_email,
            'has_custom_email': True,
            'custom_email': new_email,
            'platform_id': session_obj.get('platform_id'),
            'username': session_obj.get('user_name'),
            'name': session_obj.get('user_name'),
            'avatar_url': session_obj.get('user_avatar'),
            'access_token': session_obj.get('access_token'),
            'refresh_token': session_obj.get('refresh_token')
        }
        
        result = create_or_update_user(app, user_data, platform)
        
        if result:
            # 2. METTRE À JOUR LA SESSION IMMÉDIATEMENT
            session_obj['user_email'] = new_email
            session_obj['has_custom_email'] = True
            session_obj.modified = True  # Force Flask à sauvegarder le cookie de session
            
            logger.info(f"Email mis à jour avec succès dans Baserow ET dans la session: {new_email}")
            return True
        else:
            logger.error(f"Erreur lors de la sauvegarde de l'email dans Baserow")
            return False
            
    except Exception as e:
        logger.error(f"Erreur mise à jour email: {str(e)}")
        return False

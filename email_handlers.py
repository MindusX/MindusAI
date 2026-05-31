"""
Email Handlers - Gestion centralisée des emails utilisateurs
Contient uniquement la logique métier pour la persistance des emails
Version migrée vers PostgreSQL avec SQLAlchemy
"""

import logging
from handlers import get_user_full_profile, create_or_update_user
from models import db, User

logger = logging.getLogger(__name__)


def get_user_email_from_baserow(app, user_id):
    """
    Récupère l'email d'un utilisateur directement depuis PostgreSQL.
    Retourne l'email ou None.
    """
    try:
        # Récupérer le profil complet via la fonction existante (maintenant PostgreSQL)
        profile = get_user_full_profile(app, user_id)
        
        if not profile:
            logger.warning(f"Profil utilisateur non trouvé pour user_id: {user_id}")
            return None
        
        # Priorité: Custom_Email > Email (comme avant)
        email = profile.get('Custom_Email', '') or profile.get('Email', '')
        
        # Filtrer les emails noreply de GitHub qui sont considérés comme invalides
        if email and email != '':
            # Vérifier si c'est un email noreply GitHub
            if '@users.noreply.github.com' in email:
                logger.info(f"Email noreply GitHub ignoré pour user {user_id}: {email}")
                return None
            
            logger.info(f"Email trouvé dans PostgreSQL pour user {user_id}: {email}")
            return email
        else:
            logger.info(f"Aucun email trouvé dans PostgreSQL pour user {user_id}")
            return None
            
    except Exception as e:
        logger.error(f"Erreur récupération email depuis PostgreSQL: {str(e)}")
        return None


def save_user_email_to_baserow(app, user_id, email, platform, user_data=None):
    """
    Sauvegarde l'email d'un utilisateur dans PostgreSQL.
    Retourne True si succès, False sinon.
    """
    try:
        # Préparer les données utilisateur si non fournies
        if not user_data:
            user_data = {
                'email': email,
                'has_custom_email': True,
                'custom_email': email
            }
        else:
            # Mettre à jour les données existantes
            user_data['email'] = email
            user_data['has_custom_email'] = True
            user_data['custom_email'] = email
        
        # Utiliser la fonction générique create_or_update_user (maintenant PostgreSQL)
        updated_user = create_or_update_user(app, user_data, platform)
        
        if updated_user:
            logger.info(f"Email sauvegardé dans PostgreSQL pour user {user_id}: {email}")
            return True
        else:
            logger.error(f"Erreur sauvegarde email dans PostgreSQL pour user {user_id}")
            return False
            
    except Exception as e:
        logger.error(f"Erreur sauvegarde email dans PostgreSQL: {str(e)}")
        return False


def sync_email_to_session(app, session_obj, user_id):
    """
    Synchronise l'email depuis PostgreSQL vers la session.
    Met à jour la session avec l'email de PostgreSQL si disponible.
    Retourne True si synchronisation effectuée, False sinon.
    """
    try:
        email = get_user_email_from_baserow(app, user_id)
        
        if email:
            session_obj['user_email'] = email
            session_obj['has_custom_email'] = True
            session_obj.modified = True
            logger.info(f"Session synchronisée avec email PostgreSQL: {email}")
            return True
        else:
            logger.info(f"Aucun email à synchroniser pour user {user_id}")
            return False
            
    except Exception as e:
        logger.error(f"Erreur synchronisation email: {str(e)}")
        return False


def refresh_user_session_email(app, session_obj):
    """
    Rafraîchit l'email dans la session utilisateur depuis PostgreSQL.
    À appeler au début de chaque page protégée.
    Retourne True si email trouvé et mis à jour, False sinon.
    """
    user_id = session_obj.get('user_id')
    
    if not user_id:
        logger.info("Aucun user_id en session")
        return False
    
    current_email = session_obj.get('user_email', '')
    
    # Vérifier si l'email actuel est un noreply (invalide) ou vide
    is_noreply = '@users.noreply.github.com' in current_email if current_email else False
    is_empty = not current_email or current_email == ''
    
    # Si email valide déjà présent, ne pas rechanger
    if current_email and not is_noreply and not is_empty:
        logger.info(f"Email déjà valide en session: {current_email}")
        return True
    
    # Sinon, essayer de charger depuis PostgreSQL
    email = get_user_email_from_baserow(app, user_id)
    
    if email:
        session_obj['user_email'] = email
        session_obj['has_custom_email'] = True
        session_obj.modified = True
        logger.info(f"Email chargé depuis PostgreSQL: {email}")
        return True
    
    logger.info(f"Aucun email valide trouvé pour user {user_id}")
    return False


def update_user_email(app, session_obj, user_id, platform, new_email):
    """
    Met à jour l'email dans la session et dans PostgreSQL.
    Retourne True si succès, False sinon.
    """
    try:
        # Valider le format de l'email
        if not new_email or '@' not in new_email:
            logger.error(f"Email invalide: {new_email}")
            return False
        
        # Récupérer l'utilisateur existant
        user = User.query.get(user_id)
        
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé pour mise à jour email")
            return False
        
        # 1. Mettre à jour PostgreSQL d'abord via create_or_update_user
        user_data = {
            'email': new_email,
            'has_custom_email': True,
            'custom_email': new_email,
            'platform_id': session_obj.get('platform_id') or user.platform_id,
            'username': session_obj.get('user_name') or user.username,
            'name': session_obj.get('user_name') or user.name,
            'avatar_url': session_obj.get('user_avatar') or user.avatar_url,
            'access_token': session_obj.get('access_token') or user.access_token,
            'refresh_token': session_obj.get('refresh_token') or user.refresh_token
        }
        
        result = create_or_update_user(app, user_data, platform)
        
        if result:
            # 2. METTRE À JOUR LA SESSION IMMÉDIATEMENT
            session_obj['user_email'] = new_email
            session_obj['has_custom_email'] = True
            session_obj.modified = True  # Force Flask à sauvegarder le cookie de session
            
            logger.info(f"Email mis à jour avec succès dans PostgreSQL ET dans la session: {new_email}")
            return True
        else:
            logger.error(f"Erreur lors de la sauvegarde de l'email dans PostgreSQL")
            return False
            
    except Exception as e:
        logger.error(f"Erreur mise à jour email: {str(e)}")
        db.session.rollback()
        return False


def get_user_email_direct_from_db(app, user_id):
    """
    Récupère l'email directement depuis la base de données sans passer par get_user_full_profile.
    Utilisé pour les cas où on veut éviter les appels en cascade.
    Retourne l'email ou None.
    """
    try:
        user = User.query.get(user_id)
        
        if not user:
            logger.warning(f"Utilisateur {user_id} non trouvé")
            return None
        
        # Priorité: custom_email > email
        email = user.custom_email or user.email
        
        # Filtrer les emails noreply GitHub
        if email and '@users.noreply.github.com' in email:
            logger.info(f"Email noreply GitHub ignoré pour user {user_id}")
            return None
        
        if email and email != '':
            logger.info(f"Email récupéré directement pour user {user_id}: {email}")
            return email
        
        logger.info(f"Aucun email valide trouvé directement pour user {user_id}")
        return None
        
    except Exception as e:
        logger.error(f"Erreur récupération email directe: {str(e)}")
        return None


def has_valid_email(app, user_id):
    """
    Vérifie si l'utilisateur a un email valide (non noreply et non vide).
    Retourne True si email valide, False sinon.
    """
    try:
        email = get_user_email_from_baserow(app, user_id)
        
        if email and '@users.noreply.github.com' not in email:
            logger.info(f"Utilisateur {user_id} a un email valide: {email}")
            return True
        
        logger.info(f"Utilisateur {user_id} n'a pas d'email valide")
        return False
        
    except Exception as e:
        logger.error(f"Erreur vérification email valide: {str(e)}")
        return False


def get_user_email_with_fallback(app, user_id, platform, username):
    """
    Récupère l'email de l'utilisateur avec un fallback basé sur la plateforme.
    Utile pour les utilisateurs qui n'ont pas encore configuré d'email personnalisé.
    Retourne l'email ou un email généré.
    """
    try:
        email = get_user_email_from_baserow(app, user_id)
        
        if email and '@users.noreply.github.com' not in email:
            return email
        
        # Fallback: générer un email basé sur la plateforme
        if platform == 'github':
            fallback_email = f"{username}@users.noreply.github.com"
        elif platform == 'gitlab':
            fallback_email = f"{username}@gitlab.com"
        elif platform == 'bitbucket':
            fallback_email = f"{username}@bitbucket.org"
        else:
            fallback_email = f"{username}@mindusforge.dev"
        
        logger.info(f"Utilisation de l'email fallback pour user {user_id}: {fallback_email}")
        return fallback_email
        
    except Exception as e:
        logger.error(f"Erreur récupération email avec fallback: {str(e)}")
        return None


def clear_user_email_session(session_obj):
    """
    Efface l'email de la session utilisateur.
    Utile après une déconnexion ou une modification.
    """
    try:
        if 'user_email' in session_obj:
            session_obj.pop('user_email', None)
        if 'has_custom_email' in session_obj:
            session_obj.pop('has_custom_email', None)
        session_obj.modified = True
        logger.info("Email effacé de la session")
        return True
    except Exception as e:
        logger.error(f"Erreur effacement email session: {str(e)}")
        return False


def update_email_notification_preference(app, user_id, enabled):
    """
    Met à jour uniquement la préférence de notification email.
    Retourne True si succès, False sinon.
    """
    try:
        user = User.query.get(user_id)
        
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé")
            return False
        
        user.email_notifications = enabled
        db.session.commit()
        
        logger.info(f"Préférence de notification email mise à jour pour user {user_id}: {enabled}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur mise à jour préférence notification: {str(e)}")
        return False

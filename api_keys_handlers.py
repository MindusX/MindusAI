"""
Handlers pour la gestion des clés API.
Génération, hachage, validation, révocation.
Version migrée vers PostgreSQL avec SQLAlchemy.
AVEC NOTIFICATIONS POUR LA CRÉATION DE CLÉS API.
"""

import secrets
import hashlib
import logging
from datetime import datetime
from typing import Dict, List, Optional, Any

from models import db, User, ApiKey

logger = logging.getLogger(__name__)


def generate_api_key(prefix: str = "mf") -> tuple:
    """
    Génère une nouvelle clé API et sa version hachée.
    Retourne: (clé_originale, clé_hachée)
    """
    # Générer une clé sécurisée avec préfixe
    raw_key = f"{prefix}_{secrets.token_urlsafe(32)}"
    
    # Hacher la clé pour stockage (SHA-256)
    hashed_key = hashlib.sha256(raw_key.encode()).hexdigest()
    
    return raw_key, hashed_key


def hash_api_key(api_key: str) -> str:
    """Hache une clé API pour comparaison."""
    return hashlib.sha256(api_key.encode()).hexdigest()


def get_baserow_headers(app):
    """Retourne les en-têtes pour les requêtes (conservé pour compatibilité mais non utilisé)."""
    return {
        'Authorization': f"Token {app.config.get('BASEROW_TOKEN', '')}",
        'Content-Type': 'application/json'
    }


def get_table_fields(app, table_id: int) -> Optional[List[Dict]]:
    """
    Récupère la structure des champs d'une table (conservé pour compatibilité).
    Retourne None car plus utilisé avec PostgreSQL.
    """
    logger.info(f"get_table_fields appelé avec table_id={table_id} - non utilisé avec PostgreSQL")
    return None


# ============================================================
# 🔥 NOUVELLE FONCTION : NOTIFICATION DE CRÉATION DE CLÉ API
# ============================================================

def create_api_key_notification(user_id: int, key_name: str, key_id: int) -> Optional[Dict]:
    """
    Crée une notification pour la création d'une clé API.
    
    Args:
        user_id: ID de l'utilisateur
        key_name: Nom de la clé API créée
        key_id: ID de la clé API
    
    Returns:
        Dictionnaire de la notification créée ou None
    """
    try:
        from notification_handlers import create_notification
        
        notification = create_notification(
            user_id=user_id,
            notification_type='api_key_created',
            title='🔑 Nouvelle clé API créée',
            message=f'Votre clé API "{key_name}" a été créée avec succès.',
            link=f'/api-keys',
            extra_data={
                'key_id': key_id,
                'key_name': key_name,
                'created_at': datetime.utcnow().isoformat()
            }
        )
        
        logger.info(f"🔔 Notification de création de clé API créée pour user {user_id}: {key_name}")
        return notification
        
    except Exception as e:
        logger.warning(f"⚠️ Erreur lors de la création de la notification de clé API: {e}")
        return None


# ============================================================
# FONCTIONS EXISTANTES (MODIFIÉES POUR APPELER LA NOTIFICATION)
# ============================================================

def create_api_key_in_baserow(app, user_id: int, name: str, hashed_key: str, scopes: str = 'read') -> Optional[Dict]:
    """
    Enregistre une nouvelle clé API dans PostgreSQL.
    Retourne un dictionnaire simulant l'ancien format Baserow.
    AVEC CRÉATION DE NOTIFICATION.
    """
    try:
        logger.info(f"Création clé API - User ID: {user_id}, Name: {name}")
        
        # Vérifier que l'utilisateur existe
        user = User.query.get(user_id)
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé")
            return None
        
        # Créer la nouvelle clé API
        new_key = ApiKey(
            user_id=user_id,
            name=name,
            hashed_key=hashed_key,
            scopes=scopes,
            status='active',
            created_at=datetime.utcnow(),
            last_used=None
        )
        
        db.session.add(new_key)
        db.session.commit()
        
        logger.info(f"Clé API créée avec succès: ID={new_key.id}")
        
        # ============================================================
        # 🔥 CRÉER UNE NOTIFICATION POUR LA CRÉATION DE LA CLÉ API
        # ============================================================
        try:
            create_api_key_notification(user_id, name, new_key.id)
        except Exception as notif_error:
            logger.warning(f"⚠️ Erreur création notification clé API: {notif_error}")
        
        # Retourner un dictionnaire compatible avec l'ancien format Baserow
        return {
            'id': new_key.id,
            'user_id': new_key.user_id,
            'Nom': new_key.name,
            'Hashed_Key': new_key.hashed_key,
            'Scopes': new_key.scopes,
            'Statut': new_key.status,
            'Date_Creation': new_key.created_at.isoformat() if new_key.created_at else None,
            'Dernier_Acces': new_key.last_used.isoformat() if new_key.last_used else None
        }
            
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception création clé API: {str(e)}")
        return None


def get_user_api_keys(app, user_id: int) -> List[Dict]:
    """
    Récupère toutes les clés API d'un utilisateur.
    Retourne une liste de dictionnaires compatibles avec l'ancien format Baserow.
    """
    try:
        logger.info(f"Récupération clés API pour user {user_id}")
        
        keys = ApiKey.query.filter_by(user_id=user_id).order_by(ApiKey.created_at.desc()).all()
        
        result = []
        for key in keys:
            result.append({
                'id': key.id,
                'user_id': key.user_id,
                'Nom': key.name,
                'Hashed_Key': key.hashed_key,  # Ne sera pas exposé au frontend
                'Scopes': key.scopes,
                'Statut': key.status,
                'Date_Creation': key.created_at.isoformat() if key.created_at else None,
                'Dernier_Acces': key.last_used.isoformat() if key.last_used else None
            })
        
        logger.info(f"{len(result)} clé(s) API trouvée(s) pour user {user_id}")
        return result
            
    except Exception as e:
        logger.error(f"Exception récupération clés API: {str(e)}")
        return []


def delete_api_key_in_baserow(app, key_id: int) -> bool:
    """
    Supprime une clé API (révocation).
    """
    try:
        logger.info(f"Suppression clé API {key_id}")
        
        key = ApiKey.query.get(key_id)
        if not key:
            logger.error(f"Clé API {key_id} non trouvée")
            return False
        
        db.session.delete(key)
        db.session.commit()
        
        logger.info(f"Clé API {key_id} supprimée")
        return True
            
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception suppression clé API: {str(e)}")
        return False


def update_last_access(app, key_id: int) -> bool:
    """
    Met à jour la date du dernier accès d'une clé API.
    """
    try:
        key = ApiKey.query.get(key_id)
        if not key:
            logger.error(f"Clé API {key_id} non trouvée pour mise à jour last_used")
            return False
        
        key.last_used = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"Dernier accès mis à jour pour clé API {key_id}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception mise à jour dernier accès: {str(e)}")
        return False


def validate_api_key(app, api_key: str) -> Optional[Dict]:
    """
    Valide une clé API et retourne les informations utilisateur associées.
    Utilisé pour l'authentification API externe.
    """
    try:
        hashed = hash_api_key(api_key)
        logger.info(f"Validation clé API - Hash: {hashed[:20]}...")
        
        # Rechercher la clé API
        key = ApiKey.query.filter_by(hashed_key=hashed, status='active').first()
        
        if not key:
            logger.warning("Aucune clé API valide trouvée")
            return None
        
        logger.info(f"Clé API valide trouvée pour user_id: {key.user_id}")
        
        # Mettre à jour le dernier accès
        update_last_access(app, key.id)
        
        # Récupérer l'utilisateur associé
        user = User.query.get(key.user_id)
        
        if not user:
            logger.error(f"Utilisateur {key.user_id} non trouvé pour la clé API")
            return None
        
        # Retourner les informations utilisateur dans le format attendu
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
            'Access_Token': user.access_token,
            'Refresh_Token': user.refresh_token,
            'Est_Actif': user.is_active,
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
            'Temperature': user.temperature
        }
        
    except Exception as e:
        logger.error(f"Exception validation clé API: {str(e)}")
        return None


def get_api_keys_table_structure(app) -> Optional[Dict]:
    """
    Récupère la structure de la table des clés API (conservé pour compatibilité).
    Retourne des informations sur la structure PostgreSQL.
    """
    try:
        # Compter le nombre de clés dans la base
        key_count = ApiKey.query.count()
        
        # Récupérer un exemple de clé
        sample_key = ApiKey.query.first()
        
        return {
            'table_id': 'postgresql_api_keys',
            'fields': [
                {'name': 'id', 'type': 'integer'},
                {'name': 'user_id', 'type': 'integer'},
                {'name': 'name', 'type': 'text'},
                {'name': 'hashed_key', 'type': 'text'},
                {'name': 'scopes', 'type': 'text'},
                {'name': 'status', 'type': 'text'},
                {'name': 'created_at', 'type': 'datetime'},
                {'name': 'last_used', 'type': 'datetime'}
            ],
            'sample_row': {
                'id': sample_key.id if sample_key else None,
                'Nom': sample_key.name if sample_key else None,
                'Statut': sample_key.status if sample_key else None
            } if sample_key else None,
            'fields_status': 200,
            'rows_status': 200,
            'total_keys': key_count
        }
        
    except Exception as e:
        logger.error(f"Exception get_api_keys_table_structure: {str(e)}")
        return {'error': str(e)}

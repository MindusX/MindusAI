"""
Handlers pour la gestion dynamique des paramètres utilisateur.
Récupération et mise à jour via Baserow.
"""

import logging
from datetime import datetime
from typing import Dict, Optional, Any
import requests

logger = logging.getLogger(__name__)


def get_baserow_headers(app):
    return {
        'Authorization': f"Token {app.config['BASEROW_TOKEN']}",
        'Content-Type': 'application/json'
    }


def get_user_settings_from_baserow(app, user_id: int) -> Optional[Dict]:
    """
    Récupère tous les paramètres d'un utilisateur depuis Baserow.
    """
    try:
        users_table_id = app.config.get('BASEROW_TABLE_ID')
        if not users_table_id:
            return None
        
        url = f"https://api.baserow.io/api/database/rows/table/{users_table_id}/{user_id}/?user_field_names=true"
        
        response = requests.get(url, headers=get_baserow_headers(app), timeout=30)
        
        if response.status_code == 200:
            return response.json()
        else:
            logger.error(f"Erreur récupération paramètres: {response.status_code}")
            return None
            
    except Exception as e:
        logger.error(f"Exception récupération paramètres: {str(e)}")
        return None


def update_user_settings_in_baserow(app, user_id: int, settings: Dict) -> bool:
    """
    Met à jour les paramètres d'un utilisateur dans Baserow.
    """
    try:
        users_table_id = app.config.get('BASEROW_TABLE_ID')
        if not users_table_id:
            return False
        
        url = f"https://api.baserow.io/api/database/rows/table/{users_table_id}/{user_id}/?user_field_names=true"
        
        # Ajouter la date de dernière mise à jour
        settings['Derniere_Modification_Profile'] = datetime.utcnow().isoformat()
        
        response = requests.patch(url, headers=get_baserow_headers(app), json=settings, timeout=30)
        
        if response.status_code in [200, 201]:
            logger.info(f"Paramètres mis à jour pour l'utilisateur {user_id}")
            return True
        else:
            logger.error(f"Erreur mise à jour paramètres: {response.status_code}")
            return False
            
    except Exception as e:
        logger.error(f"Exception mise à jour paramètres: {str(e)}")
        return False


def get_default_settings() -> Dict:
    """
    Retourne les paramètres par défaut pour un nouvel utilisateur.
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

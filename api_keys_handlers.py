"""
Handlers pour la gestion des clés API.
Génération, hachage, validation, révocation.
"""

import secrets
import hashlib
import logging
from datetime import datetime
from typing import Dict, List, Optional, Any
import requests

logger = logging.getLogger(__name__)


def generate_api_key(prefix: str = "mf") -> tuple[str, str]:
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
    """Retourne les en-têtes pour les requêtes Baserow."""
    return {
        'Authorization': f"Token {app.config['BASEROW_TOKEN']}",
        'Content-Type': 'application/json'
    }


def create_api_key_in_baserow(app, user_id: int, name: str, hashed_key: str, scopes: List[str] = None) -> Optional[Dict]:
    """
    Enregistre une nouvelle clé API dans Baserow.
    
    Args:
        app: Application Flask
        user_id: ID de l'utilisateur dans Baserow
        name: Nom de la clé
        hashed_key: Clé hachée
        scopes: Liste des droits (ex: ["read", "write"])
    
    Returns:
        Données de la clé créée ou None
    """
    try:
        api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
        if not api_keys_table_id:
            logger.error("BASEROW_API_KEYS_TABLE_ID non configuré")
            return None
        
        url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/?user_field_names=true"
        
        data = {
            'user_id': user_id,
            'Nom': name,
            'Hashed_Key': hashed_key,
            'Scopes': ','.join(scopes or ['read']),
            'Statut': 'active',
            'Date_Creation': datetime.utcnow().isoformat(),
            'Dernier_Acces': None
        }
        
        response = requests.post(url, headers=get_baserow_headers(app), json=data, timeout=30)
        
        if response.status_code in [200, 201]:
            logger.info(f"Clé API créée pour l'utilisateur {user_id}: {name}")
            return response.json()
        else:
            logger.error(f"Erreur création clé API: {response.status_code} - {response.text}")
            return None
            
    except Exception as e:
        logger.error(f"Exception création clé API: {str(e)}")
        return None


def get_user_api_keys(app, user_id: int) -> List[Dict]:
    """
    Récupère toutes les clés API d'un utilisateur.
    """
    try:
        api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
        if not api_keys_table_id:
            return []
        
        url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/?user_field_names=true&user_id__equal={user_id}"
        
        response = requests.get(url, headers=get_baserow_headers(app), timeout=30)
        
        if response.status_code == 200:
            data = response.json()
            keys = data.get('results', [])
            # Ne jamais retourner les clés hachées au frontend
            for key in keys:
                key.pop('Hashed_Key', None)
            return keys
        else:
            logger.error(f"Erreur récupération clés API: {response.status_code}")
            return []
            
    except Exception as e:
        logger.error(f"Exception récupération clés API: {str(e)}")
        return []


def delete_api_key_in_baserow(app, key_id: int) -> bool:
    """
    Supprime une clé API (révocation).
    """
    try:
        api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
        if not api_keys_table_id:
            return False
        
        url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/{key_id}/?user_field_names=true"
        
        response = requests.delete(url, headers=get_baserow_headers(app), timeout=30)
        
        if response.status_code in [200, 204]:
            logger.info(f"Clé API {key_id} supprimée")
            return True
        else:
            logger.error(f"Erreur suppression clé API: {response.status_code}")
            return False
            
    except Exception as e:
        logger.error(f"Exception suppression clé API: {str(e)}")
        return False


def update_last_access(app, key_id: int) -> bool:
    """
    Met à jour la date du dernier accès d'une clé API.
    """
    try:
        api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
        if not api_keys_table_id:
            return False
        
        url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/{key_id}/?user_field_names=true"
        
        data = {'Dernier_Acces': datetime.utcnow().isoformat()}
        
        response = requests.patch(url, headers=get_baserow_headers(app), json=data, timeout=30)
        
        return response.status_code in [200, 201]
        
    except Exception as e:
        logger.error(f"Exception mise à jour dernier accès: {str(e)}")
        return False


def validate_api_key(app, api_key: str) -> Optional[Dict]:
    """
    Valide une clé API et retourne les informations utilisateur associées.
    Utilisé pour l'authentification API externe.
    """
    try:
        hashed = hash_api_key(api_key)
        
        api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
        if not api_keys_table_id:
            return None
        
        url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/?user_field_names=true&Hashed_Key__equal={hashed}&Statut__equal=active"
        
        response = requests.get(url, headers=get_baserow_headers(app), timeout=30)
        
        if response.status_code == 200:
            data = response.json()
            results = data.get('results', [])
            if results:
                key_info = results[0]
                # Mettre à jour dernier accès
                update_last_access(app, key_info.get('id'))
                
                # Récupérer les infos utilisateur
                user_id = key_info.get('user_id')
                if user_id:
                    users_table_id = app.config.get('BASEROW_TABLE_ID')
                    user_url = f"https://api.baserow.io/api/database/rows/table/{users_table_id}/{user_id}/?user_field_names=true"
                    user_response = requests.get(user_url, headers=get_baserow_headers(app), timeout=30)
                    if user_response.status_code == 200:
                        return user_response.json()
            
        return None
        
    except Exception as e:
        logger.error(f"Exception validation clé API: {str(e)}")
        return None

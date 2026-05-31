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
    """Retourne les en-têtes pour les requêtes Baserow."""
    return {
        'Authorization': f"Token {app.config['BASEROW_TOKEN']}",
        'Content-Type': 'application/json'
    }


def get_table_fields(app, table_id: int) -> Optional[List[Dict]]:
    """
    Récupère la structure des champs d'une table Baserow.
    """
    try:
        url = f"https://api.baserow.io/api/database/fields/table/{table_id}/"
        response = requests.get(url, headers=get_baserow_headers(app), timeout=30)
        
        if response.status_code == 200:
            fields = response.json()
            logger.info(f"Champs de la table {table_id}: {[f['name'] for f in fields]}")
            return fields
        else:
            logger.error(f"Erreur récupération champs: {response.status_code}")
            return None
    except Exception as e:
        logger.error(f"Exception récupération champs: {str(e)}")
        return None


def create_api_key_in_baserow(app, user_id: int, name: str, hashed_key: str, scopes: str = 'read') -> Optional[Dict]:
    """
    Enregistre une nouvelle clé API dans Baserow.
    """
    try:
        api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
        if not api_keys_table_id:
            logger.error("BASEROW_API_KEYS_TABLE_ID non configuré")
            return None
        
        # Convertir en entier si c'est une chaîne
        if isinstance(api_keys_table_id, str):
            api_keys_table_id = int(api_keys_table_id)
        
        logger.info(f"Création clé API - Table ID: {api_keys_table_id}, User ID: {user_id}, Name: {name}")
        
        # Récupérer d'abord les champs de la table pour comprendre la structure
        fields = get_table_fields(app, api_keys_table_id)
        
        # Déterminer le bon nom de champ pour user_id
        # Baserow utilise souvent "user_id" comme champ de lien
        # Le lien doit être envoyé comme un objet avec "id" ou "value"
        
        # Format correct pour un champ de lien dans Baserow:
        # {"user_id": user_id} pour un champ de type "link_row"
        # ou {"user_id": user_id} pour un champ de type "integer"
        
        data = {
            'user_id': user_id,  # Pour un champ entier
            'Nom': name,
            'Hashed_Key': hashed_key,
            'Scopes': scopes,
            'Statut': 'active',
            'Date_Creation': datetime.utcnow().isoformat(),
            'Dernier_Acces': None
        }
        
        # Essayer d'abord avec le format simple
        url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/?user_field_names=true"
        
        logger.info(f"Tentative 1 - Envoi requête avec données: {data}")
        
        response = requests.post(url, headers=get_baserow_headers(app), json=data, timeout=30)
        
        if response.status_code in [200, 201]:
            logger.info(f"Clé API créée avec succès (format 1): ID={response.json().get('id')}")
            return response.json()
        
        # Si ça échoue, essayer avec le format de lien Baserow
        logger.warning(f"Format 1 échoué: {response.status_code} - {response.text}")
        
        # Essayer avec le format de lien (pour les champs link_row)
        data_link = {
            'user_id': user_id,  # Baserow accepte directement l'ID pour les liens
            'Nom': name,
            'Hashed_Key': hashed_key,
            'Scopes': scopes,
            'Statut': 'active',
            'Date_Creation': datetime.utcnow().isoformat(),
            'Dernier_Acces': None
        }
        
        logger.info(f"Tentative 2 - Envoi requête avec format lien: {data_link}")
        
        # Utiliser l'API sans user_field_names pour avoir les IDs réels
        url_raw = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/"
        
        response2 = requests.post(url_raw, headers=get_baserow_headers(app), json=data_link, timeout=30)
        
        if response2.status_code in [200, 201]:
            logger.info(f"Clé API créée avec succès (format 2): ID={response2.json().get('id')}")
            return response2.json()
        
        # Dernier essai: utiliser le format avec l'objet complet
        logger.warning(f"Format 2 échoué: {response2.status_code} - {response2.text}")
        
        # Essayer de créer sans user_id d'abord pour voir la structure
        data_no_user = {
            'Nom': name,
            'Hashed_Key': hashed_key,
            'Scopes': scopes,
            'Statut': 'active',
            'Date_Creation': datetime.utcnow().isoformat(),
            'Dernier_Acces': None
        }
        
        logger.info(f"Tentative 3 - Envoi requête sans user_id: {data_no_user}")
        
        response3 = requests.post(url_raw, headers=get_baserow_headers(app), json=data_no_user, timeout=30)
        
        if response3.status_code in [200, 201]:
            result = response3.json()
            logger.info(f"Clé API créée sans user_id, ID: {result.get('id')}")
            # Maintenant mettre à jour avec le user_id
            update_url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/{result['id']}/"
            update_data = {'user_id': user_id}
            patch_response = requests.patch(update_url, headers=get_baserow_headers(app), json=update_data, timeout=30)
            if patch_response.status_code in [200, 201]:
                logger.info(f"User_id ajouté avec succès à la clé API")
                return result
            return result
        
        logger.error(f"Tous les formats ont échoué. Dernière erreur: {response3.status_code} - {response3.text}")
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
            logger.error("BASEROW_API_KEYS_TABLE_ID non configuré")
            return []
        
        if isinstance(api_keys_table_id, str):
            api_keys_table_id = int(api_keys_table_id)
        
        # Essayer différents formats de filtre
        url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/?user_field_names=true&user_id={user_id}"
        
        logger.info(f"Récupération clés API - URL: {url}")
        
        response = requests.get(url, headers=get_baserow_headers(app), timeout=30)
        
        if response.status_code == 200:
            data = response.json()
            keys = data.get('results', [])
            logger.info(f"{len(keys)} clé(s) API trouvée(s) pour user {user_id}")
            for key in keys:
                key.pop('Hashed_Key', None)
            return keys
        else:
            # Essayer avec filtre différent
            url2 = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/?user_id={user_id}"
            response2 = requests.get(url2, headers=get_baserow_headers(app), timeout=30)
            
            if response2.status_code == 200:
                data = response2.json()
                keys = data.get('results', [])
                logger.info(f"{len(keys)} clé(s) API trouvée(s) pour user {user_id}")
                for key in keys:
                    # Nettoyer les champs pour le frontend
                    if 'Hashed_Key' in key:
                        del key['Hashed_Key']
                return keys
            else:
                logger.error(f"Erreur récupération clés API: {response.status_code} - {response.text}")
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
        
        if isinstance(api_keys_table_id, str):
            api_keys_table_id = int(api_keys_table_id)
        
        url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/{key_id}/"
        
        logger.info(f"Suppression clé API {key_id}")
        
        response = requests.delete(url, headers=get_baserow_headers(app), timeout=30)
        
        if response.status_code in [200, 204]:
            logger.info(f"Clé API {key_id} supprimée")
            return True
        else:
            logger.error(f"Erreur suppression clé API: {response.status_code} - {response.text}")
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
        
        if isinstance(api_keys_table_id, str):
            api_keys_table_id = int(api_keys_table_id)
        
        url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/{key_id}/"
        
        data = {'Dernier_Acces': datetime.utcnow().isoformat()}
        
        response = requests.patch(url, headers=get_baserow_headers(app), json=data, timeout=30)
        
        if response.status_code in [200, 201]:
            return True
        else:
            logger.error(f"Erreur mise à jour dernier accès: {response.status_code} - {response.text}")
            return False
        
    except Exception as e:
        logger.error(f"Exception mise à jour dernier accès: {str(e)}")
        return False


def validate_api_key(app, api_key: str) -> Optional[Dict]:
    """
    Valide une clé API et retourne les informations utilisateur associées.
    """
    try:
        hashed = hash_api_key(api_key)
        
        api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
        if not api_keys_table_id:
            return None
        
        if isinstance(api_keys_table_id, str):
            api_keys_table_id = int(api_keys_table_id)
        
        url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/?user_field_names=true&Hashed_Key={hashed}&Statut=active"
        
        logger.info(f"Validation clé API - Hash: {hashed[:20]}...")
        
        response = requests.get(url, headers=get_baserow_headers(app), timeout=30)
        
        if response.status_code == 200:
            data = response.json()
            results = data.get('results', [])
            if results:
                key_info = results[0]
                logger.info(f"Clé API valide trouvée")
                update_last_access(app, key_info.get('id'))
                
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


def get_api_keys_table_structure(app) -> Optional[Dict]:
    """
    Récupère la structure complète de la table des clés API.
    """
    try:
        api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
        if not api_keys_table_id:
            return {'error': 'BASEROW_API_KEYS_TABLE_ID not configured'}
        
        if isinstance(api_keys_table_id, str):
            api_keys_table_id = int(api_keys_table_id)
        
        # Récupérer les champs
        fields_url = f"https://api.baserow.io/api/database/fields/table/{api_keys_table_id}/"
        fields_response = requests.get(fields_url, headers=get_baserow_headers(app), timeout=30)
        
        # Récupérer un exemple de ligne
        rows_url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/?size=1"
        rows_response = requests.get(rows_url, headers=get_baserow_headers(app), timeout=30)
        
        return {
            'table_id': api_keys_table_id,
            'fields': fields_response.json() if fields_response.status_code == 200 else None,
            'sample_row': rows_response.json().get('results', [])[0] if rows_response.status_code == 200 else None,
            'fields_status': fields_response.status_code,
            'rows_status': rows_response.status_code
        }
        
    except Exception as e:
        return {'error': str(e)}

"""
Handlers - Fonctions utilitaires pour l'application MindusForge
Contient la logique métier, les interactions avec Baserow, OAuth, etc.
"""

import os
import requests
import secrets
import logging
from datetime import datetime
from urllib.parse import urlencode
import json
import uuid
from functools import wraps
from flask import session, redirect, url_for, request

from forge_engine import ForgeEngine
from chat_engine import ChatEngine, format_conversation_for_ai

# Configuration du logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Configuration OAuth - CORRIGÉ POUR LES GITHUB APPS
OAUTH_CONFIG = {
    'github': {
        'authorize_url': 'https://github.com/login/oauth/authorize',
        'token_url': 'https://github.com/login/oauth/access_token',
        'userinfo_url': 'https://api.github.com/user',
        'emails_url': 'https://api.github.com/user/emails',
        'scope': 'repo workflow user:email read:user',
        'client_id': None,
        'client_secret': None,
        'allow_signup': True
    },
    'gitlab': {
        'authorize_url': 'https://gitlab.com/oauth/authorize',
        'token_url': 'https://gitlab.com/oauth/token',
        'userinfo_url': 'https://gitlab.com/api/v4/user',
        'scope': 'read_user api write_repository',
        'client_id': None,
        'client_secret': None
    },
    'bitbucket': {
        'authorize_url': 'https://bitbucket.org/site/oauth2/authorize',
        'token_url': 'https://bitbucket.org/site/oauth2/access_token',
        'userinfo_url': 'https://api.bitbucket.org/2.0/user',
        'emails_url': 'https://api.bitbucket.org/2.0/user/emails',
        'scope': 'account email repository write',
        'client_id': None,
        'client_secret': None
    }
}

# Variables globales
forge_engine = None
chat_engine = None


def init_engines(deepseek_api_key):
    """Initialise les moteurs de forge et chat."""
    global forge_engine, chat_engine
    if deepseek_api_key:
        forge_engine = ForgeEngine(deepseek_api_key)
        chat_engine = ChatEngine(deepseek_api_key)
        logger.info("Moteurs de forge et chat initialisés avec OpenRouter")
        return True
    else:
        logger.warning("Clé API DeepSeek manquante - fonctionnalités de forge et chat désactivées")
        return False


def get_forge_engine():
    """Retourne l'instance du moteur de forge."""
    return forge_engine


def get_chat_engine():
    """Retourne l'instance du moteur de chat."""
    return chat_engine


def get_oauth_config():
    """Retourne la configuration OAuth."""
    return OAUTH_CONFIG


def update_oauth_config(app):
    """Met à jour la configuration OAuth avec les valeurs de l'application."""
    OAUTH_CONFIG['github']['client_id'] = app.config['GITHUB_CLIENT_ID']
    OAUTH_CONFIG['github']['client_secret'] = app.config['GITHUB_CLIENT_SECRET']
    OAUTH_CONFIG['gitlab']['client_id'] = app.config['GITLAB_CLIENT_ID']
    OAUTH_CONFIG['gitlab']['client_secret'] = app.config['GITLAB_CLIENT_SECRET']
    OAUTH_CONFIG['bitbucket']['client_id'] = app.config['BITBUCKET_CLIENT_ID']
    OAUTH_CONFIG['bitbucket']['client_secret'] = app.config['BITBUCKET_CLIENT_SECRET']
    
    logger.info(f"Configuration GitHub - Client ID: {app.config['GITHUB_CLIENT_ID'][:10]}..." if app.config['GITHUB_CLIENT_ID'] else "GitHub Client ID non configuré")


def generate_state_token():
    return secrets.token_urlsafe(32)


def validate_state_token(state):
    saved_state = session.pop('oauth_state', None)
    if not saved_state or saved_state != state:
        return False
    return True


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('user_id'):
            session['next_url'] = request.url
            return redirect(url_for('connect'))
        return f(*args, **kwargs)
    return decorated_function


def get_baserow_headers(app):
    return {
        'Authorization': f"Token {app.config['BASEROW_TOKEN']}",
        'Content-Type': 'application/json'
    }


def find_user_by_platform_id(app, platform, platform_id):
    """Recherche un utilisateur existant dans Baserow par sa plateforme et son ID."""
    try:
        table_id = app.config['BASEROW_TABLE_ID']
        search_url = f"https://api.baserow.io/api/database/rows/table/{table_id}/?user_field_names=true"
        
        params = {
            'ID_Plateforme__equal': platform_id,
            'Plateforme__equal': platform,
            'size': 10
        }
        
        logger.info(f"Recherche utilisateur - URL: {search_url}, params: {params}")
        
        response = requests.get(
            search_url,
            headers=get_baserow_headers(app),
            params=params,
            timeout=30
        )
        
        if response.status_code == 200:
            data = response.json()
            results = data.get('results', [])
            logger.info(f"Recherche terminée: {len(results)} résultat(s) trouvé(s)")
            return results[0] if results else None
        else:
            logger.error(f"Erreur recherche utilisateur: {response.status_code} - {response.text}")
            return None
            
    except Exception as e:
        logger.error(f"Exception recherche utilisateur: {str(e)}")
        return None


def create_or_update_user(app, user_data, platform):
    """Crée ou met à jour un utilisateur dans Baserow."""
    try:
        existing_user = find_user_by_platform_id(app, platform, user_data.get('platform_id'))
        
        table_id = app.config['BASEROW_TABLE_ID']
        base_url = f"https://api.baserow.io/api/database/rows/table/{table_id}/?user_field_names=true"
        
        baserow_data = {
            'Email': user_data.get('email', ''),
            'Email_Configured': user_data.get('has_custom_email', False),
            'Custom_Email': user_data.get('custom_email', ''),
            'Nom': user_data.get('name', user_data.get('username', '')),
            'Pseudo': user_data.get('username', ''),
            'Plateforme': platform,
            'ID_Plateforme': user_data.get('platform_id', ''),
            'Avatar_URL': user_data.get('avatar_url', ''),
            'Profil_URL': user_data.get('profile_url', ''),
            'Access_Token': user_data.get('access_token', ''),
            'Refresh_Token': user_data.get('refresh_token', ''),
            'Derniere_Connexion': datetime.utcnow().isoformat(),
            'Est_Actif': True
        }
        
        if not existing_user:
            baserow_data['Date_Creation'] = datetime.utcnow().isoformat()
            
            logger.info(f"Création utilisateur - URL: {base_url}")
            
            response = requests.post(
                base_url,
                headers=get_baserow_headers(app),
                json=baserow_data,
                timeout=30
            )
            
            if response.status_code in [200, 201]:
                saved_user = response.json()
                logger.info(f"Utilisateur créé avec succès: ID={saved_user.get('id')}")
                return saved_user
            else:
                logger.error(f"Erreur création utilisateur: {response.status_code} - {response.text}")
                return None
        else:
            row_id = existing_user['id']
            update_url = f"https://api.baserow.io/api/database/rows/table/{table_id}/{row_id}/?user_field_names=true"
            
            logger.info(f"Mise à jour utilisateur - URL: {update_url}, row_id: {row_id}")
            
            response = requests.patch(
                update_url,
                headers=get_baserow_headers(app),
                json=baserow_data,
                timeout=30
            )
            
            if response.status_code in [200, 201]:
                saved_user = response.json()
                logger.info(f"Utilisateur mis à jour avec succès: ID={saved_user.get('id')}")
                return saved_user
            else:
                logger.error(f"Erreur mise à jour utilisateur: {response.status_code} - {response.text}")
                return None
                
    except Exception as e:
        logger.error(f"Exception Baserow: {str(e)}")
        return None


def get_user_email(platform, access_token):
    """Récupère l'email de l'utilisateur depuis la plateforme."""
    try:
        if platform == 'github':
            emails_response = requests.get(
                OAUTH_CONFIG['github']['emails_url'],
                headers={'Authorization': f'Bearer {access_token}', 'Accept': 'application/vnd.github.v3+json'},
                timeout=10
            )
            if emails_response.status_code == 200:
                emails = emails_response.json()
                for email in emails:
                    if email.get('primary') and email.get('verified'):
                        return email.get('email')
                for email in emails:
                    if email.get('verified'):
                        return email.get('email')
                if emails:
                    return emails[0].get('email')
            
            user_response = requests.get(
                OAUTH_CONFIG['github']['userinfo_url'],
                headers={'Authorization': f'Bearer {access_token}'},
                timeout=10
            )
            if user_response.status_code == 200:
                user_data = user_response.json()
                if user_data.get('email'):
                    return user_data.get('email')
                        
        elif platform == 'gitlab':
            user_response = requests.get(
                OAUTH_CONFIG['gitlab']['userinfo_url'],
                headers={'Authorization': f'Bearer {access_token}'},
                timeout=10
            )
            if user_response.status_code == 200:
                user_data = user_response.json()
                if user_data.get('email'):
                    return user_data.get('email')
                        
        elif platform == 'bitbucket':
            emails_response = requests.get(
                OAUTH_CONFIG['bitbucket']['emails_url'],
                headers={'Authorization': f'Bearer {access_token}'},
                timeout=10
            )
            if emails_response.status_code == 200:
                emails = emails_response.json().get('values', [])
                for email in emails:
                    if email.get('is_primary') and email.get('is_confirmed'):
                        return email.get('email')
                for email in emails:
                    if email.get('is_confirmed'):
                        return email.get('email')
                        
        return None
        
    except Exception as e:
        logger.error(f"Erreur récupération email {platform}: {str(e)}")
        return None


def get_user_info_from_platform(platform, access_token):
    """Récupère les informations utilisateur depuis la plateforme."""
    try:
        config = OAUTH_CONFIG[platform]
        user_response = requests.get(
            config['userinfo_url'],
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=30
        )
        
        if user_response.status_code != 200:
            logger.error(f"Erreur récupération user {platform}: {user_response.status_code}")
            return None
        
        user_info = user_response.json()
        email = get_user_email(platform, access_token)
        
        if platform == 'github':
            return {
                'platform_id': str(user_info.get('id')),
                'username': user_info.get('login'),
                'name': user_info.get('name') or user_info.get('login'),
                'avatar_url': user_info.get('avatar_url'),
                'profile_url': user_info.get('html_url'),
                'email': email or user_info.get('email')
            }
        elif platform == 'gitlab':
            return {
                'platform_id': str(user_info.get('id')),
                'username': user_info.get('username'),
                'name': user_info.get('name') or user_info.get('username'),
                'email': email or user_info.get('email'),
                'avatar_url': user_info.get('avatar_url'),
                'profile_url': user_info.get('web_url')
            }
        elif platform == 'bitbucket':
            return {
                'platform_id': user_info.get('uuid'),
                'username': user_info.get('username'),
                'name': user_info.get('display_name') or user_info.get('username'),
                'email': email,
                'avatar_url': user_info.get('links', {}).get('avatar', {}).get('href'),
                'profile_url': user_info.get('links', {}).get('html', {}).get('href')
            }
        
        return None
        
    except Exception as e:
        logger.error(f"Exception get_user_info_from_platform {platform}: {str(e)}")
        return None


# ==================== FONCTIONS DE SYNCHRONISATION BASEROW ====================

def get_user_full_profile(app, user_id):
    """
    Récupère le profil complet d'un utilisateur depuis Baserow.
    Utilise l'ID de ligne Baserow (user_id stocké en session).
    """
    try:
        table_id = app.config['BASEROW_TABLE_ID']
        # URL correcte pour récupérer une ligne spécifique
        url = f"https://api.baserow.io/api/database/rows/table/{table_id}/{user_id}/?user_field_names=true"
        
        logger.info(f"Récupération profil Baserow - URL: {url}")
        
        response = requests.get(url, headers=get_baserow_headers(app), timeout=30)
        
        if response.status_code == 200:
            data = response.json()
            logger.info(f"Profil récupéré depuis Baserow: Email={data.get('Email')}, Nom={data.get('Nom')}")
            return data
        else:
            logger.error(f"Erreur récupération profil: {response.status_code} - {response.text}")
            return None
            
    except Exception as e:
        logger.error(f"Exception récupération profil: {str(e)}")
        return None


def sync_user_session_with_baserow(app, user_id):
    """
    Synchronise la session utilisateur avec les données Baserow.
    Met à jour l'email et les autres champs dans la session.
    """
    try:
        profile = get_user_full_profile(app, user_id)
        
        if profile:
            # Récupérer l'email depuis Baserow (priorité au Custom_Email)
            baserow_email = profile.get('Email', '')
            custom_email = profile.get('Custom_Email', '')
            
            logger.info(f"Synchronisation - Email Baserow: {baserow_email}, Custom: {custom_email}")
            
            if custom_email and custom_email != '':
                session['user_email'] = custom_email
                session['has_custom_email'] = True
                logger.info(f"Email chargé depuis Baserow (custom): {custom_email}")
            elif baserow_email and baserow_email != '' and '@users.noreply.github.com' not in baserow_email:
                session['user_email'] = baserow_email
                session['has_custom_email'] = profile.get('Email_Configured', False)
                logger.info(f"Email chargé depuis Baserow: {baserow_email}")
            else:
                logger.info(f"Aucun email valide trouvé dans Baserow pour user {user_id}")
            
            # Mettre à jour les autres champs du profil
            session['user_name'] = profile.get('Nom', session.get('user_name', ''))
            session['user_bio'] = profile.get('Bio', '')
            session['user_website'] = profile.get('Website', '')
            session['user_company'] = profile.get('Company', '')
            session['user_location'] = profile.get('Location', '')
            session['user_phone'] = profile.get('Phone', '')
            session['email_notifications'] = profile.get('Email_Notifications', True)
            session['push_notifications'] = profile.get('Push_Notifications', True)
            session['default_model'] = profile.get('Default_Model', 'openrouter/free')
            session['theme'] = profile.get('Theme', 'light')
            session['language'] = profile.get('Language', 'en')
            session['code_editor_theme'] = profile.get('Code_Editor_Theme', 'vs-dark')
            session['auto_save'] = profile.get('Auto_Save', True)
            session['max_tokens'] = profile.get('Max_Tokens', 4096)
            session['temperature'] = profile.get('Temperature', 0.7)
            
            logger.info(f"Session synchronisée avec Baserow pour user {user_id}")
            return True
        else:
            logger.warning(f"Impossible de récupérer le profil Baserow pour user {user_id}")
            return False
            
    except Exception as e:
        logger.error(f"Erreur synchronisation session: {str(e)}")
        return False


def get_user_repositories(platform, access_token, username):
    """Récupère la liste des dépôts de l'utilisateur."""
    try:
        repositories = []
        
        if platform == 'github':
            repos_url = 'https://api.github.com/user/repos'
            headers = {
                'Authorization': f'Bearer {access_token}',
                'Accept': 'application/vnd.github.v3+json'
            }
            params = {
                'sort': 'updated',
                'per_page': 100,
                'affiliation': 'owner,collaborator,organization_member'
            }
            
            response = requests.get(repos_url, headers=headers, params=params, timeout=30)
            if response.status_code == 200:
                repos = response.json()
                for repo in repos:
                    repositories.append({
                        'id': repo['id'],
                        'name': repo['name'],
                        'full_name': repo['full_name'],
                        'description': repo['description'],
                        'url': repo['html_url'],
                        'private': repo['private'],
                        'fork': repo['fork'],
                        'language': repo['language'],
                        'stars': repo['stargazers_count'],
                        'forks': repo['forks_count'],
                        'updated_at': repo['updated_at'],
                        'created_at': repo['created_at'],
                        'default_branch': repo['default_branch'],
                        'size': repo['size'],
                        'platform': 'github',
                        'avatar_url': repo.get('owner', {}).get('avatar_url', '')
                    })
                    
        elif platform == 'gitlab':
            repos_url = 'https://gitlab.com/api/v4/projects'
            headers = {'Authorization': f'Bearer {access_token}'}
            params = {
                'membership': True,
                'per_page': 100,
                'order_by': 'updated_at',
                'sort': 'desc'
            }
            
            response = requests.get(repos_url, headers=headers, params=params, timeout=30)
            if response.status_code == 200:
                repos = response.json()
                for repo in repos:
                    repositories.append({
                        'id': repo['id'],
                        'name': repo['name'],
                        'full_name': repo['path_with_namespace'],
                        'description': repo['description'],
                        'url': repo['web_url'],
                        'private': repo['visibility'] == 'private',
                        'fork': repo.get('forked_from_project', False),
                        'language': repo.get('primary_language', 'N/A'),
                        'stars': repo['star_count'],
                        'forks': repo['forks_count'],
                        'updated_at': repo['last_activity_at'],
                        'created_at': repo['created_at'],
                        'default_branch': repo.get('default_branch', 'main'),
                        'size': repo.get('statistics', {}).get('repository_size', 0),
                        'platform': 'gitlab',
                        'avatar_url': repo.get('avatar_url', '')
                    })
                    
        elif platform == 'bitbucket':
            repos_url = 'https://api.bitbucket.org/2.0/repositories'
            params = {
                'role': 'member',
                'pagelen': 100,
                'sort': '-updated_on'
            }
            headers = {'Authorization': f'Bearer {access_token}'}
            
            response = requests.get(repos_url, headers=headers, params=params, timeout=30)
            if response.status_code == 200:
                data = response.json()
                for repo in data.get('values', []):
                    main_language = 'N/A'
                    if repo.get('language'):
                        main_language = repo['language']
                    elif repo.get('mainbranch', {}).get('name'):
                        main_language = repo['mainbranch']['name']
                    
                    repositories.append({
                        'id': repo['uuid'],
                        'name': repo['name'],
                        'full_name': repo['full_name'],
                        'description': repo.get('description', ''),
                        'url': repo['links']['html']['href'],
                        'private': repo.get('is_private', False),
                        'fork': False,
                        'language': main_language,
                        'stars': 0,
                        'forks': 0,
                        'updated_at': repo.get('updated_on'),
                        'created_at': repo.get('created_on'),
                        'default_branch': repo.get('mainbranch', {}).get('name', 'main'),
                        'size': repo.get('size', 0),
                        'platform': 'bitbucket',
                        'avatar_url': repo.get('owner', {}).get('links', {}).get('avatar', {}).get('href', '')
                    })
        
        return repositories
        
    except Exception as e:
        logger.error(f"Erreur récupération dépôts {platform}: {str(e)}")
        return []


def get_user_repos(platform, access_token, limit=6):
    """Récupère les derniers dépôts de l'utilisateur (version simplifiée)."""
    try:
        repositories = []
        
        if platform == 'github':
            repos_url = 'https://api.github.com/user/repos'
            headers = {
                'Authorization': f'Bearer {access_token}',
                'Accept': 'application/vnd.github.v3+json'
            }
            params = {
                'sort': 'updated',
                'per_page': limit,
                'affiliation': 'owner,collaborator,organization_member',
                'direction': 'desc'
            }
            
            response = requests.get(repos_url, headers=headers, params=params, timeout=10)
            
            if response.status_code == 200:
                repos = response.json()
                for repo in repos[:limit]:
                    repositories.append({
                        'id': repo.get('id'),
                        'name': repo.get('name', 'Sans nom'),
                        'description': repo.get('description', 'Aucune description'),
                        'url': repo.get('html_url', '#'),
                        'private': repo.get('private', True),
                        'language': repo.get('language', 'N/A'),
                        'updated_at': repo.get('updated_at', ''),
                        'stars': repo.get('stargazers_count', 0),
                        'forks': repo.get('forks_count', 0)
                    })
            else:
                logger.error(f"Erreur API GitHub: {response.status_code}")
                
        elif platform == 'gitlab':
            repos_url = 'https://gitlab.com/api/v4/projects'
            headers = {'Authorization': f'Bearer {access_token}'}
            params = {
                'membership': True,
                'per_page': limit,
                'order_by': 'updated_at',
                'sort': 'desc'
            }
            
            response = requests.get(repos_url, headers=headers, params=params, timeout=10)
            
            if response.status_code == 200:
                repos = response.json()
                for repo in repos[:limit]:
                    repositories.append({
                        'id': repo.get('id'),
                        'name': repo.get('name', 'Sans nom'),
                        'description': repo.get('description', 'Aucune description'),
                        'url': repo.get('web_url', '#'),
                        'private': repo.get('visibility') == 'private',
                        'language': repo.get('primary_language', 'N/A'),
                        'updated_at': repo.get('last_activity_at', ''),
                        'stars': repo.get('star_count', 0),
                        'forks': repo.get('forks_count', 0)
                    })
            else:
                logger.error(f"Erreur API GitLab: {response.status_code}")
                
        elif platform == 'bitbucket':
            repos_url = 'https://api.bitbucket.org/2.0/repositories'
            params = {
                'role': 'member',
                'pagelen': limit,
                'sort': '-updated_on'
            }
            headers = {'Authorization': f'Bearer {access_token}'}
            
            response = requests.get(repos_url, headers=headers, params=params, timeout=10)
            
            if response.status_code == 200:
                data = response.json()
                for repo in data.get('values', [])[:limit]:
                    repositories.append({
                        'id': repo.get('uuid'),
                        'name': repo.get('name', 'Sans nom'),
                        'description': repo.get('description', 'Aucune description'),
                        'url': repo.get('links', {}).get('html', {}).get('href', '#'),
                        'private': repo.get('is_private', True),
                        'language': repo.get('language', 'N/A'),
                        'updated_at': repo.get('updated_on', ''),
                        'stars': 0,
                        'forks': 0
                    })
            else:
                logger.error(f"Erreur API Bitbucket: {response.status_code}")
        
        return repositories
        
    except Exception as e:
        logger.error(f"Exception dans get_user_repos {platform}: {str(e)}")
        return []


# ==================== FONCTIONS CHAT BASEROW ====================

def save_chat_message(app, user_id: str, conversation_id: str, role: str, content: str, files_data: str = ''):
    """Sauvegarde un message dans Baserow - Table chat_messages"""
    try:
        chat_table_id = app.config.get('BASEROW_CHAT_TABLE_ID', '928131')
        chat_table_url = f"https://api.baserow.io/api/database/rows/table/{chat_table_id}/?user_field_names=true"
        
        if content is None:
            content = ''
        
        if not content or len(content.strip()) == 0:
            logger.warning(f"Tentative de sauvegarde d'un message vide pour {conversation_id}")
            return None
        
        message_data = {
            'user_id': str(user_id),
            'conversation_id': str(conversation_id),
            'role': role,
            'content': str(content),
            'files_data': str(files_data) if files_data else '',
            'timestamp': datetime.utcnow().isoformat()
        }
        
        response = requests.post(
            chat_table_url,
            headers=get_baserow_headers(app),
            json=message_data,
            timeout=30
        )
        
        if response.status_code not in [200, 201]:
            logger.error(f"Erreur sauvegarde message: {response.status_code}")
            return None
        
        return response.json()
        
    except Exception as e:
        logger.error(f"Exception sauvegarde message: {str(e)}")
        return None


def get_conversation_history(app, user_id: str, conversation_id: str, limit: int = 100):
    """Récupère l'historique complet d'une conversation depuis Baserow"""
    try:
        chat_table_id = app.config.get('BASEROW_CHAT_TABLE_ID', '928131')
        chat_table_url = f"https://api.baserow.io/api/database/rows/table/{chat_table_id}/?user_field_names=true"
        
        actual_limit = min(limit, 200)
        
        params = {
            'user_id__equal': str(user_id),
            'conversation_id__equal': str(conversation_id),
            'size': actual_limit
        }
        
        response = requests.get(
            chat_table_url,
            headers=get_baserow_headers(app),
            params=params,
            timeout=30
        )
        
        if response.status_code == 200:
            data = response.json()
            messages = data.get('results', [])
            messages.sort(key=lambda x: x.get('timestamp', ''))
            return messages
        else:
            logger.error(f"Erreur récupération historique: {response.status_code}")
            return []
            
    except Exception as e:
        logger.error(f"Exception récupération historique: {str(e)}")
        return []


def get_conversation_messages_for_ai(app, user_id: str, conversation_id: str, limit: int = 50):
    """Récupère l'historique formaté pour l'IA"""
    messages = get_conversation_history(app, user_id, conversation_id, limit)
    
    formatted_messages = []
    for msg in messages:
        role = msg.get('role') or msg.get('Role') or msg.get('type')
        content = msg.get('content') or msg.get('Content') or msg.get('message') or ''
        
        if not role:
            continue
            
        if content and len(str(content).strip()) > 0:
            formatted_messages.append({
                'role': role,
                'content': str(content)
            })
    
    return formatted_messages


def get_user_conversations(app, user_id: str, limit: int = 50):
    """Récupère la liste des conversations d'un utilisateur"""
    try:
        chat_table_id = app.config.get('BASEROW_CHAT_TABLE_ID', '928131')
        chat_table_url = f"https://api.baserow.io/api/database/rows/table/{chat_table_id}/?user_field_names=true"
        
        params = {
            'user_id__equal': str(user_id),
            'size': 200
        }
        
        response = requests.get(
            chat_table_url,
            headers=get_baserow_headers(app),
            params=params,
            timeout=30
        )
        
        if response.status_code == 200:
            data = response.json()
            messages = data.get('results', [])
            
            conversations = {}
            for msg in messages:
                conv_id = msg.get('conversation_id')
                if conv_id and conv_id not in conversations:
                    title = "Nouvelle conversation"
                    content = msg.get('content') or msg.get('Content') or ''
                    if msg.get('role') == 'user' and content:
                        title = content[:40] if len(content) > 40 else content
                        if len(content) > 40:
                            title += '...'
                    
                    conversations[conv_id] = {
                        'id': conv_id,
                        'title': title,
                        'last_message': content[:50] if content else '',
                        'message_count': 1,
                        'updated_at': msg.get('timestamp') or msg.get('Timestamp') or datetime.utcnow().isoformat()
                    }
                elif conv_id in conversations:
                    conversations[conv_id]['message_count'] += 1
                    msg_time = msg.get('timestamp') or msg.get('Timestamp') or ''
                    if msg_time and msg_time > conversations[conv_id]['updated_at']:
                        conversations[conv_id]['updated_at'] = msg_time
            
            conv_list = list(conversations.values())
            conv_list.sort(key=lambda x: x.get('updated_at', ''), reverse=True)
            return conv_list[:limit]
        else:
            return []
            
    except Exception as e:
        logger.error(f"Exception récupération conversations: {str(e)}")
        return []


def delete_conversation(app, user_id: str, conversation_id: str):
    """Supprime une conversation et tous ses messages"""
    try:
        chat_table_id = app.config.get('BASEROW_CHAT_TABLE_ID', '928131')
        chat_table_url = f"https://api.baserow.io/api/database/rows/table/{chat_table_id}/?user_field_names=true"
        
        params = {
            'user_id__equal': str(user_id),
            'conversation_id__equal': str(conversation_id),
            'size': 200
        }
        
        response = requests.get(
            chat_table_url,
            headers=get_baserow_headers(app),
            params=params,
            timeout=30
        )
        
        if response.status_code == 200:
            data = response.json()
            messages = data.get('results', [])
            
            for msg in messages:
                msg_id = msg.get('id')
                if msg_id:
                    delete_url = f"https://api.baserow.io/api/database/rows/table/{chat_table_id}/{msg_id}/?user_field_names=true"
                    requests.delete(delete_url, headers=get_baserow_headers(app), timeout=30)
            
            return True
        else:
            return False
            
    except Exception as e:
        logger.error(f"Exception suppression conversation: {str(e)}")
        return False


def delete_all_user_conversations(app, user_id: str):
    """Supprime toutes les conversations d'un utilisateur"""
    try:
        chat_table_id = app.config.get('BASEROW_CHAT_TABLE_ID', '928131')
        chat_table_url = f"https://api.baserow.io/api/database/rows/table/{chat_table_id}/?user_field_names=true"
        
        params = {'user_id__equal': str(user_id), 'size': 200}
        
        response = requests.get(
            chat_table_url,
            headers=get_baserow_headers(app),
            params=params,
            timeout=30
        )
        
        if response.status_code == 200:
            data = response.json()
            messages = data.get('results', [])
            
            for msg in messages:
                msg_id = msg.get('id')
                if msg_id:
                    delete_url = f"https://api.baserow.io/api/database/rows/table/{chat_table_id}/{msg_id}/?user_field_names=true"
                    requests.delete(delete_url, headers=get_baserow_headers(app), timeout=30)
            
            return True
        else:
            return False
            
    except Exception as e:
        logger.error(f"Exception suppression toutes conversations: {str(e)}")
        return False


def update_conversation_title(app, user_id: str, conversation_id: str, new_title: str):
    """Met à jour le titre d'une conversation"""
    logger.info(f"Title update requested for {conversation_id}: {new_title}")
    return True

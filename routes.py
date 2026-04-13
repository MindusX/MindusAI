from flask import render_template, redirect, url_for, session, request, jsonify, abort, Response, stream_with_context
from functools import wraps
import os
import requests
import secrets
import hashlib
import hmac
import logging
from datetime import datetime, timedelta
from urllib.parse import urlencode
import json
import uuid
import time
from forge_engine import ForgeEngine
from chat_engine import ChatEngine, format_conversation_for_ai

# Configuration du logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Configuration OAuth
OAUTH_CONFIG = {
    'github': {
        'authorize_url': 'https://github.com/login/oauth/authorize',
        'token_url': 'https://github.com/login/oauth/access_token',
        'userinfo_url': 'https://api.github.com/user',
        'emails_url': 'https://api.github.com/user/emails',
        'scope': 'user:email repo',
        'client_id': None,
        'client_secret': None
    },
    'gitlab': {
        'authorize_url': 'https://gitlab.com/oauth/authorize',
        'token_url': 'https://gitlab.com/oauth/token',
        'userinfo_url': 'https://gitlab.com/api/v4/user',
        'scope': 'read_user api',
        'client_id': None,
        'client_secret': None
    },
    'bitbucket': {
        'authorize_url': 'https://bitbucket.org/site/oauth2/authorize',
        'token_url': 'https://bitbucket.org/site/oauth2/access_token',
        'userinfo_url': 'https://api.bitbucket.org/2.0/user',
        'emails_url': 'https://api.bitbucket.org/2.0/user/emails',
        'scope': 'account email repository',
        'client_id': None,
        'client_secret': None
    }
}

# Variables globales
forge_engine = None
chat_engine = None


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
    try:
        url = app.config['BASEROW_API_URL']
        
        params = {
            'filters__ID_Plateforme__equal': platform_id,
            'filters__Plateforme__equal': platform
        }
        
        response = requests.get(
            url,
            headers=get_baserow_headers(app),
            params=params
        )
        
        if response.status_code == 200:
            data = response.json()
            results = data.get('results', [])
            return results[0] if results else None
        else:
            logger.error(f"Erreur recherche utilisateur: {response.status_code} - {response.text}")
            return None
            
    except Exception as e:
        logger.error(f"Exception recherche utilisateur: {str(e)}")
        return None


def create_or_update_user(app, user_data, platform):
    try:
        existing_user = find_user_by_platform_id(app, platform, user_data.get('platform_id'))
        
        base_url = app.config['BASEROW_API_URL']
        
        baserow_data = {
            'Email': user_data.get('email', ''),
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
        
        if existing_user:
            row_id = existing_user['id']
            update_url = f"{base_url}{row_id}/"
            
            response = requests.put(
                update_url,
                headers=get_baserow_headers(app),
                json=baserow_data
            )
            
            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"Erreur mise à jour Baserow: {response.status_code} - {response.text}")
                return existing_user
        else:
            response = requests.post(
                base_url,
                headers=get_baserow_headers(app),
                json=baserow_data
            )
            
            if response.status_code in [200, 201]:
                return response.json()
            else:
                logger.error(f"Erreur création Baserow: {response.status_code} - {response.text}")
                return None
                
    except Exception as e:
        logger.error(f"Exception Baserow: {str(e)}")
        return None


def get_user_email(platform, access_token):
    try:
        if platform == 'github':
            emails_response = requests.get(
                OAUTH_CONFIG['github']['emails_url'],
                headers={'Authorization': f'token {access_token}'}
            )
            if emails_response.status_code == 200:
                emails = emails_response.json()
                for email in emails:
                    if email.get('primary') and email.get('verified'):
                        return email.get('email')
                for email in emails:
                    if email.get('verified'):
                        return email.get('email')
                        
        elif platform == 'bitbucket':
            emails_response = requests.get(
                OAUTH_CONFIG['bitbucket']['emails_url'],
                headers={'Authorization': f'Bearer {access_token}'}
            )
            if emails_response.status_code == 200:
                emails = emails_response.json().get('values', [])
                for email in emails:
                    if email.get('is_primary') and email.get('is_confirmed'):
                        return email.get('email')
                        
        return None
        
    except Exception as e:
        logger.error(f"Erreur récupération email {platform}: {str(e)}")
        return None


def get_user_repositories(platform, access_token, username):
    try:
        repositories = []
        
        if platform == 'github':
            repos_url = 'https://api.github.com/user/repos'
            headers = {
                'Authorization': f'token {access_token}',
                'Accept': 'application/vnd.github.v3+json'
            }
            params = {
                'sort': 'updated',
                'per_page': 100,
                'affiliation': 'owner,collaborator,organization_member'
            }
            
            response = requests.get(repos_url, headers=headers, params=params)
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
            
            response = requests.get(repos_url, headers=headers, params=params)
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
            
            response = requests.get(repos_url, headers=headers, params=params)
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
    try:
        repositories = []
        
        if platform == 'github':
            repos_url = 'https://api.github.com/user/repos'
            headers = {
                'Authorization': f'token {access_token}',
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
                logger.error(f"Erreur API GitHub: {response.status_code} - {response.text}")
                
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
                logger.error(f"Erreur API GitLab: {response.status_code} - {response.text}")
                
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
                logger.error(f"Erreur API Bitbucket: {response.status_code} - {response.text}")
        
        return repositories
        
    except requests.exceptions.Timeout:
        logger.error(f"Timeout lors de l'appel API {platform}")
        return []
    except requests.exceptions.RequestException as e:
        logger.error(f"Erreur réseau pour {platform}: {str(e)}")
        return []
    except Exception as e:
        logger.error(f"Exception inattendue dans get_user_repos {platform}: {str(e)}")
        return []


# ==================== FONCTIONS CHAT BASEROW ====================

def save_chat_message(app, user_id: str, conversation_id: str, role: str, content: str, files_data: str = ''):
    """Sauvegarde un message dans Baserow - Table chat_messages"""
    try:
        base_url = "https://api.baserow.io/api/database/rows/table/"
        chat_table_id = app.config.get('BASEROW_CHAT_TABLE_ID', '928131')
        chat_table_url = f"{base_url}{chat_table_id}/"
        
        # S'assurer que le contenu est une chaîne valide
        if content is None:
            content = ''
        
        message_data = {
            'user_id': str(user_id),
            'conversation_id': str(conversation_id),
            'role': role,
            'content': str(content),
            'files_data': str(files_data) if files_data else '',
            'timestamp': datetime.utcnow().isoformat()
        }
        
        logger.info(f"Saving message to Baserow: conv={conversation_id}, role={role}, content_len={len(content)}")
        
        response = requests.post(
            chat_table_url,
            headers=get_baserow_headers(app),
            json=message_data,
            timeout=30
        )
        
        if response.status_code not in [200, 201]:
            logger.error(f"Erreur sauvegarde message: {response.status_code} - {response.text}")
            return None
        
        saved_msg = response.json()
        logger.info(f"Message sauvegardé avec succès: id={saved_msg.get('id')}, conv={conversation_id}, role={role}")
        return saved_msg
        
    except Exception as e:
        logger.error(f"Exception sauvegarde message: {str(e)}")
        return None


def get_conversation_history(app, user_id: str, conversation_id: str, limit: int = 100):
    """Récupère l'historique complet d'une conversation depuis Baserow"""
    try:
        base_url = "https://api.baserow.io/api/database/rows/table/"
        chat_table_id = app.config.get('BASEROW_CHAT_TABLE_ID', '928131')
        chat_table_url = f"{base_url}{chat_table_id}/"
        
        params = {
            'user_id__equal': str(user_id),
            'conversation_id__equal': str(conversation_id),
            'size': limit
        }
        
        logger.info(f"Fetching conversation history: user={user_id}, conv={conversation_id}")
        
        response = requests.get(
            chat_table_url,
            headers=get_baserow_headers(app),
            params=params,
            timeout=30
        )
        
        if response.status_code == 200:
            data = response.json()
            messages = data.get('results', [])
            # Trier par timestamp croissant pour avoir l'ordre chronologique
            messages.sort(key=lambda x: x.get('timestamp', ''))
            logger.info(f"Récupéré {len(messages)} messages pour conversation {conversation_id}")
            return messages
        else:
            logger.error(f"Erreur récupération historique: {response.status_code} - {response.text}")
            return []
            
    except Exception as e:
        logger.error(f"Exception récupération historique: {str(e)}")
        return []


def get_conversation_messages_for_ai(app, user_id: str, conversation_id: str, limit: int = 50):
    """Récupère l'historique formaté pour l'IA (liste de messages user/assistant)"""
    messages = get_conversation_history(app, user_id, conversation_id, limit)
    
    formatted_messages = []
    for msg in messages:
        role = msg.get('role', 'user')
        content = msg.get('content', '')
        if content:  # Ne pas inclure les messages vides
            formatted_messages.append({
                'role': role,
                'content': content
            })
    
    logger.info(f"Formatted {len(formatted_messages)} messages for AI context")
    return formatted_messages


def get_user_conversations(app, user_id: str, limit: int = 50):
    """Récupère la liste des conversations d'un utilisateur avec titres"""
    try:
        base_url = "https://api.baserow.io/api/database/rows/table/"
        chat_table_id = app.config.get('BASEROW_CHAT_TABLE_ID', '928131')
        chat_table_url = f"{base_url}{chat_table_id}/"
        
        params = {
            'user_id__equal': str(user_id),
            'size': 1000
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
                    # Chercher le premier message utilisateur pour le titre
                    title = "Nouvelle conversation"
                    if msg.get('role') == 'user' and msg.get('content'):
                        content = msg.get('content', '')
                        title = content[:40] if len(content) > 40 else content
                        if len(content) > 40:
                            title += '...'
                    
                    conversations[conv_id] = {
                        'id': conv_id,
                        'title': title,
                        'last_message': msg.get('content', '')[:50] if msg.get('content') else '',
                        'message_count': 1,
                        'updated_at': msg.get('timestamp', datetime.utcnow().isoformat())
                    }
                elif conv_id in conversations:
                    conversations[conv_id]['message_count'] += 1
                    # Mettre à jour updated_at avec le message le plus récent
                    msg_time = msg.get('timestamp', '')
                    if msg_time and msg_time > conversations[conv_id]['updated_at']:
                        conversations[conv_id]['updated_at'] = msg_time
                        # Mettre à jour le titre avec le dernier message utilisateur
                        if msg.get('role') == 'user' and msg.get('content'):
                            content = msg.get('content', '')
                            conversations[conv_id]['title'] = content[:40] if len(content) > 40 else content
                            if len(content) > 40:
                                conversations[conv_id]['title'] += '...'
            
            # Trier par updated_at décroissant
            conv_list = list(conversations.values())
            conv_list.sort(key=lambda x: x.get('updated_at', ''), reverse=True)
            result = conv_list[:limit]
            logger.info(f"Récupéré {len(result)} conversations pour user {user_id}")
            return result
        else:
            logger.error(f"Erreur récupération conversations: {response.status_code} - {response.text}")
            return []
            
    except Exception as e:
        logger.error(f"Exception récupération conversations: {str(e)}")
        return []


def delete_conversation(app, user_id: str, conversation_id: str):
    """Supprime une conversation et tous ses messages"""
    try:
        base_url = "https://api.baserow.io/api/database/rows/table/"
        chat_table_id = app.config.get('BASEROW_CHAT_TABLE_ID', '928131')
        chat_table_url = f"{base_url}{chat_table_id}/"
        
        params = {
            'user_id__equal': str(user_id),
            'conversation_id__equal': str(conversation_id)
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
            
            deleted_count = 0
            for msg in messages:
                msg_id = msg.get('id')
                if msg_id:
                    delete_url = f"{chat_table_url}{msg_id}/"
                    del_response = requests.delete(delete_url, headers=get_baserow_headers(app), timeout=30)
                    if del_response.status_code in [200, 204]:
                        deleted_count += 1
            
            logger.info(f"Conversation supprimée: {conversation_id}, {deleted_count} messages")
            return True
        else:
            logger.error(f"Erreur suppression conversation: {response.status_code}")
            return False
            
    except Exception as e:
        logger.error(f"Exception suppression conversation: {str(e)}")
        return False


def delete_all_user_conversations(app, user_id: str):
    """Supprime toutes les conversations d'un utilisateur"""
    try:
        base_url = "https://api.baserow.io/api/database/rows/table/"
        chat_table_id = app.config.get('BASEROW_CHAT_TABLE_ID', '928131')
        chat_table_url = f"{base_url}{chat_table_id}/"
        
        params = {'user_id__equal': str(user_id)}
        
        response = requests.get(
            chat_table_url,
            headers=get_baserow_headers(app),
            params=params,
            timeout=30
        )
        
        if response.status_code == 200:
            data = response.json()
            messages = data.get('results', [])
            
            deleted_count = 0
            for msg in messages:
                msg_id = msg.get('id')
                if msg_id:
                    delete_url = f"{chat_table_url}{msg_id}/"
                    del_response = requests.delete(delete_url, headers=get_baserow_headers(app), timeout=30)
                    if del_response.status_code in [200, 204]:
                        deleted_count += 1
            
            logger.info(f"Toutes conversations supprimées pour user {user_id}, {deleted_count} messages")
            return True
        else:
            logger.error(f"Erreur suppression toutes conversations: {response.status_code}")
            return False
            
    except Exception as e:
        logger.error(f"Exception suppression toutes conversations: {str(e)}")
        return False


def update_conversation_title(app, user_id: str, conversation_id: str, new_title: str):
    """Met à jour le titre d'une conversation (utilise le premier message)"""
    try:
        # Récupérer le premier message de la conversation
        messages = get_conversation_history(app, user_id, conversation_id, limit=1)
        if messages and messages[0].get('role') == 'user':
            # Le titre est géré par le frontend, pas besoin de stocker séparément
            logger.info(f"Title update requested for {conversation_id}: {new_title}")
            return True
        return False
    except Exception as e:
        logger.error(f"Exception mise à jour titre: {str(e)}")
        return False


def init_routes(app):
    """Initialise toutes les routes de l'application"""
    global forge_engine, chat_engine
    
    # Initialisation des moteurs avec OpenRouter
    deepseek_api_key = app.config.get('DEEPSEEK_API_KEY')
    if deepseek_api_key:
        forge_engine = ForgeEngine(deepseek_api_key)
        chat_engine = ChatEngine(deepseek_api_key)
        logger.info("Moteurs de forge et chat initialisés avec OpenRouter")
    else:
        logger.warning("Clé API DeepSeek manquante - fonctionnalités de forge et chat désactivées")
    
    # Configuration OAuth
    OAUTH_CONFIG['github']['client_id'] = app.config['GITHUB_CLIENT_ID']
    OAUTH_CONFIG['github']['client_secret'] = app.config['GITHUB_CLIENT_SECRET']
    OAUTH_CONFIG['gitlab']['client_id'] = app.config['GITLAB_CLIENT_ID']
    OAUTH_CONFIG['gitlab']['client_secret'] = app.config['GITLAB_CLIENT_SECRET']
    OAUTH_CONFIG['bitbucket']['client_id'] = app.config['BITBUCKET_CLIENT_ID']
    OAUTH_CONFIG['bitbucket']['client_secret'] = app.config['BITBUCKET_CLIENT_SECRET']
    
    # Routes publiques
    @app.route('/')
    def index():
        return render_template('index.html')
    
    @app.route('/terme')
    def terme():
        return render_template('terme.html')
    
    @app.route('/privacy')
    def privacy():
        return render_template('privacy.html')
    
    @app.route('/notice')
    def notice():
        return render_template('notice.html')
    
    @app.route('/about')
    def about():
        return render_template('about.html')
    
    @app.route('/pricing')
    def pricing():
        return render_template('pricing.html')
    
    @app.route('/connect')
    def connect():
        return render_template('conect.html')
    
    # Routes OAuth
    @app.route('/auth/<platform>')
    def oauth_login(platform):
        if platform not in OAUTH_CONFIG:
            abort(404)
        
        state = generate_state_token()
        session['oauth_state'] = state
        
        config = OAUTH_CONFIG[platform]
        redirect_uri = f"{app.config['OAUTH_REDIRECT_BASE']}/auth/{platform}/callback"
        
        params = {
            'client_id': config['client_id'],
            'redirect_uri': redirect_uri,
            'scope': config['scope'],
            'state': state,
            'response_type': 'code'
        }
        
        if platform == 'bitbucket':
            params['response_type'] = 'code'
        
        auth_url = f"{config['authorize_url']}?{urlencode(params)}"
        
        logger.info(f"Redirection OAuth {platform}: {auth_url}")
        return redirect(auth_url)
    
    @app.route('/auth/<platform>/callback')
    def oauth_callback(platform):
        if platform not in OAUTH_CONFIG:
            abort(404)
        
        code = request.args.get('code')
        state = request.args.get('state')
        error = request.args.get('error')
        
        if error:
            logger.error(f"Erreur OAuth {platform}: {error}")
            return redirect(url_for('connect', error=error))
        
        if not code:
            logger.error(f"Pas de code OAuth pour {platform}")
            return redirect(url_for('connect', error='no_code'))
        
        if not validate_state_token(state):
            logger.error(f"État OAuth invalide pour {platform}")
            return redirect(url_for('connect', error='invalid_state'))
        
        try:
            config = OAUTH_CONFIG[platform]
            redirect_uri = f"{app.config['OAUTH_REDIRECT_BASE']}/auth/{platform}/callback"
            
            token_data = {
                'client_id': config['client_id'],
                'client_secret': config['client_secret'],
                'code': code,
                'redirect_uri': redirect_uri,
                'grant_type': 'authorization_code'
            }
            
            headers = {'Accept': 'application/json'}
            
            if platform == 'bitbucket':
                token_response = requests.post(
                    config['token_url'],
                    data=token_data,
                    headers=headers,
                    auth=(config['client_id'], config['client_secret'])
                )
            else:
                token_response = requests.post(
                    config['token_url'],
                    data=token_data,
                    headers=headers
                )
            
            if token_response.status_code != 200:
                logger.error(f"Erreur récupération token {platform}: {token_response.text}")
                return redirect(url_for('connect', error='token_error'))
            
            token_json = token_response.json()
            access_token = token_json.get('access_token')
            refresh_token = token_json.get('refresh_token')
            
            if not access_token:
                logger.error(f"Pas de token d'accès pour {platform}")
                return redirect(url_for('connect', error='no_token'))
            
            if platform == 'bitbucket':
                user_response = requests.get(
                    config['userinfo_url'],
                    headers={'Authorization': f'Bearer {access_token}'}
                )
            else:
                user_response = requests.get(
                    config['userinfo_url'],
                    headers={'Authorization': f'token {access_token}'}
                )
            
            if user_response.status_code != 200:
                logger.error(f"Erreur récupération user {platform}: {user_response.text}")
                return redirect(url_for('connect', error='userinfo_error'))
            
            user_info = user_response.json()
            
            user_data = {}
            
            if platform == 'github':
                user_data = {
                    'platform_id': str(user_info.get('id')),
                    'username': user_info.get('login'),
                    'name': user_info.get('name'),
                    'avatar_url': user_info.get('avatar_url'),
                    'profile_url': user_info.get('html_url'),
                    'access_token': access_token,
                    'refresh_token': refresh_token
                }
                user_data['email'] = get_user_email(platform, access_token)
                
            elif platform == 'gitlab':
                user_data = {
                    'platform_id': str(user_info.get('id')),
                    'username': user_info.get('username'),
                    'name': user_info.get('name'),
                    'email': user_info.get('email'),
                    'avatar_url': user_info.get('avatar_url'),
                    'profile_url': user_info.get('web_url'),
                    'access_token': access_token,
                    'refresh_token': refresh_token
                }
                
            elif platform == 'bitbucket':
                user_data = {
                    'platform_id': user_info.get('uuid'),
                    'username': user_info.get('username'),
                    'name': user_info.get('display_name'),
                    'avatar_url': user_info.get('links', {}).get('avatar', {}).get('href'),
                    'profile_url': user_info.get('links', {}).get('html', {}).get('href'),
                    'access_token': access_token,
                    'refresh_token': refresh_token
                }
                user_data['email'] = get_user_email(platform, access_token)
            
            baserow_user = create_or_update_user(app, user_data, platform)
            
            if baserow_user:
                session['user_id'] = baserow_user.get('id')
                session['user_email'] = user_data.get('email')
                session['user_name'] = user_data.get('name', user_data.get('username'))
                session['user_platform'] = platform
                session['user_avatar'] = user_data.get('avatar_url')
                session['access_token'] = access_token
                session['logged_in'] = True
                session.permanent = True
                
                logger.info(f"Connexion réussie: {user_data.get('email')} via {platform}")
                
                return redirect(app.config['DASHBOARD_URL'])
            else:
                logger.error(f"Erreur sauvegarde Baserow pour {platform}")
                return redirect(url_for('connect', error='database_error'))
                
        except Exception as e:
            logger.error(f"Exception OAuth {platform}: {str(e)}")
            return redirect(url_for('connect', error='server_error'))
    
    @app.route('/auth/logout')
    def logout():
        session.clear()
        return redirect(url_for('index'))
    
    # Routes protégées
    @app.route('/dashboard')
    @login_required
    def dashboard():
        user_info = {
            'email': session.get('user_email'),
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar'),
            'username': session.get('username')
        }
        
        access_token = session.get('access_token')
        platform = session.get('user_platform')
        
        repos = []
        if access_token and platform:
            repos = get_user_repos(platform, access_token, limit=6)
            logger.info(f"Dépôts récupérés pour {user_info.get('email')}: {len(repos)} projets")
        else:
            logger.warning(f"Token ou plateforme manquant pour {user_info.get('email')}")
        
        stats = {
            'total': len(repos),
            'public': len([r for r in repos if not r.get('private', True)]),
            'private': len([r for r in repos if r.get('private', False)]),
            'languages': {}
        }
        
        for repo in repos:
            lang = repo.get('language', 'N/A')
            if lang not in stats['languages']:
                stats['languages'][lang] = 0
            stats['languages'][lang] += 1
        
        return render_template(
            'dashboard.html', 
            user=user_info,
            repos=repos,
            stats=stats
        )
    
    @app.route('/mindus_forge')
    @login_required
    def mindus_forge():
        return render_template('mindus_forge.html')
    
    @app.route('/mindus_forge/<conversation_id>')
    @login_required
    def mindus_forge_conversation(conversation_id):
        """Route pour charger une conversation spécifique"""
        return render_template('mindus_forge.html')
    
    @app.route('/all_project')
    @login_required
    def all_project():
        try:
            user_info = {
                'email': session.get('user_email'),
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username')
            }
            
            baserow_url = app.config['BASEROW_API_URL']
            headers = {'Authorization': f"Token {app.config['BASEROW_TOKEN']}"}
            
            params = {
                'filters__Email__equal': user_info['email'],
                'filters__Plateforme__equal': user_info['platform']
            }
            
            response = requests.get(baserow_url, headers=headers, params=params)
            access_token = None
            
            if response.status_code == 200:
                data = response.json()
                results = data.get('results', [])
                if results:
                    access_token = results[0].get('Access_Token')
            
            if access_token:
                repositories = get_user_repositories(
                    user_info['platform'], 
                    access_token,
                    user_info.get('username')
                )
            else:
                repositories = []
                logger.warning(f"Token non trouvé pour {user_info['email']}")
            
            stats = {
                'total': len(repositories),
                'public': len([r for r in repositories if not r.get('private', True)]),
                'private': len([r for r in repositories if r.get('private', False)]),
                'languages': {}
            }
            
            for repo in repositories:
                lang = repo.get('language', 'N/A')
                if lang not in stats['languages']:
                    stats['languages'][lang] = 0
                stats['languages'][lang] += 1
            
            return render_template(
                'all_project.html', 
                user=user_info,
                repositories=repositories,
                stats=stats
            )
            
        except Exception as e:
            logger.error(f"Erreur dans all_project: {str(e)}")
            return render_template('all_project.html', user=user_info, repositories=[], stats={'total': 0, 'public': 0, 'private': 0, 'languages': {}})
    
    @app.route('/api-keys')
    @login_required
    def api_keys():
        user_info = {
            'email': session.get('user_email'),
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar')
        }
        return render_template('api_keys.html', user=user_info)
    
    @app.route('/documentation')
    @login_required
    def documentation():
        user_info = {
            'email': session.get('user_email'),
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar')
        }
        return render_template('documentation.html', user=user_info)
    
    @app.route('/api-docs')
    @login_required
    def api_docs():
        user_info = {
            'email': session.get('user_email'),
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar')
        }
        return render_template('api_docs.html', user=user_info)
    
    @app.route('/api/session-status')
    def session_status():
        return jsonify({
            'logged_in': session.get('logged_in', False),
            'user': {
                'email': session.get('user_email'),
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar')
            } if session.get('logged_in') else None
        })
    
    # ==================== API CHAT ====================
    
    @app.route('/api/gemini/chat/message', methods=['POST'])
    @login_required
    def chat_message():
        """Envoie un message avec historique complet pour contexte IA"""
        if not chat_engine:
            return jsonify({'success': False, 'error': 'Moteur de chat non disponible'}), 503
        
        try:
            data = request.get_json()
            prompt = data.get('prompt', '')
            conversation_id = data.get('conversation_id')
            
            if not prompt:
                return jsonify({'success': False, 'error': 'Message vide'}), 400
            
            if not conversation_id:
                conversation_id = str(uuid.uuid4())
            
            user_id = str(session.get('user_id'))
            
            # 1. Sauvegarder le message utilisateur d'abord
            user_msg_saved = save_chat_message(app, user_id, conversation_id, 'user', prompt, '')
            if not user_msg_saved:
                logger.error("Échec de la sauvegarde du message utilisateur")
                return jsonify({'success': False, 'error': 'Échec de sauvegarde du message'}), 500
            
            # 2. Récupérer l'historique COMPLET de la conversation pour le contexte IA
            ai_history = get_conversation_messages_for_ai(app, user_id, conversation_id, limit=50)
            logger.info(f"Contexte IA: {len(ai_history)} messages pour conversation {conversation_id}")
            
            # 3. Appeler l'API IA avec l'historique complet
            result = chat_engine.send_message(prompt, ai_history)
            
            if result.get('success'):
                ai_response = result.get('response', '')
                
                # 4. Sauvegarder la réponse de l'IA
                ai_msg_saved = save_chat_message(app, user_id, conversation_id, 'assistant', ai_response, '')
                if not ai_msg_saved:
                    logger.warning("Échec de la sauvegarde de la réponse IA")
                
                return jsonify({
                    'success': True,
                    'response': ai_response,
                    'conversation_id': conversation_id,
                    'provider': 'deepseek',
                    'message_saved': ai_msg_saved is not None
                })
            else:
                return jsonify({
                    'success': False,
                    'error': result.get('error', 'Erreur IA')
                }), 500
                
        except Exception as e:
            logger.error(f"Erreur chat_message: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/message/stream', methods=['POST'])
    @login_required
    def chat_message_stream():
        """Route pour le streaming des messages IA avec mémoire complète"""
        if not chat_engine:
            return jsonify({'success': False, 'error': 'Moteur de chat non disponible'}), 503
        
        try:
            data = request.get_json()
            prompt = data.get('prompt', '')
            conversation_id = data.get('conversation_id')
            
            if not prompt:
                return jsonify({'success': False, 'error': 'Message vide'}), 400
            
            if not conversation_id:
                conversation_id = str(uuid.uuid4())
            
            user_id = str(session.get('user_id'))
            
            # 1. Sauvegarder le message utilisateur immédiatement
            user_msg_saved = save_chat_message(app, user_id, conversation_id, 'user', prompt, '')
            if not user_msg_saved:
                logger.error("Échec de la sauvegarde du message utilisateur pour stream")
                # Continue quand même, mais log l'erreur
            
            # 2. Récupérer l'historique complet pour le contexte
            ai_history = get_conversation_messages_for_ai(app, user_id, conversation_id, limit=50)
            logger.info(f"Stream - Contexte IA: {len(ai_history)} messages")
            
            def generate():
                full_response = ""
                try:
                    # Streaming avec l'historique complet
                    for chunk in chat_engine.stream_message_realtime(prompt, ai_history):
                        if chunk:
                            full_response += chunk
                            yield f"data: {json.dumps({'chunk': chunk, 'conversation_id': conversation_id})}\n\n"
                    
                    # 3. Sauvegarder la réponse complète après le stream
                    if full_response:
                        saved = save_chat_message(app, user_id, conversation_id, 'assistant', full_response, '')
                        logger.info(f"Réponse IA sauvegardée: {saved is not None}, longueur: {len(full_response)}")
                    
                    yield f"data: {json.dumps({'done': True, 'conversation_id': conversation_id})}\n\n"
                    
                except Exception as e:
                    logger.error(f"Erreur dans le stream: {str(e)}")
                    yield f"data: {json.dumps({'error': str(e)})}\n\n"
            
            return Response(
                stream_with_context(generate()),
                mimetype='text/event-stream',
                headers={
                    'Cache-Control': 'no-cache',
                    'X-Accel-Buffering': 'no'
                }
            )
                
        except Exception as e:
            logger.error(f"Erreur chat_message_stream: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/message_with_files', methods=['POST'])
    @login_required
    def chat_message_with_files():
        if not chat_engine:
            return jsonify({'success': False, 'error': 'Moteur de chat non disponible'}), 503
        
        try:
            prompt = request.form.get('prompt', '')
            conversation_id = request.form.get('conversation_id')
            files = request.files.getlist('files')
            
            if not prompt and not files:
                return jsonify({'success': False, 'error': 'Aucun message ou fichier'}), 400
            
            if not conversation_id:
                conversation_id = str(uuid.uuid4())
            
            user_id = str(session.get('user_id'))
            
            files_data = []
            files_content = []
            for file in files:
                if file and file.filename:
                    content = file.read().decode('utf-8', errors='ignore')
                    files_data.append({
                        'name': file.filename,
                        'type': file.content_type,
                        'size': len(content)
                    })
                    files_content.append({
                        'name': file.filename,
                        'content': content,
                        'type': file.content_type
                    })
            
            # Sauvegarder le message utilisateur avec fichiers
            save_chat_message(app, user_id, conversation_id, 'user', prompt, json.dumps(files_data))
            
            # Récupérer l'historique complet pour le contexte
            ai_history = get_conversation_messages_for_ai(app, user_id, conversation_id, limit=50)
            
            result = chat_engine.send_message(prompt, ai_history, files_content)
            
            if result.get('success'):
                ai_response = result.get('response', '')
                save_chat_message(app, user_id, conversation_id, 'assistant', ai_response, '')
                
                return jsonify({
                    'success': True,
                    'response': ai_response,
                    'conversation_id': conversation_id,
                    'provider': 'deepseek'
                })
            else:
                return jsonify({'success': False, 'error': result.get('error', 'Erreur IA')}), 500
                
        except Exception as e:
            logger.error(f"Erreur chat_message_with_files: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/history/<conversation_id>')
    @login_required
    def chat_history(conversation_id):
        """Récupère l'historique complet d'une conversation"""
        try:
            user_id = str(session.get('user_id'))
            messages = get_conversation_history(app, user_id, conversation_id, limit=100)
            
            formatted_messages = []
            for msg in messages:
                formatted_messages.append({
                    'type': msg.get('role'),
                    'content': msg.get('content', ''),
                    'files': json.loads(msg.get('files_data', '[]')) if msg.get('files_data') else [],
                    'timestamp': msg.get('timestamp')
                })
            
            return jsonify({
                'success': True,
                'history': formatted_messages,
                'conversation_id': conversation_id,
                'message_count': len(formatted_messages)
            })
            
        except Exception as e:
            logger.error(f"Erreur chat_history: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/conversations')
    @login_required
    def chat_conversations():
        """Récupère toutes les conversations de l'utilisateur"""
        try:
            user_id = str(session.get('user_id'))
            conversations = get_user_conversations(app, user_id, limit=50)
            
            return jsonify({
                'success': True,
                'conversations': conversations
            })
            
        except Exception as e:
            logger.error(f"Erreur chat_conversations: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/conversation/<conversation_id>')
    @login_required
    def chat_conversation_details(conversation_id):
        """Récupère les détails d'une conversation spécifique"""
        try:
            user_id = str(session.get('user_id'))
            messages = get_conversation_history(app, user_id, conversation_id, limit=1)
            
            if messages:
                return jsonify({
                    'success': True,
                    'conversation': {
                        'id': conversation_id,
                        'title': messages[0].get('content', 'Nouvelle conversation')[:50],
                        'created_at': messages[0].get('timestamp'),
                        'message_count': len(get_conversation_history(app, user_id, conversation_id))
                    }
                })
            else:
                return jsonify({
                    'success': False,
                    'error': 'Conversation non trouvée'
                }), 404
            
        except Exception as e:
            logger.error(f"Erreur chat_conversation_details: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/save', methods=['POST'])
    @login_required
    def chat_save():
        try:
            data = request.get_json()
            conversation_id = data.get('conversation_id')
            prompt = data.get('prompt', '')
            ai_response = data.get('ai_response', '')
            
            if not conversation_id:
                return jsonify({'success': False, 'error': 'ID conversation manquant'}), 400
            
            user_id = str(session.get('user_id'))
            
            save_chat_message(app, user_id, conversation_id, 'user', prompt, '')
            save_chat_message(app, user_id, conversation_id, 'assistant', ai_response, '')
            
            return jsonify({'success': True})
            
        except Exception as e:
            logger.error(f"Erreur chat_save: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/list')
    @login_required
    def chat_list():
        try:
            user_id = str(session.get('user_id'))
            conversations = get_user_conversations(app, user_id, limit=50)
            
            return jsonify({
                'success': True,
                'chats': conversations
            })
            
        except Exception as e:
            logger.error(f"Erreur chat_list: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/delete/<conversation_id>', methods=['DELETE'])
    @login_required
    def chat_delete(conversation_id):
        try:
            user_id = str(session.get('user_id'))
            success = delete_conversation(app, user_id, conversation_id)
            
            if success:
                return jsonify({'success': True})
            else:
                return jsonify({'success': False, 'error': 'Erreur suppression'}), 500
                
        except Exception as e:
            logger.error(f"Erreur chat_delete: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/delete_all', methods=['DELETE'])
    @login_required
    def chat_delete_all():
        try:
            user_id = str(session.get('user_id'))
            success = delete_all_user_conversations(app, user_id)
            
            if success:
                return jsonify({'success': True})
            else:
                return jsonify({'success': False, 'error': 'Erreur suppression'}), 500
                
        except Exception as e:
            logger.error(f"Erreur chat_delete_all: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/rename', methods=['POST'])
    @login_required
    def chat_rename():
        try:
            data = request.get_json()
            conversation_id = data.get('conversation_id')
            new_title = data.get('new_title', '')
            
            if not conversation_id or not new_title:
                return jsonify({'success': False, 'error': 'Paramètres manquants'}), 400
            
            user_id = str(session.get('user_id'))
            success = update_conversation_title(app, user_id, conversation_id, new_title)
            
            return jsonify({'success': success})
            
        except Exception as e:
            logger.error(f"Erreur chat_rename: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== API FORGE ====================
    
    @app.route('/api/forge/execute', methods=['POST'])
    @login_required
    def forge_execute():
        if not forge_engine:
            return jsonify({
                'success': False,
                'error': 'Moteur de forge non disponible - Clé API DeepSeek manquante'
            }), 503
        
        try:
            data = request.get_json()
            
            required_fields = ['prompt', 'platform', 'repository']
            for field in required_fields:
                if field not in data:
                    return jsonify({
                        'success': False,
                        'error': f'Champ manquant : {field}'
                    }), 400
            
            prompt = data['prompt']
            platform = data['platform']
            repository = data['repository']
            branch = data.get('branch', 'main')
            project_context = data.get('project_context')
            commit_message = data.get('commit_message')
            
            if platform not in ['github', 'gitlab', 'bitbucket']:
                return jsonify({
                    'success': False,
                    'error': f'Plateforme non supportée : {platform}'
                }), 400
            
            access_token = session.get('access_token')
            if not access_token:
                return jsonify({
                    'success': False,
                    'error': 'Utilisateur non authentifié'
                }), 401
            
            repo_identifier = {}
            if platform == 'github':
                repo_identifier = {
                    'owner': repository.get('owner'),
                    'repo': repository.get('repo')
                }
            elif platform == 'gitlab':
                repo_identifier = {
                    'project_id': repository.get('project_id') or f"{repository.get('owner')}/{repository.get('repo')}"
                }
            elif platform == 'bitbucket':
                repo_identifier = {
                    'workspace': repository.get('workspace'),
                    'repo_slug': repository.get('repo_slug')
                }
            
            required_identifiers = {
                'github': ['owner', 'repo'],
                'gitlab': ['project_id'],
                'bitbucket': ['workspace', 'repo_slug']
            }
            
            for req in required_identifiers[platform]:
                if req not in repo_identifier or not repo_identifier[req]:
                    return jsonify({
                        'success': False,
                        'error': f'Identifiant manquant pour {platform} : {req}'
                    }), 400
            
            result = forge_engine.execute_forge(
                user_prompt=prompt,
                platform=platform,
                access_token=access_token,
                repo_identifier=repo_identifier,
                project_context=project_context,
                branch=branch,
                commit_message=commit_message
            )
            
            if result.get('success'):
                return jsonify(result), 200
            else:
                return jsonify(result), 400
                
        except Exception as e:
            logger.error(f"Erreur dans forge_execute : {str(e)}")
            return jsonify({
                'success': False,
                'error': str(e)
            }), 500
    
    @app.route('/api/forge/repositories')
    @login_required
    def forge_repositories():
        try:
            platform = session.get('user_platform')
            access_token = session.get('access_token')
            
            if not platform or not access_token:
                return jsonify({
                    'success': False,
                    'error': 'Utilisateur non authentifié'
                }), 401
            
            repositories = get_user_repositories(platform, access_token, session.get('user_name'))
            
            formatted_repos = []
            for repo in repositories:
                if platform == 'github':
                    formatted_repos.append({
                        'id': repo['id'],
                        'name': repo['name'],
                        'full_name': repo['full_name'],
                        'default_branch': repo.get('default_branch', 'main'),
                        'private': repo['private'],
                        'url': repo['url']
                    })
                elif platform == 'gitlab':
                    formatted_repos.append({
                        'id': repo['id'],
                        'name': repo['name'],
                        'full_name': repo['full_name'],
                        'default_branch': repo.get('default_branch', 'main'),
                        'private': repo['private'],
                        'url': repo['url']
                    })
                elif platform == 'bitbucket':
                    formatted_repos.append({
                        'id': repo['id'],
                        'name': repo['name'],
                        'full_name': repo['full_name'],
                        'default_branch': repo.get('default_branch', 'main'),
                        'private': repo['private'],
                        'url': repo['url'],
                        'workspace': repo['full_name'].split('/')[0] if '/' in repo['full_name'] else None,
                        'repo_slug': repo['name']
                    })
            
            return jsonify({
                'success': True,
                'platform': platform,
                'repositories': formatted_repos
            }), 200
            
        except Exception as e:
            logger.error(f"Erreur dans forge_repositories : {str(e)}")
            return jsonify({
                'success': False,
                'error': str(e)
            }), 500

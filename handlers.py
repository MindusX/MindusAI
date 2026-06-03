"""
Handlers - Fonctions utilitaires pour l'application MindusForge
Contient la logique métier, les interactions avec PostgreSQL, OAuth, etc.
Version migrée vers PostgreSQL avec gestion des sessions de chat et PAT utilisateurs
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
from models import db, User, ChatMessage, ChatSession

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
github_pat_token = None


def init_engines(deepseek_api_key):
    """Initialise les moteurs de forge et chat."""
    global forge_engine, chat_engine, github_pat_token
    if deepseek_api_key:
        forge_engine = ForgeEngine(deepseek_api_key)
        chat_engine = ChatEngine(deepseek_api_key)
        logger.info("Moteurs de forge et chat initialisés avec OpenRouter")
        
        # Vérifier si le token GitHub PAT est disponible (admin uniquement)
        github_pat_token = os.environ.get('GITHUB_PAT_TOKEN')
        if github_pat_token:
            masked_token = github_pat_token[:10] + "..." if len(github_pat_token) > 10 else "***"
            logger.info(f"✅ Token GitHub PAT chargé (admin uniquement): {masked_token}")
        else:
            logger.info("ℹ️ Aucun token GitHub PAT global - les utilisateurs utiliseront leur propre PAT ou OAuth")
        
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


def get_github_pat_token():
    """Retourne le token GitHub PAT global pour les opérations admin."""
    return github_pat_token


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
    
    logger.info("Configuration OAuth mise à jour")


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
    """Retourne les en-têtes pour les requêtes (conservé pour compatibilité mais non utilisé)."""
    return {
        'Authorization': f"Token {app.config.get('BASEROW_TOKEN', '')}",
        'Content-Type': 'application/json'
    }


def find_user_by_platform_id(app, platform, platform_id):
    """
    Recherche un utilisateur existant dans PostgreSQL par sa plateforme et son ID.
    Retourne un dictionnaire simulant l'ancien format Baserow ou None.
    """
    try:
        user = User.query.filter_by(platform=platform, platform_id=str(platform_id)).first()
        
        if user:
            logger.info(f"Utilisateur trouvé: ID={user.id}, platform_id={platform_id}")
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
                'Date_Creation': user.created_at.isoformat() if user.created_at else None,
                'Derniere_Connexion': user.last_login.isoformat() if user.last_login else None
            }
        
        logger.info(f"Aucun utilisateur trouvé pour platform={platform}, platform_id={platform_id}")
        return None
        
    except Exception as e:
        logger.error(f"Exception recherche utilisateur: {str(e)}")
        return None


def create_or_update_user(app, user_data, platform):
    """
    Crée ou met à jour un utilisateur dans PostgreSQL.
    Retourne un dictionnaire simulant l'ancien format Baserow.
    """
    try:
        platform_id = user_data.get('platform_id')
        
        # Rechercher l'utilisateur existant
        existing_user = User.query.filter_by(platform=platform, platform_id=str(platform_id)).first()
        
        if not existing_user:
            # Création d'un nouvel utilisateur
            new_user = User(
                email=user_data.get('email', ''),
                custom_email=user_data.get('custom_email', ''),
                email_configured=user_data.get('has_custom_email', False),
                name=user_data.get('name', user_data.get('username', '')),
                username=user_data.get('username', ''),
                platform=platform,
                platform_id=str(platform_id),
                avatar_url=user_data.get('avatar_url', ''),
                profile_url=user_data.get('profile_url', ''),
                access_token=user_data.get('access_token', ''),
                refresh_token=user_data.get('refresh_token', ''),
                is_active=True,
                created_at=datetime.utcnow(),
                last_login=datetime.utcnow()
            )
            
            db.session.add(new_user)
            db.session.commit()
            
            logger.info(f"Utilisateur créé avec succès: ID={new_user.id}")
            
            return {
                'id': new_user.id,
                'Email': new_user.email,
                'Custom_Email': new_user.custom_email,
                'Email_Configured': new_user.email_configured,
                'Nom': new_user.name,
                'Pseudo': new_user.username,
                'Plateforme': new_user.platform,
                'ID_Plateforme': new_user.platform_id,
                'Avatar_URL': new_user.avatar_url,
                'Profil_URL': new_user.profile_url,
                'Access_Token': new_user.access_token,
                'Refresh_Token': new_user.refresh_token,
                'Est_Actif': new_user.is_active,
                'Date_Creation': new_user.created_at.isoformat() if new_user.created_at else None,
                'Derniere_Connexion': new_user.last_login.isoformat() if new_user.last_login else None
            }
        else:
            # Mise à jour de l'utilisateur existant
            existing_user.email = user_data.get('email', existing_user.email)
            existing_user.custom_email = user_data.get('custom_email', existing_user.custom_email)
            existing_user.email_configured = user_data.get('has_custom_email', existing_user.email_configured)
            existing_user.name = user_data.get('name', user_data.get('username', existing_user.name))
            existing_user.username = user_data.get('username', existing_user.username)
            existing_user.avatar_url = user_data.get('avatar_url', existing_user.avatar_url)
            existing_user.profile_url = user_data.get('profile_url', existing_user.profile_url)
            existing_user.access_token = user_data.get('access_token', existing_user.access_token)
            existing_user.refresh_token = user_data.get('refresh_token', existing_user.refresh_token)
            existing_user.last_login = datetime.utcnow()
            existing_user.is_active = True
            
            db.session.commit()
            
            logger.info(f"Utilisateur mis à jour avec succès: ID={existing_user.id}")
            
            return {
                'id': existing_user.id,
                'Email': existing_user.email,
                'Custom_Email': existing_user.custom_email,
                'Email_Configured': existing_user.email_configured,
                'Nom': existing_user.name,
                'Pseudo': existing_user.username,
                'Plateforme': existing_user.platform,
                'ID_Plateforme': existing_user.platform_id,
                'Avatar_URL': existing_user.avatar_url,
                'Profil_URL': existing_user.profile_url,
                'Access_Token': existing_user.access_token,
                'Refresh_Token': existing_user.refresh_token,
                'Est_Actif': existing_user.is_active,
                'Date_Creation': existing_user.created_at.isoformat() if existing_user.created_at else None,
                'Derniere_Connexion': existing_user.last_login.isoformat() if existing_user.last_login else None
            }
            
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception create_or_update_user: {str(e)}")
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


# ==================== FONCTIONS POUR LES TOKENS PERSONNELS (PAT) ====================

def save_user_pat_token(user_id: int, platform: str, token: str, scopes: str = '') -> bool:
    """
    Sauvegarde le token personnel d'un utilisateur dans PostgreSQL.
    
    Args:
        user_id: ID de l'utilisateur
        platform: 'github', 'gitlab' ou 'bitbucket'
        token: Le token personnel
        scopes: Les scopes du token (optionnel)
    
    Returns:
        True si succès, False sinon
    """
    try:
        user = User.query.get(user_id)
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé pour sauvegarde PAT")
            return False
        
        now = datetime.utcnow()
        
        if platform == 'github':
            user.github_pat_token = token
            user.github_pat_token_scopes = scopes
            user.github_pat_token_created_at = now
            user.github_pat_token_last_used = None
        elif platform == 'gitlab':
            user.gitlab_pat_token = token
            user.gitlab_pat_token_scopes = scopes
            user.gitlab_pat_token_created_at = now
            user.gitlab_pat_token_last_used = None
        elif platform == 'bitbucket':
            user.bitbucket_pat_token = token
            user.bitbucket_pat_token_scopes = scopes
            user.bitbucket_pat_token_created_at = now
            user.bitbucket_pat_token_last_used = None
        else:
            logger.error(f"Plateforme non supportée: {platform}")
            return False
        
        db.session.commit()
        logger.info(f"✅ PAT {platform} sauvegardé pour user {user_id} (scopes: {scopes or 'non spécifiés'})")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur sauvegarde PAT {platform}: {str(e)}")
        return False


def get_user_pat_token(user_id: int, platform: str) -> str:
    """
    Récupère le token personnel d'un utilisateur depuis PostgreSQL.
    Met également à jour la date de dernier usage.
    
    Args:
        user_id: ID de l'utilisateur
        platform: 'github', 'gitlab' ou 'bitbucket'
    
    Returns:
        Le token ou une chaîne vide si non trouvé
    """
    try:
        user = User.query.get(user_id)
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé pour récupération PAT")
            return ''
        
        token = ''
        if platform == 'github':
            token = user.github_pat_token or ''
            if token:
                user.github_pat_token_last_used = datetime.utcnow()
        elif platform == 'gitlab':
            token = user.gitlab_pat_token or ''
            if token:
                user.gitlab_pat_token_last_used = datetime.utcnow()
        elif platform == 'bitbucket':
            token = user.bitbucket_pat_token or ''
            if token:
                user.bitbucket_pat_token_last_used = datetime.utcnow()
        else:
            logger.error(f"Plateforme non supportée: {platform}")
            return ''
        
        if token:
            db.session.commit()
            logger.info(f"📦 PAT {platform} récupéré pour user {user_id}")
        else:
            logger.info(f"ℹ️ Aucun PAT {platform} trouvé pour user {user_id}")
        
        return token
        
    except Exception as e:
        logger.error(f"Erreur récupération PAT {platform}: {str(e)}")
        return ''


def delete_user_pat_token(user_id: int, platform: str) -> bool:
    """
    Supprime le token personnel d'un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
        platform: 'github', 'gitlab' ou 'bitbucket'
    
    Returns:
        True si succès, False sinon
    """
    try:
        user = User.query.get(user_id)
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé pour suppression PAT")
            return False
        
        if platform == 'github':
            user.github_pat_token = ''
            user.github_pat_token_scopes = ''
            user.github_pat_token_created_at = None
            user.github_pat_token_last_used = None
        elif platform == 'gitlab':
            user.gitlab_pat_token = ''
            user.gitlab_pat_token_scopes = ''
            user.gitlab_pat_token_created_at = None
            user.gitlab_pat_token_last_used = None
        elif platform == 'bitbucket':
            user.bitbucket_pat_token = ''
            user.bitbucket_pat_token_scopes = ''
            user.bitbucket_pat_token_created_at = None
            user.bitbucket_pat_token_last_used = None
        else:
            logger.error(f"Plateforme non supportée: {platform}")
            return False
        
        db.session.commit()
        logger.info(f"🗑️ PAT {platform} supprimé pour user {user_id}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur suppression PAT {platform}: {str(e)}")
        return False


def verify_github_pat_token(token: str) -> tuple:
    """
    Vérifie la validité d'un token GitHub Personal Access Token.
    
    Args:
        token: Le token GitHub PAT à vérifier
    
    Returns:
        tuple: (is_valid, scopes, username_or_error)
        - is_valid: booléen indiquant si le token est valide
        - scopes: les scopes du token (string)
        - username_or_error: nom d'utilisateur si valide, message d'erreur sinon
    """
    try:
        response = requests.get(
            "https://api.github.com/user",
            headers={
                "Authorization": f"token {token}",
                "Accept": "application/vnd.github.v3+json"
            },
            timeout=10
        )
        
        if response.status_code != 200:
            return False, None, f"Token invalide (code {response.status_code})"
        
        user_data = response.json()
        username = user_data.get('login')
        
        # Récupérer les scopes depuis les headers
        scopes = response.headers.get('X-OAuth-Scopes', '')
        
        # Vérifier les scopes requis pour créer des dépôts
        required_scopes = ['repo']
        missing = [s for s in required_scopes if s not in scopes]
        
        if missing:
            return False, scopes, f"Token manque les scopes: {missing}. Scopes actuels: {scopes or 'aucun'}"
        
        logger.info(f"✅ Token GitHub valide pour {username} (scopes: {scopes})")
        return True, scopes, username
        
    except requests.Timeout:
        return False, None, "Timeout - GitHub API ne répond pas"
    except Exception as e:
        return False, None, str(e)


def verify_gitlab_pat_token(token: str) -> tuple:
    """
    Vérifie la validité d'un token GitLab Personal Access Token.
    
    Args:
        token: Le token GitLab PAT à vérifier
    
    Returns:
        tuple: (is_valid, scopes, username_or_error)
    """
    try:
        response = requests.get(
            "https://gitlab.com/api/v4/user",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10
        )
        
        if response.status_code != 200:
            return False, None, f"Token invalide (code {response.status_code})"
        
        user_data = response.json()
        username = user_data.get('username')
        
        # GitLab n'expose pas facilement les scopes, on vérifie via un test d'API
        # Test d'accès aux projets
        test_response = requests.get(
            "https://gitlab.com/api/v4/projects?membership=true&per_page=1",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10
        )
        
        if test_response.status_code == 200:
            scopes = "api,read_repository,write_repository"
            logger.info(f"✅ Token GitLab valide pour {username} (scopes: {scopes})")
            return True, scopes, username
        else:
            return False, "limited", "Token GitLab manque les scopes 'api' ou 'write_repository'"
        
    except requests.Timeout:
        return False, None, "Timeout - GitLab API ne répond pas"
    except Exception as e:
        return False, None, str(e)


def get_user_pat_info(user_id: int, platform: str) -> dict:
    """
    Récupère les informations sur le PAT d'un utilisateur (sans le token lui-même).
    
    Args:
        user_id: ID de l'utilisateur
        platform: 'github', 'gitlab' ou 'bitbucket'
    
    Returns:
        Dictionnaire avec les informations du PAT
    """
    try:
        user = User.query.get(user_id)
        if not user:
            return {'has_token': False}
        
        if platform == 'github':
            return {
                'has_token': bool(user.github_pat_token),
                'scopes': user.github_pat_token_scopes or '',
                'created_at': user.github_pat_token_created_at.isoformat() if user.github_pat_token_created_at else None,
                'last_used': user.github_pat_token_last_used.isoformat() if user.github_pat_token_last_used else None
            }
        elif platform == 'gitlab':
            return {
                'has_token': bool(user.gitlab_pat_token),
                'scopes': user.gitlab_pat_token_scopes or '',
                'created_at': user.gitlab_pat_token_created_at.isoformat() if user.gitlab_pat_token_created_at else None,
                'last_used': user.gitlab_pat_token_last_used.isoformat() if user.gitlab_pat_token_last_used else None
            }
        elif platform == 'bitbucket':
            return {
                'has_token': bool(user.bitbucket_pat_token),
                'scopes': user.bitbucket_pat_token_scopes or '',
                'created_at': user.bitbucket_pat_token_created_at.isoformat() if user.bitbucket_pat_token_created_at else None,
                'last_used': user.bitbucket_pat_token_last_used.isoformat() if user.bitbucket_pat_token_last_used else None
            }
        else:
            return {'has_token': False}
        
    except Exception as e:
        logger.error(f"Erreur récupération info PAT {platform}: {str(e)}")
        return {'has_token': False, 'error': str(e)}


# ==================== FONCTIONS BASEROW PROFIL (migrées vers PostgreSQL) ====================

def get_user_full_profile(app, user_id):
    """
    Récupère le profil complet d'un utilisateur depuis PostgreSQL.
    Retourne un dictionnaire simulant l'ancien format Baserow.
    """
    try:
        user = User.query.get(user_id)
        
        if not user:
            logger.warning(f"Utilisateur non trouvé pour ID: {user_id}")
            return None
        
        logger.info(f"Profil récupéré - Email: {user.email}, Nom: {user.name}")
        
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
            'Temperature': user.temperature,
            'Date_Creation': user.created_at.isoformat() if user.created_at else None,
            'Derniere_Connexion': user.last_login.isoformat() if user.last_login else None
        }
            
    except Exception as e:
        logger.error(f"Exception récupération profil: {str(e)}")
        return None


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


# ==================== FONCTIONS CHAT POSTGRESQL ====================

def save_chat_message(app, user_id: str, conversation_id: str, role: str, content: str, files_data: str = ''):
    """Sauvegarde un message dans PostgreSQL - Table chat_messages avec création automatique de session"""
    try:
        if content is None:
            content = ''
        
        if not content or len(content.strip()) == 0:
            logger.warning(f"Tentative de sauvegarde d'un message vide pour {conversation_id}")
            return None
        
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        
        # Sauvegarder le message
        new_message = ChatMessage(
            user_id=user_id_int,
            conversation_id=str(conversation_id),
            role=role,
            content=str(content),
            files_data=str(files_data) if files_data else '',
            timestamp=datetime.utcnow()
        )
        
        db.session.add(new_message)
        db.session.commit()
        
        # Vérifier si une session existe, sinon en créer une
        existing_session = ChatSession.query.filter_by(
            user_id=user_id_int,
            session_uuid=str(conversation_id)
        ).first()
        
        if not existing_session:
            # Créer un titre temporaire
            title = "Nouvelle conversation"
            if role == 'user':
                title = content[:40] if len(content) > 40 else content
                if len(content) > 40:
                    title += '...'
            
            new_session = ChatSession(
                user_id=user_id_int,
                session_uuid=str(conversation_id),
                title=title,
                is_active=True,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.session.add(new_session)
            db.session.commit()
            logger.info(f"Nouvelle session créée pour conversation {conversation_id}")
        else:
            # Mettre à jour la date de la session
            existing_session.updated_at = datetime.utcnow()
            # Mettre à jour le titre si nécessaire
            if existing_session.title == 'Nouvelle discussion' and role == 'user':
                title = content[:40] if len(content) > 40 else content
                if len(content) > 40:
                    title += '...'
                existing_session.title = title
                db.session.commit()
        
        logger.info(f"Message sauvegardé - conversation: {conversation_id}, role: {role}")
        
        return {
            'id': new_message.id,
            'user_id': new_message.user_id,
            'conversation_id': new_message.conversation_id,
            'role': new_message.role,
            'content': new_message.content,
            'files_data': new_message.files_data,
            'timestamp': new_message.timestamp.isoformat() if new_message.timestamp else None
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception sauvegarde message: {str(e)}")
        return None


def get_conversation_history(app, user_id: str, conversation_id: str, limit: int = 100):
    """Récupère l'historique complet d'une conversation depuis PostgreSQL"""
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        actual_limit = min(limit, 200)
        
        messages = ChatMessage.query.filter_by(
            user_id=user_id_int,
            conversation_id=str(conversation_id)
        ).order_by(ChatMessage.timestamp.asc()).limit(actual_limit).all()
        
        result = []
        for msg in messages:
            result.append({
                'id': msg.id,
                'user_id': msg.user_id,
                'conversation_id': msg.conversation_id,
                'role': msg.role,
                'content': msg.content,
                'files_data': msg.files_data,
                'timestamp': msg.timestamp.isoformat() if msg.timestamp else None
            })
        
        logger.info(f"Historique récupéré: {len(result)} messages pour {conversation_id}")
        return result
            
    except Exception as e:
        logger.error(f"Exception récupération historique: {str(e)}")
        return []


def get_conversation_messages_for_ai(app, user_id: str, conversation_id: str, limit: int = 50):
    """Récupère l'historique formaté pour l'IA avec le bon format"""
    messages = get_conversation_history(app, user_id, conversation_id, limit)
    
    formatted_messages = []
    for msg in messages:
        role = msg.get('role')
        content = msg.get('content', '')
        
        if not role:
            continue
            
        if content and len(str(content).strip()) > 0:
            formatted_messages.append({
                'role': role,
                'content': str(content)
            })
    
    logger.info(f"Messages formatés pour IA: {len(formatted_messages)} messages pour {conversation_id}")
    return formatted_messages


def get_user_conversations(app, user_id: str, limit: int = 50):
    """
    Récupère la liste des conversations d'un utilisateur
    à partir des messages existants dans chat_messages
    """
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        
        logger.info(f"🔍 get_user_conversations appelé pour user_id: {user_id_int}")
        
        from sqlalchemy import func
        
        # Récupérer toutes les conversations uniques depuis chat_messages
        conversations_data = db.session.query(
            ChatMessage.conversation_id,
            func.count(ChatMessage.id).label('message_count'),
            func.min(ChatMessage.timestamp).label('created_at'),
            func.max(ChatMessage.timestamp).label('updated_at')
        ).filter_by(user_id=user_id_int).group_by(ChatMessage.conversation_id).order_by(func.max(ChatMessage.timestamp).desc()).limit(limit).all()
        
        logger.info(f"📊 Conversations trouvées en base: {len(conversations_data)} pour user {user_id_int}")
        
        conversations = []
        for conv_data in conversations_data:
            conv_id = conv_data.conversation_id
            
            # Récupérer le premier message utilisateur pour le titre
            first_user_msg = ChatMessage.query.filter_by(
                user_id=user_id_int,
                conversation_id=conv_id,
                role='user'
            ).order_by(ChatMessage.timestamp.asc()).first()
            
            # Récupérer le dernier message pour l'aperçu
            last_msg = ChatMessage.query.filter_by(
                user_id=user_id_int,
                conversation_id=conv_id
            ).order_by(ChatMessage.timestamp.desc()).first()
            
            # Générer le titre
            title = "Nouvelle conversation"
            if first_user_msg and first_user_msg.content:
                content = first_user_msg.content
                title = content[:40] if len(content) > 40 else content
                if len(content) > 40:
                    title += '...'
            
            # Vérifier si une session existe
            session_obj = ChatSession.query.filter_by(
                user_id=user_id_int,
                session_uuid=conv_id
            ).first()
            
            if not session_obj:
                # Créer une session pour cette conversation
                session_obj = ChatSession(
                    user_id=user_id_int,
                    session_uuid=conv_id,
                    title=title,
                    is_active=True,
                    created_at=conv_data.created_at or datetime.utcnow(),
                    updated_at=conv_data.updated_at or datetime.utcnow()
                )
                db.session.add(session_obj)
                db.session.commit()
                logger.info(f"✅ Nouvelle session créée: {conv_id} - {title}")
            
            # Format du dernier message pour l'affichage
            last_message_preview = ""
            if last_msg and last_msg.content:
                last_message_preview = last_msg.content[:50] if len(last_msg.content) > 50 else last_msg.content
                if len(last_msg.content) > 50:
                    last_message_preview += '...'
            
            conversations.append({
                'id': conv_id,
                'title': session_obj.title if session_obj.title and session_obj.title != 'Nouvelle discussion' else title,
                'last_message': last_message_preview,
                'message_count': conv_data.message_count,
                'updated_at': conv_data.updated_at.isoformat() if conv_data.updated_at else datetime.utcnow().isoformat(),
                'created_at': conv_data.created_at.isoformat() if conv_data.created_at else datetime.utcnow().isoformat()
            })
        
        logger.info(f"📋 {len(conversations)} conversation(s) formatée(s) pour user {user_id_int}")
        return conversations
            
    except Exception as e:
        logger.error(f"❌ Exception récupération conversations: {str(e)}")
        import traceback
        traceback.print_exc()
        return []


def delete_conversation(app, user_id: str, conversation_id: str):
    """Supprime une conversation et tous ses messages"""
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        
        # Supprimer les messages
        deleted_count = ChatMessage.query.filter_by(
            user_id=user_id_int,
            conversation_id=str(conversation_id)
        ).delete()
        
        # Supprimer la session
        ChatSession.query.filter_by(
            user_id=user_id_int,
            session_uuid=str(conversation_id)
        ).delete()
        
        db.session.commit()
        
        logger.info(f"Conversation {conversation_id} supprimée - {deleted_count} messages affectés")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception suppression conversation: {str(e)}")
        return False


def delete_all_user_conversations(app, user_id: str):
    """Supprime toutes les conversations d'un utilisateur"""
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        
        # Supprimer tous les messages
        deleted_messages = ChatMessage.query.filter_by(user_id=user_id_int).delete()
        
        # Supprimer toutes les sessions
        deleted_sessions = ChatSession.query.filter_by(user_id=user_id_int).delete()
        
        db.session.commit()
        
        logger.info(f"Toutes les conversations supprimées pour user {user_id} - {deleted_messages} messages, {deleted_sessions} sessions")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception suppression toutes conversations: {str(e)}")
        return False


def update_conversation_title(app, user_id: str, conversation_id: str, new_title: str):
    """
    Met à jour le titre d'une conversation.
    """
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        
        session_obj = ChatSession.query.filter_by(
            user_id=user_id_int,
            session_uuid=str(conversation_id)
        ).first()
        
        if not session_obj:
            logger.warning(f"Session non trouvée pour mise à jour titre: {conversation_id}")
            return False
        
        session_obj.title = new_title
        db.session.commit()
        
        logger.info(f"Titre mis à jour pour {conversation_id}: {new_title}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception mise à jour titre: {str(e)}")
        return False


# ==================== FONCTIONS DE SYNCHRONISATION ====================

def sync_chat_sessions(app, user_id: int):
    """
    Synchronise les sessions à partir des messages existants.
    """
    try:
        from sqlalchemy import func
        
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        
        # Récupérer toutes les conversations uniques
        conversations = db.session.query(
            ChatMessage.conversation_id,
            func.count(ChatMessage.id).label('count'),
            func.min(ChatMessage.timestamp).label('created'),
            func.max(ChatMessage.timestamp).label('updated')
        ).filter_by(user_id=user_id_int).group_by(ChatMessage.conversation_id).all()
        
        created_count = 0
        for conv in conversations:
            existing = ChatSession.query.filter_by(
                user_id=user_id_int,
                session_uuid=conv.conversation_id
            ).first()
            
            if not existing:
                # Récupérer le premier message pour le titre
                first_msg = ChatMessage.query.filter_by(
                    user_id=user_id_int,
                    conversation_id=conv.conversation_id,
                    role='user'
                ).order_by(ChatMessage.timestamp.asc()).first()
                
                title = "Nouvelle conversation"
                if first_msg and first_msg.content:
                    title = first_msg.content[:40]
                    if len(first_msg.content) > 40:
                        title += '...'
                
                new_session = ChatSession(
                    user_id=user_id_int,
                    session_uuid=conv.conversation_id,
                    title=title,
                    is_active=True,
                    created_at=conv.created or datetime.utcnow(),
                    updated_at=conv.updated or datetime.utcnow()
                )
                db.session.add(new_session)
                created_count += 1
        
        db.session.commit()
        
        logger.info(f"Synchronisation terminée: {created_count} sessions créées pour user {user_id}")
        return created_count
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur synchronisation: {str(e)}")
        return 0


# ==================== FONCTIONS POUR LE SYSTÈME DE NOMMAGE ====================

def test_file_naming_system():
    """Teste le système de nommage intelligent au démarrage."""
    try:
        from file_namer import ContentAnalyzer, FileNameGenerator, PromptEnhancer
        
        logger.info("🔍 Test du système de nommage intelligent...")
        
        # Test 1: Détection de route Flask
        route_content = '''
from flask import Blueprint, request, jsonify

user_bp = Blueprint('user', __name__)

@user_bp.route('/users', methods=['GET'])
def get_users():
    return jsonify({"users": []})
'''
        result1 = FileNameGenerator.generate_filename(route_content, 1)
        logger.info(f"   Test route Flask: {result1['full_path']}")
        
        # Test 2: Détection de modèle
        model_content = '''
from sqlalchemy import Column, Integer, String
from database import Base

class User(Base):
    __tablename__ = 'users'
    id = Column(Integer, primary_key=True)
    name = Column(String(50))
'''
        result2 = FileNameGenerator.generate_filename(model_content, 2)
        logger.info(f"   Test modèle: {result2['full_path']}")
        
        # Test 3: Détection de composant React
        react_content = '''
import React, { useState } from 'react';

const UserProfile = ({ user }) => {
    const [isEditing, setIsEditing] = useState(false);
    return <div>{user.name}</div>;
};

export default UserProfile;
'''
        result3 = FileNameGenerator.generate_filename(react_content, 3)
        logger.info(f"   Test composant React: {result3['full_path']}")
        
        logger.info("✅ Système de nommage intelligent opérationnel")
        return True
        
    except ImportError as e:
        logger.warning(f"⚠️ Système de nommage non disponible: {e}")
        return False
    except Exception as e:
        logger.warning(f"⚠️ Erreur lors du test du système de nommage: {e}")
        return False


# Appeler le test au chargement du module (si possible)
try:
    test_file_naming_system()
except Exception as e:
    logger.debug(f"Test système de nommage différé: {e}")

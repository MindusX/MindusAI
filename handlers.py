"""
Handlers - Fonctions utilitaires pour l'application MindusForge
Contient la logique métier, les interactions avec PostgreSQL, OAuth, etc.
Version migrée vers PostgreSQL avec gestion des sessions de chat, PAT utilisateurs,
et fonctions admin avec CODE D'ACCÈS (variable d'environnement).
AVEC GESTION COMPLÈTE DES ADMINISTRATEURS (SUPER ADMIN + ADMINS AUTORISÉS)
AVEC ANALYSE INTELLIGENTE DE DÉPÔTS GIT (IMPORT SANS CHARGEMENT AUTOMATIQUE)
VERSION AVEC DÉBOGAGE AMÉLIORÉ POUR LES CONVERSATIONS
AVEC GESTION DES DÉPÔTS VIDES (ERREUR 409)
AVEC SYSTÈME DE NOTIFICATIONS COMPLET
AVEC GESTION DES DROITS POUR LES NIVEAUX DE GÉNÉRATION (FAST / PRO / ADVANCED)
AVEC PERSISTANCE DU NIVEAU DE GÉNÉRATION PRÉFÉRÉ DE L'UTILISATEUR
🆕🆕🆕 AJOUT DES FONCTIONS DE PRÉSENCE UTILISATEUR POUR LES APPELS
🆕🆕🆕 AJOUT DES FONCTIONS DE GESTION DES PROFILS PUBLICS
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
from typing import List, Dict, Optional, Any

from forge_engine import ForgeEngine
from chat_engine import ChatEngine, format_conversation_for_ai
from models import db, User, ChatMessage, ChatSession, UserPersonalToken, Subscription, VipCode, AuthorizedAdmin, Notification

# ============================================================
# 🆕 IMPORTS POUR LES PROFILS PUBLICS
# ============================================================
from models import (
    UserProfile, UserSkill, UserExperience, 
    UserEducation, UserRecommendation, UserConnection
)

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
        'scope': 'repo workflow user:email read:user delete_repo',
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
        
        github_pat_token = os.environ.get('GITHUB_PAT_TOKEN')
        if github_pat_token:
            masked_token = github_pat_token[:10] + "..." if len(github_pat_token) > 10 else "***"
            logger.info(f"✅ Token GitHub PAT chargé (admin uniquement): {masked_token}")
        else:
            logger.info("ℹ️ Aucun token GitHub PAT global")
        
        return True
    else:
        logger.warning("Clé API DeepSeek manquante")
        return False


def get_forge_engine():
    return forge_engine


def get_chat_engine():
    return chat_engine


def get_github_pat_token():
    return github_pat_token


def get_oauth_config():
    return OAUTH_CONFIG


def update_oauth_config(app):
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
    return {
        'Authorization': f"Token {app.config.get('BASEROW_TOKEN', '')}",
        'Content-Type': 'application/json'
    }


def find_user_by_platform_id(app, platform, platform_id):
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
        return None
    except Exception as e:
        logger.error(f"Exception recherche utilisateur: {str(e)}")
        return None


def create_or_update_user(app, user_data, platform):
    try:
        platform_id = user_data.get('platform_id')
        existing_user = User.query.filter_by(platform=platform, platform_id=str(platform_id)).first()
        
        if not existing_user:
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
            logger.info(f"Utilisateur créé: ID={new_user.id}")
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
            logger.info(f"Utilisateur mis à jour: ID={existing_user.id}")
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


# ==================== FONCTIONS POUR LES TOKENS PERSONNELS (PAT) - TABLE SEPAREE ====================

def save_user_pat_token(user_id: int, platform: str, token: str, scopes: str = '') -> bool:
    """
    Sauvegarde le token personnel dans la table dédiée.
    Version avec validation des scopes pour GitHub.
    """
    try:
        # Pour GitHub, vérifier les scopes si non fournis ou si 'repo' est manquant
        if platform == 'github' and token:
            # Si les scopes ne sont pas fournis ou semblent vides, on les récupère
            if not scopes or scopes == '':
                try:
                    verify_response = requests.get(
                        "https://api.github.com/user",
                        headers={"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"},
                        timeout=10
                    )
                    scopes = verify_response.headers.get('X-OAuth-Scopes', '')
                    logger.info(f"Scopes GitHub récupérés: {scopes}")
                except Exception as e:
                    logger.warning(f"Impossible de récupérer les scopes GitHub: {e}")
            
            # Vérifier la présence du scope 'repo'
            scopes_list = [s.strip().lower() for s in scopes.split(',') if s.strip()]
            has_repo_scope = 'repo' in scopes_list
            
            if not has_repo_scope:
                logger.warning(f"⚠️ Token GitHub sans scope 'repo' pour user {user_id}. Scopes: {scopes_list}")
                # On sauvegarde quand même mais on logue l'avertissement
                # Le frontend affichera un avertissement à l'utilisateur
        
        existing = UserPersonalToken.query.filter_by(
            user_id=user_id, platform=platform
        ).first()
        
        if existing:
            existing.token = token
            existing.scopes = scopes
            existing.created_at = datetime.utcnow()
            existing.last_used = None
        else:
            new_token = UserPersonalToken(
                user_id=user_id,
                platform=platform,
                token=token,
                scopes=scopes,
                created_at=datetime.utcnow()
            )
            db.session.add(new_token)
        
        db.session.commit()
        logger.info(f"✅ PAT {platform} sauvegardé pour user {user_id} (scopes: {scopes[:100] if scopes else 'none'})")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur save_user_pat_token: {e}")
        return False


def get_user_pat_token(user_id: int, platform: str) -> str:
    """Récupère le token personnel depuis la table dédiée."""
    try:
        token_record = UserPersonalToken.query.filter_by(
            user_id=user_id, platform=platform
        ).first()
        
        if token_record and token_record.token:
            token_record.last_used = datetime.utcnow()
            db.session.commit()
            return token_record.token
        return ''
    except Exception as e:
        logger.error(f"Erreur get_user_pat_token: {e}")
        return ''


def delete_user_pat_token(user_id: int, platform: str) -> bool:
    """Supprime le token personnel."""
    try:
        token_record = UserPersonalToken.query.filter_by(
            user_id=user_id, platform=platform
        ).first()
        
        if token_record:
            db.session.delete(token_record)
            db.session.commit()
            logger.info(f"🗑️ PAT {platform} supprimé pour user {user_id}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur delete_user_pat_token: {e}")
        return False


def get_user_pat_info(user_id: int, platform: str) -> dict:
    """Récupère les informations sur le PAT (sans le token)."""
    try:
        token_record = UserPersonalToken.query.filter_by(
            user_id=user_id, platform=platform
        ).first()
        
        if token_record and token_record.token:
            return {
                'has_token': True,
                'scopes': token_record.scopes or '',
                'created_at': token_record.created_at.isoformat() if token_record.created_at else None,
                'last_used': token_record.last_used.isoformat() if token_record.last_used else None
            }
        return {'has_token': False}
    except Exception as e:
        logger.error(f"Erreur get_user_pat_info: {e}")
        return {'has_token': False, 'error': str(e)}


def verify_github_pat_token(token: str) -> tuple:
    """
    Vérifie la validité d'un token GitHub PAT.
    Retourne (is_valid, scopes, username_or_error)
    """
    try:
        # Premier appel pour obtenir l'utilisateur et les scopes
        response = requests.get(
            "https://api.github.com/user",
            headers={"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"},
            timeout=10
        )
        
        if response.status_code != 200:
            return False, None, f"Token invalide (code {response.status_code})"
        
        user_data = response.json()
        username = user_data.get('login')
        
        # Récupérer les scopes depuis l'en-tête
        scopes_header = response.headers.get('X-OAuth-Scopes', '')
        scopes_list = [s.strip().lower() for s in scopes_header.split(',') if s.strip()]
        
        logger.info(f"Scopes GitHub détectés pour {username}: {scopes_list}")
        
        # Vérification stricte du scope 'repo'
        has_repo_scope = 'repo' in scopes_list
        has_public_repo_scope = 'public_repo' in scopes_list
        
        if not has_repo_scope and not has_public_repo_scope:
            return False, scopes_header, f"Token invalide: scope 'repo' ou 'public_repo' requis. Scopes actuels: {scopes_header or 'aucun'}"
        
        # Test supplémentaire: vérifier la création de dépôt (optionnel mais recommandé)
        try:
            test_response = requests.post(
                "https://api.github.com/user/repos",
                headers={"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"},
                json={"name": f"test-perm-{username}", "private": True},
                timeout=10
            )
            
            if test_response.status_code == 403:
                error_detail = test_response.json().get('message', '')
                if 'Resource not accessible' in error_detail:
                    return False, scopes_header, f"Token sans permission de créer un dépôt. Vérifiez que le scope 'repo' est coché. Scopes actuels: {scopes_header}"
            
            # Si le test échoue avec 422 (dépôt existe déjà), c'est bon signe
            if test_response.status_code == 422:
                logger.info(f"Test création dépôt: le dépôt existe déjà (c'est bon)")
                
        except Exception as test_err:
            logger.warning(f"Erreur lors du test de création de dépôt: {test_err}")
        
        logger.info(f"✅ Token GitHub valide pour {username} (scopes: {scopes_header})")
        return True, scopes_header, username
        
    except Exception as e:
        logger.error(f"Erreur vérification token GitHub: {e}")
        return False, None, str(e)


def verify_gitlab_pat_token(token: str) -> tuple:
    """Vérifie la validité d'un token GitLab PAT."""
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
        
        test_response = requests.get(
            "https://gitlab.com/api/v4/projects?membership=true&per_page=1",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10
        )
        
        if test_response.status_code == 200:
            scopes = "api,read_repository,write_repository"
            return True, scopes, username
        else:
            return False, "limited", "Token GitLab manque les scopes 'api' ou 'write_repository'"
    except Exception as e:
        return False, None, str(e)


def verify_bitbucket_pat_token(token: str) -> tuple:
    """Vérifie la validité d'un token Bitbucket App Password."""
    try:
        response = requests.get(
            "https://api.bitbucket.org/2.0/user",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10
        )
        if response.status_code != 200:
            return False, None, f"Token invalide (code {response.status_code})"
        
        user_data = response.json()
        username = user_data.get('username')
        
        test_response = requests.get(
            "https://api.bitbucket.org/2.0/repositories?pagelen=1",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10
        )
        
        if test_response.status_code == 200:
            scopes = "account,email,repository,write"
            return True, scopes, username
        else:
            return False, "limited", "Token Bitbucket manque les scopes 'repository' ou 'write'"
    except Exception as e:
        return False, None, str(e)


# ============================================================
# FONCTIONS POUR LA GESTION DES NIVEAUX DE GÉNÉRATION
# ============================================================

def is_paid_user(user_id: int) -> bool:
    """
    Vérifie si un utilisateur a un plan payant (inclut VIP).
    Un plan est payant s'il n'est pas 'free_tier'.
    Les plans VIP (vip_solo, vip_pro, vip_enterprise) sont inclus.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        True si l'utilisateur a un plan payant, False sinon
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if not subscription:
            logger.debug(f"ℹ️ Aucun abonnement trouvé pour user {user_id}")
            return False
        
        is_paid = subscription.plan_type != 'free_tier'
        if is_paid:
            logger.info(f"💰 User {user_id} a un plan payant: {subscription.plan_type}")
        else:
            logger.debug(f"💰 User {user_id} est sur le plan gratuit")
        
        return is_paid
    except Exception as e:
        logger.error(f"Erreur is_paid_user pour user {user_id}: {e}")
        return False


def get_user_plan_type(user_id: int) -> str:
    """
    Récupère le type de plan de l'utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Le type de plan ('free_tier', 'solo_web', 'pro_web', 'api_dev', 'api_scale', 'vip_*')
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if not subscription:
            return 'free_tier'
        return subscription.plan_type
    except Exception as e:
        logger.error(f"Erreur get_user_plan_type pour user {user_id}: {e}")
        return 'free_tier'


def can_use_generation_level(user_id: int, level: str) -> bool:
    """
    Vérifie si un utilisateur peut utiliser un niveau de génération donné.
    
    Niveaux disponibles:
        - 'fast': Toujours autorisé (gratuit)
        - 'pro': Nécessite un plan payant (Pro)
        - 'advanced': Nécessite un plan payant (Advanced)
    
    Args:
        user_id: ID de l'utilisateur
        level: Niveau de génération ('fast', 'pro', 'advanced')
    
    Returns:
        True si l'utilisateur peut utiliser ce niveau, False sinon
    """
    if level == 'fast':
        return True
    
    # Pro et Advanced nécessitent un plan payant
    if level in ['pro', 'advanced']:
        return is_paid_user(user_id)
    
    # Niveau inconnu -> refuser par sécurité
    logger.warning(f"⚠️ Niveau de génération inconnu: {level} pour user {user_id}")
    return False


def get_max_allowed_level(user_id: int) -> str:
    """
    Retourne le niveau maximum autorisé pour un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Le niveau maximum autorisé ('fast', 'pro', ou 'advanced')
    """
    if is_paid_user(user_id):
        return 'advanced'  # Les utilisateurs payants ont accès à tout
    return 'fast'  # Les utilisateurs gratuits ont uniquement Fast


def enforce_generation_level(user_id: int, requested_level: str) -> str:
    """
    Applique la politique de niveau de génération.
    Si le niveau demandé n'est pas autorisé, retourne 'fast'.
    
    Args:
        user_id: ID de l'utilisateur
        requested_level: Niveau demandé
    
    Returns:
        Le niveau effectif à utiliser
    """
    if can_use_generation_level(user_id, requested_level):
        return requested_level
    
    # Si le niveau demandé n'est pas autorisé, on rabaisse à 'fast'
    if requested_level != 'fast':
        logger.warning(f"⚠️ Niveau {requested_level} non autorisé pour user {user_id}, rabaissé à 'fast'")
    
    return 'fast'


def has_vip_plan(user_id: int) -> bool:
    """
    Vérifie si un utilisateur a un plan VIP.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        True si l'utilisateur a un plan VIP, False sinon
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if not subscription:
            return False
        return subscription.plan_type.startswith('vip_')
    except Exception as e:
        logger.error(f"Erreur has_vip_plan pour user {user_id}: {e}")
        return False


# ============================================================
# NOUVELLES FONCTIONS POUR LA PERSISTANCE DU NIVEAU DE GÉNÉRATION
# ============================================================

def get_user_generation_level(user_id: int) -> str:
    """
    Récupère le niveau de génération préféré de l'utilisateur depuis la base de données.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Le niveau de génération préféré ('fast', 'pro', ou 'advanced')
    """
    try:
        user = User.query.get(user_id)
        if not user:
            logger.warning(f"⚠️ Utilisateur {user_id} non trouvé pour récupérer le niveau de génération")
            return 'fast'
        
        # Si l'utilisateur a un niveau préféré, vérifier qu'il est toujours autorisé
        if user.preferred_generation_level:
            level = user.preferred_generation_level
            # Vérifier que le niveau est autorisé pour l'utilisateur
            if can_use_generation_level(user_id, level):
                logger.info(f"📌 Niveau préféré chargé pour user {user_id}: {level}")
                return level
            else:
                # Si le niveau n'est plus autorisé, retourner 'fast'
                logger.info(f"ℹ️ Niveau préféré {level} non autorisé pour user {user_id}, retour à 'fast'")
                return 'fast'
        
        # Si aucun niveau préféré, utiliser la logique par défaut
        default_level = 'advanced' if is_paid_user(user_id) else 'fast'
        logger.info(f"📌 Aucun niveau préféré pour user {user_id}, utilisation du niveau par défaut: {default_level}")
        return default_level
        
    except Exception as e:
        logger.error(f"Erreur get_user_generation_level pour user {user_id}: {e}")
        return 'fast'


def set_user_generation_level(user_id: int, level: str) -> bool:
    """
    Sauvegarde le niveau de génération préféré de l'utilisateur en base de données.
    
    Args:
        user_id: ID de l'utilisateur
        level: Niveau à sauvegarder ('fast', 'pro', 'advanced')
    
    Returns:
        True si la sauvegarde a réussi, False sinon
    """
    try:
        # Vérifier que l'utilisateur a le droit d'utiliser ce niveau
        if not can_use_generation_level(user_id, level):
            logger.warning(f"⚠️ User {user_id} n'a pas le droit d'utiliser le niveau {level}")
            return False
        
        user = User.query.get(user_id)
        if not user:
            logger.error(f"❌ Utilisateur {user_id} non trouvé pour sauvegarder le niveau")
            return False
        
        user.preferred_generation_level = level
        db.session.commit()
        logger.info(f"✅ Niveau de génération sauvegardé pour user {user_id}: {level}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur set_user_generation_level pour user {user_id}: {e}")
        return False


def get_effective_generation_level(user_id: int, requested_level: str = None) -> str:
    """
    Retourne le niveau de génération effectif à utiliser.
    Combine le niveau préféré de l'utilisateur et le niveau demandé.
    
    Args:
        user_id: ID de l'utilisateur
        requested_level: Niveau demandé (optionnel)
    
    Returns:
        Le niveau effectif à utiliser
    """
    # Si un niveau est demandé, l'utiliser s'il est autorisé
    if requested_level and can_use_generation_level(user_id, requested_level):
        return requested_level
    
    # Sinon, utiliser le niveau préféré
    preferred = get_user_generation_level(user_id)
    if can_use_generation_level(user_id, preferred):
        return preferred
    
    # En dernier recours, utiliser 'fast'
    return 'fast'


# ==================== FONCTIONS BASEROW PROFIL ====================

def get_user_full_profile(app, user_id):
    try:
        user = User.query.get(user_id)
        if not user:
            return None
        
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
            'preferred_generation_level': user.preferred_generation_level,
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
    try:
        if content is None:
            content = ''
        if not content or len(content.strip()) == 0:
            return None
        
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        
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
        
        existing_session = ChatSession.query.filter_by(
            user_id=user_id_int, session_uuid=str(conversation_id)
        ).first()
        
        if not existing_session:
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
            logger.info(f"✅ Nouvelle session chat créée: {conversation_id} pour user {user_id_int}")
        else:
            existing_session.updated_at = datetime.utcnow()
            if existing_session.title == 'Nouvelle discussion' and role == 'user':
                title = content[:40] if len(content) > 40 else content
                if len(content) > 40:
                    title += '...'
                existing_session.title = title
                db.session.commit()
                logger.info(f"🔄 Titre mis à jour pour session {conversation_id}: {title}")
        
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
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        actual_limit = min(limit, 200)
        
        messages = ChatMessage.query.filter_by(
            user_id=user_id_int, conversation_id=str(conversation_id)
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
        return result
    except Exception as e:
        logger.error(f"Exception récupération historique: {str(e)}")
        return []


def get_conversation_messages_for_ai(app, user_id: str, conversation_id: str, limit: int = 50):
    messages = get_conversation_history(app, user_id, conversation_id, limit)
    formatted_messages = []
    for msg in messages:
        role = msg.get('role')
        content = msg.get('content', '')
        if role and content and len(str(content).strip()) > 0:
            formatted_messages.append({'role': role, 'content': str(content)})
    return formatted_messages


def get_user_conversations(app, user_id: str, limit: int = 50):
    """
    Récupère la liste des conversations d'un utilisateur.
    Version CORRIGÉE avec logs de debug améliorés.
    """
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        
        logger.info(f"🔍 [DEBUG] get_user_conversations appelé pour user_id: {user_id_int}")
        
        # Vérifier d'abord combien de messages existent pour cet utilisateur
        total_messages = ChatMessage.query.filter_by(user_id=user_id_int).count()
        logger.info(f"📊 [DEBUG] Total messages trouvés pour user {user_id_int}: {total_messages}")
        
        if total_messages == 0:
            logger.info(f"ℹ️ [DEBUG] Aucun message trouvé pour user {user_id_int}")
            return []
        
        from sqlalchemy import func, text
        
        # Requête SQL directe pour récupérer les conversations uniques
        sql_query = text("""
            SELECT 
                conversation_id,
                COUNT(*) as message_count,
                MIN(timestamp) as created_at,
                MAX(timestamp) as updated_at
            FROM chat_messages 
            WHERE user_id = :user_id
            GROUP BY conversation_id
            ORDER BY MAX(timestamp) DESC
            LIMIT :limit
        """)
        
        result = db.session.execute(sql_query, {
            'user_id': user_id_int,
            'limit': limit
        })
        
        conversations_data = result.fetchall()
        
        logger.info(f"📊 [DEBUG] Conversations uniques trouvées: {len(conversations_data)} pour user {user_id_int}")
        
        if not conversations_data:
            logger.info(f"ℹ️ [DEBUG] Aucune conversation groupée trouvée pour user {user_id_int}")
            return []
        
        conversations = []
        for row in conversations_data:
            conv_id = row[0]
            message_count = row[1]
            created_at = row[2]
            updated_at = row[3]
            
            logger.info(f"   [DEBUG] Conversation {conv_id}: {message_count} messages")
            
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
            
            # Vérifier/mettre à jour la session dans chat_sessions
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
                    created_at=created_at or datetime.utcnow(),
                    updated_at=updated_at or datetime.utcnow()
                )
                db.session.add(session_obj)
                db.session.commit()
                logger.info(f"✅ [DEBUG] Nouvelle session créée: {conv_id} - {title}")
            else:
                # Mettre à jour le titre si nécessaire
                if session_obj.title == 'Nouvelle discussion' and title != 'Nouvelle conversation':
                    session_obj.title = title
                    session_obj.updated_at = datetime.utcnow()
                    db.session.commit()
                    logger.info(f"🔄 [DEBUG] Titre mis à jour pour {conv_id}: {title}")
            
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
                'message_count': message_count,
                'updated_at': updated_at.isoformat() if updated_at else datetime.utcnow().isoformat(),
                'created_at': created_at.isoformat() if created_at else datetime.utcnow().isoformat()
            })
        
        logger.info(f"📋 [DEBUG] {len(conversations)} conversation(s) formatée(s) pour user {user_id_int}")
        return conversations
        
    except Exception as e:
        logger.error(f"❌ [DEBUG] Exception dans get_user_conversations: {str(e)}")
        import traceback
        traceback.print_exc()
        return []


def delete_conversation(app, user_id: str, conversation_id: str):
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        deleted_messages = ChatMessage.query.filter_by(user_id=user_id_int, conversation_id=str(conversation_id)).delete()
        deleted_sessions = ChatSession.query.filter_by(user_id=user_id_int, session_uuid=str(conversation_id)).delete()
        db.session.commit()
        logger.info(f"🗑️ Conversation {conversation_id} supprimée pour user {user_id_int} - {deleted_messages} messages supprimés")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception suppression conversation: {str(e)}")
        return False


def delete_all_user_conversations(app, user_id: str):
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        deleted_messages = ChatMessage.query.filter_by(user_id=user_id_int).delete()
        deleted_sessions = ChatSession.query.filter_by(user_id=user_id_int).delete()
        db.session.commit()
        logger.info(f"🗑️ Toutes les conversations supprimées pour user {user_id_int} - {deleted_messages} messages, {deleted_sessions} sessions")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception suppression toutes conversations: {str(e)}")
        return False


def update_conversation_title(app, user_id: str, conversation_id: str, new_title: str):
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        session_obj = ChatSession.query.filter_by(user_id=user_id_int, session_uuid=str(conversation_id)).first()
        if not session_obj:
            return False
        session_obj.title = new_title
        db.session.commit()
        logger.info(f"✏️ Titre mis à jour pour {conversation_id}: {new_title}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception mise à jour titre: {str(e)}")
        return False


def sync_chat_sessions(app, user_id: int):
    try:
        from sqlalchemy import func, text
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        
        # Utiliser SQL direct pour plus de fiabilité
        sql_query = text("""
            SELECT 
                conversation_id,
                MIN(timestamp) as created_at,
                MAX(timestamp) as updated_at
            FROM chat_messages 
            WHERE user_id = :user_id
            GROUP BY conversation_id
        """)
        
        result = db.session.execute(sql_query, {'user_id': user_id_int})
        conversations = result.fetchall()
        
        created_count = 0
        for conv in conversations:
            conv_id = conv[0]
            created_at = conv[1]
            updated_at = conv[2]
            
            existing = ChatSession.query.filter_by(
                user_id=user_id_int, session_uuid=conv_id
            ).first()
            
            if not existing:
                # Récupérer le premier message pour le titre
                first_msg = ChatMessage.query.filter_by(
                    user_id=user_id_int, conversation_id=conv_id, role='user'
                ).order_by(ChatMessage.timestamp.asc()).first()
                
                title = "Nouvelle conversation"
                if first_msg and first_msg.content:
                    title = first_msg.content[:40]
                    if len(first_msg.content) > 40:
                        title += '...'
                
                new_session = ChatSession(
                    user_id=user_id_int,
                    session_uuid=conv_id,
                    title=title,
                    is_active=True,
                    created_at=created_at or datetime.utcnow(),
                    updated_at=updated_at or datetime.utcnow()
                )
                db.session.add(new_session)
                created_count += 1
        
        db.session.commit()
        logger.info(f"🔄 Synchronisation terminée: {created_count} sessions créées pour user {user_id_int}")
        return created_count
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur synchronisation: {str(e)}")
        return 0


# ==================== FONCTIONS POUR LE SYSTÈME DE NOMMAGE ====================

def test_file_naming_system():
    try:
        from file_namer import ContentAnalyzer, FileNameGenerator
        logger.info("✅ Système de nommage intelligent chargé")
        return True
    except ImportError:
        logger.debug("Système de nommage non disponible")
        return False


# ==================== FONCTIONS ADMIN - CODE D'ACCÈS (MISE À JOUR) ====================

def get_admin_access_code() -> str:
    """
    Récupère le code d'accès admin depuis la variable d'environnement.
    """
    return os.environ.get('ADMIN_ACCESS_CODE', '')


def verify_admin_access_code(code: str) -> bool:
    """
    Vérifie si le code d'accès saisi correspond à celui stocké en variable d'environnement.
    """
    if not code or len(code.strip()) == 0:
        return False
    
    admin_code = get_admin_access_code()
    if not admin_code:
        logger.warning("⚠️ ADMIN_ACCESS_CODE non configuré dans les variables d'environnement")
        return False
    
    # Comparaison sécurisée (évite les attaques par timing)
    return secrets.compare_digest(code.strip(), admin_code)


def is_admin_user(user_id: int) -> bool:
    """
    Vérifie si un utilisateur a les droits admin.
    """
    try:
        user = User.query.get(user_id)
        return user is not None and user.is_admin
    except Exception:
        return False


def is_super_admin(user_id: int) -> bool:
    """
    Vérifie si l'utilisateur est le SUPER ADMIN (propriétaire).
    Le Super Admin est défini par la variable d'environnement ADMIN_EMAIL.
    """
    super_admin_email = os.environ.get('ADMIN_EMAIL', '').strip().lower()
    if not super_admin_email:
        return False
    
    try:
        user = User.query.get(user_id)
        if not user:
            return False
        
        user_email = (user.custom_email or user.email or '').strip().lower()
        return user_email == super_admin_email
    except Exception:
        return False


def is_authorized_admin(user_id: int) -> bool:
    """
    Vérifie si l'utilisateur est dans la liste des administrateurs autorisés
    OU si c'est le SUPER ADMIN.
    """
    try:
        # Le Super Admin est toujours autorisé
        if is_super_admin(user_id):
            return True
        
        user = User.query.get(user_id)
        if not user:
            return False
        
        user_email = (user.custom_email or user.email or '').strip().lower()
        
        # Vérifier dans la table authorized_admins
        admin_entry = AuthorizedAdmin.query.filter_by(email=user_email, is_active=True).first()
        
        if admin_entry:
            logger.info(f"✅ Utilisateur {user_id} ({user_email}) est admin autorisé")
            return True
        
        # Vérifier aussi le flag is_admin (pour compatibilité)
        if user.is_admin:
            logger.info(f"✅ Utilisateur {user_id} ({user_email}) est admin via flag is_admin")
            return True
        
        return False
    except Exception as e:
        logger.error(f"Erreur is_authorized_admin: {e}")
        return False


def create_admin_session(user_id: int, timeout_minutes: int = 60) -> bool:
    """
    Crée une session admin (stockée en session Flask).
    ✅ VERSION SIMPLIFIÉE - Plus besoin de mot de passe.
    """
    try:
        session['admin_authenticated'] = True
        session['admin_authenticated_at'] = datetime.utcnow().isoformat()
        
        logger.info(f"✅ Session admin créée pour user {user_id}")
        return True
    except Exception as e:
        logger.error(f"Erreur create_admin_session: {e}")
        return False


def is_admin_session_valid(user_id: int, timeout_minutes: int = 60) -> bool:
    """
    Vérifie si la session admin est valide (non expirée).
    """
    try:
        if not session.get('admin_authenticated'):
            return False
        
        auth_time_str = session.get('admin_authenticated_at')
        if not auth_time_str:
            return False
        
        auth_time = datetime.fromisoformat(auth_time_str)
        elapsed = (datetime.utcnow() - auth_time).total_seconds() / 60
        
        if elapsed > timeout_minutes:
            # Session expirée
            session.pop('admin_authenticated', None)
            session.pop('admin_authenticated_at', None)
            return False
        
        # Vérifier que l'utilisateur est toujours admin
        return is_authorized_admin(user_id)
    except Exception:
        return False


def admin_required(f):
    """
    Décorateur pour les routes admin.
    Vérifie que l'utilisateur est connecté, est admin autorisé,
    et a une session admin valide.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get('user_id')
        
        if not user_id:
            return redirect(url_for('connect'))
        
        # Vérifier que l'utilisateur est un admin autorisé
        if not is_authorized_admin(user_id):
            logger.warning(f"⛔ Accès refusé: user {user_id} n'est pas admin autorisé")
            return redirect(url_for('dashboard'))
        
        # Vérifier la session admin
        if not is_admin_session_valid(user_id):
            return redirect(url_for('admin.admin_login_page'))
        
        return f(*args, **kwargs)
    return decorated_function


def get_admin_users(page: int = 1, per_page: int = 20, search: str = None, plan_filter: str = None) -> dict:
    """
    Récupère la liste des utilisateurs avec pagination et filtres.
    """
    try:
        query = User.query
        
        # Filtre par recherche (email ou nom)
        if search:
            search_term = f"%{search}%"
            query = query.filter(
                db.or_(
                    User.email.ilike(search_term),
                    User.name.ilike(search_term),
                    User.username.ilike(search_term)
                )
            )
        
        # Filtre par plan (via subscription)
        if plan_filter and plan_filter != 'all':
            query = query.join(Subscription, db.outerjoin(Subscription, User.id == Subscription.user_id))
            if plan_filter == 'free':
                query = query.filter(Subscription.id == None)
            elif plan_filter == 'vip':
                query = query.filter(Subscription.plan_type.like('vip_%'))
            else:
                query = query.filter(Subscription.plan_type == plan_filter)
        
        # Pagination
        total = query.count()
        offset = (page - 1) * per_page
        users = query.order_by(User.created_at.desc()).offset(offset).limit(per_page).all()
        
        # Formater les résultats
        results = []
        for user in users:
            subscription = Subscription.query.filter_by(user_id=user.id).first()
            results.append({
                'id': user.id,
                'email': user.custom_email or user.email,
                'name': user.name,
                'username': user.username,
                'platform': user.platform,
                'avatar_url': user.avatar_url,
                'is_active': user.is_active,
                'is_restricted': user.is_restricted,
                'is_admin': user.is_admin,
                'is_super_admin': is_super_admin(user.id),
                'plan_type': subscription.plan_type if subscription else 'free_tier',
                'forge_credits': subscription.forge_credits if subscription else 1,
                'preferred_generation_level': user.preferred_generation_level,
                'created_at': user.created_at.isoformat() if user.created_at else None,
                'last_login': user.last_login.isoformat() if user.last_login else None
            })
        
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        
        return {
            'success': True,
            'users': results,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total': total,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            }
        }
        
    except Exception as e:
        logger.error(f"Erreur get_admin_users: {e}")
        return {'success': False, 'error': str(e), 'users': [], 'pagination': {}}


def update_user_by_admin(user_id: int, data: dict) -> dict:
    """
    Met à jour un utilisateur par l'admin.
    Peut modifier: name, email, is_active, is_restricted, plan_type, forge_credits, is_admin
    """
    try:
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        # Champs de base
        if 'name' in data:
            user.name = data['name']
        if 'email' in data:
            user.custom_email = data['email']
            user.email = data['email']
            user.email_configured = True
        
        # Statut actif
        if 'is_active' in data:
            user.is_active = data['is_active']
        
        # Statut restreint
        if 'is_restricted' in data:
            user.is_restricted = data['is_restricted']
            # Si restreint, désactiver aussi is_active
            if data['is_restricted']:
                user.is_active = False
        
        # Droits admin (seul le SUPER ADMIN peut modifier les droits admin)
        if 'is_admin' in data and data['is_admin'] != user.is_admin:
            current_user_id = session.get('user_id')
            if not is_super_admin(current_user_id):
                logger.warning(f"❌ Tentative de modification des droits admin par un non-super-admin")
                return {'success': False, 'error': 'Seul le Super Administrateur peut modifier les droits admin'}
            
            user.is_admin = data['is_admin']
            if not data['is_admin']:
                # Si on retire les droits admin, on nettoie aussi dans authorized_admins
                admin_entry = AuthorizedAdmin.query.filter_by(user_id=user_id).first()
                if admin_entry:
                    admin_entry.is_active = False
        
        db.session.commit()
        
        # Mise à jour de l'abonnement (plan_type et credits)
        if 'plan_type' in data or 'forge_credits' in data:
            subscription = Subscription.query.filter_by(user_id=user_id).first()
            if not subscription:
                subscription = Subscription(user_id=user_id, plan_type='free_tier', forge_credits=1)
                db.session.add(subscription)
            
            if 'plan_type' in data:
                subscription.plan_type = data['plan_type']
                subscription.plan_status = 'active'
            if 'forge_credits' in data and isinstance(data['forge_credits'], int):
                subscription.forge_credits = data['forge_credits']
            
            db.session.commit()
        
        logger.info(f"✅ Admin a mis à jour user {user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur update_user_by_admin: {e}")
        return {'success': False, 'error': str(e)}


def delete_user_by_admin(user_id: int) -> dict:
    """
    Supprime un utilisateur (hard delete).
    Seul le SUPER ADMIN peut supprimer des utilisateurs.
    """
    try:
        current_user_id = session.get('user_id')
        if not is_super_admin(current_user_id):
            return {'success': False, 'error': 'Seul le Super Administrateur peut supprimer des utilisateurs'}
        
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        # Suppression hard
        db.session.delete(user)
        db.session.commit()
        
        logger.info(f"🗑️ Super Admin a supprimé user {user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur delete_user_by_admin: {e}")
        return {'success': False, 'error': str(e)}


def suspend_user(user_id: int, suspend: bool) -> dict:
    """
    Suspend ou réactive un utilisateur.
    """
    try:
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        user.is_active = not suspend  # suspend=True => is_active=False
        db.session.commit()
        
        status = "suspendu" if suspend else "réactivé"
        logger.info(f"👤 Admin a {status} user {user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur suspend_user: {e}")
        return {'success': False, 'error': str(e)}


def restrict_user(user_id: int, restrict: bool) -> dict:
    """
    Restreint ou dérestreint un utilisateur (blocage complet).
    """
    try:
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        user.is_restricted = restrict
        if restrict:
            user.is_active = False  # Un compte restreint est aussi désactivé
        db.session.commit()
        
        status = "restreint" if restrict else "dérestreint"
        logger.info(f"👤 Admin a {status} user {user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur restrict_user: {e}")
        return {'success': False, 'error': str(e)}


def add_authorized_admin(user_id: int, email: str, added_by: int = None) -> bool:
    """
    Ajoute un utilisateur à la liste des administrateurs autorisés.
    Seul le SUPER ADMIN peut appeler cette fonction.
    """
    try:
        # Vérifier si déjà présent
        existing = AuthorizedAdmin.query.filter_by(user_id=user_id).first()
        if existing:
            if not existing.is_active:
                existing.is_active = True
                db.session.commit()
                return True
            return False
        
        new_admin = AuthorizedAdmin(
            user_id=user_id,
            email=email,
            added_by=added_by,
            is_active=True
        )
        db.session.add(new_admin)
        db.session.commit()
        
        # Mettre à jour le flag is_admin dans la table users
        user = User.query.get(user_id)
        if user:
            user.is_admin = True
            db.session.commit()
        
        logger.info(f"✅ Nouvel admin autorisé ajouté: {email}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur add_authorized_admin: {e}")
        return False


def remove_authorized_admin(admin_id: int) -> bool:
    """
    Supprime un administrateur de la liste (soft delete).
    Seul le SUPER ADMIN peut appeler cette fonction.
    """
    try:
        admin_entry = AuthorizedAdmin.query.get(admin_id)
        if not admin_entry:
            return False
        
        # Empêcher la suppression du SUPER ADMIN
        if is_super_admin(admin_entry.user_id):
            logger.warning(f"❌ Tentative de suppression du SUPER ADMIN")
            return False
        
        admin_entry.is_active = False
        db.session.commit()
        
        # Retirer le flag is_admin dans la table users
        user = User.query.get(admin_entry.user_id)
        if user:
            user.is_admin = False
            db.session.commit()
        
        logger.info(f"🗑️ Admin autorisé supprimé: {admin_entry.email}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur remove_authorized_admin: {e}")
        return False


def remove_authorized_admin_by_email(email: str) -> bool:
    """
    Supprime un administrateur de la liste par son email.
    Seul le SUPER ADMIN peut appeler cette fonction.
    """
    try:
        admin_entry = AuthorizedAdmin.query.filter_by(email=email).first()
        if not admin_entry:
            return False
        
        # Empêcher la suppression du SUPER ADMIN
        if is_super_admin(admin_entry.user_id):
            logger.warning(f"❌ Tentative de suppression du SUPER ADMIN par email")
            return False
        
        admin_entry.is_active = False
        db.session.commit()
        
        # Retirer le flag is_admin dans la table users
        user = User.query.get(admin_entry.user_id)
        if user:
            user.is_admin = False
            db.session.commit()
        
        logger.info(f"🗑️ Admin autorisé supprimé: {email}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur remove_authorized_admin_by_email: {e}")
        return False


def get_authorized_admins() -> list:
    """
    Récupère la liste des administrateurs autorisés.
    """
    try:
        admins = AuthorizedAdmin.query.filter_by(is_active=True).all()
        result = []
        for admin in admins:
            user = User.query.get(admin.user_id)
            result.append({
                'id': admin.id,
                'user_id': admin.user_id,
                'email': admin.email,
                'name': user.name if user else 'Unknown',
                'avatar_url': user.avatar_url if user else None,
                'added_at': admin.added_at.isoformat() if admin.added_at else None,
                'is_super_admin': is_super_admin(admin.user_id)
            })
        return result
    except Exception as e:
        logger.error(f"Erreur get_authorized_admins: {e}")
        return []


def get_admin_stats() -> dict:
    """
    Récupère les statistiques globales pour l'admin dashboard.
    """
    try:
        # Utilisateurs
        total_users = User.query.count()
        active_users = User.query.filter_by(is_active=True).count()
        restricted_users = User.query.filter_by(is_restricted=True).count()
        admin_users = User.query.filter_by(is_admin=True).count()
        
        # Utilisateurs par plateforme
        users_by_platform = {}
        platforms = ['github', 'gitlab', 'bitbucket']
        for platform in platforms:
            count = User.query.filter_by(platform=platform).count()
            users_by_platform[platform] = count
        
        # Abonnements
        total_subscriptions = Subscription.query.count()
        vip_solo = Subscription.query.filter_by(plan_type='vip_solo').count()
        vip_pro = Subscription.query.filter_by(plan_type='vip_pro').count()
        vip_enterprise = Subscription.query.filter_by(plan_type='vip_enterprise').count()
        free_users = total_users - total_subscriptions
        
        # Crédits totaux
        total_credits = db.session.query(db.func.sum(Subscription.forge_credits)).scalar() or 0
        
        # Tâches Forge
        from models import ForgeTask
        total_forge_tasks = ForgeTask.query.count()
        completed_tasks = ForgeTask.query.filter_by(status='completed').count()
        pending_tasks = ForgeTask.query.filter_by(status='pending').count()
        failed_tasks = ForgeTask.query.filter_by(status='failed').count()
        
        # Messages chat
        total_chat_messages = ChatMessage.query.count()
        
        # Codes VIP
        total_vip_codes = VipCode.query.count()
        used_vip_codes = VipCode.query.filter(VipCode.used_count > 0).count()
        
        # Admins autorisés
        authorized_admins_count = AuthorizedAdmin.query.filter_by(is_active=True).count()
        
        return {
            'success': True,
            'users': {
                'total': total_users,
                'active': active_users,
                'restricted': restricted_users,
                'admin': admin_users,
                'by_platform': users_by_platform
            },
            'subscriptions': {
                'total': total_subscriptions,
                'vip_solo': vip_solo,
                'vip_pro': vip_pro,
                'vip_enterprise': vip_enterprise,
                'free': free_users,
                'total_credits': total_credits
            },
            'forge': {
                'total_tasks': total_forge_tasks,
                'completed': completed_tasks,
                'pending': pending_tasks,
                'failed': failed_tasks
            },
            'chat': {
                'total_messages': total_chat_messages
            },
            'vip_codes': {
                'total': total_vip_codes,
                'used': used_vip_codes
            },
            'admins': {
                'authorized': authorized_admins_count
            }
        }
        
    except Exception as e:
        logger.error(f"Erreur get_admin_stats: {e}")
        return {'success': False, 'error': str(e)}


# ==================== FONCTIONS POUR ANALYSE INTELLIGENTE DE DÉPÔTS GIT ====================
# CES FONCTIONS PERMETTENT D'IMPORTER UN DÉPÔT SANS CHARGER TOUT LE CONTENU
# LE CONTENU N'EST CHARGÉ QU'À LA DEMANDE (QUESTION SPÉCIFIQUE OU ÉDITION)

def get_repository_structure(platform: str, access_token: str, repo_full_name: str, branch: str = 'main') -> dict:
    """
    Récupère UNIQUEMENT la structure du dépôt (arborescence, pas le contenu des fichiers).
    Utilisé pour afficher l'explorateur de fichiers.
    Gère les dépôts vides (erreur 409).
    
    Args:
        platform: Plateforme ('github', 'gitlab', 'bitbucket')
        access_token: Token d'accès OAuth ou PAT
        repo_full_name: Nom complet du dépôt (ex: "owner/repo")
        branch: Nom de la branche
    
    Returns:
        Dictionnaire avec la structure du dépôt
    """
    structure = {
        'files': [],
        'directories': set(),
        'total_files': 0,
        'total_size': 0,
        'is_empty': False  # Flag pour indiquer un dépôt vide
    }
    
    try:
        if platform == 'github':
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            # Récupérer les infos du dépôt d'abord pour connaître la branche par défaut
            repo_info_url = f"https://api.github.com/repos/{repo_full_name}"
            repo_info = requests.get(repo_info_url, headers=headers, timeout=10)
            
            if repo_info.status_code == 404:
                logger.warning(f"❌ Dépôt non trouvé: {repo_full_name}")
                return {'success': False, 'error': f"Repository '{repo_full_name}' not found"}
            
            default_branch = 'main'
            if repo_info.status_code == 200:
                default_branch = repo_info.json().get('default_branch', 'main')
                logger.info(f"📁 Branche par défaut du dépôt: {default_branch}")
            
            # Si la branche spécifiée n'est pas la branche par défaut, essayer d'abord avec la branche par défaut
            branches_to_try = [branch, default_branch]
            if branch == default_branch:
                branches_to_try = [branch]
            else:
                branches_to_try = [branch, default_branch]
            
            logger.info(f"🔍 Tentative avec les branches: {branches_to_try}")
            
            for try_branch in branches_to_try:
                url = f"https://api.github.com/repos/{repo_full_name}/git/trees/{try_branch}?recursive=1"
                response = requests.get(url, headers=headers, timeout=30)
                
                # Erreur 409 = dépôt vide ou branche sans commit
                if response.status_code == 409:
                    logger.info(f"📦 Dépôt vide ou branche '{try_branch}' sans commit: {repo_full_name}")
                    structure['is_empty'] = True
                    branch = try_branch
                    return {
                        'success': True, 
                        'structure': structure, 
                        'branch': try_branch,
                        'message': f"Repository is empty (branch: {try_branch})"
                    }
                
                if response.status_code == 200:
                    logger.info(f"✅ Structure récupérée avec la branche: {try_branch}")
                    branch = try_branch
                    break
                else:
                    logger.warning(f"⚠️ Erreur avec la branche {try_branch}: {response.status_code}")
                    continue
            
            # Si toutes les branches ont échoué
            if response.status_code != 200:
                logger.error(f"❌ Erreur GitHub API: {response.status_code}")
                return {'success': False, 'error': f"GitHub API error: {response.status_code}"}
            
            tree_data = response.json()
            for item in tree_data.get('tree', []):
                if item.get('type') == 'blob':
                    file_path = item.get('path')
                    structure['files'].append({
                        'path': file_path,
                        'name': file_path.split('/')[-1],
                        'size': item.get('size', 0),
                        'type': 'file'
                    })
                    structure['total_size'] += item.get('size', 0)
                    
                    # Ajouter les dossiers parents
                    if '/' in file_path:
                        dir_path = '/'.join(file_path.split('/')[:-1])
                        structure['directories'].add(dir_path)
                
                structure['total_files'] += 1
            
            structure['directories'] = sorted(list(structure['directories']))
            logger.info(f"✅ Structure récupérée pour {repo_full_name}: {structure['total_files']} fichiers (branche: {branch})")
            return {'success': True, 'structure': structure, 'branch': branch}
        
        elif platform == 'gitlab':
            headers = {"Authorization": f"Bearer {access_token}"}
            project_id = repo_full_name.replace('/', '%2F')
            
            # Récupérer l'arborescence
            url = f"https://gitlab.com/api/v4/projects/{project_id}/repository/tree"
            params = {'per_page': 100, 'recursive': True, 'ref': branch}
            
            response = requests.get(url, headers=headers, params=params, timeout=30)
            
            if response.status_code == 200:
                items = response.json()
                if not items:
                    structure['is_empty'] = True
                    return {'success': True, 'structure': structure, 'message': 'Repository is empty'}
                
                for item in items:
                    if item.get('type') == 'blob':
                        file_path = item.get('path')
                        structure['files'].append({
                            'path': file_path,
                            'name': file_path.split('/')[-1],
                            'size': item.get('size', 0),
                            'type': 'file'
                        })
                        structure['total_size'] += item.get('size', 0)
                        
                        if '/' in file_path:
                            dir_path = '/'.join(file_path.split('/')[:-1])
                            structure['directories'].add(dir_path)
                    
                    structure['total_files'] += 1
                
                structure['directories'] = sorted(list(structure['directories']))
                return {'success': True, 'structure': structure}
            else:
                return {'success': False, 'error': f"GitLab API error: {response.status_code}"}
        
        elif platform == 'bitbucket':
            headers = {"Authorization": f"Bearer {access_token}"}
            
            def walk_bitbucket_tree(node_path=''):
                tree_url = f"https://api.bitbucket.org/2.0/repositories/{repo_full_name}/src/{branch}/{node_path}"
                try:
                    tree_resp = requests.get(tree_url, headers=headers, timeout=30)
                    if tree_resp.status_code != 200:
                        return
                    
                    tree = tree_resp.json()
                    if not tree.get('values', []):
                        structure['is_empty'] = True
                        return
                    
                    for item in tree.get('values', []):
                        if item.get('type') == 'commit_file' and not item.get('is_submodule', False):
                            file_path = item['path']
                            structure['files'].append({
                                'path': file_path,
                                'name': file_path.split('/')[-1],
                                'size': item.get('size', 0),
                                'type': 'file'
                            })
                            structure['total_size'] += item.get('size', 0)
                            structure['total_files'] += 1
                            
                            if '/' in file_path:
                                dir_path = '/'.join(file_path.split('/')[:-1])
                                structure['directories'].add(dir_path)
                        elif item.get('type') == 'commit_directory':
                            walk_bitbucket_tree(item['path'])
                except Exception as e:
                    logger.error(f"Erreur walk_bitbucket_tree: {e}")
            
            walk_bitbucket_tree()
            structure['directories'] = sorted(list(structure['directories']))
            
            if structure['total_files'] == 0:
                structure['is_empty'] = True
                return {'success': True, 'structure': structure, 'message': 'Repository is empty'}
            
            return {'success': True, 'structure': structure}
        
        else:
            return {'success': False, 'error': f"Platform {platform} not supported"}
        
    except Exception as e:
        logger.error(f"Erreur get_repository_structure: {str(e)}")
        return {'success': False, 'error': str(e)}


def get_single_file_content(platform: str, access_token: str, repo_full_name: str, file_path: str, branch: str = 'main') -> dict:
    """
    Récupère le contenu d'un fichier spécifique du dépôt.
    Utilisé uniquement quand l'utilisateur demande un fichier particulier.
    
    Args:
        platform: Plateforme ('github', 'gitlab', 'bitbucket')
        access_token: Token d'accès OAuth ou PAT
        repo_full_name: Nom complet du dépôt
        file_path: Chemin du fichier dans le dépôt
        branch: Nom de la branche
    
    Returns:
        Dictionnaire avec le contenu du fichier
    """
    try:
        if platform == 'github':
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            url = f"https://api.github.com/repos/{repo_full_name}/contents/{file_path}"
            if branch:
                url += f"?ref={branch}"
            
            response = requests.get(url, headers=headers, timeout=30)
            
            if response.status_code == 200:
                data = response.json()
                if data.get('encoding') == 'base64':
                    import base64
                    content = base64.b64decode(data.get('content', '')).decode('utf-8', errors='ignore')
                else:
                    content = data.get('content', '')
                
                return {
                    'success': True,
                    'path': file_path,
                    'name': file_path.split('/')[-1],
                    'content': content,
                    'size': data.get('size', 0),
                    'encoding': data.get('encoding', 'text')
                }
            else:
                return {'success': False, 'error': f"GitHub API error: {response.status_code}"}
        
        elif platform == 'gitlab':
            headers = {"Authorization": f"Bearer {access_token}"}
            project_id = repo_full_name.replace('/', '%2F')
            encoded_path = file_path.replace('/', '%2F')
            
            url = f"https://gitlab.com/api/v4/projects/{project_id}/repository/files/{encoded_path}/raw"
            params = {'ref': branch}
            
            response = requests.get(url, headers=headers, params=params, timeout=30)
            
            if response.status_code == 200:
                return {
                    'success': True,
                    'path': file_path,
                    'name': file_path.split('/')[-1],
                    'content': response.text,
                    'size': len(response.text)
                }
            else:
                return {'success': False, 'error': f"GitLab API error: {response.status_code}"}
        
        elif platform == 'bitbucket':
            headers = {"Authorization": f"Bearer {access_token}"}
            url = f"https://api.bitbucket.org/2.0/repositories/{repo_full_name}/src/{branch}/{file_path}"
            
            response = requests.get(url, headers=headers, timeout=30)
            
            if response.status_code == 200:
                return {
                    'success': True,
                    'path': file_path,
                    'name': file_path.split('/')[-1],
                    'content': response.text,
                    'size': len(response.text)
                }
            else:
                return {'success': False, 'error': f"Bitbucket API error: {response.status_code}"}
        
        else:
            return {'success': False, 'error': f"Platform {platform} not supported"}
        
    except Exception as e:
        logger.error(f"Erreur get_single_file_content: {str(e)}")
        return {'success': False, 'error': str(e)}


def get_repository_summary(platform: str, access_token: str, repo_full_name: str, branch: str = 'main') -> dict:
    """
    Récupère un résumé du dépôt (statistiques, sans le contenu des fichiers).
    Utilisé pour l'affichage initial après import.
    
    Returns:
        Dictionnaire avec les statistiques du dépôt
    """
    try:
        if platform == 'github':
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            # Récupérer les infos du dépôt
            repo_url = f"https://api.github.com/repos/{repo_full_name}"
            repo_response = requests.get(repo_url, headers=headers, timeout=30)
            
            if repo_response.status_code == 404:
                return {'success': False, 'error': f"Repository '{repo_full_name}' not found"}
            
            if repo_response.status_code != 200:
                return {'success': False, 'error': f"GitHub API error: {repo_response.status_code}"}
            
            repo_data = repo_response.json()
            
            # Récupérer les langages utilisés
            langs_url = f"https://api.github.com/repos/{repo_full_name}/languages"
            langs_response = requests.get(langs_url, headers=headers, timeout=30)
            languages = langs_response.json() if langs_response.status_code == 200 else {}
            
            # Récupérer les contributions
            contributors_url = f"https://api.github.com/repos/{repo_full_name}/contributors?per_page=10"
            contributors_response = requests.get(contributors_url, headers=headers, timeout=30)
            contributors = []
            if contributors_response.status_code == 200:
                for c in contributors_response.json():
                    contributors.append({
                        'login': c.get('login'),
                        'avatar_url': c.get('avatar_url'),
                        'contributions': c.get('contributions')
                    })
            
            return {
                'success': True,
                'summary': {
                    'name': repo_data.get('name'),
                    'full_name': repo_data.get('full_name'),
                    'description': repo_data.get('description'),
                    'private': repo_data.get('private'),
                    'default_branch': repo_data.get('default_branch'),
                    'stars': repo_data.get('stargazers_count', 0),
                    'forks': repo_data.get('forks_count', 0),
                    'open_issues': repo_data.get('open_issues_count', 0),
                    'created_at': repo_data.get('created_at'),
                    'updated_at': repo_data.get('updated_at'),
                    'languages': languages,
                    'top_contributors': contributors,
                    'size_kb': repo_data.get('size', 0),
                    'has_commits': True
                }
            }
        
        elif platform == 'gitlab':
            headers = {"Authorization": f"Bearer {access_token}"}
            project_id = repo_full_name.replace('/', '%2F')
            
            url = f"https://gitlab.com/api/v4/projects/{project_id}"
            response = requests.get(url, headers=headers, timeout=30)
            
            if response.status_code == 404:
                return {'success': False, 'error': f"Repository '{repo_full_name}' not found"}
            
            if response.status_code != 200:
                return {'success': False, 'error': f"GitLab API error: {response.status_code}"}
            
            data = response.json()
            
            return {
                'success': True,
                'summary': {
                    'name': data.get('name'),
                    'full_name': data.get('path_with_namespace'),
                    'description': data.get('description'),
                    'private': data.get('visibility') == 'private',
                    'default_branch': data.get('default_branch'),
                    'stars': data.get('star_count', 0),
                    'forks': data.get('forks_count', 0),
                    'open_issues': data.get('open_issues_count', 0),
                    'created_at': data.get('created_at'),
                    'updated_at': data.get('last_activity_at'),
                    'languages': data.get('primary_language', {}),
                    'size_kb': data.get('statistics', {}).get('repository_size', 0),
                    'has_commits': data.get('last_activity_at') is not None
                }
            }
        
        elif platform == 'bitbucket':
            headers = {"Authorization": f"Bearer {access_token}"}
            url = f"https://api.bitbucket.org/2.0/repositories/{repo_full_name}"
            
            response = requests.get(url, headers=headers, timeout=30)
            
            if response.status_code == 404:
                return {'success': False, 'error': f"Repository '{repo_full_name}' not found"}
            
            if response.status_code != 200:
                return {'success': False, 'error': f"Bitbucket API error: {response.status_code}"}
            
            data = response.json()
            
            return {
                'success': True,
                'summary': {
                    'name': data.get('name'),
                    'full_name': data.get('full_name'),
                    'description': data.get('description'),
                    'private': data.get('is_private', True),
                    'default_branch': data.get('mainbranch', {}).get('name', 'main'),
                    'stars': 0,
                    'forks': 0,
                    'open_issues': 0,
                    'created_at': data.get('created_on'),
                    'updated_at': data.get('updated_on'),
                    'languages': {},
                    'size_kb': data.get('size', 0),
                    'has_commits': True
                }
            }
        
        else:
            return {'success': False, 'error': f"Platform {platform} not supported"}
        
    except Exception as e:
        logger.error(f"Erreur get_repository_summary: {str(e)}")
        return {'success': False, 'error': str(e)}


def get_user_all_repositories(platform: str, access_token: str, username: str = None) -> list:
    """
    Récupère TOUS les dépôts de l'utilisateur (publics ET privés).
    Utilise le PAT personnel si disponible, sinon OAuth.
    Retourne une liste formatée de dépôts.
    """
    repositories = []
    
    try:
        if platform == 'github':
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            # Récupérer tous les dépôts (affiliation=owner permet d'avoir les privés)
            url = "https://api.github.com/user/repos"
            params = {
                'per_page': 100,
                'sort': 'updated',
                'affiliation': 'owner',
                'visibility': 'all'
            }
            
            while url:
                response = requests.get(url, headers=headers, params=params, timeout=30)
                if response.status_code != 200:
                    logger.error(f"Erreur GitHub API: {response.status_code}")
                    break
                
                repos = response.json()
                for repo in repos:
                    repositories.append({
                        'id': repo['id'],
                        'name': repo['name'],
                        'full_name': repo['full_name'],
                        'private': repo['private'],
                        'description': repo.get('description', ''),
                        'default_branch': repo.get('default_branch', 'main'),
                        'url': repo['html_url'],
                        'clone_url': repo['clone_url'],
                        'language': repo.get('language', 'Unknown'),
                        'updated_at': repo.get('updated_at'),
                        'empty': repo.get('size', 0) == 0  # Indique si le dépôt est vide
                    })
                
                # Pagination
                url = response.links.get('next', {}).get('url')
                params = {}
                
        elif platform == 'gitlab':
            headers = {"Authorization": f"Bearer {access_token}"}
            url = "https://gitlab.com/api/v4/projects"
            params = {
                'membership': True,
                'per_page': 100,
                'visibility': 'all',
                'order_by': 'updated_at',
                'sort': 'desc'
            }
            
            while url:
                response = requests.get(url, headers=headers, params=params, timeout=30)
                if response.status_code != 200:
                    logger.error(f"Erreur GitLab API: {response.status_code}")
                    break
                
                projects = response.json()
                for project in projects:
                    repositories.append({
                        'id': project['id'],
                        'name': project['name'],
                        'full_name': project['path_with_namespace'],
                        'private': project.get('visibility') == 'private',
                        'description': project.get('description', ''),
                        'default_branch': project.get('default_branch', 'main'),
                        'url': project['web_url'],
                        'clone_url': project['http_url_to_repo'],
                        'language': project.get('primary_language', 'Unknown'),
                        'updated_at': project.get('last_activity_at'),
                        'empty': project.get('last_activity_at') is None  # Indique si le dépôt est vide
                    })
                
                # Pagination (GitLab utilise en-tête Link)
                next_url = None
                if 'next' in response.links:
                    next_url = response.links['next']['url']
                url = next_url
                params = {}
                
        elif platform == 'bitbucket':
            headers = {"Authorization": f"Bearer {access_token}"}
            url = "https://api.bitbucket.org/2.0/repositories"
            params = {'pagelen': 100, 'role': 'member'}
            
            while url:
                response = requests.get(url, headers=headers, params=params, timeout=30)
                if response.status_code != 200:
                    logger.error(f"Erreur Bitbucket API: {response.status_code}")
                    break
                
                data = response.json()
                for repo in data.get('values', []):
                    workspace = repo.get('workspace', {}).get('slug', '')
                    repositories.append({
                        'id': repo['uuid'],
                        'name': repo['name'],
                        'full_name': f"{workspace}/{repo['slug']}",
                        'private': repo.get('is_private', True),
                        'description': repo.get('description', ''),
                        'default_branch': repo.get('mainbranch', {}).get('name', 'main'),
                        'url': repo['links']['html']['href'],
                        'clone_url': repo['links']['clone'][0]['href'] if repo.get('links', {}).get('clone') else '',
                        'language': repo.get('language', 'Unknown'),
                        'updated_at': repo.get('updated_on'),
                        'empty': repo.get('size', 0) == 0
                    })
                
                # Pagination Bitbucket
                url = data.get('next')
                params = {}
        
        logger.info(f"✅ {len(repositories)} dépôts récupérés depuis {platform}")
        return repositories
        
    except Exception as e:
        logger.error(f"Erreur get_user_all_repositories {platform}: {str(e)}")
        return []


def fetch_repository_contents(platform: str, access_token: str, repo_full_name: str, 
                               branch: str = 'main', path: str = '') -> list:
    """
    Récupère récursivement tous les fichiers d'un dépôt.
    À UTILISER UNIQUEMENT POUR L'ANALYSE COMPLÈTE (quand l'utilisateur le demande explicitement)
    Limite: 500 fichiers max pour éviter l'overload.
    Retourne une liste de dictionnaires avec path, name, content.
    """
    all_files = []
    max_files = 500
    max_file_size = 500000  # 500KB par fichier
    
    try:
        if platform == 'github':
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            url = f"https://api.github.com/repos/{repo_full_name}/contents/{path}"
            if branch:
                url += f"?ref={branch}"
            
            response = requests.get(url, headers=headers, timeout=30)
            if response.status_code != 200:
                logger.error(f"Erreur GitHub contents: {response.status_code}")
                return []
            
            contents = response.json()
            if not isinstance(contents, list):
                contents = [contents]
            
            for item in contents:
                if len(all_files) >= max_files:
                    logger.warning(f"Limite de {max_files} fichiers atteinte")
                    break
                    
                if item['type'] == 'file':
                    # Récupérer le contenu du fichier
                    content = ''
                    if item.get('download_url'):
                        try:
                            file_response = requests.get(item['download_url'], timeout=30)
                            if file_response.status_code == 200:
                                content = file_response.text
                                if len(content) > max_file_size:
                                    content = f"[Fichier trop volumineux: {len(content)} caractères, seulement {max_file_size} caractères affichés]\n" + content[:max_file_size]
                        except Exception as e:
                            content = f"[Erreur de lecture: {str(e)}]"
                    
                    all_files.append({
                        'path': item['path'],
                        'name': item['name'],
                        'size': item.get('size', 0),
                        'type': 'file',
                        'content': content
                    })
                elif item['type'] == 'dir':
                    sub_files = fetch_repository_contents(platform, access_token, repo_full_name, branch, item['path'])
                    all_files.extend(sub_files[:max_files - len(all_files)])
        
        elif platform == 'gitlab':
            headers = {"Authorization": f"Bearer {access_token}"}
            project_id = repo_full_name.replace('/', '%2F')
            url = f"https://gitlab.com/api/v4/projects/{project_id}/repository/tree"
            params = {'per_page': 100, 'recursive': True, 'ref': branch}
            
            response = requests.get(url, headers=headers, params=params, timeout=30)
            if response.status_code != 200:
                logger.error(f"Erreur GitLab tree: {response.status_code}")
                return []
            
            files = response.json()
            for file in files:
                if len(all_files) >= max_files:
                    break
                    
                if file['type'] == 'blob':
                    # Récupérer le contenu
                    file_url = f"https://gitlab.com/api/v4/projects/{project_id}/repository/files/{file['path'].replace('/', '%2F')}/raw"
                    content = ''
                    try:
                        content_response = requests.get(file_url, headers=headers, params={'ref': branch}, timeout=30)
                        if content_response.status_code == 200:
                            content = content_response.text
                            if len(content) > max_file_size:
                                content = f"[Fichier trop volumineux: {len(content)} caractères]\n" + content[:max_file_size]
                    except Exception as e:
                        content = f"[Erreur de lecture: {str(e)}]"
                    
                    all_files.append({
                        'path': file['path'],
                        'name': file['name'],
                        'size': file.get('size', 0),
                        'type': 'file',
                        'content': content
                    })
        
        elif platform == 'bitbucket':
            headers = {"Authorization": f"Bearer {access_token}"}
            
            def walk_bitbucket_tree(node_path=''):
                tree_url = f"https://api.bitbucket.org/2.0/repositories/{repo_full_name}/src/{branch}/{node_path}"
                try:
                    tree_resp = requests.get(tree_url, headers=headers, timeout=30)
                    if tree_resp.status_code != 200:
                        return
                    
                    tree = tree_resp.json()
                    for item in tree.get('values', []):
                        if len(all_files) >= max_files:
                            return
                            
                        if item.get('type') == 'commit_file' and not item.get('is_submodule', False):
                            file_path = item['path']
                            content = ''
                            try:
                                file_resp = requests.get(item['links']['self']['href'], headers=headers, timeout=30)
                                if file_resp.status_code == 200:
                                    content = file_resp.text
                                    if len(content) > max_file_size:
                                        content = f"[Fichier trop volumineux]\n" + content[:max_file_size]
                            except Exception as e:
                                content = f"[Erreur de lecture: {str(e)}]"
                            
                            all_files.append({
                                'path': file_path,
                                'name': file_path.split('/')[-1],
                                'size': item.get('size', 0),
                                'type': 'file',
                                'content': content
                            })
                        elif item.get('type') == 'commit_directory':
                            walk_bitbucket_tree(item['path'])
                except Exception as e:
                    logger.error(f"Erreur walk_bitbucket_tree: {e}")
            
            walk_bitbucket_tree()
        
        logger.info(f"✅ {len(all_files)} fichiers récupérés depuis {repo_full_name}")
        return all_files[:max_files]
        
    except Exception as e:
        logger.error(f"Erreur fetch_repository_contents: {str(e)}")
        return []


def format_repository_for_analysis(repo_name: str, files: list, max_files: int = 50) -> str:
    """
    Formate le contenu du dépôt pour l'analyse IA.
    Limite à 50 fichiers les plus pertinents.
    Retourne un prompt structuré pour l'IA.
    """
    # Prioriser les fichiers importants
    priority_patterns = [
        'README', 'package.json', 'requirements.txt', 'Dockerfile', 
        'docker-compose', 'Makefile', '.env.example', 'config', 
        'main.', 'app.', 'index.', 'server.', 'api.',
        'setup.', 'install.', 'configuration', 'settings'
    ]
    
    priority_files = []
    other_files = []
    
    for f in files:
        is_priority = any(p.lower() in f['path'].lower() for p in priority_patterns)
        if is_priority:
            priority_files.append(f)
        else:
            other_files.append(f)
    
    # Trier par importance (taille décroissante pour les fichiers prioritaires)
    priority_files.sort(key=lambda x: x.get('size', 0), reverse=True)
    other_files.sort(key=lambda x: x.get('size', 0), reverse=True)
    
    # Sélectionner les fichiers
    selected_files = priority_files[:20] + other_files[:max_files - 20]
    
    # Construire le prompt d'analyse
    analysis_prompt = f"""## Analyse du dépôt: {repo_name}

Voici le contenu des fichiers principaux de ce dépôt. Analysez la structure, la stack technique, et expliquez ce que fait ce projet.

### Fichiers trouvés ({len(files)} au total, {len(selected_files)} affichés):

"""
    for f in selected_files:
        # Limiter le contenu affiché à 3000 caractères par fichier
        content_preview = f['content'][:3000] if f['content'] else '[Fichier vide]'
        if len(f['content']) > 3000:
            content_preview += "\n... (contenu tronqué)"
        
        analysis_prompt += f"\n#### 📄 {f['path']}\n```\n{content_preview}\n```\n"
    
    analysis_prompt += """
    
### Questions pour l'analyse:
1. Quel est le type de projet (API, application web, librairie, script, etc.) ?
2. Quelle stack technique est utilisée (langages, frameworks, bases de données) ?
3. Quelle est l'architecture générale ?
4. Quelles sont les principales fonctionnalités ?
5. Comment démarrer/utiliser ce projet ?
6. Points forts et points faibles observés ?

Réponds de manière claire et structurée."""
    
    return analysis_prompt


# ============================================================
# 🆕🆕🆕 FONCTIONS DE PRÉSENCE UTILISATEUR POUR LES APPELS
# ============================================================

def get_user_presence_status(user_id: int) -> str:
    """
    Récupère le statut de présence d'un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        'online', 'away', ou 'offline'
    """
    try:
        user = User.query.get(user_id)
        if not user:
            return 'offline'
        
        # Vérifier si l'utilisateur est actif
        if not user.is_active:
            return 'offline'
        
        # Vérifier la dernière activité (dernière connexion)
        if user.last_login:
            # Si l'utilisateur s'est connecté dans les dernières 5 minutes
            time_diff = (datetime.utcnow() - user.last_login).total_seconds()
            if time_diff < 300:  # 5 minutes
                return 'online'
            elif time_diff < 1800:  # 30 minutes
                return 'away'
        
        return 'offline'
        
    except Exception as e:
        logger.error(f"Erreur get_user_presence_status pour user {user_id}: {e}")
        return 'offline'


def is_user_online(user_id: int) -> bool:
    """
    Vérifie si un utilisateur est actuellement en ligne.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        True si en ligne, False sinon
    """
    return get_user_presence_status(user_id) == 'online'


def update_user_last_activity(user_id: int) -> bool:
    """
    Met à jour la date de dernière activité d'un utilisateur.
    À appeler sur chaque requête d'un utilisateur authentifié.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        True si succès, False sinon
    """
    try:
        user = User.query.get(user_id)
        if not user:
            return False
        
        user.last_login = datetime.utcnow()
        db.session.commit()
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur update_user_last_activity pour user {user_id}: {e}")
        return False


def get_user_presence_batch(user_ids: List[int]) -> Dict[int, str]:
    """
    Récupère les statuts de présence pour plusieurs utilisateurs.
    Utile pour afficher les statuts dans la liste des conversations.
    
    Args:
        user_ids: Liste des IDs d'utilisateurs
    
    Returns:
        Dictionnaire {user_id: status}
    """
    try:
        users = User.query.filter(User.id.in_(user_ids)).all()
        result = {}
        now = datetime.utcnow()
        
        for user in users:
            if not user.is_active:
                result[user.id] = 'offline'
            elif user.last_login:
                time_diff = (now - user.last_login).total_seconds()
                if time_diff < 300:
                    result[user.id] = 'online'
                elif time_diff < 1800:
                    result[user.id] = 'away'
                else:
                    result[user.id] = 'offline'
            else:
                result[user.id] = 'offline'
        
        return result
        
    except Exception as e:
        logger.error(f"Erreur get_user_presence_batch: {e}")
        return {uid: 'offline' for uid in user_ids}


# Test système de nommage
try:
    test_file_naming_system()
except Exception as e:
    logger.debug(f"Test système de nommage différé: {e}")

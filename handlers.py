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
AJOUT DES FONCTIONS DE PRÉSENCE UTILISATEUR POUR LES APPELS
AJOUT DES FONCTIONS DE GESTION DES PROFILS PUBLICS
PHASE 2 : AJOUT DES HELPERS POUR LES QUOTAS AI SITE + CV ANALYSIS
🆕🆕🆕 AJOUT DE L'INTÉGRATION OAUTH INDPNS (ÉCOSYSTÈME)
"""

import os
import requests
import secrets
import logging
import base64
import hashlib
from datetime import datetime, timedelta
from urllib.parse import urlencode
import json
import uuid
from functools import wraps
from flask import session, redirect, url_for, request
from typing import List, Dict, Optional, Any, Tuple

import git_tokens   # jetons Git uniques (Paramètres / Forge / Plugins / OAuth)
from forge_engine import ForgeEngine
from chat_engine import ChatEngine, format_conversation_for_ai

# ============================================================
# CORRECTION: Import de db et des modèles UNIQUEMENT depuis models
# ============================================================
from models import (
    db, User, ChatMessage, ChatSession, UserPersonalToken, 
    Subscription, VipCode, AuthorizedAdmin, Notification,
    # Modèles de profils publics
    UserProfile, UserSkill, UserExperience, 
    UserEducation, UserRecommendation, UserConnection
)

# Configuration du logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ============================================================
# CONFIGURATION OAUTH (GITHUB / GITLAB / BITBUCKET / INDPNS)
# ============================================================
# 🆕 AJOUT : Indpns (OIDC - écosystème Mindus)
# ============================================================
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
        # Bitbucket Cloud : les permissions sont celles cochées sur le CONSUMER (Workspace settings > OAuth consumers) ;
        # le paramètre `scope` de la demande est vérifié mais ignoré, et « write » n'est pas un scope valide
        # (→ invalid_scope : Unknown scope: write). On n'envoie donc aucun scope.
        'scope': '',
        'client_id': None,
        'client_secret': None
    },
    # GOOGLE (OpenID Connect + PKCE) : valeurs complétées par google_auth.apply_config() depuis GOOGLE_*
    'google': {
        'authorize_url': 'https://accounts.google.com/o/oauth2/v2/auth',
        'token_url': 'https://oauth2.googleapis.com/token',
        'userinfo_url': 'https://openidconnect.googleapis.com/v1/userinfo',
        'scope': 'openid email profile',
        'client_id': None,
        'client_secret': None,
        'is_oidc': True,
        'use_pkce': True,
        'id_token_claim': 'sub',
    },
    # 🆕🆕🆕 OAUTH INDPNS (ÉCOSYSTÈME)
    'indpns': {
        'authorize_url': 'https://authprime-uccr.onrender.com/oauth/authorize',
        'token_url': 'https://authprime-uccr.onrender.com/oauth/token',
        'userinfo_url': 'https://authprime-uccr.onrender.com/oauth/userinfo',
        'scope': 'openid profile email offline_access',
        'client_id': None,
        'client_secret': None,
        'is_oidc': True,          # ⭐ Marqueur : utilise OIDC + PKCE
        'use_pkce': True,         # ⭐ Active PKCE (S256)
        'id_token_claim': 'sub',  # ⭐ Claim à utiliser comme platform_id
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
            logger.info(f"Token GitHub PAT chargé (admin uniquement): {masked_token}")
        else:
            logger.info("Aucun token GitHub PAT global")
        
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
    """
    Met à jour OAUTH_CONFIG avec les valeurs de app.config.
    
    🆕 v2 : Ajout du bloc Indpns.
    """
    # GitHub
    OAUTH_CONFIG['github']['client_id'] = app.config.get('GITHUB_CLIENT_ID')
    OAUTH_CONFIG['github']['client_secret'] = app.config.get('GITHUB_CLIENT_SECRET')
    
    # GitLab
    OAUTH_CONFIG['gitlab']['client_id'] = app.config.get('GITLAB_CLIENT_ID')
    OAUTH_CONFIG['gitlab']['client_secret'] = app.config.get('GITLAB_CLIENT_SECRET')
    
    # Bitbucket
    OAUTH_CONFIG['bitbucket']['client_id'] = app.config.get('BITBUCKET_CLIENT_ID')
    OAUTH_CONFIG['bitbucket']['client_secret'] = app.config.get('BITBUCKET_CLIENT_SECRET')
    
    # 🆕🆕🆕 Indpns (OIDC)
    OAUTH_CONFIG['indpns']['client_id'] = app.config.get('INDPNS_CLIENT_ID')
    OAUTH_CONFIG['indpns']['client_secret'] = app.config.get('INDPNS_CLIENT_SECRET')
    
    # URLs Indpns (utilise les valeurs de la config, sinon les défauts)
    if app.config.get('INDPNS_AUTHORIZE_URL'):
        OAUTH_CONFIG['indpns']['authorize_url'] = app.config['INDPNS_AUTHORIZE_URL']
    if app.config.get('INDPNS_TOKEN_URL'):
        OAUTH_CONFIG['indpns']['token_url'] = app.config['INDPNS_TOKEN_URL']
    if app.config.get('INDPNS_USERINFO_URL'):
        OAUTH_CONFIG['indpns']['userinfo_url'] = app.config['INDPNS_USERINFO_URL']
    if app.config.get('INDPNS_SCOPE'):
        OAUTH_CONFIG['indpns']['scope'] = app.config['INDPNS_SCOPE']
    
    # Google (OIDC)
    try:
        import google_auth
        google_auth.apply_config(app, OAUTH_CONFIG)
        if OAUTH_CONFIG['google']['client_id'] and OAUTH_CONFIG['google']['client_secret']:
            logger.info("   🔐 Google : ✅ configuré")
        else:
            logger.warning("   🔐 Google : ❌ NON configuré (GOOGLE_CLIENT_ID ou GOOGLE_CLIENT_SECRET manquant)")
    except Exception as _g_err:
        logger.warning(f"   🔐 Google : configuration ignorée ({_g_err})")

    logger.info("Configuration OAuth mise à jour")
    
    # Log de vérification Indpns
    if OAUTH_CONFIG['indpns']['client_id'] and OAUTH_CONFIG['indpns']['client_secret']:
        masked_id = (
            OAUTH_CONFIG['indpns']['client_id'][:12] + "..."
            if len(OAUTH_CONFIG['indpns']['client_id']) > 12
            else "***"
        )
        logger.info(f"   🔐 Indpns : ✅ configuré (client_id={masked_id})")
        logger.info(f"      Authorize : {OAUTH_CONFIG['indpns']['authorize_url']}")
        logger.info(f"      UserInfo  : {OAUTH_CONFIG['indpns']['userinfo_url']}")
        logger.info(f"      Scope     : {OAUTH_CONFIG['indpns']['scope']}")
    else:
        logger.warning("   🔐 Indpns : ❌ NON configuré (INDPNS_CLIENT_ID ou SECRET manquant)")


def generate_state_token():
    return secrets.token_urlsafe(32)


def validate_state_token(state):
    saved_state = session.pop('oauth_state', None)
    if not saved_state or saved_state != state:
        return False
    return True


# ============================================================
# 🆕🆕🆕 HELPERS PKCE POUR INDPNS (RFC 7636)
# ============================================================

def generate_pkce_pair() -> Tuple[str, str]:
    """
    Génère une paire (code_verifier, code_challenge) PKCE pour Indpns.
    
    Returns:
        Tuple (code_verifier, code_challenge)
    
    Note:
        - code_verifier : 43-128 chars URL-safe, aléatoire
        - code_challenge : SHA256(code_verifier) encodé en base64url sans padding
        - Method : S256 (obligatoire sur Indpns)
    """
    # Génère 32 bytes aléatoires → 43 chars base64url après strip '='
    code_verifier = base64.urlsafe_b64encode(
        secrets.token_bytes(32)
    ).decode('utf-8').rstrip('=')
    
    # SHA256 → base64url sans padding
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode('utf-8')).digest()
    ).decode('utf-8').rstrip('=')
    
    return code_verifier, code_challenge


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
        
        keep_suspended = False
        if existing_user:
            try:    # évalué AVANT de modifier l'utilisateur (la fonction peut valider la session)
                from account_moderation import suspension_for_login
                keep_suspended = suspension_for_login(existing_user) is not None
            except Exception as _e:
                logger.warning(f"Vérification de suspension impossible: {_e}")
        
        if not existing_user:
            # Une adresse e-mail = un seul compte : on REFUSE de créer un second compte avec la même adresse.
            from email_registry import ensure_available
            ensure_available(user_data.get('email'))
            if user_data.get('custom_email'):
                ensure_available(user_data.get('custom_email'))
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
            logger.info(f"Utilisateur créé: ID={new_user.id} (plateforme={platform})")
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
            # Changement d'adresse : accepté seulement si personne d'autre ne l'utilise (sinon on garde l'ancienne,
            # la connexion elle-même reste valable : l'identité du compte est (plateforme, identifiant), pas l'e-mail).
            from email_registry import is_taken, normalize
            new_email = user_data.get('email', existing_user.email)
            if not normalize(new_email):
                new_email = existing_user.email      # e-mail privé chez le fournisseur : on garde l'adresse déjà enregistrée
            if normalize(new_email) and normalize(new_email) != normalize(existing_user.email) and is_taken(new_email, existing_user.id):
                logger.warning(f"⚠️ Adresse déjà utilisée par un autre compte : e-mail inchangé pour user {existing_user.id}")
                new_email = existing_user.email
            new_custom = user_data.get('custom_email', existing_user.custom_email)
            if normalize(new_custom) and normalize(new_custom) != normalize(existing_user.custom_email) and is_taken(new_custom, existing_user.id):
                new_custom = existing_user.custom_email
            existing_user.email = new_email
            existing_user.custom_email = new_custom
            existing_user.email_configured = user_data.get('has_custom_email', existing_user.email_configured)
            existing_user.name = user_data.get('name', user_data.get('username', existing_user.name))
            existing_user.username = user_data.get('username', existing_user.username)
            existing_user.avatar_url = user_data.get('avatar_url', existing_user.avatar_url)
            existing_user.profile_url = user_data.get('profile_url', existing_user.profile_url)
            existing_user.access_token = user_data.get('access_token', existing_user.access_token)
            existing_user.refresh_token = user_data.get('refresh_token', existing_user.refresh_token)
            existing_user.last_login = datetime.utcnow()
            if not keep_suspended:
                existing_user.is_active = True      # un compte suspendu reste suspendu (il verra /suspended)
            db.session.commit()
            logger.info(f"Utilisateur mis à jour: ID={existing_user.id} (plateforme={platform})")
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
        from email_registry import EmailAlreadyUsed
        if isinstance(e, EmailAlreadyUsed):
            logger.warning(f"⛔ Création refusée : adresse e-mail déjà utilisée ({platform})")
            raise
        try:
            from sqlalchemy.exc import IntegrityError
            if isinstance(e, IntegrityError) and 'uq_users_email_lower' in str(e):
                raise EmailAlreadyUsed(user_data.get('email', ''))
        except EmailAlreadyUsed:
            raise
        except Exception:
            pass
        logger.error(f"Exception create_or_update_user: {str(e)}")
        return None


def get_user_email(platform, access_token):
    """
    Récupère l'email de l'utilisateur selon la plateforme.
    
    🆕 v2 : Ajout du cas 'indpns' (via /userinfo OIDC).
    """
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
        
        # 🆕🆕🆕 INDPNS : l'email est directement dans /userinfo
        elif platform == 'indpns':
            try:
                user_response = requests.get(
                    OAUTH_CONFIG['indpns']['userinfo_url'],
                    headers={'Authorization': f'Bearer {access_token}'},
                    timeout=10
                )
                if user_response.status_code == 200:
                    user_data = user_response.json()
                    email = user_data.get('email')
                    if email:
                        logger.info(f"📧 Email Indpns récupéré : {email}")
                        return email
                else:
                    logger.warning(f"⚠️ /userinfo Indpns a retourné {user_response.status_code}")
            except Exception as e:
                logger.error(f"Erreur récupération email Indpns: {e}")
            return None
        
        return None
    except Exception as e:
        logger.error(f"Erreur récupération email {platform}: {str(e)}")
        return None


def get_user_info_from_platform(platform, access_token):
    """
    Récupère les infos utilisateur depuis la plateforme.
    
    🆕 v2 : Ajout du cas 'indpns' (OIDC standard).
    
    Format de retour :
        {
            'platform_id': str,    # ID unique (sub pour OIDC)
            'username': str,
            'name': str,
            'email': str or None,
            'avatar_url': str or None,
            'profile_url': str or None,
        }
    """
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
        
        # ============================================================
        # GITHUB
        # ============================================================
        if platform == 'github':
            email = get_user_email(platform, access_token)
            return {
                'platform_id': str(user_info.get('id')),
                'username': user_info.get('login'),
                'name': user_info.get('name') or user_info.get('login'),
                'avatar_url': user_info.get('avatar_url'),
                'profile_url': user_info.get('html_url'),
                'email': email or user_info.get('email')
            }
        
        # ============================================================
        # GITLAB
        # ============================================================
        elif platform == 'gitlab':
            email = get_user_email(platform, access_token)
            return {
                'platform_id': str(user_info.get('id')),
                'username': user_info.get('username'),
                'name': user_info.get('name') or user_info.get('username'),
                'email': email or user_info.get('email'),
                'avatar_url': user_info.get('avatar_url'),
                'profile_url': user_info.get('web_url')
            }
        
        # ============================================================
        # BITBUCKET
        # ============================================================
        elif platform == 'bitbucket':
            email = get_user_email(platform, access_token)
            return {
                'platform_id': user_info.get('uuid'),
                'username': user_info.get('username'),
                'name': user_info.get('display_name') or user_info.get('username'),
                'email': email,
                'avatar_url': user_info.get('links', {}).get('avatar', {}).get('href'),
                'profile_url': user_info.get('links', {}).get('html', {}).get('href')
            }
        
        # ============================================================
        # 🆕🆕🆕 INDPNS (OIDC standard)
        # ============================================================
        # Réponse attendue :
        # {
        #   "sub": "9",
        #   "email": "user@example.com",
        #   "email_verified": true,
        #   "name": "John Doe",
        #   "preferred_username": "johndoe",
        #   "picture": "https://...",
        #   "locale": "fr",
        #   "zoneinfo": "Europe/Paris"
        # }
        elif platform == 'indpns':
            sub = user_info.get('sub')
            if not sub:
                logger.error("❌ Réponse /userinfo Indpns sans 'sub'")
                return None
            
            email = user_info.get('email')
            preferred_username = user_info.get('preferred_username')
            name = user_info.get('name')
            picture = user_info.get('picture')
            
            # Fallback pour username
            username = (
                preferred_username
                or (email.split('@')[0] if email else None)
                or f"indpns_{sub}"
            )
            
            # Fallback pour name
            display_name = name or username
            
            return {
                'platform_id': str(sub),
                'username': username,
                'name': display_name,
                'email': email,
                'avatar_url': picture,
                'profile_url': None,  # Indpns n'a pas de page publique
            }
        
        logger.warning(f"⚠️ Plateforme non reconnue dans get_user_info_from_platform : {platform}")
        return None
    
    except Exception as e:
        logger.error(f"Exception get_user_info_from_platform {platform}: {str(e)}")
        import traceback
        traceback.print_exc()
        return None


# ==================== FONCTIONS POUR LES TOKENS PERSONNELS (PAT) - TABLE SEPAREE ====================

def save_user_pat_token(user_id: int, platform: str, token: str, scopes: str = '') -> bool:
    """
    Sauvegarde le token personnel dans la table dédiée.
    Version avec validation des scopes pour GitHub.
    """
    try:
        if platform == 'github' and token:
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
            
            scopes_list = [s.strip().lower() for s in scopes.split(',') if s.strip()]
            has_repo_scope = 'repo' in scopes_list
            
            if not has_repo_scope:
                logger.warning(f"Token GitHub sans scope 'repo' pour user {user_id}. Scopes: {scopes_list}")
        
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
        logger.info(f"PAT {platform} sauvegardé pour user {user_id}")

        # 🔗 Le même token devient automatiquement la connexion du plugin (GitHub / GitLab / Bitbucket)
        try:
            import git_tokens
            if git_tokens.is_git_platform(platform) and token:
                git_tokens.sync_token_to_plugin(
                    user_id, platform, token, scopes=scopes or '',
                    account_name=git_tokens.fetch_account_name(platform, token),
                    reactivate=True
                )
        except Exception as sync_err:
            logger.warning(f"Synchronisation Plugins ignorée ({platform}): {sync_err}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur save_user_pat_token: {e}")
        return False


def get_user_pat_token(user_id: int, platform: str) -> str:
    """
    Récupère le token Git de l'utilisateur.
    1) token personnel (Paramètres / Mindus Forge)
    2) à défaut, token de la connexion Plugin (GitHub / GitLab / Bitbucket) — recopié automatiquement
       dans les tokens personnels pour que les deux pages partagent le même token.
    """
    try:
        token_record = UserPersonalToken.query.filter_by(
            user_id=user_id, platform=platform
        ).first()
        
        if token_record and token_record.token:
            token_record.last_used = datetime.utcnow()
            db.session.commit()
            return token_record.token

        # Pas de token personnel : on regarde dans les Plugins
        import git_tokens
        if git_tokens.is_git_platform(platform):
            plugin_token = git_tokens.get_plugin_token(user_id, platform)
            if plugin_token:
                git_tokens.sync_token_to_personal(user_id, platform, plugin_token)
                logger.info(f"🔗 Token {platform} du plugin utilisé pour user {user_id}")
                return plugin_token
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
            logger.info(f"PAT {platform} supprimé pour user {user_id}")

        # 🔗 Supprimé ici = déconnecté dans Plugins (sinon il serait recopié automatiquement)
        try:
            import git_tokens
            if git_tokens.is_git_platform(platform):
                git_tokens.deactivate_plugin(user_id, platform)
        except Exception as sync_err:
            logger.warning(f"Synchronisation Plugins ignorée ({platform}): {sync_err}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur delete_user_pat_token: {e}")
        return False


def get_user_pat_info(user_id: int, platform: str) -> dict:
    """Récupère les informations sur le PAT (sans le token). Inclut les tokens venant des Plugins."""
    try:
        try:
            import git_tokens
            if git_tokens.is_git_platform(platform):
                git_tokens.sync_user_git_tokens(user_id)
        except Exception as sync_err:
            logger.warning(f"Synchronisation tokens ignorée: {sync_err}")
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
    Vérifie un token GitHub (classique OU fine-grained). Retourne (valide, scopes, username_ou_erreur).

    ✅ Corrections :
      - ne CRÉE PLUS de dépôt « test-perm-… » dans le compte de l'utilisateur (effet de bord dangereux) ;
      - accepte les tokens FINE-GRAINED (ils n'envoient pas d'en-tête X-OAuth-Scopes : l'ancien code
        les rejetait à tort, alors que ce sont eux qui donnent accès aux dépôts privés choisis) ;
      - vérifie l'accès réel aux dépôts avec un simple GET /user/repos (lecture seule).
    """
    try:
        headers = git_tokens.git_auth_headers('github', token)
        response = requests.get("https://api.github.com/user", headers=headers, timeout=10)

        if response.status_code != 200:
            return False, None, f"Token invalide (code {response.status_code})"

        user_data = response.json()
        username = user_data.get('login')

        scopes_header = response.headers.get('X-OAuth-Scopes')   # None => token fine-grained
        logger.info(f"Scopes GitHub détectés pour {username}: {scopes_header!r}")

        # Test en LECTURE SEULE : le token peut-il lister des dépôts ?
        try:
            repos_resp = requests.get(
                "https://api.github.com/user/repos",
                headers=headers,
                params={'per_page': 1, 'affiliation': 'owner,collaborator,organization_member'},
                timeout=10
            )
            if repos_resp.status_code in (401, 403):
                return False, scopes_header or '', (
                    f"Le token ne peut pas lire les dépôts (HTTP {repos_resp.status_code}). "
                    f"Classique : cochez le scope 'repo'. Fine-grained : donnez accès aux dépôts "
                    f"(Contents: Read, Metadata: Read)."
                )
        except Exception as test_err:
            logger.warning(f"Test de lecture des dépôts impossible: {test_err}")

        if scopes_header is None:
            # Fine-grained : pas de scopes à afficher, l'accès dépend des dépôts cochés sur GitHub
            logger.info(f"Token GitHub fine-grained valide pour {username}")
            return True, 'fine-grained', username

        scopes_list = [x.strip().lower() for x in scopes_header.split(',') if x.strip()]
        if 'repo' not in scopes_list and 'public_repo' not in scopes_list:
            return False, scopes_header, (
                f"Token invalide: scope 'repo' requis pour les dépôts privés. "
                f"Scopes actuels: {scopes_header or 'aucun'}"
            )

        logger.info(f"Token GitHub valide pour {username} (scopes: {scopes_header})")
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
    """
    Vérifie un token Bitbucket : jeton d'accès (Bearer) OU mot de passe d'application
    au format « utilisateur:mot_de_passe » (Basic). L'ancien code n'essayait que Bearer,
    donc un mot de passe d'application était toujours refusé.
    """
    try:
        headers = git_tokens.git_auth_headers('bitbucket', token)
        response = requests.get("https://api.bitbucket.org/2.0/user", headers=headers, timeout=10)
        if response.status_code != 200:
            return False, None, f"Token invalide (code {response.status_code})"

        user_data = response.json()
        username = user_data.get('username') or user_data.get('nickname') or user_data.get('display_name')

        test_response = requests.get(
            "https://api.bitbucket.org/2.0/repositories?role=member&pagelen=1",
            headers=headers,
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
    """Vérifie si un utilisateur a un plan payant (inclut VIP)."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if not subscription:
            return False
        
        return subscription.plan_type != 'free_tier'
    except Exception as e:
        logger.error(f"Erreur is_paid_user pour user {user_id}: {e}")
        return False


def get_user_plan_type(user_id: int) -> str:
    """Récupère le type de plan de l'utilisateur."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if not subscription:
            return 'free_tier'
        return subscription.plan_type
    except Exception as e:
        logger.error(f"Erreur get_user_plan_type pour user {user_id}: {e}")
        return 'free_tier'


def can_use_generation_level(user_id: int, level: str) -> bool:
    """Vérifie si un utilisateur peut utiliser un niveau de génération donné."""
    if level == 'fast':
        return True
    
    if level in ['pro', 'advanced']:
        return is_paid_user(user_id)
    
    logger.warning(f"Niveau de génération inconnu: {level} pour user {user_id}")
    return False


def get_max_allowed_level(user_id: int) -> str:
    """Retourne le niveau maximum autorisé pour un utilisateur."""
    if is_paid_user(user_id):
        return 'advanced'
    return 'fast'


def enforce_generation_level(user_id: int, requested_level: str) -> str:
    """Applique la politique de niveau de génération."""
    if can_use_generation_level(user_id, requested_level):
        return requested_level
    
    if requested_level != 'fast':
        logger.warning(f"Niveau {requested_level} non autorisé pour user {user_id}, rabaissé à 'fast'")
    
    return 'fast'


def has_vip_plan(user_id: int) -> bool:
    """Vérifie si un utilisateur a un plan VIP."""
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if not subscription:
            return False
        return subscription.plan_type.startswith('vip_')
    except Exception as e:
        logger.error(f"Erreur has_vip_plan pour user {user_id}: {e}")
        return False


# ============================================================
# FONCTIONS POUR LA PERSISTANCE DU NIVEAU DE GÉNÉRATION
# ============================================================

def get_user_generation_level(user_id: int) -> str:
    """Récupère le niveau de génération préféré de l'utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return 'fast'
        
        if user.preferred_generation_level:
            level = user.preferred_generation_level
            if can_use_generation_level(user_id, level):
                return level
            else:
                return 'fast'
        
        return 'advanced' if is_paid_user(user_id) else 'fast'
        
    except Exception as e:
        logger.error(f"Erreur get_user_generation_level pour user {user_id}: {e}")
        return 'fast'


def set_user_generation_level(user_id: int, level: str) -> bool:
    """Sauvegarde le niveau de génération préféré de l'utilisateur."""
    try:
        if not can_use_generation_level(user_id, level):
            logger.warning(f"User {user_id} n'a pas le droit d'utiliser le niveau {level}")
            return False
        
        user = User.query.get(user_id)
        if not user:
            return False
        
        user.preferred_generation_level = level
        db.session.commit()
        logger.info(f"Niveau de génération sauvegardé pour user {user_id}: {level}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur set_user_generation_level pour user {user_id}: {e}")
        return False


def get_effective_generation_level(user_id: int, requested_level: str = None) -> str:
    """Retourne le niveau de génération effectif à utiliser."""
    if requested_level and can_use_generation_level(user_id, requested_level):
        return requested_level
    
    preferred = get_user_generation_level(user_id)
    if can_use_generation_level(user_id, preferred):
        return preferred
    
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


_MAX_REPO_PAGES = 10   # 10 pages x 100 = 1000 dépôts max par plateforme


def _ghost_info():
    return {'scopes': None, 'sso': False, 'rate_limited': False, 'partial': False}


def fetch_user_repositories_diag(platform, token):
    """
    Liste TOUS les dépôts (publics ET privés, personnels, collaborateur, organisations) d'un compte Git.
    Retourne (repositories, http_status, info) :
      - http_status == 200 si la liste a bien été obtenue ; 401/403/... si le token est refusé ;
        0 en cas d'erreur réseau ;
      - info = {'scopes': en-tête X-OAuth-Scopes (None = fine-grained / autre plateforme),
                'sso': True si une organisation exige l'autorisation SAML SSO du token,
                'rate_limited': True si la limite d'appels est atteinte,
                'partial': True si une page suivante a échoué (liste incomplète mais utilisable)}.
    """
    repositories = []
    status = 0
    info = _ghost_info()
    if not token or platform not in git_tokens.GIT_PLATFORMS:
        return repositories, status, info
    headers = git_tokens.git_auth_headers(platform, token)

    def _flag(response):
        """Relève les indices de diagnostic dans les en-têtes de réponse."""
        if platform == 'github':
            if info['scopes'] is None and 'X-OAuth-Scopes' in response.headers:
                info['scopes'] = response.headers.get('X-OAuth-Scopes') or ''
            if response.headers.get('X-GitHub-SSO'):
                info['sso'] = True
        if response.status_code == 429 or (
                response.status_code == 403 and response.headers.get('X-RateLimit-Remaining') == '0'):
            info['rate_limited'] = True

    try:
        if platform == 'github':
            url = 'https://api.github.com/user/repos'
            params = {
                'sort': 'updated', 'per_page': 100, 'visibility': 'all',
                'affiliation': 'owner,collaborator,organization_member'
            }
            pages = 0
            while url and pages < _MAX_REPO_PAGES:
                response = requests.get(url, headers=headers, params=params, timeout=30)
                _flag(response)
                if response.status_code != 200:
                    if pages == 0:
                        status = response.status_code
                    else:
                        info['partial'] = True        # on garde ce qu'on a déjà récupéré
                    break
                status = 200
                for repo in response.json():
                    repositories.append({
                        'id': repo['id'],
                        'name': repo['name'],
                        'full_name': repo['full_name'],
                        'description': repo.get('description'),
                        'url': repo['html_url'],
                        'clone_url': repo.get('clone_url', ''),
                        'empty': repo.get('size', 0) == 0,
                        'private': bool(repo.get('private')),
                        'fork': bool(repo.get('fork')),
                        'language': repo.get('language'),
                        'stars': repo.get('stargazers_count', 0) or 0,
                        'forks': repo.get('forks_count', 0) or 0,
                        'updated_at': repo.get('updated_at'),
                        'created_at': repo.get('created_at'),
                        'default_branch': repo.get('default_branch', 'main'),
                        'size': repo.get('size', 0),
                        'platform': 'github',
                        'avatar_url': (repo.get('owner') or {}).get('avatar_url', '')
                    })
                url = response.links.get('next', {}).get('url')
                params = None
                pages += 1

        elif platform == 'gitlab':
            url = 'https://gitlab.com/api/v4/projects'
            params = {
                'membership': True, 'per_page': 100, 'order_by': 'updated_at', 'sort': 'desc',
                'simple': False
            }
            pages = 0
            while url and pages < _MAX_REPO_PAGES:
                response = requests.get(url, headers=headers, params=params, timeout=30)
                _flag(response)
                if response.status_code == 401 and pages == 0 and 'PRIVATE-TOKEN' not in headers:
                    # certains PAT GitLab ne passent qu'avec l'en-tête PRIVATE-TOKEN
                    headers = {'PRIVATE-TOKEN': token}
                    continue
                if response.status_code != 200:
                    if pages == 0:
                        status = response.status_code
                    else:
                        info['partial'] = True
                    break
                status = 200
                for repo in response.json():
                    repositories.append({
                        'id': repo['id'],
                        'name': repo['name'],
                        'full_name': repo['path_with_namespace'],
                        'description': repo.get('description'),
                        'url': repo['web_url'],
                        'clone_url': repo.get('http_url_to_repo', ''),
                        'empty': repo.get('last_activity_at') is None,
                        'private': repo.get('visibility', 'private') != 'public',
                        'fork': bool(repo.get('forked_from_project')),
                        'language': repo.get('primary_language') or 'N/A',
                        'stars': repo.get('star_count', 0) or 0,
                        'forks': repo.get('forks_count', 0) or 0,
                        'updated_at': repo.get('last_activity_at'),
                        'created_at': repo.get('created_at'),
                        'default_branch': repo.get('default_branch') or 'main',
                        'size': (repo.get('statistics') or {}).get('repository_size', 0),
                        'platform': 'gitlab',
                        'avatar_url': repo.get('avatar_url') or ''
                    })
                url = response.links.get('next', {}).get('url')
                params = None
                pages += 1

        elif platform == 'bitbucket':
            url = 'https://api.bitbucket.org/2.0/repositories'
            params = {'role': 'member', 'pagelen': 100, 'sort': '-updated_on'}
            pages = 0
            while url and pages < _MAX_REPO_PAGES:
                response = requests.get(url, headers=headers, params=params, timeout=30)
                _flag(response)
                if response.status_code != 200:
                    if pages == 0:
                        status = response.status_code
                    else:
                        info['partial'] = True
                    break
                status = 200
                data = response.json()
                for repo in data.get('values', []):
                    links = repo.get('links', {}) or {}
                    repositories.append({
                        'id': repo['uuid'],
                        'name': repo['name'],
                        'full_name': repo.get('full_name') or repo.get('slug', repo['name']),
                        'description': repo.get('description', ''),
                        'url': (links.get('html') or {}).get('href', ''),
                        'clone_url': ((links.get('clone') or [{}])[0] or {}).get('href', ''),
                        'empty': repo.get('size', 0) == 0,
                        'private': repo.get('is_private', True),
                        'fork': False,
                        'language': repo.get('language') or 'N/A',
                        'stars': 0,
                        'forks': 0,
                        'updated_at': repo.get('updated_on'),
                        'created_at': repo.get('created_on'),
                        'default_branch': (repo.get('mainbranch') or {}).get('name', 'main'),
                        'size': repo.get('size', 0),
                        'platform': 'bitbucket',
                        'avatar_url': ((repo.get('owner') or {}).get('links', {}).get('avatar') or {}).get('href', '')
                    })
                url = data.get('next')
                params = None
                pages += 1

    except Exception as e:
        logger.error(f"Erreur récupération dépôts {platform}: {str(e)}")
        # Une erreur sur une page suivante ne doit pas faire perdre les dépôts déjà reçus
        if repositories:
            info['partial'] = True
            return repositories, 200, info
        return repositories, 0, info

    return repositories, status, info


def fetch_user_repositories_ex(platform, token):
    """Compatibilité : (repositories, http_status) — voir fetch_user_repositories_diag()."""
    repos, status, _info = fetch_user_repositories_diag(platform, token)
    return repos, status


def get_user_repositories(platform, access_token, username):
    """Récupère la liste des dépôts (publics + privés) avec UN token donné (compatibilité)."""
    repos, _status = fetch_user_repositories_ex(platform, access_token)
    return repos


def _note(level, code, source, message):
    return {'level': level, 'code': code, 'source': source, 'message': message}


def _fetch_merged_ex(platform, candidates):
    """
    Interroge TOUS les tokens utilisables (personnel, plugin, puis OAuth si aucun autre n'a marché)
    et FUSIONNE les dépôts : un token peut voir des dépôts privés que l'autre ne voit pas.
    Retourne {'repos', 'sources', 'status', 'notes'} ; `notes` explique à l'utilisateur
    POURQUOI des dépôts privés pourraient manquer (token expiré, scope 'repo' absent, SSO, quota...).
    """
    pname = platform.capitalize()
    merged, sources, notes, last_status = {}, [], [], 0

    if not candidates:
        notes.append(_note(
            'warning', 'no_token', '',
            f"No {pname} token found. Connect {pname} in Plugins or add a personal access token in Settings "
            f"to see your private repositories."))

    sso_flagged = False
    for token, source in candidates:
        if source == 'oauth' and sources:
            continue          # un token personnel/plugin fonctionne déjà : l'OAuth (souvent public seul) est inutile
        repos, status, info = fetch_user_repositories_diag(platform, token)
        last_status = status
        label = git_tokens.SOURCE_LABELS.get(source, source)

        if info.get('sso') and not sso_flagged:
            sso_flagged = True
            notes.append(_note(
                'warning', 'sso_required', source,
                f"Some organization repositories need SAML SSO authorization. In your {pname} token settings, "
                f"click \"Authorize\" next to the organization, then reload."))

        if status == 200:
            sources.append(source)
            if platform == 'github' and git_tokens.classic_scopes_missing_repo(info.get('scopes')):
                notes.append(_note(
                    'warning', 'missing_repo_scope', source,
                    f"Your {label} has no 'repo' scope, so private repositories are hidden. "
                    f"Create a new classic token with the 'repo' scope (or a fine-grained token with access to your "
                    f"repositories) and save it in Plugins or Settings."))
            if info.get('partial'):
                notes.append(_note(
                    'info', 'partial', source,
                    f"The {pname} list may be incomplete (a page failed to load). Reload to retry."))
            for r in repos:
                key = (r.get('full_name') or r.get('name') or str(r.get('id'))).lower()
                if key not in merged:
                    merged[key] = r
                elif r.get('private') and not merged[key].get('private'):
                    merged[key] = r      # le token qui voit le dépôt comme privé fait foi
        else:
            logger.info(f"Token {source} refusé pour {platform} (HTTP {status})")
            if info.get('rate_limited'):
                notes.append(_note('warning', 'rate_limited', source,
                                   f"{pname} API rate limit reached. Please wait a few minutes and reload."))
            elif status in (401, 403):
                notes.append(_note(
                    'warning', 'token_rejected', source,
                    f"Your {label} was rejected by {pname} (expired, revoked or missing permissions). "
                    f"Replace it in Plugins or Settings."))
            elif status == 0:
                notes.append(_note('warning', 'network_error', source,
                                   f"Could not reach {pname}. Please reload in a moment."))
            else:
                notes.append(_note('warning', 'http_error', source,
                                   f"{pname} returned HTTP {status} for your {label}."))

    repos_list = sorted(merged.values(), key=lambda r: r.get('updated_at') or '', reverse=True)
    has_private = any(r.get('private') for r in repos_list)

    # Seul le token de connexion (OAuth) marche et aucun dépôt privé n'est visible : l'indiquer clairement
    if sources == ['oauth'] and not has_private:
        notes.append(_note(
            'info', 'only_oauth', 'oauth',
            f"Only your {pname} login token is available, and it returned no private repositories. "
            f"Add a personal access token (with 'repo' access) in Plugins or Settings to load them."))

    return {
        'repos': repos_list,
        'sources': sources,
        'status': 200 if sources else last_status,
        'notes': notes,
    }


def _fetch_merged(platform, candidates):
    """Compatibilité : (repositories, sources, http_status) — voir _fetch_merged_ex()."""
    res = _fetch_merged_ex(platform, candidates)
    return res['repos'], res['sources'], res['status']


def get_user_repositories_for_user(user_id, platform, oauth_token=None):
    """
    Liste les dépôts (publics + privés) d'une plateforme avec tous les tokens de l'utilisateur
    (Paramètres/Forge, Plugins, OAuth de connexion), fusionnés.
    Retourne (repositories, sources 'personal,plugin', statut HTTP).
    """
    res = get_user_repositories_report(user_id, platform, oauth_token)
    return res['repos'], ','.join(res['sources']), res['status']


def get_user_repositories_report(user_id, platform, oauth_token=None):
    """Comme get_user_repositories_for_user() mais retourne aussi les `notes` de diagnostic."""
    try:
        git_tokens.sync_user_git_tokens(user_id)
    except Exception as e:
        logger.warning(f"sync tokens ignorée: {e}")
    return _fetch_merged_ex(platform, git_tokens.get_token_candidates(user_id, platform, oauth_token))


def get_user_repositories_multi(user_id, session_platform, oauth_token=None, only_platform=None):
    """
    Dépôts de TOUTES les plateformes Git de l'utilisateur :
    la plateforme de connexion + toute plateforme dont il a un token (Paramètres, Forge ou Plugins).
    `only_platform` limite à UNE plateforme (utile pour Mindus Forge / push).
    Retourne (repositories, meta) ; meta[platform] = {'source', 'count', 'status', 'notes'}.
    """
    from concurrent.futures import ThreadPoolExecutor

    try:
        git_tokens.sync_user_git_tokens(user_id)
    except Exception as e:
        logger.warning(f"sync tokens ignorée: {e}")

    platforms = []
    if only_platform:
        if only_platform in git_tokens.GIT_PLATFORMS:
            platforms.append(only_platform)
    else:
        if session_platform in git_tokens.GIT_PLATFORMS:
            platforms.append(session_platform)
        for p in git_tokens.platforms_with_token(user_id):
            if p not in platforms:
                platforms.append(p)

    # Les tokens sont lus ICI (contexte Flask/DB) ; les appels réseau partent ensuite en parallèle.
    plans = {p: git_tokens.get_token_candidates(user_id, p, oauth_token if p == session_platform else None)
             for p in platforms}

    def work(platform):
        res = _fetch_merged_ex(platform, plans[platform])
        return platform, res

    all_repos, meta = [], {}
    if platforms:
        with ThreadPoolExecutor(max_workers=len(platforms)) as pool:
            for platform, res in pool.map(work, platforms):
                meta[platform] = {
                    'source': ','.join(res['sources']),
                    'count': len(res['repos']),
                    'status': res['status'],
                    'notes': res['notes'],
                }
                all_repos.extend(res['repos'])

    all_repos.sort(key=lambda r: r.get('updated_at') or '', reverse=True)
    return all_repos, meta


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
            # Le vrai nom est donné ensuite par l'IA (conversation_titler.py) : on pose le nom par défaut.
            title = "Nouvelle discussion"
            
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
            logger.info(f"Nouvelle session chat créée: {conversation_id} pour user {user_id_int}")
        else:
            existing_session.updated_at = datetime.utcnow()
            db.session.commit()
        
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
    """Récupère la liste des conversations d'un utilisateur."""
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        
        logger.info(f"[DEBUG] get_user_conversations appelé pour user_id: {user_id_int}")
        
        total_messages = ChatMessage.query.filter_by(user_id=user_id_int).count()
        logger.info(f"[DEBUG] Total messages trouvés pour user {user_id_int}: {total_messages}")
        
        if total_messages == 0:
            logger.info(f"[DEBUG] Aucun message trouvé pour user {user_id_int}")
            return []
        
        from sqlalchemy import func, text
        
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
        
        logger.info(f"[DEBUG] Conversations uniques trouvées: {len(conversations_data)} pour user {user_id_int}")
        
        if not conversations_data:
            logger.info(f"[DEBUG] Aucune conversation groupée trouvée pour user {user_id_int}")
            return []
        
        conversations = []
        for row in conversations_data:
            conv_id = row[0]
            message_count = row[1]
            created_at = row[2]
            updated_at = row[3]
            
            logger.info(f"   [DEBUG] Conversation {conv_id}: {message_count} messages")
            
            first_user_msg = ChatMessage.query.filter_by(
                user_id=user_id_int,
                conversation_id=conv_id,
                role='user'
            ).order_by(ChatMessage.timestamp.asc()).first()
            
            last_msg = ChatMessage.query.filter_by(
                user_id=user_id_int,
                conversation_id=conv_id
            ).order_by(ChatMessage.timestamp.desc()).first()
            
            # Titre d'affichage provisoire (sans réseau) tant que l'IA n'a pas nommé la discussion.
            title = "Nouvelle conversation"
            if first_user_msg and first_user_msg.content:
                from conversation_titler import fallback_title
                title = fallback_title(first_user_msg.content)
            
            session_obj = ChatSession.query.filter_by(
                user_id=user_id_int,
                session_uuid=conv_id
            ).first()
            
            if not session_obj:
                session_obj = ChatSession(
                    user_id=user_id_int,
                    session_uuid=conv_id,
                    title="Nouvelle discussion",
                    is_active=True,
                    created_at=created_at or datetime.utcnow(),
                    updated_at=updated_at or datetime.utcnow()
                )
                db.session.add(session_obj)
                db.session.commit()
                logger.info(f"[DEBUG] Nouvelle session créée: {conv_id} - {title}")
            
            # Discussion pas encore nommée : l'IA la nomme en arrière-plan (reprise si le serveur a redémarré).
            from conversation_titler import is_placeholder, schedule_title
            title_pending = is_placeholder(session_obj.title)
            if title_pending and first_user_msg and first_user_msg.content and message_count >= 2:
                try:
                    first_ai_msg = ChatMessage.query.filter_by(
                        user_id=user_id_int, conversation_id=conv_id, role='assistant'
                    ).order_by(ChatMessage.timestamp.asc()).first()
                    schedule_title(app, user_id_int, conv_id, first_user_msg.content,
                                   (first_ai_msg.content if first_ai_msg and first_ai_msg.content else ''))
                except Exception as title_err:
                    logger.warning(f"[Titler] relance du nommage impossible: {title_err}")
            
            last_message_preview = ""
            if last_msg and last_msg.content:
                last_message_preview = last_msg.content[:50] if len(last_msg.content) > 50 else last_msg.content
                if len(last_msg.content) > 50:
                    last_message_preview += '...'
            
            conversations.append({
                'id': conv_id,
                'title': title if title_pending else session_obj.title,
                'title_pending': bool(title_pending),
                'last_message': last_message_preview,
                'message_count': message_count,
                'updated_at': updated_at.isoformat() if updated_at else datetime.utcnow().isoformat(),
                'created_at': created_at.isoformat() if created_at else datetime.utcnow().isoformat()
            })
        
        logger.info(f"[DEBUG] {len(conversations)} conversation(s) formatée(s) pour user {user_id_int}")
        return conversations
        
    except Exception as e:
        logger.error(f"[DEBUG] Exception dans get_user_conversations: {str(e)}")
        import traceback
        traceback.print_exc()
        return []


def delete_conversation(app, user_id: str, conversation_id: str):
    try:
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        deleted_messages = ChatMessage.query.filter_by(user_id=user_id_int, conversation_id=str(conversation_id)).delete()
        deleted_sessions = ChatSession.query.filter_by(user_id=user_id_int, session_uuid=str(conversation_id)).delete()
        db.session.commit()
        logger.info(f"Conversation {conversation_id} supprimée pour user {user_id_int}")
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
        logger.info(f"Toutes les conversations supprimées pour user {user_id_int}")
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
        logger.info(f"Titre mis à jour pour {conversation_id}: {new_title}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Exception mise à jour titre: {str(e)}")
        return False


def sync_chat_sessions(app, user_id: int):
    try:
        from sqlalchemy import func, text
        user_id_int = int(user_id) if isinstance(user_id, str) else user_id
        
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
                first_msg = ChatMessage.query.filter_by(
                    user_id=user_id_int, conversation_id=conv_id, role='user'
                ).order_by(ChatMessage.timestamp.asc()).first()
                
                title = "Nouvelle discussion"      # nommée ensuite par l'IA (conversation_titler.py)
                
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
        logger.info(f"Synchronisation terminée: {created_count} sessions créées pour user {user_id_int}")
        return created_count
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur synchronisation: {str(e)}")
        return 0


# ==================== FONCTIONS POUR LE SYSTÈME DE NOMMAGE ====================

def test_file_naming_system():
    try:
        from file_namer import ContentAnalyzer, FileNameGenerator
        logger.info("Système de nommage intelligent chargé")
        return True
    except ImportError:
        logger.debug("Système de nommage non disponible")
        return False


# ==================== FONCTIONS ADMIN - CODE D'ACCÈS ====================

def get_admin_access_code() -> str:
    """Récupère le code d'accès admin depuis la variable d'environnement."""
    return os.environ.get('ADMIN_ACCESS_CODE', '')


def verify_admin_access_code(code: str) -> bool:
    """Vérifie si le code d'accès saisi correspond à celui stocké en variable d'environnement."""
    if not code or len(code.strip()) == 0:
        return False
    
    admin_code = get_admin_access_code()
    if not admin_code:
        logger.warning("ADMIN_ACCESS_CODE non configuré dans les variables d'environnement")
        return False
    
    return secrets.compare_digest(code.strip(), admin_code)


def is_admin_user(user_id: int) -> bool:
    """Vérifie si un utilisateur a les droits admin."""
    try:
        user = User.query.get(user_id)
        return user is not None and user.is_admin
    except Exception:
        return False


def is_super_admin(user_id: int) -> bool:
    """Vérifie si l'utilisateur est le SUPER ADMIN (propriétaire)."""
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
    """Vérifie si l'utilisateur est dans la liste des administrateurs autorisés."""
    try:
        if is_super_admin(user_id):
            return True
        
        user = User.query.get(user_id)
        if not user:
            return False
        
        user_email = (user.custom_email or user.email or '').strip().lower()
        
        admin_entry = AuthorizedAdmin.query.filter_by(email=user_email, is_active=True).first()
        
        if admin_entry:
            logger.info(f"Utilisateur {user_id} ({user_email}) est admin autorisé")
            return True
        
        if user.is_admin:
            logger.info(f"Utilisateur {user_id} ({user_email}) est admin via flag is_admin")
            return True
        
        return False
    except Exception as e:
        logger.error(f"Erreur is_authorized_admin: {e}")
        return False


def create_admin_session(user_id: int, timeout_minutes: int = 60) -> bool:
    """Crée une session admin (stockée en session Flask)."""
    try:
        session['admin_authenticated'] = True
        session['admin_authenticated_at'] = datetime.utcnow().isoformat()
        
        logger.info(f"Session admin créée pour user {user_id}")
        return True
    except Exception as e:
        logger.error(f"Erreur create_admin_session: {e}")
        return False


def is_admin_session_valid(user_id: int, timeout_minutes: int = 60) -> bool:
    """Vérifie si la session admin est valide (non expirée)."""
    try:
        if not session.get('admin_authenticated'):
            return False
        
        auth_time_str = session.get('admin_authenticated_at')
        if not auth_time_str:
            return False
        
        auth_time = datetime.fromisoformat(auth_time_str)
        elapsed = (datetime.utcnow() - auth_time).total_seconds() / 60
        
        if elapsed > timeout_minutes:
            session.pop('admin_authenticated', None)
            session.pop('admin_authenticated_at', None)
            return False
        
        return is_authorized_admin(user_id)
    except Exception:
        return False


def admin_required(f):
    """Décorateur pour les routes admin."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get('user_id')
        
        if not user_id:
            return redirect(url_for('connect'))
        
        if not is_authorized_admin(user_id):
            logger.warning(f"Accès refusé: user {user_id} n'est pas admin autorisé")
            return redirect(url_for('dashboard'))
        
        if not is_admin_session_valid(user_id):
            return redirect(url_for('admin.admin_login_page'))
        
        return f(*args, **kwargs)
    return decorated_function


def get_admin_users(page: int = 1, per_page: int = 20, search: str = None, plan_filter: str = None) -> dict:
    """Récupère la liste des utilisateurs avec pagination et filtres."""
    try:
        query = User.query
        
        if search:
            search_term = f"%{search}%"
            query = query.filter(
                db.or_(
                    User.email.ilike(search_term),
                    User.name.ilike(search_term),
                    User.username.ilike(search_term)
                )
            )
        
        if plan_filter and plan_filter != 'all':
            query = query.join(Subscription, db.outerjoin(Subscription, User.id == Subscription.user_id))
            if plan_filter == 'free':
                query = query.filter(Subscription.id == None)
            elif plan_filter == 'vip':
                query = query.filter(Subscription.plan_type.like('vip_%'))
            else:
                query = query.filter(Subscription.plan_type == plan_filter)
        
        total = query.count()
        offset = (page - 1) * per_page
        users = query.order_by(User.created_at.desc()).offset(offset).limit(per_page).all()
        
        suspended_ids = set()
        try:
            from account_moderation import UserSuspension
            ids = [u.id for u in users]
            if ids:
                suspended_ids = {r.user_id for r in UserSuspension.query.filter(
                    UserSuspension.active.is_(True), UserSuspension.user_id.in_(ids)).all()}
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"Suspensions non chargées: {_e}")
        
        results = []
        for user in users:
            subscription = Subscription.query.filter_by(user_id=user.id).first()
            results.append({
                'id': user.id,
                'is_suspended': (user.id in suspended_ids) or (user.is_active is False and not user.is_restricted),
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
    """Met à jour un utilisateur par l'admin."""
    try:
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        if 'name' in data:
            user.name = data['name']
        if 'email' in data:
            user.custom_email = data['email']
            user.email = data['email']
            user.email_configured = True
        
        if 'is_active' in data:
            from account_moderation import suspend_account, lift_account
            if data['is_active']:
                lift_account(user_id, session.get('user_id'))
            else:
                ok, err = suspend_account(user_id, session.get('user_id'))
                if not ok:
                    return {'success': False, 'error': err}
        
        if 'is_restricted' in data:
            user.is_restricted = data['is_restricted']
            if data['is_restricted']:
                user.is_active = False
        
        if 'is_admin' in data and data['is_admin'] != user.is_admin:
            current_user_id = session.get('user_id')
            if not is_super_admin(current_user_id):
                return {'success': False, 'error': 'Seul le Super Administrateur peut modifier les droits admin'}
            
            user.is_admin = data['is_admin']
            if not data['is_admin']:
                admin_entry = AuthorizedAdmin.query.filter_by(user_id=user_id).first()
                if admin_entry:
                    admin_entry.is_active = False
        
        db.session.commit()
        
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
        
        logger.info(f"Admin a mis à jour user {user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur update_user_by_admin: {e}")
        return {'success': False, 'error': str(e)}


def delete_user_by_admin(user_id: int) -> dict:
    """Supprime un utilisateur (hard delete)."""
    try:
        current_user_id = session.get('user_id')
        if not is_super_admin(current_user_id):
            return {'success': False, 'error': 'Seul le Super Administrateur peut supprimer des utilisateurs'}
        
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        # Suppression complète de toutes les données (+ e-mail de confirmation envoyé à l'utilisateur).
        import account_deletion
        result = account_deletion.delete_account(user_id, by_admin=True)
        if not result.get('success'):
            return {'success': False, 'error': result.get('error', 'deletion_failed')}
        
        logger.info(f"Super Admin a supprimé user {user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur delete_user_by_admin: {e}")
        return {'success': False, 'error': str(e)}


def suspend_user(user_id: int, suspend: bool) -> dict:
    """Suspend ou réactive un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        # Passe par le module de modération : la suspension est enregistrée (onglet Suspensions) ou levée proprement.
        from account_moderation import suspend_account, lift_account
        if suspend:
            ok, err = suspend_account(user_id, session.get('user_id'))
            if not ok:
                return {'success': False, 'error': err}
        else:
            lift_account(user_id, session.get('user_id'))
        
        status = "suspendu" if suspend else "réactivé"
        logger.info(f"Admin a {status} user {user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur suspend_user: {e}")
        return {'success': False, 'error': str(e)}


def restrict_user(user_id: int, restrict: bool) -> dict:
    """Restreint ou dérestreint un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        user.is_restricted = restrict
        if restrict:
            user.is_active = False
        db.session.commit()
        
        status = "restreint" if restrict else "dérestreint"
        logger.info(f"Admin a {status} user {user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur restrict_user: {e}")
        return {'success': False, 'error': str(e)}


def add_authorized_admin(user_id: int, email: str, added_by: int = None) -> bool:
    """Ajoute un utilisateur à la liste des administrateurs autorisés."""
    try:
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
        
        user = User.query.get(user_id)
        if user:
            user.is_admin = True
            db.session.commit()
        
        logger.info(f"Nouvel admin autorisé ajouté: {email}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur add_authorized_admin: {e}")
        return False


def remove_authorized_admin(admin_id: int) -> bool:
    """Supprime un administrateur de la liste (soft delete)."""
    try:
        admin_entry = AuthorizedAdmin.query.get(admin_id)
        if not admin_entry:
            return False
        
        if is_super_admin(admin_entry.user_id):
            logger.warning(f"Tentative de suppression du SUPER ADMIN")
            return False
        
        admin_entry.is_active = False
        db.session.commit()
        
        user = User.query.get(admin_entry.user_id)
        if user:
            user.is_admin = False
            db.session.commit()
        
        logger.info(f"Admin autorisé supprimé: {admin_entry.email}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur remove_authorized_admin: {e}")
        return False


def remove_authorized_admin_by_email(email: str) -> bool:
    """Supprime un administrateur de la liste par son email."""
    try:
        admin_entry = AuthorizedAdmin.query.filter_by(email=email).first()
        if not admin_entry:
            return False
        
        if is_super_admin(admin_entry.user_id):
            logger.warning(f"Tentative de suppression du SUPER ADMIN par email")
            return False
        
        admin_entry.is_active = False
        db.session.commit()
        
        user = User.query.get(admin_entry.user_id)
        if user:
            user.is_admin = False
            db.session.commit()
        
        logger.info(f"Admin autorisé supprimé: {email}")
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur remove_authorized_admin_by_email: {e}")
        return False


def get_authorized_admins() -> list:
    """Récupère la liste des administrateurs autorisés."""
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
    """Récupère les statistiques globales pour l'admin dashboard."""
    try:
        total_users = User.query.count()
        active_users = User.query.filter_by(is_active=True).count()
        restricted_users = User.query.filter_by(is_restricted=True).count()
        admin_users = User.query.filter_by(is_admin=True).count()
        
        users_by_platform = {}
        platforms = ['github', 'gitlab', 'bitbucket', 'indpns', 'google']
        for platform in platforms:
            count = User.query.filter_by(platform=platform).count()
            users_by_platform[platform] = count
        
        total_subscriptions = Subscription.query.count()
        vip_solo = Subscription.query.filter_by(plan_type='vip_solo').count()
        vip_pro = Subscription.query.filter_by(plan_type='vip_pro').count()
        vip_enterprise = Subscription.query.filter_by(plan_type='vip_enterprise').count()
        free_users = total_users - total_subscriptions
        
        total_credits = db.session.query(db.func.sum(Subscription.forge_credits)).scalar() or 0
        
        from models import ForgeTask
        total_forge_tasks = ForgeTask.query.count()
        completed_tasks = ForgeTask.query.filter_by(status='completed').count()
        pending_tasks = ForgeTask.query.filter_by(status='pending').count()
        failed_tasks = ForgeTask.query.filter_by(status='failed').count()
        
        total_chat_messages = ChatMessage.query.count()
        
        total_vip_codes = VipCode.query.count()
        used_vip_codes = VipCode.query.filter(VipCode.used_count > 0).count()
        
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

def get_repository_structure(platform: str, access_token: str, repo_full_name: str, branch: str = 'main') -> dict:
    """Récupère UNIQUEMENT la structure du dépôt (arborescence, pas le contenu des fichiers)."""
    structure = {
        'files': [],
        'directories': set(),
        'total_files': 0,
        'total_size': 0,
        'is_empty': False
    }
    
    try:
        if platform == 'github':
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            repo_info_url = f"https://api.github.com/repos/{repo_full_name}"
            repo_info = requests.get(repo_info_url, headers=headers, timeout=10)
            
            if repo_info.status_code == 404:
                return {'success': False, 'error': f"Repository '{repo_full_name}' not found"}
            
            default_branch = 'main'
            if repo_info.status_code == 200:
                default_branch = repo_info.json().get('default_branch', 'main')
            
            branches_to_try = [branch, default_branch]
            if branch == default_branch:
                branches_to_try = [branch]
            else:
                branches_to_try = [branch, default_branch]
            
            for try_branch in branches_to_try:
                url = f"https://api.github.com/repos/{repo_full_name}/git/trees/{try_branch}?recursive=1"
                response = requests.get(url, headers=headers, timeout=30)
                
                if response.status_code == 409:
                    structure['is_empty'] = True
                    branch = try_branch
                    return {
                        'success': True, 
                        'structure': structure, 
                        'branch': try_branch,
                        'message': f"Repository is empty (branch: {try_branch})"
                    }
                
                if response.status_code == 200:
                    branch = try_branch
                    break
            
            if response.status_code != 200:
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
                    
                    if '/' in file_path:
                        dir_path = '/'.join(file_path.split('/')[:-1])
                        structure['directories'].add(dir_path)
                
                structure['total_files'] += 1
            
            structure['directories'] = sorted(list(structure['directories']))
            return {'success': True, 'structure': structure, 'branch': branch}
        
        elif platform == 'gitlab':
            headers = {"Authorization": f"Bearer {access_token}"}
            project_id = repo_full_name.replace('/', '%2F')
            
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
            headers = git_tokens.git_auth_headers('bitbucket', access_token)
            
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
    """Récupère le contenu d'un fichier spécifique du dépôt."""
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
            headers = git_tokens.git_auth_headers('bitbucket', access_token)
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
    """Récupère un résumé du dépôt (statistiques, sans le contenu des fichiers)."""
    try:
        if platform == 'github':
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            repo_url = f"https://api.github.com/repos/{repo_full_name}"
            repo_response = requests.get(repo_url, headers=headers, timeout=30)
            
            if repo_response.status_code == 404:
                return {'success': False, 'error': f"Repository '{repo_full_name}' not found"}
            
            if repo_response.status_code != 200:
                return {'success': False, 'error': f"GitHub API error: {repo_response.status_code}"}
            
            repo_data = repo_response.json()
            
            langs_url = f"https://api.github.com/repos/{repo_full_name}/languages"
            langs_response = requests.get(langs_url, headers=headers, timeout=30)
            languages = langs_response.json() if langs_response.status_code == 200 else {}
            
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
            headers = git_tokens.git_auth_headers('bitbucket', access_token)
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
    """Récupère TOUS les dépôts de l'utilisateur (publics ET privés)."""
    repositories = []
    
    try:
        if platform == 'github':
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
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
                        'empty': repo.get('size', 0) == 0
                    })
                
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
                        'empty': project.get('last_activity_at') is None
                    })
                
                if 'next' in response.links:
                    url = response.links['next']['url']
                else:
                    url = None
                params = {}
                
        elif platform == 'bitbucket':
            headers = git_tokens.git_auth_headers('bitbucket', access_token)
            url = "https://api.bitbucket.org/2.0/repositories"
            params = {'pagelen': 100, 'role': 'member'}
            
            while url:
                response = requests.get(url, headers=headers, params=params, timeout=30)
                if response.status_code != 200:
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
                
                url = data.get('next')
                params = {}
        
        logger.info(f"{len(repositories)} dépôts récupérés depuis {platform}")
        return repositories
        
    except Exception as e:
        logger.error(f"Erreur get_user_all_repositories {platform}: {str(e)}")
        return []


def get_user_connected_platforms(user_id: int) -> list:
    """Retourne les slugs des plateformes connectées."""
    try:
        from plugins_handlers import list_user_connections
        connections = list_user_connections(user_id)
        return [c['plugin_slug'] for c in connections]
    except Exception:
        return []

def fetch_repository_contents(platform: str, access_token: str, repo_full_name: str, 
                               branch: str = 'main', path: str = '') -> list:
    """Récupère récursivement tous les fichiers d'un dépôt."""
    all_files = []
    max_files = 500
    max_file_size = 500000
    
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
                return []
            
            contents = response.json()
            if not isinstance(contents, list):
                contents = [contents]
            
            for item in contents:
                if len(all_files) >= max_files:
                    break
                    
                if item['type'] == 'file':
                    content = ''
                    if item.get('download_url'):
                        try:
                            file_response = requests.get(item['download_url'], timeout=30)
                            if file_response.status_code == 200:
                                content = file_response.text
                                if len(content) > max_file_size:
                                    content = f"[Fichier trop volumineux: {len(content)} caractères]\n" + content[:max_file_size]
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
                return []
            
            files = response.json()
            for file in files:
                if len(all_files) >= max_files:
                    break
                    
                if file['type'] == 'blob':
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
            headers = git_tokens.git_auth_headers('bitbucket', access_token)
            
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
        
        logger.info(f"{len(all_files)} fichiers récupérés depuis {repo_full_name}")
        return all_files[:max_files]
        
    except Exception as e:
        logger.error(f"Erreur fetch_repository_contents: {str(e)}")
        return []


def format_repository_for_analysis(repo_name: str, files: list, max_files: int = 50) -> str:
    """Formate le contenu du dépôt pour l'analyse IA."""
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
    
    priority_files.sort(key=lambda x: x.get('size', 0), reverse=True)
    other_files.sort(key=lambda x: x.get('size', 0), reverse=True)
    
    selected_files = priority_files[:20] + other_files[:max_files - 20]
    
    analysis_prompt = f"""## Analyse du dépôt: {repo_name}

Voici le contenu des fichiers principaux de ce dépôt. Analysez la structure, la stack technique, et expliquez ce que fait ce projet.

### Fichiers trouvés ({len(files)} au total, {len(selected_files)} affichés):

"""
    for f in selected_files:
        content_preview = f['content'][:3000] if f['content'] else '[Fichier vide]'
        if len(f['content']) > 3000:
            content_preview += "\n... (contenu tronqué)"
        
        analysis_prompt += f"\n#### {f['path']}\n```\n{content_preview}\n```\n"
    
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
# FONCTIONS DE PRÉSENCE UTILISATEUR POUR LES APPELS
# ============================================================

def get_user_presence_status(user_id: int) -> str:
    """Récupère le statut de présence d'un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return 'offline'
        
        if not user.is_active:
            return 'offline'
        
        if user.last_login:
            time_diff = (datetime.utcnow() - user.last_login).total_seconds()
            if time_diff < 300:
                return 'online'
            elif time_diff < 1800:
                return 'away'
        
        return 'offline'
        
    except Exception as e:
        logger.error(f"Erreur get_user_presence_status pour user {user_id}: {e}")
        return 'offline'


def is_user_online(user_id: int) -> bool:
    """Vérifie si un utilisateur est actuellement en ligne."""
    return get_user_presence_status(user_id) == 'online'


def update_user_last_activity(user_id: int) -> bool:
    """Met à jour la date de dernière activité d'un utilisateur."""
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
    """Récupère les statuts de présence pour plusieurs utilisateurs."""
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


# ============================================================
# PHASE 2 : HELPERS POUR LES QUOTAS AI SITE + CV ANALYSIS
# ============================================================
# Ces fonctions sont des wrappers légers autour des fonctions de
# payments_handlers.py pour faciliter l'utilisation dans les routes
# et templates. Aucun emoji dans les sorties formatées.
# ============================================================

def get_ai_site_quota_display(user_id: int) -> Dict[str, Any]:
    """
    Retourne une version formatée du quota AI Site pour l'affichage UI.
    Aucun emoji. Format : {"used": 5, "total": 20, "remaining": 15, "percent": 25, "text": "5/20"}
    """
    try:
        from payments_handlers import get_ai_site_quota
        
        quota = get_ai_site_quota(user_id)
        
        # Cas illimité
        if quota.get('is_unlimited'):
            return {
                'used': quota.get('used', 0),
                'total': -1,
                'remaining': -1,
                'bonus': quota.get('bonus', 0),
                'percent': 0,
                'text': 'Unlimited',
                'is_unlimited': True,
                'reset_at': quota.get('reset_at'),
                'lifetime': quota.get('lifetime', 0),
            }
        
        # Cas normal
        monthly = quota.get('monthly', 0)
        used = quota.get('used', 0)
        bonus = quota.get('bonus', 0)
        remaining = quota.get('remaining', 0)
        
        percent = 0
        if monthly > 0:
            percent = min(100, int((used / monthly) * 100))
        
        return {
            'used': used,
            'total': monthly,
            'remaining': remaining,
            'bonus': bonus,
            'percent': percent,
            'text': f'{remaining} available',
            'is_unlimited': False,
            'reset_at': quota.get('reset_at'),
            'lifetime': quota.get('lifetime', 0),
        }
        
    except Exception as e:
        logger.error(f"Erreur get_ai_site_quota_display: {e}")
        return {
            'used': 0, 'total': 0, 'remaining': 0, 'bonus': 0,
            'percent': 0, 'text': '0/0', 'is_unlimited': False,
            'reset_at': None, 'lifetime': 0,
        }


def get_cv_analysis_quota_display(user_id: int) -> Dict[str, Any]:
    """
    Retourne une version formatée du quota CV Analysis pour l'affichage UI.
    Aucun emoji.
    """
    try:
        from payments_handlers import get_cv_analysis_quota
        
        quota = get_cv_analysis_quota(user_id)
        
        # Cas illimité
        if quota.get('is_unlimited'):
            return {
                'used': quota.get('used', 0),
                'total': -1,
                'remaining': -1,
                'bonus': quota.get('bonus', 0),
                'percent': 0,
                'text': 'Unlimited',
                'is_unlimited': True,
                'reset_at': quota.get('reset_at'),
                'lifetime': quota.get('lifetime', 0),
            }
        
        # Cas normal
        monthly = quota.get('monthly', 0)
        used = quota.get('used', 0)
        bonus = quota.get('bonus', 0)
        remaining = quota.get('remaining', 0)
        
        percent = 0
        if monthly > 0:
            percent = min(100, int((used / monthly) * 100))
        
        return {
            'used': used,
            'total': monthly,
            'remaining': remaining,
            'bonus': bonus,
            'percent': percent,
            'text': f'{remaining} available',
            'is_unlimited': False,
            'reset_at': quota.get('reset_at'),
            'lifetime': quota.get('lifetime', 0),
        }
        
    except Exception as e:
        logger.error(f"Erreur get_cv_analysis_quota_display: {e}")
        return {
            'used': 0, 'total': 0, 'remaining': 0, 'bonus': 0,
            'percent': 0, 'text': '0/0', 'is_unlimited': False,
            'reset_at': None, 'lifetime': 0,
        }


def get_user_quotas_summary(user_id: int) -> Dict[str, Any]:
    """
    Retourne un résumé complet de TOUS les quotas de l'utilisateur :
    - Forge Credits (existant)
    - AI Site Generations (nouveau)
    - CV Analysis (nouveau)
    - Features débloquées
    
    Utilisé pour le dashboard et le widget de quotas.
    Aucun emoji.
    """
    try:
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        
        if not subscription:
            # Valeurs par défaut si pas de subscription
            return {
                'success': True,
                'plan_type': 'free_tier',
                'plan_status': 'active',
                'is_vip': False,
                'forge': {
                    'credits': 10,
                    'text': '10 credits',
                },
                'ai_site': {
                    'used': 0, 'total': 0, 'remaining': 1, 'bonus': 1,
                    'percent': 0, 'text': '0/0 (+1 bonus)', 'is_unlimited': False,
                    'reset_at': None, 'lifetime': 0,
                },
                'cv_analysis': {
                    'used': 0, 'total': 0, 'remaining': 0, 'bonus': 0,
                    'percent': 0, 'text': '0/0', 'is_unlimited': False,
                    'reset_at': None, 'lifetime': 0,
                },
                'features': {
                    'remove_watermark': False,
                    'custom_domain_allowed': False,
                    'premium_templates_access': False,
                },
            }
        
        # Forge credits
        forge_credits = subscription.forge_credits or 0
        
        # AI Site quota (formaté)
        ai_site_display = get_ai_site_quota_display(user_id)
        
        # Bonus AI Site : format court pour l'UI
        if ai_site_display['bonus'] > 0 and not ai_site_display['is_unlimited']:
            ai_site_display['text'] = f"{ai_site_display['used']}/{ai_site_display['total']} (+{ai_site_display['bonus']} bonus)"
        
        # CV Analysis quota (formaté)
        cv_analysis_display = get_cv_analysis_quota_display(user_id)
        
        if cv_analysis_display['bonus'] > 0 and not cv_analysis_display['is_unlimited']:
            cv_analysis_display['text'] = f"{cv_analysis_display['used']}/{cv_analysis_display['total']} (+{cv_analysis_display['bonus']} bonus)"
        
        return {
            'success': True,
            'plan_type': subscription.plan_type,
            'plan_status': subscription.plan_status,
            'is_vip': subscription.plan_type.startswith('vip_') if subscription.plan_type else False,
            'forge': {
                'credits': forge_credits,
                'text': f'{forge_credits} credits',
            },
            'ai_site': ai_site_display,
            'cv_analysis': cv_analysis_display,
            'features': {
                'remove_watermark': subscription.remove_watermark or False,
                'custom_domain_allowed': subscription.custom_domain_allowed or False,
                'premium_templates_access': subscription.premium_templates_access or False,
            },
        }
        
    except Exception as e:
        logger.error(f"Erreur get_user_quotas_summary: {e}")
        return {
            'success': False,
            'error': str(e),
            'plan_type': 'free_tier',
            'plan_status': 'active',
            'is_vip': False,
            'forge': {'credits': 0, 'text': '0 credits'},
            'ai_site': {
                'used': 0, 'total': 0, 'remaining': 0, 'bonus': 0,
                'percent': 0, 'text': '0/0', 'is_unlimited': False,
                'reset_at': None, 'lifetime': 0,
            },
            'cv_analysis': {
                'used': 0, 'total': 0, 'remaining': 0, 'bonus': 0,
                'percent': 0, 'text': '0/0', 'is_unlimited': False,
                'reset_at': None, 'lifetime': 0,
            },
            'features': {
                'remove_watermark': False,
                'custom_domain_allowed': False,
                'premium_templates_access': False,
            },
        }


# ============================================================
# 🆕🆕🆕 HELPERS SPÉCIFIQUES INDPNS
# ============================================================

def build_indpns_authorize_url(app) -> Tuple[str, str]:
    """
    Construit l'URL d'autorisation Indpns avec PKCE.
    
    Returns:
        Tuple (auth_url, code_verifier)
        - auth_url : URL complète à laquelle rediriger l'utilisateur
        - code_verifier : à stocker en session pour le callback
    
    Raises:
        ValueError si Indpns n'est pas configuré.
    """
    indpns_config = OAUTH_CONFIG.get('indpns', {})
    client_id = indpns_config.get('client_id')
    
    if not client_id:
        raise ValueError("INDPNS_CLIENT_ID non configuré")
    
    # Génère PKCE
    code_verifier, code_challenge = generate_pkce_pair()
    
    # Génère state (anti-CSRF)
    state = generate_state_token()
    
    # Récupère redirect_uri
    redirect_uri = app.config.get(
        'INDPNS_REDIRECT_URI',
        'https://forge.indpns.com/auth/indpns/callback'
    )
    
    # Construit l'URL
    params = {
        'client_id': client_id,
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': indpns_config.get('scope', 'openid profile email offline_access'),
        'state': state,
        'code_challenge': code_challenge,
        'code_challenge_method': 'S256',
    }
    
    auth_url = f"{indpns_config['authorize_url']}?{urlencode(params)}"
    
    logger.info(f"🔐 URL Indpns générée (state={state[:8]}...)")
    
    return auth_url, code_verifier


def exchange_indpns_code_for_tokens(
    app,
    code: str,
    code_verifier: str,
) -> Tuple[Optional[dict], Optional[str]]:
    """
    Échange un code d'autorisation Indpns contre des tokens.
    
    Args:
        app: Instance Flask
        code: Code d'autorisation reçu
        code_verifier: Code verifier PKCE
    
    Returns:
        Tuple (token_data, error_message)
        - token_data : dict avec access_token, refresh_token, id_token, etc.
        - error_message : str si erreur, sinon None
    """
    indpns_config = OAUTH_CONFIG.get('indpns', {})
    
    client_id = indpns_config.get('client_id')
    client_secret = indpns_config.get('client_secret')
    
    if not client_id or not client_secret:
        return None, "INDPNS_CLIENT_ID ou SECRET non configuré"
    
    redirect_uri = app.config.get(
        'INDPNS_REDIRECT_URI',
        'https://forge.indpns.com/auth/indpns/callback'
    )
    
    token_data = {
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': redirect_uri,
        'client_id': client_id,
        'client_secret': client_secret,
        'code_verifier': code_verifier,
    }
    
    try:
        response = requests.post(
            indpns_config['token_url'],
            data=token_data,
            headers={'Accept': 'application/json'},
            timeout=30
        )
        
        if response.status_code != 200:
            error_msg = f"Indpns /token a retourné {response.status_code}: {response.text[:200]}"
            logger.error(error_msg)
            return None, error_msg
        
        tokens = response.json()
        
        if not tokens.get('access_token'):
            return None, "Réponse Indpns sans access_token"
        
        logger.info("✅ Tokens Indpns obtenus avec succès")
        return tokens, None
    
    except requests.exceptions.Timeout:
        return None, "Timeout lors de l'appel à Indpns /token"
    except requests.exceptions.RequestException as e:
        return None, f"Erreur réseau Indpns /token: {str(e)}"
    except Exception as e:
        return None, f"Erreur inattendue Indpns /token: {str(e)}"


# Test système de nommage
try:
    test_file_naming_system()
except Exception as e:
    logger.debug(f"Test système de nommage différé: {e}")

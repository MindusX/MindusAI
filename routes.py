from flask import render_template, redirect, url_for, session, request, jsonify, abort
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
from forge_engine import ForgeEngine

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

# Variable globale pour le moteur de forge
forge_engine = None


def generate_state_token():
    """Génère un token d'état pour la sécurité OAuth"""
    return secrets.token_urlsafe(32)


def validate_state_token(state):
    """Valide le token d'état de la session"""
    saved_state = session.pop('oauth_state', None)
    if not saved_state or saved_state != state:
        return False
    return True


def login_required(f):
    """Décorateur pour protéger les routes qui nécessitent une authentification"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('user_id'):
            session['next_url'] = request.url
            return redirect(url_for('connect'))
        return f(*args, **kwargs)
    return decorated_function


def get_baserow_headers(app):
    """Retourne les headers pour l'API Baserow"""
    return {
        'Authorization': f"Token {app.config['BASEROW_TOKEN']}",
        'Content-Type': 'application/json'
    }


def find_user_by_platform_id(app, platform, platform_id):
    """Recherche un utilisateur dans Baserow par sa plateforme et son ID"""
    try:
        url = app.config['BASEROW_API_URL']
        
        # Construire l'URL de recherche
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
    """Crée ou met à jour un utilisateur dans Baserow"""
    try:
        # Vérifier si l'utilisateur existe déjà
        existing_user = find_user_by_platform_id(app, platform, user_data.get('platform_id'))
        
        # URL de l'API Baserow
        base_url = app.config['BASEROW_API_URL']
        
        # Préparer les données pour Baserow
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
        
        # Ajouter la date de création si c'est un nouvel utilisateur
        if not existing_user:
            baserow_data['Date_Creation'] = datetime.utcnow().isoformat()
        
        if existing_user:
            # CORRECTION: Utiliser PUT au lieu de PATCH pour Baserow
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
            # Création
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
    """Récupère l'email de l'utilisateur depuis la plateforme"""
    try:
        if platform == 'github':
            emails_response = requests.get(
                OAUTH_CONFIG['github']['emails_url'],
                headers={'Authorization': f'token {access_token}'}
            )
            if emails_response.status_code == 200:
                emails = emails_response.json()
                # Chercher l'email principal
                for email in emails:
                    if email.get('primary') and email.get('verified'):
                        return email.get('email')
                # Sinon prendre le premier email vérifié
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
    """Récupère tous les dépôts de l'utilisateur selon la plateforme"""
    try:
        repositories = []
        
        if platform == 'github':
            # Récupérer les dépôts GitHub (y compris ceux où l'utilisateur contribue)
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
            # Récupérer les projets GitLab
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
            # Récupérer les dépôts Bitbucket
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
                    # Récupérer le language principal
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
                        'stars': 0,  # Bitbucket n'a pas de stars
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
    """
    Récupère les dépôts récents de l'utilisateur depuis l'API de la plateforme.
    
    Args:
        platform (str): 'github', 'gitlab', ou 'bitbucket'
        access_token (str): Token d'accès OAuth
        limit (int): Nombre maximum de dépôts à retourner (défaut: 6)
    
    Returns:
        list: Liste des dépôts formatés pour l'affichage
    """
    try:
        repositories = []
        
        if platform == 'github':
            # Récupérer les dépôts GitHub récents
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
            # Récupérer les projets GitLab récents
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
            # Récupérer les dépôts Bitbucket récents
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


def init_routes(app):
    """Initialise toutes les routes de l'application"""
    global forge_engine
    
    # Initialisation du moteur de forge avec la clé Gemini
    gemini_api_key = app.config.get('GOOGLE_API_KEY')
    if gemini_api_key:
        forge_engine = ForgeEngine(gemini_api_key)
        logger.info("Moteur de forge initialisé avec succès")
    else:
        logger.warning("Clé API Gemini manquante - fonctionnalité de forge désactivée")
    
    # Configuration OAuth avec les valeurs de l'application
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
        """Redirige vers la plateforme OAuth pour l'authentification"""
        if platform not in OAUTH_CONFIG:
            abort(404)
        
        # Générer un état pour la sécurité
        state = generate_state_token()
        session['oauth_state'] = state
        
        # Construire l'URL de redirection
        config = OAUTH_CONFIG[platform]
        redirect_uri = f"{app.config['OAUTH_REDIRECT_BASE']}/auth/{platform}/callback"
        
        params = {
            'client_id': config['client_id'],
            'redirect_uri': redirect_uri,
            'scope': config['scope'],
            'state': state,
            'response_type': 'code'
        }
        
        # Paramètres supplémentaires pour certaines plateformes
        if platform == 'bitbucket':
            params['response_type'] = 'code'
        
        auth_url = f"{config['authorize_url']}?{urlencode(params)}"
        
        logger.info(f"Redirection OAuth {platform}: {auth_url}")
        return redirect(auth_url)
    
    @app.route('/auth/<platform>/callback')
    def oauth_callback(platform):
        """Callback après authentification OAuth"""
        if platform not in OAUTH_CONFIG:
            abort(404)
        
        # Vérifier les paramètres
        code = request.args.get('code')
        state = request.args.get('state')
        error = request.args.get('error')
        
        if error:
            logger.error(f"Erreur OAuth {platform}: {error}")
            return redirect(url_for('connect', error=error))
        
        if not code:
            logger.error(f"Pas de code OAuth pour {platform}")
            return redirect(url_for('connect', error='no_code'))
        
        # Valider l'état
        if not validate_state_token(state):
            logger.error(f"État OAuth invalide pour {platform}")
            return redirect(url_for('connect', error='invalid_state'))
        
        try:
            config = OAUTH_CONFIG[platform]
            redirect_uri = f"{app.config['OAUTH_REDIRECT_BASE']}/auth/{platform}/callback"
            
            # Échanger le code contre un token
            token_data = {
                'client_id': config['client_id'],
                'client_secret': config['client_secret'],
                'code': code,
                'redirect_uri': redirect_uri,
                'grant_type': 'authorization_code'
            }
            
            headers = {'Accept': 'application/json'}
            
            # Format spécifique pour Bitbucket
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
            
            # Récupérer les informations de l'utilisateur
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
            
            # Extraire les données selon la plateforme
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
                # Récupérer l'email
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
                # Récupérer l'email
                user_data['email'] = get_user_email(platform, access_token)
            
            # Créer ou mettre à jour l'utilisateur dans Baserow
            baserow_user = create_or_update_user(app, user_data, platform)
            
            if baserow_user:
                # Stocker les informations dans la session
                session['user_id'] = baserow_user.get('id')
                session['user_email'] = user_data.get('email')
                session['user_name'] = user_data.get('name', user_data.get('username'))
                session['user_platform'] = platform
                session['user_avatar'] = user_data.get('avatar_url')
                session['access_token'] = access_token  # Stocker le token pour les appels API
                session['logged_in'] = True
                session.permanent = True
                
                logger.info(f"Connexion réussie: {user_data.get('email')} via {platform}")
                
                # Rediriger vers le dashboard
                return redirect(app.config['DASHBOARD_URL'])
            else:
                logger.error(f"Erreur sauvegarde Baserow pour {platform}")
                return redirect(url_for('connect', error='database_error'))
                
        except Exception as e:
            logger.error(f"Exception OAuth {platform}: {str(e)}")
            return redirect(url_for('connect', error='server_error'))
    
    @app.route('/auth/logout')
    def logout():
        """Déconnexion"""
        session.clear()
        return redirect(url_for('index'))
    
    # Routes protégées
    @app.route('/dashboard')
    @login_required
    def dashboard():
        """Page dashboard après connexion avec récupération dynamique des projets"""
        # Récupérer les informations utilisateur de la session
        user_info = {
            'email': session.get('user_email'),
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar'),
            'username': session.get('username')
        }
        
        # Récupérer le token d'accès
        access_token = session.get('access_token')
        platform = session.get('user_platform')
        
        # Récupérer les dépôts récents (limite à 6 pour le dashboard)
        repos = []
        if access_token and platform:
            repos = get_user_repos(platform, access_token, limit=6)
            logger.info(f"Dépôts récupérés pour {user_info.get('email')}: {len(repos)} projets")
        else:
            logger.warning(f"Token ou plateforme manquant pour {user_info.get('email')}")
        
        # Compter les statistiques
        stats = {
            'total': len(repos),
            'public': len([r for r in repos if not r.get('private', True)]),
            'private': len([r for r in repos if r.get('private', False)]),
            'languages': {}
        }
        
        # Compter les languages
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
    
    @app.route('/all_project')
    @login_required
    def all_project():
        """Page affichant tous les dépôts de l'utilisateur"""
        try:
            # Récupérer les informations utilisateur de la session
            user_info = {
                'email': session.get('user_email'),
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username')
            }
            
            # Récupérer l'utilisateur de Baserow pour obtenir le token
            baserow_url = app.config['BASEROW_API_URL']
            headers = {'Authorization': f"Token {app.config['BASEROW_TOKEN']}"}
            
            # Chercher l'utilisateur dans Baserow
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
                # Récupérer tous les dépôts (sans limite)
                repositories = get_user_repositories(
                    user_info['platform'], 
                    access_token,
                    user_info.get('username')
                )
            else:
                repositories = []
                logger.warning(f"Token non trouvé pour {user_info['email']}")
            
            # Statistiques
            stats = {
                'total': len(repositories),
                'public': len([r for r in repositories if not r.get('private', True)]),
                'private': len([r for r in repositories if r.get('private', False)]),
                'languages': {}
            }
            
            # Compter les languages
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
        """Page de gestion des clés API"""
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
        """Page de documentation"""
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
        """Page de documentation API"""
        user_info = {
            'email': session.get('user_email'),
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar')
        }
        return render_template('api_docs.html', user=user_info)
    
    # Route pour vérifier l'état de la session (API)
    @app.route('/api/session-status')
    def session_status():
        """Vérifie si l'utilisateur est connecté"""
        return jsonify({
            'logged_in': session.get('logged_in', False),
            'user': {
                'email': session.get('user_email'),
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar')
            } if session.get('logged_in') else None
        })
    
    # NOUVELLE ROUTE : API Forge pour générer et pousser du code
    @app.route('/api/forge/execute', methods=['POST'])
    @login_required
    def forge_execute():
        """
        Exécute la génération de code par l'IA et le push vers le dépôt.
        Body JSON attendu :
        {
            "prompt": "Crée une API REST avec Flask",
            "platform": "github",
            "repository": {
                "owner": "username",
                "repo": "repo-name"
            },
            "branch": "main",
            "project_context": "Optionnel"
        }
        """
        if not forge_engine:
            return jsonify({
                'success': False,
                'error': 'Moteur de forge non disponible - Clé API Gemini manquante'
            }), 503
        
        try:
            data = request.get_json()
            
            # Validation des paramètres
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
            
            # Vérifier que la plateforme est supportée
            if platform not in ['github', 'gitlab', 'bitbucket']:
                return jsonify({
                    'success': False,
                    'error': f'Plateforme non supportée : {platform}'
                }), 400
            
            # Récupérer le token d'accès de l'utilisateur
            access_token = session.get('access_token')
            if not access_token:
                return jsonify({
                    'success': False,
                    'error': 'Utilisateur non authentifié'
                }), 401
            
            # Construire l'identifiant du dépôt selon la plateforme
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
            
            # Vérifier les identifiants requis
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
            
            # Exécuter la forge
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
    
    # Route pour lister les dépôts de l'utilisateur (API)
    @app.route('/api/forge/repositories')
    @login_required
    def forge_repositories():
        """
        Récupère la liste des dépôts de l'utilisateur connecté.
        """
        try:
            platform = session.get('user_platform')
            access_token = session.get('access_token')
            
            if not platform or not access_token:
                return jsonify({
                    'success': False,
                    'error': 'Utilisateur non authentifié'
                }), 401
            
            repositories = get_user_repositories(platform, access_token, session.get('user_name'))
            
            # Formater la réponse selon la plateforme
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

"""
Routes - Routes de l'application MindusForge
Contient uniquement les routes qui communiquent avec l'interface.
La logique métier est dans handlers.py
Version migrée vers PostgreSQL avec gestion des sessions de chat
"""

from flask import render_template, redirect, url_for, session, request, jsonify, Response, stream_with_context, abort
from datetime import datetime
import json
import uuid
import logging
import secrets
import requests
from urllib.parse import urlencode

from handlers import (
    login_required, get_oauth_config, generate_state_token, validate_state_token,
    create_or_update_user, get_user_email, get_user_repos, get_user_repositories,
    init_engines, get_forge_engine, get_chat_engine, update_oauth_config,
    save_chat_message, get_conversation_history, get_conversation_messages_for_ai,
    get_user_conversations, delete_conversation, delete_all_user_conversations,
    update_conversation_title, OAUTH_CONFIG, get_user_info_from_platform,
    get_user_full_profile, get_baserow_headers
)

# Importer les nouveaux modules
from api_keys_handlers import (
    generate_api_key, create_api_key_in_baserow, get_user_api_keys,
    delete_api_key_in_baserow, update_last_access, validate_api_key
)
from settings_handlers import (
    get_user_settings_from_baserow, update_user_settings_in_baserow, get_default_settings
)

# Importer les modèles PostgreSQL
from models import db, User, ChatSession, ChatMessage

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def get_user_email_directly_from_baserow(app, user_id):
    """
    Récupère l'email directement depuis PostgreSQL (sans passer par la session)
    Version corrigée pour utiliser SQLAlchemy
    """
    try:
        user = User.query.get(user_id)
        
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé dans PostgreSQL")
            return None
        
        # Priorité à Custom_Email, sinon Email
        email = user.custom_email or user.email
        
        # Filtrer les emails noreply GitHub
        if email and '@users.noreply.github.com' in email:
            logger.info(f"Email noreply GitHub ignoré: {email}")
            return None
        
        if email and email != '':
            logger.info(f"Email récupéré directement de PostgreSQL: {email}")
            return email
        
        logger.info(f"Aucun email trouvé pour user {user_id}")
        return None
    except Exception as e:
        logger.error(f"Exception récupération email directe: {str(e)}")
        return None


def init_routes(app):
    """Initialise toutes les routes de l'application"""
    
    # Initialisation des moteurs
    deepseek_api_key = app.config.get('DEEPSEEK_API_KEY')
    init_engines(deepseek_api_key)
    
    # Configuration OAuth
    update_oauth_config(app)
    
    # ==================== ROUTES PUBLIQUES ====================
    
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
    
    # ==================== ROUTES API KEYS PAGE ====================
    
    @app.route('/api-keys')
    @login_required
    def api_keys_page():
        """Page de gestion des clés API"""
        user_info = {
            'email': session.get('user_email'),
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar')
        }
        return render_template('api_keys.html', user=user_info)
    
    # ==================== ROUTES OAuth ====================
    
    @app.route('/auth/reconnect')
    @login_required
    def reconnect():
        platform = session.get('user_platform')
        if platform:
            session.clear()
            return redirect(url_for('oauth_login', platform=platform))
        return redirect(url_for('connect'))
    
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
                    auth=(config['client_id'], config['client_secret']),
                    timeout=30
                )
            else:
                token_response = requests.post(
                    config['token_url'],
                    data=token_data,
                    headers=headers,
                    timeout=30
                )
            
            if token_response.status_code != 200:
                logger.error(f"Erreur récupération token {platform}: {token_response.status_code}")
                return redirect(url_for('connect', error='token_error'))
            
            token_json = token_response.json()
            access_token = token_json.get('access_token')
            refresh_token = token_json.get('refresh_token')
            
            if not access_token:
                logger.error(f"Pas de token d'accès pour {platform}")
                return redirect(url_for('connect', error='no_token'))
            
            user_data = get_user_info_from_platform(platform, access_token)
            
            if not user_data:
                logger.error(f"Erreur récupération infos user {platform}")
                return redirect(url_for('connect', error='userinfo_error'))
            
            logger.info(f"User data récupéré: platform_id={user_data.get('platform_id')}, username={user_data.get('username')}, email={user_data.get('email')}")
            
            user_data['access_token'] = access_token
            user_data['refresh_token'] = refresh_token
            
            baserow_user = create_or_update_user(app, user_data, platform)
            
            if baserow_user:
                user_email = user_data.get('email')
                
                if not user_email or user_email == '':
                    if platform == 'github':
                        user_email = f"{user_data.get('username')}@users.noreply.github.com"
                        logger.info(f"Email GitHub privé, utilisation: {user_email}")
                    elif platform == 'gitlab':
                        user_email = f"{user_data.get('username')}@gitlab.com"
                    elif platform == 'bitbucket':
                        user_email = f"{user_data.get('username')}@bitbucket.org"
                    else:
                        user_email = f"{user_data.get('username')}@mindusforge.dev"
                
                session['user_id'] = baserow_user.get('id')
                session['user_email'] = user_email
                session['user_name'] = user_data.get('name', user_data.get('username'))
                session['user_platform'] = platform
                session['user_avatar'] = user_data.get('avatar_url')
                session['access_token'] = access_token
                session['logged_in'] = True
                session['has_custom_email'] = False
                session.permanent = True
                
                # Initialiser les paramètres par défaut
                default_settings = get_default_settings()
                for key, value in default_settings.items():
                    if key not in session:
                        session[key] = value
                
                logger.info(f"Connexion réussie: {session.get('user_email')} via {platform}")
                
                return redirect(app.config['DASHBOARD_URL'])
            else:
                logger.error(f"Erreur sauvegarde utilisateur pour {platform}")
                return redirect(url_for('connect', error='database_error'))
                
        except Exception as e:
            logger.error(f"Exception OAuth {platform}: {str(e)}")
            return redirect(url_for('connect', error='server_error'))
    
    @app.route('/auth/logout')
    def logout():
        session.clear()
        return redirect(url_for('index'))
    
    # ==================== ROUTES PROTÉGÉES ====================
    
    @app.route('/dashboard')
    @login_required
    def dashboard():
        user_id = session.get('user_id')
        user_name = session.get('user_name')
        user_platform = session.get('user_platform')
        user_avatar = session.get('user_avatar')
        
        # CORRECTION: Utiliser PostgreSQL au lieu de Baserow
        user_email = None
        if user_id:
            try:
                user = User.query.get(user_id)
                if user:
                    email = user.custom_email or user.email
                    if email and email != '' and '@users.noreply.github.com' not in email:
                        user_email = email
                        session['user_email'] = email
                        session['has_custom_email'] = True
                        session.modified = True
                        logger.info(f"Email chargé depuis PostgreSQL: {email}")
                    else:
                        logger.info(f"Aucun email valide dans PostgreSQL pour user {user_id}")
            except Exception as e:
                logger.error(f"Exception chargement email: {e}")
        
        logger.info(f"Dashboard - Email final: {user_email}")
        
        user_info = {
            'email': user_email,
            'name': user_name,
            'platform': user_platform,
            'avatar': user_avatar,
            'username': session.get('username')
        }
        
        access_token = session.get('access_token')
        platform = session.get('user_platform')
        
        repos = []
        if access_token and platform:
            repos = get_user_repos(platform, access_token, limit=6)
        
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
    
    @app.route('/parametre')
    @login_required
    def parametre():
        user_id = session.get('user_id')
        user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
        
        user_info = {
            'email': user_email,
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar')
        }
        return render_template('parametre.html', user=user_info)
    
    @app.route('/mindus_forge')
    @login_required
    def mindus_forge():
        return render_template('mindus_forge.html')
    
    @app.route('/mindus_forge/<conversation_id>')
    @login_required
    def mindus_forge_conversation(conversation_id):
        return render_template('mindus_forge.html')
    
    @app.route('/all_project')
    @login_required
    def all_project():
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username')
            }
            
            # Récupérer l'access_token depuis PostgreSQL
            access_token = None
            if user_id:
                user = User.query.get(user_id)
                if user:
                    access_token = user.access_token
            
            if access_token:
                repositories = get_user_repositories(
                    user_info['platform'], 
                    access_token,
                    user_info.get('username')
                )
            else:
                repositories = []
            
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
    
    # ==================== ROUTES PROFIL STATUS ====================
    
    @app.route('/api/user/profile-status')
    @login_required
    def profile_status():
        """Vérifie si l'utilisateur a complété son profil"""
        user_id = session.get('user_id')
        
        # CORRECTION: Utiliser PostgreSQL
        user_email = None
        if user_id:
            try:
                user = User.query.get(user_id)
                if user:
                    email = user.custom_email or user.email
                    if email and '@users.noreply.github.com' not in email:
                        user_email = email
            except Exception as e:
                logger.error(f"Erreur récupération email: {e}")
        
        user_name = session.get('user_name', '')
        user_bio = session.get('user_bio', '')
        
        logger.info(f"Profile status - Email depuis PostgreSQL: {user_email}")
        
        needs_email = not user_email or user_email == ''
        
        missing_fields = []
        if needs_email:
            missing_fields.append('email')
        if not user_name or user_name == '':
            missing_fields.append('name')
        if not user_bio or user_bio == '':
            missing_fields.append('bio')
        
        is_complete = not needs_email and user_name and user_name != ''
        
        return jsonify({
            'success': True,
            'is_complete': is_complete,
            'missing_fields': missing_fields,
            'needs_email': needs_email,
            'has_custom_email': user_email is not None,
            'current_email': user_email
        })
    
    # ==================== ROUTES EMAIL UTILISATEUR ====================
    
    @app.route('/api/user/email', methods=['GET', 'PUT'])
    @login_required
    def user_email():
        """Récupère ou met à jour l'email de l'utilisateur"""
        user_id = session.get('user_id')
        
        if request.method == 'GET':
            # CORRECTION: Utiliser PostgreSQL
            user_email = None
            if user_id:
                try:
                    user = User.query.get(user_id)
                    if user:
                        email = user.custom_email or user.email
                        if email and '@users.noreply.github.com' not in email:
                            user_email = email
                except Exception as e:
                    logger.error(f"Erreur récupération email: {e}")
            
            logger.info(f"GET email - Email depuis PostgreSQL: {user_email}")
            
            return jsonify({
                'success': True,
                'email': user_email,
                'has_custom_email': user_email is not None,
                'needs_update': not user_email
            })
        
        # PUT - Mettre à jour l'email
        try:
            data = request.get_json()
            new_email = data.get('email', '').strip()
            
            if not new_email or '@' not in new_email:
                return jsonify({'success': False, 'error': 'Invalid email address'}), 400
            
            platform = session.get('user_platform')
            access_token = session.get('access_token')
            
            if not user_id or not platform:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            # CORRECTION: Mettre à jour directement dans PostgreSQL
            user = User.query.get(user_id)
            if user:
                user.custom_email = new_email
                user.email = new_email
                user.email_configured = True
                db.session.commit()
                
                # METTRE À JOUR LA SESSION IMMÉDIATEMENT
                session['user_email'] = new_email
                session['has_custom_email'] = True
                session.modified = True
                
                logger.info(f"Email mis à jour avec succès pour user {user_id}: {new_email}")
                return jsonify({'success': True, 'email': new_email})
            else:
                # Fallback: utiliser create_or_update_user
                user_data = {
                    'platform_id': session.get('platform_id'),
                    'username': session.get('user_name'),
                    'name': session.get('user_name'),
                    'avatar_url': session.get('user_avatar'),
                    'profile_url': session.get('profile_url'),
                    'email': new_email,
                    'has_custom_email': True,
                    'custom_email': new_email,
                    'access_token': access_token,
                    'refresh_token': session.get('refresh_token')
                }
                
                baserow_user = create_or_update_user(app, user_data, platform)
                
                if baserow_user:
                    session['user_email'] = new_email
                    session['has_custom_email'] = True
                    session.modified = True
                    logger.info(f"Email mis à jour avec succès: {new_email}")
                    return jsonify({'success': True, 'email': new_email})
                else:
                    return jsonify({'success': False, 'error': 'Error saving to database'}), 500
            
        except Exception as e:
            logger.error(f"Error updating email: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/check-email')
    @login_required
    def check_user_email():
        """Vérifie si l'utilisateur a un email valide"""
        user_id = session.get('user_id')
        
        # CORRECTION: Utiliser PostgreSQL
        user_email = None
        if user_id:
            try:
                user = User.query.get(user_id)
                if user:
                    email = user.custom_email or user.email
                    if email and '@users.noreply.github.com' not in email:
                        user_email = email
            except Exception as e:
                logger.error(f"Erreur récupération email: {e}")
        
        needs_email = not user_email or user_email == ''
        
        return jsonify({
            'needs_email': needs_email,
            'has_custom_email': user_email is not None,
            'current_email': user_email
        })
    
    # ==================== ROUTES PROFIL ====================
    
    @app.route('/api/user/profile', methods=['GET', 'PUT'])
    @login_required
    def user_profile():
        """Récupère ou met à jour le profil utilisateur"""
        user_id = session.get('user_id')
        
        if request.method == 'GET':
            # CORRECTION: Utiliser PostgreSQL directement
            user = User.query.get(user_id) if user_id else None
            
            # Récupérer l'email directement
            user_email = None
            if user:
                email = user.custom_email or user.email
                if email and '@users.noreply.github.com' not in email:
                    user_email = email
            
            if user:
                return jsonify({
                    'success': True,
                    'name': user.name or session.get('user_name', ''),
                    'username': user.username or session.get('user_name', ''),
                    'platform': user.platform or session.get('user_platform', ''),
                    'email': user_email,
                    'has_custom_email': user_email is not None,
                    'bio': user.bio or '',
                    'website': user.website or '',
                    'company': user.company or '',
                    'location': user.location or '',
                    'phone': user.phone or '',
                    'email_notifications': user.email_notifications if user.email_notifications is not None else True,
                    'push_notifications': user.push_notifications if user.push_notifications is not None else True,
                    'two_factor_enabled': False,
                    'default_model': user.default_model or 'openrouter/free',
                    'theme': user.theme or 'light',
                    'language': user.language or 'en',
                    'code_editor_theme': user.code_editor_theme or 'vs-dark',
                    'auto_save': user.auto_save if user.auto_save is not None else True,
                    'max_tokens': user.max_tokens or 4096,
                    'temperature': user.temperature or 0.7
                })
            
            return jsonify({
                'success': True,
                'name': session.get('user_name', ''),
                'username': session.get('user_name', ''),
                'platform': session.get('user_platform', ''),
                'email': user_email,
                'has_custom_email': user_email is not None,
                'bio': session.get('user_bio', ''),
                'website': session.get('user_website', ''),
                'company': session.get('user_company', ''),
                'location': session.get('user_location', ''),
                'phone': session.get('user_phone', ''),
                'email_notifications': session.get('email_notifications', True),
                'push_notifications': session.get('push_notifications', True),
                'two_factor_enabled': session.get('two_factor_enabled', False),
                'default_model': session.get('default_model', 'openrouter/free'),
                'theme': session.get('theme', 'light'),
                'language': session.get('language', 'en'),
                'code_editor_theme': session.get('code_editor_theme', 'vs-dark'),
                'auto_save': session.get('auto_save', True),
                'max_tokens': session.get('max_tokens', 4096),
                'temperature': session.get('temperature', 0.7)
            })
        
        # PUT - Mettre à jour le profil
        try:
            data = request.get_json()
            
            # CORRECTION: Mettre à jour directement dans PostgreSQL
            user = User.query.get(user_id) if user_id else None
            
            if user:
                if 'name' in data:
                    user.name = data['name']
                    session['user_name'] = data['name']
                if 'bio' in data:
                    user.bio = data['bio']
                    session['user_bio'] = data['bio']
                if 'website' in data:
                    user.website = data['website']
                    session['user_website'] = data['website']
                if 'company' in data:
                    user.company = data['company']
                    session['user_company'] = data['company']
                if 'location' in data:
                    user.location = data['location']
                    session['user_location'] = data['location']
                if 'phone' in data:
                    user.phone = data['phone']
                    session['user_phone'] = data['phone']
                if 'email_notifications' in data:
                    user.email_notifications = data['email_notifications']
                    session['email_notifications'] = data['email_notifications']
                if 'push_notifications' in data:
                    user.push_notifications = data['push_notifications']
                    session['push_notifications'] = data['push_notifications']
                if 'default_model' in data:
                    user.default_model = data['default_model']
                    session['default_model'] = data['default_model']
                if 'theme' in data:
                    user.theme = data['theme']
                    session['theme'] = data['theme']
                if 'language' in data:
                    user.language = data['language']
                    session['language'] = data['language']
                if 'code_editor_theme' in data:
                    user.code_editor_theme = data['code_editor_theme']
                    session['code_editor_theme'] = data['code_editor_theme']
                if 'auto_save' in data:
                    user.auto_save = data['auto_save']
                    session['auto_save'] = data['auto_save']
                if 'max_tokens' in data:
                    user.max_tokens = data['max_tokens']
                    session['max_tokens'] = data['max_tokens']
                if 'temperature' in data:
                    user.temperature = data['temperature']
                    session['temperature'] = data['temperature']
                
                db.session.commit()
                session.modified = True
                logger.info(f"Profil mis à jour pour user {user_id}")
            else:
                # Fallback: utiliser l'ancienne méthode
                update_data = {}
                field_mapping = {
                    'name': 'Nom',
                    'bio': 'Bio',
                    'website': 'Website',
                    'company': 'Company',
                    'location': 'Location',
                    'phone': 'Phone',
                    'email_notifications': 'Email_Notifications',
                    'push_notifications': 'Push_Notifications',
                    'default_model': 'Default_Model',
                    'theme': 'Theme',
                    'language': 'Language',
                    'code_editor_theme': 'Code_Editor_Theme',
                    'auto_save': 'Auto_Save',
                    'max_tokens': 'Max_Tokens',
                    'temperature': 'Temperature'
                }
                
                for frontend_field, baserow_field in field_mapping.items():
                    if frontend_field in data:
                        update_data[baserow_field] = data[frontend_field]
                        session[frontend_field] = data[frontend_field]
                
                if update_data and user_id:
                    success = update_user_settings_in_baserow(app, user_id, update_data)
                    if not success:
                        logger.warning(f"Erreur mise à jour pour user {user_id}")
            
            return jsonify({'success': True})
            
        except Exception as e:
            logger.error(f"Error updating profile: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/change-password', methods=['POST'])
    @login_required
    def change_password():
        try:
            data = request.get_json()
            return jsonify({'success': True, 'message': 'Password changed successfully'})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== ROUTES API KEYS ====================
    
    @app.route('/api/user/api-keys', methods=['GET', 'POST'])
    @login_required
    def user_api_keys():
        """Gère les clés API (liste et création)"""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        if request.method == 'GET':
            keys = get_user_api_keys(app, user_id)
            safe_keys = []
            for key in keys:
                safe_keys.append({
                    'id': key.get('id'),
                    'name': key.get('Nom'),
                    'created_at': key.get('Date_Creation'),
                    'last_used': key.get('Dernier_Acces'),
                    'status': key.get('Statut', 'active'),
                    'scopes': key.get('Scopes', 'read')
                })
            return jsonify({'success': True, 'api_keys': safe_keys})
        
        try:
            data = request.get_json()
            name = data.get('name', '').strip()
            
            if not name:
                return jsonify({'success': False, 'error': 'Name is required'}), 400
            
            raw_key, hashed_key = generate_api_key('mf')
            scopes = data.get('scopes', 'read')
            key_record = create_api_key_in_baserow(app, user_id, name, hashed_key, scopes)
            
            if key_record:
                return jsonify({
                    'success': True,
                    'api_key': {
                        'id': key_record.get('id'),
                        'name': name,
                        'key': raw_key,
                        'created_at': key_record.get('Date_Creation'),
                        'scopes': scopes
                    }
                })
            else:
                return jsonify({'success': False, 'error': 'Error creating API key'}), 500
                
        except Exception as e:
            logger.error(f"Error creating API key: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/api-keys/<int:key_id>', methods=['DELETE'])
    @login_required
    def delete_user_api_key(key_id):
        """Supprime une clé API"""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        try:
            keys = get_user_api_keys(app, user_id)
            key_ids = [k.get('id') for k in keys]
            
            if key_id not in key_ids:
                return jsonify({'success': False, 'error': 'API key not found'}), 404
            
            if delete_api_key_in_baserow(app, key_id):
                return jsonify({'success': True})
            else:
                return jsonify({'success': False, 'error': 'Error deleting API key'}), 500
                
        except Exception as e:
            logger.error(f"Error deleting API key: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== ROUTES CONNECTED ACCOUNTS ====================
    
    @app.route('/api/user/connected-accounts')
    @login_required
    def connected_accounts():
        platform = session.get('user_platform')
        user_email = session.get('user_email')
        
        accounts = [{
            'platform': platform,
            'username': session.get('user_name'),
            'email': user_email,
            'primary': True,
            'connected_at': datetime.utcnow().isoformat()
        }]
        
        return jsonify({'success': True, 'accounts': accounts})
    
    # ==================== ROUTES SESSIONS ====================
    
    @app.route('/api/user/sessions')
    @login_required
    def user_sessions():
        sessions = [{
            'id': 'current',
            'device': 'Current browser',
            'browser': request.user_agent.browser if request.user_agent else 'Unknown',
            'os': request.user_agent.platform if request.user_agent else 'Unknown',
            'ip': request.remote_addr,
            'last_active': datetime.utcnow().isoformat(),
            'current': True
        }]
        return jsonify({'success': True, 'sessions': sessions})
    
    @app.route('/api/user/revoke-session', methods=['POST'])
    @login_required
    def revoke_session():
        data = request.get_json()
        session_id = data.get('session_id')
        
        if session_id == 'current':
            return jsonify({'success': False, 'error': 'Cannot revoke current session'}), 400
        
        return jsonify({'success': True, 'message': 'Session revoked'})
    
    # ==================== ROUTES DATA ====================
    
    @app.route('/api/user/data-export', methods=['POST'])
    @login_required
    def export_user_data():
        user_id = session.get('user_id')
        user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
        
        user_settings = get_user_settings_from_baserow(app, user_id) if user_id else {}
        api_keys = get_user_api_keys(app, user_id) if user_id else []
        
        export_data = {
            'user': {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'export_date': datetime.utcnow().isoformat()
            },
            'settings': user_settings,
            'api_keys': [{'id': k.get('id'), 'name': k.get('Nom'), 'created_at': k.get('Date_Creation')} for k in api_keys]
        }
        
        import json as json_lib
        json_str = json_lib.dumps(export_data, indent=2, default=str)
        
        return Response(
            json_str,
            mimetype='application/json',
            headers={'Content-Disposition': f'attachment; filename=mindus_export_{datetime.utcnow().strftime("%Y%m%d")}.json'}
        )
    
    @app.route('/api/user/delete-account', methods=['POST'])
    @login_required
    def delete_account():
        confirmation = request.get_json().get('confirmation', '')
        
        if confirmation != 'DELETE':
            return jsonify({'success': False, 'error': 'Invalid confirmation'}), 400
        
        session.clear()
        return jsonify({'success': True, 'redirect': '/auth/logout'})
    
    # ==================== ROUTES NOTIFICATIONS ====================
    
    @app.route('/api/user/notifications', methods=['GET', 'PUT'])
    @login_required
    def user_notifications():
        if request.method == 'GET':
            return jsonify({
                'success': True,
                'email_notifications': session.get('email_notifications', True),
                'push_notifications': session.get('push_notifications', True)
            })
        
        try:
            data = request.get_json()
            if 'email_notifications' in data:
                session['email_notifications'] = data['email_notifications']
            if 'push_notifications' in data:
                session['push_notifications'] = data['push_notifications']
            
            user_id = session.get('user_id')
            if user_id:
                # CORRECTION: Mettre à jour directement dans PostgreSQL
                user = User.query.get(user_id)
                if user:
                    if 'email_notifications' in data:
                        user.email_notifications = data['email_notifications']
                    if 'push_notifications' in data:
                        user.push_notifications = data['push_notifications']
                    db.session.commit()
            
            return jsonify({'success': True})
            
        except Exception as e:
            logger.error(f"Error updating notifications: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== ROUTES PREFERENCES ====================
    
    @app.route('/api/user/preferences', methods=['GET', 'PUT'])
    @login_required
    def user_preferences():
        if request.method == 'GET':
            return jsonify({
                'success': True,
                'default_model': session.get('default_model', 'openrouter/free'),
                'theme': session.get('theme', 'light'),
                'language': session.get('language', 'en'),
                'code_editor_theme': session.get('code_editor_theme', 'vs-dark'),
                'auto_save': session.get('auto_save', True),
                'max_tokens': session.get('max_tokens', 4096),
                'temperature': session.get('temperature', 0.7)
            })
        
        try:
            data = request.get_json()
            preference_fields = ['default_model', 'theme', 'language', 'code_editor_theme', 'auto_save', 'max_tokens', 'temperature']
            
            user_id = session.get('user_id')
            user = User.query.get(user_id) if user_id else None
            
            for field in preference_fields:
                if field in data:
                    session[field] = data[field]
                    if user:
                        mapping = {
                            'default_model': 'default_model',
                            'theme': 'theme',
                            'language': 'language',
                            'code_editor_theme': 'code_editor_theme',
                            'auto_save': 'auto_save',
                            'max_tokens': 'max_tokens',
                            'temperature': 'temperature'
                        }
                        if field in mapping:
                            setattr(user, mapping[field], data[field])
            
            if user:
                db.session.commit()
            
            return jsonify({'success': True})
            
        except Exception as e:
            logger.error(f"Error updating preferences: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== ROUTES DEBUG ====================
    
    @app.route('/api/debug/session')
    @login_required
    def debug_session():
        return jsonify({
            'user_id': session.get('user_id'),
            'user_email': session.get('user_email'),
            'user_name': session.get('user_name'),
            'user_platform': session.get('user_platform'),
            'user_avatar': session.get('user_avatar'),
            'logged_in': session.get('logged_in'),
            'has_custom_email': session.get('has_custom_email', False),
            'session_keys': list(session.keys())
        })
    
    @app.route('/api/debug/baserow-email')
    @login_required
    def debug_baserow_email():
        """Debug: récupère directement l'email depuis PostgreSQL"""
        user_id = session.get('user_id')
        email = get_user_email_directly_from_baserow(app, user_id) if user_id else None
        
        return jsonify({
            'user_id': user_id,
            'email_from_db': email,
            'session_email': session.get('user_email')
        })
    
    # ==================== API CHAT (LEGACY - Compatibilité) ====================
    
    @app.route('/api/gemini/chat/message', methods=['POST'])
    @login_required
    def chat_message():
        chat_engine = get_chat_engine()
        if not chat_engine:
            return jsonify({'success': False, 'error': 'Chat engine not available'}), 503
        
        try:
            data = request.get_json()
            prompt = data.get('prompt', '')
            conversation_id = data.get('conversation_id')
            
            if not prompt:
                return jsonify({'success': False, 'error': 'Empty message'}), 400
            
            if not conversation_id:
                conversation_id = str(uuid.uuid4())
            
            user_id = str(session.get('user_id'))
            
            user_msg_saved = save_chat_message(app, user_id, conversation_id, 'user', prompt, '')
            if not user_msg_saved:
                logger.error("Failed to save user message")
                return jsonify({'success': False, 'error': 'Failed to save message'}), 500
            
            ai_history = get_conversation_messages_for_ai(app, user_id, conversation_id, limit=50)
            result = chat_engine.send_message(prompt, ai_history)
            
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
                return jsonify({
                    'success': False,
                    'error': result.get('error', 'AI Error')
                }), 500
                
        except Exception as e:
            logger.error(f"Error in chat_message: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/message/stream', methods=['POST'])
    @login_required
    def chat_message_stream():
        chat_engine = get_chat_engine()
        if not chat_engine:
            return jsonify({'success': False, 'error': 'Chat engine not available'}), 503
        
        try:
            data = request.get_json()
            prompt = data.get('prompt', '')
            conversation_id = data.get('conversation_id')
            
            if not prompt:
                return jsonify({'success': False, 'error': 'Empty message'}), 400
            
            if not conversation_id:
                conversation_id = str(uuid.uuid4())
            
            user_id = str(session.get('user_id'))
            
            save_chat_message(app, user_id, conversation_id, 'user', prompt, '')
            ai_history = get_conversation_messages_for_ai(app, user_id, conversation_id, limit=50)
            
            def generate():
                full_response = ""
                try:
                    # Utiliser stream_message_realtime (disponible dans chat_engine)
                    for chunk in chat_engine.stream_message_realtime(prompt, ai_history):
                        if chunk:
                            full_response += chunk
                            yield f"data: {json.dumps({'chunk': chunk, 'conversation_id': conversation_id})}\n\n"
                    
                    if full_response:
                        save_chat_message(app, user_id, conversation_id, 'assistant', full_response, '')
                    
                    yield f"data: {json.dumps({'done': True, 'conversation_id': conversation_id})}\n\n"
                    
                except AttributeError:
                    # Fallback si la méthode n'existe pas
                    logger.warning("stream_message_realtime not available, using fallback")
                    result = chat_engine.send_message(prompt, ai_history)
                    if result.get('success'):
                        full_response = result.get('response', '')
                        save_chat_message(app, user_id, conversation_id, 'assistant', full_response, '')
                        yield f"data: {json.dumps({'chunk': full_response, 'conversation_id': conversation_id})}\n\n"
                        yield f"data: {json.dumps({'done': True, 'conversation_id': conversation_id})}\n\n"
                except Exception as e:
                    logger.error(f"Error in stream: {str(e)}")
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
            logger.error(f"Error in chat_message_stream: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/message_with_files', methods=['POST'])
    @login_required
    def chat_message_with_files():
        chat_engine = get_chat_engine()
        if not chat_engine:
            return jsonify({'success': False, 'error': 'Chat engine not available'}), 503
        
        try:
            prompt = request.form.get('prompt', '')
            conversation_id = request.form.get('conversation_id')
            files = request.files.getlist('files')
            
            if not prompt and not files:
                return jsonify({'success': False, 'error': 'No message or files'}), 400
            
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
            
            save_chat_message(app, user_id, conversation_id, 'user', prompt, json.dumps(files_data))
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
                return jsonify({'success': False, 'error': result.get('error', 'AI Error')}), 500
                
        except Exception as e:
            logger.error(f"Error in chat_message_with_files: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/history/<conversation_id>')
    @login_required
    def chat_history(conversation_id):
        try:
            user_id = str(session.get('user_id'))
            messages = get_conversation_history(app, user_id, conversation_id, limit=100)
            
            formatted_messages = []
            for msg in messages:
                content = msg.get('content') or msg.get('Content') or ''
                role = msg.get('role') or msg.get('Role') or ''
                files_data = msg.get('files_data') or msg.get('Files_data') or '[]'
                
                formatted_messages.append({
                    'type': role,
                    'content': content,
                    'files': json.loads(files_data) if files_data else [],
                    'timestamp': msg.get('timestamp') or msg.get('Timestamp')
                })
            
            return jsonify({
                'success': True,
                'history': formatted_messages,
                'conversation_id': conversation_id,
                'message_count': len(formatted_messages)
            })
            
        except Exception as e:
            logger.error(f"Error in chat_history: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/conversations')
    @login_required
    def chat_conversations():
        try:
            user_id = str(session.get('user_id'))
            conversations = get_user_conversations(app, user_id, limit=50)
            return jsonify({'success': True, 'conversations': conversations})
        except Exception as e:
            logger.error(f"Error in chat_conversations: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/delete/<conversation_id>', methods=['DELETE'])
    @login_required
    def chat_delete(conversation_id):
        try:
            user_id = str(session.get('user_id'))
            success = delete_conversation(app, user_id, conversation_id)
            return jsonify({'success': success}) if success else jsonify({'success': False, 'error': 'Delete failed'}), 500
        except Exception as e:
            logger.error(f"Error in chat_delete: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/delete_all', methods=['DELETE'])
    @login_required
    def chat_delete_all():
        try:
            user_id = str(session.get('user_id'))
            success = delete_all_user_conversations(app, user_id)
            return jsonify({'success': success}) if success else jsonify({'success': False, 'error': 'Delete failed'}), 500
        except Exception as e:
            logger.error(f"Error in chat_delete_all: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/rename', methods=['POST'])
    @login_required
    def chat_rename():
        try:
            data = request.get_json()
            conversation_id = data.get('conversation_id')
            new_title = data.get('new_title', '')
            
            if not conversation_id or not new_title:
                return jsonify({'success': False, 'error': 'Missing parameters'}), 400
            
            user_id = str(session.get('user_id'))
            success = update_conversation_title(app, user_id, conversation_id, new_title)
            return jsonify({'success': success})
        except Exception as e:
            logger.error(f"Error in chat_rename: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== NOUVELLES ROUTES CHAT AVEC SESSIONS ====================
    
    @app.route('/api/chat/session/new', methods=['POST'])
    @login_required
    def create_chat_session():
        """
        Crée une nouvelle session de chat pour l'utilisateur connecté.
        """
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            data = request.get_json() or {}
            title = data.get('title', 'Nouvelle discussion')
            
            new_session = ChatSession(
                user_id=user_id,
                title=title,
                is_active=True,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            
            db.session.add(new_session)
            db.session.commit()
            
            logger.info(f"Nouvelle session de chat créée pour l'utilisateur {user_id}: ID={new_session.id}")
            
            return jsonify({
                'success': True,
                'session': new_session.to_dict()
            }), 201
            
        except Exception as e:
            logger.error(f"Erreur lors de la création de session: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/chat/sessions', methods=['GET'])
    @login_required
    def get_chat_sessions():
        """
        Récupère toutes les sessions de chat de l'utilisateur connecté.
        """
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            limit = request.args.get('limit', 50, type=int)
            offset = request.args.get('offset', 0, type=int)
            
            sessions = ChatSession.query.filter_by(
                user_id=user_id,
                is_active=True
            ).order_by(ChatSession.updated_at.desc()).offset(offset).limit(limit).all()
            
            return jsonify({
                'success': True,
                'sessions': [s.to_dict() for s in sessions],
                'total': ChatSession.query.filter_by(user_id=user_id, is_active=True).count(),
                'limit': limit,
                'offset': offset
            })
            
        except Exception as e:
            logger.error(f"Erreur lors de la récupération des sessions: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/chat/session/<int:session_id>', methods=['GET'])
    @login_required
    def get_chat_session(session_id):
        """
        Récupère une session spécifique avec son historique complet.
        """
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            session_obj = ChatSession.query.filter_by(id=session_id, user_id=user_id).first()
            
            if not session_obj:
                return jsonify({'success': False, 'error': 'Session not found'}), 404
            
            # Récupérer tous les messages de la session
            messages = ChatMessage.query.filter_by(session_id=session_id).order_by(ChatMessage.created_at.asc()).all()
            
            return jsonify({
                'success': True,
                'session': session_obj.to_dict(),
                'messages': [m.to_dict() for m in messages]
            })
            
        except Exception as e:
            logger.error(f"Erreur lors de la récupération de la session {session_id}: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/chat/session/<int:session_id>/message', methods=['POST'])
    @login_required
    def send_chat_message(session_id):
        """
        Envoie un message dans une session spécifique avec mémoire contextuelle.
        Utilise le nouveau ChatEngine avec sessions.
        """
        chat_engine = get_chat_engine()
        if not chat_engine:
            return jsonify({'success': False, 'error': 'Chat engine not available'}), 503
        
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            # Vérifier que la session appartient à l'utilisateur
            session_obj = ChatSession.query.filter_by(id=session_id, user_id=user_id).first()
            if not session_obj:
                return jsonify({'success': False, 'error': 'Session not found'}), 404
            
            data = request.get_json()
            prompt = data.get('prompt', '').strip()
            files = data.get('files', [])
            temperature = data.get('temperature', 0.7)
            max_tokens = data.get('max_tokens', 8192)
            
            if not prompt:
                return jsonify({'success': False, 'error': 'Empty message'}), 400
            
            # Utiliser la nouvelle méthode avec session
            result = chat_engine.send_message_to_session(
                session_id=session_id,
                user_message=prompt,
                files=files,
                temperature=temperature,
                max_tokens=max_tokens
            )
            
            if result.get('success'):
                return jsonify({
                    'success': True,
                    'response': result['response'],
                    'session_id': session_id,
                    'message_count': result.get('message_count', 0),
                    'provider': result.get('provider', 'openrouter')
                })
            else:
                return jsonify({
                    'success': False,
                    'error': result.get('error', 'AI Error'),
                    'response': result.get('response', '')
                }), 500
                
        except Exception as e:
            logger.error(f"Erreur dans send_chat_message: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/chat/session/<int:session_id>/message/stream', methods=['POST'])
    @login_required
    def send_chat_message_stream(session_id):
        """
        Envoie un message en streaming dans une session spécifique avec mémoire contextuelle.
        """
        chat_engine = get_chat_engine()
        if not chat_engine:
            return jsonify({'success': False, 'error': 'Chat engine not available'}), 503
        
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            # Vérifier que la session appartient à l'utilisateur
            session_obj = ChatSession.query.filter_by(id=session_id, user_id=user_id).first()
            if not session_obj:
                return jsonify({'success': False, 'error': 'Session not found'}), 404
            
            data = request.get_json()
            prompt = data.get('prompt', '').strip()
            files = data.get('files', [])
            temperature = data.get('temperature', 0.7)
            max_tokens = data.get('max_tokens', 8192)
            
            if not prompt:
                return jsonify({'success': False, 'error': 'Empty message'}), 400
            
            def generate():
                try:
                    for chunk in chat_engine.stream_message_to_session(
                        session_id=session_id,
                        user_message=prompt,
                        files=files,
                        temperature=temperature,
                        max_tokens=max_tokens
                    ):
                        if chunk:
                            yield f"data: {json.dumps({'chunk': chunk, 'session_id': session_id})}\n\n"
                    
                    yield f"data: {json.dumps({'done': True, 'session_id': session_id})}\n\n"
                    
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
            logger.error(f"Erreur dans send_chat_message_stream: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/chat/session/<int:session_id>/title', methods=['PUT'])
    @login_required
    def update_chat_session_title(session_id):
        """
        Met à jour le titre d'une session de chat.
        """
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            session_obj = ChatSession.query.filter_by(id=session_id, user_id=user_id).first()
            if not session_obj:
                return jsonify({'success': False, 'error': 'Session not found'}), 404
            
            data = request.get_json()
            new_title = data.get('title', '').strip()
            
            if not new_title:
                return jsonify({'success': False, 'error': 'Title is required'}), 400
            
            session_obj.title = new_title
            db.session.commit()
            
            logger.info(f"Titre mis à jour pour la session {session_id}: {new_title}")
            
            return jsonify({'success': True, 'session': session_obj.to_dict()})
            
        except Exception as e:
            logger.error(f"Erreur lors de la mise à jour du titre: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/chat/session/<int:session_id>', methods=['DELETE'])
    @login_required
    def delete_chat_session(session_id):
        """
        Supprime une session de chat (hard delete avec cascade).
        """
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            session_obj = ChatSession.query.filter_by(id=session_id, user_id=user_id).first()
            if not session_obj:
                return jsonify({'success': False, 'error': 'Session not found'}), 404
            
            # Hard delete (supprime les messages aussi grâce à cascade)
            db.session.delete(session_obj)
            db.session.commit()
            
            logger.info(f"Session {session_id} supprimée pour l'utilisateur {user_id}")
            
            return jsonify({'success': True})
            
        except Exception as e:
            logger.error(f"Erreur lors de la suppression de la session: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/chat/migrate-legacy', methods=['POST'])
    @login_required
    def migrate_legacy_chats():
        """
        Migre les anciennes conversations (sans session) vers le nouveau système de sessions.
        """
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            # Récupérer toutes les conversations legacy
            from handlers import get_user_conversations
            legacy_conversations = get_user_conversations(app, str(user_id), limit=100)
            
            migrated_count = 0
            
            for conv in legacy_conversations:
                # Créer une nouvelle session
                new_session = ChatSession(
                    user_id=user_id,
                    title=conv.get('title', 'Conversation migrée'),
                    is_active=True,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.session.add(new_session)
                db.session.flush()
                
                # Récupérer les messages de cette conversation
                from handlers import get_conversation_history
                messages = get_conversation_history(app, str(user_id), conv.get('id'), limit=200)
                
                for msg in messages:
                    chat_msg = ChatMessage(
                        session_id=new_session.id,
                        role=msg.get('role', 'user'),
                        content=msg.get('content', ''),
                        files_data=msg.get('files_data', ''),
                        created_at=datetime.fromisoformat(msg.get('timestamp')) if msg.get('timestamp') else datetime.utcnow()
                    )
                    db.session.add(chat_msg)
                
                migrated_count += 1
            
            db.session.commit()
            
            logger.info(f"Migration terminée: {migrated_count} conversations migrées pour l'utilisateur {user_id}")
            
            return jsonify({
                'success': True,
                'migrated_count': migrated_count,
                'message': f'{migrated_count} conversations ont été migrées vers le nouveau système'
            })
            
        except Exception as e:
            logger.error(f"Erreur lors de la migration: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== API FORGE ====================
    
    @app.route('/api/forge/execute', methods=['POST'])
    @login_required
    def forge_execute():
        forge_engine = get_forge_engine()
        if not forge_engine:
            return jsonify({
                'success': False,
                'error': 'Forge engine not available - DeepSeek API key missing'
            }), 503
        
        try:
            data = request.get_json()
            
            required_fields = ['prompt', 'platform', 'repository']
            for field in required_fields:
                if field not in data:
                    return jsonify({
                        'success': False,
                        'error': f'Missing field: {field}'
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
                    'error': f'Unsupported platform: {platform}'
                }), 400
            
            access_token = session.get('access_token')
            if not access_token:
                return jsonify({
                    'success': False,
                    'error': 'User not authenticated'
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
                        'error': f'Missing identifier for {platform}: {req}'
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
            logger.error(f"Error in forge_execute: {str(e)}")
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
                    'error': 'User not authenticated'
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
            logger.error(f"Error in forge_repositories: {str(e)}")
            return jsonify({
                'success': False,
                'error': str(e)
            }), 500

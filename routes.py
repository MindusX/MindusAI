"""
Routes - Routes de l'application MindusForge
Contient uniquement les routes qui communiquent avec l'interface.
La logique métier est dans handlers.py
"""

from flask import render_template, redirect, url_for, session, request, jsonify, Response, stream_with_context, abort
from datetime import datetime
import json
import uuid
import logging
import requests
from urllib.parse import urlencode

from handlers import (
    login_required, get_oauth_config, generate_state_token, validate_state_token,
    create_or_update_user, get_user_email, get_user_repos, get_user_repositories,
    init_engines, get_forge_engine, get_chat_engine, update_oauth_config,
    save_chat_message, get_conversation_history, get_conversation_messages_for_ai,
    get_user_conversations, delete_conversation, delete_all_user_conversations,
    update_conversation_title, OAUTH_CONFIG, get_user_info_from_platform
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def init_routes(app):
    """Initialise toutes les routes de l'application"""
    
    # Initialisation des moteurs
    deepseek_api_key = app.config.get('DEEPSEEK_API_KEY')
    init_engines(deepseek_api_key)
    
    # Configuration OAuth
    update_oauth_config(app)
    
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
    
    # Route de reconnexion pour forcer l'obtention de nouveaux scopes
    @app.route('/auth/reconnect')
    @login_required
    def reconnect():
        """Force la reconnexion pour obtenir un nouveau token avec les bons scopes"""
        platform = session.get('user_platform')
        if platform:
            session.clear()
            return redirect(url_for('oauth_login', platform=platform))
        return redirect(url_for('connect'))
    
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
            
            # Récupérer les informations utilisateur
            user_data = get_user_info_from_platform(platform, access_token)
            
            if not user_data:
                logger.error(f"Erreur récupération infos user {platform}")
                return redirect(url_for('connect', error='userinfo_error'))
            
            # LOG pour déboguer - afficher l'email récupéré
            logger.info(f"User data récupéré: platform_id={user_data.get('platform_id')}, username={user_data.get('username')}, email={user_data.get('email')}")
            
            user_data['access_token'] = access_token
            user_data['refresh_token'] = refresh_token
            
            # Sauvegarder dans Baserow
            baserow_user = create_or_update_user(app, user_data, platform)
            
            if baserow_user:
                # Récupérer l'email de manière fiable
                user_email = user_data.get('email')
                
                # Si l'email est None ou vide, essayer de le récupérer depuis la session précédente
                if not user_email or user_email == '':
                    # Utiliser un email par défaut basé sur le username pour GitHub
                    if platform == 'github':
                        user_email = f"{user_data.get('username')}@users.noreply.github.com"
                        logger.info(f"Email GitHub privé, utilisation: {user_email}")
                    elif platform == 'gitlab':
                        user_email = f"{user_data.get('username')}@gitlab.com"
                    elif platform == 'bitbucket':
                        user_email = f"{user_data.get('username')}@bitbucket.org"
                    else:
                        user_email = f"{user_data.get('username')}@mindusforge.dev"
                
                # Stocker dans la session
                session['user_id'] = baserow_user.get('id')
                session['user_email'] = user_email
                session['user_name'] = user_data.get('name', user_data.get('username'))
                session['user_platform'] = platform
                session['user_avatar'] = user_data.get('avatar_url')
                session['access_token'] = access_token
                session['logged_in'] = True
                session.permanent = True
                
                logger.info(f"Connexion réussie: {user_email} via {platform}")
                logger.info(f"Session user_email: {session.get('user_email')}")
                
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
    
    # Route de debug pour vérifier les données de session
    @app.route('/api/debug/session')
    @login_required
    def debug_session():
        """Route de debug pour vérifier les données de session"""
        return jsonify({
            'user_id': session.get('user_id'),
            'user_email': session.get('user_email'),
            'user_name': session.get('user_name'),
            'user_platform': session.get('user_platform'),
            'user_avatar': session.get('user_avatar'),
            'logged_in': session.get('logged_in'),
            'session_keys': list(session.keys())
        })
    
    # Routes protégées
    @app.route('/dashboard')
    @login_required
    def dashboard():
        # Récupérer les informations de session avec logs de debug
        user_email = session.get('user_email')
        user_name = session.get('user_name')
        user_platform = session.get('user_platform')
        user_avatar = session.get('user_avatar')
        
        logger.info(f"Dashboard - Email récupéré de session: {user_email}")
        logger.info(f"Dashboard - Name récupéré de session: {user_name}")
        logger.info(f"Dashboard - Platform récupéré de session: {user_platform}")
        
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
            user_info = {
                'email': session.get('user_email'),
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username')
            }
            
            baserow_url = app.config['BASEROW_API_URL']
            headers = {'Authorization': f"Token {app.config['BASEROW_TOKEN']}"}
            
            if baserow_url.endswith('/'):
                baserow_url = baserow_url.rstrip('/')
            
            params = {
                'Email__equal': user_info['email'],
                'Plateforme__equal': user_info['platform']
            }
            
            response = requests.get(f"{baserow_url}/", headers=headers, params=params, timeout=30)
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
        chat_engine = get_chat_engine()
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
            
            user_msg_saved = save_chat_message(app, user_id, conversation_id, 'user', prompt, '')
            if not user_msg_saved:
                logger.error("Échec de la sauvegarde du message utilisateur")
                return jsonify({'success': False, 'error': 'Échec de sauvegarde du message'}), 500
            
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
                    'error': result.get('error', 'Erreur IA')
                }), 500
                
        except Exception as e:
            logger.error(f"Erreur chat_message: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/message/stream', methods=['POST'])
    @login_required
    def chat_message_stream():
        chat_engine = get_chat_engine()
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
            
            save_chat_message(app, user_id, conversation_id, 'user', prompt, '')
            ai_history = get_conversation_messages_for_ai(app, user_id, conversation_id, limit=50)
            
            def generate():
                full_response = ""
                try:
                    for chunk in chat_engine.stream_message_realtime(prompt, ai_history):
                        if chunk:
                            full_response += chunk
                            yield f"data: {json.dumps({'chunk': chunk, 'conversation_id': conversation_id})}\n\n"
                    
                    if full_response:
                        save_chat_message(app, user_id, conversation_id, 'assistant', full_response, '')
                    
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
        chat_engine = get_chat_engine()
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
                return jsonify({'success': False, 'error': result.get('error', 'Erreur IA')}), 500
                
        except Exception as e:
            logger.error(f"Erreur chat_message_with_files: {str(e)}")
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
            logger.error(f"Erreur chat_history: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/conversations')
    @login_required
    def chat_conversations():
        try:
            user_id = str(session.get('user_id'))
            conversations = get_user_conversations(app, user_id, limit=50)
            return jsonify({'success': True, 'conversations': conversations})
        except Exception as e:
            logger.error(f"Erreur chat_conversations: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/delete/<conversation_id>', methods=['DELETE'])
    @login_required
    def chat_delete(conversation_id):
        try:
            user_id = str(session.get('user_id'))
            success = delete_conversation(app, user_id, conversation_id)
            return jsonify({'success': success}) if success else jsonify({'success': False, 'error': 'Erreur suppression'}), 500
        except Exception as e:
            logger.error(f"Erreur chat_delete: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/delete_all', methods=['DELETE'])
    @login_required
    def chat_delete_all():
        try:
            user_id = str(session.get('user_id'))
            success = delete_all_user_conversations(app, user_id)
            return jsonify({'success': success}) if success else jsonify({'success': False, 'error': 'Erreur suppression'}), 500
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
        forge_engine = get_forge_engine()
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

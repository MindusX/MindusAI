"""
Routes pour le système de forge asynchrone.
Blueprint Flask pour la génération de code multi-plateforme.
"""

from flask import Blueprint, request, jsonify, session, current_app
from datetime import datetime
import logging
import uuid

from models import db, ForgeTask
from handlers import login_required, get_forge_engine
from forge_engine import ForgeEngine

logger = logging.getLogger(__name__)

# Création du Blueprint
forge_bp = Blueprint('forge', __name__, url_prefix='/forge')


@forge_bp.route('/generate', methods=['POST'])
@login_required
def generate_project():
    """
    Lance une génération asynchrone de projet.
    Retourne immédiatement un ID de tâche (HTTP 202).
    Le client peut fermer sa page, la génération continue en arrière-plan.
    """
    try:
        data = request.get_json()
        
        # Validation des champs requis
        required_fields = ['prompt', 'platform', 'repository_name']
        for field in required_fields:
            if field not in data:
                return jsonify({
                    'success': False,
                    'error': f'Missing field: {field}'
                }), 400
        
        prompt = data.get('prompt', '').strip()
        platform = data.get('platform', '').lower()
        repo_name = data.get('repository_name', '').strip()
        project_context = data.get('project_context', '')
        branch = data.get('branch', 'main')
        workspace = data.get('workspace', None)  # Nécessaire pour Bitbucket
        
        if not prompt:
            return jsonify({'success': False, 'error': 'Prompt is required'}), 400
        
        if platform not in ['github', 'gitlab', 'bitbucket']:
            return jsonify({'success': False, 'error': f'Unsupported platform: {platform}'}), 400
        
        if platform == 'bitbucket' and not workspace:
            return jsonify({'success': False, 'error': 'Workspace is required for Bitbucket'}), 400
        
        user_id = session.get('user_id')
        access_token = session.get('access_token')
        
        if not user_id or not access_token:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        # Créer la tâche en base de données (métadonnées uniquement)
        new_task = ForgeTask(
            user_id=user_id,
            platform=platform,
            repository_name=repo_name,
            status='pending',
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow()
        )
        
        db.session.add(new_task)
        db.session.commit()
        
        task_id = new_task.id
        task_uuid = new_task.task_uuid
        
        logger.info(f"Nouvelle tâche forge créée: {task_uuid} pour user {user_id}")
        
        # Lancer l'exécution dans un thread séparé
        forge_engine = get_forge_engine()
        
        if not forge_engine:
            # Mettre à jour la tâche en erreur
            new_task.status = 'failed'
            new_task.error_message = 'Forge engine not available'
            new_task.completed_at = datetime.utcnow()
            db.session.commit()
            return jsonify({
                'success': False,
                'error': 'Forge engine not available'
            }), 503
        
        # Capture de l'objet natif de l'application Flask courante pour l'injecter au thread
        app_instance = current_app._get_current_object()
        
        thread = threading.Thread(
            target=forge_engine.execute_forge_async,
            args=(app_instance, task_id, prompt, platform, repo_name, access_token),
            kwargs={
                'workspace': workspace,
                'project_context': project_context,
                'branch': branch
            }
        )
        thread.daemon = True
        thread.start()
        
        logger.info(f"Thread de forge démarré pour tâche {task_uuid}")
        
        # Retourner immédiatement l'ID de la tâche (HTTP 202 Accepted)
        return jsonify({
            'success': True,
            'task_id': task_id,
            'task_uuid': task_uuid,
            'status': 'pending',
            'message': 'Project generation started. You can check status at /forge/tasks',
            'status_url': f'/forge/tasks/{task_id}'
        }), 202
        
    except Exception as e:
        logger.error(f"Erreur dans generate_project: {str(e)}")
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


@forge_bp.route('/push-direct', methods=['POST'])
@login_required
def push_direct():
    """
    Nouvelle route synchrone et sécurisée pour le push direct de code vers Git.
    Pas de thread asynchrone, exécution immédiate.
    """
    try:
        data = request.get_json()
        
        # Validation des champs requis
        required_fields = ['platform', 'repository_name', 'files']
        for field in required_fields:
            if field not in data:
                return jsonify({
                    'success': False,
                    'error': f'Missing field: {field}'
                }), 400
        
        platform = data.get('platform', '').lower()
        repository_name = data.get('repository_name', '').strip()
        files = data.get('files', [])
        branch = data.get('branch', 'main')
        workspace = data.get('workspace', None)
        commit_message = data.get('commit_message', 'Mindus Forge: Code push')
        
        # Validation des entrées
        if platform not in ['github', 'gitlab', 'bitbucket']:
            return jsonify({
                'success': False,
                'error': f'Unsupported platform: {platform}'
            }), 400
        
        if not repository_name:
            return jsonify({
                'success': False,
                'error': 'Repository name is required'
            }), 400
        
        if not files or not isinstance(files, list) or len(files) == 0:
            return jsonify({
                'success': False,
                'error': 'At least one file is required for push'
            }), 400
        
        # Validation des fichiers
        for file in files:
            if not file.get('path') or not file.get('content'):
                return jsonify({
                    'success': False,
                    'error': 'Each file must have a path and content'
                }), 400
        
        if platform == 'bitbucket' and not workspace:
            return jsonify({
                'success': False,
                'error': 'Workspace is required for Bitbucket'
            }), 400
        
        # Récupération du jeton OAuth depuis la session Flask
        access_token = session.get('access_token')
        
        if not access_token:
            return jsonify({
                'success': False,
                'error': 'User not authenticated. Please login again.'
            }), 401
        
        # Récupération du moteur Forge
        forge_engine = get_forge_engine()
        
        if not forge_engine:
            return jsonify({
                'success': False,
                'error': 'Forge engine not available'
            }), 503
        
        # Routage direct vers la plateforme correspondante
        result = None
        user_id = session.get('user_id')
        
        logger.info(f"Push direct initié par user {user_id} vers {platform}/{repository_name} ({len(files)} fichiers)")
        
        if platform == 'github':
            # GitHub nécessite owner/repo format
            if '/' in repository_name:
                owner = repository_name.split('/')[0]
                repo = repository_name.split('/')[1]
            else:
                # Si seul le nom du repo est fourni, on utilise le user comme owner
                user_res = requests.get(
                    "https://api.github.com/user",
                    headers={"Authorization": f"token {access_token}"}
                )
                if user_res.status_code == 200:
                    owner = user_res.json().get('login')
                else:
                    return jsonify({
                        'success': False,
                        'error': 'Unable to determine GitHub owner'
                    }), 400
                repo = repository_name
            
            result = forge_engine.push_to_github(
                access_token, owner, repo, files, branch, commit_message
            )
            
        elif platform == 'gitlab':
            # GitLab peut accepter project_id ou path_with_namespace
            result = forge_engine.push_to_gitlab(
                access_token, repository_name, files, branch, commit_message
            )
            
        elif platform == 'bitbucket':
            result = forge_engine.push_to_bitbucket(
                access_token, workspace, repository_name, files, branch, commit_message
            )
        
        # Gestion du résultat
        if result and result.get('success'):
            logger.info(f"Push direct réussi pour user {user_id} vers {platform}/{repository_name}")
            
            # Optionnel : enregistrer la tâche réussie en base (sans génération)
            try:
                success_task = ForgeTask(
                    user_id=user_id,
                    platform=platform,
                    repository_name=repository_name,
                    status='completed',
                    files_count=len(files),
                    created_at=datetime.utcnow(),
                    completed_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.session.add(success_task)
                db.session.commit()
                logger.info(f"Tâche de push enregistrée: {success_task.task_uuid}")
            except Exception as db_error:
                logger.warning(f"Impossible d'enregistrer la tâche de push: {db_error}")
                # Non bloquant, on continue
            
            return jsonify({
                'success': True,
                'message': f'Successfully pushed {len(files)} file(s) to {platform}/{repository_name} ({branch})',
                'commit_sha': result.get('commit_sha'),
                'files_count': len(files)
            }), 200
        
        else:
            error_msg = result.get('error', 'Unknown push error') if result else 'Internal error'
            logger.error(f"Push direct échoué pour user {user_id}: {error_msg}")
            
            # Enregistrement de l'échec
            try:
                failed_task = ForgeTask(
                    user_id=user_id,
                    platform=platform,
                    repository_name=repository_name,
                    status='failed',
                    error_message=error_msg,
                    created_at=datetime.utcnow(),
                    completed_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.session.add(failed_task)
                db.session.commit()
            except Exception as db_error:
                logger.warning(f"Impossible d'enregistrer l'échec: {db_error}")
            
            return jsonify({
                'success': False,
                'error': error_msg
            }), 500
            
    except Exception as e:
        logger.error(f"Erreur dans push_direct: {str(e)}")
        db.session.rollback()
        return jsonify({
            'success': False,
            'error': f'Internal server error: {str(e)}'
        }), 500


@forge_bp.route('/repositories', methods=['GET'])
@login_required
def get_user_repositories():
    """
    Récupère la liste des dépôts Git de l'utilisateur pour l'interface.
    """
    try:
        user_id = session.get('user_id')
        access_token = session.get('access_token')
        platform = request.args.get('platform', 'github').lower()
        
        if not user_id or not access_token:
            return jsonify({
                'success': False,
                'error': 'User not authenticated'
            }), 401
        
        if platform not in ['github', 'gitlab', 'bitbucket']:
            return jsonify({
                'success': False,
                'error': f'Unsupported platform: {platform}'
            }), 400
        
        repositories = []
        
        if platform == 'github':
            # Récupération des dépôts GitHub
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            # Dépôts personnels et organisations
            repos = []
            for url in [
                "https://api.github.com/user/repos",
                "https://api.github.com/user/orgs"
            ]:
                try:
                    response = requests.get(url, headers=headers, params={'per_page': 100, 'sort': 'updated'})
                    if response.status_code == 200:
                        if 'orgs' in url:
                            orgs = response.json()
                            for org in orgs:
                                org_repos = requests.get(
                                    f"https://api.github.com/orgs/{org['login']}/repos",
                                    headers=headers,
                                    params={'per_page': 100}
                                )
                                if org_repos.status_code == 200:
                                    repos.extend(org_repos.json())
                        else:
                            repos.extend(response.json())
                except Exception as e:
                    logger.warning(f"Erreur récupération repos GitHub: {e}")
            
            for repo in repos:
                repositories.append({
                    'id': repo['id'],
                    'name': repo['name'],
                    'full_name': repo['full_name'],
                    'private': repo['private'],
                    'default_branch': repo.get('default_branch', 'main'),
                    'url': repo['html_url']
                })
                
        elif platform == 'gitlab':
            # Récupération des dépôts GitLab
            headers = {"Authorization": f"Bearer {access_token}"}
            try:
                response = requests.get(
                    "https://gitlab.com/api/v4/projects",
                    headers=headers,
                    params={'membership': True, 'per_page': 100, 'order_by': 'updated_at'}
                )
                if response.status_code == 200:
                    for project in response.json():
                        repositories.append({
                            'id': project['id'],
                            'name': project['name'],
                            'full_name': project['path_with_namespace'],
                            'private': not project.get('public', False),
                            'default_branch': project.get('default_branch', 'main'),
                            'url': project['web_url']
                        })
            except Exception as e:
                logger.warning(f"Erreur récupération repos GitLab: {e}")
                
        elif platform == 'bitbucket':
            # Récupération des dépôts Bitbucket
            headers = {"Authorization": f"Bearer {access_token}"}
            try:
                response = requests.get(
                    "https://api.bitbucket.org/2.0/repositories",
                    headers=headers,
                    params={'pagelen': 100}
                )
                if response.status_code == 200:
                    data = response.json()
                    for repo in data.get('values', []):
                        workspace = repo.get('workspace', {}).get('slug', '')
                        repositories.append({
                            'id': repo['uuid'],
                            'name': repo['name'],
                            'full_name': f"{workspace}/{repo['slug']}",
                            'private': not repo.get('is_private', False),
                            'default_branch': repo.get('mainbranch', {}).get('name', 'main'),
                            'url': repo['links']['html']['href']
                        })
            except Exception as e:
                logger.warning(f"Erreur récupération repos Bitbucket: {e}")
        
        logger.info(f"Récupération de {len(repositories)} dépôts pour user {user_id} sur {platform}")
        
        return jsonify({
            'success': True,
            'repositories': repositories,
            'platform': platform
        }), 200
        
    except Exception as e:
        logger.error(f"Erreur dans get_user_repositories: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@forge_bp.route('/tasks', methods=['GET'])
@login_required
def get_tasks():
    """
    Récupère toutes les tâches de forge de l'utilisateur.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        limit = request.args.get('limit', 50, type=int)
        offset = request.args.get('offset', 0, type=int)
        status_filter = request.args.get('status', None)
        
        query = ForgeTask.query.filter_by(user_id=user_id)
        
        if status_filter:
            query = query.filter_by(status=status_filter)
        
        tasks = query.order_by(ForgeTask.created_at.desc()).offset(offset).limit(limit).all()
        
        return jsonify({
            'success': True,
            'tasks': [t.to_dict() for t in tasks],
            'total': query.count(),
            'limit': limit,
            'offset': offset
        })
        
    except Exception as e:
        logger.error(f"Erreur dans get_tasks: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@forge_bp.route('/tasks/<int:task_id>', methods=['GET'])
@login_required
def get_task(task_id):
    """
    Récupère une tâche spécifique.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        task = ForgeTask.query.filter_by(id=task_id, user_id=user_id).first()
        
        if not task:
            return jsonify({'success': False, 'error': 'Task not found'}), 404
        
        return jsonify({
            'success': True,
            'task': task.to_dict()
        })
        
    except Exception as e:
        logger.error(f"Erreur dans get_task: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@forge_bp.route('/tasks/<int:task_id>/cancel', methods=['POST'])
@login_required
def cancel_task(task_id):
    """
    Annule une tâche en cours (si possible).
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        task = ForgeTask.query.filter_by(id=task_id, user_id=user_id).first()
        
        if not task:
            return jsonify({'success': False, 'error': 'Task not found'}), 404
        
        if task.status not in ['pending', 'processing']:
            return jsonify({
                'success': False,
                'error': f'Task cannot be cancelled (status: {task.status})'
            }), 400
        
        task.status = 'failed'
        task.error_message = 'Cancelled by user'
        task.completed_at = datetime.utcnow()
        task.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"Tâche {task.task_uuid} annulée par l'utilisateur {user_id}")
        
        return jsonify({'success': True, 'message': 'Task cancelled'})
        
    except Exception as e:
        logger.error(f"Erreur dans cancel_task: {str(e)}")
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


@forge_bp.route('/tasks/<int:task_id>/retry', methods=['POST'])
@login_required
def retry_task(task_id):
    """
    Relance une tâche qui a échoué.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        task = ForgeTask.query.filter_by(id=task_id, user_id=user_id).first()
        
        if not task:
            return jsonify({'success': False, 'error': 'Task not found'}), 404
        
        if task.status != 'failed':
            return jsonify({
                'success': False,
                'error': f'Only failed tasks can be retried (status: {task.status})'
            }), 400
        
        access_token = session.get('access_token')
        
        if not access_token:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        # Réinitialiser la tâche
        task.status = 'pending'
        task.error_message = None
        task.completed_at = None
        task.updated_at = datetime.utcnow()
        db.session.commit()
        
        forge_engine = get_forge_engine()
        
        if not forge_engine:
            task.status = 'failed'
            task.error_message = 'Forge engine not available'
            task.completed_at = datetime.utcnow()
            db.session.commit()
            return jsonify({'success': False, 'error': 'Forge engine not available'}), 503
        
        # Capture de l'application courante pour le ré-aiguillage du thread de retry
        app_instance = current_app._get_current_object()
        
        # Lancer un nouveau thread avec les bons paramètres correspondants
        thread = threading.Thread(
            target=forge_engine.execute_forge_async,
            args=(app_instance, task.id, task.repository_name, task.platform, task.repository_name, access_token),
            kwargs={
                'workspace': None,
                'project_context': None,
                'branch': 'main'
            }
        )
        thread.daemon = True
        thread.start()
        
        logger.info(f"Relance de la tâche {task.task_uuid} par l'utilisateur {user_id}")
        
        return jsonify({
            'success': True,
            'message': 'Task retried',
            'task_id': task.id,
            'task_uuid': task.task_uuid
        })
        
    except Exception as e:
        logger.error(f"Erreur dans retry_task: {str(e)}")
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


@forge_bp.route('/stats', methods=['GET'])
@login_required
def get_forge_stats():
    """
    Récupère les statistiques des tâches de forge.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        from sqlalchemy import func
        
        stats = db.session.query(
            ForgeTask.status,
            func.count(ForgeTask.id).label('count')
        ).filter_by(user_id=user_id).group_by(ForgeTask.status).all()
        
        stats_dict = {s[0]: s[1] for s in stats}
        
        return jsonify({
            'success': True,
            'stats': {
                'total': sum(stats_dict.values()),
                'pending': stats_dict.get('pending', 0),
                'processing': stats_dict.get('processing', 0),
                'completed': stats_dict.get('completed', 0),
                'failed': stats_dict.get('failed', 0)
            }
        })
        
    except Exception as e:
        logger.error(f"Erreur dans get_forge_stats: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# Import manquant pour requests
import requests
import threading

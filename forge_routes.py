"""
Routes pour le système de forge.
Blueprint Flask pour la génération de code multi-plateforme et le push direct.
Version avec support du PAT personnel utilisateur (table user_personal_tokens)
et déduction automatique des crédits à chaque push.
AVEC VÉRIFICATION DES DROITS POUR LES NIVEAUX DE GÉNÉRATION (FAST / PRO / ADVANCED)
VERSION CORRIGÉE : Ajout des notifications pour la route push_direct.
"""

from flask import Blueprint, request, jsonify, session, current_app
from datetime import datetime
import threading
import logging
import uuid
import requests

from models import db, ForgeTask, User, UserPersonalToken
from handlers import (
    login_required, 
    get_forge_engine, 
    get_user_pat_token,
    enforce_generation_level,
    can_use_generation_level,
    is_paid_user,
    get_max_allowed_level
)
from forge_engine import ForgeEngine
from notification_handlers import create_forge_notification

logger = logging.getLogger(__name__)

# Création du Blueprint
forge_bp = Blueprint('forge', __name__, url_prefix='/forge')


@forge_bp.route('/generate', methods=['POST'])
@login_required
def generate_project():
    """Lance une génération asynchrone de projet avec nommage intelligent."""
    try:
        data = request.get_json()
        
        required_fields = ['prompt', 'platform', 'repository_name']
        for field in required_fields:
            if field not in data:
                return jsonify({'success': False, 'error': f'Missing field: {field}'}), 400
        
        prompt = data.get('prompt', '').strip()
        platform = data.get('platform', '').lower()
        repo_name = data.get('repository_name', '').strip()
        project_context = data.get('project_context', '')
        branch = data.get('branch', 'main')
        workspace = data.get('workspace', None)
        requested_level = data.get('generation_level', 'fast')
        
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
        
        # ============================================================
        # VÉRIFICATION DU NIVEAU DE GÉNÉRATION
        # ============================================================
        effective_level = enforce_generation_level(user_id, requested_level)
        if effective_level != requested_level:
            logger.info(f"ℹ️ Niveau {requested_level} non autorisé pour user {user_id}, rabaissé à {effective_level}")
        
        # Vérifier les crédits avant de lancer la tâche
        from payments_handlers import get_user_credits
        credits_before = get_user_credits(user_id)
        
        if credits_before <= 0:
            return jsonify({
                'success': False,
                'error': 'No forge credits remaining. Please upgrade your plan.',
                'code': 'INSUFFICIENT_CREDITS',
                'credits_remaining': 0,
                'upgrade_url': '/pricing'
            }), 402
        
        logger.info(f"💰 Crédits avant génération: {credits_before} pour user {user_id}")
        logger.info(f"🎯 Niveau de génération: {effective_level} (demandé: {requested_level})")
        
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
        
        forge_engine = get_forge_engine()
        
        if not forge_engine:
            new_task.status = 'failed'
            new_task.error_message = 'Forge engine not available'
            new_task.completed_at = datetime.utcnow()
            db.session.commit()
            return jsonify({'success': False, 'error': 'Forge engine not available'}), 503
        
        app_instance = current_app._get_current_object()
        
        thread = threading.Thread(
            target=forge_engine.execute_forge_async,
            args=(app_instance, task_id, prompt, platform, repo_name, access_token),
            kwargs={
                'workspace': workspace,
                'project_context': project_context,
                'branch': branch,
                'generation_level': effective_level
            }
        )
        thread.daemon = True
        thread.start()
        
        logger.info(f"Thread de forge démarré pour tâche {task_uuid} (niveau: {effective_level})")
        
        return jsonify({
            'success': True,
            'task_id': task_id,
            'task_uuid': task_uuid,
            'status': 'pending',
            'generation_level': effective_level,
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
    Route synchrone pour le push direct de code vers Git avec support PAT et déduction des crédits.
    AVEC VÉRIFICATION DU NIVEAU DE GÉNÉRATION.
    AVEC CRÉATION DE NOTIFICATIONS POUR LE PUSH.
    """
    try:
        data = request.get_json()
        
        required_fields = ['platform', 'repository_name', 'files']
        for field in required_fields:
            if field not in data:
                return jsonify({'success': False, 'error': f'Missing field: {field}'}), 400
        
        platform = data.get('platform', '').lower()
        repository_name = data.get('repository_name', '').strip()
        files = data.get('files', [])
        branch = data.get('branch', 'main')
        workspace = data.get('workspace', None)
        commit_message = data.get('commit_message', 'Mindus Forge: Code push')
        requested_level = data.get('generation_level', 'fast')
        
        if platform not in ['github', 'gitlab', 'bitbucket']:
            return jsonify({'success': False, 'error': f'Unsupported platform: {platform}'}), 400
        
        if not repository_name:
            return jsonify({'success': False, 'error': 'Repository name is required'}), 400
        
        if not files or not isinstance(files, list) or len(files) == 0:
            return jsonify({'success': False, 'error': 'At least one file is required for push'}), 400
        
        for file in files:
            if not file.get('path') or not file.get('content'):
                return jsonify({'success': False, 'error': 'Each file must have a path and content'}), 400
        
        if platform == 'bitbucket' and not workspace:
            return jsonify({'success': False, 'error': 'Workspace is required for Bitbucket'}), 400
        
        access_token = session.get('access_token')
        user_id = session.get('user_id')
        
        if not access_token or not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated. Please login again.'}), 401
        
        # ============================================================
        # VÉRIFICATION DU NIVEAU DE GÉNÉRATION
        # ============================================================
        effective_level = enforce_generation_level(user_id, requested_level)
        if effective_level != requested_level:
            logger.info(f"ℹ️ Niveau {requested_level} non autorisé pour user {user_id}, rabaissé à {effective_level}")
        
        # ============================================================
        # VÉRIFIER LES CRÉDITS AVANT LE PUSH
        # ============================================================
        from payments_handlers import get_user_credits, use_forge_credit
        
        credits_before = get_user_credits(user_id)
        
        if credits_before <= 0:
            return jsonify({
                'success': False,
                'error': 'No forge credits remaining. Please upgrade your plan to continue.',
                'code': 'INSUFFICIENT_CREDITS',
                'credits_remaining': 0,
                'upgrade_url': '/pricing'
            }), 402
        
        forge_engine = get_forge_engine()
        
        if not forge_engine:
            return jsonify({'success': False, 'error': 'Forge engine not available'}), 503
        
        result = None
        
        logger.info(f"📤 Push direct initié par user {user_id} vers {platform}/{repository_name} ({len(files)} fichiers)")
        logger.info(f"💰 Crédits avant push: {credits_before}")
        logger.info(f"🎯 Niveau de génération: {effective_level} (demandé: {requested_level})")
        
        for f in files:
            logger.info(f"   📄 {f['path']}")
        
        # ============================================================
        # RECUPERATION DU PAT PERSONNEL DE L'UTILISATEUR (TABLE SEPAREE)
        # ============================================================
        user_pat_token = None
        if user_id:
            try:
                token_record = UserPersonalToken.query.filter_by(
                    user_id=user_id, platform=platform
                ).first()
                if token_record and token_record.token:
                    user_pat_token = token_record.token
                    logger.info(f"📦 PAT {platform} personnel trouvé pour user {user_id}")
                else:
                    logger.info(f"ℹ️ Aucun PAT {platform} pour user {user_id}, utilisation OAuth")
            except Exception as e:
                logger.warning(f"Impossible de recuperer le PAT: {e}")
        
        if platform == 'github':
            # Récupérer le vrai propriétaire
            user_res = requests.get(
                "https://api.github.com/user",
                headers={"Authorization": f"token {access_token}"},
                timeout=10
            )
            
            if user_res.status_code != 200:
                return jsonify({'success': False, 'error': 'Unable to verify GitHub identity'}), 401
            
            user_data = user_res.json()
            actual_owner = user_data.get('login')
            
            # Extraire le nom du dépôt
            if '/' in repository_name:
                repo = repository_name.split('/')[-1]
            else:
                repo = repository_name
            
            logger.info(f"GitHub push: owner={actual_owner}, repo={repo}, branch={branch}, has_pat={bool(user_pat_token)}")
            
            result = forge_engine.push_to_github(
                access_token, actual_owner, repo, files, branch, commit_message,
                user_pat_token=user_pat_token
            )
            
        elif platform == 'gitlab':
            logger.info(f"GitLab push: project_id={repository_name}, branch={branch}, has_pat={bool(user_pat_token)}")
            result = forge_engine.push_to_gitlab(
                access_token, repository_name, files, branch, commit_message,
                user_pat_token=user_pat_token
            )
            
        elif platform == 'bitbucket':
            logger.info(f"Bitbucket push: workspace={workspace}, repo={repository_name}, branch={branch}, has_pat={bool(user_pat_token)}")
            result = forge_engine.push_to_bitbucket(
                access_token, workspace, repository_name, files, branch, commit_message,
                user_pat_token=user_pat_token
            )
        
        if result and result.get('success'):
            # ============================================================
            # DÉDUIRE 1 CRÉDIT APRÈS PUSH RÉUSSI
            # ============================================================
            credit_used = use_forge_credit(user_id)
            
            # Récupérer les crédits restants
            credits_remaining = get_user_credits(user_id)
            
            # ============================================================
            # 🔥 CRÉER UNE NOTIFICATION DE SUCCÈS POUR LE PUSH DIRECT
            # ============================================================
            try:
                create_forge_notification(
                    user_id=user_id,
                    task_id=0,  # Pas de tâche associée pour push direct
                    repository_name=repository_name,
                    success=True,
                    files_count=len(files)
                )
                logger.info(f"🔔 Notification de push créée pour user {user_id}")
            except Exception as notif_error:
                logger.warning(f"⚠️ Erreur création notification de succès: {notif_error}")
            
            logger.info(f"✅ Push réussi pour user {user_id} vers {platform}/{repository_name}")
            logger.info(f"💰 Crédit déduit: {'oui' if credit_used else 'non'}, restant: {credits_remaining}")
            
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
                logger.info(f"   Tâche de push enregistrée")
            except Exception as db_error:
                logger.warning(f"   Impossible d'enregistrer la tâche: {db_error}")
            
            return jsonify({
                'success': True,
                'message': f'Successfully pushed {len(files)} file(s) to {platform}/{repository_name} ({branch})',
                'commit_sha': result.get('commit_sha'),
                'files_count': len(files),
                'files': [f['path'] for f in files],
                'credits_used': 1,
                'credits_remaining': credits_remaining,
                'generation_level': effective_level
            }), 200
        
        else:
            error_msg = result.get('error', 'Unknown push error') if result else 'Internal error'
            logger.error(f"❌ Push direct échoué pour user {user_id}: {error_msg}")
            
            # ============================================================
            # 🔥 CRÉER UNE NOTIFICATION D'ÉCHEC POUR LE PUSH DIRECT
            # ============================================================
            try:
                create_forge_notification(
                    user_id=user_id,
                    task_id=0,
                    repository_name=repository_name,
                    success=False,
                    files_count=0
                )
                logger.info(f"🔔 Notification d'échec créée pour user {user_id}")
            except Exception as notif_error:
                logger.warning(f"⚠️ Erreur création notification d'échec: {notif_error}")
            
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
                logger.warning(f"   Impossible d'enregistrer l'échec: {db_error}")
            
            return jsonify({'success': False, 'error': error_msg}), 500
            
    except Exception as e:
        logger.error(f"Erreur dans push_direct: {str(e)}")
        db.session.rollback()
        return jsonify({'success': False, 'error': f'Internal server error: {str(e)}'}), 500


@forge_bp.route('/repositories', methods=['GET'])
@login_required
def get_user_repositories():
    """Récupère la liste des dépôts Git de l'utilisateur."""
    try:
        user_id = session.get('user_id')
        access_token = session.get('access_token')
        platform = request.args.get('platform', 'github').lower()
        
        if not user_id or not access_token:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        if platform not in ['github', 'gitlab', 'bitbucket']:
            return jsonify({'success': False, 'error': f'Unsupported platform: {platform}'}), 400
        
        repositories = []
        
        if platform == 'github':
            headers = {"Authorization": f"token {access_token}", "Accept": "application/vnd.github.v3+json"}
            
            try:
                response = requests.get(
                    "https://api.github.com/user/repos",
                    headers=headers,
                    params={'per_page': 100, 'sort': 'updated', 'affiliation': 'owner,collaborator,organization_member'},
                    timeout=15
                )
                if response.status_code == 200:
                    for repo in response.json():
                        repositories.append({
                            'id': repo['id'],
                            'name': repo['name'],
                            'full_name': repo['full_name'],
                            'private': repo['private'],
                            'default_branch': repo.get('default_branch', 'main'),
                            'url': repo['html_url']
                        })
                else:
                    logger.warning(f"Erreur GitHub API: {response.status_code}")
            except Exception as e:
                logger.warning(f"Erreur récupération repos GitHub: {e}")
        
        elif platform == 'gitlab':
            headers = {"Authorization": f"Bearer {access_token}"}
            try:
                response = requests.get(
                    "https://gitlab.com/api/v4/projects",
                    headers=headers,
                    params={'membership': True, 'per_page': 100, 'order_by': 'updated_at'},
                    timeout=15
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
            headers = {"Authorization": f"Bearer {access_token}"}
            try:
                response = requests.get(
                    "https://api.bitbucket.org/2.0/repositories",
                    headers=headers,
                    params={'pagelen': 100},
                    timeout=15
                )
                if response.status_code == 200:
                    data = response.json()
                    for repo in data.get('values', []):
                        workspace_slug = repo.get('workspace', {}).get('slug', '')
                        repositories.append({
                            'id': repo['uuid'],
                            'name': repo['name'],
                            'full_name': f"{workspace_slug}/{repo['slug']}",
                            'private': not repo.get('is_private', False),
                            'default_branch': repo.get('mainbranch', {}).get('name', 'main'),
                            'url': repo['links']['html']['href']
                        })
            except Exception as e:
                logger.warning(f"Erreur récupération repos Bitbucket: {e}")
        
        logger.info(f"📁 Récupération de {len(repositories)} dépôts pour user {user_id} sur {platform}")
        
        return jsonify({
            'success': True,
            'repositories': repositories,
            'platform': platform,
            'count': len(repositories)
        }), 200
        
    except Exception as e:
        logger.error(f"Erreur dans get_user_repositories: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@forge_bp.route('/tasks', methods=['GET'])
@login_required
def get_tasks():
    """Récupère toutes les tâches de forge de l'utilisateur."""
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
    """Récupère une tâche spécifique."""
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        task = ForgeTask.query.filter_by(id=task_id, user_id=user_id).first()
        
        if not task:
            return jsonify({'success': False, 'error': 'Task not found'}), 404
        
        return jsonify({'success': True, 'task': task.to_dict()})
        
    except Exception as e:
        logger.error(f"Erreur dans get_task: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@forge_bp.route('/tasks/<int:task_id>/cancel', methods=['POST'])
@login_required
def cancel_task(task_id):
    """Annule une tâche en cours (si possible)."""
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        task = ForgeTask.query.filter_by(id=task_id, user_id=user_id).first()
        
        if not task:
            return jsonify({'success': False, 'error': 'Task not found'}), 404
        
        if task.status not in ['pending', 'processing']:
            return jsonify({'success': False, 'error': f'Task cannot be cancelled (status: {task.status})'}), 400
        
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
    """Relance une tâche qui a échoué."""
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        task = ForgeTask.query.filter_by(id=task_id, user_id=user_id).first()
        
        if not task:
            return jsonify({'success': False, 'error': 'Task not found'}), 404
        
        if task.status != 'failed':
            return jsonify({'success': False, 'error': f'Only failed tasks can be retried (status: {task.status})'}), 400
        
        access_token = session.get('access_token')
        
        if not access_token:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        # Vérifier les crédits avant retry
        from payments_handlers import get_user_credits
        credits_before = get_user_credits(user_id)
        
        if credits_before <= 0:
            return jsonify({
                'success': False,
                'error': 'No forge credits remaining. Please upgrade your plan.',
                'code': 'INSUFFICIENT_CREDITS'
            }), 402
        
        # Recuperer le PAT utilisateur depuis la table séparée
        user_pat_token = None
        try:
            token_record = UserPersonalToken.query.filter_by(
                user_id=user_id, platform=task.platform
            ).first()
            if token_record and token_record.token:
                user_pat_token = token_record.token
                logger.info(f"📦 PAT {task.platform} trouvé pour retry user {user_id}")
        except Exception as e:
            logger.warning(f"Impossible de recuperer PAT pour retry: {e}")
        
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
        
        app_instance = current_app._get_current_object()
        
        # Passer le PAT au thread
        thread = threading.Thread(
            target=forge_engine.execute_forge_async,
            args=(app_instance, task.id, task.repository_name, task.platform, task.repository_name, access_token),
            kwargs={'workspace': None, 'project_context': None, 'branch': 'main'}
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
    """Récupère les statistiques des tâches de forge."""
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


@forge_bp.route('/check-level', methods=['GET'])
@login_required
def check_generation_level():
    """
    Route pour vérifier si un utilisateur peut utiliser un niveau donné.
    Utile pour le frontend pour déterminer les niveaux disponibles.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        requested_level = request.args.get('level', 'fast')
        
        # Vérifier si le niveau est autorisé
        is_allowed = can_use_generation_level(user_id, requested_level)
        max_level = get_max_allowed_level(user_id)
        plan_type = get_user_plan_type(user_id) if 'get_user_plan_type' in globals() else 'free_tier'
        
        return jsonify({
            'success': True,
            'level': requested_level,
            'is_allowed': is_allowed,
            'max_level': max_level,
            'plan_type': plan_type,
            'is_paid': is_paid_user(user_id)
        })
        
    except Exception as e:
        logger.error(f"Erreur dans check_generation_level: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

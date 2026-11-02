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


def _task_dict_with_hosting(task):
    """to_dict() de la tâche + état de la mise en ligne s'il y en a une."""
    d = task.to_dict()
    d['progress'] = None
    try:
        import forge_jobs
        d['progress'] = forge_jobs.progress_dict(task.id)   # phase, volume de code écrit, reprise éventuelle
    except Exception as e:
        logger.warning(f"Progression indisponible: {e}")
    d['hosting'] = None
    try:
        from models_hosting import HostedSite
        site = (HostedSite.query.filter_by(forge_task_id=task.id)
                .order_by(HostedSite.id.desc()).first())
        if site:
            d['hosting'] = site.to_dict()
    except Exception as e:
        logger.warning(f"Etat hébergement indisponible: {e}")
    return d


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
        model_id = (data.get('model_id') or '').strip() or None
        # host_site : True = génère ET met en ligne ; absent = le système lit le texte du prompt
        host_site = data.get('host_site', None)
        if host_site is not None:
            host_site = bool(host_site)
        # provider : hébergeur choisi (render, vercel, netlify, cloudflare) ; absent = le premier que l'utilisateur a connecté
        provider = (data.get('provider') or '').strip().lower() or None
        if provider:
            from hosting_providers import available_providers
            if provider not in available_providers():
                return jsonify({'success': False, 'error': f'Unsupported hosting provider: {provider}'}), 400
        
        if not prompt:
            return jsonify({'success': False, 'error': 'Prompt is required'}), 400
        
        if platform not in ['github', 'gitlab', 'bitbucket']:
            return jsonify({'success': False, 'error': f'Unsupported platform: {platform}'}), 400
        
        user_id = session.get('user_id')
        # Le token de connexion (OAuth) n'est valable QUE pour la plateforme avec laquelle l'utilisateur s'est connecté.
        # Pour les autres, le moteur utilise le token personnel / plugin de la plateforme choisie.
        access_token = session.get('access_token') if platform == session.get('user_platform') else None
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        if not access_token:
            try:
                from handlers import get_user_pat_token
                if not get_user_pat_token(user_id, platform):
                    label = {'github': 'GitHub', 'gitlab': 'GitLab', 'bitbucket': 'Bitbucket'}[platform]
                    return jsonify({'success': False, 'code': f'NO_{platform.upper()}_TOKEN',
                                    'error': f'Connect {label} in Plugins first: your code is saved in your {label} repository.'}), 400
            except Exception as e:
                logger.warning(f"Vérification du token {platform} impossible: {e}")
        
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

        # État DURABLE : permet de reprendre la génération si le serveur redémarre, et de la retrouver
        # quand l'utilisateur quitte la page puis revient. (Jamais de token enregistré.)
        try:
            import forge_jobs
            from hosting_intent import detect_hosting_intent
            wants_hosting = bool(host_site) if host_site is not None else bool(detect_hosting_intent(prompt))
            forge_jobs.register(task_id, user_id, {
                'prompt': prompt, 'platform': platform, 'repository_name': repo_name,
                'project_context': project_context, 'branch': branch, 'workspace': workspace,
                'generation_level': effective_level, 'host_site': host_site, 'model_id': model_id,
                'provider': provider,
            }, hosting=wants_hosting)
        except Exception as e:
            logger.warning(f"État durable non enregistré (la génération continue sans reprise possible): {e}")
        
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
                'generation_level': effective_level,
                'host_site': host_site,
                'model_id': model_id,
                'provider': provider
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


@forge_bp.route('/edit-repo', methods=['POST'])
@login_required
def edit_repo():
    """L'IA MODIFIE un dépôt EXISTANT (GitHub, GitLab ou Bitbucket) : lecture, analyse, réécriture des seuls fichiers concernés, tests de bout en
    bout (navigateur + yeux de l'IA + corrections), puis UN commit. Même suivi que /forge/generate :
    GET /forge/tasks/<id> -> progress.steps (étapes visibles) et progress.result (résumé, fichiers, commit)."""
    try:
        import re
        import forge_jobs
        import repo_editor
        data = request.get_json(silent=True) or {}
        repository = (data.get('repository') or '').strip()
        instructions = (data.get('instructions') or '').strip()
        branch = (data.get('branch') or '').strip()
        model_id = (data.get('model_id') or '').strip() or None
        platform = (data.get('platform') or 'github').lower()

        import git_providers
        if platform not in git_providers.supported_platforms():
            return jsonify({'success': False, 'error': f'Unsupported platform: {platform}'}), 400
        label = git_providers.PLATFORM_LABELS[platform]
        if not re.match(git_providers.repo_name_pattern(platform), repository):
            return jsonify({'success': False, 'error': 'Invalid repository name.'}), 400
        if len(instructions) < 5:
            return jsonify({'success': False, 'error': 'Describe what you want to change.'}), 400
        if branch and not re.match(r'^[A-Za-z0-9_./-]{1,100}$', branch):
            return jsonify({'success': False, 'error': 'Invalid branch name.'}), 400

        user_id = session.get('user_id')
        token = get_user_pat_token(user_id, platform) if user_id else None
        if not token and session.get('user_platform') == platform:
            token = session.get('access_token')
        if not user_id or not token:
            return jsonify({'success': False, 'error': f'Connect {label} in Plugins first.',
                            'code': f'NO_{platform.upper()}_TOKEN'}), 400

        from payments_handlers import get_user_credits
        if get_user_credits(user_id) <= 0:
            return jsonify({'success': False, 'error': 'No forge credits remaining. Please upgrade your plan.',
                            'code': 'INSUFFICIENT_CREDITS', 'upgrade_url': '/pricing'}), 402

        # Une seule mise à jour de dépôt à la fois par utilisateur (évite deux commits concurrents).
        from models_hosting import ForgeTaskState
        running = (db.session.query(ForgeTask.id)
                   .join(ForgeTaskState, ForgeTaskState.task_id == ForgeTask.id)
                   .filter(ForgeTask.user_id == user_id, ForgeTaskState.kind == 'edit_repo',
                           ForgeTask.status.in_(['pending', 'processing'])).first())
        if running:
            return jsonify({'success': False, 'error': 'A repository update is already running. Wait for it to finish.',
                            'task_id': running[0]}), 409

        task = ForgeTask(user_id=user_id, platform=platform, repository_name=repository.split('/')[-1],
                         status='pending', created_at=datetime.utcnow(), updated_at=datetime.utcnow())
        db.session.add(task)
        db.session.commit()
        forge_jobs.register(task.id, user_id, {
            'mode': 'edit_repo', 'platform': platform, 'repository': repository, 'branch': branch,
            'instructions': instructions[:4000], 'model_id': model_id,
        }, hosting=False, kind='edit_repo')

        app_instance = current_app._get_current_object()
        threading.Thread(target=repo_editor.run_repo_edit, args=(app_instance, task.id, token),
                         daemon=True, name=f'repo-edit-{task.id}').start()
        return jsonify({'success': True, 'task_id': task.id, 'status': 'pending',
                        'status_url': f'/forge/tasks/{task.id}'}), 202
    except Exception as e:
        logger.error(f"Erreur dans edit_repo: {str(e)}")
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
                # token personnel (Paramètres/Forge) OU token du plugin GitHub/GitLab/Bitbucket
                user_pat_token = get_user_pat_token(user_id, platform) or None
                if user_pat_token:
                    logger.info(f"📦 Token {platform} (personnel/plugin) trouvé pour user {user_id}")
                else:
                    logger.info(f"ℹ️ Aucun token {platform} pour user {user_id}, utilisation OAuth")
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
    """Récupère la liste des dépôts Git de l'utilisateur (publics ET privés)."""
    try:
        from handlers import get_user_repositories_report
        user_id = session.get('user_id')
        access_token = session.get('access_token')
        platform = request.args.get('platform', 'github').lower()
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        if platform not in ['github', 'gitlab', 'bitbucket']:
            return jsonify({'success': False, 'error': f'Unsupported platform: {platform}'}), 400
        
        # Le token OAuth de connexion n'est utilisable que pour la plateforme de connexion ;
        # les tokens personnels / plugins fonctionnent pour toutes les plateformes.
        oauth_token = access_token if platform == session.get('user_platform') else None
        report = get_user_repositories_report(user_id, platform, oauth_token)
        raw_repos = report['repos']
        source = ','.join(report['sources'])
        
        repositories = [{
            'id': r['id'],
            'name': r['name'],
            'full_name': r['full_name'],
            'private': r.get('private', True),
            'default_branch': r.get('default_branch', 'main'),
            'url': r.get('url', '')
        } for r in raw_repos]
        
        logger.info(f"📁 {len(repositories)} dépôts pour user {user_id} sur {platform} (token: {source or 'aucun'})")
        
        return jsonify({
            'success': True,
            'repositories': repositories,
            'platform': platform,
            'count': len(repositories),
            'token_source': source,
            'has_token': bool(source),
            # Explications affichées à l'utilisateur (token expiré, scope 'repo' absent, SSO, quota...)
            'notes': report['notes']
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
            'tasks': [_task_dict_with_hosting(t) for t in tasks],
            'total': query.count(),
            'limit': limit,
            'offset': offset
        })
        
    except Exception as e:
        logger.error(f"Erreur dans get_tasks: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@forge_bp.route('/tasks/active', methods=['GET'])
@login_required
def get_active_task():
    """La dernière génération « mise en ligne » à montrer à l'utilisateur quand il revient sur la page :
    en cours, ou terminée sans qu'il l'ait vue (jusqu'à 6 h). Permet de retrouver l'écran après avoir
    quitté la plateforme ou fermé l'appareil."""
    try:
        from datetime import timedelta
        from sqlalchemy import or_
        from models_hosting import ForgeTaskState
        user_id = session.get('user_id')
        st = (ForgeTaskState.query
              .filter(ForgeTaskState.user_id == user_id,
                      or_(ForgeTaskState.hosting.is_(True), ForgeTaskState.kind == 'edit_repo'),
                      ForgeTaskState.seen.is_(False),
                      ForgeTaskState.started_at > datetime.utcnow() - timedelta(hours=6))
              .order_by(ForgeTaskState.task_id.desc()).first())
        task = ForgeTask.query.filter_by(id=st.task_id, user_id=user_id).first() if st else None
        return jsonify({'success': True, 'task': _task_dict_with_hosting(task) if task else None})
    except Exception as e:
        logger.error(f"Erreur dans get_active_task: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@forge_bp.route('/tasks/<int:task_id>/ack', methods=['POST'])
@login_required
def ack_task(task_id):
    """L'utilisateur a vu le résultat final : on ne le lui remontre plus au prochain retour."""
    import forge_jobs
    forge_jobs.mark_seen(task_id, session.get('user_id'))
    return jsonify({'success': True})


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
        
        return jsonify({'success': True, 'task': _task_dict_with_hosting(task)})
        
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
            user_pat_token = get_user_pat_token(user_id, task.platform) or None
            if user_pat_token:
                logger.info(f"📦 Token {task.platform} (personnel/plugin) trouvé pour retry user {user_id}")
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

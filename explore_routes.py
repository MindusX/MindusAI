"""
Routes pour le module Explore Hub - Mindus Forge
Blueprint Flask pour l'exploration publique des dépôts et la synchronisation.
"""

from flask import Blueprint, request, jsonify, session, current_app, render_template
import logging

from handlers import login_required
from explore_handlers import (
    sync_user_public_repos,
    get_public_hub_repositories,
    get_repository_stats,
    get_repository_by_id
)
from models import db, User

logger = logging.getLogger(__name__)

# Création du Blueprint
explore_bp = Blueprint('explore', __name__, url_prefix='/explore')


# ============================================================
# ROUTES PUBLIQUES (sans authentification)
# ============================================================

@explore_bp.route('/')
def explore_hub_page():
    """
    Page principale de l'Explore Hub.
    """
    return render_template('explore.html')


@explore_bp.route('/api/repos', methods=['GET'])
def get_public_repos():
    """
    API publique pour récupérer les dépôts indexés.
    Query params:
        - search: terme de recherche
        - platform: filtre par plateforme ('github', 'gitlab', 'bitbucket')
        - page: numéro de page (défaut: 1)
        - per_page: éléments par page (défaut: 12, max: 50)
    """
    try:
        search_query = request.args.get('search', '').strip()
        platform_filter = request.args.get('platform', '').strip()
        page = request.args.get('page', 1, type=int)
        per_page = min(request.args.get('per_page', 12, type=int), 50)
        
        # Valider le filtre de plateforme
        if platform_filter and platform_filter not in ['github', 'gitlab', 'bitbucket']:
            platform_filter = None
        
        # Récupérer les dépôts
        result = get_public_hub_repositories(
            search_query=search_query if search_query else None,
            platform_filter=platform_filter,
            page=page,
            per_page=per_page
        )
        
        return jsonify(result), 200 if result.get('success') else 500
        
    except Exception as e:
        logger.error(f"Erreur dans get_public_repos: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@explore_bp.route('/api/stats', methods=['GET'])
def get_repos_stats():
    """
    API publique pour récupérer les statistiques des dépôts indexés.
    """
    try:
        stats = get_repository_stats()
        return jsonify(stats), 200 if stats.get('success') else 500
        
    except Exception as e:
        logger.error(f"Erreur dans get_repos_stats: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@explore_bp.route('/api/repo/<int:repo_id>', methods=['GET'])
def get_repo_detail(repo_id):
    """
    API publique pour récupérer les détails d'un dépôt spécifique.
    """
    try:
        repo = get_repository_by_id(repo_id)
        if not repo:
            return jsonify({'success': False, 'error': 'Repository not found'}), 404
        
        return jsonify({'success': True, 'repository': repo}), 200
        
    except Exception as e:
        logger.error(f"Erreur dans get_repo_detail: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES PROTÉGÉES (authentification requise)
# ============================================================

@explore_bp.route('/api/sync', methods=['POST'])
@login_required
def sync_repositories():
    """
    Force la synchronisation des dépôts publics de l'utilisateur connecté.
    """
    try:
        user_id = session.get('user_id')
        platform = session.get('user_platform')
        access_token = session.get('access_token')
        
        if not user_id or not platform or not access_token:
            return jsonify({
                'success': False,
                'error': 'User not fully authenticated. Missing platform or token.'
            }), 401
        
        # Lancer la synchronisation
        result = sync_user_public_repos(user_id, platform, access_token)
        
        if result.get('success'):
            return jsonify({
                'success': True,
                'message': 'Repositories synchronized successfully',
                'stats': {
                    'inserted': result.get('inserted', 0),
                    'updated': result.get('updated', 0),
                    'deleted': result.get('deleted', 0),
                    'total': result.get('total', 0)
                }
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': result.get('error', 'Synchronization failed')
            }), 500
        
    except Exception as e:
        logger.error(f"Erreur dans sync_repositories: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@explore_bp.route('/api/my-repos', methods=['GET'])
@login_required
def get_my_shared_repos():
    """
    Récupère les dépôts partagés par l'utilisateur connecté.
    """
    try:
        user_id = session.get('user_id')
        page = request.args.get('page', 1, type=int)
        per_page = min(request.args.get('per_page', 12, type=int), 50)
        
        from sqlalchemy import func
        query = SharedRepository.query.filter_by(user_id=user_id)
        total_count = query.count()
        offset = (page - 1) * per_page
        
        repositories = query.order_by(SharedRepository.created_at.desc()).offset(offset).limit(per_page).all()
        
        total_pages = (total_count + per_page - 1) // per_page if total_count > 0 else 1
        
        return jsonify({
            'success': True,
            'repositories': [repo.to_dict() for repo in repositories],
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total_count': total_count,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            }
        }), 200
        
    except Exception as e:
        logger.error(f"Erreur dans get_my_shared_repos: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@explore_bp.route('/api/sync-status', methods=['GET'])
@login_required
def get_sync_status():
    """
    Vérifie si l'utilisateur a déjà synchronisé ses dépôts.
    """
    try:
        user_id = session.get('user_id')
        platform = session.get('user_platform')
        
        if not user_id or not platform:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        repo_count = SharedRepository.query.filter_by(user_id=user_id, platform=platform).count()
        
        return jsonify({
            'success': True,
            'has_repos': repo_count > 0,
            'repo_count': repo_count,
            'last_sync': None  # À implémenter si besoin
        }), 200
        
    except Exception as e:
        logger.error(f"Erreur dans get_sync_status: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# IMPORT POUR ÉVITER LES IMPORTS CIRCULAIRES
# ============================================================

from models import SharedRepository

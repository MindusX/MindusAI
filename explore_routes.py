"""
Routes pour le module Explore Hub - Mindus Forge
Blueprint Flask pour l'exploration publique des dépôts et la synchronisation.
VERSION AMÉLIORÉE : Routes admin pour chargement massif de dépôts GitHub.
AVEC AFFICHAGE CORRECT DES STATISTIQUES (incluant dépôts officiels)
"""

from flask import Blueprint, request, jsonify, session, current_app, render_template
import logging
import os

from handlers import login_required
from explore_handlers import (
    sync_user_public_repos,
    get_public_hub_repositories,
    get_repository_stats,
    get_repository_by_id,
    sync_popular_repos_to_hub,
    get_sync_status
)
from models import db, User, SharedRepository

logger = logging.getLogger(__name__)

# Création du Blueprint
explore_bp = Blueprint('explore', __name__, url_prefix='/explore')


# ============================================================
# ROUTES PUBLIQUES (sans authentification)
# ============================================================

@explore_bp.route('/')
def explore_hub_page():
    """Page principale de l'Explore Hub."""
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
        
        if platform_filter and platform_filter not in ['github', 'gitlab', 'bitbucket']:
            platform_filter = None
        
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
    INCLUT MAINTENANT LES DÉPÔTS OFFICIELS.
    """
    try:
        stats = get_repository_stats()
        return jsonify(stats), 200 if stats.get('success') else 500
        
    except Exception as e:
        logger.error(f"Erreur dans get_repos_stats: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@explore_bp.route('/api/repo/<int:repo_id>', methods=['GET'])
def get_repo_detail(repo_id):
    """API publique pour récupérer les détails d'un dépôt spécifique."""
    try:
        repo = get_repository_by_id(repo_id)
        if not repo:
            return jsonify({'success': False, 'error': 'Repository not found'}), 404
        
        return jsonify({'success': True, 'repository': repo}), 200
        
    except Exception as e:
        logger.error(f"Erreur dans get_repo_detail: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES ADMIN POUR CHARGEMENT MASSIF
# ============================================================

def is_admin_user() -> bool:
    """Vérifie si l'utilisateur actuel est admin."""
    user_id = session.get('user_id')
    if not user_id:
        return False
    
    try:
        user = User.query.get(user_id)
        return user is not None and user.is_admin
    except Exception:
        return False


@explore_bp.route('/api/admin/sync-popular', methods=['POST'])
def admin_sync_popular_repos():
    """
    Route ADMIN : Lance la synchronisation massive des dépôts GitHub populaires.
    Accessible uniquement aux administrateurs.
    
    Body JSON (optionnel):
        - limit: nombre max de dépôts (défaut: 10000, max: 100000)
        - sort_by: 'stars', 'updated', 'created' (défaut: 'stars')
        - min_stars: nombre minimum d'étoiles (défaut: 50)
        - clear_existing: supprimer les anciens dépôts avant import (défaut: False)
    """
    if not is_admin_user():
        logger.warning(f"⛔ Tentative non autorisée d'accès à /admin/sync-popular")
        return jsonify({'success': False, 'error': 'Admin access required'}), 403
    
    try:
        data = request.get_json() or {}
        
        limit = min(data.get('limit', 10000), 100000)
        sort_by = data.get('sort_by', 'stars')
        min_stars = data.get('min_stars', 50)
        clear_existing = data.get('clear_existing', False)
        
        github_token = os.environ.get('GITHUB_PAT_TOKEN')
        
        if not github_token:
            logger.warning("⚠️ GITHUB_PAT_TOKEN non configuré - taux limité à 60 requêtes/heure")
        
        logger.info(f"🚀 Lancement synchronisation massive: limit={limit}, sort_by={sort_by}, min_stars={min_stars}")
        
        result = sync_popular_repos_to_hub(
            github_token=github_token,
            limit=limit,
            sort_by=sort_by,
            min_stars=min_stars,
            clear_existing=clear_existing
        )
        
        if result.get('success'):
            return jsonify({
                'success': True,
                'message': f"Synchronisation terminée: {result.get('inserted', 0)} nouveaux dépôts",
                'stats': {
                    'inserted': result.get('inserted', 0),
                    'updated': result.get('updated', 0),
                    'total_in_hub': result.get('total_in_hub', 0),
                    'fetched': result.get('fetched', 0)
                }
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': result.get('error', 'Erreur lors de la synchronisation')
            }), 500
        
    except Exception as e:
        logger.error(f"Erreur dans admin_sync_popular_repos: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@explore_bp.route('/api/admin/sync-status', methods=['GET'])
def admin_sync_status():
    """Route ADMIN : Récupère l'état actuel de la synchronisation."""
    if not is_admin_user():
        return jsonify({'success': False, 'error': 'Admin access required'}), 403
    
    try:
        status = get_sync_status()
        return jsonify(status), 200 if status.get('success') else 500
        
    except Exception as e:
        logger.error(f"Erreur dans admin_sync_status: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@explore_bp.route('/api/admin/clear-official', methods=['DELETE'])
def admin_clear_official_repos():
    """Route ADMIN : Supprime tous les dépôts officiels du hub."""
    if not is_admin_user():
        return jsonify({'success': False, 'error': 'Admin access required'}), 403
    
    try:
        deleted_count = SharedRepository.query.filter_by(is_official=True).delete()
        db.session.commit()
        
        logger.info(f"🗑️ Admin a supprimé {deleted_count} dépôts officiels")
        
        return jsonify({
            'success': True,
            'deleted_count': deleted_count,
            'message': f'{deleted_count} official repositories removed'
        }), 200
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur dans admin_clear_official_repos: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTE DEBUG POUR VÉRIFIER L'ÉTAT DES DÉPÔTS
# ============================================================

@explore_bp.route('/api/debug/official-count', methods=['GET'])
def debug_official_count():
    """
    Route DEBUG : Affiche le nombre de dépôts officiels.
    Utilisée pour diagnostiquer les problèmes d'affichage.
    """
    try:
        total = SharedRepository.query.count()
        official = SharedRepository.query.filter_by(is_official=True).count()
        with_user = SharedRepository.query.filter(SharedRepository.user_id.isnot(None)).count()
        without_user = SharedRepository.query.filter(SharedRepository.user_id.is_(None)).count()
        
        # Récupérer un échantillon des dépôts officiels
        sample = SharedRepository.query.filter_by(is_official=True).limit(5).all()
        sample_data = [{'id': r.id, 'repo_name': r.repo_name, 'platform': r.platform} for r in sample]
        
        return jsonify({
            'success': True,
            'total_repositories': total,
            'official_repositories': official,
            'repositories_with_user': with_user,
            'repositories_without_user': without_user,
            'sample_official_repos': sample_data
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES PROTÉGÉES (authentification requise)
# ============================================================

@explore_bp.route('/api/sync', methods=['POST'])
@login_required
def sync_repositories():
    """Force la synchronisation des dépôts publics de l'utilisateur connecté."""
    try:
        user_id = session.get('user_id')
        platform = session.get('user_platform')
        access_token = session.get('access_token')
        
        if not user_id or not platform or not access_token:
            return jsonify({
                'success': False,
                'error': 'User not fully authenticated. Missing platform or token.'
            }), 401
        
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
    """Récupère les dépôts partagés par l'utilisateur connecté."""
    try:
        user_id = session.get('user_id')
        page = request.args.get('page', 1, type=int)
        per_page = min(request.args.get('per_page', 12, type=int), 50)
        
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
def get_sync_status_user():
    """Vérifie si l'utilisateur a déjà synchronisé ses dépôts."""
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
            'last_sync': None
        }), 200
        
    except Exception as e:
        logger.error(f"Erreur dans get_sync_status_user: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

"""
Routes pour le module Explore Hub - Mindus Forge
Blueprint Flask pour l'exploration publique des dépôts et la synchronisation.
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
    sync_popular_repos_to_hub
)
from models import db, User, SharedRepository

logger = logging.getLogger(__name__)

explore_bp = Blueprint('explore', __name__, url_prefix='/explore')


# ============================================================
# ROUTES PUBLIQUES
# ============================================================

@explore_bp.route('/')
def explore_hub_page():
    return render_template('explore.html')


@explore_bp.route('/api/repos', methods=['GET'])
def get_public_repos():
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
        logger.error(f"Erreur get_public_repos: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@explore_bp.route('/api/stats', methods=['GET'])
def get_repos_stats():
    try:
        stats = get_repository_stats()
        return jsonify(stats), 200 if stats.get('success') else 500
    except Exception as e:
        logger.error(f"Erreur get_repos_stats: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES ADMIN POUR CHARGEMENT MASSIF
# ============================================================

def is_admin_user() -> bool:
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
    """Route ADMIN : Lance la synchronisation massive des dépôts GitHub."""
    if not is_admin_user():
        logger.warning(f"⛔ Accès non autorisé à /admin/sync-popular")
        return jsonify({'success': False, 'error': 'Admin access required'}), 403
    
    try:
        data = request.get_json() or {}
        limit = min(data.get('limit', 1000), 10000)
        clear_existing = data.get('clear_existing', False)
        
        # Récupérer le token depuis la config Flask
        github_token = current_app.config.get('GITHUB_PAT_TOKEN')
        
        if not github_token:
            logger.error("❌ GITHUB_PAT_TOKEN non configuré dans l'application!")
            return jsonify({
                'success': False, 
                'error': 'GitHub token not configured. Please set GITHUB_PAT_TOKEN environment variable.'
            }), 500
        
        logger.info(f"🚀 Lancement synchronisation: limit={limit}, clear={clear_existing}")
        logger.info(f"🔑 Token GitHub présent: {bool(github_token)} (longueur: {len(github_token)})")
        
        result = sync_popular_repos_to_hub(
            github_token=github_token,
            limit=limit,
            clear_existing=clear_existing
        )
        
        if result.get('success'):
            return jsonify({
                'success': True,
                'message': f"Synchronisation terminée: {result.get('inserted', 0)} nouveaux dépôts",
                'stats': {
                    'inserted': result.get('inserted', 0),
                    'updated': result.get('updated', 0),
                    'total_official': result.get('total_official', 0),
                    'total_all': result.get('total_all', 0)
                }
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': result.get('error', 'Erreur lors de la synchronisation')
            }), 500
        
    except Exception as e:
        logger.error(f"Erreur admin_sync_popular_repos: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@explore_bp.route('/api/admin/clear-official', methods=['DELETE'])
def admin_clear_official_repos():
    """Route ADMIN : Supprime tous les dépôts officiels."""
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
        logger.error(f"Erreur admin_clear_official_repos: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@explore_bp.route('/api/debug/official-count', methods=['GET'])
def debug_official_count():
    """Route DEBUG : Affiche l'état des dépôts."""
    try:
        total = SharedRepository.query.count()
        official = SharedRepository.query.filter_by(is_official=True).count()
        with_user = SharedRepository.query.filter(SharedRepository.user_id.isnot(None)).count()
        without_user = SharedRepository.query.filter(SharedRepository.user_id.is_(None)).count()
        
        sample = SharedRepository.query.filter_by(is_official=True).limit(5).all()
        sample_data = [{'id': r.id, 'repo_name': r.repo_name} for r in sample]
        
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
# ROUTES UTILISATEUR
# ============================================================

@explore_bp.route('/api/sync', methods=['POST'])
@login_required
def sync_repositories():
    try:
        user_id = session.get('user_id')
        platform = session.get('user_platform')
        access_token = session.get('access_token')
        
        if not user_id or not platform or not access_token:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        result = sync_user_public_repos(user_id, platform, access_token)
        
        if result.get('success'):
            return jsonify({
                'success': True,
                'stats': {
                    'inserted': result.get('inserted', 0),
                    'updated': result.get('updated', 0),
                    'total': result.get('total', 0)
                }
            }), 200
        else:
            return jsonify({'success': False, 'error': result.get('error')}), 500
        
    except Exception as e:
        logger.error(f"Erreur sync_repositories: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

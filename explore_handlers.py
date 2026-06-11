"""
Handlers pour le module Explore Hub - Mindus Forge
Gère la synchronisation des dépôts publics via les API tierces et l'indexation PostgreSQL.
VERSION AMÉLIORÉE : Support du chargement massif de dépôts publics GitHub (jusqu'à 100 000)
"""

import logging
import requests
from datetime import datetime
from typing import List, Dict, Optional, Any
from sqlalchemy import or_, and_, func
from flask import current_app

from models import db, User, SharedRepository

logger = logging.getLogger(__name__)

# Configuration des API
GITHUB_API_URL = "https://api.github.com"
GITLAB_API_URL = "https://gitlab.com/api/v4"
BITBUCKET_API_URL = "https://api.bitbucket.org/2.0"

# ============================================================
# CHARGEMENT MASSIF DE DÉPÔTS PUBLICS GITHUB
# ============================================================

# Utilisateur système pour les dépôts officiels
SYSTEM_EXPLORE_USER_ID = None


def get_or_create_system_explore_user() -> int:
    """Crée ou récupère un utilisateur système pour les dépôts officiels."""
    global SYSTEM_EXPLORE_USER_ID
    
    try:
        system_user = User.query.filter_by(username="explore_hub_system", platform="system").first()
        
        if system_user:
            SYSTEM_EXPLORE_USER_ID = system_user.id
            logger.info(f"✅ Utilisateur système Explore Hub trouvé: ID {SYSTEM_EXPLORE_USER_ID}")
            return SYSTEM_EXPLORE_USER_ID
        
        system_user = User(
            username="explore_hub_system",
            name="Explore Hub System",
            email="system@explore.mindusforge.com",
            platform="system",
            platform_id="system_0",
            is_active=True,
            created_at=datetime.utcnow(),
            last_login=datetime.utcnow()
        )
        db.session.add(system_user)
        db.session.commit()
        
        SYSTEM_EXPLORE_USER_ID = system_user.id
        logger.info(f"✅ Utilisateur système Explore Hub créé: ID {SYSTEM_EXPLORE_USER_ID}")
        return SYSTEM_EXPLORE_USER_ID
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur création utilisateur système: {e}")
        return 0


def fetch_popular_github_repos(
    github_token: str = None,
    limit: int = 10000,
    sort_by: str = "stars",
    min_stars: int = 10
) -> List[Dict[str, Any]]:
    """
    Récupère les dépôts GitHub les plus populaires.
    """
    repositories = []
    per_page = 100
    max_pages = min((limit + per_page - 1) // per_page, 100)  # Max 100 pages
    page = 1
    
    headers = {'Accept': 'application/vnd.github.v3+json'}
    if github_token:
        headers['Authorization'] = f'token {github_token}'
        logger.info(f"🔑 Utilisation du token GitHub PAT pour l'API")
    else:
        logger.warning(f"⚠️ Pas de token GitHub - limite de 60 requêtes/heure")
        return []
    
    # Requête pour les dépôts populaires
    query = f"stars:>={min_stars}"
    sort_param = "stars"
    url = f"{GITHUB_API_URL}/search/repositories"
    
    logger.info(f"🚀 Début récupération dépôts GitHub: {limit} max, stars>={min_stars}")
    
    while page <= max_pages and len(repositories) < limit:
        try:
            params = {
                'q': query,
                'sort': sort_param,
                'order': 'desc',
                'per_page': per_page,
                'page': page
            }
            
            response = requests.get(url, headers=headers, params=params, timeout=30)
            
            if response.status_code != 200:
                logger.error(f"Erreur GitHub API (page {page}): {response.status_code}")
                if response.status_code == 403:
                    error_msg = response.json().get('message', '')
                    if 'rate limit' in error_msg.lower():
                        logger.error("⚠️ Rate limit GitHub atteint!")
                break
            
            data = response.json()
            items = data.get('items', [])
            
            if not items:
                logger.info(f"Plus de dépôts trouvés à la page {page}")
                break
            
            for repo in items:
                if len(repositories) >= limit:
                    break
                
                language = repo.get('language', 'Unknown')
                estimated_files = max(1, repo.get('size', 0) // 1024) if repo.get('size') else 0
                
                repositories.append({
                    'repo_name': repo['full_name'],
                    'platform': 'github',
                    'html_url': repo['html_url'],
                    'clone_url': repo['clone_url'],
                    'description': repo.get('description', '')[:500],
                    'tech_stack': language,
                    'files_count': estimated_files,
                    'stars': repo.get('stargazers_count', 0),
                    'forks': repo.get('forks_count', 0),
                    'owner': repo['owner']['login'],
                    'owner_avatar': repo['owner']['avatar_url']
                })
            
            logger.info(f"📦 Page {page}: {len(items)} dépôts (total: {len(repositories)})")
            page += 1
            
        except Exception as e:
            logger.error(f"Exception page {page}: {str(e)}")
            break
    
    logger.info(f"✅ {len(repositories)} dépôts récupérés depuis GitHub")
    return repositories


def sync_popular_repos_to_hub(
    github_token: str = None,
    limit: int = 1000,
    clear_existing: bool = False
) -> Dict[str, Any]:
    """
    Synchronise les dépôts GitHub populaires dans la table SharedRepository.
    """
    try:
        logger.info("=" * 50)
        logger.info("🚀 SYNC POPULAR REPOS TO HUB")
        logger.info(f"Token présent: {bool(github_token)}")
        logger.info(f"Limit: {limit}, Clear existing: {clear_existing}")
        logger.info("=" * 50)
        
        if clear_existing:
            logger.info(f"🗑️ Suppression des anciens dépôts officiels...")
            deleted_count = SharedRepository.query.filter_by(is_official=True).delete()
            db.session.commit()
            logger.info(f"   {deleted_count} dépôts supprimés")
        
        # Récupérer les dépôts populaires
        repositories = fetch_popular_github_repos(
            github_token=github_token,
            limit=limit,
            min_stars=10
        )
        
        if not repositories:
            logger.error("❌ Aucun dépôt récupéré!")
            return {'success': False, 'error': 'No repositories fetched'}
        
        logger.info(f"📊 {len(repositories)} dépôts à traiter")
        
        inserted_count = 0
        updated_count = 0
        
        for repo_data in repositories:
            repo_name = repo_data['repo_name']
            
            existing_repo = SharedRepository.query.filter_by(
                repo_name=repo_name,
                platform='github'
            ).first()
            
            if existing_repo:
                existing_repo.html_url = repo_data['html_url']
                existing_repo.clone_url = repo_data['clone_url']
                existing_repo.description = repo_data.get('description', '')
                existing_repo.tech_stack = repo_data.get('tech_stack', 'Unknown')
                existing_repo.files_count = repo_data.get('files_count', 0)
                existing_repo.is_official = True
                existing_repo.updated_at = datetime.utcnow()
                updated_count += 1
            else:
                new_repo = SharedRepository(
                    user_id=None,
                    repo_name=repo_name,
                    platform='github',
                    html_url=repo_data['html_url'],
                    clone_url=repo_data['clone_url'],
                    description=repo_data.get('description', ''),
                    tech_stack=repo_data.get('tech_stack', 'Unknown'),
                    files_count=repo_data.get('files_count', 0),
                    is_official=True,
                    is_indexed_for_ai=False,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.session.add(new_repo)
                inserted_count += 1
            
            # Commit par lots pour éviter la surcharge mémoire
            if (inserted_count + updated_count) % 100 == 0:
                db.session.commit()
                logger.info(f"   Progress: {inserted_count} inserted, {updated_count} updated")
        
        db.session.commit()
        
        total_official = SharedRepository.query.filter_by(is_official=True).count()
        total_all = SharedRepository.query.count()
        
        logger.info("=" * 50)
        logger.info(f"✅ SYNCHRONISATION TERMINÉE")
        logger.info(f"   Insérés: {inserted_count}")
        logger.info(f"   Mis à jour: {updated_count}")
        logger.info(f"   Total officiels: {total_official}")
        logger.info(f"   Total général: {total_all}")
        logger.info("=" * 50)
        
        return {
            'success': True,
            'inserted': inserted_count,
            'updated': updated_count,
            'total_official': total_official,
            'total_all': total_all
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur sync_popular_repos_to_hub: {str(e)}")
        import traceback
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS PUBLIQUES POUR L'AFFICHAGE
# ============================================================

def get_public_hub_repositories(
    search_query: str = None,
    platform_filter: str = None,
    page: int = 1,
    per_page: int = 12
) -> Dict[str, Any]:
    """
    Récupère les dépôts publics indexés avec pagination et filtres.
    INCLUT LES DÉPÔTS OFFICIELS (user_id = NULL).
    """
    try:
        query = SharedRepository.query
        
        if platform_filter and platform_filter in ['github', 'gitlab', 'bitbucket']:
            query = query.filter_by(platform=platform_filter)
        
        if search_query and search_query.strip():
            search_term = f"%{search_query.strip()}%"
            query = query.filter(
                or_(
                    SharedRepository.repo_name.ilike(search_term),
                    SharedRepository.description.ilike(search_term),
                    SharedRepository.tech_stack.ilike(search_term)
                )
            )
        
        total_count = query.count()
        offset = (page - 1) * per_page
        
        repositories = query.order_by(SharedRepository.created_at.desc()).offset(offset).limit(per_page).all()
        
        results = []
        for repo in repositories:
            repo_dict = {
                'id': repo.id,
                'repo_name': repo.repo_name,
                'platform': repo.platform,
                'html_url': repo.html_url,
                'clone_url': repo.clone_url,
                'description': repo.description,
                'tech_stack': repo.tech_stack,
                'files_count': repo.files_count,
                'is_official': repo.is_official,
                'created_at': repo.created_at.isoformat() if repo.created_at else None
            }
            
            if repo.user:
                repo_dict['user_name'] = repo.user.name or repo.user.username
                repo_dict['user_username'] = repo.user.username
                repo_dict['user_avatar'] = repo.user.avatar_url
            else:
                repo_dict['user_name'] = 'Explore Hub'
                repo_dict['user_username'] = 'explore'
                repo_dict['user_avatar'] = 'https://i.postimg.cc/NMwTyxGH/51447-removebg-preview.png'
            
            results.append(repo_dict)
        
        total_pages = (total_count + per_page - 1) // per_page if total_count > 0 else 1
        
        return {
            'success': True,
            'repositories': results,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total_count': total_count,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            }
        }
        
    except Exception as e:
        logger.error(f"Erreur get_public_hub_repositories: {str(e)}")
        return {
            'success': False,
            'error': str(e),
            'repositories': [],
            'pagination': {
                'current_page': 1,
                'per_page': per_page,
                'total_count': 0,
                'total_pages': 1,
                'has_next': False,
                'has_prev': False
            }
        }


def get_repository_stats() -> Dict[str, Any]:
    """Récupère les statistiques globales des dépôts indexés."""
    try:
        total_repos = SharedRepository.query.count()
        repos_by_platform = {}
        
        for platform in ['github', 'gitlab', 'bitbucket']:
            count = SharedRepository.query.filter_by(platform=platform).count()
            repos_by_platform[platform] = count
        
        official_repos = SharedRepository.query.filter_by(is_official=True).count()
        user_repos = SharedRepository.query.filter(SharedRepository.user_id.isnot(None)).count()
        
        top_tech_stacks = db.session.query(
            SharedRepository.tech_stack,
            func.count(SharedRepository.id).label('count')
        ).group_by(SharedRepository.tech_stack).order_by(func.count(SharedRepository.id).desc()).limit(10).all()
        
        return {
            'success': True,
            'total_repositories': total_repos,
            'official_repositories': official_repos,
            'user_repositories': user_repos,
            'by_platform': repos_by_platform,
            'top_tech_stacks': [{'tech': ts[0], 'count': ts[1]} for ts in top_tech_stacks]
        }
        
    except Exception as e:
        logger.error(f"Erreur get_repository_stats: {str(e)}")
        return {'success': False, 'error': str(e)}


def get_repository_by_id(repo_id: int) -> Optional[Dict[str, Any]]:
    """Récupère un dépôt spécifique par son ID."""
    try:
        repo = SharedRepository.query.get(repo_id)
        if not repo:
            return None
        
        result = {
            'id': repo.id,
            'repo_name': repo.repo_name,
            'platform': repo.platform,
            'html_url': repo.html_url,
            'clone_url': repo.clone_url,
            'description': repo.description,
            'tech_stack': repo.tech_stack,
            'files_count': repo.files_count,
            'is_official': repo.is_official
        }
        
        if repo.user:
            result['user_name'] = repo.user.name or repo.user.username
            result['user_username'] = repo.user.username
            result['user_avatar'] = repo.user.avatar_url
        else:
            result['user_name'] = 'Explore Hub'
            result['user_username'] = 'explore'
            result['user_avatar'] = 'https://i.postimg.cc/NMwTyxGH/51447-removebg-preview.png'
        
        return result
        
    except Exception as e:
        logger.error(f"Erreur get_repository_by_id: {str(e)}")
        return None


# ============================================================
# FONCTIONS UTILISATEUR (conservées)
# ============================================================

def sync_user_public_repos(user_id: int, platform: str, access_token: str) -> Dict[str, Any]:
    """Synchronise tous les dépôts publics d'un utilisateur."""
    try:
        logger.info(f"Début synchronisation user {user_id} sur {platform}")
        
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        # Pour l'instant, on ne supporte que GitHub pour les utilisateurs
        if platform != 'github':
            return {'success': True, 'inserted': 0, 'updated': 0, 'deleted': 0, 'total': 0}
        
        headers = {
            'Authorization': f'Bearer {access_token}',
            'Accept': 'application/vnd.github.v3+json'
        }
        
        url = f"{GITHUB_API_URL}/users/{user.username}/repos"
        response = requests.get(url, headers=headers, params={'visibility': 'public', 'per_page': 100}, timeout=30)
        
        if response.status_code != 200:
            logger.error(f"Erreur GitHub API: {response.status_code}")
            return {'success': False, 'error': f'GitHub API error: {response.status_code}'}
        
        repos = response.json()
        
        inserted_count = 0
        updated_count = 0
        
        for repo in repos:
            if repo.get('private', True):
                continue
            
            repo_name = repo['name']
            
            existing = SharedRepository.query.filter_by(
                user_id=user_id,
                repo_name=repo_name,
                platform='github'
            ).first()
            
            if existing:
                existing.html_url = repo['html_url']
                existing.clone_url = repo['clone_url']
                existing.description = repo.get('description', '')
                existing.tech_stack = repo.get('language', 'Unknown')
                existing.updated_at = datetime.utcnow()
                updated_count += 1
            else:
                new_repo = SharedRepository(
                    user_id=user_id,
                    repo_name=repo_name,
                    platform='github',
                    html_url=repo['html_url'],
                    clone_url=repo['clone_url'],
                    description=repo.get('description', ''),
                    tech_stack=repo.get('language', 'Unknown'),
                    is_official=False,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.session.add(new_repo)
                inserted_count += 1
        
        db.session.commit()
        
        logger.info(f"✅ User {user_id} synced: +{inserted_count} ~{updated_count}")
        
        return {
            'success': True,
            'inserted': inserted_count,
            'updated': updated_count,
            'deleted': 0,
            'total': len(repos)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur sync_user_public_repos: {str(e)}")
        return {'success': False, 'error': str(e)}

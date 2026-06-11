"""
Handlers pour le module Explore Hub - Mindus Forge
Gère la synchronisation des dépôts publics via les API tierces et l'indexation PostgreSQL.
VERSION AMÉLIORÉE : Support du chargement massif de dépôts publics GitHub (jusqu'à 100 000)
AVEC AFFICHAGE CORRECT DES DÉPÔTS OFFICIELS (user_id = NULL)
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

# Utilisateur système pour les dépôts officiels (créé automatiquement)
SYSTEM_EXPLORE_USER_ID = None


def get_or_create_system_explore_user() -> int:
    """
    Crée ou récupère un utilisateur système pour les dépôts officiels.
    Cet utilisateur n'a pas de compte OAuth réel.
    """
    global SYSTEM_EXPLORE_USER_ID
    
    try:
        # Vérifier si l'utilisateur système existe déjà
        system_user = User.query.filter_by(username="explore_hub_system", platform="system").first()
        
        if system_user:
            SYSTEM_EXPLORE_USER_ID = system_user.id
            logger.info(f"✅ Utilisateur système Explore Hub trouvé: ID {SYSTEM_EXPLORE_USER_ID}")
            return SYSTEM_EXPLORE_USER_ID
        
        # Créer l'utilisateur système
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
    min_stars: int = 50
) -> List[Dict[str, Any]]:
    """
    Récupère les dépôts GitHub les plus populaires.
    
    Args:
        github_token: Token GitHub (optionnel, sans token limite à 60 req/h)
        limit: Nombre maximum de dépôts à récupérer (max 100 000)
        sort_by: 'stars', 'updated', 'created'
        min_stars: Nombre minimum d'étoiles
    
    Returns:
        Liste des dépôts publics
    """
    repositories = []
    per_page = 100
    max_pages = (limit + per_page - 1) // per_page
    page = 1
    
    headers = {
        'Accept': 'application/vnd.github.v3+json'
    }
    if github_token:
        headers['Authorization'] = f'token {github_token}'
        logger.info(f"🔑 Utilisation du token GitHub pour l'API (taux plus élevé)")
    else:
        logger.warning(f"⚠️ Pas de token GitHub - limite de 60 requêtes/heure")
    
    query = f"stars:>={min_stars}"
    
    if sort_by == "stars":
        sort_param = "stars"
    elif sort_by == "updated":
        sort_param = "updated"
    else:
        sort_param = "created"
    
    url = f"{GITHUB_API_URL}/search/repositories"
    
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
                if response.status_code == 403 and 'rate limit' in response.text.lower():
                    logger.error("⚠️ Rate limit GitHub atteint. Utilisez un token pour plus de requêtes.")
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
                    'repo_name': f"{repo['owner']['login']}/{repo['name']}",
                    'platform': 'github',
                    'html_url': repo['html_url'],
                    'clone_url': repo['clone_url'],
                    'description': repo.get('description', ''),
                    'tech_stack': language,
                    'files_count': estimated_files,
                    'stars': repo.get('stargazers_count', 0),
                    'forks': repo.get('forks_count', 0),
                    'owner': repo['owner']['login'],
                    'owner_avatar': repo['owner']['avatar_url']
                })
            
            logger.info(f"📦 Page {page}: {len(items)} dépôts récupérés (total: {len(repositories)})")
            page += 1
            
        except Exception as e:
            logger.error(f"Exception lors de la récupération GitHub (page {page}): {str(e)}")
            break
    
    logger.info(f"✅ {len(repositories)} dépôts populaires récupérés depuis GitHub")
    return repositories


def sync_popular_repos_to_hub(
    github_token: str = None,
    limit: int = 10000,
    sort_by: str = "stars",
    min_stars: int = 50,
    clear_existing: bool = False
) -> Dict[str, Any]:
    """
    Synchronise les dépôts GitHub populaires dans la table SharedRepository.
    
    Args:
        github_token: Token GitHub optionnel
        limit: Nombre maximum de dépôts à importer
        sort_by: 'stars', 'updated', 'created'
        min_stars: Nombre minimum d'étoiles
        clear_existing: Si True, supprime les anciens dépôts officiels avant d'importer
    
    Returns:
        Statistiques de synchronisation
    """
    try:
        # Récupérer ou créer l'utilisateur système
        system_user_id = get_or_create_system_explore_user()
        if system_user_id == 0:
            return {'success': False, 'error': 'Cannot create system user'}
        
        if clear_existing:
            logger.info(f"🗑️ Suppression des anciens dépôts officiels...")
            deleted_count = SharedRepository.query.filter_by(
                is_official=True,
                platform='github'
            ).delete()
            db.session.commit()
            logger.info(f"   {deleted_count} dépôts supprimés")
        
        # Récupérer les dépôts populaires
        repositories = fetch_popular_github_repos(
            github_token=github_token,
            limit=limit,
            sort_by=sort_by,
            min_stars=min_stars
        )
        
        if not repositories:
            return {'success': False, 'error': 'No repositories fetched'}
        
        # Statistiques
        inserted_count = 0
        updated_count = 0
        
        for repo_data in repositories:
            repo_name = repo_data['repo_name']
            
            # Vérifier si le dépôt existe déjà (par nom complet)
            existing_repo = SharedRepository.query.filter_by(
                repo_name=repo_name,
                platform='github'
            ).first()
            
            if existing_repo:
                # Mise à jour
                existing_repo.html_url = repo_data['html_url']
                existing_repo.clone_url = repo_data['clone_url']
                existing_repo.description = repo_data.get('description', '')
                existing_repo.tech_stack = repo_data.get('tech_stack', 'Unknown')
                existing_repo.files_count = repo_data.get('files_count', 0)
                existing_repo.is_official = True
                existing_repo.updated_at = datetime.utcnow()
                updated_count += 1
            else:
                # Création - user_id = NULL car dépôt officiel
                new_repo = SharedRepository(
                    user_id=None,  # Important: NULL pour les dépôts officiels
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
        
        db.session.commit()
        
        total_repos = SharedRepository.query.filter_by(
            platform='github',
            is_official=True
        ).count()
        
        logger.info(
            f"✅ Synchronisation terminée: "
            f"{inserted_count} insérés, {updated_count} mis à jour. "
            f"Total dépôts officiels dans le hub: {total_repos}"
        )
        
        return {
            'success': True,
            'inserted': inserted_count,
            'updated': updated_count,
            'total_in_hub': total_repos,
            'fetched': len(repositories)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur lors de la synchronisation massive: {str(e)}")
        return {'success': False, 'error': str(e)}


def get_sync_status() -> Dict[str, Any]:
    """
    Récupère l'état actuel de la synchronisation des dépôts officiels.
    """
    try:
        total_official_repos = SharedRepository.query.filter_by(
            is_official=True
        ).count()
        
        # Statistiques par tech stack
        tech_stats = db.session.query(
            SharedRepository.tech_stack,
            func.count(SharedRepository.id).label('count')
        ).filter_by(is_official=True).group_by(
            SharedRepository.tech_stack
        ).order_by(func.count(SharedRepository.id).desc()).limit(20).all()
        
        return {
            'success': True,
            'total_official_repos': total_official_repos,
            'last_sync': None,
            'top_tech_stacks': [{'tech': ts[0], 'count': ts[1]} for ts in tech_stats]
        }
        
    except Exception as e:
        logger.error(f"Erreur get_sync_status: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS EXISTANTES (conservées et améliorées)
# ============================================================

def fetch_github_public_repos(access_token: str, username: str = None) -> List[Dict[str, Any]]:
    """Récupère tous les dépôts publics d'un utilisateur GitHub."""
    repositories = []
    page = 1
    per_page = 100
    max_pages = 50
    
    headers = {
        'Authorization': f'Bearer {access_token}',
        'Accept': 'application/vnd.github.v3+json'
    }
    
    if username:
        url = f"{GITHUB_API_URL}/users/{username}/repos"
    else:
        url = f"{GITHUB_API_URL}/user/repos"
    
    while page <= max_pages:
        try:
            response = requests.get(
                url,
                headers=headers,
                params={'page': page, 'per_page': per_page, 'visibility': 'public', 'sort': 'updated'},
                timeout=30
            )
            
            if response.status_code != 200:
                logger.error(f"Erreur GitHub API: {response.status_code}")
                break
            
            repos = response.json()
            if not repos:
                break
            
            for repo in repos:
                if not repo.get('private', True):
                    language = repo.get('language', 'Unknown')
                    
                    files_count = 0
                    try:
                        contents_url = repo.get('contents_url', '').replace('{+path}', '')
                        if contents_url:
                            contents_response = requests.get(contents_url, headers=headers, timeout=10)
                            if contents_response.status_code == 200:
                                files_count = len(contents_response.json())
                    except Exception:
                        pass
                    
                    repositories.append({
                        'repo_name': repo['name'],
                        'platform': 'github',
                        'html_url': repo['html_url'],
                        'clone_url': repo['clone_url'],
                        'description': repo.get('description', ''),
                        'tech_stack': language,
                        'files_count': files_count
                    })
            
            if 'next' in response.links:
                page += 1
            else:
                break
                
        except Exception as e:
            logger.error(f"Exception lors de la récupération GitHub: {str(e)}")
            break
    
    return repositories


def fetch_gitlab_public_repos(access_token: str, username: str = None) -> List[Dict[str, Any]]:
    """Récupère tous les dépôts publics d'un utilisateur GitLab."""
    repositories = []
    page = 1
    per_page = 100
    max_pages = 50
    
    headers = {'Authorization': f'Bearer {access_token}'}
    
    if username:
        url = f"{GITLAB_API_URL}/users/{username}/projects"
    else:
        url = f"{GITLAB_API_URL}/projects"
    
    while page <= max_pages:
        try:
            response = requests.get(
                url,
                headers=headers,
                params={'page': page, 'per_page': per_page, 'visibility': 'public', 'order_by': 'updated_at'},
                timeout=30
            )
            
            if response.status_code != 200:
                logger.error(f"Erreur GitLab API: {response.status_code}")
                break
            
            repos = response.json()
            if not repos:
                break
            
            for repo in repos:
                if repo.get('visibility', '') == 'public':
                    language = repo.get('primary_language', 'Unknown')
                    
                    repositories.append({
                        'repo_name': repo['name'],
                        'platform': 'gitlab',
                        'html_url': repo['web_url'],
                        'clone_url': repo['http_url_to_repo'],
                        'description': repo.get('description', ''),
                        'tech_stack': language,
                        'files_count': repo.get('statistics', {}).get('repository_size', 0)
                    })
            
            if 'next' in response.links:
                page += 1
            else:
                break
                
        except Exception as e:
            logger.error(f"Exception GitLab: {str(e)}")
            break
    
    return repositories


def fetch_bitbucket_public_repos(access_token: str, username: str = None) -> List[Dict[str, Any]]:
    """Récupère tous les dépôts publics d'un utilisateur Bitbucket."""
    repositories = []
    page = 1
    pagelen = 100
    max_pages = 50
    
    headers = {'Authorization': f'Bearer {access_token}'}
    
    if username:
        url = f"{BITBUCKET_API_URL}/repositories/{username}"
    else:
        url = f"{BITBUCKET_API_URL}/repositories"
    
    while page <= max_pages:
        try:
            response = requests.get(
                url,
                headers=headers,
                params={'pagelen': pagelen, 'page': page, 'role': 'member'},
                timeout=30
            )
            
            if response.status_code != 200:
                logger.error(f"Erreur Bitbucket API: {response.status_code}")
                break
            
            data = response.json()
            repos = data.get('values', [])
            
            if not repos:
                break
            
            for repo in repos:
                if not repo.get('is_private', True):
                    language = repo.get('language', 'Unknown')
                    
                    repositories.append({
                        'repo_name': repo['name'],
                        'platform': 'bitbucket',
                        'html_url': repo['links']['html']['href'],
                        'clone_url': repo['links']['clone'][0]['href'] if repo.get('links', {}).get('clone') else '',
                        'description': repo.get('description', ''),
                        'tech_stack': language,
                        'files_count': 0
                    })
            
            if 'next' in data.get('links', {}):
                page += 1
            else:
                break
                
        except Exception as e:
            logger.error(f"Exception Bitbucket: {str(e)}")
            break
    
    return repositories


def sync_user_public_repos(user_id: int, platform: str, access_token: str) -> Dict[str, Any]:
    """Synchronise tous les dépôts publics d'un utilisateur."""
    try:
        logger.info(f"Début synchronisation user {user_id} sur {platform}")
        
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        repositories = []
        if platform == 'github':
            repositories = fetch_github_public_repos(access_token, user.username)
        elif platform == 'gitlab':
            repositories = fetch_gitlab_public_repos(access_token, user.username)
        elif platform == 'bitbucket':
            repositories = fetch_bitbucket_public_repos(access_token, user.username)
        else:
            return {'success': False, 'error': f'Unsupported platform: {platform}'}
        
        logger.info(f"{len(repositories)} dépôts publics trouvés pour user {user_id}")
        
        inserted_count = 0
        updated_count = 0
        deleted_count = 0
        
        existing_repos = SharedRepository.query.filter_by(user_id=user_id, platform=platform).all()
        existing_repo_names = {repo.repo_name for repo in existing_repos}
        new_repo_names = set()
        
        for repo_data in repositories:
            repo_name = repo_data['repo_name']
            new_repo_names.add(repo_name)
            
            existing_repo = SharedRepository.query.filter_by(
                user_id=user_id,
                repo_name=repo_name,
                platform=platform
            ).first()
            
            if existing_repo:
                existing_repo.html_url = repo_data['html_url']
                existing_repo.clone_url = repo_data['clone_url']
                existing_repo.description = repo_data.get('description', '')
                existing_repo.tech_stack = repo_data.get('tech_stack', 'Unknown')
                existing_repo.files_count = repo_data.get('files_count', 0)
                existing_repo.is_official = False
                existing_repo.updated_at = datetime.utcnow()
                updated_count += 1
            else:
                new_repo = SharedRepository(
                    user_id=user_id,
                    repo_name=repo_name,
                    platform=platform,
                    html_url=repo_data['html_url'],
                    clone_url=repo_data['clone_url'],
                    description=repo_data.get('description', ''),
                    tech_stack=repo_data.get('tech_stack', 'Unknown'),
                    files_count=repo_data.get('files_count', 0),
                    is_official=False,
                    is_indexed_for_ai=False,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.session.add(new_repo)
                inserted_count += 1
        
        for existing_repo in existing_repos:
            if existing_repo.repo_name not in new_repo_names:
                db.session.delete(existing_repo)
                deleted_count += 1
        
        db.session.commit()
        
        logger.info(f"Synchronisation terminée: +{inserted_count} -{deleted_count} ~{updated_count}")
        
        return {
            'success': True,
            'inserted': inserted_count,
            'updated': updated_count,
            'deleted': deleted_count,
            'total': len(repositories)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur synchronisation: {str(e)}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS CORRIGÉES POUR L'AFFICHAGE DES DÉPÔTS OFFICIELS
# ============================================================

def get_public_hub_repositories(
    search_query: str = None,
    platform_filter: str = None,
    page: int = 1,
    per_page: int = 12
) -> Dict[str, Any]:
    """
    Récupère les dépôts publics indexés avec pagination et filtres.
    INCLUT MAINTENANT LES DÉPÔTS OFFICIELS (user_id = NULL).
    """
    try:
        # NE PAS filtrer par user_id - on veut TOUS les dépôts
        query = SharedRepository.query
        
        # Appliquer le filtre de plateforme
        if platform_filter and platform_filter in ['github', 'gitlab', 'bitbucket']:
            query = query.filter_by(platform=platform_filter)
        
        # Appliquer la recherche textuelle
        if search_query and search_query.strip():
            search_term = f"%{search_query.strip()}%"
            query = query.filter(
                or_(
                    SharedRepository.repo_name.ilike(search_term),
                    SharedRepository.description.ilike(search_term),
                    SharedRepository.tech_stack.ilike(search_term)
                )
            )
        
        # Compter le total (TOUS les dépôts)
        total_count = query.count()
        
        # Calculer le décalage
        offset = (page - 1) * per_page
        
        # Récupérer les dépôts avec pagination
        repositories = query.order_by(SharedRepository.created_at.desc()).offset(offset).limit(per_page).all()
        
        # Formater les résultats
        results = []
        for repo in repositories:
            repo_dict = repo.to_dict()
            # Gérer l'affichage pour les dépôts officiels (user_id = NULL)
            if repo.user:
                repo_dict['user_name'] = repo.user.name or repo.user.username
                repo_dict['user_username'] = repo.user.username
                repo_dict['user_avatar'] = repo.user.avatar_url
            else:
                repo_dict['user_name'] = 'Explore Hub'
                repo_dict['user_username'] = 'explore'
                repo_dict['user_avatar'] = 'https://i.postimg.cc/NMwTyxGH/51447-removebg-preview.png'
            results.append(repo_dict)
        
        # Calculer le nombre total de pages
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
    """
    Récupère les statistiques globales des dépôts indexés.
    INCLUT MAINTENANT LES DÉPÔTS OFFICIELS.
    """
    try:
        # Total TOUS les dépôts
        total_repos = SharedRepository.query.count()
        repos_by_platform = {}
        
        for platform in ['github', 'gitlab', 'bitbucket']:
            count = SharedRepository.query.filter_by(platform=platform).count()
            repos_by_platform[platform] = count
        
        # Compter les dépôts officiels séparément
        official_repos = SharedRepository.query.filter_by(is_official=True).count()
        user_repos = SharedRepository.query.filter(SharedRepository.user_id.isnot(None)).count()
        
        # Top tech stacks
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
        
        result = repo.to_dict()
        if repo.user:
            result['user_name'] = repo.user.name or repo.user.username
            result['user_username'] = repo.user.username
            result['user_avatar'] = repo.user.avatar_url
            result['user_bio'] = repo.user.bio
        else:
            result['user_name'] = 'Explore Hub'
            result['user_username'] = 'explore'
            result['user_avatar'] = 'https://i.postimg.cc/NMwTyxGH/51447-removebg-preview.png'
            result['user_bio'] = 'Official curated repository'
        
        return result
        
    except Exception as e:
        logger.error(f"Erreur get_repository_by_id: {str(e)}")
        return None

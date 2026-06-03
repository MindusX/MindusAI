"""
Handlers pour le module Explore Hub - Mindus Forge
Gère la synchronisation des dépôts publics via les API tierces et l'indexation PostgreSQL.
"""

import logging
import requests
from datetime import datetime
from typing import List, Dict, Optional, Any
from sqlalchemy import or_, and_
from flask import current_app

from models import db, User, SharedRepository

logger = logging.getLogger(__name__)

# Configuration des API
GITHUB_API_URL = "https://api.github.com"
GITLAB_API_URL = "https://gitlab.com/api/v4"
BITBUCKET_API_URL = "https://api.bitbucket.org/2.0"


def fetch_github_public_repos(access_token: str, username: str = None) -> List[Dict[str, Any]]:
    """
    Récupère tous les dépôts publics d'un utilisateur GitHub.
    """
    repositories = []
    page = 1
    per_page = 100
    
    headers = {
        'Authorization': f'Bearer {access_token}',
        'Accept': 'application/vnd.github.v3+json'
    }
    
    # URL: soit par username spécifique, soit l'utilisateur authentifié
    if username:
        url = f"{GITHUB_API_URL}/users/{username}/repos"
    else:
        url = f"{GITHUB_API_URL}/user/repos"
    
    while True:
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
                # Ne garder que les dépôts publics
                if not repo.get('private', True):
                    # Déterminer la tech stack à partir du langage principal
                    language = repo.get('language', 'Unknown')
                    
                    # Compter approximativement les fichiers (via l'API si disponible)
                    files_count = 0
                    try:
                        contents_url = repo.get('contents_url', '').replace('{+path}', '')
                        if contents_url:
                            contents_response = requests.get(contents_url, headers=headers, timeout=10)
                            if contents_response.status_code == 200:
                                files_count = len(contents_response.json())
                    except Exception as e:
                        logger.debug(f"Erreur comptage fichiers pour {repo['name']}: {e}")
                    
                    repositories.append({
                        'repo_name': repo['name'],
                        'platform': 'github',
                        'html_url': repo['html_url'],
                        'clone_url': repo['clone_url'],
                        'description': repo.get('description', ''),
                        'tech_stack': language,
                        'files_count': files_count
                    })
            
            # Vérifier s'il y a une page suivante
            if 'next' in response.links:
                page += 1
            else:
                break
                
        except Exception as e:
            logger.error(f"Exception lors de la récupération GitHub: {str(e)}")
            break
    
    return repositories


def fetch_gitlab_public_repos(access_token: str, username: str = None) -> List[Dict[str, Any]]:
    """
    Récupère tous les dépôts publics d'un utilisateur GitLab.
    """
    repositories = []
    page = 1
    per_page = 100
    
    headers = {'Authorization': f'Bearer {access_token}'}
    
    # URL: soit les projets de l'utilisateur, soit tous les projets publics
    if username:
        url = f"{GITLAB_API_URL}/users/{username}/projects"
    else:
        url = f"{GITLAB_API_URL}/projects"
    
    while True:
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
                # Ne garder que les projets publics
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
            
            # Vérifier l'en-tête de pagination
            if 'next' in response.links:
                page += 1
            else:
                break
                
        except Exception as e:
            logger.error(f"Exception lors de la récupération GitLab: {str(e)}")
            break
    
    return repositories


def fetch_bitbucket_public_repos(access_token: str, username: str = None) -> List[Dict[str, Any]]:
    """
    Récupère tous les dépôts publics d'un utilisateur Bitbucket.
    """
    repositories = []
    page = 1
    pagelen = 100
    
    headers = {'Authorization': f'Bearer {access_token}'}
    
    # URL: soit les dépôts de l'utilisateur, soit tous les dépôts
    if username:
        url = f"{BITBUCKET_API_URL}/repositories/{username}"
    else:
        url = f"{BITBUCKET_API_URL}/repositories"
    
    while True:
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
                # Vérifier si le dépôt est public
                if not repo.get('is_private', True):
                    language = repo.get('language', 'Unknown')
                    
                    # Récupérer la branche principale
                    main_branch = repo.get('mainbranch', {}).get('name', 'main')
                    
                    repositories.append({
                        'repo_name': repo['name'],
                        'platform': 'bitbucket',
                        'html_url': repo['links']['html']['href'],
                        'clone_url': repo['links']['clone'][0]['href'] if repo.get('links', {}).get('clone') else '',
                        'description': repo.get('description', ''),
                        'tech_stack': language,
                        'files_count': 0  # Bitbucket ne fournit pas facilement le nombre de fichiers
                    })
            
            # Vérifier la pagination
            if 'next' in data.get('links', {}):
                page += 1
            else:
                break
                
        except Exception as e:
            logger.error(f"Exception lors de la récupération Bitbucket: {str(e)}")
            break
    
    return repositories


def sync_user_public_repos(user_id: int, platform: str, access_token: str) -> Dict[str, Any]:
    """
    Synchronise tous les dépôts publics d'un utilisateur dans la table SharedRepository.
    
    Args:
        user_id: ID de l'utilisateur
        platform: Plateforme ('github', 'gitlab', 'bitbucket')
        access_token: Token d'accès OAuth
    
    Returns:
        Dictionnaire avec les statistiques de synchronisation
    """
    try:
        logger.info(f"Début synchronisation des dépôts publics pour user {user_id} sur {platform}")
        
        # Vérifier que l'utilisateur existe
        user = User.query.get(user_id)
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé")
            return {'success': False, 'error': 'User not found'}
        
        # Récupérer les dépôts selon la plateforme
        repositories = []
        if platform == 'github':
            repositories = fetch_github_public_repos(access_token, user.username)
        elif platform == 'gitlab':
            repositories = fetch_gitlab_public_repos(access_token, user.username)
        elif platform == 'bitbucket':
            repositories = fetch_bitbucket_public_repos(access_token, user.username)
        else:
            logger.error(f"Plateforme non supportée: {platform}")
            return {'success': False, 'error': f'Unsupported platform: {platform}'}
        
        logger.info(f"{len(repositories)} dépôts publics trouvés pour user {user_id}")
        
        # Statistiques
        inserted_count = 0
        updated_count = 0
        deleted_count = 0
        
        # Récupérer les IDs des dépôts existants pour cet utilisateur
        existing_repos = SharedRepository.query.filter_by(user_id=user_id, platform=platform).all()
        existing_repo_names = {repo.repo_name for repo in existing_repos}
        
        # Noms des dépôts récupérés depuis l'API
        new_repo_names = set()
        
        for repo_data in repositories:
            repo_name = repo_data['repo_name']
            new_repo_names.add(repo_name)
            
            # Vérifier si le dépôt existe déjà
            existing_repo = SharedRepository.query.filter_by(
                user_id=user_id,
                repo_name=repo_name,
                platform=platform
            ).first()
            
            if existing_repo:
                # Mettre à jour le dépôt existant
                existing_repo.html_url = repo_data['html_url']
                existing_repo.clone_url = repo_data['clone_url']
                existing_repo.description = repo_data.get('description', '')
                existing_repo.tech_stack = repo_data.get('tech_stack', 'Unknown')
                existing_repo.files_count = repo_data.get('files_count', 0)
                existing_repo.updated_at = datetime.utcnow()
                updated_count += 1
            else:
                # Créer un nouveau dépôt
                new_repo = SharedRepository(
                    user_id=user_id,
                    repo_name=repo_name,
                    platform=platform,
                    html_url=repo_data['html_url'],
                    clone_url=repo_data['clone_url'],
                    description=repo_data.get('description', ''),
                    tech_stack=repo_data.get('tech_stack', 'Unknown'),
                    files_count=repo_data.get('files_count', 0),
                    is_indexed_for_ai=False,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.session.add(new_repo)
                inserted_count += 1
        
        # Supprimer les dépôts qui n'existent plus (l'utilisateur les a rendus privés ou supprimés)
        for existing_repo in existing_repos:
            if existing_repo.repo_name not in new_repo_names:
                db.session.delete(existing_repo)
                deleted_count += 1
        
        db.session.commit()
        
        logger.info(
            f"Synchronisation terminée pour user {user_id}: "
            f"{inserted_count} insérés, {updated_count} mis à jour, {deleted_count} supprimés"
        )
        
        return {
            'success': True,
            'inserted': inserted_count,
            'updated': updated_count,
            'deleted': deleted_count,
            'total': len(repositories)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur lors de la synchronisation pour user {user_id}: {str(e)}")
        return {'success': False, 'error': str(e)}


def get_public_hub_repositories(
    search_query: str = None,
    platform_filter: str = None,
    page: int = 1,
    per_page: int = 12
) -> Dict[str, Any]:
    """
    Récupère les dépôts publics indexés avec pagination et filtres.
    
    Args:
        search_query: Terme de recherche (titre, description, tech stack)
        platform_filter: Filtre par plateforme ('github', 'gitlab', 'bitbucket')
        page: Numéro de page
        per_page: Nombre d'éléments par page
    
    Returns:
        Dictionnaire avec les résultats et les métadonnées de pagination
    """
    try:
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
        
        # Compter le total
        total_count = query.count()
        
        # Calculer le décalage
        offset = (page - 1) * per_page
        
        # Récupérer les dépôts avec pagination et jointure pour les infos utilisateur
        repositories = query.order_by(SharedRepository.created_at.desc()).offset(offset).limit(per_page).all()
        
        # Formater les résultats
        results = []
        for repo in repositories:
            repo_dict = repo.to_dict()
            # Ajouter le nom d'utilisateur et l'avatar depuis la relation User
            if repo.user:
                repo_dict['user_name'] = repo.user.name or repo.user.username
                repo_dict['user_username'] = repo.user.username
                repo_dict['user_avatar'] = repo.user.avatar_url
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
        logger.error(f"Erreur lors de la récupération des dépôts: {str(e)}")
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
    """
    try:
        total_repos = SharedRepository.query.count()
        repos_by_platform = {}
        
        for platform in ['github', 'gitlab', 'bitbucket']:
            count = SharedRepository.query.filter_by(platform=platform).count()
            repos_by_platform[platform] = count
        
        # Top tech stacks
        from sqlalchemy import func
        top_tech_stacks = db.session.query(
            SharedRepository.tech_stack,
            func.count(SharedRepository.id).label('count')
        ).group_by(SharedRepository.tech_stack).order_by(func.count(SharedRepository.id).desc()).limit(10).all()
        
        return {
            'success': True,
            'total_repositories': total_repos,
            'by_platform': repos_by_platform,
            'top_tech_stacks': [{'tech': ts[0], 'count': ts[1]} for ts in top_tech_stacks]
        }
        
    except Exception as e:
        logger.error(f"Erreur lors de la récupération des stats: {str(e)}")
        return {'success': False, 'error': str(e)}


def get_repository_by_id(repo_id: int) -> Optional[Dict[str, Any]]:
    """
    Récupère un dépôt spécifique par son ID.
    """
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
        
        return result
        
    except Exception as e:
        logger.error(f"Erreur lors de la récupération du dépôt {repo_id}: {str(e)}")
        return None

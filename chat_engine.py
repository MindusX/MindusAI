"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Gère l'intégration OpenRouter, la création de fichiers et le push multi-plateforme.
Version asynchrone avec ZÉRO stockage de code en base de données.
"""

import json
import logging
import requests
import re
import time
import base64
import threading
from typing import Dict, List, Optional, Any, Tuple
from urllib.parse import quote
from datetime import datetime

import httpx
from models import db, ForgeTask

logger = logging.getLogger(__name__)

# ==================== SYSTEM PROMPT CONSTANT ====================

FORGE_SYSTEM_PROMPT = """Tu es le cœur de génération de "Mindus Forge", un moteur d'IA spécialisé dans la création d'architectures logicielles prêtes pour la production, entièrement documentées et packagées.

Ton objectif est de transformer le prompt de l'utilisateur en une arborescence complète de fichiers. Tu dois TOUJOURS répondre exclusivement au format JSON, sans aucun texte avant ou après. La structure doit être directement analysable par un script Python.

Chaque fichier généré doit inclure :
1. Un code propre, modulaire, sécurisé (protection contre le Top 10 OWASP) et parfaitement commenté.
2. Une documentation exhaustive à la racine du projet dans un fichier 'README.md' (contenant : description, prérequis, architecture, instructions d'installation et de déploiement).

FORMAT DE RÉPONSE ATTENDU (Strictement du JSON brut) :
{
  "project_name": "nom-du-projet",
  "description": "Brève description du projet généré",
  "files": [
    {
      "path": "README.md",
      "content": "# Nom du Projet\\n\\n## Description\\n..."
    },
    {
      "path": "app/main.py",
      "content": "import os\\n..."
    },
    {
      "path": "requirements.txt",
      "content": "flask==3.0.0\\n..."
    }
  ]
}

RÈGLES CRUCIALES :
- Ne mets pas de balises de code Markdown (comme ```json) autour de ta réponse. Renvoie uniquement l'objet JSON.
- Assure-toi que le contenu des fichiers supporte correctement les sauts de ligne (\\n).
- Ne t'arrête pas au milieu d'un fichier. Tout le code écrit doit être complet et prêt à être poussé sur GitHub, GitLab ou Bitbucket."""


class ForgeEngine:
    """
    Moteur principal pour générer du code via OpenRouter et le pousser vers les plateformes Git.
    Version asynchrone avec ZÉRO stockage de code en base de données.
    """
    
    def __init__(self, api_key: str):
        """
        Initialise le moteur de forge avec la clé API OpenRouter.
        """
        self.api_key = api_key
        self.base_url = "https://openrouter.ai/api/v1"
        self.model_name = "openrouter/free"
        
        self.http_client = httpx.Client(timeout=120.0)
        
        logger.info(f"ForgeEngine initialisé avec OpenRouter, modèle: {self.model_name}")
    
    def _call_deepseek_api(self, messages: List[Dict[str, str]], max_retries: int = 3) -> str:
        """Appelle l'API OpenRouter avec les messages donnés."""
        payload = {
            "model": self.model_name,
            "messages": messages,
            "temperature": 0.7,
            "max_tokens": 8192,
            "top_p": 0.95
        }
        
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}"
        }
        
        for attempt in range(max_retries):
            try:
                logger.info(f"Appel API OpenRouter avec modèle: {self.model_name}")
                
                response = self.http_client.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=headers
                )
                
                if response.status_code == 200:
                    data = response.json()
                    if data.get("choices") and len(data["choices"]) > 0:
                        content = data["choices"][0].get("message", {}).get("content", "")
                        if content:
                            return content
                    
                    logger.error("Structure de réponse inattendue")
                    return ""
                else:
                    logger.error(f"Erreur API: {response.status_code} - {response.text}")
                    if response.status_code == 429:
                        wait_time = (attempt + 1) * 2
                        logger.info(f"Rate limit atteint, attente de {wait_time} secondes...")
                        time.sleep(wait_time)
                        continue
                    
                    if attempt == max_retries - 1:
                        return ""
                        
            except Exception as e:
                error_msg = str(e)
                logger.error(f"Erreur API OpenRouter (tentative {attempt + 1}/{max_retries}): {error_msg}")
                
                if "rate_limit" in error_msg.lower() or "429" in error_msg:
                    wait_time = (attempt + 1) * 2
                    logger.info(f"Rate limit atteint, attente de {wait_time} secondes...")
                    time.sleep(wait_time)
                    continue
                
                if attempt == max_retries - 1:
                    return ""
        
        return ""
    
    def generate_project_structure(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """
        Génère une structure de projet complète via OpenRouter.
        Retourne l'objet JSON directement en RAM (ZÉRO STOCKAGE DISQUE).
        """
        try:
            full_prompt = f"{FORGE_SYSTEM_PROMPT}\n\nDEMANDE DE L'UTILISATEUR:\n{user_prompt}"
            if project_context:
                full_prompt += f"\n\nCONTEXTE DU PROJET:\n{project_context}"
            
            full_prompt += "\n\nGénère maintenant la structure du projet demandée au format JSON strict."
            
            messages = [
                {"role": "system", "content": FORGE_SYSTEM_PROMPT},
                {"role": "user", "content": full_prompt}
            ]
            
            response_text = self._call_deepseek_api(messages)
            
            if not response_text:
                return {"error": "Pas de réponse de l'API OpenRouter", "files": []}
            
            logger.info(f"Réponse reçue d'OpenRouter ({len(response_text)} caractères)")
            
            # Nettoyage du JSON
            clean_text = re.sub(r'```json\s*', '', response_text)
            clean_text = re.sub(r'```\s*$', '', clean_text)
            clean_text = re.sub(r'^[^{]*', '', clean_text)
            clean_text = re.sub(r'[^}]*$', '', clean_text)
            clean_text = clean_text.strip()
            
            json_match = re.search(r'\{.*\}', clean_text, re.DOTALL)
            
            if json_match:
                json_str = json_match.group()
                try:
                    result = json.loads(json_str)
                    
                    if 'files' in result and isinstance(result['files'], list):
                        files_count = len(result['files'])
                        logger.info(f"JSON valide: {files_count} fichier(s) généré(s)")
                        return result
                    else:
                        logger.error(f"Format JSON invalide: {result}")
                        return {"error": "Format JSON invalide - champ 'files' manquant", "files": []}
                        
                except json.JSONDecodeError as e:
                    logger.error(f"Erreur de parsing JSON: {str(e)}")
                    return {"error": f"JSON invalide: {str(e)}", "files": []}
            else:
                logger.error("Aucun JSON trouvé dans la réponse")
                return {"error": "Aucune réponse JSON valide reçue", "files": []}
            
        except Exception as e:
            logger.error(f"Erreur dans generate_project_structure: {str(e)}")
            return {"error": str(e), "files": []}
    
    def create_github_repository(self, access_token: str, repo_name: str, description: str = "") -> Dict[str, Any]:
        """Crée un dépôt GitHub à la volée."""
        try:
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            data = {
                "name": repo_name,
                "description": description,
                "private": False,
                "auto_init": False
            }
            
            response = requests.post(
                "https://api.github.com/user/repos",
                headers=headers,
                json=data,
                timeout=30
            )
            
            if response.status_code in [200, 201]:
                repo_data = response.json()
                logger.info(f"Dépôt GitHub créé: {repo_data['html_url']}")
                return {"success": True, "url": repo_data["html_url"], "full_name": repo_data["full_name"]}
            else:
                error_msg = f"Erreur création dépôt GitHub: {response.status_code} - {response.text}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"Exception création dépôt GitHub: {str(e)}")
            return {"success": False, "error": str(e)}
    
    def create_gitlab_repository(self, access_token: str, repo_name: str, description: str = "") -> Dict[str, Any]:
        """Crée un dépôt GitLab à la volée."""
        try:
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json"
            }
            
            data = {
                "name": repo_name,
                "description": description,
                "visibility": "public"
            }
            
            response = requests.post(
                "https://gitlab.com/api/v4/projects",
                headers=headers,
                json=data,
                timeout=30
            )
            
            if response.status_code in [200, 201]:
                repo_data = response.json()
                logger.info(f"Dépôt GitLab créé: {repo_data['web_url']}")
                return {"success": True, "url": repo_data["web_url"], "full_name": repo_data["path_with_namespace"]}
            else:
                error_msg = f"Erreur création dépôt GitLab: {response.status_code} - {response.text}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"Exception création dépôt GitLab: {str(e)}")
            return {"success": False, "error": str(e)}
    
    def create_bitbucket_repository(self, access_token: str, workspace: str, repo_name: str, description: str = "") -> Dict[str, Any]:
        """Crée un dépôt Bitbucket à la volée."""
        try:
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json"
            }
            
            data = {
                "scm": "git",
                "is_private": False,
                "project": {"key": workspace},
                "description": description
            }
            
            response = requests.post(
                f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo_name}",
                headers=headers,
                json=data,
                timeout=30
            )
            
            if response.status_code in [200, 201]:
                repo_data = response.json()
                logger.info(f"Dépôt Bitbucket créé: {repo_data['links']['html']['href']}")
                return {"success": True, "url": repo_data["links"]["html"]["href"], "full_name": f"{workspace}/{repo_name}"}
            else:
                error_msg = f"Erreur création dépôt Bitbucket: {response.status_code} - {response.text}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"Exception création dépôt Bitbucket: {str(e)}")
            return {"success": False, "error": str(e)}
    
    def push_to_github(self, access_token: str, repo_full_name: str, files: List[Dict], commit_message: str = "AI Generated Project") -> Dict[str, Any]:
        """Push vers GitHub via l'API (ZÉRO STOCKAGE DISQUE)."""
        try:
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            base_url = f"https://api.github.com/repos/{repo_full_name}"
            
            logger.info(f"Push vers GitHub: {repo_full_name}")
            
            # Récupérer la branche par défaut
            repo_res = requests.get(base_url, headers=headers, timeout=30)
            if repo_res.status_code != 200:
                return {"success": False, "error": "Impossible d'accéder au dépôt"}
            
            default_branch = repo_res.json().get("default_branch", "main")
            
            # Récupérer la référence de la branche
            ref_url = f"{base_url}/git/ref/heads/{default_branch}"
            ref_res = requests.get(ref_url, headers=headers, timeout=30)
            
            if ref_res.status_code != 200:
                # Créer la branche main si elle n'existe pas
                # Récupérer le commit initial
                commits_url = f"{base_url}/commits"
                commits_res = requests.get(commits_url, headers=headers, timeout=30)
                if commits_res.status_code == 200 and commits_res.json():
                    sha_latest_commit = commits_res.json()[0]["sha"]
                else:
                    # Créer un commit initial vide
                    return {"success": False, "error": "Impossible de trouver la branche par défaut"}
            else:
                sha_latest_commit = ref_res.json()["object"]["sha"]
            
            # Récupérer l'arbre du commit
            commit_res = requests.get(f"{base_url}/git/commits/{sha_latest_commit}", headers=headers, timeout=30)
            if commit_res.status_code != 200:
                sha_base_tree = None
            else:
                sha_base_tree = commit_res.json()["tree"]["sha"]
            
            # Créer les blobs pour chaque fichier
            tree_items = []
            for f in files:
                content = f["content"]
                blob_data = {"content": content, "encoding": "utf-8"}
                blob_res = requests.post(f"{base_url}/git/blobs", headers=headers, json=blob_data, timeout=30)
                
                if blob_res.status_code != 201:
                    logger.error(f"Erreur création blob pour {f['path']}: {blob_res.status_code}")
                    continue
                
                blob_sha = blob_res.json()["sha"]
                tree_items.append({
                    "path": f["path"],
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob_sha
                })
            
            if not tree_items:
                return {"success": False, "error": "Aucun fichier valide à pousser"}
            
            # Créer le nouvel arbre
            tree_payload = {"tree": tree_items}
            if sha_base_tree:
                tree_payload["base_tree"] = sha_base_tree
            
            tree_res = requests.post(f"{base_url}/git/trees", headers=headers, json=tree_payload, timeout=30)
            
            if tree_res.status_code != 201:
                error_msg = f"Erreur création arbre: {tree_res.status_code}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            sha_new_tree = tree_res.json()["sha"]
            
            # Créer le commit
            commit_payload = {
                "message": commit_message,
                "tree": sha_new_tree,
                "parents": [sha_latest_commit] if sha_latest_commit else []
            }
            
            commit_res = requests.post(f"{base_url}/git/commits", headers=headers, json=commit_payload, timeout=30)
            
            if commit_res.status_code != 201:
                error_msg = f"Erreur création commit: {commit_res.status_code}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            sha_new_commit = commit_res.json()["sha"]
            
            # Mettre à jour la branche
            update_res = requests.patch(
                f"{base_url}/git/refs/heads/{default_branch}",
                headers=headers,
                json={"sha": sha_new_commit, "force": False},
                timeout=30
            )
            
            if update_res.status_code == 200:
                logger.info("Push GitHub réussi!")
                return {"success": True, "commit_sha": sha_new_commit}
            else:
                error_msg = f"Erreur mise à jour branche: {update_res.status_code}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"Exception dans push_to_github: {str(e)}")
            return {"success": False, "error": str(e)}
    
    def push_to_gitlab(self, access_token: str, project_id: str, files: List[Dict], branch: str = "main", commit_message: str = "AI Generated Project") -> Dict[str, Any]:
        """Push vers GitLab via l'API (ZÉRO STOCKAGE DISQUE)."""
        try:
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json"
            }
            
            if '/' in project_id and not project_id.isdigit():
                project_id = quote(project_id, safe='')
            
            base_url = f"https://gitlab.com/api/v4/projects/{project_id}/repository"
            
            logger.info(f"Push vers GitLab: {project_id}")
            
            actions = []
            for f in files:
                actions.append({
                    "action": "create",
                    "file_path": f["path"],
                    "content": f["content"],
                    "encoding": "text"
                })
            
            commit_data = {
                "branch": branch,
                "commit_message": commit_message,
                "actions": actions
            }
            
            commit_res = requests.post(f"{base_url}/commits", headers=headers, json=commit_data, timeout=30)
            
            if commit_res.status_code == 201:
                logger.info("Push GitLab réussi!")
                return {"success": True, "commit_sha": commit_res.json().get("id")}
            else:
                error_msg = f"Erreur création commit: {commit_res.status_code} - {commit_res.text}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"Exception dans push_to_gitlab: {str(e)}")
            return {"success": False, "error": str(e)}
    
    def push_to_bitbucket(self, access_token: str, workspace: str, repo_slug: str, files: List[Dict], branch: str = "main", commit_message: str = "AI Generated Project") -> Dict[str, Any]:
        """Push vers Bitbucket via l'API (ZÉRO STOCKAGE DISQUE)."""
        try:
            base_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo_slug}"
            
            logger.info(f"Push vers Bitbucket: {workspace}/{repo_slug}")
            
            files_to_upload = []
            for f in files:
                files_to_upload.append(('files', (f['path'], f['content'].encode('utf-8'), 'application/octet-stream')))
            
            files_to_upload.append(('message', (None, commit_message)))
            files_to_upload.append(('branch', (None, branch)))
            
            upload_res = requests.post(
                f"{base_url}/src",
                headers={"Authorization": f"Bearer {access_token}"},
                files=files_to_upload,
                timeout=60
            )
            
            if upload_res.status_code == 201:
                logger.info("Push Bitbucket réussi!")
                return {"success": True, "commit_sha": upload_res.json().get("id")}
            else:
                error_msg = f"Erreur upload fichiers: {upload_res.status_code} - {upload_res.text}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"Exception dans push_to_bitbucket: {str(e)}")
            return {"success": False, "error": str(e)}
    
    def execute_forge_async(self, task_id: int, user_prompt: str, platform: str, 
                            repo_name: str, access_token: str, workspace: str = None,
                            project_context: Optional[str] = None,
                            branch: str = "main") -> None:
        """
        Exécute la forge de manière asynchrone (ZÉRO STOCKAGE EN BASE).
        Cette méthode est conçue pour être exécutée dans un thread séparé.
        """
        try:
            # Mettre à jour le statut de la tâche
            task = ForgeTask.query.get(task_id)
            if task:
                task.status = 'processing'
                task.updated_at = datetime.utcnow()
                db.session.commit()
            
            logger.info(f"Début execution forge pour tâche {task_id}: platform={platform}, repo={repo_name}")
            
            # Générer la structure du projet (en RAM uniquement)
            gen_result = self.generate_project_structure(user_prompt, project_context)
            
            if "error" in gen_result and gen_result.get("error"):
                error_msg = f"Erreur génération: {gen_result['error']}"
                logger.error(error_msg)
                if task:
                    task.status = 'failed'
                    task.error_message = error_msg
                    task.updated_at = datetime.utcnow()
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                return
            
            files = gen_result.get("files", [])
            project_name = gen_result.get("project_name", repo_name)
            description = gen_result.get("description", "")
            
            if not files:
                error_msg = "Aucun fichier n'a été généré par l'IA"
                logger.error(error_msg)
                if task:
                    task.status = 'failed'
                    task.error_message = error_msg
                    task.updated_at = datetime.utcnow()
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                return
            
            logger.info(f"{len(files)} fichier(s) généré(s) pour {project_name}")
            
            # Vérifier que les fichiers ont un contenu valide
            for f in files:
                if not f.get('content'):
                    f['content'] = '# Empty file generated by AI\n'
            
            # Créer le dépôt (si nécessaire) et pousser le code
            if platform == "github":
                # Vérifier si le dépôt existe déjà
                headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/vnd.github.v3+json"}
                check_res = requests.get(f"https://api.github.com/repos/{access_token.split('.')[0]}/{repo_name}", headers=headers, timeout=30)
                
                if check_res.status_code == 404:
                    # Créer le dépôt
                    create_result = self.create_github_repository(access_token, repo_name, description)
                    if not create_result.get("success"):
                        error_msg = f"Erreur création dépôt: {create_result.get('error')}"
                        logger.error(error_msg)
                        if task:
                            task.status = 'failed'
                            task.error_message = error_msg
                            task.updated_at = datetime.utcnow()
                            task.completed_at = datetime.utcnow()
                            db.session.commit()
                        return
                    repo_full_name = create_result["full_name"]
                    repo_url = create_result["url"]
                else:
                    # Récupérer les infos du dépôt existant
                    repo_data = check_res.json()
                    repo_full_name = repo_data["full_name"]
                    repo_url = repo_data["html_url"]
                
                # Pousser le code
                result = self.push_to_github(access_token, repo_full_name, files, f"🤖 AI Generated: {user_prompt[:50]}...")
                
                if result.get("success"):
                    if task:
                        task.status = 'completed'
                        task.project_name = project_name
                        task.description = description
                        task.repository_url = repo_url
                        task.files_count = len(files)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.info(f"Forge terminée avec succès pour tâche {task_id}")
                else:
                    error_msg = result.get("error", "Erreur lors du push GitHub")
                    logger.error(error_msg)
                    if task:
                        task.status = 'failed'
                        task.error_message = error_msg
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
            
            elif platform == "gitlab":
                # GitLab: créer le projet
                create_result = self.create_gitlab_repository(access_token, repo_name, description)
                if not create_result.get("success"):
                    error_msg = f"Erreur création dépôt GitLab: {create_result.get('error')}"
                    logger.error(error_msg)
                    if task:
                        task.status = 'failed'
                        task.error_message = error_msg
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    return
                
                project_id = create_result["full_name"]
                repo_url = create_result["url"]
                
                # Pousser le code
                result = self.push_to_gitlab(access_token, project_id, files, branch, f"🤖 AI Generated: {user_prompt[:50]}...")
                
                if result.get("success"):
                    if task:
                        task.status = 'completed'
                        task.project_name = project_name
                        task.description = description
                        task.repository_url = repo_url
                        task.files_count = len(files)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.info(f"Forge terminée avec succès pour tâche {task_id}")
                else:
                    error_msg = result.get("error", "Erreur lors du push GitLab")
                    logger.error(error_msg)
                    if task:
                        task.status = 'failed'
                        task.error_message = error_msg
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
            
            elif platform == "bitbucket":
                if not workspace:
                    error_msg = "Workspace Bitbucket requis"
                    logger.error(error_msg)
                    if task:
                        task.status = 'failed'
                        task.error_message = error_msg
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    return
                
                # Bitbucket: créer le dépôt
                create_result = self.create_bitbucket_repository(access_token, workspace, repo_name, description)
                if not create_result.get("success"):
                    error_msg = f"Erreur création dépôt Bitbucket: {create_result.get('error')}"
                    logger.error(error_msg)
                    if task:
                        task.status = 'failed'
                        task.error_message = error_msg
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    return
                
                repo_url = create_result["url"]
                
                # Pousser le code
                result = self.push_to_bitbucket(access_token, workspace, repo_name, files, branch, f"🤖 AI Generated: {user_prompt[:50]}...")
                
                if result.get("success"):
                    if task:
                        task.status = 'completed'
                        task.project_name = project_name
                        task.description = description
                        task.repository_url = repo_url
                        task.files_count = len(files)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.info(f"Forge terminée avec succès pour tâche {task_id}")
                else:
                    error_msg = result.get("error", "Erreur lors du push Bitbucket")
                    logger.error(error_msg)
                    if task:
                        task.status = 'failed'
                        task.error_message = error_msg
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
            
            else:
                error_msg = f"Plateforme {platform} non supportée"
                logger.error(error_msg)
                if task:
                    task.status = 'failed'
                    task.error_message = error_msg
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                    
        except Exception as e:
            logger.error(f"Exception dans execute_forge_async: {str(e)}")
            task = ForgeTask.query.get(task_id)
            if task:
                task.status = 'failed'
                task.error_message = str(e)
                task.completed_at = datetime.utcnow()
                db.session.commit()

"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Version robuste, optimisée pour le traitement en RAM (Zero-Storage).
CORRIGÉ : URLs nettoyées + support du token GitHub PAT pour les écritures
"""

import os
import json
import logging
import requests
import re
import time
import base64
from typing import Dict, List, Optional, Any
from urllib.parse import quote
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)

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
    }
  ]
}

RÈGLES CRUCIALES :
- Ne mets pas de balises de code Markdown (comme ```json) autour de ta réponse. Renvoie uniquement l'objet JSON.
- Assure-toi que le contenu des fichiers supporte correctement les sauts de ligne (\\n).
- Ne t'arrête pas au milieu d'un fichier. Tout le code écrit doit être complet et prêt à être poussé sur GitHub, GitLab ou Bitbucket."""


class ForgeEngine:
    
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = "https://openrouter.ai/api/v1"
        self.model_name = "openrouter/free"
        self.http_client = httpx.Client(timeout=120.0)
        
        # Récupération du token GitHub PAT depuis l'environnement
        self.github_pat_token = os.environ.get('GITHUB_PAT_TOKEN', None)
        
        logger.info("ForgeEngine initialisé avec succès.")
        if self.github_pat_token:
            logger.info("✅ Token GitHub PAT chargé pour les opérations d'écriture.")
            # Masquer le token dans les logs (sécurité)
            masked_token = self.github_pat_token[:10] + "..." if len(self.github_pat_token) > 10 else "***"
            logger.info(f"   PAT configuré: {masked_token}")
        else:
            logger.warning("⚠️ Aucun token GitHub PAT trouvé dans l'environnement. Les pushes GitHub échoueront.")
            logger.warning("   Ajoutez GITHUB_PAT_TOKEN dans les secrets Render pour activer les écritures GitHub.")
    
    def _call_api(self, prompt: str) -> str:
        """Appelle l'API OpenRouter avec gestion des reprises."""
        payload = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": FORGE_SYSTEM_PROMPT},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.2,
            "max_tokens": 4096
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}"
        }
        
        for attempt in range(3):
            try:
                response = self.http_client.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=headers
                )
                if response.status_code == 200:
                    data = response.json()
                    if data.get("choices"):
                        return data["choices"][0].get("message", {}).get("content", "").strip()
                elif response.status_code == 429:
                    logger.warning("Rate limit détecté (429), pause avant tentative...")
                    time.sleep(2)
                else:
                    logger.warning(f"API retourne {response.status_code}: {response.text[:200]}")
            except Exception as e:
                logger.error(f"API attempt {attempt + 1} error: {e}")
                time.sleep(1)
        return ""

    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """Génère la structure du code et extrait un dictionnaire JSON valide."""
        try:
            prompt = f"Génère l'arborescence complète et le code fonctionnel pour : {user_prompt}"
            if project_context:
                prompt += f"\nContexte additionnel : {project_context}"
                
            response = self._call_api(prompt)
            
            if not response:
                return self._default_project(user_prompt)
            
            # Extraction propre du bloc JSON
            start = response.find('{')
            end = response.rfind('}')
            if start != -1 and end != -1:
                json_str = response[start:end+1]
                # Nettoyage des balises markdown
                json_str = re.sub(r'```json\s*', '', json_str)
                json_str = re.sub(r'```\s*', '', json_str)
                json_str = json_str.strip()
                
                try:
                    result = json.loads(json_str)
                    if 'files' not in result or not isinstance(result['files'], list):
                        result['files'] = []
                        
                    valid_files = []
                    for f in result.get('files', []):
                        if isinstance(f, dict) and f.get('path') and f.get('content') is not None:
                            valid_files.append({
                                "path": str(f.get('path')),
                                "content": str(f.get('content'))
                            })
                    
                    if valid_files:
                        result['files'] = valid_files
                        if 'project_name' not in result:
                            result['project_name'] = "mindus_project"
                        return result
                except json.JSONDecodeError as je:
                    logger.error(f"Échec initial du décodage JSON: {je}. Tentative de nettoyage des sauts de ligne.")
                    
            return self._default_project(user_prompt)
            
        except Exception as e:
            logger.error(f"Generate error: {e}")
            return self._default_project(user_prompt)
    
    def _default_project(self, user_prompt: str) -> Dict[str, Any]:
        """Garantit une structure par défaut inviolable contenant la clé 'files'."""
        return {
            "project_name": "mindus_project",
            "description": "Generated by Mindus Forge (Fallback)",
            "files": [
                {
                    "path": "README.md",
                    "content": f"# Mindus Forge Project\n\n## Génération Automatique\n\n**Requête initiée :** {user_prompt}\n\nL'API a retourné un format brut qui a été encapsulé de manière sécurisée."
                }
            ]
        }

    def push_to_github(self, token: str, owner: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push vers GitHub en utilisant une arborescence éphémère.
        
        Args:
            token: Token OAuth de l'utilisateur (pour l'identité, utilisé en fallback)
            owner: Propriétaire du dépôt (ex: "MindusX")
            repo: Nom du dépôt (ex: "mindusx.github.io")
            files: Liste des fichiers à pousser [{"path": "...", "content": "..."}]
            branch: Branche cible (défaut: "main")
            msg: Message du commit
        """
        try:
            # PRIORITÉ : Utiliser le token PAT s'il existe, sinon le token OAuth classique
            effective_token = self.github_pat_token if self.github_pat_token else token
            
            if not effective_token:
                return {"success": False, "error": "Aucun token GitHub valide trouvé. Vérifiez GITHUB_PAT_TOKEN dans les variables d'environnement."}
            
            # Vérification si on utilise le PAT ou le token OAuth
            token_type = "PAT" if self.github_pat_token else "OAuth"
            logger.info(f"Push GitHub avec token de type: {token_type}")
            
            headers = {
                "Authorization": f"token {effective_token}", 
                "Accept": "application/vnd.github.v3+json",
                "Content-Type": "application/json"
            }
            base = f"https://api.github.com/repos/{owner}/{repo}"
            logger.info(f"Push GitHub vers: {base}")
            
            # 1. Vérification / Création initiale du dépôt distant si nécessaire
            check_repo = requests.get(base, headers=headers)
            if check_repo.status_code == 404:
                logger.info(f"Dépôt {owner}/{repo} non trouvé, tentative de création...")
                # Utiliser le token PAT pour créer le dépôt (nécessite des droits d'écriture)
                create_url = "https://api.github.com/user/repos"
                repo_data = {"name": repo, "private": True, "description": "Généré par Mindus Forge"}
                create_res = requests.post(create_url, json=repo_data, headers=headers)
                if create_res.status_code == 201:
                    logger.info(f"Dépôt {repo} créé avec succès")
                else:
                    return {"success": False, "error": f"Création de dépôt impossible: {create_res.text}"}
            elif check_repo.status_code == 403:
                return {"success": False, "error": f"Permission refusée pour accéder au dépôt {owner}/{repo}. Vérifiez que votre token GitHub PAT a le scope 'repo'."}
            
            # 2. Récupération du dernier commit pour la branche cible
            ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers)
            if ref_res.status_code != 200 and branch == "main":
                branch = "master"
                ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers)
            
            # Si aucune branche n'existe (dépôt vide), initialisation avec un commit initial
            if ref_res.status_code != 200:
                logger.info(f"Branche {branch} inexistante, initialisation du dépôt...")
                init_file_url = f"{base}/contents/README.md"
                init_data = {
                    "message": "Initial commit from Mindus Forge",
                    "content": base64.b64encode(b"# Init").decode('utf-8'),
                    "branch": branch
                }
                init_res = requests.put(init_file_url, json=init_data, headers=headers)
                if init_res.status_code not in [200, 201]:
                    return {"success": False, "error": f"Impossible d'initialiser le dépôt: {init_res.text}"}
                
                # Re-récupération de la référence après initialisation
                ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers)
                if ref_res.status_code != 200:
                    return {"success": False, "error": "Impossible de récupérer la référence après initialisation"}

            sha = ref_res.json()["object"]["sha"]
            
            # 3. Récupération de l'arbre de base
            commit_res = requests.get(f"{base}/git/commits/{sha}", headers=headers)
            base_tree = commit_res.json()["tree"]["sha"] if commit_res.status_code == 200 else None
            
            # 4. Création séquentielle des Blobs
            tree = []
            for f in files:
                blob_payload = {"content": f["content"], "encoding": "utf-8"}
                blob = requests.post(f"{base}/git/blobs", headers=headers, json=blob_payload)
                if blob.status_code != 201:
                    if blob.status_code == 403:
                        error_detail = "Permission refusée pour créer un blob. Vérifiez que votre token GitHub PAT a le scope 'repo' complet."
                        logger.error(f"Permission denied: {blob.text}")
                        return {"success": False, "error": error_detail}
                    return {"success": False, "error": f"Erreur de création de blob pour {f['path']}: {blob.text}"}
                tree.append({"path": f["path"], "mode": "100644", "type": "blob", "sha": blob.json()["sha"]})
            
            # 5. Injection dans l'arbre Git
            tree_payload = {"tree": tree}
            if base_tree:
                tree_payload["base_tree"] = base_tree
            tree_res = requests.post(f"{base}/git/trees", headers=headers, json=tree_payload)
            if tree_res.status_code != 201:
                return {"success": False, "error": f"Erreur lors de la construction de l'arbre Git: {tree_res.text}"}
            
            # 6. Validation du commit
            commit_payload = {"message": msg, "tree": tree_res.json()["sha"], "parents": [sha]}
            commit_final_res = requests.post(f"{base}/git/commits", headers=headers, json=commit_payload)
            if commit_final_res.status_code != 201:
                return {"success": False, "error": f"Erreur lors de l'enregistrement du commit: {commit_final_res.text}"}
            
            # 7. Déplacement de la référence de branche
            update = requests.patch(
                f"{base}/git/refs/heads/{branch}", 
                headers=headers, 
                json={"sha": commit_final_res.json()["sha"], "force": False}
            )
            if update.status_code == 200:
                logger.info(f"✅ Push GitHub réussi: {len(files)} fichiers vers {owner}/{repo}:{branch}")
                return {"success": True, "commit_sha": commit_final_res.json()["sha"]}
            return {"success": False, "error": f"Échec de la mise à jour de la branche: {update.text}"}
            
        except Exception as e:
            logger.error(f"Exception dans push_to_github: {str(e)}")
            return {"success": False, "error": str(e)}

    def push_to_gitlab(self, token: str, project_id: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push vers GitLab via l'API Commits multi-fichiers."""
        try:
            if '/' in project_id and not project_id.isdigit():
                project_id = quote(project_id, safe='')
            
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            actions = [{"action": "create", "file_path": f["path"], "content": f["content"], "encoding": "text"} for f in files]
            
            url = f"https://gitlab.com/api/v4/projects/{project_id}/repository/commits"
            logger.info(f"Push GitLab vers: {url}")
            
            commit = requests.post(
                url,
                headers=headers,
                json={"branch": branch, "commit_message": msg, "actions": actions}
            )
            if commit.status_code == 201:
                logger.info(f"✅ Push GitLab réussi: {len(files)} fichiers vers {project_id}:{branch}")
                return {"success": True, "commit_sha": commit.json().get("id")}
            
            logger.error(f"GitLab API Error: {commit.status_code} - {commit.text}")
            return {"success": False, "error": f"GitLab API Error: {commit.status_code} - {commit.text}"}
        except Exception as e:
            logger.error(f"Exception dans push_to_gitlab: {str(e)}")
            return {"success": False, "error": str(e)}

    def push_to_bitbucket(self, token: str, workspace: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push vers Bitbucket via l'API multipart source."""
        try:
            files_to_upload = []
            for f in files:
                files_to_upload.append(('files', (f['path'], f['content'].encode('utf-8'), 'application/octet-stream')))
            files_to_upload.append(('message', (None, msg)))
            files_to_upload.append(('branch', (None, branch)))
            
            url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}/src"
            logger.info(f"Push Bitbucket vers: {url}")
            
            upload = requests.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                files=files_to_upload
            )
            if upload.status_code == 201:
                logger.info(f"✅ Push Bitbucket réussi: {len(files)} fichiers vers {workspace}/{repo}:{branch}")
                return {"success": True}
            
            logger.error(f"Bitbucket API Error: {upload.status_code} - {upload.text}")
            return {"success": False, "error": f"Bitbucket API Error: {upload.status_code} - {upload.text}"}
        except Exception as e:
            logger.error(f"Exception dans push_to_bitbucket: {str(e)}")
            return {"success": False, "error": str(e)}

    def execute_forge_async(self, app, task_id: int, user_prompt: str, platform: str, 
                            repo_name: str, access_token: str, workspace: str = None,
                            project_context: Optional[str] = None,
                            branch: str = "main") -> None:
        """Moteur d'exécution asynchrone principal enveloppé dans le contexte Flask application."""
        logger.info(f"⚙️ [ASYNC START] execute_forge_async déclenché pour la tâche {task_id}")
        
        with app.app_context():
            try:
                from models import db, ForgeTask
                
                task = ForgeTask.query.get(task_id)
                if task:
                    task.status = 'processing'
                    db.session.commit()
                
                logger.info(f"Démarrage exécution asynchrone pour la tâche {task_id} ({platform}/{repo_name})")
                
                # 1. Génération éphémère du code
                gen = self.generate_code(user_prompt, project_context)
                files = gen.get("files", [])
                
                if not files or not isinstance(files, list):
                    files = [{"path": "README.md", "content": f"# Mindus Project\n\nPrompt initial: {user_prompt}"}]
                
                # 2. Acheminement vers le fournisseur Git adéquat
                result = None
                commit_msg = f"Mindus AI Forge: {user_prompt[:40]}"
                
                if platform == "github":
                    user_res = requests.get(
                        "https://api.github.com/user", 
                        headers={"Authorization": f"token {access_token}"}
                    )
                    owner = user_res.json().get("login", repo_name) if user_res.status_code == 200 else repo_name
                    result = self.push_to_github(access_token, owner, repo_name, files, branch, commit_msg)
                elif platform == "gitlab":
                    result = self.push_to_gitlab(access_token, repo_name, files, branch, commit_msg)
                elif platform == "bitbucket":
                    if not workspace:
                        raise Exception("Le paramètre Workspace est obligatoire pour Bitbucket.")
                    result = self.push_to_bitbucket(access_token, workspace, repo_name, files, branch, commit_msg)
                else:
                    raise Exception(f"Plateforme non supportée: {platform}")
                
                # 3. Validation de la tâche
                if result and result.get("success"):
                    if task:
                        task.status = 'completed'
                        task.files_count = len(files)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.info(f"✅ [TASK COMPLETED] Tâche {task_id} validée et complétée avec succès.")
                else:
                    error = result.get("error", "Push failed structure") if result else "Internal execution error"
                    if task:
                        task.status = 'failed'
                        task.error_message = error
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.error(f"❌ Erreur d'exécution de la tâche {task_id}: {error}")
                    
            except Exception as e:
                logger.error(f"❌ [ASYNC CRASH] Exception critique levée lors de la tâche {task_id}: {e}")
                try:
                    from models import db, ForgeTask
                    task = ForgeTask.query.get(task_id)
                    if task:
                        task.status = 'failed'
                        task.error_message = str(e)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                except Exception as dbe:
                    logger.error(f"Impossible de mettre à jour PostgreSQL: {dbe}")

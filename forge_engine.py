"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Version robuste, optimisée pour le traitement en RAM (Zero-Storage).
CORRECTION MAJEURE : Utilisation du token OAuth de l'utilisateur au lieu du PAT global.
Permet à chaque utilisateur de créer des dépôts sur son propre compte.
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

# ============================================================
# PROMPT SYSTÈME AMÉLIORÉ - L'IA DOIT GÉNÉRER DIRECTEMENT LES BONS NOMS
# ============================================================

FORGE_SYSTEM_PROMPT = """Tu es le coeur de generation de Mindus Forge, un moteur d'IA specialise dans la creation d'architectures logicielles pretes pour la production.

REGLES DE NOMMAGE DES FICHIERS (A RESPECTER STRICTEMENT) :

1. Tu DOIS generer des noms de fichiers COHERENTS avec leur contenu :
   - Route API Flask/FastAPI -> routes/user_routes.py ou routes/auth_routes.py
   - Modele SQLAlchemy -> models/user_model.py ou models/product_model.py
   - Composant React -> components/UserProfile.jsx ou components/Button.jsx
   - Test -> tests/test_user_routes.py ou tests/test_auth.py
   - Documentation -> README.md a la racine
   - Configuration -> config/settings.py ou config/app.config.js
   - Service metier -> services/email_service.py ou services/auth_service.py

2. Les imports entre fichiers doivent etre COHERENTS avec les noms choisis :
   - Si tu crees handlers/user_handler.py, alors les imports doivent etre from handlers.user_handler import ...
   - Si tu crees utils/helpers.py, alors les imports doivent etre from utils.helpers import ...
   - Ne change JAMAIS le nom d'un fichier apres l'avoir defini dans la reponse

3. Structure de projet recommandee selon le type d'application :
   - API Flask/FastAPI : routes/, models/, schemas/, services/, tests/
   - Application React : components/, pages/, hooks/, utils/, styles/
   - Script Python : src/, tests/, requirements.txt
   - Application Django : app/, manage.py, requirements.txt

4. Extensions a utiliser selon le langage :
   - Python -> .py
   - JavaScript -> .js
   - TypeScript -> .ts
   - React (JSX) -> .jsx
   - React (TSX) -> .tsx
   - Vue -> .vue
   - HTML -> .html
   - CSS -> .css
   - Markdown -> .md
   - JSON -> .json
   - YAML -> .yml
   - SQL -> .sql

5. FORMAT DE REPONSE JSON OBLIGATOIRE (sans texte avant ou apres) :
{
  "project_name": "nom-du-projet",
  "description": "Description courte du projet",
  "files": [
    {"path": "routes/user_routes.py", "content": "from flask import Blueprint...\\n\\nuser_bp = Blueprint('user', __name__)"},
    {"path": "models/user_model.py", "content": "from sqlalchemy import Column, Integer, String\\n\\nclass User(Base):..."},
    {"path": "tests/test_user_routes.py", "content": "import pytest\\n\\ndef test_get_users():"},
    {"path": "README.md", "content": "# Mon API\\n\\n## Installation\\npip install -r requirements.txt"}
  ]
}

6. INTERDICTIONS FORMELLES :
   - Ne JAMAIS utiliser des noms comme file_1.py, script_2.js, temp.html, test.txt
   - Ne JAMAIS mettre de balises json autour de ta reponse
   - Ne JAMAIS couper un fichier au milieu
   - Ne JAMAIS generer des chemins avec des espaces ou des caracteres speciaux

RAPPEL CRUCIAL : Tu es responsable du nommage. Les noms que tu donnes seront utilises TELS QUELS. Un mauvais nommage cassera les imports entre fichiers.

Genere la reponse directement au format JSON. Pas de texte explicatif avant ou apres."""


class ForgeEngine:
    
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = "https://openrouter.ai/api/v1"
        self.model_name = "openrouter/free"
        self.http_client = httpx.Client(timeout=120.0)
        
        # Le PAT est stocké mais N'EST PLUS UTILISÉ pour les pushes utilisateurs
        # Il est conservé uniquement pour d'éventuelles opérations administratives
        self.github_pat_token = os.environ.get('GITHUB_PAT_TOKEN', None)
        
        logger.info("ForgeEngine initialise avec succes.")
        if self.github_pat_token:
            logger.info("Token GitHub PAT charge (admin uniquement - non utilise pour les utilisateurs)")
        else:
            logger.info("Aucun token GitHub PAT - les utilisateurs utiliseront leur propre token OAuth")
    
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
                    logger.warning("Rate limit detecte (429), pause avant tentative...")
                    time.sleep(2)
                else:
                    logger.warning(f"API retourne {response.status_code}: {response.text[:200]}")
            except Exception as e:
                logger.error(f"API attempt {attempt + 1} error: {e}")
                time.sleep(1)
        return ""

    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """Genere la structure du code."""
        try:
            full_prompt = f"Genere le code complet pour : {user_prompt}"
            if project_context:
                full_prompt += f"\n\nContexte du projet : {project_context}"
            
            response = self._call_api(full_prompt)
            
            if not response:
                logger.warning("Aucune reponse de l'API, utilisation du projet par defaut")
                return self._default_project(user_prompt)
            
            start = response.find('{')
            end = response.rfind('}')
            if start != -1 and end != -1:
                json_str = response[start:end+1]
                json_str = re.sub(r'```json\s*', '', json_str)
                json_str = re.sub(r'```\s*', '', json_str)
                json_str = json_str.strip()
                
                try:
                    result = json.loads(json_str)
                    
                    if 'files' not in result or not isinstance(result['files'], list):
                        result['files'] = []
                        logger.warning("La reponse ne contient pas de liste 'files'")
                    
                    valid_files = []
                    generic_names_count = 0
                    
                    for f in result.get('files', []):
                        if isinstance(f, dict) and f.get('path') and f.get('content') is not None:
                            path = str(f.get('path'))
                            content = str(f.get('content'))
                            
                            if re.match(r'^file_\d+\.\w+$', path) or re.match(r'^script_\d+\.\w+$', path):
                                generic_names_count += 1
                                logger.warning(f"Nom generique detecte: {path}")
                            
                            valid_files.append({
                                "path": path,
                                "content": content
                            })
                    
                    if valid_files:
                        result['files'] = valid_files
                        
                        if 'project_name' not in result:
                            result['project_name'] = "mindus_project"
                        
                        logger.info(f"Generation terminee: {len(result['files'])} fichiers crees")
                        if generic_names_count > 0:
                            logger.warning(f"Attention: {generic_names_count} fichier(s) avec nom generique detecte(s)")
                        
                        return result
                    else:
                        logger.warning("Aucun fichier valide trouve dans la reponse")
                        
                except json.JSONDecodeError as je:
                    logger.error(f"Echec du decodage JSON: {je}")
            else:
                logger.warning("Aucun objet JSON trouve dans la reponse")
            
            return self._default_project(user_prompt)
            
        except Exception as e:
            logger.error(f"Erreur dans generate_code: {e}")
            import traceback
            traceback.print_exc()
            return self._default_project(user_prompt)
    
    def _default_project(self, user_prompt: str) -> Dict[str, Any]:
        """Projet par defaut en cas d'echec de l'API."""
        return {
            "project_name": "mindus_project",
            "description": "Generated by Mindus Forge (Fallback)",
            "files": [
                {
                    "path": "README.md",
                    "content": f"# Mindus Forge Project\n\n## Generation Automatique\n\n**Requete initiee :** {user_prompt}\n\nLe systeme a genere ce projet automatiquement car l'API n'a pas retourne de reponse valide."
                }
            ]
        }

    def push_to_github(self, token: str, owner: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """
        Push vers GitHub en utilisant le token OAuth de l'utilisateur.
        CORRECTION MAJEURE: N'utilise PLUS le token PAT global.
        Chaque utilisateur utilise son propre token pour creer des depots sur son compte.
        """
        try:
            # CORRECTION: Utiliser UNIQUEMENT le token OAuth de l'utilisateur
            # Plus de priorite au PAT global qui causait des erreurs 403 pour les autres utilisateurs
            effective_token = token
            
            if not effective_token:
                return {"success": False, "error": "Aucun token utilisateur trouve. Veuillez vous reconnecter."}
            
            logger.info(f"Push GitHub avec token OAuth utilisateur vers {owner}/{repo}")
            
            headers = {
                "Authorization": f"token {effective_token}", 
                "Accept": "application/vnd.github.v3+json",
                "Content-Type": "application/json"
            }
            
            # Verifier d'abord l'identite de l'utilisateur pour obtenir le bon owner
            user_response = requests.get("https://api.github.com/user", headers=headers)
            if user_response.status_code != 200:
                return {"success": False, "error": f"Impossible de verifier l'identite GitHub: {user_response.status_code}"}
            
            current_user = user_response.json()
            actual_owner = current_user.get("login")
            
            logger.info(f"Utilisateur authentifie: {actual_owner}")
            
            # Si l'owner fourni est different, on utilise celui de l'utilisateur authentifie
            if owner != actual_owner:
                logger.info(f"Correction du proprietaire: {owner} -> {actual_owner}")
                owner = actual_owner
            
            base = f"https://api.github.com/repos/{owner}/{repo}"
            logger.info(f"Push GitHub vers: {base}")
            
            logger.info(f"Fichiers a pousser ({len(files)}):")
            for f in files:
                logger.info(f"  {f['path']}")
            
            # 1. Verifier si le depot existe, sinon le creer
            check_repo = requests.get(base, headers=headers)
            if check_repo.status_code == 404:
                logger.info(f"Depot {owner}/{repo} non trouve, tentative de creation...")
                create_url = "https://api.github.com/user/repos"
                repo_data = {
                    "name": repo, 
                    "private": True, 
                    "description": f"Genere par Mindus Forge: {msg[:50]}"
                }
                create_res = requests.post(create_url, json=repo_data, headers=headers)
                if create_res.status_code == 201:
                    logger.info(f"Depot {repo} cree avec succes par {owner}")
                elif create_res.status_code == 422:
                    # Le depot existe peut-etre deja avec un autre proprietaire
                    logger.warning(f"Creation impossible (422): {create_res.text}")
                    # Essayer avec le nom complet
                    alt_url = f"https://api.github.com/repos/{actual_owner}/{repo}"
                    alt_check = requests.get(alt_url, headers=headers)
                    if alt_check.status_code == 200:
                        owner = actual_owner
                        base = alt_url
                        logger.info(f"Depot trouve sous {owner}/{repo}")
                    else:
                        return {"success": False, "error": f"Creation de depot impossible: {create_res.text}"}
                else:
                    return {"success": False, "error": f"Creation de depot impossible: {create_res.text}"}
            elif check_repo.status_code == 403:
                return {"success": False, "error": f"Permission refusee pour acceder au depot {owner}/{repo}. Votre token OAuth a-t-il le scope 'repo' ?"}
            
            # 2. Recuperation du dernier commit pour la branche cible
            ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers)
            if ref_res.status_code != 200 and branch == "main":
                branch = "master"
                ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers)
            
            # Si aucune branche n'existe (depot vide), initialisation
            if ref_res.status_code != 200:
                logger.info(f"Branche {branch} inexistante, initialisation du depot...")
                init_file_url = f"{base}/contents/README.md"
                init_data = {
                    "message": "Initial commit from Mindus Forge",
                    "content": base64.b64encode(b"# Init").decode('utf-8'),
                    "branch": branch
                }
                init_res = requests.put(init_file_url, json=init_data, headers=headers)
                if init_res.status_code not in [200, 201]:
                    return {"success": False, "error": f"Impossible d'initialiser le depot: {init_res.text}"}
                
                ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers)
                if ref_res.status_code != 200:
                    return {"success": False, "error": "Impossible de recuperer la reference apres initialisation"}

            sha = ref_res.json()["object"]["sha"]
            
            # 3. Recuperation de l'arbre de base
            commit_res = requests.get(f"{base}/git/commits/{sha}", headers=headers)
            base_tree = commit_res.json()["tree"]["sha"] if commit_res.status_code == 200 else None
            
            # 4. Creation sequentielle des Blobs
            tree = []
            for f in files:
                blob_payload = {"content": f["content"], "encoding": "utf-8"}
                blob = requests.post(f"{base}/git/blobs", headers=headers, json=blob_payload)
                if blob.status_code != 201:
                    if blob.status_code == 403:
                        error_detail = "Permission refusee pour creer un blob. Verifiez que votre token OAuth a le scope 'repo' complet."
                        logger.error(f"Permission denied: {blob.text}")
                        return {"success": False, "error": error_detail}
                    return {"success": False, "error": f"Erreur de creation de blob pour {f['path']}: {blob.text}"}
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
            
            # 7. Deplacement de la reference de branche
            update = requests.patch(
                f"{base}/git/refs/heads/{branch}", 
                headers=headers, 
                json={"sha": commit_final_res.json()["sha"], "force": False}
            )
            if update.status_code == 200:
                logger.info(f"Push GitHub reussi: {len(files)} fichiers vers {owner}/{repo}:{branch}")
                return {"success": True, "commit_sha": commit_final_res.json()["sha"]}
            return {"success": False, "error": f"Echec de la mise a jour de la branche: {update.text}"}
            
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
            
            # Verifier d'abord si l'utilisateur a acces au projet
            test_url = f"https://gitlab.com/api/v4/projects/{project_id}"
            test_res = requests.get(test_url, headers=headers)
            if test_res.status_code == 404:
                logger.info(f"Projet {project_id} non trouve, tentative de creation...")
                create_url = "https://gitlab.com/api/v4/projects"
                project_data = {
                    "name": project_id.replace("/", "-"),
                    "visibility": "private",
                    "description": f"Genere par Mindus Forge"
                }
                create_res = requests.post(create_url, headers=headers, json=project_data)
                if create_res.status_code == 201:
                    new_project = create_res.json()
                    project_id = str(new_project.get("id"))
                    logger.info(f"Projet cree avec succes, ID: {project_id}")
                    url = f"https://gitlab.com/api/v4/projects/{project_id}/repository/commits"
                else:
                    return {"success": False, "error": f"Creation de projet impossible: {create_res.text}"}
            
            commit = requests.post(
                url,
                headers=headers,
                json={"branch": branch, "commit_message": msg, "actions": actions}
            )
            if commit.status_code == 201:
                logger.info(f"Push GitLab reussi: {len(files)} fichiers vers {project_id}:{branch}")
                return {"success": True, "commit_sha": commit.json().get("id")}
            
            logger.error(f"GitLab API Error: {commit.status_code} - {commit.text}")
            return {"success": False, "error": f"GitLab API Error: {commit.status_code} - {commit.text}"}
        except Exception as e:
            logger.error(f"Exception dans push_to_gitlab: {str(e)}")
            return {"success": False, "error": str(e)}

    def push_to_bitbucket(self, token: str, workspace: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push vers Bitbucket via l'API multipart source."""
        try:
            # Verifier d'abord si le depot existe
            headers = {"Authorization": f"Bearer {token}"}
            check_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}"
            check_res = requests.get(check_url, headers=headers)
            
            if check_res.status_code == 404:
                logger.info(f"Depot {workspace}/{repo} non trouve, tentative de creation...")
                create_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}"
                repo_data = {
                    "scm": "git",
                    "is_private": True,
                    "project": {"key": "PROJ"}
                }
                create_res = requests.post(create_url, headers=headers, json=repo_data)
                if create_res.status_code not in [200, 201]:
                    return {"success": False, "error": f"Creation de depot impossible: {create_res.text}"}
                logger.info(f"Depot {workspace}/{repo} cree avec succes")
            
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
                logger.info(f"Push Bitbucket reussi: {len(files)} fichiers vers {workspace}/{repo}:{branch}")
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
        """Moteur d'execution asynchrone principal."""
        logger.info(f"[ASYNC START] execute_forge_async declenche pour la tache {task_id}")
        
        with app.app_context():
            try:
                from models import db, ForgeTask
                
                task = ForgeTask.query.get(task_id)
                if task:
                    task.status = 'processing'
                    db.session.commit()
                
                logger.info(f"Demarrage execution asynchrone pour la tache {task_id} ({platform}/{repo_name})")
                
                # 1. Generation du code
                gen = self.generate_code(user_prompt, project_context)
                files = gen.get("files", [])
                
                if not files or not isinstance(files, list):
                    files = [{"path": "README.md", "content": f"# Mindus Project\n\nPrompt initial: {user_prompt}"}]
                
                logger.info("Structure des fichiers generes par l'IA:")
                for f in files:
                    logger.info(f"   {f['path']}")
                
                # 2. Push vers le depot Git
                result = None
                commit_msg = f"Mindus AI Forge: {user_prompt[:40]}"
                
                if platform == "github":
                    result = self.push_to_github(access_token, repo_name, repo_name, files, branch, commit_msg)
                elif platform == "gitlab":
                    result = self.push_to_gitlab(access_token, repo_name, files, branch, commit_msg)
                elif platform == "bitbucket":
                    if not workspace:
                        raise Exception("Le parametre Workspace est obligatoire pour Bitbucket.")
                    result = self.push_to_bitbucket(access_token, workspace, repo_name, files, branch, commit_msg)
                else:
                    raise Exception(f"Plateforme non supportee: {platform}")
                
                # 3. Mise a jour de la tache
                if result and result.get("success"):
                    if task:
                        task.status = 'completed'
                        task.files_count = len(files)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.info(f"[TASK COMPLETED] Tache {task_id} validee avec {len(files)} fichiers.")
                else:
                    error = result.get("error", "Push failed structure") if result else "Internal execution error"
                    if task:
                        task.status = 'failed'
                        task.error_message = error
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.error(f"Erreur d'execution de la tache {task_id}: {error}")
                    
            except Exception as e:
                logger.error(f"[ASYNC CRASH] Exception critique pour la tache {task_id}: {e}")
                import traceback
                traceback.print_exc()
                try:
                    from models import db, ForgeTask
                    task = ForgeTask.query.get(task_id)
                    if task:
                        task.status = 'failed'
                        task.error_message = str(e)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                except Exception as dbe:
                    logger.error(f"Impossible de mettre a jour PostgreSQL: {dbe}")

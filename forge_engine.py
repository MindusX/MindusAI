"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Gère l'intégration OpenRouter, la création de fichiers et le push multi-plateforme.
"""

import json
import logging
import requests
import re
import time
import base64
from typing import Dict, List, Optional, Any, Tuple
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)


class ForgeEngine:
    """
    Moteur principal pour générer du code via OpenRouter et le pousser vers les plateformes Git.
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
    
    def _call_deepseek_api(self, prompt: str, max_retries: int = 3) -> str:
        """Appelle l'API OpenRouter avec le prompt donné."""
        messages = [{"role": "user", "content": prompt}]
        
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

    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """Génère du code via OpenRouter."""
        try:
            system_prompt = """Tu es un assistant expert en développement. Tu dois générer du code fonctionnel et bien structuré.

RÈGLES IMPORTANTES:
1. Réponds UNIQUEMENT avec un objet JSON valide
2. Format attendu: {"files": [{"path": "chemin/fichier.ext", "content": "contenu du code"}]}
3. Ne mets JAMAIS de texte avant ou après le JSON
4. Utilise des backticks correctement échappés dans le contenu
5. Assure-toi que le JSON est valide (guillemets, virgules, etc.)

Exemple de réponse valide:
{"files": [{"path": "app.py", "content": "print('Hello World')\\n\\ndef main():\\n    pass"}]}"""

            full_prompt = f"{system_prompt}\n\nDEMANDE DE L'UTILISATEUR:\n{user_prompt}"
            if project_context:
                full_prompt += f"\n\nCONTEXTE DU PROJET:\n{project_context}"
            
            full_prompt += "\n\nGénère maintenant le code demandé au format JSON."
            
            response_text = self._call_deepseek_api(full_prompt)
            
            if not response_text:
                return {"error": "Pas de réponse de l'API OpenRouter", "files": []}
            
            logger.info(f"Réponse reçue d'OpenRouter ({len(response_text)} caractères)")
            
            # Nettoyage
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
            logger.error(f"Erreur dans generate_code: {str(e)}")
            return {"error": str(e), "files": []}

    def push_to_github(self, access_token: str, repo_owner: str, repo_name: str, 
                       files: List[Dict], branch: str = "main", commit_message: str = "AI Update") -> Dict[str, Any]:
        """Push vers GitHub via l'API."""
        try:
            # Utiliser Bearer token (format OAuth standard)
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            base_url = f"https://api.github.com/repos/{repo_owner}/{repo_name}"
            
            logger.info(f"Push vers GitHub: {repo_owner}/{repo_name}, branche: {branch}")
            
            # Vérifier l'accès au dépôt
            test_response = requests.get(base_url, headers=headers)
            if test_response.status_code != 200:
                error_msg = f"Accès au dépôt refusé. Status: {test_response.status_code}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            # Récupérer la référence de la branche
            ref_url = f"{base_url}/git/ref/heads/{branch}"
            ref_res = requests.get(ref_url, headers=headers)
            
            if ref_res.status_code != 200:
                # Essayer avec 'master'
                if branch == "main":
                    branch = "master"
                    ref_res = requests.get(f"{base_url}/git/ref/heads/{branch}", headers=headers)
                
                if ref_res.status_code != 200:
                    error_msg = f"Impossible de trouver la branche {branch}: {ref_res.status_code}"
                    logger.error(error_msg)
                    return {"success": False, "error": error_msg}
            
            sha_latest_commit = ref_res.json()["object"]["sha"]
            logger.info(f"Dernier commit SHA: {sha_latest_commit}")
            
            # Récupérer l'arbre du commit
            commit_res = requests.get(f"{base_url}/git/commits/{sha_latest_commit}", headers=headers)
            if commit_res.status_code != 200:
                error_msg = f"Impossible de récupérer le commit: {commit_res.status_code}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            sha_base_tree = commit_res.json()["tree"]["sha"]
            
            # Créer les blobs pour chaque fichier
            tree_items = []
            for f in files:
                content = f["content"]
                # Créer un blob
                blob_data = {
                    "content": content,
                    "encoding": "utf-8"
                }
                blob_res = requests.post(f"{base_url}/git/blobs", headers=headers, json=blob_data)
                
                if blob_res.status_code != 201:
                    error_msg = f"Erreur création blob pour {f['path']}: {blob_res.status_code}"
                    logger.error(error_msg)
                    return {"success": False, "error": error_msg}
                
                blob_sha = blob_res.json()["sha"]
                tree_items.append({
                    "path": f["path"],
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob_sha
                })
            
            # Créer le nouvel arbre
            tree_res = requests.post(
                f"{base_url}/git/trees",
                headers=headers,
                json={"base_tree": sha_base_tree, "tree": tree_items}
            )
            
            if tree_res.status_code != 201:
                error_msg = f"Erreur création arbre: {tree_res.status_code} - {tree_res.text}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            sha_new_tree = tree_res.json()["sha"]
            
            # Créer le commit
            commit_res = requests.post(
                f"{base_url}/git/commits",
                headers=headers,
                json={
                    "message": commit_message,
                    "tree": sha_new_tree,
                    "parents": [sha_latest_commit]
                }
            )
            
            if commit_res.status_code != 201:
                error_msg = f"Erreur création commit: {commit_res.status_code} - {commit_res.text}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            sha_new_commit = commit_res.json()["sha"]
            
            # Mettre à jour la branche
            update_res = requests.patch(
                f"{base_url}/git/refs/heads/{branch}",
                headers=headers,
                json={"sha": sha_new_commit, "force": False}
            )
            
            if update_res.status_code == 200:
                logger.info("Push GitHub réussi!")
                return {"success": True, "commit_sha": sha_new_commit}
            else:
                error_msg = f"Erreur mise à jour branche: {update_res.status_code} - {update_res.text}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"Exception dans push_to_github: {str(e)}")
            return {"success": False, "error": str(e)}

    def push_to_gitlab(self, access_token: str, project_id: str, 
                       files: List[Dict], branch: str = "main", commit_message: str = "AI Update") -> Dict[str, Any]:
        """Push vers GitLab via l'API."""
        try:
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json"
            }
            
            # Si project_id est un chemin (owner/repo), encoder en URL
            if '/' in project_id and not project_id.isdigit():
                project_id = quote(project_id, safe='')
            
            base_url = f"https://gitlab.com/api/v4/projects/{project_id}/repository"
            
            logger.info(f"Push vers GitLab: project_id={project_id}, branche={branch}")
            
            # Vérifier l'accès
            test_response = requests.get(f"https://gitlab.com/api/v4/projects/{project_id}", headers=headers)
            if test_response.status_code != 200:
                error_msg = f"Accès au projet refusé. Status: {test_response.status_code}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            # Pour GitLab, on utilise l'API commits avec multiple actions
            actions = []
            for f in files:
                content = f["content"]
                # Encoder en base64 pour GitLab
                content_b64 = base64.b64encode(content.encode('utf-8')).decode('utf-8')
                actions.append({
                    "action": "create",
                    "file_path": f["path"],
                    "content": content,
                    "encoding": "text"
                })
            
            commit_data = {
                "branch": branch,
                "commit_message": commit_message,
                "actions": actions
            }
            
            commit_res = requests.post(
                f"{base_url}/commits",
                headers=headers,
                json=commit_data
            )
            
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

    def push_to_bitbucket(self, access_token: str, workspace: str, repo_slug: str,
                          files: List[Dict], branch: str = "main", commit_message: str = "AI Update") -> Dict[str, Any]:
        """Push vers Bitbucket via l'API."""
        try:
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json"
            }
            
            base_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo_slug}"
            
            logger.info(f"Push vers Bitbucket: {workspace}/{repo_slug}, branche={branch}")
            
            # Vérifier l'accès
            test_response = requests.get(base_url, headers=headers)
            if test_response.status_code != 200:
                error_msg = f"Accès au dépôt refusé. Status: {test_response.status_code}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            # Bitbucket nécessite de créer/uploader chaque fichier via l'API src
            # On utilise l'API POST /src pour créer un commit avec plusieurs fichiers
            files_to_upload = []
            for f in files:
                files_to_upload.append(('files', (f['path'], f['content'].encode('utf-8'), 'application/octet-stream')))
            
            # Ajouter le message de commit
            files_to_upload.append(('message', (None, commit_message)))
            files_to_upload.append(('branch', (None, branch)))
            
            # Upload des fichiers
            upload_res = requests.post(
                f"{base_url}/src",
                headers={"Authorization": f"Bearer {access_token}"},
                files=files_to_upload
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

    def execute_forge(self, user_prompt: str, platform: str, access_token: str,
                      repo_identifier: Dict[str, str], project_context: Optional[str] = None,
                      branch: str = "main", commit_message: Optional[str] = None) -> Dict[str, Any]:
        """Lance le cycle complet de génération et de push."""
        
        logger.info(f"Début execution forge: platform={platform}, branch={branch}")
        
        if not commit_message:
            commit_message = f"🤖 AI Update: {user_prompt[:50]}..."
        
        logger.info("Génération du code avec OpenRouter...")
        gen_result = self.generate_code(user_prompt, project_context)
        
        if "error" in gen_result and gen_result.get("error"):
            logger.error(f"Erreur génération: {gen_result['error']}")
            return {"success": False, "error": gen_result["error"]}
        
        files = gen_result.get("files", [])
        if not files:
            logger.error("Aucun fichier généré")
            return {"success": False, "error": "Aucun fichier n'a été généré par l'IA"}
        
        logger.info(f"{len(files)} fichier(s) généré(s): {[f['path'] for f in files]}")
        
        # Vérifier que les fichiers ont un contenu valide
        for f in files:
            if not f.get('content'):
                f['content'] = '# Empty file generated by AI\n'
        
        if platform == "github":
            owner = repo_identifier.get('owner')
            repo = repo_identifier.get('repo')
            
            if not owner or not repo:
                return {"success": False, "error": "Identifiants GitHub manquants (owner/repo)"}
            
            logger.info(f"Push vers GitHub: {owner}/{repo}")
            result = self.push_to_github(access_token, owner, repo, files, branch, commit_message)
            
            if result.get("success"):
                return {
                    "success": True,
                    "files": [f["path"] for f in files],
                    "files_count": len(files),
                    "commit_sha": result.get("commit_sha"),
                    "branch": branch,
                    "platform": platform,
                    "provider": "openrouter"
                }
            else:
                return result
        
        elif platform == "gitlab":
            project_id = repo_identifier.get('project_id')
            
            if not project_id:
                return {"success": False, "error": "Identifiant GitLab manquant (project_id)"}
            
            logger.info(f"Push vers GitLab: {project_id}")
            result = self.push_to_gitlab(access_token, project_id, files, branch, commit_message)
            
            if result.get("success"):
                return {
                    "success": True,
                    "files": [f["path"] for f in files],
                    "files_count": len(files),
                    "commit_sha": result.get("commit_sha"),
                    "branch": branch,
                    "platform": platform,
                    "provider": "openrouter"
                }
            else:
                return result
        
        elif platform == "bitbucket":
            workspace = repo_identifier.get('workspace')
            repo_slug = repo_identifier.get('repo_slug')
            
            if not workspace or not repo_slug:
                return {"success": False, "error": "Identifiants Bitbucket manquants (workspace/repo_slug)"}
            
            logger.info(f"Push vers Bitbucket: {workspace}/{repo_slug}")
            result = self.push_to_bitbucket(access_token, workspace, repo_slug, files, branch, commit_message)
            
            if result.get("success"):
                return {
                    "success": True,
                    "files": [f["path"] for f in files],
                    "files_count": len(files),
                    "commit_sha": result.get("commit_sha"),
                    "branch": branch,
                    "platform": platform,
                    "provider": "openrouter"
                }
            else:
                return result
        
        else:
            return {"success": False, "error": f"Plateforme {platform} non supportée"}

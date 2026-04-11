"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Gère l'intégration Gemini, la création de fichiers et le push multi-plateforme.
"""

import json
import logging
import requests
import re
from typing import Dict, List, Optional, Any, Tuple
import google.generativeai as genai
from urllib.parse import quote

# Configuration du logging
logger = logging.getLogger(__name__)


class ForgeEngine:
    """
    Moteur principal pour générer du code via Gemini et le pousser vers les plateformes Git.
    """
    
    def __init__(self, api_key: str):
        """
        Initialise le moteur de forge avec la clé API Gemini.
        
        Args:
            api_key: Clé API Google Gemini
        """
        self.api_key = api_key
        genai.configure(api_key=api_key)
        
        # CORRECTION: Utiliser un modèle valide pour l'API v1beta
        # gemini-1.5-pro n'existe pas, il faut utiliser gemini-1.5-pro-latest ou gemini-1.5-flash
        try:
            self.model = genai.GenerativeModel('gemini-1.5-flash')
            logger.info("ForgeEngine initialisé avec gemini-1.5-flash")
        except Exception as e:
            logger.warning(f"gemini-1.5-flash non disponible: {e}, tentative avec gemini-1.5-pro-latest")
            try:
                self.model = genai.GenerativeModel('gemini-1.5-pro-latest')
                logger.info("ForgeEngine initialisé avec gemini-1.5-pro-latest")
            except Exception as e2:
                logger.error(f"Impossible d'initialiser Gemini: {e2}")
                raise
        
        logger.info("ForgeEngine initialisé avec succès")
    
    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """
        Génère du code via Gemini à partir du prompt utilisateur.
        
        Args:
            user_prompt: Description du code à générer
            project_context: Contexte additionnel sur le projet (structure, technologies, etc.)
        
        Returns:
            Dict avec la structure {"files": [{"path": "...", "content": "..."}]}
        """
        try:
            # Construction du prompt pour Gemini
            system_prompt = """
Tu es un assistant expert en développement logiciel. Tu dois générer du code complet et fonctionnel
en fonction de la demande de l'utilisateur.

RÈGLES IMPORTANTES :
1. Tu DOIS répondre UNIQUEMENT avec un objet JSON valide
2. Le format JSON doit être strictement : {"files": [{"path": "chemin/du/fichier.py", "content": "le code..."}]}
3. Si l'utilisateur demande plusieurs fichiers, inclus-les tous dans le tableau "files"
4. Respecte les chemins de fichiers exacts demandés (ex: src/main.py, backend/api/users.py)
5. Pour un nouveau projet complet, génère une structure organisée avec les fichiers appropriés
6. Le contenu des fichiers doit être du code propre, bien indenté et commenté en français
7. Ne JAMAIS inclure de texte explicatif avant ou après le JSON
8. N'utilise PAS de backticks ou de markdown autour du JSON

Exemple de réponse valide :
{"files": [{"path": "main.py", "content": "print('Hello World')\\n"}]}
"""
            
            full_prompt = system_prompt + "\n\n" + user_prompt
            if project_context:
                full_prompt += f"\n\nContexte du projet : {project_context}"
            
            # Configuration de génération
            generation_config = {
                "temperature": 0.7,
                "top_p": 0.95,
                "top_k": 40,
                "max_output_tokens": 8192,
            }
            
            # Appel à l'API Gemini
            response = self.model.generate_content(
                full_prompt,
                generation_config=generation_config
            )
            response_text = response.text.strip()
            
            # Nettoyer les backticks si présents
            if response_text.startswith('```json'):
                response_text = response_text[7:]
            if response_text.startswith('```'):
                response_text = response_text[3:]
            if response_text.endswith('```'):
                response_text = response_text[:-3]
            response_text = response_text.strip()
            
            # Extraction du JSON
            json_match = re.search(r'\{.*\}', response_text, re.DOTALL)
            if not json_match:
                logger.error(f"Format de réponse invalide : {response_text[:200]}")
                return {"error": "Format de réponse invalide", "files": []}
            
            json_str = json_match.group()
            result = json.loads(json_str)
            
            # Validation de la structure
            if "files" not in result:
                result = {"files": []}
            
            logger.info(f"Génération réussie : {len(result['files'])} fichier(s) créé(s)")
            return result
            
        except json.JSONDecodeError as e:
            logger.error(f"Erreur de parsing JSON : {str(e)}")
            return {"error": f"Erreur de parsing JSON : {str(e)}", "files": []}
        except Exception as e:
            logger.error(f"Erreur lors de la génération : {str(e)}")
            return {"error": str(e), "files": []}
    
    def push_to_github(self, access_token: str, repo_owner: str, repo_name: str, 
                       files: List[Dict], branch: str = "main", commit_message: str = "AI-generated code") -> Dict[str, Any]:
        """
        Push des fichiers vers un dépôt GitHub.
        
        Args:
            access_token: Token d'accès GitHub
            repo_owner: Propriétaire du dépôt (username ou organisation)
            repo_name: Nom du dépôt
            files: Liste des fichiers à créer/modifier
            branch: Branche cible
            commit_message: Message du commit
        
        Returns:
            Dict avec le statut de l'opération
        """
        try:
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            # Récupération du SHA de la branche et de l'arbre
            base_url = f"https://api.github.com/repos/{repo_owner}/{repo_name}"
            
            # Obtenir la référence de la branche
            branch_response = requests.get(
                f"{base_url}/git/ref/heads/{branch}",
                headers=headers
            )
            
            if branch_response.status_code != 200:
                return {
                    "success": False,
                    "error": f"Impossible d'accéder à la branche {branch}"
                }
            
            branch_data = branch_response.json()
            latest_commit_sha = branch_data["object"]["sha"]
            
            # Obtenir l'arbre actuel
            tree_response = requests.get(
                f"{base_url}/git/commits/{latest_commit_sha}",
                headers=headers
            )
            
            if tree_response.status_code != 200:
                return {"success": False, "error": "Impossible de récupérer l'arbre des commits"}
            
            commit_data = tree_response.json()
            base_tree_sha = commit_data["tree"]["sha"]
            
            # Création des blobs et préparation de l'arbre
            tree_items = []
            
            for file_info in files:
                path = file_info["path"]
                content = file_info["content"]
                
                # Création du blob
                blob_data = {
                    "content": content,
                    "encoding": "utf-8"
                }
                
                blob_response = requests.post(
                    f"{base_url}/git/blobs",
                    headers=headers,
                    json=blob_data
                )
                
                if blob_response.status_code != 201:
                    logger.error(f"Erreur création blob pour {path}: {blob_response.text}")
                    continue
                
                blob_sha = blob_response.json()["sha"]
                
                tree_items.append({
                    "path": path,
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob_sha
                })
            
            if not tree_items:
                return {"success": False, "error": "Aucun fichier n'a pu être créé"}
            
            # Création du nouvel arbre
            tree_data = {
                "base_tree": base_tree_sha,
                "tree": tree_items
            }
            
            new_tree_response = requests.post(
                f"{base_url}/git/trees",
                headers=headers,
                json=tree_data
            )
            
            if new_tree_response.status_code != 201:
                return {"success": False, "error": "Impossible de créer l'arbre Git"}
            
            new_tree_sha = new_tree_response.json()["sha"]
            
            # Création du commit
            commit_data = {
                "message": commit_message,
                "tree": new_tree_sha,
                "parents": [latest_commit_sha]
            }
            
            new_commit_response = requests.post(
                f"{base_url}/git/commits",
                headers=headers,
                json=commit_data
            )
            
            if new_commit_response.status_code != 201:
                return {"success": False, "error": "Impossible de créer le commit"}
            
            new_commit_sha = new_commit_response.json()["sha"]
            
            # Mise à jour de la référence de la branche
            update_ref_data = {
                "sha": new_commit_sha,
                "force": False
            }
            
            update_response = requests.patch(
                f"{base_url}/git/refs/heads/{branch}",
                headers=headers,
                json=update_ref_data
            )
            
            if update_response.status_code == 200:
                logger.info(f"Push GitHub réussi : {len(tree_items)} fichier(s) sur {branch}")
                return {
                    "success": True,
                    "commit_sha": new_commit_sha,
                    "files_count": len(tree_items),
                    "branch": branch
                }
            else:
                return {"success": False, "error": "Impossible de mettre à jour la branche"}
                
        except Exception as e:
            logger.error(f"Erreur push GitHub : {str(e)}")
            return {"success": False, "error": str(e)}
    
    def push_to_gitlab(self, access_token: str, project_id: str, files: List[Dict],
                       branch: str = "main", commit_message: str = "AI-generated code") -> Dict[str, Any]:
        """
        Push des fichiers vers un dépôt GitLab.
        
        Args:
            access_token: Token d'accès GitLab
            project_id: ID ou chemin encodé du projet
            files: Liste des fichiers à créer/modifier
            branch: Branche cible
            commit_message: Message du commit
        
        Returns:
            Dict avec le statut de l'opération
        """
        try:
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json"
            }
            
            # Pour GitLab, on utilise l'API de commits multiples
            actions = []
            
            for file_info in files:
                action = {
                    "action": "create",
                    "file_path": file_info["path"],
                    "content": file_info["content"],
                    "encoding": "text"
                }
                actions.append(action)
            
            commit_data = {
                "branch": branch,
                "commit_message": commit_message,
                "actions": actions
            }
            
            # Encodage du project_id pour l'URL
            encoded_project_id = quote(project_id, safe="")
            url = f"https://gitlab.com/api/v4/projects/{encoded_project_id}/repository/commits"
            
            response = requests.post(url, headers=headers, json=commit_data)
            
            if response.status_code == 201:
                result = response.json()
                logger.info(f"Push GitLab réussi : {len(files)} fichier(s) sur {branch}")
                return {
                    "success": True,
                    "commit_id": result.get("id"),
                    "files_count": len(files),
                    "branch": branch
                }
            else:
                error_msg = response.json().get("message", "Erreur inconnue")
                logger.error(f"Erreur GitLab : {error_msg}")
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"Erreur push GitLab : {str(e)}")
            return {"success": False, "error": str(e)}
    
    def push_to_bitbucket(self, access_token: str, workspace: str, repo_slug: str,
                          files: List[Dict], branch: str = "main",
                          commit_message: str = "AI-generated code") -> Dict[str, Any]:
        """
        Push des fichiers vers un dépôt Bitbucket.
        
        Args:
            access_token: Token d'accès Bitbucket
            workspace: Workspace Bitbucket
            repo_slug: Slug du dépôt
            files: Liste des fichiers à créer/modifier
            branch: Branche cible
            commit_message: Message du commit
        
        Returns:
            Dict avec le statut de l'opération
        """
        try:
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json"
            }
            
            # Pour Bitbucket, on doit créer chaque fichier individuellement
            success_count = 0
            errors = []
            
            for file_info in files:
                path = file_info["path"]
                content = file_info["content"]
                
                # Construction de l'URL pour le fichier
                url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo_slug}/src/{branch}/{path}"
                
                # Création du fichier
                file_data = {
                    "message": commit_message,
                    "branch": branch,
                    "content": content
                }
                
                response = requests.post(url, headers=headers, json=file_data)
                
                if response.status_code in [200, 201]:
                    success_count += 1
                else:
                    try:
                        error_msg = response.json().get('error', {}).get('message', 'Erreur inconnue')
                    except:
                        error_msg = response.text
                    errors.append(f"{path}: {error_msg}")
            
            if success_count > 0:
                logger.info(f"Push Bitbucket réussi : {success_count}/{len(files)} fichier(s)")
                return {
                    "success": True,
                    "files_count": success_count,
                    "branch": branch,
                    "errors": errors if errors else None
                }
            else:
                return {"success": False, "error": "; ".join(errors)}
                
        except Exception as e:
            logger.error(f"Erreur push Bitbucket : {str(e)}")
            return {"success": False, "error": str(e)}
    
    def execute_forge(self, user_prompt: str, platform: str, access_token: str,
                      repo_identifier: Dict[str, str], project_context: Optional[str] = None,
                      branch: str = "main", commit_message: Optional[str] = None) -> Dict[str, Any]:
        """
        Exécute le processus complet de forge : génération et push du code.
        
        Args:
            user_prompt: Prompt utilisateur pour la génération
            platform: Plateforme cible ('github', 'gitlab', 'bitbucket')
            access_token: Token d'accès OAuth
            repo_identifier: Dict avec les identifiants du dépôt
            project_context: Contexte additionnel du projet
            branch: Branche cible
            commit_message: Message du commit (optionnel)
        
        Returns:
            Dict avec le résultat complet de l'opération
        """
        if not commit_message:
            commit_message = f"AI-generated code: {user_prompt[:50]}..."
        
        # Étape 1 : Génération du code
        logger.info(f"Démarrage de la forge sur {platform} pour : {user_prompt[:100]}")
        generation_result = self.generate_code(user_prompt, project_context)
        
        if "error" in generation_result:
            return {
                "success": False,
                "step": "generation",
                "error": generation_result["error"]
            }
        
        files = generation_result.get("files", [])
        if not files:
            return {
                "success": False,
                "step": "generation",
                "error": "Aucun fichier n'a été généré"
            }
        
        # Étape 2 : Push vers la plateforme
        push_result = None
        
        if platform == "github":
            push_result = self.push_to_github(
                access_token=access_token,
                repo_owner=repo_identifier.get("owner"),
                repo_name=repo_identifier.get("repo"),
                files=files,
                branch=branch,
                commit_message=commit_message
            )
        elif platform == "gitlab":
            push_result = self.push_to_gitlab(
                access_token=access_token,
                project_id=repo_identifier.get("project_id"),
                files=files,
                branch=branch,
                commit_message=commit_message
            )
        elif platform == "bitbucket":
            push_result = self.push_to_bitbucket(
                access_token=access_token,
                workspace=repo_identifier.get("workspace"),
                repo_slug=repo_identifier.get("repo_slug"),
                files=files,
                branch=branch,
                commit_message=commit_message
            )
        else:
            return {
                "success": False,
                "step": "platform",
                "error": f"Plateforme non supportée : {platform}"
            }
        
        if push_result and push_result.get("success"):
            return {
                "success": True,
                "step": "complete",
                "files_count": len(files),
                "files": [f["path"] for f in files],
                "push_details": push_result,
                "generation_details": generation_result
            }
        else:
            return {
                "success": False,
                "step": "push",
                "error": push_result.get("error", "Erreur lors du push"),
                "files_generated": len(files),
                "generation_details": generation_result
            }

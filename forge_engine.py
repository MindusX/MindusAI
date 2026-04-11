"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Gère l'intégration Gemini, la création de fichiers et le push multi-plateforme.
"""

import json
import logging
import requests
import re
from typing import Dict, List, Optional, Any, Tuple
from urllib.parse import quote

# Configuration du logging
logger = logging.getLogger(__name__)


class ForgeEngine:
    """
    Moteur principal pour générer du code via Gemini et le pousser vers les plateformes Git.
    """
    
    # Liste des modèles à essayer (par ordre de préférence)
    AVAILABLE_MODELS = [
        'gemini-2.0-flash-exp',
        'gemini-1.5-flash-002',
        'gemini-1.5-flash-001',
        'gemini-1.5-flash',
        'gemini-1.5-pro-002',
        'gemini-1.5-pro-001',
        'gemini-1.5-pro',
        'gemini-1.0-pro',
        'gemini-pro'
    ]
    
    def __init__(self, api_key: str):
        """
        Initialise le moteur de forge avec la clé API Gemini.
        
        Args:
            api_key: Clé API Google Gemini
        """
        self.api_key = api_key
        self.api_url = "https://generativelanguage.googleapis.com/v1beta/models"
        self.model_name = None
        
        # Trouver un modèle disponible
        self._find_available_model()
        
        if not self.model_name:
            logger.error("Aucun modèle Gemini disponible")
            raise Exception("Aucun modèle Gemini disponible")
        
        logger.info(f"ForgeEngine initialisé avec le modèle: {self.model_name}")
    
    def _find_available_model(self):
        """
        Trouve un modèle disponible en appelant l'API ListModels.
        """
        try:
            # Appeler l'API pour lister les modèles
            url = f"{self.api_url}?key={self.api_key}"
            response = requests.get(url, timeout=10)
            
            if response.status_code == 200:
                data = response.json()
                available_models = [m['name'] for m in data.get('models', [])]
                logger.info(f"Modèles disponibles: {available_models}")
                
                # Chercher un modèle compatible
                for model in self.AVAILABLE_MODELS:
                    full_name = f"models/{model}"
                    if full_name in available_models or model in str(available_models):
                        self.model_name = model
                        logger.info(f"Modèle trouvé: {self.model_name}")
                        return
                
                # Si aucun modèle trouvé, prendre le premier disponible
                if available_models:
                    first_model = available_models[0].replace('models/', '')
                    self.model_name = first_model
                    logger.info(f"Utilisation du premier modèle disponible: {self.model_name}")
                    return
            
            # Fallback: essayer les modèles connus
            for model in self.AVAILABLE_MODELS:
                try:
                    test_url = f"{self.api_url}/{model}:generateContent?key={self.api_key}"
                    test_response = requests.post(test_url, json={"contents": [{"parts": [{"text": "test"}]}]}, timeout=5)
                    if test_response.status_code != 404:
                        self.model_name = model
                        logger.info(f"Modèle confirmé fonctionnel: {self.model_name}")
                        return
                except:
                    continue
                    
        except Exception as e:
            logger.error(f"Erreur lors de la recherche des modèles: {str(e)}")
        
        # Dernier recours
        self.model_name = 'gemini-1.5-flash'
        logger.warning(f"Utilisation du modèle par défaut: {self.model_name}")
    
    def _call_gemini_api(self, prompt: str) -> str:
        """
        Appelle l'API Gemini avec le prompt donné.
        
        Args:
            prompt: Le prompt à envoyer à l'API
        
        Returns:
            La réponse texte de l'API
        """
        url = f"{self.api_url}/{self.model_name}:generateContent?key={self.api_key}"
        
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt}
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0.7,
                "topP": 0.95,
                "topK": 40,
                "maxOutputTokens": 8192,
                "responseMimeType": "text/plain"
            },
            "safetySettings": [
                {
                    "category": "HARM_CATEGORY_HARASSMENT",
                    "threshold": "BLOCK_MEDIUM_AND_ABOVE"
                },
                {
                    "category": "HARM_CATEGORY_HATE_SPEECH",
                    "threshold": "BLOCK_MEDIUM_AND_ABOVE"
                },
                {
                    "category": "HARM_CATEGORY_SEXUALLY_EXPLICIT",
                    "threshold": "BLOCK_MEDIUM_AND_ABOVE"
                },
                {
                    "category": "HARM_CATEGORY_DANGEROUS_CONTENT",
                    "threshold": "BLOCK_MEDIUM_AND_ABOVE"
                }
            ]
        }
        
        try:
            response = requests.post(url, json=payload, timeout=60)
            
            if response.status_code == 200:
                data = response.json()
                # Extraire le texte de la réponse
                try:
                    text = data['candidates'][0]['content']['parts'][0]['text']
                    return text
                except (KeyError, IndexError) as e:
                    logger.error(f"Erreur d'extraction de la réponse: {str(e)}")
                    return ""
            else:
                logger.error(f"Erreur API Gemini: {response.status_code} - {response.text}")
                return ""
                
        except requests.exceptions.Timeout:
            logger.error("Timeout lors de l'appel à l'API Gemini")
            return ""
        except Exception as e:
            logger.error(f"Erreur lors de l'appel à l'API Gemini: {str(e)}")
            return ""
    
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
            system_prompt = """Tu es un assistant expert en développement logiciel. Tu dois générer du code complet et fonctionnel en fonction de la demande de l'utilisateur.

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
{"files": [{"path": "main.py", "content": "print('Hello World')\\n"}]}"""
            
            full_prompt = system_prompt + "\n\n" + user_prompt
            if project_context:
                full_prompt += f"\n\nContexte du projet : {project_context}"
            
            # Appel à l'API Gemini
            response_text = self._call_gemini_api(full_prompt)
            
            if not response_text:
                return {"error": "Pas de réponse de l'API Gemini", "files": []}
            
            # Nettoyer la réponse
            response_text = response_text.strip()
            
            # Supprimer les backticks et markdown
            if response_text.startswith('```json'):
                response_text = response_text[7:]
            elif response_text.startswith('```'):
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
        """
        try:
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            base_url = f"https://api.github.com/repos/{repo_owner}/{repo_name}"
            
            # Obtenir la référence de la branche
            branch_response = requests.get(f"{base_url}/git/ref/heads/{branch}", headers=headers)
            if branch_response.status_code != 200:
                return {"success": False, "error": f"Impossible d'accéder à la branche {branch}"}
            
            branch_data = branch_response.json()
            latest_commit_sha = branch_data["object"]["sha"]
            
            # Obtenir l'arbre actuel
            tree_response = requests.get(f"{base_url}/git/commits/{latest_commit_sha}", headers=headers)
            if tree_response.status_code != 200:
                return {"success": False, "error": "Impossible de récupérer l'arbre des commits"}
            
            base_tree_sha = tree_response.json()["tree"]["sha"]
            
            # Création des blobs
            tree_items = []
            for file_info in files:
                path = file_info["path"]
                content = file_info["content"]
                
                blob_response = requests.post(f"{base_url}/git/blobs", headers=headers,
                                              json={"content": content, "encoding": "utf-8"})
                if blob_response.status_code == 201:
                    tree_items.append({
                        "path": path,
                        "mode": "100644",
                        "type": "blob",
                        "sha": blob_response.json()["sha"]
                    })
                else:
                    logger.error(f"Erreur création blob pour {path}: {blob_response.text}")
            
            if not tree_items:
                return {"success": False, "error": "Aucun fichier n'a pu être créé"}
            
            # Création du nouvel arbre
            new_tree_response = requests.post(f"{base_url}/git/trees", headers=headers,
                                              json={"base_tree": base_tree_sha, "tree": tree_items})
            if new_tree_response.status_code != 201:
                return {"success": False, "error": "Impossible de créer l'arbre Git"}
            
            new_tree_sha = new_tree_response.json()["sha"]
            
            # Création du commit
            commit_response = requests.post(f"{base_url}/git/commits", headers=headers,
                                            json={"message": commit_message, "tree": new_tree_sha, "parents": [latest_commit_sha]})
            if commit_response.status_code != 201:
                return {"success": False, "error": "Impossible de créer le commit"}
            
            new_commit_sha = commit_response.json()["sha"]
            
            # Mise à jour de la branche
            update_response = requests.patch(f"{base_url}/git/refs/heads/{branch}", headers=headers,
                                             json={"sha": new_commit_sha, "force": False})
            
            if update_response.status_code == 200:
                logger.info(f"Push GitHub réussi : {len(tree_items)} fichier(s) sur {branch}")
                return {"success": True, "commit_sha": new_commit_sha, "files_count": len(tree_items), "branch": branch}
            else:
                return {"success": False, "error": "Impossible de mettre à jour la branche"}
                
        except Exception as e:
            logger.error(f"Erreur push GitHub : {str(e)}")
            return {"success": False, "error": str(e)}
    
    def push_to_gitlab(self, access_token: str, project_id: str, files: List[Dict],
                       branch: str = "main", commit_message: str = "AI-generated code") -> Dict[str, Any]:
        """Push des fichiers vers GitLab."""
        try:
            headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
            actions = [{"action": "create", "file_path": f["path"], "content": f["content"], "encoding": "text"} for f in files]
            
            commit_data = {"branch": branch, "commit_message": commit_message, "actions": actions}
            encoded_id = quote(project_id, safe="")
            url = f"https://gitlab.com/api/v4/projects/{encoded_id}/repository/commits"
            
            response = requests.post(url, headers=headers, json=commit_data)
            if response.status_code == 201:
                return {"success": True, "files_count": len(files), "branch": branch}
            else:
                error_msg = response.json().get("message", "Erreur inconnue")
                return {"success": False, "error": error_msg}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def push_to_bitbucket(self, access_token: str, workspace: str, repo_slug: str,
                          files: List[Dict], branch: str = "main",
                          commit_message: str = "AI-generated code") -> Dict[str, Any]:
        """Push des fichiers vers Bitbucket."""
        try:
            headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
            success_count = 0
            errors = []
            
            for file_info in files:
                url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo_slug}/src/{branch}/{file_info['path']}"
                response = requests.post(url, headers=headers, json={"message": commit_message, "branch": branch, "content": file_info["content"]})
                if response.status_code in [200, 201]:
                    success_count += 1
                else:
                    errors.append(file_info["path"])
            
            if success_count > 0:
                return {"success": True, "files_count": success_count, "branch": branch, "errors": errors if errors else None}
            else:
                return {"success": False, "error": "; ".join(errors)}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def execute_forge(self, user_prompt: str, platform: str, access_token: str,
                      repo_identifier: Dict[str, str], project_context: Optional[str] = None,
                      branch: str = "main", commit_message: Optional[str] = None) -> Dict[str, Any]:
        """
        Exécute le processus complet de forge : génération et push du code.
        """
        if not commit_message:
            commit_message = f"AI-generated code: {user_prompt[:50]}..."
        
        logger.info(f"Démarrage de la forge sur {platform} pour : {user_prompt[:100]}")
        generation_result = self.generate_code(user_prompt, project_context)
        
        if "error" in generation_result:
            return {"success": False, "step": "generation", "error": generation_result["error"]}
        
        files = generation_result.get("files", [])
        if not files:
            return {"success": False, "step": "generation", "error": "Aucun fichier n'a été généré"}
        
        # Push vers la plateforme
        if platform == "github":
            push_result = self.push_to_github(access_token, repo_identifier.get("owner"), repo_identifier.get("repo"), files, branch, commit_message)
        elif platform == "gitlab":
            push_result = self.push_to_gitlab(access_token, repo_identifier.get("project_id"), files, branch, commit_message)
        elif platform == "bitbucket":
            push_result = self.push_to_bitbucket(access_token, repo_identifier.get("workspace"), repo_identifier.get("repo_slug"), files, branch, commit_message)
        else:
            return {"success": False, "step": "platform", "error": f"Plateforme non supportée : {platform}"}
        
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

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
    
    def __init__(self, api_key: str):
        """
        Initialise le moteur de forge avec la clé API Gemini.
        
        Args:
            api_key: Clé API Google Gemini
        """
        self.api_key = api_key
        self.base_url = "https://generativelanguage.googleapis.com/v1beta"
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
            url = f"{self.base_url}/models?key={self.api_key}"
            response = requests.get(url, timeout=10)
            
            if response.status_code == 200:
                data = response.json()
                available_models = [m['name'] for m in data.get('models', [])]
                logger.info(f"Modèles disponibles: {available_models}")
                
                # Liste des modèles à essayer (avec le bon format)
                models_to_try = [
                    'models/gemini-2.0-flash',
                    'models/gemini-2.0-flash-001',
                    'models/gemini-2.5-flash',
                    'models/gemini-2.5-pro',
                    'models/gemini-flash-latest',
                    'models/gemini-pro-latest',
                    'models/gemini-1.5-flash',
                    'models/gemini-1.5-pro'
                ]
                
                # Chercher un modèle disponible
                for model in models_to_try:
                    if model in available_models:
                        self.model_name = model
                        logger.info(f"Modèle trouvé: {self.model_name}")
                        return
                
                # Si aucun modèle trouvé, prendre le premier qui contient 'flash' ou 'pro'
                for model in available_models:
                    if 'flash' in model.lower() or 'pro' in model.lower():
                        if 'embedding' not in model.lower() and 'imagen' not in model.lower():
                            self.model_name = model
                            logger.info(f"Utilisation du modèle: {self.model_name}")
                            return
            
            # Fallback
            self.model_name = 'models/gemini-2.0-flash'
            logger.warning(f"Utilisation du modèle par défaut: {self.model_name}")
                    
        except Exception as e:
            logger.error(f"Erreur lors de la recherche des modèles: {str(e)}")
            self.model_name = 'models/gemini-2.0-flash'
    
    def _call_gemini_api(self, prompt: str) -> str:
        """
        Appelle l'API Gemini avec le prompt donné.
        
        Args:
            prompt: Le prompt à envoyer à l'API
        
        Returns:
            La réponse texte de l'API
        """
        url = f"{self.base_url}/{self.model_name}:generateContent?key={self.api_key}"
        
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
                "maxOutputTokens": 8192
            },
            "safetySettings": [
                {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_MEDIUM_AND_ABOVE"},
                {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_MEDIUM_AND_ABOVE"},
                {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_MEDIUM_AND_ABOVE"},
                {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_MEDIUM_AND_ABOVE"}
            ]
        }
        
        logger.info(f"Appel à l'API Gemini: {url[:100]}...")
        
        try:
            response = requests.post(url, json=payload, timeout=60)
            
            logger.info(f"Réponse API Gemini: status {response.status_code}")
            
            if response.status_code == 200:
                data = response.json()
                # Extraire le texte de la réponse
                try:
                    text = data['candidates'][0]['content']['parts'][0]['text']
                    logger.info(f"Réponse reçue: {len(text)} caractères")
                    return text
                except (KeyError, IndexError) as e:
                    logger.error(f"Erreur d'extraction de la réponse: {str(e)}")
                    logger.error(f"Structure de la réponse: {json.dumps(data, indent=2)[:500]}")
                    return ""
            else:
                logger.error(f"Erreur API Gemini: {response.status_code} - {response.text[:500]}")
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
        """
        try:
            # Construction du prompt
            system_prompt = """Tu es un assistant expert en développement logiciel. Tu dois générer du code complet et fonctionnel.

RÈGLES IMPORTANTES :
1. Tu DOIS répondre UNIQUEMENT avec un objet JSON valide
2. Le format JSON doit être : {"files": [{"path": "fichier.py", "content": "le code..."}]}
3. Le contenu des fichiers doit être du code propre, bien indenté
4. Ne JAMAIS inclure de texte explicatif avant ou après le JSON
5. N'utilise PAS de backticks ou de markdown autour du JSON

Exemple : {"files": [{"path": "main.py", "content": "print('Hello World')\\n"}]}"""
            
            full_prompt = system_prompt + "\n\n" + user_prompt
            if project_context:
                full_prompt += f"\n\nContexte du projet : {project_context}"
            
            # Appel à l'API
            response_text = self._call_gemini_api(full_prompt)
            
            if not response_text:
                return {"error": "Pas de réponse de l'API Gemini", "files": []}
            
            # Nettoyer la réponse
            response_text = response_text.strip()
            
            # Supprimer les backticks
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
                # Essayer de réparer la réponse
                if '{"files":' in response_text:
                    start = response_text.find('{"files":')
                    end = response_text.rfind('}')
                    if end > start:
                        json_str = response_text[start:end+1]
                        try:
                            result = json.loads(json_str)
                            if "files" in result:
                                logger.info("JSON extrait manuellement avec succès")
                                return result
                        except:
                            pass
                return {"error": "Format de réponse invalide", "files": []}
            
            json_str = json_match.group()
            result = json.loads(json_str)
            
            # Validation
            if "files" not in result:
                result = {"files": []}
            
            # Nettoyer le contenu des fichiers (enlever les backticks internes)
            for file in result.get("files", []):
                if "content" in file:
                    content = file["content"]
                    # Enlever les backticks de début/fin si présents
                    if content.startswith('```') and content.endswith('```'):
                        content = content[3:-3]
                        # Enlever aussi le langage specifié
                        if content.startswith('python\n') or content.startswith('python '):
                            content = content[7:]
                        elif content.startswith('javascript\n') or content.startswith('javascript '):
                            content = content[11:]
                        elif content.startswith('html\n') or content.startswith('html '):
                            content = content[5:]
                        file["content"] = content.strip()
            
            logger.info(f"Génération réussie : {len(result['files'])} fichier(s)")
            return result
            
        except json.JSONDecodeError as e:
            logger.error(f"Erreur de parsing JSON : {str(e)}")
            return {"error": f"Erreur de parsing JSON: {str(e)}", "files": []}
        except Exception as e:
            logger.error(f"Erreur lors de la génération : {str(e)}")
            return {"error": str(e), "files": []}
    
    def push_to_github(self, access_token: str, repo_owner: str, repo_name: str, 
                       files: List[Dict], branch: str = "main", commit_message: str = "AI-generated code") -> Dict[str, Any]:
        """Push des fichiers vers GitHub."""
        try:
            headers = {"Authorization": f"token {access_token}", "Accept": "application/vnd.github.v3+json"}
            base_url = f"https://api.github.com/repos/{repo_owner}/{repo_name}"
            
            # Obtenir la référence de la branche
            branch_response = requests.get(f"{base_url}/git/ref/heads/{branch}", headers=headers)
            if branch_response.status_code != 200:
                return {"success": False, "error": f"Branche {branch} inaccessible"}
            
            latest_commit_sha = branch_response.json()["object"]["sha"]
            
            # Obtenir l'arbre actuel
            tree_response = requests.get(f"{base_url}/git/commits/{latest_commit_sha}", headers=headers)
            if tree_response.status_code != 200:
                return {"success": False, "error": "Impossible de récupérer l'arbre"}
            
            base_tree_sha = tree_response.json()["tree"]["sha"]
            
            # Création des blobs
            tree_items = []
            for file_info in files:
                blob_response = requests.post(f"{base_url}/git/blobs", headers=headers,
                                              json={"content": file_info["content"], "encoding": "utf-8"})
                if blob_response.status_code == 201:
                    tree_items.append({
                        "path": file_info["path"],
                        "mode": "100644",
                        "type": "blob",
                        "sha": blob_response.json()["sha"]
                    })
            
            if not tree_items:
                return {"success": False, "error": "Aucun fichier créé"}
            
            # Créer l'arbre
            new_tree = requests.post(f"{base_url}/git/trees", headers=headers,
                                     json={"base_tree": base_tree_sha, "tree": tree_items})
            if new_tree.status_code != 201:
                return {"success": False, "error": "Erreur création arbre"}
            
            # Créer le commit
            commit = requests.post(f"{base_url}/git/commits", headers=headers,
                                   json={"message": commit_message, "tree": new_tree.json()["sha"], "parents": [latest_commit_sha]})
            if commit.status_code != 201:
                return {"success": False, "error": "Erreur création commit"}
            
            # Mettre à jour la branche
            update = requests.patch(f"{base_url}/git/refs/heads/{branch}", headers=headers,
                                    json={"sha": commit.json()["sha"], "force": False})
            
            if update.status_code == 200:
                return {"success": True, "files_count": len(tree_items), "branch": branch}
            return {"success": False, "error": "Erreur mise à jour branche"}
            
        except Exception as e:
            logger.error(f"GitHub error: {str(e)}")
            return {"success": False, "error": str(e)}
    
    def push_to_gitlab(self, access_token: str, project_id: str, files: List[Dict],
                       branch: str = "main", commit_message: str = "AI-generated code") -> Dict[str, Any]:
        """Push vers GitLab."""
        try:
            headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
            actions = [{"action": "create", "file_path": f["path"], "content": f["content"], "encoding": "text"} for f in files]
            
            encoded_id = quote(project_id, safe="")
            url = f"https://gitlab.com/api/v4/projects/{encoded_id}/repository/commits"
            response = requests.post(url, headers=headers, json={"branch": branch, "commit_message": commit_message, "actions": actions})
            
            if response.status_code == 201:
                return {"success": True, "files_count": len(files), "branch": branch}
            return {"success": False, "error": response.json().get("message", "Erreur inconnue")}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def push_to_bitbucket(self, access_token: str, workspace: str, repo_slug: str,
                          files: List[Dict], branch: str = "main",
                          commit_message: str = "AI-generated code") -> Dict[str, Any]:
        """Push vers Bitbucket."""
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
                return {"success": True, "files_count": success_count, "branch": branch}
            return {"success": False, "error": "; ".join(errors)}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def execute_forge(self, user_prompt: str, platform: str, access_token: str,
                      repo_identifier: Dict[str, str], project_context: Optional[str] = None,
                      branch: str = "main", commit_message: Optional[str] = None) -> Dict[str, Any]:
        """Exécute le processus complet de forge."""
        if not commit_message:
            commit_message = f"AI-generated: {user_prompt[:50]}..."
        
        logger.info(f"Forge sur {platform}: {user_prompt[:100]}")
        generation = self.generate_code(user_prompt, project_context)
        
        if "error" in generation:
            return {"success": False, "step": "generation", "error": generation["error"]}
        
        files = generation.get("files", [])
        if not files:
            return {"success": False, "step": "generation", "error": "Aucun fichier généré"}
        
        # Push selon plateforme
        if platform == "github":
            result = self.push_to_github(access_token, repo_identifier.get("owner"), repo_identifier.get("repo"), files, branch, commit_message)
        elif platform == "gitlab":
            result = self.push_to_gitlab(access_token, repo_identifier.get("project_id"), files, branch, commit_message)
        elif platform == "bitbucket":
            result = self.push_to_bitbucket(access_token, repo_identifier.get("workspace"), repo_identifier.get("repo_slug"), files, branch, commit_message)
        else:
            return {"success": False, "error": f"Plateforme non supportée: {platform}"}
        
        if result.get("success"):
            return {"success": True, "files_count": len(files), "files": [f["path"] for f in files], "push_details": result}
        return {"success": False, "step": "push", "error": result.get("error", "Erreur push")}

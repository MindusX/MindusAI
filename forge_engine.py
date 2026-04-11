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
            url = f"{self.base_url}/models?key={self.api_key}"
            response = requests.get(url, timeout=10)
            
            if response.status_code == 200:
                data = response.json()
                available_models = [m['name'] for m in data.get('models', [])]
                
                # Priorité aux modèles flash
                models_to_try = [
                    'models/gemini-2.0-flash-exp',
                    'models/gemini-2.0-flash',
                    'models/gemini-1.5-flash',
                    'models/gemini-1.5-pro',
                    'models/gemini-pro'
                ]
                
                for model in models_to_try:
                    if model in available_models:
                        self.model_name = model
                        logger.info(f"Modèle trouvé: {model}")
                        return

                # Fallback : prend le premier modèle disponible
                for model in available_models:
                    if 'gemini' in model.lower() and 'embedding' not in model.lower():
                        self.model_name = model
                        logger.info(f"Modèle de fallback: {model}")
                        return
            
            # Fallback ultime
            self.model_name = 'models/gemini-1.5-flash'
            logger.warning("Fallback au modèle par défaut: models/gemini-1.5-flash")
                    
        except Exception as e:
            logger.error(f"Erreur recherche modèles: {str(e)}")
            self.model_name = 'models/gemini-1.5-flash'
    
    def _call_gemini_api(self, prompt: str) -> str:
        """
        Appelle l'API Gemini avec le prompt donné.
        Retourne le texte de la réponse ou une chaîne vide en cas d'erreur.
        """
        # Sécurité : s'assurer que le nom commence par models/
        model_path = self.model_name if self.model_name.startswith('models/') else f"models/{self.model_name}"
        url = f"{self.base_url}/{model_path}:generateContent?key={self.api_key}"
        
        payload = {
            "contents": [{
                "parts": [{"text": prompt}]
            }],
            "generationConfig": {
                "temperature": 0.7,
                "maxOutputTokens": 8192,
                "topP": 0.95
            }
        }
        
        try:
            logger.info(f"Appel API Gemini avec modèle: {model_path}")
            response = requests.post(url, json=payload, timeout=60)
            
            if response.status_code == 200:
                data = response.json()
                
                # Vérifier la structure de la réponse
                if 'candidates' in data and len(data['candidates']) > 0:
                    candidate = data['candidates'][0]
                    if 'content' in candidate and 'parts' in candidate['content']:
                        parts = candidate['content']['parts']
                        if len(parts) > 0 and 'text' in parts[0]:
                            return parts[0]['text']
                
                logger.error(f"Structure de réponse inattendue: {json.dumps(data)[:500]}")
                return ""
            else:
                logger.error(f"Erreur API Gemini: {response.status_code} - {response.text[:500]}")
                return ""
                
        except requests.exceptions.Timeout:
            logger.error("Timeout lors de l'appel API Gemini")
            return ""
        except Exception as e:
            logger.error(f"Erreur lors de l'appel API: {str(e)}")
            return ""

    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """Génère du code via Gemini."""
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
            
            response_text = self._call_gemini_api(full_prompt)
            
            if not response_text:
                return {"error": "Pas de réponse de l'API Gemini", "files": []}
            
            logger.info(f"Réponse reçue de Gemini ({len(response_text)} caractères)")
            logger.debug(f"Début de la réponse: {response_text[:200]}...")
            
            # Nettoyage: enlever les backticks et le texte autour
            # Supprimer les marqueurs de code Markdown
            clean_text = re.sub(r'```json\s*', '', response_text)
            clean_text = re.sub(r'```\s*$', '', clean_text)
            clean_text = re.sub(r'^[^{]*', '', clean_text)  # Supprimer tout avant le premier {
            clean_text = re.sub(r'[^}]*$', '', clean_text)  # Supprimer tout après le dernier }
            clean_text = clean_text.strip()
            
            # Essayer de trouver un JSON valide
            json_match = re.search(r'\{.*\}', clean_text, re.DOTALL)
            
            if json_match:
                json_str = json_match.group()
                try:
                    result = json.loads(json_str)
                    
                    # Vérifier le format
                    if 'files' in result and isinstance(result['files'], list):
                        files_count = len(result['files'])
                        logger.info(f"JSON valide: {files_count} fichier(s) généré(s)")
                        return result
                    else:
                        logger.error(f"Format JSON invalide: {result}")
                        return {"error": "Format JSON invalide - champ 'files' manquant", "files": []}
                        
                except json.JSONDecodeError as e:
                    logger.error(f"Erreur de parsing JSON: {str(e)}")
                    logger.error(f"Chaîne JSON problématique: {json_str[:200]}")
                    return {"error": f"JSON invalide: {str(e)}", "files": []}
            else:
                logger.error("Aucun JSON trouvé dans la réponse")
                logger.error(f"Réponse complète: {response_text[:500]}")
                return {"error": "Aucune réponse JSON valide reçue", "files": []}
            
        except Exception as e:
            logger.error(f"Erreur dans generate_code: {str(e)}")
            return {"error": str(e), "files": []}

    def push_to_github(self, access_token: str, repo_owner: str, repo_name: str, 
                       files: List[Dict], branch: str = "main", commit_message: str = "AI Update") -> Dict[str, Any]:
        """Push vers GitHub via l'API Git Data."""
        try:
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            base_url = f"https://api.github.com/repos/{repo_owner}/{repo_name}"
            
            logger.info(f"Push vers GitHub: {repo_owner}/{repo_name}, branche: {branch}")
            
            # 1. Récupérer la référence de la branche
            ref_res = requests.get(f"{base_url}/git/ref/heads/{branch}", headers=headers)
            
            if ref_res.status_code != 200:
                error_msg = f"Impossible de trouver la branche {branch}: {ref_res.status_code}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            sha_latest_commit = ref_res.json()["object"]["sha"]
            logger.info(f"Dernier commit SHA: {sha_latest_commit}")
            
            # 2. Récupérer l'arbre du dernier commit
            commit_res = requests.get(f"{base_url}/git/commits/{sha_latest_commit}", headers=headers)
            
            if commit_res.status_code != 200:
                error_msg = f"Impossible de récupérer le commit: {commit_res.status_code}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            sha_base_tree = commit_res.json()["tree"]["sha"]
            logger.info(f"Arbre de base SHA: {sha_base_tree}")
            
            # 3. Créer un nouvel arbre avec les fichiers
            tree_data = []
            for f in files:
                tree_data.append({
                    "path": f["path"],
                    "mode": "100644",
                    "type": "blob",
                    "content": f["content"]
                })
            
            new_tree_res = requests.post(
                f"{base_url}/git/trees",
                headers=headers,
                json={"base_tree": sha_base_tree, "tree": tree_data}
            )
            
            if new_tree_res.status_code != 201:
                error_msg = f"Erreur création arbre: {new_tree_res.status_code} - {new_tree_res.text}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            sha_new_tree = new_tree_res.json()["sha"]
            logger.info(f"Nouvel arbre SHA: {sha_new_tree}")
            
            # 4. Créer un nouveau commit
            new_commit_res = requests.post(
                f"{base_url}/git/commits",
                headers=headers,
                json={
                    "message": commit_message,
                    "tree": sha_new_tree,
                    "parents": [sha_latest_commit]
                }
            )
            
            if new_commit_res.status_code != 201:
                error_msg = f"Erreur création commit: {new_commit_res.status_code} - {new_commit_res.text}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            sha_new_commit = new_commit_res.json()["sha"]
            logger.info(f"Nouveau commit SHA: {sha_new_commit}")
            
            # 5. Mettre à jour la référence de la branche
            patch_res = requests.patch(
                f"{base_url}/git/refs/heads/{branch}",
                headers=headers,
                json={"sha": sha_new_commit, "force": False}
            )
            
            if patch_res.status_code == 200:
                logger.info("Push réussi!")
                return {"success": True, "commit_sha": sha_new_commit}
            else:
                error_msg = f"Erreur mise à jour branche: {patch_res.status_code} - {patch_res.text}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"Exception dans push_to_github: {str(e)}")
            return {"success": False, "error": str(e)}

    def execute_forge(self, user_prompt: str, platform: str, access_token: str,
                      repo_identifier: Dict[str, str], project_context: Optional[str] = None,
                      branch: str = "main", commit_message: Optional[str] = None) -> Dict[str, Any]:
        """Lance le cycle complet de génération et de push."""
        
        logger.info(f"Début execution forge: platform={platform}, branch={branch}")
        
        # Si aucun message n'est fourni, on en crée un par défaut
        if not commit_message:
            commit_message = f"🤖 AI Update: {user_prompt[:50]}..."
        
        # 1. Génération du code
        logger.info("Génération du code avec Gemini...")
        gen_result = self.generate_code(user_prompt, project_context)
        
        if "error" in gen_result and gen_result.get("error"):
            logger.error(f"Erreur génération: {gen_result['error']}")
            return {"success": False, "error": gen_result["error"]}
        
        files = gen_result.get("files", [])
        if not files:
            logger.error("Aucun fichier généré")
            return {"success": False, "error": "Aucun fichier n'a été généré par l'IA"}
        
        logger.info(f"{len(files)} fichier(s) généré(s): {[f['path'] for f in files]}")
        
        # 2. Push vers la plateforme
        if platform == "github":
            owner = repo_identifier.get('owner')
            repo = repo_identifier.get('repo')
            
            if not owner or not repo:
                return {"success": False, "error": "Identifiants GitHub manquants (owner/repo)"}
            
            logger.info(f"Push vers GitHub: {owner}/{repo}")
            result = self.push_to_github(
                access_token,
                owner,
                repo,
                files,
                branch,
                commit_message
            )
            
            if result.get("success"):
                return {
                    "success": True,
                    "files": [f["path"] for f in files],
                    "files_count": len(files),
                    "commit_sha": result.get("commit_sha"),
                    "branch": branch,
                    "platform": platform
                }
            else:
                return result
        
        elif platform == "gitlab":
            # TODO: Implémenter GitLab
            return {"success": False, "error": "GitLab pas encore implémenté"}
        
        elif platform == "bitbucket":
            # TODO: Implémenter Bitbucket
            return {"success": False, "error": "Bitbucket pas encore implémenté"}
        
        else:
            return {"success": False, "error": f"Plateforme {platform} non supportée"}

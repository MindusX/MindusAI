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
                    'models/gemini-2.0-flash',
                    'models/gemini-1.5-flash',
                    'models/gemini-pro-latest'
                ]
                
                for model in models_to_try:
                    if model in available_models:
                        self.model_name = model
                        return

                # Fallback : prend le premier modèle flash disponible
                for model in available_models:
                    if 'flash' in model.lower() and 'embedding' not in model.lower():
                        self.model_name = model
                        return
            
            # Fallback ultime
            self.model_name = 'models/gemini-1.5-flash'
                    
        except Exception as e:
            logger.error(f"Erreur recherche modèles: {str(e)}")
            self.model_name = 'models/gemini-1.5-flash'
    
    def _call_gemini_api(self, prompt: str) -> str:
        """
        Appelle l'API Gemini avec le prompt donné.
        """
        # Sécurité : s'assurer que le nom commence par models/
        model_path = self.model_name if self.model_name.startswith('models/') else f"models/{self.model_name}"
        url = f"{self.base_url}/{model_path}:generateContent?key={self.api_key}"
        
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.7,
                "maxOutputTokens": 8192
            }
        }
        
        try:
            response = requests.post(url, json=payload, timeout=60)
            if response.status_code == 200:
                data = response.json()
                return data['candidates'][0]['content']['parts'][0]['text']
            else:
                logger.error(f"Erreur API Gemini: {response.status_code}")
                return ""
        except Exception as e:
            logger.error(f"Erreur lors de l'appel API: {str(e)}")
            return ""

    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """Génère du code via Gemini."""
        try:
            system_prompt = """Tu es un assistant expert. Réponds UNIQUEMENT avec un JSON valide: {"files": [{"path": "nom.py", "content": "code..."}]}"""
            full_prompt = f"{system_prompt}\n\nPrompt: {user_prompt}"
            if project_context:
                full_prompt += f"\nContexte: {project_context}"
            
            response_text = self._call_gemini_api(full_prompt)
            if not response_text:
                return {"error": "Pas de réponse de l'API Gemini", "files": []}
            
            # Nettoyage Markdown
            clean_text = re.sub(r'```json|```', '', response_text).strip()
            json_match = re.search(r'\{.*\}', clean_text, re.DOTALL)
            
            if json_match:
                return json.loads(json_match.group())
            return {"error": "Format JSON invalide", "files": []}
            
        except Exception as e:
            return {"error": str(e), "files": []}

    def push_to_github(self, access_token: str, repo_owner: str, repo_name: str, 
                       files: List[Dict], branch: str = "main", commit_message: str = "AI Update") -> Dict[str, Any]:
        """Push vers GitHub via l'API Git Data."""
        try:
            headers = {"Authorization": f"token {access_token}", "Accept": "application/vnd.github.v3+json"}
            base_url = f"https://api.github.com/repos/{repo_owner}/{repo_name}"
            
            # 1. Get latest commit SHA
            ref_res = requests.get(f"{base_url}/git/ref/heads/{branch}", headers=headers)
            sha_latest_commit = ref_res.json()["object"]["sha"]
            
            # 2. Get tree SHA
            commit_res = requests.get(f"{base_url}/git/commits/{sha_latest_commit}", headers=headers)
            sha_base_tree = commit_res.json()["tree"]["sha"]
            
            # 3. Create tree with new files
            tree_data = []
            for f in files:
                tree_data.append({"path": f["path"], "mode": "100644", "type": "blob", "content": f["content"]})
            
            new_tree_res = requests.post(f"{base_url}/git/trees", headers=headers, 
                                         json={"base_tree": sha_base_tree, "tree": tree_data})
            sha_new_tree = new_tree_res.json()["sha"]
            
            # 4. Create commit
            new_commit_res = requests.post(f"{base_url}/git/commits", headers=headers,
                                           json={"message": commit_message, "tree": sha_new_tree, "parents": [sha_latest_commit]})
            sha_new_commit = new_commit_res.json()["sha"]
            
            # 5. Update reference
            patch_res = requests.patch(f"{base_url}/git/refs/heads/{branch}", headers=headers, json={"sha": sha_new_commit})
            
            return {"success": patch_res.status_code == 200}
        except Exception as e:
            return {"success": False, "error": str(e)}

        def execute_forge(self, user_prompt: str, platform: str, access_token: str,
                      repo_identifier: Dict[str, str], project_context: Optional[str] = None,
                      branch: str = "main", commit_message: Optional[str] = None) -> Dict[str, Any]:
        """Lance le cycle complet de génération et de push."""
        
        # Si aucun message n'est fourni, on en crée un par défaut
        if not commit_message:
            commit_message = f"AI Update: {user_prompt[:30]}..."

        # 1. Génération du code
        gen = self.generate_code(user_prompt, project_context)
        if "error" in gen: 
            return {"success": False, "error": gen["error"]}
        
        files = gen.get("files", [])
        if not files:
            return {"success": False, "error": "Aucun fichier n'a été généré"}

        # 2. Push vers la plateforme
        if platform == "github":
            return self.push_to_github(
                access_token, 
                repo_identifier['owner'], 
                repo_identifier['repo'], 
                files, 
                branch,
                commit_message # On passe maintenant le message ici
            )
        
        return {"success": False, "error": f"Plateforme {platform} non supportée"}

"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Gère l'intégration DeepSeek, la création de fichiers et le push multi-plateforme.
"""

import json
import logging
import requests
import re
import time
from typing import Dict, List, Optional, Any, Tuple
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)


class ForgeEngine:
    """
    Moteur principal pour générer du code via DeepSeek et le pousser vers les plateformes Git.
    """
    
    def __init__(self, api_key: str):
        """
        Initialise le moteur de forge avec la clé API DeepSeek.
        """
        self.api_key = api_key
        self.base_url = "https://api.deepseek.com/v1"
        self.model_name = "deepseek-chat"
        
        # Création d'un client HTTP sans proxy
        self.http_client = httpx.Client(
            timeout=httpx.Timeout(60.0),
            follow_redirects=True,
            proxies=None  # Désactive explicitement les proxies
        )
        
        logger.info(f"ForgeEngine initialisé avec DeepSeek, modèle: {self.model_name}")
    
    def _call_deepseek_api(self, prompt: str, max_retries: int = 3) -> str:
        """
        Appelle l'API DeepSeek avec le prompt donné.
        
        Args:
            prompt: Le prompt à envoyer
            max_retries: Nombre de tentatives en cas d'erreur
        
        Returns:
            Réponse texte de l'API
        """
        messages = [
            {"role": "user", "content": prompt}
        ]
        
        # Construction de la requête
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
                logger.info(f"Appel API DeepSeek avec modèle: {self.model_name}")
                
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
                    if response.status_code == 429:  # Rate limit
                        wait_time = (attempt + 1) * 2
                        logger.info(f"Rate limit atteint, attente de {wait_time} secondes...")
                        time.sleep(wait_time)
                        continue
                    
                    if attempt == max_retries - 1:
                        return ""
                        
            except Exception as e:
                error_msg = str(e)
                logger.error(f"Erreur API DeepSeek (tentative {attempt + 1}/{max_retries}): {error_msg}")
                
                if "rate_limit" in error_msg.lower() or "429" in error_msg:
                    wait_time = (attempt + 1) * 2
                    logger.info(f"Rate limit atteint, attente de {wait_time} secondes...")
                    time.sleep(wait_time)
                    continue
                
                if attempt == max_retries - 1:
                    return ""
        
        return ""

    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """Génère du code via DeepSeek."""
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
                return {"error": "Pas de réponse de l'API DeepSeek", "files": []}
            
            logger.info(f"Réponse reçue de DeepSeek ({len(response_text)} caractères)")
            
            # Nettoyage: enlever les backticks et le texte autour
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
        """Push vers GitHub via l'API Git Data."""
        try:
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            base_url = f"https://api.github.com/repos/{repo_owner}/{repo_name}"
            
            logger.info(f"Push vers GitHub: {repo_owner}/{repo_name}, branche: {branch}")
            
            ref_res = requests.get(f"{base_url}/git/ref/heads/{branch}", headers=headers)
            
            if ref_res.status_code != 200:
                error_msg = f"Impossible de trouver la branche {branch}: {ref_res.status_code}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            sha_latest_commit = ref_res.json()["object"]["sha"]
            logger.info(f"Dernier commit SHA: {sha_latest_commit}")
            
            commit_res = requests.get(f"{base_url}/git/commits/{sha_latest_commit}", headers=headers)
            
            if commit_res.status_code != 200:
                error_msg = f"Impossible de récupérer le commit: {commit_res.status_code}"
                logger.error(error_msg)
                return {"success": False, "error": error_msg}
            
            sha_base_tree = commit_res.json()["tree"]["sha"]
            logger.info(f"Arbre de base SHA: {sha_base_tree}")
            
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
        
        if not commit_message:
            commit_message = f"🤖 AI Update: {user_prompt[:50]}..."
        
        logger.info("Génération du code avec DeepSeek...")
        gen_result = self.generate_code(user_prompt, project_context)
        
        if "error" in gen_result and gen_result.get("error"):
            logger.error(f"Erreur génération: {gen_result['error']}")
            return {"success": False, "error": gen_result["error"]}
        
        files = gen_result.get("files", [])
        if not files:
            logger.error("Aucun fichier généré")
            return {"success": False, "error": "Aucun fichier n'a été généré par l'IA"}
        
        logger.info(f"{len(files)} fichier(s) généré(s): {[f['path'] for f in files]}")
        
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
                    "platform": platform,
                    "provider": "deepseek"
                }
            else:
                return result
        
        elif platform == "gitlab":
            return {"success": False, "error": "GitLab pas encore implémenté"}
        
        elif platform == "bitbucket":
            return {"success": False, "error": "Bitbucket pas encore implémenté"}
        
        else:
            return {"success": False, "error": f"Plateforme {platform} non supportée"}

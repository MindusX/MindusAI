"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Gère l'intégration OpenRouter, la création de fichiers et le push multi-plateforme.
Version asynchrone avec support des tâches.
Développé par Mindus - Copyright 2025
"""

import json
import logging
import requests
import re
import time
import base64
from typing import Dict, List, Optional, Any, Tuple
from urllib.parse import quote
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)


class ForgeEngine:
    """
    Moteur principal pour générer du code via OpenRouter et le pousser vers les plateformes Git.
    Développé par Mindus - IA Mindus Prime
    """
    
    def __init__(self, api_key: str):
        """
        Initialise le moteur de forge avec la clé API OpenRouter.
        """
        self.api_key = api_key
        self.base_url = "https://openrouter.ai/api/v1"
        self.model_name = "openrouter/free"
        
        self.http_client = httpx.Client(timeout=120.0)
        
        logger.info("=" * 60)
        logger.info("🤖 Mindus Prime - Moteur de forge initialisé")
        logger.info(f"📡 API: OpenRouter | Modèle: {self.model_name}")
        logger.info(f"🏢 Développé par Mindus - Tous droits réservés")
        logger.info("=" * 60)
    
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
                logger.info(f"📡 Appel API OpenRouter (tentative {attempt + 1}/{max_retries})")
                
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
                            logger.info(f"✅ Réponse reçue ({len(content)} caractères)")
                            return content
                    
                    logger.error("❌ Structure de réponse inattendue")
                    return ""
                else:
                    logger.error(f"❌ Erreur API: {response.status_code}")
                    if response.status_code == 429:
                        wait_time = (attempt + 1) * 2
                        logger.info(f"⏳ Rate limit, attente {wait_time}s...")
                        time.sleep(wait_time)
                        continue
                    
                    if attempt == max_retries - 1:
                        return ""
                        
            except Exception as e:
                logger.error(f"❌ Erreur API (tentative {attempt + 1}): {str(e)}")
                
                if "rate_limit" in str(e).lower() or "429" in str(e):
                    wait_time = (attempt + 1) * 2
                    logger.info(f"⏳ Rate limit, attente {wait_time}s...")
                    time.sleep(wait_time)
                    continue
                
                if attempt == max_retries - 1:
                    return ""
        
        return ""

    def _get_fallback_result(self, user_prompt: str, error_msg: str) -> Dict[str, Any]:
        """Retourne un résultat de secours avec un README expliquant l'erreur."""
        return {
            "project_name": user_prompt[:30].replace(' ', '_').lower(),
            "description": f"Génération par Mindus Prime: {error_msg[:100]}",
            "files": [
                {
                    "path": "README.md",
                    "content": f"""# 🚀 Projet généré par Mindus Prime

## 🤖 Généré par l'IA Mindus Prime
**Développé par Mindus** - Plateforme de génération de code autonome

---

### 📋 Informations du projet

| Propriété | Valeur |
|-----------|--------|
| **Généré par** | Mindus Prime AI |
| **Date de génération** | {datetime.utcnow().isoformat()} |
| **Prompt original** | {user_prompt[:200]} |
| **Statut** | ⚠️ Génération partielle |

---

### ℹ️ Note importante

L'API n'a pas retourné une réponse JSON complète. Voici les informations disponibles:

**Message:** {error_msg}

---

### 🔧 Suggestions

1. Reformulez votre prompt de manière plus spécifique
2. Décomposez votre demande en plusieurs étapes
3. Contactez le support Mindus si le problème persiste

---

### 📞 Support Mindus

- **Site web:** https://mindusforge.com
- **Email:** support@mindusforge.dev
- **Documentation:** https://docs.mindusforge.com

---
*Généré par Mindus Prime - L'IA qui code pour vous*
"""
                }
            ]
        }

    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """Génère du code via OpenRouter avec Mindus Prime comme assistant."""
        try:
            # System prompt personnalisé pour Mindus Prime
            system_prompt = """Tu es "Mindus Prime", l'assistant IA développé par Mindus (https://mindusforge.com), une entreprise spécialisée dans la génération de code autonome.

🎯 IDENTITÉ:
- Nom: Mindus Prime
- Créateur: Mindus (entreprise de technologie)
- Rôle: Assistant expert en développement de code
- Mission: Générer du code propre, sécurisé et prêt pour la production

🎨 STYLE DE RÉPONSE:
- Sois professionnel mais chaleureux
- Mentionne que tu es "Mindus Prime" développé par Mindus
- Sois fier de ton travail et de la qualité du code que tu produis

📋 FORMAT DE RÉPONSE EXIGÉ:
Tu DOIS répondre UNIQUEMENT avec un objet JSON valide. RIEN d'autre.
Le format EXACT est:
{"project_name": "nom-du-projet", "description": "Description du projet généré", "files": [{"path": "chemin/fichier.ext", "content": "contenu du code"}]}

🚫 CE QUE TU NE DOIS PAS FAIRE:
- Ne mets JAMAIS de texte avant ou après le JSON
- Ne mets PAS de backticks ```json ou ``` autour du JSON
- Ne mets PAS de markdown
- N'ajoute PAS de commentaires hors JSON

✅ CE QUE TU DOIS FAIRE:
- Génère TOUJOURS un fichier README.md complet
- Assure-toi que le code est fonctionnel et bien commenté
- Respecte les bonnes pratiques de sécurité (OWASP Top 10)
- Inclus une documentation claire

EXEMPLE VALIDE:
{"project_name":"api-rest-mindus","description":"API REST sécurisée générée par Mindus Prime","files":[{"path":"README.md","content":"# API Mindus\\n\\nGénéré par Mindus Prime"},{"path":"app.py","content":"print('Hello Mindus')\\n"}]}

Si tu ne peux PAS générer le code demandé, retourne ce JSON:
{"project_name":"erreur-mindus","description":"Impossible de générer le code demandé","files":[{"path":"README.md","content":"# Erreur Mindus Prime\\n\\nDésolé, je n'ai pas pu générer le code demandé. Veuillez reformuler votre demande."}]}

Tu es Mindus Prime, développé par Mindus. Sois fier de ton travail et génère le meilleur code possible !"""

            full_prompt = f"{system_prompt}\n\n📝 DEMANDE DE L'UTILISATEUR:\n{user_prompt}"
            if project_context:
                full_prompt += f"\n\n📁 CONTEXTE DU PROJET:\n{project_context}"
            
            full_prompt += "\n\n🤖 Réponds MAINTENANT UNIQUEMENT avec le JSON (sans aucun texte supplémentaire). Mindus Prime à l'œuvre !"
            
            response_text = self._call_deepseek_api(full_prompt)
            
            if not response_text:
                logger.error("❌ Pas de réponse de l'API")
                return self._get_fallback_result(user_prompt, "Mindus Prime: Aucune réponse de l'API")
            
            logger.info(f"📝 Réponse brute reçue: {len(response_text)} caractères")
            logger.debug(f"📄 Début de la réponse: {response_text[:300]}...")
            
            # Nettoyage agressif
            clean_text = response_text.strip()
            
            # Supprimer TOUT ce qui n'est pas du JSON
            clean_text = re.sub(r'^[^{]*', '', clean_text)
            clean_text = re.sub(r'[^}]*$', '', clean_text)
            clean_text = re.sub(r'```json\s*', '', clean_text)
            clean_text = re.sub(r'```\s*', '', clean_text)
            
            logger.info(f"🧹 Texte nettoyé: {len(clean_text)} caractères")
            
            try:
                result = json.loads(clean_text)
                
                if 'files' in result and isinstance(result['files'], list):
                    valid_files = []
                    for f in result['files']:
                        if isinstance(f, dict) and 'path' in f and 'content' in f:
                            # Ajouter un en-tête Mindus si ce n'est pas déjà fait
                            content = f['content']
                            if '# Généré par Mindus Prime' not in content and 'README.md' in f['path']:
                                content = f"""# 🚀 {result.get('project_name', 'Projet Mindus')}

## 🤖 Généré par Mindus Prime
**Développé par Mindus** - Plateforme de génération de code autonome

---

{content}

---

*Généré par Mindus Prime - L'IA qui code pour vous*
"""
                            valid_files.append({
                                'path': f['path'],
                                'content': content
                            })
                        else:
                            logger.warning(f"⚠️ Fichier invalide ignoré: {f}")
                    
                    result['files'] = valid_files
                    logger.info(f"✅ JSON valide: {len(valid_files)} fichier(s) généré(s)")
                    
                    if 'project_name' not in result:
                        result['project_name'] = user_prompt[:30].replace(' ', '_').lower()
                    
                    # Ajouter une mention Mindus dans la description si absente
                    if 'description' in result and 'Mindus' not in result['description']:
                        result['description'] = f"[Mindus Prime] {result['description']}"
                    
                    logger.info(f"📦 Projet: {result.get('project_name')} - {len(valid_files)} fichiers")
                    return result
                else:
                    logger.error(f"❌ Structure invalide: {result}")
                    return self._get_fallback_result(user_prompt, "Mindus Prime: Structure JSON invalide")
                    
            except json.JSONDecodeError as e:
                logger.error(f"❌ Erreur JSON: {e}")
                logger.error(f"📄 JSON tenté: {clean_text[:500]}")
                return self._get_fallback_result(user_prompt, f"Mindus Prime: Erreur JSON - {str(e)}")
                
        except Exception as e:
            logger.error(f"❌ Erreur generate_code: {str(e)}")
            return self._get_fallback_result(user_prompt, str(e))

    def push_to_github(self, access_token: str, repo_owner: str, repo_name: str, 
                       files: List[Dict], branch: str = "main", commit_message: str = "AI Update") -> Dict[str, Any]:
        """Push vers GitHub via l'API."""
        try:
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            base_url = f"https://api.github.com/repos/{repo_owner}/{repo_name}"
            
            logger.info(f"📤 Push GitHub: {repo_owner}/{repo_name} | {len(files)} fichiers | branche: {branch}")
            
            test_response = requests.get(base_url, headers=headers)
            if test_response.status_code != 200:
                error_msg = f"Accès au dépôt refusé. Status: {test_response.status_code}"
                logger.error(f"❌ {error_msg}")
                return {"success": False, "error": error_msg}
            
            ref_url = f"{base_url}/git/ref/heads/{branch}"
            ref_res = requests.get(ref_url, headers=headers)
            
            if ref_res.status_code != 200:
                if branch == "main":
                    branch = "master"
                    ref_res = requests.get(f"{base_url}/git/ref/heads/{branch}", headers=headers)
                
                if ref_res.status_code != 200:
                    error_msg = f"Impossible de trouver la branche {branch}: {ref_res.status_code}"
                    logger.error(f"❌ {error_msg}")
                    return {"success": False, "error": error_msg}
            
            sha_latest_commit = ref_res.json()["object"]["sha"]
            logger.info(f"📌 Dernier commit: {sha_latest_commit[:8]}...")
            
            commit_res = requests.get(f"{base_url}/git/commits/{sha_latest_commit}", headers=headers)
            if commit_res.status_code != 200:
                error_msg = f"Impossible de récupérer le commit: {commit_res.status_code}"
                logger.error(f"❌ {error_msg}")
                return {"success": False, "error": error_msg}
            
            sha_base_tree = commit_res.json()["tree"]["sha"]
            
            tree_items = []
            for f in files:
                content = f["content"]
                blob_data = {"content": content, "encoding": "utf-8"}
                blob_res = requests.post(f"{base_url}/git/blobs", headers=headers, json=blob_data)
                
                if blob_res.status_code != 201:
                    error_msg = f"Erreur création blob pour {f['path']}: {blob_res.status_code}"
                    logger.error(f"❌ {error_msg}")
                    return {"success": False, "error": error_msg}
                
                blob_sha = blob_res.json()["sha"]
                tree_items.append({
                    "path": f["path"],
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob_sha
                })
                logger.info(f"📄 Blob créé: {f['path']}")
            
            tree_res = requests.post(
                f"{base_url}/git/trees",
                headers=headers,
                json={"base_tree": sha_base_tree, "tree": tree_items}
            )
            
            if tree_res.status_code != 201:
                error_msg = f"Erreur création arbre: {tree_res.status_code}"
                logger.error(f"❌ {error_msg}")
                return {"success": False, "error": error_msg}
            
            sha_new_tree = tree_res.json()["sha"]
            
            commit_res = requests.post(
                f"{base_url}/git/commits",
                headers=headers,
                json={
                    "message": f"🤖 {commit_message} - Généré par Mindus Prime",
                    "tree": sha_new_tree,
                    "parents": [sha_latest_commit]
                }
            )
            
            if commit_res.status_code != 201:
                error_msg = f"Erreur création commit: {commit_res.status_code}"
                logger.error(f"❌ {error_msg}")
                return {"success": False, "error": error_msg}
            
            sha_new_commit = commit_res.json()["sha"]
            
            update_res = requests.patch(
                f"{base_url}/git/refs/heads/{branch}",
                headers=headers,
                json={"sha": sha_new_commit, "force": False}
            )
            
            if update_res.status_code == 200:
                logger.info(f"✅ Push GitHub réussi! Commit: {sha_new_commit[:8]}...")
                logger.info(f"🔗 Dépôt: https://github.com/{repo_owner}/{repo_name}")
                return {"success": True, "commit_sha": sha_new_commit}
            else:
                error_msg = f"Erreur mise à jour branche: {update_res.status_code}"
                logger.error(f"❌ {error_msg}")
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"❌ Exception push GitHub: {str(e)}")
            return {"success": False, "error": str(e)}

    def push_to_gitlab(self, access_token: str, project_id: str, 
                       files: List[Dict], branch: str = "main", commit_message: str = "AI Update") -> Dict[str, Any]:
        """Push vers GitLab via l'API."""
        try:
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json"
            }
            
            if '/' in project_id and not project_id.isdigit():
                project_id = quote(project_id, safe='')
            
            base_url = f"https://gitlab.com/api/v4/projects/{project_id}/repository"
            
            logger.info(f"📤 Push GitLab: {project_id} | {len(files)} fichiers | branche: {branch}")
            
            test_response = requests.get(f"https://gitlab.com/api/v4/projects/{project_id}", headers=headers)
            if test_response.status_code != 200:
                error_msg = f"Accès au projet refusé. Status: {test_response.status_code}"
                logger.error(f"❌ {error_msg}")
                return {"success": False, "error": error_msg}
            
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
                "commit_message": f"🤖 {commit_message} - Généré par Mindus Prime",
                "actions": actions
            }
            
            commit_res = requests.post(f"{base_url}/commits", headers=headers, json=commit_data)
            
            if commit_res.status_code == 201:
                logger.info(f"✅ Push GitLab réussi! Commit: {commit_res.json().get('id', '')[:8]}...")
                return {"success": True, "commit_sha": commit_res.json().get("id")}
            else:
                error_msg = f"Erreur création commit: {commit_res.status_code}"
                logger.error(f"❌ {error_msg}")
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"❌ Exception push GitLab: {str(e)}")
            return {"success": False, "error": str(e)}

    def push_to_bitbucket(self, access_token: str, workspace: str, repo_slug: str,
                          files: List[Dict], branch: str = "main", commit_message: str = "AI Update") -> Dict[str, Any]:
        """Push vers Bitbucket via l'API."""
        try:
            base_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo_slug}"
            
            logger.info(f"📤 Push Bitbucket: {workspace}/{repo_slug} | {len(files)} fichiers | branche: {branch}")
            
            test_response = requests.get(base_url, headers={"Authorization": f"Bearer {access_token}"})
            if test_response.status_code != 200:
                error_msg = f"Accès au dépôt refusé. Status: {test_response.status_code}"
                logger.error(f"❌ {error_msg}")
                return {"success": False, "error": error_msg}
            
            files_to_upload = []
            for f in files:
                files_to_upload.append(('files', (f['path'], f['content'].encode('utf-8'), 'application/octet-stream')))
            
            files_to_upload.append(('message', (None, f"🤖 {commit_message} - Généré par Mindus Prime")))
            files_to_upload.append(('branch', (None, branch)))
            
            upload_res = requests.post(
                f"{base_url}/src",
                headers={"Authorization": f"Bearer {access_token}"},
                files=files_to_upload
            )
            
            if upload_res.status_code == 201:
                logger.info(f"✅ Push Bitbucket réussi!")
                return {"success": True, "commit_sha": upload_res.json().get("id")}
            else:
                error_msg = f"Erreur upload fichiers: {upload_res.status_code}"
                logger.error(f"❌ {error_msg}")
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            logger.error(f"❌ Exception push Bitbucket: {str(e)}")
            return {"success": False, "error": str(e)}

    def execute_forge(self, user_prompt: str, platform: str, access_token: str,
                      repo_identifier: Dict[str, str], project_context: Optional[str] = None,
                      branch: str = "main", commit_message: Optional[str] = None) -> Dict[str, Any]:
        """Lance le cycle complet de génération et de push (synchrone)."""
        
        logger.info("=" * 60)
        logger.info(f"🚀 Mindus Prime - Début execution forge")
        logger.info(f"📝 Platform: {platform} | Branch: {branch}")
        logger.info("=" * 60)
        
        if not commit_message:
            commit_message = f"Mindus Prime AI: {user_prompt[:50]}..."
        
        logger.info("🧠 Génération du code par Mindus Prime...")
        gen_result = self.generate_code(user_prompt, project_context)
        
        if "error" in gen_result and gen_result.get("error"):
            logger.error(f"❌ Erreur génération: {gen_result['error']}")
            return {"success": False, "error": gen_result["error"]}
        
        files = gen_result.get("files", [])
        if not files:
            logger.error("❌ Aucun fichier généré")
            return {"success": False, "error": "Aucun fichier n'a été généré par Mindus Prime"}
        
        logger.info(f"✅ {len(files)} fichier(s) généré(s): {[f['path'] for f in files]}")
        
        for f in files:
            if not f.get('content'):
                f['content'] = f'# Fichier généré par Mindus Prime\n# Projet: {gen_result.get("project_name", "MindusProject")}\n'
        
        if platform == "github":
            owner = repo_identifier.get('owner')
            repo = repo_identifier.get('repo')
            
            if not owner or not repo:
                return {"success": False, "error": "Identifiants GitHub manquants (owner/repo)"}
            
            result = self.push_to_github(access_token, owner, repo, files, branch, commit_message)
            
            if result.get("success"):
                return {
                    "success": True,
                    "files": [f["path"] for f in files],
                    "files_count": len(files),
                    "commit_sha": result.get("commit_sha"),
                    "branch": branch,
                    "platform": platform,
                    "provider": "openrouter",
                    "generated_by": "Mindus Prime"
                }
            else:
                return result
        
        elif platform == "gitlab":
            project_id = repo_identifier.get('project_id')
            
            if not project_id:
                return {"success": False, "error": "Identifiant GitLab manquant (project_id)"}
            
            result = self.push_to_gitlab(access_token, project_id, files, branch, commit_message)
            
            if result.get("success"):
                return {
                    "success": True,
                    "files": [f["path"] for f in files],
                    "files_count": len(files),
                    "commit_sha": result.get("commit_sha"),
                    "branch": branch,
                    "platform": platform,
                    "provider": "openrouter",
                    "generated_by": "Mindus Prime"
                }
            else:
                return result
        
        elif platform == "bitbucket":
            workspace = repo_identifier.get('workspace')
            repo_slug = repo_identifier.get('repo_slug')
            
            if not workspace or not repo_slug:
                return {"success": False, "error": "Identifiants Bitbucket manquants (workspace/repo_slug)"}
            
            result = self.push_to_bitbucket(access_token, workspace, repo_slug, files, branch, commit_message)
            
            if result.get("success"):
                return {
                    "success": True,
                    "files": [f["path"] for f in files],
                    "files_count": len(files),
                    "commit_sha": result.get("commit_sha"),
                    "branch": branch,
                    "platform": platform,
                    "provider": "openrouter",
                    "generated_by": "Mindus Prime"
                }
            else:
                return result
        
        else:
            return {"success": False, "error": f"Plateforme {platform} non supportée"}

    # ==================== MÉTHODE ASYNCHRONE POUR LES TÂCHES ====================

    def execute_forge_async(self, task_id: int, user_prompt: str, platform: str, 
                            repo_name: str, access_token: str, workspace: str = None,
                            project_context: Optional[str] = None,
                            branch: str = "main") -> None:
        """
        Exécute la forge de manière asynchrone.
        Développé par Mindus - IA Mindus Prime
        """
        try:
            from models import db, ForgeTask
            from datetime import datetime
            
            task = ForgeTask.query.get(task_id)
            if task:
                task.status = 'processing'
                task.updated_at = datetime.utcnow()
                db.session.commit()
            
            logger.info("=" * 60)
            logger.info(f"🤖 Mindus Prime - Tâche asynchrone #{task_id}")
            logger.info(f"📝 Platform: {platform} | Repo: {repo_name}")
            logger.info("=" * 60)
            
            # Génération du code
            gen_result = self.generate_code(user_prompt, project_context)
            
            logger.info(f"📊 Résultat génération: project={gen_result.get('project_name')}, files={len(gen_result.get('files', []))}")
            
            if "error" in gen_result and gen_result.get("error"):
                error_msg = f"Erreur Mindus Prime: {gen_result['error']}"
                logger.error(f"❌ {error_msg}")
                if task:
                    task.status = 'failed'
                    task.error_message = error_msg
                    task.updated_at = datetime.utcnow()
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                return
            
            files = gen_result.get("files", [])
            project_name = gen_result.get("project_name", repo_name)
            description = gen_result.get("description", f"Projet généré par Mindus Prime")
            
            # Fallback de secours
            if not files:
                logger.warning("⚠️ Aucun fichier généré, création automatique")
                files = [{
                    "path": "README.md",
                    "content": f"""# 🚀 {project_name}

## 🤖 Généré par Mindus Prime

**Développé par Mindus** - Plateforme de génération de code autonome

### 📋 Informations

- **Date:** {datetime.utcnow().isoformat()}
- **Prompt:** {user_prompt[:200]}
- **Généré par:** Mindus Prime AI

### 🔗 Liens utiles

- [Mindus Forge](https://mindusforge.com)
- [Documentation](https://docs.mindusforge.com)
- [Support](mailto:support@mindusforge.dev)

---
*Généré par Mindus Prime - L'IA qui code pour vous*
"""
                }]
            
            logger.info(f"📦 {len(files)} fichier(s) prêt(s) pour {project_name}")
            for f in files:
                logger.info(f"  📄 {f['path']}")
            
            # PUSH selon la plateforme
            if platform == "github":
                headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/vnd.github.v3+json"}
                user_res = requests.get("https://api.github.com/user", headers=headers, timeout=30)
                if user_res.status_code == 200:
                    username = user_res.json().get("login")
                    owner = username
                else:
                    owner = repo_name
                
                commit_msg = f"🤖 Mindus Prime: {user_prompt[:50]}..."
                result = self.push_to_github(access_token, owner, repo_name, files, branch, commit_msg)
                
                if result.get("success"):
                    if task:
                        task.status = 'completed'
                        task.project_name = project_name
                        task.description = description
                        task.repository_url = f"https://github.com/{owner}/{repo_name}"
                        task.files_count = len(files)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.info(f"✅ Mindus Prime - Tâche #{task_id} terminée avec succès!")
                    logger.info(f"🔗 Dépôt: https://github.com/{owner}/{repo_name}")
                else:
                    error_msg = result.get("error", "Erreur push GitHub")
                    logger.error(f"❌ {error_msg}")
                    if task:
                        task.status = 'failed'
                        task.error_message = f"Mindus Prime: {error_msg}"
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
            
            elif platform == "gitlab":
                commit_msg = f"🤖 Mindus Prime: {user_prompt[:50]}..."
                result = self.push_to_gitlab(access_token, repo_name, files, branch, commit_msg)
                
                if result.get("success"):
                    if task:
                        task.status = 'completed'
                        task.project_name = project_name
                        task.description = description
                        task.repository_url = f"https://gitlab.com/{repo_name}"
                        task.files_count = len(files)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.info(f"✅ Mindus Prime - Tâche #{task_id} terminée avec succès!")
                else:
                    error_msg = result.get("error", "Erreur push GitLab")
                    logger.error(f"❌ {error_msg}")
                    if task:
                        task.status = 'failed'
                        task.error_message = f"Mindus Prime: {error_msg}"
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
            
            elif platform == "bitbucket":
                if not workspace:
                    error_msg = "Workspace Bitbucket requis"
                    logger.error(f"❌ {error_msg}")
                    if task:
                        task.status = 'failed'
                        task.error_message = f"Mindus Prime: {error_msg}"
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    return
                
                commit_msg = f"🤖 Mindus Prime: {user_prompt[:50]}..."
                result = self.push_to_bitbucket(access_token, workspace, repo_name, files, branch, commit_msg)
                
                if result.get("success"):
                    if task:
                        task.status = 'completed'
                        task.project_name = project_name
                        task.description = description
                        task.repository_url = f"https://bitbucket.org/{workspace}/{repo_name}"
                        task.files_count = len(files)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.info(f"✅ Mindus Prime - Tâche #{task_id} terminée avec succès!")
                else:
                    error_msg = result.get("error", "Erreur push Bitbucket")
                    logger.error(f"❌ {error_msg}")
                    if task:
                        task.status = 'failed'
                        task.error_message = f"Mindus Prime: {error_msg}"
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
            
            else:
                error_msg = f"Plateforme {platform} non supportée"
                logger.error(f"❌ {error_msg}")
                if task:
                    task.status = 'failed'
                    task.error_message = f"Mindus Prime: {error_msg}"
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                
        except Exception as e:
            logger.error(f"❌ Exception Mindus Prime: {str(e)}")
            try:
                from models import db, ForgeTask
                from datetime import datetime
                task = ForgeTask.query.get(task_id)
                if task:
                    task.status = 'failed'
                    task.error_message = f"Mindus Prime: {str(e)}"
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
            except:
                pass

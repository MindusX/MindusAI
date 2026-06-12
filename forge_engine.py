"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Version robuste, optimisée pour le traitement en RAM (Zero-Storage).
CORRECTION MAJEURE: Utilisation de la table user_personal_tokens pour les PAT.
AVEC DÉDUCTION DES CRÉDITS À CHAQUE GÉNÉRATION.
CORRECTION GITLAB: Gestion correcte de la création de dépôt + push en deux étapes.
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
        
        # Token PAT global (admin uniquement - utilisé en dernier recours)
        self.global_pat_token = os.environ.get('GITHUB_PAT_TOKEN', None)
        
        logger.info("ForgeEngine initialise avec succes.")
        if self.global_pat_token:
            masked_token = self.global_pat_token[:10] + "..." if len(self.global_pat_token) > 10 else "***"
            logger.info(f"📦 Token GitHub PAT global charge (admin only): {masked_token}")
        else:
            logger.info("ℹ️ Aucun token PAT global - les utilisateurs utiliseront leur PAT ou OAuth")
    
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
                                logger.warning(f"⚠️ Nom generique detecte: {path}")
                            
                            valid_files.append({
                                "path": path,
                                "content": content
                            })
                    
                    if valid_files:
                        result['files'] = valid_files
                        
                        if 'project_name' not in result:
                            result['project_name'] = "mindus_project"
                        
                        logger.info(f"✅ Generation terminee: {len(result['files'])} fichiers crees")
                        if generic_names_count > 0:
                            logger.warning(f"   ⚠️ Attention: {generic_names_count} fichier(s) avec nom generique detecte(s)")
                        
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

    def push_to_github(self, token: str, owner: str, repo: str, files: List[Dict], 
                       branch: str = "main", msg: str = "AI Update",
                       user_pat_token: str = None) -> Dict:
        """
        Push vers GitHub avec priorite au PAT personnel de l'utilisateur.
        
        Ordre de priorite:
        1. PAT personnel de l'utilisateur (depuis table user_personal_tokens)
        2. Token OAuth de l'utilisateur (si pas de PAT)
        3. PAT global admin (dernier recours)
        """
        try:
            # ============================================================
            # PRIORITE 1: PAT personnel de l'utilisateur
            # ============================================================
            if user_pat_token:
                effective_token = user_pat_token
                token_type = "USER_PAT"
                logger.info(f"✅ Push GitHub avec PAT personnel de l'utilisateur")
            # ============================================================
            # PRIORITE 2: Token OAuth de l'utilisateur
            # ============================================================
            elif token:
                effective_token = token
                token_type = "USER_OAUTH"
                logger.info(f"⚠️ Push GitHub avec token OAuth utilisateur (scopes limites)")
            # ============================================================
            # PRIORITE 3: PAT global admin (dernier recours)
            # ============================================================
            elif self.global_pat_token:
                effective_token = self.global_pat_token
                token_type = "GLOBAL_PAT"
                logger.warning(f"⚠️ Push GitHub avec PAT global (mode degradation)")
            else:
                return {
                    "success": False, 
                    "error": "Aucun token valide. Ajoutez un Personal Access Token dans Parametres > Clés API, ou reconnectez-vous."
                }
            
            logger.info(f"📤 Push GitHub avec token type: {token_type}")
            
            headers = {
                "Authorization": f"token {effective_token}", 
                "Accept": "application/vnd.github.v3+json",
                "Content-Type": "application/json"
            }
            
            # Verifier d'abord l'identite de l'utilisateur avec le token utilise
            user_check = requests.get("https://api.github.com/user", headers=headers, timeout=10)
            if user_check.status_code != 200:
                logger.error(f"Impossible de verifier l'utilisateur GitHub: {user_check.status_code}")
                if token_type == "USER_OAUTH":
                    return {
                        "success": False,
                        "error": "Token OAuth invalide ou expiré. Veuillez vous reconnecter."
                    }
                elif token_type == "USER_PAT":
                    return {
                        "success": False,
                        "error": "Token PAT invalide. Verifiez qu'il a le scope 'repo' et qu'il n'a pas expiré."
                    }
                else:
                    return {
                        "success": False,
                        "error": f"Token invalide (code {user_check.status_code})."
                    }
            
            user_data = user_check.json()
            actual_owner = user_data.get('login')
            
            # Si le proprietaire fourni est different, on utilise celui authentifie
            if owner != actual_owner:
                logger.info(f"Correction du proprietaire: {owner} -> {actual_owner}")
                owner = actual_owner
            
            base = f"https://api.github.com/repos/{owner}/{repo}"
            logger.info(f"📁 Destination: {base}")
            
            logger.info(f"📄 Fichiers a pousser ({len(files)}):")
            for f in files:
                logger.info(f"   {f['path']}")
            
            # 1. Verifier/Creer le depot
            check_repo = requests.get(base, headers=headers, timeout=10)
            if check_repo.status_code == 404:
                logger.info(f"Depot {owner}/{repo} non trouve, tentative de creation...")
                create_url = "https://api.github.com/user/repos"
                repo_data = {
                    "name": repo, 
                    "private": True, 
                    "description": f"Genere par Mindus Forge: {msg[:50]}"
                }
                create_res = requests.post(create_url, json=repo_data, headers=headers, timeout=15)
                if create_res.status_code == 201:
                    logger.info(f"✅ Depot {repo} cree avec succes par {owner}")
                elif create_res.status_code == 422:
                    logger.warning(f"Creation impossible (422): {create_res.text}")
                    alt_url = f"https://api.github.com/repos/{actual_owner}/{repo}"
                    alt_check = requests.get(alt_url, headers=headers, timeout=10)
                    if alt_check.status_code == 200:
                        owner = actual_owner
                        base = alt_url
                        logger.info(f"Depot trouve sous {owner}/{repo}")
                    else:
                        return {"success": False, "error": f"Creation de depot impossible: {create_res.text}"}
                else:
                    return {"success": False, "error": f"Creation de depot impossible: {create_res.text}"}
            elif check_repo.status_code == 403:
                return {"success": False, "error": f"Permission refusee pour acceder au depot {owner}/{repo}. Votre token a-t-il le scope 'repo' ?"}
            
            # 2. Recuperation du dernier commit
            ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers, timeout=10)
            if ref_res.status_code != 200 and branch == "main":
                branch = "master"
                ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers, timeout=10)
            
            # Initialisation si depot vide
            if ref_res.status_code != 200:
                logger.info(f"Branche {branch} inexistante, initialisation du depot...")
                init_file_url = f"{base}/contents/README.md"
                init_data = {
                    "message": "Initial commit from Mindus Forge",
                    "content": base64.b64encode(b"# Init").decode('utf-8'),
                    "branch": branch
                }
                init_res = requests.put(init_file_url, json=init_data, headers=headers, timeout=15)
                if init_res.status_code not in [200, 201]:
                    return {"success": False, "error": f"Impossible d'initialiser le depot: {init_res.text}"}
                
                ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers, timeout=10)
                if ref_res.status_code != 200:
                    return {"success": False, "error": "Impossible de recuperer la reference apres initialisation"}

            sha = ref_res.json()["object"]["sha"]
            
            # 3. Recuperation de l'arbre de base
            commit_res = requests.get(f"{base}/git/commits/{sha}", headers=headers, timeout=10)
            base_tree = commit_res.json()["tree"]["sha"] if commit_res.status_code == 200 else None
            
            # 4. Creation des Blobs
            tree = []
            for f in files:
                blob_payload = {"content": f["content"], "encoding": "utf-8"}
                blob = requests.post(f"{base}/git/blobs", headers=headers, json=blob_payload, timeout=30)
                if blob.status_code != 201:
                    if blob.status_code == 403:
                        error_detail = "Permission refusee pour creer un blob. Verifiez que votre token a le scope 'repo' complet."
                        logger.error(f"Permission denied: {blob.text}")
                        return {"success": False, "error": error_detail}
                    return {"success": False, "error": f"Erreur de creation de blob pour {f['path']}: {blob.text}"}
                tree.append({"path": f["path"], "mode": "100644", "type": "blob", "sha": blob.json()["sha"]})
            
            # 5. Creation de l'arbre Git
            tree_payload = {"tree": tree}
            if base_tree:
                tree_payload["base_tree"] = base_tree
            tree_res = requests.post(f"{base}/git/trees", headers=headers, json=tree_payload, timeout=15)
            if tree_res.status_code != 201:
                return {"success": False, "error": f"Erreur lors de la construction de l'arbre Git: {tree_res.text}"}
            
            # 6. Creation du commit
            commit_payload = {"message": msg, "tree": tree_res.json()["sha"], "parents": [sha]}
            commit_final_res = requests.post(f"{base}/git/commits", headers=headers, json=commit_payload, timeout=15)
            if commit_final_res.status_code != 201:
                return {"success": False, "error": f"Erreur lors de l'enregistrement du commit: {commit_final_res.text}"}
            
            # 7. Mise a jour de la branche
            update = requests.patch(
                f"{base}/git/refs/heads/{branch}", 
                headers=headers, 
                json={"sha": commit_final_res.json()["sha"], "force": False},
                timeout=15
            )
            if update.status_code == 200:
                logger.info(f"✅ Push GitHub reussi: {len(files)} fichiers vers {owner}/{repo}:{branch}")
                return {"success": True, "commit_sha": commit_final_res.json()["sha"]}
            return {"success": False, "error": f"Echec de la mise a jour de la branche: {update.text}"}
            
        except requests.Timeout:
            logger.error(f"Timeout dans push_to_github")
            return {"success": False, "error": "Timeout - GitHub API ne repond pas"}
        except Exception as e:
            logger.error(f"Exception dans push_to_github: {str(e)}")
            return {"success": False, "error": str(e)}

    def push_to_gitlab(self, token: str, project_id: str, files: List[Dict], 
                      branch: str = "main", msg: str = "AI Update",
                      user_pat_token: str = None) -> Dict:
        """
        Push vers GitLab avec priorite au PAT utilisateur.
        CORRECTION MAJEURE: Création du dépôt et push en deux étapes séparées.
        """
        try:
            # Priorite au PAT utilisateur
            effective_token = user_pat_token if user_pat_token else token
            
            if not effective_token:
                return {"success": False, "error": "Aucun token valide pour GitLab"}
            
            headers = {"Authorization": f"Bearer {effective_token}", "Content-Type": "application/json"}
            
            # Déterminer le namespace (propriétaire) et le nom du projet
            if '/' in project_id and not project_id.isdigit():
                namespace = project_id.split('/')[0]
                project_name = '/'.join(project_id.split('/')[1:])
            else:
                namespace = None
                project_name = project_id
            
            logger.info(f"📤 Push GitLab: namespace={namespace}, project_name={project_name}, branch={branch}")
            
            # ============================================================
            # ÉTAPE 1: Récupérer ou créer le projet
            # ============================================================
            
            # Essayer de trouver le projet par son nom complet
            project_info = None
            project_found = False
            
            if namespace:
                # Chercher le projet avec le namespace
                encoded_path = quote(f"{namespace}/{project_name}", safe='')
                search_url = f"https://gitlab.com/api/v4/projects/{encoded_path}"
                search_res = requests.get(search_url, headers=headers, timeout=10)
                
                if search_res.status_code == 200:
                    project_info = search_res.json()
                    project_found = True
                    project_id = str(project_info.get('id'))
                    logger.info(f"✅ Projet existant trouvé: {project_info.get('path_with_namespace')} (ID: {project_id})")
            
            if not project_found:
                # Chercher par le nom uniquement (projets personnels)
                list_url = "https://gitlab.com/api/v4/projects"
                list_params = {'search': project_name, 'per_page': 20}
                list_res = requests.get(list_url, headers=headers, params=list_params, timeout=10)
                
                if list_res.status_code == 200:
                    projects = list_res.json()
                    for p in projects:
                        if p.get('name') == project_name or p.get('path') == project_name:
                            project_info = p
                            project_found = True
                            project_id = str(p.get('id'))
                            logger.info(f"✅ Projet existant trouvé par recherche: {p.get('path_with_namespace')} (ID: {project_id})")
                            break
            
            # Si le projet n'existe pas, le créer
            if not project_found:
                logger.info(f"📁 Creation du projet GitLab: {project_name}")
                create_url = "https://gitlab.com/api/v4/projects"
                project_data = {
                    "name": project_name,
                    "visibility": "private",
                    "description": f"Genere par Mindus Forge"
                }
                
                # Ajouter le namespace_id si spécifié
                if namespace:
                    # Récupérer l'ID du namespace (groupe ou utilisateur)
                    user_url = "https://gitlab.com/api/v4/user"
                    user_res = requests.get(user_url, headers=headers, timeout=10)
                    if user_res.status_code == 200:
                        user_data = user_res.json()
                        if user_data.get('username') == namespace:
                            # C'est l'utilisateur lui-même, pas besoin de namespace_id
                            pass
                        else:
                            # Chercher le groupe par son nom
                            group_url = f"https://gitlab.com/api/v4/groups/{quote(namespace, safe='')}"
                            group_res = requests.get(group_url, headers=headers, timeout=10)
                            if group_res.status_code == 200:
                                group_data = group_res.json()
                                project_data["namespace_id"] = group_data.get('id')
                                logger.info(f"   Groupe trouve: {namespace} (ID: {group_data.get('id')})")
                
                create_res = requests.post(create_url, headers=headers, json=project_data, timeout=15)
                
                if create_res.status_code == 201:
                    project_info = create_res.json()
                    project_id = str(project_info.get('id'))
                    logger.info(f"✅ Projet cree avec succes: {project_info.get('path_with_namespace')} (ID: {project_id})")
                elif create_res.status_code == 400:
                    error_data = create_res.json()
                    error_msg = error_data.get('message', {})
                    
                    # Vérifier si le projet existe déjà mais avec un chemin différent
                    if 'has already been taken' in str(error_msg):
                        # Essayer de trouver le projet avec un namespace différent
                        alt_search = requests.get(
                            f"https://gitlab.com/api/v4/projects?search={quote(project_name, safe='')}",
                            headers=headers,
                            timeout=10
                        )
                        if alt_search.status_code == 200:
                            for p in alt_search.json():
                                if p.get('name') == project_name:
                                    project_info = p
                                    project_found = True
                                    project_id = str(p.get('id'))
                                    logger.info(f"✅ Projet existant trouve: {p.get('path_with_namespace')} (ID: {project_id})")
                                    break
                        
                        if not project_found:
                            return {
                                "success": False, 
                                "error": f"Le projet '{project_name}' existe deja. Veuillez utiliser 'Existing Repository' et selectionner le depot existant, ou choisir un nom different."
                            }
                    else:
                        return {"success": False, "error": f"Creation de projet impossible: {create_res.text}"}
                else:
                    return {"success": False, "error": f"Creation de projet impossible: {create_res.text}"}
            
            # ============================================================
            # ÉTAPE 2: Préparer les actions pour les fichiers
            # ============================================================
            
            # Récupérer la branche par défaut du projet
            default_branch = branch
            if project_info:
                default_branch = project_info.get('default_branch', branch)
            
            # Vérifier si la branche existe
            branch_url = f"https://gitlab.com/api/v4/projects/{project_id}/repository/branches/{quote(branch, safe='')}"
            branch_res = requests.get(branch_url, headers=headers, timeout=10)
            
            if branch_res.status_code == 404:
                logger.info(f"Branche '{branch}' inexistante, creation depuis la branche par defaut...")
                # Créer la branche depuis la branche par défaut
                create_branch_url = f"https://gitlab.com/api/v4/projects/{project_id}/repository/branches"
                create_branch_data = {
                    "branch": branch,
                    "ref": default_branch
                }
                create_branch_res = requests.post(create_branch_url, headers=headers, json=create_branch_data, timeout=10)
                if create_branch_res.status_code != 201:
                    logger.warning(f"Impossible de creer la branche {branch}: {create_branch_res.text}")
            
            # ============================================================
            # ÉTAPE 3: Créer/update les fichiers un par un (plus fiable)
            # ============================================================
            
            success_count = 0
            failed_files = []
            
            for file_data in files:
                file_path = file_data["path"]
                file_content = file_data["content"]
                encoded_path = quote(file_path, safe='')
                
                # Vérifier si le fichier existe déjà
                file_url = f"https://gitlab.com/api/v4/projects/{project_id}/repository/files/{encoded_path}"
                file_check = requests.head(file_url, headers=headers, params={'ref': branch}, timeout=10)
                file_exists = file_check.status_code == 200
                
                # Action: create ou update
                action = 'update' if file_exists else 'create'
                
                # Payload pour créer/mettre à jour le fichier
                file_payload = {
                    "branch": branch,
                    "content": file_content,
                    "commit_message": f"{msg} - {file_path}",
                    "encoding": "text"
                }
                
                if action == 'create':
                    # POST pour création
                    file_res = requests.post(file_url, headers=headers, json=file_payload, timeout=30)
                else:
                    # PUT pour mise à jour
                    file_res = requests.put(file_url, headers=headers, json=file_payload, timeout=30)
                
                if file_res.status_code in [200, 201]:
                    success_count += 1
                    logger.info(f"   ✅ {action}: {file_path}")
                else:
                    failed_files.append(file_path)
                    logger.error(f"   ❌ Echec {action}: {file_path} - {file_res.text}")
            
            # ============================================================
            # ÉTAPE 4: Résultat final
            # ============================================================
            
            if success_count == len(files):
                logger.info(f"✅ Push GitLab reussi: {success_count}/{len(files)} fichiers vers {namespace}/{project_name}:{branch}")
                return {
                    "success": True, 
                    "message": f"Pushed {success_count} file(s) to {namespace}/{project_name}",
                    "files_count": success_count
                }
            elif success_count > 0:
                logger.warning(f"⚠️ Push GitLab partiel: {success_count}/{len(files)} fichiers reussis")
                return {
                    "success": True,
                    "message": f"Partial success: {success_count}/{len(files)} files pushed to {namespace}/{project_name}. Failed: {failed_files}",
                    "files_count": success_count,
                    "failed_files": failed_files
                }
            else:
                return {
                    "success": False, 
                    "error": f"GitLab push failed: 0/{len(files)} files pushed. Check your permissions and try again."
                }
                
        except Exception as e:
            logger.error(f"Exception dans push_to_gitlab: {str(e)}")
            import traceback
            traceback.print_exc()
            return {"success": False, "error": str(e)}

    def push_to_bitbucket(self, token: str, workspace: str, repo: str, files: List[Dict], 
                          branch: str = "main", msg: str = "AI Update",
                          user_pat_token: str = None) -> Dict:
        """Push vers Bitbucket avec priorite au PAT utilisateur."""
        try:
            effective_token = user_pat_token if user_pat_token else token
            
            if not effective_token:
                return {"success": False, "error": "Aucun token valide pour Bitbucket"}
            
            headers = {"Authorization": f"Bearer {effective_token}"}
            check_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}"
            check_res = requests.get(check_url, headers=headers, timeout=10)
            
            if check_res.status_code == 404:
                logger.info(f"Depot {workspace}/{repo} non trouve, tentative de creation...")
                create_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}"
                repo_data = {
                    "scm": "git",
                    "is_private": True,
                    "project": {"key": "PROJ"}
                }
                create_res = requests.post(create_url, headers=headers, json=repo_data, timeout=15)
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
                headers={"Authorization": f"Bearer {effective_token}"},
                files=files_to_upload,
                timeout=30
            )
            if upload.status_code == 201:
                logger.info(f"✅ Push Bitbucket reussi: {len(files)} fichiers vers {workspace}/{repo}:{branch}")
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
        """Moteur d'execution asynchrone principal avec verification des credits."""
        logger.info(f"⚙️ [ASYNC START] execute_forge_async declenche pour la tache {task_id}")
        
        with app.app_context():
            try:
                from models import db, ForgeTask, UserPersonalToken
                from payments_handlers import get_user_credits, use_forge_credit
                
                task = ForgeTask.query.get(task_id)
                if task:
                    task.status = 'processing'
                    db.session.commit()
                
                logger.info(f"Démarrage execution asynchrone pour la tache {task_id} ({platform}/{repo_name})")
                
                # ============================================================
                # RECUPERATION DU PAT PERSONNEL DE L'UTILISATEUR (TABLE SEPAREE)
                # ============================================================
                user_pat_token = None
                user_id = task.user_id if task else None
                
                # Vérifier les crédits avant la génération
                if user_id:
                    credits_before = get_user_credits(user_id)
                    if credits_before <= 0:
                        logger.warning(f"⚠️ Pas de crédits pour user {user_id}")
                        if task:
                            task.status = 'failed'
                            task.error_message = 'No forge credits remaining. Please upgrade your plan.'
                            task.completed_at = datetime.utcnow()
                            db.session.commit()
                        return
                    logger.info(f"💰 Crédits avant génération: {credits_before} pour user {user_id}")
                
                if user_id:
                    try:
                        token_record = UserPersonalToken.query.filter_by(
                            user_id=user_id, platform=platform
                        ).first()
                        if token_record and token_record.token:
                            user_pat_token = token_record.token
                            logger.info(f"📦 PAT {platform} personnel trouve pour user {user_id}")
                        else:
                            logger.info(f"ℹ️ Aucun PAT {platform} pour user {user_id}, utilisation OAuth")
                    except Exception as e:
                        logger.warning(f"Impossible de recuperer le PAT: {e}")
                
                # 1. Generation du code
                gen = self.generate_code(user_prompt, project_context)
                files = gen.get("files", [])
                
                if not files or not isinstance(files, list):
                    files = [{"path": "README.md", "content": f"# Mindus Project\n\nPrompt initial: {user_prompt}"}]
                
                logger.info("📁 Structure des fichiers generes par l'IA:")
                for f in files:
                    logger.info(f"   📄 {f['path']}")
                
                # 2. Push vers le depot Git avec le PAT utilisateur si disponible
                result = None
                commit_msg = f"Mindus AI Forge: {user_prompt[:40]}"
                
                if platform == "github":
                    # Recuperer le vrai proprietaire
                    user_res = requests.get(
                        "https://api.github.com/user", 
                        headers={"Authorization": f"token {access_token}"},
                        timeout=10
                    )
                    owner = user_res.json().get("login", repo_name) if user_res.status_code == 200 else repo_name
                    
                    result = self.push_to_github(
                        access_token, owner, repo_name, files, branch, commit_msg,
                        user_pat_token=user_pat_token
                    )
                elif platform == "gitlab":
                    result = self.push_to_gitlab(
                        access_token, repo_name, files, branch, commit_msg,
                        user_pat_token=user_pat_token
                    )
                elif platform == "bitbucket":
                    if not workspace:
                        raise Exception("Le parametre Workspace est obligatoire pour Bitbucket.")
                    result = self.push_to_bitbucket(
                        access_token, workspace, repo_name, files, branch, commit_msg,
                        user_pat_token=user_pat_token
                    )
                else:
                    raise Exception(f"Plateforme non supportee: {platform}")
                
                # 3. Mise a jour de la tache et deduction des credits
                if result and result.get("success"):
                    # ============================================================
                    # DÉDUIRE 1 CRÉDIT APRÈS GÉNÉRATION RÉUSSIE
                    # ============================================================
                    if user_id:
                        credit_used = use_forge_credit(user_id)
                        credits_remaining = get_user_credits(user_id)
                        logger.info(f"💰 Crédit déduit: {'oui' if credit_used else 'non'}, restant: {credits_remaining}")
                    
                    if task:
                        task.status = 'completed'
                        task.files_count = len(files)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.info(f"✅ [TASK COMPLETED] Tache {task_id} validee avec {len(files)} fichiers.")
                else:
                    error = result.get("error", "Push failed structure") if result else "Internal execution error"
                    if task:
                        task.status = 'failed'
                        task.error_message = error
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    logger.error(f"❌ Erreur d'execution de la tache {task_id}: {error}")
                    
            except Exception as e:
                logger.error(f"❌ [ASYNC CRASH] Exception critique pour la tache {task_id}: {e}")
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

"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Version corrigée avec extraction améliorée, support JSON natif et création automatique des fichiers.
"""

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

FORGE_SYSTEM_PROMPT = """You are "Mindus Forge", an AI code generator. Generate complete, working code files.

IMPORTANT: You MUST respond with a VALID JSON object. No markdown, no extra text, no ```json wrappers.

Example response format:
{
  "project_name": "my-project",
  "files": [
    {
      "path": "README.md",
      "content": "# My Project\\n\\n## Description\\nThis is a sample project."
    },
    {
      "path": "app.py",
      "content": "print('Hello World')"
    }
  ]
}

RULES:
- Return ONLY the JSON object
- Use \\n for line breaks
- Each file must have a path and content
- Generate at least 2-3 files minimum
- Include a README.md file
- The code MUST be complete and working"""


class ForgeEngine:
    
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = "[https://openrouter.ai/api/v1](https://openrouter.ai/api/v1)"
        self.model_name = "openrouter/free"
        # Utilisation d'un client HTTPX réutilisable avec des limites adaptées
        self.http_client = httpx.Client(
            timeout=120.0,
            limits=httpx.Limits(max_keepalive_connections=5, max_connections=10)
        )
        logger.info("ForgeEngine initialized successfully.")
    
    def _call_api(self, prompt: str) -> str:
        """Call OpenRouter API with JSON formatting enforcement and retry handling."""
        payload = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": FORGE_SYSTEM_PROMPT},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.3,
            "max_tokens": 8192,
            # Force la réponse au format JSON pour éviter les résidus de markdown textuel
            "response_format": {"type": "json_object"}
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "HTTP-Referer": "[https://mindusforge.com](https://mindusforge.com)",  # Optionnel mais recommandé par OpenRouter
            "X-Title": "Mindus Forge"
        }
        
        for attempt in range(3):
            try:
                logger.info(f"Calling OpenRouter API (attempt {attempt + 1})...")
                response = self.http_client.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=headers
                )
                logger.info(f"API response status: {response.status_code}")
                
                if response.status_code == 200:
                    data = response.json()
                    if data.get("choices"):
                        content = data["choices"][0].get("message", {}).get("content", "").strip()
                        logger.info(f"API response length: {len(content)} chars")
                        logger.debug(f"Response preview: {content[:500]}")
                        return content
                elif response.status_code == 429:
                    logger.warning("Rate limit detected, waiting...")
                    time.sleep(5)
                else:
                    logger.error(f"API error {response.status_code}: {response.text[:300]}")
            except Exception as e:
                logger.error(f"API attempt {attempt + 1} error: {e}")
                time.sleep(2)
        return ""

    def _extract_json_robust(self, text: str) -> Optional[Dict]:
        """Extract JSON using multiple strategies."""
        if not text:
            return None
        
        logger.info("Extracting JSON from response...")
        
        # Nettoyage initial des espaces et des blocs markdown au cas où le modèle en aurait ajouté malgré tout
        cleaned = text.strip()
        if cleaned.startswith("```json"):
            cleaned = cleaned[7:]
        elif cleaned.startswith("```"):
            cleaned = cleaned[3:]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
        cleaned = cleaned.strip()
        
        # Stratégie 1: Parsing direct du bloc nettoyé
        try:
            start = cleaned.find('{')
            end = cleaned.rfind('}')
            if start != -1 and end != -1 and end > start:
                json_str = cleaned[start:end+1]
                
                # Normalisation des sauts de ligne encodés
                json_str = json_str.replace('\\n', '\\\\n')
                # Suppression des caractères de contrôle non valides
                json_str = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', json_str)
                
                result = json.loads(json_str)
                if result.get('files'):
                    logger.info(f"Strategy 1: Found {len(result['files'])} files")
                    return result
        except json.JSONDecodeError as e:
            logger.warning(f"Strategy 1 failed: {e}")
        
        # Stratégie 2: Extraction par Regex si la structure JSON globale est corrompue
        try:
            files_pattern = r'"files"\s*:\s*\[\s*((?:\{[^}]*\},?\s*)*)\s*\]'
            files_match = re.search(files_pattern, text, re.DOTALL)
            
            if files_match:
                files_content = files_match.group(1)
                file_pattern = r'\{\s*"path"\s*:\s*"([^"]+)"\s*,\s*"content"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}'
                files = []
                
                for match in re.finditer(file_pattern, files_content, re.DOTALL):
                    path = match.group(1)
                    content = match.group(2)
                    # Dé-échappement propre des caractères
                    content = content.replace('\\n', '\n').replace('\\t', '\t').replace('\\"', '"')
                    content = content.replace('\\\\', '\\')
                    files.append({"path": path, "content": content})
                
                if files:
                    project_match = re.search(r'"project_name"\s*:\s*"([^"]+)"', text)
                    project_name = project_match.group(1) if project_match else "mindus_project"
                    
                    logger.info(f"Strategy 2: Extracted {len(files)} files via regex")
                    return {"project_name": project_name, "files": files}
        except Exception as e:
            logger.warning(f"Strategy 2 failed: {e}")
        
        logger.warning("All extraction strategies failed")
        return None
    
    def _create_fallback_files(self, user_prompt: str) -> List[Dict]:
        """Create fallback files when API fails or returns empty."""
        return [
            {
                "path": "README.md",
                "content": f"# Mindus Forge Project\n\n## Description\n{user_prompt}\n\nCe projet a été généré en mode fallback par Mindus Forge AI.\n\n## Configuration\nVérifiez les logs de l'API pour diagnostiquer la réponse vide."
            },
            {
                "path": "main.py",
                "content": f'#!/usr/bin/env python3\n"""\nGenerated by Mindus Forge (Fallback)\nRequest: {user_prompt}\n"""\n\ndef main():\n    print("Code généré automatiquement (Fallback) suite à une restriction de réponse API.")\n    print(f"Requête utilisateur : {user_prompt}")\n\nif __name__ == "__main__":\n    main()\n'
            },
            {
                "path": "requirements.txt",
                "content": "# Dépendances du projet\nrequests>=2.28.0\n"
            }
        ]

    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """Generate code structure and return valid JSON."""
        try:
            prompt = f"""Generate a complete project based on this request: {user_prompt}

The project should include:
1. A README.md file with project description and setup instructions
2. At least one main code file (app.py, main.py, index.js, etc.)
3. Any necessary configuration files

Make sure the code is functional and ready to use.
Return ONLY the JSON object with the following structure:
{{
  "project_name": "your-project-name",
  "files": [
    {{"path": "README.md", "content": "content here"}},
    {{"path": "main.py", "content": "content here"}}
  ]
}}"""

            if project_context:
                prompt += f"\n\nAdditional context: {project_context}"
            
            response = self._call_api(prompt)
            
            if not response:
                logger.warning("Empty API response, using fallback")
                return {
                    "project_name": "mindus_project",
                    "description": "Generated by Mindus Forge (Fallback)",
                    "files": self._create_fallback_files(user_prompt)
                }
            
            result = self._extract_json_robust(response)
            
            if result and result.get('files'):
                files = result['files']
                valid_files = []
                for f in files:
                    if isinstance(f, dict) and f.get('path') and f.get('content'):
                        content = str(f.get('content', ''))
                        if '\\n' in content and '\n' not in content:
                            content = content.replace('\\n', '\n')
                        valid_files.append({
                            "path": f.get('path'),
                            "content": content
                        })
                
                if valid_files:
                    logger.info(f"Successfully generated {len(valid_files)} files")
                    return {
                        "project_name": result.get('project_name', 'mindus_project'),
                        "description": result.get('description', 'Generated by Mindus Forge'),
                        "files": valid_files
                    }
            
            logger.info("Using fallback file generation due to validation failure")
            return {
                "project_name": "mindus_project",
                "description": "Generated by Mindus Forge",
                "files": self._create_fallback_files(user_prompt)
            }
            
        except Exception as e:
            logger.error(f"Generate error: {e}")
            return {
                "project_name": "mindus_project",
                "description": "Generated by Mindus Forge (Error Fallback)",
                "files": self._create_fallback_files(user_prompt)
            }

    def push_to_github(self, token: str, owner: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push to GitHub using Git Contents API."""
        try:
            headers = {
                "Authorization": f"token {token}", 
                "Accept": "application/vnd.github.v3+json",
            }
            base = f"https://api.github.com/repos/{owner}/{repo}"
            
            logger.info(f"Pushing {len(files)} files to GitHub: {owner}/{repo}")
            
            check_repo = requests.get(base, headers=headers)
            if check_repo.status_code == 404:
                create_url = "https://api.github.com/user/repos"
                repo_data = {"name": repo, "private": False, "description": "Generated by Mindus Forge"}
                create_res = requests.post(create_url, json=repo_data, headers=headers)
                if create_res.status_code != 201:
                    return {"success": False, "error": f"Repo creation failed: {create_res.text}"}
                logger.info(f"Created repository: {repo}")
            
            success_count = 0
            for f in files:
                file_path = f['path']
                content = f['content']
                encoded = base64.b64encode(content.encode('utf-8')).decode('utf-8')
                
                file_url = f"{base}/contents/{file_path}"
                file_data = {
                    "message": f"{msg} - {file_path}",
                    "content": encoded,
                    "branch": branch
                }
                
                get_res = requests.get(file_url, headers=headers)
                if get_res.status_code == 200:
                    existing = get_res.json()
                    file_data["sha"] = existing.get("sha")
                    logger.info(f"Updating existing file: {file_path}")
                else:
                    logger.info(f"Creating new file: {file_path}")
                
                put_res = requests.put(file_url, headers=headers, json=file_data)
                if put_res.status_code in [200, 201]:
                    success_count += 1
                    logger.info(f"Successfully pushed: {file_path}")
                else:
                    logger.error(f"Failed to push {file_path}: {put_res.status_code} - {put_res.text}")
            
            if success_count > 0:
                return {"success": True, "files_count": success_count}
            return {"success": False, "error": "No files were successfully pushed"}
            
        except Exception as e:
            logger.error(f"GitHub push error: {e}")
            return {"success": False, "error": str(e)}

    def push_to_gitlab(self, token: str, project_id: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push to GitLab using Commit API."""
        try:
            if '/' in project_id and not project_id.isdigit():
                project_id = quote(project_id, safe='')
            
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            success_count = 0
            
            for f in files:
                actions = [{
                    "action": "create",
                    "file_path": f["path"],
                    "content": f["content"],
                    "encoding": "text"
                }]
                
                commit_data = {
                    "branch": branch,
                    "commit_message": f"{msg} - {f['path']}",
                    "actions": actions
                }
                
                commit_res = requests.post(
                    f"https://gitlab.com/api/v4/projects/{project_id}/repository/commits",
                    headers=headers,
                    json=commit_data
                )
                if commit_res.status_code == 201:
                    success_count += 1
                    logger.info(f"Successfully pushed to GitLab: {f['path']}")
                else:
                    logger.error(f"Failed to push to GitLab {f['path']}: {commit_res.text}")
            
            if success_count > 0:
                return {"success": True, "files_count": success_count}
            return {"success": False, "error": "No files were successfully pushed to GitLab"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def push_to_bitbucket(self, token: str, workspace: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push to Bitbucket API."""
        try:
            headers = {"Authorization": f"Bearer {token}"}
            success_count = 0
            
            for f in files:
                file_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}/src/{branch}/{f['path']}"
                content = f['content'].encode('utf-8')
                
                put_res = requests.put(
                    file_url,
                    headers=headers,
                    data=content,
                    params={'message': f"{msg} - {f['path']}"}
                )
                if put_res.status_code in [200, 201]:
                    success_count += 1
                    logger.info(f"Successfully pushed to Bitbucket: {f['path']}")
                else:
                    logger.error(f"Failed to push to Bitbucket {f['path']}: {put_res.status_code}")
            
            if success_count > 0:
                return {"success": True, "files_count": success_count}
            return {"success": False, "error": "No files were successfully pushed to Bitbucket"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def execute_forge_async(self, task_id: int, user_prompt: str, platform: str, 
                            repo_name: str, access_token: str, workspace: str = None,
                            project_context: Optional[str] = None,
                            branch: str = "main") -> None:
        """Main execution engine targeting proper database model context updates."""
        try:
            from models import db, ForgeTask
            
            task = ForgeTask.query.get(task_id)
            if task:
                task.status = 'processing'
                db.session.commit()
            
            logger.info(f"Starting forge for task {task_id} - Platform: {platform}, Repo: {repo_name}")
            
            gen = self.generate_code(user_prompt, project_context)
            files = gen.get("files", [])
            
            logger.info(f"Generated {len(files)} files")
            
            result = None
            commit_msg = f"Mindus AI Forge: {user_prompt[:50]}"
            
            if platform == "github":
                user_res = requests.get("https://api.github.com/user", headers={"Authorization": f"token {access_token}"})
                owner = user_res.json().get("login", repo_name) if user_res.status_code == 200 else repo_name
                result = self.push_to_github(access_token, owner, repo_name, files, branch, commit_msg)
                
            elif platform == "gitlab":
                result = self.push_to_gitlab(access_token, repo_name, files, branch, commit_msg)
                
            elif platform == "bitbucket":
                if not workspace:
                    raise Exception("Workspace required for Bitbucket")
                result = self.push_to_bitbucket(access_token, workspace, repo_name, files, branch, commit_msg)
            
            if result and result.get("success"):
                if task:
                    task.status = 'completed'
                    task.files_count = result.get("files_count", len(files))
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                logger.info(f"Task {task_id} completed successfully.")
            else:
                error = result.get("error", "Unknown execution error") if result else "No result context"
                if task:
                    task.status = 'failed'
                    task.error_message = error
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                logger.error(f"Task {task_id} failed: {error}")
                
        except Exception as e:
            logger.error(f"Task {task_id} execution tracking exception: {e}")
            try:
                from models import db, ForgeTask
                task = ForgeTask.query.get(task_id)
                if task:
                    task.status = 'failed'
                    task.error_message = str(e)
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
            except Exception as dbe:
                logger.error(f"Critical Database state syncing failure: {dbe}")

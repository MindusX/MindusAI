"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Version corrigée avec tolérance aux modèles OpenRouter Free et logs de diagnostic avancés.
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

FORGE_SYSTEM_PROMPT = """You are "Mindus Forge", an expert AI code generator. Your job is to output complete, working project structures.

CRITICAL REQUIREMENT: You must reply ONLY with a single, valid JSON object. 
Do not include any introductory text, markdown formatting blocks (like ```json), or trailing text. 

Your response must look exactly like this example structure:
{
  "project_name": "sample-project",
  "files": [
    {
      "path": "README.md",
      "content": "# Project Description\\nThis is a clean code generator output."
    },
    {
      "path": "main.py",
      "content": "def main():\\n    print('Hello World')\\nif __name__ == '__main__':\\n    main()"
    }
  ]
}

Rules:
- Never wrap the JSON in ```json or ``` codeblocks.
- Use literal \\n inside the string for line breaks.
- Ensure all quotes inside file contents are safely escaped.
- Include a README.md file and at least one source file."""


class ForgeEngine:
    
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = "[https://openrouter.ai/api/v1](https://openrouter.ai/api/v1)"
        self.model_name = "openrouter/free"
        self.http_client = httpx.Client(timeout=120.0)
        logger.info("ForgeEngine initialized successfully.")
    
    def _call_api(self, prompt: str) -> str:
        """Call OpenRouter API with explicit diagnostics and fallback tolerance."""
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
            "Authorization": f"Bearer {self.api_key}",
            "HTTP-Referer": "[https://mindusforge.com](https://mindusforge.com)",
            "X-Title": "Mindus Forge"
        }
        
        for attempt in range(3):
            try:
                logger.info(f"[API CALL] Contacting OpenRouter (Attempt {attempt + 1}/3)...")
                response = self.http_client.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=headers
                )
                
                # DIAGNOSTIC LOG CRITIQUE
                logger.info(f"[API RESPONSE] Status: {response.status_code}")
                
                if response.status_code == 200:
                    data = response.json()
                    if data.get("choices"):
                        content = data["choices"][0].get("message", {}).get("content", "").strip()
                        logger.info(f"[API SUCCESS] Received {len(content)} characters.")
                        # Log du début de la réponse pour validation visuelle dans Render
                        logger.info(f"[API PREVIEW] Raw content start: {content[:300]}")
                        return content
                    else:
                        logger.warning(f"[API WARNING] No choices returned in JSON response structure: {data}")
                elif response.status_code == 429:
                    logger.warning("[API RATE LIMIT] 429 detected. Sleeping 5s...")
                    time.sleep(5)
                else:
                    logger.error(f"[API ERROR] HTTP {response.status_code}: {response.text[:500]}")
            except Exception as e:
                logger.error(f"[API EXCEPTION] Failed on attempt {attempt + 1}: {e}")
                time.sleep(2)
        return ""

    def _extract_json_robust(self, text: str) -> Optional[Dict]:
        """Extract and clean JSON from the LLM output using progressive fallback regex blocks."""
        if not text:
            return None
        
        logger.info("[PARSING] Attempting JSON extraction...")
        
        # Nettoyage agressif des résidus de Markdown
        cleaned = text.strip()
        cleaned = re.sub(r'^```json\s*', '', cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r'^```\s*', '', cleaned)
        cleaned = re.sub(r'\s*```$', '', cleaned)
        cleaned = cleaned.strip()
        
        # Stratégie 1: Scan de l'objet JSON global complet
        try:
            start = cleaned.find('{')
            end = cleaned.rfind('}')
            if start != -1 and end != -1 and end > start:
                json_str = cleaned[start:end+1]
                
                # Réparations basiques de malformations de chaînes fréquentes
                json_str = json_str.replace('\\n', '\\\\n')
                json_str = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', json_str)
                
                result = json.loads(json_str)
                if result.get('files') or result.get('project_name'):
                    logger.info(f"[PARSING SUCCESS] Strategy 1 extracted {len(result.get('files', []))} files.")
                    return result
        except json.JSONDecodeError as e:
            logger.warning(f"[PARSER WARNING] Strategy 1 JSONDecodeError: {e}")
        
        # Stratégie 2: Extraction ciblée par regex du tableau de fichiers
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
                    # Safe translation des retours à la ligne
                    content = content.replace('\\n', '\n').replace('\\t', '\t').replace('\\"', '"').replace('\\\\', '\\')
                    files.append({"path": path, "content": content})
                
                if files:
                    project_match = re.search(r'"project_name"\s*:\s*"([^"]+)"', text)
                    project_name = project_match.group(1) if project_match else "mindus_project"
                    logger.info(f"[PARSING SUCCESS] Strategy 2 extracted {len(files)} files.")
                    return {"project_name": project_name, "files": files}
        except Exception as e:
            logger.warning(f"[PARSER WARNING] Strategy 2 Exception: {e}")
            
        logger.error("[PARSING FAILED] Unable to deserialize structure into a coherent project.")
        return None
    
    def _create_fallback_files(self, user_prompt: str) -> List[Dict]:
        """Fallbacks returned to avoid application crashes on strict parsing blockages."""
        return [
            {
                "path": "README.md",
                "content": f"# Mindus Forge Project\n\n## Generation Info\nPrompt: {user_prompt}\n\n*Note: This repository was updated using fallback scaffolding because the downstream LLM did not yield a valid schema.*"
            },
            {
                "path": "app_main.py",
                "content": f"def main():\n    print('Mindus Forge Automation Active')\n    print('Target Intent: {user_prompt}')\n\nif __name__ == '__main__':\n    main()\n"
            }
        ]

    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """Coordinates retrieval and safe object formatting."""
        try:
            prompt = f"Build a functional app workspace. Context target request: {user_prompt}"
            if project_context:
                prompt += f"\nAdditional architectural constraints: {project_context}"
                
            response = self._call_api(prompt)
            
            if not response:
                logger.warning("[FORGE INTERRUPT] Empty response stream from engine tier. Falling back.")
                return {
                    "project_name": "mindus_fallback",
                    "files": self._create_fallback_files(user_prompt)
                }
            
            result = self._extract_json_robust(response)
            if result and isinstance(result.get('files'), list):
                valid_files = []
                for f in result['files']:
                    if isinstance(f, dict) and f.get('path') and f.get('content'):
                        content = str(f['content'])
                        if '\\n' in content and '\n' not in content:
                            content = content.replace('\\n', '\n')
                        valid_files.append({"path": f['path'], "content": content})
                
                if valid_files:
                    return {
                        "project_name": result.get('project_name', 'mindus_project'),
                        "files": valid_files
                    }
                    
            logger.warning("[FORGE INTERRUPT] Output structural validation failed. Executing safety generation.")
            return {
                "project_name": "mindus_fallback",
                "files": self._create_fallback_files(user_prompt)
            }
        except Exception as e:
            logger.error(f"[FORGE CRITICAL EXCEPTION] Failure during synthesis mapping: {e}")
            return {
                "project_name": "mindus_error_fallback",
                "files": self._create_fallback_files(user_prompt)
            }

    def push_to_github(self, token: str, owner: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Atomically push tracking manifest structures into GitHub repositories via Contents API API endpoint."""
        try:
            headers = {
                "Authorization": f"token {token}", 
                "Accept": "application/vnd.github.v3+json",
            }
            base = f"https://api.github.com/repos/{owner}/{repo}"
            
            logger.info(f"[GIT PUSH] Checking remote endpoint: {owner}/{repo}")
            check_repo = requests.get(base, headers=headers)
            
            if check_repo.status_code == 404:
                logger.info(f"[GIT INIT] Target repository not found. Provisioning public repository: {repo}")
                create_res = requests.post(
                    "https://api.github.com/user/repos", 
                    json={"name": repo, "private": False, "description": "Generated via Mindus Forge Pipeline Core"}, 
                    headers=headers
                )
                if create_res.status_code != 201:
                    return {"success": False, "error": f"Repository infrastructure setup failed: {create_res.text}"}
            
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
                    file_data["sha"] = get_res.json().get("sha")
                    logger.info(f"[GIT UPDATE] Target signature detected for path: {file_path}")
                
                put_res = requests.put(file_url, headers=headers, json=file_data)
                if put_res.status_code in [200, 201]:
                    success_count += 1
                    logger.info(f"[GIT SUCCESS] Pushed node entity: {file_path}")
                else:
                    logger.error(f"[GIT FAILURE] Push rejected on {file_path}: {put_res.status_code} -> {put_res.text}")
            
            return {"success": success_count > 0, "files_count": success_count}
        except Exception as e:
            logger.error(f"[GIT CRITICAL EXCEPTION] Commits delivery pipe broken: {e}")
            return {"success": False, "error": str(e)}

    def push_to_gitlab(self, token: str, project_id: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        try:
            if '/' in project_id and not project_id.isdigit():
                project_id = quote(project_id, safe='')
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            success_count = 0
            for f in files:
                commit_data = {
                    "branch": branch,
                    "commit_message": f"{msg} - {f['path']}",
                    "actions": [{"action": "create", "file_path": f["path"], "content": f["content"], "encoding": "text"}]
                }
                res = requests.post(f"https://gitlab.com/api/v4/projects/{project_id}/repository/commits", headers=headers, json=commit_data)
                if res.status_code == 201:
                    success_count += 1
            return {"success": success_count > 0, "files_count": success_count}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def push_to_bitbucket(self, token: str, workspace: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        try:
            headers = {"Authorization": f"Bearer {token}"}
            success_count = 0
            for f in files:
                file_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}/src/{branch}/{f['path']}"
                res = requests.put(file_url, headers=headers, data=f['content'].encode('utf-8'), params={'message': f"{msg} - {f['path']}"})
                if res.status_code in [200, 201]:
                    success_count += 1
            return {"success": success_count > 0, "files_count": success_count}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def execute_forge_async(self, task_id: int, user_prompt: str, platform: str, 
                            repo_name: str, access_token: str, workspace: str = None,
                            project_context: Optional[str] = None,
                            branch: str = "main") -> None:
        try:
            from models import db, ForgeTask
            task = ForgeTask.query.get(task_id)
            if task:
                task.status = 'processing'
                db.session.commit()
            
            logger.info(f"[ASYNC WORKER] Dispatching Task {task_id}")
            gen = self.generate_code(user_prompt, project_context)
            files = gen.get("files", [])
            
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
                    raise Exception("Missing platform workspace target context parameter for Bitbucket deployment pipelines.")
                result = self.push_to_bitbucket(access_token, workspace, repo_name, files, branch, commit_msg)
            
            if result and result.get("success"):
                if task:
                    task.status = 'completed'
                    task.files_count = result.get("files_count", len(files))
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                logger.info(f"[TASK SUCCESS] Async Task {task_id} successfully mapped to remote pipeline storage targets.")
            else:
                error = result.get("error", "Unknown delivery error context.") if result else "No action tracking signature context."
                if task:
                    task.status = 'failed'
                    task.error_message = error
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                logger.error(f"[TASK FAILURE] Async pipeline tracking broken for Task {task_id}: {error}")
        except Exception as e:
            logger.error(f"[TASK INTERRUPT] Critical fatal crash exception inside async wrapper: {e}")
            try:
                from models import db, ForgeTask
                task = ForgeTask.query.get(task_id)
                if task:
                    task.status = 'failed'
                    task.error_message = str(e)
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
            except Exception as dbe:
                logger.error(f"Sync context mapping loss with secondary database tables: {dbe}")

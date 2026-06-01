"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Version robuste avec extraction JSON améliorée et push GitHub fonctionnel.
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

FORGE_SYSTEM_PROMPT = """You are the core of "Mindus Forge", an AI engine specialized in creating production-ready software architectures, fully documented and packaged.

Your goal is to transform the user's prompt into a complete file tree. You MUST ALWAYS respond exclusively in JSON format, with no text before or after. The structure must be directly parsable by a Python script.

Each generated file must include:
1. Clean, modular, secure (OWASP Top 10 protection) and perfectly commented code.
2. Comprehensive documentation at the project root in a 'README.md' file.

EXPECTED RESPONSE FORMAT (Strictly raw JSON):
{
  "project_name": "project-name",
  "description": "Brief description of the generated project",
  "files": [
    {
      "path": "README.md",
      "content": "# Project Name\\n\\n## Description\\n..."
    },
    {
      "path": "app/main.py",
      "content": "import os\\n..."
    }
  ]
}

CRITICAL RULES:
- Return ONLY the JSON object, no Markdown code blocks.
- Ensure file content properly supports line breaks (\\n).
- All code must be complete and ready to be pushed."""


class ForgeEngine:
    
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = "https://openrouter.ai/api/v1"
        self.model_name = "openrouter/free"
        self.http_client = httpx.Client(timeout=120.0)
        logger.info("ForgeEngine initialized successfully.")
    
    def _call_api(self, prompt: str) -> str:
        """Call OpenRouter API with retry handling."""
        payload = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": FORGE_SYSTEM_PROMPT},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.2,
            "max_tokens": 8192
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}"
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
                        return content
                elif response.status_code == 429:
                    logger.warning("Rate limit detected (429), waiting before retry...")
                    time.sleep(2)
                else:
                    logger.error(f"API error {response.status_code}: {response.text[:200]}")
            except Exception as e:
                logger.error(f"API attempt {attempt + 1} error: {e}")
        return ""

    def _extract_json(self, text: str) -> Optional[Dict]:
        """Extract and parse JSON from API response with multiple fallback strategies."""
        if not text:
            return None
        
        logger.info(f"Extracting JSON from response of length {len(text)}")
        
        # Strategy 1: Find first { and last }
        start = text.find('{')
        end = text.rfind('}')
        if start != -1 and end != -1 and end > start:
            json_str = text[start:end+1]
            
            # Clean up common issues
            json_str = re.sub(r'```json\s*', '', json_str)
            json_str = re.sub(r'```\s*', '', json_str)
            json_str = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', json_str)
            
            # Fix escaped newlines
            json_str = re.sub(r'(?<!\\)\\n', '\\\\n', json_str)
            
            try:
                result = json.loads(json_str)
                logger.info(f"JSON parsed successfully: keys = {list(result.keys())}")
                return result
            except json.JSONDecodeError as e:
                logger.warning(f"First JSON parse failed: {e}")
        
        # Strategy 2: Extract files using regex
        files_match = re.search(r'"files"\s*:\s*\[(.*?)\]', text, re.DOTALL)
        if files_match:
            try:
                project_match = re.search(r'"project_name"\s*:\s*"([^"]+)"', text)
                project_name = project_match.group(1) if project_match else "mindus_project"
                
                # Extract file paths and contents
                file_pattern = r'\{\s*"path"\s*:\s*"([^"]+)"\s*,\s*"content"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}'
                files = []
                for match in re.finditer(file_pattern, text, re.DOTALL):
                    path = match.group(1)
                    content = match.group(2)
                    # Unescape content
                    content = content.replace('\\n', '\n').replace('\\t', '\t').replace('\\"', '"')
                    content = content.replace('\\\\', '\\')
                    files.append({"path": path, "content": content})
                
                if files:
                    logger.info(f"Extracted {len(files)} files via regex")
                    return {
                        "project_name": project_name,
                        "files": files
                    }
            except Exception as e:
                logger.warning(f"Regex extraction failed: {e}")
        
        # Strategy 3: Try to fix common JSON issues
        try:
            # Remove any text before the first {
            cleaned = re.sub(r'^[^{]*', '', text)
            # Remove any text after the last }
            cleaned = re.sub(r'}[^}]*$', '}', cleaned)
            # Fix unescaped newlines in strings
            cleaned = re.sub(r'(?<!\\)\n(?!\s*[\]\}])', '\\\\n', cleaned)
            
            result = json.loads(cleaned)
            if result.get('files'):
                logger.info(f"JSON parsed after cleaning: {len(result.get('files', []))} files")
                return result
        except json.JSONDecodeError as e:
            logger.warning(f"Cleaning parse failed: {e}")
        
        logger.warning("Could not extract valid JSON from response")
        return None

    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """Generate code structure and return valid JSON."""
        try:
            prompt = f"Generate complete file tree and functional code for: {user_prompt}"
            if project_context:
                prompt += f"\nAdditional context: {project_context}"
            
            response = self._call_api(prompt)
            
            if not response:
                logger.warning("Empty API response, using fallback")
                return self._default_project(user_prompt)
            
            # Extract JSON
            result = self._extract_json(response)
            
            if result and 'files' in result and isinstance(result.get('files'), list):
                # Validate and clean files
                valid_files = []
                for f in result.get('files', []):
                    if isinstance(f, dict) and f.get('path') and f.get('content') is not None:
                        content = str(f.get('content', ''))
                        # Ensure proper line breaks
                        if '\\n' in content and '\n' not in content:
                            content = content.replace('\\n', '\n')
                        valid_files.append({
                            "path": f.get('path'),
                            "content": content
                        })
                
                if valid_files:
                    result['files'] = valid_files
                    if 'project_name' not in result:
                        result['project_name'] = "mindus_project"
                    logger.info(f"Generated {len(valid_files)} files successfully")
                    return result
                else:
                    logger.warning("No valid files found in parsed response")
            else:
                logger.warning(f"Invalid response structure: {result}")
            
            return self._default_project(user_prompt)
            
        except Exception as e:
            logger.error(f"Generate error: {e}")
            return self._default_project(user_prompt)
    
    def _default_project(self, user_prompt: str) -> Dict[str, Any]:
        """Return a default project structure."""
        return {
            "project_name": "mindus_project",
            "description": "Generated by Mindus Forge",
            "files": [
                {
                    "path": "README.md",
                    "content": f"# Mindus Forge Project\n\n## Generated Content\n\n**Request:** {user_prompt}\n\nThis project was automatically generated."
                }
            ]
        }

    def push_to_github(self, token: str, owner: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push to GitHub using Git API with proper base64 encoding."""
        try:
            headers = {
                "Authorization": f"token {token}", 
                "Accept": "application/vnd.github.v3+json",
                "Content-Type": "application/json"
            }
            base = f"https://api.github.com/repos/{owner}/{repo}"
            
            logger.info(f"Pushing to GitHub: {owner}/{repo}, branch: {branch}")
            logger.info(f"Files to push: {[f['path'] for f in files]}")
            
            # 1. Check if repo exists, create if not
            check_repo = requests.get(base, headers=headers)
            if check_repo.status_code == 404:
                create_url = "https://api.github.com/user/repos"
                repo_data = {"name": repo, "private": False, "description": "Generated by Mindus Forge"}
                create_res = requests.post(create_url, json=repo_data, headers=headers)
                if create_res.status_code != 201:
                    return {"success": False, "error": f"Repo creation failed: {create_res.text}"}
                logger.info(f"Created new repository: {repo}")
            
            # 2. Get current branch reference
            ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers)
            if ref_res.status_code != 200 and branch == "main":
                branch = "master"
                ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers)
            
            # 3. If no branch exists, create initial commit
            if ref_res.status_code != 200:
                logger.info(f"Branch {branch} not found, creating initial commit...")
                init_content = base64.b64encode(b"# Initial Commit\n\nRepository initialized by Mindus Forge.").decode('utf-8')
                init_data = {
                    "message": "Initial commit from Mindus Forge",
                    "content": init_content,
                    "branch": branch
                }
                init_res = requests.put(f"{base}/contents/README.md", json=init_data, headers=headers)
                if init_res.status_code not in [200, 201]:
                    return {"success": False, "error": f"Failed to initialize repository: {init_res.text}"}
                ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers)
                if ref_res.status_code != 200:
                    return {"success": False, "error": "Could not initialize default branch"}
            
            # 4. Get current commit SHA
            current_sha = ref_res.json()["object"]["sha"]
            logger.info(f"Current commit SHA: {current_sha[:8]}")
            
            # 5. Get base tree
            commit_res = requests.get(f"{base}/git/commits/{current_sha}", headers=headers)
            base_tree = commit_res.json()["tree"]["sha"] if commit_res.status_code == 200 else None
            
            # 6. Create blobs for each file
            tree = []
            for f in files:
                logger.info(f"Creating blob for: {f['path']}")
                content_bytes = f["content"].encode('utf-8')
                encoded_content = base64.b64encode(content_bytes).decode('utf-8')
                
                blob_payload = {"content": encoded_content, "encoding": "base64"}
                blob_res = requests.post(f"{base}/git/blobs", headers=headers, json=blob_payload)
                if blob_res.status_code != 201:
                    return {"success": False, "error": f"Blob creation failed for {f['path']}: {blob_res.text}"}
                tree.append({
                    "path": f["path"],
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob_res.json()["sha"]
                })
            
            # 7. Create new tree
            tree_payload = {"tree": tree}
            if base_tree:
                tree_payload["base_tree"] = base_tree
            tree_res = requests.post(f"{base}/git/trees", headers=headers, json=tree_payload)
            if tree_res.status_code != 201:
                return {"success": False, "error": f"Tree creation failed: {tree_res.text}"}
            
            # 8. Create commit
            commit_payload = {
                "message": msg,
                "tree": tree_res.json()["sha"],
                "parents": [current_sha]
            }
            commit_res = requests.post(f"{base}/git/commits", headers=headers, json=commit_payload)
            if commit_res.status_code != 201:
                return {"success": False, "error": f"Commit creation failed: {commit_res.text}"}
            
            # 9. Update branch reference
            update_payload = {"sha": commit_res.json()["sha"], "force": False}
            update_res = requests.patch(f"{base}/git/refs/heads/{branch}", headers=headers, json=update_payload)
            if update_res.status_code == 200:
                logger.info(f"Successfully pushed {len(files)} files to {owner}/{repo}")
                return {"success": True, "commit_sha": commit_res.json()["sha"], "files_count": len(files)}
            else:
                return {"success": False, "error": f"Branch update failed: {update_res.text}"}
            
        except Exception as e:
            logger.error(f"GitHub push error: {e}")
            return {"success": False, "error": str(e)}

    def push_to_gitlab(self, token: str, project_id: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push to GitLab using Commit API."""
        try:
            if '/' in project_id and not project_id.isdigit():
                project_id = quote(project_id, safe='')
            
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            actions = [{"action": "create", "file_path": f["path"], "content": f["content"], "encoding": "text"} for f in files]
            
            commit = requests.post(
                f"https://gitlab.com/api/v4/projects/{project_id}/repository/commits",
                headers=headers,
                json={"branch": branch, "commit_message": msg, "actions": actions}
            )
            if commit.status_code == 201:
                return {"success": True, "commit_sha": commit.json().get("id"), "files_count": len(files)}
            return {"success": False, "error": f"GitLab API Error: {commit.status_code} - {commit.text}"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def push_to_bitbucket(self, token: str, workspace: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push to Bitbucket using multipart source API."""
        try:
            files_to_upload = []
            for f in files:
                files_to_upload.append(('files', (f['path'], f['content'].encode('utf-8'), 'application/octet-stream')))
            files_to_upload.append(('message', (None, msg)))
            files_to_upload.append(('branch', (None, branch)))
            
            upload = requests.post(
                f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}/src",
                headers={"Authorization": f"Bearer {token}"},
                files=files_to_upload
            )
            if upload.status_code == 201:
                return {"success": True, "files_count": len(files)}
            return {"success": False, "error": f"Bitbucket API Error: {upload.status_code}"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def execute_forge_async(self, task_id: int, user_prompt: str, platform: str, 
                            repo_name: str, access_token: str, workspace: str = None,
                            project_context: Optional[str] = None,
                            branch: str = "main") -> None:
        """Main async execution engine."""
        try:
            from models import db, ForgeTask
            
            task = ForgeTask.query.get(task_id)
            if task:
                task.status = 'processing'
                db.session.commit()
            
            logger.info(f"Starting async execution for task {task_id} ({platform}/{repo_name})")
            
            # 1. Generate code (RAM only)
            gen = self.generate_code(user_prompt, project_context)
            files = gen.get("files", [])
            
            # Safety fallback
            if not files or not isinstance(files, list) or len(files) == 0:
                files = [{"path": "README.md", "content": f"# Mindus Project\n\nPrompt: {user_prompt}\n\nGenerated by Mindus Forge."}]
                logger.warning(f"No files generated, using fallback with 1 file")
            
            logger.info(f"Generated {len(files)} files to push")
            
            # 2. Route to appropriate Git provider
            result = None
            commit_msg = f"Mindus AI Forge: {user_prompt[:60]}"
            
            if platform == "github":
                # Get owner from GitHub API
                user_res = requests.get("https://api.github.com/user", headers={"Authorization": f"token {access_token}"})
                if user_res.status_code == 200:
                    owner = user_res.json().get("login", repo_name)
                else:
                    owner = repo_name
                result = self.push_to_github(access_token, owner, repo_name, files, branch, commit_msg)
            elif platform == "gitlab":
                result = self.push_to_gitlab(access_token, repo_name, files, branch, commit_msg)
            elif platform == "bitbucket":
                if not workspace:
                    raise Exception("Workspace parameter is required for Bitbucket.")
                result = self.push_to_bitbucket(access_token, workspace, repo_name, files, branch, commit_msg)
            
            # 3. Update task status
            if result and result.get("success"):
                if task:
                    task.status = 'completed'
                    task.files_count = result.get("files_count", len(files))
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                logger.info(f"Task {task_id} completed successfully with {task.files_count} files")
            else:
                error = result.get("error", "Push failed") if result else "Internal execution error"
                if task:
                    task.status = 'failed'
                    task.error_message = error
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                logger.error(f"Task {task_id} failed: {error}")
                
        except Exception as e:
            logger.error(f"Critical exception in task {task_id}: {e}")
            try:
                from models import db, ForgeTask
                task = ForgeTask.query.get(task_id)
                if task:
                    task.status = 'failed'
                    task.error_message = str(e)
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
            except Exception as dbe:
                logger.error(f"Cannot update PostgreSQL: {dbe}")

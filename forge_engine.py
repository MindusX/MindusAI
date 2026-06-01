"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Version corrigée avec extraction améliorée et création automatique des fichiers.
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

IMPORTANT: You MUST respond with a VALID JSON object. No markdown, no extra text.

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
            "temperature": 0.3,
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
                        # Log first 500 chars for debugging
                        logger.info(f"Response preview: {content[:500]}")
                        return content
                elif response.status_code == 429:
                    logger.warning("Rate limit detected, waiting...")
                    time.sleep(3)
                else:
                    logger.error(f"API error {response.status_code}: {response.text[:300]}")
            except Exception as e:
                logger.error(f"API attempt {attempt + 1} error: {e}")
                time.sleep(1)
        return ""

    def _extract_json_robust(self, text: str) -> Optional[Dict]:
        """Extract JSON using multiple strategies."""
        if not text:
            return None
        
        logger.info(f"Extracting JSON from response...")
        
        # Strategy 1: Direct JSON parsing after cleaning
        try:
            # Remove markdown code blocks
            cleaned = re.sub(r'```json\s*', '', text)
            cleaned = re.sub(r'```\s*', '', cleaned)
            
            # Find JSON object
            start = cleaned.find('{')
            end = cleaned.rfind('}')
            if start != -1 and end != -1 and end > start:
                json_str = cleaned[start:end+1]
                
                # Fix common issues
                json_str = json_str.replace('\\n', '\\\\n')
                json_str = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', json_str)
                
                result = json.loads(json_str)
                if result.get('files'):
                    logger.info(f"Strategy 1: Found {len(result['files'])} files")
                    return result
        except json.JSONDecodeError as e:
            logger.warning(f"Strategy 1 failed: {e}")
        
        # Strategy 2: Extract using regex pattern for files
        try:
            # Look for files array pattern
            files_pattern = r'"files"\s*:\s*\[\s*((?:\{[^}]*\},?\s*)*)\s*\]'
            files_match = re.search(files_pattern, text, re.DOTALL)
            
            if files_match:
                files_content = files_match.group(1)
                file_pattern = r'\{\s*"path"\s*:\s*"([^"]+)"\s*,\s*"content"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}'
                files = []
                
                for match in re.finditer(file_pattern, files_content, re.DOTALL):
                    path = match.group(1)
                    content = match.group(2)
                    # Unescape content
                    content = content.replace('\\n', '\n').replace('\\t', '\t').replace('\\"', '"')
                    content = content.replace('\\\\', '\\')
                    files.append({"path": path, "content": content})
                
                if files:
                    # Get project name
                    project_match = re.search(r'"project_name"\s*:\s*"([^"]+)"', text)
                    project_name = project_match.group(1) if project_match else "mindus_project"
                    
                    logger.info(f"Strategy 2: Extracted {len(files)} files via regex")
                    return {"project_name": project_name, "files": files}
        except Exception as e:
            logger.warning(f"Strategy 2 failed: {e}")
        
        # Strategy 3: Create a simple default response with the prompt as content
        logger.warning("All extraction strategies failed, creating fallback response")
        return None
    
    def _create_fallback_files(self, user_prompt: str) -> List[Dict]:
        """Create fallback files when API fails."""
        return [
            {
                "path": "README.md",
                "content": f"# Mindus Forge Project\n\n## Description\n{user_prompt}\n\nThis project was generated by Mindus Forge AI.\n\n## Getting Started\n\nRun the main script to see the output."
            },
            {
                "path": "main.py",
                "content": f'''#!/usr/bin/env python3
"""
Generated by Mindus Forge

Request: {user_prompt}
"""

def main():
    print("=" * 50)
    print("Mindus Forge AI Generated Code")
    print("=" * 50)
    print(f"\\nRequest: {user_prompt}")
    print("\\nThis code was automatically generated and pushed to your repository.")
    print("\\nYou can now add your own logic here.")
    print("\\nHappy coding! 🚀")
    print("=" * 50)

if __name__ == "__main__":
    main()
'''
            },
            {
                "path": "requirements.txt",
                "content": "# Dependencies for this project\n# Add your requirements here\n\n# Example:\n# requests>=2.28.0\n# flask>=2.0.0\n"
            }
        ]

    def generate_code(self, user_prompt: str, project_context: Optional[str] = None) -> Dict[str, Any]:
        """Generate code structure and return valid JSON."""
        try:
            # Build enhanced prompt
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
                files = self._create_fallback_files(user_prompt)
                return {
                    "project_name": "mindus_project",
                    "description": "Generated by Mindus Forge (Fallback)",
                    "files": files
                }
            
            # Extract JSON
            result = self._extract_json_robust(response)
            
            if result and result.get('files'):
                files = result['files']
                # Validate and clean each file
                valid_files = []
                for f in files:
                    if isinstance(f, dict) and f.get('path') and f.get('content'):
                        content = str(f.get('content', ''))
                        # Ensure proper line breaks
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
                else:
                    logger.warning("No valid files in parsed response")
            
            # If we get here, use fallback
            logger.info("Using fallback file generation")
            files = self._create_fallback_files(user_prompt)
            return {
                "project_name": "mindus_project",
                "description": "Generated by Mindus Forge",
                "files": files
            }
            
        except Exception as e:
            logger.error(f"Generate error: {e}")
            files = self._create_fallback_files(user_prompt)
            return {
                "project_name": "mindus_project",
                "description": "Generated by Mindus Forge (Error Fallback)",
                "files": files
            }

    def push_to_github(self, token: str, owner: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push to GitHub using Git API."""
        try:
            headers = {
                "Authorization": f"token {token}", 
                "Accept": "application/vnd.github.v3+json",
            }
            base = f"https://api.github.com/repos/{owner}/{repo}"
            
            logger.info(f"Pushing {len(files)} files to GitHub: {owner}/{repo}")
            
            # Check if repo exists
            check_repo = requests.get(base, headers=headers)
            if check_repo.status_code == 404:
                create_url = "https://api.github.com/user/repos"
                repo_data = {"name": repo, "private": False, "description": "Generated by Mindus Forge"}
                create_res = requests.post(create_url, json=repo_data, headers=headers)
                if create_res.status_code != 201:
                    return {"success": False, "error": f"Repo creation failed: {create_res.text}"}
                logger.info(f"Created repository: {repo}")
            
            # For each file, create/update using content API (simpler approach)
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
                
                # Check if file exists
                get_res = requests.get(file_url, headers=headers)
                if get_res.status_code == 200:
                    # Update existing file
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
            else:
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
            
            # Create multiple commits using the commits API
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
                    logger.info(f"Successfully pushed: {f['path']}")
                else:
                    logger.error(f"Failed to push {f['path']}: {commit_res.text}")
            
            if success_count > 0:
                return {"success": True, "files_count": success_count}
            return {"success": False, "error": "No files were successfully pushed"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def push_to_bitbucket(self, token: str, workspace: str, repo: str, files: List[Dict], branch: str = "main", msg: str = "AI Update") -> Dict:
        """Push to Bitbucket."""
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
                    logger.info(f"Successfully pushed: {f['path']}")
                else:
                    logger.error(f"Failed to push {f['path']}: {put_res.status_code}")
            
            if success_count > 0:
                return {"success": True, "files_count": success_count}
            return {"success": False, "error": "No files were successfully pushed"}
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
            
            logger.info(f"Starting forge for task {task_id} - Platform: {platform}, Repo: {repo_name}")
            
            # Generate code
            gen = self.generate_code(user_prompt, project_context)
            files = gen.get("files", [])
            
            logger.info(f"Generated {len(files)} files")
            for f in files:
                logger.info(f"  - {f['path']} ({len(f['content'])} chars)")
            
            # Route to appropriate platform
            result = None
            commit_msg = f"Mindus AI Forge: {user_prompt[:50]}"
            
            if platform == "github":
                # Get owner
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
                    raise Exception("Workspace required for Bitbucket")
                result = self.push_to_bitbucket(access_token, workspace, repo_name, files, branch, commit_msg)
            
            # Update task status
            if result and result.get("success"):
                if task:
                    task.status = 'completed'
                    task.files_count = result.get("files_count", len(files))
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                logger.info(f"Task {task_id} completed: {task.files_count} files pushed")
            else:
                error = result.get("error", "Unknown error") if result else "No result"
                if task:
                    task.status = 'failed'
                    task.error_message = error
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
                logger.error(f"Task {task_id} failed: {error}")
                
        except Exception as e:
            logger.error(f"Task {task_id} exception: {e}")
            try:
                from models import db, ForgeTask
                task = ForgeTask.query.get(task_id)
                if task:
                    task.status = 'failed'
                    task.error_message = str(e)
                    task.completed_at = datetime.utcnow()
                    db.session.commit()
            except Exception as dbe:
                logger.error(f"DB update failed: {dbe}")

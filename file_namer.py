"""
Analyseur de contenu et générateur de noms de fichiers intelligents pour Mindus Forge.
Détecte le langage, le framework, et propose des noms pertinants basés sur le contenu.
"""

import re
import json
import logging
from typing import Dict, List, Optional, Tuple
from enum import Enum

logger = logging.getLogger(__name__)


class Language(Enum):
    PYTHON = "python"
    JAVASCRIPT = "javascript"
    TYPESCRIPT = "typescript"
    HTML = "html"
    CSS = "css"
    JSON = "json"
    YAML = "yaml"
    MARKDOWN = "markdown"
    SQL = "sql"
    BASH = "bash"
    DOCKERFILE = "dockerfile"
    PLAINTEXT = "text"


class Framework(Enum):
    FLASK = "flask"
    FASTAPI = "fastapi"
    DJANGO = "django"
    REACT = "react"
    VUE = "vue"
    ANGULAR = "angular"
    EXPRESS = "express"
    NONE = "none"


class FileType(Enum):
    ROUTE = "route"
    MODEL = "model"
    CONTROLLER = "controller"
    SERVICE = "service"
    MIDDLEWARE = "middleware"
    CONFIG = "config"
    TEST = "test"
    COMPONENT = "component"
    PAGE = "page"
    STYLE = "style"
    SCRIPT = "script"
    DOCUMENTATION = "documentation"
    SCHEMA = "schema"
    MIGRATION = "migration"
    UNKNOWN = "unknown"


class ContentAnalyzer:
    """Analyse le contenu d'un fichier pour en déduire son type, langage et rôle."""
    
    LANGUAGE_SIGNATURES = {
        Language.PYTHON: [
            r'^import\s+\w+', r'^from\s+\w+\s+import', r'def\s+\w+\s*\(', 
            r'class\s+\w+:', r'if\s+__name__\s*==\s*["\']__main__["\']'
        ],
        Language.JAVASCRIPT: [
            r'^const\s+\w+\s*=', r'^let\s+\w+\s*=', r'^var\s+\w+\s*=',
            r'function\s+\w+\s*\(', r'=>\s*{', r'^import\s+.*\s+from\s+[\'"]',
            r'^export\s+'
        ],
        Language.TYPESCRIPT: [
            r'^interface\s+\w+', r'^type\s+\w+\s*=', r':\s*(string|number|boolean|any)',
            r'^import\s+type'
        ],
        Language.HTML: [r'<!DOCTYPE\s+html>', r'<html', r'<head', r'<body', r'<div'],
        Language.CSS: [r'^[\w#\.\-\[\]]+\s*{', r'@media', r'@keyframes', r':root'],
        Language.JSON: [r'^\s*{', r'^\s*\[', r'"\w+"\s*:', r'^\s*}\s*$'],
        Language.YAML: [r'^[\w\-]+\s*:', r'^-\s+\w+', r'^\s+[\w\-]+\s*:'],
        Language.SQL: [r'^SELECT\s+', r'^INSERT\s+INTO', r'^CREATE\s+TABLE', r'^UPDATE\s+'],
        Language.BASH: [r'^#!/bin/bash', r'^#!/bin/sh', r'^export\s+\w+='],
        Language.MARKDOWN: [r'^#+\s+\w+', r'^```', r'^\*\*.*\*\*', r'^\[.*\]\(.*\)'],
    }
    
    FRAMEWORK_SIGNATURES = {
        Framework.FLASK: [r'from\s+flask\s+import', r'Flask\(__name__\)', r'@app\.route', r'@bp\.route'],
        Framework.FASTAPI: [r'from\s+fastapi\s+import', r'FastAPI\(\)', r'@app\.get', r'@app\.post'],
        Framework.DJANGO: [r'from\s+django\s+import', r'django\.apps', r'models\.Model', r'urlpatterns'],
        Framework.REACT: [r'import\s+React', r'useState', r'useEffect', r'export\s+default\s+function', r'<div\s+className='],
        Framework.VUE: [r'<template>', r'<script\s+setup', r'export\s+default\s+{', r'v-bind', r'v-model'],
        Framework.ANGULAR: [r'@Component', r'@NgModule', r'@Injectable', r'@Input'],
        Framework.EXPRESS: [r'express\(\)', r'app\.get\(', r'app\.post\(', r'app\.listen'],
    }
    
    ROLE_SIGNATURES = {
        FileType.ROUTE: [r'@app\.route', r'@router\.', r'@bp\.route', r'\.get\(', r'\.post\(', r'\.put\(', r'\.delete\('],
        FileType.MODEL: [r'class\s+\w+\(models\.Model\)', r'class\s+\w+\(Base\)', r'@dataclass', r'@entity', r'\.db\.Model'],
        FileType.TEST: [r'def\s+test_\w+', r'@pytest', r'import\s+pytest', r'unittest\.TestCase', r'describe\('],
        FileType.CONFIG: [r'^\[.+\]', r'^[\w\-]+\s*=\s*[\'"].+[\'"]', r'export\s+default\s+{', r'module\.exports'],
        FileType.COMPONENT: [r'export\s+default\s+function\s+\w+', r'const\s+\w+\s*=\s*\(.*\)\s*=>', r'function\s+\w+\s*\(.*\)\s*{.*return'],
        FileType.SERVICE: [r'class\s+\w+Service', r'@service', r'\.service\.', r'provide\('],
    }
    
    @classmethod
    def detect_language(cls, content: str) -> Language:
        """Détecte le langage de programmation du contenu."""
        content_lower = content.lower()[:2000]
        
        for language, patterns in cls.LANGUAGE_SIGNATURES.items():
            for pattern in patterns:
                if re.search(pattern, content_lower, re.IGNORECASE):
                    return language
        
        if content_lower.startswith('from ') or 'from ' in content_lower[:100]:
            return Language.DOCKERFILE
        
        return Language.PLAINTEXT
    
    @classmethod
    def detect_framework(cls, content: str, language: Language) -> Framework:
        """Détecte le framework utilisé dans le contenu."""
        content_lower = content.lower()[:3000]
        
        for framework, patterns in cls.FRAMEWORK_SIGNATURES.items():
            for pattern in patterns:
                if re.search(pattern, content_lower, re.IGNORECASE):
                    return framework
        
        return Framework.NONE
    
    @classmethod
    def detect_file_role(cls, content: str, filename: Optional[str] = None) -> FileType:
        """Détecte le rôle/fonction du fichier dans le projet."""
        content_lower = content.lower()[:2000]
        
        if filename:
            filename_lower = filename.lower()
            if 'test' in filename_lower:
                return FileType.TEST
            if 'config' in filename_lower or 'settings' in filename_lower:
                return FileType.CONFIG
            if 'route' in filename_lower or 'router' in filename_lower:
                return FileType.ROUTE
            if 'model' in filename_lower:
                return FileType.MODEL
            if 'service' in filename_lower:
                return FileType.SERVICE
        
        for role, patterns in cls.ROLE_SIGNATURES.items():
            for pattern in patterns:
                if re.search(pattern, content_lower, re.IGNORECASE):
                    return role
        
        return FileType.UNKNOWN
    
    @classmethod
    def extract_main_entity(cls, content: str, language: Language) -> Optional[str]:
        """Extrait le nom de l'entité principale (fonction, classe, composant)."""
        
        if language == Language.PYTHON:
            class_match = re.search(r'class\s+(\w+)', content)
            if class_match:
                return class_match.group(1)
            func_match = re.search(r'def\s+(\w+)\s*\(', content)
            if func_match:
                return func_match.group(1)
                
        elif language in [Language.JAVASCRIPT, Language.TYPESCRIPT]:
            component_match = re.search(r'(?:export\s+default\s+function\s+|const\s+|function\s+)(\w+)(?:\s*[=({])', content)
            if component_match:
                return component_match.group(1)
            class_match = re.search(r'class\s+(\w+)', content)
            if class_match:
                return class_match.group(1)
                
        elif language == Language.HTML:
            title_match = re.search(r'<title[^>]*>([^<]+)</title>', content, re.IGNORECASE)
            if title_match:
                return title_match.group(1).strip().lower().replace(' ', '_')
                
        elif language == Language.MARKDOWN:
            title_match = re.search(r'^#\s+(.+)$', content, re.MULTILINE)
            if title_match:
                return title_match.group(1).strip().lower().replace(' ', '_')
        
        return None


class FileNameGenerator:
    """Génère des noms de fichiers intelligents basés sur l'analyse du contenu."""
    
    EXTENSIONS = {
        Language.PYTHON: ".py",
        Language.JAVASCRIPT: ".js",
        Language.TYPESCRIPT: ".ts",
        Language.HTML: ".html",
        Language.CSS: ".css",
        Language.JSON: ".json",
        Language.YAML: ".yml",
        Language.MARKDOWN: ".md",
        Language.SQL: ".sql",
        Language.BASH: ".sh",
        Language.DOCKERFILE: "",
        Language.PLAINTEXT: ".txt",
    }
    
    FOLDER_STRUCTURE = {
        FileType.ROUTE: "routes/",
        FileType.MODEL: "models/",
        FileType.CONTROLLER: "controllers/",
        FileType.SERVICE: "services/",
        FileType.MIDDLEWARE: "middleware/",
        FileType.CONFIG: "config/",
        FileType.TEST: "tests/",
        FileType.COMPONENT: "components/",
        FileType.PAGE: "pages/",
        FileType.STYLE: "styles/",
        FileType.SCHEMA: "schemas/",
        FileType.MIGRATION: "migrations/",
        FileType.DOCUMENTATION: "docs/",
        FileType.SCRIPT: "scripts/",
        FileType.UNKNOWN: "",
    }
    
    @classmethod
    def generate_filename(cls, content: str, index: int, project_context: str = "") -> Dict[str, str]:
        """Génère un nom de fichier intelligent."""
        
        language = ContentAnalyzer.detect_language(content)
        framework = ContentAnalyzer.detect_framework(content, language)
        role = ContentAnalyzer.detect_file_role(content)
        main_entity = ContentAnalyzer.extract_main_entity(content, language)
        
        base_name = cls._generate_base_name(content, language, role, main_entity, index, project_context)
        base_name = cls._sanitize_filename(base_name)
        
        extension = cls.EXTENSIONS.get(language, ".txt")
        if language == Language.DOCKERFILE:
            filename = "Dockerfile"
        else:
            filename = f"{base_name}{extension}"
        
        folder = cls.FOLDER_STRUCTURE.get(role, "")
        
        if framework == Framework.REACT and role == FileType.COMPONENT:
            folder = "components/"
            if language == Language.TYPESCRIPT:
                extension = ".tsx"
                filename = f"{base_name}.tsx"
            else:
                extension = ".jsx"
                filename = f"{base_name}.jsx"
        
        elif framework == Framework.VUE and role == FileType.COMPONENT:
            filename = f"{base_name}.vue"
            extension = ".vue"
            folder = "components/"
        
        elif framework == Framework.FLASK or framework == Framework.FASTAPI:
            if role == FileType.ROUTE:
                folder = "routes/"
            elif role == FileType.MODEL:
                folder = "models/"
            elif role == FileType.SCHEMA:
                folder = "schemas/"
        
        return {
            'filename': filename,
            'folder': folder,
            'extension': extension,
            'full_path': f"{folder}{filename}",
            'language': language.value,
            'framework': framework.value,
            'role': role.value,
            'main_entity': main_entity or ''
        }
    
    @classmethod
    def _generate_base_name(cls, content: str, language: Language, role: FileType, 
                            main_entity: Optional[str], index: int, project_context: str) -> str:
        """Génère le nom de base du fichier."""
        
        if main_entity:
            if language == Language.PYTHON:
                main_entity = re.sub(r'(?<!^)(?=[A-Z])', '_', main_entity).lower()
            return main_entity.lower()
        
        role_names = {
            FileType.ROUTE: "routes",
            FileType.MODEL: "model",
            FileType.TEST: "test",
            FileType.CONFIG: "config",
            FileType.COMPONENT: "component",
            FileType.PAGE: "page",
            FileType.STYLE: "style",
            FileType.SERVICE: "service",
            FileType.SCHEMA: "schema",
            FileType.MIGRATION: "migration",
            FileType.DOCUMENTATION: "readme",
            FileType.SCRIPT: "script",
        }
        
        if role in role_names:
            return f"{role_names[role]}_{index}"
        
        if language == Language.MARKDOWN and ("readme" in content[:100].lower() or "documentation" in content[:100].lower()):
            return "README"
        
        if "env" in content[:100].lower() and "=" in content:
            return ".env.example"
        
        if re.search(r'^[\w\-]+==[\d\.]+$', content, re.MULTILINE):
            return "requirements"
        
        if '"name"' in content and '"dependencies"' in content:
            return "package.json"
        
        if 'version:' in content[:100] and 'services:' in content[:200]:
            return "docker-compose"
        
        return f"file_{index}"
    
    @classmethod
    def _sanitize_filename(cls, filename: str) -> str:
        """Nettoie le nom de fichier des caractères invalides."""
        filename = re.sub(r'[^a-zA-Z0-9\-_.]', '_', filename)
        filename = re.sub(r'_+', '_', filename)
        filename = filename.strip('_')
        if len(filename) > 50:
            filename = filename[:50]
        return filename


class PromptEnhancer:
    """Améliore le prompt IA pour inclure le nommage intelligent des fichiers."""
    
    @classmethod
    def enhance_generation_prompt(cls, user_prompt: str, project_context: str = "") -> str:
        """Enrichit le prompt utilisateur avec des instructions spécifiques pour le nommage."""
        
        enhancement = """
IMPORTANT - RÈGLES DE NOMMAGE DES FICHIERS :
Pour chaque fichier que tu génères, tu DOIS respecter ces règles :

1. Noms intelligents basés sur le contenu :
   - Route API : routes/{resource}_routes.py (ex: routes/user_routes.py)
   - Modèle DB : models/{entity}_model.py (ex: models/user_model.py)
   - Composant React : components/{ComponentName}.jsx (ex: components/UserProfile.jsx)
   - Page HTML : pages/{page_name}.html (ex: pages/login.html)
   - Test : tests/test_{module}.py (ex: tests/test_auth.py)
   - Documentation : README.md
   - Configuration : config/settings.py ou config/app.config.js

2. Structure de dossiers à utiliser :
   - routes/ pour les routes API
   - models/ pour les modèles de données
   - components/ pour les composants UI
   - pages/ pour les pages HTML
   - tests/ pour les tests
   - config/ pour les configurations
   - docs/ pour la documentation
   - services/ pour les services métier

3. Extensions correctes :
   - Python → .py
   - JavaScript → .js
   - TypeScript → .ts
   - React → .jsx ou .tsx
   - Vue → .vue
   - HTML → .html
   - CSS → .css
   - Markdown → .md
   - JSON → .json

4. Exemple de structure JSON valide :
{
  "files": [
    {"path": "routes/user_routes.py", "content": "..."},
    {"path": "models/user_model.py", "content": "..."},
    {"path": "tests/test_user_routes.py", "content": "..."},
    {"path": "README.md", "content": "..."}
  ]
}

5. NE JAMAIS utiliser : file_1.py, script_2.js, temp.html, test.txt

Applique ces règles STRICTEMENT.
"""
        
        return user_prompt + enhancement


def post_process_files(files: List[Dict], project_context: str = "") -> List[Dict]:
    """Analyse et corrige les noms de fichiers générés par l'IA."""
    processed_files = []
    
    for idx, file in enumerate(files):
        content = file.get('content', '')
        current_path = file.get('path', '')
        
        generic_patterns = [
            r'^file_\d+\.\w+$',
            r'^script_\d+\.\w+$',
            r'^temp\d*\.\w+$',
            r'^test\d*\.\w+$',
            r'^file_1\.text$',
        ]
        
        is_generic = False
        for pattern in generic_patterns:
            if re.match(pattern, current_path, re.IGNORECASE):
                is_generic = True
                break
        
        if is_generic or not current_path:
            name_info = FileNameGenerator.generate_filename(content, idx + 1, project_context)
            new_path = name_info['full_path']
            logger.info(f"Renommage: {current_path} → {new_path}")
            processed_files.append({
                'path': new_path,
                'content': content,
                '_metadata': name_info
            })
        else:
            processed_files.append(file)
    
    return processed_files

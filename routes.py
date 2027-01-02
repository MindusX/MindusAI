"""
Routes - Routes de l'application MindusForge
Contient uniquement les routes qui communiquent avec l'interface.
La logique métier est dans handlers.py
Version migrée vers PostgreSQL avec gestion des sessions de chat et tokens personnels (PAT)
Avec support Device Flow pour GitHub, GitLab et Bitbucket
AVEC ROUTE VIP ET ADMIN DASHBOARD
AVEC ANALYSE INTELLIGENTE DE DÉPÔTS GIT (IMPORT SANS CHARGEMENT AUTOMATIQUE)
ET EXTRACTION INTELLIGENTE DES FICHIERS DEPUIS LES REPONSES IA
AVEC NOUVELLE ROUTE D'EXTRACTION DE STRUCTURE POUR LE PUSH
AVEC ROUTE POUR RÉCUPÉRER LES CONVERSATIONS (BARRE LATÉRALE)
AVEC ROUTE POUR RÉCUPÉRER L'HISTORIQUE D'UNE CONVERSATION
AVEC ROUTE CONTACT (PAGE DE CONTACT)
AVEC ROUTE API CONTACT SUBMIT (SAUVEGARDE EN BASE DE DONNÉES)
AVEC SUPPORT DU NIVEAU DE GÉNÉRATION (Fast / Pro / Advanced)
AVEC SYSTÈME DE NOTIFICATIONS COMPLET
AVEC VÉRIFICATION DES DROITS POUR LES NIVEAUX DE GÉNÉRATION
AVEC PERSISTANCE DU NIVEAU DE GÉNÉRATION PRÉFÉRÉ DE L'UTILISATEUR
🆕 NOUVEAU: ROUTES POUR LA FONCTIONNALITÉ "CONTINUER" (GÉNÉRATION PAR CHUNKS)
🆕 CHUNK SIZE PASSÉ À 1000 TOKENS
🆕🆕 NOUVEAU: ROUTES POUR LA MESSAGERIE DIRECTE (PAGES HTML)
🆕🆕🆕 NOUVEAU: ROUTES POUR LE SYSTÈME DE PROFIL (PAGES HTML)
🆕🆕🆕🆕 NOUVEAU: ROUTE ADMIN POUR INITIALISER LES PROFILS DES UTILISATEURS EXISTANTS
🆕🆕🆕🆕🆕 NOUVEAU: ROUTES POUR LE SYSTÈME D'OFFRES D'EMPLOI (PAGES HTML)
🆕🆕🆕🆕🆕🆕 NOUVEAU: ROUTES ADMIN POUR LA VALIDATION DES JOBS (ONGLET ADMIN)
🆕🆕🆕🆕🆕🆕🆕 NOUVEAU: ROUTE ADMIN POUR CRÉATION AUTOMATIQUE DE JOBS
🆕🆕🆕🆕🆕🆕🆕🆕 NOUVEAU: ROUTE POUR LA PAGE DES CANDIDATS (JOB APPLICANTS)
🆕🆕🆕🆕🆕🆕🆕🆕🆕 PHASE 4: ROUTES HTML POUR L'AI SITE BUILDER + PRESETS
🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕 NOUVEAU: RENDU DYNAMIQUE DES MINI-SITES IA SUR /jobs/<id>
🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕 PHASE 9 : GESTION DES ÉTATS DRAFT / PENDING / PUBLISHED
    - Les drafts ne déclenchent PAS le rendu IA (même si template existe)
    - Les jobs pending/rejected ne sont pas accessibles aux visiteurs
    - Tracking des vues uniquement sur les jobs actifs et validés
    - admin_status transmis au template pour affichage côté frontend
🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕 OAUTH INDPNS (ÉCOSYSTÈME) :
    - oauth_login(platform='indpns') : construit l'URL OIDC + PKCE
    - oauth_callback(platform='indpns') : échange code → tokens → userinfo
    - oauth_login/oauth_callback(platform='google') : OIDC + PKCE, voir google_auth.py

🔥 MODEL CATALOG (Phase 1) :
    - POST /api/gemini/chat/message         → lit model_id et le passe à ChatEngine
    - POST /api/gemini/chat/message/stream  → lit model_id et le passe à ChatEngine
    - POST /api/repositories/analyze-full   → lit model_id et le passe à ChatEngine
    - Fallback rétro-compatible : accepte 'model_id' (nouveau) ET 'model' (ancien)

⚠️ IMPORTANT — DÉPLACEMENTS :
    - Le blueprint `jobs_bp` est maintenant enregistré dans app.py → register_blueprints()
    - Les routes /api/user/api-keys sont maintenant dans api_keys_routes.py
    - Ne PAS les redéfinir ici → conflits Flask
"""

from flask import render_template, redirect, url_for, session, request, jsonify, Response, stream_with_context, abort
from datetime import datetime
import json
import uuid
import logging
import secrets
import requests
import re
import html as html_module
from urllib.parse import urlencode

import git_tokens
from email_registry import EmailAlreadyUsed
from handlers import (
    login_required, get_oauth_config, generate_state_token, validate_state_token,
    create_or_update_user, get_user_email, get_user_repos, get_user_repositories,
    get_user_repositories_multi, get_user_repositories_for_user, get_user_repositories_report,
    init_engines, get_forge_engine, get_chat_engine, update_oauth_config,
    save_chat_message, get_conversation_history, get_conversation_messages_for_ai,
    get_user_conversations, delete_conversation, delete_all_user_conversations,
    update_conversation_title, OAUTH_CONFIG, get_user_info_from_platform,
    get_user_full_profile, get_baserow_headers, sync_chat_sessions,
    verify_github_pat_token, save_user_pat_token, get_user_pat_token,
    delete_user_pat_token, get_user_pat_info, is_admin_user,
    # NOUVELLES FONCTIONS POUR ANALYSE INTELLIGENTE DE DÉPÔTS
    get_user_all_repositories, fetch_repository_contents, format_repository_for_analysis,
    get_repository_structure, get_single_file_content, get_repository_summary,
    # FONCTIONS POUR LES NOTIFICATIONS
    is_authorized_admin,
    # ============================================================
    # FONCTIONS POUR LA GESTION DES NIVEAUX DE GÉNÉRATION
    # ============================================================
    enforce_generation_level,
    can_use_generation_level,
    is_paid_user,
    get_max_allowed_level,
    get_user_plan_type,
    # ============================================================
    # NOUVELLES FONCTIONS POUR LA PERSISTANCE DU NIVEAU
    # ============================================================
    get_user_generation_level,
    set_user_generation_level,
    get_effective_generation_level,
    # ============================================================
    # 🆕🆕🆕 HELPERS PKCE + INDPNS
    # ============================================================
    generate_pkce_pair,
    build_indpns_authorize_url,
    exchange_indpns_code_for_tokens,
)

# Importer les nouveaux modules
from api_keys_handlers import (
    generate_api_key, create_api_key_in_baserow, get_user_api_keys,
    delete_api_key_in_baserow, update_last_access, validate_api_key
)
from settings_handlers import (
    get_user_settings_from_baserow, update_user_settings_in_baserow, get_default_settings
)

# Importer les modèles PostgreSQL
from models import db, User, ChatSession, ChatMessage, ForgeTask, UserPersonalToken, ContactMessage, GenerationTask, UserProfile, UserSkill, UserExperience, UserEducation, UserRecommendation, UserConnection, JobOffer, JobApplication, JobSiteTemplate

# Importer les handlers de notifications
from notification_handlers import (
    create_notification,
    create_forge_notification,
    create_contact_message_notification,
    get_user_notifications,
    get_unread_count,
    mark_notification_as_read,
    mark_all_notifications_as_read,
    delete_notification,
    delete_all_notifications
)

# ============================================================
# 🆕 IMPORTER LES HANDLERS DE GÉNÉRATION PAR CHUNKS
# ============================================================
from generation_handlers import (
    create_generation_task,
    get_generation_task,
    get_generation_task_by_id,
    generate_next_chunk,
    get_task_status,
    cancel_generation_task,
    delete_generation_task
)

# ============================================================
# 🆕🆕🆕 IMPORTER LES HANDLERS JOBS (mais PAS le blueprint jobs_bp)
# ============================================================
# ⚠️ Le blueprint jobs_bp est maintenant enregistré dans app.py → register_blueprints()
# ⚠️ NE PAS l'importer ici → cela créait un double enregistrement.
from job_handlers import (
    create_job_offer,
    get_job_offer,
    get_all_job_offers,
    update_job_offer,
    delete_job_offer,
    get_job_offer_stats,
    apply_to_job,
    get_application,
    get_applications_for_job,
    get_user_applications,
    update_application_status,
    withdraw_application,
    get_all_applications_admin,
    toggle_job_offer_premium,
    get_job_offer_analytics,
    get_work_model_options,
    get_job_type_options,
    get_application_status_options,
    get_salary_currency_options,
    # 🆕🆕🆕 PHASE 4 : AI SITE GENERATOR (pour la page ai-builder)
    get_job_site_template,
    get_available_presets,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def _git_platform_for_request(payload=None):
    """
    Plateforme Git visée par la requête : paramètre `platform` (envoyé par le front avec le dépôt choisi),
    sinon plateforme de connexion. Retourne '' si aucune plateforme Git valable (ex. connexion Indpns).
    """
    raw = ''
    try:
        if payload and hasattr(payload, 'get'):
            raw = (payload.get('platform') or '')
        if not raw:
            raw = request.args.get('platform') or ''
    except Exception:
        raw = ''
    platform = (raw or session.get('user_platform') or '').strip().lower()
    return platform if platform in git_tokens.GIT_PLATFORMS else ''


def _open_repo_or_error(payload, repo_full_name):
    """
    Trouve le jeton (personnel, plugin ou OAuth) qui peut réellement lire ce dépôt.
    Retourne (platform, token, None) si OK, sinon (platform, None, (json_response, http_status)).
    Remplace l'ancien « token personnel sinon OAuth » qui échouait sur les dépôts privés.
    """
    user_id = session.get('user_id')
    if not user_id:
        return '', None, (jsonify({'success': False, 'error': 'User not authenticated'}), 401)

    platform = _git_platform_for_request(payload)
    if not platform:
        return '', None, (jsonify({
            'success': False,
            'error': 'No Git platform connected. Open the Install page to connect GitHub, GitLab or Bitbucket.',
            'code': 'no_platform',
            'connect_url': '/integrations'
        }), 400)

    session_platform = session.get('user_platform')
    oauth_token = session.get('access_token') if platform == session_platform else None
    try:
        git_tokens.sync_user_git_tokens(user_id)
    except Exception as sync_err:
        logger.warning(f"sync tokens ignorée: {sync_err}")

    res = git_tokens.resolve_repo_token(user_id, platform, repo_full_name, oauth_token)
    if not res.get('ok'):
        return platform, None, (jsonify({
            'success': False,
            'error': res.get('error') or 'Repository is not accessible',
            'code': res.get('code', 'no_access'),
            'platform': platform,
        }), res.get('http_status', 404))
    return platform, res['token'], None


def _repo_notes_flat(meta):
    """Aplatit les notes de diagnostic de toutes les plateformes pour le front."""
    notes = []
    for plat, m in (meta or {}).items():
        for n in (m.get('notes') or []):
            notes.append({**n, 'platform': plat})
    return notes


def _extract_model_id_from_payload(data: dict) -> str:
    """
    Extrait le model_id d'un payload JSON.

    Accepte (par ordre de priorité) :
      1. 'model_id' → nouveau nom canonique
      2. 'model'    → ancien nom utilisé par mindus_forge.html (rétro-compatible)

    Retourne :
      - str si un des deux champs est présent et non vide
      - None sinon (ChatEngine utilisera le modèle par défaut)
    """
    if not isinstance(data, dict):
        return None
    for key in ('model_id', 'model'):
        value = data.get(key)
        if value and isinstance(value, str) and value.strip():
            return value.strip()
    return None


def get_user_email_directly_from_baserow(app, user_id):
    """
    Récupère l'email directement depuis PostgreSQL (sans passer par la session)
    Version corrigée pour utiliser SQLAlchemy
    """
    try:
        user = User.query.get(user_id)
        
        if not user:
            logger.error(f"Utilisateur {user_id} non trouvé dans PostgreSQL")
            return None
        
        # Priorité à Custom_Email, sinon Email
        email = user.custom_email or user.email
        
        # Filtrer les emails noreply GitHub
        if email and '@users.noreply.github.com' in email:
            logger.info(f"Email noreply GitHub ignoré: {email}")
            return None
        
        if email and email != '':
            logger.info(f"Email récupéré directement de PostgreSQL: {email}")
            return email
        
        logger.info(f"Aucun email trouvé pour user {user_id}")
        return None
    except Exception as e:
        logger.error(f"Exception récupération email directe: {str(e)}")
        return None


def extract_files_from_ai_response(response_content: str) -> list:
    """
    Extrait les fichiers d'une réponse IA en RESPECTANT STRICTEMENT les noms donnés par l'IA.
    
    PRIORITÉS (de la plus fiable à la moins fiable):
    1. Blocs markdown avec titre explicite: ## Fichier: chemin/vers/fichier.py
    2. Blocs de code avec nom dans l'en-tête: ```python:routes/user_routes.py
    3. Bloc JSON complet: ```json\n{"files": [...]}\n```
    4. Bloc JSON inline (sans backticks)
    5. Fallback avec détection intelligente (NE RENOMME JAMAIS si un nom est trouvé)
    
    Returns:
        Liste de dictionnaires avec 'path' et 'content'
    """
    files = []
    
    # ============================================================
    # NETTOYAGE INITIAL: Supprimer les commentaires JSON et numéros de ligne
    # ============================================================
    def clean_json_string(json_str):
        """Nettoie les commentaires JSON (// et /* */)"""
        json_str = re.sub(r'//.*?$', '', json_str, flags=re.MULTILINE)
        json_str = re.sub(r'/\*.*?\*/', '', json_str, flags=re.DOTALL)
        return json_str
    
    def clean_line_numbers(content):
        """Supprime les numéros de ligne en début de ligne"""
        return re.sub(r'^\d+\s+', '', content, flags=re.MULTILINE)
    
    # ============================================================
    # FORMAT 1: Blocs markdown avec titre explicite (PLUS FIABLE)
    # ============================================================
    markdown_file_pattern = r'##\s*Fichier\s*:\s*([^\n]+)\n+```(\w*)\n([\s\S]*?)```'
    matches = re.findall(markdown_file_pattern, response_content, re.IGNORECASE)
    
    for filepath, lang, code in matches:
        if filepath and filepath.strip():
            cleaned_code = clean_line_numbers(code.strip())
            files.append({
                'path': filepath.strip(),
                'content': cleaned_code
            })
            logger.info(f"📄 [Markdown] Fichier original: {filepath.strip()}")
    
    if files:
        logger.info(f"✅ {len(files)} fichier(s) extraits des blocs markdown avec titre")
        return files
    
    # ============================================================
    # FORMAT 2: Blocs de code avec nom dans l'en-tête
    # ============================================================
    named_code_pattern = r'```(\w+):([^\n]+)\n([\s\S]*?)```'
    matches = re.findall(named_code_pattern, response_content)
    
    for lang, filepath, code in matches:
        if filepath and filepath.strip():
            cleaned_code = clean_line_numbers(code.strip())
            files.append({
                'path': filepath.strip(),
                'content': cleaned_code
            })
            logger.info(f"📄 [Named] Fichier original: {filepath.strip()}")
    
    if files:
        logger.info(f"✅ {len(files)} fichier(s) extraits des blocs nommés")
        return files
    
    # ============================================================
    # FORMAT 3: Bloc JSON complet
    # ============================================================
    json_pattern = r'```json\s*\n([\s\S]*?)\n```'
    json_matches = re.findall(json_pattern, response_content)
    
    for json_str in json_matches:
        try:
            cleaned_json = clean_json_string(json_str.strip())
            data = json.loads(cleaned_json)
            if 'files' in data and isinstance(data['files'], list):
                for file_data in data['files']:
                    if file_data.get('path') and file_data.get('content') is not None:
                        path = file_data['path'].strip()
                        content = clean_line_numbers(str(file_data['content']))
                        files.append({'path': path, 'content': content})
                        logger.info(f"📄 [JSON] Fichier original: {path}")
                if files:
                    logger.info(f"✅ {len(files)} fichier(s) extraits du JSON")
                    return files
        except json.JSONDecodeError as e:
            logger.warning(f"Erreur parsing JSON: {e}")
            continue
    
    # ============================================================
    # FORMAT 4: Bloc JSON inline (sans backticks)
    # ============================================================
    json_inline_match = re.search(r'\{[\s\S]*?"files"[\s\S]*?\[[\s\S]*?\][\s\S]*?\}', response_content)
    if json_inline_match:
        try:
            cleaned_json = clean_json_string(json_inline_match.group())
            data = json.loads(cleaned_json)
            if 'files' in data and isinstance(data['files'], list):
                for file_data in data['files']:
                    if file_data.get('path') and file_data.get('content') is not None:
                        path = file_data['path'].strip()
                        content = clean_line_numbers(str(file_data['content']))
                        files.append({'path': path, 'content': content})
                        logger.info(f"📄 [JSON Inline] Fichier original: {path}")
                if files:
                    logger.info(f"✅ {len(files)} fichier(s) extraits du JSON inline")
                    return files
        except json.JSONDecodeError as e:
            logger.warning(f"Erreur parsing JSON inline: {e}")
    
    # ============================================================
    # FORMAT 5: Blocs de code simples (avec détection intelligente)
    # ============================================================
    simple_pattern = r'```(\w*)\n([\s\S]*?)```'
    simple_matches = re.findall(simple_pattern, response_content)
    
    for idx, (language, code) in enumerate(simple_matches):
        cleaned_code = clean_line_numbers(code.strip())
        
        context_before = response_content[:response_content.find(f'```{language}')] if response_content.find(f'```{language}') > 0 else ''
        
        filename_match = re.search(r'([\w\-/]+\.\w+)[\s\n]*```', context_before, re.IGNORECASE)
        if filename_match:
            filename = filename_match.group(1).strip()
            files.append({'path': filename, 'content': cleaned_code})
            logger.info(f"📄 [Simple/Context] Fichier détecté: {filename}")
        else:
            detection = smart_file_detection(cleaned_code, language or 'text')
            files.append({'path': detection['path'], 'content': cleaned_code})
            logger.info(f"📄 [Simple/Fallback] Fichier: {detection['path']}")
    
    if files:
        logger.info(f"✅ {len(files)} fichier(s) extraits en fallback")
        return files
    
    logger.warning("⚠️ Aucun fichier extrait de la réponse IA")
    return files


def smart_file_detection(code: str, language: str) -> dict:
    """Détection intelligente du type de fichier pour générer un nom approprié."""
    code_lower = code.lower()
    
    if re.search(r'@app\.route|@router\.|@bp\.route|\.get\(|\.post\(|\.put\(|\.delete\(', code_lower):
        resource = extract_resource_name(code)
        if language == 'python':
            return {'path': f'routes/{resource}_routes.py', 'type': 'route'}
        else:
            return {'path': f'routes/{resource}.js', 'type': 'route'}
    
    if re.search(r'class\s+\w+\(.*Model\)|Column\(|Table\(|db\.Model', code_lower):
        model_name = extract_class_name(code) or 'base'
        if language == 'python':
            return {'path': f'models/{model_name}_model.py', 'type': 'model'}
        else:
            return {'path': f'models/{model_name}.model.js', 'type': 'model'}
    
    if re.search(r'import\s+React|useState|useEffect|export\s+default\s+function', code_lower):
        component_name = extract_component_name(code) or 'Component'
        ext = '.tsx' if 'typescript' in language or 'tsx' in language else '.jsx'
        return {'path': f'components/{component_name}{ext}', 'type': 'react'}
    
    if re.search(r'def test_|@pytest|describe\(|it\(|test\(', code_lower):
        test_name = extract_test_name(code) or 'module'
        if language == 'python':
            return {'path': f'tests/test_{test_name}.py', 'type': 'test'}
        else:
            return {'path': f'tests/{test_name}.test.js', 'type': 'test'}
    
    if language == 'markdown' and re.search(r'^#\s+\w+', code, re.MULTILINE):
        return {'path': 'README.md', 'type': 'doc'}
    
    if re.search(r'config|settings|\.env', code_lower):
        if language == 'json':
            return {'path': 'config/config.json', 'type': 'config'}
        elif language == 'yaml' or language == 'yml':
            return {'path': 'config/config.yml', 'type': 'config'}
        else:
            return {'path': 'config/settings.py', 'type': 'config'}
    
    if language == 'python' and ('if __name__ == "__main__"' in code or 'app.run(' in code):
        return {'path': 'app.py', 'type': 'main'}
    
    if language == 'text' and re.search(r'^[\w\-]+==[\d\.]+$', code, re.MULTILINE):
        return {'path': 'requirements.txt', 'type': 'requirements'}
    
    if language == 'dockerfile' or (code_lower.startswith('from ') and ' as ' in code_lower[:100]):
        return {'path': 'Dockerfile', 'type': 'docker'}
    
    default_names = {
        'python': 'script.py',
        'javascript': 'script.js',
        'typescript': 'script.ts',
        'html': 'index.html',
        'css': 'styles.css',
        'json': 'data.json',
        'yaml': 'config.yml',
        'sql': 'query.sql',
        'bash': 'script.sh',
        'markdown': 'README.md',
        'text': 'file.txt',
        'dockerfile': 'Dockerfile'
    }
    
    return {'path': default_names.get(language, f'file.{language or "txt"}'), 'type': 'generic'}


def extract_resource_name(code: str) -> str:
    """Extrait le nom d'une ressource depuis du code de route."""
    patterns = [
        r"@(?:app|router|bp)\.route\(['\"]([^'\"<]+)['\"]",
        r"\.(?:get|post|put|delete)\(['\"]([^'\"<]+)['\"]",
        r"@(?:app|router|bp)\.(?:get|post|put|delete)\(['\"]([^'\"<]+)['\"]"
    ]
    for pattern in patterns:
        match = re.search(pattern, code)
        if match:
            route = match.group(1)
            parts = route.strip('/').split('/')
            if parts:
                resource = parts[0].replace('{', '').replace('}', '').replace('<', '').replace('>', '')
                return resource if resource else 'api'
    return 'api'


def extract_class_name(code: str) -> str:
    """Extrait le nom d'une classe depuis du code."""
    match = re.search(r'class\s+(\w+)(?:\s*\(|\s*:)', code)
    if match:
        return match.group(1).lower().replace('model', '')
    return None


def extract_component_name(code: str) -> str:
    """Extrait le nom d'un composant React."""
    patterns = [
        r'function\s+(\w+)\s*\(',
        r'const\s+(\w+)\s*=\s*\(?\)?\s*=>',
        r'class\s+(\w+)\s+extends',
        r'export\s+default\s+(\w+)'
    ]
    for pattern in patterns:
        match = re.search(pattern, code)
        if match:
            return match.group(1)
    return None


def extract_test_name(code: str) -> str:
    """Extrait le nom d'un test."""
    patterns = [
        r'def\s+test_(\w+)',
        r'describe\([\'"]([^\'"]+)[\'"]',
        r'test\([\'"]([^\'"]+)[\'"]',
        r'it\([\'"]([^\'"]+)[\'"]'
    ]
    for pattern in patterns:
        match = re.search(pattern, code)
        if match:
            return match.group(1).lower().replace(' ', '_')
    return None


# ============================================================
# 🆕🆕🆕 FONCTION HELPER : RENDU DYNAMIQUE DES MINI-SITES IA
# ============================================================

def render_ai_site_html(template, job_offer, current_user_id, is_owner):
    """
    🆕 Rend le HTML complet d'un mini-site IA autonome.
    
    Args:
        template: Instance JobSiteTemplate contenant generated_html et generated_css
        job_offer: Instance JobOffer avec toutes les métadonnées
        current_user_id: ID de l'utilisateur connecté (None si anonyme)
        is_owner: True si l'utilisateur connecté est le propriétaire du job
    
    Returns:
        str: Document HTML complet prêt à être servi
    """
    # ============================================================
    # 1. EXTRACTION DES DONNÉES (AVEC FALLBACKS SÉCURISÉS)
    # ============================================================
    job_title = job_offer.title or "Job Opportunity"
    company_name = job_offer.company_name or "Company"
    job_description = job_offer.description or ""
    
    # Extraire les couleurs (priorité au generated_config si présent, sinon brand du job)
    primary_color = "#4F46E5"  # Défaut
    secondary_color = "#7C3AED"  # Défaut
    
    generated_config = template.generated_config if template.generated_config else {}
    if isinstance(generated_config, dict):
        primary_color = generated_config.get('primary_color') or primary_color
        secondary_color = generated_config.get('secondary_color') or secondary_color
    
    if job_offer.brand_color:
        primary_color = job_offer.brand_color
    if job_offer.brand_secondary_color:
        secondary_color = job_offer.brand_secondary_color
    
    # ============================================================
    # 2. PRÉPARATION DES MÉTADONNÉES (ÉCHAPPÉES POUR XSS)
    # ============================================================
    safe_title = html_module.escape(job_title)
    safe_company = html_module.escape(company_name)
    
    # Meta description : début de la description du job (200 chars max)
    meta_description_raw = job_description[:200] if job_description else f"Job opportunity at {company_name}"
    safe_meta_description = html_module.escape(meta_description_raw)
    
    # OpenGraph
    og_title = f"{safe_title} at {safe_company}"
    og_description = safe_meta_description
    og_type = "website"
    og_url = request.url if request else f"/jobs/{job_offer.id}"
    og_image = html_module.escape(job_offer.company_logo_url) if job_offer.company_logo_url else ""
    
    # ============================================================
    # 3. CONSTRUCTION DES META OG (CONDITIONNEL POUR L'IMAGE)
    # ============================================================
    og_image_tag = f'<meta property="og:image" content="{og_image}">' if og_image else ''
    
    # ============================================================
    # 4. PRÉPARATION DU BADGE OWNER (CONDITIONNEL)
    # ============================================================
    owner_badge_html = ''
    if is_owner:
        owner_badge_html = f'''
    <a href="/jobs/{job_offer.id}/ai-builder" style="
        position: fixed;
        bottom: 20px;
        right: 20px;
        background: #ffffff;
        color: {primary_color};
        padding: 10px 16px;
        border-radius: 10px;
        box-shadow: 0 4px 14px rgba(0, 0, 0, 0.15);
        text-decoration: none;
        font-family: 'Inter', sans-serif;
        font-size: 14px;
        font-weight: 600;
        z-index: 99999;
        border: 1px solid rgba(0, 0, 0, 0.05);
        transition: transform 0.15s ease, box-shadow 0.15s ease;
        display: inline-flex;
        align-items: center;
        gap: 6px;
    " onmouseover="this.style.transform='translateY(-2px)';this.style.boxShadow='0 6px 20px rgba(0,0,0,0.2)';" onmouseout="this.style.transform='translateY(0)';this.style.boxShadow='0 4px 14px rgba(0,0,0,0.15)';">
        ✏️ Éditer ce mini-site
    </a>
'''
    
    # ============================================================
    # 5. SCRIPT JS D'INTERCEPTION DU FORMULAIRE DE CANDIDATURE
    # ============================================================
    # NOTE: On n'échappe PAS le job_id (c'est un int), ni les URLs (construites côté serveur)
    form_script = f'''
<script>
(function() {{
    'use strict';
    
    var JOB_ID = {job_offer.id};
    var APPLY_URL = '/api/jobs/' + JOB_ID + '/apply';
    var UPLOAD_URL_BASE = '/api/jobs/applications/';
    
    function findApplicationForm() {{
        // Chercher un formulaire qui contient un input[type=file], input[name=name], ou un bouton submit-btn
        var forms = document.querySelectorAll('form');
        for (var i = 0; i < forms.length; i++) {{
            var f = forms[i];
            if (f.querySelector('input[type=file]') || 
                f.querySelector('input[name=name]') || 
                f.querySelector('input[name="name"]') ||
                f.querySelector('.submit-btn') ||
                f.querySelector('button[type=submit]')) {{
                return f;
            }}
        }}
        return null;
    }}
    
    function showMessage(form, text, isError) {{
        var existing = form.querySelector('.mf-form-message');
        if (existing) existing.remove();
        
        var msg = document.createElement('div');
        msg.className = 'mf-form-message';
        msg.textContent = text;
        msg.style.cssText = 
            'margin-top: 14px; padding: 12px 16px; border-radius: 8px; font-family: Inter, sans-serif; ' +
            'font-size: 14px; font-weight: 500; ' +
            (isError 
                ? 'background: #FEE2E2; color: #991B1B; border: 1px solid #FCA5A5;'
                : 'background: #D1FAE5; color: #065F46; border: 1px solid #6EE7B7;');
        form.appendChild(msg);
    }}
    
    function getFormValue(form, selectors) {{
        for (var i = 0; i < selectors.length; i++) {{
            var el = form.querySelector(selectors[i]);
            if (el && el.value !== undefined && el.value !== null) {{
                return el.value.trim();
            }}
        }}
        return '';
    }}
    
    function getCustomAnswers(form) {{
        var answers = {{}};
        var inputs = form.querySelectorAll('input[name^="custom_"], textarea[name^="custom_"], select[name^="custom_"]');
        for (var i = 0; i < inputs.length; i++) {{
            var inp = inputs[i];
            var key = inp.name.replace(/^custom_/, '');
            answers[key] = inp.value;
        }}
        return answers;
    }}
    
    function initForm() {{
        var form = findApplicationForm();
        if (!form || form.dataset.mfBound === 'true') return;
        form.dataset.mfBound = 'true';
        
        form.addEventListener('submit', function(e) {{
            e.preventDefault();
            
            // Empêcher double soumission
            var submitBtn = form.querySelector('.submit-btn, button[type=submit]');
            if (submitBtn) {{
                if (submitBtn.disabled) return;
                submitBtn.disabled = true;
                var originalText = submitBtn.textContent;
                submitBtn.textContent = 'Envoi en cours...';
            }}
            
            // Récupérer les valeurs
            var name = getFormValue(form, ['input[name=name]', 'input[name="name"]', 'input[name=full_name]']);
            var email = getFormValue(form, ['input[name=email]', 'input[name="email"]']);
            var coverLetter = getFormValue(form, ['textarea[name=cover_letter]', 'textarea[name="cover_letter"]', 'textarea[name=coverLetter]', 'textarea[name=message]']);
            var linkedin = getFormValue(form, ['input[name=linkedin]', 'input[name="linkedin"]']);
            var github = getFormValue(form, ['input[name=github]', 'input[name="github"]']);
            var portfolio = getFormValue(form, ['input[name=portfolio]', 'input[name="portfolio"]', 'input[name=website]']);
            var customAnswers = getCustomAnswers(form);
            
            var payload = {{
                cover_letter: coverLetter,
                custom_answers: customAnswers
            }};
            
            // Champs supplémentaires (utiles si l'API les accepte)
            if (name) payload.name = name;
            if (email) payload.email = email;
            if (linkedin) payload.linkedin = linkedin;
            if (github) payload.github = github;
            if (portfolio) payload.portfolio = portfolio;
            
            // Collecter les fichiers
            var fileInputs = form.querySelectorAll('input[type=file]');
            var collectedFiles = [];
            for (var i = 0; i < fileInputs.length; i++) {{
                var fi = fileInputs[i];
                if (fi.files && fi.files.length > 0) {{
                    for (var j = 0; j < fi.files.length; j++) {{
                        collectedFiles.push(fi.files[j]);
                    }}
                }}
            }}
            
            // ÉTAPE 1 : POST /api/jobs/<id>/apply
            fetch(APPLY_URL, {{
                method: 'POST',
                headers: {{ 'Content-Type': 'application/json' }},
                credentials: 'same-origin',
                body: JSON.stringify(payload)
            }})
            .then(function(resp) {{
                return resp.json().then(function(data) {{
                    return {{ status: resp.status, ok: resp.ok, data: data }};
                }});
            }})
            .then(function(result) {{
                if (!result.ok || !result.data || result.data.success === false) {{
                    var errMsg = (result.data && (result.data.error || result.data.message)) || 'Erreur lors de l\\'envoi de la candidature.';
                    throw new Error(errMsg);
                }}
                
                var applicationId = result.data.application_id || (result.data.application && result.data.application.id) || result.data.id;
                
                // ÉTAPE 2 : Upload des fichiers si présents et si applicationId connu
                if (collectedFiles.length > 0 && applicationId) {{
                    var fd = new FormData();
                    for (var k = 0; k < collectedFiles.length; k++) {{
                        fd.append('files', collectedFiles[k]);
                    }}
                    
                    return fetch(UPLOAD_URL_BASE + applicationId + '/upload-files', {{
                        method: 'POST',
                        credentials: 'same-origin',
                        body: fd
                    }})
                    .then(function(r) {{ return r.json().catch(function() {{ return {{}}; }}); }})
                    .then(function(uploadData) {{
                        return {{ applicationId: applicationId, upload: uploadData }};
                    }});
                }}
                
                return {{ applicationId: applicationId }};
            }})
            .then(function(finalResult) {{
                showMessage(form, '✅ Votre candidature a bien été envoyée !', false);
                if (submitBtn) {{
                    submitBtn.textContent = 'Candidature envoyée ✓';
                    submitBtn.disabled = true;
                }}
                // Reset seulement les champs non-fichiers et non-boutons
                try {{
                    form.reset();
                }} catch (e) {{}}
            }})
            .catch(function(err) {{
                console.error('[MF Apply] Error:', err);
                showMessage(form, '❌ ' + (err && err.message ? err.message : 'Une erreur est survenue. Veuillez réessayer.'), true);
                if (submitBtn) {{
                    submitBtn.disabled = false;
                    submitBtn.textContent = originalText || 'Postuler';
                }}
            }});
        }});
    }}
    
    // Init au chargement + mutation observer pour les forms injectés dynamiquement
    if (document.readyState === 'loading') {{
        document.addEventListener('DOMContentLoaded', initForm);
    }} else {{
        initForm();
    }}
    
    // Réessayer après un court délai (au cas où le HTML du mini-site injecte le form en JS)
    setTimeout(initForm, 500);
    setTimeout(initForm, 1500);
}})();
</script>
'''
    
    # ============================================================
    # 6. CONSTRUCTION DU DOCUMENT HTML COMPLET
    # ============================================================
    # NOTE IMPORTANTE:
    # - generated_html N'EST PAS échappé (contenu de confiance généré côté serveur)
    # - generated_css N'EST PAS échappé (contenu de confiance généré côté serveur)
    # - Toutes les chaînes injectées via f-string dans les meta/title/og SONT échappées
    
    document = f'''<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{safe_title} at {safe_company}</title>
    <meta name="description" content="{safe_meta_description}">
    
    <!-- OpenGraph -->
    <meta property="og:title" content="{og_title}">
    <meta property="og:description" content="{og_description}">
    <meta property="og:type" content="{og_type}">
    <meta property="og:url" content="{og_url}">
    {og_image_tag}
    
    <!-- Twitter Card (bonus) -->
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="{og_title}">
    <meta name="twitter:description" content="{og_description}">
    {f'<meta name="twitter:image" content="{og_image}">' if og_image else ''}
    
    <!-- Google Fonts Inter -->
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&display=swap" rel="stylesheet">
    
    <!-- CSS du mini-site IA -->
    <style>
        :root {{
            --mf-primary: {primary_color};
            --mf-secondary: {secondary_color};
        }}
        
        /* Reset minimal pour le mini-site autonome */
        *, *::before, *::after {{
            box-sizing: border-box;
        }}
        html, body {{
            margin: 0;
            padding: 0;
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
        }}
        
        /* CSS généré par l'IA (non échappé) */
{template.generated_css or ''}
    </style>
</head>
<body>
    <!-- HTML généré par l'IA (non échappé) -->
{template.generated_html or ''}
    
    <!-- Badge propriétaire (flottant) -->
    {owner_badge_html}
    
    <!-- Script d'interception du formulaire de candidature -->
    {form_script}
</body>
</html>'''
    
    return document


def init_routes(app):
    """Initialise toutes les routes de l'application"""
    
    # ============================================================
    # ⚠️ IMPORTANT — LE BLUEPRINT JOBS EST ENREGISTRÉ DANS app.py
    # ============================================================
    # Le blueprint `jobs_bp` est enregistré dans app.py → register_blueprints().
    # NE PAS l'enregistrer ici → cela provoquait l'erreur :
    #   "The name 'jobs' is already registered for this blueprint"
    # ============================================================
    
    # Initialisation des moteurs
    deepseek_api_key = app.config.get('DEEPSEEK_API_KEY')
    init_engines(deepseek_api_key)
    
    # Configuration OAuth
    update_oauth_config(app)
    
    logger.info("=" * 60)
    logger.info("CONFIGURATION OAuth GITHUB")
    logger.info("Scopes demandés: repo workflow user:email read:user")
    logger.info("=" * 60)
    
    # ==================== ROUTES PUBLIQUES ====================
    
    @app.route('/')
    def index():
        return render_template('index.html')
    
    @app.route('/terme')
    def terme():
        return render_template('terme.html')
    
    @app.route('/privacy')
    def privacy():
        return render_template('privacy.html')
    
    @app.route('/notice')
    def notice():
        return render_template('notice.html')
    
    @app.route('/extensions/vscode')
    def vscode_extension():
        return render_template('vscode_extension.html')
    
    @app.route('/about')
    def about():
        return render_template('about.html')
    
    @app.route('/pricing')
    def pricing():
        return render_template('pricing.html')
    
    @app.route('/connect')
    def connect():
        try:
            import mailer
            mail_ok = mailer.is_configured()
        except Exception:
            mail_ok = False
        return render_template('conect.html', email_mail_enabled=mail_ok)

    @app.route('/generation-levels')
    def generation_levels():
        return render_template('generation_levels.html')
    
    # ==================== ROUTE CONTACT ====================
    
    @app.route('/contact')
    def contact():
        """Page de contact avec formulaire"""
        return render_template('contact.html')
    
    # ==================== ROUTE API CONTACT SUBMIT (AVEC NOTIFICATIONS) ====================
    
    @app.route('/api/contact/submit', methods=['POST'])
    def submit_contact():
        """API endpoint pour recevoir les messages du formulaire de contact."""
        try:
            data = request.get_json()
            
            if not data:
                name = request.form.get('name', '').strip()
                email = request.form.get('email', '').strip()
                subject = request.form.get('subject', '').strip()
                message = request.form.get('message', '').strip()
            else:
                name = data.get('name', '').strip()
                email = data.get('email', '').strip()
                subject = data.get('subject', '').strip()
                message = data.get('message', '').strip()
            
            if not name:
                return jsonify({'success': False, 'error': 'Name is required'}), 400
            if not email:
                return jsonify({'success': False, 'error': 'Email is required'}), 400
            if not subject:
                return jsonify({'success': False, 'error': 'Subject is required'}), 400
            if not message:
                return jsonify({'success': False, 'error': 'Message is required'}), 400
            
            if '@' not in email or '.' not in email:
                return jsonify({'success': False, 'error': 'Invalid email address'}), 400
            
            user_id = session.get('user_id')
            
            ip_address = request.headers.get('X-Forwarded-For', request.remote_addr)
            if ip_address and ',' in ip_address:
                ip_address = ip_address.split(',')[0].strip()
            
            user_agent = request.headers.get('User-Agent', '')
            
            contact_message = ContactMessage(
                name=name,
                email=email,
                subject=subject,
                message=message,
                status='unread',
                user_id=user_id,
                ip_address=ip_address,
                user_agent=user_agent,
                created_at=datetime.utcnow()
            )
            
            db.session.add(contact_message)
            db.session.commit()
            
            logger.info(f"📧 Nouveau message de contact reçu de {name} ({email}) - Sujet: {subject}")
            
            try:
                from models import AuthorizedAdmin
                admin_entries = AuthorizedAdmin.query.filter_by(is_active=True).all()
                admin_user_ids = [entry.user_id for entry in admin_entries]
                
                super_admin_email = app.config.get('ADMIN_EMAIL')
                if super_admin_email:
                    super_admin = User.query.filter_by(email=super_admin_email).first()
                    if super_admin and super_admin.id not in admin_user_ids:
                        admin_user_ids.append(super_admin.id)
                
                if admin_user_ids:
                    from notification_handlers import create_contact_message_notification
                    
                    notifications = create_contact_message_notification(
                        admin_user_ids=admin_user_ids,
                        message_id=contact_message.id,
                        sender_name=name,
                        subject=subject
                    )
                    
                    logger.info(f"🔔 {len(notifications)} notifications envoyées aux administrateurs")
                
            except Exception as notif_error:
                logger.warning(f"⚠️ Erreur lors de l'envoi des notifications: {notif_error}")
            
            return jsonify({
                'success': True,
                'message': 'Your message has been sent successfully. We will get back to you soon!'
            }), 200
            
        except Exception as e:
            logger.error(f"Erreur lors de l'envoi du message de contact: {str(e)}")
            db.session.rollback()
            return jsonify({
                'success': False,
                'error': 'An internal error occurred. Please try again later.'
            }), 500
    
    # ==================== ROUTE EXPLORE HUB ====================
    
    @app.route('/explore')
    def explore():
        return render_template('explore.html')
    
    # ==================== ROUTES PAGES STATIQUES ====================
    
    @app.route('/credits')
    @login_required
    def credits():
        return render_template('credits.html')
    
    @app.route('/api-keys')
    @login_required
    def api_keys_page():
        user_info = {
            'email': session.get('user_email'),
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar')
        }
        return render_template('api_keys.html', user=user_info)
    
    # ==================== ROUTE TOKEN DOCUMENTATION ====================
    
    @app.route('/token-documentation')
    def token_documentation():
        """Page de documentation pour la création des tokens personnels"""
        return render_template('token_documentation.html')
    
    # ==================== ROUTE VIP ====================
    
    @app.route('/vip')
    @login_required
    def vip_page():
        """Page d'accès VIP pour les codes exclusifs."""
        return render_template('vip.html')
    
    # ============================================================
    # ROUTES OAuth
    # ============================================================
    
    @app.route('/auth/reconnect')
    @login_required
    def reconnect():
        # Plateforme Git connectée : on relance SON autorisation, sans fermer la session (le compte ne change pas).
        git_platform = session.get('git_connected_platform')
        if git_platform:
            return redirect(url_for('git_integration.connect_start', provider=git_platform))
        # Compte e-mail (ou Indpns sans plateforme connectée) : il n'y a rien à « reconnecter » côté connexion.
        platform = session.get('account_platform') or session.get('user_platform')
        if platform in ('github', 'gitlab', 'bitbucket', 'indpns', 'google'):
            session.clear()
            return redirect(url_for('oauth_login', platform=platform))
        return redirect(url_for('git_integration.integrations_page'))
    
    @app.route('/auth/<platform>')
    def oauth_login(platform):
        """
        Démarre le flow OAuth pour la plateforme demandée.
        
        🆕🆕🆕 CAS SPÉCIAL INDPNS :
            - Utilise OIDC (OpenID Connect)
            - Utilise PKCE (S256) pour la sécurité
            - Génère un code_verifier stocké en session
            - Redirige vers Indpns avec les bons paramètres
        
        CAS GITHUB / GITLAB / BITBUCKET :
            - Flow OAuth 2.0 standard
            - Pas de PKCE (client_secret en backend)
        """
        if platform not in OAUTH_CONFIG:
            abort(404)
        for _k in ('oauth_purpose', 'oauth_purpose_state', 'oauth_purpose_ts'):
            session.pop(_k, None)      # une connexion normale n'hérite jamais d'un flux « connecter une plateforme » abandonné
        
        # ============================================================
        # 🆕🆕🆕 CAS SPÉCIAL INDPNS
        # ============================================================
        if platform == 'indpns':
            try:
                # Récupère l'URL d'autorisation + le code_verifier PKCE
                auth_url, code_verifier = build_indpns_authorize_url(app)
                
                # Le state a déjà été mis en session par build_indpns_authorize_url()
                # (via generate_state_token qui fait session['oauth_state'] = state dans oauth_login)
                
                # ⚠️ IMPORTANT : on doit explicitement mettre le state en session
                # car build_indpns_authorize_url() appelle generate_state_token()
                # qui ne modifie PAS la session (c'est validate_state_token qui le fait)
                
                # On extrait le state de l'URL pour le stocker
                from urllib.parse import urlparse, parse_qs
                parsed_url = urlparse(auth_url)
                query_params = parse_qs(parsed_url.query)
                state_param = query_params.get('state', [None])[0]
                
                if state_param:
                    session['oauth_state'] = state_param
                    session['oauth_platform'] = 'indpns'
                    logger.info(f"🔐 State Indpns stocké en session : {state_param[:8]}...")
                
                # Stocke le code_verifier en session (nécessaire au callback)
                session['indpns_code_verifier'] = code_verifier
                logger.info(f"🔐 PKCE code_verifier stocké en session (len={len(code_verifier)})")
                
                logger.info(f"🔐 Redirection OAuth Indpns : {auth_url[:120]}...")
                return redirect(auth_url)
            
            except ValueError as ve:
                logger.error(f"❌ Erreur configuration Indpns : {ve}")
                return redirect(url_for('connect', error='indpns_not_configured'))
            except Exception as e:
                logger.error(f"❌ Erreur oauth_login Indpns : {e}")
                import traceback
                traceback.print_exc()
                return redirect(url_for('connect', error='server_error'))
        
        # ============================================================
        # GOOGLE (OpenID Connect + PKCE) — voir google_auth.py
        # ============================================================
        if platform == 'google':
            import google_auth
            if not google_auth.is_configured(app):
                logger.error("❌ Google non configuré (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET)")
                return redirect(url_for('connect', error='google_not_configured'))
            state = generate_state_token()
            code_verifier, code_challenge = generate_pkce_pair()
            session['oauth_state'] = state
            session['oauth_platform'] = 'google'
            session['google_code_verifier'] = code_verifier
            logger.info("🔐 Redirection OAuth Google")
            return redirect(google_auth.build_authorize_url(app, state, code_challenge))

        # ============================================================
        # CAS STANDARD : GITHUB / GITLAB / BITBUCKET
        # ============================================================
        state = generate_state_token()
        session['oauth_state'] = state
        session['oauth_platform'] = platform
        
        config = OAUTH_CONFIG[platform]
        redirect_uri = f"{app.config['OAUTH_REDIRECT_BASE']}/auth/{platform}/callback"
        
        if platform == 'github':
            scope = 'repo workflow user:email read:user'
            logger.info(f"GitHub OAuth avec scopes complets: {scope}")
        else:
            scope = config['scope']
        
        params = {
            'client_id': config['client_id'],
            'redirect_uri': redirect_uri,
            'scope': scope,
            'state': state,
            'response_type': 'code'
        }
        if not scope:
            params.pop('scope')        # Bitbucket Cloud : permissions définies sur le consumer, jamais dans l'URL
        
        if platform == 'bitbucket':
            params['response_type'] = 'code'
        
        auth_url = f"{config['authorize_url']}?{urlencode(params)}"
        
        logger.info(f"Redirection OAuth {platform}")
        return redirect(auth_url)
    
    
    @app.route('/auth/<platform>/callback')
    def oauth_callback(platform):
        """
        Callback OAuth pour la plateforme demandée.
        
        🆕🆕🆕 CAS SPÉCIAL INDPNS :
            - Récupère le code_verifier PKCE depuis la session
            - Échange code → tokens (via exchange_indpns_code_for_tokens)
            - Récupère les infos utilisateur (via /userinfo)
            - Crée/met à jour le user
            - Établit la session
        
        CAS GITHUB / GITLAB / BITBUCKET :
            - Flow OAuth 2.0 standard
        """
        if platform not in OAUTH_CONFIG:
            abort(404)
        
        code = request.args.get('code')
        state = request.args.get('state')
        error = request.args.get('error')
        error_description = request.args.get('error_description', '')

        # Ce retour appartient-il à « connecter une plateforme Git » (lancé depuis /integrations), ou à une connexion ?
        # Le flux « connecter » est lié au paramètre `state` : un retour sans lui est toujours traité comme une connexion.
        import git_connection as _gc_purpose
        is_connect = _gc_purpose.consume_connect_purpose(state)

        def _fail(code_):
            if is_connect:
                return redirect(url_for('git_integration.integrations_page', error=code_))
            return redirect(url_for('connect', error=code_))
        
        if error:
            logger.error(f"Erreur OAuth {platform}: {error} - {error_description}")
            return _fail(error)
        
        if not code:
            logger.error(f"Pas de code OAuth pour {platform}")
            return _fail('no_code')
        
        if not validate_state_token(state):
            logger.error(f"État OAuth invalide pour {platform}")
            return _fail('invalid_state')

        if is_connect and platform not in ('github', 'gitlab', 'bitbucket'):
            return _fail('unsupported')
        
        try:
            # ============================================================
            # 🆕🆕🆕 CAS SPÉCIAL INDPNS (PKCE + OIDC)
            # ============================================================
            if platform == 'indpns':
                logger.info("🔐 Callback Indpns reçu, traitement PKCE + OIDC...")
                
                # 1. Récupère le code_verifier PKCE stocké en session
                code_verifier = session.pop('indpns_code_verifier', None)
                
                if not code_verifier:
                    logger.error("❌ code_verifier PKCE manquant pour Indpns")
                    return redirect(url_for('connect', error='invalid_state'))
                
                # 2. Échange le code contre des tokens
                tokens, token_error = exchange_indpns_code_for_tokens(
                    app=app,
                    code=code,
                    code_verifier=code_verifier,
                )
                
                if token_error or not tokens:
                    logger.error(f"❌ Erreur échange tokens Indpns : {token_error}")
                    return redirect(url_for('connect', error='token_error'))
                
                access_token = tokens.get('access_token')
                refresh_token = tokens.get('refresh_token')
                id_token = tokens.get('id_token')
                
                if not access_token:
                    logger.error("❌ Pas d'access_token dans la réponse Indpns")
                    return redirect(url_for('connect', error='no_token'))
                
                logger.info("✅ Tokens Indpns obtenus")
                if id_token:
                    logger.info(f"   → ID token présent (len={len(id_token)})")
                
                # 3. Récupère les infos utilisateur via /userinfo
                user_data = get_user_info_from_platform('indpns', access_token)
                
                if not user_data:
                    logger.error("❌ Impossible de récupérer les infos utilisateur Indpns")
                    return redirect(url_for('connect', error='userinfo_error'))
                
                logger.info(
                    f"✅ User info Indpns récupéré : "
                    f"platform_id={user_data.get('platform_id')}, "
                    f"email={user_data.get('email')}, "
                    f"username={user_data.get('username')}"
                )
                
                # 4. Ajoute les tokens aux données utilisateur
                user_data['access_token'] = access_token
                user_data['refresh_token'] = refresh_token
                
                # 5. Crée ou met à jour l'utilisateur en DB
                try:
                    baserow_user = create_or_update_user(app, user_data, 'indpns')
                except EmailAlreadyUsed:
                    return redirect(url_for('connect', error='email_in_use'))
                
                if not baserow_user:
                    logger.error("❌ Erreur création/mise à jour utilisateur Indpns")
                    return redirect(url_for('connect', error='database_error'))
                
                # 6. Détermine l'email final (fallback si absent)
                user_email = user_data.get('email')
                if not user_email or user_email == '':
                    user_email = f"{user_data.get('username')}@indpns.local"
                    logger.warning(f"⚠️ Email Indpns absent, fallback : {user_email}")
                
                # 7. Établit la session utilisateur
                session['user_id'] = baserow_user.get('id')
                session['user_email'] = user_email
                session['user_name'] = user_data.get('name', user_data.get('username'))
                session['user_platform'] = 'indpns'
                session['user_avatar'] = user_data.get('avatar_url')
                session['access_token'] = access_token
                session['logged_in'] = True
                session['has_custom_email'] = False
                session.permanent = True
                
                # 8. Paramètres par défaut
                default_settings = get_default_settings()
                for key, value in default_settings.items():
                    if key not in session:
                        session[key] = value
                
                # 9. Reset mensuel des quotas (Phase 7)
                try:
                    from payments_handlers import reset_monthly_quotas
                    user_id_int = baserow_user.get('id')
                    if user_id_int:
                        reset_monthly_quotas(user_id_int)
                        logger.info(f"🔄 Reset mensuel des quotas effectué pour user {user_id_int}")
                except Exception as reset_error:
                    logger.warning(f"⚠️ Erreur reset mensuel des quotas: {reset_error}")
                
                logger.info(
                    f"✅ Connexion Indpns réussie : "
                    f"user_id={session.get('user_id')} "
                    f"email={session.get('user_email')}"
                )
                
                try:    # plateforme Git déjà connectée (Indpns n'est pas une plateforme Git)
                    import git_connection as _gc
                    _u = User.query.get(session['user_id'])
                    if _u:
                        _gc.apply_to_session(_u, login={'platform': 'indpns', 'token': access_token, 'user_data': user_data})
                except Exception as _git_err:
                    logger.warning(f"⚠️ Plateforme Git non synchronisée: {_git_err}")

                # 10. Redirection vers le dashboard
                return redirect(app.config['DASHBOARD_URL'])
            
            # ============================================================
            # GOOGLE (OpenID Connect + PKCE) — voir google_auth.py
            # ============================================================
            if platform == 'google':
                import google_auth
                code_verifier = session.pop('google_code_verifier', None)
                if not code_verifier:
                    logger.error("❌ code_verifier PKCE manquant pour Google")
                    return redirect(url_for('connect', error='invalid_state'))

                tokens, token_error = google_auth.exchange_code(app, code, code_verifier)
                if token_error or not tokens:
                    logger.error(f"❌ Erreur échange tokens Google : {token_error}")
                    return redirect(url_for('connect', error='token_error'))
                access_token = tokens.get('access_token')
                refresh_token = tokens.get('refresh_token')     # fourni seulement si GOOGLE_ACCESS_TYPE=offline

                user_data, profile_error = google_auth.fetch_profile(app, access_token)
                if not user_data:
                    logger.error(f"❌ Profil Google refusé : {profile_error}")
                    return redirect(url_for('connect', error=profile_error or 'userinfo_error'))

                user_data['access_token'] = access_token
                if refresh_token:           # Google n'en renvoie un qu'à l'accord : on n'écrase pas l'ancien par du vide
                    user_data['refresh_token'] = refresh_token

                try:
                    baserow_user = create_or_update_user(app, user_data, 'google')
                except EmailAlreadyUsed:
                    return redirect(url_for('connect', error='email_in_use'))
                if not baserow_user:
                    logger.error("❌ Erreur création/mise à jour utilisateur Google")
                    return redirect(url_for('connect', error='database_error'))

                session['user_id'] = baserow_user.get('id')
                session['user_email'] = user_data['email']
                session['user_name'] = user_data.get('name') or user_data.get('username')
                session['user_platform'] = 'google'
                session['user_avatar'] = user_data.get('avatar_url')
                session['access_token'] = access_token
                session['logged_in'] = True
                session['has_custom_email'] = False
                session.permanent = True

                for key, value in get_default_settings().items():
                    if key not in session:
                        session[key] = value

                try:
                    from payments_handlers import reset_monthly_quotas
                    if baserow_user.get('id'):
                        reset_monthly_quotas(baserow_user.get('id'))
                except Exception as reset_error:
                    logger.warning(f"⚠️ Erreur reset mensuel des quotas: {reset_error}")

                try:    # Google n'est pas une plateforme Git : on garde la plateforme Git déjà connectée, s'il y en a une
                    import git_connection as _gc
                    _u = User.query.get(session['user_id'])
                    if _u:
                        _gc.apply_to_session(_u, login={'platform': 'google', 'token': access_token, 'user_data': user_data})
                except Exception as _git_err:
                    logger.warning(f"⚠️ Plateforme Git non synchronisée: {_git_err}")

                logger.info(f"✅ Connexion Google réussie : user_id={session.get('user_id')}")
                return redirect(app.config['DASHBOARD_URL'])

            # ============================================================
            # CAS STANDARD : GITHUB / GITLAB / BITBUCKET
            # ============================================================
            config = OAUTH_CONFIG[platform]
            redirect_uri = f"{app.config['OAUTH_REDIRECT_BASE']}/auth/{platform}/callback"
            
            token_data = {
                'client_id': config['client_id'],
                'client_secret': config['client_secret'],
                'code': code,
                'redirect_uri': redirect_uri,
                'grant_type': 'authorization_code'
            }
            
            headers = {'Accept': 'application/json'}
            
            if platform == 'bitbucket':
                token_response = requests.post(
                    config['token_url'],
                    data=token_data,
                    headers=headers,
                    auth=(config['client_id'], config['client_secret']),
                    timeout=30
                )
            else:
                token_response = requests.post(
                    config['token_url'],
                    data=token_data,
                    headers=headers,
                    timeout=30
                )
            
            if token_response.status_code != 200:
                logger.error(f"Erreur récupération token {platform}: {token_response.status_code}")
                return _fail('token_error')
            
            token_json = token_response.json()
            access_token = token_json.get('access_token')
            refresh_token = token_json.get('refresh_token')
            
            token_scopes = token_json.get('scope', 'unknown')
            logger.info(f"Token {platform} obtenu avec scopes: {token_scopes}")
            
            if not access_token:
                logger.error(f"Pas de token d'accès pour {platform}")
                return _fail('no_token')
            
            user_data = get_user_info_from_platform(platform, access_token)
            
            if not user_data:
                logger.error(f"Erreur récupération infos user {platform}")
                return _fail('userinfo_error')
            
            logger.info(f"User data récupéré: platform_id={user_data.get('platform_id')}, username={user_data.get('username')}")
            
            if is_connect:
                # Connecter une plateforme au compte DÉJÀ connecté : aucun compte n'est créé, la session reste celle de l'utilisateur.
                _uid = session.get('user_id')
                if not _uid:
                    return redirect(url_for('connect', error='invalid_state'))
                import git_connection as _gc
                _ok, _outcome = _gc.complete_connect(_uid, platform, token_json, user_data)
                if not _ok:
                    return redirect(url_for('git_integration.integrations_page', error=_outcome))
                _u = User.query.get(_uid)
                if _u:
                    _gc.apply_to_session(_u)
                return redirect(url_for('git_integration.integrations_page', connected=platform))
            
            user_data['access_token'] = access_token
            user_data['refresh_token'] = refresh_token
            
            try:
                baserow_user = create_or_update_user(app, user_data, platform)
            except EmailAlreadyUsed:
                return redirect(url_for('connect', error='email_in_use'))
            
            if baserow_user:
                user_email = user_data.get('email')
                
                if not user_email or user_email == '':
                    if platform == 'github':
                        user_email = f"{user_data.get('username')}@users.noreply.github.com"
                        logger.info(f"Email GitHub privé, utilisation: {user_email}")
                    elif platform == 'gitlab':
                        user_email = f"{user_data.get('username')}@gitlab.com"
                    elif platform == 'bitbucket':
                        user_email = f"{user_data.get('username')}@bitbucket.org"
                    else:
                        user_email = f"{user_data.get('username')}@indpns.local"
                
                session['user_id'] = baserow_user.get('id')
                session['user_email'] = user_email
                session['user_name'] = user_data.get('name', user_data.get('username'))
                session['user_platform'] = platform
                session['user_avatar'] = user_data.get('avatar_url')
                session['access_token'] = access_token
                session['logged_in'] = True
                session['has_custom_email'] = False
                session.permanent = True
                
                default_settings = get_default_settings()
                for key, value in default_settings.items():
                    if key not in session:
                        session[key] = value
                
                # ============================================================
                # 🆕 PHASE 7 : RESET MENSUEL DES QUOTAS AI SITE + CV ANALYSIS
                # ============================================================
                try:
                    from payments_handlers import reset_monthly_quotas
                    user_id_int = baserow_user.get('id')
                    if user_id_int:
                        reset_monthly_quotas(user_id_int)
                        logger.info(f"🔄 Reset mensuel des quotas effectué au login pour user {user_id_int}")
                except Exception as reset_error:
                    logger.warning(f"⚠️ Erreur reset mensuel des quotas: {reset_error}")
                
                try:    # plateforme Git du compte : celle déjà connectée, sinon celle de cette connexion
                    import git_connection as _gc
                    _u = User.query.get(session['user_id'])
                    if _u:
                        _gc.apply_to_session(_u, login={'platform': platform, 'token': access_token, 'refresh_token': refresh_token,
                                                        'expires_in': token_json.get('expires_in'),
                                                        'scopes': str(token_json.get('scope') or ''), 'user_data': user_data})
                except Exception as _git_err:
                    logger.warning(f"⚠️ Plateforme Git non synchronisée: {_git_err}")
                logger.info(f"Connexion réussie: {session.get('user_email')} via {platform}")
                
                return redirect(app.config['DASHBOARD_URL'])
            else:
                logger.error(f"Erreur sauvegarde utilisateur pour {platform}")
                return redirect(url_for('connect', error='database_error'))
                
        except Exception as e:
            logger.error(f"Exception OAuth {platform}: {str(e)}")
            import traceback
            traceback.print_exc()
            return _fail('server_error')
    
    
    @app.route('/auth/logout')
    def logout():
        session.clear()
        return redirect(url_for('index'))

    # ============================================================
    # 🆕 ROUTE POUR LA PAGE "MON RÉSEAU" (CONNECTIONS)
    # ============================================================
    @app.route('/profile/connections')
    @login_required
    def profile_connections_page():
        """Page affichant le réseau de l'utilisateur (connexions, demandes)."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('profile_connections.html', user=user_info)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans profile_connections_page: {str(e)}")
            return redirect(url_for('dashboard'))

    # ==================== ROUTES PROTÉGÉES ====================
    
    @app.route('/dashboard')
    @login_required
    def dashboard():
        user_id = session.get('user_id')
        user_name = session.get('user_name')
        user_platform = session.get('user_platform')
        user_avatar = session.get('user_avatar')
        
        user_email = None
        if user_id:
            try:
                user = User.query.get(user_id)
                if user:
                    email = user.custom_email or user.email
                    if email and email != '' and '@users.noreply.github.com' not in email:
                        user_email = email
                        session['user_email'] = email
                        session['has_custom_email'] = True
                        session.modified = True
                        logger.info(f"Email chargé depuis PostgreSQL: {email}")
                    else:
                        logger.info(f"Aucun email valide dans PostgreSQL pour user {user_id}")
            except Exception as e:
                logger.error(f"Exception chargement email: {e}")
        
        logger.info(f"Dashboard - Email final: {user_email}")
        
        user_info = {
            'email': user_email,
            'name': user_name,
            'platform': user_platform,
            'avatar': user_avatar,
            'username': session.get('username'),
            'is_admin': is_admin_user(user_id) if user_id else False
        }
        
        access_token = session.get('access_token')
        platform = session.get('user_platform')
        
        repos = []
        if access_token and platform and platform not in ('indpns', 'google'):
            repos = get_user_repos(platform, access_token, limit=6)
        
        stats = {
            'total': len(repos),
            'public': len([r for r in repos if not r.get('private', True)]),
            'private': len([r for r in repos if r.get('private', False)]),
            'languages': {}
        }
        
        for repo in repos:
            lang = repo.get('language', 'N/A')
            if lang not in stats['languages']:
                stats['languages'][lang] = 0
            stats['languages'][lang] += 1
        
        return render_template(
            'dashboard.html', 
            user=user_info,
            repos=repos,
            stats=stats
        )
    
    @app.route('/parametre')
    @login_required
    def parametre():
        user_id = session.get('user_id')
        user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
        
        user_info = {
            'email': user_email,
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar'),
            'is_admin': is_admin_user(user_id) if user_id else False
        }
        return render_template('parametre.html', user=user_info)
    
    @app.route('/mindus_forge')
    def mindus_forge():
        if not session.get('user_id'):
            return redirect('/demo')      # visiteur : la démo limitée, pas un mur de connexion
        return render_template('mindus_forge.html')
    
    @app.route('/mindus_forge/<conversation_id>')
    @login_required
    def mindus_forge_conversation(conversation_id):
        return render_template('mindus_forge.html')
    
    @app.route('/all_project')
    @login_required
    def all_project():
        user_info = {
            'email': session.get('user_email'),
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar'),
            'username': session.get('username'),
            'is_admin': False
        }
        empty_stats = {'total': 0, 'public': 0, 'private': 0, 'languages': {}}
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            user_info['email'] = user_email
            user_info['is_admin'] = is_admin_user(user_id) if user_id else False
            
            # Jeton OAuth de la connexion EN COURS (session) ; à défaut celui enregistré en base.
            access_token = session.get('access_token')
            if not access_token and user_id:
                user = User.query.get(user_id)
                if user:
                    access_token = user.access_token
            
            # Dépôts publics ET privés de TOUS les comptes Git de l'utilisateur :
            # plateforme de connexion + tout token enregistré dans Paramètres, Mindus Forge ou Plugins.
            repositories, repo_sources = [], {}
            if user_id:
                session_platform = user_info.get('platform')
                if session_platform not in git_tokens.GIT_PLATFORMS:
                    session_platform = None
                repositories, repo_sources = get_user_repositories_multi(
                    user_id, session_platform, access_token
                )
            
            stats = {
                'total': len(repositories),
                'public': len([r for r in repositories if not r.get('private', True)]),
                'private': len([r for r in repositories if r.get('private', False)]),
                'languages': {}
            }
            
            for repo in repositories:
                lang = repo.get('language') or 'N/A'
                stats['languages'][lang] = stats['languages'].get(lang, 0) + 1
            
            # Plateformes dont le token est refusé / absent (pour afficher un message clair)
            failed_platforms = [p for p, m in repo_sources.items() if m.get('status') != 200]
            # Explications détaillées (scope 'repo' manquant, SSO, token expiré, quota...)
            repo_notes = _repo_notes_flat(repo_sources)
            
            return render_template(
                'all_project.html', 
                user=user_info,
                repositories=repositories,
                stats=stats,
                repo_sources=repo_sources,
                failed_platforms=failed_platforms,
                repo_notes=repo_notes,
                no_git_token=(len(repo_sources) == 0)
            )
            
        except Exception as e:
            logger.error(f"Erreur dans all_project: {str(e)}")
            try:
                db.session.rollback()
            except Exception:
                pass
            return render_template('all_project.html', user=user_info, repositories=[], stats=empty_stats,
                                   repo_sources={}, failed_platforms=[], repo_notes=[], no_git_token=False)
    
    @app.route('/documentation')
    def documentation():
        """Documentation de l'API : PUBLIQUE (lisible sans compte, comme /pricing ou /about)."""
        user_id = session.get('user_id')
        user_info = {
            'email': session.get('user_email'),
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar'),
            'is_admin': is_admin_user(user_id) if user_id else False
        }
        return render_template('documentation.html', user=user_info)
    
    @app.route('/api-docs')
    def api_docs():
        """Ancien alias : redirige vers la documentation publique."""
        return redirect(url_for('documentation'), code=301)
    
    @app.route('/api/session-status')
    def session_status():
        return jsonify({
            'logged_in': session.get('logged_in', False),
            'user': {
                'email': session.get('user_email'),
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar')
            } if session.get('logged_in') else None
        })
    
    # ==================== ROUTES PROFIL STATUS ====================
    
    @app.route('/api/user/profile-status')
    @login_required
    def profile_status():
        user_id = session.get('user_id')
        
        user_email = None
        if user_id:
            try:
                user = User.query.get(user_id)
                if user:
                    email = user.custom_email or user.email
                    if email and '@users.noreply.github.com' not in email:
                        user_email = email
            except Exception as e:
                logger.error(f"Erreur récupération email: {e}")
        
        user_name = session.get('user_name', '')
        user_bio = session.get('user_bio', '')
        
        needs_email = not user_email or user_email == ''
        
        missing_fields = []
        if needs_email:
            missing_fields.append('email')
        if not user_name or user_name == '':
            missing_fields.append('name')
        if not user_bio or user_bio == '':
            missing_fields.append('bio')
        
        is_complete = not needs_email and user_name and user_name != ''
        
        return jsonify({
            'success': True,
            'is_complete': is_complete,
            'missing_fields': missing_fields,
            'needs_email': needs_email,
            'has_custom_email': user_email is not None,
            'current_email': user_email
        })
    
    # ==================== ROUTES EMAIL UTILISATEUR ====================
    
    @app.route('/api/user/email', methods=['GET', 'PUT'])
    @login_required
    def user_email():
        user_id = session.get('user_id')
        
        if request.method == 'GET':
            user_email = None
            if user_id:
                try:
                    user = User.query.get(user_id)
                    if user:
                        email = user.custom_email or user.email
                        if email and '@users.noreply.github.com' not in email:
                            user_email = email
                except Exception as e:
                    logger.error(f"Erreur récupération email: {e}")
            
            return jsonify({
                'success': True,
                'email': user_email,
                'has_custom_email': user_email is not None,
                'needs_update': not user_email
            })
        
        try:
            data = request.get_json()
            new_email = data.get('email', '').strip()
            
            if not new_email or '@' not in new_email:
                return jsonify({'success': False, 'error': 'Invalid email address'}), 400
            
            platform = session.get('user_platform')
            access_token = session.get('access_token')
            
            if not user_id or not platform:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            user = User.query.get(user_id)
            if user:
                user.custom_email = new_email
                user.email = new_email
                user.email_configured = True
                db.session.commit()
                
                session['user_email'] = new_email
                session['has_custom_email'] = True
                session.modified = True
                
                logger.info(f"Email mis à jour pour user {user_id}: {new_email}")
                return jsonify({'success': True, 'email': new_email})
            else:
                return jsonify({'success': False, 'error': 'User not found'}), 404
            
        except Exception as e:
            logger.error(f"Error updating email: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/check-email')
    @login_required
    def check_user_email():
        user_id = session.get('user_id')
        
        user_email = None
        if user_id:
            try:
                user = User.query.get(user_id)
                if user:
                    email = user.custom_email or user.email
                    if email and '@users.noreply.github.com' not in email:
                        user_email = email
            except Exception as e:
                logger.error(f"Erreur récupération email: {e}")
        
        needs_email = not user_email or user_email == ''
        
        return jsonify({
            'needs_email': needs_email,
            'has_custom_email': user_email is not None,
            'current_email': user_email
        })
    
    # ==================== ROUTES PROFIL ====================
    
    @app.route('/api/user/profile', methods=['GET', 'PUT'])
    @login_required
    def user_profile():
        user_id = session.get('user_id')
        
        if request.method == 'GET':
            user = User.query.get(user_id) if user_id else None
            
            user_email = None
            if user:
                email = user.custom_email or user.email
                if email and '@users.noreply.github.com' not in email:
                    user_email = email
            
            if user:
                return jsonify({
                    'success': True,
                    'name': user.name or session.get('user_name', ''),
                    'username': user.username or session.get('user_name', ''),
                    'platform': user.platform or session.get('user_platform', ''),
                    'email': user_email,
                    'has_custom_email': user_email is not None,
                    'bio': user.bio or '',
                    'website': user.website or '',
                    'company': user.company or '',
                    'location': user.location or '',
                    'phone': user.phone or '',
                    'email_notifications': user.email_notifications if user.email_notifications is not None else True,
                    'push_notifications': user.push_notifications if user.push_notifications is not None else True,
                    'two_factor_enabled': False,
                    'default_model': user.default_model or 'openrouter/free',
                    'theme': user.theme or 'light',
                    'language': user.language or 'en',
                    'code_editor_theme': user.code_editor_theme or 'vs-dark',
                    'auto_save': user.auto_save if user.auto_save is not None else True,
                    'max_tokens': user.max_tokens or 4096,
                    'temperature': user.temperature or 0.7,
                    'is_admin': user.is_admin,
                    'preferred_generation_level': user.preferred_generation_level
                })
            
            return jsonify({
                'success': True,
                'name': session.get('user_name', ''),
                'username': session.get('user_name', ''),
                'platform': session.get('user_platform', ''),
                'email': user_email,
                'has_custom_email': user_email is not None,
                'bio': session.get('user_bio', ''),
                'website': session.get('user_website', ''),
                'company': session.get('user_company', ''),
                'location': session.get('user_location', ''),
                'phone': session.get('user_phone', ''),
                'email_notifications': session.get('email_notifications', True),
                'push_notifications': session.get('push_notifications', True),
                'two_factor_enabled': session.get('two_factor_enabled', False),
                'default_model': session.get('default_model', 'openrouter/free'),
                'theme': session.get('theme', 'light'),
                'language': session.get('language', 'en'),
                'code_editor_theme': session.get('code_editor_theme', 'vs-dark'),
                'auto_save': session.get('auto_save', True),
                'max_tokens': session.get('max_tokens', 4096),
                'temperature': session.get('temperature', 0.7),
                'is_admin': False
            })
        
        try:
            data = request.get_json()
            
            user = User.query.get(user_id) if user_id else None
            
            if user:
                if 'name' in data:
                    user.name = data['name']
                    session['user_name'] = data['name']
                if 'bio' in data:
                    user.bio = data['bio']
                    session['user_bio'] = data['bio']
                if 'website' in data:
                    user.website = data['website']
                    session['user_website'] = data['website']
                if 'company' in data:
                    user.company = data['company']
                    session['user_company'] = data['company']
                if 'location' in data:
                    user.location = data['location']
                    session['user_location'] = data['location']
                if 'phone' in data:
                    user.phone = data['phone']
                    session['user_phone'] = data['phone']
                if 'email_notifications' in data:
                    user.email_notifications = data['email_notifications']
                    session['email_notifications'] = data['email_notifications']
                if 'push_notifications' in data:
                    user.push_notifications = data['push_notifications']
                    session['push_notifications'] = data['push_notifications']
                if 'default_model' in data:
                    user.default_model = data['default_model']
                    session['default_model'] = data['default_model']
                if 'theme' in data:
                    user.theme = data['theme']
                    session['theme'] = data['theme']
                if 'language' in data:
                    user.language = data['language']
                    session['language'] = data['language']
                if 'code_editor_theme' in data:
                    user.code_editor_theme = data['code_editor_theme']
                    session['code_editor_theme'] = data['code_editor_theme']
                if 'auto_save' in data:
                    user.auto_save = data['auto_save']
                    session['auto_save'] = data['auto_save']
                if 'max_tokens' in data:
                    user.max_tokens = data['max_tokens']
                    session['max_tokens'] = data['max_tokens']
                if 'temperature' in data:
                    user.temperature = data['temperature']
                    session['temperature'] = data['temperature']
                
                db.session.commit()
                session.modified = True
                logger.info(f"Profil mis à jour pour user {user_id}")
            
            return jsonify({'success': True})
            
        except Exception as e:
            logger.error(f"Error updating profile: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/change-password', methods=['POST'])
    @login_required
    def change_password():
        try:
            data = request.get_json(silent=True) or {}
            from email_auth import change_password_for_user
            ok, message, status = change_password_for_user(
                session.get('user_id'), data.get('current_password'), data.get('new_password'), data.get('confirm_password'))
            if ok:
                return jsonify({'success': True, 'message': message})
            return jsonify({'success': False, 'error': message}), status
        except Exception as e:
            logger.error(f"change_password: {type(e).__name__}: {e}")
            return jsonify({'success': False, 'error': 'Server error'}), 500
    
    # ==================== ROUTES API KEYS ====================
    # ⚠️ DÉPLACÉES VERS api_keys_routes.py (initialisées dans register_blueprints())
    # Ne PAS les redéfinir ici → conflit Flask "user_api_keys" déjà existant.
    # ====================
    
    # ==================== ROUTES CONNECTED ACCOUNTS ====================
    
    @app.route('/api/user/connected-accounts')
    @login_required
    def connected_accounts():
        platform = session.get('user_platform')
        user_email = session.get('user_email')
        
        accounts = [{
            'platform': platform,
            'username': session.get('user_name'),
            'email': user_email,
            'primary': True,
            'connected_at': datetime.utcnow().isoformat()
        }]
        
        return jsonify({'success': True, 'accounts': accounts})
    
    # ==================== ROUTES SESSIONS ====================
    
    @app.route('/api/user/sessions')
    @login_required
    def user_sessions():
        sessions = [{
            'id': 'current',
            'device': 'Current browser',
            'browser': request.user_agent.browser if request.user_agent else 'Unknown',
            'os': request.user_agent.platform if request.user_agent else 'Unknown',
            'ip': request.remote_addr,
            'last_active': datetime.utcnow().isoformat(),
            'current': True
        }]
        return jsonify({'success': True, 'sessions': sessions})
    
    @app.route('/api/user/revoke-session', methods=['POST'])
    @login_required
    def revoke_session():
        data = request.get_json()
        session_id = data.get('session_id')
        
        if session_id == 'current':
            return jsonify({'success': False, 'error': 'Cannot revoke current session'}), 400
        
        return jsonify({'success': True, 'message': 'Session revoked'})
    
    # ==================== ROUTES DATA ====================
    
    @app.route('/api/user/data-export', methods=['POST'])
    @login_required
    def export_user_data():
        user_id = session.get('user_id')
        user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
        
        user_settings = get_user_settings_from_baserow(app, user_id) if user_id else {}
        api_keys = get_user_api_keys(app, user_id) if user_id else []
        
        export_data = {
            'user': {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'export_date': datetime.utcnow().isoformat()
            },
            'settings': user_settings,
            'api_keys': [{'id': k.get('id'), 'name': k.get('Nom'), 'created_at': k.get('Date_Creation')} for k in api_keys]
        }
        
        import json as json_lib
        json_str = json_lib.dumps(export_data, indent=2, default=str)
        
        return Response(
            json_str,
            mimetype='application/json',
            headers={'Content-Disposition': f'attachment; filename=mindus_export_{datetime.utcnow().strftime("%Y%m%d")}.json'}
        )
    
    @app.route('/api/user/delete-account', methods=['POST'])
    @login_required
    def delete_account():
        """Supprime DÉFINITIVEMENT le compte et toutes ses données de la base (voir account_deletion.py)."""
        data = request.get_json(silent=True) or {}
        if data.get('confirmation', '') != 'DELETE':
            return jsonify({'success': False, 'error': 'invalid_confirmation'}), 400

        import account_deletion
        result = account_deletion.delete_account(session.get('user_id'))
        if not result.get('success'):
            return jsonify({'success': False, 'error': result.get('error', 'deletion_failed')}), result.get('status', 500)

        session.clear()
        return jsonify({'success': True, 'redirect': '/'})
    
    # ==================== ROUTES NOTIFICATIONS ====================
    
    @app.route('/api/user/notifications', methods=['GET', 'PUT'])
    @login_required
    def user_notifications():
        if request.method == 'GET':
            return jsonify({
                'success': True,
                'email_notifications': session.get('email_notifications', True),
                'push_notifications': session.get('push_notifications', True)
            })
        
        try:
            data = request.get_json()
            if 'email_notifications' in data:
                session['email_notifications'] = data['email_notifications']
            if 'push_notifications' in data:
                session['push_notifications'] = data['push_notifications']
            
            user_id = session.get('user_id')
            if user_id:
                user = User.query.get(user_id)
                if user:
                    if 'email_notifications' in data:
                        user.email_notifications = data['email_notifications']
                    if 'push_notifications' in data:
                        user.push_notifications = data['push_notifications']
                    db.session.commit()
            
            return jsonify({'success': True})
            
        except Exception as e:
            logger.error(f"Error updating notifications: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== ROUTES PREFERENCES ====================
    
    @app.route('/api/user/preferences', methods=['GET', 'PUT'])
    @login_required
    def user_preferences():
        if request.method == 'GET':
            return jsonify({
                'success': True,
                'default_model': session.get('default_model', 'openrouter/free'),
                'theme': session.get('theme', 'light'),
                'language': session.get('language', 'en'),
                'code_editor_theme': session.get('code_editor_theme', 'vs-dark'),
                'auto_save': session.get('auto_save', True),
                'max_tokens': session.get('max_tokens', 4096),
                'temperature': session.get('temperature', 0.7)
            })
        
        try:
            data = request.get_json()
            preference_fields = ['default_model', 'theme', 'language', 'code_editor_theme', 'auto_save', 'max_tokens', 'temperature']
            
            user_id = session.get('user_id')
            user = User.query.get(user_id) if user_id else None
            
            for field in preference_fields:
                if field in data:
                    session[field] = data[field]
                    if user:
                        mapping = {
                            'default_model': 'default_model',
                            'theme': 'theme',
                            'language': 'language',
                            'code_editor_theme': 'code_editor_theme',
                            'auto_save': 'auto_save',
                            'max_tokens': 'max_tokens',
                            'temperature': 'temperature'
                        }
                        if field in mapping:
                            setattr(user, mapping[field], data[field])
            
            if user:
                db.session.commit()
            
            return jsonify({'success': True})
            
        except Exception as e:
            logger.error(f"Error updating preferences: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== ROUTES GESTION TOKENS PERSONNELS (PAT) ====================
    
    @app.route('/api/user/pat/github', methods=['GET', 'POST', 'DELETE'])
    @login_required
    def github_pat_management():
        """Gère le token personnel GitHub de l'utilisateur (table user_personal_tokens)"""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        if request.method == 'GET':
            info = get_user_pat_info(user_id, 'github')
            return jsonify({'success': True, **info})
        
        elif request.method == 'POST':
            data = request.get_json()
            token = data.get('token', '').strip()
            
            if not token:
                return jsonify({'success': False, 'error': 'Token requis'}), 400
            
            is_valid, scopes, username = verify_github_pat_token(token)
            
            if not is_valid:
                return jsonify({'success': False, 'error': f'Token invalide: {scopes}'}), 400
            
            if save_user_pat_token(user_id, 'github', token, scopes):
                logger.info(f"✅ PAT GitHub enregistré pour user {user_id} (scopes: {scopes}, username: {username})")
                payload = {
                    'success': True,
                    'message': 'Token enregistré avec succès',
                    'scopes': scopes,
                    'username': username
                }
                if scopes != 'fine-grained' and git_tokens.classic_scopes_missing_repo(scopes):
                    payload['warning'] = ("Ce token n'a pas le scope 'repo' : vos dépôts privés ne seront pas visibles. "
                                          "Créez un token classique avec 'repo' ou un token fine-grained avec accès aux dépôts.")
                return jsonify(payload)
            else:
                return jsonify({'success': False, 'error': 'Erreur lors de la sauvegarde'}), 500
        
        elif request.method == 'DELETE':
            if delete_user_pat_token(user_id, 'github'):
                logger.info(f"🗑️ PAT GitHub supprimé pour user {user_id}")
                return jsonify({'success': True, 'message': 'Token supprimé'})
            else:
                return jsonify({'success': False, 'error': 'Erreur lors de la suppression'}), 500
    
    @app.route('/api/user/pat/gitlab', methods=['GET', 'POST', 'DELETE'])
    @login_required
    def gitlab_pat_management():
        """Gère le token personnel GitLab de l'utilisateur (table user_personal_tokens)"""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        if request.method == 'GET':
            info = get_user_pat_info(user_id, 'gitlab')
            return jsonify({'success': True, **info})
        
        elif request.method == 'POST':
            data = request.get_json()
            token = data.get('token', '').strip()
            
            if not token:
                return jsonify({'success': False, 'error': 'Token requis'}), 400
            
            try:
                test_response = requests.get(
                    "https://gitlab.com/api/v4/user",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=10
                )
                if test_response.status_code != 200:
                    return jsonify({'success': False, 'error': 'Token GitLab invalide'}), 400
                
                user_data = test_response.json()
                username = user_data.get('username')
                scopes = "api,read_repository,write_repository"
                
                if save_user_pat_token(user_id, 'gitlab', token, scopes):
                    logger.info(f"✅ PAT GitLab enregistré pour user {user_id} (username: {username})")
                    return jsonify({
                        'success': True,
                        'message': 'Token enregistré avec succès',
                        'scopes': scopes,
                        'username': username
                    })
                else:
                    return jsonify({'success': False, 'error': 'Erreur lors de la sauvegarde'}), 500
            except Exception as e:
                return jsonify({'success': False, 'error': f'Erreur de vérification: {str(e)}'}), 400
        
        elif request.method == 'DELETE':
            if delete_user_pat_token(user_id, 'gitlab'):
                logger.info(f"🗑️ PAT GitLab supprimé pour user {user_id}")
                return jsonify({'success': True, 'message': 'Token supprimé'})
            else:
                return jsonify({'success': False, 'error': 'Erreur lors de la suppression'}), 500
    
    @app.route('/api/user/pat/bitbucket', methods=['GET', 'POST', 'DELETE'])
    @login_required
    def bitbucket_pat_management():
        """Gère le token personnel Bitbucket de l'utilisateur (table user_personal_tokens)"""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        if request.method == 'GET':
            info = get_user_pat_info(user_id, 'bitbucket')
            return jsonify({'success': True, **info})
        
        elif request.method == 'POST':
            data = request.get_json()
            token = data.get('token', '').strip()
            
            if not token:
                return jsonify({'success': False, 'error': 'Token requis'}), 400
            
            try:
                test_response = requests.get(
                    "https://api.bitbucket.org/2.0/user",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=10
                )
                if test_response.status_code != 200:
                    return jsonify({'success': False, 'error': 'Token Bitbucket invalide'}), 400
                
                user_data = test_response.json()
                username = user_data.get('username')
                scopes = "account,email,repository,write"
                
                if save_user_pat_token(user_id, 'bitbucket', token, scopes):
                    logger.info(f"✅ PAT Bitbucket enregistré pour user {user_id} (username: {username})")
                    return jsonify({
                        'success': True,
                        'message': 'Token enregistré avec succès',
                        'scopes': scopes,
                        'username': username
                    })
                else:
                    return jsonify({'success': False, 'error': 'Erreur lors de la sauvegarde'}), 500
            except Exception as e:
                return jsonify({'success': False, 'error': f'Erreur de vérification: {str(e)}'}), 400
        
        elif request.method == 'DELETE':
            if delete_user_pat_token(user_id, 'bitbucket'):
                logger.info(f"🗑️ PAT Bitbucket supprimé pour user {user_id}")
                return jsonify({'success': True, 'message': 'Token supprimé'})
            else:
                return jsonify({'success': False, 'error': 'Erreur lors de la suppression'}), 500
    
    @app.route('/api/user/pat/test', methods=['POST'])
    @login_required
    def test_pat_token():
        """Teste un token sans le sauvegarder"""
        data = request.get_json()
        platform = data.get('platform', 'github')
        token = data.get('token', '').strip()
        
        if not token:
            return jsonify({'success': False, 'error': 'Token requis'}), 400
        
        if platform == 'github':
            is_valid, scopes, username = verify_github_pat_token(token)
            if is_valid:
                return jsonify({
                    'success': True,
                    'message': 'Token valide',
                    'scopes': scopes,
                    'username': username
                })
            else:
                return jsonify({'success': False, 'error': scopes or 'Token invalide'}), 400
        
        elif platform == 'gitlab':
            try:
                test_response = requests.get(
                    "https://gitlab.com/api/v4/user",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=10
                )
                if test_response.status_code == 200:
                    user_data = test_response.json()
                    return jsonify({
                        'success': True,
                        'message': 'Token valide',
                        'scopes': 'api,read_repository,write_repository',
                        'username': user_data.get('username')
                    })
                else:
                    return jsonify({'success': False, 'error': 'Token GitLab invalide'}), 400
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)}), 400
        
        elif platform == 'bitbucket':
            try:
                test_response = requests.get(
                    "https://api.bitbucket.org/2.0/user",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=10
                )
                if test_response.status_code == 200:
                    user_data = test_response.json()
                    return jsonify({
                        'success': True,
                        'message': 'Token valide',
                        'scopes': 'account,email,repository,write',
                        'username': user_data.get('username')
                    })
                else:
                    return jsonify({'success': False, 'error': 'Token Bitbucket invalide'}), 400
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)}), 400
        
        return jsonify({'success': False, 'error': 'Plateforme non supportée'}), 400
    
    # ==================== ROUTES DEVICE FLOW ====================
    
    @app.route('/api/device/github/start', methods=['POST'])
    @login_required
    def github_device_start():
        """Démarre le Device Flow GitHub"""
        try:
            client_id = app.config.get('GITHUB_CLIENT_ID')
            if not client_id:
                return jsonify({'success': False, 'error': 'GitHub OAuth non configuré'}), 400
            
            response = requests.post(
                'https://github.com/login/device/code',
                headers={'Accept': 'application/json', 'Content-Type': 'application/json'},
                json={
                    'client_id': client_id,
                    'scope': 'repo workflow user:email'
                },
                timeout=30
            )
            
            if response.status_code != 200:
                return jsonify({'success': False, 'error': 'Erreur GitHub'}), 500
            
            data = response.json()
            
            session['github_device_code'] = data.get('device_code')
            
            return jsonify({
                'success': True,
                'user_code': data.get('user_code'),
                'verification_uri': data.get('verification_uri'),
                'device_code': data.get('device_code'),
                'interval': data.get('interval', 5)
            })
            
        except Exception as e:
            logger.error(f"Erreur device start GitHub: {e}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/device/github/token', methods=['POST'])
    @login_required
    def github_device_token():
        """Vérifie l'autorisation GitHub et récupère le token."""
        try:
            data = request.get_json()
            device_code = data.get('device_code')
            
            if not device_code:
                device_code = session.get('github_device_code')
            
            if not device_code:
                return jsonify({'success': False, 'error': 'No device code'}), 400
            
            client_id = app.config.get('GITHUB_CLIENT_ID')
            client_secret = app.config.get('GITHUB_CLIENT_SECRET')
            
            response = requests.post(
                'https://github.com/login/oauth/access_token',
                headers={'Accept': 'application/json', 'Content-Type': 'application/json'},
                json={
                    'client_id': client_id,
                    'client_secret': client_secret,
                    'device_code': device_code,
                    'grant_type': 'urn:ietf:params:oauth:grant-type:device_code'
                },
                timeout=30
            )
            
            token_data = response.json()
            
            if token_data.get('access_token'):
                access_token = token_data.get('access_token')
                
                try:
                    verify_response = requests.get(
                        "https://api.github.com/user",
                        headers={"Authorization": f"token {access_token}", "Accept": "application/vnd.github.v3+json"},
                        timeout=10
                    )
                    scopes = verify_response.headers.get('X-OAuth-Scopes', '')
                    logger.info(f"Scopes GitHub détectés: {scopes}")
                except Exception as e:
                    logger.error(f"Impossible de vérifier les scopes: {e}")
                    return jsonify({'success': False, 'error': 'Impossible de vérifier les permissions du token'}), 400
                
                scopes_list = [s.strip().lower() for s in scopes.split(',') if s.strip()]
                has_repo_scope = 'repo' in scopes_list
                
                if not has_repo_scope:
                    logger.warning(f"❌ TOKEN REFUSÉ - Scope 'repo' manquant. Scopes obtenus: {scopes_list}")
                    
                    session.pop('github_device_code', None)
                    
                    error_message = "❌ Token REFUSÉ: permission 'repo' manquante!\n\n"
                    error_message += "Lors de l'autorisation sur GitHub, vous devez COCHER LA CASE 'repo' (toutes les sous-cases).\n\n"
                    error_message += f"Scopes obtenus: {scopes if scopes else 'aucun'}\n\n"
                    error_message += "Veuillez recommencer et autoriser l'accès complet aux dépôts."
                    
                    return jsonify({
                        'success': False, 
                        'error': error_message
                    }), 400
                
                # Vérification en LECTURE SEULE (l'ancien test créait puis supprimait un dépôt privé
                # dans le compte de l'utilisateur, ce qui laissait un dépôt orphelin en cas d'échec).
                try:
                    test_response = requests.get(
                        "https://api.github.com/user/repos",
                        headers={"Authorization": f"token {access_token}", "Accept": "application/vnd.github.v3+json"},
                        params={'per_page': 1, 'affiliation': 'owner,collaborator,organization_member'},
                        timeout=10
                    )
                    if test_response.status_code in (401, 403):
                        logger.error(f"❌ TOKEN REFUSÉ - Ne peut pas lire les dépôts (HTTP {test_response.status_code})")
                        session.pop('github_device_code', None)
                        return jsonify({
                            'success': False,
                            'error': "❌ Token REFUSÉ: impossible de lire vos dépôts.\n\nLe scope 'repo' doit être activé lors de l'autorisation."
                        }), 400
                    logger.info("✅ Test de lecture des dépôts réussi")
                except Exception as test_err:
                    logger.warning(f"Test de lecture des dépôts échoué: {test_err}")
                
                user_id = session.get('user_id')
                if save_user_pat_token(user_id, 'github', access_token, scopes):
                    session.pop('github_device_code', None)
                    logger.info(f"✅ Token GitHub sauvegardé avec scopes: {scopes}")
                    return jsonify({
                        'success': True,
                        'access_token': access_token,
                        'scope': scopes
                    })
                else:
                    return jsonify({'success': False, 'error': 'Erreur lors de la sauvegarde'}), 500
            
            elif token_data.get('error') == 'authorization_pending':
                return jsonify({'success': False, 'error': 'authorization_pending'}), 202
            
            elif token_data.get('error') == 'expired_token':
                session.pop('github_device_code', None)
                return jsonify({'success': False, 'error': 'expired_token'}), 400
            
            else:
                return jsonify({'success': False, 'error': token_data.get('error', 'unknown')}), 400
            
        except Exception as e:
            logger.error(f"Erreur device token GitHub: {e}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== ROUTES DEBUG ====================
    
    @app.route('/api/debug/session')
    @login_required
    def debug_session():
        return jsonify({
            'user_id': session.get('user_id'),
            'user_email': session.get('user_email'),
            'user_name': session.get('user_name'),
            'user_platform': session.get('user_platform'),
            'user_avatar': session.get('user_avatar'),
            'logged_in': session.get('logged_in'),
            'has_custom_email': session.get('has_custom_email', False),
            'has_access_token': bool(session.get('access_token')),
            'session_keys': list(session.keys())
        })
    
    @app.route('/api/debug/baserow-email')
    @login_required
    def debug_baserow_email():
        user_id = session.get('user_id')
        email = get_user_email_directly_from_baserow(app, user_id) if user_id else None
        
        return jsonify({
            'user_id': user_id,
            'email_from_db': email,
            'session_email': session.get('user_email')
        })
    
    @app.route('/api/debug/check-conversations')
    @login_required
    def check_conversations():
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        from sqlalchemy import func
        
        messages_count = ChatMessage.query.filter_by(user_id=user_id).count()
        sessions = ChatSession.query.filter_by(user_id=user_id, is_active=True).all()
        unique_conversations = db.session.query(
            ChatMessage.conversation_id,
            func.count(ChatMessage.id).label('count')
        ).filter_by(user_id=user_id).group_by(ChatMessage.conversation_id).all()
        
        return jsonify({
            'success': True,
            'user_id': user_id,
            'messages_count': messages_count,
            'sessions_count': len(sessions),
            'sessions': [s.to_dict() for s in sessions],
            'unique_conversations': [{'id': c[0], 'count': c[1]} for c in unique_conversations]
        })
    
    @app.route('/api/chat/sync-sessions', methods=['POST'])
    @login_required
    def sync_chat_sessions_route():
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            created_count = sync_chat_sessions(app, user_id)
            
            return jsonify({
                'success': True,
                'sessions_created': created_count,
                'message': f'{created_count} sessions créées'
            })
            
        except Exception as e:
            logger.error(f"Erreur synchronisation: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== API CHAT (AVEC MODEL_ID) ====================
    
    @app.route('/api/gemini/chat/message', methods=['POST'])
    @login_required
    def chat_message():
        chat_engine = get_chat_engine()
        if not chat_engine:
            return jsonify({'success': False, 'error': 'Chat engine not available'}), 503
        
        try:
            data = request.get_json()
            prompt = data.get('prompt', '')
            conversation_id = data.get('conversation_id')
            requested_level = data.get('generation_level', 'fast')
            model_id = _extract_model_id_from_payload(data)
            
            if not prompt:
                return jsonify({'success': False, 'error': 'Empty message'}), 400
            
            if not conversation_id:
                conversation_id = str(uuid.uuid4())
            
            user_id = str(session.get('user_id'))
            
            effective_level = get_effective_generation_level(user_id, requested_level)
            if effective_level != requested_level:
                logger.info(f"ℹ️ Niveau {requested_level} non autorisé pour user {user_id}, utilisation de {effective_level}")
            
            if model_id:
                logger.info(f"🎯 Modèle demandé par l'utilisateur: {model_id}")
            else:
                logger.info(f"🎯 Aucun model_id fourni → modèle par défaut du catalogue")
            
            user_msg_saved = save_chat_message(app, user_id, conversation_id, 'user', prompt, '')
            if not user_msg_saved:
                logger.error("Failed to save user message")
                return jsonify({'success': False, 'error': 'Failed to save message'}), 500
            
            ai_history = get_conversation_messages_for_ai(app, user_id, conversation_id, limit=50)
            
            # 🆕 NEW : on passe model_id à send_message (fallback géré côté ChatEngine)
            result = chat_engine.send_message(
                prompt,
                ai_history,
                generation_level=effective_level,
                model_id=model_id,
            )
            
            if result.get('success'):
                ai_response = result.get('response', '')
                save_chat_message(app, user_id, conversation_id, 'assistant', ai_response, '')
                
                return jsonify({
                    'success': True,
                    'response': ai_response,
                    'conversation_id': conversation_id,
                    'provider': 'auto',
                    'model_id': result.get('model_id'),
                    'model_used': result.get('model_used'),
                    'generation_level': effective_level,
                    'requested_level': requested_level,
                    'level_enforced': effective_level != requested_level
                })
            else:
                return jsonify({
                    'success': False,
                    'error': result.get('error', 'AI Error')
                }), 500
                
        except Exception as e:
            logger.error(f"Error in chat_message: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/message/stream', methods=['POST'])
    @login_required
    def chat_message_stream():
        """Streaming temps réel (texte brut) consommé par le frontend via fetch + reader."""
        chat_engine = get_chat_engine()
        if not chat_engine:
            return jsonify({'success': False, 'error': 'Chat engine not available'}), 503

        try:
            data = request.get_json(silent=True) or {}
            prompt = (data.get('prompt') or '').strip()
            conversation_id = data.get('conversation_id') or str(uuid.uuid4())
            requested_level = data.get('generation_level', 'fast')
            model_id = _extract_model_id_from_payload(data)

            if not prompt:
                return jsonify({'success': False, 'error': 'Empty message'}), 400

            user_id = session.get('user_id')
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401

            effective_level = get_effective_generation_level(user_id, requested_level)
            if effective_level != requested_level:
                logger.info(f"ℹ️ Niveau {requested_level} non autorisé pour user {user_id}, utilisation de {effective_level}")

            if model_id:
                logger.info(f"🎯 [STREAM] Modèle demandé: {model_id}")
            else:
                logger.info(f"🎯 [STREAM] Aucun model_id fourni → modèle par défaut")

            # L'historique est lu AVANT d'enregistrer le message courant :
            # le moteur ajoute lui-même le prompt à la fin (sinon il serait en double).
            ai_history = get_conversation_messages_for_ai(app, str(user_id), conversation_id, limit=50)
            save_chat_message(app, str(user_id), conversation_id, 'user', prompt, '')

            def generate():
                pieces = []
                failed = False
                try:
                    # 🆕 NEW : on passe model_id à stream_message_realtime
                    for piece in chat_engine.stream_message_realtime(
                        prompt=prompt,
                        conversation_history=ai_history,
                        generation_level=effective_level,
                        user_id=int(user_id),
                        conversation_id=conversation_id,
                        model_id=model_id,
                    ):
                        if not pieces and piece.startswith('Erreur:'):
                            failed = True
                        pieces.append(piece)
                        yield piece
                except Exception as stream_error:
                    failed = True
                    logger.error(f"Error while streaming chat response: {stream_error}")
                    import traceback
                    traceback.print_exc()
                    yield f"\n\nErreur: {stream_error}"
                finally:
                    full_response = ''.join(pieces)
                    if full_response.strip() and not failed:
                        try:
                            save_chat_message(app, str(user_id), conversation_id, 'assistant', full_response, '')
                        except Exception as save_error:
                            logger.error(f"Impossible d'enregistrer la réponse: {save_error}")

            return Response(
                stream_with_context(generate()),
                mimetype='text/plain; charset=utf-8',
                headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'}
            )

        except Exception as e:
            logger.error(f"Error in chat_message_stream: {str(e)}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500

    @app.route('/api/gemini/chat/continue', methods=['POST'])
    @login_required
    def continue_generation():
        """Nouvelle route pour continuer une génération interrompue."""
        try:
            data = request.get_json()
            task_uuid = data.get('task_uuid')
            
            if not task_uuid:
                return jsonify({'success': False, 'error': 'task_uuid is required'}), 400
            
            user_id = session.get('user_id')
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            chat_engine = get_chat_engine()
            if not chat_engine:
                return jsonify({'success': False, 'error': 'Chat engine not available'}), 503
            
            task = get_generation_task(task_uuid, user_id)
            if not task:
                return jsonify({'success': False, 'error': 'Task not found'}), 404
            
            if task.status in ['completed', 'failed', 'cancelled']:
                return jsonify({
                    'success': True,
                    'chunk': '',
                    'status': task.status,
                    'is_finished': True,
                    'message': f'Generation already {task.status}'
                })
            
            if task.status != 'paused':
                return jsonify({
                    'success': False,
                    'error': f'Task is not paused (status: {task.status})'
                }), 400
            
            success, chunk_text = generate_next_chunk(task, chat_engine)
            
            if not success:
                return jsonify({'success': False, 'error': 'Failed to generate chunk'}), 500
            
            assistant_message = ChatMessage.query.filter_by(
                user_id=user_id,
                conversation_id=task.conversation_id,
                role='assistant'
            ).order_by(ChatMessage.timestamp.desc()).first()
            
            if assistant_message:
                assistant_message.content = (assistant_message.content or '') + chunk_text
                db.session.commit()
                logger.info(f"✅ Chunk ajouté au message assistant existant (id: {assistant_message.id})")
            else:
                save_chat_message(app, str(user_id), task.conversation_id, 'assistant', chunk_text, '')
                logger.info(f"✅ Nouveau message assistant créé avec le chunk")
            
            return jsonify({
                'success': True,
                'chunk': chunk_text,
                'task_uuid': task.task_uuid,
                'status': task.status,
                'chunk_index': task.chunk_index,
                'is_finished': task.status == 'completed',
                'error': task.error_message
            })
            
        except Exception as e:
            logger.error(f"Error in continue_generation: {str(e)}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/task/<task_uuid>', methods=['GET'])
    @login_required
    def get_generation_task_status(task_uuid):
        """Récupère l'état complet d'une tâche de génération."""
        try:
            user_id = session.get('user_id')
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            status = get_task_status(task_uuid, user_id)
            
            if status.get('error'):
                return jsonify({'success': False, 'error': status['error']}), 404
            
            return jsonify({
                'success': True,
                'task': status
            })
            
        except Exception as e:
            logger.error(f"Error in get_generation_task_status: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/task/<task_uuid>/cancel', methods=['POST'])
    @login_required
    def cancel_generation_task_route(task_uuid):
        """Annule une tâche de génération en cours."""
        try:
            user_id = session.get('user_id')
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            success = cancel_generation_task(task_uuid, user_id)
            
            if success:
                return jsonify({'success': True, 'message': 'Generation cancelled'})
            else:
                return jsonify({'success': False, 'error': 'Task not found'}), 404
            
        except Exception as e:
            logger.error(f"Error in cancel_generation_task_route: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/task/<task_uuid>', methods=['DELETE'])
    @login_required
    def delete_generation_task_route(task_uuid):
        """Supprime une tâche de génération terminée."""
        try:
            user_id = session.get('user_id')
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            success = delete_generation_task(task_uuid, user_id)
            
            if success:
                return jsonify({'success': True, 'message': 'Task deleted'})
            else:
                return jsonify({'success': False, 'error': 'Task not found'}), 404
            
        except Exception as e:
            logger.error(f"Error in delete_generation_task_route: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/history/<conversation_id>', methods=['GET'])
    @login_required
    def get_chat_history(conversation_id):
        """Récupère l'historique des messages d'une conversation spécifique."""
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            logger.info(f"📜 Récupération de l'historique pour conversation: {conversation_id}, user: {user_id}")
            
            messages = get_conversation_history(app, user_id, conversation_id, limit=200)
            
            formatted_messages = []
            for msg in messages:
                files = []
                if msg.get('files_data'):
                    try:
                        files = json.loads(msg['files_data'])
                    except:
                        files = []
                
                formatted_messages.append({
                    'type': msg['role'],
                    'content': msg['content'],
                    'timestamp': msg['timestamp'],
                    'files': files
                })
            
            logger.info(f"✅ {len(formatted_messages)} messages récupérés pour la conversation {conversation_id}")
            
            return jsonify({
                'success': True,
                'history': formatted_messages,
                'conversation_id': conversation_id
            })
            
        except Exception as e:
            logger.error(f"❌ Erreur dans get_chat_history: {str(e)}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/conversations', methods=['GET'])
    @login_required
    def get_conversations():
        """Récupère la liste des conversations de l'utilisateur pour la barre latérale."""
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            logger.info(f"📋 Récupération des conversations pour user_id: {user_id}")
            
            conversations = get_user_conversations(app, user_id, limit=50)
            
            logger.info(f"✅ {len(conversations)} conversation(s) récupérées")
            
            return jsonify({
                'success': True,
                'conversations': conversations
            })
            
        except Exception as e:
            logger.error(f"❌ Erreur dans get_conversations: {str(e)}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500

    @app.route('/api/gemini/chat/delete/<conversation_id>', methods=['DELETE', 'POST'])
    @login_required
    def delete_single_chat_conversation(conversation_id):
        """Supprime UNE conversation (messages + session) de l'utilisateur connecté."""
        try:
            user_id = session.get('user_id')
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            conversation_id = str(conversation_id or '').strip()
            if not conversation_id:
                return jsonify({'success': False, 'error': 'Missing conversation id'}), 400
            if delete_conversation(app, str(user_id), conversation_id):
                return jsonify({'success': True, 'message': 'Conversation deleted', 'conversation_id': conversation_id})
            return jsonify({'success': False, 'error': 'Failed to delete conversation'}), 500
        except Exception as e:
            logger.error(f"❌ Erreur dans delete_single_chat_conversation: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500

    @app.route('/api/gemini/chat/delete_all', methods=['DELETE'])
    @login_required
    def delete_all_chat_conversations():
        """Supprime TOUTES les conversations et messages de l'utilisateur."""
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            from sqlalchemy import func
            count_result = db.session.query(
                func.count(ChatMessage.id)
            ).filter_by(user_id=user_id).scalar()
            
            logger.info(f"🗑️ Suppression de toutes les conversations pour user {user_id} ({count_result} messages)")
            
            success = delete_all_user_conversations(app, str(user_id))
            
            if success:
                sync_chat_sessions(app, user_id)
                
                return jsonify({
                    'success': True,
                    'message': f'All conversations deleted successfully ({count_result} messages removed)',
                    'deleted_count': count_result
                })
            else:
                return jsonify({
                    'success': False,
                    'error': 'Failed to delete conversations'
                }), 500
            
        except Exception as e:
            logger.error(f"❌ Erreur dans delete_all_chat_conversations: {str(e)}")
            import traceback
            traceback.print_exc()
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/extract-files', methods=['POST'])
    @login_required
    def extract_files_from_response():
        """Extrait les fichiers d'un message assistant en RESPECTANT les noms donnés par l'IA."""
        try:
            data = request.get_json()
            message_content = data.get('message', '')
            conversation_id = data.get('conversation_id')
            message_index = data.get('message_index', None)
            
            if not message_content:
                return jsonify({'success': False, 'error': 'Message content is required'}), 400
            
            files = extract_files_from_ai_response(message_content)
            
            if files:
                logger.info(f"✅ {len(files)} fichiers extraits du message (conversation: {conversation_id})")
                for f in files:
                    logger.info(f"   📄 {f['path']}")
            else:
                logger.info(f"ℹ️ Aucun fichier trouvé dans le message (conversation: {conversation_id})")
            
            return jsonify({
                'success': True,
                'files': files,
                'count': len(files)
            })
            
        except Exception as e:
            logger.error(f"Erreur extract_files_from_response: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/forge/extract-structure', methods=['POST'])
    @login_required
    def extract_file_structure():
        """Extrait UNIQUEMENT la structure des fichiers (chemins) d'un message assistant."""
        try:
            data = request.get_json()
            message_content = data.get('message_content', '')
            conversation_id = data.get('conversation_id')
            model_id = _extract_model_id_from_payload(data)
            
            if not message_content:
                return jsonify({'success': False, 'error': 'Message content is required'}), 400
            
            logger.info(f"🔍 Extraction de structure pour message (conversation: {conversation_id})")
            logger.info(f"   Longueur du message: {len(message_content)} caractères")
            
            chat_engine = get_chat_engine()
            if not chat_engine:
                return jsonify({'success': False, 'error': 'Chat engine not available'}), 503
            
            structure = chat_engine.extract_file_structure(message_content)
            
            if structure:
                logger.info(f"✅ Structure extraite: {len(structure)} fichier(s)")
                for f in structure:
                    logger.info(f"   📁 {f}")
            else:
                logger.info(f"ℹ️ Aucune structure trouvée dans le message")
            
            return jsonify({
                'success': True,
                'structure': structure,
                'count': len(structure)
            })
            
        except Exception as e:
            logger.error(f"Erreur extract_file_structure: {str(e)}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== API FORGE (AVEC NOTIFICATIONS) ====================
    
    @app.route('/api/forge/execute', methods=['POST'])
    @login_required
    def forge_execute():
        try:
            data = request.get_json()
            
            prompt = data.get('prompt', '').strip()
            platform = data.get('platform', '').lower()
            repository = data.get('repository', {})
            branch = data.get('branch', 'main')
            project_context = data.get('project_context', '')
            requested_level = data.get('generation_level', 'fast')
            
            if not prompt:
                return jsonify({'success': False, 'error': 'Prompt is required'}), 400
            
            if platform not in ['github', 'gitlab', 'bitbucket']:
                return jsonify({'success': False, 'error': f'Unsupported platform: {platform}'}), 400
            
            user_id = session.get('user_id')
            effective_level = get_effective_generation_level(user_id, requested_level)
            if effective_level != requested_level:
                logger.info(f"ℹ️ Niveau {requested_level} non autorisé pour user {user_id}, utilisation de {effective_level}")
            
            repo_name = None
            workspace = None
            
            if platform == 'github':
                owner = repository.get('owner')
                repo_name = repository.get('repo')
                if not owner or not repo_name:
                    return jsonify({'success': False, 'error': 'Missing repository owner/repo for GitHub'}), 400
                repo_name = repo_name
            
            elif platform == 'gitlab':
                project_id = repository.get('project_id')
                if project_id:
                    if '/' in project_id:
                        repo_name = project_id.split('/')[-1]
                    else:
                        repo_name = project_id
                else:
                    owner = repository.get('owner')
                    repo_name = repository.get('repo')
                    if not owner or not repo_name:
                        return jsonify({'success': False, 'error': 'Missing repository owner/repo for GitLab'}), 400
            
            elif platform == 'bitbucket':
                workspace = repository.get('workspace')
                repo_slug = repository.get('repo_slug')
                if not workspace or not repo_slug:
                    return jsonify({'success': False, 'error': 'Missing workspace/repo_slug for Bitbucket'}), 400
                repo_name = repo_slug
            
            if not repo_name:
                return jsonify({'success': False, 'error': 'Repository name could not be determined'}), 400
            
            access_token = session.get('access_token')
            
            if not user_id or not access_token:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            new_task = ForgeTask(
                user_id=user_id,
                platform=platform,
                repository_name=repo_name,
                status='pending',
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            
            db.session.add(new_task)
            db.session.commit()
            
            task_id = new_task.id
            task_uuid = new_task.task_uuid
            
            logger.info(f"Nouvelle tâche forge créée via route legacy: {task_uuid} (niveau: {effective_level})")
            
            forge_engine = get_forge_engine()
            
            if not forge_engine:
                new_task.status = 'failed'
                new_task.error_message = 'Forge engine not available'
                new_task.completed_at = datetime.utcnow()
                db.session.commit()
                return jsonify({'success': False, 'error': 'Forge engine not available'}), 503
            
            import threading
            
            def forge_task_with_notification():
                try:
                    forge_engine.execute_forge_async(
                        app=app,
                        task_id=task_id,
                        user_prompt=prompt,
                        platform=platform,
                        repo_name=repo_name,
                        access_token=access_token,
                        workspace=workspace,
                        project_context=project_context,
                        branch=branch,
                        generation_level=effective_level
                    )
                    
                    with app.app_context():
                        task = ForgeTask.query.get(task_id)
                        if task:
                            if task.status == 'completed':
                                create_forge_notification(
                                    user_id=user_id,
                                    task_id=task_id,
                                    repository_name=repo_name,
                                    success=True,
                                    files_count=task.files_count or 0
                                )
                            elif task.status == 'failed':
                                create_forge_notification(
                                    user_id=user_id,
                                    task_id=task_id,
                                    repository_name=repo_name,
                                    success=False
                                )
                            
                except Exception as e:
                    logger.error(f"Erreur dans forge_task_with_notification: {e}")
                    with app.app_context():
                        create_forge_notification(
                            user_id=user_id,
                            task_id=task_id,
                            repository_name=repo_name,
                            success=False
                        )
            
            thread = threading.Thread(
                target=forge_task_with_notification
            )
            thread.daemon = True
            thread.start()
            
            logger.info(f"Thread de forge démarré pour tâche {task_uuid} (niveau: {effective_level})")
            
            return jsonify({
                'success': True,
                'task_id': task_id,
                'task_uuid': task_uuid,
                'status': 'pending',
                'generation_level': effective_level,
                'message': 'Project generation started asynchronously',
                'check_status_url': f'/api/forge/tasks/{task_id}'
            }), 202
                
        except Exception as e:
            logger.error(f"Error in forge_execute: {str(e)}")
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/forge/tasks', methods=['GET'])
    @login_required
    def get_forge_tasks():
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            limit = request.args.get('limit', 50, type=int)
            offset = request.args.get('offset', 0, type=int)
            status_filter = request.args.get('status', None)
            
            query = ForgeTask.query.filter_by(user_id=user_id)
            
            if status_filter:
                query = query.filter_by(status=status_filter)
            
            tasks = query.order_by(ForgeTask.created_at.desc()).offset(offset).limit(limit).all()
            
            return jsonify({
                'success': True,
                'tasks': [t.to_dict() for t in tasks],
                'total': query.count(),
                'limit': limit,
                'offset': offset
            })
            
        except Exception as e:
            logger.error(f"Error in get_forge_tasks: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/forge/tasks/<int:task_id>', methods=['GET'])
    @login_required
    def get_forge_task(task_id):
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            task = ForgeTask.query.filter_by(id=task_id, user_id=user_id).first()
            
            if not task:
                return jsonify({'success': False, 'error': 'Task not found'}), 404
            
            return jsonify({
                'success': True,
                'task': task.to_dict()
            })
            
        except Exception as e:
            logger.error(f"Error in get_forge_task: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/forge/repositories')
    @login_required
    def forge_repositories():
        try:
            user_id = session.get('user_id')
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401

            platform = _git_platform_for_request()
            if not platform:
                # Connexion Indpns / aucune plateforme Git : pas d'erreur, simplement aucune liste
                return jsonify({'success': True, 'platform': session.get('user_platform'),
                                'repositories': [], 'notes': []}), 200

            # personnel (Paramètres/Forge) + plugin + OAuth de connexion, FUSIONNÉS
            session_platform = session.get('user_platform')
            oauth_token = session.get('access_token') if platform == session_platform else None
            report = get_user_repositories_report(user_id, platform, oauth_token)

            formatted_repos = []
            for repo in report['repos']:
                item = {
                    'id': repo['id'],
                    'name': repo['name'],
                    'full_name': repo['full_name'],
                    'default_branch': repo.get('default_branch', 'main'),
                    'private': repo['private'],
                    'url': repo['url'],
                    'platform': platform,
                }
                if platform == 'bitbucket':
                    item['workspace'] = repo['full_name'].split('/')[0] if '/' in repo['full_name'] else None
                    item['repo_slug'] = repo['name']
                formatted_repos.append(item)

            return jsonify({
                'success': True,
                'platform': platform,
                'repositories': formatted_repos,
                'notes': report['notes'],
                'token_source': ','.join(report['sources']),
            }), 200

        except Exception as e:
            logger.error(f"Error in forge_repositories: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== API ANALYSE INTELLIGENTE DE DÉPÔTS GIT ====================
    
    @app.route('/api/repositories/list', methods=['GET'])
    @login_required
    def list_user_repositories():
        """
        Liste TOUS les dépôts de l'utilisateur (publics ET privés), toutes plateformes confondues
        (GitHub + GitLab + Bitbucket) : plateforme de connexion + toute plateforme dont il a un token
        (Paramètres/Forge, Plugins). Fonctionne aussi pour une connexion Indpns qui a un token Git.
        `?platform=github` limite à une seule plateforme.
        """
        try:
            user_id = session.get('user_id')
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401

            session_platform = session.get('user_platform')
            if session_platform not in git_tokens.GIT_PLATFORMS:
                session_platform = None
            only_platform = (request.args.get('platform') or '').strip().lower() or None
            if only_platform and only_platform not in git_tokens.GIT_PLATFORMS:
                return jsonify({'success': False, 'error': f'Unsupported platform: {only_platform}'}), 400

            repositories, meta = get_user_repositories_multi(
                user_id, session_platform, session.get('access_token'), only_platform=only_platform
            )
            sources = sorted({src for m in meta.values() for src in (m.get('source') or '').split(',') if src})
            has_pat = any(src in ('personal', 'plugin') for src in sources)

            per_platform = ', '.join('%s=%s' % (p, m.get('count')) for p, m in meta.items())
            logger.info(f"📁 Dépôts user {user_id}: {len(repositories)} ({per_platform or 'aucune plateforme'})")

            return jsonify({
                'success': True,
                'platform': session_platform or (next(iter(meta), None)),
                'repositories': repositories,
                'count': len(repositories),
                'platforms': {p: {'count': m.get('count', 0), 'status': m.get('status', 0)} for p, m in meta.items()},
                'notes': _repo_notes_flat(meta),
                'token_source': ','.join(sources),
                'has_pat': has_pat,
            })

        except Exception as e:
            logger.error(f"Erreur list_user_repositories: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/repositories/import', methods=['POST'])
    @login_required
    def import_repository():
        """IMPORT INTELLIGENT: Importe un dépôt sans charger tout son contenu."""
        try:
            data = request.get_json()
            repo_full_name = data.get('repo_full_name')
            branch = data.get('branch', 'main')
            
            if not repo_full_name:
                return jsonify({'success': False, 'error': 'Repository name is required'}), 400
            
            user_id = session.get('user_id')
            
            # Jeton qui peut RÉELLEMENT lire ce dépôt (personnel / plugin / OAuth), plateforme du dépôt choisi
            platform, effective_token, err = _open_repo_or_error(data, repo_full_name)
            if err:
                return err
            
            logger.info(f"📦 Import intelligent du dépôt {platform}/{repo_full_name} pour user {user_id}")
            
            summary_result = get_repository_summary(platform, effective_token, repo_full_name, branch)
            if not summary_result.get('success'):
                return jsonify({'success': False, 'error': summary_result.get('error', 'Failed to get repository summary')}), 502
            
            structure_result = get_repository_structure(platform, effective_token, repo_full_name, branch)
            if not structure_result.get('success'):
                return jsonify({'success': False, 'error': structure_result.get('error', 'Failed to get repository structure')}), 502
            
            return jsonify({
                'success': True,
                'repo_name': repo_full_name,
                'branch': branch,
                'summary': summary_result.get('summary'),
                'structure': structure_result.get('structure'),
                'message': f"Dépôt importé avec succès. {structure_result['structure']['total_files']} fichiers disponibles."
            })
            
        except Exception as e:
            logger.error(f"Erreur import_repository: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/repositories/structure', methods=['GET'])
    @login_required
    def get_repository_structure_route():
        """Récupère UNIQUEMENT la structure du dépôt (arborescence, pas le contenu)."""
        try:
            repo_full_name = request.args.get('repo_full_name')
            branch = request.args.get('branch', 'main')
            
            if not repo_full_name:
                return jsonify({'success': False, 'error': 'Repository name is required'}), 400
            
            platform, effective_token, err = _open_repo_or_error(request.args, repo_full_name)
            if err:
                return err
            
            result = get_repository_structure(platform, effective_token, repo_full_name, branch)
            
            if result.get('success'):
                return jsonify({
                    'success': True,
                    'structure': result.get('structure')
                })
            else:
                return jsonify({'success': False, 'error': result.get('error')}), 500
            
        except Exception as e:
            logger.error(f"Erreur get_repository_structure: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/repositories/summary', methods=['GET'])
    @login_required
    def get_repository_summary_route():
        """Récupère un résumé du dépôt (statistiques, sans le contenu des fichiers)."""
        try:
            repo_full_name = request.args.get('repo_full_name')
            branch = request.args.get('branch', 'main')
            
            if not repo_full_name:
                return jsonify({'success': False, 'error': 'Repository name is required'}), 400
            
            platform, effective_token, err = _open_repo_or_error(request.args, repo_full_name)
            if err:
                return err
            
            result = get_repository_summary(platform, effective_token, repo_full_name, branch)
            
            if result.get('success'):
                return jsonify({
                    'success': True,
                    'summary': result.get('summary')
                })
            else:
                return jsonify({'success': False, 'error': result.get('error')}), 500
            
        except Exception as e:
            logger.error(f"Erreur get_repository_summary: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/repositories/file', methods=['GET'])
    @login_required
    def get_file_content():
        """Récupère le contenu d'un fichier spécifique (à la demande)."""
        try:
            repo_full_name = request.args.get('repo_full_name')
            file_path = request.args.get('file_path')
            branch = request.args.get('branch', 'main')
            
            if not repo_full_name or not file_path:
                return jsonify({'success': False, 'error': 'Repository name and file path are required'}), 400
            
            platform, effective_token, err = _open_repo_or_error(request.args, repo_full_name)
            if err:
                return err
            
            result = get_single_file_content(platform, effective_token, repo_full_name, file_path, branch)
            
            if result.get('success'):
                return jsonify({
                    'success': True,
                    'file': result
                })
            else:
                return jsonify({'success': False, 'error': result.get('error')}), 500
            
        except Exception as e:
            logger.error(f"Erreur get_file_content: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/repositories/analyze-full', methods=['POST'])
    @login_required
    def analyze_full_repository():
        """ANALYSE COMPLÈTE (à la demande): Charge tout le contenu du dépôt et analyse avec l'IA."""
        try:
            data = request.get_json()
            repo_full_name = data.get('repo_full_name')
            branch = data.get('branch', 'main')
            specific_question = data.get('question', '')
            conversation_id = data.get('conversation_id')
            model_id = _extract_model_id_from_payload(data)  # 🆕 NEW
            
            if not repo_full_name:
                return jsonify({'success': False, 'error': 'Repository name is required'}), 400
            
            user_id = session.get('user_id')
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            # On vérifie l'accès au dépôt AVANT de contrôler/consommer les crédits
            platform, effective_token, err = _open_repo_or_error(data, repo_full_name)
            if err:
                return err
            
            from payments_handlers import get_user_credits, use_forge_credit
            credits_before = get_user_credits(user_id)
            
            if credits_before <= 0:
                return jsonify({
                    'success': False,
                    'error': 'No forge credits remaining. Please upgrade your plan to analyze repositories.',
                    'code': 'INSUFFICIENT_CREDITS',
                    'credits_remaining': 0,
                    'upgrade_url': '/pricing'
                }), 402
            
            if not conversation_id:
                conversation_id = str(uuid.uuid4())
            
            logger.info(f"🤖 Analyse complète du dépôt {platform}/{repo_full_name} pour user {user_id} (consomme 1 crédit) - model={model_id or 'default'}")
            
            files = fetch_repository_contents(platform, effective_token, repo_full_name, branch)
            
            if not files:
                return jsonify({'success': False, 'error': 'No files found in repository or repository is empty'}), 404
            
            analysis_prompt = format_repository_for_analysis(repo_full_name, files)
            
            if specific_question:
                analysis_prompt += f"\n\n### Question spécifique de l'utilisateur:\n{specific_question}\n"
            
            user_message_content = f"📦 **Analyse complète du dépôt:** {repo_full_name}\n\n"
            if specific_question:
                user_message_content += f"**Question:** {specific_question}\n\n"
            user_message_content += f"**Branche:** {branch}\n"
            user_message_content += f"**Fichiers analysés:** {len(files)} (analyse complète)"
            
            save_chat_message(app, str(user_id), conversation_id, 'user', user_message_content, '')
            
            chat_engine = get_chat_engine()
            if not chat_engine:
                return jsonify({'success': False, 'error': 'Chat engine not available'}), 503
            
            # 🆕 NEW : on passe model_id à send_message
            result = chat_engine.send_message(analysis_prompt, model_id=model_id)
            
            if result.get('success'):
                ai_response = result.get('response', '')
                
                credit_used = use_forge_credit(user_id)
                credits_remaining = get_user_credits(user_id)
                
                summary = f"\n\n---\n📊 **Résumé de l'analyse:**\n- Dépôt: {repo_full_name}\n- Branche: {branch}\n- Fichiers analysés: {len(files)}\n- Crédits utilisés: 1\n- Crédits restants: {credits_remaining}"
                
                full_response = ai_response + summary
                
                save_chat_message(app, str(user_id), conversation_id, 'assistant', full_response, '')
                
                return jsonify({
                    'success': True,
                    'analysis': full_response,
                    'files_analyzed': len(files),
                    'conversation_id': conversation_id,
                    'credits_used': 1,
                    'credits_remaining': credits_remaining
                })
            else:
                error_msg = result.get('error', 'AI analysis failed')
                logger.error(f"Erreur analyse IA: {error_msg}")
                return jsonify({'success': False, 'error': error_msg}), 500
            
        except Exception as e:
            logger.error(f"Erreur analyze_full_repository: {str(e)}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # ==================== ROUTE POUR VÉRIFIER LE NIVEAU DE GÉNÉRATION ====================
    
    @app.route('/api/gemini/chat/check-level', methods=['GET'])
    @login_required
    def check_generation_level_route():
        """Route pour vérifier si un utilisateur peut utiliser un niveau donné."""
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            requested_level = request.args.get('level', 'fast')
            
            is_allowed = can_use_generation_level(user_id, requested_level)
            max_level = get_max_allowed_level(user_id)
            plan_type = get_user_plan_type(user_id)
            
            return jsonify({
                'success': True,
                'level': requested_level,
                'is_allowed': is_allowed,
                'max_level': max_level,
                'plan_type': plan_type,
                'is_paid': is_paid_user(user_id)
            })
            
        except Exception as e:
            logger.error(f"Erreur dans check_generation_level_route: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500

    # ============================================================
    # NOUVELLES ROUTES: PERSISTANCE DU NIVEAU DE GÉNÉRATION
    # ============================================================
    
    @app.route('/api/user/generation-level', methods=['GET'])
    @login_required
    def get_user_generation_level_route():
        """Récupère le niveau de génération préféré de l'utilisateur."""
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            level = get_user_generation_level(user_id)
            max_level = get_max_allowed_level(user_id)
            is_paid = is_paid_user(user_id)
            plan_type = get_user_plan_type(user_id)
            
            logger.info(f"📌 Niveau récupéré pour user {user_id}: {level} (max: {max_level})")
            
            return jsonify({
                'success': True,
                'level': level,
                'max_level': max_level,
                'is_paid': is_paid,
                'plan_type': plan_type,
                'message': f'Niveau de génération actuel: {level}'
            })
            
        except Exception as e:
            logger.error(f"Erreur dans get_user_generation_level_route: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/generation-level', methods=['POST'])
    @login_required
    def set_user_generation_level_route():
        """Sauvegarde le niveau de génération préféré de l'utilisateur."""
        try:
            user_id = session.get('user_id')
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401
            
            data = request.get_json()
            requested_level = data.get('level', 'fast')
            
            allowed_levels = ['fast', 'pro', 'advanced']
            if requested_level not in allowed_levels:
                return jsonify({
                    'success': False,
                    'error': f'Niveau invalide. Choisissez parmi: {", ".join(allowed_levels)}'
                }), 400
            
            if not can_use_generation_level(user_id, requested_level):
                max_level = get_max_allowed_level(user_id)
                return jsonify({
                    'success': False,
                    'error': f'You do not have permission to use the "{requested_level}" level. Your maximum allowed level is "{max_level}".',
                    'max_level': max_level,
                    'is_paid': is_paid_user(user_id)
                }), 403
            
            saved = set_user_generation_level(user_id, requested_level)
            
            if saved:
                logger.info(f"✅ Niveau sauvegardé pour user {user_id}: {requested_level}")
                return jsonify({
                    'success': True,
                    'level': requested_level,
                    'message': f'Generation level set to {requested_level}'
                })
            else:
                return jsonify({
                    'success': False,
                    'error': 'Failed to save generation level'
                }), 500
            
        except Exception as e:
            logger.error(f"Erreur dans set_user_generation_level_route: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500

    # ============================================================
    # 🆕🆕 NOUVELLES ROUTES: PAGES HTML POUR LA MESSAGERIE DIRECTE
    # ============================================================
    
    @app.route('/messages')
    @login_required
    def messages_page():
        """Page principale de messagerie directe."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('messages.html', user=user_info)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans messages_page: {str(e)}")
            return redirect(url_for('dashboard'))
    
    @app.route('/messages/<conversation_uuid>')
    @login_required
    def messages_conversation_page(conversation_uuid):
        """Page de messagerie directe avec une conversation spécifique ouverte."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('messages.html', user=user_info, conversation_uuid=conversation_uuid)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans messages_conversation_page: {str(e)}")
            return redirect(url_for('messages_page'))

    # ============================================================
    # 🆕🆕🆕 NOUVELLES ROUTES: PAGES HTML POUR LE SYSTÈME DE PROFIL
    # ============================================================
    
    @app.route('/profile')
    @login_required
    def profile_page():
        """Page de profil de l'utilisateur connecté."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('profile.html', user=user_info)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans profile_page: {str(e)}")
            return redirect(url_for('dashboard'))
    
    @app.route('/profile/edit')
    @login_required
    def profile_edit_page():
        """Page d'édition du profil."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('profile_edit.html', user=user_info)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans profile_edit_page: {str(e)}")
            return redirect(url_for('dashboard'))
    
    @app.route('/profile/settings')
    @login_required
    def profile_settings_page():
        """Page des paramètres du profil."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('profile_settings.html', user=user_info)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans profile_settings_page: {str(e)}")
            return redirect(url_for('dashboard'))
    
    @app.route('/search_profile')
    @login_required
    def search_profile_page():
        """Page de recherche de profils."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            query = request.args.get('q', '')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('search_profile.html', user=user_info, query=query)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans search_profile_page: {str(e)}")
            return redirect(url_for('dashboard'))
    
    @app.route('/profile/<int:user_id>')
    @login_required
    def profile_view_page(user_id):
        """Page de visualisation d'un profil public."""
        try:
            current_user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, current_user_id) if current_user_id else session.get('user_email')
            
            user_info = {
                'id': current_user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(current_user_id) if current_user_id else False
            }
            
            return render_template('profile_view.html', user=user_info, profile_user_id=user_id)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans profile_view_page: {str(e)}")
            return redirect(url_for('search_profile_page'))

    # ============================================================
    # 🆕🆕🆕🆕 NOUVELLE ROUTE: INITIALISER LES PROFILS DES UTILISATEURS EXISTANTS (ADMIN)
    # ============================================================
    
    @app.route('/admin/init-profiles', methods=['POST'])
    @login_required
    def init_user_profiles():
        """Route admin pour créer des profils pour tous les utilisateurs existants."""
        try:
            user_id = session.get('user_id')
            
            if not is_authorized_admin(user_id):
                return jsonify({'success': False, 'error': 'Unauthorized - Admin access required'}), 403
            
            logger.info(f"🔧 Initialisation des profils demandée par admin {user_id}")
            
            users = User.query.filter_by(is_active=True).all()
            created_count = 0
            already_existing = 0
            
            for user in users:
                profile = UserProfile.query.filter_by(user_id=user.id).first()
                if not profile:
                    new_profile = UserProfile(
                        user_id=user.id,
                        is_public=True,
                        headline=user.bio[:100] if user.bio else f"{user.name or user.username}'s Profile",
                        last_active_at=user.last_login or datetime.utcnow(),
                        connections_count=0
                    )
                    db.session.add(new_profile)
                    created_count += 1
                else:
                    if not profile.is_public:
                        profile.is_public = True
                        db.session.add(profile)
                        already_existing += 1
            
            db.session.commit()
            
            logger.info(f"✅ Profils initialisés: {created_count} créés, {already_existing} déjà existants rendus publics")
            
            return jsonify({
                'success': True,
                'message': f'Profils initialisés avec succès',
                'created': created_count,
                'already_existing': already_existing,
                'total_users': len(users),
                'details': {
                    'profiles_created': created_count,
                    'profiles_updated_to_public': already_existing,
                    'total_users_processed': len(users)
                }
            })
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"❌ Erreur lors de l'initialisation des profils: {e}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500

    # ============================================================
    # 💼🆕🆕🆕🆕🆕 NOUVELLES ROUTES: PAGES HTML POUR LE SYSTÈME D'OFFRES D'EMPLOI
    # ============================================================
    
    @app.route('/jobs')
    def jobs_page():
        """Page de liste des offres d'emploi."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('jobs.html', user=user_info)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans jobs_page: {str(e)}")
            return render_template('jobs.html', user={'name': 'Guest'})
    
    # ============================================================
    # 🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕 PHASE 9 : JOB DETAIL PAGE
    # ============================================================
    # GESTION DES ÉTATS :
    #   1. not_found   → Job inexistant
    #   2. draft       → is_active=False (brouillon) → visible que par owner
    #   3. pending     → admin_status='pending' → en attente de validation
    #   4. rejected    → admin_status='rejected' → rejeté par l'admin
    #   5. active      → is_active=True + admin_status='validated'
    #
    # RÈGLES DE SÉCURITÉ :
    #   - Le rendu IA n'est PAS appliqué pour les drafts (même si template existe)
    #   - Le rendu IA n'est PAS appliqué pour pending/rejected
    #   - views_count incrémenté UNIQUEMENT sur les jobs actifs et validés
    #   - Le JS frontend gère l'affichage des 5 états
    # ============================================================
    
    @app.route('/jobs/<int:job_id>')
    def job_detail_page(job_id):
        """
        🆕🆕🆕 Page de détail d'une offre d'emploi.
        
        NOUVELLE LOGIQUE (Phase 9) :
        1. On vérifie l'état du job (draft / pending / rejected / active)
        2. Le rendu IA n'est appliqué QUE si :
           - Job est actif (is_active=True)
           - Job est validé (admin_status='validated') OU visiteur est owner
           - Le template IA existe et est valide
        3. Sinon → on sert job_detail.html qui gère les états côté JS via /api/jobs/<id>/full
        
        Le tracking des vues (views_count) se fait UNIQUEMENT sur les jobs actifs.
        """
        try:
            # ============================================================
            # 1. RÉCUPÉRATION DE L'OFFRE
            # ============================================================
            job_offer = JobOffer.query.get(job_id)
            if not job_offer:
                logger.warning(f"[JOB_DETAIL] Offre {job_id} introuvable")
                return redirect(url_for('jobs_page'))
            
            # ============================================================
            # 2. IDENTIFICATION DU VISITEUR
            # ============================================================
            current_user_id = session.get('user_id')
            is_owner = (current_user_id is not None and current_user_id == job_offer.user_id)
            
            # ============================================================
            # 3. VÉRIFICATION DU STATUT
            # ============================================================
            is_active = bool(job_offer.is_active)
            admin_status = job_offer.admin_status or 'pending'
            
            # Le rendu IA n'est autorisé QUE si :
            # - Job est actif
            # - Job est validé OU visiteur est owner
            job_publicly_visible = (is_active and admin_status == 'validated')
            ai_site_allowed = (is_active and (admin_status == 'validated' or is_owner))
            
            # ============================================================
            # 4. TRACKING DES VUES (UNIQUEMENT SI JOB PUBLIC)
            # ============================================================
            # On ne compte PAS les vues sur :
            # - Les drafts (owner ou pas)
            # - Les jobs pending/rejected
            # - Les vues du owner sur son propre job
            if job_publicly_visible and not is_owner:
                try:
                    job_offer.views_count = (job_offer.views_count or 0) + 1
                    db.session.commit()
                    logger.info(f"[JOB_DETAIL] views_count incrémenté pour job {job_id} (nouveau: {job_offer.views_count})")
                except Exception as count_err:
                    db.session.rollback()
                    logger.warning(f"[JOB_DETAIL] Impossible d'incrémenter views_count: {count_err}")
            else:
                if not job_publicly_visible:
                    logger.info(f"[JOB_DETAIL] Pas de comptage vue: job {job_id} non public (is_active={is_active}, admin_status={admin_status})")
                elif is_owner:
                    logger.info(f"[JOB_DETAIL] Pas de comptage vue: owner consulte son propre job {job_id}")
            
            # ============================================================
            # 5. VÉRIFICATION DU MINI-SITE IA
            # ============================================================
            # On vérifie le template UNIQUEMENT si le rendu IA est autorisé
            ai_site_valid = False
            template = None
            
            if ai_site_allowed:
                ai_site_activated = (
                    job_offer.ai_site_enabled is True
                    and job_offer.ai_site_template_id is not None
                )
                
                if ai_site_activated:
                    template = JobSiteTemplate.query.get(job_offer.ai_site_template_id)
                    
                    ai_site_valid = (
                        template is not None
                        and template.generation_status == 'completed'
                        and template.generated_html
                        and template.generated_html.strip() != ''
                    )
                    
                    if not ai_site_valid:
                        logger.warning(f"[JOB_DETAIL] Template IA {job_offer.ai_site_template_id} invalide pour job {job_id}")
                        logger.warning(f"   - template existe: {template is not None}")
                        if template:
                            logger.warning(f"   - status: {template.generation_status}")
                            logger.warning(f"   - has_html: {bool(template.generated_html)}")
            else:
                logger.info(f"[JOB_DETAIL] Rendu IA NON autorisé pour job {job_id} (is_active={is_active}, admin_status={admin_status}, is_owner={is_owner})")
            
            # ============================================================
            # 6. BRANCHEMENT PRINCIPAL : MINI-SITE IA OU FALLBACK
            # ============================================================
            if ai_site_valid:
                # ---------- RENDU MINI-SITE IA ----------
                logger.info(f"[JOB_DETAIL] ✅ Rendition mini-site IA pour job {job_id} (template {template.id}, owner={is_owner})")
                
                try:
                    html_content = render_ai_site_html(
                        template=template,
                        job_offer=job_offer,
                        current_user_id=current_user_id,
                        is_owner=is_owner
                    )
                    return Response(html_content, mimetype='text/html')
                except Exception as render_err:
                    logger.error(f"[JOB_DETAIL] ❌ Erreur rendu mini-site IA: {render_err}")
                    import traceback
                    traceback.print_exc()
                    # On tombe volontairement dans le fallback ci-dessous
            
            # ---------- FALLBACK : TEMPLATE STATIQUE ----------
            logger.info(f"[JOB_DETAIL] Fallback template statique pour job {job_id} "
                       f"(ai_enabled={job_offer.ai_site_enabled}, template_id={job_offer.ai_site_template_id}, "
                       f"is_active={is_active}, admin_status={admin_status}, is_owner={is_owner})")
            
            user_email = None
            if current_user_id:
                try:
                    user_email = get_user_email_directly_from_baserow(app, current_user_id)
                except Exception:
                    user_email = session.get('user_email')
            
            user_info = {
                'id': current_user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(current_user_id) if current_user_id else False
            }
            
            return render_template('job_detail.html', user=user_info, job_id=job_id)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans job_detail_page: {str(e)}")
            import traceback
            traceback.print_exc()
            return redirect(url_for('jobs_page'))
    
    @app.route('/jobs/create')
    @login_required
    def job_create_page():
        """Page de création d'une offre d'emploi."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('job_create_update.html', user=user_info)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans job_create_page: {str(e)}")
            return redirect(url_for('jobs_page'))
    
    @app.route('/jobs/<int:job_id>/edit')
    @login_required
    def job_edit_page(job_id):
        """Page de modification d'une offre d'emploi."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('job_create_update.html', user=user_info, job_id=job_id)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans job_edit_page: {str(e)}")
            return redirect(url_for('jobs_page'))
    
    @app.route('/my-jobs')
    @login_required
    def my_jobs_page():
        """Dashboard du recruteur."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('my_jobs.html', user=user_info)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans my_jobs_page: {str(e)}")
            return redirect(url_for('dashboard'))
    
    @app.route('/my-applications')
    @login_required
    def my_applications_page():
        """Dashboard du candidat."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('my_applications.html', user=user_info)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans my_applications_page: {str(e)}")
            return redirect(url_for('dashboard'))

    # ============================================================
    # 🆕🆕🆕🆕🆕🆕 ROUTES ADMIN POUR LA GESTION DES JOBS (ONGLET ADMIN)
    # ============================================================
    
    @app.route('/admin/api/jobs', methods=['GET'])
    @login_required
    def admin_get_jobs():
        """🆕 Route admin pour récupérer tous les jobs avec leur statut de validation."""
        try:
            user_id = session.get('user_id')
            
            if not is_authorized_admin(user_id):
                return jsonify({
                    'success': False,
                    'error': 'Unauthorized - Admin access required'
                }), 403
            
            status_filter = request.args.get('status', 'pending')
            page = request.args.get('page', 1, type=int)
            per_page = request.args.get('per_page', 20, type=int)
            
            query = JobOffer.query
            
            if status_filter == 'pending':
                query = query.filter_by(admin_status='pending')
            elif status_filter == 'validated':
                query = query.filter_by(admin_status='validated')
            elif status_filter == 'rejected':
                query = query.filter_by(admin_status='rejected')
            
            total = query.count()
            offset = (page - 1) * per_page
            jobs = query.order_by(JobOffer.created_at.desc()).offset(offset).limit(per_page).all()
            
            results = []
            for job in jobs:
                creator = User.query.get(job.user_id)
                results.append({
                    'id': job.id,
                    'title': job.title,
                    'company_name': job.company_name,
                    'location': job.location,
                    'admin_status': job.admin_status or 'pending',
                    'user_id': job.user_id,
                    'user_email': creator.custom_email or creator.email if creator else None,
                    'user_name': creator.name if creator else None,
                    'created_at': job.created_at.isoformat() if job.created_at else None,
                    'is_active': job.is_active,
                    'is_premium': job.is_premium,
                    'description': job.description[:200] + '...' if job.description and len(job.description) > 200 else job.description,
                    'validation_notes': job.validation_notes,
                    'validated_at': job.validated_at.isoformat() if job.validated_at else None,
                    'validated_by': job.validated_by
                })
            
            total_pages = (total + per_page - 1) // per_page if total > 0 else 1
            
            return jsonify({
                'success': True,
                'jobs': results,
                'pagination': {
                    'current_page': page,
                    'per_page': per_page,
                    'total': total,
                    'total_pages': total_pages,
                    'has_next': page < total_pages,
                    'has_prev': page > 1
                }
            }), 200
            
        except Exception as e:
            logger.error(f"🐾 [ADMIN_GET_JOBS] ❌ Erreur: {str(e)}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/admin/api/jobs/<int:job_id>/validate', methods=['POST'])
    @login_required
    def admin_validate_job(job_id):
        """🆕 Route admin pour valider un job soumis par un utilisateur."""
        try:
            admin_id = session.get('user_id')
            
            if not is_authorized_admin(admin_id):
                return jsonify({
                    'success': False,
                    'error': 'Unauthorized - Admin access required'
                }), 403
            
            job = JobOffer.query.get(job_id)
            if not job:
                return jsonify({'success': False, 'error': 'Job not found'}), 404
            
            if job.admin_status == 'validated':
                return jsonify({'success': False, 'error': 'Job already validated'}), 400
            
            job.admin_status = 'validated'
            job.validated_at = datetime.utcnow()
            job.validated_by = admin_id
            job.is_active = True
            db.session.commit()
            
            logger.info(f"🐾 [ADMIN_VALIDATE_JOB] ✅ Job {job_id} validé par admin {admin_id}")
            
            try:
                admin_user = User.query.get(admin_id)
                creator = User.query.get(job.user_id)
                if creator:
                    create_notification(
                        user_id=creator.id,
                        notification_type='job_validated',
                        title='✅ Votre offre d\'emploi a été validée',
                        message=f'Votre offre "{job.title}" a été validée par un administrateur et est maintenant visible publiquement.',
                        link=f'/jobs/{job.id}',
                        extra_data={
                            'job_id': job.id,
                            'job_title': job.title,
                            'validated_by': admin_user.name if admin_user else 'Admin'
                        }
                    )
                    logger.info(f"🔔 Notification envoyée à {creator.id} pour validation du job {job_id}")
            except Exception as notif_error:
                logger.warning(f"⚠️ Erreur création notification validation: {notif_error}")
            
            return jsonify({
                'success': True,
                'message': 'Job validated successfully',
                'job_id': job.id,
                'admin_status': job.admin_status
            }), 200
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"🐾 [ADMIN_VALIDATE_JOB] ❌ Erreur: {str(e)}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/admin/api/jobs/<int:job_id>/reject', methods=['POST'])
    @login_required
    def admin_reject_job(job_id):
        """🆕 Route admin pour rejeter un job soumis par un utilisateur."""
        try:
            admin_id = session.get('user_id')
            
            if not is_authorized_admin(admin_id):
                return jsonify({
                    'success': False,
                    'error': 'Unauthorized - Admin access required'
                }), 403
            
            job = JobOffer.query.get(job_id)
            if not job:
                return jsonify({'success': False, 'error': 'Job not found'}), 404
            
            if job.admin_status == 'rejected':
                return jsonify({'success': False, 'error': 'Job already rejected'}), 400
            
            data = request.get_json() or {}
            reason = data.get('reason', '')
            
            job.admin_status = 'rejected'
            job.is_active = False
            job.validation_notes = reason
            db.session.commit()
            
            logger.info(f"🐾 [ADMIN_REJECT_JOB] ❌ Job {job_id} rejeté par admin {admin_id} (raison: {reason[:50] if reason else 'aucune'})")
            
            try:
                admin_user = User.query.get(admin_id)
                creator = User.query.get(job.user_id)
                if creator:
                    message = f'Votre offre "{job.title}" a été rejetée.'
                    if reason:
                        message += f' Raison: {reason}'
                    else:
                        message += ' Veuillez contacter le support pour plus d\'informations.'
                    
                    create_notification(
                        user_id=creator.id,
                        notification_type='job_rejected',
                        title='❌ Votre offre d\'emploi a été rejetée',
                        message=message,
                        link=f'/jobs/{job.id}',
                        extra_data={
                            'job_id': job.id,
                            'job_title': job.title,
                            'rejected_by': admin_user.name if admin_user else 'Admin',
                            'reason': reason
                        }
                    )
                    logger.info(f"🔔 Notification envoyée à {creator.id} pour rejet du job {job_id}")
            except Exception as notif_error:
                logger.warning(f"⚠️ Erreur création notification rejet: {notif_error}")
            
            return jsonify({
                'success': True,
                'message': 'Job rejected',
                'job_id': job.id,
                'admin_status': job.admin_status
            }), 200
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"🐾 [ADMIN_REJECT_JOB] ❌ Erreur: {str(e)}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/admin/api/jobs/create-auto', methods=['POST'])
    @login_required
    def admin_create_auto_job():
        """🆕 Route admin pour créer un job automatiquement (pour test)."""
        try:
            admin_id = session.get('user_id')
            
            if not is_authorized_admin(admin_id):
                return jsonify({
                    'success': False,
                    'error': 'Unauthorized - Admin access required'
                }), 403
            
            default_data = {
                'title': f'Auto Job {datetime.utcnow().strftime("%Y-%m-%d %H:%M")}',
                'company_name': 'Mindus Forge Auto',
                'company_logo_url': '/static/img/mindus-logo.png',
                'location': 'Remote - Auto Generated',
                'work_model': 'Remote',
                'job_type': 'Full-time',
                'description': 'Ce job a été généré automatiquement par l\'admin pour test.',
                'responsibilities': [
                    'Tester le système de validation admin',
                    'Vérifier le flux de création',
                    'Assurer le bon fonctionnement'
                ],
                'requirements': [
                    'Être un testeur',
                    'Avoir un compte Mindus Forge',
                    'Expérience avec les tests automatisés'
                ],
                'benefits': [
                    'Travailler depuis n\'importe où',
                    'Horaires flexibles',
                    'Participation à l\'amélioration du système'
                ],
                'salary_min': 50000,
                'salary_max': 80000,
                'salary_currency': 'USD',
                'salary_visible': True,
                'is_active': False,
                'is_premium': False
            }
            
            result = create_job_offer(admin_id, default_data)
            
            if result.get('success'):
                job = result.get('job_offer', {})
                job_id = job.get('id')
                
                job_obj = JobOffer.query.get(job_id)
                if job_obj:
                    job_obj.admin_status = 'pending'
                    db.session.commit()
                
                logger.info(f"🐾 [ADMIN_CREATE_AUTO_JOB] ✅ Job auto créé: {job_id} par admin {admin_id}")
                
                return jsonify({
                    'success': True,
                    'message': 'Auto job created successfully',
                    'job_id': job_id,
                    'job_offer': job,
                    'admin_status': 'pending'
                }), 201
            else:
                return jsonify({
                    'success': False,
                    'error': result.get('error', 'Failed to create job')
                }), 400
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"🐾 [ADMIN_CREATE_AUTO_JOB] ❌ Erreur: {str(e)}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500

    # ============================================================
    # 🆕🆕🆕🆕🆕🆕🆕🆕 ROUTE POUR LA PAGE DES CANDIDATS (JOB APPLICANTS)
    # ============================================================
    
    @app.route('/job-applicants/<int:job_id>')
    @login_required
    def job_applicants_page(job_id):
        """🆕 Page affichant tous les candidats pour une offre d'emploi."""
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            job_offer = JobOffer.query.get(job_id)
            if not job_offer:
                logger.warning(f"❌ Offre {job_id} non trouvée")
                return redirect(url_for('my_jobs_page'))
            
            if job_offer.user_id != user_id and not is_authorized_admin(user_id):
                logger.warning(f"⛔ user {user_id} non autorisé pour l'offre {job_id}")
                return redirect(url_for('my_jobs_page'))
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            return render_template('job_applicants.html', user=user_info, job_id=job_id)
            
        except Exception as e:
            logger.error(f"❌ Erreur dans job_applicants_page: {str(e)}")
            import traceback
            traceback.print_exc()
            return redirect(url_for('my_jobs_page'))

    # ============================================================
    # 🆕🆕🆕🆕🆕🆕🆕🆕🆕 PHASE 4 : AI SITE BUILDER + PRESETS (PAGES HTML)
    # ============================================================
    
    @app.route('/jobs/<int:job_id>/ai-builder')
    @login_required
    def job_ai_builder_page(job_id):
        """
        🆕🆕🆕 PHASE 4 : Page UI de génération AI Site pour une offre.
        
        Cette page permet au recruteur de :
        - Saisir un prompt en langage naturel
        - Choisir un niveau de génération (fast/pro/advanced)
        - Générer un mini-site IA (consomme 1 quota)
        - Appliquer un preset (gratuit)
        - Prévisualiser le résultat dans une iframe
        - Activer/désactiver l'AI Site pour l'offre
        
        Accès : recruteur propriétaire de l'offre uniquement.
        """
        try:
            user_id = session.get('user_id')
            
            # Vérifier que l'offre existe
            job_offer = JobOffer.query.get(job_id)
            if not job_offer:
                logger.warning(f"❌ Offre {job_id} non trouvée")
                return redirect(url_for('my_jobs_page'))
            
            # Vérifier que l'utilisateur est bien le recruteur (ou admin)
            if job_offer.user_id != user_id and not is_authorized_admin(user_id):
                logger.warning(f"⛔ user {user_id} non autorisé pour l'offre {job_id}")
                return redirect(url_for('my_jobs_page'))
            
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }
            
            logger.info(f"🐾 [JOB_AI_BUILDER_PAGE] ✅ Accès page AI Builder pour job {job_id} par user {user_id}")
            
            return render_template(
                'job_ai_builder.html',
                user=user_info,
                job_id=job_id
            )
            
        except Exception as e:
            logger.error(f"❌ Erreur dans job_ai_builder_page: {str(e)}")
            import traceback
            traceback.print_exc()
            return redirect(url_for('my_jobs_page'))
    
    @app.route('/job-site-presets')
    def job_site_presets_page():
        """
        🆕🆕🆕 PHASE 4 : Page galerie des presets de mini-sites.
        
        Affiche tous les presets disponibles avec :
        - Filtre Tous / Gratuits / Premium
        - Preview de chaque preset
        - Badge Gratuit/Premium
        - Bouton "Utiliser" (désactivé si premium et user pas payant)
        
        Accès : semi-public (accessible sans login pour discovery).
        Si connecté, on indique quels presets sont accessibles.
        """
        try:
            user_id = session.get('user_id')
            user_email = get_user_email_directly_from_baserow(app, user_id) if user_id else session.get('user_email')
            
            if user_id:
                user_info = {
                    'id': user_id,
                    'email': user_email,
                    'name': session.get('user_name'),
                    'platform': session.get('user_platform'),
                    'avatar': session.get('user_avatar'),
                    'username': session.get('username'),
                    'is_admin': is_admin_user(user_id) if user_id else False
                }
            else:
                user_info = {
                    'id': None,
                    'email': None,
                    'name': 'Guest',
                    'platform': None,
                    'avatar': None,
                    'username': None,
                    'is_admin': False
                }
            
            logger.info(f"🐾 [JOB_SITE_PRESETS_PAGE] ✅ Accès page presets par user {user_id or 'anonymous'}")
            
            return render_template(
                'job_site_presets.html',
                user=user_info
            )
            
        except Exception as e:
            logger.error(f"❌ Erreur dans job_site_presets_page: {str(e)}")
            import traceback
            traceback.print_exc()
            return redirect(url_for('jobs_page'))

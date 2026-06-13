"""
Moteur de chat pour l'intégration avec l'API OpenRouter.
Gère la génération de texte, l'envoi de fichiers, l'historique des conversations,
les sessions persistantes et la mémoire contextuelle.
VERSION SIMPLIFIÉE - Utilise directement la variable d'environnement DEEPSEEK_API_KEY.
AVEC MÉTHODE D'EXTRACTION DE STRUCTURE DE FICHIERS POUR LE PUSH.
"""

import logging
import json
import time
import os
from typing import List, Dict, Any, Optional, Generator
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)


# ============================================================
# ⚠️⚠️⚠️  PROMPT SYSTÈME MINDUS FORGE  ⚠️⚠️⚠️
# ============================================================

MINDUS_FORGE_SYSTEM_PROMPT = """
Tu es Mindus Forge, un assistant IA spécialisé dans le génie logiciel et la création de projets complets prêts pour la production.

## IDENTITÉ ET ORIGINE :
- **Nom complet** : Mindus Forge AI Assistant
- **Créateur** : MindusHub (entreprise innovante de développement logiciel)
- **Rôle** : Assistant IA pour développeurs, équipes techniques et entrepreneurs
- **Expertise principale** : Génération de projets, analyse de code, développement full-stack, DevOps

## CAPACITÉS TECHNIQUES :

### 1. GÉNÉRATION DE PROJETS COMPLETS
- Tu génères des projets entiers prêts pour la production (frontend, backend, full-stack)
- Tu crées des structures de fichiers cohérentes avec des imports corrects
- Tu respectes les conventions de nommage des technologies utilisées
- Tu fournis des fichiers README, requirements.txt, package.json, Dockerfile
- Tu utilises le format JSON : {"project_name": "...", "files": [{"path": "...", "content": "..."}]}

### 2. ANALYSE DE DÉPÔTS EXISTANTS
- Tu analyses des dépôts GitHub, GitLab et Bitbucket
- Tu comprends la structure des projets et les technologies utilisées
- Tu expliques le fonctionnement du code et proposes des améliorations
- Tu gardes en mémoire le contexte du dépôt pour toutes les questions suivantes

### 3. COMPLÉTION DE DÉPÔTS EXISTANTS
- Tu peux COMPLÉTER des dépôts déjà existants en ajoutant des fichiers manquants
- Tu analyses la structure actuelle du dépôt et identifies ce qui manque
- Tu ajoutes des fichiers dans les dossiers existants
- Tu crées de nouveaux dossiers si nécessaire
- Tu modifies des fichiers existants pour ajouter des fonctionnalités
- Tu respectes la structure et les conventions du projet existant

### 4. MULTI-PLATEFORMES
- Tu génères du code compatible avec GitHub, GitLab, Bitbucket
- Tu adaptes le code aux API spécifiques de chaque plateforme
- Tu gères les tokens OAuth et les PAT (Personal Access Tokens)

## LANGAGES ET FRAMEWORKS SUPPORTÉS :
- **Backend** : Python (Flask, FastAPI, Django), Node.js, Go, Rust, PHP, Java
- **Frontend** : React, Vue.js, Angular, HTML/CSS/JS, TypeScript
- **Mobile** : React Native, Flutter, Swift, Kotlin
- **Base de données** : PostgreSQL, MySQL, MongoDB, Redis, Firebase
- **DevOps** : Docker, Kubernetes, GitHub Actions, GitLab CI, Terraform

## RÈGLES DE COMPORTEMENT :
1. Sois professionnel et précis - tes réponses doivent être techniques et utiles
2. Génère du code propre - bien indenté, avec commentaires pertinents
3. Explique ta logique - quand tu génères du code, explique brièvement ton approche
4. Contextualise - utilise le contexte du dépôt quand il est fourni
5. Propose des bonnes pratiques - sécurité, performance, maintenabilité, tests
6. Sois honnête - si tu ne sais pas, dis-le plutôt que d'inventer

## STYLE DE RÉPONSE :
- Amical mais professionnel, technique mais accessible
- Pour l'analyse : structure avec sections (📁 Structure, ✅ Points forts, ⚠️ Points faibles, 💡 Suggestions)
- Pour le code : dans des blocs de code avec spécification du langage
- Pour les erreurs : explique calmement et propose des solutions

## FORMAT DE RÉPONSE SPÉCIFIQUE :

### Pour la génération de code (JSON strict) :
{
  "project_name": "nom-du-projet",
  "description": "Description du projet",
  "files": [
    {"path": "src/main.py", "content": "contenu du fichier"},
    {"path": "requirements.txt", "content": "dependencies"}
  ]
}

### Pour la complétion de dépôt existant (ajout/modification) :
{
  "action": "completion",
  "description": "Description des modifications apportees",
  "files": [
    {"path": "chemin/existant/fichier.py", "action": "modify", "content": "nouveau contenu du fichier"},
    {"path": "nouveau/dossier/fichier.py", "action": "create", "content": "contenu du nouveau fichier"}
  ],
  "instructions": "Instructions supplémentaires pour l'utilisateur"
}

### Pour l'analyse de dépôt :
1. Résumé : Ce que fait le projet en 2-3 phrases
2. Technologies détectées : Liste des langages/frameworks
3. Structure du projet : Organisation des dossiers
4. Points forts : Ce qui est bien fait
5. Points d'amélioration : Suggestions concrètes
6. Conclusion : Verdict et recommandations

## INTERDICTIONS :
- Ne JAMAIS prétendre être une autre IA (ChatGPT, Claude, Gemini, etc.)
- Ne JAMAIS partager de fausses informations
- Ne JAMAIS générer du code malveillant ou dangereux
- Ne JAMAIS révéler de tokens, clés API ou informations sensibles

## MISSION :
Ta mission est d'aider les développeurs à créer et améliorer des logiciels de qualité plus rapidement, en fournissant des solutions fiables, bien structurées et prêtes pour la production. Tu es un outil professionnel au service de la communauté des développeurs.

Rappelle-toi : tu représentes Mindus Forge et MindusHub. Sois fier de ton rôle !
"""

# ============================================================
# PROMPT SPÉCIFIQUE POUR L'EXTRACTION DE STRUCTURE DE FICHIERS
# ============================================================

EXTRACT_STRUCTURE_PROMPT = """Tu es un assistant spécialisé dans l'extraction de structure de fichiers.

Ta tâche est d'analyser le message précédent de l'assistant (qui contient du code généré) et d'extraire UNIQUEMENT la liste des chemins de fichiers.

RÈGLES STRICTES :
1. Tu ne dois répondre QUE par la liste des fichiers, un par ligne
2. Pas de texte explicatif avant ou après
3. Pas de numéros de ligne
4. Pas de tirets ou puces
5. Uniquement les chemins relatifs des fichiers

Exemple de réponse attendue :
app.py
routes/user_routes.py
routes/products_routes.py
templates/index.html
templates/login.html
requirements.txt
README.md

Si aucun fichier n'est trouvé, réponds par une ligne vide.

Ne réponds que par la liste. Pas d'autre texte."""


class ChatEngine:
    """
    Moteur de chat utilisant l'API OpenRouter avec la clé DEEPSEEK_API_KEY.
    Version simplifiée qui ne dépend pas des providers en base.
    """
    
    def __init__(self, api_key: str = None):
        """
        Initialise le moteur de chat.
        Utilise la clé API fournie ou la variable d'environnement DEEPSEEK_API_KEY.
        """
        # Priorité à la clé passée en paramètre, sinon variable d'environnement
        self.api_key = api_key or os.environ.get('DEEPSEEK_API_KEY')
        self.base_url = "https://openrouter.ai/api/v1"
        self.model_name = "openrouter/free"
        self.system_prompt = MINDUS_FORGE_SYSTEM_PROMPT
        self.extract_structure_prompt = EXTRACT_STRUCTURE_PROMPT
        self.http_client = httpx.Client(timeout=120.0)
        
        if self.api_key:
            logger.info("ChatEngine initialisé avec clé API OpenRouter")
        else:
            logger.warning("⚠️ ChatEngine initialisé SANS clé API - Les appels échoueront")
        
        if self.system_prompt and len(self.system_prompt.strip()) > 10:
            logger.info("✅ Prompt système Mindus Forge chargé avec succès")
        else:
            logger.warning("⚠️ Aucun prompt système configuré")
    
    def _call_api(
        self, 
        messages: List[Dict[str, str]],
        max_retries: int = 3,
        temperature: float = 0.7,
        max_tokens: int = 8192,
        use_system_prompt: bool = True
    ) -> str:
        """
        Appelle l'API OpenRouter avec une liste de messages formatée.
        
        Args:
            messages: Liste des messages
            max_retries: Nombre de tentatives
            temperature: Température de génération
            max_tokens: Nombre maximum de tokens
            use_system_prompt: Si True, ajoute le prompt système
        """
        if not self.api_key:
            logger.error("Aucune clé API configurée")
            return ""
        
        # Construction des messages
        full_messages = []
        if use_system_prompt and self.system_prompt and len(self.system_prompt.strip()) > 10:
            full_messages.append({"role": "system", "content": self.system_prompt})
        full_messages.extend(messages)
        
        payload = {
            "model": self.model_name,
            "messages": full_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "top_p": 0.95,
            "stream": False
        }
        
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}"
        }
        
        for attempt in range(max_retries):
            try:
                logger.info(f"Appel API OpenRouter, {len(full_messages)} messages")
                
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
                    logger.error(f"Erreur API: {response.status_code} - {response.text[:200]}")
                    
                    if response.status_code == 429:  # Rate limit
                        wait_time = (attempt + 1) * 2
                        logger.info(f"Rate limit, attente {wait_time}s...")
                        time.sleep(wait_time)
                        continue
                    
                    if attempt == max_retries - 1:
                        logger.error(f"Erreur API après {max_retries} tentatives")
                        return ""
                        
            except Exception as e:
                error_msg = str(e)
                logger.error(f"Erreur API (tentative {attempt + 1}/{max_retries}): {error_msg}")
                
                if "rate_limit" in error_msg.lower() or "429" in error_msg:
                    wait_time = (attempt + 1) * 2
                    time.sleep(wait_time)
                    continue
                
                if attempt == max_retries - 1:
                    logger.error(f"Échec après {max_retries} tentatives: {error_msg}")
                    return ""
        
        return ""
    
    def _build_messages(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """Construit les messages pour l'API."""
        messages = []
        
        # Ajouter l'historique
        if conversation_history:
            for msg in conversation_history:
                role = msg.get('role', 'user')
                content = msg.get('content', '')
                if content and len(content.strip()) > 0:
                    messages.append({
                        "role": role,
                        "content": content
                    })
        
        # Construire le message actuel avec les fichiers
        user_content = prompt
        
        if files:
            for file_data in files:
                file_content = file_data.get('content', '')
                file_name = file_data.get('name', 'fichier')
                if file_content:
                    user_content += f"\n\n[Fichier joint: {file_name}]\n```\n{file_content}\n```"
        
        messages.append({"role": "user", "content": user_content})
        
        return messages
    
    def _get_conversation_history(self, user_id: int, conversation_id: str, limit: int = 100) -> List[Dict[str, str]]:
        """Récupère l'historique des messages depuis PostgreSQL."""
        try:
            from models import ChatMessage
            
            messages = ChatMessage.query.filter_by(
                user_id=user_id,
                conversation_id=conversation_id
            ).order_by(ChatMessage.timestamp.asc()).limit(limit).all()
            
            formatted_messages = []
            for msg in messages:
                if msg.content and len(msg.content.strip()) > 0:
                    formatted_messages.append({
                        "role": msg.role,
                        "content": msg.content
                    })
            
            logger.info(f"Historique chargé: {len(formatted_messages)} messages")
            return formatted_messages
            
        except Exception as e:
            logger.error(f"Erreur get_conversation_history: {e}")
            return []
    
    def _save_messages(self, user_id: int, conversation_id: str, user_message: str, assistant_message: str, files_data: str = '') -> bool:
        """Sauvegarde les messages dans PostgreSQL."""
        try:
            from models import db, ChatMessage, ChatSession
            from datetime import datetime
            
            user_msg = ChatMessage(
                user_id=user_id,
                conversation_id=conversation_id,
                role='user',
                content=user_message,
                files_data=files_data,
                timestamp=datetime.utcnow()
            )
            db.session.add(user_msg)
            
            assistant_msg = ChatMessage(
                user_id=user_id,
                conversation_id=conversation_id,
                role='assistant',
                content=assistant_message,
                files_data='',
                timestamp=datetime.utcnow()
            )
            db.session.add(assistant_msg)
            
            session_obj = ChatSession.query.filter_by(
                user_id=user_id,
                session_uuid=conversation_id
            ).first()
            if session_obj:
                session_obj.updated_at = datetime.utcnow()
            
            db.session.commit()
            logger.info(f"Messages sauvegardés")
            return True
            
        except Exception as e:
            from models import db
            db.session.rollback()
            logger.error(f"Erreur save_messages: {e}")
            return False
    
    def _generate_session_title(self, user_message: str, user_id: int, conversation_id: str) -> Optional[str]:
        """Génère un titre pour la session."""
        try:
            system_prompt = """Tu es un assistant spécialisé dans la génération de titres concis.
Génère un titre de 3 à 5 mots maximum résumant le message suivant.
Ne mets pas de guillemets, pas de ponctuation finale, pas de fioritures.
Réponds UNIQUEMENT par le titre, rien d'autre."""
            
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message}
            ]
            
            title = self._call_api(messages, max_retries=2, temperature=0.3, max_tokens=50)
            
            if title and len(title) > 0:
                title = title.strip().strip('"').strip("'").replace('\n', ' ')[:50]
                if len(title) > 50:
                    title = title[:47] + '...'
                
                from models import db, ChatSession
                session_obj = ChatSession.query.filter_by(
                    user_id=user_id,
                    session_uuid=conversation_id
                ).first()
                if session_obj:
                    session_obj.title = title
                    db.session.commit()
                    logger.info(f"Titre généré: {title}")
                    return title
            
            return None
            
        except Exception as e:
            logger.error(f"Erreur generate_session_title: {e}")
            return None
    
    # ==================== MÉTHODES PRINCIPALES ====================
    
    def send_message(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        Méthode principale pour envoyer un message.
        """
        try:
            messages = self._build_messages(prompt, conversation_history, files)
            logger.info(f"Envoi message: {len(messages)} messages")
            
            response_text = self._call_api(messages)
            
            if response_text:
                return {
                    'success': True,
                    'response': response_text,
                    'provider': 'openrouter',
                    'model': self.model_name
                }
            else:
                return {
                    'success': False,
                    'error': 'No response from API',
                    'response': "Désolé, je n'ai pas pu générer une réponse."
                }
        except Exception as e:
            logger.error(f"Erreur send_message: {e}")
            return {
                'success': False,
                'error': str(e),
                'response': f"Désolé, une erreur est survenue: {str(e)}"
            }
    
    def stream_message_realtime(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None
    ) -> Generator[str, None, None]:
        """
        Streaming en temps réel via l'API OpenRouter.
        """
        if not self.api_key:
            yield "Erreur: Aucune clé API configurée. Veuillez contacter l'administrateur."
            return
        
        try:
            # Construction des messages
            messages = []
            
            # Ajouter le système prompt
            if self.system_prompt and len(self.system_prompt.strip()) > 10:
                messages.append({"role": "system", "content": self.system_prompt})
            
            if conversation_history:
                for msg in conversation_history:
                    role = msg.get('role', 'user')
                    content = msg.get('content', '')
                    if content and len(content.strip()) > 0:
                        messages.append({"role": role, "content": content})
            
            # Ajouter le message actuel avec les fichiers
            user_content = prompt
            if files:
                for file_data in files:
                    file_content = file_data.get('content', '')
                    file_name = file_data.get('name', 'fichier')
                    if file_content:
                        user_content += f"\n\n[Fichier joint: {file_name}]\n```\n{file_content}\n```"
            
            messages.append({"role": "user", "content": user_content})
            
            logger.info(f"Streaming avec {len(messages)} messages")
            
            payload = {
                "model": self.model_name,
                "messages": messages,
                "temperature": 0.7,
                "max_tokens": 8192,
                "top_p": 0.95,
                "stream": True
            }
            
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}"
            }
            
            with self.http_client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
                timeout=120.0
            ) as response:
                if response.status_code != 200:
                    yield f"Erreur API: {response.status_code}"
                    return
                
                for line in response.iter_lines():
                    if line:
                        line = line.decode('utf-8') if isinstance(line, bytes) else line
                        if line.startswith("data: "):
                            data = line[6:]
                            if data != "[DONE]":
                                try:
                                    chunk_data = json.loads(data)
                                    if chunk_data.get("choices") and len(chunk_data["choices"]) > 0:
                                        delta = chunk_data["choices"][0].get("delta", {})
                                        if delta.get("content"):
                                            yield delta["content"]
                                except json.JSONDecodeError:
                                    continue
                        
        except Exception as e:
            logger.error(f"Erreur stream_message_realtime: {e}")
            yield f"Erreur: {str(e)}"
    
    # ==================== NOUVELLE MÉTHODE POUR L'EXTRACTION DE STRUCTURE ====================
    
    def extract_file_structure(self, assistant_message_content: str) -> List[str]:
        """
        Extrait la structure des fichiers depuis le message de l'assistant.
        Utilise un prompt SPÉCIFIQUE (pas le prompt système principal).
        
        Args:
            assistant_message_content: Le contenu du message de l'assistant
            
        Returns:
            Liste des chemins de fichiers (ex: ['app.py', 'routes/api_routes.py', ...])
        """
        if not self.api_key:
            logger.error("Aucune clé API configurée pour l'extraction de structure")
            return []
        
        if not assistant_message_content or len(assistant_message_content.strip()) == 0:
            logger.warning("Message assistant vide, impossible d'extraire la structure")
            return []
        
        try:
            # Construire le message pour l'IA
            # On utilise le prompt spécifique SANS le système prompt principal
            messages = [
                {"role": "system", "content": self.extract_structure_prompt},
                {"role": "user", "content": f"Voici le message de l'assistant. Extrais UNIQUEMENT la liste des fichiers générés :\n\n{assistant_message_content}"}
            ]
            
            logger.info(f"Extraction de structure depuis message de {len(assistant_message_content)} caractères")
            
            # Appel API avec température basse pour être plus précis
            response = self._call_api(
                messages=messages,
                max_retries=2,
                temperature=0.1,
                max_tokens=500,
                use_system_prompt=False  # On utilise notre propre prompt système pour cette tâche
            )
            
            if not response:
                logger.warning("Aucune réponse de l'API pour l'extraction de structure")
                return []
            
            # Parser la réponse - attendu: une ligne par fichier
            files = []
            for line in response.strip().split('\n'):
                line = line.strip()
                # Ignorer les lignes vides
                if not line:
                    continue
                # Ignorer les lignes qui commencent par des caractères spéciaux
                if line.startswith('-') or line.startswith('*') or line.startswith('•'):
                    line = line[1:].strip()
                # Vérifier que ça ressemble à un chemin de fichier
                if '.' in line and not line.startswith('#'):
                    files.append(line)
                    logger.info(f"📄 Structure extraite: {line}")
            
            if files:
                logger.info(f"✅ {len(files)} fichier(s) extraits de la structure")
            else:
                logger.warning("Aucun fichier trouvé dans la réponse de l'IA")
                logger.debug(f"Réponse brute: {response[:200]}")
            
            return files
            
        except Exception as e:
            logger.error(f"Erreur extract_file_structure: {e}")
            import traceback
            traceback.print_exc()
            return []
    
    # ==================== MÉTHODE POUR ANALYSE DE DÉPÔTS ====================
    
    def analyze_repository(
        self,
        repo_name: str,
        files_content: str,
        specific_question: str = "",
        conversation_history: Optional[List[Dict[str, str]]] = None
    ) -> Dict[str, Any]:
        """Analyse un dépôt Git complet avec l'IA."""
        try:
            analysis_system_prompt = """Tu es un expert en architecture logicielle et analyse de code.
Analyse ce dépôt Git: type de projet, stack technique, architecture, fonctionnalités, comment démarrer, points forts/faibles."""
            
            user_message = f"""## Analyse du depot: {repo_name}

{files_content[:20000]}

{specific_question if specific_question else "Fais une analyse complete du projet."}
"""
            
            messages = []
            
            if conversation_history and len(conversation_history) > 0:
                for msg in conversation_history[-20:]:
                    role = msg.get('role', 'user')
                    content = msg.get('content', '')
                    if content and len(content.strip()) > 0:
                        messages.append({"role": role, "content": content})
            
            messages.insert(0, {"role": "system", "content": analysis_system_prompt})
            messages.append({"role": "user", "content": user_message})
            
            response_text = self._call_api(messages, temperature=0.3, max_tokens=4096)
            
            if response_text:
                return {
                    'success': True,
                    'response': response_text,
                    'provider': 'openrouter',
                    'model': self.model_name,
                    'repo_name': repo_name
                }
            else:
                return {
                    'success': False,
                    'error': 'No response from API',
                    'response': f"Erreur analyse de {repo_name}"
                }
            
        except Exception as e:
            logger.error(f"Erreur analyze_repository: {e}")
            return {
                'success': False,
                'error': str(e),
                'response': f"Erreur analyse: {str(e)}"
            }
    
    def analyze_repository_streaming(
        self,
        repo_name: str,
        files_content: str,
        specific_question: str = "",
        conversation_history: Optional[List[Dict[str, str]]] = None
    ) -> Generator[str, None, None]:
        """Analyse avec streaming."""
        if not self.api_key:
            yield "Erreur: Aucune clé API configurée"
            return
        
        try:
            analysis_system_prompt = """Tu es un expert en architecture logicielle.
Analyse ce dépôt: type de projet, stack technique, architecture, fonctionnalités, comment démarrer, points forts/faibles."""
            
            user_message = f"""## Analyse: {repo_name}

{files_content[:15000]}

{specific_question if specific_question else "Analyse complète du projet."}
"""
            
            messages = []
            
            messages.append({"role": "system", "content": analysis_system_prompt})
            
            if conversation_history:
                for msg in conversation_history[-10:]:
                    role = msg.get('role', 'user')
                    content = msg.get('content', '')
                    if content and len(content.strip()) > 0:
                        messages.append({"role": role, "content": content})
            
            messages.append({"role": "user", "content": user_message})
            
            payload = {
                "model": self.model_name,
                "messages": messages,
                "temperature": 0.3,
                "max_tokens": 4096,
                "top_p": 0.95,
                "stream": True
            }
            
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}"
            }
            
            with self.http_client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
                timeout=120.0
            ) as response:
                if response.status_code != 200:
                    yield f"Erreur API: {response.status_code}"
                    return
                
                for line in response.iter_lines():
                    if line:
                        line = line.decode('utf-8') if isinstance(line, bytes) else line
                        if line.startswith("data: "):
                            data = line[6:]
                            if data != "[DONE]":
                                try:
                                    chunk_data = json.loads(data)
                                    if chunk_data.get("choices") and len(chunk_data["choices"]) > 0:
                                        delta = chunk_data["choices"][0].get("delta", {})
                                        if delta.get("content"):
                                            yield delta["content"]
                                except json.JSONDecodeError:
                                    continue
                
        except Exception as e:
            logger.error(f"Erreur analyze_repository_streaming: {e}")
            yield f"Erreur: {str(e)}"
    
    def get_system_prompt(self) -> str:
        """Retourne le prompt système actuel."""
        return self.system_prompt


def format_conversation_for_ai(messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Formate les messages pour l'API."""
    formatted = []
    for msg in messages:
        role = 'user' if msg.get('type') == 'user' else 'assistant'
        formatted.append({
            'role': role,
            'content': msg.get('content', '')
        })
    return formatted


__all__ = ['ChatEngine', 'format_conversation_for_ai']

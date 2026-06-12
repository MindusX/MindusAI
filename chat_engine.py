"""
Moteur de chat pour l'intégration avec l'API OpenRouter.
Gère la génération de texte, l'envoi de fichiers, l'historique des conversations,
les sessions persistantes et la mémoire contextuelle.
VERSION AVEC SUPPORT MULTI-PROVIDERS ET FALLBACK CHAIN.
"""

import logging
import json
import time
from typing import List, Dict, Any, Optional, Generator
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)


# ============================================================
# ⚠️⚠️⚠️  ZONE À MODIFIER - PROMPT SYSTÈME MINDUS FORGE  ⚠️⚠️⚠️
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
# FIN DE LA ZONE À MODIFIER
# ============================================================


class ChatEngine:
    """
    Moteur de chat utilisant la configuration dynamique des providers API.
    Gère le fallback automatique entre plusieurs providers.
    """
    
    def __init__(self, api_key: str = None):
        """
        Initialise le moteur de chat.
        La clé API n'est plus utilisée directement - elle est récupérée depuis la base.
        """
        self.api_key = api_key  # Conservé pour compatibilité, non utilisé
        self.system_prompt = MINDUS_FORGE_SYSTEM_PROMPT
        self.http_client = httpx.Client(timeout=120.0)
        
        logger.info("ChatEngine initialisé avec support multi-providers")
        if self.system_prompt and len(self.system_prompt.strip()) > 10:
            logger.info("✅ Prompt système Mindus Forge chargé avec succès")
        else:
            logger.warning("⚠️ Aucun prompt système configuré")
    
    def _call_api_with_fallback(
        self, 
        messages: List[Dict[str, str]],
        max_retries: int = 3,
        temperature: float = 0.7,
        max_tokens: int = 8192,
        feature: str = 'chat'
    ) -> str:
        """
        Appelle l'API avec fallback automatique entre providers.
        """
        try:
            # Import différé pour éviter les imports circulaires
            from api_providers_handlers import call_with_fallback
            
            # Ajouter le système prompt aux messages si présent
            full_messages = []
            if self.system_prompt and len(self.system_prompt.strip()) > 10:
                full_messages.append({"role": "system", "content": self.system_prompt})
            full_messages.extend(messages)
            
            result = call_with_fallback(
                messages=full_messages,
                feature=feature,
                max_retries=max_retries
            )
            
            if result.get('success'):
                return result.get('response', '')
            else:
                logger.error(f"Erreur fallback: {result.get('error')}")
                return f"Désolé, une erreur est survenue: {result.get('error', 'Unknown error')}"
                
        except Exception as e:
            logger.error(f"Erreur _call_api_with_fallback: {e}")
            return f"Désolé, une erreur est survenue: {str(e)}"
    
    def _call_deepseek_api(
        self, 
        messages: List[Dict[str, str]],
        max_retries: int = 3,
        temperature: float = 0.7,
        max_tokens: int = 8192
    ) -> str:
        """
        Méthode legacy - redirige vers _call_api_with_fallback.
        Conservée pour compatibilité ascendante.
        """
        return self._call_api_with_fallback(messages, max_retries, temperature, max_tokens, 'chat')
    
    def _build_messages(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """Construit les messages pour l'API."""
        messages = []
        
        # Ajouter l'historique des conversations précédentes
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
        current_content = []
        
        # Texte du message
        if prompt:
            current_content.append({
                "type": "text",
                "text": prompt
            })
        
        # Fichiers joints
        if files:
            for file_data in files:
                file_content = file_data.get('content', '')
                file_name = file_data.get('name', 'fichier')
                
                if file_content:
                    current_content.append({
                        "type": "text",
                        "text": f"\n\n[Fichier joint: {file_name}]\n```\n{file_content}\n```\n"
                    })
        
        # Ajouter le message utilisateur
        if current_content:
            if len(current_content) == 1:
                messages.append({
                    "role": "user",
                    "content": current_content[0]["text"]
                })
            else:
                messages.append({
                    "role": "user",
                    "content": current_content
                })
        else:
            messages.append({
                "role": "user",
                "content": prompt
            })
        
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
            
            logger.info(f"Historique chargé pour {conversation_id}: {len(formatted_messages)} messages")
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
            logger.info(f"Messages sauvegardés pour {conversation_id}")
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
            
            title = self._call_api_with_fallback(messages, max_retries=2, temperature=0.3, max_tokens=50, feature='title')
            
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
                    logger.info(f"Titre généré pour {conversation_id}: {title}")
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
        Utilise le fallback automatique entre providers.
        """
        try:
            messages = self._build_messages(prompt, conversation_history, files)
            logger.info(f"Envoi message: {len(messages)} messages")
            
            response_text = self._call_api_with_fallback(messages, feature='chat')
            
            return {
                'success': True,
                'response': response_text,
                'provider': 'dynamic_fallback',
                'model': 'auto'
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
        Streaming en temps réel (version simplifiée - sans streaming multi-providers).
        Pour le streaming, on utilise le premier provider disponible.
        """
        try:
            messages = self._build_messages(prompt, conversation_history, files)
            
            # Pour le streaming, essayer d'abord openrouter
            try:
                from api_providers_handlers import get_api_key_for_provider, get_provider_by_name
                
                api_key = get_api_key_for_provider('openrouter')
                if not api_key:
                    yield "Erreur: Aucune clé API configurée pour le streaming"
                    return
                
                provider = get_provider_by_name('openrouter')
                base_url = provider.base_url if provider else "https://openrouter.ai/api/v1"
                model = provider.default_model if provider else "openrouter/free"
                
                full_messages = []
                if self.system_prompt and len(self.system_prompt.strip()) > 10:
                    full_messages.append({"role": "system", "content": self.system_prompt})
                full_messages.extend(messages)
                
                payload = {
                    "model": model,
                    "messages": full_messages,
                    "temperature": 0.7,
                    "max_tokens": 8192,
                    "top_p": 0.95,
                    "stream": True
                }
                
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}"
                }
                
                with self.http_client.stream(
                    "POST",
                    f"{base_url}/chat/completions",
                    json=payload,
                    headers=headers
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
                logger.error(f"Erreur streaming: {e}")
                yield f"Erreur: {str(e)}"
                        
        except Exception as e:
            logger.error(f"Erreur stream_message_realtime: {e}")
            yield f"Erreur: {str(e)}"
    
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

{specific_question if specific_question else "Fais une analyse complete du projet selon les regles ci-dessus."}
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
            
            response_text = self._call_api_with_fallback(messages, temperature=0.3, max_tokens=4096, feature='analyze')
            
            return {
                'success': True,
                'response': response_text,
                'provider': 'dynamic_fallback',
                'repo_name': repo_name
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
        """Analyse avec streaming - utilise le premier provider."""
        try:
            analysis_system_prompt = """Tu es un expert en architecture logicielle.
Analyse ce dépôt: type de projet, stack technique, architecture, fonctionnalités, comment démarrer, points forts/faibles."""
            
            user_message = f"""## Analyse: {repo_name}

{files_content[:15000]}

{specific_question if specific_question else "Analyse complète du projet."}
"""
            
            messages = []
            
            if conversation_history:
                for msg in conversation_history[-10:]:
                    role = msg.get('role', 'user')
                    content = msg.get('content', '')
                    if content and len(content.strip()) > 0:
                        messages.append({"role": role, "content": content})
            
            messages.insert(0, {"role": "system", "content": analysis_system_prompt})
            messages.append({"role": "user", "content": user_message})
            
            # Streaming simplifié
            try:
                from api_providers_handlers import get_api_key_for_provider, get_provider_by_name
                
                api_key = get_api_key_for_provider('openrouter')
                if not api_key:
                    yield "Erreur: Aucune clé API configurée"
                    return
                
                provider = get_provider_by_name('openrouter')
                base_url = provider.base_url if provider else "https://openrouter.ai/api/v1"
                model = provider.default_model if provider else "openrouter/free"
                
                full_messages = []
                if self.system_prompt and len(self.system_prompt.strip()) > 10:
                    full_messages.append({"role": "system", "content": self.system_prompt})
                full_messages.extend(messages)
                
                payload = {
                    "model": model,
                    "messages": full_messages,
                    "temperature": 0.3,
                    "max_tokens": 4096,
                    "top_p": 0.95,
                    "stream": True
                }
                
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}"
                }
                
                with self.http_client.stream(
                    "POST",
                    f"{base_url}/chat/completions",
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
                logger.error(f"Erreur analyze_streaming: {e}")
                yield f"Erreur: {str(e)}"
                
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

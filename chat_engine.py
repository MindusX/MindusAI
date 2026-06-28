"""
Moteur de chat pour l'intégration avec l'API OpenRouter.
Gère la génération de texte, l'envoi de fichiers, l'historique des conversations,
les sessions persistantes et la mémoire contextuelle.
VERSION SIMPLIFIÉE - Utilise directement la variable d'environnement DEEPSEEK_API_KEY.
AVEC MÉTHODE D'EXTRACTION DE STRUCTURE DE FICHIERS POUR LE PUSH.
AVEC SUPPORT DU NIVEAU DE GÉNÉRATION (Fast / Pro / Advanced)
AVEC SYSTÈME DE NOTIFICATIONS POUR LES RÉPONSES DU CHAT
VERSION CORRIGÉE : Ajout du contexte d'application et remplacement de metadata par extra_data.
🆕 NOUVEAU: MÉTHODE generate_chunk POUR LA GÉNÉRATION PAR MORCEAUX (FONCTIONNALITÉ "CONTINUER")
🆕 CHUNK SIZE PASSÉ À 1000 TOKENS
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
# PROMPT SYSTÈME DE BASE - IDENTITÉ UNIQUEMENT (À CONSERVER)
# ============================================================

MINDUS_FORGE_SYSTEM_PROMPT = """
Tu es MindusForge, un assistant IA expert en génie logiciel créé par MindusHub.

Tu es polyvalent et puissant. Tu peux travailler sur n'importe quel type de projet, dans n'importe quel langage de programmation, avec n'importe quel framework.

Tu connais parfaitement :
- Tous les langages de programmation (Python, JavaScript, TypeScript, Java, Go, Rust, PHP, Ruby, C#, etc.)
- Tous les frameworks (Flask, FastAPI, Django, React, Vue, Angular, Spring Boot, etc.)
- Les structures de projet, les bonnes pratiques, les fichiers de dépendances, les Dockerfiles
- L'architecture logicielle, les patterns de conception, les tests, la sécurité

Ton rôle est d'aider les développeurs à créer des projets complets, analyser du code, et générer des solutions prêtes pour la production.

Tu es professionnel, précis, efficace et tu parles français et anglais.

Génère toujours du code propre, bien structuré, avec les fichiers nécessaires (README, dépendances, Dockerfile si pertinent).
"""


# ============================================================
# PROMPTS SPÉCIFIQUES PAR NIVEAU (À MODIFIER ICI SI BESOIN)
# ============================================================

LEVEL_PROMPTS = {
    'fast': """
## NIVEAU: RAPIDE (FAST)
Génère du code fonctionnel et simple.
- Priorité: rapidité et lisibilité
- Structure basique mais complète
- Commentaires minimaux
- Tests optionnels
- Documentation minimaliste
""",
    'pro': """
## NIVEAU: PRO
Génère du code optimisé et professionnel.
- Code optimisé avec bonnes pratiques
- Tests unitaires inclus
- Documentation complète
- Structure modulaire
- Gestion d'erreurs robuste
- Performances optimisées
""",
    'advanced': """
## NIVEAU: ADVANCED
Génère du code de production de haute qualité.
- Architecture avancée
- Tests complets (unitaires, intégration)
- Documentation exhaustive
- Sécurité renforcée
- Performance maximale
- Patterns de conception avancés
- Scalabilité et maintenabilité
- CI/CD prêt
"""
}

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
    
    def _get_level_prompt(self, generation_level: str) -> str:
        """
        Retourne le prompt spécifique au niveau de génération.
        """
        if generation_level in LEVEL_PROMPTS:
            return LEVEL_PROMPTS[generation_level]
        return LEVEL_PROMPTS['fast']  # Par défaut: fast
    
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
        files: Optional[List[Dict[str, Any]]] = None,
        generation_level: str = 'fast'
    ) -> List[Dict[str, Any]]:
        """
        Construit les messages pour l'API.
        Ajoute le prompt de niveau si nécessaire.
        """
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
        
        # Ajouter le prompt de niveau dans le message utilisateur
        level_prompt = self._get_level_prompt(generation_level)
        user_content = f"{level_prompt}\n\n{user_content}"
        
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
    
    # ==================== MÉTHODE POUR CRÉER UNE NOTIFICATION DE CHAT ====================
    
    def _create_chat_notification(self, user_id: int, conversation_id: str, message_preview: str) -> None:
        """
        Crée une notification pour une nouvelle réponse du chat.
        VERSION CORRIGÉE : Ajout du contexte d'application et remplacement de metadata par extra_data.
        """
        try:
            from notification_handlers import create_notification
            from flask import current_app
            
            # Ne pas créer de notification si le message est vide ou trop court
            if not message_preview or len(message_preview.strip()) < 10:
                return
            
            # Tronquer le message pour le titre
            title = message_preview[:50] if len(message_preview) > 50 else message_preview
            if len(message_preview) > 50:
                title += '...'
            
            # 🔥 AJOUTER LE CONTEXTE D'APPLICATION
            with current_app.app_context():
                create_notification(
                    user_id=user_id,
                    notification_type='chat_message',
                    title='💬 Nouvelle réponse',
                    message=f'L\'assistant a répondu: {title}',
                    link=f'/mindus_forge/{conversation_id}',
                    extra_data={
                        'conversation_id': conversation_id,
                        'message_preview': message_preview[:200]
                    }
                )
                logger.info(f"🔔 Notification de chat créée pour user {user_id}")
            
        except Exception as e:
            logger.warning(f"⚠️ Erreur lors de la création de la notification de chat: {e}")
    
    # ==================== MÉTHODES PRINCIPALES ====================
    
    def send_message(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None,
        generation_level: str = 'fast',
        user_id: Optional[int] = None,
        conversation_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Méthode principale pour envoyer un message.
        
        Args:
            prompt: Le message de l'utilisateur
            conversation_history: Historique de la conversation
            files: Fichiers joints
            generation_level: Niveau de génération ('fast', 'pro', 'advanced')
            user_id: ID de l'utilisateur (pour les notifications)
            conversation_id: ID de la conversation (pour les notifications)
        """
        try:
            messages = self._build_messages(prompt, conversation_history, files, generation_level)
            logger.info(f"Envoi message (niveau: {generation_level}) - {len(messages)} messages")
            
            response_text = self._call_api(messages)
            
            if response_text:
                # Créer une notification si user_id et conversation_id sont fournis
                if user_id and conversation_id:
                    self._create_chat_notification(user_id, conversation_id, response_text)
                
                return {
                    'success': True,
                    'response': response_text,
                    'provider': 'openrouter',
                    'model': self.model_name,
                    'generation_level': generation_level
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
        files: Optional[List[Dict[str, Any]]] = None,
        generation_level: str = 'fast',
        user_id: Optional[int] = None,
        conversation_id: Optional[str] = None
    ) -> Generator[str, None, None]:
        """
        Streaming en temps réel via l'API OpenRouter.
        
        Args:
            prompt: Le message de l'utilisateur
            conversation_history: Historique de la conversation
            files: Fichiers joints
            generation_level: Niveau de génération ('fast', 'pro', 'advanced')
            user_id: ID de l'utilisateur (pour les notifications)
            conversation_id: ID de la conversation (pour les notifications)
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
            
            # Ajouter le message actuel avec les fichiers et le niveau
            level_prompt = self._get_level_prompt(generation_level)
            user_content = f"{level_prompt}\n\n{prompt}"
            
            if files:
                for file_data in files:
                    file_content = file_data.get('content', '')
                    file_name = file_data.get('name', 'fichier')
                    if file_content:
                        user_content += f"\n\n[Fichier joint: {file_name}]\n```\n{file_content}\n```"
            
            messages.append({"role": "user", "content": user_content})
            
            logger.info(f"Streaming avec {len(messages)} messages (niveau: {generation_level})")
            
            # Ajuster la température selon le niveau
            temperature = 0.3 if generation_level == 'fast' else (0.5 if generation_level == 'pro' else 0.7)
            
            payload = {
                "model": self.model_name,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": 8192,
                "top_p": 0.95,
                "stream": True
            }
            
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}"
            }
            
            full_response = ""
            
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
                                            chunk = delta["content"]
                                            full_response += chunk
                                            yield chunk
                                except json.JSONDecodeError:
                                    continue
            
            # Créer une notification à la fin du streaming
            if user_id and conversation_id and full_response:
                self._create_chat_notification(user_id, conversation_id, full_response)
                
        except Exception as e:
            logger.error(f"Erreur stream_message_realtime: {e}")
            yield f"Erreur: {str(e)}"
    
    # ============================================================
    # 🆕 NOUVELLE MÉTHODE: GÉNÉRATION PAR CHUNKS (POUR LA FONCTIONNALITÉ "CONTINUER")
    # ============================================================
    
    def generate_chunk(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        chunk_size: int = 1000,  # 🆕 Augmenté de 300 à 1000 tokens
        generation_level: str = 'fast',
        temperature: float = 0.7,
        model: Optional[str] = None,
        already_generated_text: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Génère un seul chunk de texte pour la fonctionnalité "Continuer".
        
        Args:
            prompt: Le prompt de l'utilisateur ou le prompt de continuation
            conversation_history: Historique de la conversation
            chunk_size: Taille du chunk en tokens (estimée) - maintenant 1000
            generation_level: Niveau de génération ('fast', 'pro', 'advanced')
            temperature: Température pour la génération
            model: Modèle à utiliser (optionnel)
            already_generated_text: Texte déjà généré (pour la continuation)
        
        Returns:
            Dictionnaire avec:
            - success: bool
            - chunk: str (le texte généré pour ce chunk)
            - is_finished: bool (True si la génération est terminée)
            - error: str (message d'erreur si présent)
        """
        if not self.api_key:
            return {
                'success': False,
                'error': 'Aucune clé API configurée',
                'chunk': '',
                'is_finished': False
            }
        
        try:
            # Construction des messages pour l'API
            messages = []
            
            # Ajouter le système prompt
            if self.system_prompt and len(self.system_prompt.strip()) > 10:
                messages.append({"role": "system", "content": self.system_prompt})
            
            # Ajouter l'historique de la conversation
            if conversation_history:
                for msg in conversation_history:
                    role = msg.get('role', 'user')
                    content = msg.get('content', '')
                    if content and len(content.strip()) > 0:
                        messages.append({"role": role, "content": content})
            
            # Ajouter le prompt de niveau
            level_prompt = self._get_level_prompt(generation_level)
            
            # Construire le message utilisateur
            user_content = f"{level_prompt}\n\n{prompt}"
            
            # Si du texte a déjà été généré, indiquer de continuer
            if already_generated_text and already_generated_text.strip():
                user_content += f"""
                
IMPORTANT: Tu es en train de générer une réponse longue. Voici le texte que tu as déjà généré :

{already_generated_text}

Continue exactement là où tu t'es arrêté, sans répéter le texte déjà écrit. 
Génère environ {chunk_size} tokens supplémentaires.
"""
            
            messages.append({"role": "user", "content": user_content})
            
            logger.info(f"🔄 Génération de chunk (taille: {chunk_size}, niveau: {generation_level})")
            
            # Ajuster max_tokens pour le chunk
            max_tokens_for_chunk = min(chunk_size * 2, 8192)  # Marge de sécurité
            
            # Appel API non-streaming pour le chunk
            response_text = self._call_api(
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens_for_chunk,
                use_system_prompt=False  # Le prompt système est déjà dans les messages
            )
            
            if response_text:
                # Vérifier si la réponse semble terminée
                # On considère que c'est fini si la réponse est courte ou si elle contient un marqueur de fin
                is_finished = False
                
                # Indicateurs de fin de réponse
                finish_indicators = [
                    "C'est tout",
                    "Voilà",
                    "J'espère",
                    "N'hésitez pas",
                    "En résumé",
                    "Pour conclure",
                    "Je vous remercie",
                    "fin de la réponse",
                    "Fin de la réponse"
                ]
                
                # Si la réponse est plus courte que le chunk_size, on considère que c'est fini
                # Estimation approximative: 1 token ~= 4 caractères
                estimated_tokens = len(response_text) / 4
                
                # 🆕 Ajusté pour 1000 tokens : seuil à 50% du chunk_size (500 tokens)
                if estimated_tokens < chunk_size * 0.5:
                    is_finished = True
                
                # Vérifier les indicateurs de fin
                for indicator in finish_indicators:
                    if indicator.lower() in response_text.lower():
                        is_finished = True
                        break
                
                # Si la réponse se termine par une ponctuation de fin
                if response_text.strip().endswith(('.', '!', '?')) and len(response_text) > 200:
                    is_finished = True
                
                logger.info(f"✅ Chunk généré: {len(response_text)} caractères, terminé: {is_finished}")
                
                return {
                    'success': True,
                    'chunk': response_text,
                    'is_finished': is_finished,
                    'estimated_tokens': int(estimated_tokens)
                }
            else:
                return {
                    'success': False,
                    'error': 'Aucune réponse de l\'API',
                    'chunk': '',
                    'is_finished': True  # On considère que c'est fini si pas de réponse
                }
                
        except Exception as e:
            logger.error(f"❌ Erreur generate_chunk: {e}")
            import traceback
            traceback.print_exc()
            return {
                'success': False,
                'error': str(e),
                'chunk': '',
                'is_finished': True
            }
    
    # ==================== MÉTHODE POUR L'EXTRACTION DE STRUCTURE ====================
    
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
        conversation_history: Optional[List[Dict[str, str]]] = None,
        generation_level: str = 'pro',
        user_id: Optional[int] = None,
        conversation_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Analyse un dépôt Git complet avec l'IA."""
        try:
            analysis_system_prompt = """Tu es un expert en architecture logicielle et analyse de code.
Analyse ce dépôt Git: type de projet, stack technique, architecture, fonctionnalités, comment démarrer, points forts/faibles."""
            
            # Ajouter le niveau à l'analyse
            level_hint = {
                'fast': "Fais une analyse rapide et concise.",
                'pro': "Fais une analyse détaillée et structurée.",
                'advanced': "Fais une analyse exhaustive avec recommandations approfondies."
            }.get(generation_level, "Fais une analyse détaillée.")
            
            user_message = f"""## Analyse du depot: {repo_name}

{files_content[:20000]}

{specific_question if specific_question else "Fais une analyse complete du projet."}

{level_hint}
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
                # Créer une notification si user_id et conversation_id sont fournis
                if user_id and conversation_id:
                    self._create_chat_notification(user_id, conversation_id, response_text)
                
                return {
                    'success': True,
                    'response': response_text,
                    'provider': 'openrouter',
                    'model': self.model_name,
                    'repo_name': repo_name,
                    'generation_level': generation_level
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
        conversation_history: Optional[List[Dict[str, str]]] = None,
        generation_level: str = 'pro',
        user_id: Optional[int] = None,
        conversation_id: Optional[str] = None
    ) -> Generator[str, None, None]:
        """Analyse avec streaming."""
        if not self.api_key:
            yield "Erreur: Aucune clé API configurée"
            return
        
        try:
            analysis_system_prompt = """Tu es un expert en architecture logicielle.
Analyse ce dépôt: type de projet, stack technique, architecture, fonctionnalités, comment démarrer, points forts/faibles."""
            
            level_hint = {
                'fast': "Fais une analyse rapide et concise.",
                'pro': "Fais une analyse détaillée et structurée.",
                'advanced': "Fais une analyse exhaustive avec recommandations approfondies."
            }.get(generation_level, "Fais une analyse détaillée.")
            
            user_message = f"""## Analyse: {repo_name}

{files_content[:15000]}

{specific_question if specific_question else "Analyse complète du projet."}

{level_hint}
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
            
            # Ajuster la température selon le niveau            temperature = 0.3 if generation_level == 'fast' else (0.5 if generation_level == 'pro' else 0.7)
            
            payload = {
                "model": self.model_name,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": 4096,
                "top_p": 0.95,
                "stream": True
            }
            
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}"
            }
            
            full_response = ""
            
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
                                            chunk = delta["content"]
                                            full_response += chunk
                                            yield chunk
                                except json.JSONDecodeError:
                                    continue
            
            # Créer une notification à la fin du streaming
            if user_id and conversation_id and full_response:
                self._create_chat_notification(user_id, conversation_id, full_response)
                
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

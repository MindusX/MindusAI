"""
Moteur de chat pour l'intégration avec l'API OpenRouter.
Gère la génération de texte, l'envoi de fichiers, l'historique des conversations,
les sessions persistantes et la mémoire contextuelle.
Version avec support complet des sessions PostgreSQL.
"""

import logging
import json
import time
from typing import List, Dict, Any, Optional, Generator
from datetime import datetime

import httpx
from models import db, ChatSession, ChatMessage

logger = logging.getLogger(__name__)


class ChatEngine:
    """
    Moteur de chat utilisant l'API OpenRouter pour les conversations IA.
    Gère les sessions persistantes avec mémoire contextuelle.
    """
    
    def __init__(self, api_key: str):
        """
        Initialise le moteur de chat avec la clé API OpenRouter.
        """
        self.api_key = api_key
        self.base_url = "https://openrouter.ai/api/v1"
        self.model_name = "openrouter/free"
        
        # Création d'un client HTTP
        self.http_client = httpx.Client(timeout=120.0)
        
        logger.info(f"ChatEngine initialisé avec OpenRouter, modèle: {self.model_name}")
    
    def _call_deepseek_api(
        self, 
        messages: List[Dict[str, str]],
        max_retries: int = 3,
        temperature: float = 0.7,
        max_tokens: int = 8192
    ) -> str:
        """
        Appelle l'API OpenRouter avec une liste de messages formatée.
        
        Args:
            messages: Liste des messages formatés [{"role": "user", "content": "..."}]
            max_retries: Nombre de tentatives en cas d'erreur
            temperature: Température pour la génération
            max_tokens: Nombre maximum de tokens à générer
        
        Returns:
            Réponse textuelle de l'API
        """
        payload = {
            "model": self.model_name,
            "messages": messages,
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
                logger.info(f"Appel API OpenRouter avec modèle: {self.model_name}, {len(messages)} messages")
                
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
                    return "Je n'ai pas pu générer une réponse correcte. Veuillez réessayer."
                else:
                    logger.error(f"Erreur API: {response.status_code} - {response.text}")
                    
                    if response.status_code == 429:  # Rate limit
                        wait_time = (attempt + 1) * 2
                        logger.info(f"Rate limit atteint, attente de {wait_time} secondes...")
                        time.sleep(wait_time)
                        continue
                    
                    if attempt == max_retries - 1:
                        return f"Désolé, une erreur est survenue (Code: {response.status_code})"
                        
            except Exception as e:
                error_msg = str(e)
                logger.error(f"Erreur API OpenRouter (tentative {attempt + 1}/{max_retries}): {error_msg}")
                
                if "rate_limit" in error_msg.lower() or "429" in error_msg:
                    wait_time = (attempt + 1) * 2
                    logger.info(f"Rate limit atteint, attente de {wait_time} secondes...")
                    time.sleep(wait_time)
                    continue
                
                if attempt == max_retries - 1:
                    return f"Désolé, une erreur est survenue: {error_msg}"
        
        return "Désolé, la requête a échoué après plusieurs tentatives. Veuillez réessayer plus tard."
    
    def _build_messages(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """Construit les messages pour l'API (version legacy)."""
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
        """
        Récupère l'historique complet des messages d'une conversation depuis PostgreSQL.
        
        Args:
            user_id: ID de l'utilisateur
            conversation_id: ID de la conversation (UUID)
            limit: Nombre maximum de messages à récupérer
        
        Returns:
            Liste des messages formatés pour l'API
        """
        try:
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
            
            logger.info(f"Historique chargé pour la conversation {conversation_id}: {len(formatted_messages)} messages")
            return formatted_messages
            
        except Exception as e:
            logger.error(f"Erreur lors de la récupération de l'historique pour conversation {conversation_id}: {str(e)}")
            return []
    
    def _save_messages(self, user_id: int, conversation_id: str, user_message: str, assistant_message: str, files_data: str = '') -> bool:
        """
        Sauvegarde les messages utilisateur et assistant dans PostgreSQL.
        
        Args:
            user_id: ID de l'utilisateur
            conversation_id: ID de la conversation
            user_message: Contenu du message utilisateur
            assistant_message: Contenu de la réponse assistant
            files_data: Données des fichiers joints (JSON)
        
        Returns:
            True si succès, False sinon
        """
        try:
            # Sauvegarde du message utilisateur
            user_msg = ChatMessage(
                user_id=user_id,
                conversation_id=conversation_id,
                role='user',
                content=user_message,
                files_data=files_data,
                timestamp=datetime.utcnow()
            )
            db.session.add(user_msg)
            
            # Sauvegarde du message assistant
            assistant_msg = ChatMessage(
                user_id=user_id,
                conversation_id=conversation_id,
                role='assistant',
                content=assistant_message,
                files_data='',
                timestamp=datetime.utcnow()
            )
            db.session.add(assistant_msg)
            
            # Mettre à jour la date de la session si elle existe
            session_obj = ChatSession.query.filter_by(
                user_id=user_id,
                session_uuid=conversation_id
            ).first()
            if session_obj:
                session_obj.updated_at = datetime.utcnow()
            
            db.session.commit()
            logger.info(f"Messages sauvegardés pour la conversation {conversation_id}")
            return True
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Erreur lors de la sauvegarde des messages pour conversation {conversation_id}: {str(e)}")
            return False
    
    def _generate_session_title(self, user_message: str, user_id: int, conversation_id: str) -> Optional[str]:
        """
        Génère un titre pour la session basé sur le premier message utilisateur.
        
        Args:
            user_message: Premier message de l'utilisateur
            user_id: ID de l'utilisateur
            conversation_id: ID de la conversation
        
        Returns:
            Titre généré ou None
        """
        try:
            system_prompt = """Tu es un assistant spécialisé dans la génération de titres concis.
Génère un titre de 3 à 5 mots maximum résumant le message suivant.
Ne mets pas de guillemets, pas de ponctuation finale, pas de fioritures.
Réponds UNIQUEMENT par le titre, rien d'autre."""
            
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message}
            ]
            
            title = self._call_deepseek_api(messages, max_retries=2, temperature=0.3, max_tokens=50)
            
            if title and len(title) > 0:
                # Nettoyer le titre (supprimer les guillemets, retour à la ligne, etc.)
                title = title.strip().strip('"').strip("'").replace('\n', ' ')[:50]
                if len(title) > 50:
                    title = title[:47] + '...'
                
                # Mettre à jour la session
                session_obj = ChatSession.query.filter_by(
                    user_id=user_id,
                    session_uuid=conversation_id
                ).first()
                if session_obj:
                    session_obj.title = title
                    db.session.commit()
                    logger.info(f"Titre généré pour la conversation {conversation_id}: {title}")
                    return title
            
            return None
            
        except Exception as e:
            logger.error(f"Erreur lors de la génération du titre pour conversation {conversation_id}: {str(e)}")
            return None
    
    # ==================== MÉTHODES PRINCIPALES ====================
    
    def send_message_to_session(
        self,
        user_id: int,
        conversation_id: str,
        user_message: str,
        files: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.7,
        max_tokens: int = 8192
    ) -> Dict[str, Any]:
        """
        Envoie un message dans une conversation spécifique avec mémoire contextuelle.
        
        Args:
            user_id: ID de l'utilisateur
            conversation_id: ID de la conversation (UUID)
            user_message: Message de l'utilisateur
            files: Liste des fichiers joints (optionnel)
            temperature: Température pour la génération
            max_tokens: Nombre maximum de tokens
        
        Returns:
            Dictionnaire avec le résultat de l'opération
        """
        try:
            # Compter les messages existants
            existing_messages_count = ChatMessage.query.filter_by(
                user_id=user_id,
                conversation_id=conversation_id
            ).count()
            is_first_message = existing_messages_count == 0
            
            # Récupérer l'historique de la conversation
            conversation_history = self._get_conversation_history(user_id, conversation_id)
            
            # Construire le message utilisateur avec les fichiers
            formatted_user_message = user_message
            if files:
                for file_data in files:
                    file_content = file_data.get('content', '')
                    file_name = file_data.get('name', 'fichier')
                    if file_content:
                        formatted_user_message += f"\n\n[Fichier joint: {file_name}]\n```\n{file_content}\n```"
            
            # Ajouter le message utilisateur à l'historique pour l'appel API
            messages_for_api = conversation_history.copy()
            messages_for_api.append({"role": "user", "content": formatted_user_message})
            
            logger.info(f"Envoi du message à la conversation {conversation_id} - {len(messages_for_api)} messages dans le contexte")
            
            # Appeler l'API avec l'historique complet
            assistant_response = self._call_deepseek_api(
                messages_for_api,
                temperature=temperature,
                max_tokens=max_tokens
            )
            
            # Sauvegarder les messages dans PostgreSQL
            files_data_json = json.dumps([{
                'name': f.get('name', ''),
                'type': f.get('type', ''),
                'size': len(f.get('content', ''))
            } for f in files]) if files else ''
            
            save_success = self._save_messages(user_id, conversation_id, user_message, assistant_response, files_data_json)
            
            # Générer un titre automatique si c'est le premier message
            if is_first_message and save_success:
                self._generate_session_title(user_message, user_id, conversation_id)
            
            return {
                'success': True,
                'response': assistant_response,
                'conversation_id': conversation_id,
                'message_count': existing_messages_count + 2,
                'provider': 'openrouter',
                'model': self.model_name
            }
            
        except Exception as e:
            logger.error(f"Erreur dans send_message_to_session: {str(e)}")
            return {
                'success': False,
                'error': str(e),
                'response': f"Désolé, une erreur est survenue: {str(e)}"
            }
    
    def send_message(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        Méthode principale pour envoyer un message avec mémoire contextuelle.
        Utilisée par les routes legacy.
        
        Args:
            prompt: Message de l'utilisateur
            conversation_history: Historique des messages précédents (optionnel)
            files: Fichiers joints (optionnel)
        
        Returns:
            Dictionnaire avec la réponse
        """
        try:
            # Construire les messages pour l'API
            messages = []
            
            # 1. Ajouter l'historique complet de la conversation
            if conversation_history and len(conversation_history) > 0:
                for msg in conversation_history:
                    role = msg.get('role', 'user')
                    content = msg.get('content', '')
                    if content and len(content.strip()) > 0:
                        messages.append({
                            "role": role,
                            "content": content
                        })
                logger.info(f"Historique chargé: {len(messages)} messages")
            
            # 2. Construire le message utilisateur actuel
            user_content = prompt
            
            # Ajouter les fichiers joints
            if files:
                for file_data in files:
                    file_content = file_data.get('content', '')
                    file_name = file_data.get('name', 'fichier')
                    if file_content:
                        user_content += f"\n\n[Fichier joint: {file_name}]\n```\n{file_content}\n```"
            
            # 3. Ajouter le message utilisateur actuel
            messages.append({"role": "user", "content": user_content})
            
            logger.info(f"Envoi à l'API: {len(messages)} messages au total")
            
            # 4. Appeler l'API
            response_text = self._call_deepseek_api(messages)
            
            return {
                'success': True,
                'response': response_text,
                'model': self.model_name,
                'provider': 'openrouter'
            }
        except Exception as e:
            logger.error(f"Erreur dans send_message: {str(e)}")
            return {
                'success': False,
                'error': str(e),
                'response': f"Désolé, une erreur est survenue: {str(e)}"
            }
    
    def stream_message(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None
    ) -> Generator[str, None, None]:
        """
        Générateur pour le streaming des réponses (caractère par caractère simulé).
        Version legacy pour compatibilité.
        """
        try:
            # Construire les messages avec l'historique
            messages = []
            
            if conversation_history:
                for msg in conversation_history:
                    role = msg.get('role', 'user')
                    content = msg.get('content', '')
                    if content and len(content.strip()) > 0:
                        messages.append({"role": role, "content": content})
            
            messages.append({"role": "user", "content": prompt})
            
            # Récupérer la réponse complète d'abord
            response_text = self._call_deepseek_api(messages)
            
            if not response_text:
                yield "Désolé, je n'ai pas pu générer de réponse."
                return
            
            # Simuler le streaming caractère par caractère
            for char in response_text:
                yield char
                time.sleep(0.01)
                
        except Exception as e:
            logger.error(f"Erreur dans stream_message: {str(e)}")
            yield f"Erreur: {str(e)}"
    
    def stream_message_realtime(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None
    ) -> Generator[str, None, None]:
        """
        Streaming en temps réel via l'API OpenRouter (version legacy pour compatibilité).
        Utilisé par les routes existantes.
        """
        try:
            # Construire les messages avec l'historique
            messages = []
            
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
            logger.error(f"Erreur dans stream_message_realtime: {str(e)}")
            yield f"Erreur: {str(e)}"
    
    def stream_message_to_conversation(
        self,
        user_id: int,
        conversation_id: str,
        user_message: str,
        files: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.7,
        max_tokens: int = 8192
    ) -> Generator[str, None, None]:
        """
        Streaming en temps réel d'un message dans une conversation avec mémoire contextuelle.
        """
        try:
            # Compter les messages existants
            existing_messages_count = ChatMessage.query.filter_by(
                user_id=user_id,
                conversation_id=conversation_id
            ).count()
            is_first_message = existing_messages_count == 0
            
            # Récupérer l'historique de la conversation
            conversation_history = self._get_conversation_history(user_id, conversation_id)
            
            # Construire le message utilisateur avec les fichiers
            formatted_user_message = user_message
            if files:
                for file_data in files:
                    file_content = file_data.get('content', '')
                    file_name = file_data.get('name', 'fichier')
                    if file_content:
                        formatted_user_message += f"\n\n[Fichier joint: {file_name}]\n```\n{file_content}\n```"
            
            # Ajouter le message utilisateur à l'historique pour l'appel API
            messages_for_api = conversation_history.copy()
            messages_for_api.append({"role": "user", "content": formatted_user_message})
            
            # Construction du payload pour le streaming
            payload = {
                "model": self.model_name,
                "messages": messages_for_api,
                "temperature": temperature,
                "max_tokens": max_tokens,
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
                                            chunk_content = delta["content"]
                                            full_response += chunk_content
                                            yield chunk_content
                                except json.JSONDecodeError:
                                    continue
            
            # Sauvegarder les messages après le streaming
            if full_response:
                files_data_json = json.dumps([{
                    'name': f.get('name', ''),
                    'type': f.get('type', ''),
                    'size': len(f.get('content', ''))
                } for f in files]) if files else ''
                
                self._save_messages(user_id, conversation_id, user_message, full_response, files_data_json)
                
                # Générer un titre automatique si c'est le premier message
                if is_first_message:
                    self._generate_session_title(user_message, user_id, conversation_id)
            
        except Exception as e:
            logger.error(f"Erreur dans stream_message_to_conversation: {str(e)}")
            yield f"Erreur: {str(e)}"


def format_conversation_for_ai(messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """
    Formate les messages de l'historique pour l'API OpenRouter.
    """
    formatted = []
    for msg in messages:
        role = 'user' if msg.get('type') == 'user' else 'assistant'
        formatted.append({
            'role': role,
            'content': msg.get('content', '')
        })
    return formatted

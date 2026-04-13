"""
Moteur de chat pour l'intégration avec l'API OpenRouter.
Gère la génération de texte, l'envoi de fichiers et l'historique des conversations.
"""

import logging
import json
import time
from typing import List, Dict, Any, Optional, Generator
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)


class ChatEngine:
    """
    Moteur de chat utilisant l'API OpenRouter pour les conversations IA.
    """
    
    def __init__(self, api_key: str):
        """
        Initialise le moteur de chat avec la clé API OpenRouter.
        """
        self.api_key = api_key
        self.base_url = "https://openrouter.ai/api/v1"
        self.model_name = "openrouter/free"  # Modèle gratuit automatique
        
        # Création d'un client HTTP
        self.http_client = httpx.Client(timeout=120.0)
        
        logger.info(f"ChatEngine initialisé avec OpenRouter, modèle: {self.model_name}")
    
    def _call_deepseek_api(
        self, 
        messages: List[Dict[str, str]],
        max_retries: int = 3
    ) -> str:
        """
        Appelle l'API OpenRouter avec les messages donnés.
        """
        payload = {
            "model": self.model_name,
            "messages": messages,
            "temperature": 0.7,
            "max_tokens": 8192,
            "top_p": 0.95,
            "stream": False
        }
        
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}"
        }
        
        for attempt in range(max_retries):
            try:
                logger.info(f"Appel API OpenRouter avec {len(messages)} messages dans l'historique")
                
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
                            logger.info(f"✅ Réponse reçue: {len(content)} caractères")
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
    
    def send_message(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        Envoie un message à l'IA avec l'historique complet de la conversation.
        """
        try:
            # Construire les messages avec l'historique complet
            messages = []
            
            # Ajouter l'historique des conversations précédentes
            if conversation_history:
                messages.extend(conversation_history)
                logger.info(f"📚 Historique ajouté: {len(conversation_history)} messages")
            
            # Ajouter le message actuel
            messages.append({"role": "user", "content": prompt})
            
            logger.info(f"💬 Envoi à l'IA: {len(messages)} messages au total")
            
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
    
    def stream_message_realtime(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None
    ) -> Generator[str, None, None]:
        """
        Streaming en temps réel via l'API OpenRouter avec historique complet.
        """
        try:
            # Construire les messages avec l'historique complet
            messages = []
            
            if conversation_history:
                messages.extend(conversation_history)
                logger.info(f"📚 Streaming avec historique: {len(conversation_history)} messages")
            
            messages.append({"role": "user", "content": prompt})
            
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

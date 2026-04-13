"""
Moteur de chat pour l'intégration avec l'API DeepSeek.
Gère la génération de texte, l'envoi de fichiers et l'historique des conversations.
"""

import logging
import json
import time
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)


class ChatEngine:
    """
    Moteur de chat utilisant l'API DeepSeek pour les conversations IA.
    """
    
    def __init__(self, api_key: str):
        """
        Initialise le moteur de chat avec la clé API DeepSeek.
        """
        self.api_key = api_key
        self.base_url = "https://api.deepseek.com/v1"
        self.model_name = "deepseek-chat"
        
        # Création d'un client HTTP sans proxy
        self.http_client = httpx.Client(
            timeout=httpx.Timeout(60.0),
            follow_redirects=True,
            proxies=None  # Désactive explicitement les proxies
        )
        
        logger.info(f"ChatEngine initialisé avec DeepSeek, modèle: {self.model_name}")
    
    def _call_deepseek_api(
        self, 
        prompt: str, 
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None,
        max_retries: int = 3
    ) -> str:
        """
        Appelle l'API DeepSeek avec le prompt et l'historique donnés.
        """
        # Construire les messages pour l'API
        messages = []
        
        # Ajouter l'historique des conversations précédentes
        if conversation_history:
            for msg in conversation_history:
                role = msg.get('role', 'user')
                content = msg.get('content', '')
                if content:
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
        
        # Construction de la requête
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
                logger.info(f"Appel API DeepSeek avec modèle: {self.model_name}")
                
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
                logger.error(f"Erreur API DeepSeek (tentative {attempt + 1}/{max_retries}): {error_msg}")
                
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
        Envoie un message à l'IA et retourne la réponse.
        """
        try:
            response_text = self._call_deepseek_api(prompt, conversation_history, files)
            
            return {
                'success': True,
                'response': response_text,
                'model': self.model_name,
                'provider': 'deepseek'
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
    ):
        """
        Générateur pour le streaming des réponses.
        """
        try:
            # Construire les messages pour l'API
            messages = []
            
            if conversation_history:
                for msg in conversation_history:
                    role = msg.get('role', 'user')
                    content = msg.get('content', '')
                    if content:
                        messages.append({
                            "role": role,
                            "content": content
                        })
            
            current_content = []
            if prompt:
                current_content.append({
                    "type": "text",
                    "text": prompt
                })
            
            if files:
                for file_data in files:
                    file_content = file_data.get('content', '')
                    file_name = file_data.get('name', 'fichier')
                    if file_content:
                        current_content.append({
                            "type": "text",
                            "text": f"\n\n[Fichier joint: {file_name}]\n```\n{file_content}\n```\n"
                        })
            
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
            logger.error(f"Erreur dans stream_message: {str(e)}")
            yield f"Erreur: {str(e)}"


def format_conversation_for_ai(messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """
    Formate les messages de l'historique pour l'API DeepSeek.
    """
    formatted = []
    for msg in messages:
        role = 'user' if msg.get('type') == 'user' else 'assistant'
        formatted.append({
            'role': role,
            'content': msg.get('content', '')
        })
    return formatted

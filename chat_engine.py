"""
Moteur de chat pour l'intégration avec l'API DeepSeek.
Gère la génération de texte, l'envoi de fichiers et l'historique des conversations.
"""

import logging
import requests
import json
import time
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime

# Utilisation de l'API OpenAI compatible avec DeepSeek
from openai import OpenAI

logger = logging.getLogger(__name__)


class ChatEngine:
    """
    Moteur de chat utilisant l'API DeepSeek pour les conversations IA.
    DeepSeek est compatible avec l'API OpenAI, ce qui simplifie l'intégration.
    """
    
    def __init__(self, api_key: str):
        """
        Initialise le moteur de chat avec la clé API DeepSeek.
        
        Args:
            api_key: Clé API DeepSeek (récupérable sur platform.deepseek.com)
        """
        self.api_key = api_key
        self.base_url = "https://api.deepseek.com/v1"
        self.model_name = "deepseek-chat"  # Modèle par défaut
        
        # Initialiser le client OpenAI compatible
        self.client = OpenAI(
            api_key=self.api_key,
            base_url=self.base_url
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
        
        Args:
            prompt: Message utilisateur actuel
            conversation_history: Historique des messages précédents
            files: Liste des fichiers joints
            max_retries: Nombre de tentatives en cas d'erreur rate limit
        
        Returns:
            Réponse texte de l'API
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
        
        # Fichiers joints (DeepSeek ne supporte pas nativement les images, mais on peut inclure le texte)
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
            messages.append({
                "role": "user",
                "content": current_content if len(current_content) > 1 else current_content[0]["text"]
            })
        else:
            messages.append({
                "role": "user",
                "content": prompt
            })
        
        # Configuration de génération
        for attempt in range(max_retries):
            try:
                logger.info(f"Appel API DeepSeek avec modèle: {self.model_name}")
                
                response = self.client.chat.completions.create(
                    model=self.model_name,
                    messages=messages,
                    temperature=0.7,
                    max_tokens=8192,
                    top_p=0.95,
                    stream=False
                )
                
                # Extraire le texte de la réponse
                if response.choices and len(response.choices) > 0:
                    content = response.choices[0].message.content
                    if content:
                        return content
                
                logger.error(f"Structure de réponse inattendue: {response}")
                return "Je n'ai pas pu générer une réponse correcte. Veuillez réessayer."
                
            except Exception as e:
                error_msg = str(e)
                logger.error(f"Erreur API DeepSeek (tentative {attempt + 1}/{max_retries}): {error_msg}")
                
                # Vérifier si c'est une erreur de rate limit
                if "rate_limit" in error_msg.lower() or "429" in error_msg:
                    wait_time = (attempt + 1) * 2  # 2, 4, 6 secondes
                    logger.info(f"Rate limit atteint, attente de {wait_time} secondes...")
                    time.sleep(wait_time)
                    continue
                
                # Pour les autres erreurs, on arrête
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
        
        Args:
            prompt: Message utilisateur
            conversation_history: Historique des messages précédents (optionnel)
            files: Liste des fichiers joints (optionnel)
        
        Returns:
            Dictionnaire contenant la réponse et les métadonnées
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
        
        Args:
            prompt: Message utilisateur
            conversation_history: Historique des messages précédents
            files: Liste des fichiers joints
        
        Yields:
            Chunks de texte au fur et à mesure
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
                messages.append({
                    "role": "user",
                    "content": current_content if len(current_content) > 1 else current_content[0]["text"]
                })
            else:
                messages.append({
                    "role": "user",
                    "content": prompt
                })
            
            # Streaming
            stream = self.client.chat.completions.create(
                model=self.model_name,
                messages=messages,
                temperature=0.7,
                max_tokens=8192,
                top_p=0.95,
                stream=True
            )
            
            for chunk in stream:
                if chunk.choices and len(chunk.choices) > 0:
                    delta = chunk.choices[0].delta
                    if delta.content:
                        yield delta.content
                        
        except Exception as e:
            logger.error(f"Erreur dans stream_message: {str(e)}")
            yield f"Erreur: {str(e)}"


def format_conversation_for_ai(messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """
    Formate les messages de l'historique pour l'API DeepSeek.
    
    Args:
        messages: Liste des messages de l'historique
    
    Returns:
        Liste formatée pour l'API
    """
    formatted = []
    for msg in messages:
        role = 'user' if msg.get('type') == 'user' else 'assistant'
        formatted.append({
            'role': role,
            'content': msg.get('content', '')
        })
    return formatted

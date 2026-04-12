"""
Moteur de chat pour l'intégration avec l'API Gemini.
Gère la génération de texte, l'envoi de fichiers et l'historique des conversations.
"""

import logging
import requests
import base64
import json
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime

logger = logging.getLogger(__name__)


class ChatEngine:
    """
    Moteur de chat utilisant l'API Gemini pour les conversations IA.
    """
    
    def __init__(self, api_key: str):
        """
        Initialise le moteur de chat avec la clé API Gemini.
        
        Args:
            api_key: Clé API Google Gemini
        """
        self.api_key = api_key
        self.base_url = "https://generativelanguage.googleapis.com/v1beta"
        self.model_name = None
        
        # Trouver un modèle disponible
        self._find_available_model()
        
        if not self.model_name:
            logger.error("Aucun modèle Gemini disponible")
            raise Exception("Aucun modèle Gemini disponible")
        
        logger.info(f"ChatEngine initialisé avec le modèle: {self.model_name}")
    
    def _find_available_model(self):
        """
        Trouve un modèle disponible en appelant l'API ListModels.
        """
        try:
            url = f"{self.base_url}/models?key={self.api_key}"
            response = requests.get(url, timeout=10)
            
            if response.status_code == 200:
                data = response.json()
                available_models = [m['name'] for m in data.get('models', [])]
                
                # Priorité aux modèles flash pour la vitesse
                models_to_try = [
                    'models/gemini-2.0-flash-exp',
                    'models/gemini-2.0-flash',
                    'models/gemini-1.5-flash',
                    'models/gemini-1.5-pro',
                    'models/gemini-pro'
                ]
                
                for model in models_to_try:
                    if model in available_models:
                        self.model_name = model
                        logger.info(f"Modèle trouvé: {model}")
                        return
                
                # Fallback : prend le premier modèle Gemini disponible
                for model in available_models:
                    if 'gemini' in model.lower() and 'embedding' not in model.lower():
                        self.model_name = model
                        logger.info(f"Modèle de fallback: {model}")
                        return
            
            # Fallback ultime
            self.model_name = 'models/gemini-1.5-flash'
            logger.warning("Fallback au modèle par défaut: models/gemini-1.5-flash")
                    
        except Exception as e:
            logger.error(f"Erreur recherche modèles: {str(e)}")
            self.model_name = 'models/gemini-1.5-flash'
    
    def _call_gemini_api(
        self, 
        prompt: str, 
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None
    ) -> str:
        """
        Appelle l'API Gemini avec le prompt et l'historique donnés.
        
        Args:
            prompt: Message utilisateur actuel
            conversation_history: Historique des messages précédents
            files: Liste des fichiers joints
        
        Returns:
            Réponse texte de l'API
        """
        model_path = self.model_name if self.model_name.startswith('models/') else f"models/{self.model_name}"
        url = f"{self.base_url}/{model_path}:generateContent?key={self.api_key}"
        
        # Construire le contenu de la conversation
        contents = []
        
        # Ajouter l'historique des conversations précédentes
        if conversation_history:
            for msg in conversation_history:
                role = msg.get('role', 'user')
                content = msg.get('content', '')
                if content:
                    contents.append({
                        "role": role,
                        "parts": [{"text": content}]
                    })
        
        # Ajouter le message actuel avec les fichiers
        current_parts = []
        
        # Texte du message
        if prompt:
            current_parts.append({"text": prompt})
        
        # Fichiers joints
        if files:
            for file_data in files:
                file_content = file_data.get('content', '')
                file_name = file_data.get('name', 'fichier')
                file_type = file_data.get('type', 'text/plain')
                
                if file_content:
                    # Pour les fichiers texte, inclure directement le contenu
                    current_parts.append({
                        "text": f"\n\n[Fichier joint: {file_name}]\n```\n{file_content}\n```\n"
                    })
        
        contents.append({
            "role": "user",
            "parts": current_parts
        })
        
        # Configuration de génération
        payload = {
            "contents": contents,
            "generationConfig": {
                "temperature": 0.7,
                "maxOutputTokens": 8192,
                "topP": 0.95,
                "topK": 40
            },
            "safetySettings": [
                {
                    "category": "HARM_CATEGORY_HARASSMENT",
                    "threshold": "BLOCK_MEDIUM_AND_ABOVE"
                },
                {
                    "category": "HARM_CATEGORY_HATE_SPEECH",
                    "threshold": "BLOCK_MEDIUM_AND_ABOVE"
                },
                {
                    "category": "HARM_CATEGORY_SEXUALLY_EXPLICIT",
                    "threshold": "BLOCK_MEDIUM_AND_ABOVE"
                },
                {
                    "category": "HARM_CATEGORY_DANGEROUS_CONTENT",
                    "threshold": "BLOCK_MEDIUM_AND_ABOVE"
                }
            ]
        }
        
        try:
            logger.info(f"Appel API Gemini avec modèle: {model_path}")
            response = requests.post(url, json=payload, timeout=120)
            
            if response.status_code == 200:
                data = response.json()
                
                # Extraire le texte de la réponse
                if 'candidates' in data and len(data['candidates']) > 0:
                    candidate = data['candidates'][0]
                    if 'content' in candidate and 'parts' in candidate['content']:
                        parts = candidate['content']['parts']
                        if len(parts) > 0 and 'text' in parts[0]:
                            return parts[0]['text']
                
                logger.error(f"Structure de réponse inattendue: {json.dumps(data)[:500]}")
                return "Je n'ai pas pu générer une réponse correcte. Veuillez réessayer."
            else:
                logger.error(f"Erreur API Gemini: {response.status_code} - {response.text[:500]}")
                return f"Désolé, une erreur est survenue: {response.status_code}"
                
        except requests.exceptions.Timeout:
            logger.error("Timeout lors de l'appel API Gemini")
            return "Désolé, la requête a pris trop de temps. Veuillez réessayer."
        except Exception as e:
            logger.error(f"Erreur lors de l'appel API: {str(e)}")
            return f"Désolé, une erreur est survenue: {str(e)}"
    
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
            response_text = self._call_gemini_api(prompt, conversation_history, files)
            
            return {
                'success': True,
                'response': response_text,
                'model': self.model_name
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
        # Note: Pour le streaming réel avec Gemini, il faudrait utiliser
        # l'API de streaming. Cette méthode est un placeholder qui simule
        # le streaming en retournant la réponse complète.
        
        try:
            response = self.send_message(prompt, conversation_history, files)
            
            if response.get('success'):
                text = response.get('response', '')
                # Simuler le streaming par morceaux
                words = text.split(' ')
                chunk_size = 5
                for i in range(0, len(words), chunk_size):
                    chunk = ' '.join(words[i:i+chunk_size])
                    yield chunk
                    import time
                    time.sleep(0.05)
            else:
                yield response.get('response', 'Une erreur est survenue')
                
        except Exception as e:
            logger.error(f"Erreur dans stream_message: {str(e)}")
            yield f"Erreur: {str(e)}"


def format_conversation_for_ai(messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """
    Formate les messages de l'historique pour l'API Gemini.
    
    Args:
        messages: Liste des messages de l'historique
    
    Returns:
        Liste formatée pour l'API
    """
    formatted = []
    for msg in messages:
        role = 'user' if msg.get('type') == 'user' else 'model'
        formatted.append({
            'role': role,
            'content': msg.get('content', '')
        })
    return formatted

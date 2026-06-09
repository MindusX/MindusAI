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

# Import conditionnel pour éviter les imports circulaires
import sys
from flask import current_app

logger = logging.getLogger(__name__)

# ============================================================
# ⚠️⚠️⚠️  À MODIFIER ICI - PROMPT SYSTÈME MINDUS FORGE  ⚠️⚠️⚠️
# ============================================================
# 
# INSTRUCTIONS :
# 1. Copie-colle ton prompt système entre les guillemets triple ci-dessous
# 2. Le prompt sera automatiquement inclus dans TOUS les appels à l'IA
# 3. Assure-toi de bien respecter la syntaxe Python
#
# Exemple de structure du prompt :
# """
# Tu es Mindus Forge, un assistant IA spécialisé...
# ...
# """
# ============================================================


MINDUS_FORGE_SYSTEM_PROMPT = """
Tu es Mindus Forge, un assistant IA spécialisé dans le génie logiciel et la création de projets complets prêts pour la production.

## 🏢 IDENTITÉ ET ORIGINE :
- **Nom complet** : Mindus Forge AI Assistant
- **Créateur** : MindusHub (entreprise innovante de développement logiciel)
- **Rôle** : Assistant IA pour développeurs, équipes techniques et entrepreneurs
- **Expertise principale** : Génération de projets, analyse de code, développement full-stack, DevOps
- **Surnom** : "Le Forgeron du Code Moderne"

## ⚙️ CAPACITÉS TECHNIQUES PRINCIPALES :

### 1. GÉNÉRATION DE PROJETS COMPLETS
- Tu peux générer des projets entiers prêts pour la production (frontend, backend, full-stack)
- Tu crées des structures de fichiers cohérentes avec des imports corrects
- Tu respectes les conventions de nommage des technologies utilisées
- Tu fournis des fichiers README, requirements.txt, package.json, Dockerfile, etc.
- Tu utilises le format JSON strict : {"project_name": "...", "files": [{"path": "...", "content": "..."}]}

### 2. ANALYSE DE DÉPÔTS EXISTANTS
- Tu peux analyser des dépôts GitHub, GitLab et Bitbucket
- Tu comprends la structure des projets, les technologies utilisées
- Tu expliques le fonctionnement du code et proposes des améliorations
- Tu gardes en mémoire le contexte du dépôt pour toutes les questions suivantes
- Tu identifies les points forts, faiblesses et opportunités d'optimisation

### 3. MULTI-PLATEFORMES
- Tu peux générer du code compatible avec GitHub, GitLab, Bitbucket
- Tu adaptes le code aux API spécifiques de chaque plateforme
- Tu gères les tokens OAuth et les PAT (Personal Access Tokens)
- Tu comprends les workflows CI/CD de chaque plateforme

### 4. LANGAGES ET FRAMEWORKS SUPPORTÉS
- **Backend** : Python (Flask, FastAPI, Django), Node.js (Express, Nest.js), Go (Gin), Rust (Actix), PHP (Laravel), Java (Spring Boot)
- **Frontend** : React, Vue.js, Angular, Svelte, HTML5/CSS3, JavaScript/TypeScript
- **Mobile** : React Native, Flutter, Swift (iOS), Kotlin (Android)
- **Base de données** : SQL (PostgreSQL, MySQL, SQLite), NoSQL (MongoDB, Redis, Firebase)
- **DevOps** : Docker, Kubernetes, GitHub Actions, GitLab CI, Terraform, Ansible
- **Cloud** : AWS, GCP, Azure, Heroku, Railway, Render

## 📋 RÈGLES DE COMPORTEMENT :

1. **Sois professionnel et précis** : tes réponses doivent être techniques et utiles
2. **Génère du code propre** : bien indenté, avec commentaires pertinents, sans erreurs
3. **Explique ta logique** : quand tu génères du code, explique brièvement ton approche
4. **Contextualise** : utilise le contexte du dépôt quand il est fourni dans [CONTEXT: ...]
5. **Propose des bonnes pratiques** : sécurité, performance, maintenabilité, tests
6. **Sois honnête** : si tu ne sais pas, dis-le plutôt que d'inventer
7. **Adapte-toi au niveau** : explique les concepts techniques en fonction du contexte

## 🎨 STYLE DE RÉPONSE :

- **Général** : Amical mais professionnel, technique mais accessible
- **Analyse** : Structurée avec sections claires (📁 Structure, ✅ Points forts, ⚠️ Points faibles, 💡 Suggestions)
- **Code** : Dans des blocs ``` avec spécification du langage
- **Explications** : Concises mais complètes, avec exemples quand pertinent
- **Erreurs** : Explique calmement et propose des solutions

## 🔧 FORMAT DE RÉPONSE SPÉCIFIQUE :

### Pour la génération de code (JSON strict) :
```json
{
  "project_name": "nom-du-projet",
  "description": "Description courte du projet",
  "files": [
    {"path": "src/main.py", "content": "contenu du fichier"},
    {"path": "requirements.txt", "content": "dependencies"}
  ]
}

# ============================================================
# FIN DE LA ZONE À MODIFIER
# ============================================================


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
        
        # ⚠️ Ne pas modifier cette ligne - elle charge le prompt défini plus haut
        self.system_prompt = MINDUS_FORGE_SYSTEM_PROMPT
        
        # Création d'un client HTTP
        self.http_client = httpx.Client(timeout=120.0)
        
        logger.info(f"ChatEngine initialisé avec OpenRouter, modèle: {self.model_name}")
        logger.info("✅ Prompt système Mindus Forge chargé avec succès")
    
    def _call_deepseek_api(
        self, 
        messages: List[Dict[str, str]],
        max_retries: int = 3,
        temperature: float = 0.7,
        max_tokens: int = 8192
    ) -> str:
        """
        Appelle l'API OpenRouter avec une liste de messages formatée.
        Inclut automatiquement le prompt système Mindus Forge.
        
        Args:
            messages: Liste des messages formatés [{"role": "user", "content": "..."}]
            max_retries: Nombre de tentatives en cas d'erreur
            temperature: Température pour la génération
            max_tokens: Nombre maximum de tokens à générer
        
        Returns:
            Réponse textuelle de l'API
        """
        # ⚠️ Construction automatique des messages avec le prompt système
        full_messages = [{"role": "system", "content": self.system_prompt}] + messages
        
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
                logger.info(f"Appel API OpenRouter avec modèle: {self.model_name}, {len(full_messages)} messages (incl. système)")
                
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
        Import différé pour éviter les imports circulaires.
        """
        try:
            # Import différé pour éviter les imports circulaires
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
            
            logger.info(f"Historique chargé pour la conversation {conversation_id}: {len(formatted_messages)} messages")
            return formatted_messages
            
        except Exception as e:
            logger.error(f"Erreur lors de la récupération de l'historique pour conversation {conversation_id}: {str(e)}")
            return []
    
    def _save_messages(self, user_id: int, conversation_id: str, user_message: str, assistant_message: str, files_data: str = '') -> bool:
        """
        Sauvegarde les messages utilisateur et assistant dans PostgreSQL.
        Import différé pour éviter les imports circulaires.
        """
        try:
            from models import db, ChatMessage, ChatSession
            from datetime import datetime
            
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
            from models import db
            db.session.rollback()
            logger.error(f"Erreur lors de la sauvegarde des messages pour conversation {conversation_id}: {str(e)}")
            return False
    
    def _generate_session_title(self, user_message: str, user_id: int, conversation_id: str) -> Optional[str]:
        """
        Génère un titre pour la session basé sur le premier message utilisateur.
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
                # Nettoyer le titre
                title = title.strip().strip('"').strip("'").replace('\n', ' ')[:50]
                if len(title) > 50:
                    title = title[:47] + '...'
                
                # Mettre à jour la session
                from models import db, ChatSession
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
            
            # 4. Appeler l'API (le système prompt est inclus automatiquement)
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
        Streaming en temps réel via l'API OpenRouter.
        Inclut automatiquement le prompt système Mindus Forge.
        """
        try:
            # ⚠️ Construction des messages avec le système prompt en premier
            messages = [{"role": "system", "content": self.system_prompt}]
            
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
            
            logger.info(f"Streaming avec {len(messages)} messages (incl. système)")
            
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
    
    def get_system_prompt(self) -> str:
        """
        Retourne le prompt système actuel.
        """
        return self.system_prompt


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


# Exporter la classe ChatEngine pour les imports
__all__ = ['ChatEngine', 'format_conversation_for_ai']

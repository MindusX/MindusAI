"""
Moteur de chat pour l'intégration avec l'API OpenRouter.
Gère la génération de texte, l'envoi de fichiers, l'historique des conversations,
les sessions persistantes et la mémoire contextuelle.
VERSION SIMPLIFIÉE - Utilise directement la variable d'environnement DEEPSEEK_API_KEY.
AVEC MÉTHODE D'EXTRACTION DE STRUCTURE DE FICHIERS POUR LE PUSH.
AVEC SUPPORT DU NIVEAU DE GÉNÉRATION (Fast / Pro / Advanced)
AVEC SYSTÈME DE NOTIFICATIONS POUR LES RÉPONSES DU CHAT
VERSION CORRIGÉE : Ajout du contexte d'application et remplacement de metadata par extra_data.
NOUVEAU: MÉTHODE generate_chunk POUR LA GÉNÉRATION PAR MORCEAUX (FONCTIONNALITÉ "CONTINUER")
CHUNK SIZE PASSÉ À 1000 TOKENS
PHASE 4 : AJOUT DE LA MÉTHODE generate_job_site POUR L'AI SITE GENERATOR
"""

import logging
import json
import time
import os
import re
from typing import List, Dict, Any, Optional, Generator
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)


# ============================================================
# PROMPT SYSTÈME DE BASE - IDENTITÉ UNIQUEMENT (À CONSERVER)
# ============================================================

MINDUS_FORGE_SYSTEM_PROMPT = """
Tu es Mindus Forge, un assistant IA expert en génie logiciel créé par MindusHub.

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


# ============================================================
# PHASE 4 : PROMPT SYSTÈME POUR L'AI SITE GENERATOR
# ============================================================
# Ce prompt est utilisé SPÉCIFIQUEMENT pour la génération de mini-sites
# d'offres d'emploi. Il impose un format JSON strict et des sections
# obligatoires identifiables par attribut data-mf-section.
# ============================================================

AI_JOB_SITE_SYSTEM_PROMPT = """Tu es un expert en design web et en création de pages de recrutement (career pages) pour des entreprises.

Ta mission : générer un mini-site web COMPLET et PROFESSIONNEL pour une offre d'emploi, à partir d'un prompt en langage naturel fourni par le recruteur.

RÈGLES ABSOLUES (à respecter sans exception) :

1. TON HTML DOIT ÊTRE UN DOCUMENT COMPLET
   - Commence par <!DOCTYPE html>
   - Inclut <html>, <head>, <body>
   - Utilise le viewport meta pour le responsive : <meta name="viewport" content="width=device-width, initial-scale=1.0">

2. LES 4 SECTIONS OBLIGATOIRES DOIVENT ÊTRE PRÉSENTES ET IDENTIFIABLES
   Chaque section doit avoir un attribut data-mf-section avec la valeur exacte :
   - <section data-mf-section="hero">  (Hero avec logo, nom entreprise, titre du poste, CTA "Postuler maintenant")
   - <section data-mf-section="description">  (Description du poste, localisation, type de contrat, salaire si visible)
   - <section data-mf-section="apply">  (Formulaire de candidature avec nom, email, CV, questions custom)
   - <footer data-mf-section="footer">  (Footer avec mention "Publié via Mindus Forge" pour plans gratuits)

   Ces 4 sections NE PEUVENT PAS être supprimées ou renommées.
   Tu peux ajouter d'autres sections optionnelles (about, team, culture, faq, video, gallery) mais TOUJOURS après les obligatoires.

3. LE FORMULAIRE DE CANDIDATURE DOIT CONTENIR
   - Un champ "Nom complet" (input type="text", required)
   - Un champ "Email" (input type="email", required)
   - Un champ CV (input type="file", accept=".pdf,.doc,.docx")
   - Un bouton de soumission avec la classe "submit-btn"
   - L'attribut action="#" (le backend gère la soumission via JavaScript)

4. LE CSS DOIT ÊTRE COMPLET
   - Responsive (mobile-first)
   - Utilise les couleurs de marque fournies dans le prompt (brand_color et brand_secondary_color)
   - Police lisible (Inter, system-ui, sans-serif recommandé)
   - Contrastes respectueux de l'accessibilité

5. LES IMAGES
   - Si le prompt mentionne des images (logo, cover), utilise des placeholders SVG inline ou des URL externes valides
   - N'inclus PAS de base64 dans le HTML (trop lourd)
   - Utilise des balises <img> avec attribut alt

6. LE FORMAT DE RÉPONSE EST UN JSON STRICT
   Tu dois répondre UNIQUEMENT par un objet JSON valide, sans texte avant ni après.
   Le JSON doit contenir exactement 4 clés :

{
    "html": "<!DOCTYPE html>... HTML complet ...</html>",
    "css": "... CSS complet ...",
    "config": {
        "primary_color": "#XXXXXX",
        "secondary_color": "#XXXXXX",
        "font_family": "Inter, system-ui, sans-serif",
        "layout": "modern|minimal|bold|elegant|playful",
        "sections_included": ["hero", "description", "apply", "footer", "about", "team", ...]
    },
    "sections_included": ["hero", "description", "apply", "footer", ...]
}

INTERDICTIONS FORMELLES :
- Ne JAMAIS inclure de texte explicatif avant ou après le JSON
- Ne JAMAIS utiliser de balises ```json ou ``` autour de ta réponse
- Ne JAMAIS omettre l'une des 4 sections obligatoires
- Ne JAMAIS renommer les attributs data-mf-section
- Ne JAMAIS couper le HTML au milieu
- Ne JAMAIS utiliser d'iframe ou de script externe dans le HTML généré
- Ne JAMAIS inclure de <script> malveillant ou d'événements onXXX

L'utilisateur (le recruteur) va te fournir :
- Un prompt en langage naturel décrivant son style (ex: "Je veux un site sombre et moderne pour un dev senior React")
- Les données du job (titre, entreprise, description, localisation, salaire, etc.)
- Les couleurs de marque (brand_color, brand_secondary_color)

Génère le mini-site en respectant scrupuleusement ces contraintes.

Rappel final : ta réponse est UNIQUEMENT le JSON, rien d'autre."""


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
        self.ai_job_site_system_prompt = AI_JOB_SITE_SYSTEM_PROMPT
        self.http_client = httpx.Client(timeout=120.0)
        
        if self.api_key:
            logger.info("ChatEngine initialisé avec clé API OpenRouter")
        else:
            logger.warning("ChatEngine initialisé SANS clé API - Les appels échoueront")
        
        if self.system_prompt and len(self.system_prompt.strip()) > 10:
            logger.info("Prompt système Mindus Forge chargé avec succès")
        else:
            logger.warning("Aucun prompt système configuré")
    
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
            
            # AJOUTER LE CONTEXTE D'APPLICATION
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
        """
        if not self.api_key:
            yield "Erreur: Aucune clé API configurée. Veuillez contacter l'administrateur."
            return
        
        try:
            messages = []
            
            if self.system_prompt and len(self.system_prompt.strip()) > 10:
                messages.append({"role": "system", "content": self.system_prompt})
            
            if conversation_history:
                for msg in conversation_history:
                    role = msg.get('role', 'user')
                    content = msg.get('content', '')
                    if content and len(content.strip()) > 0:
                        messages.append({"role": role, "content": content})
            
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
            
            if user_id and conversation_id and full_response:
                self._create_chat_notification(user_id, conversation_id, full_response)
                
        except Exception as e:
            logger.error(f"Erreur stream_message_realtime: {e}")
            yield f"Erreur: {str(e)}"
    
    # ============================================================
    # MÉTHODE: GÉNÉRATION PAR CHUNKS (POUR LA FONCTIONNALITÉ "CONTINUER")
    # ============================================================
    
    def generate_chunk(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        chunk_size: int = 1000,
        generation_level: str = 'fast',
        temperature: float = 0.7,
        model: Optional[str] = None,
        already_generated_text: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Génère un seul chunk de texte pour la fonctionnalité "Continuer".
        """
        if not self.api_key:
            return {
                'success': False,
                'error': 'Aucune clé API configurée',
                'chunk': '',
                'is_finished': False
            }
        
        try:
            messages = []
            
            if self.system_prompt and len(self.system_prompt.strip()) > 10:
                messages.append({"role": "system", "content": self.system_prompt})
            
            if conversation_history:
                for msg in conversation_history:
                    role = msg.get('role', 'user')
                    content = msg.get('content', '')
                    if content and len(content.strip()) > 0:
                        messages.append({"role": role, "content": content})
            
            level_prompt = self._get_level_prompt(generation_level)
            user_content = f"{level_prompt}\n\n{prompt}"
            
            if already_generated_text and already_generated_text.strip():
                user_content += f"""
                
IMPORTANT: Tu es en train de générer une réponse longue. Voici le texte que tu as déjà généré :

{already_generated_text}

Continue exactement là où tu t'es arrêté, sans répéter le texte déjà écrit. 
Génère environ {chunk_size} tokens supplémentaires.
"""
            
            messages.append({"role": "user", "content": user_content})
            
            logger.info(f"Génération de chunk (taille: {chunk_size}, niveau: {generation_level})")
            
            max_tokens_for_chunk = min(chunk_size * 2, 8192)
            
            response_text = self._call_api(
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens_for_chunk,
                use_system_prompt=False
            )
            
            if response_text:
                is_finished = False
                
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
                
                estimated_tokens = len(response_text) / 4
                
                if estimated_tokens < chunk_size * 0.5:
                    is_finished = True
                
                for indicator in finish_indicators:
                    if indicator.lower() in response_text.lower():
                        is_finished = True
                        break
                
                if response_text.strip().endswith(('.', '!', '?')) and len(response_text) > 200:
                    is_finished = True
                
                logger.info(f"Chunk généré: {len(response_text)} caractères, terminé: {is_finished}")
                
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
                    'is_finished': True
                }
                
        except Exception as e:
            logger.error(f"Erreur generate_chunk: {e}")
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
        """
        if not self.api_key:
            logger.error("Aucune clé API configurée pour l'extraction de structure")
            return []
        
        if not assistant_message_content or len(assistant_message_content.strip()) == 0:
            logger.warning("Message assistant vide, impossible d'extraire la structure")
            return []
        
        try:
            messages = [
                {"role": "system", "content": self.extract_structure_prompt},
                {"role": "user", "content": f"Voici le message de l'assistant. Extrais UNIQUEMENT la liste des fichiers générés :\n\n{assistant_message_content}"}
            ]
            
            logger.info(f"Extraction de structure depuis message de {len(assistant_message_content)} caractères")
            
            response = self._call_api(
                messages=messages,
                max_retries=2,
                temperature=0.1,
                max_tokens=500,
                use_system_prompt=False
            )
            
            if not response:
                logger.warning("Aucune réponse de l'API pour l'extraction de structure")
                return []
            
            files = []
            for line in response.strip().split('\n'):
                line = line.strip()
                if not line:
                    continue
                if line.startswith('-') or line.startswith('*') or line.startswith('•'):
                    line = line[1:].strip()
                if '.' in line and not line.startswith('#'):
                    files.append(line)
                    logger.info(f"Structure extraite: {line}")
            
            if files:
                logger.info(f"{len(files)} fichier(s) extraits de la structure")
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
            
            temperature = 0.3 if generation_level == 'fast' else (0.5 if generation_level == 'pro' else 0.7)
            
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
            
            if user_id and conversation_id and full_response:
                self._create_chat_notification(user_id, conversation_id, full_response)
                
        except Exception as e:
            logger.error(f"Erreur analyze_repository_streaming: {e}")
            yield f"Erreur: {str(e)}"
    
    # ============================================================
    # PHASE 4 : MÉTHODE POUR L'AI SITE GENERATOR
    # ============================================================
    
    def generate_job_site(
        self,
        user_prompt: str,
        job_data: Dict[str, Any],
        generation_level: str = 'fast',
        brand_color: str = '#0a66c2',
        brand_secondary_color: str = '#f3f4f6',
        optional_sections: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        Génère un mini-site web complet pour une offre d'emploi.
        
        Cette méthode utilise le prompt système AI_JOB_SITE_SYSTEM_PROMPT qui impose :
        - Un format JSON strict avec 4 clés : html, css, config, sections_included
        - Les 4 sections obligatoires : hero, description, apply, footer
        - Un HTML responsive et complet
        
        Args:
            user_prompt: Le prompt en langage naturel du recruteur
                        (ex: "Je veux un site sombre et moderne pour un dev senior React")
            job_data: Dictionnaire contenant toutes les données du job :
                - title, company_name, location, description
                - work_model, job_type, salary_min, salary_max, salary_currency, salary_visible
                - company_tagline, company_website, about_company
                - responsibilities, requirements, benefits
                - require_cv, require_cover_letter, custom_questions
            generation_level: Niveau de génération ('fast', 'pro', 'advanced')
            brand_color: Couleur primaire de la marque (hex)
            brand_secondary_color: Couleur secondaire (hex)
            optional_sections: Liste des sections optionnelles souhaitées
                             (ex: ['about', 'team', 'culture', 'faq', 'video'])
        
        Returns:
            Dictionnaire avec :
            - success: bool
            - html: str (HTML généré)
            - css: str (CSS généré)
            - config: dict (métadonnées : couleurs, fonts, layout, sections)
            - sections_included: list (sections détectées)
            - tokens_consumed: int (estimation)
            - error: str (si échec)
        """
        if not self.api_key:
            return {
                'success': False,
                'error': 'Aucune clé API configurée',
                'html': '',
                'css': '',
                'config': {},
                'sections_included': [],
            }
        
        try:
            logger.info(f"Génération AI Site (niveau: {generation_level})")
            logger.info(f"   Prompt: {user_prompt[:100]}...")
            logger.info(f"   Job title: {job_data.get('title', 'N/A')}")
            logger.info(f"   Company: {job_data.get('company_name', 'N/A')}")
            
            # ============================================================
            # CONSTRUCTION DU CONTEXTE POUR L'IA
            # ============================================================
            context_parts = []
            
            # Identité du job
            context_parts.append("## DONNÉES DE L'OFFRE D'EMPLOI")
            context_parts.append(f"- Titre du poste : {job_data.get('title', 'Non spécifié')}")
            context_parts.append(f"- Nom de l'entreprise : {job_data.get('company_name', 'Non spécifié')}")
            
            if job_data.get('company_tagline'):
                context_parts.append(f"- Tagline entreprise : {job_data.get('company_tagline')}")
            if job_data.get('company_website'):
                context_parts.append(f"- Site web entreprise : {job_data.get('company_website')}")
            if job_data.get('company_industry'):
                context_parts.append(f"- Secteur : {job_data.get('company_industry')}")
            
            context_parts.append(f"- Localisation : {job_data.get('location', 'Non spécifié')}")
            context_parts.append(f"- Modèle de travail : {job_data.get('work_model', 'Non spécifié')}")
            context_parts.append(f"- Type de contrat : {job_data.get('job_type', 'Non spécifié')}")
            
            # Salaire (seulement si visible)
            if job_data.get('salary_visible', True):
                salary_min = job_data.get('salary_min')
                salary_max = job_data.get('salary_max')
                salary_currency = job_data.get('salary_currency', 'USD')
                if salary_min and salary_max:
                    context_parts.append(f"- Salaire : {salary_min} - {salary_max} {salary_currency}")
                elif salary_min:
                    context_parts.append(f"- Salaire : à partir de {salary_min} {salary_currency}")
                elif salary_max:
                    context_parts.append(f"- Salaire : jusqu'à {salary_max} {salary_currency}")
            
            # Description
            if job_data.get('description'):
                context_parts.append(f"\n## DESCRIPTION DU POSTE")
                context_parts.append(job_data.get('description', '')[:3000])
            
            # About company
            if job_data.get('about_company'):
                context_parts.append(f"\n## À PROPOS DE L'ENTREPRISE")
                context_parts.append(job_data.get('about_company', '')[:2000])
            
            # Responsabilités
            responsibilities = job_data.get('responsibilities', [])
            if responsibilities and isinstance(responsibilities, list):
                context_parts.append(f"\n## RESPONSABILITÉS")
                for r in responsibilities[:10]:
                    context_parts.append(f"- {r}")
            
            # Prérequis
            requirements = job_data.get('requirements', [])
            if requirements and isinstance(requirements, list):
                context_parts.append(f"\n## PRÉREQUIS")
                for r in requirements[:10]:
                    context_parts.append(f"- {r}")
            
            # Bénéfices
            benefits = job_data.get('benefits', [])
            if benefits and isinstance(benefits, list):
                context_parts.append(f"\n## BÉNÉFICES")
                for b in benefits[:10]:
                    context_parts.append(f"- {b}")
            
            # Formulaire de candidature
            context_parts.append(f"\n## CHAMPS DU FORMULAIRE DE CANDIDATURE")
            context_parts.append(f"- Nom + Email : TOUJOURS inclus (auto-remplis)")
            context_parts.append(f"- CV : {'REQUIS' if job_data.get('require_cv') else 'optionnel'}")
            context_parts.append(f"- Lettre de motivation : {'REQUISE' if job_data.get('require_cover_letter') else 'optionnelle'}")
            context_parts.append(f"- Portfolio : {'REQUIS' if job_data.get('require_portfolio') else 'optionnel'}")
            context_parts.append(f"- LinkedIn : {'REQUIS' if job_data.get('require_linkedin') else 'optionnel'}")
            context_parts.append(f"- GitHub : {'REQUIS' if job_data.get('require_github') else 'optionnel'}")
            
            # Questions custom
            custom_questions = job_data.get('custom_questions', [])
            if custom_questions and isinstance(custom_questions, list):
                context_parts.append(f"\n## QUESTIONS PERSONNALISÉES À INCLURE")
                for q in custom_questions[:5]:
                    if isinstance(q, dict):
                        context_parts.append(f"- {q.get('question', 'N/A')} (type: {q.get('type', 'text')}, requis: {q.get('required', False)})")
            
            # Couleurs de marque
            context_parts.append(f"\n## COULEURS DE MARQUE")
            context_parts.append(f"- Couleur primaire : {brand_color}")
            context_parts.append(f"- Couleur secondaire : {brand_secondary_color}")
            
            # Sections optionnelles
            if optional_sections and len(optional_sections) > 0:
                context_parts.append(f"\n## SECTIONS OPTIONNELLES SOUHAITÉES")
                for s in optional_sections:
                    context_parts.append(f"- {s}")
            
            # Prompt utilisateur
            context_parts.append(f"\n## STYLE DEMANDÉ PAR LE RECRUTEUR")
            context_parts.append(user_prompt)
            
            # Assembler le contexte complet
            full_context = "\n".join(context_parts)
            
            # ============================================================
            # CONSTRUCTION DES MESSAGES POUR L'API
            # ============================================================
            messages = [
                {"role": "system", "content": self.ai_job_site_system_prompt},
                {"role": "user", "content": full_context}
            ]
            
            # ============================================================
            # TEMPÉRATURE SELON LE NIVEAU
            # ============================================================
            temperature = 0.5 if generation_level == 'fast' else (0.7 if generation_level == 'pro' else 0.9)
            
            logger.info(f"Appel API pour AI Site (temperature: {temperature})")
            
            # ============================================================
            # APPEL API AVEC MAX TOKENS ÉLEVÉS (HTML + CSS = long)
            # ============================================================
            response_text = self._call_api(
                messages=messages,
                temperature=temperature,
                max_tokens=16000,  # Plus élevé car HTML+CSS est long
                use_system_prompt=False  # On utilise le prompt AI_JOB_SITE spécifique
            )
            
            if not response_text:
                logger.error("Aucune réponse de l'API pour la génération AI Site")
                return {
                    'success': False,
                    'error': 'Aucune réponse de l\'API',
                    'html': '',
                    'css': '',
                    'config': {},
                    'sections_included': [],
                }
            
            # ============================================================
            # PARSING DE LA RÉPONSE JSON
            # ============================================================
            logger.info(f"Réponse reçue ({len(response_text)} caractères), parsing JSON...")
            
            # Nettoyer les éventuels backticks markdown
            cleaned_response = response_text.strip()
            
            # Retirer les ```json ... ``` si présents
            if cleaned_response.startswith('```json'):
                cleaned_response = cleaned_response[7:]
            elif cleaned_response.startswith('```'):
                cleaned_response = cleaned_response[3:]
            
            if cleaned_response.endswith('```'):
                cleaned_response = cleaned_response[:-3]
            
            cleaned_response = cleaned_response.strip()
            
            # Trouver le premier { et le dernier }
            start = cleaned_response.find('{')
            end = cleaned_response.rfind('}')
            
            if start == -1 or end == -1 or end <= start:
                logger.error("Aucun objet JSON trouvé dans la réponse")
                logger.error(f"Réponse (début): {cleaned_response[:500]}")
                return {
                    'success': False,
                    'error': 'Format JSON invalide dans la réponse',
                    'html': '',
                    'css': '',
                    'config': {},
                    'sections_included': [],
                    'raw_response': response_text[:500],
                }
            
            json_str = cleaned_response[start:end + 1]
            
            try:
                data = json.loads(json_str)
            except json.JSONDecodeError as je:
                logger.error(f"Erreur parsing JSON: {je}")
                logger.error(f"JSON (début): {json_str[:500]}")
                return {
                    'success': False,
                    'error': f'Erreur parsing JSON: {str(je)}',
                    'html': '',
                    'css': '',
                    'config': {},
                    'sections_included': [],
                    'raw_response': response_text[:500],
                }
            
            # ============================================================
            # VALIDATION DES CLÉS
            # ============================================================
            html = data.get('html', '')
            css = data.get('css', '')
            config = data.get('config', {})
            sections_included = data.get('sections_included', [])
            
            if not html:
                logger.error("HTML manquant dans la réponse JSON")
                return {
                    'success': False,
                    'error': 'HTML manquant dans la réponse',
                    'html': '',
                    'css': css,
                    'config': config,
                    'sections_included': sections_included,
                }
            
            # ============================================================
            # VALIDATION DES 4 SECTIONS OBLIGATOIRES
            # ============================================================
            required_sections = ['hero', 'description', 'apply', 'footer']
            detected_sections = []
            missing_sections = []
            
            for section in required_sections:
                if f'data-mf-section="{section}"' in html:
                    detected_sections.append(section)
                else:
                    missing_sections.append(section)
            
            if missing_sections:
                logger.warning(f"Sections obligatoires manquantes: {missing_sections}")
                # On log mais on ne bloque pas (le backend fera un fallback)
            else:
                logger.info(f"Toutes les sections obligatoires sont présentes: {detected_sections}")
            
            # Estimation des tokens consommés
            tokens_consumed = int(len(response_text) / 4)
            
            logger.info(f"AI Site généré avec succès:")
            logger.info(f"   HTML: {len(html)} caractères")
            logger.info(f"   CSS: {len(css)} caractères")
            logger.info(f"   Sections: {sections_included}")
            logger.info(f"   Tokens estimés: {tokens_consumed}")
            
            return {
                'success': True,
                'html': html,
                'css': css,
                'config': config,
                'sections_included': sections_included,
                'detected_sections': detected_sections,
                'missing_sections': missing_sections,
                'tokens_consumed': tokens_consumed,
                'raw_response_length': len(response_text),
            }
        
        except Exception as e:
            logger.error(f"Erreur generate_job_site: {e}")
            import traceback
            traceback.print_exc()
            return {
                'success': False,
                'error': str(e),
                'html': '',
                'css': '',
                'config': {},
                'sections_included': [],
            }
    
    def validate_job_site_html(self, html: str) -> Dict[str, Any]:
        """
        Valide le HTML généré pour un mini-site de job.
        Vérifie la présence des 4 sections obligatoires et détecte les éléments dangereux.
        
        Args:
            html: Le HTML à valider
        
        Returns:
            {
                'valid': bool,
                'missing_sections': list,
                'detected_sections': list,
                'warnings': list,
                'has_script_tag': bool,
                'has_inline_events': bool,
            }
        """
        result = {
            'valid': True,
            'missing_sections': [],
            'detected_sections': [],
            'warnings': [],
            'has_script_tag': False,
            'has_inline_events': False,
        }
        
        if not html or len(html.strip()) < 100:
            result['valid'] = False
            result['warnings'].append('HTML trop court ou vide')
            return result
        
        # Vérifier les 4 sections obligatoires
        required_sections = ['hero', 'description', 'apply', 'footer']
        for section in required_sections:
            if f'data-mf-section="{section}"' in html:
                result['detected_sections'].append(section)
            else:
                result['missing_sections'].append(section)
                result['valid'] = False
        
        # Vérifier la présence de balises <script> (dangereux)
        if re.search(r'<script', html, re.IGNORECASE):
            result['has_script_tag'] = True
            result['warnings'].append('Balise <script> détectée dans le HTML généré')
            result['valid'] = False
        
        # Vérifier les événements inline (onclick, onload, etc.)
        if re.search(r'\son\w+\s*=', html, re.IGNORECASE):
            result['has_inline_events'] = True
            result['warnings'].append('Événements inline (onXXX) détectés dans le HTML généré')
            result['valid'] = False
        
        # Vérifier les iframes
        if re.search(r'<iframe', html, re.IGNORECASE):
            result['warnings'].append('Balise <iframe> détectée dans le HTML généré')
            result['valid'] = False
        
        return result
    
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

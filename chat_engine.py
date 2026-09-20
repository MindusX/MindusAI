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
🆕 NOUVEAU : STREAMING AI SITE GENERATOR (SSE + Délimiteurs)
"""

import logging
import json
import time
import os
import re
from typing import List, Dict, Any, Optional, Generator, Callable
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
# PHASE 4 : PROMPT SYSTÈME POUR L'AI SITE GENERATOR (JSON legacy)
# ============================================================
# Ce prompt est utilisé par la méthode legacy generate_job_site()
# (mode non-streaming, retourne du JSON).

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


# ============================================================
# 🆕 PHASE 4-STREAMING : PROMPT SYSTÈME AVEC DÉLIMITEURS
# ============================================================
# Ce prompt est utilisé par la méthode generate_job_site_streaming().
# Il impose un format à DÉLIMITEURS (non-JSON) pour permettre le parsing
# incrémental en temps réel. C'est la clé du streaming.
#
# FORMAT DE SORTIE :
#   ===HTML===
#   <!DOCTYPE html>...
#   ===CSS===
#   ...
#   ===CONFIG===
#   {...}
#   ===SECTIONS===
#   hero,description,apply,footer
#   ===END===
# ============================================================

AI_JOB_SITE_STREAMING_SYSTEM_PROMPT = """Tu es un expert en design web et en création de pages de recrutement (career pages) pour des entreprises.

Ta mission : générer un mini-site web COMPLET et PROFESSIONNEL pour une offre d'emploi, à partir d'un prompt en langage naturel fourni par le recruteur.

====================================================================
FORMAT DE SORTIE OBLIGATOIRE (DÉLIMITEURS)
====================================================================

Tu DOIS répondre en utilisant EXACTEMENT ces 5 délimiteurs, dans cet ordre,
chacun seul sur sa propre ligne :

===HTML===
<le HTML complet ici, commençant par <!DOCTYPE html> et finissant par </html>>
===CSS===
<le CSS complet ici>
===CONFIG===
<un objet JSON sur une seule ligne avec les clés primary_color, secondary_color, font_family, layout>
===SECTIONS===
<la liste des sections incluses, séparées par des virgules, ex: hero,description,apply,footer,about>
===END===

RÈGLES ABSOLUES SUR LE FORMAT :
- Ne JAMAIS ajouter de texte avant ===HTML===
- Ne JAMAIS ajouter de texte après ===END===
- Ne JAMAIS utiliser de balises ```markdown``` autour du HTML ou du CSS
- Ne JAMAIS oublier un délimiteur
- Les 5 délimiteurs doivent être EXACTEMENT : ===HTML===, ===CSS===, ===CONFIG===, ===SECTIONS===, ===END===

====================================================================
RÈGLES SUR LE CONTENU
====================================================================

1. TON HTML DOIT ÊTRE UN DOCUMENT COMPLET
   - Commence par <!DOCTYPE html>
   - Inclut <html>, <head>, <body>
   - Utilise le viewport meta pour le responsive

2. LES 4 SECTIONS OBLIGATOIRES DOIVENT ÊTRE PRÉSENTES ET IDENTIFIABLES
   Chaque section doit avoir un attribut data-mf-section avec la valeur exacte :
   - <section data-mf-section="hero">
   - <section data-mf-section="description">
   - <section data-mf-section="apply">
   - <footer data-mf-section="footer">

3. LE FORMULAIRE DE CANDIDATURE DOIT CONTENIR
   - Un champ "Nom complet" (input type="text", required, name="name")
   - Un champ "Email" (input type="email", required, name="email")
   - Un champ CV si demandé (input type="file", name="cv")
   - Un bouton de soumission avec la classe "submit-btn"
   - L'attribut action="#" (le backend gère la soumission via JavaScript)

4. LE CSS DOIT ÊTRE COMPLET
   - Responsive (mobile-first)
   - Utilise les couleurs de marque fournies
   - Police lisible (Inter, system-ui, sans-serif recommandé)

5. LES IMAGES
   - Si le prompt mentionne des images, utilise des placeholders SVG inline ou des URL externes valides
   - N'inclus PAS de base64 dans le HTML
   - Utilise des balises <img> avec attribut alt

6. INTERDICTIONS
   - Ne JAMAIS utiliser d'iframe ou de script externe
   - Ne JAMAIS inclure de balise <script> dans le HTML
   - Ne JAMAIS inclure d'événements inline onXXX

Rappel final : ta réponse commence par ===HTML=== et finit par ===END===. Rien d'autre."""


# ============================================================
# 🆕 CONSTANTES POUR LE PARSING DES DÉLIMITEURS
# ============================================================

DELIM_HTML = "===HTML==="
DELIM_CSS = "===CSS==="
DELIM_CONFIG = "===CONFIG==="
DELIM_SECTIONS = "===SECTIONS==="
DELIM_END = "===END==="

ALL_DELIMITERS = [DELIM_HTML, DELIM_CSS, DELIM_CONFIG, DELIM_SECTIONS, DELIM_END]


# ============================================================
# 🆕 CLASSE : PARSEUR INCRÉMENTAL DE DÉLIMITEURS
# ============================================================
# Cette classe reçoit des chunks de texte brut au fur et à mesure
# et détecte les transitions entre les sections (HTML → CSS → etc.).
# Elle émet des callbacks quand une section change et quand du contenu
# est disponible pour la section courante.
# ============================================================

class _StreamingDelimiterParser:
    """
    Parseur incrémental pour le format à délimiteurs.
    
    Utilisation :
        parser = _StreamingDelimiterParser(on_section_start, on_chunk)
        parser.feed(chunk)  # à chaque token reçu
        parser.finalize()   # à la fin
    
    États possibles :
        - 'waiting'   : on attend le premier délimiteur (===HTML===)
        - 'html'      : on est dans la section HTML
        - 'css'       : on est dans la section CSS
        - 'config'    : on est dans la section CONFIG
        - 'sections'  : on est dans la section SECTIONS
        - 'done'      : on a reçu ===END===
    """
    
    def __init__(
        self,
        on_section_start: Optional[Callable[[str], None]] = None,
        on_chunk: Optional[Callable[[str, str], None]] = None
    ):
        """
        Args:
            on_section_start: callback(section_name) appelé quand une nouvelle section commence
            on_chunk: callback(section_name, chunk_text) appelé pour chaque morceau de contenu
        """
        self.on_section_start = on_section_start
        self.on_chunk = on_chunk
        
        self.state = 'waiting'
        self.buffer = ""  # buffer temporaire pour la détection des délimiteurs
        self.captured = {
            'html': '',
            'css': '',
            'config': '',
            'sections': '',
        }
    
    def feed(self, chunk: str) -> None:
        """Reçoit un nouveau morceau de texte brut."""
        if not chunk:
            return
        
        self.buffer += chunk
        
        # Boucle tant qu'on peut détecter quelque chose dans le buffer
        while True:
            # Chercher le prochain délimiteur dans le buffer
            next_delim = None
            next_delim_pos = -1
            next_section_name = None
            
            for delim in ALL_DELIMITERS:
                pos = self.buffer.find(delim)
                if pos != -1 and (next_delim_pos == -1 or pos < next_delim_pos):
                    next_delim = delim
                    next_delim_pos = pos
                    next_section_name = self._delim_to_section(delim)
            
            if next_delim is None:
                # Aucun délimiteur trouvé.
                # On peut émettre le contenu du buffer SAUF les derniers caractères
                # qui pourraient être le début d'un délimiteur.
                if self.state in ('html', 'css', 'config', 'sections'):
                    safe_len = max(0, len(self.buffer) - 12)  # 12 = len("===SECTIONS===") - 1
                    if safe_len > 0:
                        safe_content = self.buffer[:safe_len]
                        self.buffer = self.buffer[safe_len:]
                        self._emit_content(safe_content)
                break
            
            # Un délimiteur a été trouvé à la position next_delim_pos
            # Tout ce qui est AVANT est du contenu pour la section courante
            if next_delim_pos > 0:
                before = self.buffer[:next_delim_pos]
                if self.state in ('html', 'css', 'config', 'sections'):
                    self._emit_content(before)
            
            # Consommer le délimiteur
            self.buffer = self.buffer[next_delim_pos + len(next_delim):]
            
            # Transition d'état
            if next_section_name == 'end':
                self.state = 'done'
                break
            else:
                self.state = next_section_name
                if self.on_section_start:
                    try:
                        self.on_section_start(next_section_name)
                    except Exception as e:
                        logger.warning(f"[StreamingParser] Erreur on_section_start: {e}")
    
    def _emit_content(self, content: str) -> None:
        """Émet un morceau de contenu pour la section courante."""
        if not content:
            return
        
        # Stocker dans captured
        if self.state in self.captured:
            self.captured[self.state] += content
        
        # Callback
        if self.on_chunk and self.state in ('html', 'css', 'config', 'sections'):
            try:
                self.on_chunk(self.state, content)
            except Exception as e:
                logger.warning(f"[StreamingParser] Erreur on_chunk: {e}")
    
    def _delim_to_section(self, delim: str) -> str:
        """Convertit un délimiteur en nom de section."""
        mapping = {
            DELIM_HTML: 'html',
            DELIM_CSS: 'css',
            DELIM_CONFIG: 'config',
            DELIM_SECTIONS: 'sections',
            DELIM_END: 'end',
        }
        return mapping.get(delim, 'unknown')
    
    def finalize(self) -> Dict[str, str]:
        """Finalise le parsing et retourne toutes les sections capturées."""
        # Émettre le reste du buffer s'il y en a
        if self.buffer and self.state in ('html', 'css', 'config', 'sections'):
            self._emit_content(self.buffer)
            self.buffer = ""
        
        return dict(self.captured)
    
    def get_captured(self) -> Dict[str, str]:
        """Retourne l'état actuel des sections capturées."""
        return dict(self.captured)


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
        self.ai_job_site_streaming_system_prompt = AI_JOB_SITE_STREAMING_SYSTEM_PROMPT
        self.http_client = httpx.Client(timeout=180.0)
        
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
    
    # ============================================================
    # 🆕 NOUVELLE MÉTHODE : APPEL API EN STREAMING AVEC CALLBACK
    # ============================================================
    
    def _call_api_streaming(
        self,
        messages: List[Dict[str, str]],
        on_chunk: Callable[[str], None],
        max_retries: int = 2,
        temperature: float = 0.7,
        max_tokens: int = 16000,
        use_system_prompt: bool = False,
        timeout: float = 180.0
    ) -> Dict[str, Any]:
        """
        Appelle l'API OpenRouter en mode streaming.
        
        À chaque token reçu, la fonction `on_chunk(chunk_text)` est appelée.
        La méthode bloque jusqu'à la fin de la génération ou une erreur.
        
        Args:
            messages: Liste des messages
            on_chunk: callback appelé pour chaque chunk de texte reçu
            max_retries: Nombre de tentatives en cas d'erreur réseau
            temperature: Température de génération
            max_tokens: Nombre maximum de tokens
            use_system_prompt: Si True, ajoute le prompt système Mindus Forge
            timeout: Timeout total en secondes
        
        Returns:
            {
                'success': bool,
                'full_text': str (texte complet accumulé),
                'error': str (si échec),
                'chunks_count': int,
            }
        """
        if not self.api_key:
            return {
                'success': False,
                'full_text': '',
                'error': 'Aucune clé API configurée',
                'chunks_count': 0,
            }
        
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
            "stream": True,
        }
        
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        
        full_text = ""
        chunks_count = 0
        
        for attempt in range(max_retries):
            full_text = ""
            chunks_count = 0
            
            try:
                logger.info(f"[Streaming] Appel API OpenRouter (attempt {attempt + 1}/{max_retries})")
                
                with self.http_client.stream(
                    "POST",
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=headers,
                    timeout=timeout,
                ) as response:
                    if response.status_code != 200:
                        error_body = ""
                        try:
                            error_body = response.read().decode('utf-8')[:300]
                        except Exception:
                            pass
                        
                        logger.error(f"[Streaming] Erreur API: {response.status_code} - {error_body}")
                        
                        # Rate limit → retry
                        if response.status_code == 429 and attempt < max_retries - 1:
                            wait_time = (attempt + 1) * 3
                            logger.info(f"[Streaming] Rate limit, attente {wait_time}s...")
                            time.sleep(wait_time)
                            continue
                        
                        return {
                            'success': False,
                            'full_text': full_text,
                            'error': f'API error {response.status_code}: {error_body}',
                            'chunks_count': chunks_count,
                        }
                    
                    # Lire les lignes SSE
                    for line in response.iter_lines():
                        if not line:
                            continue
                        
                        # Décoder si bytes
                        if isinstance(line, bytes):
                            line = line.decode('utf-8', errors='ignore')
                        
                        # Format SSE : "data: {...}" ou "data: [DONE]"
                        if not line.startswith("data: "):
                            continue
                        
                        data_str = line[6:].strip()
                        
                        if data_str == "[DONE]":
                            logger.info(f"[Streaming] Fin du stream (chunks reçus: {chunks_count})")
                            break
                        
                        try:
                            chunk_data = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        
                        choices = chunk_data.get("choices", [])
                        if not choices:
                            continue
                        
                        delta = choices[0].get("delta", {})
                        content = delta.get("content", "")
                        
                        if content:
                            full_text += content
                            chunks_count += 1
                            
                            try:
                                on_chunk(content)
                            except Exception as cb_err:
                                logger.warning(f"[Streaming] Erreur callback on_chunk: {cb_err}")
                
                # Succès
                logger.info(f"[Streaming] Terminé: {len(full_text)} chars, {chunks_count} chunks")
                return {
                    'success': True,
                    'full_text': full_text,
                    'error': None,
                    'chunks_count': chunks_count,
                }
            
            except httpx.TimeoutException:
                logger.error(f"[Streaming] Timeout (attempt {attempt + 1})")
                if attempt < max_retries - 1:
                    time.sleep(2)
                    continue
                return {
                    'success': False,
                    'full_text': full_text,
                    'error': 'Timeout pendant la génération',
                    'chunks_count': chunks_count,
                }
            
            except Exception as e:
                error_msg = str(e)
                logger.error(f"[Streaming] Exception (attempt {attempt + 1}): {error_msg}")
                
                if attempt < max_retries - 1 and ("rate" in error_msg.lower() or "429" in error_msg):
                    time.sleep((attempt + 1) * 3)
                    continue
                
                return {
                    'success': False,
                    'full_text': full_text,
                    'error': error_msg,
                    'chunks_count': chunks_count,
                }
        
        return {
            'success': False,
            'full_text': full_text,
            'error': 'Échec après tous les retries',
            'chunks_count': chunks_count,
        }
    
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
    # PHASE 4 : MÉTHODE POUR L'AI SITE GENERATOR (LEGACY JSON)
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
        Génère un mini-site web complet pour une offre d'emploi (mode JSON legacy).
        
        ⚠️ Cette méthode est conservée pour compatibilité. Pour le streaming,
        utiliser generate_job_site_streaming().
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
            logger.info(f"Génération AI Site (legacy JSON, niveau: {generation_level})")
            
            # Construire le contexte via une méthode helper partagée
            full_context = self._build_job_site_context(
                user_prompt=user_prompt,
                job_data=job_data,
                brand_color=brand_color,
                brand_secondary_color=brand_secondary_color,
                optional_sections=optional_sections,
            )
            
            messages = [
                {"role": "system", "content": self.ai_job_site_system_prompt},
                {"role": "user", "content": full_context}
            ]
            
            temperature = 0.5 if generation_level == 'fast' else (0.7 if generation_level == 'pro' else 0.9)
            
            response_text = self._call_api(
                messages=messages,
                temperature=temperature,
                max_tokens=16000,
                use_system_prompt=False
            )
            
            if not response_text:
                return {
                    'success': False,
                    'error': 'Aucune réponse de l\'API',
                    'html': '',
                    'css': '',
                    'config': {},
                    'sections_included': [],
                }
            
            # Parser le JSON
            cleaned_response = response_text.strip()
            
            if cleaned_response.startswith('```json'):
                cleaned_response = cleaned_response[7:]
            elif cleaned_response.startswith('```'):
                cleaned_response = cleaned_response[3:]
            
            if cleaned_response.endswith('```'):
                cleaned_response = cleaned_response[:-3]
            
            cleaned_response = cleaned_response.strip()
            
            start = cleaned_response.find('{')
            end = cleaned_response.rfind('}')
            
            if start == -1 or end == -1 or end <= start:
                return {
                    'success': False,
                    'error': 'Format JSON invalide dans la réponse',
                    'html': '',
                    'css': '',
                    'config': {},
                    'sections_included': [],
                }
            
            json_str = cleaned_response[start:end + 1]
            
            try:
                data = json.loads(json_str)
            except json.JSONDecodeError as je:
                return {
                    'success': False,
                    'error': f'Erreur parsing JSON: {str(je)}',
                    'html': '',
                    'css': '',
                    'config': {},
                    'sections_included': [],
                }
            
            html = data.get('html', '')
            css = data.get('css', '')
            config = data.get('config', {})
            sections_included = data.get('sections_included', [])
            
            if not html:
                return {
                    'success': False,
                    'error': 'HTML manquant dans la réponse',
                    'html': '',
                    'css': css,
                    'config': config,
                    'sections_included': sections_included,
                }
            
            # Validation des sections
            required_sections = ['hero', 'description', 'apply', 'footer']
            detected_sections = []
            missing_sections = []
            
            for section in required_sections:
                if f'data-mf-section="{section}"' in html:
                    detected_sections.append(section)
                else:
                    missing_sections.append(section)
            
            tokens_consumed = int(len(response_text) / 4)
            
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
    
    # ============================================================
    # 🆕 PHASE 4-STREAMING : GÉNÉRATION EN TEMPS RÉEL
    # ============================================================
    
    def generate_job_site_streaming(
        self,
        user_prompt: str,
        job_data: Dict[str, Any],
        generation_level: str = 'fast',
        brand_color: str = '#0a66c2',
        brand_secondary_color: str = '#f3f4f6',
        optional_sections: Optional[List[str]] = None,
        on_section_start: Optional[Callable[[str], None]] = None,
        on_chunk: Optional[Callable[[str, str], None]] = None,
    ) -> Dict[str, Any]:
        """
        🆕 Génère un mini-site web COMPLET en STREAMING.
        
        Cette méthode est la version streaming de generate_job_site().
        Elle utilise le format à DÉLIMITEURS (===HTML===, ===CSS===, etc.)
        pour permettre le parsing incrémental et l'affichage en temps réel.
        
        Args:
            user_prompt: Le prompt en langage naturel du recruteur
            job_data: Dictionnaire contenant toutes les données du job
            generation_level: Niveau de génération ('fast', 'pro', 'advanced')
            brand_color: Couleur primaire (hex)
            brand_secondary_color: Couleur secondaire (hex)
            optional_sections: Liste des sections optionnelles souhaitées
            on_section_start: callback(section_name) appelé quand une section commence
                              (utile pour les events SSE)
            on_chunk: callback(section_name, chunk_text) appelé pour chaque morceau
                     (utile pour push le contenu vers le frontend)
        
        Returns:
            {
                'success': bool,
                'html': str,
                'css': str,
                'config': dict,
                'sections_included': list,
                'detected_sections': list,
                'missing_sections': list,
                'tokens_consumed': int,
                'raw_response_length': int,
                'error': str (si échec),
                'chunks_count': int,
            }
        """
        if not self.api_key:
            return {
                'success': False,
                'error': 'Aucune clé API configurée',
                'html': '',
                'css': '',
                'config': {},
                'sections_included': [],
                'chunks_count': 0,
            }
        
        try:
            logger.info(f"🎨 [Streaming] Génération AI Site (niveau: {generation_level})")
            logger.info(f"   Prompt: {user_prompt[:100]}...")
            logger.info(f"   Job title: {job_data.get('title', 'N/A')}")
            
            # Construire le contexte
            full_context = self._build_job_site_context(
                user_prompt=user_prompt,
                job_data=job_data,
                brand_color=brand_color,
                brand_secondary_color=brand_secondary_color,
                optional_sections=optional_sections,
            )
            
            messages = [
                {"role": "system", "content": self.ai_job_site_streaming_system_prompt},
                {"role": "user", "content": full_context}
            ]
            
            temperature = 0.5 if generation_level == 'fast' else (0.7 if generation_level == 'pro' else 0.9)
            
            # Créer le parseur incrémental
            parser = _StreamingDelimiterParser(
                on_section_start=on_section_start,
                on_chunk=on_chunk,
            )
            
            # Callback interne qui alimente le parser
            def _feed_parser(chunk_text: str) -> None:
                parser.feed(chunk_text)
            
            # Appel API en streaming
            result = self._call_api_streaming(
                messages=messages,
                on_chunk=_feed_parser,
                temperature=temperature,
                max_tokens=16000,
                use_system_prompt=False,
                timeout=180.0,
            )
            
            if not result.get('success'):
                # Finaliser quand même pour récupérer ce qui a été parsé
                captured = parser.finalize()
                logger.error(f"[Streaming] Échec: {result.get('error')}")
                return {
                    'success': False,
                    'error': result.get('error', 'Unknown error'),
                    'html': captured.get('html', ''),
                    'css': captured.get('css', ''),
                    'config': {},
                    'sections_included': [],
                    'chunks_count': result.get('chunks_count', 0),
                }
            
            # Finaliser le parsing
            captured = parser.finalize()
            
            html = captured.get('html', '').strip()
            css = captured.get('css', '').strip()
            config_str = captured.get('config', '').strip()
            sections_str = captured.get('sections', '').strip()
            
            logger.info(f"[Streaming] Parser finalisé:")
            logger.info(f"   HTML: {len(html)} chars")
            logger.info(f"   CSS: {len(css)} chars")
            logger.info(f"   CONFIG: {len(config_str)} chars")
            logger.info(f"   SECTIONS: {len(sections_str)} chars")
            
            # Parser le CONFIG (JSON)
            config = {}
            if config_str:
                try:
                    config = json.loads(config_str)
                except json.JSONDecodeError:
                    # Essayer d'extraire entre { et }
                    s = config_str.find('{')
                    e = config_str.rfind('}')
                    if s != -1 and e != -1:
                        try:
                            config = json.loads(config_str[s:e+1])
                        except Exception:
                            config = {}
            
            # Parser les SECTIONS
            sections_included = []
            if sections_str:
                sections_included = [
                    s.strip() for s in sections_str.split(',') if s.strip()
                ]
            
            # Validation des sections obligatoires
            required_sections = ['hero', 'description', 'apply', 'footer']
            detected_sections = []
            missing_sections = []
            
            for section in required_sections:
                if f'data-mf-section="{section}"' in html:
                    detected_sections.append(section)
                else:
                    missing_sections.append(section)
            
            if not html:
                return {
                    'success': False,
                    'error': 'HTML vide dans la réponse',
                    'html': '',
                    'css': css,
                    'config': config,
                    'sections_included': sections_included,
                    'chunks_count': result.get('chunks_count', 0),
                }
            
            tokens_consumed = int(result.get('full_text', '').__len__() / 4)
            
            logger.info(f"✅ [Streaming] Génération terminée avec succès")
            logger.info(f"   HTML: {len(html)} chars")
            logger.info(f"   CSS: {len(css)} chars")
            logger.info(f"   Sections détectées: {detected_sections}")
            logger.info(f"   Sections manquantes: {missing_sections}")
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
                'raw_response_length': len(result.get('full_text', '')),
                'chunks_count': result.get('chunks_count', 0),
            }
        
        except Exception as e:
            logger.error(f"❌ Erreur generate_job_site_streaming: {e}")
            import traceback
            traceback.print_exc()
            return {
                'success': False,
                'error': str(e),
                'html': '',
                'css': '',
                'config': {},
                'sections_included': [],
                'chunks_count': 0,
            }
    
    # ============================================================
    # 🆕 HELPER PARTAGÉ : CONSTRUCTION DU CONTEXTE JOB SITE
    # ============================================================
    # Utilisé par generate_job_site() et generate_job_site_streaming()
    # pour éviter la duplication de code.
    # ============================================================
    
    def _build_job_site_context(
        self,
        user_prompt: str,
        job_data: Dict[str, Any],
        brand_color: str = '#0a66c2',
        brand_secondary_color: str = '#f3f4f6',
        optional_sections: Optional[List[str]] = None,
    ) -> str:
        """
        Construit le contexte complet à envoyer à l'IA pour la génération
        d'un mini-site de job. Factorisé pour être partagé entre la version
        streaming et non-streaming.
        """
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
        
        # Salaire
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
        
        # About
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
        
        # Formulaire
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
                    context_parts.append(
                        f"- {q.get('question', 'N/A')} "
                        f"(type: {q.get('type', 'text')}, "
                        f"requis: {q.get('required', False)})"
                    )
        
        # Couleurs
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
        
        return "\n".join(context_parts)
    
    def validate_job_site_html(self, html: str) -> Dict[str, Any]:
        """
        Valide le HTML généré pour un mini-site de job.
        Vérifie la présence des 4 sections obligatoires et détecte les éléments dangereux.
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


__all__ = [
    'ChatEngine',
    'format_conversation_for_ai',
    '_StreamingDelimiterParser',
    'AI_JOB_SITE_STREAMING_SYSTEM_PROMPT',
    'AI_JOB_SITE_SYSTEM_PROMPT',
    'DELIM_HTML',
    'DELIM_CSS',
    'DELIM_CONFIG',
    'DELIM_SECTIONS',
    'DELIM_END',
]

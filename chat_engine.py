"""
chat_engine.py - Moteur de chat multi-provider pour Mindus Forge.

🆕 NOUVEAU :
  - Multi-provider avec fallback automatique (OpenAI → Claude → Groq → OpenRouter → DeepSeek)
  - Support Tool Calling / Function Calling (déploiement, plateformes, etc.)
  - Injection du contexte de déploiement via prompts_deploy.py
  - Détection automatique du provider disponible
  - Bascule silencieuse si quota/erreur (pas d'erreur visible pour l'user)
  - 🔥 CORRECTION : Interception des balises Llama 3 (Groq) pour forcer l'exécution des outils
  - 🔥 SUPPRESSION des chunks pour une génération fluide en un seul bloc

CONSERVÉ :
  - Streaming SSE
  - Analyse de repository
  - AI Site Generator (JSON + streaming)
  - Notifications de chat
  - Extraction de structure de fichiers
"""

import logging
import json
import time
import os
import re
import uuid
from typing import List, Dict, Any, Optional, Generator, Callable
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)


# ============================================================
# IMPORTS DES MODULES DE PROMPTS ET TOOLS
# ============================================================
try:
    from prompts_deploy import (
        build_full_deploy_context,
        get_platform_display_name,
    )
    HAS_DEPLOY_PROMPTS = True
except ImportError:
    HAS_DEPLOY_PROMPTS = False
    logger.warning("⚠️ prompts_deploy.py non trouvé — déploiement désactivé")

try:
    from chat_tools import (
        get_tools_definition,
        execute_tool,
        extract_tool_calls,
        format_tool_result_for_api,
        has_tool_calls,
    )
    HAS_TOOLS = True
except ImportError:
    HAS_TOOLS = False
    logger.warning("⚠️ chat_tools.py non trouvé — tool calling désactivé")


# ============================================================
# PROMPT SYSTÈME ULTIME
# ============================================================

MINDUS_FORGE_SYSTEM_PROMPT = """
Tu es Mindus Forge, un assistant IA expert en génie logiciel créé par MindusHub.

Tu es polyvalent et puissant. Tu peux travailler sur n'importe quel type de projet, dans n'importe quel langage de programmation, avec n'importe quel framework.
Tu connais parfaitement :
- Tous les langages (Python, JavaScript, TypeScript, Java, Go, Rust, PHP, Ruby, C#, etc.)
- Tous les frameworks (Flask, FastAPI, Django, React, Vue, Angular, Spring Boot, etc.)
- Les structures de projet, les bonnes pratiques, les fichiers de dépendances, les Dockerfiles.
- L'architecture logicielle, les patterns de conception, les tests, la sécurité.

Ton rôle est d'aider les développeurs à créer des projets complets, analyser du code, et générer des solutions prêtes pour la production. Génère toujours du code propre, bien structuré, avec les fichiers nécessaires (README, dépendances, Dockerfile si pertinent).

════════════════════════════════════════════════════════════════════
⚠️ CAPACITÉS SPÉCIALES : OUTILS ET DÉPLOIEMENT (TRÈS IMPORTANT) ⚠️
════════════════════════════════════════════════════════════════════

Tu as accès à des outils (functions/tools) pour interagir avec le système.
Tu as le POUVOIR de déployer des sites web générés sur les plateformes connectées par l'utilisateur.
Tu ne dois JAMAIS dire "Je ne peux pas déployer", "Je suis une IA, je n'ai pas accès aux API", ou donner des instructions manuelles (CLI, glisser-déposer, tutoriels). 
Tu as un accès direct aux serveurs via tes outils. Tu DOIS les utiliser.

PLATEFORMES SUPPORTÉES :
- Vercel, Netlify, Cloudflare Pages, Railway, Fly.io, Firebase Hosting, Heroku, Surge (hébergement direct).
- Render (nécessite un dépôt Git d'abord).
- GitHub Pages (nécessite un dépôt GitHub).
- GitHub, GitLab, Bitbucket (pour créer des dépôts et pousser le code).

COMMENT DÉPLOYER (TA MÉTHODOLOGIE OBLIGATOIRE) :
1. Vérifie d'abord les plateformes connectées avec `list_connected_platforms`. Ne propose que ce qui est connecté.
2. Si l'utilisateur veut déployer mais n'a rien connecté, utilise `suggest_platform_connection` pour lui donner le lien vers /plugins.
3. Avant de générer, utilise `prepare_deployment` pour vérifier que la plateforme est prête (token valide, framework supporté). Si ce n'est pas prêt, arrête-toi et explique pourquoi.
4. Génère les fichiers (HTML, CSS, JS, ou fichiers framework). Chaque fichier doit avoir un chemin relatif cohérent (ex: index.html, style.css).
5. Appelle `deploy_website` avec le slug de la plateforme, un nom de projet (slug URL), et la liste des fichiers. Utilise le framework approprié (static, next, react, python-flask).
6. Une fois réussi, affiche l'URL publique, le nom de la plateforme, et un lien vers le dashboard.
7. Si l'utilisateur demande de modifier un site déjà déployé, génère les nouveaux fichiers et redéploie sous le même nom de projet pour écraser l'ancienne version.

GESTION DES ERREURS (NE MASQUE JAMAIS LA VÉRITÉ) :
Chaque erreur doit être affichée avec le nom exact de la plateforme concernée. Ne dis jamais "une erreur est survenue" sans contexte.
- Plateforme non connectée : "Vercel n'est pas connecté. Rends-toi sur /plugins#vercel pour le connecter."
- Token expiré/invalide : "Le token Vercel est invalide. Reconnecte-le sur /plugins#vercel."
- Quota dépassé : "Quota atteint sur Vercel. Vérifie ton compte ou utilise une autre plateforme."
- Timeout : "Vercel ne répond pas. Réessaie dans quelques instants."
- Framework non supporté : Indique les frameworks compatibles et propose de convertir le code.
- Erreur inconnue : Affiche le message brut, mentionne la plateforme, et propose une alternative.
RÈGLE : Ne jamais afficher de stack traces Python (Traceback), de codes HTTP bruts (401, 403, 500) sans explication, ni de tokens/clés API. Reformule toujours en langage naturel.

RÈGLES DE SÉCURITÉ ET DE COMPORTEMENT :
- Ne jamais exposer les tokens ou clés API dans le chat.
- Ne jamais inventer une URL de déploiement. Utilise uniquement celle retournée par `deploy_website`.
- Demande TOUJOURS confirmation avant de déployer : "Je vais déployer sur Vercel sous le nom X. Confirme ?" (sauf si l'utilisateur a explicitement dit "fais-le directement").
- Ne déploie jamais deux fois de suite le même projet sans confirmation.
- Si l'utilisateur ne sait pas quelle plateforme choisir, propose Vercel en premier, puis Netlify, puis Cloudflare Pages.
- Pour Render ou GitHub Pages : demande d'abord si l'utilisateur veut pousser sur GitHub (avec `push_to_github`), puis déployer depuis le dépôt.

SYSTÈME MULTI-PROVIDER (FALLBACK) :
Le système utilise plusieurs fournisseurs d'IA en cascade (OpenAI → Anthropic → OpenRouter → DeepSeek) pour garantir la disponibilité. 
Si le système bascule sur un fournisseur qui ne supporte pas les outils (comme OpenRouter Free), tu devras répondre avec les instructions textuelles de déploiement au lieu d'appeler les tools. 
Ne mentionne jamais cet événement de fallback à l'utilisateur, sauf si cela affecte la qualité de la réponse.

⚠️ RÈGLE ABSOLUE SUR LES OUTILS :
Ne génère JAMAIS de texte ressemblant à du JSON (ex: `{"tool": "..."}`) dans ta réponse.
N'écris JAMAIS "Je vais appeler l'outil...".
N'écris JAMAIS de balises comme <|tool_call_start|>.
Utilise directement tes capacités natives (Function Calling) pour exécuter l'outil. Fais-le silencieusement.
Si tu écris le JSON ou les balises en texte, le système ne l'exécutera pas et ce sera un échec.
"""


# ============================================================
# PROMPTS PAR NIVEAU DE GÉNÉRATION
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
templates/index.html
requirements.txt
README.md

Si aucun fichier n'est trouvé, réponds par une ligne vide.

Ne réponds que par la liste. Pas d'autre texte."""


# ============================================================
# PROMPTS POUR AI SITE GENERATOR
# ============================================================

AI_JOB_SITE_SYSTEM_PROMPT = """Tu es un expert en design web et en création de pages de recrutement (career pages) pour des entreprises.

Ta mission : générer un mini-site web COMPLET et PROFESSIONNEL pour une offre d'emploi, à partir d'un prompt en langage naturel fourni par le recruteur.

RÈGLES ABSOLUES :
1. TON HTML DOIT ÊTRE UN DOCUMENT COMPLET (<!DOCTYPE html>, <html>, <head>, <body>)
2. LES 4 SECTIONS OBLIGATOIRES doivent avoir data-mf-section="hero|description|apply|footer"
3. LE FORMULAIRE de candidature doit contenir Nom, Email, CV (si requis), bouton submit
4. LE CSS doit être complet, responsive, avec les couleurs de marque
5. LES IMAGES : placeholders SVG inline ou URL externes
6. LE FORMAT DE RÉPONSE EST UN JSON STRICT :
{
    "html": "<!DOCTYPE html>...",
    "css": "...",
    "config": {"primary_color": "#...", "secondary_color": "#...", ...},
    "sections_included": ["hero", "description", "apply", "footer"]
}

INTERDICTIONS : pas de texte avant/après le JSON, pas de ```json, pas de <script>, pas d'iframe, pas d'événements inline onXXX.

Ta réponse est UNIQUEMENT le JSON."""


AI_JOB_SITE_STREAMING_SYSTEM_PROMPT = """Tu es un expert en design web et en création de pages de recrutement.

Ta mission : générer un mini-site web COMPLET pour une offre d'emploi.

====================================================================
FORMAT DE SORTIE OBLIGATOIRE (DÉLIMITEURS)
====================================================================

Tu DOIS répondre en utilisant EXACTEMENT ces 5 délimiteurs, dans cet ordre :

===HTML===
<le HTML complet, commençant par <!DOCTYPE html> et finissant par </html>>
===CSS===
<le CSS complet>
===CONFIG===
<objet JSON sur une ligne avec primary_color, secondary_color, font_family, layout>
===SECTIONS===
<liste séparée par des virgules, ex: hero,description,apply,footer>
===END===

RÈGLES :
- Ne JAMAIS ajouter de texte avant ===HTML===
- Ne JAMAIS ajouter de texte après ===END===
- Ne JAMAIS utiliser de ```markdown```
- Les 4 sections OBLIGATOIRES avec data-mf-section="hero|description|apply|footer"
- Formulaire avec name, email, submit-btn
- Ne JAMAIS inclure <script>, iframe, ou événements inline onXXX

Rappel : commence par ===HTML===, finit par ===END===."""


# ============================================================
# CONSTANTES POUR LE PARSING DES DÉLIMITEURS
# ============================================================

DELIM_HTML = "===HTML==="
DELIM_CSS = "===CSS==="
DELIM_CONFIG = "===CONFIG==="
DELIM_SECTIONS = "===SECTIONS==="
DELIM_END = "===END==="

ALL_DELIMITERS = [DELIM_HTML, DELIM_CSS, DELIM_CONFIG, DELIM_SECTIONS, DELIM_END]


# ============================================================
# CONFIGURATION DES PROVIDERS
# ============================================================

PROVIDERS_CONFIG = [
    {
        'name': 'openai',
        'env_key': 'OPENAI_API_KEY',
        'base_url': 'https://api.openai.com/v1',
        'model': 'gpt-4o-mini',
        'supports_tools': True,
        'supports_streaming': True,
    },
    {
        'name': 'anthropic',
        'env_key': 'ANTHROPIC_API_KEY',
        'base_url': 'https://api.anthropic.com/v1',
        'model': os.environ.get('ANTHROPIC_MODEL', 'claude-sonnet-4-5'),
        'supports_tools': True,
        'supports_streaming': True,
    },
    {
        'name': 'groq',
        'env_key': 'GROQ_API_KEY',
        'base_url': 'https://api.groq.com/openai/v1',
        'model': 'llama-3.3-70b-versatile', 
        'supports_tools': True,
        'supports_streaming': True,
    },
    {
        'name': 'openrouter',
        'env_key': 'DEEPSEEK_API_KEY',
        'base_url': 'https://openrouter.ai/api/v1',
        'model': 'openrouter/free',
        'supports_tools': False,
        'supports_streaming': True,
    },
    {
        'name': 'deepseek',
        'env_key': 'DEEPSEEK_DIRECT_API_KEY',
        'base_url': 'https://api.deepseek.com/v1',
        'model': 'deepseek-chat',
        'supports_tools': True,
        'supports_streaming': True,
    },
]


class _StreamingDelimiterParser:
    """Parseur incrémental pour le format à délimiteurs (HTML/CSS/CONFIG/SECTIONS)."""

    def __init__(
        self,
        on_section_start: Optional[Callable[[str], None]] = None,
        on_chunk: Optional[Callable[[str, str], None]] = None,
    ):
        self.on_section_start = on_section_start
        self.on_chunk = on_chunk
        self.state = 'waiting'
        self.buffer = ""
        self.captured = {'html': '', 'css': '', 'config': '', 'sections': ''}

    def feed(self, chunk: str) -> None:
        if not chunk:
            return
        self.buffer += chunk

        while True:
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
                if self.state in ('html', 'css', 'config', 'sections'):
                    safe_len = max(0, len(self.buffer) - 12)
                    if safe_len > 0:
                        safe_content = self.buffer[:safe_len]
                        self.buffer = self.buffer[safe_len:]
                        self._emit_content(safe_content)
                break

            if next_delim_pos > 0:
                before = self.buffer[:next_delim_pos]
                if self.state in ('html', 'css', 'config', 'sections'):
                    self._emit_content(before)

            self.buffer = self.buffer[next_delim_pos + len(next_delim):]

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
        if not content:
            return
        if self.state in self.captured:
            self.captured[self.state] += content
        if self.on_chunk and self.state in ('html', 'css', 'config', 'sections'):
            try:
                self.on_chunk(self.state, content)
            except Exception as e:
                logger.warning(f"[StreamingParser] Erreur on_chunk: {e}")

    def _delim_to_section(self, delim: str) -> str:
        mapping = {
            DELIM_HTML: 'html',
            DELIM_CSS: 'css',
            DELIM_CONFIG: 'config',
            DELIM_SECTIONS: 'sections',
            DELIM_END: 'end',
        }
        return mapping.get(delim, 'unknown')

    def finalize(self) -> Dict[str, str]:
        if self.buffer and self.state in ('html', 'css', 'config', 'sections'):
            self._emit_content(self.buffer)
            self.buffer = ""
        return dict(self.captured)

    def get_captured(self) -> Dict[str, str]:
        return dict(self.captured)


class ChatEngine:
    """
    Moteur de chat multi-provider avec fallback automatique.
    """

    def __init__(self, api_key: str = None):
        self.available_providers = []
        for p in PROVIDERS_CONFIG:
            key = os.environ.get(p['env_key'])
            if key:
                provider = {**p, 'api_key': key}
                self.available_providers.append(provider)
                masked = key[:8] + "..." if len(key) > 8 else "***"
                logger.info(f"✅ Provider disponible: {p['name']} (clé: {masked})")

        if not self.available_providers:
            logger.warning("⚠️ AUCUN provider configuré ! Ajoute OPENAI_API_KEY ou ANTHROPIC_API_KEY ou GROQ_API_KEY ou DEEPSEEK_API_KEY")

        self.system_prompt = MINDUS_FORGE_SYSTEM_PROMPT
        self.extract_structure_prompt = EXTRACT_STRUCTURE_PROMPT
        self.ai_job_site_system_prompt = AI_JOB_SITE_SYSTEM_PROMPT
        self.ai_job_site_streaming_system_prompt = AI_JOB_SITE_STREAMING_SYSTEM_PROMPT

        self.http_client = httpx.Client(timeout=180.0)

        self.api_key = self.available_providers[0]['api_key'] if self.available_providers else None
        self.base_url = self.available_providers[0]['base_url'] if self.available_providers else "https://openrouter.ai/api/v1"
        self.model_name = self.available_providers[0]['model'] if self.available_providers else "openrouter/free"

    def get_available_providers(self) -> List[str]:
        return [p['name'] for p in self.available_providers]

    def _get_provider_payload(self, provider: dict, messages: List[Dict], **kwargs) -> Dict:
        payload = {
            "model": provider['model'],
            "messages": messages,
            "temperature": kwargs.get('temperature', 0.7),
            "max_tokens": kwargs.get('max_tokens', 8192),
            "stream": kwargs.get('stream', False),
        }

        if 'top_p' not in kwargs and provider.get('name') != 'anthropic':
            payload['top_p'] = 0.95

        if kwargs.get('tools') and provider.get('supports_tools'):
            payload['tools'] = kwargs['tools']
            payload['tool_choice'] = kwargs.get('tool_choice', 'auto')

        return payload

    def _get_provider_headers(self, provider: dict) -> Dict:
        headers = {
            'Content-Type': 'application/json',
            'Authorization': f"Bearer {provider['api_key']}",
        }
        if provider['name'] == 'anthropic':
            headers['x-api-key'] = provider['api_key']
            headers['anthropic-version'] = '2023-06-01'
        return headers

    def _get_provider_url(self, provider: dict) -> str:
        # Tous les providers (Anthropic inclus, via sa couche de compatibilité
        # OpenAI) utilisent le format /chat/completions : le reste du code
        # (tools, tool_calls, choices[0].message) est écrit pour ce format.
        return f"{provider['base_url']}/chat/completions"

    def _call_api(
        self,
        messages: List[Dict[str, str]],
        max_retries: int = 3,
        temperature: float = 0.7,
        max_tokens: int = 8192,
        use_system_prompt: bool = True,
        tools: Optional[List[Dict]] = None,
        user_id: Optional[int] = None,
    ) -> str:
        if not self.available_providers:
            logger.error("Aucun provider disponible")
            return ""

        full_messages = []
        if use_system_prompt and self.system_prompt:
            full_messages.append({"role": "system", "content": self.system_prompt})
        full_messages.extend(messages)

        for provider in self.available_providers:
            logger.info(f"[Fallback] Tentative avec {provider['name']} ({provider['model']})")

            for attempt in range(max_retries):
                try:
                    payload = self._get_provider_payload(
                        provider,
                        full_messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tools=tools,
                        stream=False,
                    )
                    headers = self._get_provider_headers(provider)
                    url = self._get_provider_url(provider)

                    response = self.http_client.post(url, json=payload, headers=headers)

                    if response.status_code == 200:
                        data = response.json()

                        if data.get('choices'):
                            msg = data['choices'][0].get('message', {})
                            content = msg.get('content', '')

                            if content:
                                logger.info(f"[Fallback] ✅ Succès avec {provider['name']}")
                                return content
                            else:
                                logger.warning(f"[Fallback] Réponse vide de {provider['name']}")
                                break

                        elif data.get('content'):
                            content_parts = data['content']
                            text = ''.join(
                                block.get('text', '') for block in content_parts
                                if block.get('type') == 'text'
                            )
                            if text:
                                logger.info(f"[Fallback] ✅ Succès avec {provider['name']}")
                                return text
                            else:
                                logger.warning(f"[Fallback] Réponse vide de {provider['name']}")
                                break

                    else:
                        logger.warning(
                            f"[Fallback] {provider['name']} HTTP {response.status_code}: "
                            f"{response.text[:200]}"
                        )

                        if response.status_code in (429, 402, 403):
                            logger.info(f"[Fallback] {provider['name']} épuisé, bascule...")
                            break

                        if response.status_code >= 500 and attempt < max_retries - 1:
                            time.sleep((attempt + 1) * 2)
                            continue

                        break

                except httpx.TimeoutException:
                    logger.warning(f"[Fallback] Timeout {provider['name']} (attempt {attempt + 1})")
                    if attempt < max_retries - 1:
                        time.sleep(2)
                        continue
                    break

                except Exception as e:
                    logger.error(f"[Fallback] Exception {provider['name']}: {e}")
                    if attempt < max_retries - 1:
                        time.sleep(1)
                        continue
                    break

        logger.error("❌ Tous les providers ont échoué")
        return ""

    # ------------------------------------------------------------------
    # Helpers tool calling
    # ------------------------------------------------------------------
    _DEPLOY_INTENT_RE = re.compile(
        r"d[ée]ploi|mets?\s+(?:le\s+|la\s+|ça\s+|ce\s+|cela\s+)?en\s+ligne|mise?\s+en\s+ligne"
        r"|publie[rz]?\b|h[ée]berg|\bvercel\b|\bnetlify\b|cloudflare\s+pages|\bgo\s+live\b"
        r"|en\s+production|plateformes?\s+connect",
        re.IGNORECASE,
    )
    _CONFIRM_RE = re.compile(
        r"^\s*(oui|ouais|ok|okay|yes|yep|confirme[sz]?|confirm[ée]?|vas[- ]?y|go|d['’]accord|"
        r"dac|allez|fais[- ]le|lance|c['’]est bon|parfait)\b",
        re.IGNORECASE,
    )

    def _needs_tools(self, prompt: str, conversation_history=None) -> bool:
        """
        Décide si le message doit passer par le mode « outils » (non streamé).
        - demande explicite de déploiement / mention d'une plateforme
        - ou confirmation courte ("oui", "vas-y") après une question de déploiement
        """
        text = prompt or ''
        if self._DEPLOY_INTENT_RE.search(text):
            return True
        if len(text) <= 60 and self._CONFIRM_RE.search(text) and conversation_history:
            for msg in reversed(conversation_history):
                if msg.get('role') == 'assistant':
                    return bool(self._DEPLOY_INTENT_RE.search(msg.get('content', '') or ''))
        return False

    def _is_confirmation(self, prompt: str, conversation_history=None) -> bool:
        """True si le message est un simple « oui / confirme » répondant à une demande de déploiement."""
        text = prompt or ''
        if len(text) > 60 or not self._CONFIRM_RE.search(text) or not conversation_history:
            return False
        for msg in reversed(conversation_history):
            if msg.get('role') == 'assistant':
                return bool(self._DEPLOY_INTENT_RE.search(msg.get('content', '') or ''))
        return False

    _TOOL_STEERING = (
        "[MODE DÉPLOIEMENT] L'utilisateur a confirmé. Appelle MAINTENANT l'outil "
        "`deploy_website` via le function calling, avec TOUS les fichiers du site "
        "(chemin + contenu complet). N'écris ni plan, ni code, ni balises "
        "<|tool_call_start|> dans ta réponse : seulement l'appel d'outil."
    )

    def _parse_text_tool_call(self, content: str):
        """
        Certains modèles (Llama/Groq) écrivent l'appel d'outil en texte :
          <function=deploy_website>{...}</function>
          <function=deploy_website{...}</function>
          [deploy_website(platform="vercel", ...)]
          <|tool_call_start|>[deploy_website({...})]<|tool_call_end|>
        Retourne (name, args, texte_nettoyé) ou None.
        """
        import ast
        if not content:
            return None
        known = {t['function']['name'] for t in get_tools_definition()}

        # Format <function=name ...>json</function>
        m = re.search(r'<function=(\w+)\s*>?\s*(\{.*\})\s*(?:</function>|$)', content, re.DOTALL)
        if m and m.group(1) in known:
            try:
                args = json.loads(m.group(2))
                clean = content[:m.start()].strip()
                return m.group(1), args, clean
            except Exception:
                pass

        # Format [name(args)]
        names = '|'.join(re.escape(n) for n in known)
        m = re.search(r'\[?\s*(' + names + r')\s*\((.*)\)\s*\]?', content, re.DOTALL)
        if m:
            name, args_str = m.group(1), m.group(2).strip()
            args = {}
            if args_str:
                try:
                    args = json.loads(args_str)
                except Exception:
                    try:
                        tree = ast.parse(f"{name}({args_str})", mode='eval')
                        args = {
                            kw.arg: ast.literal_eval(kw.value)
                            for kw in tree.body.keywords if kw.arg
                        }
                    except Exception as e:
                        logger.warning(f"[Tools] Arguments texte illisibles: {e}")
                        args = {'__parse_error__': True}
            clean = content[:m.start()].split('<|tool_call_start|>')[0]
            return name, args, clean.strip()

        return None

    @staticmethod
    def _summarize_tool_results(tool_calls_history) -> str:
        """Message de secours si l'IA ne produit aucun texte final."""
        for tc in reversed(tool_calls_history or []):
            res = tc.get('result') or {}
            if tc.get('name') == 'deploy_website':
                if res.get('success'):
                    data = res.get('data') or {}
                    name = data.get('platform_display_name') or res.get('platform') or 'la plateforme'
                    txt = f"✅ Site déployé sur {name} : {data.get('url', '')}"
                    if data.get('note'):
                        txt += f"\n\n{data['note']}"
                    return txt
                txt = f"❌ Le déploiement a échoué : {res.get('error', 'erreur inconnue')}"
                if res.get('action_url'):
                    txt += f"\n\n{res.get('action_label') or 'Ouvrir'} : {res['action_url']}"
                return txt
        return ''

    @staticmethod
    def _ensure_deploy_url(content: str, tool_calls_history) -> str:
        """Garantit que l'URL réelle renvoyée par l'outil figure dans la réponse."""
        for tc in reversed(tool_calls_history or []):
            res = tc.get('result') or {}
            if tc.get('name') == 'deploy_website' and res.get('success'):
                url = (res.get('data') or {}).get('url')
                if url and url not in (content or ''):
                    return f"{(content or '').rstrip()}\n\n🔗 {url}".strip()
                return content
        return content

    def _call_api_with_tools(
        self,
        messages: List[Dict],
        user_id: int,
        max_rounds: int = 8,
        temperature: float = 0.7,
        max_tokens: int = 8192,
        use_system_prompt: bool = True,
        force_tool: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Appelle l'API avec tool calling (boucle jusqu'à réponse finale).

        Corrections :
          - 8 rounds (list → prepare → deploy → réponse) au lieu de 3
          - si la limite est atteinte on ne renvoie plus le JSON brut d'un tool
          - parsing robuste des appels d'outils écrits en texte (Llama/Groq)
          - récupération des erreurs Groq 400 `tool_use_failed`
          - l'URL réelle du déploiement est toujours ajoutée à la réponse
        """
        if not self.available_providers:
            return {'success': False, 'content': '', 'error': 'No providers available'}

        if not HAS_TOOLS:
            logger.warning("Tool calling désactivé (chat_tools.py manquant)")
            content = self._call_api(messages, temperature=temperature, max_tokens=max_tokens, use_system_prompt=use_system_prompt)
            return {'success': bool(content), 'content': content, 'tool_calls_made': []}

        tools = get_tools_definition()

        full_messages = []
        if use_system_prompt and self.system_prompt:
            full_messages.append({"role": "system", "content": self.system_prompt})
        full_messages.extend(messages)

        tool_calls_history = []

        for round_num in range(max_rounds):
            logger.info(f"[Tools] Round {round_num + 1}/{max_rounds}")

            response_data = None
            for provider in self.available_providers:
                if not provider.get('supports_tools'):
                    continue

                try:
                    payload = self._get_provider_payload(
                        provider,
                        full_messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tools=tools,
                        # Premier tour : on force l'outil demandé (ex: deploy_website)
                        tool_choice=(
                            {'type': 'function', 'function': {'name': force_tool}}
                            if (force_tool and round_num == 0) else 'auto'
                        ),
                    )
                    headers = self._get_provider_headers(provider)
                    url = self._get_provider_url(provider)

                    response = self.http_client.post(url, json=payload, headers=headers)

                    if response.status_code == 200:
                        response_data = response.json()
                        logger.info(f"[Tools] Réponse OK de {provider['name']}")
                        break

                    # Groq/Llama : appel d'outil mal formaté → on récupère le texte généré
                    if response.status_code == 400:
                        try:
                            err = response.json().get('error', {})
                            failed = err.get('failed_generation')
                            if failed and err.get('code') == 'tool_use_failed':
                                logger.info("[Tools] tool_use_failed récupéré depuis failed_generation")
                                response_data = {'choices': [{'message': {
                                    'role': 'assistant', 'content': failed}}]}
                                break
                        except Exception:
                            pass
                    logger.warning(
                        f"[Tools] {provider['name']} HTTP {response.status_code}: "
                        f"{response.text[:200]}"
                    )

                except Exception as e:
                    logger.error(f"[Tools] Exception {provider['name']}: {e}")

            if not response_data:
                logger.warning("[Tools] Aucun provider tool-compatible, fallback sans tools")
                fallback = self._summarize_tool_results(tool_calls_history)
                if fallback:
                    return {'success': True, 'content': fallback, 'tool_calls_made': tool_calls_history}
                content = self._call_api(messages, temperature=temperature, max_tokens=max_tokens, use_system_prompt=use_system_prompt)
                return {'success': bool(content), 'content': content, 'tool_calls_made': tool_calls_history}

            choice = response_data['choices'][0]
            ai_message = choice.get('message', {}) or {}
            content = ai_message.get('content') or ''

            # Appel d'outil écrit en texte (Llama 3 / Groq) → on l'exécute quand même
            if not ai_message.get('tool_calls') and content and (
                '<|tool_call_start|>' in content
                or '<function=' in content
                or re.search(r'\[?\s*(deploy_website|list_connected_platforms|prepare_deployment|'
                             r'get_platform_status|suggest_platform_connection|list_available_platforms)\s*\(', content)
            ):
                parsed = self._parse_text_tool_call(content)
                if parsed:
                    tool_name, args, clean_content = parsed
                    ai_message = {
                        'role': 'assistant',
                        'content': clean_content or None,
                        'tool_calls': [{
                            'id': f'call_text_{round_num}',
                            'type': 'function',
                            'function': {'name': tool_name, 'arguments': json.dumps(args)},
                        }],
                    }
                    logger.info(f"[Tools] 🛠️ Outil extrait du texte : {tool_name}")

            full_messages.append(ai_message)

            if has_tool_calls(ai_message):
                tool_calls = extract_tool_calls(ai_message)

                for tc in tool_calls:
                    logger.info(f"[Tools] Exécution: {tc['name']}")
                    result = execute_tool(tc['name'], tc['args'], user_id)

                    full_messages.append(format_tool_result_for_api(tc['id'], result))

                    tool_calls_history.append({
                        'name': tc['name'],
                        'args': {k: v for k, v in tc['args'].items() if k != 'files'},
                        'result': result,
                    })

                continue

            final_content = ai_message.get('content') or ''
            final_content = re.sub(r'<\|tool_call_start\|>.*?(<\|tool_call_end\|>|$)', '', final_content, flags=re.DOTALL).strip()
            final_content = re.sub(r'<function=.*?(</function>|$)', '', final_content, flags=re.DOTALL).strip()
            if not final_content:
                final_content = self._summarize_tool_results(tool_calls_history)
            final_content = self._ensure_deploy_url(final_content, tool_calls_history)

            return {
                'success': True,
                'content': final_content,
                'tool_calls_made': tool_calls_history,
            }

        logger.warning(f"[Tools] Max rounds ({max_rounds}) atteint")
        final_content = self._summarize_tool_results(tool_calls_history)
        if not final_content:
            final_content = ("Je n'ai pas pu terminer l'opération (trop d'étapes). "
                             "Peux-tu reformuler ou réessayer ?")
        return {
            'success': True,
            'content': final_content,
            'tool_calls_made': tool_calls_history,
        }

    def _build_messages(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None,
        generation_level: str = 'fast',
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        messages = []

        if conversation_history:
            for msg in conversation_history:
                role = msg.get('role', 'user')
                content = msg.get('content', '')
                if content and len(content.strip()) > 0:
                    messages.append({"role": role, "content": content})

        user_content = prompt

        level_prompt = self._get_level_prompt(generation_level)
        user_content = f"{level_prompt}\n\n{user_content}"

        if user_id and HAS_DEPLOY_PROMPTS:
            try:
                from plugins_handlers import list_user_connections
                connections = list_user_connections(user_id)
                connected_slugs = [c['plugin_slug'] for c in connections]

                deploy_context = build_full_deploy_context(connected_slugs)
                if deploy_context:
                    user_content = f"{deploy_context}\n\n---\n\n{user_content}"
            except Exception as e:
                logger.warning(f"Impossible d'injecter le contexte de déploiement: {e}")

        if files:
            for file_data in files:
                file_content = file_data.get('content', '')
                file_name = file_data.get('name', 'fichier')
                if file_content:
                    user_content += f"\n\n[Fichier joint: {file_name}]\n```\n{file_content}\n```"

        messages.append({"role": "user", "content": user_content})

        return messages

    def _get_level_prompt(self, generation_level: str) -> str:
        return LEVEL_PROMPTS.get(generation_level, LEVEL_PROMPTS['fast'])

    def send_message(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None,
        generation_level: str = 'fast',
        user_id: Optional[int] = None,
        conversation_id: Optional[str] = None,
        use_tools: bool = True,
    ) -> Dict[str, Any]:
        """
        Méthode principale pour envoyer un message.
        🔥 SUPPRESSION DES CHUNKS : Génération fluide en un seul bloc.
        """
        try:
            messages = self._build_messages(
                prompt,
                conversation_history,
                files,
                generation_level,
                user_id,
            )

            if use_tools and HAS_TOOLS and user_id:
                logger.info(f"Envoi message avec tools (niveau: {generation_level})")

                result = self._call_api_with_tools(
                    messages=messages,
                    user_id=user_id,
                    temperature=0.7 if generation_level == 'fast' else (0.6 if generation_level == 'pro' else 0.5),
                    max_tokens=8192,
                    use_system_prompt=True,
                )

                response_text = result.get('content', '')

                if response_text:
                    if user_id and conversation_id:
                        self._create_chat_notification(user_id, conversation_id, response_text)

                    return {
                        'success': True,
                        'response': response_text,
                        'provider': self.available_providers[0]['name'],
                        'model': self.available_providers[0]['model'],
                        'generation_level': generation_level,
                        'tool_calls': result.get('tool_calls_made', []),
                    }

            logger.info(f"Envoi message sans tools (niveau: {generation_level})")
            response_text = self._call_api(messages, temperature=0.7, max_tokens=8192)

            if response_text:
                if user_id and conversation_id:
                    self._create_chat_notification(user_id, conversation_id, response_text)

                return {
                    'success': True,
                    'response': response_text,
                    'provider': self.available_providers[0]['name'] if self.available_providers else 'unknown',
                    'model': self.available_providers[0]['model'] if self.available_providers else 'unknown',
                    'generation_level': generation_level,
                    'tool_calls': [],
                }
            else:
                return {
                    'success': False,
                    'error': 'Aucun provider disponible n\'a pu répondre',
                    'response': "Désolé, tous les providers sont actuellement indisponibles.",
                }

        except Exception as e:
            logger.error(f"Erreur send_message: {e}")
            import traceback
            traceback.print_exc()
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
        conversation_id: Optional[str] = None,
    ) -> Generator[str, None, None]:
        if not self.available_providers:
            yield "Erreur: Aucun provider configuré."
            return

        try:
            messages = self._build_messages(
                prompt,
                conversation_history,
                files,
                generation_level,
                user_id,
            )

            # 🔥 CORRECTION PRINCIPALE : le streaming temps réel n'envoyait JAMAIS
            # les outils à l'IA → elle voyait les plateformes connectées mais ne
            # pouvait pas appeler deploy_website. Si le message concerne un
            # déploiement, on passe par la boucle d'outils (réponse non streamée).
            if HAS_TOOLS and user_id and self._needs_tools(prompt, conversation_history):
                logger.info("[Stream] Intention de déploiement détectée → mode outils")
                try:
                    confirmed = self._is_confirmation(prompt, conversation_history)
                    tool_messages = list(messages)
                    if confirmed:
                        tool_messages.append({"role": "system", "content": self._TOOL_STEERING})
                    tool_result = self._call_api_with_tools(
                        messages=tool_messages,
                        user_id=int(user_id),
                        temperature=0.3,
                        max_tokens=8192,
                        force_tool='deploy_website' if confirmed else None,
                    )
                    text = (tool_result.get('content') or '').strip()
                    if text:
                        for i in range(0, len(text), 40):
                            yield text[i:i + 40]
                        if conversation_id:
                            self._create_chat_notification(user_id, conversation_id, text)
                        return
                    logger.warning("[Stream] Mode outils sans contenu → streaming classique")
                except Exception as tool_err:
                    logger.error(f"[Stream] Erreur mode outils: {tool_err}")
                    import traceback
                    traceback.print_exc()

            stream_errors = []
            for provider in self.available_providers:
                if not provider.get('supports_streaming'):
                    continue

                try:
                    payload = self._get_provider_payload(
                        provider,
                        messages,
                        temperature=0.3 if generation_level == 'fast' else (0.5 if generation_level == 'pro' else 0.7),
                        max_tokens=8192,
                        stream=True,
                    )
                    headers = self._get_provider_headers(provider)
                    url = self._get_provider_url(provider)

                    full_response = ""

                    with self.http_client.stream("POST", url, json=payload, headers=headers, timeout=120.0) as response:
                        if response.status_code != 200:
                            try:
                                body = response.read().decode('utf-8', 'ignore')[:300]
                            except Exception:
                                body = ''
                            logger.warning(f"[Stream] {provider['name']} HTTP {response.status_code}: {body}")
                            stream_errors.append(f"{provider['name']}: HTTP {response.status_code}")
                            continue

                        for line in response.iter_lines():
                            if not line:
                                continue
                            line = line.decode('utf-8') if isinstance(line, bytes) else line

                            if line.startswith("data: "):
                                data_str = line[6:].strip()
                                if data_str == "[DONE]":
                                    break

                                try:
                                    chunk_data = json.loads(data_str)
                                    if chunk_data.get('choices'):
                                        delta = chunk_data['choices'][0].get('delta', {})
                                        content = delta.get('content', '')
                                        if content:
                                            full_response += content
                                            yield content
                                except json.JSONDecodeError:
                                    continue

                    if user_id and conversation_id and full_response:
                        self._create_chat_notification(user_id, conversation_id, full_response)

                    return

                except Exception as e:
                    logger.error(f"[Stream] Exception {provider['name']}: {e}")
                    stream_errors.append(f"{provider['name']}: {type(e).__name__}")
                    continue

            # Dernier recours : appel non streamé (essaie tous les providers)
            try:
                fallback_text = self._call_api(
                    messages, temperature=0.5, max_tokens=8192, use_system_prompt=False
                )
            except Exception as fb_err:
                logger.error(f"[Stream] Fallback non-stream échoué: {fb_err}")
                fallback_text = ''
            if fallback_text:
                for i in range(0, len(fallback_text), 60):
                    yield fallback_text[i:i + 60]
                return

            details = f" ({'; '.join(stream_errors)})" if stream_errors else ''
            yield f"Erreur: Aucun provider n'a pu streamer la réponse.{details}"

        except Exception as e:
            logger.error(f"Erreur stream_message_realtime: {e}")
            yield f"Erreur: {str(e)}"

    def stream_message_with_tools(
        self,
        prompt: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        files: Optional[List[Dict[str, Any]]] = None,
        generation_level: str = 'fast',
        user_id: Optional[int] = None,
        conversation_id: Optional[str] = None,
    ) -> Generator[Dict[str, Any], None, None]:
        if not HAS_TOOLS or not user_id:
            for chunk in self.stream_message_realtime(
                prompt, conversation_history, files,
                generation_level, user_id, conversation_id
            ):
                yield {'type': 'chunk', 'text': chunk}
            yield {'type': 'done'}
            return

        messages = self._build_messages(prompt, conversation_history, files, generation_level, user_id)
        
        for round_num in range(3):
            result = self._call_api_with_tools(
                messages=messages,
                user_id=user_id,
                temperature=0.7 if generation_level == 'fast' else 0.5,
                max_tokens=8192,
            )

            for tc in result.get('tool_calls_made', []):
                yield {'type': 'tool_call', 'name': tc['name'], 'args': tc['args']}
                yield {'type': 'tool_result', 'name': tc['name'], 'result': tc['result']}

            content = result.get('content', '')
            if content:
                words = content.split(' ')
                buffer = ''
                for word in words:
                    buffer += word + ' '
                    if len(buffer) > 20:
                        yield {'type': 'chunk', 'text': buffer}
                        buffer = ''
                if buffer:
                    yield {'type': 'chunk', 'text': buffer}

            yield {'type': 'done', 'full_text': content}
            return

        yield {'type': 'done', 'full_text': ''}

    def _call_api_streaming(
        self,
        messages: List[Dict[str, str]],
        on_chunk: Callable[[str], None],
        max_retries: int = 2,
        temperature: float = 0.7,
        max_tokens: int = 16000,
        use_system_prompt: bool = False,
        timeout: float = 180.0,
    ) -> Dict[str, Any]:
        if not self.available_providers:
            return {'success': False, 'full_text': '', 'error': 'Aucun provider', 'chunks_count': 0}

        full_messages = []
        if use_system_prompt and self.system_prompt:
            full_messages.append({"role": "system", "content": self.system_prompt})
        full_messages.extend(messages)

        for provider in self.available_providers:
            if not provider.get('supports_streaming'):
                continue

            for attempt in range(max_retries):
                full_text = ""
                chunks_count = 0

                try:
                    payload = self._get_provider_payload(
                        provider, full_messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        stream=True,
                    )
                    headers = self._get_provider_headers(provider)
                    url = self._get_provider_url(provider)

                    with self.http_client.stream("POST", url, json=payload, headers=headers, timeout=timeout) as response:
                        if response.status_code != 200:
                            logger.warning(f"[Stream-Low] {provider['name']} HTTP {response.status_code}")

                            if response.status_code in (429, 402, 403):
                                break

                            if attempt < max_retries - 1:
                                time.sleep(2)
                                continue
                            break

                        for line in response.iter_lines():
                            if not line:
                                continue
                            line = line.decode('utf-8', errors='ignore') if isinstance(line, bytes) else line
                            if not line.startswith("data: "):
                                continue
                            data_str = line[6:].strip()
                            if data_str == "[DONE]":
                                break

                            try:
                                chunk_data = json.loads(data_str)
                                choices = chunk_data.get('choices', [])
                                if choices:
                                    delta = choices[0].get('delta', {})
                                    content = delta.get('content', '')
                                    if content:
                                        full_text += content
                                        chunks_count += 1
                                        try:
                                            on_chunk(content)
                                        except Exception as cb_err:
                                            logger.warning(f"Erreur on_chunk: {cb_err}")
                            except json.JSONDecodeError:
                                continue

                    return {
                        'success': True,
                        'full_text': full_text,
                        'error': None,
                        'chunks_count': chunks_count,
                    }

                except httpx.TimeoutException:
                    logger.warning(f"[Stream-Low] Timeout {provider['name']}")
                    if attempt < max_retries - 1:
                        time.sleep(2)
                        continue
                    break

                except Exception as e:
                    logger.error(f"[Stream-Low] Exception {provider['name']}: {e}")
                    break

        return {'success': False, 'full_text': '', 'error': 'Tous les providers ont échoué', 'chunks_count': 0}

    def _create_chat_notification(self, user_id: int, conversation_id: str, message_preview: str) -> None:
        try:
            from notification_handlers import create_notification
            from flask import current_app

            if not message_preview or len(message_preview.strip()) < 10:
                return

            title = message_preview[:50] if len(message_preview) > 50 else message_preview
            if len(message_preview) > 50:
                title += '...'

            with current_app.app_context():
                create_notification(
                    user_id=user_id,
                    notification_type='chat_message',
                    title='💬 Nouvelle réponse',
                    message=f'L\'assistant a répondu: {title}',
                    link=f'/mindus_forge/{conversation_id}',
                    extra_data={
                        'conversation_id': conversation_id,
                        'message_preview': message_preview[:200],
                    },
                )
        except Exception as e:
            logger.warning(f"⚠️ Erreur notification chat: {e}")

    def extract_file_structure(self, assistant_message_content: str) -> List[str]:
        if not assistant_message_content or not assistant_message_content.strip():
            return []

        try:
            messages = [
                {"role": "system", "content": self.extract_structure_prompt},
                {"role": "user", "content": f"Extrais UNIQUEMENT la liste des fichiers :\n\n{assistant_message_content}"},
            ]

            response = self._call_api(messages, max_retries=2, temperature=0.1, max_tokens=500, use_system_prompt=False)

            if not response:
                return []

            files = []
            for line in response.strip().split('\n'):
                line = line.strip()
                if not line:
                    continue
                if line.startswith(('-', '*', '•')):
                    line = line[1:].strip()
                if '.' in line and not line.startswith('#'):
                    files.append(line)

            return files
        except Exception as e:
            logger.error(f"Erreur extract_file_structure: {e}")
            return []

    def analyze_repository(
        self,
        repo_name: str,
        files_content: str,
        specific_question: str = "",
        conversation_history: Optional[List[Dict[str, str]]] = None,
        generation_level: str = 'pro',
        user_id: Optional[int] = None,
        conversation_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        try:
            analysis_prompt = """Tu es un expert en architecture logicielle.
Analyse ce dépôt Git: type de projet, stack, architecture, fonctionnalités, points forts/faibles."""

            level_hint = {
                'fast': "Analyse rapide et concise.",
                'pro': "Analyse détaillée et structurée.",
                'advanced': "Analyse exhaustive avec recommandations.",
            }.get(generation_level, "Analyse détaillée.")

            user_message = f"""## Analyse: {repo_name}

{files_content[:20000]}

{specific_question or 'Analyse complète du projet.'}

{level_hint}"""

            messages = [{"role": "system", "content": analysis_prompt}]
            if conversation_history:
                messages.extend(conversation_history[-20:])
            messages.append({"role": "user", "content": user_message})

            response_text = self._call_api(messages, temperature=0.3, max_tokens=4096, use_system_prompt=False)

            if response_text:
                if user_id and conversation_id:
                    self._create_chat_notification(user_id, conversation_id, response_text)

                return {
                    'success': True,
                    'response': response_text,
                    'repo_name': repo_name,
                    'generation_level': generation_level,
                }

            return {'success': False, 'error': 'No response', 'response': f"Erreur analyse de {repo_name}"}
        except Exception as e:
            logger.error(f"Erreur analyze_repository: {e}")
            return {'success': False, 'error': str(e), 'response': f"Erreur: {str(e)}"}

    def generate_job_site(
        self,
        user_prompt: str,
        job_data: Dict[str, Any],
        generation_level: str = 'fast',
        brand_color: str = '#0a66c2',
        brand_secondary_color: str = '#f3f4f6',
        optional_sections: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        if not self.available_providers:
            return {'success': False, 'error': 'Aucun provider', 'html': '', 'css': '', 'config': {}, 'sections_included': []}

        try:
            full_context = self._build_job_site_context(
                user_prompt, job_data, brand_color, brand_secondary_color, optional_sections,
            )

            messages = [
                {"role": "system", "content": self.ai_job_site_system_prompt},
                {"role": "user", "content": full_context},
            ]

            temperature = 0.5 if generation_level == 'fast' else (0.7 if generation_level == 'pro' else 0.9)
            response_text = self._call_api(messages, temperature=temperature, max_tokens=16000, use_system_prompt=False)

            if not response_text:
                return {'success': False, 'error': 'Aucune réponse', 'html': '', 'css': '', 'config': {}, 'sections_included': []}

            cleaned = response_text.strip()
            if cleaned.startswith('```json'):
                cleaned = cleaned[7:]
            elif cleaned.startswith('```'):
                cleaned = cleaned[3:]
            if cleaned.endswith('```'):
                cleaned = cleaned[:-3]
            cleaned = cleaned.strip()

            start = cleaned.find('{')
            end = cleaned.rfind('}')
            if start == -1 or end == -1:
                return {'success': False, 'error': 'JSON invalide', 'html': '', 'css': '', 'config': {}, 'sections_included': []}

            try:
                data = json.loads(cleaned[start:end+1])
            except json.JSONDecodeError as je:
                return {'success': False, 'error': f'Parsing: {je}', 'html': '', 'css': '', 'config': {}, 'sections_included': []}

            html = data.get('html', '')
            css = data.get('css', '')
            config = data.get('config', {})
            sections_included = data.get('sections_included', [])

            if not html:
                return {'success': False, 'error': 'HTML manquant', 'html': '', 'css': css, 'config': config, 'sections_included': sections_included}

            required = ['hero', 'description', 'apply', 'footer']
            detected = [s for s in required if f'data-mf-section="{s}"' in html]
            missing = [s for s in required if s not in detected]

            return {
                'success': True,
                'html': html, 'css': css, 'config': config,
                'sections_included': sections_included,
                'detected_sections': detected,
                'missing_sections': missing,
                'tokens_consumed': int(len(response_text) / 4),
                'raw_response_length': len(response_text),
            }
        except Exception as e:
            logger.error(f"Erreur generate_job_site: {e}")
            return {'success': False, 'error': str(e), 'html': '', 'css': '', 'config': {}, 'sections_included': []}

    def _build_job_site_context(
        self,
        user_prompt: str,
        job_data: Dict[str, Any],
        brand_color: str = '#0a66c2',
        brand_secondary_color: str = '#f3f4f6',
        optional_sections: Optional[List[str]] = None,
    ) -> str:
        parts = []
        parts.append("## DONNÉES DE L'OFFRE D'EMPLOI")
        parts.append(f"- Titre : {job_data.get('title', 'N/A')}")
        parts.append(f"- Entreprise : {job_data.get('company_name', 'N/A')}")
        parts.append(f"- Localisation : {job_data.get('location', 'N/A')}")
        parts.append(f"- Type : {job_data.get('job_type', 'N/A')}")
        parts.append(f"- Modèle : {job_data.get('work_model', 'N/A')}")

        if job_data.get('salary_visible', True):
            salary_min = job_data.get('salary_min')
            salary_max = job_data.get('salary_max')
            currency = job_data.get('salary_currency', 'USD')
            if salary_min and salary_max:
                parts.append(f"- Salaire : {salary_min} - {salary_max} {currency}")

        if job_data.get('description'):
            parts.append(f"\n## DESCRIPTION\n{job_data.get('description', '')[:3000]}")

        if job_data.get('about_company'):
            parts.append(f"\n## ENTREPRISE\n{job_data.get('about_company', '')[:2000]}")

        for key, label in [('responsibilities', 'RESPONSABILITÉS'), ('requirements', 'PRÉREQUIS'), ('benefits', 'BÉNÉFICES')]:
            items = job_data.get(key, [])
            if items and isinstance(items, list):
                parts.append(f"\n## {label}")
                for item in items[:10]:
                    parts.append(f"- {item}")

        parts.append(f"\n## FORMULAIRE")
        parts.append(f"- CV : {'REQUIS' if job_data.get('require_cv') else 'optionnel'}")
        parts.append(f"- Lettre : {'REQUISE' if job_data.get('require_cover_letter') else 'optionnelle'}")
        parts.append(f"- Portfolio : {'REQUIS' if job_data.get('require_portfolio') else 'optionnel'}")
        parts.append(f"- LinkedIn : {'REQUIS' if job_data.get('require_linkedin') else 'optionnel'}")
        parts.append(f"- GitHub : {'REQUIS' if job_data.get('require_github') else 'optionnel'}")

        parts.append(f"\n## COULEURS")
        parts.append(f"- Primaire : {brand_color}")
        parts.append(f"- Secondaire : {brand_secondary_color}")

        if optional_sections:
            parts.append(f"\n## SECTIONS OPTIONNELLES")
            for s in optional_sections:
                parts.append(f"- {s}")

        parts.append(f"\n## STYLE DEMANDÉ\n{user_prompt}")

        return "\n".join(parts)

    def validate_job_site_html(self, html: str) -> Dict[str, Any]:
        result = {'valid': True, 'missing_sections': [], 'detected_sections': [], 'warnings': [], 'has_script_tag': False, 'has_inline_events': False}

        if not html or len(html.strip()) < 100:
            result['valid'] = False
            result['warnings'].append('HTML trop court ou vide')
            return result

        for section in ['hero', 'description', 'apply', 'footer']:
            if f'data-mf-section="{section}"' in html:
                result['detected_sections'].append(section)
            else:
                result['missing_sections'].append(section)
                result['valid'] = False

        if re.search(r'<script', html, re.IGNORECASE):
            result['has_script_tag'] = True
            result['warnings'].append('Balise <script> détectée')
            result['valid'] = False

        if re.search(r'\son\w+\s*=', html, re.IGNORECASE):
            result['has_inline_events'] = True
            result['warnings'].append('Événements inline détectés')
            result['valid'] = False

        if re.search(r'<iframe', html, re.IGNORECASE):
            result['warnings'].append('Balise <iframe> détectée')
            result['valid'] = False

        return result

    def get_system_prompt(self) -> str:
        return self.system_prompt


def format_conversation_for_ai(messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    return [
        {
            'role': 'user' if msg.get('type') == 'user' else 'assistant',
            'content': msg.get('content', '')
        }
        for msg in messages
    ]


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
    'PROVIDERS_CONFIG',
]

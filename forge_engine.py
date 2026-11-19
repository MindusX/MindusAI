"""
Moteur de forge pour la génération et le push de code IA vers les plateformes Git.
Version robuste, optimisée pour le traitement en RAM (Zero-Storage).
CORRECTION MAJEURE: Utilisation de la table user_personal_tokens pour les PAT.
AVEC DÉDUCTION DES CRÉDITS À CHAQUE GÉNÉRATION.
CORRECTION GITLAB: Gestion correcte de la création de dépôt + push en deux étapes.
AVEC SUPPORT MULTI-PROVIDERS POUR LA GÉNÉRATION DE CODE.
AVEC RESPECT STRICT DES NOMS DE FICHIERS DONNÉS PAR L'IA.
AVEC SUPPORT DU NIVEAU DE GÉNÉRATION (Fast / Pro / Advanced)
AVEC SYSTÈME DE NOTIFICATIONS POUR LES TÂCHES FORGE
AVEC VÉRIFICATION DE SÉCURITÉ POUR LES NIVEAUX DE GÉNÉRATION
VERSION CORRIGÉE : Ajout du contexte d'application pour les notifications.

FIABILITÉ DES SITES GÉNÉRÉS (novembre 2026) :
  - réponse de l'IA par blocs <<<FILE: chemin>>> (plus de JSON à échapper ; un fichier coupé n'emporte pas les autres)
  - chemins nettoyés (« ./style.css », « /script.js »...) et liens cassés réparés SANS IA (forge_autofix.py)
  - tests + corrections par l'IA (forge_verifier.py), puis UN second essai complet avec un autre modèle
  - GitLab et Bitbucket : un seul commit par push (git_providers.py)
  - hébergeurs : Render, Vercel, Netlify, Cloudflare Pages (hosting_providers.py)
"""

import os
import json
import logging
import requests
import re
import time
import base64
import secrets
from typing import Dict, List, Optional, Any
from urllib.parse import quote
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)

# ============================================================
# PROMPT SYSTÈME DE BASE - IDENTITÉ UNIQUEMENT (À CONSERVER)
# ============================================================

# Limites de l'appel IA pour la génération de projets (un site complet dépasse largement 4096 tokens)
FORGE_MAX_TOKENS = 32000          # demandé à chaque appel (plafonné par le modèle ; la suite est obtenue par continuation)
FORGE_TIMEOUT = 300
FORGE_MAX_CONTINUATIONS = 8       # une réponse coupée par la limite de sortie est poursuivie automatiquement
FORGE_TOTAL_BUDGET = 900          # durée maximale (secondes) pour UNE génération complète (projets généraux, éditions)
FORGE_FIRST_TOKEN_S = 120         # le modèle doit commencer à écrire dans ce délai, sinon on passe au suivant
FORGE_STALL_S = 60                # en cours d'écriture : aucun texte pendant ce délai = modèle bloqué
FORGE_MAX_MODELS = 6              # nombre maximal de modèles essayés pour une même demande

# --- Sites web statiques (page « Deploy a website ») : un site simple doit sortir en quelques dizaines de secondes ---
_TPM_LIMITS: dict = {}          # modèle -> limite de jetons par requête, apprise au premier refus 413
FORGE_MAX_TOKENS_SITE = 20000
FORGE_SITE_BUDGET = 420           # 7 minutes maximum par génération, tous modèles confondus
FORGE_SITE_CALL_TIMEOUT = 200
FORGE_SITE_FIRST_TOKEN_S = 60
FORGE_SITE_STALL_S = 35
FORGE_SITE_MAX_MODELS = 4
# IndpnsAI (Space Hugging Face, CPU) : plus lent -> délais élargis uniquement pour ce modèle
FORGE_INDPNS_FIRST_TOKEN_S = 240   # lecture d'un long prompt sur 2 CPU
FORGE_INDPNS_STALL_S = 240         # = délai de lecture réseau : doit couvrir la lecture du prompt
FORGE_INDPNS_CALL_TIMEOUT = 900
FORGE_INDPNS_FIRST = True         # True = IndpnsAI essayé en premier pour la génération de sites (False = en dernier)
FORGE_INDPNS_BUDGET = 900          # 15 min accordées quand on arrive à IndpnsAI
# Modèles rapides d'abord (les modèles « réfléchis » comme Gemini 2.5 Pro sont lents et inutiles pour un site).
SITE_MODEL_PREFERENCE = [
    'gemini-2.5-flash', 'gpt-4.1-mini', 'claude-haiku-4.5', 'gpt-4o-mini',
    'gpt-4.1', 'gpt-4o', 'claude-sonnet-4.5',
    'groq-gpt-oss-120b', 'groq-gpt-oss-20b', 'groq-qwen3.6-27b', 'free-gemini-2.5-flash-lite',
]

CONTINUE_PROMPT = (
    "Ta réponse a été coupée par la limite de longueur. Continue EXACTEMENT à partir du dernier "
    "caractère que tu as écrit. Ne répète rien, n'ajoute aucune introduction, aucune explication "
    "et aucune balise de code : écris uniquement la suite, jusqu'à la fin complète de la réponse."
)


# ============================================================
# PROMPTS ET NIVEAUX (restaurés : ces définitions avaient disparu du fichier -> NameError, tâches bloquées)
# ============================================================
FORGE_SYSTEM_PROMPT = """
Tu es Abel , le moteur de génération de code de MindusHub.

Tu es polyvalent et puissant. Tu peux travailler sur n'importe quel type de projet, dans n'importe quel langage de programmation, avec n'importe quel framework.

Tu connais parfaitement :
- Tous les langages de programmation (Python, JavaScript, TypeScript, Java, Go, Rust, PHP, Ruby, C#, etc.)
- Tous les frameworks (Flask, FastAPI, Django, React, Vue, Angular, Spring Boot, etc.)
- Les structures de projet, les bonnes pratiques, les fichiers de dépendances, les Dockerfiles
- L'architecture logicielle, les patterns de conception, les tests, la sécurité

Tu génères des projets complets prêts pour la production.

RÈGLES DE NOMMAGE DES FICHIERS (A RESPECTER STRICTEMENT) :
1. Tu DOIS generer des noms de fichiers COHERENTS avec leur contenu
2. Les imports entre fichiers doivent etre COHERENTS avec les noms choisis
3. Structure de projet recommandee selon le type d'application
4. Extensions correctes selon le langage

FORMAT DE REPONSE JSON OBLIGATOIRE (sans texte avant ou apres) :
{
  "project_name": "nom-du-projet",
  "description": "Description courte du projet",
  "files": [
    {"path": "routes/user_routes.py", "content": "..."},
    {"path": "models/user_model.py", "content": "..."},
    {"path": "README.md", "content": "..."}
  ]
}
INTERDICTIONS FORMELLES :
- Ne JAMAIS utiliser des noms comme file_1.py, script_2.js, temp.html, test.txt
- Ne JAMAIS mettre de balises json autour de ta reponse
- Ne JAMAIS couper un fichier au milieu
- Ne JAMAIS generer des chemins avec des espaces ou des caracteres speciaux

RAPPEL CRUCIAL : Tu es responsable du nommage. Les noms que tu donnes seront utilises TELS QUELS. Un mauvais nommage cassera les imports entre fichiers.

Genere la reponse directement au format JSON. Pas de texte explicatif avant ou apres.
"""


# Prompt système des SITES STATIQUES : réponse par blocs de fichiers (jamais de JSON : rien à échapper, rien à casser).
FORGE_SITE_SYSTEM_PROMPT = """Tu es Abel, le moteur de génération de sites web de MindusHub. Tu écris des sites statiques complets, soignés et PROFESSIONNELS (HTML, CSS, JavaScript), prêts à être mis en ligne tels quels.

FORMAT DE RÉPONSE OBLIGATOIRE — pas de JSON, pas de ```, aucun texte en dehors des balises :

<<<PROJECT: nom-court-en-minuscules-avec-tirets>>>
<<<FILE: index.html>>>
...contenu complet du fichier, brut...
<<<END FILE>>>
<<<FILE: style.css>>>
...contenu complet...
<<<END FILE>>>
<<<FILE: script.js>>>
...contenu complet...
<<<END FILE>>>

RÈGLES ABSOLUES
1. Un bloc <<<FILE: chemin>>> ... <<<END FILE>>> par fichier, contenu COMPLET et brut (jamais de « ... », jamais d'extrait, jamais entouré de ```).
2. Le chemin est écrit sans « ./ » ni « / » au début, en minuscules, sans espace. Il est IDENTIQUE au chemin utilisé dans le lien <link href>, <script src>, <a href> ou <img src> qui appelle ce fichier.
3. TOUT fichier appelé par une page doit être écrit dans ta réponse. Si tu n'as pas la place d'écrire un fichier séparé, intègre son contenu dans index.html (<style>, <script>) et ne mets aucun lien vers lui.
4. Écris index.html en premier, puis style.css, puis script.js, puis les autres pages.
5. Termine TOUJOURS chaque fichier par <<<END FILE>>> : sans cette balise le fichier est considéré comme coupé.
6. Aucun nom générique (file_1.js, temp.html, test.txt). Les noms décrivent le contenu.
7. IMAGES : au moins 5 images <img> dans le site, EN LIGNE, UNIQUEMENT depuis https://loremflickr.com/LARGEUR/HAUTEUR/mot1,mot2?lock=N (mots-clés ANGLAIS du sujet de l'image, N différent à chaque image ; ex. https://loremflickr.com/800/600/seafood,dish?lock=2). Les images doivent correspondre au sujet du site. N'écris JAMAIS de fichier .jpg/.png/.webp et n'invente JAMAIS une autre adresse. Chaque <img> a alt, width, height ; elle est dans un conteneur à proportions fixes (object-fit:cover) et ne déborde jamais. Icônes : UNIQUEMENT <i class="bi bi-NOM"></i> (Bootstrap Icons, chargé en ligne par le système) — jamais d'emoji comme icône.
8. KIT FOURNI : le système ajoute lui-même kit.css et kit.js (base pro : boutons, cartes, grilles, en-tête, burger, héros, pied de page, formulaires). N'écris PAS ces deux fichiers, n'écris PAS de <link>/<script> pour eux, et utilise leurs classes (voir le mémo dans la demande). Ton style.css reste court : :root (couleurs/polices de la marque) + retouches. N'écris PAS de JavaScript pour le menu burger.
9. Reste compact : CSS court avec variables, pas de répétition, pour que chaque fichier soit terminé.
10. NOMBRE DE PAGES : index.html est TOUJOURS écrit ; si la demande décrit un site, une plateforme, un restaurant, une entreprise... écris en plus 3 à 6 pages .html à la racine (même en-tête/menu et même pied de page partout, style.css et script.js partagés, 12 fichiers maximum) ; une seule page si on te demande une landing page.
11. TU ÉCRIS TOUJOURS UN SITE 100 % STATIQUE : jamais de Python, Flask, Node, PHP, requirements.txt, package.json, base de données ni appel à un serveur qui n'existe pas. index.html À LA RACINE est OBLIGATOIRE (jamais dans un dossier, jamais sous un autre nom). Même pour une « plateforme » : un site multi-sections (ou multi-pages liées entre elles) en HTML/CSS/JS.
12. QUALITÉ PRO : chaque page a AU MINIMUM 6 sections dans <main> (héros + 5 sections au contenu réel : à propos, services/cartes, chiffres ou étapes, témoignages ou galerie, appel à l'action...). Textes concrets, jamais de lorem ipsum, titres expressifs, couleurs de marque adaptées au sujet.
13. Si la demande contient des fonctions dynamiques (comptes, connexion, tableau de bord, progression, quiz, cours, panier, paiement, formulaire...), SIMULE-les entièrement dans le navigateur : localStorage pour les comptes de démonstration, la progression et les scores, données d'exemple écrites dans le JavaScript, quiz et exercices interactifs en JS. Pour un paiement ou un contact : boutons / liens de démonstration ou lien mailto:. Le site doit être riche et fonctionnel dès l'ouverture.
"""


# ============================================================
# PROMPTS SPÉCIFIQUES PAR NIVEAU (À MODIFIER ICI SI BESOIN)
# ============================================================

FORGE_LEVEL_PROMPTS = {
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

# ============================================================
# NIVEAUX AUTORISÉS (SÉCURITÉ)
# ============================================================

ALLOWED_LEVELS = ['fast', 'pro', 'advanced']
DEFAULT_LEVEL = 'fast'


def _has_required(text: str, require) -> bool:
    """`require` : None, un texte, ou une liste de textes (un seul suffit)."""
    if not require:
        return True
    if isinstance(require, str):
        return require in text
    return any(r in text for r in require)


def _join_continuation(prev: str, cont: str) -> str:
    """Recolle la suite. Le modèle a pour consigne de ne rien répéter ; s'il répète quand même la fin
    de ce qu'il avait écrit (au moins 60 caractères identiques), on retire ce doublon.
    Prudence : on préfère garder un petit doublon plutôt que supprimer du contenu réel."""
    max_k = min(400, len(prev), len(cont))
    for k in range(max_k, 59, -1):
        if prev.endswith(cont[:k]) and len(set(cont[:k])) > 8:
            return prev + cont[k:]
    return prev + cont


# Noms envoyés par le chat / la page « Deploy a website » quand l'utilisateur n'en a pas choisi :
# le moteur les remplace par le nom du projet donné par l'IA (voir ForgeEngine._resolve_repo_name).
GENERIC_REPO_NAMES = {'', 'temp', 'tmp', 'test', 'project', 'mindus_project', 'mindus-project'}


class _AlreadyHosted(Exception):
    """Le site de cette tâche existe déjà (reprise après interruption) : rien à recréer."""


class _HttpError(Exception):
    """Réponse HTTP d'erreur d'un fournisseur d'IA."""
    def __init__(self, code: int, body: str = ''):
        super().__init__(f'HTTP {code}')
        self.code, self.body = code, body


class _StreamError(Exception):
    """Modèle bloqué ou connexion coupée ; `partial` = texte déjà reçu."""
    def __init__(self, msg: str, partial: str = ''):
        super().__init__(msg)
        self.msg, self.partial = msg, partial


class ForgeEngine:
    
    def __init__(self, api_key: str = None):
        """
        Initialise le moteur de forge.
        La clé API n'est plus utilisée directement - elle est récupérée depuis la base.
        """
        self.api_key = api_key  # Conservé pour compatibilité, non utilisé
        self.http_client = httpx.Client(timeout=120.0)
        
        # Token PAT global (admin uniquement - utilisé en dernier recours)
        self.global_pat_token = os.environ.get('GITHUB_PAT_TOKEN', None)
        
        logger.info("ForgeEngine initialise avec support multi-providers")
        if self.global_pat_token:
            masked_token = self.global_pat_token[:10] + "..." if len(self.global_pat_token) > 10 else "***"
            logger.info(f"📦 Token GitHub PAT global charge (admin only): {masked_token}")
        else:
            logger.info("ℹ️ Aucun token PAT global - les utilisateurs utiliseront leur PAT ou OAuth")
    
    def _validate_level(self, generation_level: str) -> str:
        """
        Valide le niveau de génération et retourne un niveau valide.
        Si le niveau est invalide, retourne 'fast' par défaut.
        
        Args:
            generation_level: Niveau de génération à valider
        
        Returns:
            Niveau valide ('fast', 'pro', ou 'advanced')
        """
        if generation_level in ALLOWED_LEVELS:
            return generation_level
        
        logger.warning(f"⚠️ Niveau de génération invalide: '{generation_level}', rabaissé à '{DEFAULT_LEVEL}'")
        return DEFAULT_LEVEL
    
    def _get_level_instructions(self, generation_level: str) -> str:
        """
        Retourne les instructions spécifiques au niveau de génération.
        Valide d'abord le niveau pour éviter les injections.
        
        Args:
            generation_level: Niveau de génération
        
        Returns:
            Instructions pour le niveau
        """
        validated_level = self._validate_level(generation_level)
        
        if validated_level in FORGE_LEVEL_PROMPTS:
            return FORGE_LEVEL_PROMPTS[validated_level]
        
        return FORGE_LEVEL_PROMPTS['fast']  # Par défaut: fast
    
    # ------------------------------------------------------------------
    # APPEL IA : streaming + détection de blocage + enchaînement de modèles
    # ------------------------------------------------------------------
    @staticmethod
    def _order_for_sites(chain: list, requested_id: Optional[str]) -> list:
        """Sites statiques : modèle explicitement choisi d'abord, puis les modèles RAPIDES, puis le reste."""
        by_id = {m['id']: m for m in chain}
        ordered = []
        # IndpnsAI (notre modèle, gratuit, toujours accessible) passe en premier quand il est disponible
        if FORGE_INDPNS_FIRST and 'indpnsai' in by_id:
            ordered.append(by_id['indpnsai'])
        if requested_id and requested_id != 'auto' and requested_id in by_id and by_id[requested_id] not in ordered:
            ordered.append(by_id[requested_id])
        for mid in SITE_MODEL_PREFERENCE:
            if mid in by_id and by_id[mid] not in ordered:
                ordered.append(by_id[mid])
        ordered += [m for m in chain if m not in ordered]
        return ordered

    @staticmethod
    def _json_complete(text: str) -> bool:
        t = (text or '').strip()
        i, j = t.find('{'), t.rfind('}')
        if i < 0 or j <= i:
            return False
        try:
            json.loads(re.sub(r'```(?:json)?', '', t[i:j + 1]))
            return True
        except ValueError:
            return False

    @classmethod
    def _response_complete(cls, text: str) -> bool:
        """Réponse entière : JSON valide, ou blocs <<<FILE>>> tous refermés."""
        t = (text or '').strip()
        if '<<<FILE:' in t:
            return t.count('<<<FILE:') == t.count('<<<END FILE>>>') and t.count('<<<END FILE>>>') > 0
        return cls._json_complete(t)

    @staticmethod
    def _track_cost(cfg: dict, payload: dict, text: str) -> None:
        """Enregistre le coût estimé de CET appel IA (ai_cost). Ne lève jamais d'exception."""
        try:
            import ai_cost
            chars = sum(len(str(m.get('content') or '')) for m in (payload.get('messages') or []) if isinstance(m, dict))
            ai_cost.record_call(cfg.get('name'), cfg.get('provider_model'), chars, text or '')
        except Exception:
            pass

    def _stream_completion(self, cfg: dict, headers: dict, payload: dict, deadline: float,
                           first_token_s: int, stall_s: int, call_timeout: int, on_text=None):
        """
        Appel en STREAMING (SSE). Retourne (texte, finish_reason).
        Lève _HttpError (réponse HTTP d'erreur) ou _StreamError (modèle bloqué / connexion coupée ;
        le texte déjà reçu est joint à l'exception).
        Un modèle qui n'écrit plus depuis `stall_s` secondes est abandonné tout de suite :
        on ne reste plus 5 minutes devant un fournisseur muet.
        """
        body = dict(payload)
        body['stream'] = True
        started = time.time()
        hard_stop = min(deadline, started + call_timeout)
        parts, size, finish, last_content, last_emit = [], 0, None, None, 0.0
        try:
            resp = requests.post(cfg['chat_url'], json=body, headers=headers, stream=True,
                                 timeout=(15, max(5, stall_s)))
        except requests.exceptions.RequestException as e:
            raise _StreamError(f'connexion impossible ({type(e).__name__})', '')
        try:
            from ai_model_settings import record_requests_response
            record_requests_response(cfg.get('name'), cfg.get('provider_model'), resp)
        except Exception:
            pass
        answered = False        # vrai dès que le fournisseur a répondu 200 : les tokens générés sont facturés par lui
        try:
            if resp.status_code != 200:
                raise _HttpError(resp.status_code, resp.text[:300])
            answered = True
            ctype = (resp.headers.get('Content-Type') or '').lower()
            if 'text/event-stream' not in ctype:           # le fournisseur répond sans streaming
                text, truncated = self._extract_text(resp.json())
                parts.append(text or '')            # pour le suivi du coût
                if on_text and text:
                    on_text(text)
                return text, ('length' if truncated else 'stop')

            # Les flux SSE (text/event-stream) sont de l'UTF-8. Sans charset dans l'en-tête, requests suppose
            # ISO-8859-1 pour tout « text/* » : « cachés » devenait « cachÃ©s » dans les sites générés.
            resp.encoding = 'utf-8'
            # chunk_size=1 : sans cela, requests attend 512 octets avant de rendre la main, et un
            # fournisseur qui n'envoie que de petits signaux de vie n'est détecté bloqué qu'avec retard.
            for raw in resp.iter_lines(chunk_size=1, decode_unicode=True):
                now = time.time()
                if now > hard_stop:
                    raise _StreamError('délai dépassé', ''.join(parts))
                if last_content is None and now - started > first_token_s:
                    raise _StreamError(f'aucune réponse après {first_token_s} s', '')
                if last_content is not None and now - last_content > stall_s:
                    raise _StreamError(f'réponse bloquée depuis {stall_s} s', ''.join(parts))
                if not raw or raw.startswith(':') or not raw.startswith('data:'):
                    continue                                   # ligne vide ou « keep-alive »
                data = raw[5:].strip()
                if data == '[DONE]':
                    break
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                if obj.get('error'):
                    raise _StreamError(str(obj['error'])[:200], ''.join(parts))
                choices = obj.get('choices') or []
                if not choices:
                    continue
                ch = choices[0] or {}
                piece = (ch.get('delta') or {}).get('content') or ''
                if piece:
                    parts.append(piece)
                    size += len(piece)
                    last_content = now
                    if on_text and now - last_emit > 1.5:
                        last_emit = now
                        on_text(''.join(parts))
                if ch.get('finish_reason'):
                    finish = ch['finish_reason']
            text = ''.join(parts)
            if on_text and text:
                on_text(text)
            return text, str(finish or 'stop').lower()
        except requests.exceptions.RequestException as e:
            raise _StreamError(f'connexion interrompue ({type(e).__name__})', ''.join(parts))
        finally:
            if answered:
                self._track_cost(cfg, payload, ''.join(parts))
            try:
                resp.close()
            except Exception:
                pass

    def _call_via_model_catalog(self, messages: list, model_id: Optional[str] = None,
                                max_tokens: int = None, timeout: int = None,
                                error_out: Optional[list] = None,
                                require=('"files"',),
                                max_continuations: int = FORGE_MAX_CONTINUATIONS,
                                progress_cb=None, text_cb=None, resume_text: Optional[str] = None,
                                fast_sites: bool = False, total_budget: Optional[int] = None,
                                max_models: Optional[int] = None, used_out: Optional[list] = None,
                                deprioritize: Optional[list] = None) -> str:
        """
        MÊME chemin que le chat : model_catalog (clés API dans les variables d'environnement).

        - STREAMING : on voit arriver le texte ; un modèle muet ou bloqué est abandonné en 35-60 s
          (au lieu de 300 s) et le modèle suivant prend le relais.
        - Réponse coupée par la limite de sortie : poursuivie automatiquement (max_continuations).
        - fast_sites : modèles rapides d'abord, budget total réduit (un site simple = quelques dizaines de secondes).
        - resume_text : texte déjà écrit avant une interruption du serveur ; on le POURSUIVT au lieu de recommencer.
        - used_out : liste qui reçoit l'identifiant du modèle dont la réponse a été retenue.
        - deprioritize : modèles à n'essayer qu'en dernier (second essai après l'échec d'un modèle).
        - progress_cb(nb_caractères, n° de suite) et text_cb(texte_complet_jusqu'ici) servent au suivi
          (progression visible + sauvegarde pour la reprise).
        Retourne "" si plus aucun modèle ne répond (le motif est ajouté à error_out).
        """
        try:
            from model_catalog import (
                get_fallback_chain, get_provider_config, resolve_model_id, DEFAULT_MODEL_ID
            )
        except Exception as e:
            logger.warning(f"model_catalog indisponible pour Forge: {e}")
            return ""

        resolved = resolve_model_id(model_id, fallback=DEFAULT_MODEL_ID)
        chain = get_fallback_chain(resolved)
        if fast_sites:
            chain = self._order_for_sites(chain, model_id)
        if deprioritize:
            late = set(deprioritize)
            chain = [m for m in chain if m['id'] not in late] + [m for m in chain if m['id'] in late]
        if not chain:
            if error_out is not None:
                error_out.append(
                    "Aucune clé API configurée sur le serveur (OPENAI_API_KEY, ANTHROPIC_API_KEY, "
                    "GROQ_API_KEY, GEMINI_API_KEY, DEEPSEEK_API_KEY...)")
            return ""

        def short(txt, n=110):
            return re.sub(r'\s+', ' ', str(txt or '')).strip()[:n]

        first_token_s = FORGE_SITE_FIRST_TOKEN_S if fast_sites else FORGE_FIRST_TOKEN_S
        stall_s = FORGE_SITE_STALL_S if fast_sites else FORGE_STALL_S
        per_call_timeout = timeout or (FORGE_SITE_CALL_TIMEOUT if fast_sites else FORGE_TIMEOUT)
        budget = total_budget or (FORGE_SITE_BUDGET if fast_sites else FORGE_TOTAL_BUDGET)
        models_cap = max_models or (FORGE_SITE_MAX_MODELS if fast_sites else FORGE_MAX_MODELS)
        deadline = time.time() + budget
        dead_providers, attempts, tried, resumed = set(), [], 0, False

        def emit(full_text: str, n: int = 0):
            if progress_cb:
                self._safe_progress(progress_cb, len(full_text), n)
            if text_cb:
                try:
                    text_cb(full_text)
                except Exception as e:
                    logger.warning(f"[Forge] sauvegarde partielle ignorée: {e}")

        prompt_tokens_est = int(sum(len(str(m.get('content') or '')) for m in messages) / 3.0) + 200
        for model in chain:
            if time.time() > deadline:
                attempts.append("temps maximum atteint")
                break
            cfg = get_provider_config(model['id'])
            if not cfg or not cfg.get('is_available') or cfg['name'] in dead_providers:
                continue
            known_limit = _TPM_LIMITS.get(cfg.get('provider_model'))
            if known_limit and prompt_tokens_est + 1200 > known_limit:       # limite par requête déjà apprise : inutile d'essayer
                attempts.append(f"{model['id']}: demande trop volumineuse pour sa limite ({known_limit} jetons)")
                continue
            # Limite de modèles essayés : IndpnsAI (gratuit, notre modèle) en est exempté
            if tried >= models_cap and cfg['name'] != 'indpns':
                continue
            tried += 1

            # IndpnsAI (petit modèle sur CPU) : lecture du prompt + écriture bien plus lentes que les API cloud.
            # On lui laisse plus de temps avant de le déclarer bloqué, et un budget plus large pour cette étape.
            if cfg['name'] == 'indpns':
                first_token_s = max(first_token_s, FORGE_INDPNS_FIRST_TOKEN_S)
                stall_s = max(stall_s, FORGE_INDPNS_STALL_S)
                per_call_timeout = max(per_call_timeout, FORGE_INDPNS_CALL_TIMEOUT)
                deadline = max(deadline, time.time() + FORGE_INDPNS_BUDGET)

            headers = {'Content-Type': 'application/json'}
            if cfg['name'] == 'anthropic':
                headers['x-api-key'] = cfg['api_key']
            else:
                headers['Authorization'] = f"Bearer {cfg['api_key']}"
            for k, v in (cfg.get('extra_headers') or {}).items():
                headers.setdefault(k, v)

            model_cap = model.get('max_tokens') or 8192
            tokens = min(max_tokens or model_cap, model_cap)
            low_reasoning = (cfg['name'] == 'openrouter' and 'gemini-2.5' in cfg['provider_model'])

            # ---- Reprise : on poursuit le texte déjà écrit avant l'interruption ----
            if resume_text and not resumed:
                resumed = True
                try:
                    if self._response_complete(resume_text) and _has_required(resume_text, require):
                        logger.info("[Forge] ♻️ reprise : la réponse sauvegardée était déjà complète")
                        return resume_text
                    logger.info(f"[Forge] ♻️ reprise : poursuite de {len(resume_text)} caractères avec {model['id']}")
                    more = self._continue_generation(cfg, headers, messages, resume_text, tokens, per_call_timeout,
                                                     deadline, max_continuations, emit, first_token_s, stall_s)
                    if more and self._response_complete(more) and _has_required(more, require):
                        return more
                    attempts.append(f"{model['id']}: reprise impossible, nouvelle génération")
                except Exception as e:
                    logger.warning(f"[Forge] reprise impossible: {e}")

            for attempt in range(3):
                payload = {
                    'model': cfg['provider_model'],
                    'messages': messages,
                    'temperature': 0.5,
                    'max_tokens': tokens,
                }
                if low_reasoning:
                    payload['reasoning'] = {'effort': 'low'}     # un site n'a pas besoin de longue réflexion
                try:
                    logger.info(f"[Forge] Tentative avec {model['id']} ({cfg['name']}, max_tokens={tokens})")
                    text, finish = self._stream_completion(
                        cfg, headers, payload, deadline, first_token_s, stall_s, per_call_timeout,
                        on_text=(lambda t: emit(t, 0)))
                    truncated = finish in ('length', 'max_tokens')
                    if text.strip() and truncated and max_continuations > 0:
                        text = self._continue_generation(cfg, headers, messages, text, tokens, per_call_timeout,
                                                         deadline, max_continuations, emit, first_token_s, stall_s)
                    if text.strip() and _has_required(text, require):
                        logger.info(f"[Forge] ✅ Réponse exploitable de {model['id']} ({len(text)} caractères)")
                        if used_out is not None:
                            used_out.append(model['id'])
                        return text
                    attempts.append(f"{model['id']}: réponse vide ou sans projet")
                    logger.warning(f"[Forge] {attempts[-1]}")
                    break                                              # modèle suivant
                except _HttpError as e:
                    body = short(e.body)
                    if e.code == 400 and low_reasoning and 'reason' in body.lower():
                        low_reasoning = False                          # paramètre refusé : on réessaie sans
                        continue
                    if e.code in (400, 402) and tokens > 4096 and ('token' in body.lower() or 'credit' in body.lower()):
                        tokens = 4096
                        continue
                    if e.code == 413 or 'request too large' in body.lower() or 'too large' in body.lower():
                        # Limite de jetons PAR REQUÊTE du fournisseur (ex. 8000 sur l'offre gratuite Groq) : elle compte le prompt
                        # ET la longueur de réponse demandée. On la lit, on réduit la réponse demandée, sinon modèle suivant.
                        raw = str(e.body or '')
                        m_lim = re.search(r'[Ll]imit\s+(\d+)', raw)
                        m_req = re.search(r'[Rr]equested\s+(\d+)', raw)
                        limit = int(m_lim.group(1)) if m_lim else None
                        if limit:
                            _TPM_LIMITS[cfg.get('provider_model')] = limit
                        prompt_tok = (int(m_req.group(1)) - tokens) if (m_req and int(m_req.group(1)) > tokens) else prompt_tokens_est
                        room = (limit - prompt_tok - 250) if limit else int(tokens * 0.4)
                        if room >= 1800 and room < tokens:
                            logger.warning(f"[Forge] {model['id']}: demande trop grande, réponse limitée à {room} jetons (limite {limit})")
                            tokens = room
                            continue
                        attempts.append(f"{model['id']}: demande trop volumineuse pour sa limite")
                        logger.warning(f"[Forge] {attempts[-1]}")
                        tried = max(0, tried - 1)        # refus immédiat : ne consomme pas une place de la limite de modèles essayés
                        break
                    attempts.append(f"{model['id']}: HTTP {e.code} {body}")
                    logger.warning(f"[Forge] {attempts[-1]}")
                    no_credit = e.code in (402, 429) and any(w in body.lower() for w in (
                        'no credit', 'credits', 'insufficient', 'quota', 'billing', 'balance'))
                    if e.code in (401, 402, 403, 404) or no_credit:
                        # Échec immédiat (clé refusée, plus de crédit, modèle introuvable) : le modèle n'a rien
                        # écrit, il ne doit pas consommer une des places de la limite de modèles essayés.
                        tried = max(0, tried - 1)
                    if e.code in (401, 403):
                        dead_providers.add(cfg['name'])
                    if no_credit:
                        # Compte sans crédit : inutile de réessayer ce provider (ni ses autres modèles)
                        dead_providers.add(cfg['name'])
                        logger.warning(f"[Forge] provider {cfg['name']} écarté (crédits/quota épuisés)")
                        break
                    if (e.code >= 500 or e.code == 429) and attempt == 0:
                        time.sleep(2)
                        continue
                    break                                              # 404, 402, 4xx… : modèle suivant
                except _StreamError as e:
                    attempts.append(f"{model['id']}: {e.msg}")
                    logger.warning(f"[Forge] {attempts[-1]}")
                    break                                              # bloqué / coupé : modèle suivant
                except Exception as e:
                    attempts.append(f"{model['id']}: {short(e)}")
                    logger.error(f"[Forge] {attempts[-1]}")
                    break

        try:
            from indpns_keepalive import status as _indpns_status
            _st = _indpns_status()
            if not any(a.startswith('indpnsai') for a in attempts):
                if not _st.get('configured'):
                    attempts.append("indpnsai: non essayé (INDPNSAI_BASE_URL absent sur Render)")
                elif not _st.get('ready'):
                    attempts.append("indpnsai: non essayé (Space pas prêt : "
                                    f"{_st.get('last_error') or 'modèle en cours de chargement'})")
        except Exception:
            pass
        if error_out is not None:
            error_out.append(" | ".join(attempts[-6:]) or "Tous les modèles ont échoué")
        return ""

    @staticmethod
    def _extract_text(data: dict):
        """(texte, coupé_par_la_limite_de_sortie) pour les formats OpenAI et Anthropic."""
        text, truncated = '', False
        if data.get('choices'):
            choice = data['choices'][0] or {}
            text = (choice.get('message') or {}).get('content') or ''
            truncated = str(choice.get('finish_reason') or '').lower() in ('length', 'max_tokens')
        elif data.get('content'):
            text = ''.join(b.get('text', '') for b in data['content'] if b.get('type') == 'text')
            truncated = str(data.get('stop_reason') or '').lower() == 'max_tokens'
        return text, truncated

    @staticmethod
    def _safe_progress(progress_cb, chars: int, n: int):
        try:
            progress_cb(chars, n)
        except Exception as e:
            logger.warning(f"[Forge] suivi de progression ignoré: {e}")

    def _continue_generation(self, cfg: dict, headers: dict, messages: list, text: str,
                             tokens: int, per_call_timeout: int, deadline: float,
                             max_continuations: int, emit=None,
                             first_token_s: int = FORGE_FIRST_TOKEN_S, stall_s: int = FORGE_STALL_S) -> str:
        """Poursuit une réponse coupée (limite de sortie ou interruption). Renvoie tout ce qui a été
        obtenu, même incomplet : l'appelant contrôle la validité et réessaie au besoin."""
        if emit:
            emit(text, 0)
        for i in range(1, max_continuations + 1):
            if time.time() > deadline:
                logger.warning("[Forge] budget de temps épuisé pendant la poursuite de la réponse")
                break
            cont_messages = list(messages) + [
                {'role': 'assistant', 'content': text},
                {'role': 'user', 'content': CONTINUE_PROMPT},
            ]
            payload = {'model': cfg['provider_model'], 'messages': cont_messages,
                       'temperature': 0.3, 'max_tokens': tokens}
            base = text
            more, finish = '', 'stop'
            for retry in range(2):
                try:
                    more, finish = self._stream_completion(
                        cfg, headers, payload, deadline, first_token_s, stall_s, per_call_timeout,
                        on_text=(lambda t, _b=base: emit(_join_continuation(_b, t), i) if emit else None))
                    break
                except _HttpError as e:
                    if e.code >= 500 or e.code == 429:
                        time.sleep(2 * (retry + 1))
                        continue
                    logger.warning(f"[Forge] suite refusée: HTTP {e.code}")
                    break
                except _StreamError as e:
                    more, finish = e.partial or '', 'stalled'        # on garde ce qui est arrivé
                    logger.warning(f"[Forge] suite interrompue: {e.msg}")
                    break
            if not more.strip():
                break
            text = _join_continuation(text, more)
            logger.info(f"[Forge] ↪️ suite {i}: {len(text)} caractères au total")
            if emit:
                emit(text, i)
            if finish not in ('length', 'max_tokens'):
                break
        return text

    def _call_api_with_fallback(self, prompt: str, feature: str = 'forge',
                                max_tokens: int = None, timeout: int = None,
                                error_out: Optional[list] = None,
                                model_id: Optional[str] = None, system_prompt: Optional[str] = None,
                                **catalog_opts) -> str:
        """
        Appelle l'IA. Ordre :
          1. model_catalog (même chemin que le chat, clés en variables d'environnement)
          2. ancienne chaîne en base (api_providers_handlers.call_with_fallback), en dernier recours
        """
        messages = [
            {"role": "system", "content": system_prompt or FORGE_SYSTEM_PROMPT},
            {"role": "user", "content": prompt}
        ]

        # 1) Chemin du chat
        text = self._call_via_model_catalog(messages, model_id=model_id, max_tokens=max_tokens,
                                            timeout=timeout, error_out=error_out, **catalog_opts)
        if text:
            return text

        # 2) Ancien système (providers en base) — NON utilisé si l'admin a choisi ses modèles :
        #    ce chemin appellerait d'autres fournisseurs que ceux sélectionnés.
        try:
            from ai_model_settings import is_selection_active
            if is_selection_active():
                if error_out is not None and not error_out:
                    error_out.append("Les modèles IA choisis par l'administrateur n'ont pas répondu "
                                     "(limite atteinte ou fournisseur indisponible).")
                return ""
        except Exception:
            pass
        try:
            from api_providers_handlers import call_with_fallback
            extra = {}
            if max_tokens:
                extra['max_tokens'] = max_tokens
            if timeout:
                extra['timeout'] = timeout
            result = call_with_fallback(
                messages=messages,
                feature=feature,
                max_retries=2 if extra else 3,
                **extra
            )
            if result.get('success'):
                return result.get('response', '')
            err = str(result.get('error'))
            logger.error(f"Erreur fallback forge (base): {err}")
            # « No providers configured » n'apprend rien : on garde l'erreur du catalogue.
            if error_out is not None and 'No providers configured' not in err:
                error_out.append(err)
            return ""
        except Exception as e:
            logger.error(f"Erreur _call_api_with_fallback: {e}")
            if error_out is not None and not error_out:
                error_out.append(str(e))
            return ""

    def _call_api(self, prompt: str) -> str:
        """
        Appelle l'API OpenRouter avec fallback.
        Méthode legacy redirigeant vers _call_api_with_fallback.
        """
        return self._call_api_with_fallback(prompt, feature='forge')

    def generate_code(
        self, 
        user_prompt: str, 
        project_context: Optional[str] = None,
        generation_level: str = 'fast',
        static_site: bool = False,
        model_id: Optional[str] = None,
        progress_cb=None,
        text_cb=None,
        resume_text: Optional[str] = None,
        used_out: Optional[list] = None,
        avoid_models: Optional[list] = None
    ) -> Dict[str, Any]:
        """
        Genere la structure du code.
        Les noms de fichiers donnés par l'IA sont gardés, après un NETTOYAGE DES CHEMINS seulement
        (« ./style.css » et « /style.css » deviennent « style.css » : sinon la page ne retrouve pas ses fichiers).

        Sites statiques : l'IA répond par blocs <<<FILE: chemin>>> ... <<<END FILE>>> (aucun échappement JSON possible
        à rater ; si la réponse est coupée, les fichiers COMPLETS déjà reçus sont gardés). Autres projets : JSON.

        Args:
            user_prompt: La description du projet
            project_context: Contexte supplémentaire du projet
            generation_level: Niveau de génération ('fast', 'pro', 'advanced')
            used_out: liste qui reçoit l'identifiant du modèle qui a répondu
            avoid_models: modèles à n'essayer qu'en dernier (second essai après un échec)
        """
        validated_level = self._validate_level(generation_level)
        if validated_level != generation_level:
            logger.warning(f"⚠️ Niveau de génération invalide: '{generation_level}', utilisation de '{validated_level}'")
        
        fail_reason = None
        try:
            level_instructions = self._get_level_instructions(validated_level)
            
            if static_site:
                from hosting_intent import STATIC_SITE_RULES
                full_prompt = f"{level_instructions}\n\n{STATIC_SITE_RULES}\n\nGenere le code complet pour : {user_prompt}"
            else:
                full_prompt = f"{level_instructions}\n\nGenere le code complet pour : {user_prompt}"
            if project_context:
                full_prompt += f"\n\nContexte du projet : {project_context}"
            
            logger.info(f"🤖 Génération de code (niveau: {validated_level}) pour: {user_prompt[:100]}...")
            
            api_err = []
            site_opts = {}
            if static_site:
                site_opts = {'system_prompt': FORGE_SITE_SYSTEM_PROMPT, 'require': ('<<<FILE:', '"files"')}
            response = self._call_api_with_fallback(
                full_prompt, feature='forge',
                max_tokens=FORGE_MAX_TOKENS_SITE if static_site else FORGE_MAX_TOKENS,
                timeout=FORGE_SITE_CALL_TIMEOUT if static_site else FORGE_TIMEOUT,
                error_out=api_err, model_id=model_id,
                fast_sites=bool(static_site), progress_cb=progress_cb, text_cb=text_cb,
                resume_text=resume_text, used_out=used_out, deprioritize=avoid_models, **site_opts
            )
            
            result = None
            if not response and static_site:
                import chunked_edit
                if chunked_edit.is_size_error(' | '.join(str(x) for x in api_err)):
                    # Modèle à petite limite par requête (ex. Groq gratuit) : le site est écrit fichier par fichier
                    logger.info("🧩 Génération en plusieurs petites requêtes (limite du modèle)")
                    steps = {'n': 0, 'chars': 0}

                    def _ask_small(msgs, require):
                        sysmsg = next((m['content'] for m in msgs if m['role'] == 'system'), None)
                        usr = '\n\n'.join(m['content'] for m in msgs if m['role'] == 'user')
                        out = self._call_api_with_fallback(
                            usr, feature='forge', max_tokens=FORGE_MAX_TOKENS_SITE, timeout=FORGE_SITE_CALL_TIMEOUT,
                            error_out=[], model_id=model_id, fast_sites=True, system_prompt=sysmsg, require=require,
                            used_out=used_out, deprioritize=avoid_models)
                        steps['n'] += 1
                        steps['chars'] += len(out or '')
                        if progress_cb:
                            self._safe_progress(progress_cb, steps['chars'], steps['n'])
                        return out or ''
                    try:
                        from forge_edit_core import parse_response as _pr
                        result = chunked_edit.run_chunked_create(user_prompt, _ask_small, _pr)
                    except Exception as ce_err:
                        logger.warning(f"Génération en étapes impossible: {ce_err}")
                        result = None
            if result is None:
                if not response:
                    logger.warning("Aucune reponse de l'API, utilisation du projet par defaut")
                    return self._default_project(
                        user_prompt, f"Aucune réponse de l'API ({api_err[0][:600] if api_err else 'erreur inconnue'})")

                result, fail_reason = self._read_project(response)
                if result is None:
                    return self._default_project(user_prompt, fail_reason)

            # ============================================================
            # VALIDATION + NETTOYAGE DES CHEMINS (jamais de renommage « intelligent »)
            # ============================================================
            import forge_autofix
            raw_files = [{'path': str(f.get('path')), 'content': str(f.get('content'))}
                         for f in result.get('files', [])
                         if isinstance(f, dict) and f.get('path') and f.get('content') is not None]
            valid_files, notes = forge_autofix.normalize_files(raw_files)
            for n in notes:
                logger.info(f"🧹 chemin corrigé: {n}")
            generic = sum(1 for f in valid_files if re.match(r'^(file|script)_\d+\.\w+$', f['path']))
            if generic:
                logger.warning(f"   ⚠️ {generic} fichier(s) avec nom générique conservé(s)")

            if valid_files:
                result['files'] = valid_files
                result.setdefault('project_name', "mindus_project")
                if not result.get('project_name'):
                    result['project_name'] = "mindus_project"
                result['generation_level'] = validated_level
                logger.info(f"✅ Generation terminee: {len(valid_files)} fichiers")
                for f in valid_files:
                    logger.info(f"   📄 {f['path']}")
                if result.get('cut'):
                    logger.warning(f"⚠️ fichier(s) coupé(s) non gardé(s): {result['cut']}")
                return result

            logger.warning("Aucun fichier valide trouve dans la reponse")
            return self._default_project(user_prompt, "L'IA n'a renvoyé aucun fichier exploitable.")

        except Exception as e:
            logger.error(f"Erreur dans generate_code: {e}")
            import traceback
            traceback.print_exc()
            return self._default_project(user_prompt, f"Erreur pendant la génération : {e}")

    def _read_project(self, response: str):
        """Réponse de l'IA -> ({'project_name','files',...}, None) ou (None, motif de l'échec)."""
        if '<<<FILE:' in response:
            import forge_autofix
            pb = forge_autofix.parse_blocks(response)
            if not pb['files']:
                return None, "Réponse de l'IA coupée avant la fin du premier fichier."
            out = {'project_name': pb['project_name'] or "mindus_project", 'files': pb['files']}
            if pb['cut']:
                out['cut'] = pb['cut']
            return out, None

        start, end = response.find('{'), response.rfind('}')
        if start == -1 or end == -1:
            logger.warning("Aucun objet JSON trouve dans la reponse")
            logger.warning(f"Reponse (debut): {response[:500]}")
            return None, "L'IA n'a pas répondu au format attendu."
        json_str = response[start:end + 1]
        json_str = re.sub(r'```json\s*', '', json_str)
        json_str = re.sub(r'```\s*', '', json_str).strip()
        try:
            try:
                result = json.loads(json_str)
            except json.JSONDecodeError:
                # Réponse coupée ? On récupère les fichiers COMPLETS déjà reçus.
                result = self._salvage_json(json_str)
                if result is None:
                    raise
                logger.warning(f"⚠️ JSON tronqué : {len(result['files'])} fichier(s) complet(s) récupéré(s)")
        except json.JSONDecodeError as je:
            logger.error(f"Echec du decodage JSON: {je}")
            logger.error(f"JSON string (debut): {json_str[:500]}")
            return None, "Réponse de l'IA illisible ou coupée (JSON invalide) : le site est probablement trop long pour ce modèle."
        if not isinstance(result, dict):
            return None, "L'IA n'a pas répondu au format attendu."
        if 'files' not in result or not isinstance(result['files'], list):
            result['files'] = []
            logger.warning("La reponse ne contient pas de liste 'files'")
        return result, None
    
    @staticmethod
    def _salvage_json(json_str: str) -> Optional[Dict[str, Any]]:
        """Récupère les fichiers COMPLETS d'un JSON tronqué. None si aucun fichier complet."""
        pattern = re.compile(r'\{\s*"path"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"content"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}', re.S)
        files = []
        for m in pattern.finditer(json_str):
            try:
                path = json.loads('"' + m.group(1) + '"')
                content = json.loads('"' + m.group(2) + '"')
            except Exception:
                continue
            files.append({"path": path, "content": content})
        if not files:
            return None
        name = re.search(r'"project_name"\s*:\s*"([^"]{1,80})"', json_str)
        return {"project_name": name.group(1) if name else "mindus_project", "files": files}

    def _default_project(self, user_prompt: str, reason: Optional[str] = None) -> Dict[str, Any]:
        """Projet par defaut en cas d'echec de l'API."""
        return {
            "project_name": "mindus_project",
            "fallback": True,
            "fallback_reason": reason or "Réponse de l'IA invalide",
            "description": "Generated by Mindus Forge (Fallback)",
            "generation_level": "fast",
            "files": [
                {
                    "path": "README.md",
                    "content": f"# Mindus Forge Project\n\n## Generation Automatique\n\n**Requete initiee :** {user_prompt}\n\nLe systeme a genere ce projet automatiquement car l'API n'a pas retourne de reponse valide."
                }
            ]
        }

    def push_to_github(self, token: str, owner: str, repo: str, files: List[Dict], 
                       branch: str = "main", msg: str = "AI Update",
                       user_pat_token: str = None) -> Dict:
        """Push vers GitHub."""
        try:
            if user_pat_token:
                effective_token = user_pat_token
                token_type = "USER_PAT"
                logger.info(f"✅ Push GitHub avec PAT personnel")
            elif token:
                effective_token = token
                token_type = "USER_OAUTH"
                logger.info(f"⚠️ Push GitHub avec token OAuth utilisateur")
            elif self.global_pat_token:
                effective_token = self.global_pat_token
                token_type = "GLOBAL_PAT"
                logger.warning(f"⚠️ Push GitHub avec PAT global")
            else:
                return {
                    "success": False, 
                    "error": "Aucun token valide. Ajoutez un Personal Access Token dans Parametres > Clés API, ou reconnectez-vous."
                }
            
            logger.info(f"📤 Push GitHub avec token type: {token_type}")
            
            headers = {
                "Authorization": f"token {effective_token}", 
                "Accept": "application/vnd.github.v3+json",
                "Content-Type": "application/json"
            }
            
            user_check = requests.get("https://api.github.com/user", headers=headers, timeout=10)
            if user_check.status_code != 200:
                logger.error(f"Impossible de verifier l'utilisateur GitHub: {user_check.status_code}")
                return {"success": False, "error": "Token invalide ou expiré"}
            
            user_data = user_check.json()
            actual_owner = user_data.get('login')
            
            if owner != actual_owner:
                logger.info(f"Correction du proprietaire: {owner} -> {actual_owner}")
                owner = actual_owner
            
            base = f"https://api.github.com/repos/{owner}/{repo}"
            logger.info(f"📁 Destination: {base}")
            
            for f in files:
                logger.info(f"   📄 {f['path']}")
            
            # Vérifier/Créer le dépôt
            check_repo = requests.get(base, headers=headers, timeout=10)
            if check_repo.status_code == 404:
                logger.info(f"Depot {owner}/{repo} non trouve, creation...")
                create_url = "https://api.github.com/user/repos"
                repo_data = {
                    "name": repo, 
                    "private": True, 
                    "description": f"Genere par Mindus Forge: {msg[:50]}"
                }
                create_res = requests.post(create_url, json=repo_data, headers=headers, timeout=15)
                if create_res.status_code == 201:
                    logger.info(f"✅ Depot {repo} cree")
                elif create_res.status_code == 422:
                    alt_url = f"https://api.github.com/repos/{actual_owner}/{repo}"
                    alt_check = requests.get(alt_url, headers=headers, timeout=10)
                    if alt_check.status_code == 200:
                        owner = actual_owner
                        base = alt_url
                        logger.info(f"Depot trouve sous {owner}/{repo}")
                    else:
                        return {"success": False, "error": f"Creation impossible: {create_res.text}"}
                else:
                    return {"success": False, "error": f"Creation impossible: {create_res.text}"}
            elif check_repo.status_code == 403:
                return {"success": False, "error": f"Permission refusee pour acceder au depot {owner}/{repo}"}
            
            # Récupération du commit
            ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers, timeout=10)
            if ref_res.status_code != 200 and branch == "main":
                branch = "master"
                ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers, timeout=10)
            
            if ref_res.status_code != 200:
                logger.info(f"Branche {branch} inexistante, initialisation...")
                init_file_url = f"{base}/contents/README.md"
                init_data = {
                    "message": "Initial commit from Mindus Forge",
                    "content": base64.b64encode(b"# Init").decode('utf-8'),
                    "branch": branch
                }
                init_res = requests.put(init_file_url, json=init_data, headers=headers, timeout=15)
                if init_res.status_code not in [200, 201]:
                    return {"success": False, "error": f"Impossible d'initialiser: {init_res.text}"}
                
                ref_res = requests.get(f"{base}/git/ref/heads/{branch}", headers=headers, timeout=10)
                if ref_res.status_code != 200:
                    return {"success": False, "error": "Impossible de recuperer la reference"}

            sha = ref_res.json()["object"]["sha"]
            
            commit_res = requests.get(f"{base}/git/commits/{sha}", headers=headers, timeout=10)
            base_tree = commit_res.json()["tree"]["sha"] if commit_res.status_code == 200 else None
            
            # Création des blobs
            tree = []
            for f in files:
                blob_payload = {"content": f["content"], "encoding": "utf-8"}
                blob = requests.post(f"{base}/git/blobs", headers=headers, json=blob_payload, timeout=30)
                if blob.status_code != 201:
                    return {"success": False, "error": f"Erreur de creation de blob pour {f['path']}: {blob.text}"}
                tree.append({"path": f["path"], "mode": "100644", "type": "blob", "sha": blob.json()["sha"]})
            
            # Création de l'arbre
            tree_payload = {"tree": tree}
            if base_tree:
                tree_payload["base_tree"] = base_tree
            tree_res = requests.post(f"{base}/git/trees", headers=headers, json=tree_payload, timeout=15)
            if tree_res.status_code != 201:
                return {"success": False, "error": f"Erreur construction arbre: {tree_res.text}"}
            
            # Création du commit
            commit_payload = {"message": msg, "tree": tree_res.json()["sha"], "parents": [sha]}
            commit_final_res = requests.post(f"{base}/git/commits", headers=headers, json=commit_payload, timeout=15)
            if commit_final_res.status_code != 201:
                return {"success": False, "error": f"Erreur enregistrement commit: {commit_final_res.text}"}
            
            # Mise à jour de la branche
            update = requests.patch(
                f"{base}/git/refs/heads/{branch}", 
                headers=headers, 
                json={"sha": commit_final_res.json()["sha"], "force": False},
                timeout=15
            )
            if update.status_code == 200:
                logger.info(f"✅ Push GitHub reussi: {len(files)} fichiers")
                return {"success": True, "commit_sha": commit_final_res.json()["sha"],
                        "repo": f"{owner}/{repo}", "repo_url": f"https://github.com/{owner}/{repo}"}
            return {"success": False, "error": f"Echec mise a jour branche: {update.text}"}
            
        except requests.Timeout:
            logger.error(f"Timeout dans push_to_github")
            return {"success": False, "error": "Timeout - GitHub API ne repond pas"}
        except Exception as e:
            logger.error(f"Exception dans push_to_github: {str(e)}")
            return {"success": False, "error": str(e)}

    def push_to_gitlab(self, token: str, project_id: str, files: List[Dict], 
                      branch: str = "main", msg: str = "AI Update",
                      user_pat_token: str = None) -> Dict:
        """Push vers GitLab : crée le projet privé si besoin, puis UN seul commit (voir git_providers.py)."""
        try:
            import git_providers
            effective_token = user_pat_token if user_pat_token else token
            if not effective_token:
                return {"success": False, "error": "Connect GitLab in Plugins first (a token is needed to create the project)."}
            client = git_providers.get_client('gitlab', effective_token)
            logger.info(f"📤 Push GitLab: {project_id} ({len(files)} fichiers)")
            return client.push_project(project_id, files, branch, msg)
        except Exception as e:
            logger.error(f"Exception push_to_gitlab: {str(e)}")
            return {"success": False, "error": str(e)}

    def push_to_bitbucket(self, token: str, workspace: str, repo: str, files: List[Dict], 
                          branch: str = "main", msg: str = "AI Update",
                          user_pat_token: str = None) -> Dict:
        """Push vers Bitbucket : crée le dépôt privé si besoin, puis UN seul commit (voir git_providers.py)."""
        try:
            import git_providers
            effective_token = user_pat_token if user_pat_token else token
            if not effective_token:
                return {"success": False, "error": "Connect Bitbucket in Plugins first (a token is needed to create the repository)."}
            client = git_providers.get_client('bitbucket', effective_token)
            logger.info(f"📤 Push Bitbucket: {workspace or '(auto)'}/{repo} ({len(files)} fichiers)")
            return client.push_project(repo, files, branch, msg, workspace=workspace)
        except Exception as e:
            logger.error(f"Exception push_to_bitbucket: {str(e)}")
            return {"success": False, "error": str(e)}

    def make_ask_ai(self, model_id: Optional[str] = None, fast: bool = False):
        """Fonction (messages, require) -> texte, utilisée par forge_verifier / repo_editor pour demander
        une correction à l'IA. Retourne '' si aucun modèle ne répond (jamais d'exception).
        Le motif du dernier échec est lu avec ask.last_error (affiché à l'utilisateur au lieu d'un vague « l'IA n'a pas répondu »)."""
        def ask(messages, require, progress_cb=None):
            errs = []
            ask.last_error = ''
            try:
                text = self._call_via_model_catalog(
                    messages, model_id=model_id,
                    max_tokens=FORGE_MAX_TOKENS_SITE if fast else FORGE_MAX_TOKENS,
                    timeout=FORGE_SITE_CALL_TIMEOUT if fast else FORGE_TIMEOUT,
                    error_out=errs, require=require, progress_cb=progress_cb,
                    fast_sites=fast, total_budget=300) or ''
                if not text:
                    ask.last_error = (errs[0] if errs else 'no model answered')[:300]
                return text
            except Exception as e:
                ask.last_error = str(e)[:300]
                logger.warning(f"[Forge] demande de correction impossible: {e}")
                return ''
        ask.last_error = ''
        return ask

    def _create_forge_notification(self, user_id: int, task_id: int, repo_name: str, 
                                    success: bool, files_count: int = 0) -> None:
        """
        Crée une notification pour une tâche Forge.
        VERSION CORRIGÉE : Ajout du contexte d'application.
        """
        try:
            from notification_handlers import create_forge_notification
            from flask import current_app
            
            # 🔥 AJOUTER LE CONTEXTE D'APPLICATION
            with current_app.app_context():
                create_forge_notification(
                    user_id=user_id,
                    task_id=task_id,
                    repository_name=repo_name,
                    success=success,
                    files_count=files_count
                )
        except Exception as e:
            logger.warning(f"⚠️ Erreur lors de la création de la notification Forge: {e}")

    # ------------------------------------------------------------------
    # PRODUIRE UN PROJET FIABLE : générer -> réparer les chemins -> tester -> (2e essai avec un autre modèle)
    # ------------------------------------------------------------------
    RETRY_HINT = (
        "\n\n[SECOND ESSAI] La tentative précédente a été REFUSÉE par les tests automatiques : {reason}. "
        "Cette fois : écris TOUS les fichiers appelés par les pages (style.css, script.js, autres pages...) avec EXACTEMENT "
        "les mêmes chemins que dans les liens, sans « ./ » ni dossier en préfixe. Si tu as le moindre doute, intègre le CSS "
        "et le JavaScript directement dans index.html (balises <style> et <script>) : un seul fichier ne peut pas avoir de lien cassé."
    )

    def _fail_task(self, task_id: int, user_id: Optional[int], repo_name: str, message: str) -> None:
        """Tâche en échec : statut, message affiché à l'utilisateur, notification. Aucun crédit n'est débité."""
        from models import db, ForgeTask
        task = ForgeTask.query.get(task_id)
        if task:
            task.status = 'failed'
            task.error_message = str(message)[:1000]
            task.completed_at = datetime.utcnow()
            db.session.commit()
        if user_id:
            self._create_forge_notification(user_id=user_id, task_id=task_id, repo_name=repo_name, success=False)

    # ------------------------------------------------------------------
    # NOM DU DÉPÔT : jamais « temp » ; un nom libre, tiré du projet donné par l'IA
    # ------------------------------------------------------------------
    @staticmethod
    def _repo_exists(client, platform: str, name: str, workspace: Optional[str]) -> bool:
        """True si le dépôt existe déjà chez l'utilisateur. Lève une exception si on ne peut pas le savoir."""
        import git_providers
        if platform == 'github':
            r = client.req('get', f"{git_providers.GITHUB_API}/repos/{client.login()}/{name}")
        elif platform == 'gitlab':
            full = f"{client.login()}/{name}"
            r = client.req('get', f"{git_providers.GITLAB_API}/projects/{git_providers.GitLabClient.pid(full)}")
        else:
            r = client.req('get', f"{git_providers.BITBUCKET_API}/repositories/{workspace or client.default_workspace()}/{name}")
        if r.status_code == 200:
            return True
        if r.status_code == 404:
            return False
        raise RuntimeError(f"HTTP {r.status_code}")

    def _free_repo_name(self, platform: str, base: str, access_token: Optional[str],
                        user_pat_token: Optional[str], workspace: Optional[str]) -> str:
        """Premier nom libre : base, base-2, base-3... ; en cas de doute (réseau), un suffixe aléatoire (jamais d'écrasement)."""
        try:
            import git_providers
            token = user_pat_token or access_token or (self.global_pat_token if platform == 'github' else None)
            client = git_providers.get_client(platform, token)
            for i in range(1, 11):
                cand = base if i == 1 else f"{base[:74]}-{i}"
                if not self._repo_exists(client, platform, cand, workspace):
                    return cand
        except Exception as e:
            logger.warning(f"Vérification du nom de dépôt impossible ({e}) : suffixe aléatoire utilisé")
        return f"{base[:74]}-{secrets.token_hex(2)}"

    def _resolve_repo_name(self, task_id: int, repo_name: str, project_name: Optional[str], platform: str,
                           access_token: Optional[str], user_pat_token: Optional[str],
                           workspace: Optional[str]) -> str:
        """
        Nom RÉEL du dépôt.
          - nom choisi par l'utilisateur -> gardé tel quel ;
          - nom générique (« temp »...)   -> nom du projet donné par l'IA, rendu unique chez l'utilisateur ;
          - reprise après interruption    -> le nom déjà choisi (jamais un second dépôt).
        Le choix est enregistré dans la tâche (repository_name).
        """
        from models import db, ForgeTask
        import git_providers
        task = ForgeTask.query.get(task_id)
        saved = ((task.repository_name if task else '') or '').strip()
        if saved and saved.lower() not in GENERIC_REPO_NAMES:
            return saved
        if (repo_name or '').strip().lower() not in GENERIC_REPO_NAMES:
            chosen = repo_name.strip()
        else:
            base = git_providers.slug_repo_name(project_name or '')
            if base in GENERIC_REPO_NAMES or base == 'mindus-project':
                base = f"site-{secrets.token_hex(3)}"
            chosen = self._free_repo_name(platform, base, access_token, user_pat_token, workspace)
        if task and chosen != saved:
            try:
                task.repository_name = chosen
                db.session.commit()
            except Exception as e:
                db.session.rollback()
                logger.warning(f"Nom de dépôt non enregistré: {e}")
        logger.info(f"📁 Tâche {task_id}: dépôt {platform}/{chosen}")
        return chosen

    @staticmethod
    def _repo_web_url(platform: str, result: Optional[dict], repo_name: str) -> str:
        """Adresse web du dépôt, pour la carte du chat (« Code repository »)."""
        result = result or {}
        if result.get('repo_url'):
            return result['repo_url']
        full = result.get('repo') or ''
        if not full:
            return ''
        if platform == 'gitlab':
            import git_providers
            return f"{git_providers.GITLAB_BASE}/{full}"
        if platform == 'bitbucket':
            return f"https://bitbucket.org/{full}"
        return f"https://github.com/{full}"

    # ------------------------------------------------------------------
    # GÉNÉRATION EN PLUSIEURS PASSES (gros projets avec backend)
    # Le modèle ne peut pas écrire un grand projet en une seule réponse : le système le découpe en passes
    # (socle -> backend -> pages -> finitions), chaque passe voit ce qui existe déjà, et les fichiers sont
    # fusionnés. L'utilisateur ne voit qu'UNE génération (la même carte, la même étape « The AI is writing »).
    # ------------------------------------------------------------------
    PASS_BRIEFS = {
        'foundation': (
            "PASSE {i}/{n} — SOCLE. Écris UNIQUEMENT : requirements.txt, .env.example, README.md, la configuration, "
            "app.py (ou main.py) avec la création de l'application, models.py (TOUS les modèles / tables), et l'arborescence. "
            "N'écris PAS encore les pages HTML ni les routes détaillées."),
        'backend': (
            "PASSE {i}/{n} — BACKEND. Écris UNIQUEMENT les routes / API, la logique métier, l'authentification, "
            "l'accès à la base de données et les intégrations. Utilise EXACTEMENT les modèles déjà écrits. "
            "N'écris PAS les pages HTML."),
        'frontend': (
            "PASSE {i}/{n} — PAGES. Écris UNIQUEMENT templates/ et static/ : toutes les pages, le dashboard, le CSS et le "
            "JavaScript, prêts à l'emploi et responsives. Appelle EXACTEMENT les routes et les noms de champs du backend déjà écrit."),
        'polish': (
            "PASSE {i}/{n} — FINITIONS. Vérifie la cohérence entre pages et backend (routes, noms de champs, imports, "
            "variables d'environnement). Renvoie UNIQUEMENT les fichiers que tu corriges ou complètes, en entier."),
    }
    PASS_STATE_CHARS = 36000

    @staticmethod
    def _passes_state(merged: Dict[str, dict]) -> str:
        """Ce qui existe déjà : liste complète des fichiers + contenu des plus importants (borné)."""
        if not merged:
            return ''
        lines = ["\n\nFICHIERS DÉJÀ ÉCRITS (ne les réécris pas, sauf si cette passe le demande) :"]
        lines += [f"- {p}" for p in merged]
        budget = ForgeEngine.PASS_STATE_CHARS
        order = sorted(merged.values(), key=lambda f: (0 if re.search(r'(models?|app|main|config|routes?)\.py$', f['path']) else 1,
                                                       len(f.get('content') or '')))
        for f in order:
            content = f.get('content') or ''
            if f.get('encoding') == 'base64' or len(content) > budget:
                continue
            lines.append(f"\n<<<EXISTING {f['path']}>>>\n{content}\n<<<END EXISTING>>>")
            budget -= len(content)
            if budget < 800:
                break
        return '\n'.join(lines)

    def _generate_in_passes(self, task_id: int, user_prompt: str, ctx: Optional[str], level: str,
                            model_id: Optional[str], passes: List[str], used: List[str],
                            avoid_models: Optional[list], resume_text: Optional[str]) -> Dict[str, Any]:
        import forge_jobs
        merged: Dict[str, dict] = {}
        first: Optional[Dict[str, Any]] = None
        n = len(passes)
        for i, name in enumerate(passes, 1):
            brief = self.PASS_BRIEFS.get(name, self.PASS_BRIEFS['backend']).format(i=i, n=n)
            sub_ctx = (ctx or '') + '\n\n' + brief + self._passes_state(merged)
            label = 'The AI is writing your project'      # une seule génération côté utilisateur : pas de « partie 2/4 »
            forge_jobs.set_phase(task_id, 'generating', label)
            forge_jobs.step(task_id, 'write', 'now', label)
            logger.info(f"🧩 Tâche {task_id}: passe {i}/{n} « {name} »")
            g = self.generate_code(
                user_prompt, sub_ctx, level, static_site=False, model_id=model_id,
                progress_cb=lambda chars, k: forge_jobs.progress(task_id, chars, k),
                text_cb=(lambda txt: forge_jobs.save_partial(task_id, txt)) if i == 1 else None,
                resume_text=resume_text if i == 1 else None, used_out=used, avoid_models=avoid_models)
            if i == 1:
                first = g
                if g.get('fallback'):                       # le socle lui-même est inutilisable : l'appelant gère l'échec
                    return g
            elif g.get('fallback') or not g.get('files'):
                logger.warning(f"⚠️ Tâche {task_id}: passe {i}/{n} « {name} » sans fichiers exploitables, on continue")
                continue
            for f in g.get('files') or []:
                if isinstance(f, dict) and f.get('path'):
                    merged[f['path']] = f                   # la passe suivante peut corriger un fichier précédent
        out = dict(first or {})
        out['files'] = list(merged.values())
        out['passes'] = n
        return out

    def _produce_project(self, task_id: int, user_prompt: str, project_context: Optional[str], level: str,
                         want_host: bool, model_id: Optional[str], checkpoint: Optional[dict],
                         passes: Optional[List[str]] = None):
        """
        Retourne (files, gen, erreur). erreur = None : le projet est prêt à être enregistré.

        1. génération (ou reprise d'un point de sauvegarde)
        2. réparations SÛRES sans IA (chemins, dossier racine, index.html, liens) -> forge_autofix
        3. tests + corrections par l'IA (forge_verifier)
        4. si le projet échoue encore : UN second essai complet avec un AUTRE modèle (FORGE_REGEN_ON_FAIL=0 pour désactiver)
        """
        import forge_jobs
        import forge_autofix
        report = forge_jobs.reporter(task_id)
        regen_on = (os.environ.get('FORGE_REGEN_ON_FAIL', '1').strip().lower() not in ('0', 'false', 'no', 'off'))
        max_attempts = 2 if regen_on else 1
        used: List[str] = []
        last_error = 'unknown problem'
        tried_twice = False

        for attempt in range(1, max_attempts + 1):
            ctx = project_context
            if attempt > 1:
                tried_twice = True
                ctx = (project_context or '') + self.RETRY_HINT.format(reason=re.sub(r'\s+', ' ', last_error)[:400])
                forge_jobs.set_phase(task_id, 'generating', 'Second try with another AI model')
                forge_jobs.step(task_id, 'write', 'now', 'Second try with another AI model')
                for k in ('check', 'open', 'look', 'fix', 'test'):
                    forge_jobs.step(task_id, k, 'todo', '')

            # ---------------- 1. génération ----------------
            if attempt == 1 and checkpoint and checkpoint.get('files'):
                # Reprise : le code était déjà généré, on ne le régénère PAS (aucun temps ni crédit perdu).
                logger.info(f"♻️ Tâche {task_id}: reprise depuis le point de sauvegarde ({len(checkpoint['files'])} fichiers)")
                gen = {'files': checkpoint['files'], 'project_name': checkpoint.get('project_name'),
                       'generation_level': level}
            else:
                logger.info(f"🤖 Generation du code (niveau: {level}, essai {attempt}) pour: {user_prompt[:100]}...")
                forge_jobs.step(task_id, 'write', 'now', 'The AI is preparing the code' if attempt == 1 else 'Second try with another AI model')
                if passes and len(passes) > 1 and not want_host:
                    gen = self._generate_in_passes(
                        task_id, user_prompt, ctx, level, model_id, passes, used,
                        (list(used) if attempt > 1 else None),
                        (checkpoint or {}).get('partial_text') if attempt == 1 else None)
                else:
                    gen = self.generate_code(
                        user_prompt, ctx, level, static_site=want_host, model_id=model_id,
                        progress_cb=lambda chars, n: forge_jobs.progress(task_id, chars, n),
                        text_cb=lambda txt: forge_jobs.save_partial(task_id, txt),
                        resume_text=(checkpoint or {}).get('partial_text') if attempt == 1 else None,
                        used_out=used, avoid_models=(list(used) if attempt > 1 else None))
            files = gen.get('files', [])

            # Mise en ligne demandée mais l'IA n'a pas renvoyé de vrai projet : on ne pousse pas un simple README.
            if want_host and gen.get('fallback'):
                last_error = f"the AI did not return a usable project ({gen.get('fallback_reason') or 'invalid answer'})"
                logger.error(f"❌ Tâche {task_id}: génération en échec (essai {attempt}): {last_error}")
                if attempt < max_attempts:
                    continue
                return [], gen, (f"The AI did not return a usable project: {gen.get('fallback_reason') or 'invalid answer'}. "
                                 "No credit was used: try again, or choose another model.")

            if not files:
                logger.warning("Aucun fichier genere, utilisation du projet par defaut")
                files = [{"path": "README.md", "content": f"# Mindus Project\n\nPrompt: {user_prompt}"}]

            # ---------------- 2. réparations sûres (sans IA) ----------------
            if not gen.get('fallback'):
                files, fix_notes, _left = forge_autofix.prepare_files(files)
                for n in fix_notes:
                    logger.info(f"🧹 Tâche {task_id}: {n}")
            else:
                fix_notes = []
            if want_host and not any(f['path'] == 'index.html' for f in files):
                last_error = 'the website has no "index.html" at the root of the project'
                logger.warning(f"⚠️ Tâche {task_id}: {last_error} (essai {attempt})")
                if attempt < max_attempts:
                    continue
                return [], gen, (f"The project did not pass the automated tests: {last_error}. "
                                 "Nothing was pushed or published and no credit was used: try again, or choose another model.")

            logger.info(f"📁 Fichiers generes: {len(files)}")
            for f in files:
                logger.info(f"   📄 {f['path']}")

            # Point de sauvegarde : à partir d'ici le code ne peut plus être perdu.
            forge_jobs.checkpoint_files(task_id, files, gen.get('project_name'))
            # Détail affiché dans l'interface : fichiers écrits, images créées par le système, autres corrections
            img_notes = [n for n in fix_notes if n.startswith('Created image')]
            other_notes = [n for n in fix_notes if not n.startswith('Created image')]
            detail = f"{len(files)} file(s) written"
            if img_notes:
                names = ', '.join(n.split(' ')[2] for n in img_notes[:4]) + ('…' if len(img_notes) > 4 else '')
                detail += f" · {len(img_notes)} missing image(s) created automatically ({names})"
            if other_notes:
                detail += f" · {len(other_notes)} fix(es)"
            forge_jobs.step(task_id, 'write', 'done', detail)

            # ---------------- 2b. images garanties (sans IA) : jamais d'image cassée, minimum 5 par site ----------------
            try:
                import site_images
                if any(f.get('path') == 'index.html' for f in files):
                    files, img_fix = site_images.ensure_images(files)
                    import site_kit
                    files, kit_fix = site_kit.apply_kit(files)       # design pro + anti-débordement, sans IA
                    img_fix = list(img_fix) + list(kit_fix)
                    if img_fix:
                        logger.info(f"🖼️ Tâche {task_id}: {'; '.join(img_fix)}")
                        forge_jobs.checkpoint_files(task_id, files, gen.get('project_name'))
            except Exception as ie:
                logger.warning(f"Images de la tâche {task_id}: étape ignorée ({ie})")

            # ---------------- 3. tests de bout en bout ----------------
            passed, message = True, ''
            try:
                import forge_verifier
                if forge_verifier.enabled() and not gen.get('fallback'):
                    forge_jobs.set_phase(task_id, 'verifying', 'Testing your project before saving it')
                    vres = forge_verifier.verify_and_repair(
                        files, user_prompt, ask_ai=self.make_ask_ai(model_id, fast=bool(want_host)),
                        report=report, model_id=model_id,
                        kind='web' if want_host else 'auto')
                    if vres.get('files') is not files:
                        files = vres['files']
                        forge_jobs.checkpoint_files(task_id, files, gen.get('project_name'))
                    if not vres.get('passed'):
                        passed, message = False, vres.get('message') or 'unknown problem'
                else:
                    for k in ('check', 'open', 'look', 'fix'):
                        forge_jobs.step(task_id, k, 'skipped', 'Automatic tests are turned off')
            except Exception as ve:                       # un bug du vérificateur ne doit JAMAIS bloquer la tâche
                logger.error(f"Vérification de la tâche {task_id} en erreur (ignorée): {ve}", exc_info=True)

            # ---------------- 3b. le BACKEND est exécuté (test local isolé) ----------------
            # Le projet est installé dans un environnement neuf, le serveur démarre et chaque page est appelée ;
            # les erreurs (démarrage, dépendances, erreurs 500) sont lues dans les logs et corrigées par l'IA AVANT l'envoi.
            if passed and not gen.get('fallback'):
                try:
                    files, b_ok, b_msg = self._backend_check(task_id, files, user_prompt, model_id, report, gen)
                    if not b_ok:
                        passed, message = False, b_msg
                except Exception as be:                 # un bug du test du backend ne doit JAMAIS bloquer la tâche
                    logger.error(f"Test du backend de la tâche {task_id} en erreur (ignoré): {be}", exc_info=True)
                    forge_jobs.step(task_id, 'test', 'skipped', 'Backend test stopped unexpectedly')

            if passed:
                return files, gen, None

            last_error = message
            try:
                import forge_verifier
                strict = forge_verifier.strict()
            except Exception:
                strict = True
            if not strict:
                logger.warning(f"⚠️ Tâche {task_id}: tests non réussis, FORGE_VERIFY_STRICT=0 : push quand même")
                return files, gen, None
            logger.error(f"❌ Tâche {task_id}: le projet ne passe pas les tests (essai {attempt}): {message}")
            if attempt < max_attempts:
                continue

        return [], {}, ("The project did not pass the automated tests, even after the AI tried to fix it"
                        + (" and after a second try with another AI model" if tried_twice else '')
                        + f": {last_error}. Nothing was pushed or published and no credit was used: "
                          "try again, or choose another model.")

    def _backend_check(self, task_id: int, files: List[Dict], brief: str, model_id: Optional[str], report, gen: dict):
        """
        Exécute le backend généré (backend_sandbox) et fait corriger les erreurs par l'IA (backend_repair).
        Retourne (fichiers, ok, message). FORGE_BACKEND_TEST_STRICT=1 : un backend qui échoue encore est refusé
        (nouvel essai avec un autre modèle) ; 0 (défaut) : il est poussé, et le docteur de déploiement continue
        de corriger à partir des logs de Render.
        """
        import forge_jobs
        import project_inspector
        import backend_sandbox
        import backend_repair
        if project_inspector.has_index(files):
            report('test', 'skipped', 'Static website: there is no backend to run')
            return files, True, ''
        plan = project_inspector.inspect_project(files)
        if not plan.get('ok') and project_inspector.looks_like_backend(files):
            # Code serveur présent mais aucun point d'entrée démarrable (app.py / main.py / wsgi.py...) :
            # le système l'ajoute lui-même, pour que le projet soit PRÊT À L'EMPLOI (jamais poussé tel quel).
            fixed, note = project_inspector.ensure_entrypoint(files)
            if note:
                files = fixed
                forge_jobs.checkpoint_files(task_id, files, gen.get('project_name'))
                report('test', 'now', 'Added the missing start file: ' + note)
                logger.info(f"🔧 Tâche {task_id}: point d'entrée réparé ({note})")
                plan = project_inspector.inspect_project(files)
            if not plan.get('ok'):
                # Dernier recours : l'IA écrit le point d'entrée (app.py + requirements.txt), puis on recontrôle.
                try:
                    import backend_repair
                    issue = {'level': 'blocking', 'where': 'app.py', 'source': 'backend', 'key': 'backend:no-entrypoint',
                             'message': (plan.get('reason') or 'no start file') + ' Create app.py with a module-level object named '
                                        '`app` (Flask or FastAPI) that serves the whole project, and list every dependency in requirements.txt.'}
                    new_files, _summary, _touched = backend_repair.repair_backend(files, [issue], brief, self.make_ask_ai(model_id))
                    if new_files and project_inspector.inspect_project(new_files).get('ok'):
                        files = new_files
                        forge_jobs.checkpoint_files(task_id, files, gen.get('project_name'))
                        plan = project_inspector.inspect_project(files)
                except Exception as ee:
                    logger.warning(f"Tâche {task_id}: réparation IA du point d'entrée impossible: {ee}")
        if not plan.get('ok'):
            report('test', 'skipped', 'No backend detected in this project')
            return files, True, ''
        forge_jobs.set_phase(task_id, 'verifying', 'Running your backend on a test server before saving it')
        res = backend_repair.test_and_repair(files, brief, self.make_ask_ai(model_id), report=report)
        if res.get('files') is not files and res.get('fixed'):
            files = res['files']
            forge_jobs.checkpoint_files(task_id, files, gen.get('project_name'))
        if res.get('ran') and not res.get('passed'):
            strict = os.environ.get('FORGE_BACKEND_TEST_STRICT', '0').strip().lower() in ('1', 'true', 'yes', 'on')
            if strict:
                return files, False, res.get('message') or 'the backend does not start'
            logger.warning(f"⚠️ Tâche {task_id}: le backend a encore un défaut après correction (poussé quand même): {res.get('message')}")
        return files, True, ''

    def execute_forge_async(self, app, task_id: int, user_prompt: str, platform: str, 
                            repo_name: str, access_token: str, workspace: str = None,
                            project_context: Optional[str] = None,
                            branch: str = "main",
                            generation_level: str = 'fast',
                            host_site: Optional[bool] = None,
                            model_id: Optional[str] = None,
                            resume: bool = False,
                            provider: Optional[str] = None,
                            static_site: Optional[bool] = None) -> None:
        """
        Moteur d'execution asynchrone principal.
        
        Args:
            app: Instance de l'application Flask
            task_id: ID de la tâche
            user_prompt: Prompt de l'utilisateur
            platform: Plateforme Git (github, gitlab, bitbucket)
            repo_name: Nom du dépôt
            access_token: Token d'accès OAuth
            workspace: Workspace pour Bitbucket (détecté automatiquement s'il est absent)
            project_context: Contexte du projet
            branch: Branche cible
            generation_level: Niveau de génération ('fast', 'pro', 'advanced')
            host_site: True = génère ET met en ligne ; False = génère seulement ;
                       None (défaut) = le système lit le texte de l'utilisateur et décide.
            provider: hébergeur choisi (render, vercel, netlify, cloudflare) ; None = celui nommé dans la demande,
                      sinon le premier hébergeur connecté par l'utilisateur.
            static_site: True = le projet est TOUJOURS écrit comme un site statique prêt à héberger (index.html à la
                         racine, HTML/CSS/JS seulement), même si la mise en ligne n'est pas demandée tout de suite
                         (chat : le bouton « Héberger » de la carte le mettra en ligne plus tard, sans l'IA).
                         None (défaut) = comme host_site.
        """
        # ============================================================
        # INTENTION : génération seule, ou génération + mise en ligne ?
        # ============================================================
        want_host = False
        hosting_provider = (provider or '').strip().lower() or None
        try:
            from hosting_intent import detect_hosting_intent, detect_provider, HOSTING_GENERATION_HINT
            want_host = bool(host_site) if host_site is not None else detect_hosting_intent(user_prompt)
            want_static = bool(static_site) if static_site is not None else want_host
            if want_static:
                project_context = (project_context or '') + HOSTING_GENERATION_HINT
            if want_host and not hosting_provider:
                hosting_provider = detect_provider(user_prompt)
        except Exception as e:
            want_static = bool(static_site) if static_site is not None else want_host
            logger.warning(f"Détection d'intention d'hébergement indisponible: {e}")
        logger.info(f"🎯 Tâche {task_id}: mise en ligne {'DEMANDÉE' if want_host else 'non demandée'}"
                    f"{' chez ' + hosting_provider if (want_host and hosting_provider) else ''}"
                    f"{' (site statique prêt à héberger)' if want_static else ''}")

        # ============================================================
        # SÉCURITÉ: Valider le niveau de génération
        # ============================================================
        try:
            validated_level = self._validate_level(generation_level)
        except Exception as e:                      # ne jamais laisser le thread mourir avant d'avoir mis la tâche à jour
            logger.error(f"Niveau de génération illisible ({e}), 'fast' utilisé")
            validated_level = 'fast'
        if validated_level != generation_level:
            logger.warning(f"⚠️ Niveau de génération invalide pour la tâche {task_id}: '{generation_level}', utilisation de '{validated_level}'")
        
        logger.info(f"⚙️ [ASYNC START] Tache {task_id} (niveau: {validated_level})")
        platform = (platform or 'github').lower()
        
        with app.app_context():
            import forge_jobs
            heartbeat = forge_jobs.start_heartbeat(app, 'forge', task_id)   # prouve que le travail est vivant
            forge_jobs.ensure_steps(task_id, forge_jobs.steps_for('generate', bool(want_host)))   # étapes visibles
            try:
                from models import db, ForgeTask, UserPersonalToken
                from payments_handlers import get_user_credits, use_forge_credit
                import git_providers
                
                task = ForgeTask.query.get(task_id)
                user_id = task.user_id if task else None
                checkpoint = forge_jobs.load(task_id) if resume else None
                git_label = git_providers.PLATFORM_LABELS.get(platform, platform)
                
                if task:
                    task.status = 'processing'
                    db.session.commit()
                forge_jobs.set_phase(task_id, 'generating',
                                     'Resuming after an interruption' if resume else 'The AI is preparing the code')
                
                logger.info(f"Execution asynchrone {task_id} ({platform}/{repo_name})")
                
                if user_id:
                    try:    # plafonds de dépense IA (par utilisateur et global) + suivi du coût de cette tâche
                        import ai_cost
                        _budget_ok, _budget_msg = ai_cost.check_budget(user_id)
                        if not _budget_ok:
                            self._fail_task(task_id, user_id, repo_name, _budget_msg)
                            return
                        ai_cost.begin(user_id, 'forge_generate', ref=task_id)
                    except Exception as _cost_err:
                        logger.debug(f"suivi du coût indisponible: {_cost_err}")

                user_pat_token = None
                
                if user_id:
                    credits_before = get_user_credits(user_id)
                    import credits_wallet as _cw
                    if credits_before < _cw.action_cost('forge_generate') and not _cw._skip(user_id, 'forge_generate'):
                        logger.warning(f"⚠️ Pas de credits user {user_id}")
                        self._fail_task(task_id, user_id, repo_name, 'No forge credits remaining')
                        return
                    logger.info(f"💰 Credits avant: {credits_before}")
                
                if user_id:
                    try:
                        from handlers import get_user_pat_token
                        user_pat_token = get_user_pat_token(user_id, platform) or user_pat_token
                        if user_pat_token:
                            logger.info(f"📦 Token {platform} (personnel/plugin) trouve")
                    except Exception as e:
                        logger.warning(f"Impossible PAT: {e}")
                
                # Reprise après redémarrage : pas de session, on utilise le token personnel de l'utilisateur.
                if not access_token and user_pat_token:
                    access_token = user_pat_token
                # Reprise : l'hébergeur et l'espace de travail choisis au départ sont relus dans l'état durable.
                if checkpoint:
                    saved = (checkpoint.get('params') or {})
                    hosting_provider = hosting_provider or (saved.get('provider') or '').strip().lower() or None
                    workspace = workspace or saved.get('workspace')

                # ---------- code généré, réparé, testé (et au besoin régénéré par un autre modèle) ----------
                # want_static : le projet DOIT être un site statique (index.html à la racine...), qu'il soit
                # hébergé tout de suite (want_host) ou plus tard par le bouton « Héberger » de la carte.
                try:      # projet avec backend : passes demandées par le planificateur du chat (sinon génération simple)
                    saved_passes = ((forge_jobs.load(task_id) or {}).get('params') or {}).get('passes') or None
                except Exception:
                    saved_passes = None
                files, gen, produce_error = self._produce_project(
                    task_id, user_prompt, project_context, validated_level, want_static, model_id, checkpoint,
                    passes=saved_passes)
                if produce_error:
                    self._fail_task(task_id, user_id, repo_name, produce_error)
                    return

                # Nom RÉEL du dépôt : jamais « temp » (un seul dépôt fourre-tout) mais le nom du projet.
                requested_repo_name = repo_name
                repo_name = self._resolve_repo_name(task_id, repo_name, gen.get('project_name'), platform,
                                                    access_token, user_pat_token, workspace)

                forge_jobs.set_phase(task_id, 'saving', f'Saving your code to {git_label}')
                forge_jobs.step(task_id, 'save', 'now', f'Saving your code to {git_label}')
                
                # Push
                result = None
                commit_msg = f"Mindus AI Forge ({validated_level}): {user_prompt[:40]}"
                
                if platform == "github":
                    user_res = requests.get(
                        "https://api.github.com/user", 
                        headers={"Authorization": f"token {access_token}"},
                        timeout=10
                    )
                    owner = user_res.json().get("login", repo_name) if user_res.status_code == 200 else repo_name
                    
                    result = self.push_to_github(
                        access_token, owner, repo_name, files, branch, commit_msg,
                        user_pat_token=user_pat_token
                    )
                elif platform == "gitlab":
                    result = self.push_to_gitlab(
                        access_token, repo_name, files, branch, commit_msg,
                        user_pat_token=user_pat_token
                    )
                elif platform == "bitbucket":
                    result = self.push_to_bitbucket(
                        access_token, workspace, repo_name, files, branch, commit_msg,
                        user_pat_token=user_pat_token
                    )
                else:
                    raise Exception(f"Plateforme non supportee: {platform}")
                
                # Mise à jour et notification
                if result and result.get("success"):
                    repo_full = (result.get('repo') or repo_name)
                    forge_jobs.step(task_id, 'save', 'done',
                                    f"{len(files)} file(s) saved to your {git_label} repository ({repo_full})")
                    checkpoint = forge_jobs.load(task_id) or checkpoint
                    already_charged = bool((checkpoint or {}).get('charged'))
                    if user_id and not already_charged:
                        # Crédits selon la complexité : nombre de fichiers et volume de code généré.
                        from forge_credits import estimate_credits_for_files, charge_credits
                        cost = estimate_credits_for_files(files)
                        charge = charge_credits(user_id, cost, action='forge_generate')
                        forge_jobs.mark_charged(task_id)          # jamais débité deux fois, même après une reprise
                        credits_remaining = get_user_credits(user_id)
                        logger.info(f"💰 {charge['charged']}/{cost} crédit(s) déduit(s) "
                                    f"({len(files)} fichiers), restant: {credits_remaining}")
                    
                    task = ForgeTask.query.get(task_id)
                    if task:
                        task.status = 'completed'
                        task.files_count = len(files)
                        task.completed_at = datetime.utcnow()
                        task.repository_name = repo_name
                        task.repository_url = self._repo_web_url(platform, result, repo_name)   # lien affiché dans la carte
                        db.session.commit()
                    
                    # Créer une notification de succès
                    if user_id:
                        self._create_forge_notification(
                            user_id=user_id,
                            task_id=task_id,
                            repo_name=repo_name,
                            success=True,
                            files_count=len(files)
                        )
                    
                    logger.info(f"✅ Tache {task_id} terminee avec {len(files)} fichiers (niveau: {validated_level})")

                    # ========================================================
                    # MISE EN LIGNE (uniquement si l'utilisateur l'a demandée).
                    # Ne peut jamais faire échouer la tâche : le code est déjà
                    # généré et poussé sur le dépôt Git de l'utilisateur.
                    # ========================================================
                    if want_host and user_id:
                        try:
                            from hosting_service import host_forge_project, pick_provider
                            from hosting_providers import PROVIDER_LABELS
                            from models_hosting import HostedSite
                            if HostedSite.query.filter_by(forge_task_id=task_id).first():
                                logger.info(f"🌐 Tâche {task_id}: site déjà créé avant l'interruption, pas de doublon")
                                forge_jobs.step(task_id, 'host', 'done', 'The site was already created')
                                raise _AlreadyHosted()
                            chosen = pick_provider(user_id, hosting_provider)
                            host_label = PROVIDER_LABELS.get(chosen, chosen)
                            forge_jobs.set_phase(task_id, 'hosting', f'Creating your site on {host_label} and putting it online')
                            forge_jobs.step(task_id, 'host', 'now',
                                            f'Creating your site on {host_label} and building it' +
                                            (' (1 to 3 min)' if chosen == 'render' else ' (a few seconds)'))
                            # La carte Forge envoie souvent repository_name='temp' : on prend alors
                            # le nom de projet choisi par l'IA pour nommer le site.
                            generic_names = {'', 'temp', 'tmp', 'test', 'project', 'mindus_project', 'mindus-project'}
                            name_hint = repo_name
                            if (requested_repo_name or '').strip().lower() in generic_names:
                                name_hint = gen.get('project_name') or repo_name
                            site = host_forge_project(
                                app, user_id, task_id, name_hint, files,
                                github_token=access_token if platform == 'github' else None,
                                provider=chosen,
                            )
                            if site is not None:
                                logger.info(f"🌐 Hébergement tâche {task_id}: {site.status} {site.public_url or ''}")
                                if site.status == 'live' and site.public_url:
                                    forge_jobs.step(task_id, 'host', 'done', f'Your site is online on {PROVIDER_LABELS.get(site.provider, site.provider)}')
                                    # Test final de l'adresse PUBLIQUE (page, feuilles de style, scripts)
                                    forge_jobs.step(task_id, 'live', 'now', 'Opening the public address')
                                    try:
                                        import forge_verifier
                                        lv = forge_verifier.check_live(site.public_url)
                                        forge_jobs.step(task_id, 'live', 'done' if lv['ok'] else 'failed',
                                                        'The live site answers correctly' if lv['ok']
                                                        else '; '.join(lv['problems'])[:200])
                                    except Exception as le:
                                        forge_jobs.step(task_id, 'live', 'skipped', 'Live test unavailable')
                                        logger.warning(f"Test du site en ligne impossible: {le}")
                                else:
                                    forge_jobs.step(task_id, 'host', 'failed',
                                                    (site.error_message or 'Deployment failed')[:200])
                            else:
                                forge_jobs.step(task_id, 'host', 'failed', 'Could not create the site')
                        except _AlreadyHosted:
                            pass
                        except Exception as he:
                            logger.error(f"🌐 Hébergement tâche {task_id} en erreur (tâche conservée): {he}")
                else:
                    error = result.get("error", "Push failed") if result else "Internal error"
                    forge_jobs.step(task_id, 'save', 'failed', str(error)[:200])
                    self._fail_task(task_id, user_id, repo_name, error)
                    logger.error(f"❌ Tache {task_id} echouee: {error}")
                    
            except Exception as e:
                logger.error(f"❌ Exception critique tache {task_id}: {e}")
                import traceback
                traceback.print_exc()
                try:
                    from models import db, ForgeTask
                    db.session.rollback()
                    task = ForgeTask.query.get(task_id)
                    if task:
                        task.status = 'failed'
                        task.error_message = str(e)
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    
                    # Créer une notification d'échec
                    if task and task.user_id:
                        self._create_forge_notification(
                            user_id=task.user_id,
                            task_id=task_id,
                            repo_name=repo_name,
                            success=False
                        )
                except Exception as dbe:
                    logger.error(f"Erreur mise a jour PostgreSQL: {dbe}")
            finally:
                try:
                    import ai_cost
                    ai_cost.end()                    # ferme le suivi du coût de cette tâche
                except Exception:
                    pass
                heartbeat.set()                      # arrête le battement de cœur
                forge_jobs.finish(task_id)           # terminée (réussie ou échouée) : ne sera jamais reprise

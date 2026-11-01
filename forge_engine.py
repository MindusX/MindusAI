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
"""

import os
import json
import logging
import requests
import re
import time
import base64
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
FORGE_MAX_TOKENS_SITE = 16000
FORGE_SITE_BUDGET = 360           # 6 minutes maximum, tous essais confondus (avant : 25 min)
FORGE_SITE_CALL_TIMEOUT = 200
FORGE_SITE_FIRST_TOKEN_S = 60
FORGE_SITE_STALL_S = 35
FORGE_SITE_MAX_MODELS = 4
# Modèles rapides d'abord (les modèles « réfléchis » comme Gemini 2.5 Pro sont lents et inutiles pour un site).
SITE_MODEL_PREFERENCE = [
    'gemini-2.5-flash', 'gpt-4.1-mini', 'claude-haiku-4.5', 'gpt-4o-mini',
    'gpt-4.1', 'gpt-4o', 'claude-sonnet-4.5',
    'free-qwen-2.5-coder-32b', 'free-llama-3.3-70b', 'free-gemini-2.5-flash-lite',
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
        if requested_id and requested_id != 'auto' and requested_id in by_id:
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
            if resp.status_code != 200:
                raise _HttpError(resp.status_code, resp.text[:300])
            ctype = (resp.headers.get('Content-Type') or '').lower()
            if 'text/event-stream' not in ctype:           # le fournisseur répond sans streaming
                text, truncated = self._extract_text(resp.json())
                if on_text and text:
                    on_text(text)
                return text, ('length' if truncated else 'stop')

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
                                max_models: Optional[int] = None) -> str:
        """
        MÊME chemin que le chat : model_catalog (clés API dans les variables d'environnement).

        - STREAMING : on voit arriver le texte ; un modèle muet ou bloqué est abandonné en 35-60 s
          (au lieu de 300 s) et le modèle suivant prend le relais.
        - Réponse coupée par la limite de sortie : poursuivie automatiquement (max_continuations).
        - fast_sites : modèles rapides d'abord, budget total réduit (un site simple = quelques dizaines de secondes).
        - resume_text : texte déjà écrit avant une interruption du serveur ; on le POURSUIVT au lieu de recommencer.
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

        for model in chain:
            if time.time() > deadline:
                attempts.append("temps maximum atteint")
                break
            if tried >= models_cap:
                break
            cfg = get_provider_config(model['id'])
            if not cfg or not cfg.get('is_available') or cfg['name'] in dead_providers:
                continue
            tried += 1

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
                    if self._json_complete(resume_text) and _has_required(resume_text, require):
                        logger.info("[Forge] ♻️ reprise : la réponse sauvegardée était déjà complète")
                        return resume_text
                    logger.info(f"[Forge] ♻️ reprise : poursuite de {len(resume_text)} caractères avec {model['id']}")
                    more = self._continue_generation(cfg, headers, messages, resume_text, tokens, per_call_timeout,
                                                     deadline, max_continuations, emit, first_token_s, stall_s)
                    if more and self._json_complete(more) and _has_required(more, require):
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
                    attempts.append(f"{model['id']}: HTTP {e.code} {body}")
                    logger.warning(f"[Forge] {attempts[-1]}")
                    if e.code in (401, 403):
                        dead_providers.add(cfg['name'])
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
                                model_id: Optional[str] = None, **catalog_opts) -> str:
        """
        Appelle l'IA. Ordre :
          1. model_catalog (même chemin que le chat, clés en variables d'environnement)
          2. ancienne chaîne en base (api_providers_handlers.call_with_fallback), en dernier recours
        """
        messages = [
            {"role": "system", "content": FORGE_SYSTEM_PROMPT},
            {"role": "user", "content": prompt}
        ]

        # 1) Chemin du chat
        text = self._call_via_model_catalog(messages, model_id=model_id, max_tokens=max_tokens,
                                            timeout=timeout, error_out=error_out, **catalog_opts)
        if text:
            return text

        # 2) Ancien système (providers en base)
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
        resume_text: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Genere la structure du code.
        VERSION CORRIGÉE: Garde les noms de fichiers EXACTEMENT comme donnés par l'IA.
        AUCUN RENOMMAGE AUTOMATIQUE.
        
        Args:
            user_prompt: La description du projet
            project_context: Contexte supplémentaire du projet
            generation_level: Niveau de génération ('fast', 'pro', 'advanced')
        """
        # ============================================================
        # SÉCURITÉ: Valider le niveau de génération
        # ============================================================
        validated_level = self._validate_level(generation_level)
        if validated_level != generation_level:
            logger.warning(f"⚠️ Niveau de génération invalide: '{generation_level}', utilisation de '{validated_level}'")
        
        fail_reason = None
        try:
            # Construire le prompt complet avec le niveau validé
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
            # Site statique : modèles rapides, sortie plus courte, budget de 6 min. Autres projets : réglages larges.
            response = self._call_api_with_fallback(
                full_prompt, feature='forge',
                max_tokens=FORGE_MAX_TOKENS_SITE if static_site else FORGE_MAX_TOKENS,
                timeout=FORGE_SITE_CALL_TIMEOUT if static_site else FORGE_TIMEOUT,
                error_out=api_err, model_id=model_id,
                fast_sites=bool(static_site), progress_cb=progress_cb, text_cb=text_cb,
                resume_text=resume_text
            )
            
            if not response:
                logger.warning("Aucune reponse de l'API, utilisation du projet par defaut")
                return self._default_project(
                    user_prompt, f"Aucune réponse de l'API ({api_err[0][:600] if api_err else 'erreur inconnue'})")
            
            start = response.find('{')
            end = response.rfind('}')
            if start != -1 and end != -1:
                json_str = response[start:end+1]
                json_str = re.sub(r'```json\s*', '', json_str)
                json_str = re.sub(r'```\s*', '', json_str)
                json_str = json_str.strip()
                
                try:
                    try:
                        result = json.loads(json_str)
                    except json.JSONDecodeError:
                        # Réponse coupée ? On récupère les fichiers COMPLETS déjà reçus.
                        result = self._salvage_json(json_str)
                        if result is None:
                            raise
                        logger.warning(f"⚠️ JSON tronqué : {len(result['files'])} fichier(s) complet(s) récupéré(s)")
                    
                    if 'files' not in result or not isinstance(result['files'], list):
                        result['files'] = []
                        logger.warning("La reponse ne contient pas de liste 'files'")
                    
                    # ============================================================
                    # VALIDATION UNIQUEMENT - PAS DE RENOMMAGE
                    # On garde les chemins EXACTEMENT comme fournis par l'IA
                    # ============================================================
                    valid_files = []
                    generic_names_count = 0
                    
                    for f in result.get('files', []):
                        if isinstance(f, dict) and f.get('path') and f.get('content') is not None:
                            path = str(f.get('path'))
                            content = str(f.get('content'))
                            
                            # Détecter les noms génériques (warning seulement, pas de renommage)
                            if re.match(r'^file_\d+\.\w+$', path) or re.match(r'^script_\d+\.\w+$', path):
                                generic_names_count += 1
                                logger.warning(f"⚠️ Nom generique detecte (mais conserve tel quel): {path}")
                            
                            # Validation basique: pas de chemins dangereux
                            if '..' in path or path.startswith('/'):
                                logger.warning(f"⚠️ Chemin suspect ignore: {path}")
                                continue
                            
                            # GARDER LE NOM EXACT DONNÉ PAR L'IA
                            valid_files.append({
                                "path": path,      # CONSERVATION STRICTE
                                "content": content
                            })
                            logger.info(f"📄 Fichier conserve tel quel: {path}")
                    
                    if valid_files:
                        result['files'] = valid_files
                        
                        if 'project_name' not in result:
                            result['project_name'] = "mindus_project"
                        
                        logger.info(f"✅ Generation terminee: {len(result['files'])} fichiers crees (noms originaux conserves)")
                        if generic_names_count > 0:
                            logger.warning(f"   ⚠️ Attention: {generic_names_count} fichier(s) avec nom generique detecte(s) mais conserves")
                        
                        # Log de tous les fichiers pour debug
                        for f in result['files']:
                            logger.info(f"   📄 {f['path']}")
                        
                        # Ajouter le niveau de génération aux métadonnées
                        result['generation_level'] = validated_level
                        
                        return result
                    else:
                        logger.warning("Aucun fichier valide trouve dans la reponse")
                        
                except json.JSONDecodeError as je:
                    fail_reason = "Réponse de l'IA illisible ou coupée (JSON invalide) : le site est probablement trop long pour ce modèle."
                    logger.error(f"Echec du decodage JSON: {je}")
                    logger.error(f"JSON string (debut): {json_str[:500]}")
            else:
                fail_reason = "L'IA n'a pas répondu au format JSON attendu."
                logger.warning("Aucun objet JSON trouve dans la reponse")
                logger.warning(f"Reponse (debut): {response[:500]}")
            
            return self._default_project(user_prompt, fail_reason)
            
        except Exception as e:
            logger.error(f"Erreur dans generate_code: {e}")
            import traceback
            traceback.print_exc()
            return self._default_project(user_prompt, f"Erreur pendant la génération : {e}")
    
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
                return {"success": True, "commit_sha": commit_final_res.json()["sha"]}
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
        """Push vers GitLab."""
        try:
            effective_token = user_pat_token if user_pat_token else token
            
            if not effective_token:
                return {"success": False, "error": "Aucun token valide pour GitLab"}
            
            headers = {"Authorization": f"Bearer {effective_token}", "Content-Type": "application/json"}
            
            if '/' in project_id and not project_id.isdigit():
                namespace = project_id.split('/')[0]
                project_name = '/'.join(project_id.split('/')[1:])
            else:
                namespace = None
                project_name = project_id
            
            logger.info(f"📤 Push GitLab: namespace={namespace}, project_name={project_name}")
            
            # Récupérer ou créer le projet
            project_info = None
            project_found = False
            
            if namespace:
                encoded_path = quote(f"{namespace}/{project_name}", safe='')
                search_url = f"https://gitlab.com/api/v4/projects/{encoded_path}"
                search_res = requests.get(search_url, headers=headers, timeout=10)
                
                if search_res.status_code == 200:
                    project_info = search_res.json()
                    project_found = True
                    project_id = str(project_info.get('id'))
                    logger.info(f"✅ Projet existant: {project_info.get('path_with_namespace')}")
            
            if not project_found:
                list_url = "https://gitlab.com/api/v4/projects"
                list_params = {'search': project_name, 'per_page': 20}
                list_res = requests.get(list_url, headers=headers, params=list_params, timeout=10)
                
                if list_res.status_code == 200:
                    for p in list_res.json():
                        if p.get('name') == project_name or p.get('path') == project_name:
                            project_info = p
                            project_found = True
                            project_id = str(p.get('id'))
                            logger.info(f"✅ Projet trouve par recherche: {p.get('path_with_namespace')}")
                            break
            
            if not project_found:
                logger.info(f"📁 Creation du projet: {project_name}")
                create_url = "https://gitlab.com/api/v4/projects"
                project_data = {
                    "name": project_name,
                    "visibility": "private",
                    "description": "Genere par Mindus Forge"
                }
                
                create_res = requests.post(create_url, headers=headers, json=project_data, timeout=15)
                
                if create_res.status_code == 201:
                    project_info = create_res.json()
                    project_id = str(project_info.get('id'))
                    logger.info(f"✅ Projet cree: {project_info.get('path_with_namespace')}")
                elif create_res.status_code == 400:
                    error_data = create_res.json()
                    if 'has already been taken' in str(error_data):
                        alt_search = requests.get(
                            f"https://gitlab.com/api/v4/projects?search={quote(project_name, safe='')}",
                            headers=headers,
                            timeout=10
                        )
                        if alt_search.status_code == 200:
                            for p in alt_search.json():
                                if p.get('name') == project_name:
                                    project_info = p
                                    project_found = True
                                    project_id = str(p.get('id'))
                                    logger.info(f"✅ Projet existant trouve: {p.get('path_with_namespace')}")
                                    break
                        
                        if not project_found:
                            return {"success": False, "error": f"Le projet '{project_name}' existe deja"}
                    else:
                        return {"success": False, "error": f"Creation impossible: {create_res.text}"}
                else:
                    return {"success": False, "error": f"Creation impossible: {create_res.text}"}
            
            # Push des fichiers
            success_count = 0
            failed_files = []
            
            for file_data in files:
                file_path = file_data["path"]
                file_content = file_data["content"]
                encoded_path = quote(file_path, safe='')
                
                file_url = f"https://gitlab.com/api/v4/projects/{project_id}/repository/files/{encoded_path}"
                file_check = requests.head(file_url, headers=headers, params={'ref': branch}, timeout=10)
                file_exists = file_check.status_code == 200
                
                action = 'update' if file_exists else 'create'
                
                file_payload = {
                    "branch": branch,
                    "content": file_content,
                    "commit_message": f"{msg} - {file_path}",
                    "encoding": "text"
                }
                
                if action == 'create':
                    file_res = requests.post(file_url, headers=headers, json=file_payload, timeout=30)
                else:
                    file_res = requests.put(file_url, headers=headers, json=file_payload, timeout=30)
                
                if file_res.status_code in [200, 201]:
                    success_count += 1
                    logger.info(f"   ✅ {action}: {file_path}")
                else:
                    failed_files.append(file_path)
                    logger.error(f"   ❌ Echec {action}: {file_path}")
            
            if success_count == len(files):
                logger.info(f"✅ Push GitLab reussi: {success_count}/{len(files)} fichiers")
                return {"success": True, "files_count": success_count}
            elif success_count > 0:
                return {"success": True, "message": f"Partiel: {success_count}/{len(files)} fichiers", "files_count": success_count}
            else:
                return {"success": False, "error": "Echec du push GitLab"}
                
        except Exception as e:
            logger.error(f"Exception push_to_gitlab: {str(e)}")
            return {"success": False, "error": str(e)}

    def push_to_bitbucket(self, token: str, workspace: str, repo: str, files: List[Dict], 
                          branch: str = "main", msg: str = "AI Update",
                          user_pat_token: str = None) -> Dict:
        """Push vers Bitbucket."""
        try:
            effective_token = user_pat_token if user_pat_token else token
            
            if not effective_token:
                return {"success": False, "error": "Aucun token valide pour Bitbucket"}
            
            headers = {"Authorization": f"Bearer {effective_token}"}
            check_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}"
            check_res = requests.get(check_url, headers=headers, timeout=10)
            
            if check_res.status_code == 404:
                logger.info(f"Depot {workspace}/{repo} non trouve, creation...")
                create_url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}"
                repo_data = {
                    "scm": "git",
                    "is_private": True,
                    "project": {"key": "PROJ"}
                }
                create_res = requests.post(create_url, headers=headers, json=repo_data, timeout=15)
                if create_res.status_code not in [200, 201]:
                    return {"success": False, "error": f"Creation impossible: {create_res.text}"}
                logger.info(f"Depot {workspace}/{repo} cree")
            
            files_to_upload = []
            for f in files:
                files_to_upload.append(('files', (f['path'], f['content'].encode('utf-8'), 'application/octet-stream')))
            files_to_upload.append(('message', (None, msg)))
            files_to_upload.append(('branch', (None, branch)))
            
            url = f"https://api.bitbucket.org/2.0/repositories/{workspace}/{repo}/src"
            
            upload = requests.post(
                url,
                headers={"Authorization": f"Bearer {effective_token}"},
                files=files_to_upload,
                timeout=30
            )
            if upload.status_code == 201:
                logger.info(f"✅ Push Bitbucket reussi: {len(files)} fichiers")
                return {"success": True}
            
            logger.error(f"Bitbucket API Error: {upload.status_code}")
            return {"success": False, "error": f"Erreur Bitbucket: {upload.status_code}"}
        except Exception as e:
            logger.error(f"Exception push_to_bitbucket: {str(e)}")
            return {"success": False, "error": str(e)}

    def make_ask_ai(self, model_id: Optional[str] = None, fast: bool = False):
        """Fonction (messages, require) -> texte, utilisée par forge_verifier / repo_editor pour demander
        une correction à l'IA. Retourne '' si aucun modèle ne répond (jamais d'exception)."""
        def ask(messages, require, progress_cb=None):
            errs = []
            try:
                return self._call_via_model_catalog(
                    messages, model_id=model_id,
                    max_tokens=FORGE_MAX_TOKENS_SITE if fast else FORGE_MAX_TOKENS,
                    timeout=FORGE_SITE_CALL_TIMEOUT if fast else FORGE_TIMEOUT,
                    error_out=errs, require=require, progress_cb=progress_cb,
                    fast_sites=fast, total_budget=300) or ''
            except Exception as e:
                logger.warning(f"[Forge] demande de correction impossible: {e}")
                return ''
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

    def execute_forge_async(self, app, task_id: int, user_prompt: str, platform: str, 
                            repo_name: str, access_token: str, workspace: str = None,
                            project_context: Optional[str] = None,
                            branch: str = "main",
                            generation_level: str = 'fast',
                            host_site: Optional[bool] = None,
                            model_id: Optional[str] = None,
                            resume: bool = False) -> None:
        """
        Moteur d'execution asynchrone principal.
        
        Args:
            app: Instance de l'application Flask
            task_id: ID de la tâche
            user_prompt: Prompt de l'utilisateur
            platform: Plateforme (github, gitlab, bitbucket)
            repo_name: Nom du dépôt
            access_token: Token d'accès OAuth
            workspace: Workspace pour Bitbucket
            project_context: Contexte du projet
            branch: Branche cible
            generation_level: Niveau de génération ('fast', 'pro', 'advanced')
            host_site: True = génère ET met en ligne ; False = génère seulement ;
                       None (défaut) = le système lit le texte de l'utilisateur et décide.
        """
        # ============================================================
        # INTENTION : génération seule, ou génération + mise en ligne ?
        # ============================================================
        want_host = False
        try:
            from hosting_intent import detect_hosting_intent, HOSTING_GENERATION_HINT
            want_host = bool(host_site) if host_site is not None else detect_hosting_intent(user_prompt)
            if want_host:
                project_context = (project_context or '') + HOSTING_GENERATION_HINT
        except Exception as e:
            logger.warning(f"Détection d'intention d'hébergement indisponible: {e}")
        logger.info(f"🎯 Tâche {task_id}: mise en ligne {'DEMANDÉE' if want_host else 'non demandée'}")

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
        
        with app.app_context():
            import forge_jobs
            heartbeat = forge_jobs.start_heartbeat(app, 'forge', task_id)   # prouve que le travail est vivant
            forge_jobs.ensure_steps(task_id, forge_jobs.steps_for('generate', bool(want_host)))   # étapes visibles
            try:
                from models import db, ForgeTask, UserPersonalToken
                from payments_handlers import get_user_credits, use_forge_credit
                
                task = ForgeTask.query.get(task_id)
                user_id = task.user_id if task else None
                checkpoint = forge_jobs.load(task_id) if resume else None
                
                if task:
                    task.status = 'processing'
                    db.session.commit()
                forge_jobs.set_phase(task_id, 'generating',
                                     'Resuming after an interruption' if resume else 'The AI is preparing the code')
                
                logger.info(f"Execution asynchrone {task_id} ({platform}/{repo_name})")
                
                user_pat_token = None
                
                if user_id:
                    credits_before = get_user_credits(user_id)
                    if credits_before <= 0:
                        logger.warning(f"⚠️ Pas de credits user {user_id}")
                        if task:
                            task.status = 'failed'
                            task.error_message = 'No forge credits remaining'
                            task.completed_at = datetime.utcnow()
                            db.session.commit()
                        
                        # Créer une notification d'échec
                        self._create_forge_notification(
                            user_id=user_id,
                            task_id=task_id,
                            repo_name=repo_name,
                            success=False
                        )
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

                # Génération du code - LES NOMS SONT CONSERVÉS TELS QUELS
                if checkpoint and checkpoint.get('files'):
                    # Reprise : le code était déjà généré, on ne le régénère PAS (aucun temps ni crédit perdu).
                    logger.info(f"♻️ Tâche {task_id}: reprise depuis le point de sauvegarde ({len(checkpoint['files'])} fichiers)")
                    gen = {'files': checkpoint['files'], 'project_name': checkpoint.get('project_name'),
                           'generation_level': validated_level}
                else:
                    logger.info(f"🤖 Generation du code (niveau: {validated_level}) pour: {user_prompt[:100]}...")
                    forge_jobs.step(task_id, 'write', 'now', 'The AI is preparing the code')
                    gen = self.generate_code(
                        user_prompt, project_context, validated_level, static_site=want_host, model_id=model_id,
                        progress_cb=lambda chars, n: forge_jobs.progress(task_id, chars, n),
                        text_cb=lambda txt: forge_jobs.save_partial(task_id, txt),
                        resume_text=(checkpoint or {}).get('partial_text'))
                files = gen.get("files", [])

                # Mise en ligne demandée mais l'IA n'a pas renvoyé de vrai projet (réponse vide / JSON illisible) :
                # on échoue clairement, sans pousser un simple README ni consommer de crédit.
                if want_host and gen.get("fallback"):
                    logger.error(f"❌ Tâche {task_id}: génération en échec (projet de secours), mise en ligne annulée")
                    if task:
                        task.status = 'failed'
                        task.error_message = (f"L'IA n'a pas renvoyé de projet exploitable : {gen.get('fallback_reason') or 'réponse invalide'}. "
                                              "Aucun crédit n'a été utilisé : réessayez, ou choisissez un autre modèle.")[:1000]
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    if user_id:
                        self._create_forge_notification(user_id=user_id, task_id=task_id,
                                                        repo_name=repo_name, success=False)
                    return
                
                # Mise en ligne demandée mais pas d'index.html exploitable : une seconde tentative, plus directive.
                if want_host and files:
                    try:
                        from hosting_service import has_static_entry
                        if not has_static_entry(files):
                            logger.warning(f"⚠️ Tâche {task_id}: pas d'index.html à la racine, seconde tentative")
                            retry_prompt = (user_prompt + "\n\nIMPORTANT : ta réponse précédente ne contenait pas de fichier "
                                            "\"index.html\" à la racine. Recommence : site statique (HTML/CSS/JS), "
                                            "avec \"index.html\" exactement à la racine, sans framework ni backend.")
                            gen2 = self.generate_code(retry_prompt, project_context, validated_level, static_site=True, model_id=model_id)
                            files2 = gen2.get("files", [])
                            if not gen2.get("fallback") and has_static_entry(files2):
                                gen, files = gen2, files2
                    except Exception as re_err:
                        logger.warning(f"Seconde tentative impossible: {re_err}")
                
                if not files:
                    logger.warning("Aucun fichier genere, utilisation du projet par defaut")
                    files = [{"path": "README.md", "content": f"# Mindus Project\n\nPrompt: {user_prompt}"}]
                
                logger.info(f"📁 Fichiers generes: {len(files)}")
                for f in files:
                    logger.info(f"   📄 {f['path']} (conserve tel quel)")

                # Point de sauvegarde : à partir d'ici le code ne peut plus être perdu.
                forge_jobs.checkpoint_files(task_id, files, gen.get('project_name'))
                forge_jobs.step(task_id, 'write', 'done', f"{len(files)} file(s) written")

                # ========================================================
                # TEST DE BOUT EN BOUT AVANT TOUT PUSH : contrôle du code, ouverture dans un vrai navigateur
                # (ordinateur + téléphone), l'IA REGARDE les captures, corrige s'il le faut (forge_verifier.py).
                # Rien n'est poussé ni mis en ligne tant que ça ne passe pas.
                # ========================================================
                try:
                    import forge_verifier
                    if forge_verifier.enabled() and not gen.get('fallback'):
                        forge_jobs.set_phase(task_id, 'verifying', 'Testing your project before saving it')
                        vres = forge_verifier.verify_and_repair(
                            files, user_prompt, ask_ai=self.make_ask_ai(model_id, fast=bool(want_host)),
                            report=forge_jobs.reporter(task_id), model_id=model_id,
                            kind='web' if want_host else 'auto')
                        if vres.get('files') is not files:
                            files = vres['files']
                            forge_jobs.checkpoint_files(task_id, files, gen.get('project_name'))
                        if not vres.get('passed'):
                            if forge_verifier.strict():
                                logger.error(f"❌ Tâche {task_id}: le projet ne passe pas les tests ({vres.get('message')})")
                                if task:
                                    task.status = 'failed'
                                    task.error_message = (
                                        "The project did not pass the automated tests, even after the AI tried to fix it: "
                                        f"{vres.get('message') or 'unknown problem'}. "
                                        "Nothing was pushed or published and no credit was used: try again, or choose another model.")[:1000]
                                    task.completed_at = datetime.utcnow()
                                    db.session.commit()
                                if user_id:
                                    self._create_forge_notification(user_id=user_id, task_id=task_id,
                                                                    repo_name=repo_name, success=False)
                                return
                            logger.warning(f"⚠️ Tâche {task_id}: tests non réussis, FORGE_VERIFY_STRICT=0 : push quand même")
                    else:
                        for k in ('check', 'open', 'look', 'fix'):
                            forge_jobs.step(task_id, k, 'skipped', 'Automatic tests are turned off')
                except Exception as ve:                       # un bug du vérificateur ne doit JAMAIS bloquer la tâche
                    logger.error(f"Vérification de la tâche {task_id} en erreur (ignorée): {ve}", exc_info=True)

                forge_jobs.set_phase(task_id, 'saving', 'Saving your code to GitHub')
                forge_jobs.step(task_id, 'save', 'now', 'Saving your code to GitHub')
                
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
                    if not workspace:
                        raise Exception("Workspace requis pour Bitbucket")
                    result = self.push_to_bitbucket(
                        access_token, workspace, repo_name, files, branch, commit_msg,
                        user_pat_token=user_pat_token
                    )
                else:
                    raise Exception(f"Plateforme non supportee: {platform}")
                
                # Mise à jour et notification
                if result and result.get("success"):
                    forge_jobs.step(task_id, 'save', 'done', f"{len(files)} file(s) saved to your repository")
                    already_charged = bool((checkpoint or {}).get('charged'))
                    if user_id and not already_charged:
                        # Crédits selon la complexité : nombre de fichiers et volume de code généré.
                        from forge_credits import estimate_credits_for_files, charge_credits
                        cost = estimate_credits_for_files(files)
                        charge = charge_credits(user_id, cost)
                        forge_jobs.mark_charged(task_id)          # jamais débité deux fois, même après une reprise
                        credits_remaining = get_user_credits(user_id)
                        logger.info(f"💰 {charge['charged']}/{cost} crédit(s) déduit(s) "
                                    f"({len(files)} fichiers), restant: {credits_remaining}")
                    
                    if task:
                        task.status = 'completed'
                        task.files_count = len(files)
                        task.completed_at = datetime.utcnow()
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
                            from hosting_service import host_forge_project
                            from models_hosting import HostedSite
                            if HostedSite.query.filter_by(forge_task_id=task_id).first():
                                logger.info(f"🌐 Tâche {task_id}: site déjà créé avant l'interruption, pas de doublon")
                                forge_jobs.step(task_id, 'host', 'done', 'The site was already created')
                                raise _AlreadyHosted()
                            forge_jobs.set_phase(task_id, 'hosting', 'Creating your site and putting it online')
                            forge_jobs.step(task_id, 'host', 'now', 'Creating your site and building it (1 to 3 min)')
                            # La carte Forge envoie souvent repository_name='temp' : on prend alors
                            # le nom de projet choisi par l'IA pour nommer le site.
                            generic_names = {'', 'temp', 'tmp', 'test', 'project', 'mindus_project', 'mindus-project'}
                            name_hint = repo_name
                            if (repo_name or '').strip().lower() in generic_names:
                                name_hint = gen.get('project_name') or repo_name
                            site = host_forge_project(
                                app, user_id, task_id, name_hint, files,
                                github_token=access_token if platform == 'github' else None,
                            )
                            if site is not None:
                                logger.info(f"🌐 Hébergement tâche {task_id}: {site.status} {site.public_url or ''}")
                                if site.status == 'live' and site.public_url:
                                    forge_jobs.step(task_id, 'host', 'done', 'Your site is online')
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
                    if task:
                        task.status = 'failed'
                        task.error_message = error
                        task.completed_at = datetime.utcnow()
                        db.session.commit()
                    
                    # Créer une notification d'échec
                    if user_id:
                        self._create_forge_notification(
                            user_id=user_id,
                            task_id=task_id,
                            repo_name=repo_name,
                            success=False
                        )
                    
                    logger.error(f"❌ Tache {task_id} echouee: {error}")
                    
            except Exception as e:
                logger.error(f"❌ Exception critique tache {task_id}: {e}")
                import traceback
                traceback.print_exc()
                try:
                    from models import db, ForgeTask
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
                heartbeat.set()                      # arrête le battement de cœur
                forge_jobs.finish(task_id)           # terminée (réussie ou échouée) : ne sera jamais reprise

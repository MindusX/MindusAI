"""
provider_call.py — Un appel fournisseur IA fiable, utilisé par le chat API (api_chat.py).

• Adapte la requête à Groq (max_completion_tokens ; réglages de raisonnement GPT-OSS).
• Classe chaque échec (limite, taille, configuration, panne, délai, réponse vide) au lieu de tout confondre.
• Réessaie uniquement les pannes passagères, avec attente exponentielle + aléa, Retry-After et délai total borné.
• Journalise le statut et le message du fournisseur, sans clé, en-tête ni contenu envoyé par l'utilisateur.

Aucun débit ici : la facturation a lieu dans api_chat, une seule fois, après une réponse réussie.
"""
import logging
import os
import random
import re
import time

logger = logging.getLogger(__name__)

# Erreurs HTTP 400 dues à la GÉNÉRATION du modèle (et non à notre requête) : un nouvel essai peut réussir.
GENERATION_ERRORS = ('tool_use_failed', 'output_parse_failed', 'json_validate_failed')
_SECRET_RE = re.compile(r'(gsk_|sk-|Bearer\s+|org_|project_)[A-Za-z0-9_\-.]{6,}')


def _env_number(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


class ProviderFailure(Exception):
    """kind : rate_limit | too_large | bad_request | config | server | timeout | network | empty | not_configured."""

    def __init__(self, kind, provider_status=None, retry_after=None):
        super().__init__(kind)
        self.kind = kind
        self.provider_status = provider_status
        self.retry_after = retry_after


def sanitize(text, limit=300):
    return _SECRET_RE.sub(r'\1***', str(text or ''))[:limit].replace('\n', ' ')


def is_groq_gpt_oss(model):
    return model.get('provider') == 'groq' and 'gpt-oss' in str(model.get('provider_model'))


def adapt_payload(model, payload):
    """Copie du payload adaptée au fournisseur."""
    payload = dict(payload)
    if model.get('provider') != 'groq':
        return payload
    if 'max_tokens' in payload:                           # paramètre actuel de Groq
        payload['max_completion_tokens'] = payload.pop('max_tokens')
    if is_groq_gpt_oss(model):
        # La sortie est courte (2 048 jetons) : un raisonnement long la consomme et la réponse revient VIDE.
        effort = (os.environ.get('MINDUS_API_REASONING_EFFORT') or 'low').strip().lower()
        payload['reasoning_effort'] = effort if effort in ('low', 'medium', 'high') else 'low'
        payload['include_reasoning'] = False
    return payload


def _error_details(resp):
    """(type, code, message) depuis {"error": {...}}. Le reste du corps (ex. failed_generation) n'est jamais journalisé."""
    try:
        err = resp.json().get('error') or {}
        if isinstance(err, str):
            return '', '', err
        return str(err.get('type') or ''), str(err.get('code') or ''), str(err.get('message') or '')
    except Exception:
        return '', '', str(getattr(resp, 'text', '') or '')


def _retry_after(resp):
    headers = {str(k).lower(): v for k, v in dict(getattr(resp, 'headers', None) or {}).items()}
    try:
        return max(0.0, float(headers.get('retry-after')))
    except (TypeError, ValueError):
        return None


def classify_status(status, code, message):
    low = f'{code} {message}'.lower()
    if status == 413 or 'context_length_exceeded' in low or 'request too large' in low or 'reduce the length' in low:
        return 'too_large'
    if status == 429:
        return 'rate_limit'
    if status in (401, 403, 404) or 'model_decommissioned' in low or 'model_not_found' in low:
        return 'config'
    if status == 400 and code in GENERATION_ERRORS:
        return 'generation'
    if status in (408, 498) or status >= 500:
        return 'server'
    return 'bad_request'


def _read_answer(resp):
    """(texte, usage, finish_reason) ou ProviderFailure('empty')."""
    try:
        data = resp.json()
        choice = (data.get('choices') or [{}])[0]
        text = (choice.get('message') or {}).get('content') or ''
        if not text and data.get('content'):              # format Anthropic natif
            text = ''.join(b.get('text', '') for b in data['content'] if b.get('type') == 'text')
        finish = choice.get('finish_reason') or 'stop'
    except Exception:
        raise ProviderFailure('empty', 200)
    if not str(text).strip():
        logger.warning(f'[PROVIDER] réponse vide (finish_reason={sanitize(finish, 40)})')
        raise ProviderFailure('empty', 200)
    return str(text), (data.get('usage') or None), finish


def call(engine, model, messages, *, max_tokens, temperature, timeout, deadline, has_fallback=False,
         sleep=None, rng=random.random):
    """
    Appelle `model`. Retourne (texte, usage, finish_reason) ou lève ProviderFailure.
    deadline : instant (time.monotonic) au-delà duquel on n'attend ni ne réessaie plus.
    has_fallback : un autre modèle choisi par l'admin peut prendre le relais → pas d'attente sur une limite 429.
    """
    sleep = sleep or time.sleep
    attempts = max(1, int(_env_number('PROVIDER_MAX_ATTEMPTS', 3)))
    max_wait = _env_number('PROVIDER_MAX_WAIT_SECONDS', 20)
    empties = 0
    for attempt in range(1, attempts + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            raise ProviderFailure('timeout')
        try:
            req = engine._build_provider_request(model['id'], messages, temperature=temperature,
                                                 max_tokens=max_tokens, stream=False)
            if not req:
                raise ProviderFailure('not_configured')
            resp = engine.http_client.post(req['url'], json=adapt_payload(model, req['payload']),
                                           headers=req['headers'], timeout=min(timeout, remaining))
            if resp.status_code == 200:
                return _read_answer(resp)
            etype, code, message = _error_details(resp)
            retry_after = _retry_after(resp)
            logger.warning(f"[PROVIDER] {model['id']} essai {attempt}/{attempts} : HTTP {resp.status_code} "
                           f"type={sanitize(etype, 60)} code={sanitize(code, 60)} message={sanitize(message)}")
            failure = ProviderFailure(classify_status(resp.status_code, code, message), resp.status_code, retry_after)
        except ProviderFailure as e:
            failure = e
        except Exception as e:                            # httpx : délai, connexion, coupure…
            kind = 'timeout' if 'timeout' in type(e).__name__.lower() else 'network'
            logger.warning(f"[PROVIDER] {model['id']} essai {attempt}/{attempts} : {type(e).__name__} {sanitize(e, 160)}")
            failure = ProviderFailure(kind)

        retryable = failure.kind in ('server', 'network', 'timeout', 'generation', 'empty') \
            or (failure.kind == 'rate_limit' and not has_fallback)
        if failure.kind == 'empty':
            empties += 1
            retryable = empties < 2                       # une réponse vide répétée ne s'arrange pas
        delay = (2 ** (attempt - 1)) * (0.5 + rng())      # 0,5–1,5 s puis 1–3 s…
        if failure.retry_after is not None:
            delay = max(delay, failure.retry_after)
        if not retryable or attempt >= attempts or delay > max_wait or time.monotonic() + delay >= deadline - 1:
            raise failure
        sleep(delay)

"""
action_codes.py
===============
Code de confirmation par e-mail avant une ACTION SENSIBLE (aujourd'hui : création d'une clé API), pour TOUS les comptes
(e-mail, GitHub, GitLab, Bitbucket, Indpns) qui ont une adresse e-mail joignable.

Principe (même logique que la connexion, voir email_auth.py) :
  1. première requête sans code -> un code à 6 chiffres est envoyé, la requête répond « code_required » ;
  2. deuxième requête avec le code -> l'action est exécutée.
Le code n'est jamais stocké en clair : la session (cookie signé) ne garde qu'une empreinte HMAC liée au compte, à l'action et à
SES paramètres (nom + permissions de la clé) : un code ne peut donc servir qu'à la clé demandée. Valable 10 min, 5 essais.

Adresse utilisée : custom_email si elle existe, sinon l'e-mail du compte, SAUF les adresses factices fabriquées à la connexion
OAuth (…@users.noreply.github.com, …@indpns.local, …@gitlab.com, …@bitbucket.org, …@mindusforge.dev) : sans adresse réelle,
aucun code n'est possible et l'action se fait sans code (le compte doit d'abord renseigner une adresse).

Désactivable : EMAIL_ACTION_CODE=0. Sans e-mails configurés (mailer.is_configured() faux) : aucune confirmation demandée.
"""
import hashlib
import hmac
import json
import logging
import os
import time
from typing import Optional, Tuple

from flask import current_app, session

import mailer
from email_auth import LIMITER, generate_login_code, mask_email, normalize_email

logger = logging.getLogger(__name__)

CODE_TTL = 600
RESEND_WAIT = 30
MAX_TRIES = 5
PLACEHOLDER_DOMAINS = {'users.noreply.github.com', 'indpns.local', 'gitlab.com', 'bitbucket.org', 'mindusforge.dev'}
ACTION_LABELS = {'apikey': 'create an API key'}


def target_email(user) -> Optional[str]:
    """Adresse réelle où envoyer le code, ou None."""
    custom = normalize_email(getattr(user, 'custom_email', None) or '')
    if custom:
        return custom
    email = normalize_email(getattr(user, 'email', None) or '')
    if not email:
        return None
    domain = email.rsplit('@', 1)[1]
    if domain in PLACEHOLDER_DOMAINS or 'noreply' in domain:
        return None
    return email


def required_for(user) -> bool:
    if os.environ.get('EMAIL_ACTION_CODE', '').strip().lower() in ('0', 'false', 'no', 'off'):
        return False
    return bool(user and mailer.is_configured() and target_email(user))


def masked_target(user) -> str:
    return mask_email(target_email(user) or '')


def _key(purpose: str) -> str:
    return f'action_code:{purpose}'


def _ctx(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def _digest(user_id: int, purpose: str, ctx: str, code: str, expires: int) -> str:
    msg = f"{purpose}:{user_id}:{ctx}:{code}:{expires}".encode('utf-8')
    return hmac.new(current_app.config['SECRET_KEY'].encode('utf-8'), msg, hashlib.sha256).hexdigest()


def issue(user, purpose: str, payload: dict, logo_url: str = '') -> Tuple[str, int]:
    """Envoie un code. Retourne ('sent'|'wait'|'rate'|'failed', secondes avant un nouvel envoi)."""
    now = int(time.time())
    ctx = _ctx(payload)
    pending = session.get(_key(purpose))
    if isinstance(pending, dict) and pending.get('c') == ctx and now < int(pending.get('x', 0)):
        left = RESEND_WAIT - (now - int(pending.get('s', 0)))
        if left > 0:
            return 'wait', left                          # code déjà envoyé à l'instant : pas de doublon
    if not LIMITER.allow(f'act-send:{user.id}', 5, 3600):
        return 'rate', 0
    code = generate_login_code()
    expires = now + CODE_TTL
    if not mailer.send_action_code_email(target_email(user), getattr(user, 'first_name', '') or '', code,
                                         ACTION_LABELS.get(purpose, 'confirm this action'), CODE_TTL // 60, logo_url):
        return 'failed', 0
    session[_key(purpose)] = {'h': _digest(user.id, purpose, ctx, code, expires), 'x': expires, 's': now, 'c': ctx, 'a': 0}
    session.modified = True
    return 'sent', RESEND_WAIT


def check(user, purpose: str, payload: dict, raw_code: str) -> str:
    """'ok' | 'invalid' | 'expired' | 'rate'. Un code réussi est consommé."""
    pending = session.get(_key(purpose))
    if not isinstance(pending, dict) or int(time.time()) > int(pending.get('x', 0)):
        session.pop(_key(purpose), None)
        return 'expired'
    if not LIMITER.allow(f'act-try:{user.id}', 8, 600):
        return 'rate'
    code = ''.join(str(raw_code or '').split())
    if not (code.isdigit() and len(code) == 6):
        return 'invalid'
    expected = _digest(user.id, purpose, _ctx(payload), code, int(pending['x']))
    if hmac.compare_digest(expected, str(pending.get('h', ''))):
        session.pop(_key(purpose), None)
        return 'ok'
    pending['a'] = int(pending.get('a', 0)) + 1
    if pending['a'] >= MAX_TRIES:
        session.pop(_key(purpose), None)
        return 'expired'
    session[_key(purpose)] = pending
    session.modified = True
    return 'invalid'

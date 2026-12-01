"""
google_auth.py — Créer un compte / se connecter à Mindus Forge avec Google (OpenID Connect, code + PKCE).

Les routes /auth/google et /auth/google/callback sont dans routes.py (comme pour Indpns, GitHub…).
Ce module contient tout le reste : configuration, URL d'autorisation, échange du code, profil.
Tout se règle par VARIABLES D'ENVIRONNEMENT : rien à modifier dans le code pour changer de projet Google,
de domaine ou de permissions.

────────────────────────────────────────────────────────────────────────────
VARIABLES D'ENVIRONNEMENT (Render)
────────────────────────────────────────────────────────────────────────────
  OBLIGATOIRES
    GOOGLE_CLIENT_ID        ID client OAuth Google (…apps.googleusercontent.com)
    GOOGLE_CLIENT_SECRET    secret client OAuth Google (GOCSPX-…)

  RECOMMANDÉES (valeur déjà correcte par défaut grâce à BASE_URL / OAUTH_REDIRECT_BASE = https://forge.indpns.com)
    GOOGLE_REDIRECT_URI     https://forge.indpns.com/auth/google/callback
                            (doit être IDENTIQUE à l'« URI de redirection autorisé » dans Google Cloud)

  FACULTATIVES — pour piloter Google plus tard sans toucher au code
    GOOGLE_SCOPES           permissions SUPPLÉMENTAIRES, séparées par des espaces (ex. « https://www.googleapis.com/auth/drive.file »).
                            « openid email profile » est toujours demandé.
    GOOGLE_ACCESS_TYPE      « online » (défaut) ou « offline » : offline renvoie un refresh_token, indispensable pour appeler
                            les API Google plus tard quand l'utilisateur n'est plus connecté.
    GOOGLE_PROMPT           « select_account » (défaut), « consent » (redemande l'accord ; force un refresh_token), « none »…
    GOOGLE_HOSTED_DOMAIN    ex. « monentreprise.com » : n'accepte que les comptes Google Workspace de ce domaine.
    GOOGLE_AUTHORIZE_URL / GOOGLE_TOKEN_URL / GOOGLE_USERINFO_URL   adresses Google (valeurs officielles par défaut).

────────────────────────────────────────────────────────────────────────────
RÈGLES DE SÉCURITÉ
────────────────────────────────────────────────────────────────────────────
  • Flux « code d'autorisation » + PKCE (S256) + paramètre `state` (anti-CSRF) : le secret ne quitte jamais le serveur.
  • Seules les adresses e-mail VÉRIFIÉES par Google sont acceptées (sinon quelqu'un pourrait se faire passer pour
    le propriétaire d'une adresse).
  • L'identité du compte est (plateforme « google », identifiant Google `sub`), jamais l'adresse e-mail : un compte Google
    ne peut donc pas « prendre » un compte existant. Si l'adresse est déjà utilisée par un autre compte,
    la création est refusée (erreur email_in_use), comme pour les autres plateformes.
"""
import logging
import re
from urllib.parse import urlencode

import requests

logger = logging.getLogger(__name__)

PLATFORM = 'google'
DEFAULT_AUTHORIZE_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
DEFAULT_TOKEN_URL = 'https://oauth2.googleapis.com/token'
DEFAULT_USERINFO_URL = 'https://openidconnect.googleapis.com/v1/userinfo'
BASE_SCOPES = ('openid', 'email', 'profile')
PUBLIC_BASE_FALLBACK = 'https://forge.indpns.com'     # URL officielle de Mindus Forge

# Entrée de OAUTH_CONFIG (handlers.py) : valeurs par défaut ; apply_config() la complète depuis l'environnement.
OAUTH_DEFAULTS = {
    'authorize_url': DEFAULT_AUTHORIZE_URL,
    'token_url': DEFAULT_TOKEN_URL,
    'userinfo_url': DEFAULT_USERINFO_URL,
    'scope': ' '.join(BASE_SCOPES),
    'client_id': None,
    'client_secret': None,
    'is_oidc': True,
    'use_pkce': True,
    'id_token_claim': 'sub',
}


# ============================================================
# CONFIGURATION
# ============================================================
def load_env_config(environ):
    """Lit les variables GOOGLE_* (dict `environ`) et retourne la configuration normalisée. Fonction pure (testable)."""
    def get(name, default=''):
        return (environ.get(name) or default).strip()

    extra = [s for s in re.split(r'[\s,]+', get('GOOGLE_SCOPES')) if s]
    scopes = list(BASE_SCOPES) + [s for s in extra if s not in BASE_SCOPES]
    access_type = get('GOOGLE_ACCESS_TYPE', 'online').lower()
    if access_type not in ('online', 'offline'):
        access_type = 'online'
    return {
        'client_id': get('GOOGLE_CLIENT_ID') or None,
        'client_secret': get('GOOGLE_CLIENT_SECRET') or None,
        'redirect_uri': get('GOOGLE_REDIRECT_URI') or None,
        'authorize_url': get('GOOGLE_AUTHORIZE_URL', DEFAULT_AUTHORIZE_URL),
        'token_url': get('GOOGLE_TOKEN_URL', DEFAULT_TOKEN_URL),
        'userinfo_url': get('GOOGLE_USERINFO_URL', DEFAULT_USERINFO_URL),
        'scopes': scopes,
        'access_type': access_type,
        'prompt': get('GOOGLE_PROMPT', 'select_account'),
        'hosted_domain': get('GOOGLE_HOSTED_DOMAIN').lower() or None,
    }


def configure_app(app, environ):
    """Copie la configuration Google dans app.config (appelé par app.py au démarrage)."""
    cfg = load_env_config(environ)
    app.config['GOOGLE_CLIENT_ID'] = cfg['client_id']
    app.config['GOOGLE_CLIENT_SECRET'] = cfg['client_secret']
    app.config['GOOGLE_REDIRECT_URI'] = cfg['redirect_uri']
    app.config['GOOGLE_AUTHORIZE_URL'] = cfg['authorize_url']
    app.config['GOOGLE_TOKEN_URL'] = cfg['token_url']
    app.config['GOOGLE_USERINFO_URL'] = cfg['userinfo_url']
    app.config['GOOGLE_SCOPES'] = ' '.join(cfg['scopes'])
    app.config['GOOGLE_ACCESS_TYPE'] = cfg['access_type']
    app.config['GOOGLE_PROMPT'] = cfg['prompt']
    app.config['GOOGLE_HOSTED_DOMAIN'] = cfg['hosted_domain']
    return cfg


def apply_config(app, oauth_config):
    """Met à jour oauth_config['google'] (OAUTH_CONFIG de handlers.py) depuis app.config."""
    entry = oauth_config.setdefault(PLATFORM, dict(OAUTH_DEFAULTS))
    entry['client_id'] = app.config.get('GOOGLE_CLIENT_ID')
    entry['client_secret'] = app.config.get('GOOGLE_CLIENT_SECRET')
    for key, cfg_key in (('authorize_url', 'GOOGLE_AUTHORIZE_URL'), ('token_url', 'GOOGLE_TOKEN_URL'),
                         ('userinfo_url', 'GOOGLE_USERINFO_URL'), ('scope', 'GOOGLE_SCOPES')):
        if app.config.get(cfg_key):
            entry[key] = app.config[cfg_key]


def is_configured(app):
    return bool(app.config.get('GOOGLE_CLIENT_ID') and app.config.get('GOOGLE_CLIENT_SECRET'))


def redirect_uri(app):
    """URI de redirection envoyée à Google : GOOGLE_REDIRECT_URI, sinon <adresse publique>/auth/google/callback."""
    explicit = app.config.get('GOOGLE_REDIRECT_URI')
    if explicit:
        return explicit
    base = (app.config.get('OAUTH_REDIRECT_BASE') or app.config.get('BASE_URL') or PUBLIC_BASE_FALLBACK).rstrip('/')
    return f'{base}/auth/google/callback'


def status(app):
    """Diagnostic sans secret (journal de démarrage)."""
    cid = app.config.get('GOOGLE_CLIENT_ID') or ''
    return {
        'configured': is_configured(app),
        'client_id': (cid[:14] + '...') if len(cid) > 14 else ('***' if cid else None),
        'redirect_uri': redirect_uri(app),
        'scopes': app.config.get('GOOGLE_SCOPES') or ' '.join(BASE_SCOPES),
        'access_type': app.config.get('GOOGLE_ACCESS_TYPE') or 'online',
        'prompt': app.config.get('GOOGLE_PROMPT') or 'select_account',
        'hosted_domain': app.config.get('GOOGLE_HOSTED_DOMAIN'),
        'missing': [n for n in ('GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET') if not app.config.get(n)],
    }


# ============================================================
# FLUX OAUTH
# ============================================================
def build_authorize_url(app, state, code_challenge):
    """URL vers laquelle rediriger l'utilisateur (page de choix du compte Google)."""
    scopes = app.config.get('GOOGLE_SCOPES') or ' '.join(BASE_SCOPES)
    params = {
        'client_id': app.config['GOOGLE_CLIENT_ID'],
        'redirect_uri': redirect_uri(app),
        'response_type': 'code',
        'scope': scopes,
        'state': state,
        'code_challenge': code_challenge,
        'code_challenge_method': 'S256',
        'access_type': app.config.get('GOOGLE_ACCESS_TYPE') or 'online',
        'include_granted_scopes': 'true',
    }
    prompt = app.config.get('GOOGLE_PROMPT')
    if prompt:
        params['prompt'] = prompt
    hd = app.config.get('GOOGLE_HOSTED_DOMAIN')
    if hd:
        params['hd'] = hd
    return f"{app.config.get('GOOGLE_AUTHORIZE_URL') or DEFAULT_AUTHORIZE_URL}?{urlencode(params)}"


def exchange_code(app, code, code_verifier):
    """Échange le code contre des jetons. Retourne (tokens, None) ou (None, message d'erreur sans secret)."""
    data = {
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': redirect_uri(app),
        'client_id': app.config.get('GOOGLE_CLIENT_ID'),
        'client_secret': app.config.get('GOOGLE_CLIENT_SECRET'),
        'code_verifier': code_verifier,
    }
    if not data['client_id'] or not data['client_secret']:
        return None, 'GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET not configured'
    try:
        resp = requests.post(app.config.get('GOOGLE_TOKEN_URL') or DEFAULT_TOKEN_URL, data=data,
                             headers={'Accept': 'application/json'}, timeout=30)
        if resp.status_code != 200:
            # Le corps de la réponse Google ne contient pas de secret, mais on le tronque.
            return None, f'Google /token returned {resp.status_code}: {resp.text[:200]}'
        tokens = resp.json()
        if not tokens.get('access_token'):
            return None, 'Google response without access_token'
        return tokens, None
    except Exception as e:
        return None, f'{type(e).__name__}: {e}'


def normalize_profile(info, hosted_domain=None):
    """
    Profil Google (/userinfo) → format commun de Mindus Forge.
    Retourne (user_data, None) ou (None, code_erreur) avec code ∈ {userinfo_error, email_not_verified, domain_not_allowed}.
    Fonction pure (testable).
    """
    sub = (info or {}).get('sub')
    if not sub:
        return None, 'userinfo_error'
    email = str(info.get('email') or '').strip().lower()
    verified = info.get('email_verified')
    if isinstance(verified, str):
        verified = verified.strip().lower() == 'true'
    if not email or not verified:
        return None, 'email_not_verified'
    if hosted_domain:
        domain = email.rsplit('@', 1)[-1]
        if domain != hosted_domain and str(info.get('hd') or '').lower() != hosted_domain:
            return None, 'domain_not_allowed'
    username = re.sub(r'[^a-zA-Z0-9._-]', '', email.split('@')[0])[:60] or f'google_{sub}'
    return {
        'platform_id': str(sub),
        'username': username,
        'name': (info.get('name') or info.get('given_name') or username),
        'email': email,
        'avatar_url': info.get('picture'),
        'profile_url': None,
        'locale': info.get('locale'),
    }, None


def fetch_profile(app, access_token):
    """Appelle /userinfo puis normalise. Retourne (user_data, None) ou (None, code_erreur)."""
    try:
        resp = requests.get(app.config.get('GOOGLE_USERINFO_URL') or DEFAULT_USERINFO_URL,
                            headers={'Authorization': f'Bearer {access_token}'}, timeout=30)
        if resp.status_code != 200:
            logger.error(f'Google /userinfo HTTP {resp.status_code}')
            return None, 'userinfo_error'
        return normalize_profile(resp.json(), app.config.get('GOOGLE_HOSTED_DOMAIN'))
    except Exception as e:
        logger.error(f'Google /userinfo : {type(e).__name__}')
        return None, 'userinfo_error'

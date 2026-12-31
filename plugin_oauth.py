# -*- coding: utf-8 -*-
"""
plugin_oauth.py — Connexion des plugins « en un clic » (comme les apps de ChatGPT).

Au lieu de demander à l'utilisateur d'aller créer une clé API, le bouton « Install » ouvre une page de
connexion dédiée, puis la page d'autorisation OFFICIELLE de la plateforme (OAuth 2.0 « authorization code »
+ PKCE S256). L'utilisateur se connecte chez la plateforme, relit les permissions demandées, clique
« Autoriser » : Mindus Forge reçoit un jeton, le range dans user_plugin_connections et le renouvelle seul.

Pour qu'un plugin passe en mode « en un clic », il faut UNE fois (côté propriétaire de Mindus Forge) :
  1. créer une « OAuth app » chez la plateforme (liens dans LISEZMOI-IA-PLUGINS.md) ;
  2. y déclarer l'adresse de retour :   https://<ton-domaine>/api/plugins/oauth/callback/<slug>
  3. mettre l'identifiant et le secret dans Render → Environment :
        PLUGIN_OAUTH_<SLUG>_CLIENT_ID      PLUGIN_OAUTH_<SLUG>_CLIENT_SECRET
     (ex. PLUGIN_OAUTH_GITHUB_CLIENT_ID). Pour les plateformes d'une même famille on peut aussi utiliser
     GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET (Gmail, Drive, Agenda, Sheets), MICROSOFT_CLIENT_ID /
     MICROSOFT_CLIENT_SECRET (Outlook), ATLASSIAN_CLIENT_ID / ATLASSIAN_CLIENT_SECRET (Jira).
Tant que ce n'est pas fait, le plugin garde le mode « clé » guidé (la page de connexion ouvre directement
la bonne page de la plateforme avec les étapes) : rien ne casse.

Sécurité : paramètre `state` à usage unique lié à la session (10 min), PKCE S256, redirect_uri exacte, jetons
jamais journalisés, `return_to` limité aux chemins internes.
"""
import base64
import hashlib
import json
import logging
import os
import secrets
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx

logger = logging.getLogger(__name__)

STATE_TTL = 600          # 10 minutes pour terminer l'autorisation
HTTP_TIMEOUT = 20.0
GOOGLE = 'google'
MICROSOFT = 'microsoft'
ATLASSIAN = 'atlassian'


# ============================================================
# PROFILS : qui est connecté chez la plateforme ? (nom affiché, id, avatar)
# ============================================================
def _get(url: str, token: str, headers: Optional[dict] = None) -> dict:
    h = {'Authorization': f'Bearer {token}', 'Accept': 'application/json', 'User-Agent': 'MindusForge'}
    h.update(headers or {})
    r = httpx.get(url, headers=h, timeout=HTTP_TIMEOUT)
    r.raise_for_status()
    return r.json()


def _p_github(t, resp):
    d = _get('https://api.github.com/user', t)
    return {'account_id': str(d.get('id') or ''), 'account_name': '@' + (d.get('login') or ''), 'account_avatar': d.get('avatar_url')}


def _p_gitlab(t, resp):
    d = _get('https://gitlab.com/api/v4/user', t)
    return {'account_id': str(d.get('id') or ''), 'account_name': '@' + (d.get('username') or ''), 'account_avatar': d.get('avatar_url')}


def _p_bitbucket(t, resp):
    d = _get('https://api.bitbucket.org/2.0/user', t)
    return {'account_id': d.get('uuid') or '', 'account_name': d.get('display_name') or d.get('username') or '',
            'account_avatar': ((d.get('links') or {}).get('avatar') or {}).get('href')}


def _p_vercel(t, resp):
    d = _get('https://api.vercel.com/login/oauth/userinfo', t)
    return {'account_id': d.get('sub') or '', 'account_name': d.get('preferred_username') or d.get('name') or d.get('email') or '',
            'account_avatar': d.get('picture')}


def _p_netlify(t, resp):
    d = _get('https://api.netlify.com/api/v1/user', t)
    return {'account_id': d.get('id') or '', 'account_name': d.get('email') or d.get('full_name') or '', 'account_avatar': d.get('avatar_url')}


def _p_supabase(t, resp):
    d = _get('https://api.supabase.com/v1/organizations', t)
    first = d[0] if isinstance(d, list) and d else {}
    return {'account_id': first.get('id') or '', 'account_name': first.get('name') or 'Supabase', 'account_avatar': None}


def _p_google(t, resp):
    d = _get('https://openidconnect.googleapis.com/v1/userinfo', t)
    return {'account_id': d.get('sub') or '', 'account_name': d.get('email') or d.get('name') or '', 'account_avatar': d.get('picture')}


def _p_microsoft(t, resp):
    d = _get('https://graph.microsoft.com/v1.0/me', t)
    return {'account_id': d.get('id') or '', 'account_name': d.get('mail') or d.get('userPrincipalName') or d.get('displayName') or '',
            'account_avatar': None}


def _p_slack(t, resp):
    team = (resp or {}).get('team') or {}
    return {'account_id': team.get('id') or '', 'account_name': team.get('name') or 'Slack', 'account_avatar': None}


def _p_discord(t, resp):
    d = _get('https://discord.com/api/users/@me', t)
    av = f"https://cdn.discordapp.com/avatars/{d.get('id')}/{d.get('avatar')}.png" if d.get('avatar') else None
    return {'account_id': d.get('id') or '', 'account_name': d.get('global_name') or d.get('username') or '', 'account_avatar': av}


def _p_notion(t, resp):
    r = resp or {}
    owner = ((r.get('owner') or {}).get('user') or {})
    return {'account_id': r.get('workspace_id') or '', 'account_name': r.get('workspace_name') or owner.get('name') or 'Notion',
            'account_avatar': r.get('workspace_icon')}


def _p_linear(t, resp):
    r = httpx.post('https://api.linear.app/graphql', headers={'Authorization': f'Bearer {t}', 'Content-Type': 'application/json'},
                   json={'query': '{ viewer { id name email } }'}, timeout=HTTP_TIMEOUT)
    r.raise_for_status()
    v = ((r.json() or {}).get('data') or {}).get('viewer') or {}
    return {'account_id': v.get('id') or '', 'account_name': v.get('email') or v.get('name') or 'Linear', 'account_avatar': None}


def _p_atlassian(t, resp):
    d = _get('https://api.atlassian.com/me', t)
    return {'account_id': d.get('account_id') or '', 'account_name': d.get('email') or d.get('name') or '', 'account_avatar': d.get('picture')}


def _p_asana(t, resp):
    u = (resp or {}).get('data') or {}
    return {'account_id': str(u.get('id') or ''), 'account_name': u.get('email') or u.get('name') or 'Asana', 'account_avatar': None}


def _p_hubspot(t, resp):
    d = _get('https://api.hubapi.com/oauth/v1/access-tokens/' + t, t)
    return {'account_id': str(d.get('hub_id') or ''), 'account_name': d.get('user') or d.get('hub_domain') or 'HubSpot', 'account_avatar': None}


def _p_airtable(t, resp):
    d = _get('https://api.airtable.com/v0/meta/whoami', t)
    return {'account_id': d.get('id') or '', 'account_name': d.get('email') or 'Airtable', 'account_avatar': None}


def _p_digitalocean(t, resp):
    info = (resp or {}).get('info') or {}
    return {'account_id': info.get('uuid') or '', 'account_name': info.get('email') or info.get('name') or 'DigitalOcean', 'account_avatar': None}


def _p_heroku(t, resp):
    d = _get('https://api.heroku.com/account', t, {'Accept': 'application/vnd.heroku+json; version=3'})
    return {'account_id': d.get('id') or '', 'account_name': d.get('email') or '', 'account_avatar': None}


# ============================================================
# REGISTRE DES FOURNISSEURS OAUTH
# ============================================================
# perms : phrases affichées sur la page de connexion (« Mindus Forge pourra… »), comme l'écran de consentement ChatGPT.
PROVIDERS: Dict[str, Dict[str, Any]] = {
    'github': dict(
        authorize_url='https://github.com/login/oauth/authorize', token_url='https://github.com/login/oauth/access_token',
        scopes=['repo', 'workflow', 'read:user', 'user:email'], pkce=True, profile=_p_github,
        perms=['See your repositories and profile', 'Create repositories, branches and pull requests for you', 'Update workflow files']),
    'gitlab': dict(
        authorize_url='https://gitlab.com/oauth/authorize', token_url='https://gitlab.com/oauth/token',
        scopes=['api', 'read_user'], pkce=True, profile=_p_gitlab,
        perms=['See your projects and profile', 'Create projects, branches and merge requests for you']),
    'bitbucket': dict(
        authorize_url='https://bitbucket.org/site/oauth2/authorize', token_url='https://bitbucket.org/site/oauth2/access_token',
        scopes=[], pkce=False, client_auth='basic', profile=_p_bitbucket,
        perms=['See your repositories and profile', 'Create repositories and branches for you']),
    'vercel': dict(
        authorize_url='https://vercel.com/oauth/authorize', token_url='https://api.vercel.com/login/oauth/token',
        scopes=['openid', 'email', 'profile', 'offline_access'], pkce=True, nonce=True, profile=_p_vercel,
        perms=['Know which Vercel account you use', 'Deploy your sites on your Vercel account']),
    'netlify': dict(
        authorize_url='https://app.netlify.com/authorize', token_url='https://api.netlify.com/oauth/token',
        scopes=[], pkce=False, profile=_p_netlify,
        perms=['See your Netlify sites', 'Create and deploy sites on your behalf']),
    'supabase': dict(
        authorize_url='https://api.supabase.com/v1/oauth/authorize', token_url='https://api.supabase.com/v1/oauth/token',
        scopes=[], pkce=True, client_auth='basic', profile=_p_supabase,
        perms=['See your Supabase organizations and projects', 'Manage projects on your behalf']),
    'digitalocean': dict(
        authorize_url='https://cloud.digitalocean.com/v1/oauth/authorize', token_url='https://cloud.digitalocean.com/v1/oauth/token',
        scopes=['read', 'write'], pkce=False, token_in_query=True, profile=_p_digitalocean,
        perms=['See your DigitalOcean resources', 'Create and update apps on your behalf']),
    'heroku': dict(
        authorize_url='https://id.heroku.com/oauth/authorize', token_url='https://id.heroku.com/oauth/token',
        scopes=['global'], pkce=False, profile=_p_heroku,
        perms=['See your Heroku apps', 'Deploy and configure apps on your behalf']),
    'slack': dict(
        authorize_url='https://slack.com/oauth/v2/authorize', token_url='https://slack.com/api/oauth.v2.access',
        scopes=['channels:read', 'channels:history', 'groups:read', 'chat:write', 'users:read'], scope_sep=',', pkce=False, profile=_p_slack,
        perms=['See channel names and recent messages', 'Post messages in channels where it is invited']),
    'discord': dict(
        authorize_url='https://discord.com/oauth2/authorize', token_url='https://discord.com/api/oauth2/token',
        scopes=['identify', 'guilds'], pkce=False, profile=_p_discord,
        perms=['Know your Discord username', 'See the servers you are in']),
    'notion': dict(
        authorize_url='https://api.notion.com/v1/oauth/authorize', token_url='https://api.notion.com/v1/oauth/token',
        scopes=[], extra_authorize={'owner': 'user'}, pkce=False, client_auth='basic', token_json=True, profile=_p_notion,
        perms=['Read the pages you choose to share', 'Create and update pages in your workspace']),
    'linear': dict(
        authorize_url='https://linear.app/oauth/authorize', token_url='https://api.linear.app/oauth/token',
        scopes=['read', 'write'], scope_sep=',', pkce=False, profile=_p_linear,
        perms=['See your issues and projects', 'Create and update issues']),
    'jira': dict(
        authorize_url='https://auth.atlassian.com/authorize', token_url='https://auth.atlassian.com/oauth/token', family=ATLASSIAN,
        scopes=['read:jira-work', 'write:jira-work', 'read:me', 'offline_access'], pkce=False, token_json=True,
        extra_authorize={'audience': 'api.atlassian.com', 'prompt': 'consent'}, profile=_p_atlassian,
        perms=['See your Jira issues', 'Create and update issues']),
    'asana': dict(
        authorize_url='https://app.asana.com/-/oauth_authorize', token_url='https://app.asana.com/-/oauth_token',
        scopes=[], pkce=False, profile=_p_asana,
        perms=['See your Asana tasks and projects', 'Create and update tasks']),
    'hubspot': dict(
        authorize_url='https://app.hubspot.com/oauth/authorize', token_url='https://api.hubapi.com/oauth/v1/token',
        scopes=['oauth', 'crm.objects.contacts.read', 'crm.objects.contacts.write'], pkce=False, profile=_p_hubspot,
        perms=['See your HubSpot contacts', 'Create and update contacts']),
    'airtable': dict(
        authorize_url='https://airtable.com/oauth2/v1/authorize', token_url='https://airtable.com/oauth2/v1/token',
        scopes=['data.records:read', 'data.records:write', 'schema.bases:read', 'user.email:read'], pkce=True, client_auth='basic',
        profile=_p_airtable, perms=['See your bases and records', 'Create and update records']),
    'outlook': dict(
        authorize_url='https://login.microsoftonline.com/common/oauth2/v2.0/authorize',
        token_url='https://login.microsoftonline.com/common/oauth2/v2.0/token', family=MICROSOFT,
        scopes=['offline_access', 'User.Read', 'Mail.ReadWrite', 'Mail.Send', 'Calendars.ReadWrite'], pkce=True, profile=_p_microsoft,
        perms=['Read your emails and calendar', 'Send emails and create events for you']),
}
_GOOGLE_COMMON = dict(authorize_url='https://accounts.google.com/o/oauth2/v2/auth', token_url='https://oauth2.googleapis.com/token',
                      family=GOOGLE, pkce=True, profile=_p_google,
                      extra_authorize={'access_type': 'offline', 'prompt': 'consent', 'include_granted_scopes': 'true'})
_G = 'https://www.googleapis.com/auth/'
for _slug, _scopes, _perms in [
    ('gmail', [_G + 'gmail.readonly', _G + 'gmail.send'], ['Read your emails', 'Send emails for you']),
    ('google_drive', [_G + 'drive.readonly', _G + 'drive.file'], ['See your Drive files', 'Create files for you']),
    ('google_calendar', [_G + 'calendar'], ['See your calendar', 'Create and edit events']),
    ('google_sheets', [_G + 'spreadsheets'], ['Read your spreadsheets', 'Edit and add rows']),
    ('firebase', [_G + 'cloud-platform', _G + 'firebase'], ['See your Firebase projects', 'Deploy sites to Firebase Hosting']),
    ('gcp', [_G + 'cloud-platform'], ['See your Google Cloud projects', 'Deploy services on your behalf']),
]:
    PROVIDERS[_slug] = dict(_GOOGLE_COMMON, scopes=['openid', 'email', 'profile'] + _scopes, perms=_perms)


# ============================================================
# IDENTIFIANTS (variables d'environnement) + ADRESSE DE RETOUR
# ============================================================
def _env(*names: str) -> str:
    for n in names:
        v = (os.environ.get(n) or '').strip()
        if v:
            return v
    return ''


DEDICATED_APP_ONLY = ("github", "bitbucket")


def client_credentials(slug: str) -> Tuple[str, str]:
    cfg = PROVIDERS.get(slug) or {}
    up = slug.upper()
    fam = (cfg.get('family') or '').upper()
    if slug in DEDICATED_APP_ONLY:
        # Le plugin a sa propre application : celle de connexion au site (GITHUB_CLIENT_ID) n'est configurée que pour
        # /auth/github/callback, et le plugin demande des permissions différentes.
        # Les deux variables viennent de la même application : jamais de mélange identifiant / secret.
        return _env(f'PLUGIN_OAUTH_{up}_CLIENT_ID'), _env(f'PLUGIN_OAUTH_{up}_CLIENT_SECRET')
    cid = _env(f'PLUGIN_OAUTH_{up}_CLIENT_ID', f'{up}_CLIENT_ID', f'{fam}_CLIENT_ID' if fam else '')
    sec = _env(f'PLUGIN_OAUTH_{up}_CLIENT_SECRET', f'{up}_CLIENT_SECRET', f'{fam}_CLIENT_SECRET' if fam else '')
    if not cid and fam:
        cid = _env(f'PLUGIN_OAUTH_{fam}_CLIENT_ID')
        sec = sec or _env(f'PLUGIN_OAUTH_{fam}_CLIENT_SECRET')
    return cid, sec


def is_available(slug: str) -> bool:
    """La plateforme sait faire du OAuth (même si le propriétaire ne l'a pas encore configurée)."""
    return slug in PROVIDERS


def is_ready(slug: str) -> bool:
    """Prêt : identifiant + secret présents → le bouton Install fait le « en un clic »."""
    if slug not in PROVIDERS:
        return False
    cid, sec = client_credentials(slug)
    return bool(cid and sec)


def redirect_uri(slug: str, host_url: str = '') -> str:
    base = _env('PLUGIN_OAUTH_BASE_URL', 'PUBLIC_BASE_URL') or (host_url or '')
    base = base.rstrip('/')
    if base.startswith('http://') and 'localhost' not in base and '127.0.0.1' not in base:
        base = 'https://' + base[len('http://'):]        # Render est derrière un proxy : on veut toujours https
    return f'{base}/api/plugins/oauth/callback/{slug}'


def setup_report(host_url: str = '') -> List[Dict[str, Any]]:
    """Pour le propriétaire : pour chaque plateforme, est-ce prêt ? quelle adresse de retour déclarer ?"""
    out = []
    for slug, cfg in sorted(PROVIDERS.items()):
        up = slug.upper()
        out.append({'slug': slug, 'ready': is_ready(slug), 'redirect_uri': redirect_uri(slug, host_url),
                    'env': [f'PLUGIN_OAUTH_{up}_CLIENT_ID', f'PLUGIN_OAUTH_{up}_CLIENT_SECRET'],
                    'family_env': ([f"{cfg['family'].upper()}_CLIENT_ID", f"{cfg['family'].upper()}_CLIENT_SECRET"] if cfg.get('family') else []),
                    'scopes': cfg.get('scopes') or []})
    return out


# ============================================================
# ÉTAPE 1 : construire l'adresse d'autorisation (state + PKCE)
# ============================================================
def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode('ascii')


def safe_return_to(value: Optional[str]) -> str:
    v = (value or '').strip()
    if v.startswith('/') and not v.startswith('//') and '\\' not in v and len(v) < 200:
        return v
    return '/plugins'


def start_authorization(session_obj, user_id: int, slug: str, host_url: str, return_to: str = '/plugins',
                        popup: bool = True) -> str:
    """Retourne l'adresse de la page d'autorisation de la plateforme. Stocke state + verifier dans la session."""
    cfg = PROVIDERS.get(slug)
    if not cfg:
        raise ValueError('oauth_unavailable')
    cid, _ = client_credentials(slug)
    if not cid:
        raise ValueError('oauth_not_configured')

    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)[:96]
    pending = dict(session_obj.get('plugin_oauth') or {})
    now = int(time.time())
    pending = {k: v for k, v in pending.items() if now - int(v.get('ts', 0)) < STATE_TTL}      # purge des anciens
    while len(pending) >= 6:
        pending.pop(sorted(pending, key=lambda k: pending[k].get('ts', 0))[0])
    pending[state] = {'slug': slug, 'uid': user_id, 'verifier': verifier, 'ts': now,
                      'ret': safe_return_to(return_to), 'popup': bool(popup)}
    session_obj['plugin_oauth'] = pending

    params: Dict[str, str] = {'client_id': cid, 'redirect_uri': redirect_uri(slug, host_url), 'response_type': 'code', 'state': state}
    scopes = cfg.get('scopes') or []
    if scopes:
        params['scope'] = (cfg.get('scope_sep') or ' ').join(scopes)
    if cfg.get('pkce'):
        params['code_challenge'] = _b64url(hashlib.sha256(verifier.encode('ascii')).digest())
        params['code_challenge_method'] = 'S256'
    if cfg.get('nonce'):
        params['nonce'] = secrets.token_urlsafe(16)
    params.update(cfg.get('extra_authorize') or {})
    sep = '&' if '?' in cfg['authorize_url'] else '?'
    return cfg['authorize_url'] + sep + urlencode(params)


# ============================================================
# ÉTAPE 2 : retour de la plateforme → échange du code contre un jeton
# ============================================================
class OAuthError(Exception):
    def __init__(self, code: str, message: str = ''):
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def _parse_token_response(r: httpx.Response) -> Dict[str, Any]:
    try:
        data = r.json()
    except Exception:
        data = dict(x.split('=', 1) for x in (r.text or '').split('&') if '=' in x)      # anciens fournisseurs : x-www-form-urlencoded
    if r.status_code >= 400 or not isinstance(data, dict) or data.get('error') or data.get('ok') is False:
        msg = ''
        if isinstance(data, dict):
            msg = str(data.get('error_description') or data.get('error') or data.get('message') or '')
        raise OAuthError('token_exchange_failed', msg[:200] or f'HTTP {r.status_code}')
    return data


def _token_request(slug: str, grant: Dict[str, str], uri: str, verifier: Optional[str] = None) -> Dict[str, Any]:
    cfg = PROVIDERS[slug]
    cid, sec = client_credentials(slug)
    body = dict(grant)
    if 'redirect_uri' not in body and grant.get('grant_type') == 'authorization_code':
        body['redirect_uri'] = uri
    headers = {'Accept': 'application/json', 'User-Agent': 'MindusForge'}
    auth = None
    if cfg.get('client_auth') == 'basic':
        auth = (cid, sec)
    else:
        body['client_id'], body['client_secret'] = cid, sec
    if verifier and cfg.get('pkce'):
        body['code_verifier'] = verifier
    if cfg.get('token_json'):
        r = httpx.post(cfg['token_url'], json=body, headers=headers, auth=auth, timeout=HTTP_TIMEOUT)
    elif cfg.get('token_in_query'):
        r = httpx.post(cfg['token_url'], params=body, headers=headers, auth=auth, timeout=HTTP_TIMEOUT)
    else:
        r = httpx.post(cfg['token_url'], data=body, headers=headers, auth=auth, timeout=HTTP_TIMEOUT)
    return _parse_token_response(r)


def complete_authorization(session_obj, user_id: int, slug: str, args: Dict[str, str], host_url: str) -> Dict[str, Any]:
    """Valide state, échange le code, lit le profil, enregistre la connexion. Retourne {'ok', 'account', 'return_to', 'popup'}."""
    cfg = PROVIDERS.get(slug)
    if not cfg:
        raise OAuthError('oauth_unavailable')
    state = (args.get('state') or '').strip()
    pending = dict(session_obj.get('plugin_oauth') or {})
    entry = pending.pop(state, None) if state else None
    session_obj['plugin_oauth'] = pending
    if not entry or entry.get('slug') != slug or int(entry.get('uid') or 0) != int(user_id or -1):
        raise OAuthError('invalid_state', 'The connection request expired. Please try again.')
    if int(time.time()) - int(entry.get('ts', 0)) > STATE_TTL:
        raise OAuthError('expired', 'The connection request expired. Please try again.')
    ret = {'return_to': entry.get('ret') or '/plugins', 'popup': bool(entry.get('popup'))}

    if args.get('error'):
        if args.get('error') in ('access_denied', 'user_denied', 'consent_required'):
            raise OAuthError('denied', 'You cancelled the connection.')
        raise OAuthError('provider_error', (args.get('error_description') or args.get('error') or '')[:200])
    code = (args.get('code') or '').strip()
    if not code:
        raise OAuthError('no_code', 'The platform did not return an authorization code.')

    resp = _token_request(slug, {'grant_type': 'authorization_code', 'code': code}, redirect_uri(slug, host_url), entry.get('verifier'))
    token = resp.get('access_token') or ((resp.get('authed_user') or {}).get('access_token'))
    if not token:
        raise OAuthError('no_token', 'The platform did not return an access token.')
    profile = {}
    try:
        profile = cfg['profile'](token, resp) or {}
    except Exception as e:                                                  # un profil illisible ne doit pas bloquer la connexion
        logger.warning(f'[PluginOAuth] profil {slug} illisible: {type(e).__name__}')
    granted = resp.get('scope') or ' '.join(cfg.get('scopes') or [])
    if isinstance(granted, list):
        granted = ' '.join(granted)

    from plugins_handlers import connect_plugin_with_oauth
    res = connect_plugin_with_oauth(
        user_id=user_id, slug=slug, access_token=token, refresh_token=resp.get('refresh_token'),
        expires_in=int(resp['expires_in']) if str(resp.get('expires_in') or '').isdigit() else None,
        account_id=profile.get('account_id'), account_name=profile.get('account_name'),
        account_avatar=profile.get('account_avatar'), scopes=str(granted)[:500])
    if not res.get('success'):
        raise OAuthError('save_failed', res.get('error') or 'Could not save the connection.')
    try:
        _post_connect(user_id, slug, token)
    except Exception as e:
        logger.warning(f'[PluginOAuth] post-connexion {slug}: {type(e).__name__}')
    ret.update({'ok': True, 'account': profile.get('account_name') or ''})
    return ret


def _post_connect(user_id: int, slug: str, token: str) -> None:
    """Infos utiles pour l'IA, rangées dans extra_config (ex. site Atlassian pour Jira)."""
    if slug != 'jira':
        return
    sites = _get('https://api.atlassian.com/oauth/token/accessible-resources', token)
    if not (isinstance(sites, list) and sites):
        return
    from plugins_models import UserPluginConnection
    from models import db
    conn = UserPluginConnection.query.filter_by(user_id=user_id, plugin_slug=slug).first()
    if conn:
        conn.extra_config = json.dumps({'cloud_id': sites[0].get('id'), 'site_url': sites[0].get('url'), 'site_name': sites[0].get('name')})
        db.session.commit()


# ============================================================
# RENOUVELLEMENT AUTOMATIQUE DES JETONS
# ============================================================
def fresh_access_token(connection) -> Optional[str]:
    """Jeton d'accès valide : renouvelé avec le refresh_token s'il expire dans moins de 2 minutes. None si impossible."""
    if not connection:
        return None
    token = connection.api_key or connection.access_token
    slug = connection.plugin_slug
    exp = getattr(connection, 'token_expires_at', None)
    if connection.api_key or not exp or not connection.refresh_token or slug not in PROVIDERS:
        return token
    if exp - datetime.utcnow() > timedelta(seconds=120):
        return token
    try:
        resp = _token_request(slug, {'grant_type': 'refresh_token', 'refresh_token': connection.refresh_token}, '')
        new = resp.get('access_token')
        if not new:
            return token
        from models import db
        connection.access_token = new
        if resp.get('refresh_token'):
            connection.refresh_token = resp['refresh_token']             # certains fournisseurs font tourner le refresh token
        if str(resp.get('expires_in') or '').isdigit():
            connection.token_expires_at = datetime.utcnow() + timedelta(seconds=int(resp['expires_in']))
        db.session.commit()
        return new
    except Exception as e:
        logger.warning(f'[PluginOAuth] renouvellement {slug} impossible: {type(e).__name__}')
        return token


# ============================================================
# INFOS POUR LA PAGE DE CONNEXION
# ============================================================
def connect_info(slug: str, cfg: Dict[str, Any], host_url: str = '') -> Dict[str, Any]:
    ready = is_ready(slug)
    return {
        'slug': slug, 'name': cfg.get('name') or slug, 'description': cfg.get('description') or '',
        'icon_bg': cfg.get('icon_bg') or '#111111', 'icon_fg': cfg.get('icon_fg') or '#ffffff', 'logo_key': cfg.get('logo_key') or slug,
        'mode': 'oauth' if ready else 'token',
        'oauth_available': is_available(slug), 'oauth_ready': ready,
        'perms': list((PROVIDERS.get(slug) or {}).get('perms') or []),
        'redirect_uri': redirect_uri(slug, host_url) if is_available(slug) else None,
    }

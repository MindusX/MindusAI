# -*- coding: utf-8 -*-
"""
app_tools.py — L'IA agit dans les applications que l'utilisateur a connectées (page Plugins), comme les apps de ChatGPT.

Trois outils seulement (pour ne pas alourdir le prompt du modèle) :

  list_connected_apps    quelles apps sont connectées, avec quel compte, et ce que l'IA peut y faire
  app_read               lire (canaux Slack, pages Notion, e-mails, événements, fichiers, lignes, tâches...)
  app_write              écrire (poster, créer une page/tâche/événement, envoyer un e-mail...) — SEULEMENT sur ordre explicite

Les jetons viennent de user_plugin_connections (OAuth « Install » ou clé collée), renouvelés automatiquement.
Règles de sécurité :
  • écriture = l'utilisateur doit l'avoir clairement ordonnée dans son dernier message (même garde-fou que platform_tools) ;
  • ces outils ne sont PAS des outils web : dès que l'IA a lu du contenu web non fiable, le moteur les retire du tour,
    donc une page piégée ne peut pas déclencher d'envoi d'e-mail ou de message ;
  • adresses d'API figées (jamais d'URL fournie par le modèle) ; identifiants encodés ; réponses plafonnées ;
  • Stripe : lecture seule. Mots de passe / secrets jamais renvoyés.

Pour ajouter une action : une fonction @action('slug', 'nom', write=False, desc='...', params={...}) ci-dessous.
"""
import base64
import git_safety
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

TOOL_NAMES = {'list_connected_apps', 'app_read', 'app_write'}
TIMEOUT = 25.0
MAX_OUT = 12000
EMAIL_RE = re.compile(r'^[^@\s,;<>]+@[^@\s,;<>]+\.[A-Za-z]{2,}$')


class AppError(Exception):
    def __init__(self, message: str, code: str = 'APP_ERROR'):
        super().__init__(message)
        self.message, self.code = message, code


class _Ctx:
    def __init__(self, token: str, conn: Any):
        self.token, self.conn = token, conn

    @property
    def extra(self) -> Dict[str, Any]:
        try:
            return json.loads(getattr(self.conn, 'extra_config', None) or '{}')
        except Exception:
            return {}


# ============================================================
# OUTILS HTTP / PARAMÈTRES
# ============================================================
def _call(method: str, url: str, token: str, params: Optional[dict] = None, json_body: Any = None, data: Optional[dict] = None,
          headers: Optional[dict] = None, scheme: str = 'Bearer') -> Any:
    h = {'Accept': 'application/json', 'User-Agent': 'MindusForge'}
    if scheme and token:
        h['Authorization'] = f'{scheme} {token}'
    h.update(headers or {})
    if git_safety.is_repository_deletion(method, url):
        raise AppError(git_safety.MESSAGE, 'FORBIDDEN')
    try:
        r = httpx.request(method, url, params=params, json=json_body, data=data, headers=h, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise AppError(f'Service injoignable ({type(e).__name__}).', 'NETWORK')
    if r.status_code in (401, 419):
        raise AppError("L'accès a expiré ou a été révoqué : demande à l'utilisateur de reconnecter l'app dans Plugins (menu ⋯ → Reconnect).", 'AUTH_EXPIRED')
    if r.status_code == 403:
        raise AppError("Permission insuffisante pour cette action : l'utilisateur doit reconnecter l'app et accepter toutes les permissions.", 'FORBIDDEN')
    if r.status_code == 404:
        raise AppError('Élément introuvable (vérifie l\'identifiant).', 'NOT_FOUND')
    if r.status_code == 429:
        raise AppError('Trop de requêtes pour ce service : réessaie dans une minute.', 'RATE_LIMIT')
    if r.status_code >= 400:
        detail = ''
        try:
            j = r.json()
            detail = str((j.get('error') if isinstance(j, dict) else '') or (j.get('message') if isinstance(j, dict) else '') or '')[:160]
            if isinstance(j.get('error'), dict):
                detail = str(j['error'].get('message') or '')[:160]
        except Exception:
            detail = (r.text or '')[:120]
        raise AppError(f'Le service a refusé la demande (HTTP {r.status_code}). {detail}'.strip(), 'HTTP_ERROR')
    if not r.content:
        return {}
    try:
        return r.json()
    except Exception:
        return {'text': r.text[:4000]}


def _q(v: Any) -> str:
    return quote(str(v), safe='')


def _s(p: dict, key: str, default: str = '', n: int = 4000) -> str:
    v = p.get(key)
    return default if v is None else str(v).strip()[:n]


def _need(p: dict, *keys: str) -> None:
    missing = [k for k in keys if not str(p.get(k) or '').strip()]
    if missing:
        raise AppError(f"Paramètre(s) manquant(s) : {', '.join(missing)}.", 'INVALID_ARGUMENTS')


def _n(p: dict, key: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(p.get(key) if p.get(key) is not None else default)))
    except (TypeError, ValueError):
        return default


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(s: str, tz: str = 'UTC') -> str:
    """Accepte « 2026-12-01T14:00 » ou « 2026-12-01 14:00 » : renvoie un RFC 3339 sans fuseau (le fuseau est donné à part)."""
    s = s.strip().replace(' ', 'T')
    if not re.match(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})?$', s):
        raise AppError("Date invalide : utilise le format 2026-12-01T14:00.", 'INVALID_ARGUMENTS')
    return s + (':00' if len(s) == 16 else '')


# ============================================================
# REGISTRE DES ACTIONS
# ============================================================
ACTIONS: Dict[str, Dict[str, Dict[str, Any]]] = {}
LABELS = {'slack': 'Slack', 'notion': 'Notion', 'linear': 'Linear', 'gmail': 'Gmail', 'google_calendar': 'Google Calendar',
          'google_drive': 'Google Drive', 'google_sheets': 'Google Sheets', 'outlook': 'Outlook', 'jira': 'Jira', 'asana': 'Asana',
          'airtable': 'Airtable', 'hubspot': 'HubSpot', 'stripe': 'Stripe', 'sentry': 'Sentry', 'telegram': 'Telegram'}


def action(slug: str, name: str, write: bool, desc: str, params: Optional[Dict[str, str]] = None):
    def deco(fn: Callable[[_Ctx, dict], Any]):
        ACTIONS.setdefault(slug, {})[name] = {'fn': fn, 'write': write, 'desc': desc, 'params': params or {}}
        return fn
    return deco


# ---------------------------------------------------------------- Slack
def _slack(d: dict) -> dict:
    if not d.get('ok'):
        err = d.get('error') or 'erreur inconnue'
        hint = {'not_in_channel': "Le bot Mindus n'est pas dans ce canal : l'utilisateur doit l'y inviter (/invite).",
                'channel_not_found': 'Canal introuvable (donne son identifiant ou son nom exact).',
                'missing_scope': "Permission manquante : l'utilisateur doit reconnecter Slack dans Plugins.",
                'invalid_auth': "Connexion Slack expirée : reconnecte Slack dans Plugins.",
                'token_revoked': "Connexion Slack révoquée : reconnecte Slack dans Plugins."}.get(err, '')
        raise AppError(f'Slack : {err}. {hint}'.strip(), 'APP_ERROR')
    return d


@action('slack', 'list_channels', False, 'Liste les canaux Slack visibles')
def _slack_channels(c, p):
    d = _slack(_call('GET', 'https://slack.com/api/conversations.list', c.token,
                     params={'types': 'public_channel,private_channel', 'limit': 200, 'exclude_archived': 'true'}))
    return {'channels': [{'id': x['id'], 'name': x.get('name'), 'private': x.get('is_private'), 'members': x.get('num_members')}
                         for x in (d.get('channels') or [])[:100]]}


@action('slack', 'read_channel', False, "Lit les derniers messages d'un canal (le bot doit y être invité)", {'channel': "id du canal (voir list_channels)", 'limit': '1-30'})
def _slack_history(c, p):
    _need(p, 'channel')
    d = _slack(_call('GET', 'https://slack.com/api/conversations.history', c.token, params={'channel': _s(p, 'channel', n=80), 'limit': _n(p, 'limit', 15, 1, 30)}))
    return {'messages': [{'user': m.get('user'), 'text': _s(m, 'text', n=600), 'ts': m.get('ts')} for m in (d.get('messages') or [])]}


@action('slack', 'post_message', True, 'Publie un message dans un canal Slack', {'channel': 'id ou nom du canal', 'text': 'le message'})
def _slack_post(c, p):
    _need(p, 'channel', 'text')
    d = _slack(_call('POST', 'https://slack.com/api/chat.postMessage', c.token, json_body={'channel': _s(p, 'channel', n=80), 'text': _s(p, 'text', n=3500)}))
    return {'posted': True, 'channel': d.get('channel'), 'ts': d.get('ts')}


# ---------------------------------------------------------------- Notion
_NOTION = {'Notion-Version': '2022-06-28', 'Content-Type': 'application/json'}


def _notion_title(obj: dict) -> str:
    props = obj.get('properties') or {}
    for v in props.values():
        if isinstance(v, dict) and v.get('type') == 'title':
            return ''.join(t.get('plain_text', '') for t in v.get('title') or [])
    return ''.join(t.get('plain_text', '') for t in (obj.get('title') or []) if isinstance(t, dict))


@action('notion', 'search', False, 'Cherche des pages / bases dans Notion', {'query': 'mots à chercher (vide = récents)'})
def _notion_search(c, p):
    d = _call('POST', 'https://api.notion.com/v1/search', c.token, headers=_NOTION, json_body={'query': _s(p, 'query', n=200), 'page_size': 10})
    return {'results': [{'id': r.get('id'), 'type': r.get('object'), 'title': _notion_title(r), 'url': r.get('url'),
                         'edited': r.get('last_edited_time')} for r in d.get('results') or []]}


@action('notion', 'read_page', False, "Lit le texte d'une page Notion", {'page_id': 'id de la page (voir search)'})
def _notion_read(c, p):
    _need(p, 'page_id')
    d = _call('GET', f"https://api.notion.com/v1/blocks/{_q(_s(p, 'page_id', n=64))}/children", c.token, headers=_NOTION, params={'page_size': 80})
    lines = []
    for b in d.get('results') or []:
        t = b.get('type')
        rich = (b.get(t) or {}).get('rich_text') if isinstance(b.get(t), dict) else None
        if rich:
            txt = ''.join(x.get('plain_text', '') for x in rich)
            lines.append(('# ' if t == 'heading_1' else '## ' if t == 'heading_2' else '### ' if t == 'heading_3' else '- ' if t in ('bulleted_list_item', 'to_do') else '') + txt)
    return {'text': _s({'t': '\n'.join(lines)}, 't', n=8000)}


@action('notion', 'create_page', True, 'Crée une page Notion sous une page existante', {'parent_page_id': 'id de la page parente', 'title': 'titre', 'content': 'texte (paragraphes séparés par une ligne vide)'})
def _notion_create(c, p):
    _need(p, 'parent_page_id', 'title')
    paras = [x.strip() for x in _s(p, 'content', n=6000).split('\n\n') if x.strip()][:30]
    body = {'parent': {'page_id': _s(p, 'parent_page_id', n=64)},
            'properties': {'title': {'title': [{'text': {'content': _s(p, 'title', n=200)}}]}},
            'children': [{'object': 'block', 'type': 'paragraph', 'paragraph': {'rich_text': [{'type': 'text', 'text': {'content': t[:1900]}}]}} for t in paras]}
    d = _call('POST', 'https://api.notion.com/v1/pages', c.token, headers=_NOTION, json_body=body)
    return {'created': True, 'id': d.get('id'), 'url': d.get('url')}


# ---------------------------------------------------------------- Linear
def _linear(c, query: str, variables: Optional[dict] = None) -> dict:
    d = _call('POST', 'https://api.linear.app/graphql', c.token, json_body={'query': query, 'variables': variables or {}})
    if d.get('errors'):
        raise AppError('Linear : ' + str((d['errors'][0] or {}).get('message'))[:160], 'APP_ERROR')
    return d.get('data') or {}


@action('linear', 'list_teams', False, 'Liste les équipes Linear (id nécessaire pour créer un ticket)')
def _linear_teams(c, p):
    return {'teams': _linear(c, '{ teams { nodes { id name key } } }').get('teams', {}).get('nodes', [])}


@action('linear', 'list_issues', False, 'Liste les tickets Linear récents', {'query': 'texte du titre (facultatif)'})
def _linear_issues(c, p):
    q = _s(p, 'query', n=120)
    flt = {'title': {'containsIgnoreCase': q}} if q else {}
    d = _linear(c, 'query($f: IssueFilter){ issues(first: 20, filter: $f, orderBy: updatedAt){ nodes { id identifier title url state{name} assignee{name} priority } } }', {'f': flt})
    return {'issues': d.get('issues', {}).get('nodes', [])}


@action('linear', 'create_issue', True, 'Crée un ticket Linear', {'team_id': 'id de l\'équipe (list_teams)', 'title': 'titre', 'description': 'détails'})
def _linear_create(c, p):
    _need(p, 'team_id', 'title')
    d = _linear(c, 'mutation($i: IssueCreateInput!){ issueCreate(input: $i){ success issue { id identifier title url } } }',
                {'i': {'teamId': _s(p, 'team_id', n=64), 'title': _s(p, 'title', n=250), 'description': _s(p, 'description', n=6000)}})
    r = d.get('issueCreate') or {}
    return {'created': bool(r.get('success')), 'issue': r.get('issue')}


# ---------------------------------------------------------------- Google Calendar
@action('google_calendar', 'list_events', False, "Liste les événements à venir de l'agenda", {'days': 'nombre de jours (1-60, défaut 7)'})
def _gcal_list(c, p):
    now = _now()
    d = _call('GET', 'https://www.googleapis.com/calendar/v3/calendars/primary/events', c.token,
              params={'timeMin': now.isoformat().replace('+00:00', 'Z'), 'timeMax': (now + timedelta(days=_n(p, 'days', 7, 1, 60))).isoformat().replace('+00:00', 'Z'),
                      'singleEvents': 'true', 'orderBy': 'startTime', 'maxResults': 25})
    return {'events': [{'id': e.get('id'), 'title': e.get('summary'), 'start': (e.get('start') or {}).get('dateTime') or (e.get('start') or {}).get('date'),
                        'end': (e.get('end') or {}).get('dateTime') or (e.get('end') or {}).get('date'), 'location': e.get('location'),
                        'link': e.get('htmlLink')} for e in d.get('items') or []]}


@action('google_calendar', 'create_event', True, 'Crée un événement dans l\'agenda',
        {'title': 'titre', 'start': '2026-12-01T14:00', 'end': '2026-12-01T15:00', 'timezone': 'ex. America/Santo_Domingo (défaut UTC)', 'description': 'facultatif'})
def _gcal_create(c, p):
    _need(p, 'title', 'start', 'end')
    tz = _s(p, 'timezone', 'UTC', 60)
    body = {'summary': _s(p, 'title', n=200), 'description': _s(p, 'description', n=2000),
            'start': {'dateTime': _iso(_s(p, 'start')), 'timeZone': tz}, 'end': {'dateTime': _iso(_s(p, 'end')), 'timeZone': tz}}
    d = _call('POST', 'https://www.googleapis.com/calendar/v3/calendars/primary/events', c.token, json_body=body, params={'sendUpdates': 'none'})
    return {'created': True, 'id': d.get('id'), 'link': d.get('htmlLink')}


# ---------------------------------------------------------------- Google Drive
@action('google_drive', 'list_files', False, 'Cherche des fichiers dans Drive', {'name_contains': 'texte du nom (vide = récents)'})
def _gdrive_list(c, p):
    name = _s(p, 'name_contains', n=100).replace("\\", "\\\\").replace("'", "\\'")
    q = "trashed = false" + (f" and name contains '{name}'" if name else '')
    d = _call('GET', 'https://www.googleapis.com/drive/v3/files', c.token,
              params={'q': q, 'pageSize': 20, 'orderBy': 'modifiedTime desc', 'fields': 'files(id,name,mimeType,modifiedTime,webViewLink)'})
    return {'files': d.get('files') or []}


@action('google_drive', 'read_file', False, 'Lit le texte d\'un document Drive (Docs, Sheets, texte)', {'file_id': 'id du fichier (list_files)'})
def _gdrive_read(c, p):
    _need(p, 'file_id')
    fid = _q(_s(p, 'file_id', n=100))
    meta = _call('GET', f'https://www.googleapis.com/drive/v3/files/{fid}', c.token, params={'fields': 'id,name,mimeType,size'})
    mt = meta.get('mimeType', '')
    if mt.startswith('application/vnd.google-apps.'):
        exp = 'text/csv' if mt.endswith('spreadsheet') else 'text/plain'
        r = httpx.get(f'https://www.googleapis.com/drive/v3/files/{fid}/export', params={'mimeType': exp}, headers={'Authorization': f'Bearer {c.token}'}, timeout=TIMEOUT)
    elif mt.startswith('text/') or mt in ('application/json', 'application/xml'):
        r = httpx.get(f'https://www.googleapis.com/drive/v3/files/{fid}', params={'alt': 'media'}, headers={'Authorization': f'Bearer {c.token}'}, timeout=TIMEOUT)
    else:
        raise AppError(f"Type de fichier non lisible ici ({mt}). Les Docs, Sheets et fichiers texte sont pris en charge.", 'UNSUPPORTED')
    if r.status_code >= 400:
        raise AppError(f'Lecture impossible (HTTP {r.status_code}).', 'HTTP_ERROR')
    return {'name': meta.get('name'), 'text': r.text[:8000], 'truncated': len(r.text) > 8000}


# ---------------------------------------------------------------- Google Sheets
@action('google_sheets', 'read_range', False, 'Lit une plage de cellules', {'spreadsheet_id': 'id du classeur (dans son URL)', 'range': "ex. Feuille1!A1:D20"})
def _gsheet_read(c, p):
    _need(p, 'spreadsheet_id', 'range')
    d = _call('GET', f"https://sheets.googleapis.com/v4/spreadsheets/{_q(_s(p, 'spreadsheet_id', n=100))}/values/{_q(_s(p, 'range', n=100))}", c.token)
    return {'range': d.get('range'), 'values': (d.get('values') or [])[:100]}


@action('google_sheets', 'append_row', True, 'Ajoute une ligne en bas d\'une feuille', {'spreadsheet_id': 'id du classeur', 'range': 'ex. Feuille1!A:D', 'values': 'liste des valeurs de la ligne'})
def _gsheet_append(c, p):
    _need(p, 'spreadsheet_id', 'range')
    vals = p.get('values')
    if not isinstance(vals, list) or not vals:
        raise AppError('values doit être une liste (ex. ["a", "b", 3]).', 'INVALID_ARGUMENTS')
    d = _call('POST', f"https://sheets.googleapis.com/v4/spreadsheets/{_q(_s(p, 'spreadsheet_id', n=100))}/values/{_q(_s(p, 'range', n=100))}:append",
              c.token, params={'valueInputOption': 'USER_ENTERED'}, json_body={'values': [[str(v)[:500] for v in vals[:40]]]})
    return {'appended': True, 'updated_range': (d.get('updates') or {}).get('updatedRange')}


# ---------------------------------------------------------------- Gmail
def _gmail_body(payload: dict) -> str:
    def walk(part):
        if (part.get('mimeType') or '') == 'text/plain' and (part.get('body') or {}).get('data'):
            return base64.urlsafe_b64decode(part['body']['data'] + '=' * (-len(part['body']['data']) % 4)).decode('utf-8', 'replace')
        for sub in part.get('parts') or []:
            t = walk(sub)
            if t:
                return t
        return ''
    return walk(payload)


def _hdr(msg: dict, name: str) -> str:
    for h in (msg.get('payload') or {}).get('headers') or []:
        if h.get('name', '').lower() == name.lower():
            return h.get('value', '')
    return ''


@action('gmail', 'search_emails', False, 'Cherche des e-mails (syntaxe Gmail : from:, subject:, is:unread...)', {'query': 'recherche (vide = boîte de réception)', 'limit': '1-10'})
def _gmail_search(c, p):
    d = _call('GET', 'https://gmail.googleapis.com/gmail/v1/users/me/messages', c.token, params={'q': _s(p, 'query', n=200), 'maxResults': _n(p, 'limit', 8, 1, 10)})
    out = []
    for m in (d.get('messages') or [])[:10]:
        full = _call('GET', f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{_q(m['id'])}", c.token,
                     params=[('format', 'metadata'), ('metadataHeaders', 'From'), ('metadataHeaders', 'Subject'), ('metadataHeaders', 'Date')])
        out.append({'id': m['id'], 'from': _hdr(full, 'From'), 'subject': _hdr(full, 'Subject'), 'date': _hdr(full, 'Date'), 'snippet': _s(full, 'snippet', n=200)})
    return {'emails': out}


@action('gmail', 'read_email', False, 'Lit un e-mail', {'message_id': 'id (voir search_emails)'})
def _gmail_read(c, p):
    _need(p, 'message_id')
    m = _call('GET', f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{_q(_s(p, 'message_id', n=64))}", c.token, params={'format': 'full'})
    return {'from': _hdr(m, 'From'), 'to': _hdr(m, 'To'), 'subject': _hdr(m, 'Subject'), 'date': _hdr(m, 'Date'),
            'body': (_gmail_body(m.get('payload') or {}) or _s(m, 'snippet'))[:5000]}


@action('gmail', 'send_email', True, 'Envoie un e-mail', {'to': 'adresse du destinataire', 'subject': 'objet', 'body': 'texte du message'})
def _gmail_send(c, p):
    _need(p, 'to', 'subject', 'body')
    to = _s(p, 'to', n=200)
    if not EMAIL_RE.match(to):
        raise AppError('Adresse du destinataire invalide.', 'INVALID_ARGUMENTS')
    msg = EmailMessage()
    msg['To'], msg['Subject'] = to, _s(p, 'subject', n=200).replace('\n', ' ')
    msg.set_content(_s(p, 'body', n=10000))
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    d = _call('POST', 'https://gmail.googleapis.com/gmail/v1/users/me/messages/send', c.token, json_body={'raw': raw})
    return {'sent': True, 'id': d.get('id'), 'to': to}


# ---------------------------------------------------------------- Outlook (Microsoft Graph)
@action('outlook', 'list_emails', False, 'Liste ou cherche des e-mails Outlook', {'query': 'recherche (facultatif)', 'limit': '1-10'})
def _outlook_list(c, p):
    params: Dict[str, Any] = {'$top': _n(p, 'limit', 8, 1, 10), '$select': 'id,subject,from,receivedDateTime,bodyPreview'}
    q = _s(p, 'query', n=120)
    headers = {}
    if q:
        params['$search'] = f'"{q}"'
        headers['ConsistencyLevel'] = 'eventual'
    else:
        params['$orderby'] = 'receivedDateTime desc'
    d = _call('GET', 'https://graph.microsoft.com/v1.0/me/messages', c.token, params=params, headers=headers)
    return {'emails': [{'id': m.get('id'), 'from': ((m.get('from') or {}).get('emailAddress') or {}).get('address'), 'subject': m.get('subject'),
                        'date': m.get('receivedDateTime'), 'preview': _s(m, 'bodyPreview', n=240)} for m in d.get('value') or []]}


@action('outlook', 'send_email', True, 'Envoie un e-mail depuis Outlook', {'to': 'adresse du destinataire', 'subject': 'objet', 'body': 'texte'})
def _outlook_send(c, p):
    _need(p, 'to', 'subject', 'body')
    to = _s(p, 'to', n=200)
    if not EMAIL_RE.match(to):
        raise AppError('Adresse du destinataire invalide.', 'INVALID_ARGUMENTS')
    _call('POST', 'https://graph.microsoft.com/v1.0/me/sendMail', c.token, json_body={'message': {
        'subject': _s(p, 'subject', n=200), 'body': {'contentType': 'Text', 'content': _s(p, 'body', n=10000)},
        'toRecipients': [{'emailAddress': {'address': to}}]}, 'saveToSentItems': True})
    return {'sent': True, 'to': to}


@action('outlook', 'list_events', False, "Événements à venir du calendrier Outlook", {'days': '1-60, défaut 7'})
def _outlook_events(c, p):
    now = _now()
    d = _call('GET', 'https://graph.microsoft.com/v1.0/me/calendarView', c.token,
              params={'startDateTime': now.strftime('%Y-%m-%dT%H:%M:%SZ'), 'endDateTime': (now + timedelta(days=_n(p, 'days', 7, 1, 60))).strftime('%Y-%m-%dT%H:%M:%SZ'),
                      '$top': 25, '$orderby': 'start/dateTime', '$select': 'subject,start,end,location,webLink'})
    return {'events': [{'title': e.get('subject'), 'start': (e.get('start') or {}).get('dateTime'), 'end': (e.get('end') or {}).get('dateTime'),
                        'location': (e.get('location') or {}).get('displayName'), 'link': e.get('webLink')} for e in d.get('value') or []]}


# ---------------------------------------------------------------- Jira
def _jira_base(c) -> str:
    cloud = (c.extra or {}).get('cloud_id')
    if not cloud:
        raise AppError("Site Jira inconnu : l'utilisateur doit reconnecter Jira (bouton Install) pour que Mindus le détecte.", 'NOT_CONFIGURED')
    return f'https://api.atlassian.com/ex/jira/{_q(cloud)}/rest/api/3'


@action('jira', 'search_issues', False, 'Cherche des tickets Jira (JQL)', {'jql': 'ex. assignee = currentUser() AND resolution = Unresolved'})
def _jira_search(c, p):
    d = _call('GET', _jira_base(c) + '/search/jql', c.token, params={'jql': _s(p, 'jql', 'order by updated DESC', 400), 'maxResults': 20, 'fields': 'summary,status,assignee,priority'})
    return {'issues': [{'key': i.get('key'), 'summary': (i.get('fields') or {}).get('summary'), 'status': ((i.get('fields') or {}).get('status') or {}).get('name'),
                        'assignee': (((i.get('fields') or {}).get('assignee')) or {}).get('displayName')} for i in d.get('issues') or []]}


@action('jira', 'create_issue', True, 'Crée un ticket Jira', {'project_key': 'clé du projet (ex. ABC)', 'summary': 'titre', 'description': 'détails', 'issue_type': 'Task (défaut), Bug, Story'})
def _jira_create(c, p):
    _need(p, 'project_key', 'summary')
    desc = _s(p, 'description', n=6000)
    fields: Dict[str, Any] = {'project': {'key': _s(p, 'project_key', n=20)}, 'summary': _s(p, 'summary', n=250), 'issuetype': {'name': _s(p, 'issue_type', 'Task', 40)}}
    if desc:
        fields['description'] = {'type': 'doc', 'version': 1, 'content': [{'type': 'paragraph', 'content': [{'type': 'text', 'text': desc}]}]}
    d = _call('POST', _jira_base(c) + '/issue', c.token, json_body={'fields': fields})
    return {'created': True, 'key': d.get('key')}


# ---------------------------------------------------------------- Asana
def _asana_workspace(c) -> str:
    d = _call('GET', 'https://app.asana.com/api/1.0/users/me', c.token)
    ws = ((d.get('data') or {}).get('workspaces') or [])
    if not ws:
        raise AppError("Aucun espace de travail Asana trouvé.", 'NOT_FOUND')
    return ws[0]['gid']


@action('asana', 'list_tasks', False, 'Liste mes tâches Asana non terminées')
def _asana_list(c, p):
    d = _call('GET', 'https://app.asana.com/api/1.0/tasks', c.token, params={'assignee': 'me', 'workspace': _asana_workspace(c), 'completed_since': 'now',
                                                                           'limit': 25, 'opt_fields': 'name,due_on,permalink_url'})
    return {'tasks': d.get('data') or []}


@action('asana', 'create_task', True, 'Crée une tâche Asana qui m\'est assignée', {'name': 'titre', 'notes': 'détails', 'due_on': 'AAAA-MM-JJ (facultatif)'})
def _asana_create(c, p):
    _need(p, 'name')
    data = {'name': _s(p, 'name', n=250), 'notes': _s(p, 'notes', n=4000), 'workspace': _asana_workspace(c), 'assignee': 'me'}
    if _s(p, 'due_on'):
        data['due_on'] = _s(p, 'due_on', n=10)
    d = _call('POST', 'https://app.asana.com/api/1.0/tasks', c.token, json_body={'data': data})
    return {'created': True, 'task': {k: (d.get('data') or {}).get(k) for k in ('gid', 'name', 'permalink_url')}}


# ---------------------------------------------------------------- Airtable
@action('airtable', 'list_bases', False, 'Liste les bases Airtable')
def _at_bases(c, p):
    d = _call('GET', 'https://api.airtable.com/v0/meta/bases', c.token)
    return {'bases': [{'id': b.get('id'), 'name': b.get('name')} for b in d.get('bases') or []]}


@action('airtable', 'list_records', False, 'Lit les enregistrements d\'une table', {'base_id': 'id de la base (appXXXX)', 'table': 'nom ou id de la table', 'limit': '1-50'})
def _at_records(c, p):
    _need(p, 'base_id', 'table')
    d = _call('GET', f"https://api.airtable.com/v0/{_q(_s(p, 'base_id', n=40))}/{_q(_s(p, 'table', n=100))}", c.token, params={'maxRecords': _n(p, 'limit', 20, 1, 50)})
    return {'records': [{'id': r.get('id'), 'fields': r.get('fields')} for r in d.get('records') or []]}


@action('airtable', 'create_record', True, 'Crée un enregistrement', {'base_id': 'id de la base', 'table': 'table', 'fields': 'objet {colonne: valeur}'})
def _at_create(c, p):
    _need(p, 'base_id', 'table')
    if not isinstance(p.get('fields'), dict) or not p['fields']:
        raise AppError('fields doit être un objet {colonne: valeur}.', 'INVALID_ARGUMENTS')
    d = _call('POST', f"https://api.airtable.com/v0/{_q(_s(p, 'base_id', n=40))}/{_q(_s(p, 'table', n=100))}", c.token, json_body={'records': [{'fields': p['fields']}]})
    return {'created': True, 'id': ((d.get('records') or [{}])[0]).get('id')}


# ---------------------------------------------------------------- HubSpot
@action('hubspot', 'search_contacts', False, 'Cherche des contacts HubSpot', {'query': 'nom, e-mail ou société'})
def _hs_search(c, p):
    d = _call('POST', 'https://api.hubapi.com/crm/v3/objects/contacts/search', c.token, json_body={'query': _s(p, 'query', n=120), 'limit': 10,
                                                                                                  'properties': ['firstname', 'lastname', 'email', 'company']})
    return {'contacts': [{'id': r.get('id'), **(r.get('properties') or {})} for r in d.get('results') or []]}


@action('hubspot', 'create_contact', True, 'Crée un contact HubSpot', {'email': 'e-mail', 'firstname': 'prénom', 'lastname': 'nom'})
def _hs_create(c, p):
    _need(p, 'email')
    if not EMAIL_RE.match(_s(p, 'email')):
        raise AppError('E-mail invalide.', 'INVALID_ARGUMENTS')
    d = _call('POST', 'https://api.hubapi.com/crm/v3/objects/contacts', c.token,
              json_body={'properties': {'email': _s(p, 'email'), 'firstname': _s(p, 'firstname', n=80), 'lastname': _s(p, 'lastname', n=80)}})
    return {'created': True, 'id': d.get('id')}


# ---------------------------------------------------------------- Stripe (LECTURE SEULE)
@action('stripe', 'balance', False, 'Solde du compte Stripe')
def _stripe_balance(c, p):
    d = _call('GET', 'https://api.stripe.com/v1/balance', c.token)
    return {'available': d.get('available'), 'pending': d.get('pending')}


@action('stripe', 'list_payments', False, 'Derniers paiements', {'limit': '1-20'})
def _stripe_payments(c, p):
    d = _call('GET', 'https://api.stripe.com/v1/charges', c.token, params={'limit': _n(p, 'limit', 10, 1, 20)})
    return {'payments': [{'id': x.get('id'), 'amount': (x.get('amount') or 0) / 100, 'currency': x.get('currency'), 'status': x.get('status'),
                          'paid': x.get('paid'), 'refunded': x.get('refunded'), 'created': datetime.fromtimestamp(x.get('created', 0), timezone.utc).isoformat()}
                         for x in d.get('data') or []]}


# ---------------------------------------------------------------- Sentry
@action('sentry', 'list_issues', False, 'Erreurs récentes non résolues', {'query': 'filtre Sentry (facultatif)'})
def _sentry_issues(c, p):
    orgs = _call('GET', 'https://sentry.io/api/0/organizations/', c.token)
    if not orgs:
        raise AppError('Aucune organisation Sentry accessible.', 'NOT_FOUND')
    d = _call('GET', f"https://sentry.io/api/0/organizations/{_q(orgs[0]['slug'])}/issues/", c.token, params={'query': _s(p, 'query', 'is:unresolved', 200), 'limit': 15})
    return {'org': orgs[0]['slug'], 'issues': [{'id': i.get('id'), 'title': i.get('title'), 'count': i.get('count'), 'last_seen': i.get('lastSeen'),
                                                'project': (i.get('project') or {}).get('name'), 'link': i.get('permalink')} for i in d or []]}


# ---------------------------------------------------------------- Telegram (jeton de bot)
def _tg(c, method: str, body: Optional[dict] = None) -> dict:
    d = _call('POST', f'https://api.telegram.org/bot{c.token}/{method}', '', json_body=body or {}, scheme='')
    if not d.get('ok'):
        raise AppError('Telegram : ' + str(d.get('description') or 'erreur')[:120], 'APP_ERROR')
    return d


@action('telegram', 'recent_chats', False, 'Derniers messages reçus par le bot (pour retrouver un chat_id)')
def _tg_updates(c, p):
    d = _tg(c, 'getUpdates', {'limit': 20})
    seen = {}
    for u in d.get('result') or []:
        m = u.get('message') or u.get('channel_post') or {}
        ch = m.get('chat') or {}
        if ch.get('id'):
            seen[ch['id']] = {'chat_id': ch['id'], 'name': ch.get('title') or ch.get('username') or ch.get('first_name'), 'last_text': _s(m, 'text', n=160)}
    return {'chats': list(seen.values())}


@action('telegram', 'send_message', True, 'Envoie un message via le bot Telegram', {'chat_id': 'identifiant du chat', 'text': 'le message'})
def _tg_send(c, p):
    _need(p, 'chat_id', 'text')
    d = _tg(c, 'sendMessage', {'chat_id': _s(p, 'chat_id', n=40), 'text': _s(p, 'text', n=3500)})
    return {'sent': True, 'message_id': (d.get('result') or {}).get('message_id')}


# ============================================================
# EXÉCUTION
# ============================================================
def _trim(obj: Any) -> Any:
    s = json.dumps(obj, ensure_ascii=False, default=str)
    if len(s) <= MAX_OUT:
        return obj
    if isinstance(obj, dict):
        return {k: (v[: max(3, len(v) // 3)] if isinstance(v, list) else v) for k, v in obj.items()} | {'truncated': True}
    return {'truncated': True, 'text': s[:MAX_OUT]}


def _err(message: str, code: str = 'APP_ERROR') -> Dict[str, Any]:
    return {'success': False, 'error': message, 'code': code, 'data': None, 'platform': None, 'action_url': None, 'action_label': None}


def _ok(data: Any) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'error': None, 'platform': None, 'action_url': None, 'action_label': None}


def _connection(user_id: int, slug: str):
    from plugins_handlers import get_user_connection, get_connection_token
    conn = get_user_connection(user_id, slug)
    if not conn:
        return None, None
    return conn, get_connection_token(conn)


def list_connected_apps(user_id: int) -> Dict[str, Any]:
    from plugins_handlers import get_user_connection
    connected, missing = [], []
    for slug, acts in ACTIONS.items():
        conn = None
        try:
            conn = get_user_connection(user_id, slug)
        except Exception:
            pass
        if conn:
            connected.append({'app': slug, 'name': LABELS.get(slug, slug), 'account': getattr(conn, 'account_name', '') or '',
                              'actions': [{'action': n, 'write': a['write'], 'description': a['desc'], 'params': a['params']} for n, a in acts.items()]})
        else:
            missing.append(LABELS.get(slug, slug))
    return _ok({'connected': connected, 'not_connected': missing,
                'how_to_connect': "Page Plugins du site : bouton « Install » de l'app (connexion en un clic, sans créer de clé).",
                'note': "Lecture avec app_read ; écriture avec app_write seulement si l'utilisateur l'a clairement demandée."})


def run(user_id: int, app: str, act: str, params: dict, write: bool, user_message: Optional[str]) -> Dict[str, Any]:
    app, act = (app or '').strip().lower(), (act or '').strip().lower()
    acts = ACTIONS.get(app)
    if not acts:
        return _err(f"App inconnue « {app} ». Prises en charge : {', '.join(sorted(ACTIONS))}.", 'UNKNOWN_APP')
    spec = acts.get(act)
    if not spec:
        return _err(f"Action « {act} » inconnue pour {app}. Actions : {', '.join(acts)}.", 'UNKNOWN_ACTION')
    if spec['write'] != write:
        return _err(f"« {act} » est une action {'d’écriture : utilise app_write' if spec['write'] else 'de lecture : utilise app_read'}.", 'WRONG_TOOL')
    if write:
        try:
            import platform_tools
            refusal = platform_tools.action_allowed('create_branch', user_message)      # test générique « ordre clair, pas une simple question »
        except Exception:
            refusal = None
        if refusal:
            return _err(refusal, 'NOT_REQUESTED')
    conn, token = _connection(user_id, app)
    if not conn or not token:
        return _err(f"{LABELS.get(app, app)} n'est pas connecté. Demande à l'utilisateur de l'installer dans la page Plugins (bouton « Install »).", 'NOT_CONNECTED')
    try:
        data = spec['fn'](_Ctx(token, conn), params if isinstance(params, dict) else {})
    except AppError as e:
        return _err(e.message, e.code)
    except Exception as e:
        logger.error(f'[AppTools] {app}.{act}: {type(e).__name__}: {e}')
        return _err(f'Erreur inattendue ({type(e).__name__}) pendant {app}.{act}.', 'APP_ERROR')
    return _ok(_trim(data))


def tools_definition() -> List[Dict[str, Any]]:
    apps = ', '.join(sorted(ACTIONS))

    def fn(name, desc, props, req):
        return {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": props, "required": req}}}
    app_p = {"type": "string", "description": f"Slug de l'app : {apps}"}
    act_p = {"type": "string", "description": "Nom de l'action (voir list_connected_apps)"}
    par_p = {"type": "object", "description": "Paramètres de l'action"}
    return [
        fn("list_connected_apps", ("Liste les applications que l'utilisateur a connectées (Slack, Notion, Linear, Gmail, Agenda, Drive, Sheets, Outlook, Jira, "
                                   "Asana, Airtable, HubSpot, Stripe, Sentry, Telegram) et ce que tu peux y faire. Appelle-le d'abord quand la demande concerne "
                                   "l'une de ces apps."), {}, []),
        fn("app_read", "LIT dans une application connectée (messages, pages, e-mails, événements, fichiers, tâches, lignes...). Sans effet de bord.",
           {"app": app_p, "action": act_p, "params": par_p}, ["app", "action"]),
        fn("app_write", ("ÉCRIT dans une application connectée (envoyer un e-mail ou un message, créer une page/tâche/ticket/événement, ajouter une ligne). "
                         "À n'utiliser que si l'utilisateur l'a clairement demandé. Si plusieurs apps conviennent, demande laquelle. "
                         "Dis ensuite précisément ce qui a été fait."),
           {"app": app_p, "action": act_p, "params": par_p}, ["app", "action", "params"]),
    ]


def execute(tool_name: str, args: Dict[str, Any], user_id: int, user_message: Optional[str] = None) -> Dict[str, Any]:
    a = args or {}
    try:
        if tool_name == 'list_connected_apps':
            return list_connected_apps(user_id)
        if tool_name == 'app_read':
            return run(user_id, a.get('app'), a.get('action'), a.get('params') or {}, False, user_message)
        if tool_name == 'app_write':
            return run(user_id, a.get('app'), a.get('action'), a.get('params') or {}, True, user_message)
    except Exception as e:
        logger.error(f'[AppTools] {tool_name}: {e}', exc_info=True)
        return _err(f'Erreur ({type(e).__name__}) pendant {tool_name}.', 'APP_ERROR')
    return _err(f'Outil inconnu : {tool_name}', 'UNKNOWN_TOOL')

"""
mcp_hub_server.py — Mindus Forge comme serveur MCP (JSON-RPC « Streamable HTTP », sans état)
et comme serveur d'autorisation OAuth 2.1 (PKCE S256) pour les IA externes.

Indépendant de Flask : les routes (mcp_hub_routes.py) ne font que transporter les messages.
Les jetons et les codes ne sont conservés que sous forme d'empreintes SHA-256.
"""
import base64
import hashlib
import hmac
import logging
import secrets
import time
from urllib.parse import urlsplit

from mcp_hub_service import HubError, clean_text, validate_args
from mcp_hub_store import dumps, loads, now
from mcp_hub_tools import DEFAULT_SCOPES, SCOPES, ToolError, render

logger = logging.getLogger(__name__)

PROTOCOL_VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
CODE_TTL = 600
ACCESS_TTL = 3600
REFRESH_TTL = 30 * 86400
MAX_REGISTRATIONS_PER_HOUR = 60
SERVER_INFO = {'name': 'mindus-forge', 'title': 'Mindus Forge', 'version': '1.0.0'}
INSTRUCTIONS = ('Mindus Forge projects, repositories and AI. File changes create new versions without publishing; '
                'deploy_project and update_repository need the user to approve them in Mindus Forge.')


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def scopes_for_api_key(key_scopes):
    """Une clé API existante : « read » donne la lecture ; « write » ou « admin » donnent tout ce que
    le compte peut faire lui-même (jamais de droit d'administration de la plateforme)."""
    held = set(key_scopes or ())
    if held & {'write', 'admin'}:
        return set(SCOPES)
    return {'mcp:read'} if 'read' in held else set()


class MCPServer:
    def __init__(self, hub, tools, base_url_for_approval=lambda: ''):
        self.hub = hub
        self.tools = {t.name: t for t in tools}
        self.approval_base = base_url_for_approval
        hub.native_runner = self.run_approved

    def run_approved(self, user_id, name, arguments):
        return render(self.tools[name].handler(user_id, arguments))

    def handle(self, user_id, scopes, message):
        """Traite un message JSON-RPC. Retourne la réponse, ou None pour une notification."""
        if not isinstance(message, dict) or message.get('jsonrpc') != '2.0' or not isinstance(message.get('method'), str):
            return self._error(None, -32600, 'Invalid JSON-RPC request.')
        method, ident = message['method'], message.get('id')
        params = message.get('params') if isinstance(message.get('params'), dict) else {}
        if 'id' not in message:
            return None
        if method == 'initialize':
            wanted = params.get('protocolVersion')
            return self._ok(ident, {
                'protocolVersion': wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                'capabilities': {'tools': {'listChanged': False}}, 'serverInfo': SERVER_INFO,
                'instructions': INSTRUCTIONS})
        if method == 'ping':
            return self._ok(ident, {})
        if method == 'tools/list':
            return self._ok(ident, {'tools': [t.describe() for t in self.tools.values() if t.scope in scopes]})
        if method == 'tools/call':
            return self._call(ident, user_id, scopes, params)
        return self._error(ident, -32601, 'Method not found.')

    def _call(self, ident, user_id, scopes, params):
        tool = self.tools.get(str(params.get('name')))
        if not tool:
            return self._error(ident, -32602, 'Unknown tool.')
        if tool.scope not in scopes:
            return self._result(ident, f'Permission "{tool.scope}" was not granted to this client.', True)
        arguments = params.get('arguments') or {}
        if not isinstance(arguments, dict) or len(dumps(arguments)) > 6_000_000:
            return self._error(ident, -32602, 'Invalid arguments.')
        errors = validate_args(arguments, tool.schema)
        if errors:
            return self._result(ident, 'Invalid arguments: ' + '; '.join(errors), True)
        started = time.monotonic()
        try:
            self.hub.check_rate(user_id)
            if tool.approval:
                approval = self.hub.request_approval(user_id, tool.name, arguments, 'mcp_server')
                link = f'{self.approval_base()}/my-integrations#confirm-{approval}'
                return self._result(ident, 'Not executed yet. The user must approve this action in Mindus Forge '
                                           f'within 10 minutes: {link}', False)
            text = render(tool.handler(user_id, arguments))
        except (ToolError, HubError) as e:
            self._log(user_id, tool.name, 'error', str(e), started)
            return self._result(ident, str(e), True)
        except Exception:
            logger.exception(f'MCP tool {tool.name}')
            self._log(user_id, tool.name, 'error', 'internal error', started)
            return self._result(ident, 'The tool failed because of an internal error.', True)
        self._log(user_id, tool.name, 'ok', '', started)
        return self._result(ident, text, False)

    def _log(self, user_id, tool, status, detail, started):
        self.hub.log(user_id, None, tool, 'mcp_server', status, detail, int((time.monotonic() - started) * 1000))

    @staticmethod
    def _ok(ident, result):
        return {'jsonrpc': '2.0', 'id': ident, 'result': result}

    def _result(self, ident, text, is_error):
        return self._ok(ident, {'content': [{'type': 'text', 'text': text}], 'isError': is_error})

    @staticmethod
    def _error(ident, code, message):
        return {'jsonrpc': '2.0', 'id': ident, 'error': {'code': code, 'message': message}}


class OAuthError(Exception):
    def __init__(self, error, description, status=400):
        super().__init__(description)
        self.error, self.description, self.status = error, description, status


def valid_redirect(uri):
    try:
        parts = urlsplit(str(uri))
    except ValueError:
        return False
    if not parts.scheme or parts.fragment or len(uri) > 500 or any(c in uri for c in ' \r\n<>"\\'):
        return False
    if parts.scheme == 'https':
        return bool(parts.hostname)
    if parts.scheme == 'http':
        return parts.hostname in ('localhost', '127.0.0.1', '::1')
    # Applications de bureau (cursor://, vscode://…) ; jamais les schémas qui exécutent ou lisent localement.
    return parts.scheme not in ('javascript', 'data', 'file', 'vbscript', 'blob', 'about')


class AuthServer:
    def __init__(self, store, api_key_lookup=None, user_active=lambda user_id: True):
        self.db, self.api_key_lookup, self.user_active = store, api_key_lookup, user_active

    # ------------------------------------------------------------ clients
    def register(self, data):
        uris = data.get('redirect_uris') if isinstance(data, dict) else None
        if not isinstance(uris, list) or not 1 <= len(uris) <= 10 or not all(isinstance(u, str) and valid_redirect(u) for u in uris):
            raise OAuthError('invalid_redirect_uri', 'redirect_uris must be https, loopback http or an app scheme.')
        recent = self.db.one('SELECT COUNT(*) AS n FROM mcp_oauth_clients WHERE created_at > :t', t=now() - 3600)['n']
        if recent >= MAX_REGISTRATIONS_PER_HOUR:
            raise OAuthError('temporarily_unavailable', 'Too many registrations. Retry later.', 429)
        client_id = 'mcp_client_' + secrets.token_urlsafe(18)
        name = clean_text(data.get('client_name') or 'MCP client', 80)
        self.db.insert('mcp_oauth_clients', returning=None, client_id=client_id, name=name, redirect_uris=dumps(uris),
                       created_at=now())
        return {'client_id': client_id, 'client_name': name, 'redirect_uris': uris, 'client_id_issued_at': now(),
                'token_endpoint_auth_method': 'none', 'grant_types': ['authorization_code', 'refresh_token'],
                'response_types': ['code']}

    def client(self, client_id):
        row = self.db.one('SELECT * FROM mcp_oauth_clients WHERE client_id = :c', c=str(client_id or ''))
        return dict(row, redirect_uris=loads(row['redirect_uris'], [])) if row else None

    def check_request(self, params, resource_url):
        """Valide la demande d'autorisation AVANT toute redirection (sinon : redirection ouverte)."""
        client = self.client(params.get('client_id'))
        if not client:
            raise OAuthError('invalid_client', 'Unknown application.')
        redirect_uri = params.get('redirect_uri') or ''
        if redirect_uri not in client['redirect_uris']:
            raise OAuthError('invalid_request', 'redirect_uri does not match the registration.')
        if params.get('response_type') != 'code':
            raise OAuthError('unsupported_response_type', 'Only the authorization code flow is supported.')
        challenge = params.get('code_challenge') or ''
        if params.get('code_challenge_method') != 'S256' or not 43 <= len(challenge) <= 128:
            raise OAuthError('invalid_request', 'PKCE with S256 is required.')
        resource = (params.get('resource') or '').rstrip('/')
        if resource and resource != resource_url.rstrip('/'):
            raise OAuthError('invalid_target', 'This server cannot issue tokens for that resource.')
        requested = [s for s in (params.get('scope') or '').split() if s in SCOPES] or list(SCOPES)
        return {'client': client, 'redirect_uri': redirect_uri, 'challenge': challenge, 'resource': resource,
                'scopes': requested, 'state': (params.get('state') or '')[:500]}

    def issue_code(self, user_id, request, granted):
        granted = [s for s in request['scopes'] if s in set(granted)] or list(DEFAULT_SCOPES)
        code = secrets.token_urlsafe(32)
        self.db.insert('mcp_oauth_codes', returning=None, code_hash=digest(code), client_id=request['client']['client_id'],
                       user_id=user_id, redirect_uri=request['redirect_uri'], scopes=' '.join(granted),
                       challenge=request['challenge'], resource=request['resource'], expires_at=now() + CODE_TTL,
                       grant_id=secrets.token_urlsafe(18))
        return code

    # ------------------------------------------------------------ jetons
    def token(self, form):
        kind = form.get('grant_type')
        if kind == 'authorization_code':
            return self._exchange(form)
        if kind == 'refresh_token':
            return self._refresh(form)
        raise OAuthError('unsupported_grant_type', 'Use authorization_code or refresh_token.')

    def _exchange(self, form):
        key = digest(form.get('code') or '')
        row = self.db.one('SELECT * FROM mcp_oauth_codes WHERE code_hash = :h', h=key)
        if not row or row['expires_at'] < now() or row['client_id'] != form.get('client_id'):
            raise OAuthError('invalid_grant', 'Invalid or expired code.')
        if not self.db.execute('UPDATE mcp_oauth_codes SET used = 1 WHERE code_hash = :h AND used = 0', h=key):
            self.revoke_grant(row['grant_id'])          # code rejoué : tout ce qu'il a produit est annulé
            raise OAuthError('invalid_grant', 'This code was already used.')
        verifier = form.get('code_verifier') or ''
        computed = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        if not hmac.compare_digest(computed, row['challenge']) or form.get('redirect_uri') != row['redirect_uri']:
            raise OAuthError('invalid_grant', 'PKCE verifier or redirect_uri does not match.')
        return self._issue(row['grant_id'], row['client_id'], row['user_id'], row['scopes'])

    def _refresh(self, form):
        row = self.db.one("SELECT * FROM mcp_oauth_tokens WHERE token_hash = :h AND kind = 'refresh'",
                          h=digest(form.get('refresh_token') or ''))
        if not row or row['client_id'] != form.get('client_id') or row['expires_at'] < now():
            raise OAuthError('invalid_grant', 'Invalid or expired refresh token.')
        if not self.db.execute('UPDATE mcp_oauth_tokens SET revoked = 1 WHERE id = :i AND revoked = 0', i=row['id']):
            self.revoke_grant(row['grant_id'])          # ancien jeton réutilisé : vol probable
            raise OAuthError('invalid_grant', 'Refresh token reuse detected; access was revoked.')
        if not self.user_active(row['user_id']):
            raise OAuthError('invalid_grant', 'This account cannot use this application.')
        return self._issue(row['grant_id'], row['client_id'], row['user_id'], row['scopes'])

    def _issue(self, grant_id, client_id, user_id, scopes):
        access, refresh = 'mcp_at_' + secrets.token_urlsafe(32), 'mcp_rt_' + secrets.token_urlsafe(32)
        for kind, value, ttl in (('access', access, ACCESS_TTL), ('refresh', refresh, REFRESH_TTL)):
            self.db.insert('mcp_oauth_tokens', grant_id=grant_id, client_id=client_id, user_id=user_id, kind=kind,
                           token_hash=digest(value), scopes=scopes, expires_at=now() + ttl, created_at=now())
        return {'access_token': access, 'token_type': 'Bearer', 'expires_in': ACCESS_TTL, 'refresh_token': refresh,
                'scope': scopes}

    def authenticate(self, token):
        """Retourne (user_id, scopes) ou None."""
        if not token or len(token) > 500:
            return None
        if token.startswith('mcp_at_'):
            row = self.db.one("SELECT * FROM mcp_oauth_tokens WHERE token_hash = :h AND kind = 'access' AND revoked = 0",
                              h=digest(token))
            if not row or row['expires_at'] < now():
                return None
            user_id, scopes = row['user_id'], set(row['scopes'].split())
            if (row['last_used_at'] or 0) < now() - 60:
                self.db.update('mcp_oauth_tokens', {'id': row['id']}, last_used_at=now())
        else:
            found = self.api_key_lookup(token) if self.api_key_lookup else None
            if not found:
                return None
            user_id, scopes = found[0], scopes_for_api_key(found[1])
        return (user_id, scopes) if self.user_active(user_id) else None

    def revoke(self, token):
        row = self.db.one('SELECT grant_id FROM mcp_oauth_tokens WHERE token_hash = :h', h=digest(token or ''))
        if row:
            self.revoke_grant(row['grant_id'])

    def revoke_grant(self, grant_id, user_id=None):
        where = {'grant_id': grant_id} if user_id is None else {'grant_id': grant_id, 'user_id': user_id}
        return self.db.update('mcp_oauth_tokens', where, revoked=1)

    def grants(self, user_id):
        """Applications autorisées par l'utilisateur."""
        rows = self.db.all('SELECT t.grant_id, t.scopes, t.created_at, t.last_used_at, t.kind, c.name '
                           'FROM mcp_oauth_tokens t LEFT JOIN mcp_oauth_clients c ON c.client_id = t.client_id '
                           'WHERE t.user_id = :u AND t.revoked = 0 AND t.expires_at > :n ORDER BY t.id', u=user_id, n=now())
        out = {}
        for r in rows:
            item = out.setdefault(r['grant_id'], {'grant_id': r['grant_id'], 'name': r['name'] or 'MCP client',
                                                  'scopes': r['scopes'].split(), 'since': r['created_at'],
                                                  'last_used_at': None})
            item['last_used_at'] = max(item['last_used_at'] or 0, r['last_used_at'] or 0) or None
        return list(out.values())

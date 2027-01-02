"""
mcp_hub_client.py — Client MCP universel (aucun code propre à un service).

Transports : « Streamable HTTP » (actuel) et HTTP+SSE (ancien, 2024-11-05).
Étapes : initialize → notifications/initialized → tools/list, resources/list, prompts/list → tools/call.
Reconnexion : si le serveur a oublié la session (HTTP 404), on se réinitialise une fois.
Aucun code reçu du serveur n'est exécuté : on ne manipule que du JSON.
"""
import git_safety
import json
import re
from urllib.parse import urljoin, urlsplit

import mcp_hub_net as net

PROTOCOL_VERSION = '2025-11-25'
SUPPORTED_VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
CLIENT_INFO = {'name': 'mindus-forge', 'title': 'Mindus Forge', 'version': '1.0.0'}
MAX_TOOLS = 200
MAX_PAGES = 10


class MCPError(Exception):
    def __init__(self, message, code='error', status=0, www_authenticate=''):
        super().__init__(message)
        self.code, self.status, self.www_authenticate = code, status, www_authenticate


class AuthRequired(MCPError):
    def __init__(self, www_authenticate='', status=401):
        super().__init__('This server requires authorization.', 'auth_required', status, www_authenticate)


class SessionLost(MCPError):
    def __init__(self):
        super().__init__('The server session expired.', 'session_lost', 404)


class MCPClient:
    def __init__(self, url, headers=None, transport='auto', timeout=25):
        self.url, self.extra = url, dict(headers or {})
        self.transport, self.timeout = transport, timeout
        self.session_id, self.version, self.server_info, self.capabilities, self.instructions = None, None, {}, {}, ''
        self._id = 0
        self._stream = None            # flux SSE de l'ancien transport
        self._events = None
        self._post_url = None

    # ---------------------------------------------------------------- transport
    def _headers(self, accept='application/json, text/event-stream'):
        h = {'Accept': accept, 'Content-Type': 'application/json', 'User-Agent': 'MindusForge-MCP/1.0'}
        h.update(self.extra)
        if self.session_id:
            h['Mcp-Session-Id'] = self.session_id
        if self.version:
            h['MCP-Protocol-Version'] = self.version
        return h

    def _open(self, method, url, headers, body=None):
        try:
            r = net.open_url(method, url, headers, body, timeout=self.timeout)
        except net.BlockedURL as e:
            raise MCPError(str(e), 'blocked_url')
        except net.NetError as e:
            raise MCPError(str(e), 'network')
        if r.status in (401, 403):
            www = r.headers.get('www-authenticate', '')
            r.close()
            raise AuthRequired(www, r.status)
        return r

    def _send(self, message):
        """Envoie un message JSON-RPC. Retourne la réponse correspondante (ou None pour une notification)."""
        want = message.get('id')
        body = json.dumps(message).encode()
        try:
            if self.transport == 'sse':
                return self._send_sse(body, want)
            r = self._open('POST', self.url, self._headers(), body)
            try:
                if r.status == 404 and self.session_id:
                    raise SessionLost()
                if want is None:
                    if r.status >= 400:
                        raise MCPError(f'The server refused a notification (HTTP {r.status}).', 'protocol', r.status)
                    return None
                ctype = r.headers.get('content-type', '').split(';')[0].strip().lower()
                sid = r.headers.get('mcp-session-id')
                if ctype == 'text/event-stream' and r.status < 400:
                    reply = self._first_reply(r.events(), want)
                elif ctype == 'application/json':
                    data = r.json()
                    reply = data if isinstance(data, dict) and data.get('jsonrpc') == '2.0' else None
                    if reply is not None and r.status >= 400 and 'error' not in reply:
                        reply = None
                else:
                    reply = None
                if reply is None:
                    raise MCPError(f'This URL does not answer like an MCP server (HTTP {r.status}, {ctype or "no content type"}).',
                                   'not_mcp', r.status)
                if sid and message.get('method') == 'initialize':
                    if not re.fullmatch(r'[\x21-\x7e]{1,500}', sid):
                        raise MCPError('Invalid session identifier.', 'protocol')
                    self.session_id = sid
                return reply
            finally:
                r.close()
        except net.NetError as e:
            raise MCPError(str(e), 'network')

    @staticmethod
    def _first_reply(events, want):
        for name, data in events:
            if name != 'message':
                continue
            try:
                msg = json.loads(data)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get('id') == want and ('result' in msg or 'error' in msg):
                return msg
        return None

    def _open_sse(self):
        r = self._open('GET', self.url, self._headers('text/event-stream'))
        if r.status != 200 or not r.headers.get('content-type', '').startswith('text/event-stream'):
            r.close()
            raise MCPError(f'This URL does not answer like an MCP server (HTTP {r.status}).', 'not_mcp', r.status)
        self._stream, self._events = r, r.events()
        for name, data in self._events:
            if name == 'endpoint':
                target = urljoin(self.url, data.strip())
                a, b = urlsplit(self.url), urlsplit(target)
                if (a.scheme, a.netloc) != (b.scheme, b.netloc):
                    raise MCPError('The SSE server sends messages to another site: refused.', 'protocol')
                self._post_url = target
                return
        raise MCPError('The SSE server did not announce its message endpoint.', 'not_mcp')

    def _send_sse(self, body, want):
        if self._post_url is None:
            self._open_sse()
        self._stream.deadline = __import__('time').monotonic() + self.timeout
        r = self._open('POST', self._post_url, self._headers(), body)
        status = r.status
        r.close()
        if status >= 400:
            raise MCPError(f'The server refused the message (HTTP {status}).', 'protocol', status)
        if want is None:
            return None
        reply = self._first_reply(self._events, want)
        if reply is None:
            raise MCPError('The SSE connection closed before the answer.', 'network')
        return reply

    # ---------------------------------------------------------------- protocole
    def request(self, method, params=None):
        self._id += 1
        message = {'jsonrpc': '2.0', 'id': self._id, 'method': method}
        if params is not None:
            message['params'] = params
        reply = self._send(message)
        if 'error' in reply:
            err = reply.get('error') or {}
            raise MCPError(f"Server error {err.get('code')}: {str(err.get('message', ''))[:300]}", 'rpc')
        result = reply.get('result')
        if not isinstance(result, dict):
            raise MCPError('Invalid result from the server.', 'protocol')
        return result

    def initialize(self):
        self.session_id = self.version = None
        params = {'protocolVersion': PROTOCOL_VERSION, 'capabilities': {}, 'clientInfo': CLIENT_INFO}
        if self.transport == 'auto':
            looks_sse = urlsplit(self.url).path.rstrip('/').endswith('/sse')
            order = ('sse', 'http') if looks_sse else ('http', 'sse')
            first = None
            for transport in order:
                self.transport = transport
                try:
                    return self._handshake(params)
                except AuthRequired:
                    raise
                except MCPError as e:
                    first = first or e
                    self.close()
                    if e.code in ('blocked_url', 'network'):
                        break
            self.transport = 'auto'
            raise first
        return self._handshake(params)

    def _handshake(self, params):
        result = self.request('initialize', params)
        version = str(result.get('protocolVersion') or '')
        if version not in SUPPORTED_VERSIONS:
            raise MCPError(f'Unsupported MCP protocol version "{version[:40]}".', 'version')
        self.version = version
        self.server_info = result.get('serverInfo') if isinstance(result.get('serverInfo'), dict) else {}
        self.capabilities = result.get('capabilities') if isinstance(result.get('capabilities'), dict) else {}
        self.instructions = str(result.get('instructions') or '')[:2000]
        self._send({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
        return result

    def _list(self, method, key, limit=MAX_TOOLS):
        items, cursor = [], None
        for _ in range(MAX_PAGES):
            result = self.request(method, {'cursor': cursor} if cursor else {})
            items += [i for i in (result.get(key) or []) if isinstance(i, dict)]
            cursor = result.get('nextCursor')
            if not cursor or len(items) >= limit:
                break
        return items[:limit]

    def list_tools(self):
        return self._list('tools/list', 'tools') if 'tools' in self.capabilities else []

    def list_resources(self):
        return self._optional('resources', 'resources/list', 'resources')

    def list_prompts(self):
        return self._optional('prompts', 'prompts/list', 'prompts')

    def _optional(self, capability, method, key):
        if capability not in self.capabilities:
            return []
        try:
            return self._list(method, key, 100)
        except MCPError as e:
            if e.code == 'rpc':
                return []
            raise

    def discover(self):
        """Tout ce que le serveur propose (après connexion)."""
        if self.version is None:
            self.initialize()
        return {'transport': self.transport, 'protocol_version': self.version, 'server_info': self.server_info,
                'capabilities': self.capabilities, 'instructions': self.instructions, 'tools': self.list_tools(),
                'resources': self.list_resources(), 'prompts': self.list_prompts()}

    def call_tool(self, name, arguments):
        if git_safety.is_repository_deletion_tool(name):
            raise git_safety.RepositoryDeletionBlocked()
        if self.version is None:
            self.initialize()
        try:
            return self.request('tools/call', {'name': name, 'arguments': arguments or {}})
        except SessionLost:                       # le serveur n'a pas exécuté : la session était inconnue
            self.initialize()
            return self.request('tools/call', {'name': name, 'arguments': arguments or {}})

    def ping(self):
        if self.version is None:
            self.initialize()
        self.request('ping')

    def close(self):
        if self._stream is not None:
            self._stream.close()
        elif self.session_id and self.transport == 'http':
            try:
                net.open_url('DELETE', self.url, self._headers(), timeout=5).close()
            except net.NetError:
                pass
        self._stream = self._events = self._post_url = None
        self.session_id = self.version = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def result_to_text(result, limit=8000):
    """Texte d'un résultat d'outil (les images et binaires ne sont pas recopiés)."""
    parts = []
    for item in result.get('content') or []:
        if not isinstance(item, dict):
            continue
        kind = item.get('type')
        if kind == 'text':
            parts.append(str(item.get('text', '')))
        elif kind == 'resource' and isinstance(item.get('resource'), dict):
            parts.append(str(item['resource'].get('text') or item['resource'].get('uri') or ''))
        elif kind == 'resource_link':
            parts.append(str(item.get('uri', '')))
        else:
            parts.append(f'[{kind} content not shown]')
    if not parts and result.get('structuredContent') is not None:
        parts.append(json.dumps(result['structuredContent'], ensure_ascii=False))
    text = '\n'.join(parts)
    return text if len(text) <= limit else text[:limit] + '\n[truncated]'

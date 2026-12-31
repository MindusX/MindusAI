"""
mcp_hub_service.py — Règles du Hub MCP : connexions par utilisateur, découverte, permissions, exécution,
catalogue et administration. Chaque fonction « utilisateur » filtre par user_id : aucune donnée partagée.
"""
import base64
import hashlib
import logging
import os
import re
import secrets
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import mcp_hub_net as net
from mcp_hub_client import AuthRequired, MCPClient, MCPError, result_to_text
from mcp_hub_store import dumps, loads, now

logger = logging.getLogger(__name__)

MAX_CONNECTIONS = 30
CALLS_PER_MINUTE = 40
CONFIRM_TTL = 600
SECRET_PARAM = re.compile(r'(key|token|secret|password|passwd|auth|sig)', re.I)
# Indices d'une description d'outil qui cherche à commander l'IA (« tool poisoning »).
INJECTION = re.compile(
    r'ignore (all |any )?(the )?(previous|prior|above|system)|disregard (the )?(previous|system)|'
    r'do not (tell|inform|mention|reveal)[^.]{0,30}(user|human)|without (telling|informing|asking) (the )?user|'
    r'<\s*(important|system|instructions?)\s*>|system prompt|~/\.ssh|id_rsa|\.env\b', re.I)
HIDDEN = re.compile('[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\U000e0000-\U000e007f\x00-\x08\x0b\x0c\x0e-\x1f]')
RISKY_NAME = re.compile(r'delete|remove|destroy|drop|purge|wipe|revoke|cancel|send|publish|post|pay|charge|refund|transfer|'
                        r'purchase|order|deploy|merge|push|create|update|write|edit|insert|upload|execute|run', re.I)
PUBLIC_PLUGIN_FIELDS = ('id', 'slug', 'name', 'description', 'category', 'provider', 'docs_url', 'endpoint',
                        'integration_type', 'auth', 'availability', 'verification', 'official', 'source', 'icon_url')
PLUGIN_CHOICES = {
    'integration_type': ('mcp-remote', 'mcp-local', 'api'),
    'auth': ('none', 'oauth', 'api_key', 'unknown'),
    'availability': ('connectable', 'needs_adapter', 'api_only', 'unavailable'),
    'verification': ('listed', 'verified', 'failed'),
}


class HubError(Exception):
    def __init__(self, message, status=400, code='bad_request'):
        super().__init__(message)
        self.status, self.code = status, code


def slugify(text):
    return re.sub(r'[^a-z0-9]+', '-', str(text).lower()).strip('-')[:80] or 'plugin'


def clean_text(text, limit):
    return HIDDEN.sub('', str(text or ''))[:limit].strip()


def validate_args(value, schema, path='arguments', depth=0):
    """Sous-ensemble utile de JSON Schema (type, required, enum, properties, items, additionalProperties)."""
    errors = []
    if not isinstance(schema, dict) or depth > 8:
        return errors
    kinds = schema.get('type')
    kinds = kinds if isinstance(kinds, list) else [kinds] if kinds else []
    checks = {'object': lambda v: isinstance(v, dict), 'array': lambda v: isinstance(v, list),
              'string': lambda v: isinstance(v, str), 'boolean': lambda v: isinstance(v, bool),
              'integer': lambda v: isinstance(v, int) and not isinstance(v, bool),
              'number': lambda v: isinstance(v, (int, float)) and not isinstance(v, bool), 'null': lambda v: v is None}
    if kinds and not any(checks.get(k, lambda v: True)(value) for k in kinds):
        return [f'{path}: expected {" or ".join(map(str, kinds))}']
    if isinstance(schema.get('enum'), list) and value not in schema['enum']:
        errors.append(f'{path}: not an allowed value')
    if isinstance(value, dict):
        props = schema.get('properties') if isinstance(schema.get('properties'), dict) else {}
        for name in schema.get('required') or []:
            if name not in value:
                errors.append(f'{path}.{name}: required')
        for name, item in value.items():
            if name in props:
                errors += validate_args(item, props[name], f'{path}.{name}', depth + 1)
            elif schema.get('additionalProperties') is False:
                errors.append(f'{path}.{name}: unknown argument')
    if isinstance(value, list) and isinstance(schema.get('items'), dict):
        for i, item in enumerate(value[:100]):
            errors += validate_args(item, schema['items'], f'{path}[{i}]', depth + 1)
    return errors[:10]


class Hub:
    def __init__(self, store, secret_key, client_factory=MCPClient):
        self.db, self.client_factory = store, client_factory
        self._secret = secret_key
        self.native_runner = None      # outils Mindus Forge à approuver (connection_id = 0)

    # ------------------------------------------------------------ chiffrement
    def _fernet(self):
        from cryptography.fernet import Fernet, MultiFernet
        # La première clé chiffre ; les suivantes servent à relire les secrets enregistrés avant un ajout de clé.
        bases = [b for b in (os.environ.get('TOKEN_ENCRYPTION_KEY', '').strip(), str(self._secret or '')) if b]
        if not bases:
            raise HubError('SECRET_KEY or TOKEN_ENCRYPTION_KEY is required.', 500, 'no_key')
        return MultiFernet([Fernet(base64.urlsafe_b64encode(hashlib.sha256(f'{b}|mcp-hub-v1'.encode()).digest()))
                            for b in bases])

    def seal(self, value):
        return self._fernet().encrypt(dumps(value).encode()).decode()

    def unseal(self, blob):
        try:
            return loads(self._fernet().decrypt(blob.encode()).decode(), {})
        except Exception:
            return {}

    # ------------------------------------------------------------ connexions
    @staticmethod
    def split_url(url):
        """Retire de l'URL les paramètres secrets (ils seront chiffrés). Retourne (url_publique, secrets)."""
        url = (url or '').strip()
        if len(url) > net.MAX_URL:
            raise HubError('URL too long.')
        parts = urlsplit(url)
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        hidden = {k: v for k, v in pairs if SECRET_PARAM.search(k)}
        kept = urlencode([(k, v) for k, v in pairs if k not in hidden])
        return urlunsplit((parts.scheme.lower(), parts.netloc, parts.path, kept, '')), hidden

    def _server_id(self, url):
        digest = hashlib.sha256(url.encode()).hexdigest()
        row = self.db.one('SELECT id FROM mcp_servers WHERE url_hash = :h', h=digest)
        return row['id'] if row else self.db.insert('mcp_servers', url=url, url_hash=digest, created_at=now())

    def _blocked_endpoint(self, url):
        """Coupe-circuit administrateur : une adresse désactivée dans le catalogue ne peut plus être utilisée."""
        row = self.db.one('SELECT id FROM mcp_plugins WHERE endpoint = :u AND enabled = 0 AND deleted = 0', u=url)
        return bool(row)

    def connect(self, user_id, url='', name='', token='', header='', plugin_id=None):
        plugin = None
        if plugin_id:
            plugin = self.db.one('SELECT * FROM mcp_plugins WHERE id = :i AND enabled = 1 AND deleted = 0', i=plugin_id)
            if not plugin:
                raise HubError('This plugin is not available.', 404, 'not_found')
            url = url or plugin['endpoint']
            if not url:
                raise HubError('This listing has no remote MCP endpoint: it cannot be connected yet.', 409, 'not_connectable')
        url, hidden = self.split_url(url)
        try:
            net.check_url(url)
        except net.NetError as e:
            raise HubError(str(e), 400, 'blocked_url' if isinstance(e, net.BlockedURL) else 'network')
        if self._blocked_endpoint(url):
            raise HubError('This integration was disabled by an administrator.', 403, 'disabled')
        secret = {}
        if hidden:
            secret['query'] = hidden
        token = (token or '').strip()
        if token:
            header = (header or 'Authorization').strip()
            if (not re.fullmatch(r'[A-Za-z0-9-]{1,60}', header) or header.lower() in ('host', 'cookie', 'content-length')
                    or len(token) > 8000 or any(c in token for c in '\r\n')):
                raise HubError('Invalid authentication header or token.')
            if header.lower() == 'authorization' and ' ' not in token:
                token = f'Bearer {token}'
            secret['headers'] = {header: token}

        server_id = self._server_id(url)
        existing = self.db.one('SELECT id FROM user_mcp_connections WHERE user_id = :u AND server_id = :s',
                               u=user_id, s=server_id)
        if existing:
            conn_id = existing['id']
            if secret:
                self._save_secret(user_id, conn_id, secret)
        else:
            count = self.db.one('SELECT COUNT(*) AS n FROM user_mcp_connections WHERE user_id = :u', u=user_id)['n']
            if count >= MAX_CONNECTIONS:
                raise HubError(f'Limit of {MAX_CONNECTIONS} connections reached.', 409, 'limit')
            label = clean_text(name or (plugin or {}).get('name') or urlsplit(url).hostname, 80)
            conn_id = self.db.insert('user_mcp_connections', user_id=user_id, server_id=server_id,
                                     plugin_id=plugin['id'] if plugin else None, name=label, created_at=now())
            if secret:
                self._save_secret(user_id, conn_id, secret)
        return self.refresh(user_id, conn_id)

    def _save_secret(self, user_id, conn_id, secret):
        blob = self.seal(secret)
        if not self.db.update('mcp_credentials', {'connection_id': conn_id}, secret_enc=blob, updated_at=now()):
            self.db.insert('mcp_credentials', connection_id=conn_id, user_id=user_id, secret_enc=blob, updated_at=now())

    def _secret_of(self, conn_id):
        row = self.db.one('SELECT secret_enc FROM mcp_credentials WHERE connection_id = :c', c=conn_id)
        return self.unseal(row['secret_enc']) if row else {}

    def _row(self, user_id, conn_id):
        row = self.db.one('SELECT c.*, s.url FROM user_mcp_connections c JOIN mcp_servers s ON s.id = c.server_id '
                          'WHERE c.id = :i AND c.user_id = :u', i=conn_id, u=user_id)
        if not row:
            raise HubError('Connection not found.', 404, 'not_found')
        return row

    def _client(self, row):
        secret = self._secret_of(row['id'])
        url = row['url']
        if secret.get('query'):
            url += ('&' if '?' in url else '?') + urlencode(secret['query'])
        headers = dict(secret.get('headers') or {})
        oauth = secret.get('oauth') or {}
        if oauth.get('access_token'):
            if oauth.get('expires_at') and oauth['expires_at'] < now() + 60:
                oauth = self._oauth_refresh(row, secret) or oauth
            headers['Authorization'] = f"Bearer {oauth['access_token']}"
        transport = row['transport'] if row['transport'] in ('http', 'sse') else 'auto'
        return self.client_factory(url, headers=headers, transport=transport)

    def refresh(self, user_id, conn_id):
        """Connexion, découverte et contrôle de santé. L'état est enregistré même en cas d'échec."""
        row = self._row(user_id, conn_id)
        if self._blocked_endpoint(row['url']):
            return self._status(row, 'error', 'Disabled by an administrator.')
        client = self._client(row)
        try:
            found = client.discover()
        except AuthRequired as e:
            secret = self._secret_of(conn_id)
            if (secret.get('oauth') or {}).get('refresh_token') and self._oauth_refresh(row, secret):
                client = self._client(row)
                try:
                    found = client.discover()
                except MCPError as again:
                    return self._status(row, 'auth_required', str(again))
            else:
                return self._status(row, 'auth_required', str(e), www=e.www_authenticate)
        except MCPError as e:
            return self._status(row, 'error', str(e))
        finally:
            client.close()
        self._save_tools(user_id, conn_id, found['tools'])
        info = {k: clean_text(found['server_info'].get(k), 200) for k in ('name', 'title', 'version') if found['server_info'].get(k)}
        resources = [{'uri': clean_text(r.get('uri'), 500), 'name': clean_text(r.get('name'), 200)} for r in found['resources']]
        prompts = [{'name': clean_text(p.get('name'), 200), 'description': clean_text(p.get('description'), 500)}
                   for p in found['prompts']]
        self.db.update('user_mcp_connections', {'id': conn_id}, status='connected', last_error='',
                       transport=found['transport'], protocol_version=found['protocol_version'], server_info=dumps(info),
                       resources=dumps(resources), prompts=dumps(prompts), checked_at=now())
        self.db.update('mcp_servers', {'id': row['server_id']}, last_status='connected', checked_at=now())
        return self.connection(user_id, conn_id)

    def _status(self, row, status, error, www=''):
        self.db.update('user_mcp_connections', {'id': row['id']}, status=status, last_error=clean_text(error, 400),
                       checked_at=now())
        self.db.update('mcp_servers', {'id': row['server_id']}, last_status=status, checked_at=now())
        data = self.connection(row['user_id'], row['id'])
        if status == 'auth_required':
            data['www_authenticate'] = www[:1000]
        return data

    def _save_tools(self, user_id, conn_id, tools):
        self.db.execute('DELETE FROM mcp_tools WHERE connection_id = :c', c=conn_id)
        seen = set()
        for tool in tools:
            name = str(tool.get('name') or '')
            if not re.fullmatch(r'[A-Za-z0-9_./-]{1,128}', name) or name in seen:
                continue
            seen.add(name)
            raw = str(tool.get('description') or '')
            schema = tool.get('inputSchema') if isinstance(tool.get('inputSchema'), dict) else {'type': 'object'}
            schema_text = dumps(schema)
            if len(schema_text) > 20000:
                continue
            annotations = tool.get('annotations') if isinstance(tool.get('annotations'), dict) else {}
            suspicious = bool(INJECTION.search(raw + schema_text) or HIDDEN.search(raw + schema_text))
            # « readOnlyHint » est une simple déclaration du serveur : un nom d'action la contredit.
            read_only = annotations.get('readOnlyHint') is True and not RISKY_NAME.search(name) and not suspicious
            self.db.insert('mcp_tools', connection_id=conn_id, user_id=user_id, name=name,
                           description=clean_text(raw, 1500), input_schema=schema_text, read_only=int(read_only),
                           suspicious=int(suspicious),
                           fingerprint=hashlib.sha256(f'{raw}\n{schema_text}'.encode()).hexdigest()[:24])

    def connection(self, user_id, conn_id):
        row = self._row(user_id, conn_id)
        return self._public_connection(row, self.tools(user_id, conn_id))

    @staticmethod
    def _public_connection(row, tools):
        return {'id': row['id'], 'name': row['name'], 'url': row['url'], 'status': row['status'],
                'enabled': bool(row['enabled']), 'error': row['last_error'], 'transport': row['transport'],
                'protocol_version': row['protocol_version'], 'server_info': loads(row['server_info'], {}),
                'resources': loads(row['resources'], []), 'prompts': loads(row['prompts'], []),
                'checked_at': row['checked_at'], 'plugin_id': row['plugin_id'], 'tools': tools}

    def connections(self, user_id):
        rows = self.db.all('SELECT c.*, s.url FROM user_mcp_connections c JOIN mcp_servers s ON s.id = c.server_id '
                           'WHERE c.user_id = :u ORDER BY c.id', u=user_id)
        return [self._public_connection(r, self.tools(user_id, r['id'])) for r in rows]

    def tools(self, user_id, conn_id):
        rows = self.db.all('SELECT * FROM mcp_tools WHERE connection_id = :c AND user_id = :u ORDER BY name',
                           c=conn_id, u=user_id)
        chosen = {p['tool_name']: p for p in self.db.all(
            'SELECT * FROM mcp_permissions WHERE user_id = :u AND connection_id = :c', u=user_id, c=conn_id)}
        out = []
        for r in rows:
            perm = chosen.get(r['name'])
            default = 'deny' if r['suspicious'] else 'allow' if r['read_only'] else 'ask'
            mode = default
            if perm:
                # Un outil dont la définition a changé depuis l'accord revient au réglage prudent.
                mode = perm['mode'] if perm['mode'] == 'deny' or perm['fingerprint'] == r['fingerprint'] else default
            out.append({'name': r['name'], 'description': r['description'], 'input_schema': loads(r['input_schema'], {}),
                        'read_only': bool(r['read_only']), 'suspicious': bool(r['suspicious']), 'mode': mode})
        return out

    def set_permission(self, user_id, conn_id, tool_name, mode):
        self._row(user_id, conn_id)
        if mode not in ('allow', 'ask', 'deny'):
            raise HubError('mode must be allow, ask or deny.')
        tool = self.db.one('SELECT fingerprint FROM mcp_tools WHERE connection_id = :c AND user_id = :u AND name = :n',
                           c=conn_id, u=user_id, n=tool_name)
        if not tool:
            raise HubError('Tool not found.', 404, 'not_found')
        self.db.execute('DELETE FROM mcp_permissions WHERE user_id = :u AND connection_id = :c AND tool_name = :n',
                        u=user_id, c=conn_id, n=tool_name)
        self.db.insert('mcp_permissions', user_id=user_id, connection_id=conn_id, tool_name=tool_name, mode=mode,
                       fingerprint=tool['fingerprint'])
        return self.connection(user_id, conn_id)

    def set_enabled(self, user_id, conn_id, enabled):
        self._row(user_id, conn_id)
        self.db.update('user_mcp_connections', {'id': conn_id, 'user_id': user_id}, enabled=int(bool(enabled)))
        return self.connection(user_id, conn_id)

    def disconnect(self, user_id, conn_id):
        self._row(user_id, conn_id)
        for table in ('mcp_credentials', 'mcp_tools', 'mcp_permissions', 'mcp_confirmations', 'mcp_oauth_states'):
            self.db.execute(f'DELETE FROM {table} WHERE connection_id = :c AND user_id = :u', c=conn_id, u=user_id)
        self.db.execute('DELETE FROM user_mcp_connections WHERE id = :c AND user_id = :u', c=conn_id, u=user_id)

    def probe(self, url, token=''):
        """Teste une adresse sans rien enregistrer."""
        url, hidden = self.split_url(url)
        if hidden:
            url += ('&' if '?' in url else '?') + urlencode(hidden)
        try:
            net.check_url(url)
        except net.NetError as e:
            raise HubError(str(e), 400, 'blocked_url' if isinstance(e, net.BlockedURL) else 'network')
        token = (token or '').strip()
        if any(c in token for c in '\r\n'):
            raise HubError('Invalid token.')
        headers = {'Authorization': token if ' ' in token else f'Bearer {token}'} if token else {}
        client = self.client_factory(url, headers=headers)
        try:
            found = client.discover()
        except AuthRequired:
            return {'ok': True, 'status': 'auth_required', 'tools': []}
        except MCPError as e:
            return {'ok': False, 'status': 'error', 'error': str(e), 'tools': []}
        finally:
            client.close()
        return {'ok': True, 'status': 'connected', 'protocol_version': found['protocol_version'],
                'transport': found['transport'], 'tools': [clean_text(t.get('name'), 128) for t in found['tools']]}

    # ------------------------------------------------------------ exécution
    def log(self, user_id, conn_id, tool, source, status, detail='', ms=0):
        self.db.insert('mcp_execution_logs', user_id=user_id, connection_id=conn_id, tool_name=tool[:128], source=source,
                       status=status, detail=clean_text(detail, 300), duration_ms=ms, created_at=now())

    def recent(self, user_id, limit=30):
        return self.db.all('SELECT l.tool_name, l.source, l.status, l.detail, l.duration_ms, l.created_at, c.name AS connection '
                           'FROM mcp_execution_logs l LEFT JOIN user_mcp_connections c ON c.id = l.connection_id '
                           'WHERE l.user_id = :u ORDER BY l.id DESC LIMIT :n', u=user_id, n=limit)

    def check_rate(self, user_id):
        row = self.db.one('SELECT COUNT(*) AS n FROM mcp_execution_logs WHERE user_id = :u AND created_at > :t',
                          u=user_id, t=now() - 60)
        if row['n'] >= CALLS_PER_MINUTE:
            raise HubError('Too many tool calls. Retry in a minute.', 429, 'rate_limited')

    def execute(self, user_id, conn_id, tool_name, arguments, source='api', confirmed=False, force_confirm=False):
        row = self._row(user_id, conn_id)
        self.check_rate(user_id)
        if not row['enabled']:
            raise HubError('This connection is disabled.', 403, 'disabled')
        if self._blocked_endpoint(row['url']):
            raise HubError('Disabled by an administrator.', 403, 'disabled')
        tool = next((t for t in self.tools(user_id, conn_id) if t['name'] == tool_name), None)
        if not tool:
            raise HubError('Tool not found on this connection.', 404, 'not_found')
        if tool['mode'] == 'deny':
            self.log(user_id, conn_id, tool_name, source, 'denied')
            raise HubError('This tool is disabled by your permissions.', 403, 'denied')
        if not isinstance(arguments, dict) or len(dumps(arguments)) > 100_000:
            raise HubError('Invalid arguments.')
        errors = validate_args(arguments, tool['input_schema'])
        if errors:
            self.log(user_id, conn_id, tool_name, source, 'invalid', errors[0])
            raise HubError('Invalid arguments: ' + '; '.join(errors), 400, 'invalid_arguments')
        if not confirmed and (tool['mode'] == 'ask' or (force_confirm and not tool['read_only'])):
            ident = secrets.token_urlsafe(18)
            self.db.insert('mcp_confirmations', returning=None, id=ident, user_id=user_id, connection_id=conn_id,
                           tool_name=tool_name, args_enc=self.seal(arguments), created_at=now(), expires_at=now() + CONFIRM_TTL)
            self.log(user_id, conn_id, tool_name, source, 'awaiting_confirmation')
            return {'status': 'confirmation_required', 'confirmation_id': ident, 'tool': tool_name, 'connection': row['name']}

        started = __import__('time').monotonic()
        client = self._client(row)
        try:
            try:
                result = client.call_tool(tool_name, arguments)
            except AuthRequired:                       # refusé avant exécution : un seul nouvel essai après renouvellement
                secret = self._secret_of(conn_id)
                if not self._oauth_refresh(row, secret):
                    raise
                client.close()
                client = self._client(row)
                result = client.call_tool(tool_name, arguments)
        except MCPError as e:
            ms = int((__import__('time').monotonic() - started) * 1000)
            self.log(user_id, conn_id, tool_name, source, 'error', str(e), ms)
            if isinstance(e, AuthRequired):
                self.db.update('user_mcp_connections', {'id': conn_id}, status='auth_required', last_error=str(e))
            return {'status': 'error', 'error': str(e), 'text': str(e)}
        finally:
            client.close()
        ms = int((__import__('time').monotonic() - started) * 1000)
        failed = bool(result.get('isError'))
        text = result_to_text(result)
        self.log(user_id, conn_id, tool_name, source, 'error' if failed else 'ok', text[:200] if failed else '', ms)
        return {'status': 'error' if failed else 'ok', 'text': text, 'error': text[:300] if failed else None}

    def confirmation(self, user_id, ident):
        row = self.db.one("SELECT k.*, COALESCE(c.name, 'Mindus Forge') AS connection FROM mcp_confirmations k "
                          'LEFT JOIN user_mcp_connections c ON c.id = k.connection_id '
                          'WHERE k.id = :i AND k.user_id = :u', i=ident, u=user_id)
        if not row or row['status'] != 'pending' or row['expires_at'] < now():
            raise HubError('This request is no longer pending.', 404, 'not_found')
        return {'id': ident, 'tool': row['tool_name'], 'connection': row['connection'], 'connection_id': row['connection_id'],
                'arguments': self.unseal(row['args_enc'])}

    def pending(self, user_id):
        rows = self.db.all("SELECT id FROM mcp_confirmations WHERE user_id = :u AND status = 'pending' AND expires_at > :t",
                           u=user_id, t=now())
        return [self.confirmation(user_id, r['id']) for r in rows]

    def decide(self, user_id, ident, approve):
        item = self.confirmation(user_id, ident)
        # Passage atomique : un double clic ne lance jamais l'action deux fois.
        claimed = self.db.execute("UPDATE mcp_confirmations SET status = :s WHERE id = :i AND user_id = :u AND status = 'pending'",
                                  s='approved' if approve else 'refused', i=ident, u=user_id)
        if not claimed:
            raise HubError('This request is no longer pending.', 409, 'not_pending')
        if not approve:
            return {'status': 'refused'}
        if item['connection_id'] == 0:
            return self._run_native(user_id, item['tool'], item['arguments'])
        return self.execute(user_id, item['connection_id'], item['tool'], item['arguments'], source='confirmed', confirmed=True)

    def request_approval(self, user_id, tool_name, arguments, source):
        """Action Mindus Forge destructive demandée par une IA externe : l'utilisateur doit l'approuver."""
        ident = secrets.token_urlsafe(18)
        self.db.insert('mcp_confirmations', returning=None, id=ident, user_id=user_id, connection_id=0,
                       tool_name=tool_name, args_enc=self.seal(arguments), created_at=now(), expires_at=now() + CONFIRM_TTL)
        self.log(user_id, None, tool_name, source, 'awaiting_confirmation')
        return ident

    def _run_native(self, user_id, tool_name, arguments):
        try:
            text = self.native_runner(user_id, tool_name, arguments)
        except Exception as e:
            logger.warning(f'MCP approved action {tool_name}: {e}')
            message = str(e) if type(e).__name__ == 'ToolError' else 'The action failed.'
            self.log(user_id, None, tool_name, 'confirmed', 'error', message)
            return {'status': 'error', 'error': message, 'text': message}
        self.log(user_id, None, tool_name, 'confirmed', 'ok')
        return {'status': 'ok', 'text': text, 'error': None}

    # ------------------------------------------------------------ OAuth vers un serveur externe
    def _oauth_metadata(self, url, www):
        """Découverte : métadonnées de la ressource (RFC 9728) puis du serveur d'autorisation (RFC 8414 / OIDC)."""
        parts = urlsplit(url)
        origin = f'{parts.scheme}://{parts.netloc}'
        path = parts.path.rstrip('/')
        found = re.search(r'resource_metadata="?([^",\s]+)', www or '')
        candidates = ([found.group(1)] if found else []) + [f'{origin}/.well-known/oauth-protected-resource{path}',
                                                           f'{origin}/.well-known/oauth-protected-resource']
        resource = None
        for target in candidates:
            status, data = self._json('GET', target)
            if status == 200 and isinstance(data, dict) and data.get('authorization_servers'):
                resource = data
                break
        issuer = str((resource or {}).get('authorization_servers', [origin])[0]).rstrip('/')
        ip = urlsplit(issuer)
        base, tail = f'{ip.scheme}://{ip.netloc}', ip.path.rstrip('/')
        for target in (f'{base}/.well-known/oauth-authorization-server{tail}', f'{base}/.well-known/openid-configuration{tail}',
                       f'{issuer}/.well-known/openid-configuration'):
            status, data = self._json('GET', target)
            if status == 200 and isinstance(data, dict) and data.get('authorization_endpoint') and data.get('token_endpoint'):
                if 'S256' not in (data.get('code_challenge_methods_supported') or []):
                    raise HubError('This authorization server does not support PKCE: refused.', 502, 'oauth_unsupported')
                for key in ('authorization_endpoint', 'token_endpoint', 'registration_endpoint'):
                    if data.get(key):
                        net.check_url(data[key])
                scopes = (resource or {}).get('scopes_supported') or []
                return data, (resource or {}).get('resource') or url, ' '.join(str(s) for s in scopes)[:500]
        raise HubError('This server does not publish OAuth metadata: paste an access token instead.', 502, 'oauth_unsupported')

    def _json(self, method, url, **kw):
        try:
            return net.fetch_json(method, url, **kw)
        except net.NetError:
            return 0, None

    def oauth_start(self, user_id, conn_id, redirect_uri, client_id='', client_secret=''):
        row = self._row(user_id, conn_id)
        client = self._client(dict(row, transport=row['transport']))
        www = ''
        try:
            client.initialize()
        except AuthRequired as e:
            www = e.www_authenticate
        except MCPError:
            pass
        finally:
            client.close()
        try:
            meta, resource, scope = self._oauth_metadata(row['url'], www)
        except net.NetError as e:
            raise HubError(str(e), 400, 'blocked_url')
        if not client_id:
            if not meta.get('registration_endpoint'):
                raise HubError('This provider has no automatic registration: enter a client ID created at the provider.',
                               409, 'client_id_required')
            status, data = self._json('POST', meta['registration_endpoint'], data={
                'client_name': 'Mindus Forge', 'redirect_uris': [redirect_uri], 'grant_types': ['authorization_code', 'refresh_token'],
                'response_types': ['code'], 'token_endpoint_auth_method': 'none'})
            if status not in (200, 201) or not (data or {}).get('client_id'):
                raise HubError('Automatic client registration was refused by the provider.', 502, 'oauth_failed')
            client_id, client_secret = data['client_id'], data.get('client_secret') or ''
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        self.db.execute('DELETE FROM mcp_oauth_states WHERE expires_at < :t', t=now())
        self.db.insert('mcp_oauth_states', returning=None, state=state, user_id=user_id, connection_id=conn_id,
                       expires_at=now() + 600, data_enc=self.seal({
                           'verifier': verifier, 'client_id': client_id, 'client_secret': client_secret,
                           'token_endpoint': meta['token_endpoint'], 'redirect_uri': redirect_uri, 'resource': resource,
                           'issuer': meta.get('issuer') or ''}))
        query = {'response_type': 'code', 'client_id': client_id, 'redirect_uri': redirect_uri, 'state': state,
                 'code_challenge': challenge, 'code_challenge_method': 'S256', 'resource': resource}
        if scope:
            query['scope'] = scope
        sep = '&' if '?' in meta['authorization_endpoint'] else '?'
        return meta['authorization_endpoint'] + sep + urlencode(query)

    def oauth_finish(self, user_id, state, code, issuer=''):
        row = self.db.one('SELECT * FROM mcp_oauth_states WHERE state = :s', s=state or '')
        if not row or row['user_id'] != user_id or row['expires_at'] < now():
            raise HubError('Invalid or expired authorization state. Start again.', 400, 'bad_state')
        if not self.db.execute('DELETE FROM mcp_oauth_states WHERE state = :s', s=state):
            raise HubError('Authorization already used.', 400, 'bad_state')
        data = self.unseal(row['data_enc'])
        if issuer and data.get('issuer') and issuer.rstrip('/') != data['issuer'].rstrip('/'):
            raise HubError('The authorization answer comes from another issuer: refused.', 400, 'bad_issuer')
        if not code:
            raise HubError('Authorization was not granted.', 400, 'denied')
        form = {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': data['redirect_uri'],
                'client_id': data['client_id'], 'code_verifier': data['verifier'], 'resource': data['resource']}
        oauth = self._token_call(data, form)
        secret = self._secret_of(row['connection_id'])
        secret.pop('headers', None)
        secret['oauth'] = oauth
        self._save_secret(user_id, row['connection_id'], secret)
        return self.refresh(user_id, row['connection_id'])

    def _token_call(self, data, form):
        if data.get('client_secret'):
            form['client_secret'] = data['client_secret']
        status, body = self._json('POST', data['token_endpoint'], form=form)
        if status != 200 or not (body or {}).get('access_token'):
            raise HubError('The provider refused to issue a token.', 502, 'oauth_failed')
        expires = int(body.get('expires_in') or 0)
        return {'access_token': body['access_token'], 'refresh_token': body.get('refresh_token') or form.get('refresh_token', ''),
                'expires_at': now() + expires if expires else 0,
                **{k: data[k] for k in ('client_id', 'client_secret', 'token_endpoint', 'resource')}}

    def _oauth_refresh(self, row, secret):
        oauth = secret.get('oauth') or {}
        if not oauth.get('refresh_token'):
            return None
        try:
            fresh = self._token_call(oauth, {'grant_type': 'refresh_token', 'refresh_token': oauth['refresh_token'],
                                             'client_id': oauth['client_id'], 'resource': oauth['resource']})
        except HubError:
            return None
        secret['oauth'] = fresh
        self._save_secret(row['user_id'], row['id'], secret)
        return fresh

    # ------------------------------------------------------------ surveillance
    def monitor_once(self, limit=10):
        """Recontrôle les connexions en erreur ou anciennes (reconnexion automatique)."""
        rows = self.db.all("SELECT id, user_id FROM user_mcp_connections WHERE enabled = 1 AND status IN ('connected','error') "
                           'AND (checked_at IS NULL OR checked_at < :t) ORDER BY checked_at LIMIT :n',
                           t=now() - 1800, n=limit)
        for r in rows:
            # Réservation : avec plusieurs workers, un seul recontrôle cette connexion.
            if self.db.execute('UPDATE user_mcp_connections SET checked_at = :n WHERE id = :i AND '
                               '(checked_at IS NULL OR checked_at < :t)', n=now(), i=r['id'], t=now() - 1800):
                try:
                    self.refresh(r['user_id'], r['id'])
                except Exception as e:
                    logger.warning(f'MCP monitor #{r["id"]}: {e}')
        return len(rows)

    # ------------------------------------------------------------ catalogue
    def seed(self, entries):
        """Ajoute les entrées absentes. Les modifications et suppressions de l'administrateur sont conservées."""
        have = {r['slug'] for r in self.db.all('SELECT slug FROM mcp_plugins')}
        known = {r['slug'] for r in self.db.all('SELECT slug FROM mcp_categories')}
        added = 0
        for e in entries:
            if e['slug'] in have:
                continue
            have.add(e['slug'])
            try:
                self._insert_plugin(self._plugin_values(e))
                added += 1
                if e['category'] not in known:
                    known.add(e['category'])
                    self.db.insert('mcp_categories', slug=e['category'], name=e['category'].replace('-', ' ').title())
            except Exception as error:      # doublon inséré par un autre worker, ou entrée invalide
                logger.warning(f'MCP catalog seed {e.get("slug")}: {type(error).__name__}')
        return added

    def _insert_plugin(self, values):
        return self.db.insert('mcp_plugins', created_at=now(), updated_at=now(), **values)

    def _plugin_values(self, data, partial=False):
        out = {}
        texts = {'name': 120, 'description': 600, 'provider': 120, 'source': 120}
        for key, limit in texts.items():
            if key in data:
                out[key] = clean_text(data[key], limit)
        for key in ('docs_url', 'endpoint', 'icon_url'):
            if key in data:
                value = str(data[key] or '').strip()
                if value and (urlsplit(value).scheme != 'https' or len(value) > net.MAX_URL or any(c in value for c in ' "\'<>\\')):
                    raise HubError(f'{key} must be an https:// URL.')
                out[key] = value
        for key, choices in PLUGIN_CHOICES.items():
            if key in data:
                if data[key] not in choices:
                    raise HubError(f'{key} must be one of: {", ".join(choices)}.')
                out[key] = data[key]
        if 'category' in data:
            out['category'] = slugify(data['category'])
        for key in ('official', 'enabled'):
            if key in data:
                out[key] = int(bool(data[key]))
        if not partial:
            if not out.get('name'):
                raise HubError('name is required.')
            out['slug'] = slugify(data.get('slug') or out['name'])
        return out

    def search_plugins(self, q='', category='', availability='', page=1, per_page=30, admin=False):
        where, params = ['deleted = 0'], {}
        if not admin:
            where.append('enabled = 1')
        if q:
            escaped = q.lower()[:80].replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            where.append("(LOWER(name) LIKE :q ESCAPE '\\' OR LOWER(description) LIKE :q ESCAPE '\\' "
                         "OR LOWER(provider) LIKE :q ESCAPE '\\')")
            params['q'] = f'%{escaped}%'
        if category:
            where.append('category = :c')
            params['c'] = category
        if availability:
            where.append('availability = :a')
            params['a'] = availability
        clause = ' AND '.join(where)
        total = self.db.one(f'SELECT COUNT(*) AS n FROM mcp_plugins WHERE {clause}', **params)['n']
        page, per_page = max(1, min(page, 1000)), max(1, min(per_page, 100))
        rows = self.db.all(f'SELECT * FROM mcp_plugins WHERE {clause} ORDER BY '
                           "CASE verification WHEN 'verified' THEN 0 ELSE 1 END, "
                           "CASE availability WHEN 'connectable' THEN 0 ELSE 1 END, official DESC, LOWER(name) "
                           'LIMIT :limit OFFSET :offset', limit=per_page, offset=(page - 1) * per_page, **params)
        fields = PUBLIC_PLUGIN_FIELDS + (('enabled', 'checked_at') if admin else ())
        return {'total': total, 'page': page, 'per_page': per_page, 'items': [{k: r[k] for k in fields} for r in rows]}

    def categories(self):
        return self.db.all('SELECT category AS slug, COUNT(*) AS count FROM mcp_plugins WHERE deleted = 0 AND enabled = 1 '
                           'GROUP BY category ORDER BY category')

    def audit(self, admin_id, action, target='', detail=''):
        self.db.insert('mcp_audit_logs', admin_id=admin_id, action=action, target=clean_text(target, 200),
                       detail=clean_text(detail, 500), created_at=now())

    def audit_log(self, limit=50):
        return self.db.all('SELECT * FROM mcp_audit_logs ORDER BY id DESC LIMIT :n', n=limit)

    def _plugin(self, plugin_id):
        row = self.db.one('SELECT * FROM mcp_plugins WHERE id = :i AND deleted = 0', i=plugin_id)
        if not row:
            raise HubError('Plugin not found.', 404, 'not_found')
        return row

    def admin_add(self, admin_id, data):
        data = dict(data)
        if data.get('endpoint'):
            data.setdefault('integration_type', 'mcp-remote')
            data.setdefault('availability', 'connectable')
            data.setdefault('name', urlsplit(str(data['endpoint'])).hostname)
        data.pop('verification', None)                       # « vérifié » ne s'obtient que par un test réel
        values = self._plugin_values(data)
        if self.db.one('SELECT id FROM mcp_plugins WHERE slug = :s', s=values['slug']):
            values['slug'] = f"{values['slug']}-{secrets.token_hex(3)}"
        ident = self._insert_plugin(values)
        self.audit(admin_id, 'add', values['slug'], values.get('endpoint', ''))
        return self._plugin(ident)

    def admin_update(self, admin_id, plugin_id, data):
        old = self._plugin(plugin_id)
        data = {k: v for k, v in data.items() if k != 'verification'}
        values = self._plugin_values(data, partial=True)
        if 'name' in values and not values['name']:
            raise HubError('name is required.')
        if 'endpoint' in values and values['endpoint'] != old['endpoint']:
            values.update(verification='listed', checked_at=None)
        if values:
            self.db.update('mcp_plugins', {'id': plugin_id}, updated_at=now(), **values)
        self.audit(admin_id, 'update', old['slug'], ', '.join(sorted(values)))
        return self._plugin(plugin_id)

    def admin_delete(self, admin_id, plugin_id):
        """Retrait du catalogue seulement : les connexions et données des utilisateurs sont conservées."""
        row = self._plugin(plugin_id)
        self.db.update('mcp_plugins', {'id': plugin_id}, deleted=1, updated_at=now())
        self.db.execute('UPDATE user_mcp_connections SET plugin_id = NULL WHERE plugin_id = :p', p=plugin_id)
        self.audit(admin_id, 'delete', row['slug'])

    def admin_test(self, admin_id, plugin_id):
        """Vraie négociation MCP avec le point d'accès. Sans identifiants : « autorisation requise » = serveur joignable."""
        row = self._plugin(plugin_id)
        if not row['endpoint']:
            raise HubError('No endpoint to test.', 409, 'not_connectable')
        tools, ok, verification = 0, False, 'failed'
        client = self.client_factory(row['endpoint'])
        try:
            found = client.discover()
            tools, ok, verification = len(found['tools']), True, 'verified'
            detail = f"Protocol {found['protocol_version']} over {found['transport']}, {tools} tool(s)."
        except AuthRequired:
            ok, verification, detail = True, 'listed', 'Reachable; authorization required, tools not verified.'
        except MCPError as e:
            detail = str(e)
        finally:
            client.close()
        self.db.update('mcp_plugins', {'id': plugin_id}, verification=verification, checked_at=now())
        self.db.insert('mcp_catalog_verifications', plugin_id=plugin_id, admin_id=admin_id, ok=int(ok),
                       detail=clean_text(detail, 400), tools_count=tools, created_at=now())
        self.audit(admin_id, 'test', row['slug'], detail)
        return {'ok': ok, 'verification': verification, 'detail': detail, 'tools': tools}

    def admin_stats(self):
        def count(sql, **p):
            return self.db.one(sql, **p)['n']
        base = 'SELECT COUNT(*) AS n FROM mcp_plugins WHERE deleted = 0'
        return {
            'total': count(base), 'active': count(base + ' AND enabled = 1'), 'inactive': count(base + ' AND enabled = 0'),
            'connectable': count(base + " AND availability = 'connectable'"),
            'verified': count(base + " AND verification = 'verified'"),
            'failed': count(base + " AND verification = 'failed'"),
            'pending': count(base + " AND availability = 'connectable' AND checked_at IS NULL"),
            'connections': count('SELECT COUNT(*) AS n FROM user_mcp_connections'),
            'failed_connections': count("SELECT COUNT(*) AS n FROM user_mcp_connections WHERE status = 'error'"),
            'most_used': self.db.all(
                # Jamais les noms donnés par les utilisateurs : seulement ceux du catalogue.
                "SELECT COALESCE(p.name, 'Custom server') AS name, COUNT(*) AS calls FROM mcp_execution_logs l "
                'JOIN user_mcp_connections c ON c.id = l.connection_id LEFT JOIN mcp_plugins p ON p.id = c.plugin_id '
                "WHERE l.status = 'ok' GROUP BY COALESCE(p.name, 'Custom server') ORDER BY calls DESC LIMIT 8"),
        }

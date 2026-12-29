"""
mcp_hub_net.py — Accès réseau SÛR vers des adresses choisies par les utilisateurs (serveurs MCP, OAuth).

  • HTTPS obligatoire ; pas d'identifiants dans l'URL ;
  • toutes les adresses IP résolues doivent être PUBLIQUES (ni locale, ni privée, ni métadonnées cloud) ;
  • la connexion est faite sur l'adresse IP vérifiée (le DNS ne peut pas changer entre le contrôle et la connexion) ;
  • redirections suivies à la main, revérifiées, sans jamais transmettre les identifiants à un autre domaine ;
  • délais et taille de réponse bornés ; aucun proxy d'environnement.

MCP_ALLOW_INSECURE_TARGETS=1 n'existe que pour les tests et le développement local : ne JAMAIS le mettre en production.
"""
import http.client
import ipaddress
import json
import os
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit

MAX_URL = 2000
MAX_BYTES = 4 * 1024 * 1024
SENSITIVE_HEADERS = ('authorization', 'cookie', 'mcp-session-id', 'x-api-key', 'proxy-authorization')


class NetError(Exception):
    """Erreur réseau ou adresse refusée. Le message peut être montré à l'utilisateur."""


class BlockedURL(NetError):
    pass


def insecure_allowed():
    return os.environ.get('MCP_ALLOW_INSECURE_TARGETS') == '1'


def _public_ip(text):
    ip = ipaddress.ip_address(text.split('%')[0])
    if ip.version == 6:
        inner = ip.ipv4_mapped or ip.sixtofour
        if ip in ipaddress.ip_network('64:ff9b::/96'):                 # NAT64 : l'IPv4 est dans les 32 derniers bits
            inner = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            ip = inner
    return ip.is_global and not ip.is_multicast and not ip.is_reserved and not getattr(ip, 'is_site_local', False)


def check_url(url, resolver=socket.getaddrinfo):
    """Valide l'URL et résout le nom. Retourne (parties, port, [adresses IP autorisées])."""
    url = (url or '').strip()
    if not url or len(url) > MAX_URL or any(ord(c) < 33 for c in url):
        raise BlockedURL('Invalid URL.')
    parts = urlsplit(url)
    if parts.scheme not in ('https', 'http'):
        raise BlockedURL('Only https:// URLs are accepted.')
    if parts.scheme == 'http' and not insecure_allowed():
        raise BlockedURL('Plain http:// is refused: use https://.')
    if parts.username is not None or parts.password is not None:
        raise BlockedURL('Never put a username or password in the URL.')
    host = parts.hostname
    if not host:
        raise BlockedURL('Invalid URL: no host.')
    try:
        port = parts.port or (443 if parts.scheme == 'https' else 80)
    except ValueError:
        raise BlockedURL('Invalid port.')
    try:
        infos = resolver(host, port, 0, socket.SOCK_STREAM)
    except OSError:
        raise NetError(f'The server name "{host}" could not be resolved.')
    addresses = list(dict.fromkeys(i[4][0] for i in infos))
    if not addresses:
        raise NetError(f'The server name "{host}" could not be resolved.')
    if not insecure_allowed():
        if host.lower() == 'localhost' or host.lower().endswith(('.localhost', '.local', '.internal')):
            raise BlockedURL('Local and internal addresses are not allowed.')
        if not all(_public_ip(a) for a in addresses):        # une seule adresse privée suffit à refuser
            raise BlockedURL('This address points to a private or reserved network: refused.')
    return parts, port, addresses


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, port, ip, timeout, context):
        super().__init__(host, port, timeout=timeout, context=context)
        self._ip = ip
        self._tls = context

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._tls.wrap_socket(sock, server_hostname=self.host)     # certificat vérifié sur le NOM


class Response:
    """Réponse HTTP lue par morceaux, avec échéance globale et taille maximale."""

    def __init__(self, conn, raw, url, deadline, max_bytes):
        self.conn, self.raw, self.url = conn, raw, url
        self.status = raw.status
        self.headers = {k.lower(): v for k, v in raw.getheaders()}
        self.deadline, self.max_bytes, self._read = deadline, max_bytes, 0

    def _account(self, chunk):
        self._read += len(chunk)
        if self._read > self.max_bytes:
            raise NetError('The server response is too large.')
        if time.monotonic() > self.deadline:
            raise NetError('The server took too long to answer.')
        return chunk

    def _guard(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise NetError('The server took too long to answer.')
        if self.conn.sock is not None:
            self.conn.sock.settimeout(left)

    def read(self):
        out = []
        try:
            while True:
                self._guard()
                chunk = self.raw.read1(65536)
                if not chunk:
                    break
                out.append(self._account(chunk))
        except (OSError, http.client.HTTPException) as e:
            raise NetError(f'Connection interrupted ({type(e).__name__}).')
        return b''.join(out)

    def json(self):
        try:
            return json.loads(self.read().decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            raise NetError('The server did not return valid JSON.')

    def events(self):
        """Flux SSE : donne des couples (événement, données) au fur et à mesure."""
        name, data = 'message', []
        try:
            while True:
                self._guard()
                line = self.raw.readline(MAX_BYTES)
                if not line:
                    break
                self._account(line)
                text = line.decode('utf-8', 'replace').rstrip('\r\n')
                if not text:
                    if data:
                        yield name, '\n'.join(data)
                    name, data = 'message', []
                elif text.startswith('event:'):
                    name = text[6:].strip()
                elif text.startswith('data:'):
                    data.append(text[5:].lstrip(' '))
        except (OSError, http.client.HTTPException) as e:
            raise NetError(f'Connection interrupted ({type(e).__name__}).')

    def close(self):
        try:
            self.conn.close()
        except OSError:
            pass


def open_url(method, url, headers=None, body=None, timeout=20, max_redirects=3, max_bytes=MAX_BYTES, resolver=socket.getaddrinfo):
    """Ouvre une requête sûre. L'appelant lit puis ferme la réponse."""
    deadline = time.monotonic() + timeout
    headers = dict(headers or {})
    origin = None
    for _ in range(max_redirects + 1):
        parts, port, addresses = check_url(url, resolver)
        here = (parts.scheme, parts.hostname, port)
        if origin and here != origin:
            headers = {k: v for k, v in headers.items() if k.lower() not in SENSITIVE_HEADERS}
            if body is not None:
                raise BlockedURL('Redirect to another site refused.')
        origin = origin or here
        path = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
        remaining = max(1.0, deadline - time.monotonic())
        last = None
        for ip in addresses[:3]:
            conn = (_PinnedHTTPSConnection(parts.hostname, port, ip, remaining, ssl.create_default_context())
                    if parts.scheme == 'https' else _PinnedHTTPConnection(parts.hostname, port, ip, remaining))
            try:
                conn.request(method, path, body=body, headers=headers)
                raw = conn.getresponse()
                break
            except (OSError, http.client.HTTPException, ValueError) as e:
                conn.close()
                last = e
        else:
            raise NetError(f'Unable to reach the server ({type(last).__name__}).')
        if raw.status in (301, 302, 303, 307, 308) and raw.getheader('Location'):
            conn.close()
            if method != 'GET' and raw.status not in (307, 308):
                raise BlockedURL('The server redirects this request: use its final URL.')
            url = urljoin(url, raw.getheader('Location'))
            continue
        return Response(conn, raw, url, deadline, max_bytes)
    raise NetError('Too many redirects.')


def fetch_json(method, url, headers=None, data=None, form=None, timeout=15):
    """Petit appel JSON (découverte et jetons OAuth). Retourne (statut, objet ou None)."""
    headers = {'Accept': 'application/json', 'User-Agent': 'MindusForge-MCP/1.0', **(headers or {})}
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers['Content-Type'] = 'application/json'
    elif form is not None:
        from urllib.parse import urlencode
        body = urlencode(form).encode()
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    r = open_url(method, url, headers, body, timeout=timeout)
    try:
        try:
            return r.status, r.json()
        except NetError:
            return r.status, None
    finally:
        r.close()

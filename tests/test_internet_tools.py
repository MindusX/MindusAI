# -*- coding: utf-8 -*-
"""
Tests des capacités internet de l'IA (internet_tools.py, app_tools.py, recherche sans clé de web_search_tools.py).
Lancer :  python -m unittest tests.test_internet_tools -v

Un petit serveur HTTP local joue le rôle du « web » ; aucun accès réseau réel, aucune base de données.
Vérifie : navigation (liens/formulaires numérotés, sessions), garde-fous d'écriture (ordre explicite + site nommé),
anti-SSRF (redirections comprises), formulaires sensibles, calculatrice sûre, recherche approfondie, cadence,
recherche sans clé, outils d'applications (jetons, refus d'écriture, erreurs claires, Stripe en lecture seule).
"""
import importlib
import importlib.util
import json
import os
import re
import sys
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlparse, urlencode

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# ------------------------------------------------------------------ faux « web » local
SEEN = {'cookies': [], 'posts': [], 'auth': []}
PAGE = """<html><head><title>Boutique Démo</title>
<meta name="description" content="Une boutique de test"><meta property="og:title" content="Boutique OG">
<link rel="alternate" type="application/rss+xml" title="Flux" href="/feed.xml">
<script type="application/ld+json">{"@type":"Product","name":"Stylo","offers":{"price":"3.50"}}</script></head>
<body><h1>Bienvenue</h1><p>%s</p>
<a href="/a-propos">À propos</a> <a href="/redir">Redirection</a> <a href="/redir-internal">Piège</a> <a href="mailto:x@y.z">mail</a>
<form action="/search" method="get"><input name="q" value=""><input type="hidden" name="lang" value="fr"><input type="submit" value="Go"></form>
<form action="/post" method="post"><input name="nom"><textarea name="msg"></textarea><select name="cat"><option value="a">A</option><option value="b" selected>B</option></select></form>
<form action="/login" method="post"><input name="user"><input type="password" name="pwd"></form>
<table><tr><th>Produit</th><th>Prix</th></tr><tr><td>Stylo</td><td>3.50</td></tr><tr><td>Cahier</td><td>2.00</td></tr></table>
<p>Contact: ventes@demo.test</p></body></html>""" % ("Texte de la page d'accueil. " * 40)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype='text/html; charset=utf-8', extra=None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        SEEN['cookies'].append(self.headers.get('Cookie'))
        SEEN['auth'].append(self.headers.get('Authorization'))
        if u.path == '/':
            return self._send(200, PAGE, extra={'Set-Cookie': 'sid=abc'})
        if u.path == '/a-propos':
            return self._send(200, '<html><title>A propos</title><body><p>Page à propos</p></body></html>')
        if u.path == '/search':
            return self._send(200, f"<html><title>R</title><body><p>Résultats pour {parse_qs(u.query).get('q', [''])[0]} / {parse_qs(u.query).get('lang', [''])[0]}</p></body></html>")
        if u.path == '/redir':
            return self._send(302, '', extra={'Location': '/a-propos'})
        if u.path == '/redir-internal':
            return self._send(302, '', extra={'Location': 'http://169.254.169.254/latest/meta-data'})
        if u.path == '/api':
            return self._send(200, json.dumps({'ok': True, 'items': [1, 2, 3]}), 'application/json')
        return self._send(404, 'nope')

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(n).decode()
        SEEN['posts'].append((self.path, body, self.headers.get('Content-Type'), self.headers.get('Cookie')))
        return self._send(200, f"<html><title>OK</title><body><p>reçu {body}</p></body></html>")


class FakeResp:
    def __init__(self, status, data=None, text=''):
        self.status_code, self._d, self.text = status, data, text or (json.dumps(data) if data is not None else '')
        self.content = self.text.encode()
        self.headers = {}

    def json(self):
        if self._d is None:
            raise ValueError('no json')
        return self._d


def _make_httpx_shim():
    """httpx minimal (http.client) pour exécuter les tests sans la vraie bibliothèque."""
    import http.client

    class HTTPError(Exception):
        pass

    class CI(dict):                                                    # en-têtes insensibles à la casse, comme httpx
        def get(self, k, d=None):
            for kk, v in self.items():
                if kk.lower() == str(k).lower():
                    return v
            return d

        def __getitem__(self, k):
            v = self.get(k, KeyError)
            if v is KeyError:
                raise KeyError(k)
            return v

        def __contains__(self, k):
            return self.get(k, KeyError) is not KeyError

    class R:
        def __init__(self, resp, body):
            self.status_code, self._body = resp.status, body
            self.headers = CI({k: v for k, v in resp.getheaders()})
            self.text, self.content = body.decode('utf-8', 'replace'), body

        def iter_bytes(self):
            yield self._body

        def json(self):
            return json.loads(self.text)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _do(method, url, params=None, data=None, json_body=None, headers=None, cookies=None):
        u = urlparse(url)
        path = u.path or '/'
        q = u.query
        if params:
            q = (q + '&' if q else '') + urlencode(params, doseq=True)
        if q:
            path += '?' + q
        h = dict(headers or {})
        body = None
        if json_body is not None:
            body = json.dumps(json_body).encode()
            h['Content-Type'] = 'application/json'
        elif data is not None:
            body = urlencode(data).encode()
            h['Content-Type'] = 'application/x-www-form-urlencoded'
        if cookies:
            h['Cookie'] = '; '.join(f'{k}={v}' for k, v in cookies.items())
        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=10)
        conn.request(method, path, body=body, headers=h)
        resp = conn.getresponse()
        out = R(resp, resp.read())
        conn.close()
        return out

    class Client:
        def __init__(self, timeout=None, follow_redirects=False, headers=None):
            self.headers, self.cookies = dict(headers or {}), {}

        def stream(self, method, url, params=None, data=None, json=None, headers=None):
            h = dict(self.headers)
            h.update(headers or {})
            r = _do(method, url, params=params, data=data, json_body=json, headers=h, cookies=self.cookies)
            sc = r.headers.get('Set-Cookie')
            if sc:
                k, _, v = sc.split(';')[0].partition('=')
                self.cookies[k] = v
            return r

        def close(self):
            pass

    mod = types.ModuleType('httpx')
    mod.Client, mod.HTTPError = Client, HTTPError
    mod.request = lambda method, url, params=None, json=None, data=None, headers=None, timeout=None: _do(method, url, params, data, json, headers)
    mod.get = lambda url, params=None, headers=None, timeout=None, **k: _do('GET', url, params, None, None, headers)
    mod.post = lambda url, data=None, json=None, headers=None, timeout=None, **k: _do('POST', url, None, data, json, headers)
    return mod


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(('127.0.0.1', 0), Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        SEEN.update({'cookies': [], 'posts': [], 'auth': []})
        db = mock.MagicMock()
        db.Model = object
        models = types.ModuleType('models')
        models.db = db
        platform_tools = types.ModuleType('platform_tools')
        platform_tools.action_allowed = lambda name, msg: None if re.search(r'(?i)envoie|send|submit|poste|crée|create', msg or '') else "REFUS: pas un ordre"
        mods = {'models': models, 'platform_tools': platform_tools}
        if importlib.util.find_spec('httpx') is None:
            mods['httpx'] = _make_httpx_shim()
        self._m = mock.patch.dict(sys.modules, mods)
        self._m.start()
        self.addCleanup(self._m.stop)
        for name in ('web_search_tools', 'internet_tools', 'app_tools'):
            sys.modules.pop(name, None)
        import web_search_tools
        import internet_tools
        self.w, self.it = web_search_tools, internet_tools
        # on autorise 127.0.0.1 (le vrai garde-fou est testé séparément) mais on garde le refus des adresses internes
        real = web_search_tools._validate_url
        self._real_validate = real

        def validate(url):
            p = urlparse(url)
            if p.hostname == '127.0.0.1':
                return None
            return real(url)
        self._v = mock.patch.object(web_search_tools, '_validate_url', validate)
        self._v.start()
        self.addCleanup(self._v.stop)
        self.it._SESSIONS.clear()
        self.it._RATE.clear()

    def run_tool(self, name, args, msg=None, uid=1):
        return self.it.execute(name, args, uid, msg)


class TestBrowsing(Base):
    def test_open_page_links_forms_content(self):
        r = self.run_tool('browse_page', {'url': self.base + '/'})
        self.assertTrue(r['success'], r)
        d = r['data']
        self.assertEqual(d['title'], 'Boutique Démo')
        self.assertIn("Texte de la page d'accueil", d['content'])
        self.assertIn('NON FIABLE', d['notice'].upper())
        self.assertTrue(all('mailto' not in l['url'] for l in d['links']))
        self.assertEqual([l['id'] for l in d['links']][:2], [1, 2])
        self.assertEqual(len(d['forms']), 3)
        self.assertTrue(d['forms'][2]['sensitive'])

    def test_click_by_number_and_by_text_keeps_cookies(self):
        self.run_tool('browse_page', {'url': self.base + '/'})
        r = self.run_tool('browse_click', {'link': 1})
        self.assertIn('Page à propos', r['data']['content'])
        self.run_tool('browse_page', {'url': self.base + '/'})
        r = self.run_tool('browse_click', {'link': 'propos'})
        self.assertTrue(r['success'])
        self.assertIn('sid=abc', [c for c in SEEN['cookies'] if c][-1])                     # la session garde les cookies
        self.assertFalse(self.run_tool('browse_click', {'link': 'introuvable'})['success'])

    def test_get_form_is_read_only_and_merges_hidden_fields(self):
        self.run_tool('browse_page', {'url': self.base + '/'})
        r = self.run_tool('browse_submit_form', {'form': 1, 'fields': {'q': 'stylos'}})
        self.assertTrue(r['success'], r)
        self.assertIn('Résultats pour stylos / fr', r['data']['content'])
        self.run_tool('browse_page', {'url': self.base + '/'})                               # la page courante a changé : on la rouvre
        bad = self.run_tool('browse_submit_form', {'form': 1, 'fields': {'zzz': 'x'}})
        self.assertEqual(bad['code'], 'UNKNOWN_FIELDS')

    def test_sensitive_form_refused(self):
        self.run_tool('browse_page', {'url': self.base + '/'})
        r = self.run_tool('browse_submit_form', {'form': 3, 'fields': {'user': 'a', 'pwd': 'b'}}, msg='envoie le formulaire sur 127.0.0.1')
        self.assertEqual(r['code'], 'SENSITIVE_FORM')
        self.assertEqual(SEEN['posts'], [])

    def test_post_form_needs_explicit_order_naming_the_site(self):
        self.run_tool('browse_page', {'url': self.base + '/'})
        args = {'form': 2, 'fields': {'nom': 'Ana', 'msg': 'Bonjour'}}
        r = self.run_tool('browse_submit_form', args, msg='Résume la page')                  # injection : pas un ordre
        self.assertEqual(r['code'], 'NOT_REQUESTED')
        r = self.run_tool('browse_submit_form', args, msg='Envoie le message')               # ordre mais site non nommé
        self.assertEqual(r['code'], 'NOT_REQUESTED')
        self.assertEqual(SEEN['posts'], [])
        r = self.run_tool('browse_submit_form', args, msg='Envoie le formulaire sur 127.0.0.1')
        self.assertTrue(r['success'], r)
        path, body, ctype, cookie = SEEN['posts'][0]
        self.assertEqual(path, '/post')
        q = parse_qs(body)
        self.assertEqual((q['nom'], q['msg'], q['cat']), (['Ana'], ['Bonjour'], ['b']))       # valeur par défaut du select conservée
        self.assertIn('sid=abc', cookie)

    def test_ssrf_redirect_to_internal_address_is_blocked(self):
        self.run_tool('browse_page', {'url': self.base + '/'})
        r = self.run_tool('browse_click', {'link': 'Piège'})
        self.assertFalse(r['success'])
        self.assertEqual(r['code'], 'URL_REFUSED')

    def test_real_validator_refuses_internal_targets(self):
        for u in ('http://127.0.0.1/', 'http://localhost/', 'http://169.254.169.254/latest', 'http://10.0.0.5/', 'file:///etc/passwd',
                  'ftp://example.com/', 'http://[::1]/', 'http://user:pw@1.2.3.4/', 'http://example.com:8080/'):
            self.assertIsNotNone(self._real_validate(u), u)

    def test_extract_structured_data(self):
        r = self.run_tool('extract_page_data', {'url': self.base + '/', 'what': ['tables', 'metadata', 'json_ld', 'feeds', 'emails', 'headings']})
        self.assertTrue(r['success'], r)
        d = r['data']
        self.assertEqual(d['tables'][0]['rows'][1], ['Stylo', '3.50'])
        self.assertEqual(d['metadata']['description'], 'Une boutique de test')
        self.assertEqual(d['json_ld'][0]['offers']['price'], '3.50')
        self.assertTrue(d['feeds'][0]['url'].endswith('/feed.xml'))
        self.assertEqual(d['emails'], ['ventes@demo.test'])
        self.assertEqual(d['headings'][0]['text'], 'Bienvenue')


class TestHttpRequest(Base):
    def test_get_json(self):
        r = self.run_tool('http_request', {'url': self.base + '/api'})
        self.assertTrue(r['success'])
        self.assertEqual(r['data']['json']['items'], [1, 2, 3])

    def test_write_methods_need_order_and_site(self):
        a = {'url': self.base + '/post', 'method': 'POST', 'json_body': {'x': 1}}
        self.assertEqual(self.run_tool('http_request', a, msg='Donne-moi le résumé')['code'], 'NOT_REQUESTED')
        self.assertEqual(self.run_tool('http_request', a, msg='Envoie un POST')['code'], 'NOT_REQUESTED')
        self.assertEqual(SEEN['posts'], [])
        self.assertTrue(self.run_tool('http_request', a, msg='Envoie un POST sur 127.0.0.1')['success'])
        self.assertEqual(len(SEEN['posts']), 1)

    def test_forbidden_headers_dropped_and_no_session_cookies(self):
        self.run_tool('browse_page', {'url': self.base + '/'})                               # crée un cookie de navigation
        self.run_tool('http_request', {'url': self.base + '/api', 'headers': {'Cookie': 'evil=1', 'X-Test': 'ok', 'Authorization': 'Bearer userkey'}})
        self.assertIsNone(SEEN['cookies'][-1])                                               # ni cookie du modèle, ni cookie de session
        self.assertEqual(SEEN['auth'][-1], 'Bearer userkey')                                 # l'en-tête donné par l'utilisateur passe

    def test_bad_inputs(self):
        self.assertFalse(self.run_tool('http_request', {'url': ''})['success'])
        self.assertFalse(self.run_tool('http_request', {'url': self.base + '/api', 'method': 'TRACE'})['success'])
        self.assertEqual(self.run_tool('http_request', {'url': 'http://169.254.169.254/'})['code'], 'URL_REFUSED')


class TestUtilities(Base):
    def test_calculate(self):
        c = lambda e: self.run_tool('calculate', {'expression': e})
        self.assertAlmostEqual(c('(1250*1.18)/12')['data']['result'], 122.9166666667, places=8)
        self.assertEqual(c('sqrt(144)+2**10')['data']['result'], 1036)
        self.assertEqual(c('2^3')['data']['result'], 8)
        self.assertEqual(c('15% of 200')['data']['result'], 30)
        self.assertEqual(c('max(3, 7, 5)')['data']['result'], 7)
        for bad in ("__import__('os').system('id')", '2**99999', '9**9**9', 'open("x")', '[1]*10', 'lambda: 1', 'a+1', '1/0', 'x' * 400):
            self.assertFalse(c(bad)['success'], bad)

    def test_datetime(self):
        d = self.run_tool('current_datetime', {'timezone': 'UTC'})['data']
        self.assertTrue(re.match(r'\d{4}-\d{2}-\d{2}T', d['iso']))
        d2 = self.run_tool('current_datetime', {'timezone': 'Nope/Zone'})['data']
        self.assertEqual(d2['timezone'], 'UTC')
        self.assertTrue(d2['note'])

    def test_rate_limit(self):
        with mock.patch.dict(os.environ, {'INTERNET_TOOLS_PER_MINUTE': '3'}):
            ok = [self.run_tool('browse_page', {'url': self.base + '/a-propos'})['success'] for _ in range(3)]
            self.assertTrue(all(ok))
            self.assertEqual(self.run_tool('browse_page', {'url': self.base + '/a-propos'})['code'], 'RATE_LIMIT')
            self.assertTrue(self.run_tool('calculate', {'expression': '1+1'})['success'])        # le calcul n'est pas limité

    def test_tool_families_and_definitions(self):
        names = {t['function']['name'] for t in self.it.tools_definition()}
        self.assertEqual(names, self.it.TOOL_NAMES)
        self.assertTrue(self.it.SAFE_TOOL_NAMES.isdisjoint(self.it.WEB_TOOL_NAMES))
        self.assertIn('browse_submit_form', self.w.TOOL_NAMES)                                  # déclenche la restriction anti-injection
        self.assertNotIn('calculate', self.w.TOOL_NAMES)                                        # ne la déclenche pas
        self.assertIn('calculate', self.w.SAFE_TOOL_NAMES)
        self.assertIn('browse_page', {t['function']['name'] for t in self.w.tools_definition()})


class TestDeepResearch(Base):
    def test_multi_query_ranking_diversity_and_reading(self):
        calls = []

        def fake_search(args, uid):
            calls.append(args['query'])
            res = {'q1 recherche': [('https://a.com/1', 'A1'), ('https://b.org/x', 'B'), ('https://a.com/2', 'A2'), ('https://a.com/3', 'A3')],
                   'q2': [('https://b.org/x', 'B'), ('https://c.net/y', 'C')]}.get(args['query'], [('https://d.io/z', 'D')])
            return {'success': True, 'data': {'results': [{'url': u, 'title': t, 'snippet': 's-' + t, 'published': '2026-11-01'} for u, t in res]}}

        def fake_read(args, uid):
            return {'success': True, 'data': {'url': args['url'], 'title': 'T ' + args['url'], 'content': 'Contenu de ' + args['url']}}
        with mock.patch.object(self.w, 'web_search', fake_search), mock.patch.object(self.w, 'read_webpage', fake_read):
            r = self.run_tool('deep_research', {'question': 'q1', 'queries': ['q2'], 'max_sources': 4}) if False else self.run_tool('deep_research', {'question': 'q1 recherche', 'queries': ['q2'], 'max_sources': 4})
        self.assertTrue(r['success'], r)
        d = r['data']
        self.assertEqual(sorted(calls), ['q1 recherche', 'q2'])
        self.assertEqual(d['sources'][0]['url'], 'https://b.org/x')                           # trouvée par 2 requêtes → en tête
        self.assertEqual(d['sources'][0]['found_by_queries'], 2)
        self.assertLessEqual(sum(1 for s in d['sources'] if s['domain'] == 'a.com'), 2)        # diversité des sites
        self.assertEqual([s['id'] for s in d['sources']], list(range(1, len(d['sources']) + 1)))
        self.assertIn('Cite-les [1]', d['instructions'])
        self.assertEqual(d['coverage']['sources_read'], len(d['sources']))

    def test_no_results_and_bad_question(self):
        with mock.patch.object(self.w, 'web_search', lambda a, u: {'success': False, 'error': 'down'}):
            self.assertEqual(self.run_tool('deep_research', {'question': 'quelque chose'})['code'], 'NO_RESULTS')
        self.assertFalse(self.run_tool('deep_research', {'question': 'a'})['success'])


class TestKeylessSearch(Base):
    DDG = ('<div class="result"><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fpage%3Fa%3D1&amp;rut=x">Titre <b>Un</b></a>'
           '<a class="result__snippet" href="x">Un extrait <b>utile</b></a></div>'
           '<div class="result"><a class="result__a" href="https://duckduckgo.com/y.js?ad=1">Pub</a></div>'
           '<div class="result"><a class="result__a" href="https://second.example/p">Deux</a><a class="result__snippet" href="x">Extrait 2</a></div>')

    def test_ddg_parse(self):
        with mock.patch.object(self.w.httpx, 'post', lambda *a, **k: types.SimpleNamespace(status_code=200, text=self.DDG)):
            out = self.w._ddg_search('requête', 5, [])
        urls = [r['url'] for r in out['results']]
        self.assertEqual(urls, ['https://example.org/page?a=1', 'https://second.example/p'])    # pub ignorée, redirection décodée
        self.assertEqual(out['results'][0]['title'], 'Titre Un')
        self.assertIn('extrait utile', out['results'][0]['snippet'])

    def test_blocked_ddg_raises_so_wikipedia_takes_over(self):
        with mock.patch.object(self.w.httpx, 'post', lambda *a, **k: types.SimpleNamespace(status_code=202, text='captcha')):
            with self.assertRaises(RuntimeError):
                self.w._ddg_search('x', 5, [])
        wiki = {'query': {'search': [{'title': 'Python (langage)', 'snippet': 'Un <span class="searchmatch">langage</span>', 'timestamp': '2026-01-02T00:00:00Z'}]}}
        with mock.patch.object(self.w.httpx, 'get', lambda *a, **k: types.SimpleNamespace(status_code=200, json=lambda: wiki)):
            out = self.w._wikipedia_search('python', 3)
        self.assertTrue(out['results'][0]['url'].endswith('/wiki/Python_%28langage%29'))
        self.assertEqual(out['results'][0]['snippet'], 'Un langage')

    def test_configured_without_keys_but_can_be_disabled(self):
        with mock.patch.dict(os.environ, {'TAVILY_API_KEY': '', 'SERPER_API_KEY': '', 'BRAVE_API_KEY': ''}):
            self.assertTrue(self.w.is_configured())
            with mock.patch.dict(os.environ, {'WEB_SEARCH_KEYLESS': '0'}):
                self.assertFalse(self.w.is_configured())


class TestAppTools(Base):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.conns = {}
        ph = types.ModuleType('plugins_handlers')
        ph.get_user_connection = lambda uid, slug: self.conns.get(slug)
        ph.get_connection_token = lambda conn: conn.token
        sys.modules['plugins_handlers'] = ph
        import app_tools
        self.at = importlib.reload(app_tools)
        self.reply = lambda method, url, **kw: FakeResp(200, {'ok': True})
        outer = self

        def fake_request(method, url, **kw):
            outer.calls.append((method, url, kw))
            return outer.reply(method, url, **kw)
        self._p = mock.patch.object(self.at.httpx, 'request', fake_request)
        self._p.start()
        self.addCleanup(self._p.stop)

    def connect(self, slug, token='tok', account='me@x'):
        self.conns[slug] = types.SimpleNamespace(token=token, account_name=account, extra_config=None)

    def test_unknown_not_connected_and_wrong_tool(self):
        at = self.at
        self.assertEqual(at.execute('app_read', {'app': 'nope', 'action': 'x'}, 1)['code'], 'UNKNOWN_APP')
        self.assertEqual(at.execute('app_read', {'app': 'slack', 'action': 'zzz'}, 1)['code'], 'UNKNOWN_ACTION')
        self.assertEqual(at.execute('app_read', {'app': 'slack', 'action': 'list_channels'}, 1)['code'], 'NOT_CONNECTED')
        self.connect('slack')
        self.assertEqual(at.execute('app_read', {'app': 'slack', 'action': 'post_message', 'params': {}}, 1)['code'], 'WRONG_TOOL')
        self.assertEqual(at.execute('app_write', {'app': 'slack', 'action': 'list_channels'}, 1, 'envoie')['code'], 'WRONG_TOOL')

    def test_write_needs_an_order(self):
        self.connect('slack')
        a = {'app': 'slack', 'action': 'post_message', 'params': {'channel': 'C1', 'text': 'salut'}}
        self.assertEqual(self.at.execute('app_write', a, 1, 'Que penses-tu de Slack ?')['code'], 'NOT_REQUESTED')
        self.assertEqual(self.calls, [])
        r = self.at.execute('app_write', a, 1, 'Poste ce message dans Slack')
        self.assertTrue(r['success'], r)
        method, url, kw = self.calls[0]
        self.assertEqual((method, url), ('POST', 'https://slack.com/api/chat.postMessage'))
        self.assertEqual(kw['json'], {'channel': 'C1', 'text': 'salut'})
        self.assertEqual(kw['headers']['Authorization'], 'Bearer tok')

    def test_read_needs_no_order_and_returns_trimmed_data(self):
        self.connect('slack')
        self.reply = lambda m, u, **k: FakeResp(200, {'ok': True, 'channels': [{'id': 'C1', 'name': 'general', 'is_private': False, 'num_members': 4}]})
        r = self.at.execute('app_read', {'app': 'slack', 'action': 'list_channels'}, 1)
        self.assertEqual(r['data']['channels'][0], {'id': 'C1', 'name': 'general', 'private': False, 'members': 4})

    def test_errors_are_explicit(self):
        self.connect('notion')
        for status, code in ((401, 'AUTH_EXPIRED'), (403, 'FORBIDDEN'), (404, 'NOT_FOUND'), (429, 'RATE_LIMIT')):
            self.reply = lambda m, u, s=status, **k: FakeResp(s, {})
            r = self.at.execute('app_read', {'app': 'notion', 'action': 'search', 'params': {'query': 'x'}}, 1)
            self.assertEqual(r['code'], code)
        self.reply = lambda m, u, **k: FakeResp(401, {})
        self.assertIn('Reconnect', self.at.execute('app_read', {'app': 'notion', 'action': 'search'}, 1)['error'])
        self.connect('slack')
        self.reply = lambda m, u, **k: FakeResp(200, {'ok': False, 'error': 'not_in_channel'})
        r = self.at.execute('app_read', {'app': 'slack', 'action': 'read_channel', 'params': {'channel': 'C1'}}, 1)
        self.assertIn('invite', r['error'].lower())

    def test_missing_params_and_email_validation(self):
        self.connect('gmail')
        r = self.at.execute('app_write', {'app': 'gmail', 'action': 'send_email', 'params': {'to': 'pas-un-email', 'subject': 's', 'body': 'b'}}, 1, 'Envoie un mail')
        self.assertEqual(r['code'], 'INVALID_ARGUMENTS')
        r = self.at.execute('app_write', {'app': 'gmail', 'action': 'send_email', 'params': {'subject': 's'}}, 1, 'Envoie un mail')
        self.assertIn('to', r['error'])
        self.assertEqual(self.calls, [])

    def test_gmail_send_builds_a_valid_message(self):
        import base64
        self.connect('gmail')
        self.reply = lambda m, u, **k: FakeResp(200, {'id': 'm1'})
        r = self.at.execute('app_write', {'app': 'gmail', 'action': 'send_email',
                                          'params': {'to': 'ana@example.com', 'subject': 'Hola\ninjection', 'body': 'Texte'}}, 1, 'Envoie un e-mail à Ana')
        self.assertTrue(r['success'], r)
        raw = base64.urlsafe_b64decode(self.calls[0][2]['json']['raw']).decode()
        self.assertIn('To: ana@example.com', raw)
        self.assertNotIn('\ninjection', raw.split('\n\n')[0])                                # pas d'injection d'en-tête
        self.assertIn('Texte', raw)

    def test_ids_are_url_encoded(self):
        self.connect('notion')
        self.reply = lambda m, u, **k: FakeResp(200, {'results': []})
        self.at.execute('app_read', {'app': 'notion', 'action': 'read_page', 'params': {'page_id': '../../etc?x=1'}}, 1)
        self.assertEqual(self.calls[0][1], 'https://api.notion.com/v1/blocks/..%2F..%2Fetc%3Fx%3D1/children')

    def test_stripe_is_read_only(self):
        self.assertTrue(self.at.ACTIONS['stripe'])
        self.assertTrue(all(not a['write'] for a in self.at.ACTIONS['stripe'].values()))

    def test_list_connected_apps(self):
        self.connect('slack', account='Equipe')
        r = self.at.execute('list_connected_apps', {}, 1)['data']
        self.assertEqual([a['app'] for a in r['connected']], ['slack'])
        self.assertEqual(r['connected'][0]['account'], 'Equipe')
        self.assertIn('Notion', r['not_connected'])
        writes = [a['action'] for a in r['connected'][0]['actions'] if a['write']]
        self.assertEqual(writes, ['post_message'])

    def test_tool_definitions(self):
        defs = self.at.tools_definition()
        self.assertEqual({d['function']['name'] for d in defs}, self.at.TOOL_NAMES)
        for d in defs:
            json.dumps(d)


if __name__ == '__main__':
    unittest.main()

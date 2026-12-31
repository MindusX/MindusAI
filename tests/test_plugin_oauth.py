# -*- coding: utf-8 -*-
"""
Tests du flux « Install » en un clic (plugin_oauth.py + plugin_connect_routes.py).
Lancer :  python -m unittest tests.test_plugin_oauth -v

Sans base de données ni réseau : un faux fournisseur OAuth répond à la place de GitHub.
Vérifie : state à usage unique lié à l'utilisateur, PKCE S256 (le verifier ne sort jamais du serveur),
refus / expiration, erreurs propres, renouvellement du jeton, retour limité aux chemins internes, routes.
"""
import base64
import hashlib
import importlib
import importlib.util
import os
import sys
import types
import unittest
from datetime import datetime, timedelta
from unittest import mock
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class FakeResp:
    def __init__(self, status, data):
        self.status_code, self._d, self.text = status, data, str(data)

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError('http')


class Base(unittest.TestCase):
    def setUp(self):
        self.saved = []
        saved = self.saved
        models = types.ModuleType('models')
        models.db = types.SimpleNamespace(session=types.SimpleNamespace(commit=lambda: None))
        handlers = types.ModuleType('handlers')
        handlers.login_required = lambda f: f
        handlers.is_admin_user = lambda uid: uid == 1
        ph = types.ModuleType('plugins_handlers')
        ph.connect_plugin_with_oauth = lambda **kw: (saved.append(kw), {'success': True, 'slug': kw['slug'], 'account_name': kw.get('account_name')})[1]
        ph.get_user_connection = lambda uid, slug: None
        pc = types.ModuleType('plugins_config')
        pc.get_plugin_config = lambda slug: ({'name': slug.title(), 'description': 'd', 'icon_bg': '#111', 'icon_fg': '#fff', 'logo_key': slug}
                                             if slug in ('github', 'vercel', 'render') else None)
        mods = {'models': models, 'handlers': handlers, 'plugins_handlers': ph, 'plugins_config': pc}
        if importlib.util.find_spec('httpx') is None:                  # le vrai httpx est dans requirements.txt ; ici un simple prête-nom
            mods['httpx'] = types.SimpleNamespace(post=None, get=None, Response=FakeResp)
        self._mods = mock.patch.dict(sys.modules, mods)
        self._mods.start()
        self.addCleanup(self._mods.stop)
        clean = {k: v for k, v in os.environ.items() if not (k.startswith('PLUGIN_OAUTH_') or k.startswith('GOOGLE_') or k.startswith('GITHUB_'))}
        clean.update(GITHUB_CLIENT_ID='login-app', GITHUB_CLIENT_SECRET='login-secret',
                     PLUGIN_OAUTH_GITHUB_CLIENT_ID='cid123', PLUGIN_OAUTH_GITHUB_CLIENT_SECRET='sec456')
        self._env = mock.patch.dict(os.environ, clean, clear=True)
        self._env.start()
        self.addCleanup(self._env.stop)
        import plugin_oauth
        self.po = importlib.reload(plugin_oauth)
        self.calls = {'post': []}

    def fake_http(self, token_payload=None, status=200):
        po, calls = self.po, self.calls

        def post(url, **kw):
            calls['post'].append((url, kw))
            return FakeResp(status, token_payload or {'access_token': 'tok', 'refresh_token': 'ref', 'expires_in': 3600, 'scope': 'repo'})

        def get(url, **kw):
            return FakeResp(200, {'id': 7, 'login': 'octo', 'avatar_url': 'http://a/x.png'})
        po.httpx = types.SimpleNamespace(post=post, get=get, Response=FakeResp)

    def begin(self, sess, uid=5):
        url = self.po.start_authorization(sess, uid, 'github', 'https://x.test/', '/plugins', True)
        return url, parse_qs(urlparse(url).query)['state'][0]


class TestOAuthEngine(Base):
    def test_ready_only_with_credentials(self):
        po = self.po
        self.assertTrue(po.is_ready('github') and po.is_available('github'))
        self.assertTrue(not po.is_ready('gitlab') and po.is_available('gitlab'))
        self.assertTrue(not po.is_ready('render') and not po.is_available('render'))
        with mock.patch.dict(os.environ, {'GOOGLE_CLIENT_ID': 'g', 'GOOGLE_CLIENT_SECRET': 's'}):
            self.assertTrue(po.is_ready('gmail') and po.is_ready('google_calendar'))        # famille Google

    def test_login_app_is_never_reused_by_the_plugin(self):
        with mock.patch.dict(os.environ, {'PLUGIN_OAUTH_GITHUB_CLIENT_ID': '', 'PLUGIN_OAUTH_GITHUB_CLIENT_SECRET': ''}):
            self.assertFalse(self.po.is_ready('github'))          # GITHUB_CLIENT_ID (connexion au site) est présent mais ignoré

    def test_authorize_url_has_state_and_pkce(self):
        sess = {}
        url = self.po.start_authorization(sess, 5, 'github', 'http://x.test/', '/plugins', True)
        q = parse_qs(urlparse(url).query)
        self.assertTrue(url.startswith('https://github.com/login/oauth/authorize?'))
        self.assertEqual(q['client_id'], ['cid123'])
        self.assertEqual(q['redirect_uri'], ['https://x.test/api/plugins/oauth/callback/github'])    # http → https
        verifier = sess['plugin_oauth'][q['state'][0]]['verifier']
        expect = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        self.assertEqual(q['code_challenge'], [expect])
        self.assertEqual(q['code_challenge_method'], ['S256'])
        self.assertNotIn(verifier, url)                                                  # le verifier ne quitte jamais le serveur

    def test_full_flow_saves_connection(self):
        self.fake_http()
        sess = {}
        _, state = self.begin(sess)
        verifier = sess['plugin_oauth'][state]['verifier']
        res = self.po.complete_authorization(sess, 5, 'github', {'code': 'abc', 'state': state}, 'https://x.test/')
        self.assertTrue(res['ok'])
        self.assertEqual(res['account'], '@octo')
        s = self.saved[0]
        self.assertEqual((s['user_id'], s['access_token'], s['refresh_token'], s['expires_in']), (5, 'tok', 'ref', 3600))
        body = self.calls['post'][0][1]['data']
        self.assertEqual((body['code'], body['code_verifier'], body['client_secret']), ('abc', verifier, 'sec456'))
        self.assertEqual(body['redirect_uri'], 'https://x.test/api/plugins/oauth/callback/github')

    def test_state_is_single_use_and_user_bound(self):
        self.fake_http()
        sess = {}
        _, state = self.begin(sess)
        with self.assertRaises(self.po.OAuthError) as e:                                   # autre utilisateur
            self.po.complete_authorization(dict(sess), 6, 'github', {'code': 'c', 'state': state}, 'https://x.test/')
        self.assertEqual(e.exception.code, 'invalid_state')
        self.po.complete_authorization(sess, 5, 'github', {'code': 'c', 'state': state}, 'https://x.test/')
        with self.assertRaises(self.po.OAuthError):                                        # rejeu
            self.po.complete_authorization(sess, 5, 'github', {'code': 'c', 'state': state}, 'https://x.test/')
        with self.assertRaises(self.po.OAuthError):                                        # state inventé
            self.po.complete_authorization(sess, 5, 'github', {'code': 'c', 'state': 'forged'}, 'https://x.test/')

    def test_denied_and_expired(self):
        sess = {}
        _, state = self.begin(sess)
        with self.assertRaises(self.po.OAuthError) as e:
            self.po.complete_authorization(sess, 5, 'github', {'error': 'access_denied', 'state': state}, 'https://x.test/')
        self.assertEqual(e.exception.code, 'denied')
        _, state = self.begin(sess)
        sess['plugin_oauth'][state]['ts'] -= 9999
        with self.assertRaises(self.po.OAuthError) as e:
            self.po.complete_authorization(sess, 5, 'github', {'code': 'c', 'state': state}, 'https://x.test/')
        self.assertIn(e.exception.code, ('expired', 'invalid_state'))

    def test_provider_error_is_clean(self):
        self.fake_http({'error': 'bad_verification_code', 'error_description': 'The code passed is incorrect'})
        sess = {}
        _, state = self.begin(sess)
        with self.assertRaises(self.po.OAuthError) as e:
            self.po.complete_authorization(sess, 5, 'github', {'code': 'c', 'state': state}, 'https://x.test/')
        self.assertEqual(e.exception.code, 'token_exchange_failed')

    def test_refresh_when_expiring(self):
        self.fake_http({'access_token': 'newtok', 'expires_in': 7200})
        conn = types.SimpleNamespace(plugin_slug='github', api_key=None, access_token='old', refresh_token='r',
                                     token_expires_at=datetime.utcnow() + timedelta(seconds=30))
        self.assertEqual(self.po.fresh_access_token(conn), 'newtok')
        self.assertEqual(conn.access_token, 'newtok')
        self.assertEqual(self.calls['post'][0][1]['data']['grant_type'], 'refresh_token')
        ok = types.SimpleNamespace(plugin_slug='github', api_key=None, access_token='ok', refresh_token='r',
                                   token_expires_at=datetime.utcnow() + timedelta(hours=1))
        self.assertEqual(self.po.fresh_access_token(ok), 'ok')                                 # pas d'appel inutile
        pat = types.SimpleNamespace(plugin_slug='github', api_key='PAT', access_token=None, refresh_token=None, token_expires_at=None)
        self.assertEqual(self.po.fresh_access_token(pat), 'PAT')

    def test_return_to_is_internal_only(self):
        for bad in ('https://evil.com', '//evil.com', 'javascript:alert(1)', '/\\evil.com', ''):
            self.assertEqual(self.po.safe_return_to(bad), '/plugins')
        self.assertEqual(self.po.safe_return_to('/plugins?x=1'), '/plugins?x=1')


class TestRoutes(Base):
    def test_routes_end_to_end(self):
        from flask import Flask
        import plugin_connect_routes
        importlib.reload(plugin_connect_routes)
        app = Flask(__name__, template_folder=os.path.join(ROOT, 'templates'))
        app.secret_key = 'k'
        app.context_processor(lambda: dict(_=lambda t='': t, current_lang='en'))
        app.register_blueprint(plugin_connect_routes.plugin_connect_bp)
        self.fake_http()
        plugin_connect_routes.plugin_oauth.httpx = self.po.httpx
        c = app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = 5
        page = c.get('/plugins/connect/github?popup=1')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'oauth/start', page.data)
        self.assertIn(b'Continue to', page.data)
        r = c.get('/api/plugins/github/oauth/start?popup=1')
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].startswith('https://github.com/login/oauth/authorize'))
        state = parse_qs(urlparse(r.headers['Location']).query)['state'][0]
        done = c.get(f'/api/plugins/oauth/callback/github?code=abc&state={state}')
        self.assertEqual(done.status_code, 200)
        self.assertIn(b'mindus-plugin-oauth', done.data)
        self.assertTrue(self.saved)
        self.assertEqual(c.get('/api/plugins/oauth/callback/github?code=abc&state=forged').status_code, 400)
        r2 = c.get('/api/plugins/vercel/oauth/start')                                       # non configuré → page de clé
        self.assertEqual(r2.status_code, 302)
        self.assertIn('error=oauth_not_configured', r2.headers['Location'])
        self.assertEqual(c.get('/api/plugins/oauth/setup').status_code, 403)                # réservé à l'admin
        self.assertEqual(c.get('/plugins/connect/unknown').status_code, 302)


if __name__ == '__main__':
    unittest.main()

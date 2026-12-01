"""
Tests de google_auth.py (connexion Google) — aucun appel réseau : requests est simulé.
Lancer :  python -m unittest tests.test_google_auth -v
"""
import os
import sys
import unittest
from unittest import mock
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import google_auth as ga  # noqa: E402


class FakeApp:
    def __init__(self, env=None, **cfg):
        self.config = dict(cfg)
        ga.configure_app(self, env or {})
        self.config.update(cfg)


ENV = {'GOOGLE_CLIENT_ID': 'abc123.apps.googleusercontent.com', 'GOOGLE_CLIENT_SECRET': 'GOCSPX-secret'}


class TestConfig(unittest.TestCase):
    def test_not_configured_without_env(self):
        app = FakeApp({})
        self.assertFalse(ga.is_configured(app))
        self.assertEqual(ga.status(app)['missing'], ['GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET'])

    def test_configured_with_id_and_secret(self):
        app = FakeApp(ENV)
        self.assertTrue(ga.is_configured(app))
        self.assertNotIn('GOCSPX', str(ga.status(app)))                 # le secret n'apparaît jamais dans le diagnostic
        self.assertEqual(ga.status(app)['missing'], [])

    def test_default_redirect_uri_uses_official_url(self):
        self.assertEqual(ga.redirect_uri(FakeApp(ENV)), 'https://forge.indpns.com/auth/google/callback')
        self.assertEqual(ga.redirect_uri(FakeApp(ENV, OAUTH_REDIRECT_BASE='https://forge.indpns.com/')),
                         'https://forge.indpns.com/auth/google/callback')

    def test_explicit_redirect_uri_wins(self):
        app = FakeApp(dict(ENV, GOOGLE_REDIRECT_URI='https://x.example/cb'))
        self.assertEqual(ga.redirect_uri(app), 'https://x.example/cb')

    def test_scopes_always_include_base_and_dedupe(self):
        cfg = ga.load_env_config({'GOOGLE_SCOPES': 'https://www.googleapis.com/auth/drive.file, email'})
        self.assertEqual(cfg['scopes'], ['openid', 'email', 'profile', 'https://www.googleapis.com/auth/drive.file'])

    def test_invalid_access_type_falls_back_to_online(self):
        self.assertEqual(ga.load_env_config({'GOOGLE_ACCESS_TYPE': 'weird'})['access_type'], 'online')
        self.assertEqual(ga.load_env_config({'GOOGLE_ACCESS_TYPE': 'OFFLINE'})['access_type'], 'offline')

    def test_apply_config_fills_oauth_config(self):
        oauth = {}
        ga.apply_config(FakeApp(ENV), oauth)
        self.assertEqual(oauth['google']['client_id'], ENV['GOOGLE_CLIENT_ID'])
        self.assertTrue(oauth['google']['use_pkce'])
        self.assertIn('openid', oauth['google']['scope'])


class TestAuthorizeUrl(unittest.TestCase):
    def q(self, app):
        url = ga.build_authorize_url(app, 'STATE123', 'CHALLENGE456')
        parsed = urlparse(url)
        return parsed, {k: v[0] for k, v in parse_qs(parsed.query).items()}

    def test_url_has_pkce_state_and_scopes(self):
        parsed, q = self.q(FakeApp(ENV))
        self.assertEqual((parsed.netloc, parsed.path), ('accounts.google.com', '/o/oauth2/v2/auth'))
        self.assertEqual(q['response_type'], 'code')
        self.assertEqual((q['state'], q['code_challenge'], q['code_challenge_method']), ('STATE123', 'CHALLENGE456', 'S256'))
        self.assertEqual(q['scope'], 'openid email profile')
        self.assertEqual(q['access_type'], 'online')
        self.assertEqual(q['prompt'], 'select_account')
        self.assertEqual(q['redirect_uri'], 'https://forge.indpns.com/auth/google/callback')
        self.assertNotIn('client_secret', q)                              # le secret ne part JAMAIS dans l'URL
        self.assertNotIn('hd', q)

    def test_offline_and_hosted_domain(self):
        _, q = self.q(FakeApp(dict(ENV, GOOGLE_ACCESS_TYPE='offline', GOOGLE_PROMPT='consent', GOOGLE_HOSTED_DOMAIN='Acme.com')))
        self.assertEqual((q['access_type'], q['prompt'], q['hd']), ('offline', 'consent', 'acme.com'))


class TestProfile(unittest.TestCase):
    base = {'sub': '1234567890', 'email': 'Jane.Doe@Gmail.com', 'email_verified': True, 'name': 'Jane Doe',
            'picture': 'https://lh3.googleusercontent.com/a/x'}

    def test_verified_profile(self):
        data, err = ga.normalize_profile(self.base)
        self.assertIsNone(err)
        self.assertEqual((data['platform_id'], data['email'], data['username'], data['name']),
                         ('1234567890', 'jane.doe@gmail.com', 'jane.doe', 'Jane Doe'))
        self.assertEqual(data['avatar_url'], self.base['picture'])

    def test_unverified_email_is_refused(self):
        for bad in (False, None, 'false'):
            data, err = ga.normalize_profile(dict(self.base, email_verified=bad))
            self.assertEqual((data, err), (None, 'email_not_verified'))
        self.assertEqual(ga.normalize_profile({k: v for k, v in self.base.items() if k != 'email'})[1], 'email_not_verified')

    def test_string_true_is_accepted(self):
        self.assertIsNone(ga.normalize_profile(dict(self.base, email_verified='true'))[1])

    def test_missing_sub_is_error(self):
        self.assertEqual(ga.normalize_profile({'email': 'a@b.c', 'email_verified': True}), (None, 'userinfo_error'))
        self.assertEqual(ga.normalize_profile(None), (None, 'userinfo_error'))

    def test_hosted_domain_enforced(self):
        ok, _ = ga.normalize_profile(dict(self.base, email='a@acme.com'), 'acme.com')
        self.assertIsNotNone(ok)
        self.assertEqual(ga.normalize_profile(self.base, 'acme.com'), (None, 'domain_not_allowed'))
        self.assertIsNotNone(ga.normalize_profile(dict(self.base, hd='acme.com'), 'acme.com')[0])

    def test_username_is_sanitized(self):
        data, _ = ga.normalize_profile(dict(self.base, email='we ird+tag!@x.com'))
        self.assertRegex(data['username'], r'^[a-zA-Z0-9._-]+$')
        data, _ = ga.normalize_profile(dict(self.base, email='+++@x.com'))
        self.assertEqual(data['username'], 'google_1234567890')


class FakeResp:
    def __init__(self, status=200, body=None, text=''):
        self.status_code, self._body, self.text = status, body or {}, text

    def json(self):
        return self._body


class TestNetwork(unittest.TestCase):
    def test_exchange_code_success_sends_verifier_and_secret_in_body(self):
        app = FakeApp(ENV)
        with mock.patch.object(ga.requests, 'post', return_value=FakeResp(200, {'access_token': 'at', 'refresh_token': 'rt'})) as post:
            tokens, err = ga.exchange_code(app, 'CODE', 'VERIFIER')
        self.assertEqual((tokens['access_token'], err), ('at', None))
        sent = post.call_args.kwargs['data']
        self.assertEqual((sent['code'], sent['code_verifier'], sent['grant_type']), ('CODE', 'VERIFIER', 'authorization_code'))
        self.assertEqual(sent['redirect_uri'], 'https://forge.indpns.com/auth/google/callback')
        self.assertEqual(post.call_args.args[0], 'https://oauth2.googleapis.com/token')

    def test_exchange_code_errors(self):
        app = FakeApp(ENV)
        with mock.patch.object(ga.requests, 'post', return_value=FakeResp(400, text='invalid_grant')):
            self.assertIsNone(ga.exchange_code(app, 'c', 'v')[0])
        with mock.patch.object(ga.requests, 'post', return_value=FakeResp(200, {})):
            self.assertIn('access_token', ga.exchange_code(app, 'c', 'v')[1])
        with mock.patch.object(ga.requests, 'post', side_effect=ConnectionError('boom')):
            self.assertIsNone(ga.exchange_code(app, 'c', 'v')[0])
        self.assertIn('not configured', ga.exchange_code(FakeApp({}), 'c', 'v')[1])

    def test_fetch_profile(self):
        app = FakeApp(ENV)
        info = {'sub': '9', 'email': 'a@b.com', 'email_verified': True, 'name': 'A'}
        with mock.patch.object(ga.requests, 'get', return_value=FakeResp(200, info)) as get:
            data, err = ga.fetch_profile(app, 'TOKEN')
        self.assertEqual((data['platform_id'], err), ('9', None))
        self.assertEqual(get.call_args.kwargs['headers']['Authorization'], 'Bearer TOKEN')
        with mock.patch.object(ga.requests, 'get', return_value=FakeResp(401)):
            self.assertEqual(ga.fetch_profile(app, 'T'), (None, 'userinfo_error'))


if __name__ == '__main__':
    unittest.main()

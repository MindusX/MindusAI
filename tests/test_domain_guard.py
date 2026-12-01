"""
Tests de domain_guard.py — adresse officielle unique, redirection de l'ancienne adresse, service worker de nettoyage.
Aucun appel réseau, aucune base de données.
Lancer :  python -m unittest tests.test_domain_guard -v
"""
import os
import sys
import unittest

from flask import Flask

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import domain_guard as dg  # noqa: E402

OLD = 'mindushub.onrender.com'
NEW = 'forge.indpns.com'


def make_app(env=None):
    app = Flask(__name__)
    app.secret_key = 'test'
    dg.init_app(app, env if env is not None else {})

    @app.route('/')
    def home():
        return 'home'

    @app.route('/connect')
    def connect():
        return 'connect'

    @app.route('/auth/google')
    def auth_google():
        return 'auth'

    @app.route('/auth/google/callback')
    def auth_google_cb():
        return 'callback'

    @app.route('/api/v1/status')
    def status():
        return 'ok'

    @app.route('/sw.js')
    def sw():
        return 'normal-sw'

    @app.route('/webhook/pay', methods=['POST'])
    def webhook():
        return 'webhook-ok'

    return app


class TestConfig(unittest.TestCase):
    def test_canonical_default(self):
        self.assertEqual(dg.canonical_host({}), NEW)

    def test_canonical_from_base_url(self):
        self.assertEqual(dg.canonical_host({'BASE_URL': 'https://Forge.Indpns.com/'}), NEW)

    def test_canonical_ignores_old_render_base_url(self):
        env = {'BASE_URL': 'https://mindushub.onrender.com', 'OAUTH_REDIRECT_BASE': 'https://mindushub.onrender.com'}
        self.assertEqual(dg.canonical_host(env), NEW)

    def test_canonical_explicit_wins(self):
        self.assertEqual(dg.canonical_host({'CANONICAL_HOST': 'https://mon-site.com:443', 'BASE_URL': 'https://x.io'}),
                         'mon-site.com')

    def test_legacy_default_and_render_hostname(self):
        self.assertEqual(dg.legacy_hosts({}), frozenset({OLD}))
        env = {'RENDER_EXTERNAL_HOSTNAME': 'mindusai-xyz.onrender.com'}
        self.assertEqual(dg.legacy_hosts(env), frozenset({OLD, 'mindusai-xyz.onrender.com'}))

    def test_legacy_explicit_list(self):
        self.assertEqual(dg.legacy_hosts({'LEGACY_HOSTS': 'a.onrender.com; B.onrender.com , '}),
                         frozenset({'a.onrender.com', 'b.onrender.com'}))

    def test_canonical_is_never_legacy(self):
        self.assertNotIn(NEW, dg.legacy_hosts({'LEGACY_HOSTS': NEW + ',' + OLD}))

    def test_cookie_domain_valid(self):
        self.assertEqual(dg.validate_cookie_domain('.indpns.com', NEW), ('.indpns.com', None))
        self.assertEqual(dg.validate_cookie_domain('forge.indpns.com', NEW), ('forge.indpns.com', None))

    def test_cookie_domain_empty(self):
        self.assertEqual(dg.validate_cookie_domain('', NEW), (None, None))
        self.assertEqual(dg.validate_cookie_domain(None, NEW), (None, None))

    def test_cookie_domain_old_domain_is_ignored(self):
        value, warning = dg.validate_cookie_domain(OLD, NEW)
        self.assertIsNone(value)
        self.assertIn('SESSION_COOKIE_DOMAIN', warning)
        self.assertIn('.indpns.com', warning)

    def test_cookie_domain_lookalike_is_ignored(self):
        self.assertIsNone(dg.validate_cookie_domain('ndpns.com', NEW)[0])       # suffixe sans point : refusé
        self.assertIsNone(dg.validate_cookie_domain('.evil-indpns.com', NEW)[0])

    def test_legacy_sw_contains_target_and_cleanup(self):
        js = dg.legacy_service_worker_js(NEW)
        for needle in ('"https://forge.indpns.com"', 'unregister', 'caches.delete', 'navigate'):
            self.assertIn(needle, js)


class TestRedirect(unittest.TestCase):
    def setUp(self):
        self.client = make_app().test_client()

    def get(self, path, host, **kw):
        return self.client.get(path, base_url=f'https://{host}', **kw)

    def test_legacy_page_redirects_with_path_and_query(self):
        r = self.get('/connect?error=invalid_state&x=%C3%A9', OLD)
        self.assertEqual(r.status_code, 301)
        self.assertEqual(r.headers['Location'], f'https://{NEW}/connect?error=invalid_state&x=%C3%A9')
        self.assertEqual(r.headers['Cache-Control'], 'no-store')

    def test_legacy_root_and_login_start_redirect(self):
        self.assertEqual(self.get('/', OLD).headers['Location'], f'https://{NEW}/')
        r = self.get('/auth/google', OLD)
        self.assertEqual((r.status_code, r.headers['Location']), (301, f'https://{NEW}/auth/google'))

    def test_legacy_host_is_case_and_port_insensitive(self):
        r = self.client.get('/connect', base_url='https://MindusHub.OnRender.com:443')
        self.assertEqual(r.status_code, 301)

    def test_canonical_host_not_redirected(self):
        self.assertEqual(self.get('/connect', NEW).status_code, 200)
        self.assertEqual(self.get('/auth/google/callback?state=a&code=b', NEW).status_code, 200)

    def test_other_hosts_not_redirected(self):
        self.assertEqual(self.client.get('/connect', base_url='http://localhost:5000').status_code, 200)
        self.assertEqual(self.client.get('/connect', base_url='http://127.0.0.1').status_code, 200)

    def test_post_on_legacy_host_is_not_redirected(self):
        r = self.client.post('/webhook/pay', base_url=f'https://{OLD}')
        self.assertEqual((r.status_code, r.data), (200, b'webhook-ok'))

    def test_status_probe_on_legacy_host_not_redirected(self):
        self.assertEqual(self.get('/api/v1/status', OLD).status_code, 200)

    def test_legacy_sw_served_directly_not_redirected(self):
        r = self.get('/sw.js', OLD)
        self.assertEqual(r.status_code, 200)
        self.assertIn('javascript', r.headers['Content-Type'])
        self.assertIn('no-store', r.headers['Cache-Control'])
        self.assertIn(b'unregister', r.data)

    def test_canonical_sw_is_the_normal_one(self):
        self.assertEqual(self.get('/sw.js', NEW).data, b'normal-sw')

    def test_kill_switch_env_disables_redirects(self):
        client = make_app({'DOMAIN_REDIRECT': '0'}).test_client()
        self.assertEqual(client.get('/connect', base_url=f'https://{OLD}').status_code, 200)

    def test_render_external_hostname_is_redirected(self):
        client = make_app({'RENDER_EXTERNAL_HOSTNAME': 'autre-service.onrender.com'}).test_client()
        r = client.get('/connect', base_url='https://autre-service.onrender.com')
        self.assertEqual((r.status_code, r.headers['Location']), (301, f'https://{NEW}/connect'))


class TestOAuthDiagnostics(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = self.app.test_client()

    def test_missing_state_logs_a_clear_warning_without_breaking_the_request(self):
        with self.assertLogs('domain_guard', level='WARNING') as cm:
            r = self.client.get('/auth/google/callback?state=abc&code=xyz', base_url=f'https://{NEW}')
        self.assertEqual(r.status_code, 200)
        line = cm.output[0]
        self.assertIn('cookie_session_reçu=False', line)
        self.assertIn('state_en_session=False', line)

    def test_valid_state_logs_nothing(self):
        with self.client.session_transaction(base_url=f'https://{NEW}') as sess:
            sess['oauth_state'] = 'good-state'
        import logging
        logger = logging.getLogger('domain_guard')
        records = []
        handler = logging.Handler()
        handler.emit = records.append
        logger.addHandler(handler)
        try:
            self.client.get('/auth/google/callback?state=good-state&code=1', base_url=f'https://{NEW}')
        finally:
            logger.removeHandler(handler)
        self.assertEqual([r for r in records if r.levelno >= logging.WARNING], [])

    def test_provider_error_callback_is_not_reported_as_a_state_problem(self):
        # ex. Bitbucket : error=invalid_scope — routes.py journalise déjà l'erreur, le state n'est pas vérifié
        import logging
        logger = logging.getLogger('domain_guard')
        records = []
        handler = logging.Handler()
        handler.emit = records.append
        logger.addHandler(handler)
        try:
            r = self.client.get('/auth/google/callback?error=invalid_scope&state=abc', base_url=f'https://{NEW}')
        finally:
            logger.removeHandler(handler)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x for x in records if x.levelno >= logging.WARNING], [])

    def test_state_value_is_never_logged(self):
        secret = 'SUPER-SECRET-STATE-VALUE'
        with self.assertLogs('domain_guard', level='WARNING') as cm:
            self.client.get(f'/auth/google/callback?state={secret}&code=1', base_url=f'https://{NEW}')
        self.assertNotIn(secret, ' '.join(cm.output))


if __name__ == '__main__':
    unittest.main()

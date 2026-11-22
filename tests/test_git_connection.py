"""
Tests de la connexion à UNE plateforme Git (git_connection.py + git_integration_routes.py) et de l'unicité des e-mails.
Lancer :  python -m unittest tests.test_git_connection -v

Une mini « base de données » en mémoire remplace PostgreSQL : les règles (une plateforme à la fois, un compte Git = un compte
Mindus, jetons chiffrés, session) sont vérifiées, pas le SQL. Le retour OAuth de routes.py (très lié à Flask/SQLAlchemy) n'est
pas importable ici : sa logique de liaison au `state` est testée via consume_connect_purpose().
"""
import os
import sys
import types
import unittest
from datetime import datetime

os.environ.setdefault('SECRET_KEY', 'test-secret-key')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ------------------------------------------------------------------ mini ORM en mémoire
class _Col:
    def __init__(self, name):
        self.name = name

    def __eq__(self, other):
        return lambda row: getattr(row, self.name, None) == other

    def __ne__(self, other):
        return lambda row: getattr(row, self.name, None) != other

    __hash__ = object.__hash__


class _Query:
    def __init__(self, store, preds=()):
        self.store, self.preds = store, list(preds)

    def filter_by(self, **kw):
        return _Query(self.store, self.preds + [lambda r, k=k, v=v: getattr(r, k, None) == v for k, v in kw.items()])

    def filter(self, *preds):
        return _Query(self.store, self.preds + list(preds))

    def _rows(self):
        return [r for r in self.store if all(p(r) for p in self.preds)]

    def first(self):
        rows = self._rows()
        return rows[0] if rows else None

    def get(self, pk):
        return next((r for r in self.store if r.id == pk), None)


def make_model(name, columns, store):
    ns = {c: _Col(c) for c in columns}
    ns['query'] = _Query(store)
    cls = type(name, (), ns)

    def init(self, **kw):
        for c in columns:
            setattr(self, c, kw.get(c))
        self.id = kw.get('id') or (max([r.id for r in store] + [0]) + 1)
    cls.__init__ = init
    return cls


USERS, CONNS = [], []
User = make_model('User', ['id', 'platform', 'platform_id', 'username', 'name', 'avatar_url', 'access_token', 'refresh_token', 'email'], USERS)
GitConnection = make_model('GitConnection', ['id', 'user_id', 'provider', 'provider_user_id', 'provider_username', 'provider_name',
                                             'avatar_url', 'access_token_enc', 'refresh_token_enc', 'expires_at', 'scopes',
                                             'connected_at', 'updated_at'], CONNS)


class _Integrity(Exception):
    pass


class _Session:
    def __init__(self):
        self.pending, self.deleted = [], []

    def add(self, o):
        self.pending.append(o)

    def delete(self, o):
        self.deleted.append(o)

    def commit(self):
        for o in self.pending:
            CONNS.append(o)
        for o in self.deleted:
            if o in CONNS:
                CONNS.remove(o)
        self.pending, self.deleted = [], []

    def rollback(self):
        self.pending, self.deleted = [], []


def _install():
    m = types.ModuleType('models')
    m.db = types.SimpleNamespace(session=_Session())
    m.User, m.GitConnection = User, GitConnection
    sa, sae = types.ModuleType('sqlalchemy'), types.ModuleType('sqlalchemy.exc')
    sae.IntegrityError = _Integrity
    sa.exc = sae
    h = types.ModuleType('handlers')
    h.OAUTH_CONFIG = {
        'github': {'authorize_url': 'https://github.com/login/oauth/authorize', 'token_url': 'x', 'scope': 'repo user:email',
                   'client_id': 'cid', 'client_secret': None},
        'gitlab': {'authorize_url': 'https://gitlab.com/oauth/authorize', 'token_url': 'x', 'scope': 'api', 'client_id': 'gid',
                   'client_secret': None},
        'bitbucket': {'authorize_url': 'https://bitbucket.org/site/oauth2/authorize', 'token_url': 'x', 'scope': 'repository',
                      'client_id': None, 'client_secret': None},
    }
    h.generate_state_token = lambda: 'state-abc'
    sys.modules.update({'models': m, 'sqlalchemy': sa, 'sqlalchemy.exc': sae, 'handlers': h})


_FAKE_NAMES = ('models', 'sqlalchemy', 'sqlalchemy.exc', 'handlers')
_saved = {}


def setUpModule():
    """Les faux modules ne sont actifs QUE pendant ces tests : d'autres fichiers de tests installent les leurs."""
    _saved.clear()
    _saved.update({n: sys.modules.get(n) for n in _FAKE_NAMES})
    _install()


def tearDownModule():
    for n, mod in _saved.items():
        if mod is None:
            sys.modules.pop(n, None)
        else:
            sys.modules[n] = mod


import git_connection as gc  # noqa: E402
from flask import Flask, session  # noqa: E402


def reset():
    USERS.clear(); CONNS.clear()
    USERS.append(User(id=1, platform='email', platform_id='a@x.com', username='alice', name='Alice', email='a@x.com'))
    USERS.append(User(id=2, platform='github', platform_id='777', username='bob', name='Bob', access_token='legacy-gh-token',
                      refresh_token='', email='b@x.com'))
    USERS.append(User(id=3, platform='indpns', platform_id='sub-9', username='carl', name='Carl', email='c@x.com'))


GH = {'platform_id': 111, 'username': 'alice-gh', 'name': 'Alice', 'avatar_url': 'https://a/b.png'}
GL = {'platform_id': 222, 'username': 'alice-gl', 'name': 'Alice', 'avatar_url': ''}


class CryptoTests(unittest.TestCase):
    def test_round_trip_and_not_plaintext(self):
        app = Flask(__name__); app.config['SECRET_KEY'] = 'k1'
        with app.app_context():
            enc = gc.encrypt('ghp_supersecret')
            self.assertNotIn('supersecret', enc)
            self.assertEqual(gc.decrypt(enc), 'ghp_supersecret')

    def test_empty_values(self):
        self.assertEqual(gc.encrypt(''), '')
        self.assertEqual(gc.decrypt(''), '')

    def test_changed_key_makes_token_unreadable_not_crashing(self):
        a = Flask(__name__); a.config['SECRET_KEY'] = 'k1'
        b = Flask(__name__); b.config['SECRET_KEY'] = 'k2'
        with a.app_context():
            enc = gc.encrypt('tok')
        with b.app_context():
            self.assertEqual(gc.decrypt(enc), '')


class ConnectRules(unittest.TestCase):
    def setUp(self):
        reset()
        self.app = Flask(__name__); self.app.config['SECRET_KEY'] = 'k'
        self.ctx = self.app.app_context(); self.ctx.push()

    def tearDown(self):
        self.ctx.pop()

    def test_first_connection_works_and_token_is_encrypted(self):
        ok, code = gc.connect(1, 'github', GH, 'tok-1', 'ref-1', 7200, 'repo')
        self.assertEqual((ok, code), (True, 'connected'))
        row = gc.get_connection(1)
        self.assertEqual(row.provider, 'github')
        self.assertNotIn('tok-1', row.access_token_enc)
        self.assertEqual(gc.decrypt(row.access_token_enc), 'tok-1')
        self.assertIsNotNone(row.expires_at)

    def test_only_one_platform_at_a_time(self):
        gc.connect(1, 'github', GH, 'tok-1')
        ok, code = gc.connect(1, 'gitlab', GL, 'tok-2')
        self.assertEqual((ok, code), (False, 'disconnect_first'))
        self.assertEqual(gc.get_connection(1).provider, 'github')          # rien n'a changé

    def test_other_account_of_same_platform_also_needs_disconnect(self):
        gc.connect(1, 'github', GH, 'tok-1')
        ok, code = gc.connect(1, 'github', {**GH, 'platform_id': 999}, 'tok-x')
        self.assertEqual((ok, code), (False, 'disconnect_first'))

    def test_reconnecting_same_account_renews_token(self):
        gc.connect(1, 'github', GH, 'old')
        ok, code = gc.connect(1, 'github', GH, 'new')
        self.assertEqual((ok, code), (True, 'reconnected'))
        self.assertEqual(gc.decrypt(gc.get_connection(1).access_token_enc), 'new')
        self.assertEqual(len(CONNS), 1)

    def test_switching_after_disconnect(self):
        gc.connect(1, 'github', GH, 'tok-1')
        self.assertEqual(gc.disconnect(1), 'github')
        self.assertIsNone(gc.get_connection(1))
        ok, code = gc.connect(1, 'gitlab', GL, 'tok-2')
        self.assertEqual((ok, code), (True, 'connected'))
        self.assertEqual(gc.get_connection(1).provider, 'gitlab')

    def test_git_account_cannot_be_shared_between_two_mindus_accounts(self):
        gc.connect(1, 'github', GH, 'tok-1')
        ok, code = gc.connect(3, 'github', GH, 'tok-3')
        self.assertEqual((ok, code), (False, 'identity_in_use'))

    def test_git_account_that_already_has_its_own_login_account_is_refused(self):
        # « bob » s'est inscrit avec GitHub (identité 777) : un compte e-mail ne peut pas s'approprier ce même compte GitHub
        ok, code = gc.connect(1, 'github', {**GH, 'platform_id': 777}, 'tok')
        self.assertEqual((ok, code), (False, 'identity_in_use'))

    def test_validation(self):
        self.assertEqual(gc.connect(1, 'indpns', GH, 't')[1], 'unsupported')
        self.assertEqual(gc.connect(1, 'github', GH, '')[1], 'no_token')
        self.assertEqual(gc.connect(1, 'github', {}, 't')[1], 'no_token')

    def test_disconnect_when_nothing_connected(self):
        self.assertIsNone(gc.disconnect(1))

    def test_disconnect_wipes_legacy_plaintext_token_of_login_provider(self):
        gc.connect(2, 'github', {'platform_id': 777, 'username': 'bob'}, 'legacy-gh-token')
        gc.disconnect(2)
        bob = USERS[1]
        self.assertEqual(bob.access_token, '')

    def test_public_view_never_contains_token(self):
        gc.connect(1, 'github', GH, 'tok-secret')
        view = gc.public_view(gc.get_connection(1))
        self.assertNotIn('tok-secret', repr(view))
        self.assertEqual(view['provider'], 'github')
        self.assertEqual(gc.public_view(None), {'connected': False})

    def test_authorize_url(self):
        url = gc.build_authorize_url('https://site.com/', 'github', 'ST')
        self.assertIn('client_id=cid', url); self.assertIn('state=ST', url)
        self.assertIn('redirect_uri=https%3A%2F%2Fsite.com%2Fauth%2Fgithub%2Fcallback', url)
        self.assertIsNone(gc.build_authorize_url('https://site.com', 'bitbucket', 'ST'))   # non configuré
        self.assertIsNone(gc.build_authorize_url('https://site.com', 'indpns', 'ST'))      # pas une plateforme Git


class SessionTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.app = Flask(__name__); self.app.config['SECRET_KEY'] = 'k'

    def run_in_session(self, fn):
        with self.app.test_request_context('/'):
            return fn()

    def test_email_account_without_connection_has_no_git_platform_and_no_token(self):
        def go():
            gc.apply_to_session(USERS[0])
            return dict(session)
        s = self.run_in_session(go)
        self.assertEqual((s['account_platform'], s['user_platform'], s['access_token'], s['git_connected_platform']),
                         ('email', 'email', '', ''))

    def test_email_account_with_connection_gets_that_platform_everywhere(self):
        def go():
            with self.app.app_context():
                gc.connect(1, 'gitlab', GL, 'tok-gl')
            gc.apply_to_session(USERS[0])
            return dict(session)
        s = self.run_in_session(go)
        self.assertEqual((s['account_platform'], s['user_platform'], s['access_token'], s['git_connected_username']),
                         ('email', 'gitlab', 'tok-gl', 'alice-gl'))

    def test_oauth_login_connects_that_platform_automatically(self):
        def go():
            gc.apply_to_session(USERS[1], login={'platform': 'github', 'token': 'fresh-token', 'user_data': {'platform_id': 777, 'username': 'bob'}})
            return dict(session), gc.get_connection(2)
        s, row = self.run_in_session(go)
        self.assertEqual((s['user_platform'], s['access_token']), ('github', 'fresh-token'))
        self.assertEqual(row.provider, 'github')

    def test_oauth_login_never_replaces_an_existing_connection(self):
        """bob (compte GitHub) a choisi GitLab : se reconnecter avec GitHub ne doit pas rebasculer sur GitHub."""
        def go():
            with self.app.app_context():
                gc.connect(2, 'gitlab', GL, 'tok-gl')
            gc.apply_to_session(USERS[1], login={'platform': 'github', 'token': 'fresh-gh', 'user_data': {'platform_id': 777}})
            return dict(session)
        s = self.run_in_session(go)
        self.assertEqual((s['user_platform'], s['access_token'], s['account_platform']), ('gitlab', 'tok-gl', 'github'))

    def test_legacy_oauth_account_is_migrated_from_stored_token(self):
        def go():
            gc.apply_to_session(USERS[1])          # session ouverte avant cette fonctionnalité, jeton en base
            return dict(session), gc.get_connection(2)
        s, row = self.run_in_session(go)
        self.assertEqual((s['user_platform'], s['access_token']), ('github', 'legacy-gh-token'))
        self.assertNotIn('legacy-gh-token', row.access_token_enc)

    def test_indpns_login_without_connection_keeps_its_own_token(self):
        def go():
            session['access_token'] = 'indpns-tok'
            gc.apply_to_session(USERS[2], login={'platform': 'indpns', 'token': 'indpns-tok', 'user_data': {}})
            return dict(session)
        s = self.run_in_session(go)
        self.assertEqual((s['user_platform'], s['access_token'], s['git_connected_platform']), ('indpns', 'indpns-tok', ''))

    def test_disconnect_updates_session(self):
        def go():
            with self.app.app_context():
                gc.connect(1, 'github', GH, 'tok')
            gc.apply_to_session(USERS[0])
            gc.disconnect(1)
            gc.apply_to_session(USERS[0])
            return dict(session)
        s = self.run_in_session(go)
        self.assertEqual((s['user_platform'], s['access_token'], s['git_connected_platform']), ('email', '', ''))

    def test_login_with_connected_platform_replaces_stale_stored_token(self):
        def go():
            with self.app.app_context():
                gc.connect(2, 'github', {'platform_id': 777, 'username': 'bob'}, 'stale-token')
            gc.apply_to_session(USERS[1], login={'platform': 'github', 'token': 'brand-new', 'user_data': {'platform_id': 777, 'username': 'bob'}})
            return dict(session), gc.get_connection(2)
        s, row = self.run_in_session(go)
        self.assertEqual(s['access_token'], 'brand-new')
        with self.app.app_context():
            self.assertEqual(gc.decrypt(row.access_token_enc), 'brand-new')

    def test_login_with_another_github_identity_does_not_touch_the_connection(self):
        def go():
            with self.app.app_context():
                gc.connect(2, 'github', {'platform_id': 777, 'username': 'bob'}, 'keep-me')
            gc.apply_to_session(USERS[1], login={'platform': 'github', 'token': 'other', 'user_data': {'platform_id': 555}})
            return gc.get_connection(2)
        row = self.run_in_session(go)
        with self.app.app_context():
            self.assertEqual(gc.decrypt(row.access_token_enc), 'keep-me')

    def test_revoke_remote_keeps_the_row(self):
        with self.app.app_context():
            gc.connect(1, 'github', GH, 'tok')
            self.assertTrue(gc.revoke_remote(1))
            self.assertIsNotNone(gc.get_connection(1))
            self.assertFalse(gc.revoke_remote(3))

    def test_connect_flow_is_bound_to_state_and_single_use(self):
        def go():
            session.update(oauth_purpose='connect', oauth_purpose_state='S1', oauth_purpose_ts=int(__import__('time').time()))
            first = gc.consume_connect_purpose('S1')
            second = gc.consume_connect_purpose('S1')           # déjà consommé
            return first, second
        self.assertEqual(self.run_in_session(go), (True, False))

    def test_connect_flow_refused_with_wrong_state_or_when_old(self):
        def go():
            t = int(__import__('time').time())
            session.update(oauth_purpose='connect', oauth_purpose_state='S1', oauth_purpose_ts=t)
            wrong = gc.consume_connect_purpose('OTHER')
            session.update(oauth_purpose='connect', oauth_purpose_state='S1', oauth_purpose_ts=t - 3600)
            old = gc.consume_connect_purpose('S1')
            nothing = gc.consume_connect_purpose('S1')
            return wrong, old, nothing
        self.assertEqual(self.run_in_session(go), (False, False, False))


class RouteTests(unittest.TestCase):
    def setUp(self):
        reset()
        from git_integration_routes import git_integration_bp
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.app = Flask(__name__, template_folder=os.path.join(root, 'templates'))
        self.app.config.update(SECRET_KEY='k', TESTING=True, OAUTH_REDIRECT_BASE='https://site.com')
        self.app.jinja_env.globals['_'] = lambda t, *a, **k: t
        self.app.jinja_env.globals['current_lang'] = 'en'
        self.app.register_blueprint(git_integration_bp)
        self.app.add_url_rule('/connect', 'connect', lambda: 'login page')
        self.c = self.app.test_client()

    def login(self, uid=1, **extra):
        with self.c.session_transaction() as s:
            s['user_id'] = uid
            s['git_sync'] = gc.SESSION_VERSION
            s.update(extra)

    def test_pages_require_login(self):
        self.assertEqual(self.c.get('/integrations').status_code, 302)
        self.assertEqual(self.c.get('/api/git/status').status_code, 401)
        self.assertEqual(self.c.post('/api/git/disconnect', json={}).status_code, 401)

    def test_unknown_provider_404(self):
        self.login()
        self.assertEqual(self.c.get('/integrations/connect/indpns').status_code, 404)
        self.assertEqual(self.c.get('/integrations/connect/nope').status_code, 404)

    def test_connect_start_redirects_to_provider_with_bound_state(self):
        self.login()
        r = self.c.get('/integrations/connect/github')
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].startswith('https://github.com/login/oauth/authorize?'))
        with self.c.session_transaction() as s:
            self.assertEqual((s['oauth_purpose'], s['oauth_state'], s['oauth_purpose_state']), ('connect', 'state-abc', 'state-abc'))

    def test_connect_start_refused_when_another_platform_is_connected(self):
        self.login()
        with self.app.app_context():
            gc.connect(1, 'github', GH, 'tok')
        r = self.c.get('/integrations/connect/gitlab')
        self.assertIn('error=disconnect_first', r.headers['Location'])
        self.assertTrue(self.c.get('/integrations/connect/github').headers['Location'].startswith('https://github.com'))  # reconnecter la même : OK

    def test_connect_start_not_configured(self):
        self.login()
        r = self.c.get('/integrations/connect/bitbucket')
        self.assertIn('error=not_configured', r.headers['Location'])

    def test_status_never_returns_tokens(self):
        self.login()
        with self.app.app_context():
            gc.connect(1, 'github', GH, 'tok-secret-xyz')
        r = self.c.get('/api/git/status')
        d = r.get_json()
        self.assertTrue(d['connected']); self.assertEqual(d['provider'], 'github'); self.assertEqual(d['account_platform'], 'email')
        self.assertNotIn('tok-secret-xyz', r.get_data(as_text=True))
        self.assertNotIn('access_token', d)

    def test_disconnect_flow_and_origin_check(self):
        self.login()
        with self.app.app_context():
            gc.connect(1, 'github', GH, 'tok')
        self.assertEqual(self.c.post('/api/git/disconnect', json={}, headers={'Origin': 'https://evil.com'}).status_code, 403)
        self.assertIsNotNone(gc.get_connection(1))
        r = self.c.post('/api/git/disconnect', json={}, headers={'Origin': 'http://localhost'})
        self.assertEqual((r.status_code, r.get_json()['disconnected']), (200, 'github'))
        self.assertIsNone(gc.get_connection(1))
        with self.c.session_transaction() as s:
            self.assertEqual((s['user_platform'], s['access_token']), ('email', ''))

    def test_integrations_page_renders(self):
        self.login()
        r = self.c.get('/integrations')
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'Connect your Git platform', r.data)

    def test_open_session_is_upgraded_once(self):
        """Une session ouverte avant cette fonctionnalité reçoit la plateforme du compte sans reconnexion."""
        with self.c.session_transaction() as s:
            s['user_id'] = 2                      # bob : compte GitHub avec jeton en base, pas de marqueur git_sync
        self.c.get('/api/git/status')
        with self.c.session_transaction() as s:
            self.assertEqual((s['git_sync'], s['user_platform'], s['git_connected_platform']), (gc.SESSION_VERSION, 'github', 'github'))


if __name__ == '__main__':
    unittest.main()

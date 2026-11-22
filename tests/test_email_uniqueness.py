"""
Une adresse e-mail = un seul compte, quelle que soit la méthode de connexion.  python -m unittest tests.test_email_uniqueness -v

Vérifie le comportement du serveur (refus de l'inscription, refus du changement d'adresse, comptes inchangés) avec une base en
mémoire. Le SQL réel (index unique PostgreSQL, requêtes LOWER) n'est pas exécuté ici : voir PLAN_EXECUTION.md.
"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_NAMES = ('models', 'sqlalchemy', 'sqlalchemy.exc', 'sqlalchemy.sql', 'handlers', 'payments_handlers')
_saved = {}


class _User:
    store = []

    def __init__(self, id, email, platform='github', custom_email=None):
        self.id, self.email, self.platform, self.custom_email, self.email_configured = id, email, platform, custom_email, False


class _Q:
    def get(self, pk):
        return next((u for u in _User.store if u.id == pk), None)


_User.query = _Q()


class _Session:
    commits = 0

    def commit(self):
        _Session.commits += 1

    def rollback(self):
        pass

    def add(self, o):
        raise AssertionError("aucun compte ne doit être créé")


def setUpModule():
    _saved.clear()
    _saved.update({n: sys.modules.get(n) for n in _NAMES})
    m = types.ModuleType('models'); m.db = types.SimpleNamespace(session=_Session()); m.User = _User
    sa, sae = types.ModuleType('sqlalchemy'), types.ModuleType('sqlalchemy.exc')
    sae.IntegrityError = type('IntegrityError', (Exception,), {})
    h = types.ModuleType('handlers'); h.get_user_full_profile = lambda *a, **k: None; h.create_or_update_user = lambda *a, **k: None
    sys.modules.update({'models': m, 'sqlalchemy': sa, 'sqlalchemy.exc': sae, 'handlers': h})
    for n in ('email_handlers',):
        sys.modules.pop(n, None)


def tearDownModule():
    for n, mod in _saved.items():
        if mod is None:
            sys.modules.pop(n, None)
        else:
            sys.modules[n] = mod
    sys.modules.pop('email_handlers', None)


import email_registry as er  # noqa: E402


def fake_owner(owners):
    """owners : {adresse: id du compte qui l'utilise}"""
    def find(email, exclude_user_id=None):
        oid = owners.get(er.normalize(email))
        return None if oid is None or oid == exclude_user_id else oid
    return find


class Registry(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(er.normalize('  Jean@Example.COM '), 'jean@example.com')
        self.assertEqual(er.normalize(None), '')

    def test_ensure_available_raises_for_other_account(self):
        orig = er.find_owner_id
        er.find_owner_id = fake_owner({'a@x.com': 5})
        try:
            with self.assertRaises(er.EmailAlreadyUsed):
                er.ensure_available('A@X.com')
            er.ensure_available('a@x.com', exclude_user_id=5)         # son propre e-mail : accepté
            er.ensure_available('new@x.com')
            er.ensure_available('')                                   # adresse vide : jamais un doublon
        finally:
            er.find_owner_id = orig


class ChangeEmail(unittest.TestCase):
    def setUp(self):
        _User.store[:] = [_User(1, 'alice@x.com', 'github'), _User(2, 'bob@x.com', 'gitlab')]
        self._orig = er.find_owner_id
        er.find_owner_id = fake_owner({'alice@x.com': 1, 'bob@x.com': 2})
        import email_handlers
        self.eh = email_handlers

    def tearDown(self):
        er.find_owner_id = self._orig

    def test_cannot_take_another_users_email(self):
        with self.assertRaises(er.EmailAlreadyUsed):
            self.eh.update_user_email(None, {}, 1, 'github', 'BOB@x.com')
        self.assertEqual(_User.store[0].email, 'alice@x.com')              # inchangé

    def test_cannot_take_it_even_with_a_different_platform_in_the_session(self):
        with self.assertRaises(er.EmailAlreadyUsed):
            self.eh.update_user_email(None, {}, 1, 'email', 'bob@x.com')

    def test_can_change_to_a_free_address_and_session_follows(self):
        sess = types.SimpleNamespace(modified=False)
        sess_dict = {}

        class S(dict):
            modified = False
        s = S()
        ok = self.eh.update_user_email(None, s, 1, 'github', ' New@X.com ')
        self.assertTrue(ok)
        self.assertEqual((_User.store[0].email, _User.store[0].custom_email), ('new@x.com', 'new@x.com'))
        self.assertEqual((s['user_email'], s['has_custom_email']), ('new@x.com', True))

    def test_can_resave_own_address(self):
        self.assertTrue(self.eh.update_user_email(None, type('S', (dict,), {'modified': False})(), 1, 'github', 'alice@x.com'))

    def test_unknown_user_is_not_created(self):
        self.assertFalse(self.eh.save_user_email_to_baserow(None, 999, 'x@x.com', 'github'))

    def test_save_helper_also_refuses_duplicates(self):
        with self.assertRaises(er.EmailAlreadyUsed):
            self.eh.save_user_email_to_baserow(None, 1, 'bob@x.com', 'github')


class Registration(unittest.TestCase):
    def test_signup_refused_if_any_account_uses_the_address(self):
        import email_auth as ea
        from flask import Flask
        app = Flask(__name__); app.config.update(SECRET_KEY='k', TESTING=True)
        app.register_blueprint(ea.email_auth_bp)
        c = app.test_client()
        orig = er.is_taken
        er.is_taken = lambda email, exclude_user_id=None: True      # ex. adresse d'un compte GitHub
        try:
            r = c.post('/auth/email/register', headers={'X-Forwarded-For': '10.77.0.1'}, json=dict(
                first_name='Jean', last_name='Dupont', email='jean@example.com', password='correct-horse-battery',
                confirm_password='correct-horse-battery', accept_terms=True))
        finally:
            er.is_taken = orig
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()['fields'], {'email': 'email_taken'})


class Templates(unittest.TestCase):
    def test_login_page_has_message_for_refused_oauth_signin(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        html = open(os.path.join(root, 'templates', 'conect.html'), encoding='utf-8').read()
        self.assertIn("== 'email_in_use'", html)


if __name__ == '__main__':
    unittest.main()

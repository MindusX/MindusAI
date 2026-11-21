"""
Tests de l'inscription / connexion par e-mail.  python -m unittest tests.test_email_auth -v

Couvre les règles pures (adresse, nom, mot de passe, jetons signés, limiteur, IP derrière proxy, Origin) et les routes
jusqu'au point où la base de données serait nécessaire (validation, protections, réponses d'erreur).
Les chemins qui écrivent dans PostgreSQL (création du compte, verrouillage...) NE sont PAS couverts : voir PLAN_EXECUTION.md.
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from flask import Flask  # noqa: E402

import email_auth as ea  # noqa: E402
import mailer  # noqa: E402


class PureRules(unittest.TestCase):
    def test_email_normalisation(self):
        self.assertEqual(ea.normalize_email('  Jean.Dupont@Example.COM '), 'jean.dupont@example.com')
        for bad in ('', 'plain', 'a@b', 'a@@b.com', 'a b@c.com', 'a..b@c.com', 'x@' + 'a' * 300 + '.com', None):
            self.assertIsNone(ea.normalize_email(bad), bad)

    def test_names(self):
        for ok in ('Jean', "Marie-Claire", "O'Neil", 'José', 'Zoë', 'Li Wei', 'Dr. Who'):
            self.assertIsNotNone(ea.clean_name(ok), ok)
        for bad in ('', '   ', '12', '<script>', 'a' * 61, 'x;DROP', '_x', None):
            self.assertIsNone(ea.clean_name(bad), bad)

    def test_name_whitespace_is_collapsed(self):
        self.assertEqual(ea.clean_name('  Jean   Pierre '), 'Jean Pierre')

    def test_password_rules(self):
        self.assertEqual(ea.check_password('short'), 'too_short')
        self.assertEqual(ea.check_password('x' * 129), 'too_long')
        self.assertEqual(ea.check_password('aaaaaaaaaaaa'), 'too_common')
        self.assertEqual(ea.check_password('password123'), 'too_common')
        self.assertEqual(ea.check_password('jeandupont2026', 'jeandupont@x.com'), 'too_similar')
        self.assertIsNone(ea.check_password('correct-horse-battery', 'jean@x.com', 'Jean', 'Dupont'))

    def test_signed_tokens(self):
        t = ea.make_token('k', 'email-verify', {'u': 5})
        self.assertEqual(ea.read_token('k', 'email-verify', t, 60), {'u': 5})
        self.assertIsNone(ea.read_token('other-key', 'email-verify', t, 60))        # mauvaise clé
        self.assertIsNone(ea.read_token('k', 'pwd-reset', t, 60))                   # mauvais usage (autre « salt »)
        self.assertIsNone(ea.read_token('k', 'email-verify', t + 'x', 60))          # falsifié
        self.assertIsNone(ea.read_token('k', 'email-verify', '', 60))

    def test_expired_token(self):
        t = ea.make_token('k', 'email-verify', {'u': 5})
        time.sleep(1.2)
        self.assertIsNone(ea.read_token('k', 'email-verify', t, 0))     # âge 1 s > durée de vie 0 s

    def test_reset_link_dies_after_password_change(self):
        self.assertNotEqual(ea.password_fingerprint('hash-old'), ea.password_fingerprint('hash-new'))
        self.assertEqual(ea.password_fingerprint('h'), ea.password_fingerprint('h'))

    def test_rate_limiter(self):
        rl = ea.RateLimiter()
        self.assertTrue(all(rl.allow('k', 3, 60) for _ in range(3)))
        self.assertFalse(rl.allow('k', 3, 60))
        self.assertTrue(rl.allow('other', 3, 60))

    def test_client_ip_behind_proxy(self):
        h = {'X-Forwarded-For': '9.9.9.9, 1.2.3.4'}
        self.assertEqual(ea.client_ip(h, '10.0.0.1', hops=1), '1.2.3.4')     # dernier = ajouté par NOTRE proxy
        self.assertEqual(ea.client_ip({'X-Forwarded-For': '6.6.6.6'}, '10.0.0.1', hops=1), '6.6.6.6')
        self.assertEqual(ea.client_ip({}, '10.0.0.1', hops=1), '10.0.0.1')

    def test_spoofed_header_cannot_rotate_ip(self):
        a = ea.client_ip({'X-Forwarded-For': '1.1.1.1, 7.7.7.7'}, 'x', hops=1)
        b = ea.client_ip({'X-Forwarded-For': '2.2.2.2, 7.7.7.7'}, 'x', hops=1)
        self.assertEqual(a, b)

    def test_origin_check(self):
        self.assertTrue(ea.origin_allowed('', 'site.com'))
        self.assertTrue(ea.origin_allowed('https://site.com', 'site.com'))
        self.assertTrue(ea.origin_allowed('https://www.site.com', 'site.com:443'))
        self.assertFalse(ea.origin_allowed('https://evil.com', 'site.com'))
        self.assertTrue(ea.origin_allowed('https://app.other.com', 'site.com', 'app.other.com'))


class MailerRules(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        for k in ('RESEND_API_KEY', 'SMTP_HOST', 'MAIL_FROM', 'EMAIL_SIGNUP_REQUIRE_VERIFICATION'):
            os.environ.pop(k, None)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._env)

    def test_not_configured_by_default(self):
        self.assertFalse(mailer.is_configured())
        self.assertFalse(ea.verification_required())
        self.assertFalse(mailer.send_mail('a@b.com', 's', 'b'))

    def test_provider_detection(self):
        os.environ.update(MAIL_FROM='Mindus <no-reply@x.com>', RESEND_API_KEY='re_1')
        self.assertEqual(mailer.provider(), 'resend')
        os.environ.pop('RESEND_API_KEY'); os.environ['SMTP_HOST'] = 'smtp.x.com'
        self.assertEqual(mailer.provider(), 'smtp')
        os.environ.pop('MAIL_FROM')
        self.assertFalse(mailer.is_configured())      # sans expéditeur : pas configuré

    def test_verification_required_only_when_mail_works(self):
        os.environ.update(MAIL_FROM='a@x.com', RESEND_API_KEY='re_1')
        self.assertTrue(ea.verification_required())
        os.environ['EMAIL_SIGNUP_REQUIRE_VERIFICATION'] = '0'
        self.assertFalse(ea.verification_required())

    def test_header_injection_is_neutralised(self):
        self.assertEqual(mailer._clean_header('Hi\r\nBcc: evil@x.com'), 'Hi Bcc: evil@x.com')


def make_client():
    app = Flask(__name__, template_folder=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'templates'))
    app.config.update(SECRET_KEY='test-secret', TESTING=True, DASHBOARD_URL='/dashboard')
    app.jinja_env.globals['_'] = lambda text, *a, **k: text          # le vrai site fournit la traduction
    app.jinja_env.globals['current_lang'] = 'en'
    app.register_blueprint(ea.email_auth_bp)
    app.add_url_rule('/connect', 'connect', lambda: 'connect')
    return app.test_client()


_n = [0]


def ip():
    _n[0] += 1
    return {'X-Forwarded-For': f'10.9.{_n[0] // 250}.{_n[0] % 250}'}


GOOD = dict(first_name='Jean', last_name='Dupont', email='jean@example.com', password='correct-horse-battery',
            confirm_password='correct-horse-battery', accept_terms=True)


class RouteProtections(unittest.TestCase):
    def setUp(self):
        self.c = make_client()

    def test_json_required(self):
        r = self.c.post('/auth/email/register', data='a=1', headers=ip())
        self.assertEqual(r.status_code, 415)

    def test_foreign_origin_refused(self):
        r = self.c.post('/auth/email/register', json=GOOD, headers={**ip(), 'Origin': 'https://evil.com'})
        self.assertEqual(r.status_code, 403)

    def test_honeypot_creates_nothing_and_looks_fine(self):
        r = self.c.post('/auth/email/register', json={**GOOD, 'website': 'http://spam'}, headers=ip())
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('verification_required', r.get_json())

    def test_validation_errors_are_reported_per_field(self):
        r = self.c.post('/auth/email/register', json={}, headers=ip())
        d = r.get_json()
        self.assertEqual(r.status_code, 400)
        self.assertEqual(set(d['fields']), {'first_name', 'last_name', 'email', 'password', 'accept_terms'})

    def test_password_mismatch(self):
        r = self.c.post('/auth/email/register', json={**GOOD, 'confirm_password': 'different-pass-1'}, headers=ip())
        self.assertEqual(r.get_json()['fields'], {'confirm_password': 'mismatch'})

    def test_weak_password_refused(self):
        r = self.c.post('/auth/email/register', json={**GOOD, 'password': 'short', 'confirm_password': 'short'}, headers=ip())
        self.assertEqual(r.get_json()['fields']['password'], 'too_short')

    def test_terms_are_mandatory(self):
        r = self.c.post('/auth/email/register', json={**GOOD, 'accept_terms': False}, headers=ip())
        self.assertEqual(r.get_json()['fields'], {'accept_terms': 'required'})

    def test_registration_is_rate_limited_per_ip(self):
        h = ip()
        codes = [self.c.post('/auth/email/register', json={}, headers=h).status_code for _ in range(6)]
        self.assertEqual(codes[:4], [400] * 4)
        self.assertEqual(codes[4:], [429, 429])

    def test_login_with_garbage_is_a_uniform_401(self):
        r = self.c.post('/auth/email/login', json={'email': 'nope', 'password': 'x'}, headers=ip())
        self.assertEqual((r.status_code, r.get_json()['error']), (401, 'invalid_credentials'))

    def test_login_is_rate_limited(self):
        h = ip()
        codes = [self.c.post('/auth/email/login', json={'email': 'x', 'password': 'y'}, headers=h).status_code for _ in range(17)]
        self.assertEqual(codes[-1], 429)

    def test_forgot_unavailable_without_mail(self):
        r = self.c.post('/auth/email/forgot', json={'email': 'a@b.com'}, headers=ip())
        self.assertEqual((r.status_code, r.get_json()['error']), (503, 'mail_not_configured'))

    def test_resend_needs_a_session(self):
        r = self.c.post('/auth/email/resend', json={}, headers=ip())
        self.assertEqual(r.status_code, 401)

    def test_bad_verify_link_redirects_with_error(self):
        r = self.c.get('/auth/email/verify?token=garbage')
        self.assertEqual(r.status_code, 302)
        self.assertIn('error=invalid_link', r.headers['Location'])

    def test_reset_with_bad_token_is_refused(self):
        r = self.c.post('/auth/email/reset', json={'token': 'garbage', 'password': 'correct-horse-battery',
                                                    'confirm_password': 'correct-horse-battery'}, headers=ip())
        self.assertEqual((r.status_code, r.get_json()['error']), (400, 'invalid_link'))

    def test_reset_page_with_bad_token_shows_invalid(self):
        r = self.c.get('/auth/email/reset?token=garbage')
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'invalid or has expired', r.data)


if __name__ == '__main__':
    unittest.main()

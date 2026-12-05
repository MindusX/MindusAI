"""
Tests du formulaire de contact Studio → e-mail.  python -m unittest tests.test_studio_contact -v
Sans réseau : le mailer est remplacé par un faux, la base est SQLite en mémoire.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from flask import Flask  # noqa: E402

import mailer  # noqa: E402
import studio_contact_routes as sc  # noqa: E402
from models_core import db  # noqa: E402

ORIGIN = 'https://studio.indpns.com'
GOOD = {'name': 'Jean Dupont', 'email': 'jean@example.com', 'country': 'Haiti', 'phone': '+509 1234 5678',
        'method_pref': 'email', 'service': 'Business website', 'budget': '$250-$600', 'timeline': '1 month',
        'description': 'Nous voulons un site vitrine pour notre restaurant à Port-au-Prince.', 'consent': True,
        'lang': 'fr', 'page': '/contact'}


class ContactRoute(unittest.TestCase):
    def setUp(self):
        for k in list(os.environ):
            if k.startswith('FORMS_'):
                del os.environ[k]
        os.environ['FORMS_STUDIO_TO'] = 'owner@indpns.com'
        sc._table_ready = False
        sc.limiter.reset()
        app = Flask(__name__)
        app.config.update(SQLALCHEMY_DATABASE_URI='sqlite:///:memory:', TESTING=True)
        db.init_app(app)
        app.register_blueprint(sc.studio_contact_bp)
        self.app, self.client = app, app.test_client()
        self.sent = []
        self._orig = mailer.send_mail
        mailer.send_mail = lambda to, subject, text, html='', reply_to='': (self.sent.append((to, subject, text, reply_to)) or True)

    def tearDown(self):
        mailer.send_mail = self._orig

    def post(self, payload=None, origin=ORIGIN, **kw):
        headers = {'Origin': origin} if origin else {}
        return self.client.post('/api/forms/studio/contact', json=GOOD if payload is None else payload, headers=headers, **kw)

    def test_valid_message_is_sent_with_reply_to(self):
        r = self.post()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()['ok'])
        self.assertEqual(r.headers['Access-Control-Allow-Origin'], ORIGIN)
        self.assertEqual(len(self.sent), 1)
        to, subject, text, reply_to = self.sent[0]
        self.assertEqual(to, 'owner@indpns.com')
        self.assertEqual(reply_to, 'jean@example.com')
        self.assertIn('Jean Dupont', subject)
        self.assertIn('restaurant', text)

    def test_message_is_stored_and_marked_sent(self):
        self.post()
        with self.app.app_context():
            from models_forms import FormSubmission
            rows = FormSubmission.query.all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].status, 'sent')
            self.assertEqual(rows[0].site, 'studio')

    def test_failed_email_returns_502_and_keeps_message(self):
        mailer.send_mail = lambda *a, **k: False
        r = self.post()
        self.assertEqual(r.status_code, 502)
        self.assertEqual(r.get_json()['error'], 'mail_failed')
        with self.app.app_context():
            from models_forms import FormSubmission
            self.assertEqual(FormSubmission.query.first().status, 'failed')

    def test_form_encoded_also_works(self):
        data = {k: ('yes' if k == 'consent' else v) for k, v in GOOD.items()}
        r = self.client.post('/api/forms/studio/contact', data=data, headers={'Origin': ORIGIN})
        self.assertEqual(r.status_code, 200)

    def test_foreign_origin_is_refused(self):
        r = self.post(origin='https://evil.example')
        self.assertEqual(r.status_code, 403)
        self.assertNotIn('Access-Control-Allow-Origin', r.headers)
        self.assertEqual(self.sent, [])

    def test_missing_origin_is_refused_unless_allowed(self):
        self.assertEqual(self.post(origin=None).status_code, 403)
        os.environ['FORMS_ALLOW_NO_ORIGIN'] = '1'
        self.assertEqual(self.post(origin=None).status_code, 200)

    def test_unknown_site(self):
        r = self.client.post('/api/forms/nope/contact', json=GOOD, headers={'Origin': ORIGIN})
        self.assertEqual(r.status_code, 404)

    def test_honeypot_is_silent(self):
        r = self.post(dict(GOOD, website='http://spam'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.sent, [])

    def test_validation_lists_bad_fields(self):
        r = self.post(dict(GOOD, email='nope', description='court', consent=False))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(sorted(r.get_json()['fields']), ['consent', 'description', 'email'])
        self.assertEqual(self.sent, [])

    def test_header_injection_is_neutralised(self):
        r = self.post(dict(GOOD, name='Jean\r\nBcc: x@y.com', email='jean@example.com'))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('\n', self.sent[0][1])

    def test_rate_limit_per_ip(self):
        for i in range(5):
            self.assertEqual(self.post(dict(GOOD, email=f'p{i}@example.com')).status_code, 200)
        self.assertEqual(self.post(dict(GOOD, email='p9@example.com')).status_code, 429)

    def test_rate_limit_per_email(self):
        for i in range(3):
            self.client.environ_base['REMOTE_ADDR'] = f'10.0.0.{i}'
            self.assertEqual(self.post().status_code, 200)
        self.client.environ_base['REMOTE_ADDR'] = '10.0.0.99'
        self.assertEqual(self.post().status_code, 429)

    def test_too_large_body(self):
        r = self.post(dict(GOOD, description='x' * 25000))
        self.assertEqual(r.status_code, 413)

    def test_not_configured_without_recipient(self):
        del os.environ['FORMS_STUDIO_TO']
        os.environ.pop('ADMIN_EMAIL', None)
        self.assertEqual(self.post().status_code, 503)

    def test_autoreply_when_enabled(self):
        os.environ['FORMS_STUDIO_AUTOREPLY'] = '1'
        self.post()
        self.assertEqual([m[0] for m in self.sent], ['owner@indpns.com', 'jean@example.com'])

    def test_preflight_and_ping(self):
        r = self.client.options('/api/forms/studio/contact', headers={'Origin': ORIGIN})
        self.assertEqual(r.status_code, 204)
        self.assertEqual(r.headers['Access-Control-Allow-Origin'], ORIGIN)
        r = self.client.get('/api/forms/ping', headers={'Origin': ORIGIN})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers['Access-Control-Allow-Origin'], ORIGIN)

    def test_extra_site_can_be_added_by_env(self):
        os.environ.update(FORMS_EXTRA_SITES='market', FORMS_MARKET_TO='m@indpns.com', FORMS_MARKET_ORIGINS='https://market.indpns.com')
        r = self.client.post('/api/forms/market/contact', json=GOOD, headers={'Origin': 'https://market.indpns.com'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.sent[0][0], 'm@indpns.com')


class PureHelpers(unittest.TestCase):
    def test_clean_email(self):
        self.assertEqual(sc.clean_email(' Jean@Example.COM '), 'jean@example.com')
        for bad in ('', 'a@b', 'a b@c.com', 'a..b@c.com', None):
            self.assertEqual(sc.clean_email(bad), '', bad)

    def test_clean_text_strips_control_chars(self):
        self.assertEqual(sc.clean_text('a\x00b\n c', 50), 'ab c')


if __name__ == '__main__':
    unittest.main()

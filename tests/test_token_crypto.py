"""Chiffrement des jetons au repos."""
import json
import os
import sqlite3
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import token_crypto as tc  # noqa: E402


def env(**values):
    base = {k: v for k, v in os.environ.items() if k not in ('TOKEN_ENCRYPTION_KEY', 'SECRET_KEY')}
    base.update(values)
    return mock.patch.dict(os.environ, base, clear=True)


class TokenCryptoTest(unittest.TestCase):
    def test_round_trip_and_no_double_encryption(self):
        with env(TOKEN_ENCRYPTION_KEY='k1'):
            sealed = tc.seal('gho_secret')
            self.assertTrue(sealed.startswith(tc.PREFIX))
            self.assertNotIn('gho_secret', sealed)
            self.assertEqual(tc.seal(sealed), sealed)
            self.assertEqual(tc.unseal(sealed), 'gho_secret')

    def test_empty_and_legacy_plaintext_unchanged(self):
        with env(TOKEN_ENCRYPTION_KEY='k1'):
            self.assertIsNone(tc.seal(None))
            self.assertEqual(tc.seal(''), '')
            self.assertEqual(tc.unseal('ghp_old_plain'), 'ghp_old_plain')

    def test_adding_token_key_keeps_secret_key_values_readable(self):
        with env(SECRET_KEY='s'):
            sealed = tc.seal('abc')
        with env(SECRET_KEY='s', TOKEN_ENCRYPTION_KEY='new'):
            self.assertEqual(tc.unseal(sealed), 'abc')

    def test_wrong_key_returns_empty(self):
        with env(SECRET_KEY='one'):
            sealed = tc.seal('abc')
        with env(SECRET_KEY='two'):
            self.assertEqual(tc.unseal(sealed), '')

    def test_without_stable_key_nothing_is_encrypted(self):
        with env():
            self.assertEqual(tc.seal('abc'), 'abc')
            self.assertEqual(tc.encrypt_existing(lambda *a: self.fail('no query expected')), {})


class ExistingRowsTest(unittest.TestCase):
    def test_encrypts_plaintext_once(self):
        db = sqlite3.connect(':memory:')
        for table in sorted({t for t, _ in tc.TOKEN_COLUMNS}):
            cols = ', '.join(f'{c} TEXT' for t, c in tc.TOKEN_COLUMNS if t == table)
            db.execute(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY, {cols})')
        db.execute("INSERT INTO users VALUES (1, 'gho_a', ''), (2, NULL, 'ghr_b')")
        db.execute("INSERT INTO user_personal_tokens VALUES (1, 'ghp_c')")

        def execute(sql, params):
            return db.execute(sql, params).fetchall()

        with env(TOKEN_ENCRYPTION_KEY='k1'):
            self.assertEqual(tc.encrypt_existing(execute),
                             {'users.access_token': 1, 'users.refresh_token': 1, 'user_personal_tokens.token': 1})
            stored = db.execute('SELECT access_token, refresh_token FROM users ORDER BY id').fetchall()
            self.assertEqual(tc.unseal(stored[0][0]), 'gho_a')
            self.assertEqual(stored[0][1], '')
            self.assertIsNone(stored[1][0])
            self.assertEqual(tc.unseal(stored[1][1]), 'ghr_b')
            self.assertEqual(tc.encrypt_existing(execute), {})


class SessionCookieTest(unittest.TestCase):
    def test_token_is_sealed_in_payload_only(self):
        serializer = tc.SealedSessionSerializer(json)
        session = {'user_id': 1, 'access_token': 'gho_cookie'}
        with env(SECRET_KEY='s'):
            payload = serializer.dumps(session)
            self.assertNotIn('gho_cookie', payload)
            self.assertEqual(serializer.loads(payload), session)
            self.assertEqual(session['access_token'], 'gho_cookie')
            self.assertEqual(serializer.loads('{"access_token": "old"}'), {'access_token': 'old'})


if __name__ == '__main__':
    unittest.main()

"""Tests du téléchargement d'archives ZIP créées par l'IA.  python -m unittest tests.test_zip_builder -v"""
import os
import sys
import tempfile
import unittest

os.environ['CHAT_ZIP_DIR'] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import zip_builder as zb  # noqa: E402


class ZipTests(unittest.TestCase):
    def test_token_never_breaks_file_lookup(self):
        """Avant : ~2 % des archives étaient introuvables (jeton contenant « _ » ou « - » collé au séparateur « __ »)."""
        for _ in range(1500):
            r = zb.build_archive(7, {'a.txt': 'x'}, 'p')
            found = zb.locate(7, r['token'])
            self.assertIsNotNone(found)
            self.assertEqual(found[1], 'p.zip')

    def test_archive_belongs_to_its_owner_only(self):
        r = zb.build_archive(7, {'a.txt': 'x'}, 'p')
        self.assertIsNone(zb.locate(8, r['token']))

    def test_secrets_are_never_packed(self):
        r = zb.build_archive(7, {'index.html': '<h1>x</h1>', '.env': 'SECRET=1'}, 'p')
        self.assertEqual(r['count'], 1)
        self.assertIn('.env', r['skipped'])

    def test_bad_token_is_refused(self):
        self.assertIsNone(zb.locate(7, '../../etc/passwd'))
        self.assertIsNone(zb.locate(7, ''))


if __name__ == '__main__':
    unittest.main()

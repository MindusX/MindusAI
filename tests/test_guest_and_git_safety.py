"""Mode invité (détection, quotas) et interdiction de supprimer un dépôt."""
import os
import re
import sqlite3
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import git_safety  # noqa: E402
import guest_demo as gd  # noqa: E402


def read(name):
    with open(os.path.join(ROOT, name), encoding='utf-8') as f:
        return f.read()


class GitSafetyTest(unittest.TestCase):
    def test_repository_deletion_is_blocked(self):
        for url in ('https://api.github.com/repos/o/r', 'https://api.github.com/repos/o/r/',
                    'https://gitlab.com/api/v4/projects/12', 'https://gitlab.com/api/v4/projects/group%2Fproj',
                    'https://api.bitbucket.org/2.0/repositories/ws/r', 'https://git.example.org/api/v1/repos/o/r',
                    'https://ghe.example.com/api/v3/repos/o/r?x=1'):
            self.assertTrue(git_safety.is_repository_deletion('delete', url), url)
            with self.assertRaises(git_safety.RepositoryDeletionBlocked):
                git_safety.check_request('DELETE', url)

    def test_normal_work_stays_allowed(self):
        for method, url in (('DELETE', 'https://api.github.com/repos/o/r/contents/a.py'),
                            ('DELETE', 'https://api.github.com/repos/o/r/git/refs/heads/feature'),
                            ('DELETE', 'https://gitlab.com/api/v4/projects/12/repository/branches/x'),
                            ('GET', 'https://api.github.com/repos/o/r'),
                            ('PATCH', 'https://api.github.com/repos/o/r'),
                            ('DELETE', 'https://api.render.com/v1/services/srv-1')):
            self.assertFalse(git_safety.is_repository_deletion(method, url), url)

    def test_tool_names(self):
        for name in ('delete_repository', 'delete_repo', 'deleteRepository', 'repo_delete', 'delete_project'):
            self.assertTrue(git_safety.is_repository_deletion_tool(name), name)
        for name in ('delete_file', 'delete_branch', 'create_repository', 'list_repos', 'delete_repository_webhook'):
            self.assertFalse(git_safety.is_repository_deletion_tool(name), name)

    def test_no_delete_repo_scope_left(self):
        for name in ('handlers.py', 'routes.py', 'app.py'):
            self.assertNotIn('delete_repo', read(name), name)


class ReservedFeatureTest(unittest.TestCase):
    def test_reserved(self):
        for text, feature in (('Connecte mon GitHub et analyse mon dépôt.', 'git'), ('Connect my GitHub', 'git'),
                              ('Déploie mon projet sur Render.', 'deploy'), ('Deploy my app on Vercel', 'deploy'),
                              ('Envoie ça sur mon Slack', 'plugins')):
            self.assertEqual(gd.detect_reserved(text), feature, text)

    def test_open_questions_are_answered(self):
        for text in ('How does git work?', 'Comment déployer mon projet sur Render ?', 'Write a Flask route',
                     'Crée un plan de site pour un photographe', 'What is a pull request on GitHub?'):
            self.assertIsNone(gd.detect_reserved(text), text)

    def test_reply_language(self):
        self.assertIn('créez un compte', gd.reserved_reply('git', 'Connecte mon GitHub', 'en'))
        self.assertIn('needs a Mindus Forge account', gd.reserved_reply('deploy', 'Deploy my app', 'fr'))


class QuotaTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.execute(gd.SCHEMA)
        self.run_sql = lambda sql, params: self.db.execute(sql, params)

    def test_daily_limit_interval_and_refund(self):
        t = 1_800_000_000.0
        self.assertEqual(gd.consume(self.run_sql, 'a', 2, 4, now=t), 'ok')
        self.assertEqual(gd.consume(self.run_sql, 'a', 2, 4, now=t + 1), 'too_fast')
        self.assertEqual(gd.consume(self.run_sql, 'a', 2, 4, now=t + 5), 'ok')
        self.assertEqual(gd.consume(self.run_sql, 'a', 2, 4, now=t + 20), 'quota')
        gd.refund(self.run_sql, 'a', now=t + 20)
        self.assertEqual(gd.consume(self.run_sql, 'a', 2, 4, now=t + 30), 'ok')
        self.assertEqual(gd.consume(self.run_sql, 'a', 2, 4, now=t + 86400), 'ok')

    def test_history_is_bounded(self):
        messages = gd.build_messages('hi', [{'role': 'system', 'content': 'x'}] + [{'role': 'user', 'content': 'y' * 9999}] * 9, 100)
        self.assertEqual([m['role'] for m in messages].count('system'), 1)
        self.assertLessEqual(len(messages), 6)
        self.assertTrue(all(len(m['content']) <= 200 for m in messages[1:]))

    def test_catalog(self):
        self.assertGreaterEqual(len(gd.public_integrations()), 10)


class OldAddressesTest(unittest.TestCase):
    def test_no_fake_address_left(self):
        bad = re.compile(r'(support|legal|privacy|dpo|sales|contact|press)@mindusforge\.(dev|com)|https?://mindusforge\.com')
        for folder, _, files in os.walk(ROOT):
            if any(part in folder for part in ('.git', 'node_modules', 'tests')):
                continue
            for name in files:
                if name.endswith(('.py', '.html', '.js', '.css', '.md', '.txt')):
                    with open(os.path.join(folder, name), encoding='utf-8', errors='ignore') as f:
                        self.assertIsNone(bad.search(f.read()), os.path.join(folder, name))


if __name__ == '__main__':
    unittest.main()

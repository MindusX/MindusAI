"""
Tests de Mindus Forge GitHub Agent côté plateforme : validation des rapports et routes (base et modèles simulés,
vraies routes Flask de api_public_routes / github_agent).
Lancer :  python -m unittest tests.test_github_agent -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import github_agent_core as core  # noqa: E402


def body(**extra):
    return dict({'run_uid': 'gh-12345678-1', 'repository': 'octo/demo', 'task': 'code-review', 'status': 'success'}, **extra)


class CoreTest(unittest.TestCase):
    def test_rejects_bad_fields(self):
        for bad in ({'run_uid': 'x'}, {'repository': 'demo'}, {'repository': 'a/b/c'}, {'task': 'rm'}, {'status': 'ok'},
                    {'pr_url': 'javascript:alert(1)'}, {'run_url': 'https://github.com.evil.tld/x'},
                    {'run_url': 'https://github.com/a/../b'}):
            with self.assertRaises(core.ReportError, msg=str(bad)):
                core.clean_run(body(**bad))

    def test_scrubs_secrets_and_bounds_report(self):
        token = 'ghp_' + 'a' * 36
        clean = core.clean_run(body(summary=token + ' ' + 'x' * 9000, credits_charged=-5, report={
            'files_analyzed': ['f' * 1000] * 5000, 'unknown': 'x', 'tests': {'executed': 1, 'passed': 'many'},
            'findings': [{'severity': 'apocalyptic', 'title': token, 'path': 'a.py', 'line': 3}] * 500}))
        self.assertNotIn(token, str(clean))
        self.assertEqual(len(clean['summary']), 4000)
        self.assertEqual(clean['credits_charged'], 0)
        self.assertNotIn('unknown', clean['report'])
        self.assertLessEqual(len(str(clean['report'])), core.MAX_REPORT_CHARS)
        self.assertEqual(clean['report']['findings'][0]['severity'], 'info')


try:
    import flask  # noqa: F401
    import fake_platform
except ImportError:
    fake_platform = None


@unittest.skipIf(fake_platform is None, 'Flask non installé')
class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = fake_platform.create_app()

    def setUp(self):
        fake_platform.reset()
        self.client = self.app.test_client()
        self.auth = {'Authorization': 'Bearer ' + fake_platform.KEY}

    def post(self, data, headers=None):
        return self.client.post('/api/v1/github-agent/runs', json=data, headers=self.auth if headers is None else headers)

    def test_requires_key_and_scope(self):
        self.assertEqual(self.post(body(), headers={}).status_code, 401)
        self.assertEqual(self.post(body(), headers={'Authorization': 'Bearer ' + fake_platform.READ_KEY}).status_code, 403)

    def test_create_update_list_detail(self):
        first = self.post(body(status='running')).get_json()['data']
        second = self.post(body(report={'findings': [{'severity': 'high', 'title': 'Bug'}]})).get_json()['data']
        self.assertTrue(first['created'])
        self.assertFalse(second['created'])
        runs = self.client.get('/api/v1/github-agent/runs', headers=self.auth).get_json()
        self.assertEqual(runs['meta']['pagination']['total'], 1)
        detail = self.client.get(f"/api/v1/github-agent/runs/{first['id']}", headers=self.auth).get_json()['data']
        self.assertEqual(detail['status'], 'success')
        self.assertEqual(detail['report']['findings'][0]['title'], 'Bug')
        self.assertEqual(self.post(body(task='nope')).status_code, 400)

    def test_accounts_are_isolated(self):
        run_id = self.post(body()).get_json()['data']['id']
        other = {'Authorization': 'Bearer ' + fake_platform.OTHER_KEY}
        self.assertEqual(self.client.get(f'/api/v1/github-agent/runs/{run_id}', headers=other).status_code, 404)
        with self.client.session_transaction() as s:
            s['user_id'] = 2
        self.assertEqual(self.client.get(f'/api/github-agent/runs/{run_id}').status_code, 404)

    def test_web_routes(self):
        run_id = self.post(body()).get_json()['data']['id']
        self.assertEqual(self.client.get('/api/github-agent/runs').status_code, 401)
        with self.client.session_transaction() as s:
            s['user_id'] = 1
        self.assertEqual(len(self.client.get('/api/github-agent/runs').get_json()['runs']), 1)
        self.assertEqual(self.client.delete(f'/api/github-agent/runs/{run_id}').status_code, 403)
        ok = self.client.delete(f'/api/github-agent/runs/{run_id}', headers={'X-Requested-With': 'mindus-forge'})
        self.assertEqual(ok.status_code, 200)

    def test_openapi_lists_routes(self):
        paths = self.client.get('/api/v1/openapi.json').get_json()['paths']
        self.assertIn('/github-agent/runs', paths)
        self.assertIn('/github-agent/runs/{run_id}', paths)


if __name__ == '__main__':
    unittest.main()

"""
Régression de l'intégration Groq (HTTP 502 du GitHub Agent). Aucune clé réelle, aucun réseau.
Lancer :  python -m unittest tests.test_groq_provider -v
"""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import httpx                                             # noqa: F401
except ImportError:                                          # suffisant pour importer chat_engine
    sys.modules['httpx'] = types.SimpleNamespace(Client=object, TimeoutException=TimeoutError)

import model_catalog  # noqa: E402
import provider_call  # noqa: E402
import api_chat  # noqa: E402
from tests.test_api_chat import Base  # noqa: E402

MODEL = 'groq-gpt-oss-120b'


class Resp:
    def __init__(self, status=200, content='Hello', error=None, headers=None, finish='stop'):
        self.status_code, self.headers, self.text = status, headers or {}, ''
        self._data = {'error': error or {}} if status != 200 else {
            'choices': [{'message': {'content': content}, 'finish_reason': finish}],
            'usage': {'prompt_tokens': 100, 'completion_tokens': 20}}

    def json(self):
        return self._data


class ReadTimeout(Exception):
    pass


class ConnectError(Exception):
    pass


class GroqBase(Base):
    def setUp(self):
        super().setUp()
        self.sleeps, self.records = [], []
        patches = [mock.patch.object(provider_call.time, 'sleep', self.sleeps.append),
                   mock.patch.object(api_chat.ai_cost, 'record_call', lambda *a, **k: self.records.append(a) or 0.0),
                   mock.patch.dict(os.environ, {'GROQ_API_KEY': 'cle-factice'})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def script(self, *steps):
        """Chaque étape est une réponse ou une exception."""
        queue, calls = list(steps), []

        def post(url, json=None, headers=None, timeout=None):
            calls.append((json, timeout))
            step = queue.pop(0)
            if isinstance(step, Exception):
                raise step
            return step
        self.engine.http_client.post = post
        return calls

    def fails(self):
        with self.assertRaises(api_chat.ChatLimitError) as cm:
            self.ask(MODEL)
        self.assertEqual((self.spent, self.records), ([], []), 'un échec ne doit rien débiter ni enregistrer')
        self.assertEqual(api_chat._FLIGHT_TOTAL[0], 0)
        return cm.exception


class TestRequest(unittest.TestCase):
    def test_model_resolution_url_and_headers(self):
        import chat_engine
        with mock.patch.dict(os.environ, {'GROQ_API_KEY': 'cle-factice'}):
            engine = chat_engine.ChatEngine.__new__(chat_engine.ChatEngine)
            engine.use_model_catalog = True
            req = engine._build_provider_request(MODEL, [{'role': 'user', 'content': 'hi'}], max_tokens=2048)
        self.assertEqual(req['url'], 'https://api.groq.com/openai/v1/chat/completions')
        self.assertEqual(req['headers']['Authorization'], 'Bearer cle-factice')
        payload = provider_call.adapt_payload(model_catalog.get_model_by_id(MODEL), req['payload'])
        self.assertEqual(payload['model'], 'openai/gpt-oss-120b')
        self.assertEqual((payload['max_completion_tokens'], payload['reasoning_effort'], payload['include_reasoning'],
                          payload['stream']), (2048, 'low', False, False))
        self.assertNotIn('max_tokens', payload)

    def test_other_providers_are_untouched(self):
        payload = {'model': 'gpt-4o', 'max_tokens': 10}
        self.assertEqual(provider_call.adapt_payload(model_catalog.get_model_by_id('gpt-4o'), payload), payload)

    def test_advertised_limits_fit_the_groq_minute_quota(self):
        lim = api_chat.limits_for(model_catalog.get_model_by_id(MODEL))
        self.assertLessEqual(lim['max_input_tokens'] + lim['max_output_tokens'], 8000)
        with mock.patch.dict(os.environ, {'GROQ_TPM_LIMIT': '0'}):
            self.assertEqual(api_chat.limits_for(model_catalog.get_model_by_id(MODEL))['max_input_tokens'], 12000)

    def test_logs_never_contain_secrets(self):
        text = provider_call.sanitize('bad gsk_abcdefgh12345678 Bearer abcdefgh123 org_01abcdefgh')
        self.assertNotIn('abcdefgh', text)


class TestCalls(GroqBase):
    def test_success_is_recorded_once(self):
        calls = self.script(Resp(content='Fixed'))
        out = self.ask(MODEL)
        self.assertEqual((out['content'], out['model'], out['usage']['total_tokens']), ('Fixed', MODEL, 120))
        self.assertEqual((len(calls), len(self.records), self.spent), (1, 1, []))

    def test_429_waits_for_retry_after_then_succeeds(self):
        calls = self.script(Resp(429, headers={'retry-after': '7'}), Resp())
        self.ask(MODEL)
        self.assertEqual((len(calls), self.sleeps, len(self.records)), (2, [7.0], 1))

    def test_long_429_is_returned_at_once(self):
        calls = self.script(Resp(429, headers={'Retry-After': '40'}))
        e = self.fails()
        self.assertEqual((e.status, e.code, e.retry_after, len(calls), self.sleeps), (429, 'MODEL_RATE_LIMITED', 40, 1, []))
        self.script(Resp(429, headers={'retry-after': '1200'}))
        self.assertEqual(self.fails().code, 'PROVIDER_QUOTA_EXCEEDED')

    def test_502_503_retry_with_growing_backoff(self):
        self.script(Resp(502), Resp(503), Resp())
        self.ask(MODEL)
        self.assertEqual(len(self.records), 1)
        self.assertTrue(0.5 <= self.sleeps[0] <= 1.5 and 1.0 <= self.sleeps[1] <= 3.0, self.sleeps)

    def test_retry_limit(self):
        calls = self.script(Resp(503), Resp(503), Resp(503), Resp())
        e = self.fails()
        self.assertEqual((e.status, e.code, len(calls), e.details['provider_status']), (502, 'PROVIDER_ERROR', 3, 503))

    def test_timeout_and_network(self):
        calls = self.script(ReadTimeout(), ReadTimeout(), ReadTimeout())
        e = self.fails()
        self.assertEqual((e.status, e.code, len(calls)), (504, 'PROVIDER_TIMEOUT', 3))
        self.script(ConnectError('reset'), Resp())
        self.ask(MODEL)

    def test_permanent_errors_are_not_retried(self):
        for status, expected in ((400, (500, 'PROVIDER_REQUEST_REJECTED')), (401, (500, 'PROVIDER_CONFIG_ERROR')),
                                 (403, (500, 'PROVIDER_CONFIG_ERROR')), (404, (500, 'PROVIDER_CONFIG_ERROR')),
                                 (413, (413, 'INPUT_TOO_LARGE'))):
            calls = self.script(Resp(status, error={'message': 'no'}), Resp())
            e = self.fails()
            self.assertEqual(((e.status, e.code), len(calls)), (expected, 1), status)

    def test_model_generation_errors_are_retried(self):
        calls = self.script(Resp(400, error={'code': 'tool_use_failed', 'message': 'x'}), Resp())
        self.ask(MODEL)
        self.assertEqual(len(calls), 2)

    def test_empty_answer_retried_once(self):
        self.script(Resp(content='', finish='length'), Resp(content='ok'))
        self.assertEqual(self.ask(MODEL)['content'], 'ok')
        self.records.clear()
        calls = self.script(Resp(content=''), Resp(content=''), Resp())
        e = self.fails()
        self.assertEqual((e.code, len(calls)), ('PROVIDER_EMPTY_RESPONSE', 2))

    def test_total_deadline(self):
        with mock.patch.dict(os.environ, {'API_CHAT_TOTAL_TIMEOUT_SECONDS': '10', 'PROVIDER_MAX_WAIT_SECONDS': '60'}):
            calls = self.script(Resp(429, headers={'retry-after': '15'}), Resp())
            self.fails()
        self.assertEqual((len(calls), self.sleeps), (1, []))
        self.assertLessEqual(calls[0][1], 10)

    def test_admin_fallback_is_used_without_waiting(self):
        self.engine._chain = [{'id': 'groq-gpt-oss-20b'}]
        calls = self.script(Resp(429, headers={'retry-after': '5'}), Resp())
        self.assertEqual(self.ask(MODEL)['model'], 'groq-gpt-oss-20b')
        self.assertEqual((self.sleeps, calls[1][0]['model']), ([], 'openai/gpt-oss-20b'))


class TestAgentThroughTheApi(unittest.TestCase):
    """Requêtes réelles HTTP (routes /api/v1) comme celles de l'Action : bug-fix, revue, propagation des erreurs."""

    def setUp(self):
        from tests import fake_platform as fp
        saved = {n: sys.modules.get(n) for n in ('models', 'handlers', 'credits_wallet')}
        self.addCleanup(lambda: [sys.modules.__setitem__(n, m) if m else sys.modules.pop(n, None) for n, m in saved.items()])
        self.fp = fp
        self.client = fp.create_app().test_client()
        self.addCleanup(setattr, fp.Provider, 'respond', None)
        sleep = mock.patch.object(provider_call.time, 'sleep', lambda s: None)
        sleep.start()
        self.addCleanup(sleep.stop)
        env = mock.patch.dict(os.environ, {'GROQ_API_KEY': 'cle-factice'})
        env.start()
        self.addCleanup(env.stop)
        api_chat._RPM.clear()

    def post(self, path, body):
        return self.client.post(path, json=body, headers={'Authorization': 'Bearer ' + self.fp.KEY})

    def turn(self, content):
        return self.post('/api/v1/chat/completions', {'model': MODEL, 'system': 'agent', 'max_tokens': 2048,
                                                      'messages': [{'role': 'user', 'content': content}]})

    def answers(self, *steps):
        queue = list(steps)
        self.fp.Provider.respond = lambda payload: queue.pop(0)

    def test_bug_fix_with_a_temporary_failure(self):
        action = '<action name="edit_file" path="calc.js">fix</action>'
        self.answers(Resp(content='<action name="read_file" path="calc.js"/>'), Resp(502), Resp(content=action))
        self.assertEqual(self.turn('bug').status_code, 200)
        second = self.turn('file content')
        self.assertEqual((second.status_code, second.get_json()['data']['content']), (200, action))
        report = self.post('/api/v1/github-agent/runs', {'run_uid': 'gh-123456789-1-bug-fix', 'repository': 'octo/demo',
                           'task': 'bug-fix', 'status': 'success', 'requests': 2,
                           'report': {'files_analyzed': ['calc.js'], 'files_modified': ['calc.js']}})
        self.assertEqual(report.status_code, 200)

    def test_code_review_still_works(self):
        self.answers(Resp(content='{"findings":[]}'))
        self.assertEqual(self.turn('diff').get_json()['data']['content'], '{"findings":[]}')

    def test_errors_reach_the_action(self):
        self.answers(Resp(429, headers={'retry-after': '30'}), Resp(429, headers={'retry-after': '30'}))
        r = self.turn('x')
        self.assertEqual((r.status_code, r.get_json()['code'], r.headers['Retry-After']), (429, 'MODEL_RATE_LIMITED', '30'))
        self.answers(*[Resp(503)] * 6)
        r = self.turn('x')
        self.assertEqual((r.status_code, r.get_json()['success'], r.get_json()['code']), (502, False, 'PROVIDER_ERROR'))


if __name__ == '__main__':
    unittest.main()

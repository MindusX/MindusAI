"""
Tests des GARDE-FOUS du chat API (api_chat.py) — aucune base, aucun fournisseur réel : tout est simulé.
Lancer :  python -m unittest tests.test_api_chat -v

Ils vérifient surtout que l'API ne peut pas te faire perdre d'argent :
  • le pire cas d'un appel reste sous le plafond pour CHAQUE modèle du catalogue ;
  • aucun appel payant sans crédits ; la sortie est réduite si les crédits ne couvrent pas le pire cas ;
  • le repli ne va jamais vers un modèle plus cher ; un appel en échec n'est jamais débité.
"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_cost  # noqa: E402
import model_catalog  # noqa: E402
import api_chat  # noqa: E402

COST_CAP = 0.20


class FakeSub:
    def __init__(self, credits=10, plan='solo_web', good=True):
        self.forge_credits, self.plan_type, self._good = credits, plan, good

    def is_in_good_standing(self):
        return self._good


class FakeResp:
    def __init__(self, status=200, content='Hello!', usage=None):
        self.status_code, self._content, self._usage, self.text = status, content, usage, ''

    def json(self):
        return {'choices': [{'message': {'content': self._content}, 'finish_reason': 'stop'}],
                'usage': self._usage or {'prompt_tokens': 1000, 'completion_tokens': 500}}


class FakeHttp:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(json)
        r = self.responses.pop(0) if self.responses else FakeResp(500)
        return r


class FakeEngine:
    def __init__(self, responses, chain=None):
        self.http_client = FakeHttp(responses)
        self._chain = chain or []

    def _get_provider_chain(self, model_id):
        return self._chain

    def _build_provider_request(self, model_id, messages, **kw):
        m = model_catalog.get_model_by_id(model_id)
        return {'url': 'http://fake/' + model_id, 'headers': {}, 'payload': {'model': m['provider_model'], 'max_tokens': kw.get('max_tokens')}}


class Base(unittest.TestCase):
    def setUp(self):
        self.sub = FakeSub()
        self.spent = []
        wallet = types.ModuleType('credits_wallet')
        wallet._skip = lambda uid, action: False
        wallet._get_subscription = lambda uid, for_update=False: self.sub

        def spend(uid, amount, reason, ref=None, allow_partial=False):
            charged = min(amount, self.sub.forge_credits)
            self.sub.forge_credits -= charged
            self.spent.append((amount, reason))
            return {'ok': True, 'charged': charged, 'balance': self.sub.forge_credits, 'skipped': False}
        wallet.spend_credits = spend
        sys.modules['credits_wallet'] = wallet

        self._orig = (model_catalog.is_model_available, model_catalog.get_effective_default_id)
        model_catalog.is_model_available = lambda mid: True
        model_catalog.get_effective_default_id = lambda: 'groq-gpt-oss-120b'

        self.engine = FakeEngine([FakeResp()])
        handlers = types.ModuleType('handlers')
        handlers.get_chat_engine = lambda: self.engine
        sys.modules['handlers'] = handlers

        api_chat._RPM.clear()
        api_chat._FLIGHT_USER.clear()
        api_chat._FLIGHT_TOTAL[0] = 0
        for k in ('API_CHAT_LIMITS_JSON', 'API_CHAT_BLOCKED_MODELS'):
            os.environ.pop(k, None)

    def tearDown(self):
        model_catalog.is_model_available, model_catalog.get_effective_default_id = self._orig
        sys.modules.pop('credits_wallet', None)
        sys.modules.pop('handlers', None)

    def ask(self, model, text='Hi', **kw):
        return api_chat.chat(1, messages=[{'role': 'user', 'content': text}], model_id=model, **kw)


class TestLimits(unittest.TestCase):
    def test_every_model_worst_case_is_under_cap(self):
        for m in model_catalog.MODEL_CATALOG:
            if m['id'] in api_chat.blocked_models():
                continue
            lim = api_chat.limits_for(m)
            cost = api_chat.worst_case_cost(m, lim['max_input_tokens'], lim['max_output_tokens'])
            self.assertLessEqual(cost, COST_CAP, f"{m['id']} pire cas {cost:.4f} € > {COST_CAP} €")

    def test_limits_respect_context_window(self):
        for m in model_catalog.MODEL_CATALOG:
            lim = api_chat.limits_for(m)
            self.assertLessEqual(lim['max_input_tokens'] + lim['max_output_tokens'], int(m['context_window']), m['id'])
            self.assertGreaterEqual(lim['max_output_tokens'], api_chat.MIN_OUTPUT_TOKENS)

    def test_small_model_has_small_limits(self):
        lim = api_chat.limits_for(model_catalog.get_model_by_id('indpnsai'))
        self.assertLessEqual(lim['max_input_tokens'], 2000)
        self.assertLessEqual(lim['max_output_tokens'], 1024)

    def test_expensive_models_are_stricter_than_cheap_ones(self):
        opus = api_chat.limits_for(model_catalog.get_model_by_id('claude-opus-4.1'))
        mini = api_chat.limits_for(model_catalog.get_model_by_id('gpt-4o-mini'))
        self.assertLess(opus['rpm'], mini['rpm'])
        self.assertLess(opus['daily'], mini['daily'])

    def test_env_override(self):
        os.environ['API_CHAT_LIMITS_JSON'] = '{"gpt-4o": {"rpm": 2, "daily": 7}}'
        try:
            lim = api_chat.limits_for(model_catalog.get_model_by_id('gpt-4o'))
            self.assertEqual((lim['rpm'], lim['daily']), (2, 7))
        finally:
            os.environ.pop('API_CHAT_LIMITS_JSON')

    def test_o1_is_blocked_by_default(self):
        self.assertIn('o1-preview', api_chat.blocked_models())
        self.assertFalse(api_chat.public_limits(model_catalog.get_model_by_id('o1-preview'))['chat_enabled'])


class TestHelpers(unittest.TestCase):
    def test_fit_output_reduces_when_credits_are_low(self):
        gpt4o = model_catalog.get_model_by_id('gpt-4o')
        full, why = api_chat.fit_output_to_budget(gpt4o, 8000, 2048, 1000, COST_CAP)
        self.assertEqual((full, why), (2048, None))
        out, why = api_chat.fit_output_to_budget(gpt4o, 8000, 2048, 1, COST_CAP)
        self.assertTrue(0 < out < 2048)                           # 1 crédit : la sortie est RÉDUITE pour rester payée
        self.assertEqual(why, 'credits')
        out, why = api_chat.fit_output_to_budget(gpt4o, 8000, 2048, 0, COST_CAP)
        self.assertEqual((out, why), (0, 'credits'))              # 0 crédit : refus

    def test_fit_output_never_exceeds_credits(self):
        m = model_catalog.get_model_by_id('claude-sonnet-4.5')
        for credits in (1, 2, 3, 5, 8, 20):
            out, _ = api_chat.fit_output_to_budget(m, 3000, 2048, credits, COST_CAP)
            if out:
                cost = api_chat.worst_case_cost(m, 3000, out)
                self.assertLessEqual(ai_cost.credits_for_cost(cost), credits)

    def test_free_model_not_reduced(self):
        m = model_catalog.get_model_by_id('groq-gpt-oss-120b')
        self.assertEqual(api_chat.fit_output_to_budget(m, 5000, 2048, 0, COST_CAP), (2048, None))

    def test_clean_messages(self):
        system, convo = api_chat.clean_messages([{'role': 'system', 'content': 'Be brief'}, {'role': 'user', 'content': 'Hi'}])
        self.assertEqual((system, len(convo)), ('Be brief', 1))
        for bad in ([], 'x', [{'role': 'user', 'content': ''}], [{'role': 'bot', 'content': 'x'}],
                    [{'role': 'assistant', 'content': 'x'}], [{'role': 'user', 'content': 'x'}] * 41):
            with self.assertRaises(ValueError):
                api_chat.clean_messages(bad)

    def test_validate_params(self):
        for bad in ((0, None), (-5, None), ('10', None), (True, None), (None, 3), (None, -1), (None, 'hot')):
            with self.assertRaises(ValueError):
                api_chat.validate_params(*bad)
        self.assertEqual(api_chat.validate_params(100, 0.5), (100, 0.5))

    def test_fit_history_keeps_newest_and_starts_with_user(self):
        hist = [{'role': 'user', 'content': 'a' * 300}, {'role': 'assistant', 'content': 'b' * 300},
                {'role': 'user', 'content': 'c' * 300}, {'role': 'assistant', 'content': 'd' * 300}]
        kept = api_chat.fit_history(hist, 220)         # place pour ~2 messages
        self.assertEqual([m['content'][0] for m in kept], [] if not kept else ['c', 'd'])
        self.assertTrue(not kept or kept[0]['role'] == 'user')

    def test_rpm_limit(self):
        api_chat._RPM.clear()
        self.assertTrue(api_chat.rpm_hit(1, 'm', 2)[0])
        self.assertTrue(api_chat.rpm_hit(1, 'm', 2)[0])
        ok, retry = api_chat.rpm_hit(1, 'm', 2)
        self.assertFalse(ok)
        self.assertGreaterEqual(retry, 1)
        self.assertTrue(api_chat.rpm_hit(2, 'm', 2)[0])           # un autre utilisateur n'est pas touché

    def test_concurrency_slots(self):
        api_chat._FLIGHT_USER.clear(); api_chat._FLIGHT_TOTAL[0] = 0
        self.assertTrue(api_chat.acquire_slot(1)[0])
        self.assertTrue(api_chat.acquire_slot(1)[0])
        self.assertEqual(api_chat.acquire_slot(1), (False, 'user'))
        api_chat.release_slot(1)
        self.assertTrue(api_chat.acquire_slot(1)[0])
        api_chat._FLIGHT_USER.clear(); api_chat._FLIGHT_TOTAL[0] = 0


class TestChat(Base):
    def test_free_model_charges_nothing(self):
        out = self.ask('groq-gpt-oss-120b')
        self.assertEqual(out['content'], 'Hello!')
        self.assertEqual(out['billing']['credits_charged'], 0)
        self.assertEqual(self.spent, [])

    def test_paid_model_charges_real_cost_with_margin(self):
        self.sub.forge_credits = 10
        out = self.ask('gpt-4o-mini')
        self.assertGreaterEqual(out['billing']['credits_charged'], 1)
        self.assertEqual(self.spent[0][1], 'api_chat')
        self.assertEqual(out['billing']['credits_remaining'], 10 - out['billing']['credits_charged'])
        self.assertEqual(out['usage']['total_tokens'], 1500)

    def test_expensive_answer_costs_more_credits(self):
        self.sub.forge_credits = 100
        self.engine = FakeEngine([FakeResp(usage={'prompt_tokens': 5000, 'completion_tokens': 1000})])
        out = self.ask('claude-opus-4.1')
        # coût réel ≈ 0,138 € → ×4 / 0,10 € = 6 crédits (> minimum du modèle)
        self.assertEqual(out['billing']['credits_charged'], ai_cost.credits_for_cost(5000 / 1e6 * 13.8 + 1000 / 1e6 * 69.0))

    def test_no_credits_no_paid_call(self):
        self.sub.forge_credits = 0
        with self.assertRaises(api_chat.ChatLimitError) as cm:
            self.ask('gpt-4o')
        self.assertEqual((cm.exception.status, cm.exception.code), (402, 'INSUFFICIENT_CREDITS'))
        self.assertEqual(self.engine.http_client.calls, [])       # le fournisseur n'a PAS été appelé

    def test_free_account_can_still_use_free_models(self):
        self.sub = FakeSub(credits=0, plan='free_tier')
        self.assertEqual(self.ask('groq-gpt-oss-20b')['billing']['credits_charged'], 0)

    def test_inactive_subscription_blocks_paid_models(self):
        self.sub = FakeSub(credits=50, plan='pro_web', good=False)
        with self.assertRaises(api_chat.ChatLimitError) as cm:
            self.ask('gpt-4o')
        self.assertEqual(cm.exception.code, 'SUBSCRIPTION_INACTIVE')

    def test_blocked_and_unknown_models(self):
        with self.assertRaises(api_chat.ChatLimitError) as cm:
            self.ask('o1-preview')
        self.assertEqual((cm.exception.status, cm.exception.code), (403, 'MODEL_NOT_ALLOWED'))
        with self.assertRaises(api_chat.ChatLimitError) as cm:
            self.ask('does-not-exist')
        self.assertEqual(cm.exception.code, 'UNKNOWN_MODEL')

    def test_input_too_large_for_small_model(self):
        with self.assertRaises(api_chat.ChatLimitError) as cm:
            self.ask('indpnsai', text='x' * 20000)
        self.assertEqual((cm.exception.status, cm.exception.code), (413, 'INPUT_TOO_LARGE'))
        self.assertEqual(self.engine.http_client.calls, [])

    def test_max_tokens_capped_per_model(self):
        out = self.ask('groq-gpt-oss-120b', max_tokens=100000)
        self.assertLessEqual(out['limits']['max_output_tokens'], 2048)
        self.assertEqual(out['limits']['requested_max_tokens'], 100000)
        self.assertLessEqual(self.engine.http_client.calls[0]['max_completion_tokens'], 2048)

    def test_output_reduced_when_credits_are_short(self):
        self.sub.forge_credits = 2
        out = self.ask('claude-sonnet-4.5', text='y' * 30000, max_tokens=2048)
        self.assertIn('output_reduced_by', out['limits'])
        self.assertLess(out['limits']['max_output_tokens'], 2048)

    def test_provider_failure_is_not_charged(self):
        self.engine = FakeEngine([FakeResp(500)])
        with self.assertRaises(api_chat.ChatLimitError) as cm:
            self.ask('gpt-4o-mini')
        self.assertEqual((cm.exception.status, cm.exception.code), (502, 'PROVIDER_ERROR'))
        self.assertEqual(self.spent, [])
        self.assertEqual(api_chat._FLIGHT_TOTAL[0], 0)           # l'emplacement simultané est bien libéré

    def test_fallback_never_goes_to_a_pricier_model(self):
        requested = model_catalog.get_model_by_id('gpt-4o-mini')
        engine = FakeEngine([], chain=[{'id': 'gpt-4o'}, {'id': 'claude-opus-4.1'}, {'id': 'groq-gpt-oss-120b'}])
        ids = [m['id'] for m in api_chat._candidates(engine, requested, 1000, 500, set())]
        self.assertEqual(ids[0], 'gpt-4o-mini')
        self.assertNotIn('gpt-4o', ids)
        self.assertNotIn('claude-opus-4.1', ids)
        self.assertIn('groq-gpt-oss-120b', ids)                   # un modèle gratuit reste un repli valable

    def test_fallback_to_free_model_charges_nothing(self):
        self.engine = FakeEngine([FakeResp(429), FakeResp(200, 'Fallback answer')], chain=[{'id': 'groq-gpt-oss-120b'}])
        out = self.ask('gpt-4o-mini')
        self.assertEqual((out['model'], out['requested_model']), ('groq-gpt-oss-120b', 'gpt-4o-mini'))
        self.assertEqual(out['billing']['credits_charged'], 0)

    def test_model_rate_limit_applies(self):
        os.environ['API_CHAT_LIMITS_JSON'] = '{"groq-gpt-oss-120b": {"rpm": 1}}'
        try:
            self.engine = FakeEngine([FakeResp(), FakeResp()])
            self.ask('groq-gpt-oss-120b')
            with self.assertRaises(api_chat.ChatLimitError) as cm:
                self.ask('groq-gpt-oss-120b')
            self.assertEqual((cm.exception.status, cm.exception.code), (429, 'MODEL_RATE_LIMITED'))
            self.assertGreaterEqual(cm.exception.retry_after, 1)
        finally:
            os.environ.pop('API_CHAT_LIMITS_JSON')

    def test_persist_called_after_success_only(self):
        saved = []
        self.ask('groq-gpt-oss-120b', persist=lambda u, a: saved.append((u, a)))
        self.assertEqual(saved, [('Hi', 'Hello!')])
        self.engine = FakeEngine([FakeResp(500)])
        with self.assertRaises(api_chat.ChatLimitError):
            self.ask('groq-gpt-oss-120b', persist=lambda u, a: saved.append((u, a)))
        self.assertEqual(len(saved), 1)


if __name__ == '__main__':
    unittest.main()

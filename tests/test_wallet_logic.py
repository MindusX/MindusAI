"""
Tests de LOGIQUE du portefeuille de crédits et du suivi du coût IA.

Lancer :  python -m unittest tests.test_wallet_logic -v      (depuis la racine du projet)

Ces tests utilisent une FAUSSE base en mémoire (aucune base PostgreSQL, aucun réseau, aucun SQLAlchemy requis).
Ils vérifient les règles : pas de double crédit, plafond de cumul, jamais de solde négatif, règle des 4×,
cohérence des prix. Ils NE remplacent PAS un test réel sur une base PostgreSQL (voir PLAN_EXECUTION.md).
"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ---------------------------------------------------------------- fausse base
class _IntegrityError(Exception):
    pass


class _Query:
    def __init__(self, store, **flt):
        self.store, self.flt = store, flt

    def filter_by(self, **kw):
        return _Query(self.store, **kw)

    def with_for_update(self):
        return self

    def first(self):
        for o in self.store:
            if all(getattr(o, k, None) == v for k, v in self.flt.items()):
                return o
        return None


class _Store(list):
    pass


SUBS, LEDGER, PENDING = _Store(), _Store(), []


class Subscription:
    query = _Query(SUBS)

    def __init__(self, user_id, credits=0, plan='free_tier'):
        self.user_id, self.forge_credits, self.plan_type, self.updated_at = user_id, credits, plan, None

    def is_in_good_standing(self):
        return True


class CreditLedger:
    query = _Query(LEDGER)

    def __init__(self, **kw):
        self.__dict__.update(kw)


class _Session:
    def add(self, o):
        PENDING.append(o)

    def commit(self):
        for o in list(PENDING):
            k = getattr(o, 'idem_key', None)
            if k and any(getattr(r, 'idem_key', None) == k for r in LEDGER):
                PENDING.clear()
                raise _IntegrityError('duplicate idem_key')
        LEDGER.extend(PENDING)
        PENDING.clear()

    def rollback(self):
        PENDING.clear()


def _install_fakes():
    models = types.ModuleType('models')
    models.db = types.SimpleNamespace(session=_Session())
    models.Subscription = Subscription
    mw = types.ModuleType('models_wallet')
    mw.CreditLedger = CreditLedger
    ph = types.ModuleType('payments_handlers')
    ph.should_skip_quota_consumption = lambda uid, system='forge': False
    ph.is_super_admin = lambda uid: False

    def _ensure(uid):
        if not Subscription.query.filter_by(user_id=uid).first():
            SUBS.append(Subscription(uid, 12))
    ph._ensure_subscription_exists = _ensure
    sa, sae = types.ModuleType('sqlalchemy'), types.ModuleType('sqlalchemy.exc')
    sae.IntegrityError = _IntegrityError
    sa.exc = sae
    sys.modules.update({'models': models, 'models_wallet': mw, 'payments_handlers': ph,
                        'sqlalchemy': sa, 'sqlalchemy.exc': sae})


_install_fakes()
import ai_cost            # noqa: E402
import credits_wallet as cw  # noqa: E402


def _fresh(uid=1, credits=0):
    SUBS.clear(); LEDGER.clear(); PENDING.clear()
    SUBS.append(Subscription(uid, credits))


# ---------------------------------------------------------------- tests
class GrantTests(unittest.TestCase):
    def test_grant_adds_and_logs(self):
        _fresh(1, 0)
        r = cw.grant_credits(1, 40, 'stripe_pack', idem_key='pack:pi_1')
        self.assertTrue(r['ok']); self.assertEqual(r['granted'], 40)
        self.assertEqual(cw.get_balance(1), 40)
        self.assertEqual(len(LEDGER), 1)

    def test_same_payment_never_credited_twice(self):
        """Stripe envoie plusieurs événements pour un même achat : un seul doit créditer."""
        _fresh(1, 0)
        cw.grant_credits(1, 200, 'stripe_pack', idem_key='pack:pi_X')
        r2 = cw.grant_credits(1, 200, 'stripe_pack', idem_key='pack:pi_X')
        self.assertTrue(r2['duplicate'])
        self.assertEqual(cw.get_balance(1), 200)

    def test_plan_renewal_once_per_invoice(self):
        _fresh(1, 0)
        cw.grant_plan_credits(1, 'solo_web', 'in_1')
        cw.grant_plan_credits(1, 'solo_web', 'in_1')     # activation + invoice.paid rejoués
        self.assertEqual(cw.get_balance(1), 200)

    def test_plan_credits_are_capped_and_never_reduce_balance(self):
        _fresh(1, 390)
        cw.grant_plan_credits(1, 'solo_web', 'in_2')     # plafond 2 × 200 = 400
        self.assertEqual(cw.get_balance(1), 400)
        _fresh(1, 900)                                   # solde acheté déjà au-dessus du plafond
        cw.grant_plan_credits(1, 'solo_web', 'in_3')
        self.assertEqual(cw.get_balance(1), 900)

    def test_free_tier_gets_no_monthly_grant(self):
        _fresh(1, 5)
        cw.grant_plan_credits(1, 'free_tier', '2026-11')
        self.assertEqual(cw.get_balance(1), 5)


class SpendTests(unittest.TestCase):
    def test_all_or_nothing(self):
        _fresh(1, 3)
        r = cw.spend_credits(1, 5, 'forge_generate')
        self.assertFalse(r['ok']); self.assertEqual(cw.get_balance(1), 3)

    def test_partial_never_goes_negative(self):
        _fresh(1, 3)
        r = cw.spend_credits(1, 10, 'forge_generate', allow_partial=True)
        self.assertEqual(r['charged'], 3); self.assertEqual(cw.get_balance(1), 0)
        r = cw.spend_credits(1, 10, 'forge_generate', allow_partial=True)
        self.assertEqual(r['charged'], 0); self.assertEqual(cw.get_balance(1), 0)

    def test_can_spend_uses_action_minimum(self):
        _fresh(1, 1)
        self.assertFalse(cw.can_spend(1, 'forge_generate'))   # minimum 2
        self.assertTrue(cw.can_spend(1, 'cv_analysis'))       # minimum 1

    def test_spend_for_action_applies_real_cost_rule(self):
        """Un travail qui coûte 0,50 € d'IA doit être facturé au moins 4 × 0,50 € = 2 € → 20 crédits à 0,10 €."""
        _fresh(1, 100)
        ai_cost.begin(1, 'ai_site', ref='job1')
        try:
            ai_cost.current()['cost_eur'] = 0.50
            self.assertTrue(cw.spend_for_action(1, 'ai_site'))
        finally:
            ai_cost.end()
        self.assertEqual(cw.get_balance(1), 80)

    def test_cheap_job_pays_action_minimum(self):
        _fresh(1, 100)
        self.assertTrue(cw.spend_for_action(1, 'ai_site'))
        self.assertEqual(cw.get_balance(1), 100 - cw.action_cost('ai_site'))


class CostTests(unittest.TestCase):
    def test_credits_for_cost(self):
        self.assertEqual(ai_cost.credits_for_cost(0), 0)
        self.assertEqual(ai_cost.credits_for_cost(0.025), 1)    # 0,025 × 4 / 0,10 = 1
        self.assertEqual(ai_cost.credits_for_cost(0.026), 2)

    def test_known_model_price(self):
        cost, free = ai_cost.compute_cost_eur('openai', 'gpt-4o-mini', 1_000_000, 1_000_000)
        self.assertFalse(free); self.assertAlmostEqual(cost, 0.69, places=2)

    def test_unknown_paid_model_uses_prudent_default(self):
        cost, free = ai_cost.compute_cost_eur('whoever', 'mystery-model-x', 1_000_000, 0)
        self.assertFalse(free); self.assertAlmostEqual(cost, 3.0, places=2)

    def test_free_model_costs_nothing(self):
        import model_catalog
        free_models = [m for m in model_catalog.MODEL_CATALOG if m.get('is_free')]
        self.assertTrue(free_models, 'le catalogue doit contenir des modèles gratuits')
        m = free_models[0]
        cost, free = ai_cost.compute_cost_eur(m['provider'], m['provider_model'], 5_000_000, 5_000_000)
        self.assertTrue(free); self.assertEqual(cost, 0.0)

    def test_record_call_accumulates_in_job(self):
        ai_cost.begin(7, 'forge_generate', ref='t1')
        try:
            ai_cost.record_call('openai', 'gpt-4o-mini', prompt_chars=3500, completion_text='x' * 3500)
            ai_cost.record_call('openai', 'gpt-4o-mini', prompt_chars=3500, completion_text='x' * 3500)
            job = ai_cost.current()
            self.assertEqual(job['calls'], 2); self.assertGreater(job['cost_eur'], 0)
        finally:
            ai_cost.end()

    def test_tracked_decorator_always_closes_context(self):
        @ai_cost.tracked('ai_site')
        def boom(job_id, user_id):
            assert ai_cost.current()['user_id'] == 42
            raise RuntimeError('x')
        with self.assertRaises(RuntimeError):
            boom(1, 42)
        self.assertIsNone(ai_cost.current())


class PricingInvariants(unittest.TestCase):
    """Garde-fous : si quelqu'un change un prix et casse la rentabilité, ces tests le disent."""
    PLAN_EUR = {'solo_web': 29, 'pro_web': 79, 'api_dev': 199, 'api_scale': 499}

    def test_floor_price_not_above_cheapest_plan_credit(self):
        cheapest = min(self.PLAN_EUR[p] / cw.PLAN_CREDITS[p] for p in self.PLAN_EUR)
        self.assertLessEqual(ai_cost.credit_floor_price_eur(), cheapest + 1e-9,
                             'AI_CREDIT_FLOOR_PRICE_EUR doit être ≤ au prix du crédit le moins cher vendu')

    def test_subscription_beats_every_pack(self):
        """Chaque abonnement doit donner le crédit moins cher que le MEILLEUR pack, sinon plus personne ne s'abonne."""
        best_pack = min(p['price_cents'] / 100 / p['credits'] for p in cw.PACKS.values())
        for plan, eur in self.PLAN_EUR.items():
            self.assertLessEqual(eur / cw.PLAN_CREDITS[plan], best_pack, plan)

    def test_bigger_pack_is_cheaper_per_credit(self):
        per = [p['price_cents'] / p['credits'] for p in sorted(cw.PACKS.values(), key=lambda x: x['credits'])]
        self.assertEqual(per, sorted(per, reverse=True))

    def test_every_plan_has_finite_credits(self):
        for plan, c in cw.PLAN_CREDITS.items():
            self.assertGreaterEqual(c, 0)   # plus aucun « -1 = illimité »



class ChatGuardTests(unittest.TestCase):
    def _models(self):
        import model_catalog
        free = next(m for m in model_catalog.MODEL_CATALOG if m.get('is_free'))
        paid = next(m for m in model_catalog.MODEL_CATALOG if not m.get('is_free'))
        return free, paid

    def test_free_model_chat_needs_no_credit(self):
        _fresh(1, 0)
        free, _ = self._models()
        ok, _msg = cw.chat_guard(1, free['id'])
        self.assertTrue(ok)

    def test_paid_model_without_credit_is_refused(self):
        _fresh(1, 0)
        _, paid = self._models()
        ok, msg = cw.chat_guard(1, paid['id'])
        self.assertFalse(ok); self.assertIn('credit', msg.lower())

    def test_paid_model_with_credit_is_allowed(self):
        _fresh(1, 5)
        _, paid = self._models()
        self.assertTrue(cw.chat_guard(1, paid['id'])[0])

    def test_chat_cost_is_billed_by_real_cost(self):
        """Un message qui a coûté 0,10 € d'IA payante doit être facturé 4 crédits (0,10 × 4 / 0,10)."""
        _fresh(1, 50)
        ai_cost.begin(1, 'chat', ref='conv1')
        try:
            ai_cost.current()['cost_eur'] = 0.10
            n = ai_cost.credits_for_cost(ai_cost.job_cost_eur())
        finally:
            ai_cost.end()
        self.assertEqual(n, 4)
        cw.spend_credits(1, n, 'chat', allow_partial=True)
        self.assertEqual(cw.get_balance(1), 46)


class AttachmentTests(unittest.TestCase):
    """Envoi de fichiers à l'IA, avec ou sans texte."""
    @classmethod
    def setUpClass(cls):
        import agent_engine
        cls.ae = agent_engine

    def _ing(self, **files):
        return self.ae.ingest_many(list(files.items()))

    def test_text_file_is_readable(self):
        self.assertTrue(self.ae.has_readable_content(self._ing(**{'note.txt': b'hello'})))

    def test_code_file_is_readable(self):
        self.assertTrue(self.ae.has_readable_content(self._ing(**{'app.py': b'print(1)\n'})))

    def test_image_only_is_not_readable(self):
        atts = self._ing(**{'photo.png': b'\x89PNG\r\n\x1a\n' + b'\x00' * 40})
        self.assertFalse(self.ae.has_readable_content(atts))

    def test_empty_and_whitespace_files_are_not_readable(self):
        self.assertFalse(self.ae.has_readable_content(self._ing(**{'a.txt': b''})))
        self.assertFalse(self.ae.has_readable_content(self._ing(**{'b.txt': b'  \n \n'})))

    def test_binary_is_not_readable(self):
        self.assertFalse(self.ae.has_readable_content(self._ing(**{'x.bin': b'\x00\x01\xff' * 50})))

    def test_mixed_files_are_readable_if_one_is_readable(self):
        atts = self._ing(**{'photo.png': b'\x89PNG\r\n\x1a\n' + b'\x00' * 40, 'readme.txt': b'texte'})
        self.assertTrue(self.ae.has_readable_content(atts))

    def test_zip_with_text_files_is_readable(self):
        import io, zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('index.html', '<h1>x</h1>')
        self.assertTrue(self.ae.has_readable_content(self._ing(**{'site.zip': buf.getvalue()})))

    def test_unreadable_file_tells_model_not_to_invent(self):
        ctx = self.ae.attachments_to_context(self._ing(**{'photo.png': b'\x89PNG\r\n\x1a\n' + b'\x00' * 40}))
        self.assertIn('NE vois PAS', ctx)

    def test_messages_exist_in_every_language(self):
        for lang in ('fr', 'en', 'es'):
            self.assertNotEqual(self.ae.tr(lang, 'nothing_readable'), 'nothing_readable')
            self.assertNotEqual(self.ae.tr(lang, 'default_prompt'), 'default_prompt')

if __name__ == '__main__':
    unittest.main()

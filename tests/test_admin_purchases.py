"""
Tests de la logique d'agrégation de l'onglet « Purchases » (admin_purchases.py) — données simulées, aucune base.
Lancer :  python -m unittest tests.test_admin_purchases -v
Les requêtes SQL elles-mêmes (collect) se vérifient sur la vraie base : ouvrir l'onglet Purchases de l'admin.
"""
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import admin_purchases as ap  # noqa: E402


def entry(i, amount, cur, user, source='tranzak', kind='credit_pack', days_ago=1, estimated=False):
    return {'id': i, 'source': source, 'kind': kind, 'item': 'x', 'user_id': user, 'user_name': f'U{user}',
            'user_email': f'u{user}@x.com', 'amount': amount, 'currency': cur, 'credits': 10, 'method': 'card',
            'reference': 'r' + str(i), 'status': 'paid', 'estimated': estimated,
            'date': datetime.utcnow() - timedelta(days=days_ago)}


class TestSummary(unittest.TestCase):
    def setUp(self):
        self._collect, self._ai = ap.collect, ap.ai_economics
        for k in ('ADMIN_EUR_USD_RATE', 'ADMIN_HTG_PER_USD'):
            os.environ.pop(k, None)
        self.rows = [
            entry(1, 10.0, 'USD', 1),
            entry(2, 100.0, 'EUR', 2, source='stripe', kind='subscription', estimated=True),
            entry(3, 1310.0, 'HTG', 1),
            entry(4, 20.0, 'USD', 3, days_ago=60),
        ]
        ap.collect = lambda **kw: list(self.rows)
        ap.ai_economics = lambda days, revenue_usd_period=0.0: {'revenue_seen': revenue_usd_period}

    def tearDown(self):
        ap.collect, ap.ai_economics = self._collect, self._ai

    def test_currency_conversion(self):
        self.assertEqual(ap.to_usd(10, 'USD'), 10)
        self.assertAlmostEqual(ap.to_usd(100, 'EUR'), 108.0)
        self.assertAlmostEqual(ap.to_usd(1310, 'HTG'), 10.0)
        self.assertEqual(ap.to_usd(5, None), 5)

    def test_totals_and_breakdowns(self):
        s = ap.summary()
        self.assertEqual(s['purchases_count'], 4)
        self.assertEqual(s['buyers_count'], 3)
        self.assertAlmostEqual(s['total_usd_approx'], 10 + 108 + 10 + 20)
        self.assertAlmostEqual(s['estimated_part_usd'], 108.0)           # la part « prix catalogue » est isolée
        cur = {c['currency']: c['amount'] for c in s['by_currency']}
        self.assertEqual(cur, {'USD': 30.0, 'EUR': 100.0, 'HTG': 1310.0})  # jamais de somme de devises différentes
        self.assertEqual(s['by_source'][0]['source'], 'stripe')

    def test_last_30_days_excludes_old_sales(self):
        s = ap.summary()
        self.assertAlmostEqual(s['last_30_days_usd_approx'], 10 + 108 + 10)

    def test_top_buyers_sorted(self):
        top = ap.summary()['top_buyers']
        self.assertEqual(top[0]['user_id'], 2)                            # 108 $ > 20 $ (user 1) > 20 $ (user 3)
        self.assertEqual([b['purchases'] for b in top if b['user_id'] == 1], [2])

    def test_ai_block_receives_period_revenue(self):
        s = ap.summary(days=30)
        self.assertAlmostEqual(s['ai']['revenue_seen'], 10 + 108 + 10)

    def test_rates_are_configurable(self):
        os.environ['ADMIN_EUR_USD_RATE'] = '2'
        try:
            self.assertEqual(ap.to_usd(10, 'EUR'), 20)
        finally:
            os.environ.pop('ADMIN_EUR_USD_RATE')


if __name__ == '__main__':
    unittest.main()

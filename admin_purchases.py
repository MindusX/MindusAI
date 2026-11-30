"""
admin_purchases.py — Données de l'onglet « Purchases » du dashboard admin :
tous les ACHATS des utilisateurs, l'argent encaissé en tout, et la rentabilité de l'IA.

Sources d'argent réellement encaissé
------------------------------------
  1. Tranzak  : table tranzak_payments, statut « paid » (abonnements ET packs de crédits ; USD en général).
  2. Stripe   : packs de crédits, table credit_packs (montant payé exact, EUR).
  3. Stripe   : abonnements. Il n'y a pas de table de factures : chaque facture payée a donné des crédits de plan
                (credit_ledger, raison plan_activation / plan_renewal) → montant = prix du plan (PLAN_AMOUNTS).
                Ces lignes sont marquées « estimated » (prix catalogue, pas le montant Stripe exact).
                Les paiements Tranzak d'abonnement, qui laissent aussi une ligne au journal, sont exclus ici
                (clé « plan:<user>:<plan>:MF-… ») pour ne JAMAIS compter deux fois la même vente.
  Ne comptent PAS : codes VIP, licences, crédits offerts par un admin, crédits d'inscription.

Réglages (variables d'environnement, facultatives)
--------------------------------------------------
  ADMIN_EUR_USD_RATE   1.08   pour additionner EUR et USD dans « total approximatif en USD »
  ADMIN_HTG_PER_USD    131    idem pour les gourdes (HTG)
  ADMIN_PURCHASES_MAX  20000  lignes lues au maximum par source
"""
import logging
import os
from collections import defaultdict
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

STRIPE_PLAN_REASONS = ('plan_activation', 'plan_renewal')


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


def _row_cap():
    return max(100, int(_env_float('ADMIN_PURCHASES_MAX', 20000)))


def to_usd(amount, currency):
    """Conversion APPROXIMATIVE vers l'USD (taux réglables). Devise inconnue → comptée telle quelle en USD."""
    cur = (currency or 'USD').upper()
    amount = float(amount or 0)
    if cur == 'USD':
        return amount
    if cur == 'EUR':
        return amount * _env_float('ADMIN_EUR_USD_RATE', 1.08)
    if cur == 'HTG':
        return amount / max(1.0, _env_float('ADMIN_HTG_PER_USD', 131.0))
    return amount


def _iso(dt):
    return (dt.isoformat() + 'Z') if dt else None


def _who(user):
    if not user:
        return None, None
    return (user.name or user.username or 'User'), (user.custom_email or user.email or None)


def collect(days=None, source='all', kind='all', search=''):
    """
    Liste fusionnée des achats (plus récents d'abord) :
    [{id, source, kind, item, user_id, user_name, user_email, amount, currency, credits, method, reference,
      status, estimated, date}]
    `days` : fenêtre en jours (None = tout) · source : all|tranzak|stripe · kind : all|subscription|credit_pack.
    """
    from models import db, User, TranzakPayment, CreditPack
    from models_wallet import CreditLedger
    from payments_handlers import PLAN_AMOUNTS, PLAN_NAMES, PACKS_CATALOG
    from sqlalchemy import func, or_

    since = (datetime.utcnow() - timedelta(days=int(days))) if days else None
    cap = _row_cap()
    out = []

    # ---- 1. Tranzak ----
    if source in ('all', 'tranzak'):
        when = func.coalesce(TranzakPayment.paid_at, TranzakPayment.created_at)
        q = (db.session.query(TranzakPayment, User).outerjoin(User, User.id == TranzakPayment.user_id)
             .filter(TranzakPayment.status == 'paid'))
        if since:
            q = q.filter(when >= since)
        for p, u in q.order_by(when.desc()).limit(cap).all():
            is_pack = str(p.plan_type or '').startswith('pack:')
            key = (p.plan_type or '')[5:] if is_pack else (p.plan_type or '')
            item = (PACKS_CATALOG.get(key, {}).get('name') if is_pack else PLAN_NAMES.get(key)) or key or '—'
            credits = (PACKS_CATALOG.get(key, {}).get('credits') if is_pack else None)
            name, email = _who(u)
            out.append({
                'id': f'tz-{p.id}', 'source': 'tranzak', 'kind': 'credit_pack' if is_pack else 'subscription',
                'item': item, 'user_id': p.user_id, 'user_name': name, 'user_email': email,
                'amount': float(p.amount if p.amount is not None else p.requested_amount or 0),
                'currency': (p.currency or p.requested_currency or 'USD').upper(),
                'credits': credits, 'method': p.payment_method, 'reference': p.reference,
                'status': 'paid', 'estimated': False, 'date': p.paid_at or p.created_at,
            })

    if source in ('all', 'stripe'):
        # ---- 2. Stripe : packs de crédits ----
        if kind in ('all', 'credit_pack'):
            q = db.session.query(CreditPack, User).outerjoin(User, User.id == CreditPack.user_id).filter(CreditPack.amount_paid_cents > 0)
            if since:
                q = q.filter(CreditPack.created_at >= since)
            for c, u in q.order_by(CreditPack.created_at.desc()).limit(cap).all():
                name, email = _who(u)
                out.append({
                    'id': f'cp-{c.id}', 'source': 'stripe', 'kind': 'credit_pack',
                    'item': (PACKS_CATALOG.get(c.pack_type, {}).get('name') or c.pack_type),
                    'user_id': c.user_id, 'user_name': name, 'user_email': email,
                    'amount': round((c.amount_paid_cents or 0) / 100.0, 2), 'currency': (c.currency or 'EUR').upper(),
                    'credits': c.credits_added, 'method': 'card', 'reference': c.stripe_payment_intent_id,
                    'status': 'paid', 'estimated': False, 'date': c.created_at,
                })
        # ---- 3. Stripe : abonnements (prix du plan × factures payées) ----
        if kind in ('all', 'subscription'):
            q = (db.session.query(CreditLedger, User).outerjoin(User, User.id == CreditLedger.user_id)
                 .filter(CreditLedger.kind == 'grant', CreditLedger.reason.in_(STRIPE_PLAN_REASONS),
                         or_(CreditLedger.idem_key.is_(None), ~CreditLedger.idem_key.like('plan:%:MF-%'))))
            if since:
                q = q.filter(CreditLedger.created_at >= since)
            for r, u in q.order_by(CreditLedger.created_at.desc()).limit(cap).all():
                price_cents = PLAN_AMOUNTS.get(r.ref or '', 0)
                if not price_cents:                          # plans VIP (0 €) ou plan inconnu : pas une vente
                    continue
                name, email = _who(u)
                out.append({
                    'id': f'sl-{r.id}', 'source': 'stripe', 'kind': 'subscription',
                    'item': PLAN_NAMES.get(r.ref, r.ref), 'user_id': r.user_id, 'user_name': name, 'user_email': email,
                    'amount': round(price_cents / 100.0, 2), 'currency': 'EUR', 'credits': r.delta,
                    'method': 'card', 'reference': r.idem_key, 'status': 'paid', 'estimated': True, 'date': r.created_at,
                })

    if kind != 'all':
        out = [e for e in out if e['kind'] == kind]
    term = (search or '').strip().lower()
    if term:
        out = [e for e in out if term in ' '.join(str(e.get(k) or '') for k in
                                                   ('user_name', 'user_email', 'item', 'reference', 'method')).lower()]
    out.sort(key=lambda e: e['date'] or datetime.min, reverse=True)
    return out


def serialize(e):
    d = dict(e)
    d['date'] = _iso(e.get('date'))
    return d


def summary(days=None):
    """Totaux : argent encaissé (par devise, par source, par mois, meilleurs clients) + rentabilité de l'IA."""
    entries = collect(days=days)
    by_currency, by_source, by_kind = defaultdict(float), defaultdict(float), defaultdict(float)
    by_month, buyers = defaultdict(float), {}
    total_usd = estimated_usd = 0.0
    for e in entries:
        amt, cur = e['amount'], e['currency']
        usd = to_usd(amt, cur)
        total_usd += usd
        if e['estimated']:
            estimated_usd += usd
        by_currency[cur] += amt
        by_source[e['source']] += usd
        by_kind[e['kind']] += usd
        if e['date']:
            by_month[e['date'].strftime('%Y-%m')] += usd
        b = buyers.setdefault(e['user_id'], {'user_id': e['user_id'], 'name': e['user_name'], 'email': e['user_email'],
                                              'purchases': 0, 'total_usd': 0.0})
        b['purchases'] += 1
        b['total_usd'] += usd
    top = sorted(buyers.values(), key=lambda b: b['total_usd'], reverse=True)[:10]
    for b in top:
        b['total_usd'] = round(b['total_usd'], 2)

    now = datetime.utcnow()
    today = sum(to_usd(e['amount'], e['currency']) for e in entries if e['date'] and e['date'] >= now.replace(hour=0, minute=0, second=0, microsecond=0))
    last30 = sum(to_usd(e['amount'], e['currency']) for e in entries if e['date'] and e['date'] >= now - timedelta(days=30))

    result = {
        'days': days, 'purchases_count': len(entries), 'buyers_count': len(buyers),
        'total_usd_approx': round(total_usd, 2), 'estimated_part_usd': round(estimated_usd, 2),
        'today_usd_approx': round(today, 2), 'last_30_days_usd_approx': round(last30, 2),
        'by_currency': [{'currency': c, 'amount': round(a, 2)} for c, a in sorted(by_currency.items(), key=lambda x: -x[1])],
        'by_source': [{'source': s, 'usd': round(a, 2)} for s, a in sorted(by_source.items(), key=lambda x: -x[1])],
        'by_kind': [{'kind': k, 'usd': round(a, 2)} for k, a in sorted(by_kind.items(), key=lambda x: -x[1])],
        'by_month': [{'month': m, 'usd': round(a, 2)} for m, a in sorted(by_month.items())[-12:]],
        'top_buyers': top,
        'rates': {'eur_usd': _env_float('ADMIN_EUR_USD_RATE', 1.08), 'htg_per_usd': _env_float('ADMIN_HTG_PER_USD', 131.0)},
    }
    result['ai'] = ai_economics(days or 30, revenue_usd_period=_revenue_in_window(entries, days or 30))
    return result


def _revenue_in_window(entries, days):
    since = datetime.utcnow() - timedelta(days=days)
    return sum(to_usd(e['amount'], e['currency']) for e in entries if e['date'] and e['date'] >= since)


def ai_economics(days=30, revenue_usd_period=0.0):
    """Coût réel de l'IA vs argent encaissé, et détail du chat API par modèle (ai_cost_log / credit_ledger)."""
    out = {'days': days, 'ai_cost_eur': 0.0, 'ai_cost_usd_approx': 0.0, 'net_usd_approx': round(revenue_usd_period, 2),
           'api_chat': {'requests': 0, 'cost_eur': 0.0, 'credits_charged': 0, 'revenue_at_floor_price_eur': 0.0,
                        'margin_multiple': None, 'cost_today_eur': 0.0, 'daily_budget_eur': _env_float('API_CHAT_DAILY_BUDGET_EUR', 10.0),
                        'users': 0, 'by_model': []}}
    try:
        from models import db
        from sqlalchemy import text
        import ai_cost
        since = datetime.utcnow() - timedelta(days=int(days))
        midnight = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)

        total_cost = float(db.session.execute(text("SELECT COALESCE(SUM(cost_eur),0) FROM ai_cost_log WHERE created_at >= :s"),
                                              {'s': since}).scalar() or 0.0)
        eur_usd = _env_float('ADMIN_EUR_USD_RATE', 1.08)
        out['ai_cost_eur'] = round(total_cost, 4)
        out['ai_cost_usd_approx'] = round(total_cost * eur_usd, 2)
        out['net_usd_approx'] = round(revenue_usd_period - total_cost * eur_usd, 2)

        rows = db.session.execute(text(
            "SELECT model, COUNT(*), COALESCE(SUM(prompt_tokens),0), COALESCE(SUM(completion_tokens),0), "
            "COALESCE(SUM(cost_eur),0), COUNT(DISTINCT user_id) FROM ai_cost_log "
            "WHERE action = 'api_chat' AND created_at >= :s GROUP BY model ORDER BY 5 DESC"), {'s': since}).fetchall()
        api_cost = sum(float(r[4] or 0) for r in rows)
        credits = int(db.session.execute(text(
            "SELECT COALESCE(SUM(-delta),0) FROM credit_ledger WHERE kind = 'spend' AND reason = 'api_chat' AND created_at >= :s"),
            {'s': since}).scalar() or 0)
        users = int(db.session.execute(text(
            "SELECT COUNT(DISTINCT user_id) FROM ai_cost_log WHERE action = 'api_chat' AND created_at >= :s"), {'s': since}).scalar() or 0)
        today_cost = float(db.session.execute(text(
            "SELECT COALESCE(SUM(cost_eur),0) FROM ai_cost_log WHERE action = 'api_chat' AND created_at >= :t"),
            {'t': midnight}).scalar() or 0.0)
        floor_rev = credits * ai_cost.credit_floor_price_eur()
        out['api_chat'].update({
            'requests': sum(int(r[1] or 0) for r in rows), 'cost_eur': round(api_cost, 4), 'credits_charged': credits,
            'revenue_at_floor_price_eur': round(floor_rev, 2),
            'margin_multiple': round(floor_rev / api_cost, 2) if api_cost > 0 else None,
            'cost_today_eur': round(today_cost, 4), 'users': users,
            'by_model': [{'model': r[0], 'requests': int(r[1] or 0), 'prompt_tokens': int(r[2] or 0),
                          'completion_tokens': int(r[3] or 0), 'cost_eur': round(float(r[4] or 0), 4),
                          'users': int(r[5] or 0)} for r in rows],
        })
    except Exception as e:
        logger.warning(f"admin_purchases.ai_economics: {e}")
        out['error'] = 'AI cost data is unavailable'
    return out

"""
ai_cost.py
==========
Suivi du COÛT RÉEL de l'IA (Phase 1) + garde-fous de dépense (Phase 0) + règle de prix « chaque crédit
rapporte au moins N fois son coût IA » (Phase 3).

Fonctionnement
--------------
1. Un travail (génération Forge, modification, analyse CV…) appelle `begin(user_id, action, ref)` au début
   et `end()` à la fin. Dans ce thread, chaque appel IA passe par `record_call(...)`, qui estime le coût
   en euros, l'ajoute au travail en cours et l'écrit dans la table ai_cost_log.
2. Au moment de débiter, `credits_for_cost(cost_eur)` donne le nombre de crédits MINIMUM pour que le prix
   payé couvre `AI_TARGET_MARGIN_MULT` fois le coût (4 par défaut) au prix de crédit le plus bas vendu.
3. `check_budget(user_id)` refuse de lancer un travail si le plafond de dépense du jour est atteint.

⚠️ TARIFS DES MODÈLES : les valeurs ci-dessous sont des ESTIMATIONS de tarifs publics (€ / million de tokens).
Elles ne remplacent pas ta facture. Vérifie-les chaque mois avec les factures réelles des fournisseurs,
puis corrige-les avec la variable d'environnement AI_PRICE_TABLE_JSON (voir plus bas) sans toucher au code.

Variables d'environnement (toutes facultatives)
-----------------------------------------------
  AI_PRICE_TABLE_JSON         {"gpt-4o": [2.3, 9.2], "mon-modele": [1, 4]}  → [€/M tokens entrée, €/M tokens sortie]
  AI_DEFAULT_PRICE_IN/OUT     tarif des modèles payants inconnus (3.0 / 15.0 — volontairement prudent)
  AI_TARGET_MARGIN_MULT       4     (chaque crédit doit rapporter au moins 4 × son coût IA)
  AI_CREDIT_FLOOR_PRICE_EUR   0.10  (prix de vente du crédit le moins cher : plan Scale)
  AI_DAILY_BUDGET_EUR         25    (plafond global de dépense IA par jour ; 0 = pas de plafond)
  AI_USER_DAILY_BUDGET_EUR    5     (plafond par utilisateur et par jour ; 0 = pas de plafond)
  AI_FREE_DAILY_BUDGET_EUR    0.5   (plafond par jour pour les comptes gratuits)
"""
import json
import logging
import math
import os
import threading
import time
from datetime import datetime

logger = logging.getLogger(__name__)

CHARS_PER_TOKEN = 3.5   # estimation quand le fournisseur ne renvoie pas le nombre de tokens


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


# ------------------------------------------------------------------
# TARIFS (€ par million de tokens : entrée, sortie) — ESTIMATIONS À VÉRIFIER
# La clé est comparée au nom technique du modèle (provider_model) : la plus longue correspondance gagne.
# ------------------------------------------------------------------
_DEFAULT_PRICES = {
    'gpt-4o-mini': (0.14, 0.55),
    'gpt-4.1-mini': (0.37, 1.50),
    'gpt-4.1': (1.85, 7.40),
    'gpt-4o': (2.30, 9.20),
    'o1-preview': (13.8, 55.0),
    'claude-haiku': (0.92, 4.60),
    'claude-sonnet': (2.80, 13.80),
    'claude-opus': (13.8, 69.0),
    'gemini-2.5-flash': (0.28, 2.30),
    'gemini-2.5-pro': (1.15, 9.20),
}


def _price_table() -> dict:
    table = dict(_DEFAULT_PRICES)
    raw = os.environ.get('AI_PRICE_TABLE_JSON', '').strip()
    if raw:
        try:
            for k, v in json.loads(raw).items():
                table[str(k).lower()] = (float(v[0]), float(v[1]))
        except Exception as e:
            logger.warning(f"AI_PRICE_TABLE_JSON illisible, tarifs par défaut utilisés : {e}")
    return table


def _is_free_model(provider: str, provider_model: str) -> bool:
    """Un modèle est gratuit s'il est marqué is_free dans model_catalog (Gemini gratuit, Groq, IndpnsAI…)."""
    try:
        import model_catalog
        for m in model_catalog.MODEL_CATALOG:
            if m.get('provider') == provider and m.get('provider_model') == provider_model:
                return bool(m.get('is_free'))
    except Exception:
        pass
    return False


def estimate_tokens(text_or_len) -> int:
    n = text_or_len if isinstance(text_or_len, (int, float)) else len(str(text_or_len or ''))
    return int(math.ceil(max(0, n) / CHARS_PER_TOKEN))


def compute_cost_eur(provider: str, provider_model: str, prompt_tokens: int, completion_tokens: int) -> tuple:
    """Retourne (coût en €, modèle_gratuit)."""
    if _is_free_model(provider, provider_model):
        return 0.0, True
    key = (provider_model or '').lower()
    table = _price_table()
    best = None
    for k in table:
        if k in key and (best is None or len(k) > len(best)):
            best = k
    if best:
        p_in, p_out = table[best]
    else:
        p_in = _env_float('AI_DEFAULT_PRICE_IN', 3.0)
        p_out = _env_float('AI_DEFAULT_PRICE_OUT', 15.0)
    cost = (prompt_tokens / 1_000_000.0) * p_in + (completion_tokens / 1_000_000.0) * p_out
    return round(cost, 6), False


# ------------------------------------------------------------------
# CONTEXTE DE TRAVAIL (par thread) : qui paie, pour quelle action, combien ça a coûté jusqu'ici
# ------------------------------------------------------------------
_CTX = threading.local()


def begin(user_id, action: str, ref=None) -> None:
    stack = getattr(_CTX, 'stack', None)
    if stack is None:
        stack = _CTX.stack = []
    stack.append({'user_id': user_id, 'action': action or 'unknown', 'ref': str(ref) if ref is not None else None,
                  'cost_eur': 0.0, 'calls': 0, 'prompt_tokens': 0, 'completion_tokens': 0})


def end():
    """Ferme le travail en cours et retourne son résumé (ou None)."""
    stack = getattr(_CTX, 'stack', None)
    if stack:
        return stack.pop()
    return None


def current():
    stack = getattr(_CTX, 'stack', None)
    return stack[-1] if stack else None


def job_cost_eur() -> float:
    job = current()
    return float(job['cost_eur']) if job else 0.0


def reset() -> None:
    """Vide le contexte du thread (appelé à la fin de chaque requête : un thread de serveur ne garde jamais le contexte d'un autre)."""
    _CTX.stack = []


def tracked(action: str, user_param: str = 'user_id', ref_param: str = None):
    """Décorateur : le travail de la fonction est suivi (coût IA) et attribué à son utilisateur, même en cas d'erreur."""
    import functools
    import inspect

    def deco(fn):
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            uid = ref = None
            try:
                bound = sig.bind_partial(*args, **kwargs)
                uid = bound.arguments.get(user_param)
                ref = bound.arguments.get(ref_param) if ref_param else None
            except Exception:
                pass
            begin(uid, action, ref)
            try:
                return fn(*args, **kwargs)
            finally:
                end()
        return wrapper
    return deco


# ------------------------------------------------------------------
# ENREGISTREMENT D'UN APPEL IA
# ------------------------------------------------------------------
def record_call(provider: str, provider_model: str, prompt_chars: int = 0, completion_text: str = '',
                usage: dict = None) -> float:
    """
    Enregistre un appel IA. `usage` = dict renvoyé par le fournisseur (prompt_tokens / completion_tokens) s'il existe,
    sinon les tokens sont estimés à partir des caractères. Ne lève JAMAIS d'exception. Retourne le coût en €.
    """
    try:
        estimated = True
        if usage and (usage.get('prompt_tokens') or usage.get('completion_tokens')):
            p_tok = int(usage.get('prompt_tokens') or 0)
            c_tok = int(usage.get('completion_tokens') or 0)
            estimated = False
        else:
            p_tok = estimate_tokens(prompt_chars)
            c_tok = estimate_tokens(completion_text)
        cost, free = compute_cost_eur(provider, provider_model, p_tok, c_tok)

        job = current()
        if job:
            job['cost_eur'] += cost
            job['calls'] += 1
            job['prompt_tokens'] += p_tok
            job['completion_tokens'] += c_tok

        _write_row(job, provider, provider_model, p_tok, c_tok, cost, free, estimated)
        return cost
    except Exception as e:     # le suivi ne doit jamais casser un travail
        logger.debug(f"record_call ignoré : {e}")
        return 0.0


def _write_row(job, provider, provider_model, p_tok, c_tok, cost, free, estimated) -> None:
    try:
        from flask import has_app_context
        if not has_app_context():
            return
        from models import db
        from models_wallet import AiCostLog
        # Connexion INDÉPENDANTE de db.session : on ne valide jamais la transaction en cours de l'appelant.
        with db.engine.begin() as conn:
            conn.execute(AiCostLog.__table__.insert().values(
                user_id=(job or {}).get('user_id'),
                action=((job or {}).get('action') or 'unattributed')[:40],
                ref=(job or {}).get('ref'),
                provider=(provider or '')[:40],
                model=(provider_model or '')[:120],
                prompt_tokens=p_tok, completion_tokens=c_tok,
                cost_eur=cost, is_free_model=bool(free), estimated=bool(estimated),
                created_at=datetime.utcnow(),
            ))
    except Exception as e:
        logger.debug(f"ai_cost_log non écrit : {e}")


# ------------------------------------------------------------------
# RÈGLE DE PRIX : crédits minimum pour couvrir N × le coût
# ------------------------------------------------------------------
def target_margin_mult() -> float:
    return max(1.0, _env_float('AI_TARGET_MARGIN_MULT', 4.0))


def credit_floor_price_eur() -> float:
    return max(0.001, _env_float('AI_CREDIT_FLOOR_PRICE_EUR', 0.10))


def credits_for_cost(cost_eur: float) -> int:
    """Crédits à facturer pour que (crédits × prix plancher du crédit) ≥ N × coût IA. 0 si le coût est nul."""
    if not cost_eur or cost_eur <= 0:
        return 0
    return int(math.ceil((cost_eur * target_margin_mult()) / credit_floor_price_eur()))


# ------------------------------------------------------------------
# PLAFONDS DE DÉPENSE (Phase 0)
# ------------------------------------------------------------------
_CACHE = {}


def _sum_today(user_id=None) -> float:
    key = ('u', user_id) if user_id is not None else ('g', None)
    now = time.time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < 20:
        return hit[1]
    total = 0.0
    try:
        from flask import has_app_context
        if has_app_context():
            from models import db
            from sqlalchemy import text
            midnight = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
            sql = "SELECT COALESCE(SUM(cost_eur), 0) FROM ai_cost_log WHERE created_at >= :t"
            params = {'t': midnight}
            if user_id is not None:
                sql += " AND user_id = :u"
                params['u'] = user_id
            with db.engine.connect() as conn:
                total = float(conn.execute(text(sql), params).scalar() or 0.0)
    except Exception as e:
        logger.debug(f"_sum_today ignoré : {e}")
    _CACHE[key] = (now, total)
    return total


def check_budget(user_id) -> tuple:
    """
    Retourne (True, '') si l'utilisateur peut lancer un travail IA, sinon (False, message).
    Le Super Admin n'est jamais bloqué. Les erreurs de lecture ne bloquent personne (on ne coupe pas le service
    à cause d'un souci de suivi) : elles sont seulement journalisées.
    """
    try:
        try:
            from payments_handlers import is_super_admin
            if user_id and is_super_admin(user_id):
                return True, ''
        except Exception:
            pass

        global_cap = _env_float('AI_DAILY_BUDGET_EUR', 25.0)
        if global_cap > 0 and _sum_today(None) >= global_cap:
            logger.error(f"🚨 PLAFOND GLOBAL IA atteint ({global_cap} €/jour) — travaux IA suspendus jusqu'à demain")
            return False, "The AI service is temporarily at capacity. Please try again later."

        if user_id:
            is_paid = False
            try:
                from models import Subscription
                sub = Subscription.query.filter_by(user_id=user_id).first()
                is_paid = bool(sub and sub.plan_type and sub.plan_type != 'free_tier')
            except Exception:
                pass
            cap = _env_float('AI_USER_DAILY_BUDGET_EUR', 5.0) if is_paid else _env_float('AI_FREE_DAILY_BUDGET_EUR', 0.5)
            if cap > 0 and _sum_today(user_id) >= cap:
                logger.warning(f"⛔ Plafond quotidien IA atteint pour user {user_id} ({cap} €)")
                return False, "Daily AI usage limit reached for your account. It resets tomorrow."
        return True, ''
    except Exception as e:
        logger.debug(f"check_budget ignoré : {e}")
        return True, ''


# ------------------------------------------------------------------
# RAPPORT (admin) : coût réel par action et marge réelle
# ------------------------------------------------------------------
def cost_report(days: int = 30) -> dict:
    from models import db
    from sqlalchemy import text
    days = max(1, min(int(days or 30), 365))
    since = "NOW() - INTERVAL '%d days'" % days
    out = {'days': days, 'target_margin_mult': target_margin_mult(),
           'credit_floor_price_eur': credit_floor_price_eur(), 'actions': [], 'totals': {}}
    rows = db.session.execute(text(f"""
        SELECT action, COUNT(*) AS calls, COUNT(DISTINCT ref) AS jobs,
               COALESCE(SUM(cost_eur),0) AS cost, COALESCE(SUM(prompt_tokens),0) AS p_tok,
               COALESCE(SUM(completion_tokens),0) AS c_tok,
               COALESCE(SUM(CASE WHEN is_free_model THEN 0 ELSE 1 END),0) AS paid_calls
        FROM ai_cost_log WHERE created_at >= {since} GROUP BY action ORDER BY cost DESC
    """)).fetchall()
    spent = dict(db.session.execute(text(f"""
        SELECT reason, COALESCE(SUM(-delta),0) FROM credit_ledger
        WHERE kind='spend' AND created_at >= {since} GROUP BY reason
    """)).fetchall())
    tot_cost = tot_credits = 0.0
    for r in rows:
        action, calls, jobs, cost, p_tok, c_tok, paid = r
        credits = float(spent.get(action, 0) or 0)
        revenue_floor = credits * credit_floor_price_eur()
        out['actions'].append({
            'action': action, 'calls': int(calls), 'jobs': int(jobs or 0), 'paid_calls': int(paid or 0),
            'cost_eur': round(float(cost), 4),
            'avg_cost_per_job_eur': round(float(cost) / jobs, 4) if jobs else None,
            'credits_charged': credits,
            'revenue_at_floor_price_eur': round(revenue_floor, 4),
            'margin_multiple': round(revenue_floor / float(cost), 2) if cost and float(cost) > 0 else None,
        })
        tot_cost += float(cost)
        tot_credits += credits
    out['totals'] = {'cost_eur': round(tot_cost, 4), 'credits_charged': tot_credits,
                     'today_cost_eur': round(_sum_today(None), 4)}
    return out

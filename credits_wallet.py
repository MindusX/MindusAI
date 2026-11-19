"""
credits_wallet.py
=================
PORTEFEUILLE UNIQUE de crédits : un seul solde (subscriptions.forge_credits) pour TOUTE la plateforme
(génération Forge, modification, sites IA, analyse de CV, éditeur de dépôt…).

  - Tout ce qui DONNE des crédits (Stripe, packs, abonnement, code VIP, licence, essai gratuit) appelle grant_credits().
  - Tout ce qui CONSOMME des crédits appelle spend_credits() (ou can_spend() avant).
  - Chaque mouvement est écrit dans credit_ledger (audit + anti-doublon via idem_key).

Les anciens compteurs (ai_site_generations_*, cv_analysis_*) restent dans la base mais ne sont plus utilisés.

Tous les prix ci-dessous sont des valeurs de départ : ils se règlent ici (ou par variable d'environnement)
APRÈS lecture du rapport de coût réel (/admin/api/ai-cost-report).
"""
import json
import logging
import os
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return int(default)


# ============================================================
# CONFIGURATION DES PRIX (en crédits)
# ============================================================

# Coût MINIMUM par action. Le coût réel peut être plus élevé : voir ai_cost.credits_for_cost().
ACTION_MIN_CREDITS = {
    'forge_generate': 2,   # génération complète d'un projet / site (cœur de la plateforme)
    'forge_edit': 1,       # modification d'un projet existant
    'repo_edit': 2,        # modification d'un dépôt Git
    'site_edit': 1,        # retouche d'un site
    'ai_site': 2,          # mini-site d'offre d'emploi généré par IA
    'cv_analysis': 1,      # analyse d'un CV
    'default': 1,
}

# Quel interrupteur « bypass » de payments_handlers s'applique à quelle action.
_BYPASS_SYSTEM = {'ai_site': 'ai_site', 'cv_analysis': 'cv_analysis'}

# Crédits donnés par plan et par mois. Prix du crédit : Indie 0,145 € · Startup 0,113 € · Scale 0,105 € · Scale+ 0,104 €
# → le prix plancher d'un crédit vendu est ~0,10 € (voir AI_CREDIT_FLOOR_PRICE_EUR dans ai_cost.py).
PLAN_CREDITS = {
    'free_tier': 12,         # UNE SEULE FOIS à l'inscription (jamais renouvelé)
    'solo_web': 200,         # 29 €/mois
    'pro_web': 700,          # 79 €/mois
    'api_dev': 1900,         # 199 €/mois
    'api_scale': 4800,       # 499 €/mois
    'vip_solo': 200,
    'vip_pro': 700,
    'vip_enterprise': 1900,
}

# Un renouvellement ne fait jamais dépasser ce multiple du crédit mensuel (évite d'accumuler un passif énorme).
PLAN_ROLLOVER_CAP_MULT = max(1, _env_int('PLAN_ROLLOVER_CAP_MULT', 2))

# Codes VIP / licences = cadeau de crédits FINI (plus d'« illimité » ni de « à vie »), exprimé en mois de plan.
VIP_MONTHS_OF_CREDITS = max(0, _env_int('VIP_MONTHS_OF_CREDITS', 1))
LICENSE_MONTHS_OF_CREDITS = max(0, _env_int('LICENSE_MONTHS_OF_CREDITS', 6))

# Packs de crédits (achat unique, utilisables partout). Toujours MOINS avantageux que l'abonnement.
PACKS = {
    'credits_40':  {'name': 'Starter',  'description': '40 credits',  'credits': 40,  'price_cents': 900,  'badge': None},
    'credits_200': {'name': 'Pro',      'description': '200 credits', 'credits': 200, 'price_cents': 3900, 'badge': 'POPULAIRE'},
    'credits_600': {'name': 'Business', 'description': '600 credits', 'credits': 600, 'price_cents': 9900, 'badge': 'MEILLEUR PRIX'},
}


# ============================================================
# OUTILS
# ============================================================
def action_cost(action: str) -> int:
    return int(ACTION_MIN_CREDITS.get(action, ACTION_MIN_CREDITS['default']))


def plan_credits(plan_type: str) -> int:
    return int(PLAN_CREDITS.get(plan_type, 0))


def _skip(user_id: int, action: str) -> bool:
    """Bypass Super Admin / bypass global (interrupteurs déjà existants dans payments_handlers)."""
    try:
        from payments_handlers import should_skip_quota_consumption
        return bool(should_skip_quota_consumption(user_id, _BYPASS_SYSTEM.get(action, 'forge')))
    except Exception:
        return False


def _get_subscription(user_id: int, for_update: bool = False):
    from models import Subscription
    q = Subscription.query.filter_by(user_id=user_id)
    if for_update:
        q = q.with_for_update()
    sub = q.first()
    if not sub:
        from payments_handlers import _ensure_subscription_exists
        _ensure_subscription_exists(user_id)
        q = Subscription.query.filter_by(user_id=user_id)
        if for_update:
            q = q.with_for_update()
        sub = q.first()
    return sub


def _log(db, user_id, delta, balance_after, kind, reason, ref=None, idem_key=None, meta=None):
    from models_wallet import CreditLedger
    row = CreditLedger(user_id=user_id, delta=int(delta), balance_after=int(balance_after), kind=kind,
                       reason=(reason or '')[:60], ref=(str(ref)[:120] if ref is not None else None),
                       idem_key=idem_key, meta=json.dumps(meta) if meta else None, created_at=datetime.utcnow())
    db.session.add(row)
    return row


def get_balance(user_id: int) -> int:
    try:
        sub = _get_subscription(user_id)
        return int(sub.forge_credits or 0) if sub else 0
    except Exception as e:
        logger.error(f"get_balance: {e}")
        return 0


# ============================================================
# DONNER DES CRÉDITS
# ============================================================
def grant_credits(user_id: int, amount: int, reason: str, ref: Any = None, idem_key: Optional[str] = None,
                  cap: Optional[int] = None, meta: Optional[dict] = None) -> Dict[str, Any]:
    """
    Ajoute `amount` crédits au portefeuille.
      - idem_key : si déjà utilisé, rien n'est ajouté (renvoie duplicate=True) → webhooks rejoués sans danger.
      - cap      : le solde ne dépassera pas `cap` à cause de CE don (sert aux crédits mensuels de plan).
                   Un solde déjà supérieur n'est jamais diminué.
    """
    result = {'ok': False, 'granted': 0, 'balance': None, 'duplicate': False}
    try:
        from models import db
        from models_wallet import CreditLedger
        from sqlalchemy.exc import IntegrityError

        amount = int(amount or 0)
        if amount <= 0 or not user_id:
            result['ok'] = amount == 0
            return result

        if idem_key and CreditLedger.query.filter_by(idem_key=idem_key).first():
            result.update(ok=True, duplicate=True, balance=get_balance(user_id))
            return result

        sub = _get_subscription(user_id, for_update=True)
        if not sub:
            return result
        balance = int(sub.forge_credits or 0)
        to_add = amount
        if cap is not None:
            to_add = max(0, min(amount, int(cap) - balance))
        sub.forge_credits = balance + to_add
        sub.updated_at = datetime.utcnow()
        m = dict(meta or {})
        if to_add != amount:
            m.update(requested=amount, capped_at=cap)
        _log(db, user_id, to_add, sub.forge_credits, 'grant', reason, ref, idem_key, m or None)
        try:
            db.session.commit()
        except IntegrityError:          # deux requêtes simultanées avec la même idem_key : la seconde est ignorée
            db.session.rollback()
            result.update(ok=True, duplicate=True, balance=get_balance(user_id))
            return result
        result.update(ok=True, granted=to_add, balance=int(sub.forge_credits))
        logger.info(f"💳 +{to_add} crédit(s) [{reason}] user {user_id} → solde {sub.forge_credits}")
        return result
    except Exception as e:
        try:
            from models import db
            db.session.rollback()
        except Exception:
            pass
        logger.error(f"❌ grant_credits: {e}")
        return result


def grant_plan_credits(user_id: int, plan_type: str, period_key: str, reason: str = 'plan_renewal') -> Dict[str, Any]:
    """Crédits mensuels d'un plan, avec plafond de cumul et clé anti-doublon (un don par plan et par période)."""
    monthly = plan_credits(plan_type)
    if plan_type == 'free_tier' or monthly <= 0:     # l'essai gratuit est donné UNE fois à l'inscription, jamais renouvelé
        return {'ok': True, 'granted': 0, 'balance': get_balance(user_id), 'duplicate': False}
    return grant_credits(user_id, monthly, reason, ref=plan_type,
                         idem_key=f"plan:{user_id}:{plan_type}:{period_key}",
                         cap=monthly * PLAN_ROLLOVER_CAP_MULT, meta={'plan': plan_type, 'period': period_key})


# ============================================================
# DÉPENSER DES CRÉDITS
# ============================================================
def can_spend(user_id: int, action: str, qty: int = 1) -> bool:
    """Vrai si le solde couvre `qty` fois le coût minimum de l'action, que l'abonnement est en règle
    et que les plafonds de dépense IA ne sont pas atteints."""
    try:
        if _skip(user_id, action):
            return True
        sub = _get_subscription(user_id)
        if not sub or not sub.is_in_good_standing():
            return False
        if int(sub.forge_credits or 0) < action_cost(action) * max(1, qty):
            return False
        from ai_cost import check_budget
        return check_budget(user_id)[0]
    except Exception as e:
        logger.error(f"can_spend: {e}")
        return False


def spend_credits(user_id: int, amount: int, reason: str, ref: Any = None,
                  allow_partial: bool = False) -> Dict[str, Any]:
    """
    Débite `amount` crédits. Sans allow_partial : tout ou rien. Avec allow_partial : au plus le solde
    (pour un travail DÉJÀ terminé, on ne descend jamais sous zéro).
    Retourne {'ok','requested','charged','balance','skipped'}.
    """
    result = {'ok': False, 'requested': int(amount or 0), 'charged': 0, 'balance': None, 'skipped': False}
    try:
        from models import db
        amount = int(amount or 0)
        if amount <= 0 or not user_id:
            result['ok'] = True
            return result
        if _skip(user_id, reason):
            result.update(ok=True, skipped=True)
            return result

        sub = _get_subscription(user_id, for_update=True)
        if not sub:
            return result
        balance = int(sub.forge_credits or 0)
        if balance < amount and not allow_partial:
            db.session.rollback()
            result['balance'] = balance
            return result
        to_charge = min(amount, balance)
        if to_charge > 0:
            sub.forge_credits = balance - to_charge
            sub.updated_at = datetime.utcnow()
            _log(db, user_id, -to_charge, sub.forge_credits, 'spend', reason, ref,
                 meta={'requested': amount} if to_charge != amount else None)
            db.session.commit()
        else:
            db.session.rollback()
        result.update(ok=(to_charge == amount) or allow_partial, charged=to_charge,
                      balance=balance - to_charge)
        return result
    except Exception as e:
        try:
            from models import db
            db.session.rollback()
        except Exception:
            pass
        logger.error(f"❌ spend_credits: {e}")
        return result


def spend_for_action(user_id: int, action: str, ref: Any = None, qty: int = 1) -> bool:
    """
    Débit d'une action TERMINÉE (site IA, analyse CV…) : le plus élevé entre le tarif minimum de l'action et le
    nombre de crédits qui couvre AI_TARGET_MARGIN_MULT × le coût IA réel du travail en cours (ai_cost).
    Travail déjà fait : on débite au plus le solde. Vrai si le débit a eu lieu (ou est ignoré par un bypass).
    """
    amount = action_cost(action) * max(1, qty)
    try:
        import ai_cost
        job = ai_cost.current()
        if job and job.get('action') == action:
            amount = max(amount, ai_cost.credits_for_cost(job.get('cost_eur', 0.0)))
    except Exception:
        pass
    res = spend_credits(user_id, amount, action, ref=ref, allow_partial=True)
    return bool(res['ok'] and (res['charged'] > 0 or res['skipped']))


# ============================================================
# VUE « QUOTA » (compatibilité avec les anciennes pages)
# ============================================================
def quota_view(user_id: int, action: str) -> Dict[str, Any]:
    """Même forme que les anciens get_ai_site_quota / get_cv_analysis_quota, mais calculée sur le portefeuille."""
    if _skip(user_id, action):
        return {'monthly': -1, 'used': 0, 'bonus': 0, 'remaining': 999999, 'is_unlimited': True,
                'reset_at': None, 'lifetime': 0, 'bypass_active': True,
                'balance_credits': get_balance(user_id), 'cost_per_action': action_cost(action)}
    bal = get_balance(user_id)
    cost = action_cost(action)
    remaining = bal // cost if cost else 0
    return {'monthly': remaining, 'used': 0, 'bonus': 0, 'remaining': remaining, 'is_unlimited': False,
            'reset_at': None, 'lifetime': 0, 'bypass_active': False,
            'balance_credits': bal, 'cost_per_action': cost}


# ============================================================
# CHAT : garde-fous (le chat est « inclus », mais pas illimité ni gratuit pour les modèles payants)
# ============================================================
CHAT_DAILY_LIMIT_FREE = max(1, _env_int('CHAT_DAILY_LIMIT_FREE', 40))     # messages / jour, compte gratuit
CHAT_DAILY_LIMIT_PAID = max(1, _env_int('CHAT_DAILY_LIMIT_PAID', 400))    # messages / jour, compte payant


def chat_guard(user_id: int, model_id: Optional[str] = None) -> Tuple[bool, str]:
    """
    Vérifie qu'un message de chat peut partir. Règles :
      1. plafonds de dépense IA (global / utilisateur) ;
      2. nombre de messages par jour (40 gratuit, 400 payant) ;
      3. un modèle PAYANT demande au moins 1 crédit (les modèles gratuits restent utilisables sans crédit).
    Ne bloque jamais le Super Admin. Une erreur technique ne bloque personne.
    Après la réponse, le coût IA mesuré est débité en crédits (voir chat_stream_routes._agent_worker).
    """
    try:
        if _skip(user_id, 'forge_generate'):
            return True, ''
        import ai_cost
        ok, msg = ai_cost.check_budget(user_id)
        if not ok:
            return False, msg

        sub = _get_subscription(user_id)
        is_paid = bool(sub and sub.plan_type and sub.plan_type != 'free_tier')
        limit = CHAT_DAILY_LIMIT_PAID if is_paid else CHAT_DAILY_LIMIT_FREE
        try:
            from models import ChatMessage
            midnight = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
            sent = ChatMessage.query.filter(ChatMessage.user_id == user_id, ChatMessage.role == 'user',
                                            ChatMessage.timestamp >= midnight).count()
            if sent >= limit:
                return False, (f"Daily chat limit reached ({limit} messages). It resets tomorrow"
                               + ("." if is_paid else ", or upgrade your plan for a higher limit."))
        except Exception as e:
            logger.debug(f"chat_guard: compteur de messages indisponible: {e}")

        if model_id:
            try:
                import model_catalog
                m = model_catalog.get_model_by_id(model_id)
                if m and not m.get('is_free') and int(sub.forge_credits or 0) < 1:
                    return False, ("This premium model needs credits. Pick a free model or add credits.")
            except Exception:
                pass
        return True, ''
    except Exception as e:
        logger.debug(f"chat_guard ignoré: {e}")
        return True, ''

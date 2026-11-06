"""
ai_model_settings.py
====================
Sélection des modèles IA de TOUTE la plateforme par l'admin + suivi des quotas.

Règles
------
  • 0 modèle sélectionné  → comportement historique (choix de l'utilisateur + chaîne de secours du catalogue).
  • 1 modèle sélectionné  → MODE UNIQUE : toute la plateforme utilise ce modèle et rien d'autre
                            (aucun secours vers un autre modèle).
  • 2+ modèles            → MODE MULTI : les modèles sont essayés dans l'ordre choisi par l'admin ;
                            si l'un atteint sa limite (limite fixée par l'admin, réponse HTTP 429,
                            quota restant = 0 chez le fournisseur…), le suivant prend le relais
                            automatiquement. Il revient dès que la limite est levée.

Suivi
-----
  Chaque réponse d'un fournisseur est enregistrée via `record_response()` :
    - compteur de requêtes du jour (UTC) par modèle,
    - quota restant annoncé par le fournisseur (en-têtes x-ratelimit-*, ex. Groq / OpenAI),
    - blocage temporaire après un 429 / 401 / 402 / 403.
  Les compteurs sont en base (tables `ai_model_config` et `ai_model_quota`), donc partagés entre
  les workers gunicorn et conservés après un redémarrage.

Ce module ne doit JAMAIS faire échouer un appel IA : toute erreur interne est avalée (journalisée)
et le comportement retombe sur le catalogue d'origine.
"""

import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models_core import db

logger = logging.getLogger(__name__)

# ============================================================
# PARAMÈTRES
# ============================================================
CONFIG_KEY_SELECTED = 'selected_models'
DEFAULT_WARN_PERCENT = 80
CACHE_TTL_S = 3.0                       # lecture DB mise en cache quelques secondes (appels IA fréquents)
BLOCK_DEFAULT_429_S = 60                # blocage si 429 sans « Retry-After »
BLOCK_MAX_BACKOFF_S = 3600              # plafond de l'escalade (hors Retry-After fourni par le fournisseur)
BLOCK_AUTH_S = 30 * 60                  # 401 / 402 / 403 : clé invalide, crédit épuisé, accès refusé
BLOCK_MAX_S = 24 * 3600

_APP = None                             # application Flask (pour les threads sans contexte de requête)
_cache_lock = threading.Lock()
_cache = {'ts': 0.0, 'selected': None, 'quota': {}}


# ============================================================
# TABLES
# ============================================================
class AiModelConfig(db.Model):
    """Paramètres globaux clé/valeur (ex. liste des modèles sélectionnés)."""
    __tablename__ = 'ai_model_config'
    __table_args__ = {'extend_existing': True}

    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.Text, nullable=True)
    updated_by = db.Column(db.Integer, nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AiModelQuota(db.Model):
    """Quota + compteurs d'un modèle du catalogue."""
    __tablename__ = 'ai_model_quota'
    __table_args__ = {'extend_existing': True}

    model_id = db.Column(db.String(100), primary_key=True)
    daily_limit = db.Column(db.Integer, nullable=True)           # limite de requêtes/jour fixée par l'admin
    warn_percent = db.Column(db.Integer, default=DEFAULT_WARN_PERCENT)

    usage_day = db.Column(db.Date, nullable=True)                # jour UTC du compteur
    used_today = db.Column(db.Integer, default=0)
    total_requests = db.Column(db.BigInteger, default=0)
    total_errors = db.Column(db.BigInteger, default=0)
    rate_limited_count = db.Column(db.Integer, default=0)
    consecutive_429 = db.Column(db.Integer, default=0)

    blocked_until = db.Column(db.DateTime, nullable=True)
    blocked_reason = db.Column(db.String(200), nullable=True)
    last_status = db.Column(db.Integer, nullable=True)
    last_used_at = db.Column(db.DateTime, nullable=True)

    # Quota annoncé par le fournisseur (en-têtes x-ratelimit-*), quand il existe
    provider_limit = db.Column(db.Integer, nullable=True)
    provider_remaining = db.Column(db.Integer, nullable=True)
    provider_reset_at = db.Column(db.DateTime, nullable=True)
    provider_seen_at = db.Column(db.DateTime, nullable=True)

    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ============================================================
# OUTILS INTERNES
# ============================================================
def init_ai_model_settings(app):
    """À appeler une fois au démarrage (app.py) : mémorise l'app et crée les tables si besoin."""
    global _APP
    _APP = app
    try:
        with app.app_context():
            AiModelConfig.__table__.create(db.engine, checkfirst=True)
            AiModelQuota.__table__.create(db.engine, checkfirst=True)
            _seed_default_selection()
            invalidate_cache()
        logger.info("✅ ai_model_settings prêt (tables ai_model_config / ai_model_quota)")
    except Exception as e:
        logger.error(f"❌ ai_model_settings : création des tables impossible : {e}")


DEFAULT_PROVIDER = (os.environ.get('AI_DEFAULT_PROVIDER') or 'groq').strip().lower()   # 'none' = désactivé
DEFAULT_GROQ_MODELS = ['groq-gpt-oss-120b', 'groq-gpt-oss-20b']


def _seed_default_selection():
    """
    Premier démarrage (aucune sélection jamais enregistrée) : la plateforme utilise UNIQUEMENT Groq
    (modèles de DEFAULT_GROQ_MODELS, dans cet ordre) si GROQ_API_KEY est configurée.
    Dès que l'admin enregistre une sélection (même vide), ce réglage n'est plus jamais réécrit.
    """
    if DEFAULT_PROVIDER in ('', 'none', 'off'):
        return
    mc = _catalog()
    ids = [m['id'] for m in mc.MODEL_CATALOG
           if m['provider'] == DEFAULT_PROVIDER and m['id'] in DEFAULT_GROQ_MODELS and mc.is_model_available(m['id'])]
    ids.sort(key=DEFAULT_GROQ_MODELS.index)
    if not ids:
        logger.warning(f"[ai_model_settings] sélection par défaut '{DEFAULT_PROVIDER}' ignorée : "
                       f"clé API absente (GROQ_API_KEY) ?")
        return
    with _session() as s:
        if s.get(AiModelConfig, CONFIG_KEY_SELECTED) is not None:
            return                                   # l'admin a déjà choisi : on n'y touche pas
        try:
            s.add(AiModelConfig(key=CONFIG_KEY_SELECTED, value=json.dumps(ids), updated_by=None))
            s.commit()
            logger.info(f"🤖 Sélection IA par défaut : Groq uniquement → {ids}")
        except IntegrityError:
            s.rollback()                             # un autre worker l'a déjà fait


def _utcnow():
    return datetime.utcnow()


def _today():
    return _utcnow().date()


def _next_utc_midnight():
    n = _utcnow()
    return datetime(n.year, n.month, n.day) + timedelta(days=1)


class _Ctx:
    """Ouvre un contexte d'application si nécessaire (threads Forge, workers…)."""
    def __enter__(self):
        self._cm = None
        try:
            from flask import has_app_context
            if not has_app_context() and _APP is not None:
                self._cm = _APP.app_context()
                self._cm.__enter__()
        except Exception:
            self._cm = None
        return self

    def __exit__(self, *exc):
        if self._cm is not None:
            try:
                self._cm.__exit__(*exc)
            except Exception:
                pass
        return False


def _session():
    """Session SQLAlchemy INDÉPENDANTE de celle de la requête (un rollback ici n'affecte pas la page)."""
    return Session(db.engine)


def _catalog():
    import model_catalog
    return model_catalog


def invalidate_cache():
    with _cache_lock:
        _cache['ts'] = 0.0
        _cache['selected'] = None
        _cache['quota'] = {}


def _quota_row_to_dict(r):
    return {
        'model_id': r.model_id,
        'daily_limit': r.daily_limit,
        'warn_percent': r.warn_percent if r.warn_percent else DEFAULT_WARN_PERCENT,
        'usage_day': r.usage_day,
        'used_today': r.used_today or 0,
        'total_requests': r.total_requests or 0,
        'total_errors': r.total_errors or 0,
        'rate_limited_count': r.rate_limited_count or 0,
        'blocked_until': r.blocked_until,
        'blocked_reason': r.blocked_reason,
        'last_status': r.last_status,
        'last_used_at': r.last_used_at,
        'provider_limit': r.provider_limit,
        'provider_remaining': r.provider_remaining,
        'provider_reset_at': r.provider_reset_at,
        'provider_seen_at': r.provider_seen_at,
    }


def _load_state():
    """(selected_ids, {model_id: quota_dict}) avec cache court."""
    now = time.time()
    with _cache_lock:
        if _cache['selected'] is not None and now - _cache['ts'] < CACHE_TTL_S:
            return list(_cache['selected']), dict(_cache['quota'])
    selected, quota = [], {}
    try:
        with _Ctx():
            with _session() as s:
                row = s.get(AiModelConfig, CONFIG_KEY_SELECTED)
                if row and row.value:
                    try:
                        data = json.loads(row.value)
                        if isinstance(data, list):
                            selected = [str(x) for x in data]
                    except ValueError:
                        selected = []
                for r in s.query(AiModelQuota).all():
                    quota[r.model_id] = _quota_row_to_dict(r)
    except Exception as e:
        logger.warning(f"[ai_model_settings] lecture état impossible : {e}")
        # En cas d'erreur DB on garde le dernier état connu plutôt que de casser les appels IA
        with _cache_lock:
            if _cache['selected'] is not None:
                return list(_cache['selected']), dict(_cache['quota'])
        return [], {}
    with _cache_lock:
        _cache.update({'ts': now, 'selected': list(selected), 'quota': dict(quota)})
    return selected, quota


# ============================================================
# SÉLECTION
# ============================================================
def get_selected_ids():
    """IDs sélectionnés par l'admin, dans l'ordre de priorité (uniquement ceux qui existent au catalogue)."""
    selected, _ = _load_state()
    mc = _catalog()
    out, seen = [], set()
    for mid in selected:
        m = mc.get_model_by_id(mid)               # accepte aussi les anciens identifiants (alias)
        if m and m['id'] not in seen:
            out.append(m['id'])
            seen.add(m['id'])
    return out


def is_selection_active():
    return len(get_selected_ids()) > 0


def get_mode():
    """'auto' (aucune sélection) | 'single' | 'multi'."""
    n = len(get_selected_ids())
    return 'auto' if n == 0 else ('single' if n == 1 else 'multi')


def set_selected_ids(ids, admin_user_id=None):
    """Enregistre la sélection (ordre = priorité). Retourne (ok, erreur)."""
    mc = _catalog()
    clean, seen = [], set()
    for mid in ids or []:
        m = mc.get_model_by_id(str(mid))
        if not m:
            return False, f"Modèle inconnu : {mid}"
        if m['id'] in seen:
            continue
        clean.append(m['id'])
        seen.add(m['id'])
    # Garde-fou : on refuse une sélection qui couperait toute l'IA de la plateforme
    if clean and not any(mc.is_model_available(m) for m in clean):
        return False, ("Aucun des modèles sélectionnés n'est utilisable (clé API ou URL du fournisseur "
                       "non configurée sur le serveur). Sélection non enregistrée pour ne pas bloquer l'IA.")
    try:
        with _Ctx():
            with _session() as s:
                row = s.get(AiModelConfig, CONFIG_KEY_SELECTED)
                if row is None:
                    row = AiModelConfig(key=CONFIG_KEY_SELECTED)
                    s.add(row)
                row.value = json.dumps(clean)
                row.updated_by = admin_user_id
                row.updated_at = _utcnow()
                s.commit()
    except Exception as e:
        logger.error(f"[ai_model_settings] enregistrement sélection impossible : {e}")
        return False, "Erreur base de données"
    invalidate_cache()
    logger.info(f"🤖 Sélection IA mise à jour par admin {admin_user_id} : {clean or 'aucune (mode auto)'}")
    return True, None


def is_allowed(model_id):
    """True si le modèle peut être utilisé (pas de sélection active, ou modèle sélectionné)."""
    sel = get_selected_ids()
    return (not sel) or (model_id in sel)


# ============================================================
# ÉTAT / QUOTAS
# ============================================================
def compute_status(model_id, quota=None, now=None):
    """
    État d'un modèle :
      state     : 'ok' | 'warning' | 'exhausted' | 'blocked'
      remaining : requêtes restantes aujourd'hui (selon la limite admin, sinon le quota du fournisseur)
      percent   : % consommé (None si aucune limite connue)
    """
    now = now or _utcnow()
    if quota is None:
        _, qs = _load_state()
        quota = qs.get(model_id) or {}

    used = quota.get('used_today', 0) or 0
    if quota.get('usage_day') and quota['usage_day'] != now.date():
        used = 0                                                    # compteur d'un jour passé

    limit = quota.get('daily_limit')
    warn = quota.get('warn_percent') or DEFAULT_WARN_PERCENT

    # Quota annoncé par le fournisseur (valide tant que sa fenêtre n'est pas passée)
    p_rem, p_lim = quota.get('provider_remaining'), quota.get('provider_limit')
    p_reset = quota.get('provider_reset_at')
    provider_fresh = p_rem is not None and (p_reset is None or p_reset > now)

    remaining, percent, source = None, None, None
    if limit:
        remaining = max(0, limit - used)
        percent = min(100.0, round(used * 100.0 / limit, 1))
        source = 'admin_limit'
    if provider_fresh and p_lim:
        p_percent = min(100.0, round((p_lim - p_rem) * 100.0 / p_lim, 1))
        if remaining is None or p_rem < remaining:
            remaining, percent, source = max(0, p_rem), p_percent, 'provider'
    elif provider_fresh and remaining is None:
        remaining, source = max(0, p_rem), 'provider'

    blocked_until = quota.get('blocked_until')
    blocked = bool(blocked_until and blocked_until > now)

    state = 'ok'
    reset_at = None
    if blocked:
        state, reset_at = 'blocked', blocked_until
    elif remaining is not None and remaining <= 0:
        state = 'exhausted'
        reset_at = p_reset if (source == 'provider' and p_reset) else _next_utc_midnight()
    elif percent is not None and percent >= warn:
        state = 'warning'

    return {
        'model_id': model_id,
        'state': state,
        'used_today': used,
        'daily_limit': limit,
        'warn_percent': warn,
        'remaining': remaining,
        'percent': percent,
        'remaining_source': source,
        'provider_limit': p_lim if provider_fresh else None,
        'provider_remaining': p_rem if provider_fresh else None,
        'blocked_until': blocked_until if blocked else None,
        'blocked_reason': quota.get('blocked_reason') if blocked else None,
        'reset_at': reset_at,
        'last_status': quota.get('last_status'),
        'last_used_at': quota.get('last_used_at'),
        'total_requests': quota.get('total_requests', 0),
        'total_errors': quota.get('total_errors', 0),
        'rate_limited_count': quota.get('rate_limited_count', 0),
    }


def _usable_now(model_id, quotas):
    return compute_status(model_id, quotas.get(model_id) or {})['state'] in ('ok', 'warning')


# ============================================================
# CHAÎNE ACTIVE (utilisée par model_catalog)
# ============================================================
def get_active_chain():
    """
    None → aucune sélection : le catalogue garde son comportement d'origine.
    list → modèles (dicts du catalogue) à utiliser, dans l'ordre. Peut être vide si le(s)
           modèle(s) choisi(s) n'ont plus de clé API.
    """
    try:
        selected = get_selected_ids()
        if not selected:
            return None
        mc = _catalog()
        available = [mc.get_model_by_id(m) for m in selected if mc.is_model_available(m)]

        if len(selected) == 1:
            return available                       # MODE UNIQUE : jamais d'autre modèle

        _, quotas = _load_state()
        usable = [m for m in available if _usable_now(m['id'], quotas)]
        if usable:
            return usable
        # Tous épuisés : on réessaie quand même, le plus tôt débloqué en premier
        # (les compteurs sont des estimations ; seul le fournisseur a le dernier mot).
        def _when(m):
            st = compute_status(m['id'], quotas.get(m['id']) or {})
            return st['reset_at'] or _utcnow()
        return sorted(available, key=_when)
    except Exception as e:
        logger.error(f"[ai_model_settings] get_active_chain : {e}")
        return None


# ============================================================
# ENREGISTREMENT DES APPELS
# ============================================================
_DUR_RE = re.compile(r'(\d+(?:\.\d+)?)(ms|h|m|s)')


def _parse_duration_s(text):
    """'1m30.5s' / '250ms' / '45' / '2h' → secondes (float) ou None."""
    if text is None:
        return None
    t = str(text).strip().lower()
    if not t:
        return None
    try:
        return float(t)
    except ValueError:
        pass
    parts = _DUR_RE.findall(t)
    if not parts:
        return None
    mult = {'ms': 0.001, 's': 1, 'm': 60, 'h': 3600}
    return sum(float(v) * mult[u] for v, u in parts)


def _to_int(v):
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return None


def find_model_id(provider, provider_model):
    """(provider, provider_model) → id du catalogue (ou None)."""
    try:
        for m in _catalog().MODEL_CATALOG:
            if m['provider'] == provider and m['provider_model'] == provider_model:
                return m['id']
    except Exception:
        pass
    return None


def record_response(provider, provider_model, status_code, headers=None, model_id=None):
    """
    Enregistre le résultat HTTP d'un appel au fournisseur. N'échoue jamais.
      - status < 400 ou erreur client hors 429 : compte comme une requête consommée
      - 429 : modèle bloqué temporairement (Retry-After sinon escalade 60 s → 1 h)
      - 401/402/403 : bloqué 30 min (clé invalide / crédit épuisé / accès refusé)
      - 5xx : erreur comptée, aucun blocage
    """
    try:
        mid = model_id or find_model_id(provider, provider_model)
        if not mid:
            return
        hdr = {str(k).lower(): v for k, v in (dict(headers).items() if headers else [])}
        now = _utcnow()
        today = now.date()

        with _Ctx():
            with _session() as s:
                # 1) la ligne existe (création tolérante aux courses entre workers)
                if s.get(AiModelQuota, mid) is None:
                    try:
                        s.add(AiModelQuota(model_id=mid, usage_day=today, used_today=0, total_requests=0,
                                           total_errors=0, rate_limited_count=0, consecutive_429=0,
                                           warn_percent=DEFAULT_WARN_PERCENT))
                        s.commit()
                    except IntegrityError:
                        s.rollback()

                counted = not (status_code == 429 or status_code >= 500)
                values = {'last_status': status_code, 'last_used_at': now, 'updated_at': now}

                if counted:
                    # incrément ATOMIQUE avec remise à zéro au changement de jour
                    values['used_today'] = case(
                        (AiModelQuota.usage_day == today, func.coalesce(AiModelQuota.used_today, 0) + 1),
                        else_=1)
                    values['usage_day'] = today
                    values['total_requests'] = func.coalesce(AiModelQuota.total_requests, 0) + 1
                if status_code >= 400:
                    values['total_errors'] = func.coalesce(AiModelQuota.total_errors, 0) + 1

                # 2) quota annoncé par le fournisseur
                p_lim = _to_int(hdr.get('x-ratelimit-limit-requests'))
                p_rem = _to_int(hdr.get('x-ratelimit-remaining-requests'))
                p_reset_s = _parse_duration_s(hdr.get('x-ratelimit-reset-requests'))
                if p_rem is not None:
                    values['provider_remaining'] = p_rem
                    values['provider_seen_at'] = now
                    if p_lim is not None:
                        values['provider_limit'] = p_lim
                    values['provider_reset_at'] = (now + timedelta(seconds=p_reset_s)) if p_reset_s else None

                # 3) blocages
                block_s, reason = None, None
                if status_code == 429:
                    ra = _parse_duration_s(hdr.get('retry-after')) or p_reset_s
                    row = s.get(AiModelQuota, mid)
                    streak = (row.consecutive_429 or 0) + 1 if row else 1
                    values['consecutive_429'] = streak
                    values['rate_limited_count'] = func.coalesce(AiModelQuota.rate_limited_count, 0) + 1
                    if ra:
                        block_s = min(max(ra, 5), BLOCK_MAX_S)
                    else:
                        block_s = min(BLOCK_DEFAULT_429_S * (2 ** (streak - 1)), BLOCK_MAX_BACKOFF_S)
                    reason = 'Limite de requêtes atteinte (HTTP 429)'
                elif status_code in (401, 402, 403):
                    block_s = BLOCK_AUTH_S
                    reason = {401: 'Clé API refusée (401)', 402: 'Crédit épuisé (402)',
                              403: 'Accès refusé / quota (403)'}[status_code]
                elif status_code < 400:
                    values['consecutive_429'] = 0
                    values['blocked_until'] = None
                    values['blocked_reason'] = None
                    if p_rem is not None and p_rem <= 0:               # dernier appel passé, plus rien ensuite
                        block_s = min(max(p_reset_s or BLOCK_DEFAULT_429_S, 5), BLOCK_MAX_S)
                        reason = 'Quota du fournisseur épuisé (0 requête restante)'
                        values.pop('blocked_until', None)
                        values.pop('blocked_reason', None)

                if block_s:
                    values['blocked_until'] = now + timedelta(seconds=block_s)
                    values['blocked_reason'] = reason

                s.query(AiModelQuota).filter(AiModelQuota.model_id == mid).update(values, synchronize_session=False)
                s.commit()

        if status_code == 429 or status_code in (401, 402, 403):
            logger.warning(f"[ai_model_settings] {mid} → HTTP {status_code}, bloqué {int(block_s or 0)} s")
        invalidate_cache()
    except Exception as e:
        logger.warning(f"[ai_model_settings] record_response ignoré : {e}")


def _provider_from_url(url):
    """URL d'appel → slug du fournisseur du catalogue."""
    try:
        mc = _catalog()
        best, best_len = None, 0
        for slug, cfg in mc.PROVIDERS.items():
            base = cfg.get('base_url') or ''
            if cfg.get('base_url_env'):
                base = mc._dynamic_base_url(slug) or ''
            if base and url.startswith(base) and len(base) > best_len:
                best, best_len = slug, len(base)
        return best
    except Exception:
        return None


def httpx_response_hook(response):
    """
    Hook `event_hooks={'response': [...]}` d'un httpx.Client : enregistre automatiquement tous
    les appels IA du chat, des outils et de l'agent (ils partagent le même client).
    """
    try:
        req = response.request
        provider = _provider_from_url(str(req.url))
        if not provider:
            return
        try:
            body = json.loads(req.content or b'{}')
        except Exception:
            return
        record_response(provider, body.get('model'), response.status_code, response.headers)
    except Exception:
        pass


def record_requests_response(provider, provider_model, resp):
    """Variante pour `requests` : record_requests_response(cfg['name'], cfg['provider_model'], resp)."""
    try:
        record_response(provider, provider_model, resp.status_code, resp.headers)
    except Exception:
        pass


# ============================================================
# API ADMIN : vue complète
# ============================================================
def _iso(d):
    return (d.isoformat() + 'Z') if isinstance(d, datetime) else None


def get_admin_overview():
    mc = _catalog()
    selected = get_selected_ids()
    _, quotas = _load_state()

    providers = []
    for slug, cfg in mc.PROVIDERS.items():
        ms = [m for m in mc.MODEL_CATALOG if m['provider'] == slug]
        if not ms:
            continue
        providers.append({
            'slug': slug,
            'name': cfg['name'],
            'configured': any(mc.is_model_available(m['id']) for m in ms),
            'model_ids': [m['id'] for m in ms],
        })

    models, alerts = [], []
    for m in mc.MODEL_CATALOG:
        st = compute_status(m['id'], quotas.get(m['id']) or {})
        item = {
            'id': m['id'],
            'display_name': m['display_name'],
            'provider': m['provider'],
            'provider_name': mc.PROVIDERS.get(m['provider'], {}).get('name', m['provider']),
            'tier': m['tier'],
            'is_free': m['is_free'],
            'is_available': mc.is_model_available(m['id']),
            'selected': m['id'] in selected,
            'priority': (selected.index(m['id']) + 1) if m['id'] in selected else None,
            'status': {**st,
                       'blocked_until': _iso(st['blocked_until']),
                       'reset_at': _iso(st['reset_at']),
                       'last_used_at': _iso(st['last_used_at'])},
        }
        models.append(item)
        if m['id'] in selected and st['state'] in ('warning', 'exhausted', 'blocked'):
            alerts.append({'model_id': m['id'], 'display_name': m['display_name'], 'state': st['state'],
                           'remaining': st['remaining'], 'percent': st['percent']})

    mode = 'auto' if not selected else ('single' if len(selected) == 1 else 'multi')
    chain = get_active_chain()
    return {
        'mode': mode,
        'selected': selected,
        'active_chain': [m['id'] for m in chain] if chain is not None else None,
        'current_model': (chain[0]['id'] if chain else None),
        'providers': providers,
        'models': models,
        'alerts': alerts,
        'server_time': _iso(_utcnow()),
    }


def set_model_limit(model_id, daily_limit, warn_percent=None):
    """Limite quotidienne (None/0 = illimitée) et seuil d'alerte en %. Retourne (ok, erreur)."""
    if not _catalog().get_model_by_id(model_id):
        return False, 'Modèle inconnu'
    try:
        limit = None if daily_limit in (None, '', 0, '0') else int(daily_limit)
        if limit is not None and limit < 1:
            return False, 'La limite doit être un entier positif'
        warn = DEFAULT_WARN_PERCENT if warn_percent in (None, '') else int(warn_percent)
        if not 1 <= warn <= 100:
            return False, "Le seuil d'alerte doit être entre 1 et 100"
    except (TypeError, ValueError):
        return False, 'Valeur invalide'
    try:
        with _Ctx():
            with _session() as s:
                row = s.get(AiModelQuota, model_id)
                if row is None:
                    row = AiModelQuota(model_id=model_id, usage_day=_today(), used_today=0, total_requests=0,
                                       total_errors=0, rate_limited_count=0, consecutive_429=0)
                    s.add(row)
                row.daily_limit = limit
                row.warn_percent = warn
                s.commit()
    except Exception as e:
        logger.error(f"[ai_model_settings] set_model_limit : {e}")
        return False, 'Erreur base de données'
    invalidate_cache()
    return True, None


def reset_model_counters(model_id):
    """Remet à zéro le compteur du jour et lève le blocage d'un modèle."""
    try:
        with _Ctx():
            with _session() as s:
                row = s.get(AiModelQuota, model_id)
                if row is not None:
                    row.used_today = 0
                    row.usage_day = _today()
                    row.blocked_until = None
                    row.blocked_reason = None
                    row.consecutive_429 = 0
                    row.provider_remaining = None
                    row.provider_reset_at = None
                    s.commit()
    except Exception as e:
        logger.error(f"[ai_model_settings] reset_model_counters : {e}")
        return False
    invalidate_cache()
    return True


def test_model(model_id):
    """
    Envoie une toute petite requête réelle au modèle (clé API du serveur) et renvoie le résultat :
    {'ok': bool, 'status': int|None, 'latency_ms': int, 'model': str, 'detail': str}
    La clé n'est jamais renvoyée. L'appel est compté dans les requêtes du modèle.
    """
    import requests
    mc = _catalog()
    m = mc.get_model_by_id(model_id)
    if not m:
        return {'ok': False, 'status': None, 'latency_ms': 0, 'model': model_id, 'detail': 'Modèle inconnu'}
    cfg = mc.get_provider_config(m['id'])
    if not cfg or not cfg.get('is_available'):
        env = cfg.get('env_key') if cfg else '?'
        return {'ok': False, 'status': None, 'latency_ms': 0, 'model': m['id'],
                'detail': f"Fournisseur non configuré : variable d'environnement {env} absente ou vide"}

    headers = {'Content-Type': 'application/json'}
    if cfg['name'] == 'anthropic':
        headers['x-api-key'] = cfg['api_key']
    else:
        headers['Authorization'] = f"Bearer {cfg['api_key']}"
    for k, v in (cfg.get('extra_headers') or {}).items():
        headers.setdefault(k, v)
    payload = {'model': cfg['provider_model'], 'max_tokens': 128, 'temperature': 0,
               'messages': [{'role': 'user', 'content': 'Reply with the single word: OK'}]}

    t0 = time.time()
    try:
        r = requests.post(cfg['chat_url'], json=payload, headers=headers, timeout=45)
    except requests.exceptions.RequestException as e:
        return {'ok': False, 'status': None, 'latency_ms': int((time.time() - t0) * 1000), 'model': m['id'],
                'detail': f"Connexion impossible ({type(e).__name__})"}
    ms = int((time.time() - t0) * 1000)
    record_response(cfg['name'], cfg['provider_model'], r.status_code, r.headers, model_id=m['id'])

    if r.status_code == 200:
        try:
            msg = (r.json().get('choices') or [{}])[0].get('message') or {}
            txt = (msg.get('content') or '').strip()
        except ValueError:
            txt = ''
        return {'ok': True, 'status': 200, 'latency_ms': ms, 'model': m['id'],
                'detail': f"Réponse reçue en {ms} ms" + (f" : « {txt[:60]} »" if txt else '')}
    try:
        err = (r.json().get('error') or {})
        detail = err.get('message') if isinstance(err, dict) else str(err)
    except ValueError:
        detail = r.text
    detail = (detail or '')[:300]
    hints = {401: ' → la clé API est refusée (vérifie GROQ_API_KEY).',
             404: ' → modèle introuvable chez le fournisseur.',
             429: ' → limite de requêtes atteinte.'}
    if r.status_code == 400 and 'decommission' in detail.lower():
        hints[400] = ' → ce modèle a été retiré par le fournisseur.'
    return {'ok': False, 'status': r.status_code, 'latency_ms': ms, 'model': m['id'],
            'detail': f"HTTP {r.status_code} : {detail}{hints.get(r.status_code, '')}"}

"""
studio_contact_routes.py — Formulaires de contact des sites INDPNS → e-mail (via le mailer existant : Brevo).

Premier site branché : Studio INDPNS (https://studio.indpns.com). D'autres sites pourront être ajoutés plus tard
sans toucher au code (voir « AJOUTER UN SITE » plus bas).

ADRESSES (aucune connexion requise, aucun cookie)
────────────────────────────────────────────────────────────────────────────
  POST /api/forms/<site>/contact   reçoit le formulaire (JSON ou formulaire classique) et envoie l'e-mail
  GET  /api/forms/ping             « réveil » léger appelé par la page Contact dès son ouverture
  OPTIONS ...                      pré-requêtes CORS du navigateur

CE QUE FAIT LE SERVEUR, DANS L'ORDRE
────────────────────────────────────────────────────────────────────────────
  1. Vérifie que la requête vient d'un site autorisé (en-tête Origin) — sinon 403, aucun e-mail.
  2. Piège anti-robot (champ caché « website » rempli) : réponse « ok » silencieuse, rien n'est envoyé.
  3. Limite le débit : par visiteur (IP), par adresse e-mail, et au total (en mémoire de chaque worker).
  4. Valide les champs (nom, e-mail, message, consentement) — sinon 400 avec la liste des champs en erreur.
  5. ENREGISTRE le message en base (table form_submissions) AVANT l'envoi : rien n'est perdu si l'e-mail échoue.
  6. T'envoie l'e-mail (Reply-To = le client : « Répondre » écrit directement au client).
  7. Option : envoie un accusé de réception au client (FORMS_<SITE>_AUTOREPLY=1).

VARIABLES D'ENVIRONNEMENT (Render)
────────────────────────────────────────────────────────────────────────────
  Déjà présentes pour Forge :  BREVO_API_KEY, MAIL_FROM
  FORMS_STUDIO_TO            adresse qui reçoit les messages de Studio (obligatoire en pratique ;
                             à défaut : FORMS_DEFAULT_TO, puis ADMIN_EMAIL)
  FORMS_STUDIO_ORIGINS       sites autorisés, séparés par des virgules (défaut : https://studio.indpns.com)
  FORMS_STUDIO_AUTOREPLY     1 = accusé de réception au client (défaut 0 : le plan gratuit de Brevo ajoute
                             la mention « Sent with Brevo » aux e-mails)
  FORMS_ALLOW_NO_ORIGIN      1 = accepter aussi les appels sans en-tête Origin (tests curl). Défaut 0.
  FORMS_RATE_IP / FORMS_RATE_EMAIL / FORMS_RATE_GLOBAL   plafonds (défauts : 5 par 10 min / 3 par heure / 120 par heure)

AJOUTER UN SITE PLUS TARD
────────────────────────────────────────────────────────────────────────────
  Variable FORMS_EXTRA_SITES=market,pay  puis, pour chacun :  FORMS_MARKET_TO, FORMS_MARKET_ORIGINS
  (https://market.indpns.com), FORMS_MARKET_AUTOREPLY. Le site appelle alors /api/forms/market/contact.
"""
import hashlib
import html
import json
import logging
import os
import re
import threading
import time
from collections import deque
from email.utils import parseaddr

from flask import Blueprint, jsonify, make_response, request

logger = logging.getLogger(__name__)

studio_contact_bp = Blueprint('studio_contact', __name__)

# Sites connus d'office. Les autres viennent de FORMS_EXTRA_SITES.
BUILTIN_SITES = {
    'studio': {'label': 'Studio INDPNS', 'default_origin': 'https://studio.indpns.com', 'require_consent': True},
}

MAX_BODY_BYTES = 20_000
FIELD_LIMITS = {'name': 120, 'email': 160, 'country': 120, 'phone': 40, 'method_pref': 40, 'service': 120,
                'budget': 80, 'timeline': 80, 'lang': 8, 'page': 200}
MESSAGE_MAX = 3000
MESSAGE_MIN = 10
EMAIL_RE = re.compile(r'^[^\s@<>"]+@[^\s@<>"]+\.[^\s@<>"]{2,}$')
_TRUE = {'1', 'true', 'yes', 'on', 'y'}


# ============================================================
# CONFIGURATION (lue à chaque requête : une variable Render modifiée s'applique après redémarrage)
# ============================================================
def _env(name, default=''):
    return os.environ.get(name, default).strip()


def _site_keys():
    keys = list(BUILTIN_SITES)
    for k in _env('FORMS_EXTRA_SITES').split(','):
        k = re.sub(r'[^a-z0-9_-]', '', k.strip().lower())
        if k and k not in keys:
            keys.append(k)
    return keys


def site_config(site):
    """Retourne la configuration d'un site, ou None s'il est inconnu."""
    site = (site or '').lower()
    if site not in _site_keys():
        return None
    base = BUILTIN_SITES.get(site, {'label': site.title(), 'default_origin': '', 'require_consent': True})
    env_key = re.sub(r'[^A-Z0-9]', '_', site.upper())
    origins = [o.strip().rstrip('/') for o in _env(f'FORMS_{env_key}_ORIGINS', base['default_origin']).split(',') if o.strip()]
    to = _env(f'FORMS_{env_key}_TO') or _env('FORMS_DEFAULT_TO') or _env('ADMIN_EMAIL')
    return {
        'key': site,
        'label': base['label'],
        'origins': origins,
        'to': to,
        'autoreply': _env(f'FORMS_{env_key}_AUTOREPLY', '0').lower() in _TRUE,
        'require_consent': base.get('require_consent', True),
    }


# ============================================================
# LIMITEUR DE DÉBIT (en mémoire ; chaque worker gunicorn a le sien → plafond réel = plafond × workers)
# ============================================================
class _RateLimiter:
    def __init__(self):
        self._hits = {}
        self._lock = threading.Lock()

    def allow(self, bucket, key, limit, window):
        now = time.time()
        with self._lock:
            q = self._hits.setdefault((bucket, key), deque())
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            if len(self._hits) > 5000:   # nettoyage de sécurité
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] > 3600]:
                    self._hits.pop(k, None)
            return True

    def reset(self):
        with self._lock:
            self._hits.clear()


limiter = _RateLimiter()


def _int_env(name, default):
    try:
        return max(1, int(_env(name, str(default))))
    except ValueError:
        return default


# ============================================================
# OUTILS PURS (testables)
# ============================================================
def client_ip():
    """IP du visiteur derrière le proxy de Render (premier élément de X-Forwarded-For)."""
    xff = request.headers.get('X-Forwarded-For', '')
    ip = xff.split(',')[0].strip() if xff else ''
    return ip or request.remote_addr or ''


def hash_ip(ip):
    salt = _env('SECRET_KEY', 'forms')
    return hashlib.sha256(f'{salt}|{ip}'.encode('utf-8')).hexdigest()[:40] if ip else ''


def clean_text(value, limit, multiline=False):
    """Texte propre : sans caractères de contrôle, espaces compactés, longueur plafonnée."""
    text = str(value if value is not None else '')
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)
    if multiline:
        text = text.replace('\r\n', '\n').replace('\r', '\n')
        text = re.sub(r'\n{3,}', '\n\n', text)
        text = '\n'.join(line.rstrip() for line in text.split('\n')).strip()
    else:
        text = ' '.join(text.split())
    return text[:limit]


def clean_email(value):
    addr = clean_text(value, FIELD_LIMITS['email']).lower()
    addr = parseaddr(addr)[1]
    return addr if EMAIL_RE.match(addr or '') and '..' not in addr else ''


def is_truthy(value):
    return value is True or str(value).strip().lower() in _TRUE


def parse_payload(req):
    """JSON (utilisé par Studio) ou formulaire classique (multipart / urlencoded)."""
    data = req.get_json(silent=True)
    if isinstance(data, dict):
        return data
    return {k: v for k, v in req.form.items()}


def validate(data, cfg):
    """Retourne (champs_propres, liste_des_champs_en_erreur)."""
    fields = {k: clean_text(data.get(k, ''), lim) for k, lim in FIELD_LIMITS.items()}
    fields['email'] = clean_email(data.get('email', ''))
    message = clean_text(data.get('description') or data.get('message') or '', MESSAGE_MAX, multiline=True)
    fields['description'] = message
    bad = []
    if not fields['name']:
        bad.append('name')
    if not fields['email']:
        bad.append('email')
    if len(message) < MESSAGE_MIN:
        bad.append('description')
    if cfg.get('require_consent') and not is_truthy(data.get('consent')):
        bad.append('consent')
    fields['lang'] = fields['lang'].lower() if fields['lang'].lower() in ('en', 'fr', 'es') else 'en'
    return fields, bad


# ============================================================
# E-MAILS
# ============================================================
LABELS = [('name', 'Name'), ('email', 'Email'), ('country', 'Country'), ('phone', 'Phone / WhatsApp'),
          ('method_pref', 'Preferred contact'), ('service', 'Service'), ('budget', 'Budget'),
          ('timeline', 'Timeline'), ('lang', 'Language'), ('page', 'Page')]


def build_owner_email(cfg, f):
    subject = f"[{cfg['label']}] {f['service'] or 'New request'} — {f['name']}"
    lines = [f"{label}: {f[key] or '-'}" for key, label in LABELS]
    text = f"New message from {cfg['label']}\n\n" + '\n'.join(lines) + f"\n\nMessage:\n{f['description']}\n\n" \
           "Reply to this email to answer the client directly."
    rows = ''.join(
        f'<tr><td style="padding:6px 14px 6px 0;color:#666;white-space:nowrap;vertical-align:top">{html.escape(label)}</td>'
        f'<td style="padding:6px 0;color:#111">{html.escape(f[key] or "-")}</td></tr>' for key, label in LABELS)
    body = (f'<div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px;color:#111">'
            f'<h2 style="margin:0 0 4px;font-size:20px">New message</h2>'
            f'<p style="margin:0 0 18px;color:#666;font-size:14px">{html.escape(cfg["label"])}</p>'
            f'<table style="border-collapse:collapse;font-size:15px;width:100%">{rows}</table>'
            f'<h3 style="margin:22px 0 8px;font-size:16px">Message</h3>'
            f'<p style="white-space:pre-wrap;line-height:1.55;margin:0 0 20px;padding:14px;background:#f4f6f5;border-radius:8px">'
            f'{html.escape(f["description"])}</p>'
            f'<p style="color:#666;font-size:13px;margin:0">Reply to this email to answer the client directly.</p></div>')
    return subject, text, body


AUTOREPLY = {
    'en': ("We received your message", "Hi {name}, thank you for contacting {label}. We received your request and will reply soon, "
           "usually within one to two business days."),
    'fr': ("Nous avons bien reçu votre message", "Bonjour {name}, merci d'avoir contacté {label}. Nous avons bien reçu votre demande "
           "et nous vous répondrons rapidement, en général sous un à deux jours ouvrés."),
    'es': ("Hemos recibido su mensaje", "Hola {name}, gracias por contactar con {label}. Hemos recibido su solicitud y le "
           "responderemos pronto, normalmente en uno o dos días laborables."),
}


def build_autoreply(cfg, f):
    title, intro = AUTOREPLY.get(f['lang'], AUTOREPLY['en'])
    intro = intro.format(name=f['name'], label=cfg['label'])
    text = f"{intro}\n\n— {cfg['label']}"
    body = (f'<div style="font-family:Arial,sans-serif;max-width:480px;margin:0 auto;padding:24px;color:#111">'
            f'<h2 style="margin:0 0 12px;font-size:20px">{html.escape(title)}</h2>'
            f'<p style="line-height:1.55;margin:0 0 18px">{html.escape(intro)}</p>'
            f'<p style="color:#555;font-size:13px;margin:0">— {html.escape(cfg["label"])}</p></div>')
    return title, text, body


# ============================================================
# BASE DE DONNÉES (facultative : un échec ici n'empêche jamais l'e-mail)
# ============================================================
_table_ready = False


def ensure_table():
    global _table_ready
    if _table_ready:
        return True
    try:
        from models_core import db
        from models_forms import FormSubmission
        FormSubmission.__table__.create(db.engine, checkfirst=True)
        _table_ready = True
    except Exception as exc:
        logger.warning('forms: table form_submissions indisponible (%s)', type(exc).__name__)
    return _table_ready


def save_submission(site, f, ip_hash, ua, raw):
    try:
        if not ensure_table():
            return None
        from models_core import db
        from models_forms import FormSubmission
        row = FormSubmission(site=site, name=f['name'], email=f['email'], lang=f['lang'], ip_hash=ip_hash,
                             user_agent=clean_text(ua, 300), status='received',
                             payload=json.dumps({k: v for k, v in f.items()}, ensure_ascii=False))
        db.session.add(row)
        db.session.commit()
        return row.id
    except Exception as exc:
        logger.warning('forms: enregistrement impossible (%s)', type(exc).__name__)
        try:
            from models_core import db
            db.session.rollback()
        except Exception:
            pass
        return None


def mark_submission(row_id, status, error=''):
    if not row_id:
        return
    try:
        from models_core import db
        from models_forms import FormSubmission
        row = db.session.get(FormSubmission, row_id)
        if row:
            row.status, row.error = status, clean_text(error, 300)
            db.session.commit()
    except Exception:
        try:
            from models_core import db
            db.session.rollback()
        except Exception:
            pass


# ============================================================
# CORS + RÉPONSES
# ============================================================
def _origin():
    return (request.headers.get('Origin') or '').strip().rstrip('/')


def _allowed_origins_any():
    out = []
    for key in _site_keys():
        out += site_config(key)['origins']
    return out


def _reply(payload, status, origin=None):
    resp = make_response(jsonify(payload), status)
    resp.headers['Cache-Control'] = 'no-store'
    if origin:
        resp.headers['Access-Control-Allow-Origin'] = origin
        resp.headers['Vary'] = 'Origin'
        resp.headers['Access-Control-Allow-Methods'] = 'POST, GET, OPTIONS'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type, Accept'
        resp.headers['Access-Control-Max-Age'] = '86400'
    return resp


# ============================================================
# ROUTES
# ============================================================
@studio_contact_bp.route('/api/forms/ping', methods=['GET', 'OPTIONS'])
def forms_ping():
    origin = _origin()
    return _reply({'ok': True}, 200, origin if origin in _allowed_origins_any() else None)


@studio_contact_bp.route('/api/forms/<site>/contact', methods=['POST', 'OPTIONS'])
def forms_contact(site):
    cfg = site_config(site)
    if not cfg:
        return _reply({'ok': False, 'error': 'unknown_site'}, 404)
    origin = _origin()
    allowed = origin in cfg['origins']
    if request.method == 'OPTIONS':
        return _reply({'ok': True}, 204 if allowed else 403, origin if allowed else None)
    if origin and not allowed:
        return _reply({'ok': False, 'error': 'origin_not_allowed'}, 403)
    if not origin and _env('FORMS_ALLOW_NO_ORIGIN', '0').lower() not in _TRUE:
        return _reply({'ok': False, 'error': 'origin_required'}, 403)
    cors = origin if allowed else None

    if (request.content_length or 0) > MAX_BODY_BYTES:
        return _reply({'ok': False, 'error': 'too_large'}, 413, cors)
    data = parse_payload(request)

    # Piège anti-robot : on répond « ok » pour ne rien révéler, et on n'envoie rien.
    if clean_text(data.get('website', ''), 200):
        return _reply({'ok': True}, 200, cors)

    ip = client_ip()
    if not limiter.allow('global', cfg['key'], _int_env('FORMS_RATE_GLOBAL', 120), 3600) or \
            not limiter.allow('ip', ip, _int_env('FORMS_RATE_IP', 5), 600):
        return _reply({'ok': False, 'error': 'rate_limited'}, 429, cors)

    fields, bad = validate(data, cfg)
    if bad:
        return _reply({'ok': False, 'error': 'invalid', 'fields': bad}, 400, cors)
    if not limiter.allow('email', fields['email'], _int_env('FORMS_RATE_EMAIL', 3), 3600):
        return _reply({'ok': False, 'error': 'rate_limited'}, 429, cors)

    if not cfg['to']:
        logger.error("forms: aucune adresse de réception (FORMS_%s_TO / FORMS_DEFAULT_TO / ADMIN_EMAIL)", cfg['key'].upper())
        return _reply({'ok': False, 'error': 'not_configured'}, 503, cors)

    row_id = save_submission(cfg['key'], fields, hash_ip(ip), request.headers.get('User-Agent', ''), data)

    import mailer
    subject, text, body = build_owner_email(cfg, fields)
    sent = mailer.send_mail(cfg['to'], subject, text, body, reply_to=fields['email'])
    if not sent:
        mark_submission(row_id, 'failed', 'mail_send_failed')
        logger.error('forms: e-mail non envoyé (site=%s, id=%s)', cfg['key'], row_id)
        return _reply({'ok': False, 'error': 'mail_failed'}, 502, cors)
    mark_submission(row_id, 'sent')

    if cfg['autoreply']:
        try:
            a_subject, a_text, a_body = build_autoreply(cfg, fields)
            mailer.send_mail(fields['email'], a_subject, a_text, a_body)
        except Exception as exc:    # l'accusé de réception ne doit jamais faire échouer la demande
            logger.warning('forms: accusé de réception non envoyé (%s)', type(exc).__name__)
    return _reply({'ok': True}, 200, cors)

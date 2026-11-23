"""
account_moderation.py - Suspension de comptes (motif + levée automatique) et envoi d'e-mails par l'admin

Ce module est autonome (tables créées au démarrage, rien à migrer à la main).

SUSPENSION
  - L'admin suspend un compte depuis le dashboard : motif (texte), date/heure de levée automatique (facultative),
    notification par e-mail (facultative).
  - L'utilisateur suspendu SE CONNECTE normalement, puis est redirigé vers /suspended (seule page accessible) ; il y voit : motif, date de fin, compte à rebours,
    formulaire pour contacter l'équipe (le message arrive dans l'onglet « User Messages » de l'admin).
  - Levée automatique : un balayeur (thread, toutes les 60 s) + une vérification à chaque connexion/requête.
  - La suspension est appliquée par un garde (before_request) qui lit la table `user_suspensions` : elle tient même si un
    login GitHub/GitLab remet `users.is_active` à True (ce que fait create_or_update_user).

E-MAILS ADMIN
  - Envoi à TOUS les utilisateurs ou à une sélection, avec option « notification dans la plateforme ».
  - Envoi en arrière-plan (thread) avec suivi de progression ; historique dans `admin_broadcasts`.
  - Utilise mailer.send_mail (Resend / Brevo / SMTP déjà configurés).

Routes publiques : GET /suspended · GET /api/suspension/status · POST /api/suspension/contact
Routes admin (JSON) : /admin/api/moderation/* · /admin/api/broadcasts* · /admin/api/users/<id>/suspension*
"""

import html
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from functools import wraps

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, session

from models import db, User, ContactMessage

logger = logging.getLogger(__name__)

MAX_REASON = 2000
MAX_BROADCAST_RECIPIENTS = 5000
SEND_DELAY_SECONDS = 0.12            # ~8 e-mails/s : reste sous les limites des fournisseurs
GUARD_INTERVAL_SECONDS = 30          # une session est revérifiée au plus toutes les 30 s
SWEEP_INTERVAL_SECONDS = 60

moderation_public_bp = Blueprint('moderation_public', __name__)
moderation_admin_bp = Blueprint('moderation_admin', __name__, url_prefix='/admin/api')


# ============================================================
# MODÈLES
# ============================================================
class UserSuspension(db.Model):
    __tablename__ = 'user_suspensions'
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    reason = db.Column(db.Text, nullable=True)
    suspended_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    suspended_until = db.Column(db.DateTime, nullable=True)          # NULL = jusqu'à levée manuelle (UTC)
    suspended_by = db.Column(db.Integer, nullable=True)
    notify_user = db.Column(db.Boolean, default=False)
    active = db.Column(db.Boolean, default=True, nullable=False, index=True)
    lifted_at = db.Column(db.DateTime, nullable=True)
    lifted_by = db.Column(db.Integer, nullable=True)
    lift_kind = db.Column(db.String(10), nullable=True)               # 'manual' | 'auto'


class AdminBroadcast(db.Model):
    __tablename__ = 'admin_broadcasts'
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    subject = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    audience = db.Column(db.String(10), nullable=False, default='all')     # 'all' | 'selected'
    send_email = db.Column(db.Boolean, default=True)
    in_app = db.Column(db.Boolean, default=False)
    total = db.Column(db.Integer, default=0)
    sent = db.Column(db.Integer, default=0)
    failed = db.Column(db.Integer, default=0)
    skipped = db.Column(db.Integer, default=0)
    status = db.Column(db.String(12), default='running')                   # running | done | interrupted
    created_by = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    finished_at = db.Column(db.DateTime, nullable=True)


# ============================================================
# OUTILS
# ============================================================
def _iso(dt):
    return (dt.isoformat() + 'Z') if dt else None


def _parse_until(value):
    """ISO 8601 (avec ou sans 'Z' / décalage) -> datetime UTC naïf, ou None. Lève ValueError si invalide."""
    if value in (None, ''):
        return None
    text = str(value).strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is not None:
        from datetime import timezone
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _user_email(user):
    return (user.custom_email or user.email or '').strip()


def _deliverable(email):
    e = (email or '').strip().lower()
    return bool(e) and '@' in e and 'noreply' not in e and 'no-reply' not in e


def _first_name(user):
    name = (user.name or user.username or '').strip()
    return name.split(' ')[0] if name else ''


def _base_url():
    try:
        return (current_app.config.get('OAUTH_REDIRECT_BASE') or request.url_root).rstrip('/')
    except Exception:
        return ''


def _suspension_dict(s, user=None):
    d = {
        'id': s.id, 'user_id': s.user_id, 'reason': s.reason or '',
        'suspended_at': _iso(s.suspended_at), 'suspended_until': _iso(s.suspended_until),
        'active': bool(s.active), 'notify_user': bool(s.notify_user),
        'lifted_at': _iso(s.lifted_at), 'lift_kind': s.lift_kind,
    }
    if user is not None:
        d.update({'user_name': user.name or user.username or '', 'user_email': _user_email(user)})
    return d


# ============================================================
# E-MAILS (texte + HTML sobre)
# ============================================================
def _text_to_html(text, first_name=''):
    """Texte brut -> HTML sûr (échappé), paragraphes, liens http(s) cliquables."""
    safe = html.escape((text or '').replace('{name}', first_name or ''))
    safe = re.sub(r'(https?://[^\s<]+)', r'<a href="\1" style="color:#111;text-decoration:underline">\1</a>', safe)
    paragraphs = [p.strip() for p in re.split(r'\n\s*\n', safe) if p.strip()]
    return ''.join(f'<p style="line-height:1.6;margin:0 0 16px">{p.replace(chr(10), "<br>")}</p>' for p in paragraphs)


def _wrap_email(title, inner_html, footer):
    try:
        import mailer
        logo = mailer._logo_html()
    except Exception:
        logo = ''
    return (f'<div style="font-family:Inter,Arial,sans-serif;max-width:520px;margin:0 auto;padding:24px;color:#111">'
            f'{logo}<h2 style="margin:0 0 16px;font-size:20px">{html.escape(title)}</h2>{inner_html}'
            f'<p style="line-height:1.5;color:#777;font-size:12px;margin:24px 0 0;border-top:1px solid #e5e5e5;padding-top:14px">'
            f'{html.escape(footer)}</p></div>')


def _send_broadcast_email(user, subject, body):
    import mailer
    first = _first_name(user)
    text = (body or '').replace('{name}', first or '')
    inner = _text_to_html(body, first)
    page = _wrap_email(subject, inner, 'You receive this message because you have an account on Mindus Forge.')
    return mailer.send_mail(_user_email(user), subject, text, page)


def _send_suspension_email(user, reason, until, base_url):
    try:
        import mailer
        if not mailer.is_configured() or not _deliverable(_user_email(user)):
            return False
        first = _first_name(user) or 'there'
        until_txt = until.strftime('%Y-%m-%d %H:%M UTC') if until else 'until our team lifts it'
        reason_txt = reason or 'No reason was provided.'
        link = f'{base_url}/suspended' if base_url else ''
        text = (f"Hi {first},\n\nYour Mindus Forge account has been suspended.\n\nReason: {reason_txt}\nSuspension ends: {until_txt}\n\n"
                f"Sign in to see the details and contact our team: {link}")
        inner = (f'<p style="line-height:1.6;margin:0 0 16px">Hi {html.escape(first)}, your Mindus Forge account has been suspended.</p>'
                 f'<p style="line-height:1.6;margin:0 0 6px"><b>Reason</b></p>'
                 f'<p style="line-height:1.6;margin:0 0 16px;padding:12px;background:#f4f4f4;border-radius:6px">{html.escape(reason_txt).replace(chr(10), "<br>")}</p>'
                 f'<p style="line-height:1.6;margin:0 0 16px"><b>Suspension ends:</b> {html.escape(until_txt)}</p>'
                 + (f'<p style="margin:0 0 8px"><a href="{html.escape(link)}" style="background:#111;color:#fff;text-decoration:none;'
                    f'padding:12px 20px;border-radius:4px;font-weight:700;display:inline-block">See details and contact us</a></p>' if link else ''))
        page = _wrap_email('Your account has been suspended', inner, 'Mindus Forge')
        return mailer.send_mail(_user_email(user), 'Your account has been suspended · Mindus Forge', text, page)
    except Exception as e:
        logger.error(f"moderation: e-mail de suspension non envoyé: {e}")
        return False


def _send_reinstated_email(user, base_url):
    try:
        import mailer
        if not mailer.is_configured() or not _deliverable(_user_email(user)):
            return False
        first = _first_name(user) or 'there'
        link = f'{base_url}/connect' if base_url else ''
        text = f"Hi {first},\n\nYour Mindus Forge account has been reinstated. You can sign in again: {link}"
        inner = (f'<p style="line-height:1.6;margin:0 0 16px">Hi {html.escape(first)}, your account has been reinstated. You can sign in again.</p>'
                 + (f'<p style="margin:0"><a href="{html.escape(link)}" style="background:#111;color:#fff;text-decoration:none;padding:12px 20px;'
                    f'border-radius:4px;font-weight:700;display:inline-block">Sign in</a></p>' if link else ''))
        return mailer.send_mail(_user_email(user), 'Your account has been reinstated · Mindus Forge', text,
                                _wrap_email('Your account has been reinstated', inner, 'Mindus Forge'))
    except Exception as e:
        logger.error(f"moderation: e-mail de réactivation non envoyé: {e}")
        return False


# ============================================================
# LOGIQUE DE SUSPENSION
# ============================================================
def _lift(row, by=None, kind='manual', base_url=''):
    """Lève une suspension (commit inclus). Réactive le compte sauf s'il est « restreint » par ailleurs."""
    row.active = False
    row.lifted_at = datetime.utcnow()
    row.lifted_by = by
    row.lift_kind = kind
    user = db.session.get(User, row.user_id)
    if user is not None and not user.is_restricted:
        user.is_active = True
    db.session.commit()
    if row.notify_user and user is not None:
        _send_reinstated_email(user, base_url)
    logger.info(f"✅ Suspension levée ({kind}) : user_id={row.user_id}")


def lift_expired(base_url=''):
    """Lève toutes les suspensions dont la date de fin est passée. Retourne le nombre levé."""
    try:
        rows = UserSuspension.query.filter(
            UserSuspension.active.is_(True), UserSuspension.suspended_until.isnot(None),
            UserSuspension.suspended_until <= datetime.utcnow()).all()
        for r in rows:
            _lift(r, kind='auto', base_url=base_url)
        return len(rows)
    except Exception as e:
        db.session.rollback()
        logger.error(f"moderation.lift_expired: {type(e).__name__}: {e}")
        return 0


def active_suspension(user_id):
    """Suspension active de l'utilisateur, ou None. Lève automatiquement celle qui est arrivée à échéance."""
    try:
        row = (UserSuspension.query.filter_by(user_id=user_id, active=True)
               .order_by(UserSuspension.id.desc()).first())
        if row is None:
            return None
        if row.suspended_until is not None and row.suspended_until <= datetime.utcnow():
            _lift(row, kind='auto', base_url=_base_url())
            return None
        return row
    except Exception as e:
        db.session.rollback()
        logger.error(f"moderation.active_suspension: {type(e).__name__}: {e}")
        return None


def suspension_for_login(user):
    """Suspension à appliquer à un compte INACTIF qui se connecte (mot de passe correct), ou None si le compte reste bloqué.
    - suspension enregistrée et active -> elle ;
    - compte désactivé AVANT ce module (ancien bouton « suspendre », sans motif) et non « restreint » -> une suspension
      sans motif est créée, pour que l'utilisateur voie la page /suspended au lieu de « compte désactivé » ;
    - compte restreint (blocage complet) -> None : connexion refusée comme avant."""
    try:
        row = active_suspension(user.id)
        if row is not None:
            return row
        db.session.refresh(user)
        if user.is_active is False and not user.is_restricted:
            row = UserSuspension(user_id=user.id, reason='', suspended_until=None, suspended_by=None,
                                 notify_user=False, active=True, suspended_at=datetime.utcnow())
            db.session.add(row)
            db.session.commit()
            logger.info(f"ℹ️ Ancienne désactivation convertie en suspension : user_id={user.id}")
            return row
    except Exception as e:
        db.session.rollback()
        logger.error(f"suspension_for_login: {type(e).__name__}: {e}")
    return None


def sync_legacy_suspensions():
    """Crée une suspension (sans motif) pour chaque compte désactivé, non restreint, qui n'en a pas encore.
    C'est le cas des comptes désactivés par l'ancien bouton, par la case « Active » du formulaire d'édition ou par
    l'ancienne route /suspend : sans cet enregistrement ils n'apparaissaient pas dans l'onglet Suspensions."""
    try:
        from sqlalchemy import select
        with_row = select(UserSuspension.user_id).where(UserSuspension.active.is_(True))
        users = (User.query.filter(User.is_active.is_(False),
                                   db.or_(User.is_restricted.is_(False), User.is_restricted.is_(None)),
                                   ~User.id.in_(with_row)).all())
        for u in users:
            db.session.add(UserSuspension(user_id=u.id, reason='', suspended_until=None, suspended_by=None,
                                          notify_user=False, active=True, suspended_at=datetime.utcnow()))
        if users:
            db.session.commit()
            logger.info(f"ℹ️ {len(users)} ancienne(s) désactivation(s) convertie(s) en suspension")
        return len(users)
    except Exception as e:
        db.session.rollback()
        logger.error(f"sync_legacy_suspensions: {type(e).__name__}: {e}")
        return 0


def suspend_account(user_id, admin_id=None, reason='', until=None, notify=False):
    """Suspension « simple » utilisée par les anciennes routes admin. Retourne (ok, message_erreur)."""
    user = db.session.get(User, user_id)
    if user is None:
        return False, 'User not found'
    if admin_id is not None and user_id == admin_id:
        return False, 'You cannot suspend your own account'
    try:
        from handlers import is_super_admin
        if is_super_admin(user_id):
            return False, 'The super admin account cannot be suspended'
    except Exception:
        pass
    if user.is_restricted:
        return True, None           # compte « restreint » (blocage complet) : ce n'est pas une suspension
    try:
        row = UserSuspension.query.filter_by(user_id=user_id, active=True).first()
        if row is None:
            db.session.add(UserSuspension(user_id=user_id, reason=reason or '', suspended_until=until, suspended_by=admin_id,
                                          notify_user=bool(notify), active=True, suspended_at=datetime.utcnow()))
        user.is_active = False
        db.session.commit()
        return True, None
    except Exception as e:
        db.session.rollback()
        logger.error(f"suspend_account: {type(e).__name__}: {e}")
        return False, 'Could not suspend this account'


def lift_account(user_id, admin_id=None):
    """Lève toutes les suspensions actives d'un compte et le réactive (sauf s'il est « restreint »). Retourne le nombre levé."""
    rows = UserSuspension.query.filter_by(user_id=user_id, active=True).all()
    for r in rows:
        _lift(r, by=admin_id, kind='manual', base_url=_base_url())
    if not rows:
        user = db.session.get(User, user_id)
        if user is not None and not user.is_restricted and user.is_active is False:
            user.is_active = True
            db.session.commit()
    return len(rows)


def login_target(user, default='/dashboard'):
    """Page d'arrivée après une connexion réussie : /suspended si le compte est suspendu, sinon `default`."""
    try:
        if suspension_for_login(user) is not None:
            return '/suspended'
    except Exception as e:
        logger.error(f"login_target: {type(e).__name__}: {e}")
    return default


def moderation_before_login(user):
    """Appelé par email_auth AVANT le test is_active : si la suspension est échue, le compte est réactivé."""
    try:
        if user.is_active is False:
            active_suspension(user.id)
            db.session.refresh(user)
    except Exception as e:
        db.session.rollback()
        logger.error(f"moderation_before_login: {e}")


# ============================================================
# GARDE (before_request) + BALAYEUR
# ============================================================
_EXEMPT_PREFIXES = ('/static/', '/suspended', '/api/suspension/', '/logout', '/connect', '/auth/', '/favicon', '/robots.txt',
                    '/health', '/set-language', '/api/translate')
_sweeper_started = False
_sweeper_lock = threading.Lock()


def _sweeper_loop(app):
    base = (app.config.get('OAUTH_REDIRECT_BASE') or '').rstrip('/')
    while True:
        time.sleep(SWEEP_INTERVAL_SECONDS)
        try:
            with app.app_context():
                lift_expired(base_url=base)
        except Exception as e:
            logger.error(f"moderation sweeper: {e}")


def _ensure_sweeper(app):
    global _sweeper_started
    if _sweeper_started:
        return
    with _sweeper_lock:
        if _sweeper_started:
            return
        threading.Thread(target=_sweeper_loop, args=(app,), name='suspension-sweeper', daemon=True).start()
        _sweeper_started = True


def _wants_json():
    return request.path.startswith('/api/') or request.path.startswith('/admin/api/') or \
        'application/json' in (request.headers.get('Accept', '') or '') and 'text/html' not in (request.headers.get('Accept', '') or '')


def _guard():
    path = request.path
    if path.startswith(_EXEMPT_PREFIXES):
        return None
    uid = session.get('user_id')
    if not uid:
        return None
    now = time.time()
    if session.get('_mod_uid') == uid and now - session.get('_mod_chk', 0) < GUARD_INTERVAL_SECONDS:
        return None
    row = active_suspension(uid)
    if row is None:
        # Compte désactivé avant ce module (sans enregistrement) : converti en suspension pour être bloqué ET listé.
        try:
            user = db.session.get(User, uid)
            if user is not None and user.is_active is False and not user.is_restricted:
                row = suspension_for_login(user)
        except Exception:
            db.session.rollback()
    if row is None:
        session['_mod_uid'] = uid
        session['_mod_chk'] = now
        return None
    # Compte suspendu : la session (connexion) est conservée, mais seule la page /suspended est accessible.
    try:
        user = db.session.get(User, uid)
        if user is not None and user.is_active:
            user.is_active = False          # remis à False (un login GitHub/GitLab le force à True)
            db.session.commit()
    except Exception:
        db.session.rollback()
    session['_mod_uid'] = uid
    session['_mod_chk'] = 0                 # revérifié à chaque requête tant que le compte est suspendu
    if _wants_json():
        return jsonify({'success': False, 'error': 'account_suspended', 'redirect': '/suspended'}), 403
    return redirect('/suspended')


# ============================================================
# PAGES / API PUBLIQUES (utilisateur suspendu)
# ============================================================
def _suspended_subject():
    uid = session.get('user_id')
    if not uid:
        return None, None, None
    user = db.session.get(User, uid)
    if user is None:
        return None, None, None
    return user, active_suspension(uid), uid


@moderation_public_bp.route('/logout')
def logout_alias():
    """Alias : /logout n'existait pas (404) ; la vraie route est /auth/logout."""
    session.clear()
    return redirect('/')


@moderation_public_bp.route('/suspended')
def suspended_page():
    try:
        user, row, uid = _suspended_subject()
        state = 'unknown'
        data = {}
        if user is not None:
            if row is not None:
                state = 'suspended'
                data = _suspension_dict(row)
            else:
                state = 'lifted'
        resp = render_template('suspended.html', state=state, name=(user.name or user.username or '') if user else '',
                               suspension=data)
        return resp, 200, {'Cache-Control': 'no-store'}
    except Exception as e:
        db.session.rollback()
        logger.error(f"suspended_page: {e}")
        return render_template('suspended.html', state='unknown', name='', suspension={}), 200


@moderation_public_bp.route('/api/suspension/status')
def suspension_status():
    try:
        user, row, uid = _suspended_subject()
        if user is None:
            return jsonify({'success': True, 'state': 'unknown'})
        if row is None:
            return jsonify({'success': True, 'state': 'lifted'})
        return jsonify({'success': True, 'state': 'suspended', 'suspension': _suspension_dict(row)})
    except Exception as e:
        db.session.rollback()
        logger.error(f"suspension_status: {e}")
        return jsonify({'success': False, 'error': 'server_error'}), 500


@moderation_public_bp.route('/api/suspension/contact', methods=['POST'])
def suspension_contact():
    """Message d'un utilisateur suspendu : arrive dans l'onglet « User Messages » de l'admin."""
    try:
        user, row, uid = _suspended_subject()
        if user is None or row is None:
            return jsonify({'success': False, 'error': 'not_suspended'}), 403
        data = request.get_json(silent=True) or {}
        message = str(data.get('message', '')).strip()
        subject = str(data.get('subject', '')).strip()[:150] or 'Suspension appeal'
        if len(message) < 10:
            return jsonify({'success': False, 'error': 'message_too_short'}), 400
        if len(message) > 5000:
            return jsonify({'success': False, 'error': 'message_too_long'}), 400
        since = datetime.utcnow() - timedelta(hours=1)
        recent = ContactMessage.query.filter(ContactMessage.user_id == uid, ContactMessage.created_at >= since,
                                             ContactMessage.subject.like('[Suspended]%')).count()
        if recent >= 3:
            return jsonify({'success': False, 'error': 'rate_limited'}), 429
        ip = request.headers.get('X-Forwarded-For', request.remote_addr) or ''
        ip = ip.split(',')[0].strip()[:45]
        msg = ContactMessage(name=(user.name or user.username or 'User')[:255], email=(_user_email(user) or 'unknown@invalid')[:255],
                             subject=f'[Suspended] {subject}'[:255], message=message, status='unread', user_id=uid,
                             ip_address=ip, user_agent=(request.headers.get('User-Agent', '') or '')[:500], created_at=datetime.utcnow())
        db.session.add(msg)
        db.session.commit()
        try:
            from models import AuthorizedAdmin
            from notification_handlers import create_contact_message_notification
            ids = [a.user_id for a in AuthorizedAdmin.query.filter_by(is_active=True).all()]
            if ids:
                create_contact_message_notification(ids, msg.id, msg.name, msg.subject)
        except Exception as e:
            logger.warning(f"suspension_contact: notification admin non créée: {e}")
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        logger.error(f"suspension_contact: {type(e).__name__}: {e}")
        return jsonify({'success': False, 'error': 'server_error'}), 500


# ============================================================
# API ADMIN
# ============================================================
def _admin_allowed(uid):
    """Même contrôle que le reste du dashboard admin (handlers.is_authorized_admin), mais :
    - réessaie après un rollback (is_authorized_admin renvoie False sur la moindre erreur de base de données) ;
    - écrit dans les logs la raison exacte d'un refus, pour pouvoir la corriger."""
    from handlers import is_authorized_admin
    for _ in range(2):
        try:
            db.session.rollback()
        except Exception:
            pass
        try:
            if is_authorized_admin(uid):
                return True
        except Exception as e:
            logger.error(f"moderation: is_authorized_admin a échoué: {type(e).__name__}: {e}")
    try:
        import os
        u = db.session.get(User, uid)
        logger.warning(f"moderation: accès admin refusé user_id={uid} "
                       f"email={(u.custom_email or u.email) if u else None!r} is_admin={getattr(u, 'is_admin', None)} "
                       f"ADMIN_EMAIL_defini={bool(os.environ.get('ADMIN_EMAIL', '').strip())}")
    except Exception:
        db.session.rollback()
    return False


def _admin_api(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        try:
            db.session.rollback()
        except Exception:
            pass
        uid = session.get('user_id')
        if not uid:
            return jsonify({'success': False, 'error': 'Authentication required'}), 401
        from handlers import is_admin_session_valid
        if not _admin_allowed(uid):
            return jsonify({'success': False, 'error': 'Admin access required'}), 403
        if not is_admin_session_valid(uid):
            return jsonify({'success': False, 'error': 'Admin session expired'}), 401
        return f(*args, **kwargs)
    return wrapper


@moderation_admin_bp.route('/users/<int:user_id>/suspension', methods=['POST'])
@_admin_api
def admin_suspend(user_id):
    """Suspend un compte. Body : {reason, until (ISO 8601, facultatif), notify (bool)}"""
    try:
        data = request.get_json(silent=True) or {}
        admin_id = session.get('user_id')
        if user_id == admin_id:
            return jsonify({'success': False, 'error': 'You cannot suspend your own account'}), 400
        user = db.session.get(User, user_id)
        if user is None:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        from handlers import is_super_admin
        if is_super_admin(user_id):
            return jsonify({'success': False, 'error': 'The super admin account cannot be suspended'}), 400
        reason = str(data.get('reason', '')).strip()
        if len(reason) > MAX_REASON:
            return jsonify({'success': False, 'error': f'The reason is limited to {MAX_REASON} characters'}), 400
        try:
            until = _parse_until(data.get('until'))
        except ValueError:
            return jsonify({'success': False, 'error': 'Invalid end date'}), 400
        if until is not None and until <= datetime.utcnow() + timedelta(seconds=30):
            return jsonify({'success': False, 'error': 'The end date must be in the future'}), 400

        for old in UserSuspension.query.filter_by(user_id=user_id, active=True).all():
            old.active = False
            old.lifted_at = datetime.utcnow()
            old.lifted_by = admin_id
            old.lift_kind = 'manual'
        row = UserSuspension(user_id=user_id, reason=reason, suspended_until=until, suspended_by=admin_id,
                             notify_user=bool(data.get('notify')), active=True, suspended_at=datetime.utcnow())
        db.session.add(row)
        user.is_active = False
        db.session.commit()
        emailed = _send_suspension_email(user, reason, until, _base_url()) if row.notify_user else False
        logger.info(f"⛔ Compte suspendu : user_id={user_id} par admin {admin_id} (fin: {until})")
        return jsonify({'success': True, 'suspension': _suspension_dict(row, user), 'emailed': bool(emailed)})
    except Exception as e:
        db.session.rollback()
        logger.error(f"admin_suspend: {type(e).__name__}: {e}")
        return jsonify({'success': False, 'error': 'Could not suspend this account'}), 500


@moderation_admin_bp.route('/users/<int:user_id>/suspension', methods=['PUT'])
@_admin_api
def admin_update_suspension(user_id):
    """Modifie le motif et/ou la date de levée automatique. Body : {reason?, until? (null = pas de date)}"""
    try:
        data = request.get_json(silent=True) or {}
        row = (UserSuspension.query.filter_by(user_id=user_id, active=True).order_by(UserSuspension.id.desc()).first())
        if row is None:
            return jsonify({'success': False, 'error': 'No active suspension for this user'}), 404
        if 'reason' in data:
            reason = str(data.get('reason') or '').strip()
            if len(reason) > MAX_REASON:
                return jsonify({'success': False, 'error': f'The reason is limited to {MAX_REASON} characters'}), 400
            row.reason = reason
        if 'until' in data:
            try:
                until = _parse_until(data.get('until'))
            except ValueError:
                return jsonify({'success': False, 'error': 'Invalid end date'}), 400
            if until is not None and until <= datetime.utcnow() + timedelta(seconds=30):
                return jsonify({'success': False, 'error': 'The end date must be in the future'}), 400
            row.suspended_until = until
        db.session.commit()
        return jsonify({'success': True, 'suspension': _suspension_dict(row)})
    except Exception as e:
        db.session.rollback()
        logger.error(f"admin_update_suspension: {e}")
        return jsonify({'success': False, 'error': 'Could not update this suspension'}), 500


@moderation_admin_bp.route('/users/<int:user_id>/suspension/lift', methods=['POST'])
@_admin_api
def admin_lift(user_id):
    try:
        user = db.session.get(User, user_id)
        if user is None:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        lifted = lift_account(user_id, session.get('user_id'))
        return jsonify({'success': True, 'lifted': lifted})
    except Exception as e:
        db.session.rollback()
        logger.error(f"admin_lift: {e}")
        return jsonify({'success': False, 'error': 'Could not lift this suspension'}), 500


@moderation_admin_bp.route('/moderation/suspensions', methods=['GET'])
@_admin_api
def admin_list_suspensions():
    """Suspensions actives (et les 30 dernières levées) avec infos utilisateur."""
    try:
        lift_expired(base_url=_base_url())
        sync_legacy_suspensions()
        actives = UserSuspension.query.filter_by(active=True).order_by(UserSuspension.suspended_at.desc()).limit(500).all()
        recent = (UserSuspension.query.filter_by(active=False).order_by(UserSuspension.lifted_at.desc()).limit(30).all())
        ids = {r.user_id for r in actives + recent}
        users = {u.id: u for u in User.query.filter(User.id.in_(ids)).all()} if ids else {}
        return jsonify({'success': True,
                        'active': [_suspension_dict(r, users.get(r.user_id)) for r in actives],
                        'history': [_suspension_dict(r, users.get(r.user_id)) for r in recent],
                        'server_time': _iso(datetime.utcnow())})
    except Exception as e:
        db.session.rollback()
        logger.error(f"admin_list_suspensions: {e}")
        return jsonify({'success': False, 'error': 'Could not load suspensions'}), 500


@moderation_admin_bp.route('/moderation/users', methods=['GET'])
@_admin_api
def admin_pick_users():
    """Recherche d'utilisateurs pour choisir les destinataires. ?q=&limit="""
    try:
        q = (request.args.get('q') or '').strip()
        limit = max(1, min(int(request.args.get('limit', 30)), 100))
        query = User.query
        if q:
            term = f'%{q}%'
            query = query.filter(db.or_(User.email.ilike(term), User.name.ilike(term), User.username.ilike(term),
                                        User.custom_email.ilike(term)))
        users = query.order_by(User.created_at.desc()).limit(limit).all()
        return jsonify({'success': True, 'users': [
            {'id': u.id, 'name': u.name or u.username or '', 'email': _user_email(u),
             'deliverable': _deliverable(_user_email(u)), 'is_active': bool(u.is_active)} for u in users]})
    except Exception as e:
        db.session.rollback()
        logger.error(f"admin_pick_users: {e}")
        return jsonify({'success': False, 'error': 'Could not load users'}), 500


def _recipients(audience, user_ids):
    """Liste (dédoublonnée par e-mail) des utilisateurs à contacter + nombre ignoré (sans e-mail valide)."""
    if audience == 'selected':
        ids = [int(i) for i in user_ids if str(i).isdigit()][:MAX_BROADCAST_RECIPIENTS]
        users = User.query.filter(User.id.in_(ids)).all() if ids else []
    else:
        suspended = {r.user_id for r in UserSuspension.query.filter_by(active=True).all()}
        users = [u for u in User.query.filter(User.is_active.is_(True)).order_by(User.id).all() if u.id not in suspended]
    seen, out, skipped = set(), [], 0
    for u in users:
        key = _user_email(u).lower()
        if not _deliverable(key) or key in seen:
            skipped += 1
            continue
        seen.add(key)
        out.append(u)
    return out, skipped


@moderation_admin_bp.route('/broadcasts/audience', methods=['GET'])
@_admin_api
def admin_audience():
    try:
        users, skipped = _recipients('all', [])
        import mailer
        return jsonify({'success': True, 'count': len(users), 'skipped': skipped,
                        'mail_configured': mailer.is_configured(), 'max': MAX_BROADCAST_RECIPIENTS})
    except Exception as e:
        db.session.rollback()
        logger.error(f"admin_audience: {e}")
        return jsonify({'success': False, 'error': 'Could not count recipients'}), 500


def _run_broadcast(app, broadcast_id, user_ids, subject, body, send_email, in_app):
    with app.app_context():
        try:
            row = db.session.get(AdminBroadcast, broadcast_id)
            sent = failed = 0
            for n, uid in enumerate(user_ids, 1):
                user = db.session.get(User, uid)
                if user is None:
                    failed += 1
                else:
                    ok = True
                    if send_email:
                        ok = bool(_send_broadcast_email(user, subject, body))
                        time.sleep(SEND_DELAY_SECONDS)
                    if in_app:
                        try:
                            from notification_handlers import create_notification
                            create_notification(user_id=uid, notification_type='system', title=subject[:200],
                                                message=body.replace('{name}', _first_name(user))[:1500], link=None,
                                                extra_data={'broadcast_id': broadcast_id})
                        except Exception as e:
                            logger.warning(f"broadcast {broadcast_id}: notification impossible pour {uid}: {e}")
                            ok = ok and not send_email   # n'invalide pas un e-mail déjà parti
                    if ok:
                        sent += 1
                    else:
                        failed += 1
                if n % 10 == 0 or n == len(user_ids):
                    row.sent, row.failed = sent, failed
                    db.session.commit()
            row.sent, row.failed, row.status, row.finished_at = sent, failed, 'done', datetime.utcnow()
            db.session.commit()
            logger.info(f"📧 Envoi admin #{broadcast_id} terminé : {sent} envoyés, {failed} échecs")
        except Exception as e:
            db.session.rollback()
            logger.error(f"_run_broadcast {broadcast_id}: {type(e).__name__}: {e}")
            try:
                row = db.session.get(AdminBroadcast, broadcast_id)
                row.status, row.finished_at = 'interrupted', datetime.utcnow()
                db.session.commit()
            except Exception:
                db.session.rollback()


@moderation_admin_bp.route('/broadcasts', methods=['POST'])
@_admin_api
def admin_send_broadcast():
    """Body : {subject, body, audience:'all'|'selected', user_ids:[], send_email:bool, in_app:bool, test:bool}"""
    try:
        import mailer
        data = request.get_json(silent=True) or {}
        subject = ' '.join(str(data.get('subject', '')).split())
        body = str(data.get('body', '')).strip()
        audience = 'selected' if data.get('audience') == 'selected' else 'all'
        send_email = bool(data.get('send_email', True))
        in_app = bool(data.get('in_app', False))
        if not (3 <= len(subject) <= 200):
            return jsonify({'success': False, 'error': 'The subject must be between 3 and 200 characters'}), 400
        if not (1 <= len(body) <= 10000):
            return jsonify({'success': False, 'error': 'The message must be between 1 and 10,000 characters'}), 400
        if not send_email and not in_app:
            return jsonify({'success': False, 'error': 'Choose at least one channel: email or in-platform notification'}), 400
        if send_email and not mailer.is_configured():
            return jsonify({'success': False, 'error': 'No email provider is configured (RESEND_API_KEY, BREVO_API_KEY or SMTP_HOST, plus MAIL_FROM).'}), 400

        admin = db.session.get(User, session.get('user_id'))
        if data.get('test'):
            if admin is None or not _deliverable(_user_email(admin)):
                return jsonify({'success': False, 'error': 'Your own account has no valid email address'}), 400
            ok = _send_broadcast_email(admin, f'[Test] {subject}', body) if send_email else True
            return jsonify({'success': bool(ok), 'test': True, 'to': _user_email(admin),
                            'error': None if ok else 'The test email could not be sent'})

        users, skipped = _recipients(audience, data.get('user_ids') or [])
        if audience == 'selected' and not users:
            return jsonify({'success': False, 'error': 'Select at least one user with a valid email address'}), 400
        if not users:
            return jsonify({'success': False, 'error': 'No recipients'}), 400
        if len(users) > MAX_BROADCAST_RECIPIENTS:
            return jsonify({'success': False, 'error': f'Too many recipients (max {MAX_BROADCAST_RECIPIENTS} per message)'}), 400
        if AdminBroadcast.query.filter_by(status='running').count() > 0:
            return jsonify({'success': False, 'error': 'A message is already being sent. Wait for it to finish.'}), 409

        row = AdminBroadcast(subject=subject, body=body, audience=audience, send_email=send_email, in_app=in_app,
                             total=len(users), skipped=skipped, status='running', created_by=session.get('user_id'))
        db.session.add(row)
        db.session.commit()
        app = current_app._get_current_object()
        threading.Thread(target=_run_broadcast, args=(app, row.id, [u.id for u in users], subject, body, send_email, in_app),
                         name=f'broadcast-{row.id}', daemon=True).start()
        logger.info(f"📧 Envoi admin #{row.id} lancé : {len(users)} destinataires ({audience})")
        return jsonify({'success': True, 'id': row.id, 'total': len(users), 'skipped': skipped})
    except Exception as e:
        db.session.rollback()
        logger.error(f"admin_send_broadcast: {type(e).__name__}: {e}")
        return jsonify({'success': False, 'error': 'Could not send the message'}), 500


def _broadcast_dict(b):
    return {'id': b.id, 'subject': b.subject, 'audience': b.audience, 'send_email': bool(b.send_email), 'in_app': bool(b.in_app),
            'total': b.total or 0, 'sent': b.sent or 0, 'failed': b.failed or 0, 'skipped': b.skipped or 0, 'status': b.status,
            'created_at': _iso(b.created_at), 'finished_at': _iso(b.finished_at)}


@moderation_admin_bp.route('/broadcasts', methods=['GET'])
@_admin_api
def admin_list_broadcasts():
    try:
        rows = AdminBroadcast.query.order_by(AdminBroadcast.id.desc()).limit(30).all()
        return jsonify({'success': True, 'broadcasts': [_broadcast_dict(b) for b in rows]})
    except Exception as e:
        db.session.rollback()
        logger.error(f"admin_list_broadcasts: {e}")
        return jsonify({'success': False, 'error': 'Could not load the history'}), 500


@moderation_admin_bp.route('/broadcasts/<int:broadcast_id>', methods=['GET'])
@_admin_api
def admin_get_broadcast(broadcast_id):
    try:
        b = db.session.get(AdminBroadcast, broadcast_id)
        if b is None:
            return jsonify({'success': False, 'error': 'Not found'}), 404
        db.session.refresh(b)
        return jsonify({'success': True, 'broadcast': _broadcast_dict(b)})
    except Exception as e:
        db.session.rollback()
        logger.error(f"admin_get_broadcast: {e}")
        return jsonify({'success': False, 'error': 'Could not load this message'}), 500


# ============================================================
# INITIALISATION (une fois au démarrage, dans app.py)
# ============================================================
def init_moderation(app):
    from sqlalchemy import text
    try:
        with app.app_context():
            from sqlalchemy import inspect
            first_run = 'user_suspensions' not in inspect(db.engine).get_table_names()
            UserSuspension.__table__.create(bind=db.engine, checkfirst=True)
            AdminBroadcast.__table__.create(bind=db.engine, checkfirst=True)
            if first_run:
                # Comptes déjà désactivés (ancien bouton « suspendre ») : ils deviennent des suspensions sans motif,
                # ce qui les fait aussi tenir face à un login GitHub/GitLab (qui remet is_active à True).
                db.session.execute(text(
                    "INSERT INTO user_suspensions (user_id, reason, suspended_at, notify_user, active) "
                    "SELECT id, '', NOW(), FALSE, TRUE FROM users "
                    "WHERE is_active = FALSE AND COALESCE(is_restricted, FALSE) = FALSE"))
                db.session.commit()
                logger.info("✅ Table user_suspensions créée ; anciennes désactivations converties en suspensions")
            sync_legacy_suspensions()       # comptes désactivés depuis (anciens boutons) : listés dans l'onglet Suspensions
            # Un redémarrage interrompt les envois en cours : on le marque pour ne pas bloquer les suivants.
            db.session.execute(text("UPDATE admin_broadcasts SET status='interrupted', finished_at=NOW() WHERE status='running'"))
            db.session.commit()
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        logger.error(f"❌ init_moderation (tables) : {type(e).__name__}: {e}")
        return      # sans tables : pas de garde, le site reste utilisable

    def _moderation_guard():
        try:
            _ensure_sweeper(app)
            return _guard()
        except Exception as e:      # le garde ne doit jamais casser une page
            try:
                db.session.rollback()
            except Exception:
                pass
            logger.error(f"moderation guard: {type(e).__name__}: {e}")
            return None

    # Le garde de modération doit passer AVANT les autres (onboarding, 2FA…) : un compte suspendu va sur /suspended
    # et jamais sur /onboarding ou le dashboard.
    app.before_request_funcs.setdefault(None, []).insert(0, _moderation_guard)

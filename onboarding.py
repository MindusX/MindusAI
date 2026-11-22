"""
onboarding.py - Complétion du profil après l'inscription (style LinkedIn)

Parcours : inscription -> vérification de l'e-mail -> /onboarding (étapes du profil) -> /dashboard

Ce module est autonome :
  - table `user_onboarding` (une ligne par utilisateur) créée automatiquement au démarrage ;
  - les comptes DÉJÀ existants au moment du premier démarrage sont marqués « legacy » :
    ils ne voient jamais l'onboarding (seuls les nouveaux comptes y passent) ;
  - un garde (before_request) redirige GET /dashboard vers /onboarding tant que
    l'onboarding n'est ni terminé ni ignoré. Il couvre TOUTES les voies de connexion
    (e-mail + code, lien de vérification, GitHub, GitLab, Bitbucket...) sans toucher
    à leur code, et laisse passer le site en cas d'erreur (jamais de blocage total) ;
  - la page enregistre les données avec les API de profil EXISTANTES
    (/api/profile/me, /upload-avatar, /skills, /experiences, /educations) :
    seules 3 routes nouvelles sont ajoutées ici.

Routes :
    GET  /onboarding                  page des étapes
    GET  /api/onboarding/state        données déjà connues (pré-remplissage)
    POST /api/onboarding/progress     mémorise l'étape en cours
    POST /api/onboarding/finish       termine (status=completed) ou ignore tout (skip_all=true)
"""

import logging
from datetime import datetime

from flask import Blueprint, jsonify, redirect, render_template, request, session

from models import db, User, UserProfile, UserSkill, UserExperience, UserEducation

logger = logging.getLogger(__name__)

TOTAL_STEPS = 7
DASHBOARD_PATHS = ('/dashboard', '/dashboard/')

onboarding_bp = Blueprint('onboarding', __name__)


# ============================================================
# MODÈLE
# ============================================================
class UserOnboarding(db.Model):
    """État d'onboarding d'un utilisateur : pending | completed | skipped | legacy."""
    __tablename__ = 'user_onboarding'
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'),
                        nullable=False, unique=True, index=True)
    status = db.Column(db.String(20), nullable=False, default='pending')
    current_step = db.Column(db.Integer, nullable=False, default=1)
    skipped_steps = db.Column(db.String(60), nullable=True)      # ex. "2,4,6"
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime, nullable=True)


# ============================================================
# OUTILS
# ============================================================
def _row(user_id):
    return UserOnboarding.query.filter_by(user_id=user_id).first()


def _get_or_create_row(user_id):
    row = _row(user_id)
    if not row:
        row = UserOnboarding(user_id=user_id, status='pending', current_step=1)
        db.session.add(row)
        db.session.commit()
    return row


def needs_onboarding(user_id):
    """Vrai si ce compte doit passer par la page de complétion du profil."""
    try:
        user = db.session.get(User, user_id)
        if not user or not user.is_active:
            return False
        # Compte e-mail dont l'adresse n'est pas encore vérifiée : on attend la vérification
        # (le parcours reprend à la prochaine arrivée sur le dashboard).
        if user.email_verified is False:
            return False
        row = _row(user_id)
        return row is None or row.status == 'pending'
    except Exception as e:
        db.session.rollback()
        logger.error(f"onboarding.needs_onboarding: {type(e).__name__}: {e}")
        return False        # en cas d'erreur : ne jamais bloquer l'accès


def _api_login_required():
    if not session.get('user_id'):
        return jsonify({'success': False, 'error': 'Authentication required'}), 401
    return None


# ============================================================
# PAGE
# ============================================================
@onboarding_bp.route('/onboarding')
def onboarding_page():
    uid = session.get('user_id')
    if not uid:
        session['next_url'] = request.url
        return redirect('/connect')
    try:
        row = _row(uid)
        # Déjà terminé / ignoré / ancien compte : directement au dashboard
        if row is not None and row.status != 'pending':
            return redirect('/dashboard')
        user = db.session.get(User, uid)
        if user is not None and user.email_verified is False:
            return redirect('/dashboard')
    except Exception as e:
        db.session.rollback()
        logger.error(f"onboarding_page: {e}")
    resp = render_template('onboarding.html', total_steps=TOTAL_STEPS)
    return resp, 200, {'Cache-Control': 'no-store'}


# ============================================================
# API
# ============================================================
@onboarding_bp.route('/api/onboarding/state', methods=['GET'])
def api_state():
    denied = _api_login_required()
    if denied:
        return denied
    uid = session['user_id']
    try:
        user = db.session.get(User, uid)
        if not user:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        profile = UserProfile.query.filter_by(user_id=uid).first()
        row = _get_or_create_row(uid)

        has_avatar = bool(user.avatar_data) or bool(user.avatar_url and 'noreply' not in user.avatar_url)
        version = ''
        if profile and profile.avatar_updated_at:
            version = str(int(profile.avatar_updated_at.timestamp() * 1000))
        avatar_url = f"/api/profile/avatar/{uid}" + (f"?v={version}" if version else '')

        skills = [{'id': s.id, 'name': s.skill_name}
                  for s in UserSkill.query.filter_by(user_id=uid).order_by(UserSkill.id).all()]
        return jsonify({
            'success': True,
            'status': row.status,
            'current_step': max(1, min(row.current_step or 1, TOTAL_STEPS)),
            'total_steps': TOTAL_STEPS,
            'skipped_steps': [int(x) for x in (row.skipped_steps or '').split(',') if x.strip().isdigit()],
            'data': {
                'name': user.name or '',
                'location': user.location or '',
                'bio': user.bio or '',
                'has_avatar': has_avatar,
                'avatar_url': avatar_url,
                'headline': (profile.headline if profile else '') or '',
                'category': (profile.category if profile else '') or '',
                'industry': (profile.industry if profile else '') or '',
                'open_to_work': bool(profile.open_to_work) if profile else False,
                'open_to_work_titles': (profile.open_to_work_titles if profile else '') or '',
                'open_to_work_details': (profile.open_to_work_details if profile else '') or '',
                'hiring': bool(profile.hiring) if profile else False,
                'connection_privacy': (profile.connection_privacy if profile else 'everyone') or 'everyone',
                'skills': skills,
                'experiences_count': UserExperience.query.filter_by(user_id=uid).count(),
                'educations_count': UserEducation.query.filter_by(user_id=uid).count(),
            },
        })
    except Exception as e:
        db.session.rollback()
        logger.error(f"onboarding.api_state: {type(e).__name__}: {e}")
        return jsonify({'success': False, 'error': 'Could not load your profile'}), 500


@onboarding_bp.route('/api/onboarding/progress', methods=['POST'])
def api_progress():
    denied = _api_login_required()
    if denied:
        return denied
    uid = session['user_id']
    data = request.get_json(silent=True) or {}
    try:
        step = int(data.get('step', 1))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid step'}), 400
    step = max(1, min(step, TOTAL_STEPS))
    skipped = sorted({int(x) for x in (data.get('skipped') or [])
                      if isinstance(x, int) and 1 <= x <= TOTAL_STEPS})
    try:
        row = _get_or_create_row(uid)
        if row.status == 'pending':
            row.current_step = step
            row.skipped_steps = ','.join(str(x) for x in skipped) or None
            db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        logger.error(f"onboarding.api_progress: {e}")
        return jsonify({'success': False, 'error': 'Could not save progress'}), 500


@onboarding_bp.route('/api/onboarding/finish', methods=['POST'])
def api_finish():
    """Termine l'onboarding. skip_all=true : l'utilisateur ignore tout le reste (status='skipped')."""
    denied = _api_login_required()
    if denied:
        return denied
    uid = session['user_id']
    data = request.get_json(silent=True) or {}
    skip_all = bool(data.get('skip_all'))
    try:
        row = _get_or_create_row(uid)
        row.status = 'skipped' if skip_all else 'completed'
        row.completed_at = datetime.utcnow()
        db.session.commit()
        logger.info(f"✅ Onboarding {row.status} : user_id={uid}")
        return jsonify({'success': True, 'redirect': '/dashboard'})
    except Exception as e:
        db.session.rollback()
        logger.error(f"onboarding.api_finish: {e}")
        return jsonify({'success': False, 'error': 'Could not finish'}), 500


# ============================================================
# INITIALISATION (appelée une fois au démarrage, dans app.py)
# ============================================================
def init_onboarding(app):
    """Crée la table au besoin, marque les comptes existants comme « legacy », installe le garde."""
    from sqlalchemy import inspect, text

    try:
        with app.app_context():
            existed = 'user_onboarding' in inspect(db.engine).get_table_names()
            UserOnboarding.__table__.create(bind=db.engine, checkfirst=True)
            if not existed:
                # Première mise en route : les comptes déjà inscrits ne repassent pas par l'onboarding.
                db.session.execute(text(
                    "INSERT INTO user_onboarding (user_id, status, current_step, created_at, completed_at) "
                    "SELECT id, 'legacy', 1, NOW(), NOW() FROM users "
                    "ON CONFLICT (user_id) DO NOTHING"))
                db.session.commit()
                logger.info("✅ Table user_onboarding créée ; comptes existants marqués 'legacy'")
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        logger.error(f"❌ init_onboarding (table) : {type(e).__name__}: {e}")
        return      # sans table, pas de garde : le site reste utilisable comme avant

    @app.before_request
    def _onboarding_guard():
        if request.method != 'GET' or request.path not in DASHBOARD_PATHS:
            return None
        uid = session.get('user_id')
        if not uid:
            return None
        if needs_onboarding(uid):
            return redirect('/onboarding')
        return None

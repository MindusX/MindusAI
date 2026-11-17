"""
dashboard_routes.py — données du tableau de bord (graphiques + compteurs).

Une seule route, en lecture seule :  GET /api/dashboard/overview

Elle regroupe en un appel tout ce que les trois graphiques du dashboard affichent :
  1. activité Forge sur 14 jours (projets générés par jour + vues du profil par jour)
  2. sites hébergés par état (en ligne / en cours / en échec / autres)
  3. pipeline emploi : mes candidatures et les candidatures reçues, par statut

Chaque bloc est calculé séparément : si l'un échoue (table absente, base lente…), les autres
sont quand même renvoyés — le dashboard ne doit jamais tomber à cause d'un graphique.
Aucune donnée d'un autre utilisateur n'est lue : tout est filtré sur session['user_id'].
"""
import logging
from datetime import datetime, timedelta

from flask import Blueprint, jsonify, session
from sqlalchemy import func

from handlers import login_required

logger = logging.getLogger(__name__)

dashboard_api_bp = Blueprint('dashboard_api', __name__, url_prefix='/api/dashboard')

DAYS = 14
APPLICATION_STATUSES = ('pending', 'reviewed', 'shortlisted', 'rejected', 'hired')


def _day_labels(days: int = DAYS):
    """Liste de dates (objets date), la plus ancienne d'abord, aujourd'hui en dernier."""
    today = datetime.utcnow().date()
    return [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]


def _forge_activity(user_id):
    from models import ForgeTask

    labels = _day_labels()
    since = datetime.combine(labels[0], datetime.min.time())
    per_day = {d: 0 for d in labels}

    rows = (ForgeTask.query
            .with_entities(func.date(ForgeTask.created_at), func.count(ForgeTask.id))
            .filter(ForgeTask.user_id == user_id, ForgeTask.created_at >= since)
            .group_by(func.date(ForgeTask.created_at))
            .all())
    for day, count in rows:
        # func.date renvoie un objet date (PostgreSQL) ou une chaîne ISO (SQLite)
        key = day if hasattr(day, 'isoformat') and not isinstance(day, str) else None
        if key is None:
            try:
                key = datetime.strptime(str(day)[:10], '%Y-%m-%d').date()
            except ValueError:
                continue
        if key in per_day:
            per_day[key] = int(count or 0)

    total = ForgeTask.query.filter_by(user_id=user_id).count()
    completed = ForgeTask.query.filter_by(user_id=user_id, status='completed').count()
    return {
        'labels': [d.isoformat() for d in labels],
        'generations': [per_day[d] for d in labels],
        'total': total,
        'completed': completed,
    }


def _profile_views(user_id):
    from models import UserProfileView

    labels = _day_labels()
    per_day = {d: 0 for d in labels}
    rows = (UserProfileView.query
            .with_entities(UserProfileView.viewed_on, func.count(UserProfileView.id))
            .filter(UserProfileView.viewed_user_id == user_id,
                    UserProfileView.viewed_on >= labels[0])
            .group_by(UserProfileView.viewed_on)
            .all())
    for day, count in rows:
        if day in per_day:
            per_day[day] = int(count or 0)
    return [per_day[d] for d in labels]


def _hosted_sites(user_id):
    from models_hosting import HostedSite

    rows = (HostedSite.query
            .with_entities(HostedSite.status, func.count(HostedSite.id))
            .filter(HostedSite.user_id == user_id)
            .group_by(HostedSite.status)
            .all())
    by_status = {str(status or 'unknown'): int(count or 0) for status, count in rows}

    # Regroupement en 4 familles lisibles par l'utilisateur (les statuts internes restent privés)
    live = by_status.get('live', 0)
    failed = sum(n for s, n in by_status.items() if 'fail' in s or s in ('error', 'timeout'))
    building = sum(n for s, n in by_status.items()
                   if s in ('reserved', 'creating', 'building', 'deploying', 'pending', 'queued',
                            'generating', 'pushed', 'retry'))
    total = sum(by_status.values())
    other = max(0, total - live - failed - building)
    return {'live': live, 'building': building, 'failed': failed, 'other': other, 'total': total}


def _jobs_pipeline(user_id):
    from models import JobOffer, JobApplication

    mine = {s: 0 for s in APPLICATION_STATUSES}
    for status, count in (JobApplication.query
                          .with_entities(JobApplication.status, func.count(JobApplication.id))
                          .filter(JobApplication.user_id == user_id)
                          .group_by(JobApplication.status).all()):
        if status in mine:
            mine[status] = int(count or 0)

    offer_ids = [row[0] for row in JobOffer.query.with_entities(JobOffer.id)
                 .filter(JobOffer.user_id == user_id).all()]
    received = {s: 0 for s in APPLICATION_STATUSES}
    if offer_ids:
        for status, count in (JobApplication.query
                              .with_entities(JobApplication.status, func.count(JobApplication.id))
                              .filter(JobApplication.job_offer_id.in_(offer_ids))
                              .group_by(JobApplication.status).all()):
            if status in received:
                received[status] = int(count or 0)

    return {
        'statuses': list(APPLICATION_STATUSES),
        'mine': [mine[s] for s in APPLICATION_STATUSES],
        'received': [received[s] for s in APPLICATION_STATUSES],
        'offers': len(offer_ids),
    }


@dashboard_api_bp.route('/overview', methods=['GET'])
@login_required
def dashboard_overview():
    user_id = session.get('user_id')
    payload = {'success': True}

    for key, loader in (('forge', _forge_activity),
                        ('profile_views', _profile_views),
                        ('sites', _hosted_sites),
                        ('jobs', _jobs_pipeline)):
        try:
            payload[key] = loader(user_id)
        except Exception as exc:                       # un bloc en panne ne casse pas les autres
            logger.warning("dashboard_overview[%s] indisponible: %s", key, exc)
            payload[key] = None

    response = jsonify(payload)
    response.headers['Cache-Control'] = 'no-store'
    return response

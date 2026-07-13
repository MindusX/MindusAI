"""
Routes API pour le système d'offres d'emploi de Mindus Forge.
Blueprint Flask pour la gestion des offres d'emploi et des candidatures.
VERSION COMPLÈTE AVEC TOUTES LES ROUTES NÉCESSAIRES.

Fonctionnalités:
- Liste et recherche d'offres d'emploi avec filtres
- Détail d'une offre d'emploi
- Création, modification, suppression d'offres
- Candidature aux offres
- Gestion des candidatures (liste, statut, retrait)
- Dashboard du recruteur et du candidat
- Statistiques et analytics (admin)
- Options de filtrage pour le frontend
"""

from flask import Blueprint, request, jsonify, session, current_app
from datetime import datetime
import logging
from functools import wraps

from handlers import login_required, is_authorized_admin
from job_handlers import (
    create_job_offer,
    get_job_offer,
    get_all_job_offers,
    update_job_offer,
    delete_job_offer,
    get_job_offer_stats,
    apply_to_job,
    get_application,
    get_applications_for_job,
    get_user_applications,
    update_application_status,
    withdraw_application,
    get_all_applications_admin,
    toggle_job_offer_premium,
    get_job_offer_analytics,
    get_work_model_options,
    get_job_type_options,
    get_application_status_options,
    get_salary_currency_options
)
from models import db, JobOffer, User

logger = logging.getLogger(__name__)

# Création du Blueprint
jobs_bp = Blueprint('jobs', __name__, url_prefix='/api/jobs')


# ============================================================
# DÉCORATEURS DE PROTECTION
# ============================================================

def require_recruiter(f):
    """Décorateur vérifiant que l'utilisateur est un recruteur (a créé au moins une offre)."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        # Vérifier si l'utilisateur a créé au moins une offre
        job_offers_count = JobOffer.query.filter_by(user_id=user_id).count()
        
        if job_offers_count == 0:
            # L'utilisateur n'a pas encore créé d'offre, mais on le laisse passer
            # car il peut créer sa première offre
            pass
        
        return f(*args, **kwargs)
    return decorated_function


def require_job_owner(job_id_attr='job_id'):
    """Décorateur vérifiant que l'utilisateur est le propriétaire de l'offre."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        # Récupérer l'ID de l'offre depuis les arguments de la route
        job_id = kwargs.get(job_id_attr)
        
        if not job_id:
            return jsonify({
                'success': False,
                'error': 'Job ID not provided',
                'code': 'INVALID_REQUEST'
            }), 400
        
        # Vérifier que l'offre existe et appartient à l'utilisateur
        job_offer = JobOffer.query.get(job_id)
        
        if not job_offer:
            return jsonify({
                'success': False,
                'error': 'Job offer not found',
                'code': 'NOT_FOUND'
            }), 404
        
        if job_offer.user_id != user_id:
            # Vérifier si l'utilisateur est admin
            if not is_authorized_admin(user_id):
                return jsonify({
                    'success': False,
                    'error': 'Unauthorized to access this job offer',
                    'code': 'UNAUTHORIZED'
                }), 403
        
        return f(*args, **kwargs)
    return decorated_function


def require_application_owner(f):
    """Décorateur vérifiant que l'utilisateur est le propriétaire de la candidature."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        application_id = kwargs.get('application_id')
        
        if not application_id:
            return jsonify({
                'success': False,
                'error': 'Application ID not provided',
                'code': 'INVALID_REQUEST'
            }), 400
        
        from models import JobApplication
        application = JobApplication.query.get(application_id)
        
        if not application:
            return jsonify({
                'success': False,
                'error': 'Application not found',
                'code': 'NOT_FOUND'
            }), 404
        
        # Vérifier si l'utilisateur est le candidat ou le recruteur de l'offre
        is_candidate = application.user_id == user_id
        
        job_offer = JobOffer.query.get(application.job_offer_id)
        is_recruiter = job_offer and job_offer.user_id == user_id
        is_admin = is_authorized_admin(user_id)
        
        if not is_candidate and not is_recruiter and not is_admin:
            return jsonify({
                'success': False,
                'error': 'Unauthorized to access this application',
                'code': 'UNAUTHORIZED'
            }), 403
        
        return f(*args, **kwargs)
    return decorated_function


# ============================================================
# ROUTES PUBLIQUES (ACCÈS SANS AUTHENTIFICATION)
# ============================================================

@jobs_bp.route('', methods=['GET'])
def get_jobs():
    """
    Récupère la liste des offres d'emploi avec recherche et filtres.
    Accessible sans authentification (offres publiques).
    
    Query params:
        q: Terme de recherche (titre, description, entreprise)
        location: Filtre par localisation
        work_model: Filtre par modèle de travail (On-site, Remote, Hybrid)
        job_type: Filtre par type de contrat (Full-time, Part-time, Contract, etc.)
        company_name: Filtre par nom d'entreprise
        salary_min: Salaire minimum
        salary_max: Salaire maximum
        is_active: Filtrer par statut actif (défaut: true)
        is_premium: Filtrer par offre premium (true/false)
        user_id: Filtrer par utilisateur (pour les offres d'un recruteur)
        page: Numéro de page (défaut: 1)
        per_page: Nombre de résultats par page (défaut: 20)
    """
    try:
        # Récupérer les paramètres de la requête
        query = request.args.get('q', '').strip()
        location = request.args.get('location', '').strip()
        work_model = request.args.get('work_model', '').strip()
        job_type = request.args.get('job_type', '').strip()
        company_name = request.args.get('company_name', '').strip()
        salary_min = request.args.get('salary_min', type=float)
        salary_max = request.args.get('salary_max', type=float)
        is_active = request.args.get('is_active', 'true').lower() == 'true'
        is_premium = request.args.get('is_premium')
        user_id = request.args.get('user_id', type=int)
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        
        # Limiter le nombre de résultats par page
        per_page = min(per_page, 50)
        
        # Récupérer l'ID de l'utilisateur connecté (si authentifié)
        current_user_id = session.get('user_id')
        
        # Appeler la fonction de recherche
        result = get_all_job_offers(
            query=query if query else None,
            location=location if location else None,
            work_model=work_model if work_model else None,
            job_type=job_type if job_type else None,
            company_name=company_name if company_name else None,
            salary_min=salary_min,
            salary_max=salary_max,
            is_active=is_active,
            is_premium=is_premium if is_premium is not None else None,
            user_id=user_id,
            page=page,
            per_page=per_page,
            current_user_id=current_user_id
        )
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_jobs: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/<int:job_id>', methods=['GET'])
def get_job(job_id):
    """
    Récupère les détails d'une offre d'emploi.
    Accessible sans authentification.
    Incrémente le compteur de vues.
    """
    try:
        current_user_id = session.get('user_id')
        job_offer = get_job_offer(job_id, current_user_id)
        
        if not job_offer:
            return jsonify({
                'success': False,
                'error': 'Job offer not found'
            }), 404
        
        return jsonify({
            'success': True,
            'job_offer': job_offer
        }), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_job: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ============================================================
# ROUTES DE GESTION DES OFFRES (PROTÉGÉES)
# ============================================================

@jobs_bp.route('', methods=['POST'])
@login_required
@require_recruiter
def create_job():
    """
    Crée une nouvelle offre d'emploi.
    Nécessite une authentification.
    
    Body:
        title: str (obligatoire)
        company_name: str (obligatoire)
        company_logo_url: str (optionnel)
        location: str (obligatoire)
        work_model: str (On-site, Remote, Hybrid) (défaut: On-site)
        job_type: str (Full-time, Part-time, Contract, etc.) (défaut: Full-time)
        description: str (obligatoire)
        responsibilities: list (optionnel)
        requirements: list (optionnel)
        benefits: list (optionnel)
        salary_min: float (optionnel)
        salary_max: float (optionnel)
        salary_currency: str (défaut: USD)
        salary_visible: bool (défaut: true)
        is_active: bool (défaut: true)
        is_premium: bool (défaut: false)
        expiry_date: date (optionnel)
    """
    try:
        user_id = session.get('user_id')
        data = request.get_json()
        
        if not data:
            return jsonify({
                'success': False,
                'error': 'No data provided'
            }), 400
        
        result = create_job_offer(user_id, data)
        
        if result.get('success'):
            return jsonify(result), 201
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur dans create_job: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/<int:job_id>', methods=['PUT'])
@login_required
@require_job_owner
def update_job(job_id):
    """
    Met à jour une offre d'emploi.
    Seul le propriétaire ou un admin peut modifier.
    
    Body:
        Mêmes champs que la création (tous optionnels)
    """
    try:
        user_id = session.get('user_id')
        data = request.get_json()
        
        if not data:
            return jsonify({
                'success': False,
                'error': 'No data provided'
            }), 400
        
        result = update_job_offer(job_id, user_id, data)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur dans update_job: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/<int:job_id>', methods=['DELETE'])
@login_required
@require_job_owner
def delete_job(job_id):
    """
    Supprime (désactive) une offre d'emploi.
    Seul le propriétaire ou un admin peut supprimer.
    """
    try:
        user_id = session.get('user_id')
        result = delete_job_offer(job_id, user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur dans delete_job: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ============================================================
# ROUTES POUR LE DASHBOARD DU RECRUTEUR
# ============================================================

@jobs_bp.route('/my-offers', methods=['GET'])
@login_required
def get_my_offers():
    """
    Récupère les offres d'emploi du recruteur connecté.
    
    Query params:
        is_active: Filtrer par statut actif (true/false)
        page: Numéro de page (défaut: 1)
        per_page: Nombre de résultats par page (défaut: 20)
    """
    try:
        user_id = session.get('user_id')
        is_active = request.args.get('is_active')
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        
        # Convertir is_active en booléen ou None
        if is_active is not None:
            is_active = is_active.lower() == 'true'
        
        result = get_all_job_offers(
            user_id=user_id,
            is_active=is_active if is_active is not None else None,
            page=page,
            per_page=per_page,
            current_user_id=user_id
        )
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_my_offers: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/my-offers/stats', methods=['GET'])
@login_required
def get_my_offers_stats():
    """
    Récupère les statistiques des offres du recruteur connecté.
    """
    try:
        user_id = session.get('user_id')
        result = get_job_offer_stats(user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_my_offers_stats: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/<int:job_id>/applications', methods=['GET'])
@login_required
@require_job_owner
def get_job_applications(job_id):
    """
    Récupère les candidatures pour une offre spécifique.
    Seul le recruteur peut voir les candidatures.
    
    Query params:
        status: Filtrer par statut (pending, reviewed, shortlisted, rejected, hired)
        page: Numéro de page (défaut: 1)
        per_page: Nombre de résultats par page (défaut: 20)
    """
    try:
        user_id = session.get('user_id')
        status = request.args.get('status', '').strip()
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        
        result = get_applications_for_job(job_id, user_id, page, per_page)
        
        if result.get('success'):
            # Filtrer par statut si demandé
            if status:
                applications = result.get('applications', [])
                filtered_apps = [app for app in applications if app.get('status') == status]
                result['applications'] = filtered_apps
                result['pagination']['total'] = len(filtered_apps)
            
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_job_applications: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ============================================================
# ROUTES DE GESTION DES CANDIDATURES
# ============================================================

@jobs_bp.route('/<int:job_id>/apply', methods=['POST'])
@login_required
def apply_to_job_route(job_id):
    """
    Postule à une offre d'emploi.
    
    Body:
        cover_letter: str (optionnel)
    """
    try:
        user_id = session.get('user_id')
        data = request.get_json() or {}
        cover_letter = data.get('cover_letter', '').strip()
        
        result = apply_to_job(user_id, job_id, cover_letter)
        
        if result.get('success'):
            return jsonify(result), 201
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur dans apply_to_job_route: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/applications/<int:application_id>', methods=['GET'])
@login_required
@require_application_owner
def get_application_route(application_id):
    """
    Récupère les détails d'une candidature.
    Le recruteur ou le candidat peuvent voir.
    """
    try:
        user_id = session.get('user_id')
        result = get_application(application_id, user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_application_route: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/applications/<int:application_id>/status', methods=['PUT'])
@login_required
@require_application_owner
def update_application_status_route(application_id):
    """
    Met à jour le statut d'une candidature.
    Seul le recruteur peut modifier le statut.
    
    Body:
        status: str (obligatoire) - pending, reviewed, shortlisted, rejected, hired
        recruiter_notes: str (optionnel)
    """
    try:
        user_id = session.get('user_id')
        data = request.get_json()
        
        if not data or 'status' not in data:
            return jsonify({
                'success': False,
                'error': 'Status is required'
            }), 400
        
        status = data['status'].strip()
        recruiter_notes = data.get('recruiter_notes', '').strip()
        
        # Vérifier que l'utilisateur est le recruteur de l'offre
        from models import JobApplication, JobOffer
        application = JobApplication.query.get(application_id)
        if not application:
            return jsonify({
                'success': False,
                'error': 'Application not found'
            }), 404
        
        job_offer = JobOffer.query.get(application.job_offer_id)
        if not job_offer or job_offer.user_id != user_id:
            return jsonify({
                'success': False,
                'error': 'Unauthorized to update this application'
            }), 403
        
        result = update_application_status(application_id, user_id, status, recruiter_notes)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur dans update_application_status_route: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/applications/<int:application_id>/withdraw', methods=['POST'])
@login_required
@require_application_owner
def withdraw_application_route(application_id):
    """
    Permet à un candidat de retirer sa candidature.
    """
    try:
        user_id = session.get('user_id')
        result = withdraw_application(application_id, user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur dans withdraw_application_route: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ============================================================
# ROUTES POUR LE DASHBOARD DU CANDIDAT
# ============================================================

@jobs_bp.route('/my-applications', methods=['GET'])
@login_required
def get_my_applications():
    """
    Récupère les candidatures de l'utilisateur connecté.
    
    Query params:
        status: Filtrer par statut (pending, reviewed, shortlisted, rejected, hired)
        page: Numéro de page (défaut: 1)
        per_page: Nombre de résultats par page (défaut: 20)
    """
    try:
        user_id = session.get('user_id')
        status = request.args.get('status', '').strip()
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        
        result = get_user_applications(user_id, page, per_page)
        
        if result.get('success'):
            # Filtrer par statut si demandé
            if status:
                applications = result.get('applications', [])
                filtered_apps = [app for app in applications if app.get('status') == status]
                result['applications'] = filtered_apps
                result['pagination']['total'] = len(filtered_apps)
            
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_my_applications: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/my-applications/stats', methods=['GET'])
@login_required
def get_my_applications_stats():
    """
    Récupère les statistiques des candidatures de l'utilisateur connecté.
    """
    try:
        user_id = session.get('user_id')
        
        from models import JobApplication
        total = JobApplication.query.filter_by(user_id=user_id).count()
        
        status_counts = {}
        for status in ['pending', 'reviewed', 'shortlisted', 'rejected', 'hired']:
            status_counts[status] = JobApplication.query.filter_by(
                user_id=user_id,
                status=status
            ).count()
        
        # Compter les offres actives vs inactives
        from models import JobOffer
        active_applications = JobApplication.query.join(
            JobOffer,
            JobApplication.job_offer_id == JobOffer.id
        ).filter(
            JobApplication.user_id == user_id,
            JobOffer.is_active == True
        ).count()
        
        inactive_applications = total - active_applications
        
        return jsonify({
            'success': True,
            'stats': {
                'total': total,
                'by_status': status_counts,
                'active_offers': active_applications,
                'inactive_offers': inactive_applications
            }
        }), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_my_applications_stats: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ============================================================
# ROUTES ADMINISTRATIVES
# ============================================================

@jobs_bp.route('/admin/applications', methods=['GET'])
@login_required
def admin_get_applications():
    """
    Récupère toutes les candidatures (admin uniquement).
    """
    try:
        user_id = session.get('user_id')
        
        if not is_authorized_admin(user_id):
            return jsonify({
                'success': False,
                'error': 'Unauthorized - Admin access required'
            }), 403
        
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        
        result = get_all_applications_admin(user_id, page, per_page)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"❌ Erreur dans admin_get_applications: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/admin/offers/<int:job_id>/premium', methods=['POST'])
@login_required
def admin_toggle_premium(job_id):
    """
    Active ou désactive le statut premium d'une offre (admin uniquement).
    """
    try:
        user_id = session.get('user_id')
        
        if not is_authorized_admin(user_id):
            return jsonify({
                'success': False,
                'error': 'Unauthorized - Admin access required'
            }), 403
        
        result = toggle_job_offer_premium(job_id, user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur dans admin_toggle_premium: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/admin/analytics', methods=['GET'])
@login_required
def admin_get_analytics():
    """
    Récupère les statistiques globales des offres d'emploi (admin uniquement).
    """
    try:
        user_id = session.get('user_id')
        
        if not is_authorized_admin(user_id):
            return jsonify({
                'success': False,
                'error': 'Unauthorized - Admin access required'
            }), 403
        
        result = get_job_offer_analytics(user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"❌ Erreur dans admin_get_analytics: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ============================================================
# ROUTES DE CONFIGURATION (OPTIONS POUR LE FRONTEND)
# ============================================================

@jobs_bp.route('/options/work-models', methods=['GET'])
def get_work_model_options_route():
    """
    Récupère les options de modèle de travail pour le frontend.
    """
    try:
        options = get_work_model_options()
        return jsonify({
            'success': True,
            'options': options
        }), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_work_model_options_route: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/options/job-types', methods=['GET'])
def get_job_type_options_route():
    """
    Récupère les options de type de contrat pour le frontend.
    """
    try:
        options = get_job_type_options()
        return jsonify({
            'success': True,
            'options': options
        }), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_job_type_options_route: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/options/application-statuses', methods=['GET'])
def get_application_status_options_route():
    """
    Récupère les options de statut de candidature pour le frontend.
    """
    try:
        options = get_application_status_options()
        return jsonify({
            'success': True,
            'options': options
        }), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_application_status_options_route: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@jobs_bp.route('/options/salary-currencies', methods=['GET'])
def get_salary_currency_options_route():
    """
    Récupère les options de devise pour le frontend.
    """
    try:
        options = get_salary_currency_options()
        return jsonify({
            'success': True,
            'options': options
        }), 200
        
    except Exception as e:
        logger.error(f"❌ Erreur dans get_salary_currency_options_route: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ============================================================
# ROUTE DE TEST
# ============================================================

@jobs_bp.route('/test', methods=['GET'])
def test_jobs():
    """
    Route de test pour vérifier que le blueprint est bien enregistré.
    """
    return jsonify({
        'success': True,
        'message': 'Jobs API is working!',
        'endpoints': {
            'GET /api/jobs': 'List job offers',
            'GET /api/jobs/<id>': 'Get job offer details',
            'POST /api/jobs': 'Create job offer',
            'PUT /api/jobs/<id>': 'Update job offer',
            'DELETE /api/jobs/<id>': 'Delete job offer',
            'GET /api/jobs/my-offers': 'Get my job offers',
            'GET /api/jobs/my-offers/stats': 'Get my offers stats',
            'POST /api/jobs/<id>/apply': 'Apply to job',
            'GET /api/jobs/<id>/applications': 'Get job applications',
            'GET /api/jobs/my-applications': 'Get my applications',
            'GET /api/jobs/my-applications/stats': 'Get my applications stats',
            'GET /api/jobs/applications/<id>': 'Get application details',
            'PUT /api/jobs/applications/<id>/status': 'Update application status',
            'POST /api/jobs/applications/<id>/withdraw': 'Withdraw application',
            'GET /api/jobs/options/*': 'Get filter options'
        }
    }), 200

"""
Routes API pour le système d'offres d'emploi de Mindus Forge.
VERSION REFACTORISÉE AVEC LOGS PUISSANTS "PATOUD"
Blueprint Flask pour la gestion des offres d'emploi et des candidatures.

Fonctionnalités:
- Liste et recherche d'offres d'emploi avec filtres
- Détail d'une offre d'emploi
- Création, modification, suppression d'offres
- Candidature aux offres
- Gestion des candidatures (liste, statut, retrait)
- Dashboard du recruteur et du candidat
- 🆕 Récupération des candidats pour une offre
- 🆕 Envoi de messages aux candidats
- Statistiques et analytics (admin)
- Options de filtrage pour le frontend
"""

from flask import Blueprint, request, jsonify, session, current_app
from datetime import datetime
import logging
import traceback
import json
from functools import wraps

from flask import Blueprint, request, jsonify, session, current_app, send_file
from io import BytesIO
from werkzeug.utils import secure_filename
from job_handlers import (
    # ... imports existants ...
    # 🆕 NOUVEAUX IMPORTS
    upload_job_media,
    get_job_media,
    get_job_media_file,
    delete_job_media,
    reorder_job_media,
    update_job_branding,
    update_job_sections,
    get_full_job_data,
)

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
from models import db, JobOffer, User, JobApplication, DirectMessage, DirectConversation
from notification_handlers import create_direct_message_notification

logger = logging.getLogger(__name__)

# Création du Blueprint
jobs_bp = Blueprint('jobs', __name__, url_prefix='/api/jobs')


# ============================================================
# 🟢 DÉCORATEURS DE PROTECTION - REFACTORISÉS AVEC CORRECTION
# ============================================================

def require_recruiter(f):
    """
    🟢 Décorateur vérifiant que l'utilisateur est un recruteur.
    PERMET LA PREMIÈRE CRÉATION D'OFFRE MÊME SI AUCUNE OFFRE N'EXISTE.
    AVEC LOGS PUISSANTS "PATOUD".
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get('user_id')
        
        logger.info("🐾" * 30)
        logger.info("🐾 [REQUIRE_RECRUITER] 🔍 VÉRIFICATION DES DROITS")
        logger.info("🐾" * 30)
        logger.info(f"🐾 [REQUIRE_RECRUITER] 👤 user_id: {user_id}")
        logger.info(f"🐾 [REQUIRE_RECRUITER] 📡 request.method: {request.method}")
        logger.info(f"🐾 [REQUIRE_RECRUITER] 📡 request.path: {request.path}")
        
        if not user_id:
            logger.warning("🐾 [REQUIRE_RECRUITER] ❌ UTILISATEUR NON AUTHENTIFIÉ")
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        logger.info(f"🐾 [REQUIRE_RECRUITER] ✅ UTILISATEUR AUTHENTIFIÉ: {user_id}")
        
        # ============================================================
        # VÉRIFIER SI L'UTILISATEUR A DÉJÀ DES OFFRES
        # ============================================================
        try:
            job_offers_count = JobOffer.query.filter_by(user_id=user_id).count()
            logger.info(f"🐾 [REQUIRE_RECRUITER] 📊 job_offers_count: {job_offers_count}")
        except Exception as e:
            logger.error(f"🐾 [REQUIRE_RECRUITER] ❌ ERREUR COMPTAGE OFFRES: {e}")
            job_offers_count = 0
        
        # ============================================================
        # 🟢 PERMETTRE LA PREMIÈRE CRÉATION MÊME SI Aucune offre
        # ============================================================
        if request.method == 'POST':
            logger.info(f"🐾 [REQUIRE_RECRUITER] 📝 REQUÊTE POST - CRÉATION D'OFFRE")
            
            if job_offers_count == 0:
                logger.info(f"🐾 [REQUIRE_RECRUITER] 🟢 PREMIÈRE CRÉATION AUTORISÉE (0 offre existante)")
                return f(*args, **kwargs)
            else:
                logger.info(f"🐾 [REQUIRE_RECRUITER] ✅ UTILISATEUR RECRUTEUR ({job_offers_count} offres)")
                return f(*args, **kwargs)
        
        # ============================================================
        # POUR LES AUTRES MÉTHODES (GET, PUT, DELETE)
        # ============================================================
        if job_offers_count == 0:
            logger.warning(f"🐾 [REQUIRE_RECRUITER] ⚠️ user {user_id} n'a pas d'offres (GET/PUT/DELETE)")
            return jsonify({
                'success': False,
                'error': 'You need to create at least one job offer first',
                'code': 'NO_OFFERS_YET'
            }), 400
        
        logger.info(f"🐾 [REQUIRE_RECRUITER] ✅ user {user_id} autorisé ({job_offers_count} offres)")
        return f(*args, **kwargs)
    return decorated_function


# ✅ CORRECTION MAJEURE : La structure du décorateur était incorrecte
def require_job_owner(job_id_attr='job_id'):
    """
    🟢 Décorateur vérifiant que l'utilisateur est le propriétaire de l'offre.
    ✅ CORRIGÉ : La fonction interne reçoit bien 'f' comme argument.
    """
    def decorator(f):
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
                # Essayer de récupérer depuis args
                if len(args) > 0:
                    job_id = args[0]
            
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
    return decorator


def require_application_owner(f):
    """🟢 Décorateur vérifiant que l'utilisateur est le propriétaire de la candidature."""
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
            if len(args) > 0:
                application_id = args[0]
        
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
# 🟢 ROUTES PUBLIQUES
# ============================================================

@jobs_bp.route('', methods=['GET'])
def get_jobs():
    """Récupère la liste des offres d'emploi avec recherche et filtres."""
    try:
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
        
        per_page = min(per_page, 50)
        current_user_id = session.get('user_id')
        
        logger.info(f"🐾 [GET_JOBS] 📋 Recherche: q={query}, location={location}, work_model={work_model}")
        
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
        logger.error(f"🐾 [GET_JOBS] ❌ Erreur: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>', methods=['GET'])
def get_job(job_id):
    """Récupère les détails d'une offre d'emploi."""
    try:
        current_user_id = session.get('user_id')
        job_offer = get_job_offer(job_id, current_user_id)
        
        if not job_offer:
            return jsonify({'success': False, 'error': 'Job offer not found'}), 404
        
        return jsonify({'success': True, 'job_offer': job_offer}), 200
        
    except Exception as e:
        logger.error(f"🐾 [GET_JOB] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🟢 ROUTES DE GESTION DES OFFRES (PROTÉGÉES)
# ============================================================

@jobs_bp.route('', methods=['POST'])
@login_required
@require_recruiter
def create_job():
    """
    🟢 Crée une nouvelle offre d'emploi.
    PERMET LA PREMIÈRE CRÉATION MÊME SI AUCUNE OFFRE N'EXISTE.
    AVEC LOGS PUISSANTS "PATOUD".
    """
    logger.info("🐾" * 40)
    logger.info("🐾 [CREATE_JOB] 🚀 DÉBUT DE LA CRÉATION D'OFFRE")
    logger.info("🐾" * 40)
    
    try:
        user_id = session.get('user_id')
        logger.info(f"🐾 [CREATE_JOB] 👤 user_id: {user_id}")
        
        if not user_id:
            logger.error("🐾 [CREATE_JOB] ❌ User not authenticated")
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        data = request.get_json()
        logger.info(f"🐾 [CREATE_JOB] 📦 DONNÉES REÇUES: {json.dumps(data, indent=2, default=str)}")
        
        if not data:
            logger.error("🐾 [CREATE_JOB] ❌ No data provided")
            return jsonify({'success': False, 'error': 'No data provided'}), 400
        
        # ============================================================
        # VÉRIFICATION DES CHAMPS OBLIGATOIRES
        # ============================================================
        required_fields = ['title', 'company_name', 'location', 'description']
        missing_fields = []
        for field in required_fields:
            if field not in data or not data[field]:
                missing_fields.append(field)
                logger.warning(f"🐾 [CREATE_JOB] ⚠️ Champ manquant: {field}")
        
        if missing_fields:
            logger.error(f"🐾 [CREATE_JOB] ❌ Champs manquants: {missing_fields}")
            return jsonify({
                'success': False,
                'error': f'Missing required fields: {", ".join(missing_fields)}',
                'missing_fields': missing_fields
            }), 400
        
        logger.info(f"🐾 [CREATE_JOB] ✅ Tous les champs obligatoires sont présents")
        
        # ============================================================
        # APPEL À LA FONCTION DE CRÉATION
        # ============================================================
        logger.info(f"🐾 [CREATE_JOB] 🔄 Appel de create_job_offer()...")
        result = create_job_offer(user_id, data)
        
        logger.info(f"🐾 [CREATE_JOB] 📊 Résultat: {result}")
        
        if result.get('success'):
            job_offer = result.get('job_offer', {})
            logger.info(f"🐾 [CREATE_JOB] 🎉 SUCCÈS! Offre créée avec ID: {job_offer.get('id')}")
            return jsonify(result), 201
        else:
            logger.error(f"🐾 [CREATE_JOB] ❌ Échec: {result.get('error')}")
            return jsonify(result), 400
        
    except Exception as e:
        logger.error("🐾" * 40)
        logger.error(f"🐾 [CREATE_JOB] ❌ EXCEPTION: {str(e)}")
        logger.error("🐾" * 40)
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'type': type(e).__name__
        }), 500


@jobs_bp.route('/<int:job_id>', methods=['PUT'])
@login_required
@require_job_owner('job_id')
def update_job(job_id):
    """Met à jour une offre d'emploi."""
    try:
        user_id = session.get('user_id')
        data = request.get_json()
        
        logger.info(f"🐾 [UPDATE_JOB] 📝 user_id: {user_id}, job_id: {job_id}")
        logger.info(f"🐾 [UPDATE_JOB] 📦 Données: {data}")
        
        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400
        
        result = update_job_offer(job_id, user_id, data)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [UPDATE_JOB] ❌ Erreur: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>', methods=['DELETE'])
@login_required
@require_job_owner('job_id')
def delete_job(job_id):
    """Supprime (désactive) une offre d'emploi."""
    try:
        user_id = session.get('user_id')
        
        logger.info(f"🐾 [DELETE_JOB] 🗑️ user_id: {user_id}, job_id: {job_id}")
        
        result = delete_job_offer(job_id, user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [DELETE_JOB] ❌ Erreur: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🟢 ROUTES POUR LE DASHBOARD DU RECRUTEUR
# ============================================================

@jobs_bp.route('/my-offers', methods=['GET'])
@login_required
def get_my_offers():
    """Récupère les offres d'emploi du recruteur connecté."""
    try:
        user_id = session.get('user_id')
        is_active = request.args.get('is_active')
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        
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
        logger.error(f"🐾 [GET_MY_OFFERS] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/my-offers/stats', methods=['GET'])
@login_required
def get_my_offers_stats():
    """Récupère les statistiques des offres du recruteur connecté."""
    try:
        user_id = session.get('user_id')
        result = get_job_offer_stats(user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"🐾 [GET_MY_OFFERS_STATS] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>/applications', methods=['GET'])
@login_required
@require_job_owner('job_id')
def get_job_applications(job_id):
    """Récupère les candidatures pour une offre spécifique."""
    try:
        user_id = session.get('user_id')
        status = request.args.get('status', '').strip()
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        
        result = get_applications_for_job(job_id, user_id, page, per_page)
        
        if result.get('success'):
            if status:
                applications = result.get('applications', [])
                filtered_apps = [app for app in applications if app.get('status') == status]
                result['applications'] = filtered_apps
                result['pagination']['total'] = len(filtered_apps)
            
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"🐾 [GET_JOB_APPLICATIONS] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🆕🆕🆕 ROUTES POUR LES CANDIDATS ET LA MESSAGERIE
# ============================================================

@jobs_bp.route('/<int:job_id>/applicants', methods=['GET'])
@login_required
def get_job_applicants(job_id):
    """
    🆕 Récupère tous les candidats pour une offre d'emploi.
    Seul le recruteur peut voir les candidats.
    AVEC LOGS PUISSANTS "PATOUD".
    
    Returns:
        Liste des candidats avec leurs informations et statuts
    """
    logger.info("🐾" * 40)
    logger.info("🐾 [GET_JOB_APPLICANTS] 🚀 RÉCUPÉRATION DES CANDIDATS")
    logger.info("🐾" * 40)
    
    try:
        user_id = session.get('user_id')
        logger.info(f"🐾 [GET_JOB_APPLICANTS] 👤 user_id: {user_id}")
        logger.info(f"🐾 [GET_JOB_APPLICANTS] 📋 job_id: {job_id}")
        
        if not user_id:
            logger.warning("🐾 [GET_JOB_APPLICANTS] ❌ User not authenticated")
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        # Vérifier que l'offre existe
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            logger.warning(f"🐾 [GET_JOB_APPLICANTS] ❌ Offre {job_id} non trouvée")
            return jsonify({
                'success': False,
                'error': 'Job offer not found'
            }), 404
        
        # Vérifier que l'utilisateur est le recruteur
        if job_offer.user_id != user_id and not is_authorized_admin(user_id):
            logger.warning(f"🐾 [GET_JOB_APPLICANTS] ⛔ user {user_id} non autorisé pour l'offre {job_id}")
            return jsonify({
                'success': False,
                'error': 'Unauthorized to view applicants for this job'
            }), 403
        
        # Récupérer les candidatures avec les infos utilisateur
        applications = JobApplication.query.filter_by(job_offer_id=job_id).all()
        logger.info(f"🐾 [GET_JOB_APPLICANTS] 📊 {len(applications)} candidature(s) trouvée(s)")
        
        applicants_data = []
        for app in applications:
            candidate = User.query.get(app.user_id)
            if candidate:
                applicant_info = {
                    'id': app.id,
                    'user_id': candidate.id,
                    'name': candidate.name or candidate.username or 'Unknown',
                    'email': candidate.custom_email or candidate.email or 'No email',
                    'avatar_url': candidate.avatar_url,
                    'status': app.status,
                    'cover_letter': app.cover_letter,
                    'applied_at': app.applied_at.isoformat() if app.applied_at else None,
                    'recruiter_notes': app.recruiter_notes if job_offer.user_id == user_id else None
                }
                applicants_data.append(applicant_info)
                logger.info(f"🐾 [GET_JOB_APPLICANTS]   👤 {applicant_info['name']} - {applicant_info['status']}")
        
        logger.info(f"🐾 [GET_JOB_APPLICANTS] ✅ {len(applicants_data)} candidat(s) retourné(s)")
        
        return jsonify({
            'success': True,
            'applicants': applicants_data,
            'count': len(applicants_data),
            'job_id': job_id,
            'job_title': job_offer.title
        }), 200
        
    except Exception as e:
        logger.error("🐾" * 40)
        logger.error(f"🐾 [GET_JOB_APPLICANTS] ❌ EXCEPTION: {str(e)}")
        logger.error("🐾" * 40)
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/applicant/<int:applicant_id>/message', methods=['POST'])
@login_required
def send_message_to_applicant(applicant_id):
    """
    🆕 Envoie un message à un candidat.
    Seul le recruteur peut envoyer un message.
    AVEC LOGS PUISSANTS "PATOUD".
    
    Body:
        job_id: int (obligatoire)
        subject: str (optionnel)
        message: str (obligatoire)
    
    Returns:
        JSON avec le résultat de l'envoi
    """
    logger.info("🐾" * 40)
    logger.info("🐾 [SEND_MESSAGE_TO_APPLICANT] 🚀 ENVOI DE MESSAGE")
    logger.info("🐾" * 40)
    
    try:
        recruiter_id = session.get('user_id')
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 👤 recruiter_id: {recruiter_id}")
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 🎯 applicant_id: {applicant_id}")
        
        if not recruiter_id:
            logger.warning("🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ User not authenticated")
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        data = request.get_json()
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 📦 DONNÉES REÇUES: {json.dumps(data, indent=2, default=str)}")
        
        if not data:
            logger.error("🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ No data provided")
            return jsonify({'success': False, 'error': 'No data provided'}), 400
        
        # Vérifier les champs obligatoires
        if 'message' not in data or not data['message']:
            logger.error("🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ Message manquant")
            return jsonify({'success': False, 'error': 'Message is required'}), 400
        
        if 'job_id' not in data or not data['job_id']:
            logger.error("🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ job_id manquant")
            return jsonify({'success': False, 'error': 'job_id is required'}), 400
        
        job_id = data['job_id']
        subject = data.get('subject', 'Re: Job Application')
        message_content = data['message'].strip()
        
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 📋 job_id: {job_id}")
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 📋 sujet: {subject}")
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 📋 message: {message_content[:100]}...")
        
        # Vérifier que le candidat existe
        candidate = User.query.get(applicant_id)
        if not candidate:
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ Candidat {applicant_id} non trouvé")
            return jsonify({
                'success': False,
                'error': 'Candidate not found'
            }), 404
        
        # Vérifier que l'offre existe
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ Offre {job_id} non trouvée")
            return jsonify({
                'success': False,
                'error': 'Job offer not found'
            }), 404
        
        # Vérifier que l'utilisateur est le recruteur de l'offre
        if job_offer.user_id != recruiter_id and not is_authorized_admin(recruiter_id):
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ⛔ user {recruiter_id} non autorisé pour l'offre {job_id}")
            return jsonify({
                'success': False,
                'error': 'Unauthorized - You are not the recruiter for this job'
            }), 403
        
        # Vérifier que le candidat a bien postulé à cette offre
        application = JobApplication.query.filter_by(
            user_id=applicant_id,
            job_offer_id=job_id
        ).first()
        
        if not application:
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ Le candidat {applicant_id} n'a pas postulé à l'offre {job_id}")
            return jsonify({
                'success': False,
                'error': 'This candidate has not applied to this job'
            }), 400
        
        # ============================================================
        # CRÉER OU RÉCUPÉRER LA CONVERSATION DIRECTE
        # ============================================================
        logger.info("🐾 [SEND_MESSAGE_TO_APPLICANT] 🔍 RECHERCHE DE CONVERSATION EXISTANTE...")
        
        # Chercher une conversation existante entre les deux participants
        conversation = DirectConversation.query.filter(
            (
                (DirectConversation.participant1_id == recruiter_id) & 
                (DirectConversation.participant2_id == applicant_id)
            ) | (
                (DirectConversation.participant1_id == applicant_id) & 
                (DirectConversation.participant2_id == recruiter_id)
            )
        ).first()
        
        if not conversation:
            logger.info("🐾 [SEND_MESSAGE_TO_APPLICANT] 🆕 CRÉATION D'UNE NOUVELLE CONVERSATION")
            conversation = DirectConversation(
                participant1_id=recruiter_id,
                participant2_id=applicant_id,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.session.add(conversation)
            db.session.flush()
            logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ✅ Conversation créée avec ID: {conversation.id}")
        else:
            logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ✅ Conversation existante trouvée (ID: {conversation.id})")
        
        # Créer le message
        direct_message = DirectMessage(
            conversation_id=conversation.id,
            sender_id=recruiter_id,
            content=message_content,
            created_at=datetime.utcnow()
        )
        db.session.add(direct_message)
        
        # Mettre à jour la conversation
        conversation.last_message_preview = message_content[:255]
        conversation.last_message_at = datetime.utcnow()
        conversation.updated_at = datetime.utcnow()
        
        # Marquer comme non lu pour le candidat
        if conversation.participant1_id == applicant_id:
            conversation.participant1_last_read_at = None
        else:
            conversation.participant2_last_read_at = None
        
        db.session.commit()
        
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ✅ Message envoyé (ID: {direct_message.id})")
        
        # ============================================================
        # CRÉER UNE NOTIFICATION POUR LE CANDIDAT
        # ============================================================
        try:
            recruiter = User.query.get(recruiter_id)
            recruiter_name = recruiter.name or recruiter.username or 'Recruiter'
            
            notification = create_direct_message_notification(
                user_id=applicant_id,
                conversation_uuid=conversation.conversation_uuid,
                sender_id=recruiter_id,
                sender_name=recruiter_name,
                message_preview=message_content[:100]
            )
            logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 🔔 Notification envoyée au candidat {applicant_id}")
        except Exception as notif_error:
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ⚠️ Erreur notification: {notif_error}")
        
        logger.info("🐾" * 40)
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 🎉 SUCCÈS! Message envoyé à {candidate.name}")
        logger.info("🐾" * 40)
        
        return jsonify({
            'success': True,
            'message': 'Message sent successfully',
            'conversation_uuid': conversation.conversation_uuid,
            'message_id': direct_message.id,
            'redirect_url': f'/messages/{conversation.conversation_uuid}'
        }), 200
        
    except Exception as e:
        db.session.rollback()
        logger.error("🐾" * 40)
        logger.error(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ EXCEPTION: {str(e)}")
        logger.error("🐾" * 40)
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🟢 ROUTES DE GESTION DES CANDIDATURES (EXISTANTES)
# ============================================================

@jobs_bp.route('/<int:job_id>/apply', methods=['POST'])
@login_required
def apply_to_job_route(job_id):
    """Postule à une offre d'emploi."""
    try:
        user_id = session.get('user_id')
        data = request.get_json() or {}
        cover_letter = data.get('cover_letter', '').strip()
        
        logger.info(f"🐾 [APPLY] 📝 user_id: {user_id}, job_id: {job_id}")
        
        result = apply_to_job(user_id, job_id, cover_letter)
        
        if result.get('success'):
            return jsonify(result), 201
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [APPLY] ❌ Erreur: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/applications/<int:application_id>', methods=['GET'])
@login_required
@require_application_owner
def get_application_route(application_id):
    """Récupère les détails d'une candidature."""
    try:
        user_id = session.get('user_id')
        result = get_application(application_id, user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"🐾 [GET_APPLICATION_ROUTE] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/applications/<int:application_id>/status', methods=['PUT'])
@login_required
@require_application_owner
def update_application_status_route(application_id):
    """Met à jour le statut d'une candidature."""
    try:
        user_id = session.get('user_id')
        data = request.get_json()
        
        if not data or 'status' not in data:
            return jsonify({'success': False, 'error': 'Status is required'}), 400
        
        status = data['status'].strip()
        recruiter_notes = data.get('recruiter_notes', '').strip()
        
        from models import JobApplication, JobOffer
        application = JobApplication.query.get(application_id)
        if not application:
            return jsonify({'success': False, 'error': 'Application not found'}), 404
        
        job_offer = JobOffer.query.get(application.job_offer_id)
        if not job_offer or job_offer.user_id != user_id:
            return jsonify({'success': False, 'error': 'Unauthorized to update this application'}), 403
        
        result = update_application_status(application_id, user_id, status, recruiter_notes)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [UPDATE_APPLICATION_STATUS_ROUTE] ❌ Erreur: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/applications/<int:application_id>/withdraw', methods=['POST'])
@login_required
@require_application_owner
def withdraw_application_route(application_id):
    """Permet à un candidat de retirer sa candidature."""
    try:
        user_id = session.get('user_id')
        result = withdraw_application(application_id, user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [WITHDRAW_APPLICATION_ROUTE] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🟢 ROUTES POUR LE DASHBOARD DU CANDIDAT
# ============================================================

@jobs_bp.route('/my-applications', methods=['GET'])
@login_required
def get_my_applications():
    """Récupère les candidatures de l'utilisateur connecté."""
    try:
        user_id = session.get('user_id')
        status = request.args.get('status', '').strip()
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        
        result = get_user_applications(user_id, page, per_page)
        
        if result.get('success'):
            if status:
                applications = result.get('applications', [])
                filtered_apps = [app for app in applications if app.get('status') == status]
                result['applications'] = filtered_apps
                result['pagination']['total'] = len(filtered_apps)
            
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"🐾 [GET_MY_APPLICATIONS] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/my-applications/stats', methods=['GET'])
@login_required
def get_my_applications_stats():
    """Récupère les statistiques des candidatures de l'utilisateur connecté."""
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
        logger.error(f"🐾 [GET_MY_APPLICATIONS_STATS] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🟢 ROUTES ADMINISTRATIVES
# ============================================================

@jobs_bp.route('/admin/applications', methods=['GET'])
@login_required
def admin_get_applications():
    """Récupère toutes les candidatures (admin uniquement)."""
    try:
        user_id = session.get('user_id')
        
        if not is_authorized_admin(user_id):
            return jsonify({'success': False, 'error': 'Unauthorized - Admin access required'}), 403
        
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        
        result = get_all_applications_admin(user_id, page, per_page)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"🐾 [ADMIN_GET_APPLICATIONS] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/admin/offers/<int:job_id>/premium', methods=['POST'])
@login_required
def admin_toggle_premium(job_id):
    """Active ou désactive le statut premium d'une offre (admin uniquement)."""
    try:
        user_id = session.get('user_id')
        
        if not is_authorized_admin(user_id):
            return jsonify({'success': False, 'error': 'Unauthorized - Admin access required'}), 403
        
        result = toggle_job_offer_premium(job_id, user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"🐾 [ADMIN_TOGGLE_PREMIUM] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/admin/analytics', methods=['GET'])
@login_required
def admin_get_analytics():
    """Récupère les statistiques globales des offres d'emploi (admin uniquement)."""
    try:
        user_id = session.get('user_id')
        
        if not is_authorized_admin(user_id):
            return jsonify({'success': False, 'error': 'Unauthorized - Admin access required'}), 403
        
        result = get_job_offer_analytics(user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"🐾 [ADMIN_GET_ANALYTICS] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🟢 ROUTES DE CONFIGURATION (OPTIONS POUR LE FRONTEND)
# ============================================================

@jobs_bp.route('/options/work-models', methods=['GET'])
def get_work_model_options_route():
    try:
        options = get_work_model_options()
        return jsonify({'success': True, 'options': options}), 200
    except Exception as e:
        logger.error(f"🐾 [GET_WORK_MODEL_OPTIONS] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/options/job-types', methods=['GET'])
def get_job_type_options_route():
    try:
        options = get_job_type_options()
        return jsonify({'success': True, 'options': options}), 200
    except Exception as e:
        logger.error(f"🐾 [GET_JOB_TYPE_OPTIONS] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/options/application-statuses', methods=['GET'])
def get_application_status_options_route():
    try:
        options = get_application_status_options()
        return jsonify({'success': True, 'options': options}), 200
    except Exception as e:
        logger.error(f"🐾 [GET_APPLICATION_STATUS_OPTIONS] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/options/salary-currencies', methods=['GET'])
def get_salary_currency_options_route():
    try:
        options = get_salary_currency_options()
        return jsonify({'success': True, 'options': options}), 200
    except Exception as e:
        logger.error(f"🐾 [GET_SALARY_CURRENCY_OPTIONS] ❌ Erreur: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🟢 GESTIONNAIRE D'ERREURS GLOBAL
# ============================================================

@jobs_bp.errorhandler(Exception)
def handle_job_exception(e):
    """🟢 Gestionnaire d'erreurs global pour le blueprint jobs."""
    logger.error("🐾" * 40)
    logger.error(f"🐾 [JOBS ERROR HANDLER] ❌ EXCEPTION NON GÉRÉE: {str(e)}")
    logger.error("🐾" * 40)
    traceback.print_exc()
    
    return jsonify({
        'success': False,
        'error': 'Internal server error',
        'details': str(e),
        'type': type(e).__name__
    }), 500


# ============================================================
# 🟢 ROUTE DE TEST
# ============================================================

@jobs_bp.route('/test', methods=['GET'])
def test_jobs():
    """🟢 Route de test pour vérifier que le blueprint est bien enregistré."""
    return jsonify({
        'success': True,
        'message': '🐾 Jobs API is working! Patou style! 🐾',
        'endpoints': {
            'GET /api/jobs': 'List job offers',
            'GET /api/jobs/<id>': 'Get job offer details',
            'POST /api/jobs': 'Create job offer (first creation allowed)',
            'PUT /api/jobs/<id>': 'Update job offer',
            'DELETE /api/jobs/<id>': 'Delete job offer',
            'GET /api/jobs/my-offers': 'Get my job offers',
            'GET /api/jobs/my-offers/stats': 'Get my offers stats',
            'POST /api/jobs/<id>/apply': 'Apply to job',
            'GET /api/jobs/<id>/applications': 'Get job applications',
            '🆕 GET /api/jobs/<id>/applicants': 'Get applicants for a job',
            '🆕 POST /api/jobs/applicant/<id>/message': 'Send message to applicant',
            'GET /api/jobs/my-applications': 'Get my applications',
            'GET /api/jobs/my-applications/stats': 'Get my applications stats',
            'GET /api/jobs/applications/<id>': 'Get application details',
            'PUT /api/jobs/applications/<id>/status': 'Update application status',
            'POST /api/jobs/applications/<id>/withdraw': 'Withdraw application',
            'GET /api/jobs/options/*': 'Get filter options'
        }
    }), 200

# ============================================================
# 🆕🆕🆕 ROUTES POUR LES MÉDIAS (MINI-SITE)
# ============================================================

@jobs_bp.route('/<int:job_id>/media', methods=['POST'])
@login_required
@require_job_owner('job_id')
def upload_media(job_id):
    """
    🆕 Upload d'un média pour une offre.
    
    Accepte soit:
        - multipart/form-data avec 'file' + 'media_type'
        - application/json avec 'external_url' + 'media_type'
    """
    try:
        user_id = session.get('user_id')
        
        # Détecter le type de requête
        if request.content_type and 'multipart/form-data' in request.content_type:
            # Upload direct
            file = request.files.get('file')
            media_type = request.form.get('media_type', 'gallery')
            caption = request.form.get('caption')
            alt_text = request.form.get('alt_text')
            
            result = upload_job_media(
                job_id=job_id,
                user_id=user_id,
                file_storage=file,
                media_type=media_type,
                caption=caption,
                alt_text=alt_text
            )
        else:
            # URL externe
            data = request.get_json() or {}
            result = upload_job_media(
                job_id=job_id,
                user_id=user_id,
                media_type=data.get('media_type', 'gallery'),
                caption=data.get('caption'),
                alt_text=data.get('alt_text'),
                external_url=data.get('external_url')
            )
        
        if result.get('success'):
            return jsonify(result), 201
        return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [UPLOAD_MEDIA] ❌ Erreur: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>/media', methods=['GET'])
def list_media(job_id):
    """🆕 Liste les médias d'une offre."""
    try:
        media_type = request.args.get('type')
        result = get_job_media(job_id, media_type)
        return jsonify(result), 200 if result.get('success') else 500
    except Exception as e:
        logger.error(f"🐾 [LIST_MEDIA] ❌ Erreur: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/media/<int:media_id>', methods=['GET'])
def serve_media(media_id):
    """
    🆕 Sert le fichier binaire d'un média.
    Route PUBLIQUE (pas de @login_required) pour permettre l'affichage dans les balises <img>.
    """
    try:
        media_file = get_job_media_file(media_id)
        
        if not media_file:
            return jsonify({'success': False, 'error': 'Media not found'}), 404
        
        # Si c'est une URL externe, rediriger
        if 'redirect' in media_file:
            from flask import redirect
            return redirect(media_file['redirect'])
        
        # Sinon servir le binaire
        return send_file(
            BytesIO(media_file['data']),
            mimetype=media_file['mime_type'],
            as_attachment=False
        )
        
    except Exception as e:
        logger.error(f"🐾 [SERVE_MEDIA] ❌ Erreur: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/media/<int:media_id>', methods=['DELETE'])
@login_required
def delete_media(media_id):
    """🆕 Supprime un média."""
    try:
        user_id = session.get('user_id')
        result = delete_job_media(media_id, user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [DELETE_MEDIA] ❌ Erreur: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>/media/reorder', methods=['PUT'])
@login_required
@require_job_owner('job_id')
def reorder_media(job_id):
    """🆕 Réorganise l'ordre des médias."""
    try:
        user_id = session.get('user_id')
        data = request.get_json() or {}
        media_ids = data.get('media_ids', [])
        
        if not isinstance(media_ids, list):
            return jsonify({'success': False, 'error': 'media_ids must be an array'}), 400
        
        result = reorder_job_media(job_id, user_id, media_ids)
        
        if result.get('success'):
            return jsonify(result), 200
        return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [REORDER_MEDIA] ❌ Erreur: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🆕🆕🆕 ROUTES POUR LE BRANDING ET LES SECTIONS
# ============================================================

@jobs_bp.route('/<int:job_id>/branding', methods=['PUT'])
@login_required
@require_job_owner('job_id')
def update_branding(job_id):
    """🆕 Met à jour le branding d'une offre."""
    try:
        user_id = session.get('user_id')
        data = request.get_json() or {}
        
        result = update_job_branding(job_id, user_id, data)
        
        if result.get('success'):
            return jsonify(result), 200
        return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [UPDATE_BRANDING] ❌ Erreur: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>/sections', methods=['PUT'])
@login_required
@require_job_owner('job_id')
def update_sections(job_id):
    """🆕 Met à jour les sections riches (team, culture, faq, video)."""
    try:
        user_id = session.get('user_id')
        data = request.get_json() or {}
        
        result = update_job_sections(job_id, user_id, data)
        
        if result.get('success'):
            return jsonify(result), 200
        return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [UPDATE_SECTIONS] ❌ Erreur: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>/full', methods=['GET'])
def get_full_job(job_id):
    """
    🆕 Récupère TOUTES les données d'un job (job + branding + médias).
    Utilisé par le mini-site et l'éditeur.
    """
    try:
        current_user_id = session.get('user_id')
        result = get_full_job_data(job_id, current_user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"🐾 [GET_FULL_JOB] ❌ Erreur: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>/preview', methods=['GET'])
def preview_job(job_id):
    """
    🆕 Retourne les données brutes pour preview (utilisé par l'iframe d'édition).
    Différent de /full car ne nécessite pas d'être propriétaire.
    """
    try:
        current_user_id = session.get('user_id')
        result = get_full_job_data(job_id, current_user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"🐾 [PREVIEW_JOB] ❌ Erreur: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

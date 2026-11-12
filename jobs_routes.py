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
- 🆕🆕🆕 PHASE 4 : AI SITE GENERATOR (8 routes)
- 🆕🆕🆕🆕 PHASE 5 : CV UPLOAD & ANALYSIS (4 routes)
- 🆕🆕🆕🆕🆕 PHASE 4-STREAMING : Génération temps réel (SSE + polling)
"""

from flask import Blueprint, request, jsonify, session, current_app, send_file, Response, stream_with_context
from datetime import datetime
import logging
import traceback
import json
import time
from functools import wraps
from io import BytesIO
from werkzeug.utils import secure_filename

from handlers import login_required, is_authorized_admin
from job_handlers import (
    # CRUD existant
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
    get_salary_currency_options,
    # Médias (Phase antérieure)
    upload_job_media,
    get_job_media,
    get_job_media_file,
    delete_job_media,
    reorder_job_media,
    update_job_branding,
    update_job_sections,
    get_full_job_data,
    # 🆕🆕🆕 PHASE 4 : AI SITE GENERATOR
    generate_ai_site,
    regenerate_ai_site,
    apply_preset,
    validate_generated_html,
    get_job_site_template,
    get_job_site_versions,
    get_available_presets,
    # 🆕🆕🆕🆕 PHASE 5 : CV UPLOAD & ANALYSIS
    upload_application_files,
    extract_cv_text,
    analyze_cv_with_ai,
    get_application_files,
    get_application_file_binary,
    # 🆕🆕🆕🆕🆕 PHASE 4-STREAMING : Génération temps réel
    generate_ai_site_streaming,
    get_generation_stream_state,
    cleanup_stale_generations,
)
from models import db, JobOffer, User, JobApplication, DirectMessage, DirectConversation, JobSiteTemplate
from notification_handlers import create_direct_message_notification

logger = logging.getLogger(__name__)

# Création du Blueprint
jobs_bp = Blueprint('jobs', __name__, url_prefix='/api/jobs')


# ============================================================
# 🟢 DÉCORATEURS DE PROTECTION
# ============================================================

def require_recruiter(f):
    """
    🟢 Décorateur vérifiant que l'utilisateur est un recruteur.
    PERMET LA PREMIÈRE CRÉATION D'OFFRE MÊME SI AUCUNE OFFRE N'EXISTE.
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
        
        try:
            job_offers_count = JobOffer.query.filter_by(user_id=user_id).count()
            logger.info(f"🐾 [REQUIRE_RECRUITER] 📊 job_offers_count: {job_offers_count}")
        except Exception as e:
            logger.error(f"🐾 [REQUIRE_RECRUITER] ❌ ERREUR COMPTAGE OFFRES: {e}")
            job_offers_count = 0
        
        if request.method == 'POST':
            logger.info(f"🐾 [REQUIRE_RECRUITER] 📝 REQUÊTE POST - CRÉATION D'OFFRE")
            
            if job_offers_count == 0:
                logger.info(f"🐾 [REQUIRE_RECRUITER] 🟢 PREMIÈRE CRÉATION AUTORISÉE (0 offre existante)")
                return f(*args, **kwargs)
            else:
                logger.info(f"🐾 [REQUIRE_RECRUITER] ✅ UTILISATEUR RECRUTEUR ({job_offers_count} offres)")
                return f(*args, **kwargs)
        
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


def require_job_owner(job_id_attr='job_id'):
    """
    🟢 Décorateur vérifiant que l'utilisateur est le propriétaire de l'offre.
    ✅ Gère les cas où job_id est dans kwargs, args ou body JSON.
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
            
            job_id = kwargs.get(job_id_attr)
            
            if not job_id and len(args) > 0:
                job_id = args[0]
            
            if not job_id:
                try:
                    body = request.get_json(silent=True) or {}
                    job_id = body.get('job_id')
                except Exception:
                    pass
            
            if not job_id:
                return jsonify({
                    'success': False,
                    'error': 'Job ID not provided',
                    'code': 'INVALID_REQUEST'
                }), 400
            
            job_offer = JobOffer.query.get(job_id)
            
            if not job_offer:
                return jsonify({
                    'success': False,
                    'error': 'Job offer not found',
                    'code': 'NOT_FOUND'
                }), 404
            
            if job_offer.user_id != user_id:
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
        if not application_id and len(args) > 0:
            application_id = args[0]
        
        if not application_id:
            return jsonify({
                'success': False,
                'error': 'Application ID not provided',
                'code': 'INVALID_REQUEST'
            }), 400
        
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


def require_ai_site_quota(f):
    """
    🆕 Décorateur vérifiant que l'utilisateur peut générer un AI Site.
    Import LOCAL de payments_handlers pour éviter les imports circulaires.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        try:
            from payments_handlers import can_generate_ai_site, get_ai_site_quota
            from models import Subscription
            
            can_generate = can_generate_ai_site(user_id)
            
            if not can_generate:
                quota = get_ai_site_quota(user_id)
                subscription = Subscription.query.filter_by(user_id=user_id).first()
                
                if subscription and not subscription.is_in_good_standing():
                    return jsonify({
                        'success': False,
                        'error': 'Payment required. Your subscription is past due.',
                        'code': 'PAYMENT_REQUIRED',
                        'status': subscription.plan_status
                    }), 402
                
                return jsonify({
                    'success': False,
                    'error': 'No AI Site generations remaining. Buy a pack or upgrade your plan.',
                    'code': 'INSUFFICIENT_AI_SITE_CREDITS',
                    'quota': quota,
                    'buy_pack_url': '/payments/buy-pack',
                    'upgrade_url': '/pricing'
                }), 402
        except Exception as quota_error:
            logger.error(f"🐾 [REQUIRE_AI_SITE_QUOTA] ❌ Erreur vérification quota: {quota_error}")
            traceback.print_exc()
            return jsonify({
                'success': False,
                'error': 'Failed to verify AI Site quota',
                'code': 'QUOTA_CHECK_FAILED'
            }), 500
        
        return f(*args, **kwargs)
    return decorated_function


# ============================================================
# 🆕🆕🆕🆕 PHASE 5 : DÉCORATEUR QUOTA CV ANALYSIS
# ============================================================

def require_cv_analysis_quota(f):
    """
    🆕🆕🆕🆕 PHASE 5 : Décorateur vérifiant que l'utilisateur peut analyser un CV.
    Import LOCAL de payments_handlers pour éviter les imports circulaires.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        try:
            from payments_handlers import can_analyze_cv, get_cv_analysis_quota
            from models import Subscription
            
            can_analyze = can_analyze_cv(user_id)
            
            if not can_analyze:
                quota = get_cv_analysis_quota(user_id)
                subscription = Subscription.query.filter_by(user_id=user_id).first()
                
                if subscription and not subscription.is_in_good_standing():
                    return jsonify({
                        'success': False,
                        'error': 'Payment required. Your subscription is past due.',
                        'code': 'PAYMENT_REQUIRED',
                        'status': subscription.plan_status
                    }), 402
                
                return jsonify({
                    'success': False,
                    'error': 'No CV analyses remaining. Buy a pack or upgrade your plan.',
                    'code': 'INSUFFICIENT_CV_ANALYSIS_CREDITS',
                    'quota': quota,
                    'buy_pack_url': '/payments/buy-pack',
                    'upgrade_url': '/pricing'
                }), 402
        except Exception as quota_error:
            logger.error(f"🐾 [REQUIRE_CV_ANALYSIS_QUOTA] ❌ Erreur vérification quota: {quota_error}")
            traceback.print_exc()
            return jsonify({
                'success': False,
                'error': 'Failed to verify CV Analysis quota',
                'code': 'QUOTA_CHECK_FAILED'
            }), 500
        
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
    """Crée une nouvelle offre d'emploi."""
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
        logger.info(f"🐾 [CREATE_JOB] 📦 DONNÉES REÇUES: {json.dumps(data, indent=2, default=str)[:2000]}")
        
        if not data:
            logger.error("🐾 [CREATE_JOB] ❌ No data provided")
            return jsonify({'success': False, 'error': 'No data provided'}), 400
        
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
        logger.info(f"🐾 [CREATE_JOB] 🔄 Appel de create_job_offer()...")
        result = create_job_offer(user_id, data)
        
        logger.info(f"🐾 [CREATE_JOB] 📊 Résultat: {result.get('success')}")
        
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
        
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            logger.warning(f"🐾 [GET_JOB_APPLICANTS] ❌ Offre {job_id} non trouvée")
            return jsonify({
                'success': False,
                'error': 'Job offer not found'
            }), 404
        
        if job_offer.user_id != user_id and not is_authorized_admin(user_id):
            logger.warning(f"🐾 [GET_JOB_APPLICANTS] ⛔ user {user_id} non autorisé pour l'offre {job_id}")
            return jsonify({
                'success': False,
                'error': 'Unauthorized to view applicants for this job'
            }), 403
        
        applications = JobApplication.query.filter_by(job_offer_id=job_id).all()
        logger.info(f"🐾 [GET_JOB_APPLICANTS] 📊 {len(applications)} candidature(s) trouvée(s)")
        
        applicants_data = []
        for app in applications:
            candidate = User.query.get(app.user_id)
            if candidate:
                # 🆕 PHASE 5 : Inclure les infos IA + fichiers
                from models import JobApplicationFile as JAF
                
                ai_score = getattr(app, 'ai_global_score', None)
                ai_summary = getattr(app, 'ai_global_summary', None)
                custom_answers = getattr(app, 'custom_answers', None) or []
                
                files_count = 0
                try:
                    files_count = JAF.query.filter_by(job_application_id=app.id).count()
                except Exception:
                    files_count = 0
                
                applicant_info = {
                    'id': app.id,
                    'user_id': candidate.id,
                    'name': candidate.name or candidate.username or 'Unknown',
                    'email': candidate.custom_email or candidate.email or 'No email',
                    'avatar_url': candidate.avatar_url,
                    'status': app.status,
                    'cover_letter': app.cover_letter,
                    'applied_at': app.applied_at.isoformat() if app.applied_at else None,
                    'recruiter_notes': app.recruiter_notes if job_offer.user_id == user_id else None,
                    # 🆕 PHASE 5
                    'ai_score': ai_score,
                    'ai_summary': ai_summary,
                    'custom_answers': custom_answers,
                    'files_count': files_count,
                }
                applicants_data.append(applicant_info)
                logger.info(f"🐾 [GET_JOB_APPLICANTS]   👤 {applicant_info['name']} - {applicant_info['status']} (AI: {ai_score})")
        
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
        
        if not data:
            logger.error("🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ No data provided")
            return jsonify({'success': False, 'error': 'No data provided'}), 400
        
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
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 📋 message: {message_content[:100]}...")
        
        candidate = User.query.get(applicant_id)
        if not candidate:
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ Candidat {applicant_id} non trouvé")
            return jsonify({
                'success': False,
                'error': 'Candidate not found'
            }), 404
        
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ Offre {job_id} non trouvée")
            return jsonify({
                'success': False,
                'error': 'Job offer not found'
            }), 404
        
        if job_offer.user_id != recruiter_id and not is_authorized_admin(recruiter_id):
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ⛔ user {recruiter_id} non autorisé pour l'offre {job_id}")
            return jsonify({
                'success': False,
                'error': 'Unauthorized - You are not the recruiter for this job'
            }), 403
        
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
        
        logger.info("🐾 [SEND_MESSAGE_TO_APPLICANT] 🔍 RECHERCHE DE CONVERSATION EXISTANTE...")
        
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
        
        direct_message = DirectMessage(
            conversation_id=conversation.id,
            sender_id=recruiter_id,
            content=message_content,
            created_at=datetime.utcnow()
        )
        db.session.add(direct_message)
        
        conversation.last_message_preview = message_content[:255]
        conversation.last_message_at = datetime.utcnow()
        conversation.updated_at = datetime.utcnow()
        
        if conversation.participant1_id == applicant_id:
            conversation.participant1_last_read_at = None
        else:
            conversation.participant2_last_read_at = None
        
        db.session.commit()
        
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ✅ Message envoyé (ID: {direct_message.id})")
        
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
# 🟢 ROUTES DE GESTION DES CANDIDATURES
# ============================================================

@jobs_bp.route('/<int:job_id>/apply', methods=['POST'])
@login_required
def apply_to_job_route(job_id):
    """
    Postule à une offre d'emploi.
    
    🆕 PHASE 5 : Support des réponses aux questions personnalisées.
    
    Body:
        cover_letter: str (optionnel)
        custom_answers: list (optionnel) — [{"question": "...", "answer": "..."}]
    """
    try:
        user_id = session.get('user_id')
        data = request.get_json() or {}
        cover_letter = data.get('cover_letter', '').strip()
        custom_answers = data.get('custom_answers', [])
        
        logger.info(f"🐾 [APPLY] 📝 user_id: {user_id}, job_id: {job_id}")
        logger.info(f"🐾 [APPLY] 📝 Custom answers: {len(custom_answers) if isinstance(custom_answers, list) else 0}")
        
        result = apply_to_job(user_id, job_id, cover_letter, custom_answers)
        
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
        
        total = JobApplication.query.filter_by(user_id=user_id).count()
        
        status_counts = {}
        for status in ['pending', 'reviewed', 'shortlisted', 'rejected', 'hired']:
            status_counts[status] = JobApplication.query.filter_by(
                user_id=user_id,
                status=status
            ).count()
        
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
            'GET /api/jobs/<id>/applicants': 'Get applicants for a job',
            'POST /api/jobs/applicant/<id>/message': 'Send message to applicant',
            'GET /api/jobs/my-applications': 'Get my applications',
            'GET /api/jobs/my-applications/stats': 'Get my applications stats',
            'GET /api/jobs/applications/<id>': 'Get application details',
            'PUT /api/jobs/applications/<id>/status': 'Update application status',
            'POST /api/jobs/applications/<id>/withdraw': 'Withdraw application',
            'GET /api/jobs/options/*': 'Get filter options',
            'POST /api/jobs/<id>/media': 'Upload media',
            'GET /api/jobs/<id>/media': 'List media',
            'GET /api/jobs/media/<id>': 'Serve media file (public)',
            'DELETE /api/jobs/media/<id>': 'Delete media',
            'PUT /api/jobs/<id>/media/reorder': 'Reorder media',
            'PUT /api/jobs/<id>/branding': 'Update branding',
            'PUT /api/jobs/<id>/sections': 'Update sections',
            'GET /api/jobs/<id>/full': 'Get full job data',
            'GET /api/jobs/<id>/preview': 'Preview job',
            # 🆕 PHASE 4 : AI SITE GENERATOR
            'POST /api/jobs/<id>/ai-site/generate': 'Generate AI Site (BLOCKING, legacy)',
            'POST /api/jobs/<id>/ai-site/regenerate': 'Regenerate AI Site (BLOCKING, legacy)',
            'POST /api/jobs/<id>/ai-site/apply-preset': 'Apply preset (FREE)',
            'GET /api/jobs/<id>/ai-site/status': 'Get AI Site status',
            'GET /api/jobs/<id>/ai-site/versions': 'Get AI Site versions history',
            'GET /api/jobs/site-presets': 'List available presets',
            'POST /api/jobs/<id>/ai-site/toggle': 'Toggle AI Site enabled',
            'GET /api/jobs/<id>/ai-site/preview': 'Preview AI Site HTML/CSS',
            # 🆕🆕 PHASE 5 : CV UPLOAD & ANALYSIS
            'POST /api/jobs/applications/<id>/upload-files': 'Upload CV/portfolio files',
            'POST /api/jobs/applications/<id>/analyze-cv': 'Analyze CV with AI (consumes quota)',
            'GET /api/jobs/applications/<id>/files': 'List application files',
            'GET /api/jobs/application-files/<id>': 'Serve application file (public)',
            # 🆕🆕🆕 PHASE 4-STREAMING : Génération temps réel
            'POST /api/jobs/<id>/ai-site/generate-stream': 'Start async AI Site generation (returns immediately)',
            'GET /api/jobs/ai-site/stream/<template_id>': 'SSE stream for real-time generation progress',
            'GET /api/jobs/ai-site/stream-state/<template_id>': 'Polling fallback for generation state',
            'POST /api/jobs/ai-site/cleanup-stale': 'Clean up stale generations (admin)',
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
        
        if request.content_type and 'multipart/form-data' in request.content_type:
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
        
        if 'redirect' in media_file:
            from flask import redirect
            return redirect(media_file['redirect'])
        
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


# ============================================================
# 🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕
# PHASE 4 : AI SITE GENERATOR — 8 ROUTES
# ============================================================

@jobs_bp.route('/<int:job_id>/ai-site/generate', methods=['POST'])
@login_required
@require_job_owner('job_id')
@require_ai_site_quota
def ai_site_generate(job_id):
    """
    🆕🆕🆕 PHASE 4 : Génère un mini-site IA (VERSION SYNCHRONE - LEGACY).
    
    ⚠️ Cette route BLOQUE 10-40 secondes. Pour la version rapide, utiliser
    POST /api/jobs/<id>/ai-site/generate-stream.
    
    CONSOMME 1 quota AI Site (sauf si échec).
    
    Body:
        user_prompt: str (obligatoire) — Description du style souhaité
        generation_level: str (optionnel) — 'fast' | 'pro' | 'advanced'
        optional_sections: list (optionnel) — ['about', 'team', 'faq', ...]
    
    Returns:
        {
            success, template_id, version, html, css, config,
            sections_included, fallback_sections_injected,
            tokens_consumed, quota_remaining, job_id, job_title
        }
    """
    logger.info("🐾" * 40)
    logger.info("🐾 [AI_SITE_GENERATE] 🎨 DÉBUT GÉNÉRATION MINI-SITE IA (SYNC)")
    logger.info("🐾" * 40)
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        data = request.get_json() or {}
        user_prompt = data.get('user_prompt', '').strip()
        generation_level = data.get('generation_level', 'fast')
        optional_sections = data.get('optional_sections', [])
        
        logger.info(f"🐾 [AI_SITE_GENERATE] 👤 user_id: {user_id}")
        logger.info(f"🐾 [AI_SITE_GENERATE] 📋 job_id: {job_id}")
        logger.info(f"🐾 [AI_SITE_GENERATE] 🎯 niveau: {generation_level}")
        logger.info(f"🐾 [AI_SITE_GENERATE] 📝 prompt: {user_prompt[:150]}...")
        logger.info(f"🐾 [AI_SITE_GENERATE] 🧩 sections optionnelles: {optional_sections}")
        
        if not user_prompt or len(user_prompt) < 3:
            logger.warning("🐾 [AI_SITE_GENERATE] ❌ Prompt trop court ou manquant")
            return jsonify({
                'success': False,
                'error': 'Please describe the site you want (minimum 3 characters)',
                'code': 'INVALID_PROMPT'
            }), 400
        
        # Valider le niveau
        if generation_level not in ['fast', 'pro', 'advanced']:
            logger.warning(f"🐾 [AI_SITE_GENERATE] ⚠️ Niveau invalide '{generation_level}', utilisation de 'fast'")
            generation_level = 'fast'
        
        # Valider les sections optionnelles
        if not isinstance(optional_sections, list):
            optional_sections = []
        
        valid_optional_sections = ['about', 'team', 'culture', 'faq', 'video', 'gallery']
        optional_sections = [s for s in optional_sections if s in valid_optional_sections]
        
        logger.info(f"🐾 [AI_SITE_GENERATE] 🔄 Appel de generate_ai_site()...")
        
        result = generate_ai_site(
            job_id=job_id,
            user_id=user_id,
            user_prompt=user_prompt,
            generation_level=generation_level,
            optional_sections=optional_sections if optional_sections else None
        )
        
        if result.get('success'):
            logger.info("🐾" * 40)
            logger.info(f"🐾 [AI_SITE_GENERATE] 🎉 SUCCÈS! Template ID: {result.get('template_id')}")
            logger.info(f"🐾 [AI_SITE_GENERATE]    Version: {result.get('version')}")
            logger.info(f"🐾 [AI_SITE_GENERATE]    Sections: {result.get('sections_included')}")
            logger.info(f"🐾 [AI_SITE_GENERATE]    Fallbacks injectés: {result.get('fallback_sections_injected')}")
            logger.info(f"🐾 [AI_SITE_GENERATE]    Quota restant: {result.get('quota_remaining')}")
            logger.info("🐾" * 40)
            return jsonify(result), 200
        else:
            logger.error(f"🐾 [AI_SITE_GENERATE] ❌ ÉCHEC: {result.get('error')}")
            return jsonify(result), 400
        
    except Exception as e:
        logger.error("🐾" * 40)
        logger.error(f"🐾 [AI_SITE_GENERATE] ❌ EXCEPTION: {str(e)}")
        logger.error("🐾" * 40)
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'type': type(e).__name__
        }), 500


@jobs_bp.route('/<int:job_id>/ai-site/regenerate', methods=['POST'])
@login_required
@require_job_owner('job_id')
@require_ai_site_quota
def ai_site_regenerate(job_id):
    """
    🆕🆕🆕 PHASE 4 : Régénère le mini-site IA (VERSION SYNCHRONE - LEGACY).
    
    ⚠️ Cette route BLOQUE 10-40 secondes. Pour la version rapide, utiliser
    POST /api/jobs/<id>/ai-site/generate-stream avec le prompt précédent.
    
    CONSOMME 1 quota AI Site (sauf si échec).
    Crée une nouvelle version avec parent_template_id.
    
    Body:
        user_prompt: str (optionnel — utilise le précédent si absent)
        generation_level: str (optionnel)
    """
    logger.info("🐾" * 40)
    logger.info("🐾 [AI_SITE_REGENERATE] 🔄 DÉBUT RÉGÉNÉRATION (SYNC)")
    logger.info("🐾" * 40)
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        data = request.get_json() or {}
        user_prompt = data.get('user_prompt', '').strip() or None
        generation_level = data.get('generation_level', 'fast')
        
        logger.info(f"🐾 [AI_SITE_REGENERATE] 👤 user_id: {user_id}")
        logger.info(f"🐾 [AI_SITE_REGENERATE] 📋 job_id: {job_id}")
        logger.info(f"🐾 [AI_SITE_REGENERATE] 🎯 niveau: {generation_level}")
        logger.info(f"🐾 [AI_SITE_REGENERATE] 📝 prompt: {user_prompt[:150] if user_prompt else 'utilise le précédent'}")
        
        if generation_level not in ['fast', 'pro', 'advanced']:
            generation_level = 'fast'
        
        result = regenerate_ai_site(
            job_id=job_id,
            user_id=user_id,
            user_prompt=user_prompt,
            generation_level=generation_level
        )
        
        if result.get('success'):
            logger.info(f"🐾 [AI_SITE_REGENERATE] 🎉 SUCCÈS! Nouvelle version: {result.get('version')}")
            return jsonify(result), 200
        else:
            logger.error(f"🐾 [AI_SITE_REGENERATE] ❌ ÉCHEC: {result.get('error')}")
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [AI_SITE_REGENERATE] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>/ai-site/apply-preset', methods=['POST'])
@login_required
@require_job_owner('job_id')
def ai_site_apply_preset(job_id):
    """
    🆕🆕🆕 PHASE 4 : Applique un preset à une offre.
    
    ⚠️ IMPORTANT : NE CONSOMME JAMAIS de quota (les presets sont gratuits).
    Vérifie juste si l'utilisateur a accès aux presets premium.
    
    Body:
        preset_slug: str (obligatoire) — ex: 'modern-dark'
    """
    logger.info("🐾" * 40)
    logger.info("🐾 [AI_SITE_APPLY_PRESET] 📦 APPLICATION D'UN PRESET")
    logger.info("🐾" * 40)
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        data = request.get_json() or {}
        preset_slug = data.get('preset_slug', '').strip()
        
        logger.info(f"🐾 [AI_SITE_APPLY_PRESET] 👤 user_id: {user_id}")
        logger.info(f"🐾 [AI_SITE_APPLY_PRESET] 📋 job_id: {job_id}")
        logger.info(f"🐾 [AI_SITE_APPLY_PRESET] 🎨 preset: {preset_slug}")
        
        if not preset_slug:
            logger.warning("🐾 [AI_SITE_APPLY_PRESET] ❌ preset_slug manquant")
            return jsonify({
                'success': False,
                'error': 'preset_slug is required',
                'code': 'INVALID_PRESET'
            }), 400
        
        result = apply_preset(
            job_id=job_id,
            user_id=user_id,
            preset_slug=preset_slug
        )
        
        if result.get('success'):
            logger.info(f"🐾 [AI_SITE_APPLY_PRESET] 🎉 SUCCÈS! Preset '{preset_slug}' appliqué")
            logger.info(f"🐾 [AI_SITE_APPLY_PRESET]    Template ID: {result.get('template_id')}")
            logger.info(f"🐾 [AI_SITE_APPLY_PRESET]    Version: {result.get('version')}")
            logger.info(f"🐾 [AI_SITE_APPLY_PRESET]    Quota consommé: 0")
            return jsonify(result), 200
        else:
            error_msg = result.get('error', 'Failed to apply preset')
            code = result.get('code', 'PRESET_ERROR')
            logger.error(f"🐾 [AI_SITE_APPLY_PRESET] ❌ ÉCHEC: {error_msg}")
            
            status_code = 403 if code == 'PREMIUM_PRESET_REQUIRED' else 400
            return jsonify(result), status_code
        
    except Exception as e:
        logger.error(f"🐾 [AI_SITE_APPLY_PRESET] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>/ai-site/status', methods=['GET'])
@login_required
@require_job_owner('job_id')
def ai_site_status(job_id):
    """
    🆕🆕🆕 PHASE 4 : Récupère l'état actuel du template AI Site d'une offre.
    
    Returns:
        {
            success, has_template, template_id, version,
            ai_site_enabled, ai_site_preset, generation_status, created_at
        }
    """
    logger.info(f"🐾 [AI_SITE_STATUS] 📊 Status pour job_id: {job_id}")
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return jsonify({
                'success': False,
                'error': 'Job offer not found'
            }), 404
        
        template = get_job_site_template(job_id)
        
        if template:
            logger.info(f"🐾 [AI_SITE_STATUS] ✅ Template trouvé (ID: {template.get('id')}, v{template.get('version')})")
            return jsonify({
                'success': True,
                'has_template': True,
                'template_id': template.get('id'),
                'version': template.get('version'),
                'ai_site_enabled': job_offer.ai_site_enabled or False,
                'ai_site_preset': job_offer.ai_site_preset,
                'generation_status': template.get('generation_status'),
                'generation_level': template.get('generation_level'),
                'ai_model_used': template.get('ai_model_used'),
                'tokens_consumed': template.get('tokens_consumed'),
                'created_at': template.get('created_at'),
                'updated_at': template.get('updated_at'),
                'is_customized': template.get('is_customized'),
                'customization_count': template.get('customization_count')
            }), 200
        else:
            logger.info(f"🐾 [AI_SITE_STATUS] ℹ️ Aucun template pour job_id: {job_id}")
            return jsonify({
                'success': True,
                'has_template': False,
                'template_id': None,
                'version': None,
                'ai_site_enabled': job_offer.ai_site_enabled or False,
                'ai_site_preset': job_offer.ai_site_preset,
                'generation_status': None,
                'created_at': None
            }), 200
        
    except Exception as e:
        logger.error(f"🐾 [AI_SITE_STATUS] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>/ai-site/versions', methods=['GET'])
@login_required
@require_job_owner('job_id')
def ai_site_versions(job_id):
    """
    🆕🆕🆕 PHASE 4 : Récupère l'historique des versions du template AI Site.
    
    Returns:
        { success, versions: [...], total, current_version }
    """
    logger.info(f"🐾 [AI_SITE_VERSIONS] 📚 Versions pour job_id: {job_id}")
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        result = get_job_site_versions(job_id, user_id)
        
        if result.get('success'):
            logger.info(f"🐾 [AI_SITE_VERSIONS] ✅ {result.get('total')} version(s) trouvée(s)")
            return jsonify(result), 200
        else:
            logger.error(f"🐾 [AI_SITE_VERSIONS] ❌ ÉCHEC: {result.get('error')}")
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"🐾 [AI_SITE_VERSIONS] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/site-presets', methods=['GET'])
def list_site_presets():
    """
    🆕🆕🆕 PHASE 4 : Liste tous les presets disponibles.
    
    Route SEMI-PUBLIQUE : accessible sans login, mais si connecté,
    on indique quels presets sont accessibles (premium ou pas).
    
    Returns:
        { success, presets: [...], total, has_premium_access }
    """
    logger.info("🐾 [LIST_SITE_PRESETS] 📦 Récupération des presets")
    
    try:
        user_id = session.get('user_id')
        
        logger.info(f"🐾 [LIST_SITE_PRESETS] 👤 user_id: {user_id or 'anonymous'}")
        
        result = get_available_presets(user_id)
        
        if result.get('success'):
            logger.info(f"🐾 [LIST_SITE_PRESETS] ✅ {result.get('total')} preset(s) trouvé(s)")
            logger.info(f"🐾 [LIST_SITE_PRESETS]    Premium access: {result.get('has_premium_access')}")
            return jsonify(result), 200
        else:
            logger.error(f"🐾 [LIST_SITE_PRESETS] ❌ ÉCHEC: {result.get('error')}")
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"🐾 [LIST_SITE_PRESETS] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>/ai-site/toggle', methods=['POST'])
@login_required
@require_job_owner('job_id')
def ai_site_toggle(job_id):
    """
    🆕🆕🆕 PHASE 4 : Active ou désactive l'AI Site pour cette offre.
    
    Ne consomme PAS de quota. Juste un flag.
    
    Body:
        enabled: bool (obligatoire)
    """
    logger.info(f"🐾 [AI_SITE_TOGGLE] 🔄 Toggle pour job_id: {job_id}")
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        data = request.get_json() or {}
        
        if 'enabled' not in data:
            return jsonify({
                'success': False,
                'error': 'enabled field is required (boolean)',
                'code': 'MISSING_FIELD'
            }), 400
        
        enabled = bool(data['enabled'])
        
        logger.info(f"🐾 [AI_SITE_TOGGLE] 👤 user_id: {user_id}")
        logger.info(f"🐾 [AI_SITE_TOGGLE] 📋 job_id: {job_id}")
        logger.info(f"🐾 [AI_SITE_TOGGLE] 🎯 enabled: {enabled}")
        
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return jsonify({
                'success': False,
                'error': 'Job offer not found'
            }), 404
        
        if enabled and not job_offer.ai_site_template_id:
            logger.warning(f"🐾 [AI_SITE_TOGGLE] ⚠️ Tentative d'activation sans template existant")
            return jsonify({
                'success': False,
                'error': 'Cannot enable AI Site without a generated template. Please generate one first.',
                'code': 'NO_TEMPLATE'
            }), 400
        
        job_offer.ai_site_enabled = enabled
        job_offer.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"🐾 [AI_SITE_TOGGLE] ✅ AI Site {'activé' if enabled else 'désactivé'} pour job {job_id}")
        
        return jsonify({
            'success': True,
            'ai_site_enabled': job_offer.ai_site_enabled,
            'job_id': job_id
        }), 200
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [AI_SITE_TOGGLE] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/<int:job_id>/ai-site/preview', methods=['GET'])
@login_required
@require_job_owner('job_id')
def ai_site_preview(job_id):
    """
    🆕🆕🆕 PHASE 4 : Retourne le HTML + CSS du template AI Site pour l'iframe.
    
    DÉCISION : Format JSON { html, css } (recommandé pour iframe + future éditeur).
    
    Query params:
        version: int (optionnel — version spécifique, sinon la plus récente)
    
    Returns:
        { success, template_id, version, html, css, config, created_at }
    """
    logger.info(f"🐾 [AI_SITE_PREVIEW] 🖼️ Preview pour job_id: {job_id}")
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        version = request.args.get('version', type=int)
        
        logger.info(f"🐾 [AI_SITE_PREVIEW] 👤 user_id: {user_id}")
        logger.info(f"🐾 [AI_SITE_PREVIEW] 📋 job_id: {job_id}")
        logger.info(f"🐾 [AI_SITE_PREVIEW] 📌 version: {version or 'latest'}")
        
        template = get_job_site_template(job_id, version)
        
        if not template:
            logger.warning(f"🐾 [AI_SITE_PREVIEW] ❌ Aucun template trouvé pour job {job_id}")
            return jsonify({
                'success': False,
                'error': 'No template found for this job',
                'code': 'NO_TEMPLATE'
            }), 404
        
        logger.info(f"🐾 [AI_SITE_PREVIEW] ✅ Template trouvé (ID: {template.get('id')}, v{template.get('version')})")
        
        return jsonify({
            'success': True,
            'template_id': template.get('id'),
            'version': template.get('version'),
            'html': template.get('generated_html', ''),
            'css': template.get('generated_css', ''),
            'config': template.get('generated_config', {}),
            'generation_status': template.get('generation_status'),
            'generation_level': template.get('generation_level'),
            'is_customized': template.get('is_customized'),
            'customization_count': template.get('customization_count'),
            'created_at': template.get('created_at'),
            'updated_at': template.get('updated_at')
        }), 200
        
    except Exception as e:
        logger.error(f"🐾 [AI_SITE_PREVIEW] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕
# PHASE 5 : CV UPLOAD & ANALYSIS — 4 ROUTES
# ============================================================

@jobs_bp.route('/applications/<int:application_id>/upload-files', methods=['POST'])
@login_required
def upload_application_files_route(application_id):
    """
    🆕🆕🆕🆕 PHASE 5 : Upload des fichiers pour une candidature (CV, portfolio, etc.).
    
    Accepte : multipart/form-data avec 'files' (multi)
    
    Le candidat propriétaire de la candidature peut uploader.
    Types acceptés : PDF, DOCX, DOC, TXT, JPG, PNG, WEBP
    Limite : 5 fichiers max, taille max définie par le job (défaut 5MB, max 20MB)
    
    Returns:
        { success, files: [...], count, errors, has_extracted_cv, message }
    """
    logger.info("🐾" * 40)
    logger.info(f"🐾 [UPLOAD_APPLICATION_FILES] 📤 Upload pour candidature {application_id}")
    logger.info("🐾" * 40)
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        # Vérifier que la candidature existe et appartient au user
        application = JobApplication.query.get(application_id)
        if not application:
            logger.warning(f"🐾 [UPLOAD_APPLICATION_FILES] ❌ Candidature {application_id} non trouvée")
            return jsonify({
                'success': False,
                'error': 'Application not found',
                'code': 'NOT_FOUND'
            }), 404
        
        if application.user_id != user_id:
            logger.warning(f"🐾 [UPLOAD_APPLICATION_FILES] ⛔ user {user_id} n'est pas propriétaire de la candidature {application_id}")
            return jsonify({
                'success': False,
                'error': 'Unauthorized - Only the candidate can upload files',
                'code': 'UNAUTHORIZED'
            }), 403
        
        # Récupérer les fichiers depuis la requête
        files = request.files.getlist('files')
        
        if not files or len(files) == 0:
            logger.warning(f"🐾 [UPLOAD_APPLICATION_FILES] ❌ Aucun fichier fourni")
            return jsonify({
                'success': False,
                'error': 'No files provided. Use "files" field.',
                'code': 'NO_FILES'
            }), 400
        
        logger.info(f"🐾 [UPLOAD_APPLICATION_FILES] 📦 {len(files)} fichier(s) reçu(s)")
        
        # Appeler le handler
        result = upload_application_files(
            application_id=application_id,
            user_id=user_id,
            files=files
        )
        
        if result.get('success'):
            logger.info(f"🐾 [UPLOAD_APPLICATION_FILES] 🎉 SUCCÈS! {result.get('count')} fichier(s) uploadé(s)")
            if result.get('errors'):
                logger.warning(f"🐾 [UPLOAD_APPLICATION_FILES] ⚠️ {len(result['errors'])} erreur(s) mineure(s): {result['errors']}")
            return jsonify(result), 201
        else:
            logger.error(f"🐾 [UPLOAD_APPLICATION_FILES] ❌ ÉCHEC: {result.get('error')}")
            return jsonify(result), 400
    
    except Exception as e:
        logger.error("🐾" * 40)
        logger.error(f"🐾 [UPLOAD_APPLICATION_FILES] ❌ EXCEPTION: {str(e)}")
        logger.error("🐾" * 40)
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'type': type(e).__name__
        }), 500


@jobs_bp.route('/applications/<int:application_id>/analyze-cv', methods=['POST'])
@login_required
@require_application_owner
@require_cv_analysis_quota
def analyze_cv_route(application_id):
    """
    🆕🆕🆕🆕 PHASE 5 : Lance l'analyse IA du CV d'une candidature.
    
    CONSOMME 1 quota CV Analysis (sauf si échec).
    
    Seul le recruteur propriétaire du job peut déclencher l'analyse.
    
    Body (optionnel) :
        job_id: int — requis si non déduit de la candidature
    
    Returns:
        { success, ai_score, matched_skills, missing_skills, ai_summary,
          strengths, concerns, quota_remaining, analyzed_at }
    """
    logger.info("🐾" * 40)
    logger.info(f"🐾 [ANALYZE_CV] 🤖 Analyse IA pour candidature {application_id}")
    logger.info("🐾" * 40)
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        # Récupérer la candidature
        application = JobApplication.query.get(application_id)
        if not application:
            logger.warning(f"🐾 [ANALYZE_CV] ❌ Candidature {application_id} non trouvée")
            return jsonify({
                'success': False,
                'error': 'Application not found',
                'code': 'NOT_FOUND'
            }), 404
        
        # Récupérer le job_id depuis la candidature ou le body
        data = request.get_json() or {}
        job_id = data.get('job_id') or application.job_offer_id
        
        logger.info(f"🐾 [ANALYZE_CV] 👤 user_id: {user_id}")
        logger.info(f"🐾 [ANALYZE_CV] 📋 application_id: {application_id}")
        logger.info(f"🐾 [ANALYZE_CV] 📋 job_id: {job_id}")
        
        # Vérifier que l'utilisateur est bien le recruteur de ce job
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            logger.warning(f"🐾 [ANALYZE_CV] ❌ Offre {job_id} non trouvée")
            return jsonify({
                'success': False,
                'error': 'Job offer not found',
                'code': 'NOT_FOUND'
            }), 404
        
        if job_offer.user_id != user_id:
            logger.warning(f"🐾 [ANALYZE_CV] ⛔ user {user_id} n'est pas le recruteur du job {job_id}")
            return jsonify({
                'success': False,
                'error': 'Unauthorized - Only the recruiter can analyze CVs',
                'code': 'UNAUTHORIZED'
            }), 403
        
        # Appeler le handler
        result = analyze_cv_with_ai(
            application_id=application_id,
            user_id=user_id,
            job_id=job_id
        )
        
        if result.get('success'):
            logger.info(f"🐾 [ANALYZE_CV] 🎉 SUCCÈS! Score: {result.get('ai_score')}/100")
            logger.info(f"🐾 [ANALYZE_CV]    Matched skills: {len(result.get('matched_skills', []))}")
            logger.info(f"🐾 [ANALYZE_CV]    Missing skills: {len(result.get('missing_skills', []))}")
            logger.info(f"🐾 [ANALYZE_CV]    Quota restant: {result.get('quota_remaining')}")
            return jsonify(result), 200
        else:
            error_msg = result.get('error', 'Analysis failed')
            code = result.get('code', 'ANALYSIS_ERROR')
            logger.error(f"🐾 [ANALYZE_CV] ❌ ÉCHEC: {error_msg}")
            
            # Code de statut approprié
            status_map = {
                'INSUFFICIENT_CV_ANALYSIS_CREDITS': 402,
                'NO_CV_FILE': 400,
                'NO_EXTRACTED_TEXT': 400,
            }
            status_code = status_map.get(code, 400)
            return jsonify(result), status_code
    
    except Exception as e:
        logger.error("🐾" * 40)
        logger.error(f"🐾 [ANALYZE_CV] ❌ EXCEPTION: {str(e)}")
        logger.error("🐾" * 40)
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'type': type(e).__name__
        }), 500


@jobs_bp.route('/applications/<int:application_id>/files', methods=['GET'])
@login_required
def list_application_files_route(application_id):
    """
    🆕🆕🆕🆕 PHASE 5 : Liste les fichiers d'une candidature.
    
    Autorisé pour :
    - Le candidat propriétaire de la candidature
    - Le recruteur propriétaire du job
    - Un admin autorisé
    
    Returns:
        { success, files: [...], count, is_recruiter }
    """
    logger.info(f"🐾 [LIST_APPLICATION_FILES] 📋 Liste des fichiers pour candidature {application_id}")
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        result = get_application_files(application_id, user_id)
        
        if result.get('success'):
            logger.info(f"🐾 [LIST_APPLICATION_FILES] ✅ {result.get('count')} fichier(s) trouvé(s)")
            return jsonify(result), 200
        else:
            logger.error(f"🐾 [LIST_APPLICATION_FILES] ❌ ÉCHEC: {result.get('error')}")
            return jsonify(result), 403
        
    except Exception as e:
        logger.error(f"🐾 [LIST_APPLICATION_FILES] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@jobs_bp.route('/application-files/<int:file_id>', methods=['GET'])
def serve_application_file(file_id):
    """
    🆕🆕🆕🆕 PHASE 5 : Sert le fichier binaire d'une candidature.
    
    Route PUBLIQUE (pas de @login_required) pour permettre l'affichage
    dans les balises <a href> et <img>.
    
    La sécurité est assurée par l'ID non-devinable.
    
    Query params:
        download: bool (optionnel) — force le téléchargement
    
    Returns:
        Fichier binaire avec le bon MIME type
    """
    logger.info(f"🐾 [SERVE_APPLICATION_FILE] 📥 Service du fichier {file_id}")
    
    try:
        app_file = get_application_file_binary(file_id)
        
        if not app_file:
            logger.warning(f"🐾 [SERVE_APPLICATION_FILE] ❌ Fichier {file_id} non trouvé")
            return jsonify({
                'success': False,
                'error': 'File not found'
            }), 404
        
        # Forcer le téléchargement si demandé
        force_download = request.args.get('download', 'false').lower() == 'true'
        
        # Utiliser send_file pour servir le binaire
        return send_file(
            BytesIO(app_file['data']),
            mimetype=app_file['mime_type'],
            as_attachment=force_download,
            download_name=app_file.get('file_name', f'file_{file_id}')
        )
        
    except Exception as e:
        logger.error(f"🐾 [SERVE_APPLICATION_FILE] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕🆕
# PHASE 4-STREAMING : GÉNÉRATION TEMPS RÉEL (SSE + POLLING)
# ============================================================
# Ces routes permettent d'afficher la génération du mini-site IA
# en temps réel dans l'interface, au lieu d'attendre 10-40 secondes.
#
# Flux :
#   1. POST /api/jobs/<id>/ai-site/generate-stream   → retourne immédiatement
#      { success, template_id, stream_url }
#   2. GET  /api/jobs/ai-site/stream/<template_id>   → SSE (EventSource)
#      pousse les chunks au fur et à mesure
#   3. GET  /api/jobs/ai-site/stream-state/<template_id> → polling fallback
#      si SSE non supporté par le navigateur/proxy
# ============================================================


@jobs_bp.route('/<int:job_id>/ai-site/generate-stream', methods=['POST'])
@login_required
@require_job_owner('job_id')
@require_ai_site_quota
def ai_site_generate_stream(job_id):
    """
    🆕🆕🆕🆕🆕 PHASE 4-STREAMING : Lance une génération de mini-site IA
    en ARRIÈRE-PLAN et retourne IMMÉDIATEMENT.
    
    Contrairement à POST /ai-site/generate (bloquant 10-40s), cette route
    retourne en ~100ms avec un template_id et une URL de stream SSE.
    
    Le frontend peut ensuite ouvrir une connexion EventSource sur
    stream_url pour recevoir la progression en temps réel.
    
    CONSOMME 1 quota AI Site (sauf si échec au démarrage).
    
    Body:
        user_prompt: str (obligatoire) — Description du style souhaité
        generation_level: str (optionnel) — 'fast' | 'pro' | 'advanced'
        optional_sections: list (optionnel) — ['about', 'team', 'faq', ...]
    
    Returns:
        {
            success: True,
            template_id: int,
            version: int,
            status: 'generating',
            stream_url: '/api/jobs/ai-site/stream/<template_id>',
            poll_url: '/api/jobs/ai-site/stream-state/<template_id>',
            quota_remaining: int,
            job_id: int,
            job_title: str,
            message: str
        }
    """
    logger.info("🐾" * 40)
    logger.info("🐾 [AI_SITE_GENERATE_STREAM] 🚀 DÉBUT GÉNÉRATION ASYNC (STREAMING)")
    logger.info("🐾" * 40)
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            logger.warning("🐾 [AI_SITE_GENERATE_STREAM] ❌ User not authenticated")
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        data = request.get_json() or {}
        user_prompt = data.get('user_prompt', '').strip()
        generation_level = data.get('generation_level', 'fast')
        optional_sections = data.get('optional_sections', [])
        
        logger.info(f"🐾 [AI_SITE_GENERATE_STREAM] 👤 user_id: {user_id}")
        logger.info(f"🐾 [AI_SITE_GENERATE_STREAM] 📋 job_id: {job_id}")
        logger.info(f"🐾 [AI_SITE_GENERATE_STREAM] 🎯 niveau: {generation_level}")
        logger.info(f"🐾 [AI_SITE_GENERATE_STREAM] 📝 prompt: {user_prompt[:150]}...")
        logger.info(f"🐾 [AI_SITE_GENERATE_STREAM] 🧩 sections: {optional_sections}")
        
        # ============================================================
        # VALIDATION DU PROMPT
        # ============================================================
        if not user_prompt or len(user_prompt) < 3:
            logger.warning("🐾 [AI_SITE_GENERATE_STREAM] ❌ Prompt trop court")
            return jsonify({
                'success': False,
                'error': 'Please describe the site you want (minimum 3 characters)',
                'code': 'INVALID_PROMPT'
            }), 400
        
        # Valider le niveau
        if generation_level not in ['fast', 'pro', 'advanced']:
            logger.warning(f"🐾 [AI_SITE_GENERATE_STREAM] ⚠️ Niveau invalide, utilisation de 'fast'")
            generation_level = 'fast'
        
        # Valider les sections optionnelles
        if not isinstance(optional_sections, list):
            optional_sections = []
        
        valid_optional_sections = ['about', 'team', 'culture', 'faq', 'video', 'gallery']
        optional_sections = [s for s in optional_sections if s in valid_optional_sections]
        
        # ============================================================
        # LANCER LA GÉNÉRATION EN ARRIÈRE-PLAN
        # ============================================================
        logger.info(f"🐾 [AI_SITE_GENERATE_STREAM] 🔄 Appel generate_ai_site_streaming()...")
        
        # Récupérer l'app Flask pour le thread
        app_instance = current_app._get_current_object()
        
        result = generate_ai_site_streaming(
            job_id=job_id,
            user_id=user_id,
            user_prompt=user_prompt,
            generation_level=generation_level,
            optional_sections=optional_sections if optional_sections else None,
            app=app_instance
        )
        
        # ============================================================
        # TRAITEMENT DU RÉSULTAT
        # ============================================================
        if result.get('success'):
            template_id = result.get('template_id')
            
            logger.info("🐾" * 40)
            logger.info(f"🐾 [AI_SITE_GENERATE_STREAM] 🎉 GÉNÉRATION LANCÉE!")
            logger.info(f"🐾 [AI_SITE_GENERATE_STREAM]    Template ID: {template_id}")
            logger.info(f"🐾 [AI_SITE_GENERATE_STREAM]    Version: {result.get('version')}")
            logger.info(f"🐾 [AI_SITE_GENERATE_STREAM]    Quota restant: {result.get('quota_remaining')}")
            logger.info("🐾" * 40)
            
            # Enrichir le résultat avec les URLs de streaming
            result['stream_url'] = f'/api/jobs/ai-site/stream/{template_id}'
            result['poll_url'] = f'/api/jobs/ai-site/stream-state/{template_id}'
            
            return jsonify(result), 200
        else:
            error_msg = result.get('error', 'Failed to start generation')
            code = result.get('code', 'GENERATION_START_FAILED')
            logger.error(f"🐾 [AI_SITE_GENERATE_STREAM] ❌ ÉCHEC: {error_msg}")
            
            status_map = {
                'INSUFFICIENT_AI_SITE_CREDITS': 402,
            }
            status_code = status_map.get(code, 400)
            return jsonify(result), status_code
    
    except Exception as e:
        logger.error("🐾" * 40)
        logger.error(f"🐾 [AI_SITE_GENERATE_STREAM] ❌ EXCEPTION: {str(e)}")
        logger.error("🐾" * 40)
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'type': type(e).__name__
        }), 500


@jobs_bp.route('/ai-site/stream/<int:template_id>', methods=['GET'])
@login_required
def ai_site_stream(template_id):
    """
    🆕🆕🆕🆕🆕 PHASE 4-STREAMING : Route SSE (Server-Sent Events) qui pousse
    la progression de la génération en temps réel.
    
    Le frontend ouvre une connexion EventSource sur cette URL après avoir
    appelé /ai-site/generate-stream.
    
    Format des events SSE :
        data: {"status": "generating", "progress": 45, "chunk_count": 12, "stream_buffer": "..."}
        
        data: {"status": "generating", "progress": 70, ...}
        
        event: done
        data: {"status": "completed", "template_id": 42, "version": 1}
        
        event: error
        data: {"status": "failed", "error": "..."}
    
    La connexion se ferme automatiquement quand :
        - Le statut est 'completed' (event 'done')
        - Le statut est 'failed' (event 'error')
        - Timeout après 180 secondes
        - Le client se déconnecte (détection via GeneratorExit)
    
    Args:
        template_id: ID du JobSiteTemplate (retourné par generate-stream)
    
    Returns:
        Response avec mimetype 'text/event-stream'
    """
    logger.info(f"🐾 [AI_SITE_STREAM] 📡 Connexion SSE pour template_id: {template_id}")
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            logger.warning(f"🐾 [AI_SITE_STREAM] ❌ User not authenticated")
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        # ============================================================
        # VÉRIFICATION DES DROITS
        # ============================================================
        template = JobSiteTemplate.query.get(template_id)
        
        if not template:
            logger.warning(f"🐾 [AI_SITE_STREAM] ❌ Template {template_id} non trouvé")
            return jsonify({
                'success': False,
                'error': 'Template not found',
                'code': 'NOT_FOUND'
            }), 404
        
        if template.user_id != user_id and not is_authorized_admin(user_id):
            logger.warning(f"🐾 [AI_SITE_STREAM] ⛔ user {user_id} n'est pas propriétaire du template {template_id}")
            return jsonify({
                'success': False,
                'error': 'Unauthorized',
                'code': 'UNAUTHORIZED'
            }), 403
        
        logger.info(
            f"🐾 [AI_SITE_STREAM] ✅ Droits OK - "
            f"status={template.generation_status}, user_id={user_id}"
        )
        
        # ============================================================
        # GÉNÉRATEUR SSE
        # ============================================================
        def event_stream():
            """
            Générateur qui yield les events SSE.
            Polling interne toutes les 500ms sur get_generation_stream_state().
            """
            start_time = time.time()
            timeout_seconds = 180  # 3 minutes max
            poll_interval = 0.5    # 500ms entre chaque poll
            last_status = None
            last_progress = -1
            last_buffer_len = 0
            heartbeat_counter = 0
            
            try:
                while True:
                    # Check timeout
                    elapsed = time.time() - start_time
                    if elapsed > timeout_seconds:
                        logger.warning(
                            f"🐾 [AI_SITE_STREAM] ⏰ Timeout après {timeout_seconds}s "
                            f"(template_id={template_id})"
                        )
                        yield "event: error\n"
                        yield f"data: {json.dumps({'status': 'timeout', 'error': 'Generation timeout (180s)'})}\n\n"
                        break
                    
                    # Poll l'état du template
                    try:
                        state = get_generation_stream_state(template_id, user_id)
                    except Exception as poll_error:
                        logger.error(f"🐾 [AI_SITE_STREAM] ❌ Erreur polling: {poll_error}")
                        # Attendre un peu avant de réessayer
                        time.sleep(poll_interval)
                        continue
                    
                    if not state.get('success'):
                        logger.warning(
                            f"🐾 [AI_SITE_STREAM] ⚠️ État non-success: {state.get('status')}"
                        )
                        # Continuer à poller si l'erreur est temporaire
                        if state.get('status') in ('not_found', 'forbidden'):
                            yield "event: error\n"
                            yield f"data: {json.dumps({'status': 'error', 'error': state.get('error', 'Unknown')})}\n\n"
                            break
                        
                        time.sleep(poll_interval)
                        continue
                    
                    current_status = state.get('status', 'unknown')
                    current_progress = state.get('progress', 0)
                    current_buffer = state.get('stream_buffer', '')
                    current_buffer_len = len(current_buffer)
                    chunk_count = state.get('chunk_count', 0)
                    elapsed_sec = state.get('elapsed_seconds', elapsed)
                    
                    # ============================================================
                    # ENVOYER UN EVENT SI :
                    #   - Le statut a changé
                    #   - La progression a changé
                    #   - Le buffer a grandi de manière significative
                    #   - Sinon : heartbeat toutes les 15s
                    # ============================================================
                    status_changed = (current_status != last_status)
                    progress_changed = (current_progress != last_progress)
                    buffer_grew = (current_buffer_len > last_buffer_len + 100)
                    
                    if status_changed or progress_changed or buffer_grew:
                        # Envoi d'un event de mise à jour
                        payload = {
                            'status': current_status,
                            'progress': current_progress,
                            'chunk_count': chunk_count,
                            'stream_buffer': current_buffer,
                            'elapsed_seconds': elapsed_sec,
                            'buffer_size': current_buffer_len,
                        }
                        
                        yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                        
                        last_status = current_status
                        last_progress = current_progress
                        last_buffer_len = current_buffer_len
                        heartbeat_counter = 0
                    else:
                        # Heartbeat toutes les 15 secondes pour garder la connexion
                        heartbeat_counter += 1
                        if heartbeat_counter * poll_interval >= 15:
                            yield f": heartbeat {int(elapsed)}s\n\n"
                            heartbeat_counter = 0
                    
                    # ============================================================
                    # TERMINAISON
                    # ============================================================
                    if current_status == 'completed':
                        logger.info(
                            f"🐾 [AI_SITE_STREAM] ✅ Stream terminé (completed) "
                            f"en {elapsed:.1f}s - template_id={template_id}"
                        )
                        
                        done_payload = {
                            'status': 'completed',
                            'template_id': template_id,
                            'version': state.get('version'),
                            'job_id': state.get('job_id'),
                            'progress': 100,
                            'elapsed_seconds': elapsed_sec,
                        }
                        yield "event: done\n"
                        yield f"data: {json.dumps(done_payload, ensure_ascii=False)}\n\n"
                        break
                    
                    elif current_status == 'failed':
                        error_msg = state.get('error', 'Generation failed')
                        logger.warning(
                            f"🐾 [AI_SITE_STREAM] ❌ Stream terminé (failed) - "
                            f"template_id={template_id}, error={error_msg}"
                        )
                        
                        error_payload = {
                            'status': 'failed',
                            'error': error_msg,
                            'elapsed_seconds': elapsed_sec,
                        }
                        yield "event: error\n"
                        yield f"data: {json.dumps(error_payload, ensure_ascii=False)}\n\n"
                        break
                    
                    # Attendre avant le prochain poll
                    time.sleep(poll_interval)
            
            except GeneratorExit:
                # Le client s'est déconnecté
                logger.info(
                    f"🐾 [AI_SITE_STREAM] 🔌 Client déconnecté (GeneratorExit) "
                    f"- template_id={template_id}"
                )
                # Ne rien yield, juste sortir proprement
                raise
            
            except Exception as stream_error:
                logger.error(
                    f"🐾 [AI_SITE_STREAM] ❌ Erreur dans le stream: {stream_error}"
                )
                traceback.print_exc()
                try:
                    yield "event: error\n"
                    yield f"data: {json.dumps({'status': 'error', 'error': str(stream_error)})}\n\n"
                except Exception:
                    pass
        
        # ============================================================
        # RETOURNER LA RÉPONSE SSE
        # ============================================================
        # IMPORTANT : désactiver le buffering pour SSE
        headers = {
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',  # Pour Nginx : désactiver le buffering
            'Connection': 'keep-alive',
            'Content-Type': 'text/event-stream; charset=utf-8',
        }
        
        return Response(
            stream_with_context(event_stream()),
            mimetype='text/event-stream',
            headers=headers,
        )
    
    except Exception as e:
        logger.error(f"🐾 [AI_SITE_STREAM] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'type': type(e).__name__
        }), 500


@jobs_bp.route('/ai-site/stream-state/<int:template_id>', methods=['GET'])
@login_required
def ai_site_stream_state(template_id):
    """
    🆕🆕🆕🆕🆕 PHASE 4-STREAMING : Endpoint de polling (fallback SSE).
    
    Utilisé si le navigateur/proxy ne supporte pas les EventSource,
    ou en complément pour vérifier ponctuellement l'état.
    
    Contrairement à /stream (SSE), cette route retourne un JSON unique
    avec l'état actuel. Le client doit appeler cette route périodiquement
    (ex: toutes les 500ms) pour obtenir la progression.
    
    Args:
        template_id: ID du JobSiteTemplate
    
    Returns:
        {
            success, status, progress, chunk_count, stream_buffer,
            html, css, config, error, elapsed_seconds, job_id, version
        }
    """
    logger.debug(f"🐾 [AI_SITE_STREAM_STATE] 📊 Poll pour template_id: {template_id}")
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        # Appeler le helper de job_handlers
        state = get_generation_stream_state(template_id, user_id)
        
        if not state.get('success'):
            status_code = 404 if state.get('status') == 'not_found' else 403
            return jsonify(state), status_code
        
        return jsonify(state), 200
    
    except Exception as e:
        logger.error(f"🐾 [AI_SITE_STREAM_STATE] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'type': type(e).__name__
        }), 500


@jobs_bp.route('/ai-site/cleanup-stale', methods=['POST'])
@login_required
def ai_site_cleanup_stale():
    """
    🆕🆕🆕🆕🆕 PHASE 4-STREAMING : Nettoie les générations bloquées.
    
    Marque comme 'failed' tous les templates restés en 'generating'
    depuis plus de X secondes (par défaut 240s).
    
    Route ADMIN (réservée aux admins autorisés).
    
    Body (optionnel):
        timeout_seconds: int (défaut 240)
    
    Returns:
        { success, cleaned_count, message }
    """
    logger.info("🐾 [AI_SITE_CLEANUP_STALE] 🧹 Nettoyage des générations bloquées")
    
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated',
                'code': 'AUTH_REQUIRED'
            }), 401
        
        if not is_authorized_admin(user_id):
            logger.warning(f"🐾 [AI_SITE_CLEANUP_STALE] ⛔ user {user_id} n'est pas admin")
            return jsonify({
                'success': False,
                'error': 'Unauthorized - Admin access required',
                'code': 'UNAUTHORIZED'
            }), 403
        
        data = request.get_json() or {}
        timeout_seconds = data.get('timeout_seconds', 240)
        
        try:
            timeout_seconds = int(timeout_seconds)
            if timeout_seconds < 60:
                timeout_seconds = 60
        except (TypeError, ValueError):
            timeout_seconds = 240
        
        logger.info(f"🐾 [AI_SITE_CLEANUP_STALE] Timeout: {timeout_seconds}s")
        
        cleaned_count = cleanup_stale_generations(timeout_seconds=timeout_seconds)
        
        logger.info(f"🐾 [AI_SITE_CLEANUP_STALE] ✅ {cleaned_count} génération(s) nettoyée(s)")
        
        return jsonify({
            'success': True,
            'cleaned_count': cleaned_count,
            'timeout_seconds': timeout_seconds,
            'message': f'{cleaned_count} stale generation(s) cleaned'
        }), 200
    
    except Exception as e:
        logger.error(f"🐾 [AI_SITE_CLEANUP_STALE] ❌ EXCEPTION: {str(e)}")
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'type': type(e).__name__
        }), 500


# ============================================================
# 🏆 ANALYSE EN LOT DES CV (100+) — blueprint imbriqué
# Routes : /api/jobs/<job_id>/cv-screening/{preview,start,status,cancel}
# Doit rester en fin de fichier, AVANT l'enregistrement de jobs_bp sur l'app.
# ============================================================
try:
    from cv_screening import cv_screening_bp
    jobs_bp.register_blueprint(cv_screening_bp)
    logger.info("🏆 [CV_SCREENING] Blueprint d'analyse en lot enregistré")
except Exception as _cv_screen_err:
    logger.error(f"🏆 [CV_SCREENING] Non chargé : {_cv_screen_err}")

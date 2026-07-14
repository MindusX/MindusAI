"""
Job Handlers - Gestion des offres d'emploi et candidatures pour Mindus Forge
Gère la logique métier des offres d'emploi, des candidatures,
des notifications et des statistiques.

Fonctionnalités:
- Création, modification, suppression d'offres d'emploi
- Recherche avancée d'offres avec filtres
- Candidature aux offres
- Gestion des statuts de candidature
- Notifications pour les recruteurs et candidats
- Statistiques des offres
- Gestion des offres premium
VERSION AVEC LOGS DE DÉBOGAGE COMPLETS
"""

import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any
from sqlalchemy import or_, and_, func, desc, asc
import traceback

from models import db, User, JobOffer, JobApplication, Notification
from notification_handlers import create_notification

logger = logging.getLogger(__name__)


# ============================================================
# FONCTIONS DE GESTION DES OFFRES D'EMPLOI
# ============================================================

def create_job_offer(user_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Crée une nouvelle offre d'emploi.
    AVEC LOGS DE DÉBOGAGE COMPLETS.
    
    Args:
        user_id: ID du recruteur
        data: Dictionnaire des données de l'offre
    
    Returns:
        Dictionnaire avec le résultat de l'opération
    """
    logger.info("=" * 60)
    logger.info("📝 [CREATE_JOB_OFFER] Début de la création")
    logger.info("=" * 60)
    
    try:
        # ÉTAPE 1: Vérifier l'utilisateur
        logger.info(f"👤 [CREATE_JOB_OFFER] user_id: {user_id}")
        logger.info(f"📦 [CREATE_JOB_OFFER] data reçues: {data}")
        
        user = User.query.get(user_id)
        if not user:
            logger.error(f"❌ [CREATE_JOB_OFFER] Utilisateur {user_id} non trouvé")
            return {'success': False, 'error': 'User not found'}
        logger.info(f"✅ [CREATE_JOB_OFFER] Utilisateur trouvé: {user.name or user.username}")
        
        # ÉTAPE 2: Vérifier les champs obligatoires
        required_fields = ['title', 'company_name', 'location', 'description']
        missing_fields = []
        for field in required_fields:
            if field not in data or not data[field]:
                missing_fields.append(field)
                logger.warning(f"⚠️ [CREATE_JOB_OFFER] Champ manquant: {field}")
        
        if missing_fields:
            logger.error(f"❌ [CREATE_JOB_OFFER] Champs manquants: {missing_fields}")
            return {'success': False, 'error': f'Missing required fields: {", ".join(missing_fields)}'}
        logger.info("✅ [CREATE_JOB_OFFER] Tous les champs obligatoires sont présents")
        
        # ÉTAPE 3: Nettoyer et préparer les données
        try:
            title = data['title'].strip()
            company_name = data['company_name'].strip()
            location = data['location'].strip()
            description = data['description'].strip()
            logger.info(f"📝 [CREATE_JOB_OFFER] Titre: {title}")
            logger.info(f"🏢 [CREATE_JOB_OFFER] Entreprise: {company_name}")
            logger.info(f"📍 [CREATE_JOB_OFFER] Lieu: {location}")
        except Exception as e:
            logger.error(f"❌ [CREATE_JOB_OFFER] Erreur nettoyage données: {e}")
            return {'success': False, 'error': f'Data cleaning error: {str(e)}'}
        
        # ÉTAPE 4: Préparer les champs optionnels avec gestion des types
        try:
            responsibilities = data.get('responsibilities', [])
            if not isinstance(responsibilities, list):
                logger.warning(f"⚠️ [CREATE_JOB_OFFER] responsibilities n'est pas une liste, conversion")
                responsibilities = []
            
            requirements = data.get('requirements', [])
            if not isinstance(requirements, list):
                logger.warning(f"⚠️ [CREATE_JOB_OFFER] requirements n'est pas une liste, conversion")
                requirements = []
            
            benefits = data.get('benefits', [])
            if not isinstance(benefits, list):
                logger.warning(f"⚠️ [CREATE_JOB_OFFER] benefits n'est pas une liste, conversion")
                benefits = []
            
            logger.info(f"📋 [CREATE_JOB_OFFER] responsibilities: {len(responsibilities)} items")
            logger.info(f"📋 [CREATE_JOB_OFFER] requirements: {len(requirements)} items")
            logger.info(f"📋 [CREATE_JOB_OFFER] benefits: {len(benefits)} items")
            
        except Exception as e:
            logger.error(f"❌ [CREATE_JOB_OFFER] Erreur traitement listes: {e}")
            responsibilities = []
            requirements = []
            benefits = []
        
        # ÉTAPE 5: Gérer les salaires
        try:
            salary_min = data.get('salary_min')
            if salary_min is not None:
                salary_min = float(salary_min)
            
            salary_max = data.get('salary_max')
            if salary_max is not None:
                salary_max = float(salary_max)
            
            salary_currency = data.get('salary_currency', 'USD')
            salary_visible = data.get('salary_visible', True)
            
            logger.info(f"💰 [CREATE_JOB_OFFER] Salaire min: {salary_min}, max: {salary_max}, devise: {salary_currency}")
            
        except Exception as e:
            logger.error(f"❌ [CREATE_JOB_OFFER] Erreur traitement salaire: {e}")
            salary_min = None
            salary_max = None
            salary_currency = 'USD'
            salary_visible = True
        
        # ÉTAPE 6: Gérer les dates
        try:
            expiry_date = data.get('expiry_date')
            if expiry_date and isinstance(expiry_date, str):
                from datetime import datetime
                expiry_date = datetime.fromisoformat(expiry_date.replace('Z', '+00:00'))
            logger.info(f"📅 [CREATE_JOB_OFFER] Date d'expiration: {expiry_date}")
        except Exception as e:
            logger.warning(f"⚠️ [CREATE_JOB_OFFER] Erreur parsing date: {e}")
            expiry_date = None
        
        # ÉTAPE 7: Créer l'offre
        try:
            logger.info("🔄 [CREATE_JOB_OFFER] Création de l'objet JobOffer...")
            
            job_offer = JobOffer(
                user_id=user_id,
                title=title,
                company_name=company_name,
                company_logo_url=data.get('company_logo_url'),
                location=location,
                work_model=data.get('work_model', 'On-site'),
                job_type=data.get('job_type', 'Full-time'),
                description=description,
                responsibilities=responsibilities,
                requirements=requirements,
                benefits=benefits,
                salary_min=salary_min,
                salary_max=salary_max,
                salary_currency=salary_currency,
                salary_visible=salary_visible,
                is_active=data.get('is_active', True),
                is_premium=data.get('is_premium', False),
                expiry_date=expiry_date
            )
            
            logger.info(f"✅ [CREATE_JOB_OFFER] Objet JobOffer créé: {job_offer}")
            
        except Exception as e:
            logger.error(f"❌ [CREATE_JOB_OFFER] Erreur création objet: {e}")
            traceback.print_exc()
            return {'success': False, 'error': f'Object creation error: {str(e)}'}
        
        # ÉTAPE 8: Sauvegarder en base de données
        try:
            logger.info("💾 [CREATE_JOB_OFFER] Sauvegarde en base de données...")
            db.session.add(job_offer)
            db.session.commit()
            logger.info(f"✅ [CREATE_JOB_OFFER] Offre sauvegardée avec ID: {job_offer.id}")
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"❌ [CREATE_JOB_OFFER] Erreur sauvegarde DB: {e}")
            traceback.print_exc()
            return {'success': False, 'error': f'Database error: {str(e)}'}
        
        # ÉTAPE 9: Retourner le résultat
        logger.info(f"✅ [CREATE_JOB_OFFER] Offre créée avec succès: {job_offer.title} (ID: {job_offer.id})")
        logger.info("=" * 60)
        
        return {
            'success': True,
            'job_offer': job_offer.to_dict(user_id)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error("=" * 60)
        logger.error(f"❌ [CREATE_JOB_OFFER] EXCEPTION GÉNÉRALE: {str(e)}")
        logger.error("=" * 60)
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def get_job_offer(job_id: int, current_user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """
    Récupère les détails d'une offre d'emploi.
    Incrémente le compteur de vues si l'utilisateur n'est pas le propriétaire.
    
    Args:
        job_id: ID de l'offre
        current_user_id: ID de l'utilisateur connecté (optionnel)
    
    Returns:
        Dictionnaire des détails de l'offre ou None
    """
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return None
        
        # Incrémenter les vues si l'utilisateur n'est pas le propriétaire
        if current_user_id and current_user_id != job_offer.user_id:
            job_offer.increment_views()
        
        return job_offer.to_dict(current_user_id)
        
    except Exception as e:
        logger.error(f"❌ Erreur get_job_offer: {e}")
        return None


def get_all_job_offers(
    query: Optional[str] = None,
    location: Optional[str] = None,
    work_model: Optional[str] = None,
    job_type: Optional[str] = None,
    company_name: Optional[str] = None,
    salary_min: Optional[float] = None,
    salary_max: Optional[float] = None,
    is_active: bool = True,
    is_premium: Optional[bool] = None,
    user_id: Optional[int] = None,
    page: int = 1,
    per_page: int = 20,
    current_user_id: Optional[int] = None
) -> Dict[str, Any]:
    """
    Recherche avancée d'offres d'emploi avec multiples filtres.
    
    Args:
        query: Terme de recherche (titre, description, entreprise)
        location: Filtre par localisation
        work_model: Filtre par modèle de travail (On-site, Remote, Hybrid)
        job_type: Filtre par type de contrat (Full-time, Part-time, Contract, etc.)
        company_name: Filtre par nom d'entreprise
        salary_min: Salaire minimum
        salary_max: Salaire maximum
        is_active: Filtrer par statut actif/inactif
        is_premium: Filtrer par offre premium
        user_id: Filtrer par utilisateur (pour les offres d'un recruteur)
        page: Numéro de page
        per_page: Nombre de résultats par page
        current_user_id: ID de l'utilisateur connecté
    
    Returns:
        Dictionnaire avec les résultats et pagination
    """
    try:
        # Requête de base
        query_obj = JobOffer.query
        
        # Filtrer par statut actif (par défaut: uniquement les actives)
        if is_active is not None:
            query_obj = query_obj.filter_by(is_active=is_active)
        
        # Si is_active est False, on peut voir toutes les offres (pour l'admin)
        # Sinon, on ne montre que les offres actives
        if is_active:
            # Exclure les offres expirées
            query_obj = query_obj.filter(
                or_(
                    JobOffer.expiry_date.is_(None),
                    JobOffer.expiry_date > datetime.utcnow()
                )
            )
        
        # Recherche textuelle
        if query:
            search_term = f"%{query.strip()}%"
            query_obj = query_obj.filter(
                or_(
                    JobOffer.title.ilike(search_term),
                    JobOffer.description.ilike(search_term),
                    JobOffer.company_name.ilike(search_term),
                    JobOffer.location.ilike(search_term)
                )
            )
        
        # Filtres
        if location:
            query_obj = query_obj.filter(JobOffer.location.ilike(f"%{location.strip()}%"))
        
        if work_model:
            query_obj = query_obj.filter_by(work_model=work_model)
        
        if job_type:
            query_obj = query_obj.filter_by(job_type=job_type)
        
        if company_name:
            query_obj = query_obj.filter(JobOffer.company_name.ilike(f"%{company_name.strip()}%"))
        
        if salary_min is not None:
            query_obj = query_obj.filter(
                or_(
                    JobOffer.salary_min >= salary_min,
                    JobOffer.salary_max >= salary_min
                )
            )
        
        if salary_max is not None:
            query_obj = query_obj.filter(
                or_(
                    JobOffer.salary_max <= salary_max,
                    JobOffer.salary_min <= salary_max
                )
            )
        
        if is_premium is not None:
            query_obj = query_obj.filter_by(is_premium=is_premium)
        
        if user_id:
            query_obj = query_obj.filter_by(user_id=user_id)
        
        # Pagination
        total = query_obj.count()
        offset = (page - 1) * per_page
        
        job_offers = query_obj.order_by(
            desc(JobOffer.is_premium),  # Offres premium en premier
            desc(JobOffer.created_at)
        ).offset(offset).limit(per_page).all()
        
        # Formater les résultats
        results = []
        for offer in job_offers:
            results.append(offer.to_dict(current_user_id))
        
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        
        return {
            'success': True,
            'job_offers': results,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total': total,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            },
            'filters_used': {
                'query': query,
                'location': location,
                'work_model': work_model,
                'job_type': job_type,
                'company_name': company_name,
                'salary_min': salary_min,
                'salary_max': salary_max,
                'is_active': is_active,
                'is_premium': is_premium,
                'user_id': user_id
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_all_job_offers: {e}")
        import traceback
        traceback.print_exc()
        return {'success': False, 'error': str(e), 'job_offers': []}


def update_job_offer(job_id: int, user_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Met à jour une offre d'emploi.
    Seul le propriétaire peut modifier l'offre.
    AVEC LOGS DE DÉBOGAGE.
    
    Args:
        job_id: ID de l'offre
        user_id: ID de l'utilisateur (propriétaire)
        data: Dictionnaire des données à mettre à jour
    
    Returns:
        Dictionnaire avec le résultat de l'opération
    """
    logger.info(f"📝 [UPDATE_JOB_OFFER] user_id: {user_id}, job_id: {job_id}")
    logger.info(f"📦 [UPDATE_JOB_OFFER] data: {data}")
    
    try:
        # Récupérer l'offre
        job_offer = JobOffer.query.filter_by(id=job_id, user_id=user_id).first()
        if not job_offer:
            logger.warning(f"⚠️ [UPDATE_JOB_OFFER] Offre non trouvée ou non autorisée")
            return {'success': False, 'error': 'Job offer not found or unauthorized'}
        
        logger.info(f"✅ [UPDATE_JOB_OFFER] Offre trouvée: {job_offer.title}")
        
        # Champs modifiables
        updatable_fields = [
            'title', 'company_name', 'company_logo_url', 'location',
            'work_model', 'job_type', 'description',
            'responsibilities', 'requirements', 'benefits',
            'salary_min', 'salary_max', 'salary_currency', 'salary_visible',
            'is_active', 'is_premium', 'expiry_date'
        ]
        
        # Mettre à jour les champs
        updated_count = 0
        for field in updatable_fields:
            if field in data:
                old_value = getattr(job_offer, field)
                setattr(job_offer, field, data[field])
                updated_count += 1
                logger.info(f"🔄 [UPDATE_JOB_OFFER] {field}: {old_value} -> {data[field]}")
        
        job_offer.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"✅ Offre d'emploi mise à jour par user {user_id}: {job_offer.title} ({updated_count} champs)")
        
        return {
            'success': True,
            'job_offer': job_offer.to_dict(user_id)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur update_job_offer: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def delete_job_offer(job_id: int, user_id: int) -> Dict[str, Any]:
    """
    Supprime une offre d'emploi (soft delete en la désactivant).
    Seul le propriétaire ou un admin peut supprimer l'offre.
    
    Args:
        job_id: ID de l'offre
        user_id: ID de l'utilisateur
    
    Returns:
        Dictionnaire avec le résultat de l'opération
    """
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        # Vérifier les droits (propriétaire ou admin)
        is_admin = user_id and User.query.get(user_id) and User.query.get(user_id).is_admin
        
        if job_offer.user_id != user_id and not is_admin:
            return {'success': False, 'error': 'Unauthorized to delete this job offer'}
        
        # Soft delete: désactiver l'offre
        job_offer.is_active = False
        job_offer.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"🗑️ Offre d'emploi désactivée par user {user_id}: {job_offer.title}")
        
        return {'success': True, 'message': 'Job offer deleted successfully'}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur delete_job_offer: {e}")
        return {'success': False, 'error': str(e)}


def get_job_offer_stats(user_id: int) -> Dict[str, Any]:
    """
    Récupère les statistiques des offres d'emploi d'un utilisateur.
    
    Args:
        user_id: ID du recruteur
    
    Returns:
        Dictionnaire avec les statistiques
    """
    try:
        # Toutes les offres
        total_offers = JobOffer.query.filter_by(user_id=user_id).count()
        active_offers = JobOffer.query.filter_by(user_id=user_id, is_active=True).count()
        inactive_offers = JobOffer.query.filter_by(user_id=user_id, is_active=False).count()
        premium_offers = JobOffer.query.filter_by(user_id=user_id, is_premium=True).count()
        
        # Statistiques des candidatures
        from sqlalchemy import func
        
        # Récupérer les IDs des offres
        offer_ids = db.session.query(JobOffer.id).filter_by(user_id=user_id).subquery()
        
        total_applications = JobApplication.query.filter(
            JobApplication.job_offer_id.in_(offer_ids)
        ).count()
        
        pending_applications = JobApplication.query.filter(
            JobApplication.job_offer_id.in_(offer_ids),
            JobApplication.status == 'pending'
        ).count()
        
        reviewed_applications = JobApplication.query.filter(
            JobApplication.job_offer_id.in_(offer_ids),
            JobApplication.status == 'reviewed'
        ).count()
        
        shortlisted_applications = JobApplication.query.filter(
            JobApplication.job_offer_id.in_(offer_ids),
            JobApplication.status == 'shortlisted'
        ).count()
        
        rejected_applications = JobApplication.query.filter(
            JobApplication.job_offer_id.in_(offer_ids),
            JobApplication.status == 'rejected'
        ).count()
        
        hired_applications = JobApplication.query.filter(
            JobApplication.job_offer_id.in_(offer_ids),
            JobApplication.status == 'hired'
        ).count()
        
        # Total des vues
        total_views = db.session.query(func.sum(JobOffer.views_count)).filter_by(user_id=user_id).scalar() or 0
        
        return {
            'success': True,
            'stats': {
                'total_offers': total_offers,
                'active_offers': active_offers,
                'inactive_offers': inactive_offers,
                'premium_offers': premium_offers,
                'total_applications': total_applications,
                'applications_by_status': {
                    'pending': pending_applications,
                    'reviewed': reviewed_applications,
                    'shortlisted': shortlisted_applications,
                    'rejected': rejected_applications,
                    'hired': hired_applications
                },
                'total_views': total_views
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_job_offer_stats: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS DE GESTION DES CANDIDATURES
# ============================================================

def apply_to_job(user_id: int, job_id: int, cover_letter: Optional[str] = None) -> Dict[str, Any]:
    """
    Permet à un utilisateur de postuler à une offre d'emploi.
    AVEC LOGS DE DÉBOGAGE.
    
    Args:
        user_id: ID du candidat
        job_id: ID de l'offre
        cover_letter: Lettre de motivation (optionnelle)
    
    Returns:
        Dictionnaire avec le résultat de l'opération
    """
    logger.info(f"📝 [APPLY_TO_JOB] user_id: {user_id}, job_id: {job_id}")
    
    try:
        # Vérifier que l'offre existe et est active
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        if not job_offer.is_active:
            return {'success': False, 'error': 'This job offer is no longer active'}
        
        # Vérifier que l'offre n'est pas expirée
        if job_offer.expiry_date and job_offer.expiry_date < datetime.utcnow():
            return {'success': False, 'error': 'This job offer has expired'}
        
        # Vérifier que l'utilisateur ne postule pas à sa propre offre
        if job_offer.user_id == user_id:
            return {'success': False, 'error': 'You cannot apply to your own job offer'}
        
        # Vérifier si l'utilisateur a déjà postulé
        existing_application = JobApplication.query.filter_by(
            user_id=user_id,
            job_offer_id=job_id
        ).first()
        
        if existing_application:
            return {'success': False, 'error': 'You have already applied to this job'}
        
        # Créer la candidature
        application = JobApplication(
            user_id=user_id,
            job_offer_id=job_id,
            cover_letter=cover_letter,
            status='pending',
            applied_at=datetime.utcnow()
        )
        
        db.session.add(application)
        
        # Incrémenter le compteur de candidatures de l'offre
        job_offer.increment_applications()
        
        db.session.commit()
        
        logger.info(f"📝 Candidature déposée par user {user_id} pour l'offre {job_id}")
        
        # ============================================================
        # CRÉER UNE NOTIFICATION POUR LE RECRUTEUR
        # ============================================================
        try:
            candidate = User.query.get(user_id)
            create_notification(
                user_id=job_offer.user_id,
                notification_type='job_application',
                title='📩 Nouvelle candidature reçue',
                message=f'{candidate.name or candidate.username} a postulé à votre offre "{job_offer.title}"',
                link=f'/jobs/{job_id}/applications',
                extra_data={
                    'job_id': job_id,
                    'job_title': job_offer.title,
                    'candidate_id': user_id,
                    'candidate_name': candidate.name or candidate.username,
                    'application_id': application.id
                }
            )
            logger.info(f"🔔 Notification envoyée au recruteur {job_offer.user_id}")
        except Exception as notif_error:
            logger.warning(f"⚠️ Erreur création notification candidature: {notif_error}")
        
        return {
            'success': True,
            'message': 'Application submitted successfully',
            'application': application.to_dict(user_id)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur apply_to_job: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def get_application(application_id: int, user_id: int) -> Dict[str, Any]:
    """
    Récupère les détails d'une candidature.
    Le recruteur peut voir tous les détails, le candidat uniquement ses propres candidatures.
    
    Args:
        application_id: ID de la candidature
        user_id: ID de l'utilisateur connecté
    
    Returns:
        Dictionnaire avec les détails de la candidature
    """
    try:
        application = JobApplication.query.get(application_id)
        if not application:
            return {'success': False, 'error': 'Application not found'}
        
        # Vérifier les droits
        job_offer = JobOffer.query.get(application.job_offer_id)
        is_recruiter = job_offer and job_offer.user_id == user_id
        is_candidate = application.user_id == user_id
        
        if not is_recruiter and not is_candidate:
            return {'success': False, 'error': 'Unauthorized'}
        
        return {
            'success': True,
            'application': application.to_dict(user_id)
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_application: {e}")
        return {'success': False, 'error': str(e)}


def get_applications_for_job(job_id: int, user_id: int, page: int = 1, per_page: int = 20) -> Dict[str, Any]:
    """
    Récupère toutes les candidatures pour une offre d'emploi.
    Seul le recruteur peut voir les candidatures.
    
    Args:
        job_id: ID de l'offre
        user_id: ID de l'utilisateur connecté
        page: Numéro de page
        per_page: Nombre de résultats par page
    
    Returns:
        Dictionnaire avec les résultats et pagination
    """
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        # Vérifier que l'utilisateur est le recruteur
        if job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized to view applications'}
        
        # Récupérer les candidatures
        query = JobApplication.query.filter_by(job_offer_id=job_id)
        total = query.count()
        offset = (page - 1) * per_page
        
        applications = query.order_by(
            desc(JobApplication.applied_at)
        ).offset(offset).limit(per_page).all()
        
        results = [app.to_dict(user_id) for app in applications]
        
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        
        # Statistiques des statuts
        status_counts = {}
        for status in ['pending', 'reviewed', 'shortlisted', 'rejected', 'hired']:
            status_counts[status] = JobApplication.query.filter_by(
                job_offer_id=job_id,
                status=status
            ).count()
        
        return {
            'success': True,
            'applications': results,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total': total,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            },
            'status_counts': status_counts
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_applications_for_job: {e}")
        return {'success': False, 'error': str(e)}


def get_user_applications(user_id: int, page: int = 1, per_page: int = 20) -> Dict[str, Any]:
    """
    Récupère toutes les candidatures d'un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
        page: Numéro de page
        per_page: Nombre de résultats par page
    
    Returns:
        Dictionnaire avec les résultats et pagination
    """
    try:
        query = JobApplication.query.filter_by(user_id=user_id)
        total = query.count()
        offset = (page - 1) * per_page
        
        applications = query.order_by(
            desc(JobApplication.applied_at)
        ).offset(offset).limit(per_page).all()
        
        results = [app.to_dict(user_id) for app in applications]
        
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        
        # Statistiques des statuts
        status_counts = {}
        for status in ['pending', 'reviewed', 'shortlisted', 'rejected', 'hired']:
            status_counts[status] = JobApplication.query.filter_by(
                user_id=user_id,
                status=status
            ).count()
        
        return {
            'success': True,
            'applications': results,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total': total,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            },
            'status_counts': status_counts
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_user_applications: {e}")
        return {'success': False, 'error': str(e)}


def update_application_status(
    application_id: int,
    user_id: int,
    new_status: str,
    recruiter_notes: Optional[str] = None
) -> Dict[str, Any]:
    """
    Met à jour le statut d'une candidature.
    Seul le recruteur peut modifier le statut.
    
    Args:
        application_id: ID de la candidature
        user_id: ID de l'utilisateur (recruteur)
        new_status: Nouveau statut (pending, reviewed, shortlisted, rejected, hired)
        recruiter_notes: Notes du recruteur (optionnelles)
    
    Returns:
        Dictionnaire avec le résultat de l'opération
    """
    try:
        application = JobApplication.query.get(application_id)
        if not application:
            return {'success': False, 'error': 'Application not found'}
        
        # Vérifier que l'utilisateur est le recruteur
        job_offer = JobOffer.query.get(application.job_offer_id)
        if not job_offer or job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized to update this application'}
        
        # Valider le statut
        allowed_statuses = ['pending', 'reviewed', 'shortlisted', 'rejected', 'hired']
        if new_status not in allowed_statuses:
            return {'success': False, 'error': f'Invalid status. Must be one of: {", ".join(allowed_statuses)}'}
        
        # Sauvegarder l'ancien statut pour la notification
        old_status = application.status
        
        # Mettre à jour
        application.update_status(new_status, recruiter_notes)
        
        logger.info(f"🔄 Statut de candidature {application_id} mis à jour: {old_status} -> {new_status}")
        
        # ============================================================
        # CRÉER UNE NOTIFICATION POUR LE CANDIDAT
        # ============================================================
        try:
            status_messages = {
                'reviewed': '📋 Votre candidature est en cours d\'examen',
                'shortlisted': '⭐ Vous avez été présélectionné(e) pour ce poste',
                'rejected': '❌ Votre candidature n\'a pas été retenue',
                'hired': '🎉 Félicitations ! Vous avez été embauché(e) !'
            }
            
            if new_status in status_messages:
                job_title = job_offer.title
                create_notification(
                    user_id=application.user_id,
                    notification_type='job_status_update',
                    title=status_messages[new_status],
                    message=f'Pour l\'offre "{job_title}" - Statut: {new_status}',
                    link=f'/jobs/{job_offer.id}',
                    extra_data={
                        'job_id': job_offer.id,
                        'job_title': job_title,
                        'application_id': application.id,
                        'old_status': old_status,
                        'new_status': new_status
                    }
                )
                logger.info(f"🔔 Notification envoyée au candidat {application.user_id}")
        except Exception as notif_error:
            logger.warning(f"⚠️ Erreur création notification statut: {notif_error}")
        
        return {
            'success': True,
            'application': application.to_dict(user_id)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur update_application_status: {e}")
        return {'success': False, 'error': str(e)}


def withdraw_application(application_id: int, user_id: int) -> Dict[str, Any]:
    """
    Permet à un candidat de retirer sa candidature.
    
    Args:
        application_id: ID de la candidature
        user_id: ID de l'utilisateur (candidat)
    
    Returns:
        Dictionnaire avec le résultat de l'opération
    """
    try:
        application = JobApplication.query.get(application_id)
        if not application:
            return {'success': False, 'error': 'Application not found'}
        
        # Vérifier que l'utilisateur est le candidat
        if application.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized to withdraw this application'}
        
        # Vérifier que la candidature est en attente
        if application.status != 'pending':
            return {'success': False, 'error': 'Cannot withdraw a reviewed application'}
        
        # Supprimer la candidature
        db.session.delete(application)
        
        # Décrémenter le compteur de candidatures de l'offre
        job_offer = JobOffer.query.get(application.job_offer_id)
        if job_offer and job_offer.applications_count > 0:
            job_offer.applications_count -= 1
        
        db.session.commit()
        
        logger.info(f"🗑️ Candidature {application_id} retirée par user {user_id}")
        
        return {'success': True, 'message': 'Application withdrawn successfully'}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur withdraw_application: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS ADMINISTRATIVES
# ============================================================

def get_all_applications_admin(admin_user_id: int, page: int = 1, per_page: int = 20) -> Dict[str, Any]:
    """
    Récupère toutes les candidatures pour l'admin.
    Seul un administrateur peut accéder à cette fonction.
    
    Args:
        admin_user_id: ID de l'admin
        page: Numéro de page
        per_page: Nombre de résultats par page
    
    Returns:
        Dictionnaire avec les résultats et pagination
    """
    try:
        # Vérifier que l'utilisateur est admin
        user = User.query.get(admin_user_id)
        if not user or not user.is_admin:
            return {'success': False, 'error': 'Unauthorized'}
        
        query = JobApplication.query
        total = query.count()
        offset = (page - 1) * per_page
        
        applications = query.order_by(
            desc(JobApplication.applied_at)
        ).offset(offset).limit(per_page).all()
        
        results = [app.to_dict(admin_user_id) for app in applications]
        
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        
        return {
            'success': True,
            'applications': results,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total': total,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_all_applications_admin: {e}")
        return {'success': False, 'error': str(e)}


def toggle_job_offer_premium(job_id: int, admin_user_id: int) -> Dict[str, Any]:
    """
    Active ou désactive le statut premium d'une offre.
    Seul un administrateur peut modifier ce statut.
    
    Args:
        job_id: ID de l'offre
        admin_user_id: ID de l'admin
    
    Returns:
        Dictionnaire avec le résultat de l'opération
    """
    try:
        # Vérifier que l'utilisateur est admin
        user = User.query.get(admin_user_id)
        if not user or not user.is_admin:
            return {'success': False, 'error': 'Unauthorized'}
        
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        job_offer.is_premium = not job_offer.is_premium
        job_offer.updated_at = datetime.utcnow()
        db.session.commit()
        
        status = "activé" if job_offer.is_premium else "désactivé"
        logger.info(f"👑 Statut premium {status} pour l'offre {job_id} par admin {admin_user_id}")
        
        return {
            'success': True,
            'is_premium': job_offer.is_premium,
            'message': f'Premium status {status}'
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur toggle_job_offer_premium: {e}")
        return {'success': False, 'error': str(e)}


def get_job_offer_analytics(admin_user_id: int) -> Dict[str, Any]:
    """
    Récupère les statistiques globales des offres d'emploi pour l'admin.
    
    Args:
        admin_user_id: ID de l'admin
    
    Returns:
        Dictionnaire avec les statistiques globales
    """
    try:
        # Vérifier que l'utilisateur est admin
        user = User.query.get(admin_user_id)
        if not user or not user.is_admin:
            return {'success': False, 'error': 'Unauthorized'}
        
        # Statistiques des offres
        total_offers = JobOffer.query.count()
        active_offers = JobOffer.query.filter_by(is_active=True).count()
        inactive_offers = JobOffer.query.filter_by(is_active=False).count()
        premium_offers = JobOffer.query.filter_by(is_premium=True).count()
        expired_offers = JobOffer.query.filter(
            JobOffer.expiry_date < datetime.utcnow(),
            JobOffer.is_active == True
        ).count()
        
        # Statistiques des candidatures
        total_applications = JobApplication.query.count()
        
        applications_by_status = {}
        for status in ['pending', 'reviewed', 'shortlisted', 'rejected', 'hired']:
            applications_by_status[status] = JobApplication.query.filter_by(status=status).count()
        
        # Top 5 des recruteurs
        top_recruiters = db.session.query(
            JobOffer.user_id,
            User.name,
            func.count(JobOffer.id).label('offers_count')
        ).join(User, User.id == JobOffer.user_id).group_by(
            JobOffer.user_id, User.name
        ).order_by(desc('offers_count')).limit(5).all()
        
        # Top 5 des entreprises
        top_companies = db.session.query(
            JobOffer.company_name,
            func.count(JobOffer.id).label('offers_count')
        ).group_by(JobOffer.company_name).order_by(desc('offers_count')).limit(5).all()
        
        # Total des vues
        total_views = db.session.query(func.sum(JobOffer.views_count)).scalar() or 0
        
        return {
            'success': True,
            'analytics': {
                'offers': {
                    'total': total_offers,
                    'active': active_offers,
                    'inactive': inactive_offers,
                    'premium': premium_offers,
                    'expired': expired_offers
                },
                'applications': {
                    'total': total_applications,
                    'by_status': applications_by_status
                },
                'top_recruiters': [
                    {
                        'user_id': r[0],
                        'name': r[1] or 'Unknown',
                        'offers_count': r[2]
                    } for r in top_recruiters
                ],
                'top_companies': [
                    {
                        'company_name': c[0],
                        'offers_count': c[1]
                    } for c in top_companies
                ],
                'total_views': total_views
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_job_offer_analytics: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS UTILITAIRES
# ============================================================

def get_work_model_options() -> List[Dict[str, str]]:
    """Retourne les options de modèle de travail pour le frontend."""
    return [
        {'value': 'On-site', 'label': 'On-site'},
        {'value': 'Remote', 'label': 'Remote'},
        {'value': 'Hybrid', 'label': 'Hybrid'}
    ]


def get_job_type_options() -> List[Dict[str, str]]:
    """Retourne les options de type de contrat pour le frontend."""
    return [
        {'value': 'Full-time', 'label': 'Full-time'},
        {'value': 'Part-time', 'label': 'Part-time'},
        {'value': 'Contract', 'label': 'Contract'},
        {'value': 'Internship', 'label': 'Internship'},
        {'value': 'Freelance', 'label': 'Freelance'}
    ]


def get_application_status_options() -> List[Dict[str, str]]:
    """Retourne les options de statut de candidature pour le frontend."""
    return [
        {'value': 'pending', 'label': 'Pending', 'color': '#f59e0b'},
        {'value': 'reviewed', 'label': 'Reviewed', 'color': '#3b82f6'},
        {'value': 'shortlisted', 'label': 'Shortlisted', 'color': '#8b5cf6'},
        {'value': 'rejected', 'label': 'Rejected', 'color': '#ef4444'},
        {'value': 'hired', 'label': 'Hired', 'color': '#22c55e'}
    ]


def get_salary_currency_options() -> List[Dict[str, str]]:
    """Retourne les options de devise pour le frontend."""
    return [
        {'value': 'USD', 'label': '$ USD'},
        {'value': 'EUR', 'label': '€ EUR'},
        {'value': 'GBP', 'label': '£ GBP'},
        {'value': 'CAD', 'label': 'CA$ CAD'},
        {'value': 'AUD', 'label': 'AU$ AUD'},
        {'value': 'JPY', 'label': '¥ JPY'},
        {'value': 'CHF', 'label': 'Fr CHF'},
        {'value': 'MAD', 'label': 'DH MAD'},
        {'value': 'XOF', 'label': 'CFA XOF'}
    ]

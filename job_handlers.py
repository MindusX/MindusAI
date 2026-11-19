"""
Job Handlers - Gestion des offres d'emploi et candidatures pour Mindus Forge
VERSION REFACTORISÉE AVEC LOGS PUISSANTS "PATOUD"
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
- Récupération des candidats pour une offre
- Envoi de messages aux candidats
- Gestion des médias (upload, get, delete, reorder)
- Gestion du branding et des sections riches du mini-site
PHASE 4 : AI SITE GENERATOR (génération IA, régénération, presets, validation, fallbacks)
PHASE 5 : CV UPLOAD & ANALYSIS (upload fichiers candidature, extraction texte CV, analyse IA)
🆕 PHASE 4-STREAMING : Génération asynchrone en temps réel (SSE)
    - generate_ai_site_streaming()    : point d'entrée (retourne immédiatement)
    - _generate_ai_site_worker()      : worker thread qui streame les chunks
    - get_generation_stream_state()   : helper de polling pour la route SSE
    - cleanup_stale_generations()     : nettoyage des générations bloquées
"""

import logging
import ai_cost
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any, Tuple
from sqlalchemy import or_, and_, func, desc, asc
import traceback
import json
import base64
import os
import re
import io
import time
import threading
from werkzeug.utils import secure_filename

# ============================================================
# LIMITES POUR LES MÉDIAS (mini-site job)
# ============================================================
MAX_IMAGE_SIZE = 5 * 1024 * 1024  # 5 MB
ALLOWED_IMAGE_TYPES = {'image/jpeg', 'image/png', 'image/webp', 'image/gif'}
MAX_MEDIA_PER_JOB = 20

# ============================================================
# 🆕 PHASE 5 : LIMITES POUR LES FICHIERS DE CANDIDATURE
# ============================================================
MAX_APPLICATION_FILE_SIZE = 10 * 1024 * 1024  # 10 MB par fichier
ALLOWED_APPLICATION_FILE_TYPES = {
    'application/pdf': 'pdf',
    'application/msword': 'doc',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'docx',
    'text/plain': 'txt',
    'image/jpeg': 'jpg',
    'image/png': 'png',
    'image/webp': 'webp',
}
MAX_APPLICATION_FILES = 5  # Nombre max de fichiers par candidature

# ============================================================
# 🆕 PHASE 4-STREAMING : CONSTANTES POUR LE STREAMING
# ============================================================
STREAM_BUFFER_FLUSH_INTERVAL = 0.6   # secondes entre chaque flush DB du buffer
STREAM_MAX_DURATION_SECONDS = 180    # timeout maximum d'une génération
STREAM_STALE_THRESHOLD_SECONDS = 240 # au-delà, une génération "generating" est considérée morte
STREAM_ESTIMATED_TOTAL_CHARS = 40000 # estimation pour calculer la progression

# ============================================================
# IMPORT UNIFIÉ DE TOUS LES MODÈLES
# ============================================================
from models import (
    db, User, JobOffer, JobApplication, Notification,
    DirectMessage, DirectConversation, JobMedia,
    JobSiteTemplate, JobSitePreset, Subscription,
    # 🆕 PHASE 5
    JobApplicationFile,
)
from notification_handlers import create_notification, create_direct_message_notification

# ============================================================
# PHASE 4 : IMPORTS POUR L'AI SITE GENERATOR
# ============================================================
from job_site_fallbacks import (
    get_all_fallback_templates,
    build_template_context,
    FALLBACK_HERO_TEMPLATE,
    FALLBACK_DESCRIPTION_TEMPLATE,
    FALLBACK_APPLY_TEMPLATE,
    FALLBACK_FOOTER_TEMPLATE,
    FALLBACK_CSS,
)

logger = logging.getLogger(__name__)


# ============================================================
# FONCTIONS DE GESTION DES OFFRES D'EMPLOI
# ============================================================

def create_job_offer(user_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Crée une nouvelle offre d'emploi.
    AVEC LOGS PUISSANTS "PATOUD" POUR TRACER CHAQUE ÉTAPE.
    """
    logger.info("🐾" * 30)
    logger.info("🐾 [CREATE_JOB_OFFER] 🚀 DÉBUT DE LA CRÉATION")
    logger.info("🐾" * 30)
    
    try:
        # ÉTAPE 1: Vérifier l'utilisateur
        logger.info(f"🐾 [CREATE_JOB_OFFER] 👤 VÉRIFICATION UTILISATEUR - user_id: {user_id}")
        logger.info(f"🐾 [CREATE_JOB_OFFER] 📦 DONNÉES REÇUES: {json.dumps(data, indent=2, default=str)[:2000]}")
        
        user = User.query.get(user_id)
        if not user:
            logger.error(f"🐾 [CREATE_JOB_OFFER] ❌ UTILISATEUR {user_id} NON TROUVÉ")
            return {'success': False, 'error': 'User not found'}
        
        logger.info(f"🐾 [CREATE_JOB_OFFER] ✅ UTILISATEUR TROUVÉ: {user.name or user.username} (ID: {user.id})")
        logger.info(f"🐾 [CREATE_JOB_OFFER] 📧 EMAIL: {user.custom_email or user.email}")
        
        # ÉTAPE 2: Vérifier les champs obligatoires
        required_fields = ['title', 'company_name', 'location', 'description']
        missing_fields = []
        
        logger.info("🐾 [CREATE_JOB_OFFER] 🔍 VÉRIFICATION DES CHAMPS OBLIGATOIRES...")
        
        for field in required_fields:
            value = data.get(field)
            if not value or str(value).strip() == '':
                missing_fields.append(field)
                logger.warning(f"🐾 [CREATE_JOB_OFFER] ⚠️ CHAMP MANQUANT: {field}")
            else:
                logger.info(f"🐾 [CREATE_JOB_OFFER] ✅ CHAMP PRÉSENT: {field} = {str(value)[:50]}...")
        
        if missing_fields:
            logger.error(f"🐾 [CREATE_JOB_OFFER] ❌ CHAMPS MANQUANTS: {missing_fields}")
            return {'success': False, 'error': f'Missing required fields: {", ".join(missing_fields)}'}
        
        logger.info("🐾 [CREATE_JOB_OFFER] ✅ TOUS LES CHAMPS OBLIGATOIRES SONT PRÉSENTS")
        
        # ÉTAPE 3: Nettoyer et préparer les données
        logger.info("🐾 [CREATE_JOB_OFFER] 🧹 NETTOYAGE DES DONNÉES...")
        
        try:
            title = str(data.get('title', '')).strip()
            company_name = str(data.get('company_name', '')).strip()
            location = str(data.get('location', '')).strip()
            description = str(data.get('description', '')).strip()
            
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📝 TITRE: {title}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🏢 ENTREPRISE: {company_name}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📍 LIEU: {location}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📝 DESCRIPTION: {description[:100]}... ({len(description)} caractères)")
            
        except Exception as e:
            logger.error(f"🐾 [CREATE_JOB_OFFER] ❌ ERREUR NETTOYAGE DONNÉES: {e}")
            traceback.print_exc()
            return {'success': False, 'error': f'Data cleaning error: {str(e)}'}
        
        # ÉTAPE 4: Préparer les champs optionnels (listes)
        logger.info("🐾 [CREATE_JOB_OFFER] 📋 TRAITEMENT DES CHAMPS OPTIONNELS...")
        
        try:
            responsibilities = data.get('responsibilities', [])
            if not isinstance(responsibilities, list):
                responsibilities = []
            
            requirements = data.get('requirements', [])
            if not isinstance(requirements, list):
                requirements = []
            
            benefits = data.get('benefits', [])
            if not isinstance(benefits, list):
                benefits = []
            
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📋 responsibilities: {len(responsibilities)} items")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📋 requirements: {len(requirements)} items")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📋 benefits: {len(benefits)} items")
            
        except Exception as e:
            logger.error(f"🐾 [CREATE_JOB_OFFER] ❌ ERREUR TRAITEMENT LISTES: {e}")
            traceback.print_exc()
            responsibilities = []
            requirements = []
            benefits = []
        
        # ÉTAPE 5: Gérer les salaires
        logger.info("🐾 [CREATE_JOB_OFFER] 💰 TRAITEMENT DES SALAIRES...")
        
        try:
            salary_min = data.get('salary_min')
            if salary_min is not None:
                salary_min = float(salary_min)
                logger.info(f"🐾 [CREATE_JOB_OFFER] 💰 Salaire min: {salary_min}")
            
            salary_max = data.get('salary_max')
            if salary_max is not None:
                salary_max = float(salary_max)
                logger.info(f"🐾 [CREATE_JOB_OFFER] 💰 Salaire max: {salary_max}")
            
            salary_currency = data.get('salary_currency', 'USD')
            salary_visible = data.get('salary_visible', True)
            
            logger.info(f"🐾 [CREATE_JOB_OFFER] 💰 Devise: {salary_currency}, Visible: {salary_visible}")
            
        except Exception as e:
            logger.error(f"🐾 [CREATE_JOB_OFFER] ❌ ERREUR TRAITEMENT SALAIRE: {e}")
            traceback.print_exc()
            salary_min = None
            salary_max = None
            salary_currency = 'USD'
            salary_visible = True
        
        # ÉTAPE 6: Gérer les dates
        logger.info("🐾 [CREATE_JOB_OFFER] 📅 TRAITEMENT DES DATES...")
        
        try:
            expiry_date = data.get('expiry_date')
            if expiry_date:
                if isinstance(expiry_date, str):
                    try:
                        from dateutil import parser
                        expiry_date = parser.parse(expiry_date)
                    except:
                        expiry_date = datetime.fromisoformat(expiry_date.replace('Z', '+00:00'))
                logger.info(f"🐾 [CREATE_JOB_OFFER] 📅 Date d'expiration: {expiry_date}")
            else:
                logger.info("🐾 [CREATE_JOB_OFFER] 📅 Pas de date d'expiration")
        except Exception as e:
            logger.warning(f"🐾 [CREATE_JOB_OFFER] ⚠️ Erreur parsing date: {e}")
            expiry_date = None
        
        # ÉTAPE 6.5: Gérer les champs BRANDING & MINI-SITE
        logger.info("🐾 [CREATE_JOB_OFFER] 🎨 TRAITEMENT DES CHAMPS BRANDING/MINI-SITE...")
        
        try:
            brand_color = data.get('brand_color', '#0a66c2') or '#0a66c2'
            brand_secondary_color = data.get('brand_secondary_color', '#f3f4f6') or '#f3f4f6'
            
            company_tagline = data.get('company_tagline')
            company_website = data.get('company_website')
            company_size = data.get('company_size')
            company_founded = data.get('company_founded')
            if company_founded is not None:
                try:
                    company_founded = int(company_founded)
                except:
                    company_founded = None
            company_industry = data.get('company_industry')
            
            about_company = data.get('about_company')
            
            team_members = data.get('team_members', [])
            if not isinstance(team_members, list):
                team_members = []
            
            culture_values = data.get('culture_values', [])
            if not isinstance(culture_values, list):
                culture_values = []
            
            faq = data.get('faq', [])
            if not isinstance(faq, list):
                faq = []
            
            video_url = data.get('video_url')
            
            show_company_info = data.get('show_company_info', True)
            show_team = data.get('show_team', False)
            show_gallery = data.get('show_gallery', False)
            show_video = data.get('show_video', False)
            show_faq = data.get('show_faq', False)
            
            custom_css = data.get('custom_css')
            
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🎨 brand_color: {brand_color}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🎨 brand_secondary_color: {brand_secondary_color}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🎨 company_tagline: {company_tagline}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🎨 company_website: {company_website}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🎨 company_size: {company_size}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🎨 company_founded: {company_founded}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🎨 company_industry: {company_industry}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🎨 about_company: {(about_company or '')[:100]}...")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 👥 team_members: {len(team_members)} items")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 💎 culture_values: {len(culture_values)} items")
            logger.info(f"🐾 [CREATE_JOB_OFFER] ❓ faq: {len(faq)} items")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🎥 video_url: {video_url}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 👁️ show_company_info: {show_company_info}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 👁️ show_team: {show_team}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 👁️ show_gallery: {show_gallery}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 👁️ show_video: {show_video}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 👁️ show_faq: {show_faq}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🎨 custom_css: {(custom_css or '')[:100]}... ({len(custom_css or '')} chars)")
            
        except Exception as e:
            logger.error(f"🐾 [CREATE_JOB_OFFER] ❌ ERREUR TRAITEMENT BRANDING: {e}")
            traceback.print_exc()
            brand_color = '#0a66c2'
            brand_secondary_color = '#f3f4f6'
            company_tagline = None
            company_website = None
            company_size = None
            company_founded = None
            company_industry = None
            about_company = None
            team_members = []
            culture_values = []
            faq = []
            video_url = None
            show_company_info = True
            show_team = False
            show_gallery = False
            show_video = False
            show_faq = False
            custom_css = None
        
        # ============================================================
        # ÉTAPE 6.6 🆕 PHASE 5 : Formulaire de candidature enrichi
        # ============================================================
        logger.info("🐾 [CREATE_JOB_OFFER] 📋 TRAITEMENT DU FORMULAIRE DE CANDIDATURE...")
        
        try:
            require_cv = bool(data.get('require_cv', False))
            require_cover_letter = bool(data.get('require_cover_letter', False))
            require_portfolio = bool(data.get('require_portfolio', False))
            require_linkedin = bool(data.get('require_linkedin', False))
            require_github = bool(data.get('require_github', False))
            
            custom_questions = data.get('custom_questions', [])
            if not isinstance(custom_questions, list):
                custom_questions = []
            # Limiter à 5 questions
            custom_questions = custom_questions[:5]
            
            accepted_file_types = data.get('accepted_file_types', ['pdf', 'docx'])
            if not isinstance(accepted_file_types, list):
                accepted_file_types = ['pdf', 'docx']
            
            max_file_size_mb = data.get('max_file_size_mb', 5)
            try:
                max_file_size_mb = int(max_file_size_mb)
                if max_file_size_mb < 1:
                    max_file_size_mb = 1
                if max_file_size_mb > 20:
                    max_file_size_mb = 20
            except:
                max_file_size_mb = 5
            
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📋 require_cv: {require_cv}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📋 require_cover_letter: {require_cover_letter}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📋 require_portfolio: {require_portfolio}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📋 require_linkedin: {require_linkedin}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📋 require_github: {require_github}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📋 custom_questions: {len(custom_questions)} items")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📋 accepted_file_types: {accepted_file_types}")
            logger.info(f"🐾 [CREATE_JOB_OFFER] 📋 max_file_size_mb: {max_file_size_mb}")
            
        except Exception as e:
            logger.error(f"🐾 [CREATE_JOB_OFFER] ❌ ERREUR TRAITEMENT FORMULAIRE: {e}")
            traceback.print_exc()
            require_cv = False
            require_cover_letter = False
            require_portfolio = False
            require_linkedin = False
            require_github = False
            custom_questions = []
            accepted_file_types = ['pdf', 'docx']
            max_file_size_mb = 5
        
        # ÉTAPE 7: Créer l'offre (avec TOUS les champs)
        logger.info("🐾 [CREATE_JOB_OFFER] 🏗️ CRÉATION DE L'OBJET JOB OFFER...")
        
        try:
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
                expiry_date=expiry_date,
                brand_color=brand_color,
                brand_secondary_color=brand_secondary_color,
                company_tagline=company_tagline,
                company_website=company_website,
                company_size=company_size,
                company_founded=company_founded,
                company_industry=company_industry,
                about_company=about_company,
                team_members=team_members,
                culture_values=culture_values,
                faq=faq,
                video_url=video_url,
                show_company_info=show_company_info,
                show_team=show_team,
                show_gallery=show_gallery,
                show_video=show_video,
                show_faq=show_faq,
                custom_css=custom_css,
                # 🆕 PHASE 5 : Formulaire enrichi
                require_cv=require_cv,
                require_cover_letter=require_cover_letter,
                require_portfolio=require_portfolio,
                require_linkedin=require_linkedin,
                require_github=require_github,
                custom_questions=custom_questions,
                accepted_file_types=accepted_file_types,
                max_file_size_mb=max_file_size_mb,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            
            logger.info(f"🐾 [CREATE_JOB_OFFER] ✅ OBJET JOB OFFER CRÉÉ: {job_offer}")
            logger.info(f"🐾 [CREATE_JOB_OFFER]    📝 Titre: {job_offer.title}")
            logger.info(f"🐾 [CREATE_JOB_OFFER]    🏢 Entreprise: {job_offer.company_name}")
            logger.info(f"🐾 [CREATE_JOB_OFFER]    📍 Lieu: {job_offer.location}")
            logger.info(f"🐾 [CREATE_JOB_OFFER]    🎨 Brand color: {job_offer.brand_color}")
            logger.info(f"🐾 [CREATE_JOB_OFFER]    🎨 Custom CSS: {len(job_offer.custom_css or '')} chars")
            logger.info(f"🐾 [CREATE_JOB_OFFER]    👥 Team members: {len(job_offer.team_members or [])}")
            logger.info(f"🐾 [CREATE_JOB_OFFER]    💎 Culture values: {len(job_offer.culture_values or [])}")
            logger.info(f"🐾 [CREATE_JOB_OFFER]    ❓ FAQ: {len(job_offer.faq or [])}")
            logger.info(f"🐾 [CREATE_JOB_OFFER]    📋 Require CV: {job_offer.require_cv}")
            logger.info(f"🐾 [CREATE_JOB_OFFER]    📋 Custom questions: {len(job_offer.custom_questions or [])}")
            
        except Exception as e:
            logger.error(f"🐾 [CREATE_JOB_OFFER] ❌ ERREUR CRÉATION OBJET: {e}")
            traceback.print_exc()
            return {'success': False, 'error': f'Object creation error: {str(e)}'}
        
        # ÉTAPE 8: Sauvegarder en base de données
        logger.info("🐾 [CREATE_JOB_OFFER] 💾 SAUVEGARDE EN BASE DE DONNÉES...")
        
        try:
            db.session.add(job_offer)
            db.session.commit()
            logger.info(f"🐾 [CREATE_JOB_OFFER] ✅ OFFRE SAUVEGARDÉE AVEC ID: {job_offer.id}")
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"🐾 [CREATE_JOB_OFFER] ❌ ERREUR SAUVEGARDE DB: {e}")
            traceback.print_exc()
            return {'success': False, 'error': f'Database error: {str(e)}'}
        
        # ÉTAPE 9: Créer une notification pour l'utilisateur
        try:
            create_notification(
                user_id=user_id,
                notification_type='job_created',
                title='📝 Offre d\'emploi créée',
                message=f'Votre offre "{job_offer.title}" a été créée avec succès.',
                link=f'/jobs/{job_offer.id}',
                extra_data={'job_id': job_offer.id, 'job_title': job_offer.title}
            )
            logger.info(f"🐾 [CREATE_JOB_OFFER] 🔔 Notification envoyée à l'utilisateur {user_id}")
        except Exception as notif_error:
            logger.warning(f"🐾 [CREATE_JOB_OFFER] ⚠️ Erreur création notification: {notif_error}")
        
        # ÉTAPE 10: Retourner le résultat
        logger.info("🐾" * 30)
        logger.info(f"🐾 [CREATE_JOB_OFFER] 🎉 SUCCÈS! Offre créée: {job_offer.title} (ID: {job_offer.id})")
        logger.info("🐾" * 30)
        
        return {
            'success': True,
            'message': 'Job offer created successfully',
            'job_offer': job_offer.to_dict(user_id)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error("🐾" * 30)
        logger.error(f"🐾 [CREATE_JOB_OFFER] ❌ EXCEPTION GÉNÉRALE: {str(e)}")
        logger.error("🐾" * 30)
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def get_job_offer(job_id: int, current_user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Récupère les détails d'une offre d'emploi."""
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return None
        
        if current_user_id and current_user_id != job_offer.user_id:
            job_offer.increment_views()
        
        return job_offer.to_dict(current_user_id)
        
    except Exception as e:
        logger.error(f"🐾 [GET_JOB_OFFER] ❌ Erreur: {e}")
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
    """Recherche avancée d'offres d'emploi avec multiples filtres."""
    try:
        query_obj = JobOffer.query
        
        if is_active is not None:
            query_obj = query_obj.filter_by(is_active=is_active)
        
        if is_active:
            query_obj = query_obj.filter(
                or_(
                    JobOffer.expiry_date.is_(None),
                    JobOffer.expiry_date > datetime.utcnow()
                )
            )
        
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
        
        total = query_obj.count()
        offset = (page - 1) * per_page
        
        job_offers = query_obj.order_by(
            desc(JobOffer.is_premium),
            desc(JobOffer.created_at)
        ).offset(offset).limit(per_page).all()
        
        results = [offer.to_dict(current_user_id) for offer in job_offers]
        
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
        logger.error(f"🐾 [GET_ALL_JOB_OFFERS] ❌ Erreur: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e), 'job_offers': []}


def update_job_offer(job_id: int, user_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Met à jour une offre d'emploi.
    Accepte TOUS les champs branding/mini-site + formulaire enrichi.
    """
    logger.info(f"🐾 [UPDATE_JOB_OFFER] 📝 Début - user_id: {user_id}, job_id: {job_id}")
    logger.info(f"🐾 [UPDATE_JOB_OFFER] 📦 Données reçues: {json.dumps(data, default=str)[:2000]}")
    
    try:
        job_offer = JobOffer.query.filter_by(id=job_id, user_id=user_id).first()
        if not job_offer:
            logger.warning(f"🐾 [UPDATE_JOB_OFFER] ⚠️ Offre non trouvée ou non autorisée")
            return {'success': False, 'error': 'Job offer not found or unauthorized'}
        
        logger.info(f"🐾 [UPDATE_JOB_OFFER] ✅ Offre trouvée: {job_offer.title}")
        
        updatable_fields = [
            'title', 'company_name', 'company_logo_url', 'location',
            'work_model', 'job_type', 'description',
            'responsibilities', 'requirements', 'benefits',
            'salary_min', 'salary_max', 'salary_currency', 'salary_visible',
            'is_active', 'is_premium', 'expiry_date',
            'brand_color', 'brand_secondary_color',
            'company_tagline', 'company_website',
            'company_size', 'company_founded', 'company_industry',
            'about_company',
            'team_members', 'culture_values', 'faq', 'video_url',
            'show_company_info', 'show_team', 'show_gallery',
            'show_video', 'show_faq',
            'custom_css',
            # 🆕 PHASE 5 : Formulaire enrichi
            'require_cv', 'require_cover_letter', 'require_portfolio',
            'require_linkedin', 'require_github',
            'custom_questions', 'accepted_file_types', 'max_file_size_mb',
        ]
        
        updated_count = 0
        for field in updatable_fields:
            if field in data:
                old_value = getattr(job_offer, field, None)
                new_value = data[field]
                
                if field in ['custom_css', 'brand_color', 'team_members', 'culture_values', 'faq', 'custom_questions']:
                    if field == 'custom_css':
                        logger.info(f"🐾 [UPDATE_JOB_OFFER] 🎨 {field}: {len(old_value or '')} chars -> {len(new_value or '')} chars")
                    elif isinstance(new_value, list):
                        logger.info(f"🐾 [UPDATE_JOB_OFFER] 🔄 {field}: {len(old_value or [])} items -> {len(new_value or [])} items")
                    else:
                        logger.info(f"🐾 [UPDATE_JOB_OFFER] 🔄 {field}: {old_value} -> {new_value}")
                else:
                    logger.info(f"🐾 [UPDATE_JOB_OFFER] 🔄 {field}: updated")
                
                setattr(job_offer, field, new_value)
                updated_count += 1
        
        job_offer.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"🐾 [UPDATE_JOB_OFFER] ✅ Offre mise à jour: {job_offer.title} ({updated_count} champs)")
        logger.info(f"🐾 [UPDATE_JOB_OFFER]    🎨 Brand color final: {job_offer.brand_color}")
        logger.info(f"🐾 [UPDATE_JOB_OFFER]    🎨 Custom CSS final: {len(job_offer.custom_css or '')} chars")
        logger.info(f"🐾 [UPDATE_JOB_OFFER]    📋 Require CV: {job_offer.require_cv}")
        
        return {
            'success': True,
            'job_offer': job_offer.to_dict(user_id)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [UPDATE_JOB_OFFER] ❌ Erreur: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def delete_job_offer(job_id: int, user_id: int) -> Dict[str, Any]:
    """Supprime (désactive) une offre d'emploi."""
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        is_admin = user_id and User.query.get(user_id) and User.query.get(user_id).is_admin
        
        if job_offer.user_id != user_id and not is_admin:
            return {'success': False, 'error': 'Unauthorized to delete this job offer'}
        
        job_offer.is_active = False
        job_offer.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"🐾 [DELETE_JOB_OFFER] 🗑️ Offre désactivée: {job_offer.title}")
        
        return {'success': True, 'message': 'Job offer deleted successfully'}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [DELETE_JOB_OFFER] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def get_job_offer_stats(user_id: int) -> Dict[str, Any]:
    """Récupère les statistiques des offres d'emploi d'un utilisateur."""
    try:
        total_offers = JobOffer.query.filter_by(user_id=user_id).count()
        active_offers = JobOffer.query.filter_by(user_id=user_id, is_active=True).count()
        inactive_offers = JobOffer.query.filter_by(user_id=user_id, is_active=False).count()
        premium_offers = JobOffer.query.filter_by(user_id=user_id, is_premium=True).count()
        
        offer_ids = db.session.query(JobOffer.id).filter_by(user_id=user_id).subquery()
        
        total_applications = JobApplication.query.filter(
            JobApplication.job_offer_id.in_(offer_ids)
        ).count()
        
        status_counts = {}
        for status in ['pending', 'reviewed', 'shortlisted', 'rejected', 'hired']:
            status_counts[status] = JobApplication.query.filter(
                JobApplication.job_offer_id.in_(offer_ids),
                JobApplication.status == status
            ).count()
        
        total_views = db.session.query(func.sum(JobOffer.views_count)).filter_by(user_id=user_id).scalar() or 0
        
        return {
            'success': True,
            'stats': {
                'total_offers': total_offers,
                'active_offers': active_offers,
                'inactive_offers': inactive_offers,
                'premium_offers': premium_offers,
                'total_applications': total_applications,
                'applications_by_status': status_counts,
                'total_views': total_views
            }
        }
        
    except Exception as e:
        logger.error(f"🐾 [GET_JOB_OFFER_STATS] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS DE GESTION DES CANDIDATURES
# ============================================================

def apply_to_job(
    user_id: int,
    job_id: int,
    cover_letter: Optional[str] = None,
    custom_answers: Optional[List[Dict]] = None
) -> Dict[str, Any]:
    """
    Permet à un utilisateur de postuler à une offre d'emploi.
    
    🆕 PHASE 5 : Support des réponses aux questions personnalisées.
    """
    logger.info(f"🐾 [APPLY_TO_JOB] 📝 user_id: {user_id}, job_id: {job_id}")
    logger.info(f"🐾 [APPLY_TO_JOB] 📝 cover_letter: {len(cover_letter or '')} chars")
    logger.info(f"🐾 [APPLY_TO_JOB] 📝 custom_answers: {len(custom_answers or [])} réponses")
    
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        if not job_offer.is_active:
            return {'success': False, 'error': 'This job offer is no longer active'}
        
        if job_offer.expiry_date and job_offer.expiry_date < datetime.utcnow():
            return {'success': False, 'error': 'This job offer has expired'}
        
        if job_offer.user_id == user_id:
            return {'success': False, 'error': 'You cannot apply to your own job offer'}
        
        existing_application = JobApplication.query.filter_by(
            user_id=user_id,
            job_offer_id=job_id
        ).first()
        
        if existing_application:
            return {'success': False, 'error': 'You have already applied to this job'}
        
        validation_errors = []
        if job_offer.require_cover_letter and not cover_letter:
            validation_errors.append('Cover letter is required for this job')
        
        if validation_errors:
            return {
                'success': False,
                'error': '; '.join(validation_errors)
            }
        
        normalized_answers = []
        if custom_answers and isinstance(custom_answers, list):
            for ans in custom_answers:
                if isinstance(ans, dict) and 'question' in ans:
                    normalized_answers.append({
                        'question': str(ans.get('question', '')),
                        'answer': str(ans.get('answer', ''))
                    })
        
        application = JobApplication(
            user_id=user_id,
            job_offer_id=job_id,
            cover_letter=cover_letter,
            status='pending',
            custom_answers=normalized_answers if normalized_answers else None,
            applied_at=datetime.utcnow()
        )
        
        db.session.add(application)
        job_offer.increment_applications()
        db.session.commit()
        
        logger.info(f"🐾 [APPLY_TO_JOB] ✅ Candidature déposée: {application.id}")
        logger.info(f"🐾 [APPLY_TO_JOB]    📋 Custom answers: {len(normalized_answers)}")
        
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
        except Exception as notif_error:
            logger.warning(f"🐾 [APPLY_TO_JOB] ⚠️ Erreur notification: {notif_error}")
        
        return {
            'success': True,
            'message': 'Application submitted successfully',
            'application': application.to_dict(user_id)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [APPLY_TO_JOB] ❌ Erreur: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def get_application(application_id: int, user_id: int) -> Dict[str, Any]:
    """Récupère les détails d'une candidature."""
    try:
        application = JobApplication.query.get(application_id)
        if not application:
            return {'success': False, 'error': 'Application not found'}
        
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
        logger.error(f"🐾 [GET_APPLICATION] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def get_applications_for_job(job_id: int, user_id: int, page: int = 1, per_page: int = 20) -> Dict[str, Any]:
    """Récupère toutes les candidatures pour une offre d'emploi."""
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized to view applications'}
        
        query = JobApplication.query.filter_by(job_offer_id=job_id)
        total = query.count()
        offset = (page - 1) * per_page
        
        applications = query.order_by(
            desc(JobApplication.applied_at)
        ).offset(offset).limit(per_page).all()
        
        results = [app.to_dict(user_id) for app in applications]
        
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        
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
        logger.error(f"🐾 [GET_APPLICATIONS_FOR_JOB] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def get_user_applications(user_id: int, page: int = 1, per_page: int = 20) -> Dict[str, Any]:
    """Récupère toutes les candidatures d'un utilisateur."""
    try:
        query = JobApplication.query.filter_by(user_id=user_id)
        total = query.count()
        offset = (page - 1) * per_page
        
        applications = query.order_by(
            desc(JobApplication.applied_at)
        ).offset(offset).limit(per_page).all()
        
        results = [app.to_dict(user_id) for app in applications]
        
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        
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
        logger.error(f"🐾 [GET_USER_APPLICATIONS] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def update_application_status(
    application_id: int,
    user_id: int,
    new_status: str,
    recruiter_notes: Optional[str] = None
) -> Dict[str, Any]:
    """Met à jour le statut d'une candidature."""
    try:
        application = JobApplication.query.get(application_id)
        if not application:
            return {'success': False, 'error': 'Application not found'}
        
        job_offer = JobOffer.query.get(application.job_offer_id)
        if not job_offer or job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized to update this application'}
        
        allowed_statuses = ['pending', 'reviewed', 'shortlisted', 'rejected', 'hired']
        if new_status not in allowed_statuses:
            return {'success': False, 'error': f'Invalid status. Must be one of: {", ".join(allowed_statuses)}'}
        
        old_status = application.status
        application.update_status(new_status, recruiter_notes)
        
        logger.info(f"🐾 [UPDATE_APPLICATION_STATUS] 🔄 {application_id}: {old_status} -> {new_status}")
        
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
        except Exception as notif_error:
            logger.warning(f"🐾 [UPDATE_APPLICATION_STATUS] ⚠️ Erreur notification: {notif_error}")
        
        return {
            'success': True,
            'application': application.to_dict(user_id)
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [UPDATE_APPLICATION_STATUS] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def withdraw_application(application_id: int, user_id: int) -> Dict[str, Any]:
    """Permet à un candidat de retirer sa candidature."""
    try:
        application = JobApplication.query.get(application_id)
        if not application:
            return {'success': False, 'error': 'Application not found'}
        
        if application.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized to withdraw this application'}
        
        if application.status != 'pending':
            return {'success': False, 'error': 'Cannot withdraw a reviewed application'}
        
        db.session.delete(application)
        
        job_offer = JobOffer.query.get(application.job_offer_id)
        if job_offer and job_offer.applications_count > 0:
            job_offer.applications_count -= 1
        
        db.session.commit()
        
        logger.info(f"🐾 [WITHDRAW_APPLICATION] 🗑️ Candidature {application_id} retirée")
        
        return {'success': True, 'message': 'Application withdrawn successfully'}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [WITHDRAW_APPLICATION] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS POUR LES CANDIDATS ET LA MESSAGERIE
# ============================================================

def get_applicants_for_job(job_id: int, recruiter_id: int) -> Dict[str, Any]:
    """Récupère tous les candidats pour une offre avec leurs informations."""
    logger.info("🐾" * 30)
    logger.info("🐾 [GET_APPLICANTS_FOR_JOB] 🚀 RÉCUPÉRATION DES CANDIDATS")
    logger.info("🐾" * 30)
    
    try:
        logger.info(f"🐾 [GET_APPLICANTS_FOR_JOB] 📋 job_id: {job_id}")
        logger.info(f"🐾 [GET_APPLICANTS_FOR_JOB] 👤 recruiter_id: {recruiter_id}")
        
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            logger.warning(f"🐾 [GET_APPLICANTS_FOR_JOB] ❌ Offre {job_id} non trouvée")
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != recruiter_id:
            logger.warning(f"🐾 [GET_APPLICANTS_FOR_JOB] ⛔ user {recruiter_id} non autorisé pour l'offre {job_id}")
            return {'success': False, 'error': 'Unauthorized to view applicants for this job'}
        
        applications = JobApplication.query.filter_by(job_offer_id=job_id).all()
        logger.info(f"🐾 [GET_APPLICANTS_FOR_JOB] 📊 {len(applications)} candidature(s) trouvée(s)")
        
        applicants_data = []
        for app in applications:
            candidate = User.query.get(app.user_id)
            if candidate:
                ai_score = getattr(app, 'ai_global_score', None)
                ai_summary = getattr(app, 'ai_global_summary', None)
                custom_answers = getattr(app, 'custom_answers', None) or []
                
                files_count = 0
                try:
                    files_count = JobApplicationFile.query.filter_by(job_application_id=app.id).count()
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
                    'recruiter_notes': app.recruiter_notes if job_offer.user_id == recruiter_id else None,
                    'ai_score': ai_score,
                    'ai_summary': ai_summary,
                    'custom_answers': custom_answers,
                    'files_count': files_count,
                }
                applicants_data.append(applicant_info)
                logger.info(f"🐾 [GET_APPLICANTS_FOR_JOB]   👤 {applicant_info['name']} - {applicant_info['status']} (AI: {ai_score})")
        
        logger.info(f"🐾 [GET_APPLICANTS_FOR_JOB] ✅ {len(applicants_data)} candidat(s) retourné(s)")
        
        return {
            'success': True,
            'applicants': applicants_data,
            'count': len(applicants_data),
            'job_id': job_id,
            'job_title': job_offer.title,
            'job_company': job_offer.company_name
        }
        
    except Exception as e:
        logger.error("🐾" * 30)
        logger.error(f"🐾 [GET_APPLICANTS_FOR_JOB] ❌ EXCEPTION: {str(e)}")
        logger.error("🐾" * 30)
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def send_message_to_applicant(
    recruiter_id: int,
    applicant_id: int,
    job_id: int,
    message_content: str,
    subject: Optional[str] = None
) -> Dict[str, Any]:
    """Envoie un message à un candidat."""
    logger.info("🐾" * 30)
    logger.info("🐾 [SEND_MESSAGE_TO_APPLICANT] 🚀 ENVOI DE MESSAGE")
    logger.info("🐾" * 30)
    
    try:
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 👤 recruiter_id: {recruiter_id}")
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 🎯 applicant_id: {applicant_id}")
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 📋 job_id: {job_id}")
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 📝 message: {message_content[:100]}...")
        
        candidate = User.query.get(applicant_id)
        if not candidate:
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ Candidat {applicant_id} non trouvé")
            return {'success': False, 'error': 'Candidate not found'}
        
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ Offre {job_id} non trouvée")
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != recruiter_id:
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ⛔ user {recruiter_id} non autorisé pour l'offre {job_id}")
            return {'success': False, 'error': 'Unauthorized - You are not the recruiter for this job'}
        
        application = JobApplication.query.filter_by(
            user_id=applicant_id,
            job_offer_id=job_id
        ).first()
        
        if not application:
            logger.warning(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ Le candidat {applicant_id} n'a pas postulé à l'offre {job_id}")
            return {'success': False, 'error': 'This candidate has not applied to this job'}
        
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
        
        logger.info("🐾" * 30)
        logger.info(f"🐾 [SEND_MESSAGE_TO_APPLICANT] 🎉 SUCCÈS! Message envoyé à {candidate.name}")
        logger.info("🐾" * 30)
        
        return {
            'success': True,
            'message': 'Message sent successfully',
            'conversation_uuid': conversation.conversation_uuid,
            'message_id': direct_message.id,
            'redirect_url': f'/messages/{conversation.conversation_uuid}'
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error("🐾" * 30)
        logger.error(f"🐾 [SEND_MESSAGE_TO_APPLICANT] ❌ EXCEPTION: {str(e)}")
        logger.error("🐾" * 30)
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS ADMINISTRATIVES
# ============================================================

def get_all_applications_admin(admin_user_id: int, page: int = 1, per_page: int = 20) -> Dict[str, Any]:
    """Récupère toutes les candidatures pour l'admin."""
    try:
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
        logger.error(f"🐾 [GET_ALL_APPLICATIONS_ADMIN] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def toggle_job_offer_premium(job_id: int, admin_user_id: int) -> Dict[str, Any]:
    """Active ou désactive le statut premium d'une offre."""
    try:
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
        logger.info(f"🐾 [TOGGLE_JOB_OFFER_PREMIUM] 👑 Premium {status}: {job_id}")
        
        return {
            'success': True,
            'is_premium': job_offer.is_premium,
            'message': f'Premium status {status}'
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [TOGGLE_JOB_OFFER_PREMIUM] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def get_job_offer_analytics(admin_user_id: int) -> Dict[str, Any]:
    """Récupère les statistiques globales des offres d'emploi pour l'admin."""
    try:
        user = User.query.get(admin_user_id)
        if not user or not user.is_admin:
            return {'success': False, 'error': 'Unauthorized'}
        
        total_offers = JobOffer.query.count()
        active_offers = JobOffer.query.filter_by(is_active=True).count()
        inactive_offers = JobOffer.query.filter_by(is_active=False).count()
        premium_offers = JobOffer.query.filter_by(is_premium=True).count()
        expired_offers = JobOffer.query.filter(
            JobOffer.expiry_date < datetime.utcnow(),
            JobOffer.is_active == True
        ).count()
        
        total_applications = JobApplication.query.count()
        
        applications_by_status = {}
        for status in ['pending', 'reviewed', 'shortlisted', 'rejected', 'hired']:
            applications_by_status[status] = JobApplication.query.filter_by(status=status).count()
        
        top_recruiters = db.session.query(
            JobOffer.user_id,
            User.name,
            func.count(JobOffer.id).label('offers_count')
        ).join(User, User.id == JobOffer.user_id).group_by(
            JobOffer.user_id, User.name
        ).order_by(desc('offers_count')).limit(5).all()
        
        top_companies = db.session.query(
            JobOffer.company_name,
            func.count(JobOffer.id).label('offers_count')
        ).group_by(JobOffer.company_name).order_by(desc('offers_count')).limit(5).all()
        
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
        logger.error(f"🐾 [GET_JOB_OFFER_ANALYTICS] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS UTILITAIRES
# ============================================================

def get_work_model_options() -> List[Dict[str, str]]:
    return [
        {'value': 'On-site', 'label': 'On-site'},
        {'value': 'Remote', 'label': 'Remote'},
        {'value': 'Hybrid', 'label': 'Hybrid'}
    ]


def get_job_type_options() -> List[Dict[str, str]]:
    return [
        {'value': 'Full-time', 'label': 'Full-time'},
        {'value': 'Part-time', 'label': 'Part-time'},
        {'value': 'Contract', 'label': 'Contract'},
        {'value': 'Internship', 'label': 'Internship'},
        {'value': 'Freelance', 'label': 'Freelance'}
    ]


def get_application_status_options() -> List[Dict[str, str]]:
    return [
        {'value': 'pending', 'label': 'Pending', 'color': '#f59e0b'},
        {'value': 'reviewed', 'label': 'Reviewed', 'color': '#3b82f6'},
        {'value': 'shortlisted', 'label': 'Shortlisted', 'color': '#8b5cf6'},
        {'value': 'rejected', 'label': 'Rejected', 'color': '#ef4444'},
        {'value': 'hired', 'label': 'Hired', 'color': '#22c55e'}
    ]


def get_salary_currency_options() -> List[Dict[str, str]]:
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


# ============================================================
# FONCTIONS DE GESTION DES MÉDIAS (MINI-SITE)
# ============================================================

def upload_job_media(
    job_id: int,
    user_id: int,
    file_storage=None,
    media_type: str = 'gallery',
    caption: Optional[str] = None,
    alt_text: Optional[str] = None,
    external_url: Optional[str] = None
) -> Dict[str, Any]:
    """Upload d'un média (image) pour une offre d'emploi."""
    logger.info("🐾" * 30)
    logger.info(f"🐾 [UPLOAD_JOB_MEDIA] 🚀 Upload - job_id={job_id}, type={media_type}")
    logger.info("🐾" * 30)
    
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized'}
        
        allowed_types = ['logo', 'cover', 'gallery', 'team', 'video']
        if media_type not in allowed_types:
            return {'success': False, 'error': f'Invalid media type. Must be one of: {", ".join(allowed_types)}'}
        
        current_count = JobMedia.query.filter_by(job_offer_id=job_id).count()
        if current_count >= MAX_MEDIA_PER_JOB:
            return {'success': False, 'error': f'Maximum {MAX_MEDIA_PER_JOB} media files per job'}
        
        if media_type in ['logo', 'cover', 'video']:
            existing = JobMedia.query.filter_by(
                job_offer_id=job_id, media_type=media_type
            ).first()
            if existing:
                db.session.delete(existing)
                db.session.flush()
        
        image_data = None
        image_mime_type = None
        file_size = None
        
        if file_storage:
            if not file_storage.filename:
                return {'success': False, 'error': 'No file selected'}
            
            mime = file_storage.mimetype or ''
            if mime not in ALLOWED_IMAGE_TYPES:
                return {'success': False, 'error': f'Invalid file type: {mime}. Allowed: JPG, PNG, WEBP, GIF'}
            
            file_bytes = file_storage.read()
            file_size = len(file_bytes)
            
            if file_size > MAX_IMAGE_SIZE:
                return {'success': False, 'error': f'File too large (max {MAX_IMAGE_SIZE // (1024*1024)} MB)'}
            
            image_data = file_bytes
            image_mime_type = mime
        
        elif not external_url:
            return {'success': False, 'error': 'Either file or external_url must be provided'}
        
        media = JobMedia(
            job_offer_id=job_id,
            media_type=media_type,
            image_data=image_data,
            image_mime_type=image_mime_type,
            external_url=external_url,
            caption=caption,
            alt_text=alt_text,
            display_order=current_count,
            file_size=file_size,
            created_at=datetime.utcnow()
        )
        
        db.session.add(media)
        db.session.commit()
        
        logger.info(f"🐾 [UPLOAD_JOB_MEDIA] ✅ Média créé: ID={media.id}, type={media_type}, size={file_size}")
        
        return {
            'success': True,
            'media': media.to_dict(),
            'message': 'Media uploaded successfully'
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [UPLOAD_JOB_MEDIA] ❌ Erreur: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def get_job_media(job_id: int, media_type: Optional[str] = None) -> Dict[str, Any]:
    """Récupère les médias d'une offre (optionnellement filtré par type)."""
    try:
        query = JobMedia.query.filter_by(job_offer_id=job_id)
        if media_type:
            query = query.filter_by(media_type=media_type)
        
        media_list = query.order_by(JobMedia.display_order, JobMedia.created_at).all()
        
        return {
            'success': True,
            'media': [m.to_dict() for m in media_list],
            'count': len(media_list)
        }
    except Exception as e:
        logger.error(f"🐾 [GET_JOB_MEDIA] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def get_job_media_file(media_id: int) -> Optional[Dict[str, Any]]:
    """Récupère le fichier binaire d'un média."""
    try:
        media = JobMedia.query.get(media_id)
        if not media:
            return None
        
        if media.image_data:
            return {
                'data': media.image_data,
                'mime_type': media.image_mime_type or 'image/jpeg'
            }
        elif media.external_url:
            return {
                'redirect': media.external_url
            }
        return None
    except Exception as e:
        logger.error(f"🐾 [GET_JOB_MEDIA_FILE] ❌ Erreur: {e}")
        return None


def delete_job_media(media_id: int, user_id: int) -> Dict[str, Any]:
    """Supprime un média."""
    try:
        media = JobMedia.query.get(media_id)
        if not media:
            return {'success': False, 'error': 'Media not found'}
        
        job_offer = JobOffer.query.get(media.job_offer_id)
        if not job_offer or job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized'}
        
        db.session.delete(media)
        db.session.commit()
        
        logger.info(f"🐾 [DELETE_JOB_MEDIA] 🗑️ Média {media_id} supprimé")
        return {'success': True, 'message': 'Media deleted'}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [DELETE_JOB_MEDIA] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def reorder_job_media(job_id: int, user_id: int, media_ids: List[int]) -> Dict[str, Any]:
    """Réorganise l'ordre d'affichage des médias."""
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer or job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized'}
        
        for idx, media_id in enumerate(media_ids):
            media = JobMedia.query.filter_by(
                id=media_id, job_offer_id=job_id
            ).first()
            if media:
                media.display_order = idx
        
        db.session.commit()
        logger.info(f"🐾 [REORDER_JOB_MEDIA] ✅ {len(media_ids)} médias réorganisés")
        return {'success': True, 'message': 'Media reordered'}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [REORDER_JOB_MEDIA] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def update_job_branding(job_id: int, user_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """Met à jour le branding d'une offre."""
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized'}
        
        branding_fields = [
            'brand_color', 'brand_secondary_color', 'company_tagline',
            'company_website', 'company_size', 'company_founded',
            'company_industry', 'about_company', 'custom_css',
            'show_company_info', 'show_team', 'show_gallery',
            'show_video', 'show_faq'
        ]
        
        for field in branding_fields:
            if field in data:
                setattr(job_offer, field, data[field])
        
        job_offer.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"🐾 [UPDATE_JOB_BRANDING] ✅ Branding mis à jour pour job {job_id}")
        return {'success': True, 'job_offer': job_offer.to_dict(user_id)}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [UPDATE_JOB_BRANDING] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def update_job_sections(job_id: int, user_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """Met à jour les sections riches (team, culture, faq, video)."""
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized'}
        
        sections_fields = ['team_members', 'culture_values', 'faq', 'video_url']
        
        for field in sections_fields:
            if field in data:
                setattr(job_offer, field, data[field])
        
        job_offer.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"🐾 [UPDATE_JOB_SECTIONS] ✅ Sections mises à jour pour job {job_id}")
        return {'success': True, 'job_offer': job_offer.to_dict(user_id)}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"🐾 [UPDATE_JOB_SECTIONS] ❌ Erreur: {e}")
        return {'success': False, 'error': str(e)}


def get_full_job_data(job_id: int, current_user_id: Optional[int] = None) -> Dict[str, Any]:
    """Récupère TOUTES les données d'un job (job + branding + médias) pour le mini-site."""
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        if current_user_id and current_user_id != job_offer.user_id:
            job_offer.increment_views()
        
        full_data = job_offer.to_full_dict(current_user_id)
        
        media_by_type = {
            'logo': None,
            'cover': None,
            'gallery': [],
            'team': [],
            'video': None
        }
        
        for m in full_data.get('media', []):
            mt = m.get('media_type')
            if mt == 'logo':
                media_by_type['logo'] = m
            elif mt == 'cover':
                media_by_type['cover'] = m
            elif mt == 'gallery':
                media_by_type['gallery'].append(m)
            elif mt == 'team':
                media_by_type['team'].append(m)
            elif mt == 'video':
                media_by_type['video'] = m
        
        full_data['media_by_type'] = media_by_type
        
        return {'success': True, 'job': full_data}
        
    except Exception as e:
        logger.error(f"🐾 [GET_FULL_JOB_DATA] ❌ Erreur: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


# ============================================================
# PHASE 4 : FONCTIONS POUR L'AI SITE GENERATOR
# ============================================================


@ai_cost.tracked('ai_site')
def generate_ai_site(
    job_id: int,
    user_id: int,
    user_prompt: str,
    generation_level: str = 'fast',
    optional_sections: Optional[List[str]] = None
) -> Dict[str, Any]:
    """
    Génère un mini-site IA pour une offre d'emploi (VERSION SYNCHRONE - LEGACY).
    
    ⚠️ Cette méthode bloque jusqu'à la fin de la génération.
    Pour la nouvelle version streaming, utiliser generate_ai_site_streaming().
    
    Conservée pour compatibilité avec les routes qui n'utilisent pas SSE.
    """
    logger.info("=" * 60)
    logger.info(f"[GENERATE_AI_SITE] (SYNC) Début - job_id={job_id}, user_id={user_id}")
    logger.info(f"[GENERATE_AI_SITE] Niveau: {generation_level}")
    logger.info(f"[GENERATE_AI_SITE] Prompt: {user_prompt[:100]}...")
    logger.info("=" * 60)
    
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            logger.error(f"[GENERATE_AI_SITE] Job {job_id} non trouvé")
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != user_id:
            logger.warning(f"[GENERATE_AI_SITE] User {user_id} n'est pas propriétaire du job {job_id}")
            return {'success': False, 'error': 'Unauthorized - You are not the owner of this job'}
        
        logger.info(f"[GENERATE_AI_SITE] Job trouvé: {job_offer.title}")
        
        from payments_handlers import can_generate_ai_site, consume_ai_generation, get_ai_site_quota
        
        if not can_generate_ai_site(user_id):
            quota = get_ai_site_quota(user_id)
            logger.warning(f"[GENERATE_AI_SITE] Quota épuisé pour user {user_id}")
            return {
                'success': False,
                'error': 'No AI Site generations remaining. Buy a pack or upgrade your plan.',
                'code': 'INSUFFICIENT_AI_SITE_CREDITS',
                'quota': quota
            }
        
        quota_before = get_ai_site_quota(user_id)
        logger.info(f"[GENERATE_AI_SITE] Quota avant: {quota_before['remaining']} restantes")
        
        from handlers import get_chat_engine
        chat_engine = get_chat_engine()
        
        if not chat_engine:
            logger.error("[GENERATE_AI_SITE] Chat engine non disponible")
            return {'success': False, 'error': 'AI engine not available'}
        
        job_data = _build_job_data_dict(job_offer)
        brand_color = job_offer.brand_color or '#0a66c2'
        brand_secondary_color = job_offer.brand_secondary_color or '#f3f4f6'
        
        logger.info(f"[GENERATE_AI_SITE] Appel de chat_engine.generate_job_site()...")
        
        gen_result = chat_engine.generate_job_site(
            user_prompt=user_prompt,
            job_data=job_data,
            generation_level=generation_level,
            brand_color=brand_color,
            brand_secondary_color=brand_secondary_color,
            optional_sections=optional_sections
        )
        
        if not gen_result.get('success'):
            error_msg = gen_result.get('error', 'Unknown error during generation')
            logger.error(f"[GENERATE_AI_SITE] Échec génération IA: {error_msg}")
            return {'success': False, 'error': error_msg}
        
        html = gen_result.get('html', '')
        css = gen_result.get('css', '')
        config = gen_result.get('config', {})
        sections_included = gen_result.get('sections_included', [])
        tokens_consumed = gen_result.get('tokens_consumed', 0)
        
        logger.info(f"[GENERATE_AI_SITE] Génération réussie: HTML={len(html)}ch, CSS={len(css)}ch")
        
        validation = validate_generated_html(html)
        
        logger.info(f"[GENERATE_AI_SITE] Validation: detected={validation['detected_sections']}, "
                   f"missing={validation['missing_sections']}")
        
        fallback_sections_injected = []
        
        if validation['missing_sections']:
            logger.warning(f"[GENERATE_AI_SITE] Injection de fallbacks pour: {validation['missing_sections']}")
            
            html, injected = inject_fallback_sections(
                html=html,
                missing_sections=validation['missing_sections'],
                job_data=job_data,
                config={
                    'brand_color': brand_color,
                    'brand_secondary_color': brand_secondary_color,
                    'remove_watermark': False,
                }
            )
            fallback_sections_injected = injected
            
            if FALLBACK_CSS.strip() not in css:
                css += "\n\n" + FALLBACK_CSS
            
            logger.info(f"[GENERATE_AI_SITE] {len(injected)} sections injectées: {injected}")
        
        credit_consumed = consume_ai_generation(user_id)
        
        if not credit_consumed:
            logger.warning(f"[GENERATE_AI_SITE] Impossible de consommer le quota (mais génération réussie)")
        
        quota_after = get_ai_site_quota(user_id)
        logger.info(f"[GENERATE_AI_SITE] Quota après: {quota_after['remaining']} restantes")
        
        existing_template = JobSiteTemplate.query.filter_by(
            job_offer_id=job_id
        ).order_by(JobSiteTemplate.version.desc()).first()
        
        version = 1
        parent_template_id = None
        
        if existing_template:
            version = existing_template.version + 1
            parent_template_id = existing_template.id
            logger.info(f"[GENERATE_AI_SITE] Nouvelle version: {version} (parent: {parent_template_id})")
        
        template = JobSiteTemplate(
            job_offer_id=job_id,
            user_id=user_id,
            user_prompt=user_prompt,
            generated_html=html,
            generated_css=css,
            generated_config=config,
            generation_status='completed',
            generation_level=generation_level,
            ai_model_used='openrouter/free',
            tokens_consumed=tokens_consumed,
            is_customized=False,
            customization_count=0,
            version=version,
            parent_template_id=parent_template_id,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow()
        )
        
        db.session.add(template)
        db.session.flush()
        
        job_offer.ai_site_template_id = template.id
        job_offer.ai_site_enabled = True
        job_offer.updated_at = datetime.utcnow()
        
        db.session.commit()
        
        logger.info(f"[GENERATE_AI_SITE] Template sauvegardé: ID={template.id}, version={version}")
        
        try:
            create_notification(
                user_id=user_id,
                notification_type='ai_site_generated',
                title='🎨 Mini-site généré',
                message=f'Votre mini-site pour "{job_offer.title}" a été généré avec succès.',
                link=f'/jobs/{job_id}/ai-builder',
                extra_data={
                    'job_id': job_id,
                    'template_id': template.id,
                    'version': version
                }
            )
            logger.info(f"[GENERATE_AI_SITE] Notification créée")
        except Exception as notif_error:
            logger.warning(f"[GENERATE_AI_SITE] Erreur notification: {notif_error}")
        
        logger.info(f"[GENERATE_AI_SITE] Succès - template_id={template.id}, version={version}")
        
        return {
            'success': True,
            'template_id': template.id,
            'version': version,
            'html': html,
            'css': css,
            'config': config,
            'sections_included': sections_included,
            'fallback_sections_injected': fallback_sections_injected,
            'tokens_consumed': tokens_consumed,
            'quota_remaining': quota_after['remaining'],
            'job_id': job_id,
            'job_title': job_offer.title
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"[GENERATE_AI_SITE] Exception: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def _build_job_data_dict(job_offer: JobOffer) -> Dict[str, Any]:
    """
    🆕 Helper : Construit le dictionnaire de données du job à passer à l'IA.
    Factorisé pour être partagé entre generate_ai_site() et _generate_ai_site_worker().
    """
    return {
        'title': job_offer.title,
        'company_name': job_offer.company_name,
        'company_tagline': job_offer.company_tagline,
        'company_website': job_offer.company_website,
        'company_industry': job_offer.company_industry,
        'location': job_offer.location,
        'work_model': job_offer.work_model,
        'job_type': job_offer.job_type,
        'description': job_offer.description,
        'about_company': job_offer.about_company,
        'responsibilities': job_offer.responsibilities or [],
        'requirements': job_offer.requirements or [],
        'benefits': job_offer.benefits or [],
        'salary_min': float(job_offer.salary_min) if job_offer.salary_min else None,
        'salary_max': float(job_offer.salary_max) if job_offer.salary_max else None,
        'salary_currency': job_offer.salary_currency,
        'salary_visible': job_offer.salary_visible,
        'require_cv': job_offer.require_cv,
        'require_cover_letter': job_offer.require_cover_letter,
        'require_portfolio': job_offer.require_portfolio,
        'require_linkedin': job_offer.require_linkedin,
        'require_github': job_offer.require_github,
        'custom_questions': job_offer.custom_questions or [],
    }


# ============================================================
# 🆕 PHASE 4-STREAMING : GÉNÉRATION ASYNCHRONE EN TEMPS RÉEL
# ============================================================


def generate_ai_site_streaming(
    job_id: int,
    user_id: int,
    user_prompt: str,
    generation_level: str = 'fast',
    optional_sections: Optional[List[str]] = None,
    app=None
) -> Dict[str, Any]:
    """
    🆕 PHASE 4-STREAMING : Lance une génération de mini-site en arrière-plan.
    
    Contrairement à generate_ai_site() qui bloque 10-40 secondes, cette fonction
    retourne IMMÉDIATEMENT après avoir créé un JobSiteTemplate en status='generating'.
    
    Un thread en arrière-plan va :
    1. Appeler chat_engine.generate_job_site_streaming()
    2. Recevoir les chunks au fur et à mesure
    3. Mettre à jour le template en DB (stream_buffer, stream_progress)
    4. À la fin, marquer le template comme 'completed' avec le HTML/CSS final
    
    Le frontend peut ensuite ouvrir une connexion SSE sur
    /api/jobs/ai-site/stream/<template_id> pour recevoir la progression en direct.
    
    Args:
        job_id: ID de l'offre
        user_id: ID du recruteur
        user_prompt: Prompt en langage naturel
        generation_level: 'fast' | 'pro' | 'advanced'
        optional_sections: Sections optionnelles souhaitées
        app: Instance Flask (nécessaire pour app.app_context() dans le thread)
    
    Returns:
        {
            'success': True,
            'template_id': int,
            'version': int,
            'status': 'generating',
            'stream_url': '/api/jobs/ai-site/stream/<id>',
            'quota_remaining': int,
            'job_id': int,
            'job_title': str,
        }
    """
    logger.info("=" * 60)
    logger.info(f"[GENERATE_AI_SITE_STREAMING] 🚀 Début - job_id={job_id}, user_id={user_id}")
    logger.info(f"[GENERATE_AI_SITE_STREAMING] Niveau: {generation_level}")
    logger.info(f"[GENERATE_AI_SITE_STREAMING] Prompt: {user_prompt[:100]}...")
    logger.info("=" * 60)
    
    try:
        # ============================================================
        # 1. VÉRIFICATIONS PRÉALABLES
        # ============================================================
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            logger.error(f"[STREAMING] Job {job_id} non trouvé")
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != user_id:
            logger.warning(f"[STREAMING] User {user_id} n'est pas propriétaire du job {job_id}")
            return {'success': False, 'error': 'Unauthorized - You are not the owner of this job'}
        
        logger.info(f"[STREAMING] Job trouvé: {job_offer.title}")
        
        # Vérifier le quota AVANT de créer le template
        from payments_handlers import can_generate_ai_site, get_ai_site_quota
        
        if not can_generate_ai_site(user_id):
            quota = get_ai_site_quota(user_id)
            logger.warning(f"[STREAMING] Quota épuisé pour user {user_id}")
            return {
                'success': False,
                'error': 'No AI Site generations remaining. Buy a pack or upgrade your plan.',
                'code': 'INSUFFICIENT_AI_SITE_CREDITS',
                'quota': quota
            }
        
        quota_before = get_ai_site_quota(user_id)
        logger.info(f"[STREAMING] Quota avant: {quota_before['remaining']} restantes")
        
        # ============================================================
        # 2. CRÉATION IMMÉDIATE DU TEMPLATE (status='generating')
        # ============================================================
        existing_template = JobSiteTemplate.query.filter_by(
            job_offer_id=job_id
        ).order_by(JobSiteTemplate.version.desc()).first()
        
        version = 1
        parent_template_id = None
        if existing_template:
            version = existing_template.version + 1
            parent_template_id = existing_template.id
            logger.info(f"[STREAMING] Nouvelle version: {version} (parent: {parent_template_id})")
        
        template = JobSiteTemplate(
            job_offer_id=job_id,
            user_id=user_id,
            user_prompt=user_prompt,
            generated_html=None,
            generated_css=None,
            generated_config=None,
            generation_status='generating',
            generation_level=generation_level,
            ai_model_used='openrouter/free',
            tokens_consumed=0,
            generation_time_ms=0,
            is_customized=False,
            customization_count=0,
            version=version,
            parent_template_id=parent_template_id,
            stream_buffer='',
            stream_progress=0,
            chunk_count=0,
            stream_started_at=datetime.utcnow(),
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow()
        )
        
        db.session.add(template)
        db.session.flush()
        template_id = template.id
        
        db.session.commit()
        
        logger.info(f"[STREAMING] ✅ Template créé: ID={template_id}, version={version}, status=generating")
        
        # ============================================================
        # 3. LANCEMENT DU THREAD DE GÉNÉRATION
        # ============================================================
        if app is None:
            # Fallback : essayer de récupérer l'app courante
            try:
                from flask import current_app
                app = current_app._get_current_object()
            except Exception as e:
                logger.error(f"[STREAMING] Impossible de récupérer l'app Flask: {e}")
                # Marquer le template comme échoué
                template.mark_failed('Server configuration error (no app context)')
                db.session.commit()
                return {'success': False, 'error': 'Server configuration error'}
        
        # Préparer les données du job AVANT de lancer le thread
        # (pour éviter de re-requêter depuis le thread)
        job_data = _build_job_data_dict(job_offer)
        brand_color = job_offer.brand_color or '#0a66c2'
        brand_secondary_color = job_offer.brand_secondary_color or '#f3f4f6'
        job_title = job_offer.title
        
        worker_thread = threading.Thread(
            target=_generate_ai_site_worker,
            args=(
                app,             # Instance Flask
                template_id,     # ID du template à mettre à jour
                user_id,         # ID du recruteur
                job_id,          # ID de l'offre
                user_prompt,     # Prompt
                job_data,        # Données du job (dict)
                generation_level,# Niveau
                brand_color,     # Couleur primaire
                brand_secondary_color, # Couleur secondaire
                optional_sections,     # Sections optionnelles
            ),
            daemon=True,  # Le thread mourra si l'app s'arrête
            name=f'ai_site_worker_{template_id}'
        )
        worker_thread.start()
        
        logger.info(f"[STREAMING] 🧵 Thread de génération lancé (template_id={template_id})")
        
        # ============================================================
        # 4. RETOUR IMMÉDIAT
        # ============================================================
        return {
            'success': True,
            'template_id': template_id,
            'version': version,
            'status': 'generating',
            'stream_url': f'/api/jobs/ai-site/stream/{template_id}',
            'quota_remaining': quota_before['remaining'],
            'job_id': job_id,
            'job_title': job_title,
            'message': 'Generation started. Connect to stream_url to receive real-time updates.'
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"[GENERATE_AI_SITE_STREAMING] ❌ Exception: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


@ai_cost.tracked('ai_site')
def _generate_ai_site_worker(
    app,
    template_id: int,
    user_id: int,
    job_id: int,
    user_prompt: str,
    job_data: Dict[str, Any],
    generation_level: str,
    brand_color: str,
    brand_secondary_color: str,
    optional_sections: Optional[List[str]] = None
):
    """
    🆕 PHASE 4-STREAMING : Worker thread qui exécute la génération en arrière-plan.
    
    Ce thread :
    1. Entre dans app.app_context() pour accéder à la DB
    2. Récupère le template
    3. Appelle chat_engine.generate_job_site_streaming() avec des callbacks
    4. Les callbacks mettent à jour le template en DB (avec batch commit)
    5. À la fin : validation, injection fallbacks, mark_completed ou mark_failed
    
    ⚠️ IMPORTANT : Ce thread ne partage PAS la session SQLAlchemy du thread principal.
    Il crée son propre contexte et utilise db.session (thread-local).
    """
    started_at = datetime.utcnow()
    logger.info("=" * 60)
    logger.info(f"[WORKER template={template_id}] 🧵 Thread démarré")
    logger.info("=" * 60)
    
    with app.app_context():
        template = None
        try:
            # ============================================================
            # 1. RÉCUPÉRATION DU TEMPLATE
            # ============================================================
            template = JobSiteTemplate.query.get(template_id)
            if not template:
                logger.error(f"[WORKER template={template_id}] ❌ Template non trouvé")
                return
            
            logger.info(f"[WORKER template={template_id}] ✅ Template trouvé (status={template.generation_status})")
            
            # ============================================================
            # 2. RÉCUPÉRATION DU CHAT ENGINE
            # ============================================================
            from handlers import get_chat_engine
            chat_engine = get_chat_engine()
            
            if not chat_engine:
                logger.error(f"[WORKER template={template_id}] ❌ Chat engine non disponible")
                template.mark_failed('AI engine not available')
                db.session.commit()
                return
            
            # ============================================================
            # 3. CALLBACKS DE STREAMING
            # ============================================================
            # Buffer local pour accumuler les chunks HTML et CSS séparément
            html_accumulator = {'content': ''}
            css_accumulator = {'content': ''}
            
            # Timestamp du dernier flush DB
            last_flush = {'time': time.time()}
            
            # Flag pour détecter si on a déjà écrit au moins une fois
            first_chunk_received = {'flag': False}
            
            def on_section_start(section_name: str):
                """Appelé quand une nouvelle section (html, css, config, sections) commence."""
                logger.info(f"[WORKER template={template_id}] 📍 Section démarrée: {section_name}")
                # On peut logger la transition dans le stream_buffer pour debug
                try:
                    current_buffer = template.stream_buffer or ''
                    current_buffer += f"\n\n=== SECTION: {section_name.upper()} ===\n\n"
                    template.stream_buffer = current_buffer
                    db.session.commit()
                except Exception as e:
                    logger.warning(f"[WORKER] Erreur on_section_start: {e}")
            
            def on_chunk(section_name: str, chunk_text: str):
                """
                Appelé pour chaque morceau de texte reçu.
                Accumule dans les buffers et flush périodiquement en DB.
                """
                if not chunk_text:
                    return
                
                # Accumuler dans le bon buffer
                if section_name == 'html':
                    html_accumulator['content'] += chunk_text
                elif section_name == 'css':
                    css_accumulator['content'] += chunk_text
                
                # Le contenu affiché au user = HTML + CSS (HTML d'abord)
                display_content = (
                    html_accumulator['content'] +
                    ('\n\n/* ===== CSS ===== */\n\n' + css_accumulator['content'] if css_accumulator['content'] else '')
                )
                
                # Calcul de la progression (approximatif, basé sur la taille)
                total_chars = len(html_accumulator['content']) + len(css_accumulator['content'])
                progress = min(95, int((total_chars / STREAM_ESTIMATED_TOTAL_CHARS) * 100))
                
                # Flush DB seulement toutes les X secondes
                now = time.time()
                should_flush = (
                    now - last_flush['time'] > STREAM_BUFFER_FLUSH_INTERVAL or
                    not first_chunk_received['flag']
                )
                
                if should_flush:
                    try:
                        # Tronquer le buffer si trop gros (garder les 50 000 derniers chars)
                        buffer_to_save = display_content
                        if len(buffer_to_save) > 50000:
                            buffer_to_save = buffer_to_save[-50000:]
                        
                        template.stream_buffer = buffer_to_save
                        template.stream_progress = progress
                        template.chunk_count = (template.chunk_count or 0) + 1
                        template.updated_at = datetime.utcnow()
                        
                        db.session.commit()
                        last_flush['time'] = now
                        first_chunk_received['flag'] = True
                        
                        # Log périodique (pas à chaque flush pour éviter de spammer)
                        if progress % 20 == 0:
                            logger.info(
                                f"[WORKER template={template_id}] "
                                f"📊 Progress: {progress}% "
                                f"(HTML: {len(html_accumulator['content'])}ch, "
                                f"CSS: {len(css_accumulator['content'])}ch)"
                            )
                    except Exception as flush_error:
                        logger.warning(f"[WORKER] Erreur flush DB: {flush_error}")
                        db.session.rollback()
            
            # ============================================================
            # 4. APPEL DE LA GÉNÉRATION EN STREAMING
            # ============================================================
            logger.info(f"[WORKER template={template_id}] 🎨 Appel generate_job_site_streaming()...")
            
            gen_result = chat_engine.generate_job_site_streaming(
                user_prompt=user_prompt,
                job_data=job_data,
                generation_level=generation_level,
                brand_color=brand_color,
                brand_secondary_color=brand_secondary_color,
                optional_sections=optional_sections,
                on_section_start=on_section_start,
                on_chunk=on_chunk,
            )
            
            # ============================================================
            # 5. TRAITEMENT DU RÉSULTAT
            # ============================================================
            if not gen_result.get('success'):
                error_msg = gen_result.get('error', 'Unknown error during generation')
                logger.error(f"[WORKER template={template_id}] ❌ Échec génération: {error_msg}")
                template.mark_failed(error_msg)
                db.session.commit()
                return
            
            html = gen_result.get('html', '')
            css = gen_result.get('css', '')
            config = gen_result.get('config', {})
            sections_included = gen_result.get('sections_included', [])
            tokens_consumed = gen_result.get('tokens_consumed', 0)
            chunks_count = gen_result.get('chunks_count', 0)
            
            logger.info(
                f"[WORKER template={template_id}] ✅ Génération terminée: "
                f"HTML={len(html)}ch, CSS={len(css)}ch, chunks={chunks_count}"
            )
            
            # ============================================================
            # 6. VALIDATION + INJECTION FALLBACKS
            # ============================================================
            validation = validate_generated_html(html)
            
            logger.info(
                f"[WORKER template={template_id}] 🔍 Validation: "
                f"detected={validation['detected_sections']}, "
                f"missing={validation['missing_sections']}"
            )
            
            fallback_sections_injected = []
            
            if validation['missing_sections']:
                logger.warning(
                    f"[WORKER template={template_id}] ⚠️ Injection fallbacks pour: "
                    f"{validation['missing_sections']}"
                )
                
                html, injected = inject_fallback_sections(
                    html=html,
                    missing_sections=validation['missing_sections'],
                    job_data=job_data,
                    config={
                        'brand_color': brand_color,
                        'brand_secondary_color': brand_secondary_color,
                        'remove_watermark': False,
                    }
                )
                fallback_sections_injected = injected
                
                if FALLBACK_CSS.strip() not in css:
                    css += "\n\n" + FALLBACK_CSS
                
                logger.info(f"[WORKER template={template_id}] 💉 Sections injectées: {injected}")
            
            # ============================================================
            # 7. CONSOMMATION DU QUOTA
            # ============================================================
            from payments_handlers import consume_ai_generation, get_ai_site_quota
            
            credit_consumed = consume_ai_generation(user_id)
            if not credit_consumed:
                logger.warning(
                    f"[WORKER template={template_id}] ⚠️ Impossible de consommer le quota"
                )
            
            quota_after = get_ai_site_quota(user_id)
            logger.info(
                f"[WORKER template={template_id}] 💰 Quota après: "
                f"{quota_after['remaining']} restantes"
            )
            
            # ============================================================
            # 8. FINALISATION DU TEMPLATE
            # ============================================================
            elapsed_ms = int((datetime.utcnow() - started_at).total_seconds() * 1000)
            
            template.mark_completed(
                html=html,
                css=css,
                config=config,
                tokens_consumed=tokens_consumed,
                generation_time_ms=elapsed_ms
            )
            
            # Vider le buffer de streaming (le HTML final est dans generated_html)
            template.stream_buffer = ''
            
            db.session.commit()
            
            logger.info(
                f"[WORKER template={template_id}] 🎉 Template marqué comme COMPLETED "
                f"(durée: {elapsed_ms}ms)"
            )
            
            # ============================================================
            # 9. MISE À JOUR DE L'OFFRE
            # ============================================================
            job_offer = JobOffer.query.get(job_id)
            if job_offer:
                job_offer.ai_site_template_id = template.id
                job_offer.ai_site_enabled = True
                job_offer.updated_at = datetime.utcnow()
                db.session.commit()
                logger.info(f"[WORKER template={template_id}] ✅ Offre mise à jour avec template")
            
            # ============================================================
            # 10. NOTIFICATION
            # ============================================================
            try:
                create_notification(
                    user_id=user_id,
                    notification_type='ai_site_generated',
                    title='🎨 Mini-site généré',
                    message=f'Votre mini-site pour "{job_data.get("title", "Untitled")}" a été généré avec succès.',
                    link=f'/jobs/{job_id}/ai-builder',
                    extra_data={
                        'job_id': job_id,
                        'template_id': template.id,
                        'version': template.version,
                        'fallback_sections_injected': fallback_sections_injected,
                    }
                )
                logger.info(f"[WORKER template={template_id}] 🔔 Notification envoyée")
            except Exception as notif_error:
                logger.warning(f"[WORKER template={template_id}] ⚠️ Erreur notification: {notif_error}")
            
            logger.info("=" * 60)
            logger.info(f"[WORKER template={template_id}] ✅ SUCCÈS TOTAL")
            logger.info("=" * 60)
        
        except Exception as e:
            logger.error("=" * 60)
            logger.error(f"[WORKER template={template_id}] ❌ EXCEPTION: {e}")
            logger.error("=" * 60)
            traceback.print_exc()
            
            # Essayer de marquer le template comme échoué
            try:
                if template:
                    template.mark_failed(f'Worker exception: {str(e)}')
                    db.session.commit()
            except Exception as db_error:
                logger.error(f"[WORKER template={template_id}] ❌ Impossible de marquer failed: {db_error}")
                try:
                    db.session.rollback()
                except:
                    pass


def get_generation_stream_state(
    template_id: int,
    user_id: int
) -> Dict[str, Any]:
    """
    🆕 PHASE 4-STREAMING : Récupère l'état actuel d'une génération en cours.
    
    Utilisé par la route SSE pour poller l'état du template et pousser
    les mises à jour au client.
    
    Détecte aussi les générations stale (bloquées) et les marque comme échouées.
    
    Args:
        template_id: ID du template
        user_id: ID de l'utilisateur (pour vérifier les droits)
    
    Returns:
        {
            'success': bool,
            'status': 'generating' | 'completed' | 'failed' | 'not_found',
            'progress': int (0-100),
            'chunk_count': int,
            'stream_buffer': str (tronqué à 20000 chars),
            'html': str (si completed),
            'css': str (si completed),
            'config': dict (si completed),
            'error': str (si failed),
            'elapsed_seconds': float,
            'job_id': int,
            'version': int,
        }
    """
    try:
        template = JobSiteTemplate.query.get(template_id)
        
        if not template:
            return {
                'success': False,
                'status': 'not_found',
                'error': 'Template not found',
            }
        
        # Vérifier que l'utilisateur est propriétaire
        if template.user_id != user_id:
            return {
                'success': False,
                'status': 'forbidden',
                'error': 'Unauthorized',
            }
        
        # ============================================================
        # DÉTECTION DE GÉNÉRATION STALE
        # ============================================================
        if template.is_stale(timeout_seconds=STREAM_STALE_THRESHOLD_SECONDS):
            logger.warning(
                f"[GET_STREAM_STATE] Template {template_id} est stale, "
                f"marquage comme failed"
            )
            template.mark_failed('Generation timed out (stale)')
            db.session.commit()
        
        # ============================================================
        # CALCUL DU TEMPS ÉCOULÉ
        # ============================================================
        elapsed_seconds = 0.0
        if template.stream_started_at:
            elapsed_seconds = (datetime.utcnow() - template.stream_started_at).total_seconds()
        
        # ============================================================
        # CONSTRUCTION DE LA RÉPONSE
        # ============================================================
        # Tronquer le buffer si trop gros (pour le SSE)
        buffer = template.stream_buffer or ''
        if len(buffer) > 20000:
            buffer = buffer[-20000:]
        
        result = {
            'success': True,
            'status': template.generation_status,
            'progress': template.stream_progress or 0,
            'chunk_count': template.chunk_count or 0,
            'stream_buffer': buffer,
            'html': None,
            'css': None,
            'config': None,
            'error': template.error_message,
            'elapsed_seconds': round(elapsed_seconds, 1),
            'job_id': template.job_offer_id,
            'version': template.version,
        }
        
        # Si terminé, inclure le résultat final
        if template.generation_status == 'completed':
            result['html'] = template.generated_html
            result['css'] = template.generated_css
            result['config'] = template.generated_config or {}
            result['progress'] = 100
        
        return result
    
    except Exception as e:
        logger.error(f"[GET_GENERATION_STREAM_STATE] ❌ Erreur: {e}")
        traceback.print_exc()
        return {
            'success': False,
            'status': 'error',
            'error': str(e),
        }


def cleanup_stale_generations(timeout_seconds: int = STREAM_STALE_THRESHOLD_SECONDS) -> int:
    """
    🆕 PHASE 4-STREAMING : Nettoie les générations bloquées en 'generating'.
    
    Appelée périodiquement (ou au démarrage de l'app) pour marquer comme
    'failed' les templates qui sont restés bloqués (crash serveur, redémarrage).
    
    Args:
        timeout_seconds: Délai après lequel une génération est considérée morte
    
    Returns:
        int: Nombre de générations nettoyées
    """
    try:
        cutoff = datetime.utcnow() - timedelta(seconds=timeout_seconds)
        
        stale_templates = JobSiteTemplate.query.filter(
            JobSiteTemplate.generation_status == 'generating',
            JobSiteTemplate.stream_started_at < cutoff
        ).all()
        
        count = 0
        for template in stale_templates:
            template.mark_failed('Generation interrupted (server restart or timeout)')
            count += 1
            logger.info(
                f"[CLEANUP_STALE] Template {template.id} "
                f"(started at {template.stream_started_at}) marqué failed"
            )
        
        if count > 0:
            db.session.commit()
            logger.info(f"[CLEANUP_STALE] ✅ {count} génération(s) nettoyée(s)")
        
        return count
    
    except Exception as e:
        logger.error(f"[CLEANUP_STALE] ❌ Erreur: {e}")
        try:
            db.session.rollback()
        except:
            pass
        return 0


# ============================================================
# PHASE 4 : FONCTIONS LEGACY (RÉGÉNÉRATION, PRESETS, VALIDATION)
# ============================================================


def regenerate_ai_site(
    job_id: int,
    user_id: int,
    user_prompt: Optional[str] = None,
    generation_level: str = 'fast'
) -> Dict[str, Any]:
    """
    Régénère le mini-site IA pour une offre existante (VERSION SYNCHRONE).
    Crée une nouvelle version (parent_template_id).
    
    ⚠️ Version legacy. Pour la régénération streaming, passer par
    generate_ai_site_streaming() avec le prompt précédent.
    """
    logger.info("=" * 60)
    logger.info(f"[REGENERATE_AI_SITE] Début - job_id={job_id}, user_id={user_id}")
    logger.info("=" * 60)
    
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized'}
        
        if not user_prompt:
            latest_template = JobSiteTemplate.query.filter_by(
                job_offer_id=job_id
            ).order_by(JobSiteTemplate.version.desc()).first()
            
            if latest_template and latest_template.user_prompt:
                user_prompt = latest_template.user_prompt
                logger.info(f"[REGENERATE_AI_SITE] Utilisation du prompt précédent")
            else:
                return {'success': False, 'error': 'No previous prompt found. Please provide a new one.'}
        
        return generate_ai_site(
            job_id=job_id,
            user_id=user_id,
            user_prompt=user_prompt,
            generation_level=generation_level
        )
        
    except Exception as e:
        logger.error(f"[REGENERATE_AI_SITE] Exception: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def apply_preset(
    job_id: int,
    user_id: int,
    preset_slug: str
) -> Dict[str, Any]:
    """
    Applique un preset (template prêt) à une offre, SANS consommer de quota.
    Remplace les variables {{...}} par les données du job.
    """
    logger.info("=" * 60)
    logger.info(f"[APPLY_PRESET] Début - job_id={job_id}, preset={preset_slug}")
    logger.info("=" * 60)
    
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized'}
        
        preset = JobSitePreset.query.filter_by(slug=preset_slug).first()
        if not preset:
            return {'success': False, 'error': f'Preset "{preset_slug}" not found'}
        
        logger.info(f"[APPLY_PRESET] Preset trouvé: {preset.name} (free={preset.is_free})")
        
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        has_premium_access = subscription and subscription.premium_templates_access
        
        if not preset.is_free and not has_premium_access:
            logger.warning(f"[APPLY_PRESET] Accès refusé au preset premium pour user {user_id}")
            return {
                'success': False,
                'error': 'This preset requires a premium plan. Please upgrade.',
                'code': 'PREMIUM_PRESET_REQUIRED',
                'upgrade_url': '/pricing'
            }
        
        config = preset.config_default or {}
        brand_color = job_offer.brand_color or config.get('primary_color', '#0a66c2')
        brand_secondary_color = job_offer.brand_secondary_color or config.get('bg_color', '#f3f4f6')
        
        job_data = job_offer.to_dict(user_id)
        template_context = build_template_context(
            job_data=job_data,
            config={
                'brand_color': brand_color,
                'brand_secondary_color': brand_secondary_color,
                'remove_watermark': subscription.remove_watermark if subscription else False,
            }
        )
        
        html = _substitute_template_variables(preset.html_template, template_context)
        css = _substitute_template_variables(preset.css_template, template_context)
        
        validation = validate_generated_html(html)
        fallback_sections_injected = []
        
        if validation['missing_sections']:
            logger.warning(f"[APPLY_PRESET] Sections manquantes: {validation['missing_sections']}")
            html, injected = inject_fallback_sections(
                html=html,
                missing_sections=validation['missing_sections'],
                job_data=job_data,
                config={
                    'brand_color': brand_color,
                    'brand_secondary_color': brand_secondary_color,
                    'remove_watermark': subscription.remove_watermark if subscription else False,
                }
            )
            fallback_sections_injected = injected
            css += "\n\n" + FALLBACK_CSS
        
        existing_template = JobSiteTemplate.query.filter_by(
            job_offer_id=job_id
        ).order_by(JobSiteTemplate.version.desc()).first()
        
        version = 1
        parent_template_id = None
        if existing_template:
            version = existing_template.version + 1
            parent_template_id = existing_template.id
        
        template = JobSiteTemplate(
            job_offer_id=job_id,
            user_id=user_id,
            user_prompt=f'[PRESET] {preset.name}',
            generated_html=html,
            generated_css=css,
            generated_config={
                'preset_slug': preset_slug,
                'preset_name': preset.name,
                'primary_color': brand_color,
                'secondary_color': brand_secondary_color,
            },
            generation_status='completed',
            generation_level='preset',
            ai_model_used=None,
            tokens_consumed=0,
            is_customized=False,
            customization_count=0,
            version=version,
            parent_template_id=parent_template_id,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow()
        )
        
        db.session.add(template)
        db.session.flush()
        
        job_offer.ai_site_template_id = template.id
        job_offer.ai_site_enabled = True
        job_offer.ai_site_preset = preset_slug
        job_offer.updated_at = datetime.utcnow()
        
        preset.usage_count = (preset.usage_count or 0) + 1
        
        db.session.commit()
        
        logger.info(f"[APPLY_PRESET] Template créé: ID={template.id}, version={version}")
        
        try:
            create_notification(
                user_id=user_id,
                notification_type='ai_site_generated',
                title='🎨 Preset appliqué',
                message=f'Le preset "{preset.name}" a été appliqué à "{job_offer.title}".',
                link=f'/jobs/{job_id}/ai-builder',
                extra_data={'job_id': job_id, 'preset_slug': preset_slug}
            )
        except Exception as notif_error:
            logger.warning(f"[APPLY_PRESET] Erreur notification: {notif_error}")
        
        return {
            'success': True,
            'template_id': template.id,
            'version': version,
            'preset_name': preset.name,
            'preset_slug': preset_slug,
            'html': html,
            'css': css,
            'config': template.generated_config,
            'fallback_sections_injected': fallback_sections_injected,
            'quota_consumed': 0,
            'message': f'Preset "{preset.name}" applied successfully (no quota consumed)'
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"[APPLY_PRESET] Exception: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def validate_generated_html(html: str) -> Dict[str, Any]:
    """
    Valide le HTML généré pour vérifier les 4 sections obligatoires.
    """
    try:
        from handlers import get_chat_engine
        chat_engine = get_chat_engine()
        
        if chat_engine and hasattr(chat_engine, 'validate_job_site_html'):
            return chat_engine.validate_job_site_html(html)
    except Exception as e:
        logger.warning(f"[VALIDATE_GENERATED_HTML] Fallback sur validation interne: {e}")
    
    result = {
        'valid': True,
        'missing_sections': [],
        'detected_sections': [],
        'warnings': [],
        'has_script_tag': False,
        'has_inline_events': False,
    }
    
    if not html or len(html.strip()) < 100:
        result['valid'] = False
        result['warnings'].append('HTML trop court ou vide')
        return result
    
    required_sections = ['hero', 'description', 'apply', 'footer']
    for section in required_sections:
        if f'data-mf-section="{section}"' in html:
            result['detected_sections'].append(section)
        else:
            result['missing_sections'].append(section)
            result['valid'] = False
    
    if re.search(r'<script', html, re.IGNORECASE):
        result['has_script_tag'] = True
        result['warnings'].append('Balise <script> détectée')
        result['valid'] = False
    
    if re.search(r'\son\w+\s*=', html, re.IGNORECASE):
        result['has_inline_events'] = True
        result['warnings'].append('Événements inline détectés')
        result['valid'] = False
    
    return result


def inject_fallback_sections(
    html: str,
    missing_sections: List[str],
    job_data: Dict[str, Any],
    config: Optional[Dict[str, Any]] = None
) -> Tuple[str, List[str]]:
    """
    Injecte les sections obligatoires manquantes dans le HTML.
    Retourne un tuple (html_modifié, liste_des_sections_injectées).
    """
    if not missing_sections:
        return html, []
    
    if config is None:
        config = {}
    
    template_context = build_template_context(job_data, config)
    templates = get_all_fallback_templates()
    
    injected = []
    modified_html = html
    
    for section in missing_sections:
        if section in templates:
            template = templates[section]
            rendered = _substitute_template_variables(template, template_context)
            
            if section == 'hero':
                if '<body' in modified_html:
                    body_match = re.search(r'(<body[^>]*>)', modified_html)
                    if body_match:
                        insert_pos = body_match.end()
                        modified_html = (
                            modified_html[:insert_pos] +
                            '\n' + rendered + '\n' +
                            modified_html[insert_pos:]
                        )
                        injected.append(section)
            
            elif section == 'description':
                if '<section data-mf-section="apply"' in modified_html:
                    apply_pos = modified_html.find('<section data-mf-section="apply"')
                    modified_html = (
                        modified_html[:apply_pos] +
                        rendered + '\n' +
                        modified_html[apply_pos:]
                    )
                    injected.append(section)
                elif '</body>' in modified_html:
                    body_end = modified_html.rfind('</body>')
                    modified_html = (
                        modified_html[:body_end] +
                        rendered + '\n' +
                        modified_html[body_end:]
                    )
                    injected.append(section)
            
            elif section == 'apply':
                if '<footer data-mf-section="footer"' in modified_html:
                    footer_pos = modified_html.find('<footer data-mf-section="footer"')
                    modified_html = (
                        modified_html[:footer_pos] +
                        rendered + '\n' +
                        modified_html[footer_pos:]
                    )
                    injected.append(section)
                elif '</body>' in modified_html:
                    body_end = modified_html.rfind('</body>')
                    modified_html = (
                        modified_html[:body_end] +
                        rendered + '\n' +
                        modified_html[body_end:]
                    )
                    injected.append(section)
            
            elif section == 'footer':
                if '</body>' in modified_html:
                    body_end = modified_html.rfind('</body>')
                    modified_html = (
                        modified_html[:body_end] +
                        rendered + '\n' +
                        modified_html[body_end:]
                    )
                    injected.append(section)
    
    logger.info(f"[INJECT_FALLBACK_SECTIONS] Sections injectées: {injected}")
    return modified_html, injected


def _substitute_template_variables(template: str, context: Dict[str, Any]) -> str:
    """
    Substitue les variables au format {{variable}} dans un template.
    Supporte les conditions {{#if var}}...{{/if}} et boucles {{#each list}}...{{/each}}.
    """
    result = template
    
    each_pattern = r'\{\{#each\s+(\w+)\}\}(.*?)\{\{/each\}\}'
    
    def replace_each(match):
        var_name = match.group(1)
        inner = match.group(2)
        items = context.get(var_name, [])
        
        if not isinstance(items, list):
            return ''
        
        rendered_items = []
        for i, item in enumerate(items):
            item_str = inner
            
            if isinstance(item, dict):
                for key, value in item.items():
                    item_str = item_str.replace(f'{{{{this.{key}}}}}', str(value))
            
            item_str = item_str.replace('{{this}}', str(item))
            item_str = item_str.replace('{{@index}}', str(i))
            
            rendered_items.append(item_str)
        
        return ''.join(rendered_items)
    
    result = re.sub(each_pattern, replace_each, result, flags=re.DOTALL)
    
    if_pattern = r'\{\{#if\s+(\w+)\}\}(.*?)\{\{/if\}\}'
    
    def replace_if(match):
        var_name = match.group(1)
        inner = match.group(2)
        value = context.get(var_name)
        
        inner_if_pattern = r'\{\{#if\s+\(eq\s+this\.(\w+)\s+"([^"]+)"\)\}\}(.*?)\{\{/if\}\}'
        inner = re.sub(inner_if_pattern, lambda m: m.group(3) if str(m.group(2)) == str(m.group(1)) else '', inner)
        
        return inner if value else ''
    
    result = re.sub(if_pattern, replace_if, result, flags=re.DOTALL)
    
    unless_pattern = r'\{\{#unless\s+(\w+)\}\}(.*?)\{\{/unless\}\}'
    
    def replace_unless(match):
        var_name = match.group(1)
        inner = match.group(2)
        value = context.get(var_name)
        return inner if not value else ''
    
    result = re.sub(unless_pattern, replace_unless, result, flags=re.DOTALL)
    
    for key, value in context.items():
        if isinstance(value, (str, int, float, bool)):
            result = result.replace(f'{{{{{key}}}}}', str(value))
        elif value is None:
            result = result.replace(f'{{{{{key}}}}}', '')
    
    result = re.sub(r'\{\{[^}]+\}\}', '', result)
    
    return result


def get_job_site_template(job_id: int, version: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Récupère le template actif d'un job (ou une version spécifique)."""
    try:
        query = JobSiteTemplate.query.filter_by(job_offer_id=job_id)
        
        if version is not None:
            query = query.filter_by(version=version)
            template = query.first()
        else:
            template = query.order_by(JobSiteTemplate.version.desc()).first()
        
        if not template:
            return None
        
        return template.to_dict(include_code=True)
        
    except Exception as e:
        logger.error(f"[GET_JOB_SITE_TEMPLATE] Erreur: {e}")
        return None


def get_job_site_versions(job_id: int, user_id: int) -> Dict[str, Any]:
    """Récupère toutes les versions du template d'un job (pour historique)."""
    try:
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != user_id:
            return {'success': False, 'error': 'Unauthorized'}
        
        versions = JobSiteTemplate.query.filter_by(
            job_offer_id=job_id
        ).order_by(JobSiteTemplate.version.desc()).all()
        
        return {
            'success': True,
            'versions': [v.to_dict() for v in versions],
            'total': len(versions),
            'current_version': versions[0].version if versions else None
        }
        
    except Exception as e:
        logger.error(f"[GET_JOB_SITE_VERSIONS] Erreur: {e}")
        return {'success': False, 'error': str(e)}


def get_available_presets(user_id: Optional[int] = None) -> Dict[str, Any]:
    """Récupère tous les presets disponibles, avec indication de ceux accessibles."""
    try:
        presets = JobSitePreset.query.order_by(
            desc(JobSitePreset.is_free),
            desc(JobSitePreset.usage_count)
        ).all()
        
        has_premium_access = False
        if user_id:
            subscription = Subscription.query.filter_by(user_id=user_id).first()
            if subscription:
                has_premium_access = subscription.premium_templates_access
        
        results = []
        for p in presets:
            preset_dict = p.to_dict()
            preset_dict['is_accessible'] = p.is_free or has_premium_access
            results.append(preset_dict)
        
        return {
            'success': True,
            'presets': results,
            'total': len(results),
            'has_premium_access': has_premium_access
        }
        
    except Exception as e:
        logger.error(f"[GET_AVAILABLE_PRESETS] Erreur: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# 🆕🆕🆕 PHASE 5 : CV UPLOAD & ANALYSIS
# ============================================================


def _extract_text_from_pdf(file_data: bytes) -> str:
    """Extrait le texte d'un fichier PDF."""
    try:
        from PyPDF2 import PdfReader
        reader = PdfReader(io.BytesIO(file_data))
        text_parts = []
        for page in reader.pages:
            try:
                text_parts.append(page.extract_text() or '')
            except Exception:
                continue
        return "\n".join(text_parts).strip()
    except ImportError:
        logger.warning("[EXTRACT_PDF] PyPDF2 non installé")
        return ""
    except Exception as e:
        logger.error(f"[EXTRACT_PDF] Erreur: {e}")
        return ""


def _extract_text_from_docx(file_data: bytes) -> str:
    """Extrait le texte d'un fichier DOCX."""
    try:
        from docx import Document
        doc = Document(io.BytesIO(file_data))
        text_parts = [p.text for p in doc.paragraphs if p.text]
        return "\n".join(text_parts).strip()
    except ImportError:
        logger.warning("[EXTRACT_DOCX] python-docx non installé")
        return ""
    except Exception as e:
        logger.error(f"[EXTRACT_DOCX] Erreur: {e}")
        return ""


def _extract_text_from_txt(file_data: bytes) -> str:
    """Extrait le texte d'un fichier TXT."""
    try:
        return file_data.decode('utf-8', errors='ignore').strip()
    except Exception as e:
        logger.error(f"[EXTRACT_TXT] Erreur: {e}")
        return ""


def extract_cv_text(file_data: bytes, mime_type: str) -> str:
    """
    🆕 PHASE 5 : Extrait le texte d'un fichier CV selon son type MIME.
    """
    logger.info(f"🐾 [EXTRACT_CV_TEXT] 📄 Extraction pour MIME: {mime_type}")
    
    if not file_data:
        return ""
    
    if mime_type == 'application/pdf':
        text = _extract_text_from_pdf(file_data)
    elif mime_type in (
        'application/msword',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    ):
        text = _extract_text_from_docx(file_data)
    elif mime_type == 'text/plain':
        text = _extract_text_from_txt(file_data)
    else:
        logger.info(f"🐾 [EXTRACT_CV_TEXT] ⚠️ Type non supporté pour extraction: {mime_type}")
        text = ""
    
    logger.info(f"🐾 [EXTRACT_CV_TEXT] ✅ Texte extrait: {len(text)} caractères")
    return text


def upload_application_files(
    application_id: int,
    user_id: int,
    files: List[Any]
) -> Dict[str, Any]:
    """
    🆕 PHASE 5 : Upload des fichiers pour une candidature.
    """
    logger.info("🐾" * 30)
    logger.info(f"🐾 [UPLOAD_APPLICATION_FILES] 📤 Upload pour candidature {application_id}")
    logger.info("🐾" * 30)
    
    try:
        application = JobApplication.query.get(application_id)
        if not application:
            logger.error(f"🐾 [UPLOAD_APPLICATION_FILES] ❌ Candidature {application_id} non trouvée")
            return {'success': False, 'error': 'Application not found'}
        
        if application.user_id != user_id:
            logger.warning(f"🐾 [UPLOAD_APPLICATION_FILES] ⛔ user {user_id} n'est pas propriétaire")
            return {'success': False, 'error': 'Unauthorized'}
        
        job_offer = JobOffer.query.get(application.job_offer_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        logger.info(f"🐾 [UPLOAD_APPLICATION_FILES] ✅ Candidature OK - Job: {job_offer.title}")
        
        existing_count = JobApplicationFile.query.filter_by(
            job_application_id=application_id
        ).count()
        
        if existing_count + len(files) > MAX_APPLICATION_FILES:
            logger.warning(f"🐾 [UPLOAD_APPLICATION_FILES] ⚠️ Trop de fichiers ({existing_count} + {len(files)} > {MAX_APPLICATION_FILES})")
            return {
                'success': False,
                'error': f'Maximum {MAX_APPLICATION_FILES} files per application (already have {existing_count})'
            }
        
        accepted_types = job_offer.accepted_file_types or ['pdf', 'docx']
        max_size_mb = job_offer.max_file_size_mb or 5
        max_size_bytes = max_size_mb * 1024 * 1024
        
        logger.info(f"🐾 [UPLOAD_APPLICATION_FILES] 📋 Types acceptés: {accepted_types}")
        logger.info(f"🐾 [UPLOAD_APPLICATION_FILES] 📋 Taille max: {max_size_mb} MB")
        
        created_files = []
        errors = []
        cv_extracted_text = None
        
        for file_storage in files:
            if not file_storage or not file_storage.filename:
                continue
            
            filename = secure_filename(file_storage.filename)
            mime = file_storage.mimetype or 'application/octet-stream'
            
            logger.info(f"🐾 [UPLOAD_APPLICATION_FILES] 📄 Traitement: {filename} ({mime})")
            
            if mime not in ALLOWED_APPLICATION_FILE_TYPES:
                errors.append(f'{filename}: Type non autorisé ({mime})')
                logger.warning(f"🐾 [UPLOAD_APPLICATION_FILES] ⚠️ MIME non autorisé: {mime}")
                continue
            
            ext = ALLOWED_APPLICATION_FILE_TYPES[mime]
            
            if ext not in accepted_types:
                errors.append(f'{filename}: Extension .{ext} non acceptée par cette offre')
                logger.warning(f"🐾 [UPLOAD_APPLICATION_FILES] ⚠️ Extension .{ext} non acceptée")
                continue
            
            try:
                file_storage.seek(0)
                file_data = file_storage.read()
            except Exception as e:
                errors.append(f'{filename}: Erreur lecture')
                logger.error(f"🐾 [UPLOAD_APPLICATION_FILES] ❌ Erreur lecture: {e}")
                continue
            
            file_size = len(file_data)
            
            if file_size > max_size_bytes:
                errors.append(f'{filename}: Trop volumineux ({file_size // 1024 // 1024}MB > {max_size_mb}MB)')
                logger.warning(f"🐾 [UPLOAD_APPLICATION_FILES] ⚠️ Fichier trop gros: {file_size} bytes")
                continue
            
            if file_size == 0:
                errors.append(f'{filename}: Fichier vide')
                continue
            
            file_type = 'cv'
            lower_name = filename.lower()
            if 'cv' in lower_name or 'resume' in lower_name:
                file_type = 'cv'
            elif 'portfolio' in lower_name:
                file_type = 'portfolio'
            elif 'linkedin' in lower_name:
                file_type = 'linkedin'
            elif 'github' in lower_name:
                file_type = 'github'
            
            extracted_text = None
            if file_type == 'cv' and mime in (
                'application/pdf',
                'application/msword',
                'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                'text/plain'
            ):
                extracted_text = extract_cv_text(file_data, mime)
                if extracted_text:
                    cv_extracted_text = extracted_text
                    logger.info(f"🐾 [UPLOAD_APPLICATION_FILES] 📄 Texte CV extrait: {len(extracted_text)} chars")
            
            app_file = JobApplicationFile(
                job_application_id=application_id,
                file_type=file_type,
                file_name=filename,
                file_data=file_data,
                file_mime_type=mime,
                file_size=file_size,
                extracted_text=extracted_text,
                uploaded_at=datetime.utcnow()
            )
            
            db.session.add(app_file)
            db.session.flush()
            
            created_files.append(app_file.to_dict())
            logger.info(f"🐾 [UPLOAD_APPLICATION_FILES] ✅ Fichier créé: ID={app_file.id}, type={file_type}")
        
        db.session.commit()
        
        if created_files:
            try:
                candidate = User.query.get(user_id)
                create_notification(
                    user_id=job_offer.user_id,
                    notification_type='application_files_uploaded',
                    title='📎 Nouveaux fichiers reçus',
                    message=f'{candidate.name or candidate.username} a uploadé {len(created_files)} fichier(s) pour "{job_offer.title}".',
                    link=f'/jobs/{job_offer.id}/applicants',
                    extra_data={
                        'job_id': job_offer.id,
                        'application_id': application_id,
                        'files_count': len(created_files)
                    }
                )
            except Exception as notif_error:
                logger.warning(f"🐾 [UPLOAD_APPLICATION_FILES] ⚠️ Erreur notification: {notif_error}")
        
        logger.info(f"🐾 [UPLOAD_APPLICATION_FILES] ✅ {len(created_files)} fichier(s) uploadé(s)")
        
        return {
            'success': True,
            'files': created_files,
            'count': len(created_files),
            'errors': errors if errors else None,
            'has_extracted_cv': cv_extracted_text is not None,
            'message': f'{len(created_files)} file(s) uploaded successfully'
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error("🐾" * 30)
        logger.error(f"🐾 [UPLOAD_APPLICATION_FILES] ❌ EXCEPTION: {str(e)}")
        logger.error("🐾" * 30)
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


@ai_cost.tracked('cv_analysis')
def analyze_cv_with_ai(
    application_id: int,
    user_id: int,
    job_id: int
) -> Dict[str, Any]:
    """
    🆕 PHASE 5 : Analyse le CV d'une candidature avec l'IA.
    """
    logger.info("=" * 60)
    logger.info(f"[ANALYZE_CV_WITH_AI] Début - app_id={application_id}, user_id={user_id}, job_id={job_id}")
    logger.info("=" * 60)
    
    try:
        application = JobApplication.query.get(application_id)
        if not application:
            return {'success': False, 'error': 'Application not found'}
        
        if application.job_offer_id != job_id:
            return {'success': False, 'error': 'Application does not belong to this job'}
        
        job_offer = JobOffer.query.get(job_id)
        if not job_offer:
            return {'success': False, 'error': 'Job offer not found'}
        
        if job_offer.user_id != user_id:
            logger.warning(f"[ANALYZE_CV_WITH_AI] ⛔ user {user_id} n'est pas le recruteur")
            return {'success': False, 'error': 'Unauthorized - Only the recruiter can analyze CVs'}
        
        logger.info(f"[ANALYZE_CV_WITH_AI] ✅ Candidature et job vérifiés")
        
        from payments_handlers import can_analyze_cv, consume_cv_analysis, get_cv_analysis_quota
        
        if not can_analyze_cv(user_id):
            quota = get_cv_analysis_quota(user_id)
            logger.warning(f"[ANALYZE_CV_WITH_AI] Quota épuisé pour user {user_id}")
            return {
                'success': False,
                'error': 'No CV analyses remaining. Buy a pack or upgrade your plan.',
                'code': 'INSUFFICIENT_CV_ANALYSIS_CREDITS',
                'quota': quota
            }
        
        cv_file = JobApplicationFile.query.filter_by(
            job_application_id=application_id,
            file_type='cv'
        ).first()
        
        if not cv_file:
            return {
                'success': False,
                'error': 'No CV file found for this application. Please ask the candidate to upload a CV.',
                'code': 'NO_CV_FILE'
            }
        
        if not cv_file.extracted_text:
            return {
                'success': False,
                'error': 'Could not extract text from CV. The file may be corrupted or image-based.',
                'code': 'NO_EXTRACTED_TEXT'
            }
        
        cv_text = cv_file.extracted_text
        logger.info(f"[ANALYZE_CV_WITH_AI] 📄 CV texte: {len(cv_text)} chars")
        
        candidate = User.query.get(application.user_id)
        candidate_name = candidate.name or candidate.username if candidate else 'Unknown'
        
        requirements_text = "\n".join([f"- {r}" for r in (job_offer.requirements or [])])
        responsibilities_text = "\n".join([f"- {r}" for r in (job_offer.responsibilities or [])])
        
        system_prompt = """Tu es un expert en recrutement et en analyse de CV.

Ta mission : analyser un CV et donner un score de correspondance avec une offre d'emploi, en JSON strict.

FORMAT DE RÉPONSE OBLIGATOIRE (JSON strict, sans texte avant/après) :
{
  "score": 85,
  "matched_skills": ["Python", "Flask", "PostgreSQL"],
  "missing_skills": ["Docker", "Kubernetes"],
  "summary": "Résumé en 2-3 phrases du profil et de son adéquation.",
  "strengths": ["Point fort 1", "Point fort 2"],
  "concerns": ["Point de vigilance 1"]
}

RÈGLES :
- "score" est un entier entre 0 et 100
- "matched_skills" : compétences du CV qui correspondent aux prérequis
- "missing_skills" : prérequis NON présents dans le CV
- "summary" : 2-3 phrases en français
- "strengths" et "concerns" : listes courtes (max 5 éléments)
- Sois objectif et professionnel

Réponds UNIQUEMENT par le JSON."""
        
        user_prompt = f"""## OFFRE D'EMPLOI
**Titre :** {job_offer.title}
**Entreprise :** {job_offer.company_name}
**Lieu :** {job_offer.location}

### Description
{job_offer.description[:2000]}

### Prérequis
{requirements_text if requirements_text else "Non spécifiés"}

### Responsabilités
{responsibilities_text if responsibilities_text else "Non spécifiées"}

## CANDIDAT
**Nom :** {candidate_name}

## CV DU CANDIDAT
{cv_text[:8000]}

## TA MISSION
Analyse ce CV par rapport à l'offre et retourne ton évaluation au format JSON strict."""
        
        from handlers import get_chat_engine
        chat_engine = get_chat_engine()
        
        if not chat_engine:
            return {'success': False, 'error': 'AI engine not available'}
        
        logger.info(f"[ANALYZE_CV_WITH_AI] 🤖 Appel de l'IA...")
        
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]
        
        response_text = chat_engine._call_api(
            messages=messages,
            temperature=0.3,
            max_tokens=2000,
            use_system_prompt=False
        )
        
        if not response_text:
            return {'success': False, 'error': 'No response from AI'}
        
        logger.info(f"[ANALYZE_CV_WITH_AI] 📥 Réponse IA: {len(response_text)} chars")
        
        cleaned = response_text.strip()
        if cleaned.startswith('```json'):
            cleaned = cleaned[7:]
        elif cleaned.startswith('```'):
            cleaned = cleaned[3:]
        if cleaned.endswith('```'):
            cleaned = cleaned[:-3]
        cleaned = cleaned.strip()
        
        start = cleaned.find('{')
        end = cleaned.rfind('}')
        
        if start == -1 or end == -1:
            logger.error(f"[ANALYZE_CV_WITH_AI] ❌ JSON introuvable dans la réponse")
            return {'success': False, 'error': 'Invalid AI response format'}
        
        json_str = cleaned[start:end + 1]
        
        try:
            result_data = json.loads(json_str)
        except json.JSONDecodeError as je:
            logger.error(f"[ANALYZE_CV_WITH_AI] ❌ Erreur parsing JSON: {je}")
            return {'success': False, 'error': f'Failed to parse AI response: {str(je)}'}
        
        ai_score = int(result_data.get('score', 0))
        ai_score = max(0, min(100, ai_score))
        matched_skills = result_data.get('matched_skills', [])
        missing_skills = result_data.get('missing_skills', [])
        ai_summary = result_data.get('summary', '')
        
        logger.info(f"[ANALYZE_CV_WITH_AI] 📊 Score: {ai_score}, Matched: {len(matched_skills)}, Missing: {len(missing_skills)}")
        
        cv_file.ai_score = ai_score
        cv_file.ai_matched_skills = matched_skills
        cv_file.ai_missing_skills = missing_skills
        cv_file.ai_summary = ai_summary
        cv_file.ai_analyzed_at = datetime.utcnow()
        
        application.ai_global_score = ai_score
        application.ai_global_summary = ai_summary
        application.updated_at = datetime.utcnow()
        
        credit_consumed = consume_cv_analysis(user_id)
        
        if not credit_consumed:
            logger.warning(f"[ANALYZE_CV_WITH_AI] Impossible de consommer le quota")
        
        quota_after = get_cv_analysis_quota(user_id)
        
        db.session.commit()
        
        logger.info(f"[ANALYZE_CV_WITH_AI] ✅ Analyse sauvegardée")
        
        try:
            create_notification(
                user_id=user_id,
                notification_type='cv_analysis_complete',
                title=f'📊 CV analysé - Score: {ai_score}/100',
                message=f'L\'analyse IA du CV de {candidate_name} est terminée.',
                link=f'/jobs/{job_id}/applicants',
                extra_data={
                    'job_id': job_id,
                    'application_id': application_id,
                    'ai_score': ai_score
                }
            )
        except Exception as notif_error:
            logger.warning(f"[ANALYZE_CV_WITH_AI] ⚠️ Erreur notification: {notif_error}")
        
        return {
            'success': True,
            'ai_score': ai_score,
            'matched_skills': matched_skills,
            'missing_skills': missing_skills,
            'ai_summary': ai_summary,
            'strengths': result_data.get('strengths', []),
            'concerns': result_data.get('concerns', []),
            'quota_remaining': quota_after['remaining'],
            'analyzed_at': cv_file.ai_analyzed_at.isoformat()
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error("=" * 60)
        logger.error(f"[ANALYZE_CV_WITH_AI] ❌ EXCEPTION: {str(e)}")
        logger.error("=" * 60)
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def get_application_files(application_id: int, user_id: int) -> Dict[str, Any]:
    """
    🆕 PHASE 5 : Récupère la liste des fichiers d'une candidature.
    """
    try:
        application = JobApplication.query.get(application_id)
        if not application:
            return {'success': False, 'error': 'Application not found'}
        
        job_offer = JobOffer.query.get(application.job_offer_id)
        
        is_candidate = application.user_id == user_id
        is_recruiter = job_offer and job_offer.user_id == user_id
        
        if not is_candidate and not is_recruiter:
            return {'success': False, 'error': 'Unauthorized'}
        
        files = JobApplicationFile.query.filter_by(
            job_application_id=application_id
        ).order_by(JobApplicationFile.uploaded_at.desc()).all()
        
        return {
            'success': True,
            'files': [f.to_dict() for f in files],
            'count': len(files),
            'is_recruiter': is_recruiter
        }
        
    except Exception as e:
        logger.error(f"[GET_APPLICATION_FILES] ❌ Erreur: {e}")
        traceback.print_exc()
        return {'success': False, 'error': str(e)}


def get_application_file_binary(file_id: int) -> Optional[Dict[str, Any]]:
    """
    🆕 PHASE 5 : Récupère le fichier binaire d'un JobApplicationFile.
    """
    try:
        app_file = JobApplicationFile.query.get(file_id)
        if not app_file:
            return None
        
        if not app_file.file_data:
            return None
        
        return {
            'data': app_file.file_data,
            'mime_type': app_file.file_mime_type or 'application/octet-stream',
            'file_name': app_file.file_name
        }
        
    except Exception as e:
        logger.error(f"[GET_APPLICATION_FILE_BINARY] ❌ Erreur: {e}")
        return None

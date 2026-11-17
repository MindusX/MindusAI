"""
Profile Handlers - Gestion des profils publics pour Mindus Forge
Gère la logique métier des profils utilisateur: compétences, expériences, éducation,
recommandations, connexions, et recherche avancée.

Fonctionnalités:
- Profil public avec photo de couverture, headline, etc.
- Gestion des compétences (skills) avec endorsements
- Gestion des expériences professionnelles
- Gestion des formations (éducation)
- Gestion des recommandations
- Gestion des connexions (réseau)
- Recherche avancée de profils avec filtres
- Statistiques de profil
- Suggestions de profils
"""

import logging
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Any
from sqlalchemy import or_, and_, func, desc, asc

from models import db, User, UserProfile, UserSkill, UserExperience, UserEducation, UserRecommendation, UserConnection, Subscription, ForgeTask

logger = logging.getLogger(__name__)


# ============================================================
# FONCTIONS DE PRÉSENCE (importées de handlers.py)
# ============================================================

def get_user_presence_status(user_id: int) -> str:
    """
    Récupère le statut de présence d'un utilisateur.
    Cette fonction est également définie dans handlers.py.
    """
    try:
        user = User.query.get(user_id)
        if not user or not user.is_active:
            return 'offline'
        if user.last_login:
            diff = (datetime.utcnow() - user.last_login).total_seconds()
            if diff < 300:
                return 'online'
            elif diff < 1800:
                return 'away'
        return 'offline'
    except Exception:
        return 'offline'


def is_user_online(user_id: int) -> bool:
    """Vérifie si un utilisateur est en ligne."""
    return get_user_presence_status(user_id) == 'online'


# ============================================================
# FONCTIONS DE GESTION DU PROFIL
# ============================================================

def get_public_profile(user_id: int, viewer_id: int = None) -> Optional[Dict[str, Any]]:
    """
    Récupère le profil public d'un utilisateur avec toutes ses informations.
    Vérifie les permissions de visualisation.
    
    Args:
        user_id: ID de l'utilisateur dont on veut le profil
        viewer_id: ID de l'utilisateur qui consulte (pour vérification des permissions)
    
    Returns:
        Dictionnaire complet du profil ou None si non trouvé ou non autorisé
    """
    try:
        user = User.query.get(user_id)
        if not user or not user.is_active:
            return None
        
        # Vérifier les permissions
        profile = UserProfile.query.filter_by(user_id=user_id).first()
        if profile and not profile.is_public:
            # Si le profil est privé, seul l'utilisateur lui-même peut le voir
            if viewer_id != user_id:
                return None
        
        # Récupérer les informations de base
        result = {
            'id': user.id,
            'name': user.name or user.username,
            'username': user.username,
            'email': user.custom_email or user.email if viewer_id == user_id else None,
            'bio': user.bio,
            'location': user.location,
            'company': user.company,
            'website': user.website,
            'phone': user.phone if viewer_id == user_id else None,
            'avatar_url': user.avatar_url,
            'platform': user.platform,
            'is_active': user.is_active,
            'created_at': user.created_at.isoformat() if user.created_at else None,
            'last_login': user.last_login.isoformat() if user.last_login else None,
        }
        
        # Ajouter les informations de profil
        if profile:
            result.update({
                'cover_image_url': profile.cover_image_url,
                'headline': profile.headline,
                'is_public': profile.is_public,
                'connections_count': profile.connections_count,
                'last_active_at': profile.last_active_at.isoformat() if profile.last_active_at else None,
                'show_email': profile.show_email,
                'show_phone': profile.show_phone,
                'show_status': profile.show_status,
                'notify_profile_views': profile.notify_profile_views,
                'notify_connections': profile.notify_connections,
                'notify_messages': profile.notify_messages,
                'notify_recommendations': profile.notify_recommendations,
                'connection_privacy': profile.connection_privacy,
                'allow_suggestions': profile.allow_suggestions,
            })
        else:
            result.update({
                'cover_image_url': None,
                'headline': user.bio[:100] if user.bio else None,
                'is_public': True,
                'connections_count': 0,
                'last_active_at': user.last_login.isoformat() if user.last_login else None,
                'show_email': False,
                'show_phone': False,
                'show_status': True,
                'notify_profile_views': False,
                'notify_connections': True,
                'notify_messages': True,
                'notify_recommendations': False,
                'connection_privacy': 'everyone',
                'allow_suggestions': True,
            })
        
        # Ajouter les compétences
        skills = UserSkill.query.filter_by(user_id=user_id).order_by(UserSkill.skill_name).all()
        result['skills'] = [s.to_dict() for s in skills]
        
        # Ajouter les expériences (triées par date de début décroissante)
        experiences = UserExperience.query.filter_by(user_id=user_id).order_by(
            desc(UserExperience.start_date)
        ).all()
        result['experiences'] = [e.to_dict() for e in experiences]
        
        # Ajouter les formations (triées par date de début décroissante)
        educations = UserEducation.query.filter_by(user_id=user_id).order_by(
            desc(UserEducation.start_date)
        ).all()
        result['educations'] = [e.to_dict() for e in educations]
        
        # Ajouter les projets générés (ForgeTask)
        projects = ForgeTask.query.filter_by(user_id=user_id, status='completed').order_by(
            desc(ForgeTask.created_at)
        ).limit(10).all()
        result['projects'] = [{
            'id': p.id,
            'task_uuid': p.task_uuid,
            'project_name': p.project_name or p.repository_name,
            'repository_name': p.repository_name,
            'repository_url': p.repository_url,
            'platform': p.platform,
            'files_count': p.files_count,
            'created_at': p.created_at.isoformat() if p.created_at else None,
            'completed_at': p.completed_at.isoformat() if p.completed_at else None,
            'status': p.status
        } for p in projects]
        
        # Ajouter les recommandations reçues
        recommendations = UserRecommendation.query.filter_by(
            to_user_id=user_id
        ).order_by(desc(UserRecommendation.created_at)).limit(20).all()
        result['recommendations'] = [r.to_dict(viewer_id) for r in recommendations]
        
        # Ajouter le plan de l'utilisateur
        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if subscription:
            result['plan_type'] = subscription.plan_type
            result['is_vip'] = subscription.plan_type.startswith('vip_')
            result['forge_credits'] = subscription.forge_credits
        else:
            result['plan_type'] = 'free_tier'
            result['is_vip'] = False
            result['forge_credits'] = 0
        
        # Ajouter le statut de présence
        result['presence_status'] = get_user_presence_status(user_id)
        result['is_online'] = result['presence_status'] == 'online'
        
        # Ajouter les connexions (si l'utilisateur est connecté)
        if viewer_id:
            connections = UserConnection.query.filter(
                or_(
                    and_(UserConnection.user_id == viewer_id, UserConnection.connected_user_id == user_id),
                    and_(UserConnection.user_id == user_id, UserConnection.connected_user_id == viewer_id)
                ),
                UserConnection.status == 'accepted'
            ).first()
            result['is_connected'] = connections is not None
            
            # Vérifier si une demande de connexion est en attente
            pending = UserConnection.query.filter(
                or_(
                    and_(UserConnection.user_id == viewer_id, UserConnection.connected_user_id == user_id),
                    and_(UserConnection.user_id == user_id, UserConnection.connected_user_id == viewer_id)
                ),
                UserConnection.status == 'pending'
            ).first()
            result['has_pending_connection'] = pending is not None
            if pending:
                result['connection_request_sent'] = pending.user_id == viewer_id
            
            # Compter les connexions mutuelles
            user_connections = UserConnection.query.filter(
                or_(
                    and_(UserConnection.user_id == user_id, UserConnection.status == 'accepted'),
                    and_(UserConnection.connected_user_id == user_id, UserConnection.status == 'accepted')
                )
            ).all()
            user_connected_ids = set()
            for conn in user_connections:
                if conn.user_id == user_id:
                    user_connected_ids.add(conn.connected_user_id)
                else:
                    user_connected_ids.add(conn.user_id)
            
            viewer_connections = UserConnection.query.filter(
                or_(
                    and_(UserConnection.user_id == viewer_id, UserConnection.status == 'accepted'),
                    and_(UserConnection.connected_user_id == viewer_id, UserConnection.status == 'accepted')
                )
            ).all()
            viewer_connected_ids = set()
            for conn in viewer_connections:
                if conn.user_id == viewer_id:
                    viewer_connected_ids.add(conn.connected_user_id)
                else:
                    viewer_connected_ids.add(conn.user_id)
            
            mutual = user_connected_ids.intersection(viewer_connected_ids)
            result['mutual_connections_count'] = len(mutual)
        else:
            result['mutual_connections_count'] = 0
        
        # 🆕 Profil avancé : images versionnées, coordonnées filtrées par la vie privée,
        # certifications, langues, liens, abonnés, statistiques...
        try:
            from profile_pro_handlers import enrich_profile
            enrich_profile(result, user, profile, viewer_id)
        except Exception as pro_err:
            logger.error(f"❌ enrich_profile: {pro_err}")
        
        logger.info(f"📋 Profil public récupéré pour user {user_id} (viewer: {viewer_id})")
        return result
        
    except Exception as e:
        logger.error(f"❌ Erreur get_public_profile: {e}")
        import traceback
        traceback.print_exc()
        return None


def update_profile(user_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Met à jour les informations du profil d'un utilisateur.
    
    Champs de base (table users) : name, bio, location, company, website, phone
    Champs du profil (user_profiles) : headline, is_public, show_email, show_phone, ...
    🆕 Champs avancés : pronouns, category, industry, address, contact_email, whatsapp,
        birthday, show_birthday, open_to_work, open_to_work_titles, open_to_work_details, hiring
    
    Args:
        user_id: ID de l'utilisateur
        data: Dictionnaire des champs à mettre à jour
    
    Returns:
        Dictionnaire avec le résultat de l'opération
    """
    try:
        from profile_pro_handlers import (
            clean_text, safe_url, apply_advanced_fields, ADVANCED_PROFILE_FIELDS
        )
        
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        # ---- Champs de base de User (validés et limités en longueur) ----
        if 'name' in data:
            name = clean_text(data['name'], 255)
            if not name:
                return {'success': False, 'error': 'Name cannot be empty'}
            user.name = name
        if 'bio' in data:
            user.bio = clean_text(data['bio'], 2600) or ''
        if 'location' in data:
            user.location = clean_text(data['location'], 255) or ''
        if 'company' in data:
            user.company = clean_text(data['company'], 255) or ''
        if 'website' in data:
            user.website = safe_url(data['website'], 255) or ''
        if 'phone' in data:
            phone = clean_text(data['phone'], 50) or ''
            import re as _re
            if phone and not _re.fullmatch(r'[+\d][\d\s().-]{5,}', phone):
                return {'success': False, 'error': 'Invalid phone number'}
            user.phone = phone
        
        # ---- Profil (créé si besoin) ----
        profile = UserProfile.query.filter_by(user_id=user_id).first()
        if not profile:
            profile = UserProfile(user_id=user_id)
            db.session.add(profile)
        
        if 'headline' in data:
            profile.headline = clean_text(data['headline'], 255)
        if 'cover_image_url' in data:
            profile.cover_image_url = safe_url(data['cover_image_url'], 2000) if data['cover_image_url'] else None
        
        bool_fields = [
            'is_public', 'show_email', 'show_phone', 'show_status',
            'notify_profile_views', 'notify_connections', 'notify_messages',
            'notify_recommendations', 'allow_suggestions'
        ]
        for field in bool_fields:
            if field in data:
                setattr(profile, field, bool(data[field]))
        if 'connection_privacy' in data:
            if data['connection_privacy'] not in ('everyone', 'connections', 'nobody'):
                return {'success': False, 'error': 'Invalid connection_privacy'}
            profile.connection_privacy = data['connection_privacy']
        
        # ---- 🆕 Champs avancés ----
        if any(field in data for field in ADVANCED_PROFILE_FIELDS):
            apply_advanced_fields(profile, data)
        
        profile.updated_at = datetime.utcnow()
        
        db.session.commit()
        logger.info(f"✅ Profil mis à jour pour user {user_id}")
        
        # Récupérer le profil mis à jour
        updated_profile = get_public_profile(user_id, user_id)
        return {'success': True, 'profile': updated_profile}
        
    except ValueError as e:
        db.session.rollback()
        return {'success': False, 'error': str(e)}
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur update_profile: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS DE GESTION DES COMPÉTENCES
# ============================================================

def add_skill(user_id: int, skill_name: str) -> Dict[str, Any]:
    """Ajoute une compétence à un utilisateur."""
    try:
        skill_name = skill_name.strip().title()
        if not skill_name:
            return {'success': False, 'error': 'Skill name is required'}
        
        # Vérifier si la compétence existe déjà
        existing = UserSkill.query.filter_by(user_id=user_id, skill_name=skill_name).first()
        if existing:
            return {'success': False, 'error': 'Skill already exists'}
        
        new_skill = UserSkill(user_id=user_id, skill_name=skill_name)
        db.session.add(new_skill)
        db.session.commit()
        
        logger.info(f"✅ Compétence ajoutée pour user {user_id}: {skill_name}")
        return {'success': True, 'skill': new_skill.to_dict()}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur add_skill: {e}")
        return {'success': False, 'error': str(e)}


def remove_skill(user_id: int, skill_id: int) -> Dict[str, Any]:
    """Supprime une compétence d'un utilisateur."""
    try:
        skill = UserSkill.query.filter_by(id=skill_id, user_id=user_id).first()
        if not skill:
            return {'success': False, 'error': 'Skill not found'}
        
        db.session.delete(skill)
        db.session.commit()
        
        logger.info(f"🗑️ Compétence supprimée pour user {user_id}: {skill.skill_name}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur remove_skill: {e}")
        return {'success': False, 'error': str(e)}


def endorse_skill(user_id: int, skill_id: int) -> Dict[str, Any]:
    """
    Endosse une compétence d'un autre utilisateur.
    Incrémente le compteur d'endorsements.
    """
    try:
        skill = UserSkill.query.get(skill_id)
        if not skill:
            return {'success': False, 'error': 'Skill not found'}
        
        if skill.user_id == user_id:
            return {'success': False, 'error': 'Cannot endorse your own skill'}
        
        skill.endorsements_count += 1
        db.session.commit()
        
        logger.info(f"👍 Compétence {skill.skill_name} endossée par user {user_id}")
        return {'success': True, 'endorsements_count': skill.endorsements_count}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur endorse_skill: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS DE GESTION DES EXPÉRIENCES
# ============================================================

def add_experience(user_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """Ajoute une expérience professionnelle."""
    try:
        required_fields = ['company', 'title', 'start_date']
        for field in required_fields:
            if field not in data:
                return {'success': False, 'error': f'Missing field: {field}'}
        
        # Parser les dates
        try:
            start_date = datetime.fromisoformat(data['start_date']).date() if isinstance(data['start_date'], str) else data['start_date']
        except:
            return {'success': False, 'error': 'Invalid start_date format'}
        
        end_date = None
        if data.get('end_date'):
            try:
                end_date = datetime.fromisoformat(data['end_date']).date() if isinstance(data['end_date'], str) else data['end_date']
            except:
                return {'success': False, 'error': 'Invalid end_date format'}
        
        is_current = data.get('is_current', end_date is None)
        
        new_exp = UserExperience(
            user_id=user_id,
            company=data['company'].strip(),
            title=data['title'].strip(),
            company_logo_url=data.get('company_logo_url'),
            start_date=start_date,
            end_date=end_date,
            description=data.get('description', ''),
            is_current=is_current,
            location=(str(data.get('location')).strip()[:255] or None) if data.get('location') else None,
            employment_type=(str(data.get('employment_type')).strip()[:50] or None) if data.get('employment_type') else None
        )
        
        db.session.add(new_exp)
        db.session.commit()
        
        logger.info(f"✅ Expérience ajoutée pour user {user_id}: {new_exp.title} at {new_exp.company}")
        return {'success': True, 'experience': new_exp.to_dict()}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur add_experience: {e}")
        return {'success': False, 'error': str(e)}


def update_experience(user_id: int, exp_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """Met à jour une expérience professionnelle."""
    try:
        exp = UserExperience.query.filter_by(id=exp_id, user_id=user_id).first()
        if not exp:
            return {'success': False, 'error': 'Experience not found'}
        
        updatable_fields = ['company', 'title', 'company_logo_url', 'description', 'is_current',
                            'location', 'employment_type']
        for field in updatable_fields:
            if field in data:
                setattr(exp, field, data[field])
        
        if 'start_date' in data:
            try:
                exp.start_date = datetime.fromisoformat(data['start_date']).date() if isinstance(data['start_date'], str) else data['start_date']
            except:
                return {'success': False, 'error': 'Invalid start_date format'}
        
        if 'end_date' in data:
            try:
                exp.end_date = datetime.fromisoformat(data['end_date']).date() if isinstance(data['end_date'], str) else data['end_date']
            except:
                return {'success': False, 'error': 'Invalid end_date format'}
        
        exp.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"✅ Expérience mise à jour pour user {user_id}: {exp.title} at {exp.company}")
        return {'success': True, 'experience': exp.to_dict()}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur update_experience: {e}")
        return {'success': False, 'error': str(e)}


def delete_experience(user_id: int, exp_id: int) -> Dict[str, Any]:
    """Supprime une expérience professionnelle."""
    try:
        exp = UserExperience.query.filter_by(id=exp_id, user_id=user_id).first()
        if not exp:
            return {'success': False, 'error': 'Experience not found'}
        
        db.session.delete(exp)
        db.session.commit()
        
        logger.info(f"🗑️ Expérience supprimée pour user {user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur delete_experience: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS DE GESTION DES FORMATIONS
# ============================================================

def add_education(user_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """Ajoute une formation."""
    try:
        required_fields = ['school', 'start_date']
        for field in required_fields:
            if field not in data:
                return {'success': False, 'error': f'Missing field: {field}'}
        
        # Parser les dates
        try:
            start_date = datetime.fromisoformat(data['start_date']).date() if isinstance(data['start_date'], str) else data['start_date']
        except:
            return {'success': False, 'error': 'Invalid start_date format'}
        
        end_date = None
        if data.get('end_date'):
            try:
                end_date = datetime.fromisoformat(data['end_date']).date() if isinstance(data['end_date'], str) else data['end_date']
            except:
                return {'success': False, 'error': 'Invalid end_date format'}
        
        is_current = data.get('is_current', end_date is None)
        
        new_edu = UserEducation(
            user_id=user_id,
            school=data['school'].strip(),
            degree=data.get('degree', '').strip(),
            field_of_study=data.get('field_of_study', '').strip(),
            start_date=start_date,
            end_date=end_date,
            description=data.get('description', ''),
            is_current=is_current
        )
        
        db.session.add(new_edu)
        db.session.commit()
        
        logger.info(f"✅ Formation ajoutée pour user {user_id}: {new_edu.degree} at {new_edu.school}")
        return {'success': True, 'education': new_edu.to_dict()}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur add_education: {e}")
        return {'success': False, 'error': str(e)}


def update_education(user_id: int, edu_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """Met à jour une formation."""
    try:
        edu = UserEducation.query.filter_by(id=edu_id, user_id=user_id).first()
        if not edu:
            return {'success': False, 'error': 'Education not found'}
        
        updatable_fields = ['school', 'degree', 'field_of_study', 'description', 'is_current']
        for field in updatable_fields:
            if field in data:
                setattr(edu, field, data[field])
        
        if 'start_date' in data:
            try:
                edu.start_date = datetime.fromisoformat(data['start_date']).date() if isinstance(data['start_date'], str) else data['start_date']
            except:
                return {'success': False, 'error': 'Invalid start_date format'}
        
        if 'end_date' in data:
            try:
                edu.end_date = datetime.fromisoformat(data['end_date']).date() if isinstance(data['end_date'], str) else data['end_date']
            except:
                return {'success': False, 'error': 'Invalid end_date format'}
        
        edu.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"✅ Formation mise à jour pour user {user_id}: {edu.degree} at {edu.school}")
        return {'success': True, 'education': edu.to_dict()}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur update_education: {e}")
        return {'success': False, 'error': str(e)}


def delete_education(user_id: int, edu_id: int) -> Dict[str, Any]:
    """Supprime une formation."""
    try:
        edu = UserEducation.query.filter_by(id=edu_id, user_id=user_id).first()
        if not edu:
            return {'success': False, 'error': 'Education not found'}
        
        db.session.delete(edu)
        db.session.commit()
        
        logger.info(f"🗑️ Formation supprimée pour user {user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur delete_education: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS DE GESTION DES RECOMMANDATIONS
# ============================================================

def add_recommendation(from_user_id: int, to_user_id: int, content: str) -> Dict[str, Any]:
    """Ajoute une recommandation d'un utilisateur à un autre."""
    try:
        if from_user_id == to_user_id:
            return {'success': False, 'error': 'Cannot recommend yourself'}
        
        if not content or len(content.strip()) < 10:
            return {'success': False, 'error': 'Recommendation content must be at least 10 characters'}
        
        # Vérifier que les utilisateurs existent
        from_user = User.query.get(from_user_id)
        to_user = User.query.get(to_user_id)
        if not from_user or not to_user:
            return {'success': False, 'error': 'User not found'}
        
        # Vérifier si une recommandation existe déjà
        existing = UserRecommendation.query.filter_by(
            from_user_id=from_user_id,
            to_user_id=to_user_id
        ).first()
        if existing:
            return {'success': False, 'error': 'You have already recommended this user'}
        
        new_rec = UserRecommendation(
            from_user_id=from_user_id,
            to_user_id=to_user_id,
            content=content.strip()
        )
        
        db.session.add(new_rec)
        db.session.commit()
        
        logger.info(f"✅ Recommandation ajoutée: {from_user_id} -> {to_user_id}")
        return {'success': True, 'recommendation': new_rec.to_dict(from_user_id)}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur add_recommendation: {e}")
        return {'success': False, 'error': str(e)}


def delete_recommendation(user_id: int, rec_id: int) -> Dict[str, Any]:
    """Supprime une recommandation (seul l'auteur peut supprimer)."""
    try:
        rec = UserRecommendation.query.filter_by(id=rec_id, from_user_id=user_id).first()
        if not rec:
            return {'success': False, 'error': 'Recommendation not found or not authorized'}
        
        db.session.delete(rec)
        db.session.commit()
        
        logger.info(f"🗑️ Recommandation supprimée par user {user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur delete_recommendation: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS DE GESTION DES CONNEXIONS
# ============================================================

def send_connection_request(from_user_id: int, to_user_id: int) -> Dict[str, Any]:
    """Envoie une demande de connexion."""
    try:
        if from_user_id == to_user_id:
            return {'success': False, 'error': 'Cannot connect with yourself'}
        
        # Vérifier que les utilisateurs existent
        to_user = User.query.get(to_user_id)
        if not to_user:
            return {'success': False, 'error': 'User not found'}
        
        # Vérifier si une connexion existe déjà
        existing = UserConnection.query.filter(
            or_(
                and_(UserConnection.user_id == from_user_id, UserConnection.connected_user_id == to_user_id),
                and_(UserConnection.user_id == to_user_id, UserConnection.connected_user_id == from_user_id)
            )
        ).first()
        
        if existing:
            if existing.status == 'accepted':
                return {'success': False, 'error': 'Already connected'}
            elif existing.status == 'pending':
                # Si la demande vient de l'autre côté, on l'accepte
                if existing.user_id == to_user_id and existing.connected_user_id == from_user_id:
                    return accept_connection_request(to_user_id, existing.id)
                return {'success': False, 'error': 'Connection request already sent'}
        
        if existing:
            # Ancienne demande refusée : on réutilise la ligne (la paire est unique en base)
            existing.user_id = from_user_id
            existing.connected_user_id = to_user_id
            existing.status = 'pending'
            existing.accepted_at = None
            existing.created_at = datetime.utcnow()
            new_connection = existing
        else:
            new_connection = UserConnection(
                user_id=from_user_id,
                connected_user_id=to_user_id,
                status='pending'
            )
            db.session.add(new_connection)
        db.session.commit()
        
        logger.info(f"📨 Demande de connexion envoyée: {from_user_id} -> {to_user_id}")
        
        # Créer une notification pour le destinataire
        try:
            from notification_handlers import create_notification
            from_user = User.query.get(from_user_id)
            create_notification(
                user_id=to_user_id,
                notification_type='connection_request',
                title='🔗 Nouvelle demande de connexion',
                message=f'{from_user.name or from_user.username} souhaite se connecter avec vous.',
                link='/profile/connections',
                extra_data={
                    'from_user_id': from_user_id,
                    'from_user_name': from_user.name or from_user.username,
                    'connection_id': new_connection.id
                }
            )
        except Exception as notif_error:
            logger.warning(f"⚠️ Erreur création notification connexion: {notif_error}")
        
        return {'success': True, 'connection': new_connection.to_dict(from_user_id)}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur send_connection_request: {e}")
        return {'success': False, 'error': str(e)}


def accept_connection_request(user_id: int, connection_id: int) -> Dict[str, Any]:
    """Accepte une demande de connexion."""
    try:
        connection = UserConnection.query.get(connection_id)
        if not connection:
            return {'success': False, 'error': 'Connection request not found'}
        
        if connection.connected_user_id != user_id:
            return {'success': False, 'error': 'Not authorized to accept this request'}
        
        if connection.status != 'pending':
            return {'success': False, 'error': f'Request already {connection.status}'}
        
        connection.status = 'accepted'
        connection.accepted_at = datetime.utcnow()
        
        # Incrémenter les compteurs de connexions des deux utilisateurs
        profile1 = UserProfile.query.filter_by(user_id=connection.user_id).first()
        if profile1:
            profile1.connections_count += 1
        
        profile2 = UserProfile.query.filter_by(user_id=connection.connected_user_id).first()
        if profile2:
            profile2.connections_count += 1
        
        db.session.commit()
        
        logger.info(f"✅ Demande de connexion acceptée: {connection.user_id} <-> {connection.connected_user_id}")
        
        # Créer une notification pour l'autre utilisateur
        try:
            from notification_handlers import create_notification
            create_notification(
                user_id=connection.user_id,
                notification_type='connection_accepted',
                title='✅ Demande de connexion acceptée',
                message='Votre demande de connexion a été acceptée.',
                link='/profile/connections',
                extra_data={
                    'connection_id': connection.id,
                    'accepted_by': user_id
                }
            )
        except Exception as notif_error:
            logger.warning(f"⚠️ Erreur création notification acceptation: {notif_error}")
        
        return {'success': True, 'connection': connection.to_dict(user_id)}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur accept_connection_request: {e}")
        return {'success': False, 'error': str(e)}


def reject_connection_request(user_id: int, connection_id: int) -> Dict[str, Any]:
    """Rejette une demande de connexion."""
    try:
        connection = UserConnection.query.get(connection_id)
        if not connection:
            return {'success': False, 'error': 'Connection request not found'}
        
        if connection.connected_user_id != user_id:
            return {'success': False, 'error': 'Not authorized to reject this request'}
        
        if connection.status != 'pending':
            return {'success': False, 'error': f'Request already {connection.status}'}
        
        connection.status = 'rejected'
        db.session.commit()
        
        logger.info(f"❌ Demande de connexion rejetée: {connection.user_id} -> {connection.connected_user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur reject_connection_request: {e}")
        return {'success': False, 'error': str(e)}


def remove_connection(user_id: int, connected_user_id: int) -> Dict[str, Any]:
    """Supprime une connexion existante."""
    try:
        connection = UserConnection.query.filter(
            or_(
                and_(UserConnection.user_id == user_id, UserConnection.connected_user_id == connected_user_id),
                and_(UserConnection.user_id == connected_user_id, UserConnection.connected_user_id == user_id)
            ),
            UserConnection.status == 'accepted'
        ).first()
        
        if not connection:
            return {'success': False, 'error': 'Connection not found'}
        
        # Décrémenter les compteurs
        profile1 = UserProfile.query.filter_by(user_id=connection.user_id).first()
        if profile1 and profile1.connections_count > 0:
            profile1.connections_count -= 1
        
        profile2 = UserProfile.query.filter_by(user_id=connection.connected_user_id).first()
        if profile2 and profile2.connections_count > 0:
            profile2.connections_count -= 1
        
        db.session.delete(connection)
        db.session.commit()
        
        logger.info(f"🗑️ Connexion supprimée: {user_id} <-> {connected_user_id}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur remove_connection: {e}")
        return {'success': False, 'error': str(e)}


def get_connections(user_id: int, limit: int = 50, page: int = 1) -> Dict[str, Any]:
    """Récupère la liste des connexions d'un utilisateur."""
    try:
        query = UserConnection.query.filter(
            or_(
                and_(UserConnection.user_id == user_id, UserConnection.status == 'accepted'),
                and_(UserConnection.connected_user_id == user_id, UserConnection.status == 'accepted')
            )
        )
        
        total = query.count()
        offset = (page - 1) * limit
        
        connections = query.order_by(UserConnection.accepted_at.desc()).offset(offset).limit(limit).all()
        
        results = []
        for conn in connections:
            other_id = conn.connected_user_id if conn.user_id == user_id else conn.user_id
            other_user = User.query.get(other_id)
            if other_user:
                results.append({
                    'id': conn.id,
                    'user_id': other_id,
                    'name': other_user.name or other_user.username,
                    'username': other_user.username,
                    'avatar_url': other_user.avatar_url,
                    'bio': other_user.bio,
                    'location': other_user.location,
                    'headline': other_user.bio[:100] if other_user.bio else None,
                    'connected_at': conn.accepted_at.isoformat() if conn.accepted_at else None,
                    'platform': other_user.platform,
                    'presence_status': get_user_presence_status(other_id)
                })
        
        total_pages = (total + limit - 1) // limit if total > 0 else 1
        
        return {
            'success': True,
            'connections': results,
            'pagination': {
                'current_page': page,
                'per_page': limit,
                'total': total,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_connections: {e}")
        return {'success': False, 'error': str(e), 'connections': []}


# ============================================================
# RECHERCHE AVANCÉE DE PROFILS
# ============================================================

def search_profiles(
    query: str = None,
    location: str = None,
    company: str = None,
    skills: List[str] = None,
    min_connections: int = None,
    max_connections: int = None,
    plan_type: str = None,
    online_only: bool = False,
    current_user_id: int = None,
    page: int = 1,
    per_page: int = 20
) -> Dict[str, Any]:
    """
    Recherche avancée de profils avec multiples filtres.
    
    Args:
        query: Terme de recherche (nom, bio, etc.)
        location: Filtre par localisation
        company: Filtre par entreprise
        skills: Liste de compétences (au moins une correspondance)
        min_connections: Nombre minimum de connexions
        max_connections: Nombre maximum de connexions
        plan_type: Filtre par type de plan ('free_tier', 'vip_solo', 'vip_pro', etc.)
        online_only: Filtrer uniquement les utilisateurs en ligne
        current_user_id: ID de l'utilisateur connecté (pour exclure)
        page: Numéro de page
        per_page: Nombre de résultats par page
    
    Returns:
        Dictionnaire avec les résultats de recherche et pagination
    """
    try:
        # Requête de base: utilisateurs actifs avec profil public
        query_obj = User.query.filter(
            User.is_active == True,
            User.id != current_user_id if current_user_id else True
        )
        
        # Joindre la table des profils
        query_obj = query_obj.join(UserProfile, User.id == UserProfile.user_id)
        query_obj = query_obj.filter(UserProfile.is_public == True)
        
        # Recherche textuelle
        if query:
            search_term = f"%{query.strip()}%"
            query_obj = query_obj.filter(
                or_(
                    User.name.ilike(search_term),
                    User.username.ilike(search_term),
                    User.bio.ilike(search_term),
                    User.location.ilike(search_term),
                    User.company.ilike(search_term),
                    UserProfile.headline.ilike(search_term)
                )
            )
        
        # Filtre par localisation
        if location:
            query_obj = query_obj.filter(User.location.ilike(f"%{location.strip()}%"))
        
        # Filtre par entreprise
        if company:
            query_obj = query_obj.filter(User.company.ilike(f"%{company.strip()}%"))
        
        # Filtre par compétences
        if skills and len(skills) > 0:
            skill_subquery = db.session.query(
                UserSkill.user_id,
                func.count(UserSkill.id).label('skill_count')
            ).filter(
                UserSkill.skill_name.in_([s.strip().title() for s in skills])
            ).group_by(UserSkill.user_id).subquery()
            
            query_obj = query_obj.join(
                skill_subquery,
                User.id == skill_subquery.c.user_id,
                isouter=True
            ).filter(skill_subquery.c.skill_count >= 1)
        
        # Filtre par nombre de connexions
        if min_connections is not None:
            query_obj = query_obj.filter(UserProfile.connections_count >= min_connections)
        if max_connections is not None:
            query_obj = query_obj.filter(UserProfile.connections_count <= max_connections)
        
        # Filtre par type de plan
        if plan_type:
            query_obj = query_obj.join(Subscription, User.id == Subscription.user_id, isouter=True)
            if plan_type == 'free':
                query_obj = query_obj.filter(Subscription.id.is_(None))
            elif plan_type == 'vip':
                query_obj = query_obj.filter(Subscription.plan_type.like('vip_%'))
            else:
                query_obj = query_obj.filter(Subscription.plan_type == plan_type)
        
        # Filtre par utilisateurs en ligne
        if online_only:
            query_obj = query_obj.filter(
                User.last_login > (datetime.utcnow() - timedelta(minutes=5))
            )
        
        # Pagination
        total = query_obj.count()
        offset = (page - 1) * per_page
        
        users = query_obj.order_by(
            desc(UserProfile.connections_count),
            desc(User.last_login)
        ).offset(offset).limit(per_page).all()
        
        # Formater les résultats
        results = []
        for user in users:
            profile = UserProfile.query.filter_by(user_id=user.id).first()
            subscription = Subscription.query.filter_by(user_id=user.id).first()
            
            # Récupérer les compétences de l'utilisateur
            user_skills = UserSkill.query.filter_by(user_id=user.id).all()
            
            # Vérifier si déjà connecté
            is_connected = False
            if current_user_id:
                connection = UserConnection.query.filter(
                    or_(
                        and_(UserConnection.user_id == current_user_id, UserConnection.connected_user_id == user.id),
                        and_(UserConnection.user_id == user.id, UserConnection.connected_user_id == current_user_id)
                    ),
                    UserConnection.status == 'accepted'
                ).first()
                is_connected = connection is not None
            
            results.append({
                'id': user.id,
                'name': user.name or user.username,
                'username': user.username,
                'avatar_url': user.avatar_url,
                'bio': user.bio,
                'location': user.location,
                'company': user.company,
                'headline': profile.headline if profile else user.bio[:100] if user.bio else None,
                'connections_count': profile.connections_count if profile else 0,
                'is_public': profile.is_public if profile else True,
                'plan_type': subscription.plan_type if subscription else 'free_tier',
                'is_vip': subscription.plan_type.startswith('vip_') if subscription else False,
                'skills': [s.skill_name for s in user_skills],
                'last_active': user.last_login.isoformat() if user.last_login else None,
                'platform': user.platform,
                'presence_status': get_user_presence_status(user.id),
                'is_online': get_user_presence_status(user.id) == 'online',
                'is_connected': is_connected
            })
        
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        
        return {
            'success': True,
            'results': results,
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
                'company': company,
                'skills': skills,
                'min_connections': min_connections,
                'max_connections': max_connections,
                'plan_type': plan_type,
                'online_only': online_only
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur search_profiles: {e}")
        import traceback
        traceback.print_exc()
        return {'success': False, 'error': str(e), 'results': []}


# ============================================================
# STATISTIQUES DU PROFIL
# ============================================================

def get_profile_stats(user_id: int) -> Dict[str, Any]:
    """Récupère les statistiques du profil d'un utilisateur."""
    try:
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        profile = UserProfile.query.filter_by(user_id=user_id).first()
        
        skills_count = UserSkill.query.filter_by(user_id=user_id).count()
        experiences_count = UserExperience.query.filter_by(user_id=user_id).count()
        educations_count = UserEducation.query.filter_by(user_id=user_id).count()
        recommendations_count = UserRecommendation.query.filter_by(to_user_id=user_id).count()
        recommendations_given = UserRecommendation.query.filter_by(from_user_id=user_id).count()
        
        # Projets Forge complétés
        projects_count = ForgeTask.query.filter_by(user_id=user_id, status='completed').count()
        
        # Connexions
        connections_count = UserConnection.query.filter(
            or_(
                and_(UserConnection.user_id == user_id, UserConnection.status == 'accepted'),
                and_(UserConnection.connected_user_id == user_id, UserConnection.status == 'accepted')
            )
        ).count()
        
        # Demandes de connexion en attente
        pending_received = UserConnection.query.filter(
            UserConnection.connected_user_id == user_id,
            UserConnection.status == 'pending'
        ).count()
        
        pending_sent = UserConnection.query.filter(
            UserConnection.user_id == user_id,
            UserConnection.status == 'pending'
        ).count()
        
        return {
            'success': True,
            'stats': {
                'skills_count': skills_count,
                'experiences_count': experiences_count,
                'educations_count': educations_count,
                'recommendations_count': recommendations_count,
                'recommendations_given': recommendations_given,
                'projects_count': projects_count,
                'connections_count': connections_count,
                'pending_requests_received': pending_received,
                'pending_requests_sent': pending_sent,
                'profile_completed': profile is not None and profile.headline is not None and len(profile.headline) > 0,
                'has_cover_image': profile is not None and profile.cover_image_url is not None,
                'is_public': profile.is_public if profile else True,
                'has_bio': user.bio is not None and len(user.bio) > 0,
                'has_location': user.location is not None and len(user.location) > 0,
                'has_company': user.company is not None and len(user.company) > 0
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_profile_stats: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# SUGGESTIONS DE PROFILS
# ============================================================

def get_suggested_profiles(user_id: int, limit: int = 5) -> List[Dict[str, Any]]:
    """
    Récupère des suggestions de profils pour un utilisateur.
    Basé sur: compétences similaires, même localisation, même secteur.
    """
    try:
        # Récupérer les compétences de l'utilisateur
        user_skills = [s.skill_name for s in UserSkill.query.filter_by(user_id=user_id).all()]
        
        # Récupérer la localisation et l'entreprise de l'utilisateur
        user = User.query.get(user_id)
        user_location = user.location if user else None
        user_company = user.company if user else None
        
        # Requête de base: utilisateurs actifs avec profil public
        query_obj = User.query.filter(
            User.is_active == True,
            User.id != user_id
        )
        
        query_obj = query_obj.join(UserProfile, User.id == UserProfile.user_id)
        query_obj = query_obj.filter(UserProfile.is_public == True)
        
        # Exclure les utilisateurs déjà connectés
        connected_ids = set()
        connections = UserConnection.query.filter(
            or_(
                and_(UserConnection.user_id == user_id, UserConnection.status == 'accepted'),
                and_(UserConnection.connected_user_id == user_id, UserConnection.status == 'accepted')
            )
        ).all()
        for conn in connections:
            if conn.user_id == user_id:
                connected_ids.add(conn.connected_user_id)
            else:
                connected_ids.add(conn.user_id)
        if connected_ids:
            query_obj = query_obj.filter(~User.id.in_(connected_ids))
        
        # Exclure les demandes en attente
        pending_ids = set()
        pending = UserConnection.query.filter(
            or_(
                and_(UserConnection.user_id == user_id, UserConnection.status == 'pending'),
                and_(UserConnection.connected_user_id == user_id, UserConnection.status == 'pending')
            )
        ).all()
        for p in pending:
            if p.user_id == user_id:
                pending_ids.add(p.connected_user_id)
            else:
                pending_ids.add(p.user_id)
        if pending_ids:
            query_obj = query_obj.filter(~User.id.in_(pending_ids))
        
        # Trier par pertinence: compétences communes, localisation, etc.
        if user_skills:
            skill_subquery = db.session.query(
                UserSkill.user_id,
                func.count(UserSkill.id).label('skill_count')
            ).filter(
                UserSkill.skill_name.in_(user_skills)
            ).group_by(UserSkill.user_id).subquery()
            
            query_obj = query_obj.join(
                skill_subquery,
                User.id == skill_subquery.c.user_id,
                isouter=True
            )
            
            # Ordonner par nombre de compétences communes
            query_obj = query_obj.order_by(
                desc(func.coalesce(skill_subquery.c.skill_count, 0)),
                desc(UserProfile.connections_count)
            )
        else:
            query_obj = query_obj.order_by(desc(UserProfile.connections_count))
        
        users = query_obj.limit(limit).all()
        
        results = []
        for u in users:
            profile = UserProfile.query.filter_by(user_id=u.id).first()
            results.append({
                'id': u.id,
                'name': u.name or u.username,
                'username': u.username,
                'avatar_url': u.avatar_url,
                'bio': u.bio,
                'location': u.location,
                'company': u.company,
                'headline': profile.headline if profile else u.bio[:100] if u.bio else None,
                'connections_count': profile.connections_count if profile else 0,
                'platform': u.platform,
                'presence_status': get_user_presence_status(u.id)
            })
        
        return results
        
    except Exception as e:
        logger.error(f"❌ Erreur get_suggested_profiles: {e}")
        return []


# ============================================================
# MON RÉSEAU (style LinkedIn) : vue d'ensemble, invitations, tous les utilisateurs
# ============================================================

def _presence_from_user(user) -> str:
    """Présence calculée depuis last_login déjà chargé (aucune requête supplémentaire)."""
    try:
        if user.last_login:
            diff = (datetime.utcnow() - user.last_login).total_seconds()
            if diff < 300:
                return 'online'
            if diff < 1800:
                return 'away'
    except Exception:
        pass
    return 'offline'


def _member_card(user, profile, followers_count: int = 0) -> Dict[str, Any]:
    """Fiche d'un membre (champs communs à toutes les listes de la page Mon réseau)."""
    from profile_pro_handlers import image_url
    headline = None
    if profile is not None and profile.headline:
        headline = profile.headline
    elif user.bio:
        headline = user.bio[:100]
    elif user.company:
        headline = user.company
    return {
        'id': user.id,
        'name': user.name or user.username or 'User',
        'username': user.username,
        'headline': headline,
        'company': user.company or None,
        'location': user.location or None,
        'avatar_url': image_url('avatar', user.id, profile.avatar_updated_at if profile is not None else None),
        'cover_url': (image_url('cover', user.id, profile.cover_updated_at)
                      if profile is not None and profile.cover_updated_at else None),
        'followers_count': followers_count,
        'connections_count': (profile.connections_count or 0) if profile is not None else 0,
        'presence_status': _presence_from_user(user),
    }


def _my_connection_rows(user_id: int) -> Dict[int, Any]:
    """Toutes les lignes de connexion qui concernent l'utilisateur : {autre_id: ligne} (refusées ignorées)."""
    rows = UserConnection.query.filter(
        or_(UserConnection.user_id == user_id, UserConnection.connected_user_id == user_id),
        UserConnection.status.in_(['accepted', 'pending'])
    ).all()
    result = {}
    for row in rows:
        other_id = row.connected_user_id if row.user_id == user_id else row.user_id
        result[other_id] = row
    return result


def _relation_of(user_id: int, other_id: int, rows: Dict[int, Any]) -> Dict[str, Any]:
    """Relation entre l'utilisateur et un autre membre : none | connected | pending_sent | pending_received."""
    row = rows.get(other_id)
    if row is None:
        return {'relation': 'none', 'connection_id': None}
    if row.status == 'accepted':
        return {'relation': 'connected', 'connection_id': row.id}
    if row.user_id == user_id:
        return {'relation': 'pending_sent', 'connection_id': row.id}
    return {'relation': 'pending_received', 'connection_id': row.id}


def _followers_map(ids: List[int]) -> Dict[int, int]:
    from models import UserFollow
    if not ids:
        return {}
    rows = db.session.query(UserFollow.followed_id, func.count(UserFollow.id)) \
        .filter(UserFollow.followed_id.in_(ids)).group_by(UserFollow.followed_id).all()
    return {r[0]: r[1] for r in rows}


def get_network_overview(user_id: int) -> Dict[str, Any]:
    """Chiffres de « Présentation du réseau » : relations, invitations, abonnements."""
    try:
        from models import UserFollow
        connections = UserConnection.query.filter(
            or_(UserConnection.user_id == user_id, UserConnection.connected_user_id == user_id),
            UserConnection.status == 'accepted').count()
        received = UserConnection.query.filter(
            UserConnection.connected_user_id == user_id, UserConnection.status == 'pending').count()
        sent = UserConnection.query.filter(
            UserConnection.user_id == user_id, UserConnection.status == 'pending').count()
        following = UserFollow.query.filter_by(follower_id=user_id).count()
        followers = UserFollow.query.filter_by(followed_id=user_id).count()
        members = User.query.filter(User.is_active == True, User.id != user_id).count()
        return {'success': True, 'overview': {
            'connections': connections, 'invitations_received': received, 'invitations_sent': sent,
            'following': following, 'followers': followers, 'members_total': members}}
    except Exception as e:
        logger.error(f"❌ Erreur get_network_overview: {e}")
        return {'success': False, 'error': str(e)}


def _list_invitations(user_id: int, direction: str, limit: int, page: int) -> Dict[str, Any]:
    limit = max(1, min(50, limit))
    page = max(1, page)
    if direction == 'received':
        base = UserConnection.query.filter(
            UserConnection.connected_user_id == user_id, UserConnection.status == 'pending')
    else:
        base = UserConnection.query.filter(
            UserConnection.user_id == user_id, UserConnection.status == 'pending')
    total = base.count()
    rows = base.order_by(UserConnection.created_at.desc()).offset((page - 1) * limit).limit(limit).all()
    other_ids = [(r.user_id if direction == 'received' else r.connected_user_id) for r in rows]
    users = {u.id: u for u in User.query.filter(User.id.in_(other_ids)).all()} if other_ids else {}
    profiles = {p.user_id: p for p in UserProfile.query.filter(UserProfile.user_id.in_(other_ids)).all()} if other_ids else {}
    followers = _followers_map(other_ids)
    items = []
    for row, other_id in zip(rows, other_ids):
        u = users.get(other_id)
        if not u:
            continue
        card = _member_card(u, profiles.get(other_id), followers.get(other_id, 0))
        card['connection_id'] = row.id
        card['sent_at'] = row.created_at.isoformat() if row.created_at else None
        items.append(card)
    return {'success': True, 'invitations': items,
            'pagination': {'current_page': page, 'per_page': limit, 'total': total,
                           'has_next': page * limit < total}}


def get_received_invitations(user_id: int, limit: int = 20, page: int = 1) -> Dict[str, Any]:
    """Invitations reçues (en attente) : ce que l'on peut accepter ou ignorer."""
    try:
        return _list_invitations(user_id, 'received', limit, page)
    except Exception as e:
        logger.error(f"❌ Erreur get_received_invitations: {e}")
        return {'success': False, 'error': str(e), 'invitations': []}


def get_sent_invitations(user_id: int, limit: int = 20, page: int = 1) -> Dict[str, Any]:
    """Invitations envoyées (en attente) : ce que l'on peut retirer."""
    try:
        return _list_invitations(user_id, 'sent', limit, page)
    except Exception as e:
        logger.error(f"❌ Erreur get_sent_invitations: {e}")
        return {'success': False, 'error': str(e), 'invitations': []}


def withdraw_connection_request(user_id: int, connection_id: int) -> Dict[str, Any]:
    """Retire une invitation que l'on a envoyée (encore en attente)."""
    try:
        connection = UserConnection.query.get(connection_id)
        if not connection or connection.user_id != user_id:
            return {'success': False, 'error': 'Connection request not found'}
        if connection.status != 'pending':
            return {'success': False, 'error': f'Request already {connection.status}'}
        db.session.delete(connection)
        db.session.commit()
        return {'success': True}
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur withdraw_connection_request: {e}")
        return {'success': False, 'error': str(e)}


def get_network_people(user_id: int, query: str = '', filter_by: str = 'all',
                       limit: int = 20, page: int = 1) -> Dict[str, Any]:
    """
    TOUS les membres de Mindus Forge (sauf soi-même), avec la relation de chacun avec l'utilisateur.

    filter_by : all (tous) | discover (pas encore en relation) | connected (mes relations)
                | sent (invitations envoyées en attente) | following (profils que je suis)
    Les profils volontairement privés (is_public = False) et les comptes inactifs/restreints sont exclus.
    """
    try:
        limit = max(1, min(50, limit))
        page = max(1, page)

        rows = _my_connection_rows(user_id)
        connected_ids = [i for i, r in rows.items() if r.status == 'accepted']
        pending_ids = [i for i, r in rows.items() if r.status == 'pending']
        sent_ids = [i for i, r in rows.items() if r.status == 'pending' and r.user_id == user_id]

        q_obj = db.session.query(User, UserProfile) \
            .outerjoin(UserProfile, UserProfile.user_id == User.id) \
            .filter(User.is_active == True, User.id != user_id) \
            .filter(or_(User.is_restricted.is_(None), User.is_restricted == False)) \
            .filter(or_(UserProfile.id.is_(None), UserProfile.is_public.isnot(False)))

        if filter_by == 'connected':
            q_obj = q_obj.filter(User.id.in_(connected_ids or [-1]))
        elif filter_by == 'sent':
            q_obj = q_obj.filter(User.id.in_(sent_ids or [-1]))
        elif filter_by == 'following':
            from models import UserFollow
            followed_ids = [r[0] for r in db.session.query(UserFollow.followed_id).filter(
                UserFollow.follower_id == user_id).all()]
            q_obj = q_obj.filter(User.id.in_(followed_ids or [-1]))
        elif filter_by == 'discover':
            taken = connected_ids + pending_ids
            if taken:
                q_obj = q_obj.filter(~User.id.in_(taken))

        text = (query or '').strip()[:80]
        if text:
            # '!' sert de caractère d'échappement pour que % et _ saisis soient cherchés tels quels
            like = '%' + text.replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'
            q_obj = q_obj.filter(or_(
                User.name.ilike(like, escape='!'), User.username.ilike(like, escape='!'),
                User.company.ilike(like, escape='!'), User.location.ilike(like, escape='!'),
                User.bio.ilike(like, escape='!'), UserProfile.headline.ilike(like, escape='!')))

        total = q_obj.count()
        pairs = q_obj.order_by(
            desc(func.coalesce(UserProfile.connections_count, 0)),
            desc(func.coalesce(User.last_login, User.created_at)), desc(User.id)
        ).offset((page - 1) * limit).limit(limit).all()

        ids = [u.id for u, _ in pairs]
        followers = _followers_map(ids)
        from models import UserFollow
        following = set(r[0] for r in db.session.query(UserFollow.followed_id).filter(
            UserFollow.follower_id == user_id, UserFollow.followed_id.in_(ids)).all()) if ids else set()

        people = []
        for u, profile in pairs:
            card = _member_card(u, profile, followers.get(u.id, 0))
            card.update(_relation_of(user_id, u.id, rows))
            card['is_following'] = u.id in following
            people.append(card)

        total_pages = (total + limit - 1) // limit if total > 0 else 1
        return {'success': True, 'people': people,
                'pagination': {'current_page': page, 'per_page': limit, 'total': total,
                               'total_pages': total_pages, 'has_next': page < total_pages}}
    except Exception as e:
        logger.error(f"❌ Erreur get_network_people: {e}")
        return {'success': False, 'error': str(e), 'people': []}


# ============================================================
# RECHERCHE DE PROFILS (style LinkedIn) : résultats + suggestions de saisie
# ============================================================

def _like_pattern(text: str) -> str:
    """Motif LIKE « contient » ; '!' est le caractère d'échappement (voir escape='!')."""
    return '%' + text.replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'


def _prefix_pattern(text: str) -> str:
    return text.replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'


def _visible_members_query(user_id: int):
    """Membres que l'on a le droit de voir : actifs, non restreints, profil non privé, hors soi-même."""
    return db.session.query(User, UserProfile) \
        .outerjoin(UserProfile, UserProfile.user_id == User.id) \
        .filter(User.is_active == True, User.id != user_id) \
        .filter(or_(User.is_restricted.is_(None), User.is_restricted == False)) \
        .filter(or_(UserProfile.id.is_(None), UserProfile.is_public.isnot(False)))


def _word_clause(word: str):
    """Un mot doit se trouver dans le nom, l'identifiant, le titre, l'entreprise, le lieu, la bio ou une compétence."""
    from sqlalchemy import select
    like = _like_pattern(word)
    skill_users = select(UserSkill.user_id).where(UserSkill.skill_name.ilike(like, escape='!'))
    return or_(
        User.name.ilike(like, escape='!'), User.username.ilike(like, escape='!'),
        User.company.ilike(like, escape='!'), User.location.ilike(like, escape='!'),
        User.bio.ilike(like, escape='!'), UserProfile.headline.ilike(like, escape='!'),
        User.id.in_(skill_users))


def _mutual_counts(ids: List[int], my_connected: set) -> Dict[int, int]:
    """Nombre de relations en commun entre l'utilisateur et chaque membre de la page."""
    if not ids or not my_connected:
        return {}
    ids_set, mine = set(ids), list(my_connected)
    rows = UserConnection.query.filter(
        UserConnection.status == 'accepted',
        or_(and_(UserConnection.user_id.in_(ids), UserConnection.connected_user_id.in_(mine)),
            and_(UserConnection.connected_user_id.in_(ids), UserConnection.user_id.in_(mine)))
    ).all()
    counts: Dict[int, int] = {}
    for r in rows:
        if r.user_id in ids_set and r.connected_user_id in my_connected:
            counts[r.user_id] = counts.get(r.user_id, 0) + 1
        if r.connected_user_id in ids_set and r.user_id in my_connected:
            counts[r.connected_user_id] = counts.get(r.connected_user_id, 0) + 1
    return counts


def search_members(user_id: int, query: str = '', location: str = '', company: str = '', skill: str = '',
                   relation: str = 'all', open_to_work: bool = False, online_only: bool = False,
                   sort: str = 'relevant', limit: int = 15, page: int = 1) -> Dict[str, Any]:
    """
    Recherche de membres style LinkedIn.

    query    : plusieurs mots possibles, TOUS doivent correspondre (nom, titre, entreprise, lieu, bio, compétence)
    location / company / skill : filtres texte (contient)
    relation : all | connected (mes relations) | not_connected (pas encore en relation)
    sort     : relevant | connections | active | newest
    Sans aucun critère : parcourt tous les membres visibles (les plus connectés d'abord).
    """
    try:
        limit = max(1, min(30, limit))
        page = max(1, page)
        rows = _my_connection_rows(user_id)
        connected_ids = {i for i, r in rows.items() if r.status == 'accepted'}

        q_obj = _visible_members_query(user_id)

        words = [w for w in (query or '').strip()[:80].split() if w][:5]
        for w in words:
            q_obj = q_obj.filter(_word_clause(w))

        location = (location or '').strip()[:80]
        company = (company or '').strip()[:80]
        skill = (skill or '').strip()[:60]
        if location:
            q_obj = q_obj.filter(User.location.ilike(_like_pattern(location), escape='!'))
        if company:
            q_obj = q_obj.filter(User.company.ilike(_like_pattern(company), escape='!'))
        if skill:
            from sqlalchemy import select
            q_obj = q_obj.filter(User.id.in_(
                select(UserSkill.user_id).where(UserSkill.skill_name.ilike(_like_pattern(skill), escape='!'))))
        if relation == 'connected':
            q_obj = q_obj.filter(User.id.in_(list(connected_ids) or [-1]))
        elif relation == 'not_connected' and connected_ids:
            q_obj = q_obj.filter(~User.id.in_(list(connected_ids)))
        if open_to_work:
            q_obj = q_obj.filter(UserProfile.open_to_work.is_(True))
        if online_only:
            q_obj = q_obj.filter(User.last_login > (datetime.utcnow() - timedelta(minutes=5)))

        activity = func.coalesce(User.last_login, User.created_at)
        popularity = func.coalesce(UserProfile.connections_count, 0)
        if sort == 'connections':
            order = [desc(popularity), desc(activity), desc(User.id)]
        elif sort == 'active':
            order = [desc(activity), desc(User.id)]
        elif sort == 'newest':
            order = [desc(User.created_at), desc(User.id)]
        else:
            from sqlalchemy import case
            if words:
                first = words[0]
                score = case(
                    (User.name.ilike(_prefix_pattern(first), escape='!'), 40),
                    (User.name.ilike(_like_pattern(first), escape='!'), 30),
                    (UserProfile.headline.ilike(_like_pattern(first), escape='!'), 20),
                    (User.company.ilike(_like_pattern(first), escape='!'), 15),
                    else_=0)
                order = [desc(score), desc(popularity), desc(activity), desc(User.id)]
            else:
                order = [desc(popularity), desc(activity), desc(User.id)]

        total = q_obj.count()
        pairs = q_obj.order_by(*order).offset((page - 1) * limit).limit(limit).all()

        ids = [u.id for u, _ in pairs]
        followers = _followers_map(ids)
        from models import UserFollow
        following = set(r[0] for r in db.session.query(UserFollow.followed_id).filter(
            UserFollow.follower_id == user_id, UserFollow.followed_id.in_(ids)).all()) if ids else set()
        mutual = _mutual_counts(ids, connected_ids)
        skills_by_user: Dict[int, List[str]] = {}
        if ids:
            for sk in UserSkill.query.filter(UserSkill.user_id.in_(ids)).order_by(UserSkill.id).all():
                bucket = skills_by_user.setdefault(sk.user_id, [])
                if len(bucket) < 4:
                    bucket.append(sk.skill_name)

        results = []
        for u, profile in pairs:
            card = _member_card(u, profile, followers.get(u.id, 0))
            card.update(_relation_of(user_id, u.id, rows))
            card['is_following'] = u.id in following
            card['mutual_connections'] = mutual.get(u.id, 0)
            card['skills'] = skills_by_user.get(u.id, [])
            card['open_to_work'] = bool(profile.open_to_work) if profile is not None else False
            card['hiring'] = bool(profile.hiring) if profile is not None else False
            results.append(card)

        total_pages = (total + limit - 1) // limit if total > 0 else 1
        return {'success': True, 'results': results,
                'pagination': {'current_page': page, 'per_page': limit, 'total': total,
                               'total_pages': total_pages, 'has_next': page < total_pages}}
    except Exception as e:
        logger.error(f"❌ Erreur search_members: {e}")
        return {'success': False, 'error': str(e), 'results': []}


def get_search_suggestions(user_id: int, query: str = '') -> Dict[str, Any]:
    """
    Suggestions de saisie : expressions (compétences, entreprises, lieux) + membres correspondants.
    Sans texte : les recherches tendance (compétences les plus répandues).
    """
    try:
        text = (query or '').strip()[:80]
        queries: List[Dict[str, str]] = []
        seen = set()

        def add(value, kind):
            value = (value or '').strip()
            if value and value.lower() not in seen and len(queries) < 6:
                seen.add(value.lower())
                queries.append({'text': value, 'kind': kind})

        skill_count = func.count(UserSkill.id).label('n')
        user_count = func.count(User.id).label('n')

        if not text:
            rows = db.session.query(UserSkill.skill_name, skill_count) \
                .group_by(UserSkill.skill_name).order_by(desc(skill_count)).limit(6).all()
            for name, _n in rows:
                add(name, 'skill')
            return {'success': True, 'queries': queries, 'people': []}

        prefix, contains = _prefix_pattern(text), _like_pattern(text)
        for pattern in (prefix, contains):
            rows = db.session.query(UserSkill.skill_name, skill_count) \
                .filter(UserSkill.skill_name.ilike(pattern, escape='!')) \
                .group_by(UserSkill.skill_name).order_by(desc(skill_count)).limit(4).all()
            for name, _n in rows:
                add(name, 'skill')
            rows = db.session.query(User.company, user_count) \
                .filter(User.is_active == True, User.company.isnot(None), User.company != '',
                        User.company.ilike(pattern, escape='!')) \
                .group_by(User.company).order_by(desc(user_count)).limit(3).all()
            for name, _n in rows:
                add(name, 'company')
            rows = db.session.query(User.location, user_count) \
                .filter(User.is_active == True, User.location.isnot(None), User.location != '',
                        User.location.ilike(pattern, escape='!')) \
                .group_by(User.location).order_by(desc(user_count)).limit(2).all()
            for name, _n in rows:
                add(name, 'location')

        from sqlalchemy import case
        words = [w for w in text.split() if w][:5]
        pq = _visible_members_query(user_id)
        for w in words:
            pq = pq.filter(_word_clause(w))
        rank = case((User.name.ilike(prefix, escape='!'), 2),
                    (User.name.ilike(contains, escape='!'), 1), else_=0)
        pairs = pq.order_by(desc(rank), desc(func.coalesce(UserProfile.connections_count, 0)), desc(User.id)).limit(4).all()
        rows_rel = _my_connection_rows(user_id) if pairs else {}
        people = []
        for u, profile in pairs:
            card = _member_card(u, profile, 0)
            card.update(_relation_of(user_id, u.id, rows_rel))
            people.append({k: card[k] for k in ('id', 'name', 'headline', 'company', 'location', 'avatar_url', 'relation')})
        return {'success': True, 'queries': queries, 'people': people}
    except Exception as e:
        logger.error(f"❌ Erreur get_search_suggestions: {e}")
        return {'success': False, 'error': str(e), 'queries': [], 'people': []}

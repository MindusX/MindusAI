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
"""

import logging
from datetime import datetime
from typing import List, Dict, Optional, Any, Tuple
from sqlalchemy import or_, and_, func, desc, asc, text

from models import db, User, Subscription, ForgeTask, Notification

logger = logging.getLogger(__name__)


# ============================================================
# MODÈLES DE PROFIL (à ajouter dans models.py)
# Ces classes sont définies ici pour référence mais doivent être
# déplacées dans models.py pour fonctionner avec SQLAlchemy.
# ============================================================

class UserProfile(db.Model):
    """Extension du profil utilisateur avec champs publics."""
    __tablename__ = 'user_profiles'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, unique=True)
    
    # Photo de couverture
    cover_image_url = db.Column(db.Text, nullable=True)
    
    # Titre professionnel (headline)
    headline = db.Column(db.String(255), nullable=True)
    
    # Visibilité du profil
    is_public = db.Column(db.Boolean, default=True)
    
    # Statistiques dénormalisées pour performance
    connections_count = db.Column(db.Integer, default=0)
    
    # Dernière activité
    last_active_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relations
    user = db.relationship('User', backref=db.backref('profile', uselist=False, cascade='all, delete-orphan'))
    
    def to_dict(self, current_user_id: int = None):
        """Convertit le profil en dictionnaire pour l'API."""
        return {
            'id': self.id,
            'user_id': self.user_id,
            'cover_image_url': self.cover_image_url,
            'headline': self.headline,
            'is_public': self.is_public,
            'connections_count': self.connections_count,
            'last_active_at': self.last_active_at.isoformat() if self.last_active_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<UserProfile user_id={self.user_id}>'


class UserSkill(db.Model):
    """Compétences d'un utilisateur."""
    __tablename__ = 'user_skills'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    
    skill_name = db.Column(db.String(100), nullable=False)
    endorsements_count = db.Column(db.Integer, default=0)
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relations
    user = db.relationship('User', backref=db.backref('skills', lazy='dynamic', cascade='all, delete-orphan'))
    
    __table_args__ = (
        db.UniqueConstraint('user_id', 'skill_name', name='unique_user_skill'),
        db.Index('idx_skills_name', 'skill_name'),
        db.Index('idx_skills_user', 'user_id'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'skill_name': self.skill_name,
            'endorsements_count': self.endorsements_count,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }
    
    def __repr__(self):
        return f'<UserSkill {self.skill_name} (user {self.user_id})>'


class UserExperience(db.Model):
    """Expériences professionnelles d'un utilisateur."""
    __tablename__ = 'user_experiences'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    
    company = db.Column(db.String(255), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    company_logo_url = db.Column(db.Text, nullable=True)
    
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=True)  # NULL = actuel
    
    description = db.Column(db.Text, nullable=True)
    is_current = db.Column(db.Boolean, default=False)
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relations
    user = db.relationship('User', backref=db.backref('experiences', lazy='dynamic', cascade='all, delete-orphan'))
    
    __table_args__ = (
        db.Index('idx_experiences_user', 'user_id'),
        db.Index('idx_experiences_company', 'company'),
        db.Index('idx_experiences_start_date', 'start_date'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'company': self.company,
            'title': self.title,
            'company_logo_url': self.company_logo_url,
            'start_date': self.start_date.isoformat() if self.start_date else None,
            'end_date': self.end_date.isoformat() if self.end_date else None,
            'description': self.description,
            'is_current': self.is_current,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<UserExperience {self.title} at {self.company} (user {self.user_id})>'


class UserEducation(db.Model):
    """Formations d'un utilisateur."""
    __tablename__ = 'user_educations'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    
    school = db.Column(db.String(255), nullable=False)
    degree = db.Column(db.String(255), nullable=True)
    field_of_study = db.Column(db.String(255), nullable=True)
    
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=True)  # NULL = actuel
    
    description = db.Column(db.Text, nullable=True)
    is_current = db.Column(db.Boolean, default=False)
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relations
    user = db.relationship('User', backref=db.backref('educations', lazy='dynamic', cascade='all, delete-orphan'))
    
    __table_args__ = (
        db.Index('idx_educations_user', 'user_id'),
        db.Index('idx_educations_school', 'school'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'school': self.school,
            'degree': self.degree,
            'field_of_study': self.field_of_study,
            'start_date': self.start_date.isoformat() if self.start_date else None,
            'end_date': self.end_date.isoformat() if self.end_date else None,
            'description': self.description,
            'is_current': self.is_current,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<UserEducation {self.degree} at {self.school} (user {self.user_id})>'


class UserRecommendation(db.Model):
    """Recommandations entre utilisateurs."""
    __tablename__ = 'user_recommendations'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    from_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    to_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    
    content = db.Column(db.Text, nullable=False)
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relations
    from_user = db.relationship('User', foreign_keys=[from_user_id], backref='recommendations_given')
    to_user = db.relationship('User', foreign_keys=[to_user_id], backref=db.backref('recommendations_received', lazy='dynamic', cascade='all, delete-orphan'))
    
    __table_args__ = (
        db.Index('idx_recommendations_from_user', 'from_user_id'),
        db.Index('idx_recommendations_to_user', 'to_user_id'),
        db.Index('idx_recommendations_created', 'created_at'),
        {'extend_existing': True}
    )
    
    def to_dict(self, current_user_id: int = None):
        """Convertit en dictionnaire pour l'API."""
        from_user = User.query.get(self.from_user_id)
        to_user = User.query.get(self.to_user_id)
        
        return {
            'id': self.id,
            'from_user': {
                'id': from_user.id if from_user else None,
                'name': from_user.name if from_user else 'Unknown User',
                'username': from_user.username if from_user else 'unknown',
                'avatar_url': from_user.avatar_url if from_user else None
            } if from_user else None,
            'to_user': {
                'id': to_user.id if to_user else None,
                'name': to_user.name if to_user else 'Unknown User',
                'username': to_user.username if to_user else 'unknown',
                'avatar_url': to_user.avatar_url if to_user else None
            } if to_user else None,
            'content': self.content,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'is_from_current_user': self.from_user_id == current_user_id if current_user_id else False
        }
    
    def __repr__(self):
        return f'<UserRecommendation {self.from_user_id} -> {self.to_user_id}>'


class UserConnection(db.Model):
    """Connexions (réseau) entre utilisateurs."""
    __tablename__ = 'user_connections'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    connected_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    
    # Statut: pending, accepted, blocked
    status = db.Column(db.String(50), default='pending')
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    accepted_at = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relations
    user = db.relationship('User', foreign_keys=[user_id], backref='connections_sent')
    connected_user = db.relationship('User', foreign_keys=[connected_user_id], backref='connections_received')
    
    __table_args__ = (
        db.UniqueConstraint('user_id', 'connected_user_id', name='unique_connection'),
        db.Index('idx_connections_user', 'user_id'),
        db.Index('idx_connections_connected', 'connected_user_id'),
        db.Index('idx_connections_status', 'status'),
        {'extend_existing': True}
    )
    
    def to_dict(self, current_user_id: int = None):
        """Convertit en dictionnaire pour l'API."""
        other_user = User.query.get(self.connected_user_id) if current_user_id == self.user_id else User.query.get(self.user_id)
        
        return {
            'id': self.id,
            'user_id': self.user_id,
            'connected_user_id': self.connected_user_id,
            'status': self.status,
            'other_user': {
                'id': other_user.id if other_user else None,
                'name': other_user.name if other_user else 'Unknown User',
                'username': other_user.username if other_user else 'unknown',
                'avatar_url': other_user.avatar_url if other_user else None
            } if other_user else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'accepted_at': self.accepted_at.isoformat() if self.accepted_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'is_connected_to_current': self.connected_user_id == current_user_id if current_user_id else False
        }
    
    def __repr__(self):
        return f'<UserConnection {self.user_id} <-> {self.connected_user_id} ({self.status})>'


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
            })
        else:
            result.update({
                'cover_image_url': None,
                'headline': user.bio[:100] if user.bio else None,
                'is_public': True,
                'connections_count': 0,
                'last_active_at': user.last_login.isoformat() if user.last_login else None,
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
    
    Args:
        user_id: ID de l'utilisateur
        data: Dictionnaire des champs à mettre à jour
    
    Returns:
        Dictionnaire avec le résultat de l'opération
    """
    try:
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'User not found'}
        
        # Mettre à jour les champs de base de User
        user_fields = ['name', 'bio', 'location', 'company', 'website', 'phone']
        for field in user_fields:
            if field in data:
                setattr(user, field, data[field])
        
        # Mettre à jour ou créer le profil
        profile = UserProfile.query.filter_by(user_id=user_id).first()
        if not profile:
            profile = UserProfile(user_id=user_id)
            db.session.add(profile)
        
        profile_fields = ['cover_image_url', 'headline', 'is_public']
        for field in profile_fields:
            if field in data:
                setattr(profile, field, data[field])
        
        profile.updated_at = datetime.utcnow()
        
        db.session.commit()
        logger.info(f"✅ Profil mis à jour pour user {user_id}")
        
        # Récupérer le profil mis à jour
        updated_profile = get_public_profile(user_id, user_id)
        return {'success': True, 'profile': updated_profile}
        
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
            is_current=is_current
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
        
        updatable_fields = ['company', 'title', 'company_logo_url', 'description', 'is_current']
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
        
        new_connection = UserConnection(
            user_id=from_user_id,
            connected_user_id=to_user_id,
            status='pending'
        )
        
        db.session.add(new_connection)
        db.session.commit()
        
        # Incrémenter le compteur de connexions en attente (optionnel)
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
                link='/messages',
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
                link='/messages',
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
        
        connection.status = 'blocked'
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
                    'platform': other_user.platform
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
            # Sous-requête pour compter les compétences correspondantes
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
            elif plan_type.startswith('vip_'):
                query_obj = query_obj.filter(Subscription.plan_type == plan_type)
            else:
                query_obj = query_obj.filter(Subscription.plan_type == plan_type)
        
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
                'platform': user.platform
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
                'plan_type': plan_type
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
                'pending_requests': pending_received,
                'profile_completed': profile is not None and profile.headline is not None,
                'has_cover_image': profile and profile.cover_image_url is not None,
                'is_public': profile.is_public if profile else True
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_profile_stats: {e}")
        return {'success': False, 'error': str(e)}

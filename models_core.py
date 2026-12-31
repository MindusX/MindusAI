"""
models_core.py - Modèles de base (User, ApiKey, ContactMessage, Notification,
ChatSession, ChatMessage, ForgeTask, Subscription, AuthorizedAdmin, VipCode, License,
CreditPack)
"""

import logging
import os
from flask_sqlalchemy import SQLAlchemy
from encrypted_types import EncryptedText
from datetime import datetime
import uuid

logger = logging.getLogger(__name__)

# ============================================================
# INITIALISATION UNIQUE DE SQLALCHEMY
# ============================================================
db = SQLAlchemy()


class User(db.Model):
    """Modèle utilisateur - Table principale des comptes"""
    __tablename__ = 'users'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), default='')
    custom_email = db.Column(db.String(255), default='')
    email_configured = db.Column(db.Boolean, default=False)
    name = db.Column(db.String(255), default='')
    username = db.Column(db.String(255), default='')
    platform = db.Column(db.String(50), default='')
    platform_id = db.Column(db.String(255), default='')
    avatar_url = db.Column(db.Text, default='')
    profile_url = db.Column(db.Text, default='')
    access_token = db.Column(EncryptedText, default='')     # chiffré en base
    refresh_token = db.Column(EncryptedText, default='')    # chiffré en base
    is_active = db.Column(db.Boolean, default=True)
    is_restricted = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_login = db.Column(db.DateTime, default=datetime.utcnow)
    bio = db.Column(db.Text, default='')
    website = db.Column(db.String(255), default='')
    company = db.Column(db.String(255), default='')
    location = db.Column(db.String(255), default='')
    phone = db.Column(db.String(50), default='')
    email_notifications = db.Column(db.Boolean, default=True)
    push_notifications = db.Column(db.Boolean, default=True)
    default_model = db.Column(db.String(100), default='openrouter/free')
    theme = db.Column(db.String(50), default='light')
    language = db.Column(db.String(10), default='en')
    code_editor_theme = db.Column(db.String(50), default='vs-dark')
    auto_save = db.Column(db.Boolean, default=True)
    max_tokens = db.Column(db.Integer, default=4096)
    temperature = db.Column(db.Float, default=0.7)
    preferred_generation_level = db.Column(db.String(20), default='fast')
    avatar_data = db.Column(db.LargeBinary, nullable=True)
    avatar_mime_type = db.Column(db.String(50), nullable=True)

    # Inscription / connexion par e-mail + mot de passe (platform = 'email'). Jamais le mot de passe lui-même : seulement son empreinte.
    password_hash = db.Column(db.String(255), nullable=True)
    first_name = db.Column(db.String(100), nullable=True)
    last_name = db.Column(db.String(100), nullable=True)
    email_verified = db.Column(db.Boolean, nullable=False, default=True)   # comptes OAuth : sans objet ; comptes e-mail : False tant que le lien n'est pas cliqué
    failed_login_count = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime, nullable=True)

    # Colonnes admin
    is_admin = db.Column(db.Boolean, default=False)
    admin_password_hash = db.Column(db.String(255), nullable=True)
    admin_has_set_password = db.Column(db.Boolean, default=False)
    admin_session_created_at = db.Column(db.DateTime, nullable=True)
    
    # ============================================================
    # RELATIONS - AVEC foreign_keys EXPLICITES POUR ÉVITER LES CONFLITS
    # ============================================================
    api_keys = db.relationship('ApiKey', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    chat_sessions = db.relationship('ChatSession', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    forge_tasks = db.relationship('ForgeTask', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    subscription = db.relationship('Subscription', backref='user', uselist=False, cascade='all, delete-orphan')
    credit_packs = db.relationship('CreditPack', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    shared_repositories = db.relationship('SharedRepository', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    personal_tokens = db.relationship('UserPersonalToken', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    contact_messages = db.relationship('ContactMessage', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    generation_tasks = db.relationship('GenerationTask', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    licenses = db.relationship('License', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    
    # Messagerie directe
    direct_conversations_as_p1 = db.relationship(
        'DirectConversation',
        foreign_keys='DirectConversation.participant1_id',
        backref='participant1',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    direct_conversations_as_p2 = db.relationship(
        'DirectConversation',
        foreign_keys='DirectConversation.participant2_id',
        backref='participant2',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    sent_direct_messages = db.relationship(
        'DirectMessage',
        foreign_keys='DirectMessage.sender_id',
        backref='sender',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    
    # Appels
    calls_as_caller = db.relationship(
        'CallSession',
        foreign_keys='CallSession.caller_id',
        backref='caller',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    calls_as_callee = db.relationship(
        'CallSession',
        foreign_keys='CallSession.callee_id',
        backref='callee',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    
    # ============================================================
    # ✅ CORRECTION CRITIQUE : OFFRES D'EMPLOI
    # ============================================================
    # JobOffer a DEUX foreign keys vers users.id :
    #   - user_id (créateur de l'offre)
    #   - validated_by (admin qui a validé)
    # Il faut donc spécifier foreign_keys explicitement !
    # ============================================================
    job_offers = db.relationship(
        'JobOffer',
        foreign_keys='JobOffer.user_id',  # ✅ CRUCIAL : spécifier la FK à utiliser
        backref='creator',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    job_applications = db.relationship(
        'JobApplication',
        backref='candidate',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    
    # Profil
    skills = db.relationship('UserSkill', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    experiences = db.relationship('UserExperience', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    educations = db.relationship('UserEducation', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    recommendations_given = db.relationship(
        'UserRecommendation',
        foreign_keys='UserRecommendation.from_user_id',
        backref='from_user',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    recommendations_received = db.relationship(
        'UserRecommendation',
        foreign_keys='UserRecommendation.to_user_id',
        backref='to_user',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    connections = db.relationship(
        'UserConnection',
        foreign_keys='UserConnection.user_id',
        backref='user',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    connected_to = db.relationship(
        'UserConnection',
        foreign_keys='UserConnection.connected_user_id',
        backref='connected_user',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    
    def to_dict(self):
        return {
            'id': self.id, 'Email': self.email, 'Custom_Email': self.custom_email,
            'Email_Configured': self.email_configured, 'Nom': self.name, 'Pseudo': self.username,
            'Plateforme': self.platform, 'ID_Plateforme': self.platform_id, 'Avatar_URL': self.avatar_url,
            'Avatar_Data': bool(self.avatar_data), 'Profil_URL': self.profile_url,
            'Est_Actif': self.is_active, 'Est_Restricted': self.is_restricted,
            'Bio': self.bio, 'Website': self.website, 'Company': self.company,
            'Location': self.location, 'Phone': self.phone,
            'Email_Notifications': self.email_notifications, 'Push_Notifications': self.push_notifications,
            'Default_Model': self.default_model, 'Theme': self.theme, 'Language': self.language,
            'Code_Editor_Theme': self.code_editor_theme, 'Auto_Save': self.auto_save,
            'Max_Tokens': self.max_tokens, 'Temperature': self.temperature,
            'preferred_generation_level': self.preferred_generation_level,
            'is_admin': self.is_admin, 'admin_has_set_password': self.admin_has_set_password,
            'Date_Creation': self.created_at.isoformat() if self.created_at else None,
            'Derniere_Connexion': self.last_login.isoformat() if self.last_login else None
        }
    
    def __repr__(self):
        return f'<User {self.id}: {self.username or self.email}>'


class ApiKey(db.Model):
    """Modèle des clés API pour l'authentification externe"""
    __tablename__ = 'api_keys'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    hashed_key = db.Column(db.String(255), nullable=False, unique=True)
    scopes = db.Column(db.String(255), default='read')
    status = db.Column(db.String(50), default='active')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_used = db.Column(db.DateTime, nullable=True)
    
    def to_dict(self):
        return {
            'id': self.id, 'user_id': self.user_id, 'Nom': self.name,
            'Hashed_Key': self.hashed_key, 'Scopes': self.scopes, 'Statut': self.status,
            'Date_Creation': self.created_at.isoformat() if self.created_at else None,
            'Dernier_Acces': self.last_used.isoformat() if self.last_used else None
        }
    
    def __repr__(self):
        return f'<ApiKey {self.id}: {self.name} (user {self.user_id})>'


class ContactMessage(db.Model):
    """Table des messages de contact des utilisateurs."""
    __tablename__ = 'contact_messages'
    __table_args__ = (
        db.Index('idx_contact_email', 'email'),
        db.Index('idx_contact_status', 'status'),
        db.Index('idx_contact_created', 'created_at'),
        db.Index('idx_contact_user', 'user_id'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    email = db.Column(db.String(255), nullable=False)
    subject = db.Column(db.String(255), nullable=False)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(50), default='unread')
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    ip_address = db.Column(db.String(45), nullable=True)
    user_agent = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    read_at = db.Column(db.DateTime, nullable=True)
    replied_at = db.Column(db.DateTime, nullable=True)
    admin_notes = db.Column(db.Text, nullable=True)
    
    def to_dict(self):
        return {
            'id': self.id, 'name': self.name, 'email': self.email,
            'subject': self.subject, 'message': self.message, 'status': self.status,
            'user_id': self.user_id, 'ip_address': self.ip_address,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'read_at': self.read_at.isoformat() if self.read_at else None,
            'replied_at': self.replied_at.isoformat() if self.replied_at else None,
            'admin_notes': self.admin_notes,
            'is_read': self.status != 'unread', 'is_replied': self.status == 'replied'
        }
    
    def mark_as_read(self):
        if self.status == 'unread':
            self.status = 'read'
            self.read_at = datetime.utcnow()
    
    def mark_as_replied(self):
        self.status = 'replied'
        self.replied_at = datetime.utcnow()
    
    def archive(self):
        self.status = 'archived'
    
    def mark_as_spam(self):
        self.status = 'spam'
    
    def __repr__(self):
        return f'<ContactMessage {self.id}: {self.name} - {self.subject[:30]}>'


class Notification(db.Model):
    """Table des notifications utilisateur."""
    __tablename__ = 'notifications'
    __table_args__ = (
        db.Index('idx_notif_user', 'user_id'),
        db.Index('idx_notif_user_read', 'user_id', 'is_read'),
        db.Index('idx_notif_created', 'created_at'),
        db.Index('idx_notif_type', 'type'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    type = db.Column(db.String(50), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    message = db.Column(db.Text, nullable=False)
    link = db.Column(db.String(500), nullable=True)
    extra_data = db.Column(db.JSON, nullable=True, default={})
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    read_at = db.Column(db.DateTime, nullable=True)
    
    user = db.relationship('User', backref=db.backref('user_notifications', lazy='dynamic', cascade='all, delete-orphan'))
    
    def to_dict(self):
        return {
            'id': self.id, 'user_id': self.user_id, 'type': self.type,
            'title': self.title, 'message': self.message, 'link': self.link,
            'extra_data': self.extra_data, 'is_read': self.is_read,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'read_at': self.read_at.isoformat() if self.read_at else None,
            'time_ago': self._get_time_ago()
        }
    
    def _get_time_ago(self):
        if not self.created_at:
            return 'Récemment'
        now = datetime.utcnow()
        diff = now - self.created_at
        if diff.days > 30:
            return f'il y a {diff.days // 30} mois'
        elif diff.days > 0:
            return f'il y a {diff.days} jour{"s" if diff.days > 1 else ""}'
        elif diff.seconds > 3600:
            h = diff.seconds // 3600
            return f'il y a {h} heure{"s" if h > 1 else ""}'
        elif diff.seconds > 60:
            m = diff.seconds // 60
            return f'il y a {m} minute{"s" if m > 1 else ""}'
        return 'à l\'instant'
    
    def mark_as_read(self):
        if not self.is_read:
            self.is_read = True
            self.read_at = datetime.utcnow()
    
    def __repr__(self):
        return f'<Notification {self.id}: {self.type} - {self.title[:30]}>'


class ChatSession(db.Model):
    """Modèle des sessions de chat."""
    __tablename__ = 'chat_sessions'
    __table_args__ = (
        db.Index('idx_chat_session_user', 'user_id'),
        db.Index('idx_chat_session_active', 'is_active'),
        db.Index('idx_chat_session_updated', 'updated_at'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    session_uuid = db.Column(db.String(36), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    title = db.Column(db.String(255), default='Nouvelle discussion')
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def to_dict(self):
        return {
            'id': self.id, 'session_uuid': self.session_uuid, 'user_id': self.user_id,
            'title': self.title, 'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<ChatSession {self.id}: {self.title} (user {self.user_id})>'


class ChatMessage(db.Model):
    """Modèle des messages de chat."""
    __tablename__ = 'chat_messages'
    __table_args__ = (
        db.Index('idx_chat_user_conv', 'user_id', 'conversation_id'),
        db.Index('idx_chat_timestamp', 'timestamp'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    conversation_id = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(50), nullable=False)
    content = db.Column(db.Text, default='')
    files_data = db.Column(db.Text, default='')
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    
    @property
    def created_at(self):
        return self.timestamp
    
    @created_at.setter
    def created_at(self, value):
        self.timestamp = value
    
    def to_dict(self):
        return {
            'id': self.id, 'user_id': self.user_id, 'conversation_id': self.conversation_id,
            'role': self.role, 'content': self.content, 'files_data': self.files_data,
            'timestamp': self.timestamp.isoformat() if self.timestamp else None
        }
    
    def __repr__(self):
        return f'<ChatMessage {self.id}: {self.role} in {self.conversation_id}>'


class ForgeTask(db.Model):
    """Modèle pour le suivi des tâches de génération asynchrones."""
    __tablename__ = 'forge_tasks'
    __table_args__ = (
        db.Index('idx_forge_task_user', 'user_id'),
        db.Index('idx_forge_task_status', 'status'),
        db.Index('idx_forge_task_created', 'created_at'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    task_uuid = db.Column(db.String(36), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    project_name = db.Column(db.String(255), nullable=True)
    description = db.Column(db.Text, nullable=True)
    platform = db.Column(db.String(50), nullable=False)
    repository_name = db.Column(db.String(255), nullable=False)
    repository_url = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(50), default='pending')
    error_message = db.Column(db.Text, nullable=True)
    files_count = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    completed_at = db.Column(db.DateTime, nullable=True)
    
    def to_dict(self):
        return {
            'id': self.id, 'task_uuid': self.task_uuid, 'user_id': self.user_id,
            'project_name': self.project_name, 'description': self.description,
            'platform': self.platform, 'repository_name': self.repository_name,
            'repository_url': self.repository_url, 'status': self.status,
            'error_message': self.error_message, 'files_count': self.files_count,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'completed_at': self.completed_at.isoformat() if self.completed_at else None
        }
    
    def __repr__(self):
        return f'<ForgeTask {self.id}: {self.status} - {self.project_name or self.repository_name}>'


# ============================================================
# 🆕🆕🆕 SUBSCRIPTION - AVEC COMPTEURS AI SITE + CV ANALYSIS
# ============================================================
class Subscription(db.Model):
    """
    Modèle des abonnements Stripe.
    🆕 AJOUT : 13 nouveaux champs pour les quotas AI Site Generator + CV Analysis.
    
    IMPORTANT : Les forge_credits existants sont PRÉSERVÉS.
    Les nouveaux compteurs sont INDÉPENDANTS pour éviter les régressions.
    """
    __tablename__ = 'subscriptions'
    __table_args__ = (
        db.Index('idx_subscription_user', 'user_id'),
        db.Index('idx_subscription_stripe_customer', 'stripe_customer_id'),
        db.Index('idx_subscription_stripe_subscription', 'stripe_subscription_id'),
        db.Index('idx_subscription_plan_type', 'plan_type'),
        db.Index('idx_subscription_plan_status', 'plan_status'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, unique=True)
    stripe_customer_id = db.Column(db.String(255), nullable=True)
    stripe_subscription_id = db.Column(db.String(255), nullable=True)
    plan_type = db.Column(db.String(50), nullable=False, default='free_tier')
    plan_status = db.Column(db.String(50), nullable=False, default='active')
    forge_credits = db.Column(db.Integer, nullable=False, default=1)
    api_calls_count = db.Column(db.Integer, nullable=False, default=0)
    current_period_start = db.Column(db.DateTime, nullable=True)
    current_period_end = db.Column(db.DateTime, nullable=True)
    canceled_at = db.Column(db.DateTime, nullable=True)
    vip_activated_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # ============================================================
    # 🆕🆕🆕 NOUVEAUX CHAMPS : AI SITE GENERATOR QUOTAS
    # ============================================================
    ai_site_generations_monthly = db.Column(db.Integer, nullable=False, default=0)
    ai_site_generations_used = db.Column(db.Integer, nullable=False, default=0)
    ai_site_generations_reset_at = db.Column(db.DateTime, nullable=True)
    ai_site_generations_lifetime = db.Column(db.Integer, nullable=False, default=0)
    ai_site_generations_bonus = db.Column(db.Integer, nullable=False, default=0)
    
    # ============================================================
    # 🆕🆕🆕 NOUVEAUX CHAMPS : CV ANALYSIS QUOTAS
    # ============================================================
    cv_analysis_monthly = db.Column(db.Integer, nullable=False, default=0)
    cv_analysis_used = db.Column(db.Integer, nullable=False, default=0)
    cv_analysis_reset_at = db.Column(db.DateTime, nullable=True)
    cv_analysis_lifetime = db.Column(db.Integer, nullable=False, default=0)
    cv_analysis_bonus = db.Column(db.Integer, nullable=False, default=0)
    
    # ============================================================
    # 🆕🆕🆕 NOUVEAUX CHAMPS : OPTIONS DÉBLOQUÉES
    # ============================================================
    remove_watermark = db.Column(db.Boolean, nullable=False, default=False)
    custom_domain_allowed = db.Column(db.Boolean, nullable=False, default=False)
    premium_templates_access = db.Column(db.Boolean, nullable=False, default=False)
    
    def to_dict(self):
        return {
            'id': self.id, 'user_id': self.user_id,
            'stripe_customer_id': self.stripe_customer_id,
            'stripe_subscription_id': self.stripe_subscription_id,
            'plan_type': self.plan_type, 'plan_status': self.plan_status,
            'forge_credits': self.forge_credits, 'api_calls_count': self.api_calls_count,
            'current_period_start': self.current_period_start.isoformat() if self.current_period_start else None,
            'current_period_end': self.current_period_end.isoformat() if self.current_period_end else None,
            'canceled_at': self.canceled_at.isoformat() if self.canceled_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'vip_activated_at': self.vip_activated_at.isoformat() if self.vip_activated_at else None,
            'is_vip': self.plan_type.startswith('vip_') if self.plan_type else False,
            # 🆕 AI Site quotas
            'ai_site_generations_monthly': self.ai_site_generations_monthly,
            'ai_site_generations_used': self.ai_site_generations_used,
            'ai_site_generations_reset_at': self.ai_site_generations_reset_at.isoformat() if self.ai_site_generations_reset_at else None,
            'ai_site_generations_lifetime': self.ai_site_generations_lifetime,
            'ai_site_generations_bonus': self.ai_site_generations_bonus,
            # 🆕 CV Analysis quotas
            'cv_analysis_monthly': self.cv_analysis_monthly,
            'cv_analysis_used': self.cv_analysis_used,
            'cv_analysis_reset_at': self.cv_analysis_reset_at.isoformat() if self.cv_analysis_reset_at else None,
            'cv_analysis_lifetime': self.cv_analysis_lifetime,
            'cv_analysis_bonus': self.cv_analysis_bonus,
            # 🆕 Options débloquées
            'remove_watermark': self.remove_watermark,
            'custom_domain_allowed': self.custom_domain_allowed,
            'premium_templates_access': self.premium_templates_access
        }
    
    def is_active(self): return self.plan_status == 'active'
    def is_in_good_standing(self): return self.plan_status in ['active', 'trialing']
    def has_forge_credits(self): return self.forge_credits > 0 and self.is_in_good_standing()
    
    def use_forge_credit(self):
        if self.forge_credits > 0:
            self.forge_credits -= 1
            return True
        return False
    
    def add_forge_credits(self, amount): self.forge_credits += amount
    
    # ============================================================
    # 🆕 MÉTHODES POUR LES NOUVEAUX QUOTAS
    # ============================================================
    def get_ai_site_remaining(self) -> int:
        """Retourne le nombre de générations AI Site restantes (mensuel + bonus)."""
        monthly_remaining = max(0, self.ai_site_generations_monthly - self.ai_site_generations_used)
        return monthly_remaining + self.ai_site_generations_bonus
    
    def get_cv_analysis_remaining(self) -> int:
        """Retourne le nombre d'analyses CV restantes (mensuel + bonus)."""
        monthly_remaining = max(0, self.cv_analysis_monthly - self.cv_analysis_used)
        return monthly_remaining + self.cv_analysis_bonus
    
    def consume_ai_site_generation(self) -> bool:
        """Consomme 1 génération AI Site (mensuel d'abord, puis bonus)."""
        if self.ai_site_generations_used < self.ai_site_generations_monthly:
            self.ai_site_generations_used += 1
            self.ai_site_generations_lifetime += 1
            return True
        elif self.ai_site_generations_bonus > 0:
            self.ai_site_generations_bonus -= 1
            self.ai_site_generations_lifetime += 1
            return True
        return False
    
    def consume_cv_analysis(self) -> bool:
        """Consomme 1 analyse CV (mensuel d'abord, puis bonus)."""
        if self.cv_analysis_used < self.cv_analysis_monthly:
            self.cv_analysis_used += 1
            self.cv_analysis_lifetime += 1
            return True
        elif self.cv_analysis_bonus > 0:
            self.cv_analysis_bonus -= 1
            self.cv_analysis_lifetime += 1
            return True
        return False
    
    def add_ai_site_bonus(self, amount: int):
        """Ajoute des crédits bonus AI Site (depuis un pack acheté)."""
        self.ai_site_generations_bonus += amount
    
    def add_cv_analysis_bonus(self, amount: int):
        """Ajoute des crédits bonus CV Analysis (depuis un pack acheté)."""
        self.cv_analysis_bonus += amount
    
    def __repr__(self):
        return f'<Subscription user_id={self.user_id} plan={self.plan_type} status={self.plan_status} credits={self.forge_credits}>'


# ============================================================
# 🆕🆕🆕 NOUVELLE TABLE : CreditPack
# ============================================================
class CreditPack(db.Model):
    """
    🆕 Table pour les packs de crédits one-shot achetés.
    Les crédits sont CUMULABLES avec les quotas mensuels.
    
    Catégories :
        - 'ai_site'      : Pack AI Site Generator
        - 'cv_analysis'  : Pack CV Analysis
    """
    __tablename__ = 'credit_packs'
    __table_args__ = (
        db.Index('idx_credit_pack_user', 'user_id'),
        db.Index('idx_credit_pack_category', 'pack_category'),
        db.Index('idx_credit_pack_stripe', 'stripe_payment_intent_id'),
        db.Index('idx_credit_pack_created', 'created_at'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    pack_type = db.Column(db.String(50), nullable=False)      # ex: 'ai_site_5'
    pack_category = db.Column(db.String(20), nullable=False)   # 'ai_site' ou 'cv_analysis'
    credits_added = db.Column(db.Integer, nullable=False)      # Nombre de crédits ajoutés
    credits_consumed = db.Column(db.Integer, nullable=False, default=0)  # Crédits déjà utilisés
    stripe_payment_intent_id = db.Column(db.String(255), nullable=True)
    amount_paid_cents = db.Column(db.Integer, nullable=False, default=0)
    currency = db.Column(db.String(10), nullable=False, default='EUR')
    is_used = db.Column(db.Boolean, nullable=False, default=False)  # True quand tous les crédits sont consommés
    used_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'pack_type': self.pack_type,
            'pack_category': self.pack_category,
            'credits_added': self.credits_added,
            'credits_consumed': self.credits_consumed,
            'credits_remaining': max(0, self.credits_added - self.credits_consumed),
            'stripe_payment_intent_id': self.stripe_payment_intent_id,
            'amount_paid_cents': self.amount_paid_cents,
            'amount_paid_eur': round(self.amount_paid_cents / 100.0, 2),
            'currency': self.currency,
            'is_used': self.is_used,
            'used_at': self.used_at.isoformat() if self.used_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }
    
    def consume_credits(self, amount: int = 1) -> bool:
        """Consomme N crédits du pack."""
        if self.credits_consumed + amount > self.credits_added:
            return False
        self.credits_consumed += amount
        if self.credits_consumed >= self.credits_added:
            self.is_used = True
            self.used_at = datetime.utcnow()
        return True
    
    def __repr__(self):
        return f'<CreditPack {self.id}: {self.pack_type} ({self.credits_added - self.credits_consumed}/{self.credits_added} left)>'


class AuthorizedAdmin(db.Model):
    """Table des administrateurs autorisés."""
    __tablename__ = 'authorized_admins'
    __table_args__ = (
        db.Index('idx_auth_admin_email', 'email'),
        db.Index('idx_auth_admin_user', 'user_id'),
        db.Index('idx_auth_admin_active', 'is_active'),
        db.UniqueConstraint('user_id', name='unique_auth_admin_user'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    email = db.Column(db.String(255), nullable=False)
    added_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    added_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_active = db.Column(db.Boolean, default=True)
    
    def to_dict(self):
        user = User.query.get(self.user_id) if self.user_id else None
        return {
            'id': self.id, 'user_id': self.user_id, 'email': self.email,
            'name': user.name if user else 'Unknown',
            'avatar_url': user.avatar_url if user else None,
            'added_by': self.added_by,
            'added_at': self.added_at.isoformat() if self.added_at else None,
            'is_active': self.is_active,
            'is_super_admin': self.email == os.environ.get('ADMIN_EMAIL', '')
        }
    
    def __repr__(self):
        return f'<AuthorizedAdmin {self.email}>'


class VipCode(db.Model):
    """Modèle pour les codes d'accès VIP."""
    __tablename__ = 'vip_codes'
    __table_args__ = (
        db.Index('idx_vip_code', 'code'),
        db.Index('idx_vip_plan_type', 'plan_type'),
        db.Index('idx_vip_assigned_email', 'assigned_email'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(50), unique=True, nullable=False)
    plan_type = db.Column(db.String(50), nullable=False)
    max_uses = db.Column(db.Integer, default=1)
    used_count = db.Column(db.Integer, default=0)
    expires_at = db.Column(db.DateTime, nullable=True)
    last_used_at = db.Column(db.DateTime, nullable=True)
    last_used_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    assigned_email = db.Column(db.String(255), nullable=True)
    
    def is_expired(self):
        if self.expires_at:
            return datetime.utcnow() > self.expires_at
        return False
    
    def is_usable(self): return not self.is_expired() and self.used_count < self.max_uses
    
    def is_assigned_to_user(self, user_email):
        if not self.assigned_email: return True
        if not user_email: return False
        return self.assigned_email.lower() == user_email.lower()
    
    def to_dict(self):
        return {
            'id': self.id, 'code': self.code, 'plan_type': self.plan_type,
            'max_uses': self.max_uses, 'used_count': self.used_count,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
            'last_used_at': self.last_used_at.isoformat() if self.last_used_at else None,
            'last_used_by': self.last_used_by,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'assigned_email': self.assigned_email,
            'is_expired': self.is_expired(), 'is_usable': self.is_usable(),
            'is_restricted': self.assigned_email is not None
        }
    
    def __repr__(self):
        r = f" (assigned to {self.assigned_email})" if self.assigned_email else " (unrestricted)"
        return f'<VipCode {self.code} plan={self.plan_type} uses={self.used_count}/{self.max_uses}{r}>'


class License(db.Model):
    """Table pour la gestion des licences AppSumo/Trial."""
    __tablename__ = 'licenses'
    __table_args__ = (
        db.Index('idx_license_code', 'code', unique=True),
        db.Index('idx_license_user', 'user_id'),
        db.Index('idx_license_status', 'status'),
        db.Index('idx_license_created', 'created_at'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(50), unique=True, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    status = db.Column(db.String(20), default='unused')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    used_at = db.Column(db.DateTime, nullable=True)
    assigned_plan = db.Column(db.String(50), nullable=True)
    
    def is_used(self): return self.status == 'used'
    def is_available(self): return self.status == 'unused'
    
    def use_license(self, user_id, plan=None):
        if self.is_used(): return False
        self.user_id = user_id
        self.status = 'used'
        self.used_at = datetime.utcnow()
        if plan: self.assigned_plan = plan
        return True
    
    def reset_license(self):
        self.user_id = None
        self.status = 'unused'
        self.used_at = None
        return True
    
    def to_dict(self):
        return {
            'id': self.id, 'code': self.code, 'user_id': self.user_id,
            'status': self.status, 'assigned_plan': self.assigned_plan,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'used_at': self.used_at.isoformat() if self.used_at else None,
            'is_used': self.is_used(), 'is_available': self.is_available()
        }
    
    def __repr__(self):
        s = f"used by user {self.user_id}" if self.is_used() else "unused"
        return f'<License {self.code} ({s})>'


class GenerationTask(db.Model):
    """Table pour gérer les tâches de génération par chunks."""
    __tablename__ = 'generation_tasks'
    __table_args__ = (
        db.Index('idx_generation_user', 'user_id'),
        db.Index('idx_generation_conversation', 'conversation_id'),
        db.Index('idx_generation_status', 'status'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    task_uuid = db.Column(db.String(36), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    conversation_id = db.Column(db.String(255), nullable=False)
    prompt = db.Column(db.Text, nullable=False)
    generated_text = db.Column(db.Text, nullable=True, default='')
    chunk_index = db.Column(db.Integer, nullable=False, default=0)
    total_chunks = db.Column(db.Integer, nullable=True)
    chunk_size_tokens = db.Column(db.Integer, nullable=False, default=1000)
    model_used = db.Column(db.String(100), nullable=True)
    generation_level = db.Column(db.String(20), nullable=True, default='fast')
    temperature = db.Column(db.Float, nullable=True, default=0.7)
    max_tokens_total = db.Column(db.Integer, nullable=True)
    status = db.Column(db.String(50), nullable=False, default='pending')
    error_message = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    started_at = db.Column(db.DateTime, nullable=True)
    paused_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    
    def to_dict(self):
        return {
            'id': self.id, 'task_uuid': self.task_uuid, 'user_id': self.user_id,
            'conversation_id': self.conversation_id, 'prompt': self.prompt,
            'generated_text': self.generated_text, 'chunk_index': self.chunk_index,
            'total_chunks': self.total_chunks, 'chunk_size_tokens': self.chunk_size_tokens,
            'model_used': self.model_used, 'generation_level': self.generation_level,
            'temperature': self.temperature, 'max_tokens_total': self.max_tokens_total,
            'status': self.status, 'error_message': self.error_message,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'started_at': self.started_at.isoformat() if self.started_at else None,
            'paused_at': self.paused_at.isoformat() if self.paused_at else None,
            'completed_at': self.completed_at.isoformat() if self.completed_at else None,
            'is_finished': self.status in ['completed', 'failed', 'cancelled']
        }
    
    def __repr__(self):
        return f'<GenerationTask {self.id} (user={self.user_id}, status={self.status}, chunk={self.chunk_index})>'

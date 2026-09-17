"""
Modèles SQLAlchemy pour Mindus Forge
Définit la structure des tables PostgreSQL pour l'application
Version avec gestion des sessions de chat, abonnements Stripe, Explore Hub,
codes VIP, ADMIN DASHBOARD, GESTION DES ADMINISTRATEURS AUTORISÉS,
CONFIGURATION DYNAMIQUE DES CLIÉS API (multi-providers),
CONTACT MESSAGES pour la gestion des demandes utilisateurs,
et SYSTÈME DE NOTIFICATIONS COMPLET.
AVEC COLONNE PREFERRED_GENERATION_LEVEL POUR LA PERSISTANCE DU NIVEAU.
VERSION CORRIGÉE : Champ extra_data au lieu de metadata pour les notifications.
AVEC COLONNE ASSIGNED_EMAIL POUR LES CODES VIP (association à un utilisateur).
AVEC TABLE GENERATION_TASK POUR LA GESTION DES GÉNÉRATIONS CONTINUES.
🆕 CHUNK SIZE PASSÉ À 1000 TOKENS
🆕 NOUVELLES TABLES POUR LA MESSAGERIE DIRECTE (DirectConversation, DirectMessage)
🆕🆕 NOUVELLE TABLE POUR LES APPELS AUDIO/VIDÉO (CallSession)
🆕🆕🆕 NOUVELLES COLONNES DANS USER_PROFILES (show_email, show_phone, etc.)
🆕🆕🆕🆕 NOUVELLES COLONNES POUR LE STOCKAGE DES IMAGES EN BASE DE DONNÉES (BYTEA)
✅ CORRECTION: RELATION PROFILE UNIQUE (plus de conflit de mappers)
🆕🆕🆕🆕🆕 NOUVELLE TABLE LICENSES POUR LA GESTION DES LICENCES APP SUMO
🆕🆕🆕🆕🆕🆕 NOUVELLES TABLES POUR LE SYSTÈME D'OFFRES D'EMPLOI (JobOffer, JobApplication)
✅ CORRECTION MAJEURE : AJOUT DES COLONNES admin_status, validation_notes, validated_at, validated_by
                          DANS LE MODÈLE JobOffer + MIGRATION AUTOMATIQUE AU REDÉMARRAGE
"""

from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
import uuid

# Initialisation de l'instance SQLAlchemy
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
    access_token = db.Column(db.Text, default='')
    refresh_token = db.Column(db.Text, default='')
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
    
    # ============================================================
    # NOUVEAU: Niveau de génération préféré (persistant)
    # ============================================================
    preferred_generation_level = db.Column(db.String(20), default='fast')
    
    # ============================================================
    # 🆕🆕🆕🆕 STOCKAGE DES IMAGES EN BASE DE DONNÉES (BYTEA)
    # ============================================================
    avatar_data = db.Column(db.LargeBinary, nullable=True)  # Données binaires de l'avatar
    avatar_mime_type = db.Column(db.String(50), nullable=True)  # image/jpeg, image/png, etc.
    
    # ==================== COLONNES ADMIN ====================
    is_admin = db.Column(db.Boolean, default=False)
    admin_password_hash = db.Column(db.String(255), nullable=True)
    admin_has_set_password = db.Column(db.Boolean, default=False)
    admin_session_created_at = db.Column(db.DateTime, nullable=True)
    
    # ============================================================
    # RELATIONS - AVEC BACKREF CORRIGÉ (plus de conflit)
    # ============================================================
    api_keys = db.relationship('ApiKey', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    chat_sessions = db.relationship('ChatSession', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    forge_tasks = db.relationship('ForgeTask', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    subscription = db.relationship('Subscription', backref='user', uselist=False, cascade='all, delete-orphan')
    shared_repositories = db.relationship('SharedRepository', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    personal_tokens = db.relationship('UserPersonalToken', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    contact_messages = db.relationship('ContactMessage', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    generation_tasks = db.relationship('GenerationTask', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    
    # ============================================================
    # 🆕 RELATION VERS LES LICENCES
    # ============================================================
    licenses = db.relationship('License', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    
    # ============================================================
    # 🆕 NOUVELLES RELATIONS POUR LA MESSAGERIE DIRECTE
    # ============================================================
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
    
    # ============================================================
    # 🆕🆕 NOUVELLES RELATIONS POUR LES APPELS
    # ============================================================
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
    # 🆕🆕🆕🆕🆕🆕 NOUVELLES RELATIONS POUR LES OFFRES D'EMPLOI
    # ============================================================
    # Offres d'emploi créées par l'utilisateur
    job_offers = db.relationship(
        'JobOffer',
        backref='creator',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    # Candidatures déposées par l'utilisateur
    job_applications = db.relationship(
        'JobApplication',
        backref='candidate',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    
    # ============================================================
    # ✅ RELATIONS POUR LE PROFIL - CORRIGÉES (UNIQUEMENT ICI)
    # ============================================================
    # ✅ La relation 'profile' est maintenant définie UNIQUEMENT via UserProfile.user (backref='profile')
    # ✅ Plus de conflit de mappers !
    
    skills = db.relationship('UserSkill', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    experiences = db.relationship('UserExperience', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    educations = db.relationship('UserEducation', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    recommendations_given = db.relationship('UserRecommendation', foreign_keys='UserRecommendation.from_user_id', backref='from_user', lazy='dynamic', cascade='all, delete-orphan')
    recommendations_received = db.relationship('UserRecommendation', foreign_keys='UserRecommendation.to_user_id', backref='to_user', lazy='dynamic', cascade='all, delete-orphan')
    connections = db.relationship('UserConnection', foreign_keys='UserConnection.user_id', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    connected_to = db.relationship('UserConnection', foreign_keys='UserConnection.connected_user_id', backref='connected_user', lazy='dynamic', cascade='all, delete-orphan')
    
    def to_dict(self):
        return {
            'id': self.id,
            'Email': self.email,
            'Custom_Email': self.custom_email,
            'Email_Configured': self.email_configured,
            'Nom': self.name,
            'Pseudo': self.username,
            'Plateforme': self.platform,
            'ID_Plateforme': self.platform_id,
            'Avatar_URL': self.avatar_url,
            'Avatar_Data': bool(self.avatar_data),  # Indique si l'avatar est stocké en base
            'Profil_URL': self.profile_url,
            'Access_Token': self.access_token,
            'Refresh_Token': self.refresh_token,
            'Est_Actif': self.is_active,
            'Est_Restricted': self.is_restricted,
            'Bio': self.bio,
            'Website': self.website,
            'Company': self.company,
            'Location': self.location,
            'Phone': self.phone,
            'Email_Notifications': self.email_notifications,
            'Push_Notifications': self.push_notifications,
            'Default_Model': self.default_model,
            'Theme': self.theme,
            'Language': self.language,
            'Code_Editor_Theme': self.code_editor_theme,
            'Auto_Save': self.auto_save,
            'Max_Tokens': self.max_tokens,
            'Temperature': self.temperature,
            'preferred_generation_level': self.preferred_generation_level,
            'is_admin': self.is_admin,
            'admin_has_set_password': self.admin_has_set_password,
            'Date_Creation': self.created_at.isoformat() if self.created_at else None,
            'Derniere_Connexion': self.last_login.isoformat() if self.last_login else None
        }
    
    def __repr__(self):
        return f'<User {self.id}: {self.username or self.email}>'


class ApiKey(db.Model):
    """Modèle des clés API pour l'authentification externe (utilisateurs)"""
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
            'id': self.id,
            'user_id': self.user_id,
            'Nom': self.name,
            'Hashed_Key': self.hashed_key,
            'Scopes': self.scopes,
            'Statut': self.status,
            'Date_Creation': self.created_at.isoformat() if self.created_at else None,
            'Dernier_Acces': self.last_used.isoformat() if self.last_used else None
        }
    
    def __repr__(self):
        return f'<ApiKey {self.id}: {self.name} (user {self.user_id})>'


# ==================== TABLE CONTACT MESSAGES ====================

class ContactMessage(db.Model):
    """
    Table des messages de contact des utilisateurs.
    Stocke toutes les demandes envoyées via le formulaire de contact.
    """
    __tablename__ = 'contact_messages'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    email = db.Column(db.String(255), nullable=False)
    subject = db.Column(db.String(255), nullable=False)
    message = db.Column(db.Text, nullable=False)
    
    # Statut du message: unread, read, replied, archived, spam
    status = db.Column(db.String(50), default='unread')
    
    # ID de l'utilisateur si connecté (sinon NULL)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    
    # Informations techniques
    ip_address = db.Column(db.String(45), nullable=True)  # IPv4 ou IPv6
    user_agent = db.Column(db.Text, nullable=True)
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    read_at = db.Column(db.DateTime, nullable=True)
    replied_at = db.Column(db.DateTime, nullable=True)
    
    # Notes admin (interne)
    admin_notes = db.Column(db.Text, nullable=True)
    
    # Index pour optimiser les recherches
    __table_args__ = (
        db.Index('idx_contact_email', 'email'),
        db.Index('idx_contact_status', 'status'),
        db.Index('idx_contact_created', 'created_at'),
        db.Index('idx_contact_user', 'user_id'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        """Convertit l'objet en dictionnaire pour les réponses API"""
        return {
            'id': self.id,
            'name': self.name,
            'email': self.email,
            'subject': self.subject,
            'message': self.message,
            'status': self.status,
            'user_id': self.user_id,
            'ip_address': self.ip_address,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'read_at': self.read_at.isoformat() if self.read_at else None,
            'replied_at': self.replied_at.isoformat() if self.replied_at else None,
            'admin_notes': self.admin_notes,
            'is_read': self.status != 'unread',
            'is_replied': self.status == 'replied'
        }
    
    def mark_as_read(self):
        """Marque le message comme lu"""
        if self.status == 'unread':
            self.status = 'read'
            self.read_at = datetime.utcnow()
    
    def mark_as_replied(self):
        """Marque le message comme répondu"""
        self.status = 'replied'
        self.replied_at = datetime.utcnow()
    
    def archive(self):
        """Archive le message"""
        self.status = 'archived'
    
    def mark_as_spam(self):
        """Marque le message comme spam"""
        self.status = 'spam'
    
    def __repr__(self):
        return f'<ContactMessage {self.id}: {self.name} - {self.subject[:30]}>'


# ==================== TABLES POUR CONFIGURATION DYNAMIQUE DES API ====================

class ApiProvider(db.Model):
    """
    Table des fournisseurs d'API (OpenRouter, OpenAI, Anthropic, etc.)
    Permet à l'admin de configurer dynamiquement les providers LLM.
    """
    __tablename__ = 'api_providers'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)  # 'openrouter', 'openai', 'anthropic'
    display_name = db.Column(db.String(100), nullable=False)  # 'OpenRouter', 'OpenAI', 'Claude'
    base_url = db.Column(db.String(255), nullable=False)  # URL de base de l'API
    default_model = db.Column(db.String(100), nullable=False)  # Modèle par défaut
    is_active = db.Column(db.Boolean, default=True)  # Si actif ou non
    priority = db.Column(db.Integer, default=10)  # Ordre de fallback (1 = prioritaire)
    description = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relations
    api_keys = db.relationship('ApiProviderKey', backref='provider', lazy='dynamic', cascade='all, delete-orphan')
    
    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'display_name': self.display_name,
            'base_url': self.base_url,
            'default_model': self.default_model,
            'is_active': self.is_active,
            'priority': self.priority,
            'description': self.description,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'has_active_key': any(k.is_active for k in self.api_keys) if self.api_keys else False
        }
    
    def __repr__(self):
        return f'<ApiProvider {self.name}>'


class ApiProviderKey(db.Model):
    """
    Table des clés API chiffrées pour les providers.
    Stocke les clés de manière sécurisée (chiffrement AES-256).
    """
    __tablename__ = 'api_provider_keys'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    provider_id = db.Column(db.Integer, db.ForeignKey('api_providers.id', ondelete='CASCADE'), nullable=False)
    key_encrypted = db.Column(db.Text, nullable=False)  # Clé chiffrée (base64)
    key_iv = db.Column(db.String(64), nullable=False)  # IV pour déchiffrement (base64)
    is_active = db.Column(db.Boolean, default=True)
    expires_at = db.Column(db.DateTime, nullable=True)  # Date d'expiration (optionnelle)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)  # Admin qui a ajouté
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_used = db.Column(db.DateTime, nullable=True)
    usage_count = db.Column(db.Integer, default=0)
    
    # Relations
    creator = db.relationship('User', foreign_keys=[created_by])
    
    def to_dict(self, include_key=False):
        result = {
            'id': self.id,
            'provider_id': self.provider_id,
            'is_active': self.is_active,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
            'created_by': self.created_by,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'last_used': self.last_used.isoformat() if self.last_used else None,
            'usage_count': self.usage_count,
            'is_expired': self.expires_at and datetime.utcnow() > self.expires_at
        }
        if include_key:
            result['key_preview'] = '[ENCRYPTED]'
        return result
    
    def __repr__(self):
        return f'<ApiProviderKey provider_id={self.provider_id} active={self.is_active}>'


class ModelFallbackChain(db.Model):
    """
    Table pour configurer la chaîne de fallback entre providers.
    Permet de définir l'ordre dans lequel les providers sont essayés.
    """
    __tablename__ = 'model_fallback_chain'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    provider_id = db.Column(db.Integer, db.ForeignKey('api_providers.id', ondelete='CASCADE'), nullable=False)
    position = db.Column(db.Integer, nullable=False)  # 1 = premier, 2 = second, etc.
    is_enabled = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relation
    provider = db.relationship('ApiProvider')
    
    __table_args__ = (
        db.UniqueConstraint('position', name='unique_fallback_position'),
        db.Index('idx_fallback_position', 'position'),
        db.Index('idx_fallback_provider', 'provider_id'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        return {
            'id': self.id,
            'provider_id': self.provider_id,
            'provider_name': self.provider.name if self.provider else None,
            'provider_display_name': self.provider.display_name if self.provider else None,
            'position': self.position,
            'is_enabled': self.is_enabled
        }
    
    def __repr__(self):
        return f'<ModelFallbackChain position={self.position} provider_id={self.provider_id}>'


class ApiUsageLog(db.Model):
    """
    Table pour journaliser les appels API (statistiques, debugging).
    """
    __tablename__ = 'api_usage_logs'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    provider_id = db.Column(db.Integer, db.ForeignKey('api_providers.id', ondelete='SET NULL'), nullable=True)
    provider_name = db.Column(db.String(50), nullable=False)
    model_used = db.Column(db.String(100), nullable=False)
    success = db.Column(db.Boolean, default=True)
    response_time_ms = db.Column(db.Integer, nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    tokens_used = db.Column(db.Integer, nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    feature = db.Column(db.String(50), nullable=True)  # 'chat', 'forge', 'analyze'
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    __table_args__ = (
        db.Index('idx_api_logs_provider', 'provider_id'),
        db.Index('idx_api_logs_created', 'created_at'),
        db.Index('idx_api_logs_success', 'success'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        return {
            'id': self.id,
            'provider_name': self.provider_name,
            'model_used': self.model_used,
            'success': self.success,
            'response_time_ms': self.response_time_ms,
            'error_message': self.error_message,
            'tokens_used': self.tokens_used,
            'feature': self.feature,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }
    
    def __repr__(self):
        return f'<ApiUsageLog provider={self.provider_name} success={self.success}>'


# ==================== MODÈLE: NOTIFICATIONS ====================

class Notification(db.Model):
    """
    Table des notifications utilisateur.
    Gère toutes les notifications envoyées aux utilisateurs.
    VERSION CORRIGÉE : Utilisation de 'extra_data' au lieu de 'metadata'.
    """
    __tablename__ = 'notifications'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    
    # Type de notification: forge_success, forge_failed, new_contact_message, system, chat_message, job_application, job_status
    type = db.Column(db.String(50), nullable=False)
    
    title = db.Column(db.String(255), nullable=False)
    message = db.Column(db.Text, nullable=False)
    link = db.Column(db.String(500), nullable=True)
    extra_data = db.Column(db.JSON, nullable=True, default={})
    
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    read_at = db.Column(db.DateTime, nullable=True)
    
    # Relation avec l'utilisateur
    user = db.relationship('User', backref=db.backref('user_notifications', lazy='dynamic', cascade='all, delete-orphan'))
    
    __table_args__ = (
        db.Index('idx_notif_user', 'user_id'),
        db.Index('idx_notif_user_read', 'user_id', 'is_read'),
        db.Index('idx_notif_created', 'created_at'),
        db.Index('idx_notif_type', 'type'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        """Convertit l'objet en dictionnaire pour les réponses API"""
        return {
            'id': self.id,
            'user_id': self.user_id,
            'type': self.type,
            'title': self.title,
            'message': self.message,
            'link': self.link,
            'extra_data': self.extra_data,
            'is_read': self.is_read,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'read_at': self.read_at.isoformat() if self.read_at else None,
            'time_ago': self._get_time_ago()
        }
    
    def _get_time_ago(self):
        """Retourne un texte du type 'il y a 5 minutes'."""
        if not self.created_at:
            return 'Récemment'
        
        now = datetime.utcnow()
        diff = now - self.created_at
        
        if diff.days > 30:
            months = diff.days // 30
            return f'il y a {months} mois'
        elif diff.days > 0:
            days = diff.days
            return f'il y a {days} jour{"s" if days > 1 else ""}'
        elif diff.seconds > 3600:
            hours = diff.seconds // 3600
            return f'il y a {hours} heure{"s" if hours > 1 else ""}'
        elif diff.seconds > 60:
            minutes = diff.seconds // 60
            return f'il y a {minutes} minute{"s" if minutes > 1 else ""}'
        else:
            return 'à l\'instant'
    
    def mark_as_read(self):
        """Marque la notification comme lue"""
        if not self.is_read:
            self.is_read = True
            self.read_at = datetime.utcnow()
    
    def __repr__(self):
        return f'<Notification {self.id}: {self.type} - {self.title[:30]}>'


# ==================== CLASSES EXISTANTES ====================

class ChatSession(db.Model):
    """Modèle des sessions de chat - Table pour grouper les conversations"""
    __tablename__ = 'chat_sessions'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    session_uuid = db.Column(db.String(36), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    title = db.Column(db.String(255), default='Nouvelle discussion')
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    __table_args__ = (
        db.Index('idx_chat_session_user', 'user_id'),
        db.Index('idx_chat_session_active', 'is_active'),
        db.Index('idx_chat_session_updated', 'updated_at'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        return {
            'id': self.id,
            'session_uuid': self.session_uuid,
            'user_id': self.user_id,
            'title': self.title,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<ChatSession {self.id}: {self.title} (user {self.user_id})>'


class ChatMessage(db.Model):
    """Modèle des messages de chat"""
    __tablename__ = 'chat_messages'
    __table_args__ = {'extend_existing': True}
    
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
    
    __table_args__ = (
        db.Index('idx_chat_user_conv', 'user_id', 'conversation_id'),
        db.Index('idx_chat_timestamp', 'timestamp'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'conversation_id': self.conversation_id,
            'role': self.role,
            'content': self.content,
            'files_data': self.files_data,
            'timestamp': self.timestamp.isoformat() if self.timestamp else None
        }
    
    def __repr__(self):
        return f'<ChatMessage {self.id}: {self.role} in {self.conversation_id}>'


class ForgeTask(db.Model):
    """Modèle pour le suivi des tâches de génération asynchrones"""
    __tablename__ = 'forge_tasks'
    __table_args__ = {'extend_existing': True}
    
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
    
    __table_args__ = (
        db.Index('idx_forge_task_user', 'user_id'),
        db.Index('idx_forge_task_status', 'status'),
        db.Index('idx_forge_task_created', 'created_at'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        return {
            'id': self.id,
            'task_uuid': self.task_uuid,
            'user_id': self.user_id,
            'project_name': self.project_name,
            'description': self.description,
            'platform': self.platform,
            'repository_name': self.repository_name,
            'repository_url': self.repository_url,
            'status': self.status,
            'error_message': self.error_message,
            'files_count': self.files_count,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'completed_at': self.completed_at.isoformat() if self.completed_at else None
        }
    
    def __repr__(self):
        return f'<ForgeTask {self.id}: {self.status} - {self.project_name or self.repository_name}>'


class Subscription(db.Model):
    """Modèle des abonnements Stripe"""
    __tablename__ = 'subscriptions'
    __table_args__ = {'extend_existing': True}
    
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
    
    __table_args__ = (
        db.Index('idx_subscription_user', 'user_id'),
        db.Index('idx_subscription_stripe_customer', 'stripe_customer_id'),
        db.Index('idx_subscription_stripe_subscription', 'stripe_subscription_id'),
        db.Index('idx_subscription_plan_type', 'plan_type'),
        db.Index('idx_subscription_plan_status', 'plan_status'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        result = {
            'id': self.id,
            'user_id': self.user_id,
            'stripe_customer_id': self.stripe_customer_id,
            'stripe_subscription_id': self.stripe_subscription_id,
            'plan_type': self.plan_type,
            'plan_status': self.plan_status,
            'forge_credits': self.forge_credits,
            'api_calls_count': self.api_calls_count,
            'current_period_start': self.current_period_start.isoformat() if self.current_period_start else None,
            'current_period_end': self.current_period_end.isoformat() if self.current_period_end else None,
            'canceled_at': self.canceled_at.isoformat() if self.canceled_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'vip_activated_at': self.vip_activated_at.isoformat() if self.vip_activated_at else None,
            'is_vip': self.plan_type.startswith('vip_') if self.plan_type else False
        }
        return result
    
    def is_active(self) -> bool:
        return self.plan_status == 'active'
    
    def is_in_good_standing(self) -> bool:
        return self.plan_status in ['active', 'trialing']
    
    def has_forge_credits(self) -> bool:
        return self.forge_credits > 0 and self.is_in_good_standing()
    
    def use_forge_credit(self) -> bool:
        if self.forge_credits > 0:
            self.forge_credits -= 1
            return True
        return False
    
    def add_forge_credits(self, amount: int):
        self.forge_credits += amount
    
    def __repr__(self):
        return f'<Subscription user_id={self.user_id} plan={self.plan_type} status={self.plan_status} credits={self.forge_credits}>'


class SharedRepository(db.Model):
    """Modèle pour les dépôts publics partagés dans l'Explore Hub"""
    __tablename__ = 'shared_repositories'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    is_official = db.Column(db.Boolean, default=False)
    
    repo_name = db.Column(db.String(255), nullable=False)
    platform = db.Column(db.String(50), nullable=False)
    html_url = db.Column(db.String(500), nullable=False)
    clone_url = db.Column(db.String(500), nullable=False)
    description = db.Column(db.Text, nullable=True)
    tech_stack = db.Column(db.String(255), default='Unknown')
    files_count = db.Column(db.Integer, default=0)
    
    is_indexed_for_ai = db.Column(db.Boolean, default=False)
    indexed_at = db.Column(db.DateTime, nullable=True)
    
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    __table_args__ = (
        db.Index('idx_shared_repo_user', 'user_id'),
        db.Index('idx_shared_repo_platform', 'platform'),
        db.Index('idx_shared_repo_tech_stack', 'tech_stack'),
        db.Index('idx_shared_repo_created', 'created_at'),
        db.Index('idx_shared_repo_official', 'is_official'),
        db.UniqueConstraint('repo_name', 'platform', name='unique_repo_platform'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        result = {
            'id': self.id,
            'user_id': self.user_id,
            'is_official': self.is_official,
            'repo_name': self.repo_name,
            'platform': self.platform,
            'html_url': self.html_url,
            'clone_url': self.clone_url,
            'description': self.description,
            'tech_stack': self.tech_stack,
            'files_count': self.files_count,
            'is_indexed_for_ai': self.is_indexed_for_ai,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
        if self.user:
            result['user_name'] = self.user.name or self.user.username
            result['user_username'] = self.user.username
            result['user_avatar'] = self.user.avatar_url
        else:
            result['user_name'] = 'Explore Hub'
            result['user_username'] = 'system'
            result['user_avatar'] = None
        return result
    
    def __repr__(self):
        return f'<SharedRepository {self.id}: {self.platform}/{self.repo_name} (official={self.is_official})>'


class UserPersonalToken(db.Model):
    """Modèle pour les tokens personnels (PAT) des utilisateurs"""
    __tablename__ = 'user_personal_tokens'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    platform = db.Column(db.String(50), nullable=False)
    token = db.Column(db.Text, default='')
    scopes = db.Column(db.Text, default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_used = db.Column(db.DateTime, nullable=True)
    
    __table_args__ = (
        db.Index('idx_pat_user_platform', 'user_id', 'platform'),
        db.UniqueConstraint('user_id', 'platform', name='unique_user_platform_pat'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'platform': self.platform,
            'scopes': self.scopes,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'last_used': self.last_used.isoformat() if self.last_used else None,
            'has_token': bool(self.token)
        }
    
    def __repr__(self):
        return f'<UserPersonalToken user={self.user_id} platform={self.platform}>'


# ============================================================
# MODÈLE VIP CODE AVEC COLONNE ASSIGNED_EMAIL
# ============================================================

class VipCode(db.Model):
    """
    Modèle pour les codes d'accès VIP.
    AVEC COLONNE assigned_email pour associer un code à un utilisateur spécifique.
    """
    __tablename__ = 'vip_codes'
    __table_args__ = (
        db.Index('idx_vip_code', 'code'),
        db.Index('idx_vip_plan_type', 'plan_type'),
        db.Index('idx_vip_assigned_email', 'assigned_email'),  # NOUVEL INDEX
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
    
    # ============================================================
    # NOUVEAU: Email de l'utilisateur assigné
    # Si NULL, le code peut être utilisé par n'importe quel utilisateur
    # Si renseigné, seul l'utilisateur avec cet email peut l'utiliser
    # ============================================================
    assigned_email = db.Column(db.String(255), nullable=True)
    
    def is_expired(self) -> bool:
        if self.expires_at:
            return datetime.utcnow() > self.expires_at
        return False
    
    def is_usable(self) -> bool:
        return not self.is_expired() and self.used_count < self.max_uses
    
    def is_assigned_to_user(self, user_email: str) -> bool:
        """
        Vérifie si le code est assigné à un utilisateur spécifique.
        - Si assigned_email est None → accessible à tous
        - Si assigned_email est renseigné → uniquement l'utilisateur correspondant
        """
        if not self.assigned_email:
            return True  # Pas de restriction
        if not user_email:
            return False  # Pas d'email fourni
        return self.assigned_email.lower() == user_email.lower()
    
    def to_dict(self):
        return {
            'id': self.id,
            'code': self.code,
            'plan_type': self.plan_type,
            'max_uses': self.max_uses,
            'used_count': self.used_count,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
            'last_used_at': self.last_used_at.isoformat() if self.last_used_at else None,
            'last_used_by': self.last_used_by,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'assigned_email': self.assigned_email,  # NOUVEAU
            'is_expired': self.is_expired(),
            'is_usable': self.is_usable(),
            'is_restricted': self.assigned_email is not None  # NOUVEAU
        }
    
    def __repr__(self):
        restriction = f" (assigned to {self.assigned_email})" if self.assigned_email else " (unrestricted)"
        return f'<VipCode {self.code} plan={self.plan_type} uses={self.used_count}/{self.max_uses}{restriction}>'


# ============================================================
# 🆕🆕🆕🆕🆕 NOUVELLE TABLE: LICENSES (APP SUMO / TRIAL)
# ============================================================

class License(db.Model):
    """
    Table pour la gestion des licences de type "Avis" / "Trial" (AppSumo).
    Les licences n'expirent jamais.
    Un code de licence ne peut être utilisé que par un seul utilisateur.
    EXCEPTION: Le Super Admin peut utiliser n'importe quel code, même déjà utilisé.
    """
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
    
    # ID de l'utilisateur qui a utilisé cette licence (NULL si non utilisée)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    
    # Statut: 'unused' ou 'used'
    status = db.Column(db.String(20), default='unused')
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    used_at = db.Column(db.DateTime, nullable=True)  # Date d'utilisation
    
    # Plan associé à la licence (vip_solo, vip_pro, vip_enterprise)
    # Optionnel: permet de pré-assigner un plan à une licence
    assigned_plan = db.Column(db.String(50), nullable=True)
    
    # ============================================================
    # RELATION - L'utilisateur est déjà défini via la relation dans User
    # ============================================================
    # backref 'user' est défini dans User.licenses
    
    def is_used(self) -> bool:
        """Vérifie si la licence a déjà été utilisée."""
        return self.status == 'used'
    
    def is_available(self) -> bool:
        """Vérifie si la licence est disponible (non utilisée)."""
        return self.status == 'unused'
    
    def use_license(self, user_id: int, plan: str = None) -> bool:
        """
        Utilise la licence pour un utilisateur.
        Retourne True si succès, False si déjà utilisée.
        """
        if self.is_used():
            return False
        
        self.user_id = user_id
        self.status = 'used'
        self.used_at = datetime.utcnow()
        if plan:
            self.assigned_plan = plan
        
        return True
    
    def reset_license(self) -> bool:
        """
        Réinitialise la licence (la rend disponible).
        Utilisé pour le débogage ou l'admin.
        """
        self.user_id = None
        self.status = 'unused'
        self.used_at = None
        # On ne reset pas assigned_plan pour garder la trace
        return True
    
    def to_dict(self):
        """Convertit la licence en dictionnaire pour les réponses API."""
        return {
            'id': self.id,
            'code': self.code,
            'user_id': self.user_id,
            'status': self.status,
            'assigned_plan': self.assigned_plan,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'used_at': self.used_at.isoformat() if self.used_at else None,
            'is_used': self.is_used(),
            'is_available': self.is_available()
        }
    
    def __repr__(self):
        status_str = f"used by user {self.user_id}" if self.is_used() else "unused"
        return f'<License {self.code} ({status_str})>'


class AuthorizedAdmin(db.Model):
    """Table des administrateurs autorisés"""
    __tablename__ = 'authorized_admins'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    email = db.Column(db.String(255), nullable=False)
    added_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    added_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_active = db.Column(db.Boolean, default=True)
    
    __table_args__ = (
        db.Index('idx_auth_admin_email', 'email'),
        db.Index('idx_auth_admin_user', 'user_id'),
        db.Index('idx_auth_admin_active', 'is_active'),
        db.UniqueConstraint('user_id', name='unique_auth_admin_user'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        user = None
        if self.user_id:
            user = User.query.get(self.user_id)
        
        return {
            'id': self.id,
            'user_id': self.user_id,
            'email': self.email,
            'name': user.name if user else 'Unknown',
            'avatar_url': user.avatar_url if user else None,
            'added_by': self.added_by,
            'added_at': self.added_at.isoformat() if self.added_at else None,
            'is_active': self.is_active,
            'is_super_admin': self.email == os.environ.get('ADMIN_EMAIL', '') if hasattr(self, 'email') else False
        }
    
    def __repr__(self):
        return f'<AuthorizedAdmin {self.email}>'


# ============================================================
# 🆕 NOUVEAU MODÈLE: GENERATION TASK POUR LA FONCTIONNALITÉ "CONTINUER"
# ============================================================

class GenerationTask(db.Model):
    """
    Table pour gérer les tâches de génération de texte par chunks.
    Permet la pause et la reprise de la génération.
    """
    __tablename__ = 'generation_tasks'
    __table_args__ = (
        db.Index('idx_generation_user', 'user_id'),
        db.Index('idx_generation_conversation', 'conversation_id'),
        db.Index('idx_generation_status', 'status'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    task_uuid = db.Column(db.String(36), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))
    
    # Relations
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    conversation_id = db.Column(db.String(255), nullable=False)
    
    # Contenu de la génération
    prompt = db.Column(db.Text, nullable=False)                     # Prompt original de l'utilisateur
    generated_text = db.Column(db.Text, nullable=True, default='')   # Texte déjà généré
    chunk_index = db.Column(db.Integer, nullable=False, default=0)  # Index du prochain chunk à générer
    total_chunks = db.Column(db.Integer, nullable=True)             # Nombre total de chunks estimé (optionnel)
    chunk_size_tokens = db.Column(db.Integer, nullable=False, default=1000)  # 🆕 Taille du chunk en tokens (1000)
    
    # Métadonnées de la génération
    model_used = db.Column(db.String(100), nullable=True)
    generation_level = db.Column(db.String(20), nullable=True, default='fast')
    temperature = db.Column(db.Float, nullable=True, default=0.7)
    max_tokens_total = db.Column(db.Integer, nullable=True)          # Token max total pour la génération
    
    # État de la tâche
    status = db.Column(db.String(50), nullable=False, default='pending')  # pending, processing, paused, completed, failed, cancelled
    
    # Messages d'erreur (optionnel)
    error_message = db.Column(db.Text, nullable=True)
    
    # Timestamps
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    started_at = db.Column(db.DateTime, nullable=True)
    paused_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    
    def to_dict(self):
        """Convertit l'objet en dictionnaire pour les réponses API."""
        return {
            'id': self.id,
            'task_uuid': self.task_uuid,
            'user_id': self.user_id,
            'conversation_id': self.conversation_id,
            'prompt': self.prompt,
            'generated_text': self.generated_text,
            'chunk_index': self.chunk_index,
            'total_chunks': self.total_chunks,
            'chunk_size_tokens': self.chunk_size_tokens,
            'model_used': self.model_used,
            'generation_level': self.generation_level,
            'temperature': self.temperature,
            'max_tokens_total': self.max_tokens_total,
            'status': self.status,
            'error_message': self.error_message,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'started_at': self.started_at.isoformat() if self.started_at else None,
            'paused_at': self.paused_at.isoformat() if self.paused_at else None,
            'completed_at': self.completed_at.isoformat() if self.completed_at else None,
            'is_finished': self.status in ['completed', 'failed', 'cancelled']
        }
    
    def __repr__(self):
        return f'<GenerationTask {self.id} (user={self.user_id}, status={self.status}, chunk={self.chunk_index})>'


# ============================================================
# 🆕🆕 NOUVELLES TABLES POUR LA MESSAGERIE DIRECTE (DM)
# ============================================================

class DirectConversation(db.Model):
    """
    Table représentant une conversation de messagerie directe entre deux utilisateurs.
    """
    __tablename__ = 'direct_conversations'
    __table_args__ = (
        db.Index('idx_dm_conversation_participants', 'participant1_id', 'participant2_id', unique=True),
        db.Index('idx_dm_conversation_updated', 'updated_at'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    conversation_uuid = db.Column(db.String(36), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))

    # Participants
    participant1_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    participant2_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)

    # Métadonnées de la conversation
    last_message_preview = db.Column(db.String(255), nullable=True)
    last_message_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Suivi des lectures et suppression (soft-delete)
    participant1_last_read_at = db.Column(db.DateTime, nullable=True)
    participant2_last_read_at = db.Column(db.DateTime, nullable=True)
    participant1_deleted = db.Column(db.Boolean, default=False)
    participant2_deleted = db.Column(db.Boolean, default=False)

    # Relation vers les messages
    messages = db.relationship(
        'DirectMessage',
        backref='conversation',
        lazy='dynamic',
        cascade='all, delete-orphan',
        order_by='DirectMessage.created_at'
    )

    def get_other_participant(self, user_id: int) -> int:
        """Retourne l'ID de l'autre participant."""
        if self.participant1_id == user_id:
            return self.participant2_id
        return self.participant1_id

    def is_participant(self, user_id: int) -> bool:
        """Vérifie si un utilisateur est participant."""
        return self.participant1_id == user_id or self.participant2_id == user_id

    def get_participant_ids(self) -> list:
        """Retourne la liste des IDs des participants."""
        return [self.participant1_id, self.participant2_id]

    def to_dict(self, current_user_id: int = None):
        """Convertit en dictionnaire pour l'API."""
        other_id = self.get_other_participant(current_user_id) if current_user_id else self.participant2_id
        other_user = User.query.get(other_id)

        # Déterminer les infos de lecture pour l'utilisateur courant
        if current_user_id == self.participant1_id:
            last_read_at = self.participant1_last_read_at
            deleted = self.participant1_deleted
        else:
            last_read_at = self.participant2_last_read_at
            deleted = self.participant2_deleted

        return {
            'id': self.id,
            'uuid': self.conversation_uuid,
            'other_user': {
                'id': other_user.id if other_user else None,
                'name': other_user.name if other_user else 'Unknown User',
                'username': other_user.username if other_user else 'unknown',
                'avatar_url': other_user.avatar_url if other_user else None
            } if other_user else None,
            'last_message_preview': self.last_message_preview,
            'last_message_at': self.last_message_at.isoformat() if self.last_message_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'last_read_at': last_read_at.isoformat() if last_read_at else None,
            'deleted': deleted,
            'unread_count': self.get_unread_count(current_user_id) if current_user_id else 0
        }

    def get_unread_count(self, user_id: int) -> int:
        """Retourne le nombre de messages non lus pour un utilisateur."""
        if user_id == self.participant1_id:
            last_read = self.participant1_last_read_at
        else:
            last_read = self.participant2_last_read_at

        query = self.messages.filter(DirectMessage.sender_id != user_id)
        if last_read:
            query = query.filter(DirectMessage.created_at > last_read)
        return query.count()

    def mark_as_read(self, user_id: int):
        """Marque tous les messages comme lus pour un utilisateur."""
        now = datetime.utcnow()
        if user_id == self.participant1_id:
            self.participant1_last_read_at = now
        else:
            self.participant2_last_read_at = now
        db.session.commit()

    def __repr__(self):
        return f'<DirectConversation {self.id}: {self.participant1_id} <-> {self.participant2_id}>'


class DirectMessage(db.Model):
    """
    Table représentant un message individuel dans une conversation directe.
    """
    __tablename__ = 'direct_messages'
    __table_args__ = (
        db.Index('idx_dm_conversation', 'conversation_id'),
        db.Index('idx_dm_sender', 'sender_id'),
        db.Index('idx_dm_created', 'created_at'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('direct_conversations.id', ondelete='CASCADE'), nullable=False)
    sender_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)

    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    def to_dict(self, current_user_id: int = None):
        """Convertit en dictionnaire pour l'API."""
        return {
            'id': self.id,
            'sender_id': self.sender_id,
            'conversation_id': self.conversation_id,
            'content': self.content,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'is_self': self.sender_id == current_user_id if current_user_id else False
        }

    def __repr__(self):
        return f'<DirectMessage {self.id}: {self.sender_id} -> conv {self.conversation_id}>'


# ============================================================
# 🆕🆕🆕 NOUVELLE TABLE POUR LES APPELS AUDIO/VIDÉO
# ============================================================

class CallSession(db.Model):
    """
    Table représentant une session d'appel audio/vidéo entre deux utilisateurs.
    """
    __tablename__ = 'call_sessions'
    __table_args__ = (
        db.Index('idx_call_session_uuid', 'session_uuid'),
        db.Index('idx_call_caller', 'caller_id'),
        db.Index('idx_call_callee', 'callee_id'),
        db.Index('idx_call_status', 'status'),
        db.Index('idx_call_created', 'created_at'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    session_uuid = db.Column(db.String(36), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))

    # Participants
    caller_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    callee_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)

    # Statut de l'appel: ringing, active, ended, rejected, missed
    status = db.Column(db.String(20), default='ringing')

    # Type d'appel: audio, video
    call_type = db.Column(db.String(20), default='video')

    # Nom du room WebRTC pour la signalisation
    room_name = db.Column(db.String(255), nullable=True)

    # Métadonnées de l'appel
    started_at = db.Column(db.DateTime, nullable=True)
    ended_at = db.Column(db.DateTime, nullable=True)
    duration_seconds = db.Column(db.Integer, default=0)

    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self, current_user_id: int = None):
        """Convertit en dictionnaire pour l'API."""
        # Déterminer l'autre participant
        other_id = self.callee_id if current_user_id == self.caller_id else self.caller_id
        other_user = User.query.get(other_id)

        # Calculer la durée si l'appel est terminé
        duration = self.duration_seconds
        if self.status == 'active' and self.started_at:
            duration = int((datetime.utcnow() - self.started_at).total_seconds())

        return {
            'id': self.id,
            'uuid': self.session_uuid,
            'caller_id': self.caller_id,
            'callee_id': self.callee_id,
            'status': self.status,
            'call_type': self.call_type,
            'room_name': self.room_name,
            'started_at': self.started_at.isoformat() if self.started_at else None,
            'ended_at': self.ended_at.isoformat() if self.ended_at else None,
            'duration_seconds': duration,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'other_user': {
                'id': other_user.id if other_user else None,
                'name': other_user.name if other_user else 'Unknown User',
                'username': other_user.username if other_user else 'unknown',
                'avatar_url': other_user.avatar_url if other_user else None
            } if other_user else None,
            'is_caller': current_user_id == self.caller_id if current_user_id else False
        }

    def is_participant(self, user_id: int) -> bool:
        """Vérifie si un utilisateur est participant à l'appel."""
        return self.caller_id == user_id or self.callee_id == user_id

    def get_other_participant(self, user_id: int) -> int:
        """Retourne l'ID de l'autre participant."""
        if self.caller_id == user_id:
            return self.callee_id
        return self.caller_id

    def __repr__(self):
        return f'<CallSession {self.id}: {self.caller_id} -> {self.callee_id} ({self.status})>'


# ============================================================
# 🆕🆕🆕🆕 TABLE USER_PROFILES AVEC TOUTES LES COLONNES
# ============================================================

class UserProfile(db.Model):
    """Extension du profil utilisateur avec champs publics."""
    __tablename__ = 'user_profiles'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, unique=True)
    
    # ============================================================
    # 🆕🆕🆕🆕 STOCKAGE DE LA COUVERTURE EN BASE DE DONNÉES (BYTEA)
    # ============================================================
    cover_data = db.Column(db.LargeBinary, nullable=True)  # Données binaires de la couverture
    cover_mime_type = db.Column(db.String(50), nullable=True)  # image/jpeg, image/png, etc.
    cover_image_url = db.Column(db.Text, nullable=True)  # Conservé pour compatibilité
    
    # Titre professionnel (headline)
    headline = db.Column(db.String(255), nullable=True)
    
    # Visibilité du profil
    is_public = db.Column(db.Boolean, default=True)
    
    # ============================================================
    # NOUVELLES COLONNES POUR LA CONFIDENTIALITÉ
    # ============================================================
    show_email = db.Column(db.Boolean, default=False)
    show_phone = db.Column(db.Boolean, default=False)
    show_status = db.Column(db.Boolean, default=True)
    
    # ============================================================
    # NOUVELLES COLONNES POUR LES NOTIFICATIONS
    # ============================================================
    notify_profile_views = db.Column(db.Boolean, default=False)
    notify_connections = db.Column(db.Boolean, default=True)
    notify_messages = db.Column(db.Boolean, default=True)
    notify_recommendations = db.Column(db.Boolean, default=False)
    
    # ============================================================
    # NOUVELLES COLONNES POUR LES CONNEXIONS
    # ============================================================
    connection_privacy = db.Column(db.String(50), default='everyone')
    allow_suggestions = db.Column(db.Boolean, default=True)
    
    # Statistiques dénormalisées pour performance
    connections_count = db.Column(db.Integer, default=0)
    
    # Dernière activité
    last_active_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # ============================================================
    # ✅ RELATION UNIQUE - backref 'profile' crée la relation dans User
    # ✅ PLUS DE CONFLIT DE MAPPER !
    # ============================================================
    user = db.relationship('User', backref='profile', uselist=False)
    
    def to_dict(self):
        """Convertit le profil en dictionnaire pour l'API."""
        return {
            'id': self.id,
            'user_id': self.user_id,
            'cover_image_url': self.cover_image_url,
            'cover_data': bool(self.cover_data),  # Indique si la couverture est stockée en base
            'headline': self.headline,
            'is_public': self.is_public,
            'show_email': self.show_email,
            'show_phone': self.show_phone,
            'show_status': self.show_status,
            'notify_profile_views': self.notify_profile_views,
            'notify_connections': self.notify_connections,
            'notify_messages': self.notify_messages,
            'notify_recommendations': self.notify_recommendations,
            'connection_privacy': self.connection_privacy,
            'allow_suggestions': self.allow_suggestions,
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
    __table_args__ = (
        db.UniqueConstraint('user_id', 'skill_name', name='unique_user_skill'),
        db.Index('idx_skills_name', 'skill_name'),
        db.Index('idx_skills_user', 'user_id'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    
    skill_name = db.Column(db.String(100), nullable=False)
    endorsements_count = db.Column(db.Integer, default=0)
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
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
    __table_args__ = (
        db.Index('idx_experiences_user', 'user_id'),
        db.Index('idx_experiences_company', 'company'),
        db.Index('idx_experiences_start_date', 'start_date'),
        {'extend_existing': True}
    )
    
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
    __table_args__ = (
        db.Index('idx_educations_user', 'user_id'),
        db.Index('idx_educations_school', 'school'),
        {'extend_existing': True}
    )
    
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
    __table_args__ = (
        db.Index('idx_recommendations_from_user', 'from_user_id'),
        db.Index('idx_recommendations_to_user', 'to_user_id'),
        db.Index('idx_recommendations_created', 'created_at'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    from_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    to_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    
    content = db.Column(db.Text, nullable=False)
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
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
    __table_args__ = (
        db.UniqueConstraint('user_id', 'connected_user_id', name='unique_connection'),
        db.Index('idx_connections_user', 'user_id'),
        db.Index('idx_connections_connected', 'connected_user_id'),
        db.Index('idx_connections_status', 'status'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    connected_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    
    # Statut: pending, accepted, blocked
    status = db.Column(db.String(50), default='pending')
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    accepted_at = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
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
# 🆕🆕🆕🆕🆕🆕 NOUVELLES TABLES POUR LE SYSTÈME D'OFFRES D'EMPLOI
# ============================================================

class JobOffer(db.Model):
    """
    Table représentant une offre d'emploi.
    ✅ CORRIGÉ : Ajout des colonnes admin_status, validation_notes,
                  validated_at, validated_by pour la validation admin.
    """
    __tablename__ = 'job_offers'
    __table_args__ = (
        db.Index('idx_job_title', 'title'),
        db.Index('idx_job_location', 'location'),
        db.Index('idx_job_company', 'company_name'),
        db.Index('idx_job_is_active', 'is_active'),
        db.Index('idx_job_created_at', 'created_at'),
        db.Index('idx_job_user', 'user_id'),
        db.Index('idx_job_admin_status', 'admin_status'),  # 🆕 Index ajouté pour la validation admin
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    
    # 🆕 Créateur de l'offre (le recruteur)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)

    # 🆕 Informations Générales
    title = db.Column(db.String(255), nullable=False)
    company_name = db.Column(db.String(255), nullable=False)
    company_logo_url = db.Column(db.Text, nullable=True)
    location = db.Column(db.String(255), nullable=False)
    
    # 🆕 Type de contrat et modèle de travail
    work_model = db.Column(db.String(50), nullable=False, default='On-site')  # On-site, Remote, Hybrid
    job_type = db.Column(db.String(50), nullable=False, default='Full-time')  # Full-time, Part-time, Contract, Internship, Freelance
    
    # 🆕 Description et détails
    description = db.Column(db.Text, nullable=False)
    responsibilities = db.Column(db.JSON, nullable=True)  # Liste de chaînes de caractères
    requirements = db.Column(db.JSON, nullable=True)     # Liste de chaînes de caractères
    benefits = db.Column(db.JSON, nullable=True)         # Liste de chaînes de caractères
    
    # 🆕 Rémunération
    salary_min = db.Column(db.Numeric(10, 2), nullable=True)
    salary_max = db.Column(db.Numeric(10, 2), nullable=True)
    salary_currency = db.Column(db.String(10), default='USD')
    salary_visible = db.Column(db.Boolean, default=True)  # Si le salaire est affiché publiquement

    # 🆕 Statistiques et statut
    is_active = db.Column(db.Boolean, default=True)
    is_premium = db.Column(db.Boolean, default=False)  # Pour les offres sponsorisées
    views_count = db.Column(db.Integer, default=0)
    applications_count = db.Column(db.Integer, default=0)

    # ============================================================
    # 🆕 COLONNES DE VALIDATION ADMIN (CORRECTION MAJEURE)
    # ============================================================
    admin_status = db.Column(db.String(20), default='pending')  # 'pending', 'validated', 'rejected'
    validation_notes = db.Column(db.Text, nullable=True)          # Raison du rejet ou notes internes
    validated_at = db.Column(db.DateTime, nullable=True)          # Date de validation/rejet
    validated_by = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)  # Admin qui a validé

    # 🆕 Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    expiry_date = db.Column(db.DateTime, nullable=True)  # Date d'expiration de l'offre

    # 🆕 Relations
    # Le créateur de l'offre est géré via backref 'job_offers' dans User
    applications = db.relationship(
        'JobApplication',
        backref='job_offer',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    # 🆕 Relation vers l'admin validateur
    validator = db.relationship('User', foreign_keys=[validated_by])

    def to_dict(self, current_user_id: int = None):
        """Convertit l'offre en dictionnaire pour l'API."""
        creator = User.query.get(self.user_id)
        
        # Compter les candidatures
        applications_count = self.applications.count()
        
        # Vérifier si l'utilisateur courant a déjà postulé
        has_applied = False
        if current_user_id:
            has_applied = self.applications.filter_by(user_id=current_user_id).first() is not None
        
        return {
            'id': self.id,
            'user_id': self.user_id,
            'title': self.title,
            'company_name': self.company_name,
            'company_logo_url': self.company_logo_url,
            'location': self.location,
            'work_model': self.work_model,
            'job_type': self.job_type,
            'description': self.description,
            'responsibilities': self.responsibilities or [],
            'requirements': self.requirements or [],
            'benefits': self.benefits or [],
            'salary_min': str(self.salary_min) if self.salary_min is not None else None,
            'salary_max': str(self.salary_max) if self.salary_max is not None else None,
            'salary_currency': self.salary_currency,
            'salary_visible': self.salary_visible,
            'is_active': self.is_active,
            'is_premium': self.is_premium,
            'views_count': self.views_count,
            'applications_count': applications_count,
            # 🆕 Colonnes admin
            'admin_status': self.admin_status or 'pending',
            'validation_notes': self.validation_notes,
            'validated_at': self.validated_at.isoformat() if self.validated_at else None,
            'validated_by': self.validated_by,
            # Timestamps
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'expiry_date': self.expiry_date.isoformat() if self.expiry_date else None,
            'is_expired': self.expiry_date and datetime.utcnow() > self.expiry_date,
            'is_owner': current_user_id == self.user_id if current_user_id else False,
            'has_applied': has_applied,
            'creator': {
                'id': creator.id if creator else None,
                'name': creator.name if creator else 'Unknown User',
                'username': creator.username if creator else 'unknown',
                'avatar_url': creator.avatar_url if creator else None
            } if creator else None
        }

    def increment_views(self):
        """Incrémente le compteur de vues."""
        self.views_count += 1
        db.session.commit()

    def increment_applications(self):
        """Incrémente le compteur de candidatures."""
        self.applications_count += 1
        db.session.commit()

    def __repr__(self):
        return f'<JobOffer {self.id}: {self.title} at {self.company_name} (admin_status={self.admin_status})>'


class JobApplication(db.Model):
    """
    Table représentant une candidature à une offre d'emploi.
    """
    __tablename__ = 'job_applications'
    __table_args__ = (
        db.Index('idx_application_job', 'job_offer_id'),
        db.Index('idx_application_user', 'user_id'),
        db.Index('idx_application_status', 'status'),
        db.Index('idx_application_applied_at', 'applied_at'),
        db.UniqueConstraint('user_id', 'job_offer_id', name='unique_user_job_application'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    
    # 🆕 Offre et candidat
    job_offer_id = db.Column(db.Integer, db.ForeignKey('job_offers.id', ondelete='CASCADE'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)

    # 🆕 Contenu de la candidature
    cover_letter = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(50), default='pending')  # pending, reviewed, shortlisted, rejected, hired
    
    # 🆕 Notes du recruteur (privé)
    recruiter_notes = db.Column(db.Text, nullable=True)

    # 🆕 Timestamps
    applied_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 🆕 Relations
    # Le candidat est géré via backref 'job_applications' dans User
    # L'offre est gérée via backref 'applications' dans JobOffer

    def to_dict(self, current_user_id: int = None):
        """Convertit la candidature en dictionnaire pour l'API."""
        candidate = User.query.get(self.user_id)
        job_offer = JobOffer.query.get(self.job_offer_id)
        
        # Vérifier si l'utilisateur courant est le recruteur de l'offre
        is_recruiter = current_user_id and job_offer and job_offer.user_id == current_user_id
        
        return {
            'id': self.id,
            'job_offer_id': self.job_offer_id,
            'user_id': self.user_id,
            'cover_letter': self.cover_letter,
            'status': self.status,
            'recruiter_notes': self.recruiter_notes if is_recruiter else None,  # Caché aux candidats
            'applied_at': self.applied_at.isoformat() if self.applied_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'is_recruiter': is_recruiter,
            'is_owner': current_user_id == self.user_id if current_user_id else False,
            'candidate': {
                'id': candidate.id if candidate else None,
                'name': candidate.name if candidate else 'Unknown User',
                'username': candidate.username if candidate else 'unknown',
                'avatar_url': candidate.avatar_url if candidate else None,
                'email': candidate.custom_email or candidate.email if candidate else None
            } if candidate else None,
            'job_offer': {
                'id': job_offer.id if job_offer else None,
                'title': job_offer.title if job_offer else 'Unknown Job',
                'company_name': job_offer.company_name if job_offer else 'Unknown Company'
            } if job_offer else None
        }

    def update_status(self, new_status: str, recruiter_notes: str = None) -> bool:
        """Met à jour le statut de la candidature."""
        allowed_statuses = ['pending', 'reviewed', 'shortlisted', 'rejected', 'hired']
        if new_status not in allowed_statuses:
            return False
        
        self.status = new_status
        if recruiter_notes is not None:
            self.recruiter_notes = recruiter_notes
        self.updated_at = datetime.utcnow()
        db.session.commit()
        return True

    def __repr__(self):
        return f'<JobApplication {self.id}: user {self.user_id} -> job {self.job_offer_id} ({self.status})>'


# ==================== MIGRATIONS AUTOMATIQUES ====================

def run_migrations():
    """
    Fonction pour exécuter les migrations automatiques au démarrage.
    ✅ CRÉE LES TABLES MANQUANTES ET AJOUTE LES COLONNES MANQUANTES
    ✅ S'EXÉCUTE À CHAQUE REDÉMARRAGE DE RENDER (idempotente)
    """
    try:
        import os
        from sqlalchemy import text, inspect
        
        inspector = inspect(db.engine)
        tables = inspector.get_table_names()
        
        logger = logging.getLogger(__name__)
        logger.info("=" * 60)
        logger.info("🔄 DÉMARRAGE DES MIGRATIONS AUTOMATIQUES")
        logger.info("=" * 60)
        
        # ============================================================
        # 🆕🆕🆕🆕🆕 MIGRATION: Créer la table licenses
        # ============================================================
        if 'licenses' not in tables:
            logger.info("🔄 Migration: Création de la table 'licenses'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS licenses (
                    id SERIAL PRIMARY KEY,
                    code VARCHAR(50) UNIQUE NOT NULL,
                    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    status VARCHAR(20) DEFAULT 'unused',
                    assigned_plan VARCHAR(50),
                    created_at TIMESTAMP DEFAULT NOW(),
                    used_at TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_license_code ON licenses(code);
                CREATE INDEX IF NOT EXISTS idx_license_user ON licenses(user_id);
                CREATE INDEX IF NOT EXISTS idx_license_status ON licenses(status);
                CREATE INDEX IF NOT EXISTS idx_license_created ON licenses(created_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'licenses' créée avec succès")
        else:
            logger.info("✅ Table 'licenses' déjà présente")
        
        # ============================================================
        # 🆕🆕🆕🆕🆕🆕 MIGRATION: Créer la table job_offers (avec colonnes admin)
        # ============================================================
        if 'job_offers' not in tables:
            logger.info("🔄 Migration: Création de la table 'job_offers' (avec colonnes admin)...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS job_offers (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title VARCHAR(255) NOT NULL,
                    company_name VARCHAR(255) NOT NULL,
                    company_logo_url TEXT,
                    location VARCHAR(255) NOT NULL,
                    work_model VARCHAR(50) NOT NULL DEFAULT 'On-site',
                    job_type VARCHAR(50) NOT NULL DEFAULT 'Full-time',
                    description TEXT NOT NULL,
                    responsibilities JSONB,
                    requirements JSONB,
                    benefits JSONB,
                    salary_min NUMERIC(10,2),
                    salary_max NUMERIC(10,2),
                    salary_currency VARCHAR(10) DEFAULT 'USD',
                    salary_visible BOOLEAN DEFAULT TRUE,
                    is_active BOOLEAN DEFAULT TRUE,
                    is_premium BOOLEAN DEFAULT FALSE,
                    views_count INTEGER DEFAULT 0,
                    applications_count INTEGER DEFAULT 0,
                    admin_status VARCHAR(20) DEFAULT 'pending',
                    validation_notes TEXT,
                    validated_at TIMESTAMP,
                    validated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW(),
                    expiry_date TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_job_title ON job_offers(title);
                CREATE INDEX IF NOT EXISTS idx_job_location ON job_offers(location);
                CREATE INDEX IF NOT EXISTS idx_job_company ON job_offers(company_name);
                CREATE INDEX IF NOT EXISTS idx_job_is_active ON job_offers(is_active);
                CREATE INDEX IF NOT EXISTS idx_job_created_at ON job_offers(created_at);
                CREATE INDEX IF NOT EXISTS idx_job_user ON job_offers(user_id);
                CREATE INDEX IF NOT EXISTS idx_job_admin_status ON job_offers(admin_status);
            """))
            db.session.commit()
            logger.info("✅ Table 'job_offers' créée avec succès (avec colonnes admin)")
        else:
            # ============================================================
            # 🆕 LA TABLE EXISTE DÉJÀ → AJOUTER LES COLONNES MANQUANTES
            # ============================================================
            logger.info("🔄 Migration: Vérification des colonnes de 'job_offers'...")
            columns = [col['name'] for col in inspector.get_columns('job_offers')]
            
            # Colonne admin_status
            if 'admin_status' not in columns:
                logger.info("   ➕ Ajout de la colonne 'admin_status'...")
                db.session.execute(text(
                    "ALTER TABLE job_offers ADD COLUMN admin_status VARCHAR(20) DEFAULT 'pending';"
                ))
                db.session.commit()
                logger.info("   ✅ Colonne 'admin_status' ajoutée")
                
                # Mettre à jour les offres existantes pour qu'elles soient 'validated' par défaut
                # (pour ne pas casser les offres existantes)
                db.session.execute(text(
                    "UPDATE job_offers SET admin_status = 'validated' WHERE admin_status IS NULL;"
                ))
                db.session.commit()
                logger.info("   ✅ Offres existantes marquées comme 'validated'")
            else:
                logger.info("   ✅ Colonne 'admin_status' déjà présente")
            
            # Colonne validation_notes
            if 'validation_notes' not in columns:
                logger.info("   ➕ Ajout de la colonne 'validation_notes'...")
                db.session.execute(text(
                    "ALTER TABLE job_offers ADD COLUMN validation_notes TEXT;"
                ))
                db.session.commit()
                logger.info("   ✅ Colonne 'validation_notes' ajoutée")
            else:
                logger.info("   ✅ Colonne 'validation_notes' déjà présente")
            
            # Colonne validated_at
            if 'validated_at' not in columns:
                logger.info("   ➕ Ajout de la colonne 'validated_at'...")
                db.session.execute(text(
                    "ALTER TABLE job_offers ADD COLUMN validated_at TIMESTAMP;"
                ))
                db.session.commit()
                logger.info("   ✅ Colonne 'validated_at' ajoutée")
            else:
                logger.info("   ✅ Colonne 'validated_at' déjà présente")
            
            # Colonne validated_by
            if 'validated_by' not in columns:
                logger.info("   ➕ Ajout de la colonne 'validated_by'...")
                db.session.execute(text(
                    "ALTER TABLE job_offers ADD COLUMN validated_by INTEGER REFERENCES users(id) ON DELETE SET NULL;"
                ))
                db.session.commit()
                logger.info("   ✅ Colonne 'validated_by' ajoutée")
            else:
                logger.info("   ✅ Colonne 'validated_by' déjà présente")
            
            # Index sur admin_status
            db.session.execute(text(
                "CREATE INDEX IF NOT EXISTS idx_job_admin_status ON job_offers(admin_status);"
            ))
            db.session.commit()
            logger.info("   ✅ Index 'idx_job_admin_status' vérifié")
        
        # ============================================================
        # 🆕🆕🆕🆕🆕🆕 MIGRATION: Créer la table job_applications
        # ============================================================
        if 'job_applications' not in tables:
            logger.info("🔄 Migration: Création de la table 'job_applications'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS job_applications (
                    id SERIAL PRIMARY KEY,
                    job_offer_id INTEGER NOT NULL REFERENCES job_offers(id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    cover_letter TEXT,
                    status VARCHAR(50) DEFAULT 'pending',
                    recruiter_notes TEXT,
                    applied_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW(),
                    UNIQUE(user_id, job_offer_id)
                );
                CREATE INDEX IF NOT EXISTS idx_application_job ON job_applications(job_offer_id);
                CREATE INDEX IF NOT EXISTS idx_application_user ON job_applications(user_id);
                CREATE INDEX IF NOT EXISTS idx_application_status ON job_applications(status);
                CREATE INDEX IF NOT EXISTS idx_application_applied_at ON job_applications(applied_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'job_applications' créée avec succès")
        else:
            logger.info("✅ Table 'job_applications' déjà présente")
        
        # ============================================================
        # MIGRATIONS POUR LA TABLE USERS (COLONNES MANQUANTES)
        # ============================================================
        if 'users' in tables:
            columns = [col['name'] for col in inspector.get_columns('users')]
            
            if 'preferred_generation_level' not in columns:
                logger.info("🔄 Migration: Ajout de 'preferred_generation_level' à users...")
                db.session.execute(text(
                    "ALTER TABLE users ADD COLUMN preferred_generation_level VARCHAR(20) DEFAULT 'fast';"
                ))
                db.session.commit()
                logger.info("✅ Colonne 'preferred_generation_level' ajoutée à users")
            
            if 'avatar_data' not in columns:
                logger.info("🔄 Migration: Ajout de 'avatar_data' à users...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN avatar_data BYTEA;"))
                db.session.commit()
                logger.info("✅ Colonne 'avatar_data' ajoutée à users")
            
            if 'avatar_mime_type' not in columns:
                logger.info("🔄 Migration: Ajout de 'avatar_mime_type' à users...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN avatar_mime_type VARCHAR(50);"))
                db.session.commit()
                logger.info("✅ Colonne 'avatar_mime_type' ajoutée à users")
        
        # ============================================================
        # MIGRATIONS POUR LA TABLE USER_PROFILES (COLONNES MANQUANTES)
        # ============================================================
        if 'user_profiles' in tables:
            columns = [col['name'] for col in inspector.get_columns('user_profiles')]
            
            if 'cover_data' not in columns:
                logger.info("🔄 Migration: Ajout de 'cover_data' à user_profiles...")
                db.session.execute(text("ALTER TABLE user_profiles ADD COLUMN cover_data BYTEA;"))
                db.session.commit()
                logger.info("✅ Colonne 'cover_data' ajoutée à user_profiles")
            
            if 'cover_mime_type' not in columns:
                logger.info("🔄 Migration: Ajout de 'cover_mime_type' à user_profiles...")
                db.session.execute(text("ALTER TABLE user_profiles ADD COLUMN cover_mime_type VARCHAR(50);"))
                db.session.commit()
                logger.info("✅ Colonne 'cover_mime_type' ajoutée à user_profiles")
        
        logger.info("=" * 60)
        logger.info("✅ TOUTES LES MIGRATIONS SONT TERMINÉES")
        logger.info("=" * 60)
        
    except Exception as e:
        logger = logging.getLogger(__name__)
        logger.warning(f"⚠️ Erreur lors des migrations: {e}")
        import traceback
        traceback.print_exc()
        try:
            db.session.rollback()
        except:
            pass


# Import pour les logs dans les migrations
import logging
logger = logging.getLogger(__name__)
import os

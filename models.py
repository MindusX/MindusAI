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
    # ✅ RELATIONS POUR LE PROFIL - CORRIGÉES (UNIQUEMENT ICI)
    # La relation UserProfile est définie via la relation dans UserProfile
    # avec backref 'profile' - plus de conflit !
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


# ==================== MODÈLE: NOTIFICATIONS (CORRIGÉ) ====================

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
    
    # Type de notification: forge_success, forge_failed, new_contact_message, system, chat_message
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


# ==================== MIGRATIONS AUTOMATIQUES ====================

def run_migrations():
    """Fonction pour exécuter les migrations automatiques au démarrage."""
    try:
        import os
        from sqlalchemy import text, inspect
        
        inspector = inspect(db.engine)
        tables = inspector.get_table_names()
        
        # ============================================================
        # 🆕🆕🆕🆕 MIGRATION: Ajouter les colonnes avatar_data et avatar_mime_type à users
        # ============================================================
        if 'users' in tables:
            columns = inspector.get_columns('users')
            column_names = [col['name'] for col in columns]
            
            if 'avatar_data' not in column_names:
                logger.info("🔄 Migration: Ajout de la colonne 'avatar_data' (BYTEA) à la table users...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN avatar_data BYTEA;"))
                db.session.commit()
                logger.info("✅ Colonne 'avatar_data' ajoutée avec succès")
            else:
                logger.info("✅ Colonne 'avatar_data' déjà présente")
            
            if 'avatar_mime_type' not in column_names:
                logger.info("🔄 Migration: Ajout de la colonne 'avatar_mime_type' à la table users...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN avatar_mime_type VARCHAR(50);"))
                db.session.commit()
                logger.info("✅ Colonne 'avatar_mime_type' ajoutée avec succès")
            else:
                logger.info("✅ Colonne 'avatar_mime_type' déjà présente")
        
        # ============================================================
        # 🆕🆕🆕🆕 MIGRATION: Ajouter les colonnes cover_data et cover_mime_type à user_profiles
        # ============================================================
        if 'user_profiles' in tables:
            columns = inspector.get_columns('user_profiles')
            column_names = [col['name'] for col in columns]
            
            if 'cover_data' not in column_names:
                logger.info("🔄 Migration: Ajout de la colonne 'cover_data' (BYTEA) à la table user_profiles...")
                db.session.execute(text("ALTER TABLE user_profiles ADD COLUMN cover_data BYTEA;"))
                db.session.commit()
                logger.info("✅ Colonne 'cover_data' ajoutée avec succès")
            else:
                logger.info("✅ Colonne 'cover_data' déjà présente")
            
            if 'cover_mime_type' not in column_names:
                logger.info("🔄 Migration: Ajout de la colonne 'cover_mime_type' à la table user_profiles...")
                db.session.execute(text("ALTER TABLE user_profiles ADD COLUMN cover_mime_type VARCHAR(50);"))
                db.session.commit()
                logger.info("✅ Colonne 'cover_mime_type' ajoutée avec succès")
            else:
                logger.info("✅ Colonne 'cover_mime_type' déjà présente")
        
        # ============================================================
        # MIGRATION: Ajouter la colonne is_restricted à users
        # ============================================================
        if 'users' in tables:
            columns = inspector.get_columns('users')
            column_names = [col['name'] for col in columns]
            
            if 'is_restricted' not in column_names:
                logger.info("🔄 Migration: Ajout de la colonne 'is_restricted' à la table users...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN is_restricted BOOLEAN DEFAULT FALSE;"))
                db.session.commit()
                logger.info("✅ Colonne 'is_restricted' ajoutée")
        
        # ============================================================
        # MIGRATION: Ajouter la colonne preferred_generation_level
        # ============================================================
        if 'users' in tables:
            columns = inspector.get_columns('users')
            column_names = [col['name'] for col in columns]
            
            if 'preferred_generation_level' not in column_names:
                logger.info("🔄 Migration: Ajout de la colonne 'preferred_generation_level' à la table users...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN preferred_generation_level VARCHAR(20) DEFAULT 'fast';"))
                db.session.commit()
                logger.info("✅ Colonne 'preferred_generation_level' ajoutée avec succès")
            else:
                logger.info("✅ Colonne 'preferred_generation_level' déjà présente")
        
        # ============================================================
        # MIGRATION: Ajouter la colonne is_official à shared_repositories
        # ============================================================
        if 'shared_repositories' in tables:
            columns = inspector.get_columns('shared_repositories')
            column_names = [col['name'] for col in columns]
            
            if 'is_official' not in column_names:
                logger.info("🔄 Migration: Ajout de la colonne 'is_official' à shared_repositories...")
                db.session.execute(text("ALTER TABLE shared_repositories ADD COLUMN is_official BOOLEAN DEFAULT FALSE;"))
                db.session.commit()
                logger.info("✅ Colonne 'is_official' ajoutée")
            
            for col in columns:
                if col['name'] == 'user_id' and col.get('nullable') == False:
                    logger.info("🔄 Migration: Modification de user_id pour accepter NULL...")
                    db.session.execute(text("ALTER TABLE shared_repositories ALTER COLUMN user_id DROP NOT NULL;"))
                    db.session.commit()
                    logger.info("✅ user_id modifié pour accepter NULL")
        
        # ============================================================
        # MIGRATION: Créer la table contact_messages
        # ============================================================
        if 'contact_messages' not in tables:
            logger.info("🔄 Migration: Création de la table 'contact_messages'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS contact_messages (
                    id SERIAL PRIMARY KEY,
                    name VARCHAR(255) NOT NULL,
                    email VARCHAR(255) NOT NULL,
                    subject VARCHAR(255) NOT NULL,
                    message TEXT NOT NULL,
                    status VARCHAR(50) DEFAULT 'unread',
                    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    ip_address VARCHAR(45),
                    user_agent TEXT,
                    created_at TIMESTAMP DEFAULT NOW(),
                    read_at TIMESTAMP,
                    replied_at TIMESTAMP,
                    admin_notes TEXT
                )
            """))
            db.session.commit()
            logger.info("✅ Table 'contact_messages' créée")
            
            db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_contact_email ON contact_messages(email);"))
            db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_contact_status ON contact_messages(status);"))
            db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_contact_created ON contact_messages(created_at);"))
            db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_contact_user ON contact_messages(user_id);"))
            db.session.commit()
            logger.info("✅ Index de la table contact_messages créés")
        
        # ============================================================
        # MIGRATIONS POUR LES TABLES API PROVIDERS
        # ============================================================
        
        if 'api_providers' not in tables:
            logger.info("🔄 Migration: Création de la table 'api_providers'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS api_providers (
                    id SERIAL PRIMARY KEY,
                    name VARCHAR(50) UNIQUE NOT NULL,
                    display_name VARCHAR(100) NOT NULL,
                    base_url VARCHAR(255) NOT NULL,
                    default_model VARCHAR(100) NOT NULL,
                    is_active BOOLEAN DEFAULT TRUE,
                    priority INTEGER DEFAULT 10,
                    description TEXT,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                )
            """))
            db.session.commit()
            logger.info("✅ Table 'api_providers' créée")
        
        if 'api_provider_keys' not in tables:
            logger.info("🔄 Migration: Création de la table 'api_provider_keys'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS api_provider_keys (
                    id SERIAL PRIMARY KEY,
                    provider_id INTEGER NOT NULL REFERENCES api_providers(id) ON DELETE CASCADE,
                    key_encrypted TEXT NOT NULL,
                    key_iv VARCHAR(64) NOT NULL,
                    is_active BOOLEAN DEFAULT TRUE,
                    expires_at TIMESTAMP,
                    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    created_at TIMESTAMP DEFAULT NOW(),
                    last_used TIMESTAMP,
                    usage_count INTEGER DEFAULT 0
                )
            """))
            db.session.commit()
            logger.info("✅ Table 'api_provider_keys' créée")
        
        if 'model_fallback_chain' not in tables:
            logger.info("🔄 Migration: Création de la table 'model_fallback_chain'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS model_fallback_chain (
                    id SERIAL PRIMARY KEY,
                    provider_id INTEGER NOT NULL REFERENCES api_providers(id) ON DELETE CASCADE,
                    position INTEGER NOT NULL UNIQUE,
                    is_enabled BOOLEAN DEFAULT TRUE,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                )
            """))
            db.session.commit()
            logger.info("✅ Table 'model_fallback_chain' créée")
        
        if 'api_usage_logs' not in tables:
            logger.info("🔄 Migration: Création de la table 'api_usage_logs'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS api_usage_logs (
                    id SERIAL PRIMARY KEY,
                    provider_id INTEGER REFERENCES api_providers(id) ON DELETE SET NULL,
                    provider_name VARCHAR(50) NOT NULL,
                    model_used VARCHAR(100) NOT NULL,
                    success BOOLEAN DEFAULT TRUE,
                    response_time_ms INTEGER,
                    error_message TEXT,
                    tokens_used INTEGER,
                    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    feature VARCHAR(50),
                    created_at TIMESTAMP DEFAULT NOW()
                )
            """))
            db.session.commit()
            logger.info("✅ Table 'api_usage_logs' créée")
        
        # Insérer les providers par défaut
        db.session.execute(text("""
            INSERT INTO api_providers (name, display_name, base_url, default_model, is_active, priority)
            VALUES 
                ('openrouter', 'OpenRouter', 'https://openrouter.ai/api/v1', 'openrouter/free', true, 1),
                ('openai', 'OpenAI', 'https://api.openai.com/v1', 'gpt-3.5-turbo', true, 2),
                ('anthropic', 'Anthropic Claude', 'https://api.anthropic.com/v1', 'claude-3-haiku-20240307', true, 3),
                ('deepseek', 'DeepSeek', 'https://api.deepseek.com/v1', 'deepseek-chat', true, 4),
                ('groq', 'Groq', 'https://api.groq.com/openai/v1', 'llama3-70b-8192', true, 5)
            ON CONFLICT (name) DO NOTHING
        """))
        db.session.commit()
        
        # Configurer la fallback chain par défaut
        db.session.execute(text("""
            INSERT INTO model_fallback_chain (provider_id, position, is_enabled)
            SELECT id, 1, true FROM api_providers WHERE name = 'openrouter'
            UNION ALL
            SELECT id, 2, true FROM api_providers WHERE name = 'openai'
            UNION ALL
            SELECT id, 3, true FROM api_providers WHERE name = 'anthropic'
            UNION ALL
            SELECT id, 4, true FROM api_providers WHERE name = 'deepseek'
            UNION ALL
            SELECT id, 5, true FROM api_providers WHERE name = 'groq'
            ON CONFLICT (position) DO NOTHING
        """))
        db.session.commit()
        
        # Créer les index
        db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_api_logs_provider ON api_usage_logs(provider_id);"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_api_logs_created ON api_usage_logs(created_at);"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_api_logs_success ON api_usage_logs(success);"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_fallback_position ON model_fallback_chain(position);"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_fallback_provider ON model_fallback_chain(provider_id);"))
        db.session.commit()
        
        # ============================================================
        # MIGRATION: Créer la table authorized_admins
        # ============================================================
        if 'authorized_admins' not in tables:
            logger.info("🔄 Migration: Création de la table 'authorized_admins'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS authorized_admins (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    email VARCHAR(255) NOT NULL,
                    added_by INTEGER REFERENCES users(id),
                    added_at TIMESTAMP DEFAULT NOW(),
                    is_active BOOLEAN DEFAULT TRUE,
                    UNIQUE(user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_auth_admin_email ON authorized_admins(email);
                CREATE INDEX IF NOT EXISTS idx_auth_admin_user ON authorized_admins(user_id);
                CREATE INDEX IF NOT EXISTS idx_auth_admin_active ON authorized_admins(is_active);
            """))
            db.session.commit()
            logger.info("✅ Table 'authorized_admins' créée")
        
        # ============================================================
        # MIGRATION: Ajouter la colonne vip_activated_at à subscriptions
        # ============================================================
        if 'subscriptions' in tables:
            columns = inspector.get_columns('subscriptions')
            has_vip_column = any(col['name'] == 'vip_activated_at' for col in columns)
            if not has_vip_column:
                logger.info("🔄 Migration: Ajout de la colonne 'vip_activated_at' à la table subscriptions...")
                db.session.execute(text("ALTER TABLE subscriptions ADD COLUMN vip_activated_at TIMESTAMP;"))
                db.session.commit()
                logger.info("✅ Colonne 'vip_activated_at' ajoutée avec succès")
        
        # ============================================================
        # MIGRATION: Créer la table notifications
        # ============================================================
        if 'notifications' not in tables:
            logger.info("🔄 Migration: Création de la table 'notifications'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS notifications (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    type VARCHAR(50) NOT NULL,
                    title VARCHAR(255) NOT NULL,
                    message TEXT NOT NULL,
                    link VARCHAR(500),
                    extra_data JSONB DEFAULT '{}',
                    is_read BOOLEAN DEFAULT FALSE,
                    created_at TIMESTAMP DEFAULT NOW(),
                    read_at TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id);
                CREATE INDEX IF NOT EXISTS idx_notif_user_read ON notifications(user_id, is_read);
                CREATE INDEX IF NOT EXISTS idx_notif_created ON notifications(created_at);
                CREATE INDEX IF NOT EXISTS idx_notif_type ON notifications(type);
            """))
            db.session.commit()
            logger.info("✅ Table 'notifications' créée avec succès")
        else:
            logger.info("✅ Table 'notifications' déjà présente")
        
        # ============================================================
        # CORRECTION: Migration pour corriger metadata en extra_data
        # ============================================================
        if 'notifications' in tables:
            columns = inspector.get_columns('notifications')
            column_names = [col['name'] for col in columns]
            if 'metadata' in column_names and 'extra_data' in column_names:
                logger.info("🔄 Migration: Les colonnes metadata et extra_data existent toutes les deux. Migration des données...")
                db.session.execute(text("""
                    UPDATE notifications 
                    SET extra_data = metadata 
                    WHERE extra_data IS NULL OR extra_data = '{}'
                """))
                db.session.commit()
                logger.info("✅ Données migrées de metadata vers extra_data")
                try:
                    logger.info("🔄 Migration: Suppression de la colonne metadata...")
                    db.session.execute(text("ALTER TABLE notifications DROP COLUMN metadata;"))
                    db.session.commit()
                    logger.info("✅ Colonne metadata supprimée avec succès")
                except Exception as drop_error:
                    logger.info(f"ℹ️ Suppression de metadata non nécessaire: {drop_error}")
            elif 'metadata' in column_names and 'extra_data' not in column_names:
                logger.info("🔄 Migration: Renommage de metadata en extra_data...")
                db.session.execute(text("ALTER TABLE notifications RENAME COLUMN metadata TO extra_data;"))
                db.session.commit()
                logger.info("✅ Colonne metadata renommée en extra_data")
        
        # ============================================================
        # MIGRATION: Ajouter la colonne assigned_email à vip_codes
        # ============================================================
        if 'vip_codes' in tables:
            columns = inspector.get_columns('vip_codes')
            column_names = [col['name'] for col in columns]
            if 'assigned_email' not in column_names:
                logger.info("🔄 Migration: Ajout de la colonne 'assigned_email' à la table vip_codes...")
                db.session.execute(text("ALTER TABLE vip_codes ADD COLUMN assigned_email VARCHAR(255);"))
                db.session.commit()
                logger.info("✅ Colonne 'assigned_email' ajoutée avec succès")
                db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_vip_assigned_email ON vip_codes(assigned_email);"))
                db.session.commit()
                logger.info("✅ Index 'idx_vip_assigned_email' créé")
            else:
                logger.info("✅ Colonne 'assigned_email' déjà présente dans vip_codes")
        
        # ============================================================
        # MIGRATION: Créer la table generation_tasks
        # ============================================================
        if 'generation_tasks' not in tables:
            logger.info("🔄 Migration: Création de la table 'generation_tasks'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS generation_tasks (
                    id SERIAL PRIMARY KEY,
                    task_uuid VARCHAR(36) UNIQUE NOT NULL,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    conversation_id VARCHAR(255) NOT NULL,
                    prompt TEXT NOT NULL,
                    generated_text TEXT,
                    chunk_index INTEGER NOT NULL DEFAULT 0,
                    total_chunks INTEGER,
                    chunk_size_tokens INTEGER NOT NULL DEFAULT 1000,
                    model_used VARCHAR(100),
                    generation_level VARCHAR(20) DEFAULT 'fast',
                    temperature FLOAT DEFAULT 0.7,
                    max_tokens_total INTEGER,
                    status VARCHAR(50) NOT NULL DEFAULT 'pending',
                    error_message TEXT,
                    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
                    started_at TIMESTAMP,
                    paused_at TIMESTAMP,
                    completed_at TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_generation_user ON generation_tasks(user_id);
                CREATE INDEX IF NOT EXISTS idx_generation_conversation ON generation_tasks(conversation_id);
                CREATE INDEX IF NOT EXISTS idx_generation_status ON generation_tasks(status);
            """))
            db.session.commit()
            logger.info("✅ Table 'generation_tasks' créée avec succès")
        else:
            logger.info("✅ Table 'generation_tasks' déjà présente")

        # ============================================================
        # MIGRATION: Créer les tables de messagerie directe
        # ============================================================
        if 'direct_conversations' not in tables:
            logger.info("🔄 Migration: Création de la table 'direct_conversations'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS direct_conversations (
                    id SERIAL PRIMARY KEY,
                    conversation_uuid VARCHAR(36) UNIQUE NOT NULL,
                    participant1_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    participant2_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    last_message_preview VARCHAR(255),
                    last_message_at TIMESTAMP,
                    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
                    participant1_last_read_at TIMESTAMP,
                    participant2_last_read_at TIMESTAMP,
                    participant1_deleted BOOLEAN DEFAULT FALSE,
                    participant2_deleted BOOLEAN DEFAULT FALSE
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_dm_conversation_participants ON direct_conversations(participant1_id, participant2_id);
                CREATE INDEX IF NOT EXISTS idx_dm_conversation_updated ON direct_conversations(updated_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'direct_conversations' créée avec succès")

        if 'direct_messages' not in tables:
            logger.info("🔄 Migration: Création de la table 'direct_messages'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS direct_messages (
                    id SERIAL PRIMARY KEY,
                    conversation_id INTEGER NOT NULL REFERENCES direct_conversations(id) ON DELETE CASCADE,
                    sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    content TEXT NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_dm_conversation ON direct_messages(conversation_id);
                CREATE INDEX IF NOT EXISTS idx_dm_sender ON direct_messages(sender_id);
                CREATE INDEX IF NOT EXISTS idx_dm_created ON direct_messages(created_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'direct_messages' créée avec succès")
        
        # ============================================================
        # MIGRATION: Créer la table call_sessions
        # ============================================================
        if 'call_sessions' not in tables:
            logger.info("🔄 Migration: Création de la table 'call_sessions'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS call_sessions (
                    id SERIAL PRIMARY KEY,
                    session_uuid VARCHAR(36) UNIQUE NOT NULL,
                    caller_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    callee_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    status VARCHAR(20) DEFAULT 'ringing',
                    call_type VARCHAR(20) DEFAULT 'video',
                    room_name VARCHAR(255),
                    started_at TIMESTAMP,
                    ended_at TIMESTAMP,
                    duration_seconds INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_call_session_uuid ON call_sessions(session_uuid);
                CREATE INDEX IF NOT EXISTS idx_call_caller ON call_sessions(caller_id);
                CREATE INDEX IF NOT EXISTS idx_call_callee ON call_sessions(callee_id);
                CREATE INDEX IF NOT EXISTS idx_call_status ON call_sessions(status);
                CREATE INDEX IF NOT EXISTS idx_call_created ON call_sessions(created_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'call_sessions' créée avec succès")
        else:
            logger.info("✅ Table 'call_sessions' déjà présente")
        
        # ============================================================
        # 🆕🆕🆕 MIGRATION: Ajouter les colonnes manquantes à user_profiles
        # ============================================================
        if 'user_profiles' in tables:
            columns = inspector.get_columns('user_profiles')
            column_names = [col['name'] for col in columns]
            
            # Liste des colonnes à ajouter
            new_columns = {
                'show_email': 'BOOLEAN DEFAULT FALSE',
                'show_phone': 'BOOLEAN DEFAULT FALSE',
                'show_status': 'BOOLEAN DEFAULT TRUE',
                'notify_profile_views': 'BOOLEAN DEFAULT FALSE',
                'notify_connections': 'BOOLEAN DEFAULT TRUE',
                'notify_messages': 'BOOLEAN DEFAULT TRUE',
                'notify_recommendations': 'BOOLEAN DEFAULT FALSE',
                'connection_privacy': "VARCHAR(50) DEFAULT 'everyone'",
                'allow_suggestions': 'BOOLEAN DEFAULT TRUE'
            }
            
            for col_name, col_type in new_columns.items():
                if col_name not in column_names:
                    logger.info(f"🔄 Migration: Ajout de la colonne '{col_name}' à user_profiles...")
                    db.session.execute(text(f"ALTER TABLE user_profiles ADD COLUMN {col_name} {col_type};"))
                    db.session.commit()
                    logger.info(f"✅ Colonne '{col_name}' ajoutée avec succès")
                else:
                    logger.info(f"✅ Colonne '{col_name}' déjà présente")
        
        # ============================================================
        # MIGRATION: Créer la table user_skills
        # ============================================================
        if 'user_skills' not in tables:
            logger.info("🔄 Migration: Création de la table 'user_skills'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS user_skills (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    skill_name VARCHAR(100) NOT NULL,
                    endorsements_count INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW(),
                    UNIQUE(user_id, skill_name)
                );
                CREATE INDEX IF NOT EXISTS idx_skills_name ON user_skills(skill_name);
                CREATE INDEX IF NOT EXISTS idx_skills_user ON user_skills(user_id);
            """))
            db.session.commit()
            logger.info("✅ Table 'user_skills' créée")
        
        # ============================================================
        # MIGRATION: Créer la table user_experiences
        # ============================================================
        if 'user_experiences' not in tables:
            logger.info("🔄 Migration: Création de la table 'user_experiences'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS user_experiences (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    company VARCHAR(255) NOT NULL,
                    title VARCHAR(255) NOT NULL,
                    company_logo_url TEXT,
                    start_date DATE NOT NULL,
                    end_date DATE,
                    description TEXT,
                    is_current BOOLEAN DEFAULT FALSE,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_experiences_user ON user_experiences(user_id);
                CREATE INDEX IF NOT EXISTS idx_experiences_company ON user_experiences(company);
                CREATE INDEX IF NOT EXISTS idx_experiences_start_date ON user_experiences(start_date);
            """))
            db.session.commit()
            logger.info("✅ Table 'user_experiences' créée")
        
        # ============================================================
        # MIGRATION: Créer la table user_educations
        # ============================================================
        if 'user_educations' not in tables:
            logger.info("🔄 Migration: Création de la table 'user_educations'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS user_educations (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    school VARCHAR(255) NOT NULL,
                    degree VARCHAR(255),
                    field_of_study VARCHAR(255),
                    start_date DATE NOT NULL,
                    end_date DATE,
                    description TEXT,
                    is_current BOOLEAN DEFAULT FALSE,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_educations_user ON user_educations(user_id);
                CREATE INDEX IF NOT EXISTS idx_educations_school ON user_educations(school);
            """))
            db.session.commit()
            logger.info("✅ Table 'user_educations' créée")
        
        # ============================================================
        # MIGRATION: Créer la table user_recommendations
        # ============================================================
        if 'user_recommendations' not in tables:
            logger.info("🔄 Migration: Création de la table 'user_recommendations'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS user_recommendations (
                    id SERIAL PRIMARY KEY,
                    from_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    to_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    content TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_recommendations_from_user ON user_recommendations(from_user_id);
                CREATE INDEX IF NOT EXISTS idx_recommendations_to_user ON user_recommendations(to_user_id);
                CREATE INDEX IF NOT EXISTS idx_recommendations_created ON user_recommendations(created_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'user_recommendations' créée")
        
        # ============================================================
        # MIGRATION: Créer la table user_connections
        # ============================================================
        if 'user_connections' not in tables:
            logger.info("🔄 Migration: Création de la table 'user_connections'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS user_connections (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    connected_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    status VARCHAR(50) DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT NOW(),
                    accepted_at TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT NOW(),
                    UNIQUE(user_id, connected_user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_connections_user ON user_connections(user_id);
                CREATE INDEX IF NOT EXISTS idx_connections_connected ON user_connections(connected_user_id);
                CREATE INDEX IF NOT EXISTS idx_connections_status ON user_connections(status);
            """))
            db.session.commit()
            logger.info("✅ Table 'user_connections' créée")
        
        # ============================================================
        # MIGRATION: Ajouter les colonnes avatar_data et cover_data si nécessaire
        # ============================================================
        # Déjà fait au début de la fonction
        
    except Exception as e:
        logger.warning(f"⚠️ Erreur lors des migrations: {e}")


# Import pour les logs dans les migrations
import logging
logger = logging.getLogger(__name__)
import os

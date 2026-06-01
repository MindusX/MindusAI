"""
Modèles SQLAlchemy pour Mindus Forge
Définit la structure des tables PostgreSQL pour l'application
Version avec gestion des sessions de chat et compatibilité existante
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
    
    # Identifiants
    id = db.Column(db.Integer, primary_key=True)
    
    # Informations d'identification
    email = db.Column(db.String(255), default='')
    custom_email = db.Column(db.String(255), default='')
    email_configured = db.Column(db.Boolean, default=False)
    
    # Profil utilisateur
    name = db.Column(db.String(255), default='')
    username = db.Column(db.String(255), default='')
    
    # Informations de connexion OAuth
    platform = db.Column(db.String(50), default='')
    platform_id = db.Column(db.String(255), default='')
    avatar_url = db.Column(db.Text, default='')
    profile_url = db.Column(db.Text, default='')
    access_token = db.Column(db.Text, default='')
    refresh_token = db.Column(db.Text, default='')
    
    # Statut du compte
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_login = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Paramètres de profil (settings)
    bio = db.Column(db.Text, default='')
    website = db.Column(db.String(255), default='')
    company = db.Column(db.String(255), default='')
    location = db.Column(db.String(255), default='')
    phone = db.Column(db.String(50), default='')
    
    # Préférences de notification
    email_notifications = db.Column(db.Boolean, default=True)
    push_notifications = db.Column(db.Boolean, default=True)
    
    # Préférences d'IA et d'interface
    default_model = db.Column(db.String(100), default='openrouter/free')
    theme = db.Column(db.String(50), default='light')
    language = db.Column(db.String(10), default='en')
    code_editor_theme = db.Column(db.String(50), default='vs-dark')
    auto_save = db.Column(db.Boolean, default=True)
    max_tokens = db.Column(db.Integer, default=4096)
    temperature = db.Column(db.Float, default=0.7)
    
    # Relations
    api_keys = db.relationship('ApiKey', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    chat_sessions = db.relationship('ChatSession', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    chat_messages = db.relationship('ChatMessage', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    forge_tasks = db.relationship('ForgeTask', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    
    def to_dict(self):
        """Convertit l'objet User en dictionnaire (compatible avec l'ancien format Baserow)"""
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
            'Profil_URL': self.profile_url,
            'Access_Token': self.access_token,
            'Refresh_Token': self.refresh_token,
            'Est_Actif': self.is_active,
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
        """Convertit l'objet ApiKey en dictionnaire (compatible avec l'ancien format Baserow)"""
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
    
    # Relations
    messages = db.relationship('ChatMessage', backref='session', lazy='dynamic', cascade='all, delete-orphan', order_by='ChatMessage.created_at')
    
    # Index pour optimiser les requêtes
    __table_args__ = (
        db.Index('idx_chat_session_user', 'user_id'),
        db.Index('idx_chat_session_active', 'is_active'),
        db.Index('idx_chat_session_updated', 'updated_at'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        """Convertit l'objet ChatSession en dictionnaire"""
        return {
            'id': self.id,
            'session_uuid': self.session_uuid,
            'user_id': self.user_id,
            'title': self.title,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'message_count': ChatMessage.query.filter_by(conversation_id=self.session_uuid).count()
        }
    
    def __repr__(self):
        return f'<ChatSession {self.id}: {self.title} (user {self.user_id})>'


class ChatMessage(db.Model):
    """Modèle des messages de chat - Structure existante avec user_id et conversation_id"""
    __tablename__ = 'chat_messages'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    conversation_id = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(50), nullable=False)  # 'user' ou 'assistant'
    content = db.Column(db.Text, default='')
    files_data = db.Column(db.Text, default='')  # JSON string of attached files
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Index pour optimiser les requêtes
    __table_args__ = (
        db.Index('idx_chat_user_conv', 'user_id', 'conversation_id'),
        db.Index('idx_chat_timestamp', 'timestamp'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        """Convertit l'objet ChatMessage en dictionnaire"""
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
    
    # Informations de la tâche
    project_name = db.Column(db.String(255), nullable=True)
    description = db.Column(db.Text, nullable=True)
    platform = db.Column(db.String(50), nullable=False)  # github, gitlab, bitbucket
    repository_name = db.Column(db.String(255), nullable=False)
    repository_url = db.Column(db.Text, nullable=True)
    
    # Statut de la tâche
    status = db.Column(db.String(50), default='pending')  # pending, processing, completed, failed
    error_message = db.Column(db.Text, nullable=True)
    
    # Métadonnées
    files_count = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    completed_at = db.Column(db.DateTime, nullable=True)
    
    # Index pour optimiser les requêtes
    __table_args__ = (
        db.Index('idx_forge_task_user', 'user_id'),
        db.Index('idx_forge_task_status', 'status'),
        db.Index('idx_forge_task_created', 'created_at'),
        {'extend_existing': True}
    )
    
    def to_dict(self):
        """Convertit l'objet ForgeTask en dictionnaire"""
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

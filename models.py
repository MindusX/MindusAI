"""
Modèles SQLAlchemy pour Mindus Forge
Définit la structure des tables PostgreSQL pour l'application
"""

from flask_sqlalchemy import SQLAlchemy
from datetime import datetime

# Initialisation de l'instance SQLAlchemy
db = SQLAlchemy()


class User(db.Model):
    """Modèle utilisateur - Table principale des comptes"""
    __tablename__ = 'users'
    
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
    chat_messages = db.relationship('ChatMessage', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    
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


class ChatMessage(db.Model):
    """Modèle des messages de chat"""
    __tablename__ = 'chat_messages'
    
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
    )
    
    def to_dict(self):
        """Convertit l'objet ChatMessage en dictionnaire (compatible avec l'ancien format Baserow)"""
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

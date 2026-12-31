"""
models_api.py - Modèles pour la configuration API, les dépôts partagés, les tokens personnels
"""

from encrypted_types import EncryptedText
from datetime import datetime
from models_core import db


class ApiProvider(db.Model):
    """Table des fournisseurs d'API."""
    __tablename__ = 'api_providers'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)
    display_name = db.Column(db.String(100), nullable=False)
    base_url = db.Column(db.String(255), nullable=False)
    default_model = db.Column(db.String(100), nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    priority = db.Column(db.Integer, default=10)
    description = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    api_keys = db.relationship('ApiProviderKey', backref='provider', lazy='dynamic', cascade='all, delete-orphan')
    
    def to_dict(self):
        return {
            'id': self.id, 'name': self.name, 'display_name': self.display_name,
            'base_url': self.base_url, 'default_model': self.default_model,
            'is_active': self.is_active, 'priority': self.priority,
            'description': self.description,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'has_active_key': any(k.is_active for k in self.api_keys) if self.api_keys else False
        }
    
    def __repr__(self):
        return f'<ApiProvider {self.name}>'


class ApiProviderKey(db.Model):
    """Table des clés API chiffrées pour les providers."""
    __tablename__ = 'api_provider_keys'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    provider_id = db.Column(db.Integer, db.ForeignKey('api_providers.id', ondelete='CASCADE'), nullable=False)
    key_encrypted = db.Column(db.Text, nullable=False)
    key_iv = db.Column(db.String(64), nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    expires_at = db.Column(db.DateTime, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_used = db.Column(db.DateTime, nullable=True)
    usage_count = db.Column(db.Integer, default=0)
    
    creator = db.relationship('User', foreign_keys=[created_by])
    
    def to_dict(self, include_key=False):
        result = {
            'id': self.id, 'provider_id': self.provider_id, 'is_active': self.is_active,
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
    """Table pour configurer la chaîne de fallback entre providers."""
    __tablename__ = 'model_fallback_chain'
    __table_args__ = (
        db.UniqueConstraint('position', name='unique_fallback_position'),
        db.Index('idx_fallback_position', 'position'),
        db.Index('idx_fallback_provider', 'provider_id'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    provider_id = db.Column(db.Integer, db.ForeignKey('api_providers.id', ondelete='CASCADE'), nullable=False)
    position = db.Column(db.Integer, nullable=False)
    is_enabled = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    provider = db.relationship('ApiProvider')
    
    def to_dict(self):
        return {
            'id': self.id, 'provider_id': self.provider_id,
            'provider_name': self.provider.name if self.provider else None,
            'provider_display_name': self.provider.display_name if self.provider else None,
            'position': self.position, 'is_enabled': self.is_enabled
        }
    
    def __repr__(self):
        return f'<ModelFallbackChain position={self.position} provider_id={self.provider_id}>'


class ApiUsageLog(db.Model):
    """Table pour journaliser les appels API."""
    __tablename__ = 'api_usage_logs'
    __table_args__ = (
        db.Index('idx_api_logs_provider', 'provider_id'),
        db.Index('idx_api_logs_created', 'created_at'),
        db.Index('idx_api_logs_success', 'success'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    provider_id = db.Column(db.Integer, db.ForeignKey('api_providers.id', ondelete='SET NULL'), nullable=True)
    provider_name = db.Column(db.String(50), nullable=False)
    model_used = db.Column(db.String(100), nullable=False)
    success = db.Column(db.Boolean, default=True)
    response_time_ms = db.Column(db.Integer, nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    tokens_used = db.Column(db.Integer, nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    feature = db.Column(db.String(50), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def to_dict(self):
        return {
            'id': self.id, 'provider_name': self.provider_name,
            'model_used': self.model_used, 'success': self.success,
            'response_time_ms': self.response_time_ms, 'error_message': self.error_message,
            'tokens_used': self.tokens_used, 'feature': self.feature,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }
    
    def __repr__(self):
        return f'<ApiUsageLog provider={self.provider_name} success={self.success}>'


class SharedRepository(db.Model):
    """Modèle pour les dépôts publics partagés dans l'Explore Hub."""
    __tablename__ = 'shared_repositories'
    __table_args__ = (
        db.Index('idx_shared_repo_user', 'user_id'),
        db.Index('idx_shared_repo_platform', 'platform'),
        db.Index('idx_shared_repo_tech_stack', 'tech_stack'),
        db.Index('idx_shared_repo_created', 'created_at'),
        db.Index('idx_shared_repo_official', 'is_official'),
        db.UniqueConstraint('repo_name', 'platform', name='unique_repo_platform'),
        {'extend_existing': True}
    )
    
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
    
    def to_dict(self):
        result = {
            'id': self.id, 'user_id': self.user_id, 'is_official': self.is_official,
            'repo_name': self.repo_name, 'platform': self.platform,
            'html_url': self.html_url, 'clone_url': self.clone_url,
            'description': self.description, 'tech_stack': self.tech_stack,
            'files_count': self.files_count, 'is_indexed_for_ai': self.is_indexed_for_ai,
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
    """Modèle pour les tokens personnels (PAT)."""
    __tablename__ = 'user_personal_tokens'
    __table_args__ = (
        db.Index('idx_pat_user_platform', 'user_id', 'platform'),
        db.UniqueConstraint('user_id', 'platform', name='unique_user_platform_pat'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    platform = db.Column(db.String(50), nullable=False)
    token = db.Column(EncryptedText, default='')   # chiffré en base
    scopes = db.Column(db.Text, default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_used = db.Column(db.DateTime, nullable=True)
    
    def to_dict(self):
        return {
            'id': self.id, 'user_id': self.user_id, 'platform': self.platform,
            'scopes': self.scopes,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'last_used': self.last_used.isoformat() if self.last_used else None,
            'has_token': bool(self.token)
        }
    
    def __repr__(self):
        return f'<UserPersonalToken user={self.user_id} platform={self.platform}>'

"""
profile_pro_models.py - Modèles du profil avancé (style Facebook / LinkedIn)

Nouvelles tables (créées automatiquement par db.create_all() puis vérifiées
par migrations.py) :
    - user_certifications : licences et certifications
    - user_languages      : langues parlées + niveau
    - user_awards         : distinctions et récompenses
    - user_projects       : projets du portfolio (avec lien)
    - user_links          : liens (site web, GitHub, LinkedIn, réseaux sociaux...)
    - user_follows        : abonnés / abonnements (« Suivre »)
    - user_profile_views  : vues de profil (1 ligne par visiteur et par jour)

Toutes les tables sont liées à users.id avec ON DELETE CASCADE.
"""

from datetime import datetime
from models_core import db


def _iso(value):
    return value.isoformat() if value else None


# Niveaux de langue (même échelle que LinkedIn)
LANGUAGE_LEVELS = (
    'elementary',            # Notions
    'limited_working',       # Capacité professionnelle limitée
    'professional_working',  # Capacité professionnelle
    'full_professional',     # Capacité professionnelle complète
    'native',                # Langue maternelle ou bilingue
)

# Types de liens reconnus (sert à choisir l'icône côté interface)
LINK_KINDS = (
    'website', 'portfolio', 'github', 'gitlab', 'bitbucket', 'linkedin',
    'twitter', 'facebook', 'instagram', 'youtube', 'tiktok', 'whatsapp',
    'telegram', 'discord', 'other',
)


class UserCertification(db.Model):
    """Licences et certifications d'un utilisateur."""
    __tablename__ = 'user_certifications'
    __table_args__ = (
        db.Index('idx_certifications_user', 'user_id'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    issuer = db.Column(db.String(255), nullable=True)
    issue_date = db.Column(db.Date, nullable=True)
    expiry_date = db.Column(db.Date, nullable=True)
    credential_id = db.Column(db.String(255), nullable=True)
    credential_url = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id, 'name': self.name, 'issuer': self.issuer,
            'issue_date': _iso(self.issue_date), 'expiry_date': _iso(self.expiry_date),
            'credential_id': self.credential_id, 'credential_url': self.credential_url,
        }


class UserLanguage(db.Model):
    """Langues parlées par un utilisateur."""
    __tablename__ = 'user_languages'
    __table_args__ = (
        db.UniqueConstraint('user_id', 'language', name='unique_user_language'),
        db.Index('idx_languages_user', 'user_id'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    language = db.Column(db.String(80), nullable=False)
    proficiency = db.Column(db.String(30), default='professional_working')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {'id': self.id, 'language': self.language, 'proficiency': self.proficiency}


class UserAward(db.Model):
    """Distinctions et récompenses."""
    __tablename__ = 'user_awards'
    __table_args__ = (
        db.Index('idx_awards_user', 'user_id'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    issuer = db.Column(db.String(255), nullable=True)
    issue_date = db.Column(db.Date, nullable=True)
    description = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id, 'title': self.title, 'issuer': self.issuer,
            'issue_date': _iso(self.issue_date), 'description': self.description,
        }


class UserProject(db.Model):
    """Projets du portfolio (saisis à la main, en plus des projets générés par Forge)."""
    __tablename__ = 'user_projects'
    __table_args__ = (
        db.Index('idx_user_projects_user', 'user_id'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=True)
    url = db.Column(db.Text, nullable=True)
    start_date = db.Column(db.Date, nullable=True)
    end_date = db.Column(db.Date, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id, 'title': self.title, 'description': self.description,
            'url': self.url, 'start_date': _iso(self.start_date), 'end_date': _iso(self.end_date),
        }


class UserLink(db.Model):
    """Liens affichés dans la section « Liens » du profil."""
    __tablename__ = 'user_links'
    __table_args__ = (
        db.Index('idx_user_links_user', 'user_id'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    label = db.Column(db.String(100), nullable=True)
    url = db.Column(db.Text, nullable=False)
    kind = db.Column(db.String(30), default='website')
    position = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {'id': self.id, 'label': self.label, 'url': self.url, 'kind': self.kind}


class UserFollow(db.Model):
    """Abonnement : follower_id suit followed_id."""
    __tablename__ = 'user_follows'
    __table_args__ = (
        db.UniqueConstraint('follower_id', 'followed_id', name='unique_user_follow'),
        db.Index('idx_follows_follower', 'follower_id'),
        db.Index('idx_follows_followed', 'followed_id'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    follower_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    followed_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class UserProfileView(db.Model):
    """Une vue de profil par visiteur et par jour (sert aux statistiques du propriétaire)."""
    __tablename__ = 'user_profile_views'
    __table_args__ = (
        db.UniqueConstraint('viewer_id', 'viewed_user_id', 'viewed_on', name='unique_profile_view_per_day'),
        db.Index('idx_profile_views_viewed', 'viewed_user_id', 'viewed_on'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    viewer_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    viewed_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    viewed_on = db.Column(db.Date, nullable=False, default=lambda: datetime.utcnow().date())
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


PRO_TABLE_MODELS = (
    UserCertification, UserLanguage, UserAward, UserProject,
    UserLink, UserFollow, UserProfileView,
)

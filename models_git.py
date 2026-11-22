"""
models_git.py
=============
Connexion à UNE plateforme Git (GitHub, GitLab ou Bitbucket) par utilisateur.

  - Une ligne par utilisateur au maximum (user_id UNIQUE) : pour en connecter une autre, il faut d'abord déconnecter la première.
  - Un compte Git ne peut être lié qu'à UN seul compte Mindus ((provider, provider_user_id) UNIQUE).
  - Les jetons sont stockés CHIFFRÉS (voir git_connection.py), jamais en clair.
"""
from datetime import datetime

from models_core import db


class GitConnection(db.Model):
    __tablename__ = 'git_connections'
    __table_args__ = (
        db.UniqueConstraint('user_id', name='uq_git_connections_user'),
        db.UniqueConstraint('provider', 'provider_user_id', name='uq_git_connections_identity'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    provider = db.Column(db.String(20), nullable=False)               # github | gitlab | bitbucket
    provider_user_id = db.Column(db.String(120), nullable=False)
    provider_username = db.Column(db.String(200), nullable=True)
    provider_name = db.Column(db.String(200), nullable=True)
    avatar_url = db.Column(db.String(500), nullable=True)
    access_token_enc = db.Column(db.Text, nullable=False)
    refresh_token_enc = db.Column(db.Text, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=True)                # GitLab / Bitbucket : jeton de courte durée
    scopes = db.Column(db.Text, nullable=True)
    connected_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)

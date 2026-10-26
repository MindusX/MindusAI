"""
twofa_models.py - Modèle SQLAlchemy pour l'authentification à deux facteurs (TOTP).

Table dédiée `user_two_factor` (1 ligne par utilisateur) :
    - secret chiffré (Fernet, clé dérivée de SECRET_KEY)
    - codes de secours hachés
    - compteur anti-bruteforce + anti-rejeu

La table est créée automatiquement par db.create_all() au démarrage.
"""

from datetime import datetime
from models_core import db


class UserTwoFactor(db.Model):
    __tablename__ = 'user_two_factor'
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id', ondelete='CASCADE'),
        unique=True,
        nullable=False,
        index=True,
    )

    # Secret TOTP chiffré (jamais stocké en clair)
    secret_encrypted = db.Column(db.Text, nullable=False)

    # False tant que l'utilisateur n'a pas confirmé avec un 1er code valide
    is_enabled = db.Column(db.Boolean, default=False, nullable=False)

    # JSON : liste de hash werkzeug des codes de secours restants
    backup_codes_json = db.Column(db.Text, default='[]')

    # Anti-rejeu : dernier "time step" TOTP accepté
    last_used_step = db.Column(db.BigInteger, default=0)

    # Anti-bruteforce
    failed_attempts = db.Column(db.Integer, default=0)
    locked_until = db.Column(db.DateTime, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    enabled_at = db.Column(db.DateTime, nullable=True)

    def __repr__(self):
        return f'<UserTwoFactor user={self.user_id} enabled={self.is_enabled}>'

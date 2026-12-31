"""
plugins_models.py
=================
Modèles SQLAlchemy pour le système de plugins Mindus Forge.

Tables créées :
  - plugin_catalog          : catalogue statique des plateformes disponibles
  - user_plugin_connections : connexions utilisateur ↔ plateforme (tokens, metadata)

⚠️ IMPORTANT :
  - Les tokens sont stockés en clair dans cette version.
  - En production, CHIFFRER api_key / access_token / refresh_token
    avec API_KEY_ENCRYPTION_KEY (variable d'env déjà configurée).
  - Voir plugins_handlers.py pour les helpers de chiffrement (à venir).
"""

from encrypted_types import EncryptedText
import json
import logging
from datetime import datetime

from models import db

logger = logging.getLogger(__name__)


# ============================================================
# CATALOGUE DES PLUGINS
# ============================================================
class PluginCatalog(db.Model):
    """
    Catalogue des plugins disponibles dans Mindus Forge.
    Cette table est seedée automatiquement au démarrage à partir
    de PLUGINS_CATALOG dans plugins_config.py.

    Chaque ligne représente une plateforme externe (Vercel, Render, etc.)
    que l'utilisateur peut connecter à son compte Mindus Forge.
    """

    __tablename__ = 'plugin_catalog'

    # Identifiants
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(
        db.String(64),
        unique=True,
        nullable=False,
        index=True,
        comment="Identifiant unique (ex: 'vercel', 'render', 'github')"
    )

    # Informations affichées
    name = db.Column(db.String(128), nullable=False)
    description = db.Column(db.Text)
    category = db.Column(
        db.String(32),
        default='host',
        index=True,
        comment="'host' | 'code' | 'deploy' | 'db' | 'ci'"
    )

    # Apparence (couleurs + logo key côté frontend)
    icon_bg = db.Column(db.String(16), default='#111111')
    icon_fg = db.Column(db.String(16), default='#ffffff')
    logo_key = db.Column(
        db.String(64),
        comment="Clé du LOGOS dict côté frontend (ex: 'vercel', 'github')"
    )

    # Flags
    is_popular = db.Column(db.Boolean, default=False, index=True)
    is_active = db.Column(db.Boolean, default=True, index=True)

    # Authentification
    auth_type = db.Column(
        db.String(32),
        default='oauth',
        comment="'oauth' | 'api_key' | 'pat'"
    )
    auth_url = db.Column(db.String(512), comment="URL OAuth de la plateforme (si auth_type='oauth')")
    docs_url = db.Column(db.String(512), comment="Lien vers la doc pour créer un token")

    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # ============================================================
    # MÉTHODES UTILITAIRES
    # ============================================================
    def to_dict(self) -> dict:
        """Sérialise le plugin pour le frontend."""
        return {
            'id': self.id,
            'slug': self.slug,
            'name': self.name,
            'description': self.description,
            'category': self.category,
            'icon_bg': self.icon_bg,
            'icon_fg': self.icon_fg,
            'logo_key': self.logo_key,
            'is_popular': self.is_popular,
            'is_active': self.is_active,
            'auth_type': self.auth_type,
            'auth_url': self.auth_url,
            'docs_url': self.docs_url,
        }

    def __repr__(self):
        return f"<PluginCatalog {self.slug} ({self.name})>"


# ============================================================
# CONNEXIONS UTILISATEUR
# ============================================================
class UserPluginConnection(db.Model):
    """
    Connexion d'un utilisateur Mindus Forge à une plateforme externe.

    Stocke les credentials (tokens OAuth, API keys, PAT) + metadata
    du compte côté plateforme (username, avatar, scopes).

    Contrainte d'unicité : (user_id, plugin_slug).
    Un utilisateur ne peut avoir qu'UNE connexion active par plateforme.
    """

    __tablename__ = 'user_plugin_connections'

    # Identifiants
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True
    )
    plugin_slug = db.Column(
        db.String(64),
        nullable=False,
        index=True,
        comment="Référence au PluginCatalog.slug"
    )

    # ============================================================
    # TOKENS & CREDENTIALS
    # Chiffrés en base (token_crypto.py), en clair dans le code
    # ============================================================
    access_token = db.Column(EncryptedText, comment="Token OAuth (si auth_type='oauth')")
    refresh_token = db.Column(EncryptedText, comment="Refresh token OAuth (si supporté)")
    api_key = db.Column(EncryptedText, comment="API key / PAT (si auth_type='api_key' ou 'pat')")
    token_expires_at = db.Column(db.DateTime, comment="Expiration du token OAuth")

    # ============================================================
    # METADATA COMPTE PLATEFORME
    # ============================================================
    account_id = db.Column(db.String(128), comment="ID compte côté plateforme")
    account_name = db.Column(db.String(200), comment="@username, email ou nom")
    account_avatar = db.Column(db.String(512), comment="URL avatar côté plateforme")
    scopes = db.Column(db.String(512), comment="Scopes OAuth accordés (séparés par virgule)")

    # ============================================================
    # ÉTAT & TIMESTAMPS
    # ============================================================
    is_active = db.Column(db.Boolean, default=True, index=True)
    last_used_at = db.Column(db.DateTime, comment="Dernière utilisation du token")
    connected_at = db.Column(db.DateTime, default=datetime.utcnow)
    disconnected_at = db.Column(db.DateTime, comment="Si is_active=False, date de déconnexion")

    # ============================================================
    # CONFIG ADDITIONNELLE (JSON)
    # ============================================================
    extra_config = db.Column(
        db.Text,
        default='{}',
        comment="Config additionnelle JSON (équipes, projets par défaut, etc.)"
    )

    # ============================================================
    # CONTRAINTES
    # ============================================================
    __table_args__ = (
        db.UniqueConstraint(
            'user_id', 'plugin_slug',
            name='uq_user_plugin'
        ),
    )

    # ============================================================
    # MÉTHODES UTILITAIRES
    # ============================================================
    def get_extra_config(self) -> dict:
        """Parse extra_config depuis JSON string."""
        try:
            return json.loads(self.extra_config or '{}')
        except (json.JSONDecodeError, TypeError):
            logger.warning(f"extra_config invalide pour connection {self.id}")
            return {}

    def set_extra_config(self, data: dict) -> None:
        """Sérialise un dict en JSON string."""
        try:
            self.extra_config = json.dumps(data or {})
        except (TypeError, ValueError) as e:
            logger.error(f"Erreur serialisation extra_config: {e}")
            self.extra_config = '{}'

    def is_token_expired(self) -> bool:
        """Retourne True si le token OAuth est expiré."""
        if not self.token_expires_at:
            return False
        return datetime.utcnow() >= self.token_expires_at

    def is_expiring_soon(self, threshold_seconds: int = 300) -> bool:
        """Retourne True si le token expire dans moins de `threshold_seconds`."""
        if not self.token_expires_at:
            return False
        from datetime import timedelta
        return datetime.utcnow() >= (self.token_expires_at - timedelta(seconds=threshold_seconds))

    def touch(self) -> None:
        """Met à jour last_used_at."""
        self.last_used_at = datetime.utcnow()

    def to_dict(self, include_secrets: bool = False) -> dict:
        """
        Sérialise la connexion pour le frontend.

        Args:
            include_secrets: Si True, inclut les tokens (⚠️ usage interne uniquement).
        """
        d = {
            'id': self.id,
            'user_id': self.user_id,
            'plugin_slug': self.plugin_slug,
            'account_id': self.account_id,
            'account_name': self.account_name,
            'account_avatar': self.account_avatar,
            'scopes': self.scopes,
            'is_active': self.is_active,
            'is_expired': self.is_token_expired(),
            'last_used_at': self.last_used_at.isoformat() if self.last_used_at else None,
            'connected_at': self.connected_at.isoformat() if self.connected_at else None,
            'extra_config': self.get_extra_config(),
        }
        if include_secrets:
            d['access_token'] = self.access_token
            d['refresh_token'] = self.refresh_token
            d['api_key'] = self.api_key
            d['token_expires_at'] = (
                self.token_expires_at.isoformat() if self.token_expires_at else None
            )
        return d

    def __repr__(self):
        return (
            f"<UserPluginConnection user={self.user_id} "
            f"plugin={self.plugin_slug} active={self.is_active}>"
        )

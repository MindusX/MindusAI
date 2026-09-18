"""
models.py - Point d'entrée unique pour tous les modèles SQLAlchemy.

Ce fichier réexporte tous les modèles depuis les fichiers spécialisés
pour que les imports existants (from models import X) continuent de fonctionner.

Structure:
    - models_core.py       → User, ApiKey, ContactMessage, Notification,
                             ChatSession, ChatMessage, ForgeTask, Subscription,
                             CreditPack, AuthorizedAdmin, VipCode, License,
                             GenerationTask
    - models_api.py        → ApiProvider, ApiProviderKey, ModelFallbackChain,
                             ApiUsageLog, SharedRepository, UserPersonalToken
    - models_social.py     → UserProfile, UserSkill, UserExperience, UserEducation,
                             UserRecommendation, UserConnection, DirectConversation,
                             DirectMessage, CallSession
    - models_jobs.py       → JobOffer, JobApplication, JobMedia,
                             JobSiteTemplate, JobSitePreset, JobApplicationFile
    - migrations.py        → run_migrations()

⚠️ IMPORTANT : L'ordre d'import est CRITIQUE pour SQLAlchemy.
    Ne pas modifier cet ordre sans raison valable.
"""

# 1. Modèles de base (User en premier car il est référencé partout)
from models_core import (
    db,
    User,
    ApiKey,
    ContactMessage,
    Notification,
    ChatSession,
    ChatMessage,
    ForgeTask,
    Subscription,
    CreditPack,          # 🆕 AJOUTÉ
    AuthorizedAdmin,
    VipCode,
    License,
    GenerationTask,
)

# 2. Modèles API (dépendent de User)
from models_api import (
    ApiProvider,
    ApiProviderKey,
    ModelFallbackChain,
    ApiUsageLog,
    SharedRepository,
    UserPersonalToken,
)

# 3. Modèles sociaux (dépendent de User)
from models_social import (
    UserProfile,
    UserSkill,
    UserExperience,
    UserEducation,
    UserRecommendation,
    UserConnection,
    DirectConversation,
    DirectMessage,
    CallSession,
)

# 4. Modèles jobs (dépendent de User)
from models_jobs import (
    JobOffer,
    JobApplication,
    JobMedia,
    JobSiteTemplate,      # 🆕 AJOUTÉ
    JobSitePreset,        # 🆕 AJOUTÉ
    JobApplicationFile,   # 🆕 AJOUTÉ
)

# 5. Migrations
from migrations import run_migrations


# ============================================================
# RÉEXPORT DE TOUS LES MODÈLES
# ============================================================
__all__ = [
    # Core
    'db',
    'User',
    'ApiKey',
    'ContactMessage',
    'Notification',
    'ChatSession',
    'ChatMessage',
    'ForgeTask',
    'Subscription',
    'CreditPack',          # 🆕 AJOUTÉ
    'AuthorizedAdmin',
    'VipCode',
    'License',
    'GenerationTask',
    # API
    'ApiProvider',
    'ApiProviderKey',
    'ModelFallbackChain',
    'ApiUsageLog',
    'SharedRepository',
    'UserPersonalToken',
    # Social
    'UserProfile',
    'UserSkill',
    'UserExperience',
    'UserEducation',
    'UserRecommendation',
    'UserConnection',
    'DirectConversation',
    'DirectMessage',
    'CallSession',
    # Jobs
    'JobOffer',
    'JobApplication',
    'JobMedia',
    'JobSiteTemplate',      # 🆕 AJOUTÉ
    'JobSitePreset',        # 🆕 AJOUTÉ
    'JobApplicationFile',   # 🆕 AJOUTÉ
    # Migrations
    'run_migrations',
]

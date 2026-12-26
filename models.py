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
                             DirectMessage, DirectAttachment, CallSession, CallSignal
    - profile_pro_models.py→ UserCertification, UserLanguage, UserAward, UserProject,
                             UserLink, UserFollow, UserProfileView  🆕 (profil avancé)
    - models_jobs.py       → JobOffer, JobApplication, JobMedia,
                             JobSiteTemplate, JobSitePreset, JobApplicationFile
    - models_translation.py→ TranslationCache  🆕
    - twofa_models.py      → UserTwoFactor  🔐 (2FA TOTP)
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
    CreditPack,
    AuthorizedAdmin,
    VipCode,
    License,
    GenerationTask,
)

# 1bis. Portefeuille de crédits + coût IA (dépendent de User)
from models_wallet import CreditLedger, AiCostLog
from models_git import GitConnection
from github_agent_models import GitHubAgentRun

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
    DirectAttachment,
    CallSession,
    CallSignal,
)

# 3b. 🆕 Profil avancé : certifications, langues, distinctions, projets, liens,
#     abonnés, vues de profil (dépendent de User)
from profile_pro_models import (
    UserCertification,
    UserLanguage,
    UserAward,
    UserProject,
    UserLink,
    UserFollow,
    UserProfileView,
)

# 4. Modèles jobs (dépendent de User)
from models_jobs import (
    JobOffer,
    JobApplication,
    JobMedia,
    JobSiteTemplate,
    JobSitePreset,
    JobApplicationFile,
)

# 5. 🆕 NOUVEAU : Modèle de traduction (dépend de db uniquement)
from models_translation import TranslationCache

# 🔐 2FA (Google Authenticator / TOTP)
from twofa_models import UserTwoFactor

from models_tranzak import TranzakPayment, TranzakWebhookEvent

# 6. Migrations
from migrations import run_migrations


# ============================================================
# RÉEXPORT DE TOUS LES MODÈLES
# ============================================================
__all__ = [
    'GitHubAgentRun',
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
    'CreditPack',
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
    'DirectAttachment',
    'CallSession',
    'CallSignal',
    # 🆕 Profil avancé
    'UserCertification',
    'UserLanguage',
    'UserAward',
    'UserProject',
    'UserLink',
    'UserFollow',
    'UserProfileView',
    # Jobs
    'JobOffer',
    'JobApplication',
    'JobMedia',
    'JobSiteTemplate',
    'JobSitePreset',
    'JobApplicationFile',
    # 🆕 Translation
    'TranslationCache',
    # 🔐 2FA
    'UserTwoFactor',
    # Migrations
    'run_migrations',
    'TranzakPayment', 'TranzakWebhookEvent',
]

from flask import Flask
from routes import init_routes
import os
import logging
import sys
from models import db, run_migrations
import re
from datetime import datetime
from sqlalchemy import text, inspect

# ============================================================
# CONFIGURATION DE LOGGING AVANCÉE POUR RENDER
# ============================================================

LOG_LEVEL = os.environ.get('LOG_LEVEL', 'DEBUG').upper()

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.DEBUG),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.StreamHandler(sys.stderr)
    ]
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)

logging.getLogger('sqlalchemy.engine').setLevel(logging.INFO)
logging.getLogger('sqlalchemy.engine.Engine').setLevel(logging.INFO)

jobs_logger = logging.getLogger('jobs_routes')
jobs_logger.setLevel(logging.DEBUG)

jobs_handler_logger = logging.getLogger('job_handlers')
jobs_handler_logger.setLevel(logging.DEBUG)

logger.info("=" * 80)
logger.info(f"🚀 MINDUS FORGE - DÉMARRAGE AVEC LOGGING {LOG_LEVEL}")
logger.info("=" * 80)
logger.info(f"🔍 Niveau de logging: {LOG_LEVEL}")
logger.info(f"📅 Heure de démarrage: {datetime.utcnow().isoformat()}")
logger.info("=" * 80)

# ============================================================
# CRÉATION DE L'APPLICATION FLASK
# ============================================================

app = Flask(__name__)

app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-key-change-in-production')
app.config['SESSION_COOKIE_SECURE'] = True
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = 3600 * 24 * 7

# ============================================================
# CONFIGURATION SSO (écoute sur le domaine .indpns.com si disponible)
# ============================================================
session_cookie_domain = os.environ.get('SESSION_COOKIE_DOMAIN')
if session_cookie_domain:
    app.config['SESSION_COOKIE_DOMAIN'] = session_cookie_domain
    logger.info(f"🍪 SESSION_COOKIE_DOMAIN configuré: {session_cookie_domain}")
else:
    logger.info("🍪 SESSION_COOKIE_DOMAIN non configuré (mode SSO JWT activé)")

# ============================================================
# CONFIGURATION OAUTH GITHUB / GITLAB / BITBUCKET
# ============================================================
app.config['GITHUB_CLIENT_ID'] = os.environ.get('GITHUB_CLIENT_ID')
app.config['GITHUB_CLIENT_SECRET'] = os.environ.get('GITHUB_CLIENT_SECRET')
app.config['GITLAB_CLIENT_ID'] = os.environ.get('GITLAB_CLIENT_ID')
app.config['GITLAB_CLIENT_SECRET'] = os.environ.get('GITLAB_CLIENT_SECRET')
app.config['BITBUCKET_CLIENT_ID'] = os.environ.get('BITBUCKET_CLIENT_ID')
app.config['BITBUCKET_CLIENT_SECRET'] = os.environ.get('BITBUCKET_CLIENT_SECRET')

# ============================================================
# CONFIGURATION OAUTH INDPNS (ÉCOSYSTÈME)
# ============================================================
INDPNS_DEFAULT_AUTHORIZE_URL = 'https://authprime-uccr.onrender.com/oauth/authorize'
INDPNS_DEFAULT_TOKEN_URL = 'https://authprime-uccr.onrender.com/oauth/token'
INDPNS_DEFAULT_USERINFO_URL = 'https://authprime-uccr.onrender.com/oauth/userinfo'
INDPNS_DEFAULT_REDIRECT_URI = 'https://mindushub.onrender.com/auth/indpns/callback'

app.config['INDPNS_CLIENT_ID'] = os.environ.get('INDPNS_CLIENT_ID')
app.config['INDPNS_CLIENT_SECRET'] = os.environ.get('INDPNS_CLIENT_SECRET')
app.config['INDPNS_AUTHORIZE_URL'] = os.environ.get(
    'INDPNS_AUTHORIZE_URL', INDPNS_DEFAULT_AUTHORIZE_URL
)
app.config['INDPNS_TOKEN_URL'] = os.environ.get(
    'INDPNS_TOKEN_URL', INDPNS_DEFAULT_TOKEN_URL
)
app.config['INDPNS_USERINFO_URL'] = os.environ.get(
    'INDPNS_USERINFO_URL', INDPNS_DEFAULT_USERINFO_URL
)
app.config['INDPNS_REDIRECT_URI'] = os.environ.get(
    'INDPNS_REDIRECT_URI', INDPNS_DEFAULT_REDIRECT_URI
)
app.config['INDPNS_SCOPE'] = os.environ.get(
    'INDPNS_SCOPE', 'openid profile email offline_access'
)

if app.config['INDPNS_CLIENT_ID'] and app.config['INDPNS_CLIENT_SECRET']:
    masked_id = (
        app.config['INDPNS_CLIENT_ID'][:12] + "..."
        if len(app.config['INDPNS_CLIENT_ID']) > 12
        else "***"
    )
    logger.info("=" * 60)
    logger.info("🔐 OAUTH INDPNS : ✅ CONFIGURÉ")
    logger.info(f"   Client ID        : {masked_id}")
    logger.info(f"   Authorize URL    : {app.config['INDPNS_AUTHORIZE_URL']}")
    logger.info(f"   Token URL        : {app.config['INDPNS_TOKEN_URL']}")
    logger.info(f"   UserInfo URL     : {app.config['INDPNS_USERINFO_URL']}")
    logger.info(f"   Redirect URI     : {app.config['INDPNS_REDIRECT_URI']}")
    logger.info(f"   Scope            : {app.config['INDPNS_SCOPE']}")
    logger.info("=" * 60)
else:
    logger.warning("=" * 60)
    logger.warning("🔐 OAUTH INDPNS : ❌ NON CONFIGURÉ")
    logger.warning("   Variables manquantes sur Render :")
    if not app.config['INDPNS_CLIENT_ID']:
        logger.warning("   - INDPNS_CLIENT_ID")
    if not app.config['INDPNS_CLIENT_SECRET']:
        logger.warning("   - INDPNS_CLIENT_SECRET")
    logger.warning("   Le bouton 'Continue with Indpns' ne fonctionnera pas.")
    logger.warning("=" * 60)

# Configuration Stripe
app.config['STRIPE_SECRET_KEY'] = os.environ.get('STRIPE_SECRET_KEY')
app.config['STRIPE_PUBLISHABLE_KEY'] = os.environ.get('STRIPE_PUBLISHABLE_KEY')
app.config['STRIPE_WEBHOOK_SECRET'] = os.environ.get('STRIPE_WEBHOOK_SECRET')

# Configuration VIP
app.config['VIP_ACCESS_CODE'] = os.environ.get('VIP_ACCESS_CODE', 'MINDUS-VIP-2026-SECRET')

# ============================================================
# CONFIGURATION ADMIN ACCESS CODE
# ============================================================
app.config['ADMIN_ACCESS_CODE'] = os.environ.get('ADMIN_ACCESS_CODE')
if app.config['ADMIN_ACCESS_CODE']:
    masked_code = app.config['ADMIN_ACCESS_CODE'][:8] + "..." if len(app.config['ADMIN_ACCESS_CODE']) > 8 else "***"
    logger.info(f"🔐 Admin Access Code configuré: {masked_code}")
else:
    logger.warning("⚠️ ADMIN_ACCESS_CODE non configuré - L'accès admin sera désactivé")
    logger.info("   💡 Définissez ADMIN_ACCESS_CODE dans les variables d'environnement")

# ============================================================
# CONFIGURATION JWT SSO POUR L'ÉCOSYSTÈME INDPNS
# ============================================================
app.config['JWT_SECRET_KEY'] = os.environ.get('JWT_SECRET_KEY')
if app.config['JWT_SECRET_KEY']:
    masked_key = app.config['JWT_SECRET_KEY'][:8] + "..." if len(app.config['JWT_SECRET_KEY']) > 8 else "***"
    logger.info(f"🔐 JWT_SECRET_KEY configurée: {masked_key}")
    logger.info("   ✅ SSO écosystème Indpns ACTIVÉ")
else:
    logger.warning("⚠️ JWT_SECRET_KEY non configurée - SSO écosystème DÉSACTIVÉ")
    logger.info("   💡 Générez une clé avec: python -c \"import secrets; print(secrets.token_urlsafe(64))\"")
    logger.info("   💡 Puis définissez JWT_SECRET_KEY dans les variables d'environnement Render")

# ============================================================
# CONFIGURATION TOKEN INTERNE (pour routes admin inter-services)
# ============================================================
app.config['INTERNAL_API_TOKEN'] = os.environ.get('INTERNAL_API_TOKEN')
if app.config['INTERNAL_API_TOKEN']:
    logger.info("🔐 INTERNAL_API_TOKEN configuré (routes inter-services sécurisées)")
else:
    logger.info("ℹ️ INTERNAL_API_TOKEN non configuré (routes inter-services désactivées)")

# ============================================================
# CONFIGURATION CHIFFREMENT API KEYS
# ============================================================
API_KEY_ENCRYPTION_KEY = os.environ.get('API_KEY_ENCRYPTION_KEY')
if not API_KEY_ENCRYPTION_KEY:
    logger.warning("⚠️ API_KEY_ENCRYPTION_KEY non configurée - Les clés API ne seront pas chiffrées")
else:
    logger.info("✅ Clé de chiffrement API configurée")

if not app.config.get('STRIPE_SECRET_KEY'):
    logger.warning("⚠️ STRIPE_SECRET_KEY manquante - Les paiements Stripe seront désactivés")
else:
    logger.info("✅ Clé API Stripe configurée")

# ============================================================
# CONFIGURATION POSTGRESQL
# ============================================================
database_url = os.environ.get('DATABASE_URL')
if database_url:
    if database_url.startswith('postgres://'):
        database_url = database_url.replace('postgres://', 'postgresql://', 1)
        logger.info("Correction: postgres:// -> postgresql://")

    if 'sslmode=required' in database_url:
        database_url = database_url.replace('sslmode=required', 'sslmode=require')
        logger.info("Correction: sslmode=required -> sslmode=require")

    if '?' in database_url:
        database_url += "&connect_timeout=10&keepalives_idle=5&keepalives_count=5&keepalives_interval=5"
    else:
        database_url += "?connect_timeout=10&keepalives_idle=5&keepalives_count=5&keepalives_interval=5"

    app.config['SQLALCHEMY_DATABASE_URI'] = database_url
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
        'pool_pre_ping': True,
        'pool_recycle': 300,
        'pool_size': 2,
        'max_overflow': 5,
        'connect_args': {
            'keepalives': 1,
            'keepalives_idle': 5,
            'keepalives_interval': 5,
            'keepalives_count': 5,
            'connect_timeout': 10
        }
    }
    logger.info(f"✅ Configuration PostgreSQL OK")
    logger.info(f"   📍 Database URL: {database_url[:50]}...")
else:
    logger.error("❌ DATABASE_URL non trouvée dans les variables d'environnement")

app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Configuration Baserow (conservée pour compatibilité)
app.config['BASEROW_API_URL'] = os.environ.get('BASEROW_API_URL')
app.config['BASEROW_TOKEN'] = os.environ.get('BASEROW_TOKEN')
app.config['BASEROW_TABLE_ID'] = os.environ.get('BASEROW_TABLE_ID')
app.config['BASEROW_CHAT_TABLE_ID'] = os.environ.get('BASEROW_CHAT_TABLE_ID', '928131')
app.config['BASEROW_API_KEYS_TABLE_ID'] = os.environ.get('BASEROW_API_KEYS_TABLE_ID')

# Configuration DeepSeek (legacy)
app.config['DEEPSEEK_API_KEY'] = os.environ.get('DEEPSEEK_API_KEY')

# Configuration GitHub PAT
app.config['GITHUB_PAT_TOKEN'] = os.environ.get('GITHUB_PAT_TOKEN')

# URLs de redirection
app.config['OAUTH_REDIRECT_BASE'] = os.environ.get('OAUTH_REDIRECT_BASE', 'https://mindushub.onrender.com')
app.config['DASHBOARD_URL'] = os.environ.get('DASHBOARD_URL', 'https://mindushub.onrender.com/dashboard')
app.config['BASE_URL'] = os.environ.get('BASE_URL', 'https://mindushub.onrender.com')

# ============================================================
# CONFIGURATION DU STREAMING (AI SITE GENERATOR)
# ============================================================
app.config['AI_SITE_STREAM_ENABLED'] = os.environ.get('AI_SITE_STREAM_ENABLED', 'true').lower() == 'true'
app.config['AI_SITE_CLEANUP_INTERVAL_MINUTES'] = int(os.environ.get('AI_SITE_CLEANUP_INTERVAL_MINUTES', '5'))
app.config['AI_SITE_STALE_TIMEOUT_SECONDS'] = int(os.environ.get('AI_SITE_STALE_TIMEOUT_SECONDS', '240'))

if app.config['AI_SITE_STREAM_ENABLED']:
    logger.info("📡 AI Site Streaming: ✅ activé")
    logger.info(f"   ⏱️ Intervalle de nettoyage: {app.config['AI_SITE_CLEANUP_INTERVAL_MINUTES']} min")
    logger.info(f"   ⏱️ Timeout stale: {app.config['AI_SITE_STALE_TIMEOUT_SECONDS']}s")
else:
    logger.warning("📡 AI Site Streaming: ❌ désactivé (les routes SSE répondront 503)")

# ============================================================
# VÉRIFICATION DE LA CONFIGURATION OAuth
# ============================================================
required_vars = ['SECRET_KEY', 'GITHUB_CLIENT_ID', 'GITHUB_CLIENT_SECRET',
                 'GITLAB_CLIENT_ID', 'GITLAB_CLIENT_SECRET',
                 'BITBUCKET_CLIENT_ID', 'BITBUCKET_CLIENT_SECRET']

missing_vars = [var for var in required_vars if not os.environ.get(var)]
if missing_vars:
    logger.warning(f"⚠️ Variables d'environnement manquantes: {missing_vars}")

if not app.config.get('GITHUB_PAT_TOKEN'):
    logger.info("ℹ️ GITHUB_PAT_TOKEN non configuré - Les utilisateurs utiliseront leur propre token OAuth")
else:
    masked_token = app.config['GITHUB_PAT_TOKEN'][:10] + "..." if len(app.config['GITHUB_PAT_TOKEN']) > 10 else "***"
    logger.info(f"📦 Token GitHub PAT trouvé: {masked_token} (utilisé pour Explore Hub et admin)")

if not app.config['SQLALCHEMY_DATABASE_URI']:
    logger.error("❌ DATABASE_URL manquante - L'application ne peut pas fonctionner")

if not os.environ.get('DEEPSEEK_API_KEY'):
    logger.warning("⚠️ DEEPSEEK_API_KEY manquante - Utilisation de la configuration dynamique")
else:
    logger.info("🤖 Clé API DeepSeek trouvée (legacy)")

vip_code = app.config.get('VIP_ACCESS_CODE')
if vip_code:
    logger.info(f"👑 Code VIP configuré: {vip_code[:10]}...")
else:
    logger.warning("⚠️ VIP_ACCESS_CODE non configuré - La page VIP sera désactivée")

admin_code = app.config.get('ADMIN_ACCESS_CODE')
if admin_code:
    masked = admin_code[:6] + "..." if len(admin_code) > 6 else "***"
    logger.info(f"🔐 Admin Access Code: {masked} (configuré)")
else:
    logger.warning("⚠️ ADMIN_ACCESS_CODE non configuré - Interface admin inaccessible")

# ============================================================
# INITIALISATION DE SQLALCHEMY ET MIGRATIONS
# ============================================================
db.init_app(app)

# ============================================================
# CONTEXT PROCESSOR OPTIMISÉ POUR LA TRADUCTION
# ============================================================
from flask import session, g
from translation_service import translate_text, get_full_translation_dict, get_text_hash

@app.context_processor
def inject_translation():
    """
    Injecte la fonction _() (traduction) dans TOUS les templates Jinja.
    OPTIMISATION : Charge le dictionnaire complet en 1 requête SQL par page.
    """
    current_lang = session.get('language', 'en')

    if current_lang == 'en':
        return dict(_=lambda text: text, current_lang=current_lang)

    if not hasattr(g, 'translation_dict'):
        g.translation_dict = get_full_translation_dict(current_lang)

    def _(text):
        if not text:
            return text

        text_hash = get_text_hash(text)

        if text_hash in g.translation_dict:
            return g.translation_dict[text_hash]

        translated = translate_text(text, current_lang)

        g.translation_dict[text_hash] = translated
        return translated

    return dict(_=_, current_lang=current_lang)


# Création des tables au démarrage avec migration automatique
with app.app_context():
    try:
        logger.info("🔄 Connexion à PostgreSQL...")
        with db.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            logger.info("✅ Connexion à PostgreSQL réussie !")

        logger.info("🔄 Création/vérification des tables PostgreSQL...")
        db.create_all()
        logger.info("✅ Tables PostgreSQL créées/vérifiées avec succès")

        logger.info("=" * 60)
        logger.info("🔄 APPEL DE LA FONCTION run_migrations() DEPUIS migrations.py")
        logger.info("=" * 60)
        run_migrations(db)
        logger.info("=" * 60)
        logger.info("✅ run_migrations() TERMINÉE")
        logger.info("=" * 60)

        # Vérification preferred_generation_level
        try:
            inspector = inspect(db.engine)
            columns = inspector.get_columns('users')
            column_names = [col['name'] for col in columns]
            has_gen_level = 'preferred_generation_level' in column_names
            logger.info(f"🎯 Generation Level: {'✅' if has_gen_level else '❌'}")
        except Exception as e:
            logger.info(f"🎯 Generation Level: ❌ (non vérifié)")
            logger.warning(f"⚠️ Erreur vérification colonne generation_level: {e}")

        # Vérification assigned_email VIP
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            if 'vip_codes' in tables:
                columns = inspector.get_columns('vip_codes')
                column_names = [col['name'] for col in columns]
                has_assigned_email = 'assigned_email' in column_names
                logger.info(f"📧 Assigned Email VIP: {'✅' if has_assigned_email else '❌'}")
            else:
                logger.info("📧 Assigned Email VIP: ❌ (table vip_codes non trouvée)")
        except Exception as e:
            logger.info(f"📧 Assigned Email VIP: ❌ (non vérifié)")
            logger.warning(f"⚠️ Erreur vérification colonne assigned_email: {e}")

        # Vérification tables importantes
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()

            has_generation_tasks = 'generation_tasks' in tables
            logger.info(f"⏸️ Generation Tasks Table: {'✅' if has_generation_tasks else '❌'}")
            if has_generation_tasks:
                count = db.session.execute(text("SELECT COUNT(*) FROM generation_tasks")).scalar()
                logger.info(f"   📊 {count} tâches de génération existantes")

            has_direct_conversations = 'direct_conversations' in tables
            has_direct_messages = 'direct_messages' in tables
            logger.info(f"💬 Direct Conversations: {'✅' if has_direct_conversations else '❌'}")
            logger.info(f"💬 Direct Messages: {'✅' if has_direct_messages else '❌'}")

            has_call_sessions = 'call_sessions' in tables
            logger.info(f"📞 Call Sessions: {'✅' if has_call_sessions else '❌'}")

            has_user_profiles = 'user_profiles' in tables
            has_user_skills = 'user_skills' in tables
            has_user_experiences = 'user_experiences' in tables
            has_user_educations = 'user_educations' in tables
            has_user_recommendations = 'user_recommendations' in tables
            has_user_connections = 'user_connections' in tables

            logger.info(f"👤 User Profiles: {'✅' if has_user_profiles else '❌'}")
            logger.info(f"📋 User Skills: {'✅' if has_user_skills else '❌'}")
            logger.info(f"💼 User Experiences: {'✅' if has_user_experiences else '❌'}")
            logger.info(f"🎓 User Educations: {'✅' if has_user_educations else '❌'}")
            logger.info(f"⭐ User Recommendations: {'✅' if has_user_recommendations else '❌'}")
            logger.info(f"🔗 User Connections: {'✅' if has_user_connections else '❌'}")

            has_licenses = 'licenses' in tables
            logger.info(f"🎟️ Licenses Table: {'✅' if has_licenses else '❌'}")

            has_job_offers = 'job_offers' in tables
            has_job_applications = 'job_applications' in tables
            logger.info(f"💼 Job Offers: {'✅' if has_job_offers else '❌'}")
            logger.info(f"📝 Job Applications: {'✅' if has_job_applications else '❌'}")

            if has_job_offers:
                count = db.session.execute(text("SELECT COUNT(*) FROM job_offers")).scalar()
                logger.info(f"   📊 {count} offres d'emploi existantes")
            if has_job_applications:
                count = db.session.execute(text("SELECT COUNT(*) FROM job_applications")).scalar()
                logger.info(f"   📊 {count} candidatures existantes")

            has_translation_cache = 'translation_cache' in tables
            logger.info(f"🌐 Translation Cache Table: {'✅' if has_translation_cache else '❌'}")
            if has_translation_cache:
                count = db.session.execute(text("SELECT COUNT(*) FROM translation_cache")).scalar()
                logger.info(f"   📊 {count} traductions en cache")

            # 🆕 VÉRIFICATION DES TABLES PLUGINS
            has_plugin_catalog = 'plugin_catalog' in tables
            has_user_plugin_connections = 'user_plugin_connections' in tables
            logger.info(f"🧩 Plugin Catalog Table: {'✅' if has_plugin_catalog else '❌'}")
            logger.info(f"🧩 User Plugin Connections: {'✅' if has_user_plugin_connections else '❌'}")
            if has_plugin_catalog:
                count = db.session.execute(text("SELECT COUNT(*) FROM plugin_catalog")).scalar()
                logger.info(f"   📊 {count} plugins dans le catalogue")
            if has_user_plugin_connections:
                count = db.session.execute(text("SELECT COUNT(*) FROM user_plugin_connections")).scalar()
                logger.info(f"   📊 {count} connexions utilisateur")

        except Exception as e:
            logger.warning(f"⚠️ Erreur vérification tables: {e}")

        # Vérification tables AI Site + CV Analysis
        logger.info("=" * 60)
        logger.info("🆕 VÉRIFICATION DES TABLES AI SITE GENERATOR + CV ANALYSIS")
        logger.info("=" * 60)

        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()

            has_credit_packs = 'credit_packs' in tables
            logger.info(f"💳 Credit Packs Table: {'✅' if has_credit_packs else '❌'}")
            if has_credit_packs:
                count = db.session.execute(text("SELECT COUNT(*) FROM credit_packs")).scalar()
                logger.info(f"   📊 {count} packs de crédits existants")

            has_site_templates = 'job_site_templates' in tables
            logger.info(f"🎨 Job Site Templates: {'✅' if has_site_templates else '❌'}")
            if has_site_templates:
                count = db.session.execute(text("SELECT COUNT(*) FROM job_site_templates")).scalar()
                logger.info(f"   📊 {count} templates AI générés")

            has_site_presets = 'job_site_presets' in tables
            logger.info(f"📦 Job Site Presets: {'✅' if has_site_presets else '❌'}")
            if has_site_presets:
                count = db.session.execute(text("SELECT COUNT(*) FROM job_site_presets")).scalar()
                free_count = db.session.execute(text("SELECT COUNT(*) FROM job_site_presets WHERE is_free = TRUE")).scalar()
                logger.info(f"   📊 {count} presets ({free_count} gratuits)")

            has_app_files = 'job_application_files' in tables
            logger.info(f"📄 Job Application Files: {'✅' if has_app_files else '❌'}")
            if has_app_files:
                count = db.session.execute(text("SELECT COUNT(*) FROM job_application_files")).scalar()
                logger.info(f"   📊 {count} fichiers de candidature uploadés")

            logger.info("-" * 60)
            logger.info("🔍 VÉRIFICATION DES QUOTAS AI SUR SUBSCRIPTIONS")
            logger.info("-" * 60)

            if 'subscriptions' in tables:
                columns = [col['name'] for col in inspector.get_columns('subscriptions')]

                ai_site_fields = [
                    'ai_site_generations_monthly',
                    'ai_site_generations_used',
                    'ai_site_generations_reset_at',
                    'ai_site_generations_lifetime',
                    'ai_site_generations_bonus'
                ]
                missing_ai_site = [f for f in ai_site_fields if f not in columns]
                if not missing_ai_site:
                    logger.info(f"   ✅ AI Site Quotas (5/5 champs): OK")
                else:
                    logger.warning(f"   ❌ AI Site Quotas - Manquants: {missing_ai_site}")

                cv_fields = [
                    'cv_analysis_monthly',
                    'cv_analysis_used',
                    'cv_analysis_reset_at',
                    'cv_analysis_lifetime',
                    'cv_analysis_bonus'
                ]
                missing_cv = [f for f in cv_fields if f not in columns]
                if not missing_cv:
                    logger.info(f"   ✅ CV Analysis Quotas (5/5 champs): OK")
                else:
                    logger.warning(f"   ❌ CV Analysis Quotas - Manquants: {missing_cv}")

                feature_fields = [
                    'remove_watermark',
                    'custom_domain_allowed',
                    'premium_templates_access'
                ]
                missing_features = [f for f in feature_fields if f not in columns]
                if not missing_features:
                    logger.info(f"   ✅ Feature Flags (3/3 champs): OK")
                else:
                    logger.warning(f"   ❌ Feature Flags - Manquants: {missing_features}")

            logger.info("-" * 60)
            logger.info("🔍 VÉRIFICATION DES CHAMPS AI SUR JOB_OFFERS")
            logger.info("-" * 60)

            if 'job_offers' in tables:
                columns = [col['name'] for col in inspector.get_columns('job_offers')]

                job_ai_site = ['ai_site_template_id', 'ai_site_enabled', 'ai_site_preset']
                missing_job_ai = [f for f in job_ai_site if f not in columns]
                if not missing_job_ai:
                    logger.info(f"   ✅ AI Site Fields (3/3): OK")
                else:
                    logger.warning(f"   ❌ AI Site Fields - Manquants: {missing_job_ai}")

                job_form = [
                    'require_cv', 'require_cover_letter', 'require_portfolio',
                    'require_linkedin', 'require_github',
                    'custom_questions', 'accepted_file_types', 'max_file_size_mb'
                ]
                missing_job_form = [f for f in job_form if f not in columns]
                if not missing_job_form:
                    logger.info(f"   ✅ Application Form Fields (8/8): OK")
                else:
                    logger.warning(f"   ❌ Application Form Fields - Manquants: {missing_job_form}")

            logger.info("-" * 60)
            logger.info("🔍 VÉRIFICATION DES COLONNES STREAMING SUR JOB_SITE_TEMPLATES")
            logger.info("-" * 60)

            if 'job_site_templates' in tables:
                columns = [col['name'] for col in inspector.get_columns('job_site_templates')]

                streaming_fields = [
                    'stream_buffer',
                    'stream_progress',
                    'chunk_count',
                    'stream_started_at'
                ]
                missing_streaming = [f for f in streaming_fields if f not in columns]

                if not missing_streaming:
                    logger.info(f"   ✅ Streaming Fields (4/4): OK")
                    logger.info(f"      - stream_buffer       : buffer HTML/CSS partiel")
                    logger.info(f"      - stream_progress     : progression 0-100")
                    logger.info(f"      - chunk_count         : nombre de chunks reçus")
                    logger.info(f"      - stream_started_at   : timestamp de début")
                else:
                    logger.warning(f"   ❌ Streaming Fields - Manquants: {missing_streaming}")
                    logger.warning(f"      ⚠️ Les routes SSE ne fonctionneront pas correctement.")
                    logger.warning(f"      ⚠️ Exécutez run_migrations() pour les ajouter.")

                try:
                    generating_count = db.session.execute(
                        text("SELECT COUNT(*) FROM job_site_templates WHERE generation_status = 'generating'")
                    ).scalar()
                    if generating_count > 0:
                        logger.info(f"   📊 {generating_count} génération(s) en cours au démarrage")
                    else:
                        logger.info(f"   📊 0 génération en cours")
                except Exception as count_err:
                    logger.warning(f"   ⚠️ Impossible de compter les générations en cours: {count_err}")
            else:
                logger.warning("   ⚠️ Table job_site_templates non trouvée")

            logger.info("=" * 60)
            logger.info("✅ VÉRIFICATION AI SITE + CV ANALYSIS TERMINÉE")
            logger.info("=" * 60)

        except Exception as e:
            logger.warning(f"⚠️ Erreur vérification tables AI Site: {e}")
            import traceback
            traceback.print_exc()

        # Nettoyage générations stale au démarrage
        if app.config['AI_SITE_STREAM_ENABLED']:
            logger.info("=" * 60)
            logger.info("🧹 NETTOYAGE DES GÉNÉRATIONS STALE AU DÉMARRAGE")
            logger.info("=" * 60)

            try:
                from job_handlers import cleanup_stale_generations

                timeout_s = app.config['AI_SITE_STALE_TIMEOUT_SECONDS']

                cleaned = cleanup_stale_generations(timeout_seconds=0)

                if cleaned > 0:
                    logger.info(f"🧹 {cleaned} génération(s) stale nettoyée(s) au démarrage")
                    logger.info(f"   Ces templates ont été marqués comme 'failed'")
                else:
                    logger.info("✅ Aucune génération stale à nettoyer")

            except Exception as cleanup_err:
                logger.warning(f"⚠️ Erreur nettoyage générations stale: {cleanup_err}")
                import traceback
                traceback.print_exc()

            logger.info("=" * 60)

        # Chargement automatique des dépôts Explore Hub
        try:
            from models import SharedRepository
            total_official = SharedRepository.query.filter_by(is_official=True).count()
            logger.info(f"📊 Explore Hub: {total_official} dépôts officiels avant chargement")

            if total_official == 0:
                logger.info("🚀 PREMIER DÉMARRAGE - Chargement automatique des dépôts officiels...")
                github_token = app.config.get('GITHUB_PAT_TOKEN')

                if github_token:
                    logger.info("🔑 Token GitHub PAT trouvé - Lancement de la synchronisation...")

                    from explore_handlers import sync_popular_repos_to_hub

                    result = sync_popular_repos_to_hub(
                        github_token=github_token,
                        limit=500,
                        clear_existing=False
                    )

                    if result.get('success'):
                        logger.info(f"✅ Chargement automatique réussi!")
                        logger.info(f"   Nouveaux dépôts: {result.get('inserted', 0)}")
                        logger.info(f"   Mis à jour: {result.get('updated', 0)}")
                        logger.info(f"   Total officiels après: {result.get('total_official', 0)}")
                    else:
                        logger.error(f"❌ Échec du chargement automatique: {result.get('error')}")
                else:
                    logger.warning("⚠️ GITHUB_PAT_TOKEN non configuré - Chargement automatique impossible")
                    logger.info("💡 Pour charger les dépôts manuellement, faites un POST sur /explore/api/admin/sync-popular")
            else:
                logger.info(f"✅ Explore Hub déjà alimenté: {total_official} dépôts officiels")

                force_sync = os.environ.get('FORCE_EXPLORE_SYNC', 'false').lower() == 'true'
                if force_sync:
                    logger.info("🔄 FORCE_EXPLORE_SYNC activé - Mise à jour des dépôts officiels...")
                    github_token = app.config.get('GITHUB_PAT_TOKEN')
                    if github_token:
                        from explore_handlers import sync_popular_repos_to_hub
                        result = sync_popular_repos_to_hub(
                            github_token=github_token,
                            limit=500,
                            clear_existing=False
                        )
                        logger.info(f"   Mise à jour: {result}")

        except Exception as e:
            logger.warning(f"⚠️ Erreur lors du chargement automatique des dépôts: {e}")
            import traceback
            traceback.print_exc()

        try:
            from models import SharedRepository
            total_repos = SharedRepository.query.count()
            official_repos = SharedRepository.query.filter_by(is_official=True).count()
            user_repos = total_repos - official_repos
            logger.info(f"📊 RÉSUMÉ EXPLORE HUB:")
            logger.info(f"   Total dépôts: {total_repos}")
            logger.info(f"   Dépôts officiels: {official_repos}")
            logger.info(f"   Dépôts utilisateurs: {user_repos}")
        except Exception as e:
            logger.warning(f"⚠️ Impossible de compter les dépôts Explore Hub: {e}")

    except Exception as e:
        logger.error(f"❌ Erreur lors de la création des tables: {e}")
        import traceback
        traceback.print_exc()

# ============================================================
# THREAD DE NETTOYAGE DES APPELS EXPIRÉS
# ============================================================
def start_call_cleanup():
    """Démarre un thread de nettoyage des appels expirés."""
    import threading
    import time

    def cleanup_worker():
        while True:
            try:
                with app.app_context():
                    from call_handlers import cleanup_stale_calls
                    cleaned = cleanup_stale_calls(minutes=5)
                    if cleaned > 0:
                        logger.info(f"🧹 {cleaned} appels expirés nettoyés")
            except Exception as e:
                logger.error(f"❌ Erreur nettoyage appels: {e}")
            time.sleep(60)

    thread = threading.Thread(target=cleanup_worker, daemon=True)
    thread.start()
    logger.info("🧹 Thread de nettoyage des appels démarré")


# ============================================================
# THREAD DE NETTOYAGE DES GÉNÉRATIONS STALE (AI SITE STREAMING)
# ============================================================
def start_ai_site_cleanup():
    """
    Démarre un thread de nettoyage périodique des générations AI Site bloquées.
    """
    import threading
    import time

    interval_minutes = app.config.get('AI_SITE_CLEANUP_INTERVAL_MINUTES', 5)
    timeout_seconds = app.config.get('AI_SITE_STALE_TIMEOUT_SECONDS', 240)

    def ai_site_cleanup_worker():
        logger.info(
            f"🧹 [AI_SITE_CLEANUP] Thread démarré "
            f"(interval: {interval_minutes}min, timeout: {timeout_seconds}s)"
        )

        time.sleep(60)

        while True:
            try:
                with app.app_context():
                    from job_handlers import cleanup_stale_generations

                    cleaned = cleanup_stale_generations(timeout_seconds=timeout_seconds)

                    if cleaned > 0:
                        logger.info(
                            f"🧹 [AI_SITE_CLEANUP] {cleaned} génération(s) stale nettoyée(s) "
                            f"(timeout: {timeout_seconds}s)"
                        )
                    else:
                        logger.debug(
                            f"🧹 [AI_SITE_CLEANUP] Aucune génération stale "
                            f"(timeout: {timeout_seconds}s)"
                        )
            except Exception as e:
                logger.error(f"❌ [AI_SITE_CLEANUP] Erreur: {e}")
                import traceback
                traceback.print_exc()

            time.sleep(interval_minutes * 60)

    thread = threading.Thread(target=ai_site_cleanup_worker, daemon=True)
    thread.start()
    logger.info(
        f"🧹 Thread de nettoyage AI Site démarré "
        f"(interval: {interval_minutes}min)"
    )


# ============================================================
# ENREGISTREMENT DES BLUEPRINTS
# ============================================================
def register_blueprints():
    """Enregistre les blueprints après initialisation"""
    logger.info("=" * 60)
    logger.info("📦 ENREGISTREMENT DES BLUEPRINTS")
    logger.info("=" * 60)

    from forge_routes import forge_bp
    app.register_blueprint(forge_bp)
    logger.info("🔧 Blueprint Forge enregistré (préfixe /forge)")

    try:
        from payments_routes import payments_bp
        app.register_blueprint(payments_bp)
        logger.info("💳 Blueprint Payments enregistré")
    except Exception as e:
        logger.warning(f"⚠️ Erreur blueprint Payments: {e}")

    try:
        from explore_routes import explore_bp
        app.register_blueprint(explore_bp)
        logger.info("🌍 Blueprint Explore Hub enregistré (préfixe /explore)")
    except Exception as e:
        logger.warning(f"⚠️ Erreur blueprint Explore: {e}")

    try:
        from vip_routes import vip_bp
        app.register_blueprint(vip_bp)
        logger.info("👑 Blueprint VIP enregistré (préfixe /api/vip)")
    except Exception as e:
        logger.warning(f"⚠️ Erreur blueprint VIP: {e}")

    try:
        from admin_routes import admin_bp
        app.register_blueprint(admin_bp)
        logger.info("👑 Blueprint Admin enregistré (préfixe /admin)")
    except Exception as e:
        logger.warning(f"⚠️ Erreur blueprint Admin: {e}")

    try:
        from admin_api_routes import admin_api_bp
        app.register_blueprint(admin_api_bp)
        logger.info("🔑 Blueprint Admin API enregistré (préfixe /admin/api)")
    except Exception as e:
        logger.warning(f"⚠️ Erreur blueprint Admin API: {e}")

    try:
        from notification_routes import notification_bp
        app.register_blueprint(notification_bp)
        logger.info("🔔 Blueprint Notifications enregistré (préfixe /api/notifications)")
    except Exception as e:
        logger.warning(f"⚠️ Erreur blueprint Notifications: {e}")

    try:
        from direct_messages_routes import dm_bp
        app.register_blueprint(dm_bp)
        logger.info("💬 Blueprint Direct Messages enregistré (préfixe /api/messages)")
    except Exception as e:
        logger.warning(f"⚠️ Erreur blueprint Direct Messages: {e}")

    try:
        from call_routes import call_bp
        app.register_blueprint(call_bp)
        logger.info("📞 Blueprint Calls enregistré (préfixe /api/calls)")
    except Exception as e:
        logger.warning(f"⚠️ Erreur blueprint Calls: {e}")

    try:
        from profile_routes import profile_bp
        app.register_blueprint(profile_bp)
        logger.info("👤 Blueprint Profile enregistré (préfixe /api/profile)")
    except Exception as e:
        logger.warning(f"⚠️ Erreur blueprint Profile: {e}")

    try:
        from jobs_routes import jobs_bp
        app.register_blueprint(jobs_bp)
        logger.info("=" * 40)
        logger.info("💼✅ Blueprint Jobs ENREGISTRÉ AVEC SUCCÈS")
        logger.info("📍 Préfixe: /api/jobs")
        logger.info("📡 Streaming SSE: /api/jobs/ai-site/stream/<id>")
        logger.info("=" * 40)
    except Exception as e:
        logger.error("=" * 40)
        logger.error(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint Jobs")
        logger.error(f"❌ Erreur: {e}")
        logger.error("=" * 40)
        import traceback
        traceback.print_exc()

    try:
        from api_public_routes import api_public_bp
        app.register_blueprint(api_public_bp)
        logger.info("=" * 40)
        logger.info("🌐✅ Blueprint API Public v1 ENREGISTRÉ AVEC SUCCÈS")
        logger.info("📍 Préfixe: /api/v1")
        logger.info("🔗 Endpoints: /ping, /me, /credits, /keys")
        logger.info("=" * 40)
    except Exception as e:
        logger.error("=" * 40)
        logger.error(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint API Public v1")
        logger.error(f"❌ Erreur: {e}")
        logger.error("=" * 40)
        import traceback
        traceback.print_exc()

    try:
        from api_keys_routes import init_api_keys_routes
        init_api_keys_routes(app)
        logger.info("=" * 40)
        logger.info("🔑✅ Routes API Keys (gestion + test) INITIALISÉES")
        logger.info("📍 Endpoints ajoutés:")
        logger.info("   - GET  /api/user/api-keys/testable-endpoints")
        logger.info("   - GET  /api/user/api-keys/<id>/details")
        logger.info("   - POST /api/user/api-keys/test-key")
        logger.info("=" * 40)
    except Exception as e:
        logger.error("=" * 40)
        logger.error(f"❌ ERREUR CRITIQUE: Échec init api_keys_routes")
        logger.error(f"❌ Erreur: {e}")
        logger.error("=" * 40)
        import traceback
        traceback.print_exc()

    try:
        from sso_routes import sso_bp
        app.register_blueprint(sso_bp)
        logger.info("=" * 40)
        logger.info("🔐✅ Blueprint SSO ENREGISTRÉ AVEC SUCCÈS")
        logger.info("📍 Préfixe: /api/sso")
        logger.info("=" * 40)
    except Exception as e:
        logger.error("=" * 40)
        logger.error(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint SSO")
        logger.error(f"❌ Erreur: {e}")
        logger.error("=" * 40)
        import traceback
        traceback.print_exc()

    try:
        from routes_translation import translation_bp
        app.register_blueprint(translation_bp)
        logger.info("=" * 40)
        logger.info("🌐✅ Blueprint Translation ENREGISTRÉ AVEC SUCCÈS")
        logger.info("📍 Préfixe: /api/translate")
        logger.info("🔗 Endpoints: /set-language, /stats, /clear-cache")
        logger.info("=" * 40)
    except Exception as e:
        logger.error("=" * 40)
        logger.error(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint Translation")
        logger.error(f"❌ Erreur: {e}")
        logger.error("=" * 40)
        import traceback
        traceback.print_exc()

    # ============================================================
    # 🆕🆕🆕 BLUEPRINT PLUGINS (Vercel, Render, GitHub, etc.)
    # ============================================================
    try:
        from plugins_routes import plugins_bp
        app.register_blueprint(plugins_bp)
        logger.info("=" * 40)
        logger.info("🧩✅ Blueprint Plugins ENREGISTRÉ AVEC SUCCÈS")
        logger.info("📍 Préfixe: /api/plugins")
        logger.info("🔗 Endpoints:")
        logger.info("   - GET  /api/plugins/list")
        logger.info("   - GET  /api/plugins/connected")
        logger.info("   - POST /api/plugins/<slug>/connect")
        logger.info("   - POST /api/plugins/<slug>/disconnect")
        logger.info("   - GET  /api/plugins/<slug>/status")
        logger.info("   - POST /api/plugins/deploy")
        logger.info("=" * 40)
    except Exception as e:
        logger.error("=" * 40)
        logger.error(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint Plugins")
        logger.error(f"❌ Erreur: {e}")
        logger.error("=" * 40)
        import traceback
        traceback.print_exc()

    logger.info("=" * 60)
    logger.info("✅ TOUS LES BLUEPRINTS ENREGISTRÉS")
    logger.info("=" * 60)


# ============================================================
# 🆕🆕🆕 SEED DU CATALOGUE PLUGINS
# ============================================================
def seed_plugins_catalog():
    """
    Seed le catalogue des plugins au démarrage.
    Idempotent : peut être appelé à chaque redémarrage sans risque.
    """
    try:
        logger.info("=" * 60)
        logger.info("🧩 SEED DU CATALOGUE PLUGINS")
        logger.info("=" * 60)

        from plugins_handlers import seed_plugin_catalog

        count = seed_plugin_catalog()
        logger.info(f"✅ Catalogue plugins initialisé : {count} plugins traités")

        # Vérifie le nombre final
        try:
            with app.app_context():
                from models import db
                result = db.session.execute(text("SELECT COUNT(*) FROM plugin_catalog WHERE is_active = TRUE")).scalar()
                logger.info(f"   📊 {result} plugins actifs dans le catalogue")
        except Exception as count_err:
            logger.warning(f"   ⚠️ Impossible de compter les plugins: {count_err}")

        logger.info("=" * 60)

    except Exception as e:
        logger.error(f"❌ Erreur seed catalogue plugins: {e}")
        import traceback
        traceback.print_exc()


# ============================================================
# 🆕🆕🆕 ROUTE PLUGINS (enregistrée directement dans app.py)
# ============================================================
def register_plugins_route():
    """🆕 Enregistre la route /plugins."""
    from flask import render_template, redirect, url_for, session
    from handlers import login_required, is_admin_user

    @app.route('/plugins')
    @login_required
    def plugins_page():
        """Page des plugins Mindus Forge."""
        try:
            user_id = session.get('user_id')
            user_email = None

            try:
                from models import User
                if user_id:
                    user = User.query.get(user_id)
                    if user:
                        email = user.custom_email or user.email
                        if email and '@users.noreply.github.com' not in email:
                            user_email = email
            except Exception as e:
                logger.warning(f"⚠️ [plugins_page] Impossible de charger l'email: {e}")

            if not user_email:
                user_email = session.get('user_email')

            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False
            }

            logger.info(f"🧩 Accès page Plugins par user {user_id}")

            return render_template('plugins.html', user=user_info)

        except Exception as e:
            logger.error(f"❌ Erreur dans plugins_page: {str(e)}")
            import traceback
            traceback.print_exc()
            return redirect(url_for('dashboard'))

    logger.info("🧩✅ Route /plugins enregistrée")


# ============================================================
# INITIALISATION ET DÉMARRAGE
# ============================================================

# Initialiser les routes
init_routes(app)

# Enregistrer les blueprints (inclut maintenant Plugins)
register_blueprints()

# 🆕 Seed du catalogue plugins (doit être après register_blueprints + migrations)
seed_plugins_catalog()

# 🆕 Enregistrer la route /plugins (après tout le reste)
register_plugins_route()

# Démarrer le nettoyage des appels expirés
start_call_cleanup()

# Démarrer le nettoyage périodique des générations AI Site stale
if app.config['AI_SITE_STREAM_ENABLED']:
    start_ai_site_cleanup()
else:
    logger.info("ℹ️ Nettoyage AI Site désactivé (streaming désactivé)")

# Système de nommage (optionnel)
try:
    from file_namer import ContentAnalyzer, FileNameGenerator
    logger.info("✅ Système de nommage intelligent chargé")
except ImportError:
    logger.debug("ℹ️ Système de nommage non disponible")

# ============================================================
# AFFICHAGE DE LA CONFIGURATION FINALE
# ============================================================
logger.info("=" * 80)
logger.info("🚀 MINDUS FORGE - DÉMARRAGE COMPLET")
logger.info("=" * 80)
logger.info(f"🐘 PostgreSQL: {'✅' if app.config.get('SQLALCHEMY_DATABASE_URI') else '❌'}")
logger.info(f"🔐 OAuth GitHub: {'✅' if app.config['GITHUB_CLIENT_ID'] else '❌'}")
if app.config['GITHUB_CLIENT_ID']:
    logger.info(f"   Scopes GitHub demandés: repo workflow user:email read:user delete_repo")
logger.info(f"🔐 OAuth GitLab: {'✅' if app.config['GITLAB_CLIENT_ID'] else '❌'}")
logger.info(f"🔐 OAuth Bitbucket: {'✅' if app.config['BITBUCKET_CLIENT_ID'] else '❌'}")
logger.info(f"🔐 OAuth Indpns: {'✅' if app.config['INDPNS_CLIENT_ID'] else '❌'}")

if app.config['INDPNS_CLIENT_ID']:
    logger.info(f"   ├─ Redirect URI : {app.config['INDPNS_REDIRECT_URI']}")
    logger.info(f"   ├─ Authorize    : {app.config['INDPNS_AUTHORIZE_URL']}")
    logger.info(f"   └─ Scope        : {app.config['INDPNS_SCOPE']}")

logger.info(f"🤖 DeepSeek: {'✅ (legacy)' if app.config['DEEPSEEK_API_KEY'] else '❌ (utilisation config dynamique)'}")
logger.info(f"📦 GitHub PAT: {'✅ (admin only)' if app.config['GITHUB_PAT_TOKEN'] else '❌ (non utilisé)'}")
logger.info(f"💳 Stripe: {'✅' if app.config['STRIPE_SECRET_KEY'] else '❌'}")
logger.info(f"🌍 Explore Hub: {'✅' if 'shared_repositories' in db.metadata.tables else '❌'}")
logger.info(f"🌐 Translation Cache: {'✅' if 'translation_cache' in db.metadata.tables else '❌'}")
logger.info(f"🔑 Tokens personnels: {'✅' if 'user_personal_tokens' in db.metadata.tables else '❌'}")
logger.info(f"👑 Codes VIP: {'✅' if 'vip_codes' in db.metadata.tables else '❌'}")
logger.info(f"👑 Admin Dashboard: {'✅ (colonne is_admin ajoutée)'}")
logger.info(f"🔐 VIP Access Code: {'✅ configuré' if app.config.get('VIP_ACCESS_CODE') else '❌ non configuré'}")
logger.info(f"🔐 Admin Access Code: {'✅ configuré' if app.config.get('ADMIN_ACCESS_CODE') else '❌ non configuré'}")
logger.info(f"🤖 API Providers: {'✅' if 'api_providers' in db.metadata.tables else '❌'}")
logger.info(f"🔑 API Keys Management: {'✅' if 'api_provider_keys' in db.metadata.tables else '❌'}")
logger.info(f"🔔 Notifications: {'✅' if 'notifications' in db.metadata.tables else '❌'}")
logger.info(f"📧 Assigned Email VIP: {'✅' if 'assigned_email' in db.metadata.tables.get('vip_codes', {}).columns else '❌'}")
logger.info(f"⏸️ Generation Tasks (Continue): {'✅' if 'generation_tasks' in db.metadata.tables else '❌'}")
logger.info(f"💬 Direct Messages: {'✅' if 'direct_conversations' in db.metadata.tables else '❌'}")
logger.info(f"📞 Call Sessions: {'✅' if 'call_sessions' in db.metadata.tables else '❌'}")
logger.info(f"👤 Profile System: {'✅' if 'user_profiles' in db.metadata.tables else '❌'}")
logger.info(f"📋 User Skills: {'✅' if 'user_skills' in db.metadata.tables else '❌'}")
logger.info(f"💼 User Experiences: {'✅' if 'user_experiences' in db.metadata.tables else '❌'}")
logger.info(f"🎓 User Educations: {'✅' if 'user_educations' in db.metadata.tables else '❌'}")
logger.info(f"⭐ User Recommendations: {'✅' if 'user_recommendations' in db.metadata.tables else '❌'}")
logger.info(f"🔗 User Connections: {'✅' if 'user_connections' in db.metadata.tables else '❌'}")
logger.info(f"🖼️ Avatar Storage (BYTEA): {'✅' if 'avatar_data' in db.metadata.tables.get('users', {}).columns else '❌'}")
logger.info(f"🖼️ Cover Storage (BYTEA): {'✅' if 'cover_data' in db.metadata.tables.get('user_profiles', {}).columns else '❌'}")
logger.info(f"🎟️ Licenses (AppSumo/Trial): {'✅' if 'licenses' in db.metadata.tables else '❌'}")
logger.info(f"💼 Job Offers: {'✅' if 'job_offers' in db.metadata.tables else '❌'}")
logger.info(f"📝 Job Applications: {'✅' if 'job_applications' in db.metadata.tables else '❌'}")
logger.info(f"🧩 Plugins Page: ✅ (route /plugins enregistrée)")
logger.info(f"🧩 Plugin Catalog: {'✅' if 'plugin_catalog' in db.metadata.tables else '❌'}")
logger.info(f"🧩 User Plugin Connections: {'✅' if 'user_plugin_connections' in db.metadata.tables else '❌'}")

# ============================================================
# VÉRIFICATIONS SSO ÉCOSYSTÈME INDPNS
# ============================================================
logger.info("=" * 80)
logger.info("🔐 SSO ÉCOSYSTÈME INDPNS")
logger.info("=" * 80)
if app.config.get('JWT_SECRET_KEY'):
    logger.info(f"🔐 JWT Secret Key: ✅ configurée")
    logger.info(f"🌐 Issue Token Endpoint: {app.config.get('BASE_URL', 'https://mindushub.onrender.com')}/api/sso/issue-token")
    logger.info(f"🌐 Whoami Endpoint: {app.config.get('BASE_URL', 'https://mindushub.onrender.com')}/api/sso/whoami")
    logger.info(f"🌐 SSO Info Endpoint: {app.config.get('BASE_URL', 'https://mindushub.onrender.com')}/api/sso/info")
else:
    logger.warning("🔐 JWT Secret Key: ❌ NON configurée")

if app.config.get('INTERNAL_API_TOKEN'):
    logger.info(f"🔐 Internal API Token: ✅ configuré")
else:
    logger.info(f"🔐 Internal API Token: ⚠️ non configuré")

# ============================================================
# NOUVELLES VÉRIFICATIONS AI SITE + CV ANALYSIS
# ============================================================
logger.info("=" * 80)
logger.info("🆕 MINDUS FORGE — AI JOB SITE GENERATOR (Phase 1)")
logger.info("=" * 80)
logger.info(f"💳 Credit Packs Table: {'✅' if 'credit_packs' in db.metadata.tables else '❌'}")
logger.info(f"🎨 Job Site Templates: {'✅' if 'job_site_templates' in db.metadata.tables else '❌'}")
logger.info(f"📦 Job Site Presets: {'✅' if 'job_site_presets' in db.metadata.tables else '❌'}")
logger.info(f"📄 Job Application Files: {'✅' if 'job_application_files' in db.metadata.tables else '❌'}")

try:
    if 'subscriptions' in db.metadata.tables:
        sub_columns = db.metadata.tables['subscriptions'].columns
        ai_site_ready = all(f in sub_columns for f in [
            'ai_site_generations_monthly', 'ai_site_generations_used',
            'ai_site_generations_reset_at', 'ai_site_generations_lifetime',
            'ai_site_generations_bonus'
        ])
        cv_analysis_ready = all(f in sub_columns for f in [
            'cv_analysis_monthly', 'cv_analysis_used',
            'cv_analysis_reset_at', 'cv_analysis_lifetime', 'cv_analysis_bonus'
        ])
        features_ready = all(f in sub_columns for f in [
            'remove_watermark', 'custom_domain_allowed', 'premium_templates_access'
        ])
        logger.info(f"📊 AI Site Quotas (Subscription): {'✅ 5/5 champs' if ai_site_ready else '❌ incomplet'}")
        logger.info(f"📊 CV Analysis Quotas (Subscription): {'✅ 5/5 champs' if cv_analysis_ready else '❌ incomplet'}")
        logger.info(f"📊 Feature Flags (Subscription): {'✅ 3/3 champs' if features_ready else '❌ incomplet'}")
    else:
        logger.warning("⚠️ Table subscriptions non trouvée dans metadata")
except Exception as e:
    logger.warning(f"⚠️ Erreur vérification quotas subscription: {e}")

try:
    if 'job_offers' in db.metadata.tables:
        job_columns = db.metadata.tables['job_offers'].columns
        job_ai_site_ready = all(f in job_columns for f in [
            'ai_site_template_id', 'ai_site_enabled', 'ai_site_preset'
        ])
        job_form_ready = all(f in job_columns for f in [
            'require_cv', 'require_cover_letter', 'require_portfolio',
            'require_linkedin', 'require_github',
            'custom_questions', 'accepted_file_types', 'max_file_size_mb'
        ])
        logger.info(f"📊 AI Site Fields (JobOffer): {'✅ 3/3 champs' if job_ai_site_ready else '❌ incomplet'}")
        logger.info(f"📊 Application Form Fields (JobOffer): {'✅ 8/8 champs' if job_form_ready else '❌ incomplet'}")
    else:
        logger.warning("⚠️ Table job_offers non trouvée dans metadata")
except Exception as e:
    logger.warning(f"⚠️ Erreur vérification champs job_offers: {e}")

try:
    if 'job_site_templates' in db.metadata.tables:
        tpl_columns = db.metadata.tables['job_site_templates'].columns
        streaming_ready = all(f in tpl_columns for f in [
            'stream_buffer', 'stream_progress', 'chunk_count', 'stream_started_at'
        ])
        logger.info(f"📊 Streaming Fields (JobSiteTemplate): {'✅ 4/4 champs' if streaming_ready else '❌ incomplet'}")
    else:
        logger.warning("⚠️ Table job_site_templates non trouvée dans metadata")
except Exception as e:
    logger.warning(f"⚠️ Erreur vérification streaming fields: {e}")

logger.info("=" * 80)

# ============================================================
# 🆕🆕🆕 VÉRIFICATION DES TABLES PLUGINS
# ============================================================
logger.info("=" * 80)
logger.info("🧩 PLUGINS SYSTEM — VÉRIFICATION FINALE")
logger.info("=" * 80)
try:
    if 'plugin_catalog' in db.metadata.tables:
        logger.info(f"🧩 Plugin Catalog Table: ✅")
        pc_columns = db.metadata.tables['plugin_catalog'].columns
        required_pc = ['slug', 'name', 'description', 'category', 'icon_bg', 'icon_fg', 'logo_key', 'auth_type']
        missing_pc = [f for f in required_pc if f not in pc_columns]
        if not missing_pc:
            logger.info(f"   ✅ Colonnes essentielles ({len(required_pc)}/{len(required_pc)}) présentes")
        else:
            logger.warning(f"   ❌ Colonnes manquantes: {missing_pc}")
    else:
        logger.warning("🧩 Plugin Catalog Table: ❌ NON TROUVÉE")

    if 'user_plugin_connections' in db.metadata.tables:
        logger.info(f"🧩 User Plugin Connections: ✅")
        upc_columns = db.metadata.tables['user_plugin_connections'].columns
        required_upc = ['user_id', 'plugin_slug', 'api_key', 'access_token', 'is_active', 'connected_at']
        missing_upc = [f for f in required_upc if f not in upc_columns]
        if not missing_upc:
            logger.info(f"   ✅ Colonnes essentielles ({len(required_upc)}/{len(required_upc)}) présentes")
        else:
            logger.warning(f"   ❌ Colonnes manquantes: {missing_upc}")
    else:
        logger.warning("🧩 User Plugin Connections: ❌ NON TROUVÉE")
except Exception as e:
    logger.warning(f"⚠️ Erreur vérification plugins: {e}")

logger.info("=" * 80)

# ============================================================
# VÉRIFICATION DES TABLES AU DÉMARRAGE (post-init)
# ============================================================
with app.app_context():
    try:
        inspector = inspect(db.engine)
        tables = inspector.get_table_names()

        if 'job_site_presets' in tables:
            preset_count = db.session.execute(
                text("SELECT COUNT(*) FROM job_site_presets")
            ).scalar()
            logger.info(f"📦 Presets officiels en DB: {preset_count}")

        if 'job_site_templates' in tables:
            generating_count = db.session.execute(
                text("SELECT COUNT(*) FROM job_site_templates WHERE generation_status = 'generating'")
            ).scalar()
            logger.info(f"🎨 Générations AI en cours: {generating_count}")

        # 🆕 Vérification finale des plugins
        if 'plugin_catalog' in tables:
            plugin_count = db.session.execute(
                text("SELECT COUNT(*) FROM plugin_catalog WHERE is_active = TRUE")
            ).scalar()
            logger.info(f"🧩 Plugins actifs en DB: {plugin_count}")

        if 'user_plugin_connections' in tables:
            active_connections = db.session.execute(
                text("SELECT COUNT(*) FROM user_plugin_connections WHERE is_active = TRUE")
            ).scalar()
            logger.info(f"🧩 Connexions utilisateur actives: {active_connections}")

    except Exception as e:
        logger.warning(f"⚠️ Erreur vérification finale: {e}")

# ============================================================
# MESSAGE FINAL
# ============================================================
logger.info("=" * 80)
logger.info("💡 INFORMATIONS IMPORTANTES")
logger.info("=" * 80)
logger.info("💼 Job Board: Système d'offres d'emploi complet")
logger.info("🆕 AI JOB SITE GENERATOR (Phase 4 - Streaming temps réel)")
logger.info("🆕🌐 API PUBLIC v1 + TEST DE CLÉS")
logger.info("🆕🔐 SSO ÉCOSYSTÈME INDPNS")
logger.info("🆕🔐 OAUTH INDPNS (ÉCOSYSTÈME)")
logger.info("🆕🧩 PLUGINS SYSTEM (Vercel, Render, GitHub, etc.)")
logger.info("🆕🧩 PLUGINS PAGE (route /plugins)")
logger.info("🌐 TRADUCTION AUTOMATIQUE (DeepL + Cache DB)")
logger.info("📡 STREAMING SSE (temps réel)")
logger.info("=" * 80)
logger.info("🔍 LOGGING ACTIF EN MODE DEBUG")
logger.info("=" * 80)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)

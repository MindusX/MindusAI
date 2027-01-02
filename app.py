from flask import Flask
from routes import init_routes
import os
import logging
import sys
from models import db, run_migrations
from token_crypto import protect_session_cookie, encrypt_existing_tokens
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

# Requêtes SQL : à INFO, SQLAlchemy écrit CHAQUE requête dans les journaux Render (le superviseur Forge en lance
# une dizaine toutes les 20 s sur chaque worker) et noie les vraies erreurs. WARNING par défaut ; pour déboguer
# temporairement, mettre SQL_LOG_LEVEL=INFO dans les variables Render (sans toucher au code).
SQL_LOG_LEVEL = os.environ.get('SQL_LOG_LEVEL', 'WARNING').upper()
_sql_level = getattr(logging, SQL_LOG_LEVEL, logging.WARNING)
logging.getLogger('sqlalchemy.engine').setLevel(_sql_level)
logging.getLogger('sqlalchemy.engine.Engine').setLevel(_sql_level)

jobs_logger = logging.getLogger('jobs_routes')
jobs_logger.setLevel(logging.DEBUG)

jobs_handler_logger = logging.getLogger('job_handlers')
jobs_handler_logger.setLevel(logging.DEBUG)


def force_log(msg):
    """
    Double log : logger + print + flush.
    Garantit que le message sort même si le logger est filtré ou bufferisé.
    """
    try:
        logger.info(msg)
    except Exception:
        pass
    try:
        print(msg, file=sys.stdout, flush=True)
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass


force_log("=" * 80)
force_log(f"🚀 MINDUS FORGE - DÉMARRAGE AVEC LOGGING {LOG_LEVEL}")
force_log("=" * 80)
force_log(f"🔍 Niveau de logging: {LOG_LEVEL}")
force_log(f"📅 Heure de démarrage: {datetime.utcnow().isoformat()}")
force_log("=" * 80)

# ============================================================
# CRÉATION DE L'APPLICATION FLASK
# ============================================================

app = Flask(__name__)

# SECRET_KEY : signe les cookies de session. Une valeur par défaut connue de tous permettrait de FORGER une session
# (par exemple celle d'un administrateur). Sans variable d'environnement, on dérive donc une clé STABLE et privée
# à partir de DATABASE_URL (identique pour les 2 workers et après chaque redémarrage). À remplacer par une vraie
# SECRET_KEY (ex. `python -c "import secrets; print(secrets.token_hex(32))"`) dans les variables Render.
import hashlib as _hashlib
import secrets as _secrets
_secret_key = os.environ.get('SECRET_KEY', '').strip()
if not _secret_key or _secret_key == 'dev-key-change-in-production':
    _db_url = os.environ.get('DATABASE_URL', '')
    if _db_url:
        _secret_key = _hashlib.sha256(('mindus-session-key|' + _db_url).encode()).hexdigest()
    else:
        _secret_key = _secrets.token_hex(32)
    print("🚨 SECRET_KEY non définie : clé dérivée utilisée. Définis SECRET_KEY dans les variables d'environnement.", flush=True)
app.config['SECRET_KEY'] = _secret_key
app.config['SESSION_COOKIE_SECURE'] = True
protect_session_cookie(app)     # le jeton Git placé dans le cookie de session est chiffré
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = 3600 * 24 * 7

# Une seule adresse officielle (forge.indpns.com) : redirige l'ancienne adresse onrender.com, nettoie son ancien
# service worker et journalise les retours OAuth sans « state » valide. Voir domain_guard.py.
import domain_guard
domain_guard.init_app(app)


@app.teardown_request
def _reset_ai_cost_context(_exc=None):
    try:
        import ai_cost
        ai_cost.reset()
    except Exception:
        pass


# ============================================================
# CONFIGURATION SSO (écoute sur le domaine .indpns.com si disponible)
# ============================================================
session_cookie_domain, _cookie_domain_warning = domain_guard.validate_cookie_domain(
    os.environ.get('SESSION_COOKIE_DOMAIN'), app.config['CANONICAL_HOST'])
if _cookie_domain_warning:
    force_log("⚠️ " + _cookie_domain_warning)
if session_cookie_domain:
    app.config['SESSION_COOKIE_DOMAIN'] = session_cookie_domain
    force_log(f"🍪 SESSION_COOKIE_DOMAIN configuré: {session_cookie_domain}")
else:
    force_log("🍪 SESSION_COOKIE_DOMAIN non configuré (mode SSO JWT activé)")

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
INDPNS_DEFAULT_REDIRECT_URI = 'https://forge.indpns.com/auth/indpns/callback'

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
    force_log("=" * 60)
    force_log("🔐 OAUTH INDPNS : ✅ CONFIGURÉ")
    force_log(f"   Client ID        : {masked_id}")
    force_log(f"   Authorize URL    : {app.config['INDPNS_AUTHORIZE_URL']}")
    force_log(f"   Token URL        : {app.config['INDPNS_TOKEN_URL']}")
    force_log(f"   UserInfo URL     : {app.config['INDPNS_USERINFO_URL']}")
    force_log(f"   Redirect URI     : {app.config['INDPNS_REDIRECT_URI']}")
    force_log(f"   Scope            : {app.config['INDPNS_SCOPE']}")
    force_log("=" * 60)
else:
    force_log("=" * 60)
    force_log("🔐 OAUTH INDPNS : ❌ NON CONFIGURÉ")
    force_log("   Variables manquantes sur Render :")
    if not app.config['INDPNS_CLIENT_ID']:
        force_log("   - INDPNS_CLIENT_ID")
    if not app.config['INDPNS_CLIENT_SECRET']:
        force_log("   - INDPNS_CLIENT_SECRET")
    force_log("   Le bouton 'Continue with Indpns' ne fonctionnera pas.")
    force_log("=" * 60)

# ============================================================
# CONFIGURATION OAUTH GOOGLE (créer un compte / se connecter avec Google)
# Variables : GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET (obligatoires) ; GOOGLE_REDIRECT_URI, GOOGLE_SCOPES,
# GOOGLE_ACCESS_TYPE, GOOGLE_PROMPT, GOOGLE_HOSTED_DOMAIN (facultatives) — voir google_auth.py
# ============================================================
import google_auth
google_auth.configure_app(app, os.environ)
_google_status = google_auth.status(app)
force_log("=" * 60)
if _google_status['configured']:
    force_log("🔐 OAUTH GOOGLE : ✅ CONFIGURÉ")
    force_log(f"   Client ID        : {_google_status['client_id']}")
    force_log(f"   Redirect URI     : {_google_status['redirect_uri']}   (à déclarer dans Google Cloud)")
    force_log(f"   Scopes           : {_google_status['scopes']}")
    force_log(f"   Access type      : {_google_status['access_type']}  ·  Prompt : {_google_status['prompt']}")
    if _google_status['hosted_domain']:
        force_log(f"   Domaine imposé   : {_google_status['hosted_domain']}")
else:
    force_log("🔐 OAUTH GOOGLE : ❌ NON CONFIGURÉ — variables manquantes sur Render : " + ", ".join(_google_status['missing']))
    force_log("   Le bouton 'Google' de la page de connexion ne fonctionnera pas.")
force_log("=" * 60)

# Configuration Stripe
app.config['STRIPE_SECRET_KEY'] = os.environ.get('STRIPE_SECRET_KEY')
app.config['STRIPE_PUBLISHABLE_KEY'] = os.environ.get('STRIPE_PUBLISHABLE_KEY')
app.config['STRIPE_WEBHOOK_SECRET'] = os.environ.get('STRIPE_WEBHOOK_SECRET')
app.config['TRANZAK_BASE_URL'] = os.environ.get('TRANZAK_BASE_URL', 'https://api.tranzak.co/api/gateway/v1')

# Configuration VIP
app.config['VIP_ACCESS_CODE'] = os.environ.get('VIP_ACCESS_CODE', 'MINDUS-VIP-2026-SECRET')

# ============================================================
# CONFIGURATION ADMIN ACCESS CODE
# ============================================================
app.config['ADMIN_ACCESS_CODE'] = os.environ.get('ADMIN_ACCESS_CODE')
if app.config['ADMIN_ACCESS_CODE']:
    masked_code = "défini (%d caractères)" % len(app.config['ADMIN_ACCESS_CODE'])
    force_log(f"🔐 Admin Access Code configuré: {masked_code}")
else:
    force_log("⚠️ ADMIN_ACCESS_CODE non configuré - L'accès admin sera désactivé")
    force_log("   💡 Définissez ADMIN_ACCESS_CODE dans les variables d'environnement")

# ============================================================
# CONFIGURATION JWT SSO POUR L'ÉCOSYSTÈME INDPNS
# ============================================================
app.config['JWT_SECRET_KEY'] = os.environ.get('JWT_SECRET_KEY')
if app.config['JWT_SECRET_KEY']:
    masked_key = "défini (%d caractères)" % len(app.config['JWT_SECRET_KEY'])
    force_log(f"🔐 JWT_SECRET_KEY configurée: {masked_key}")
    force_log("   ✅ SSO écosystème Indpns ACTIVÉ")
else:
    force_log("⚠️ JWT_SECRET_KEY non configurée - SSO écosystème DÉSACTIVÉ")
    force_log("   💡 Générez une clé avec: python -c \"import secrets; print(secrets.token_urlsafe(64))\"")
    force_log("   💡 Puis définissez JWT_SECRET_KEY dans les variables d'environnement Render")

# ============================================================
# CONFIGURATION TOKEN INTERNE (pour routes admin inter-services)
# ============================================================
app.config['INTERNAL_API_TOKEN'] = os.environ.get('INTERNAL_API_TOKEN')
if app.config['INTERNAL_API_TOKEN']:
    force_log("🔐 INTERNAL_API_TOKEN configuré (routes inter-services sécurisées)")
else:
    force_log("ℹ️ INTERNAL_API_TOKEN non configuré (routes inter-services désactivées)")

# ============================================================
# CONFIGURATION CHIFFREMENT API KEYS
# ============================================================
API_KEY_ENCRYPTION_KEY = os.environ.get('API_KEY_ENCRYPTION_KEY')
if not API_KEY_ENCRYPTION_KEY:
    force_log("⚠️ API_KEY_ENCRYPTION_KEY non configurée - Les clés API ne seront pas chiffrées")
else:
    force_log("✅ Clé de chiffrement API configurée")

if not app.config.get('STRIPE_SECRET_KEY'):
    force_log("⚠️ STRIPE_SECRET_KEY manquante - Les paiements Stripe seront désactivés")
else:
    force_log("✅ Clé API Stripe configurée")

# ============================================================
# CONFIGURATION POSTGRESQL
# ============================================================
# Migration Neon -> Supabase (voir neon_to_supabase.py) : si SUPABASE_DATABASE_URL est définie, la migration est
# faite UNE fois (marqueur dans la base), puis Mindus Forge utilise Supabase. En cas d'échec : repli sur DATABASE_URL.
_db_provider = 'DATABASE_URL'
try:
    import neon_to_supabase
    database_url, _db_provider = neon_to_supabase.resolve_database_url(log=force_log)
except Exception as _mig_err:
    force_log(f"⚠️ Module de migration indisponible ({_mig_err}) : DATABASE_URL utilisée telle quelle")
    database_url = os.environ.get('DATABASE_URL')
_use_supabase = _db_provider == 'supabase'
if database_url:
    if database_url.startswith('postgres://'):
        database_url = database_url.replace('postgres://', 'postgresql://', 1)
        force_log("Correction: postgres:// -> postgresql://")

    if 'sslmode=required' in database_url:
        database_url = database_url.replace('sslmode=required', 'sslmode=require')
        force_log("Correction: sslmode=required -> sslmode=require")

    if '?' in database_url:
        database_url += "&connect_timeout=10&keepalives_idle=5&keepalives_count=5&keepalives_interval=5"
    else:
        database_url += "?connect_timeout=10&keepalives_idle=5&keepalives_count=5&keepalives_interval=5"

    app.config['SQLALCHEMY_DATABASE_URI'] = database_url
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
        'pool_pre_ping': True,
        'pool_recycle': 300,
        'pool_size': 2,
        'max_overflow': 3 if _use_supabase else 5,
        'connect_args': {
            'keepalives': 1,
            'keepalives_idle': 5,
            'keepalives_interval': 5,
            'keepalives_count': 5,
            'connect_timeout': 10
        }
    }
    force_log(f"✅ Configuration PostgreSQL OK")
    try:
        force_log(f"   📍 Base utilisée : {neon_to_supabase.describe_url(database_url)} ({_db_provider})")
    except Exception:
        force_log("   📍 Base utilisée : (adresse masquée)")
else:
    force_log("❌ DATABASE_URL non trouvée dans les variables d'environnement")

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
app.config['OAUTH_REDIRECT_BASE'] = os.environ.get('OAUTH_REDIRECT_BASE', 'https://forge.indpns.com')
app.config['DASHBOARD_URL'] = os.environ.get('DASHBOARD_URL', 'https://forge.indpns.com/dashboard')
app.config['BASE_URL'] = os.environ.get('BASE_URL', 'https://forge.indpns.com')

# ============================================================
# 🆕 CONFIGURATION DES PROVIDERS IA (multi-provider)
# ============================================================
# Ces variables permettent à chat_engine.py de basculer automatiquement
# entre OpenAI, Anthropic (Claude), OpenRouter et DeepSeek si un provider
# échoue ou atteint son quota.

app.config['OPENAI_API_KEY'] = os.environ.get('OPENAI_API_KEY')
app.config['ANTHROPIC_API_KEY'] = os.environ.get('ANTHROPIC_API_KEY')
app.config['DEEPSEEK_DIRECT_API_KEY'] = os.environ.get('DEEPSEEK_DIRECT_API_KEY')

if app.config['OPENAI_API_KEY']:
    masked = "défini (%d caractères)" % len(app.config['OPENAI_API_KEY'])
    force_log(f"🤖 OPENAI_API_KEY configurée: {masked}")
else:
    force_log("ℹ️ OPENAI_API_KEY non configurée")

if app.config['ANTHROPIC_API_KEY']:
    masked = "défini (%d caractères)" % len(app.config['ANTHROPIC_API_KEY'])
    force_log(f"🤖 ANTHROPIC_API_KEY configurée: {masked}")
else:
    force_log("ℹ️ ANTHROPIC_API_KEY non configurée")

if app.config['DEEPSEEK_API_KEY']:
    force_log("🤖 DEEPSEEK_API_KEY configurée (OpenRouter)")
else:
    force_log("⚠️ DEEPSEEK_API_KEY non configurée")

# ============================================================
# CONFIGURATION DU STREAMING (AI SITE GENERATOR)
# ============================================================
app.config['AI_SITE_STREAM_ENABLED'] = os.environ.get('AI_SITE_STREAM_ENABLED', 'true').lower() == 'true'
app.config['AI_SITE_CLEANUP_INTERVAL_MINUTES'] = int(os.environ.get('AI_SITE_CLEANUP_INTERVAL_MINUTES', '5'))
app.config['AI_SITE_STALE_TIMEOUT_SECONDS'] = int(os.environ.get('AI_SITE_STALE_TIMEOUT_SECONDS', '240'))

if app.config['AI_SITE_STREAM_ENABLED']:
    force_log("📡 AI Site Streaming: ✅ activé")
    force_log(f"   ⏱️ Intervalle de nettoyage: {app.config['AI_SITE_CLEANUP_INTERVAL_MINUTES']} min")
    force_log(f"   ⏱️ Timeout stale: {app.config['AI_SITE_STALE_TIMEOUT_SECONDS']}s")
else:
    force_log("📡 AI Site Streaming: ❌ désactivé (les routes SSE répondront 503)")

# ============================================================
# VÉRIFICATION DE LA CONFIGURATION OAuth
# ============================================================
required_vars = ['SECRET_KEY', 'GITHUB_CLIENT_ID', 'GITHUB_CLIENT_SECRET',
                 'GITLAB_CLIENT_ID', 'GITLAB_CLIENT_SECRET',
                 'BITBUCKET_CLIENT_ID', 'BITBUCKET_CLIENT_SECRET']

missing_vars = [var for var in required_vars if not os.environ.get(var)]
if missing_vars:
    force_log(f"⚠️ Variables d'environnement manquantes: {missing_vars}")

if not app.config.get('GITHUB_PAT_TOKEN'):
    force_log("ℹ️ GITHUB_PAT_TOKEN non configuré - Les utilisateurs utiliseront leur propre token OAuth")
else:
    masked_token = "défini (%d caractères)" % len(app.config['GITHUB_PAT_TOKEN'])
    force_log(f"📦 Token GitHub PAT trouvé: {masked_token} (utilisé pour Explore Hub et admin)")

if not app.config['SQLALCHEMY_DATABASE_URI']:
    force_log("❌ DATABASE_URL manquante - L'application ne peut pas fonctionner")

vip_code = app.config.get('VIP_ACCESS_CODE')
if vip_code:
    force_log(f"👑 Code VIP configuré: défini")
else:
    force_log("⚠️ VIP_ACCESS_CODE non configuré - La page VIP sera désactivée")

admin_code = app.config.get('ADMIN_ACCESS_CODE')
if admin_code:
    masked = "défini (%d caractères)" % len(admin_code)
    force_log(f"🔐 Admin Access Code: {masked} (configuré)")
else:
    force_log("⚠️ ADMIN_ACCESS_CODE non configuré - Interface admin inaccessible")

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
        return dict(_=lambda text='': text, current_lang=current_lang)

    if not hasattr(g, 'translation_dict'):
        g.translation_dict = get_full_translation_dict(current_lang)

    def _(text=''):
        if not text:
            return text

        text_hash = get_text_hash(text)

        if text_hash in g.translation_dict:
            return g.translation_dict[text_hash]

        translated = translate_text(text, current_lang)

        g.translation_dict[text_hash] = translated
        return translated

    return dict(_=_, current_lang=current_lang)


# ============================================================
# 🆕🆕🆕 MONKEY-PATCH : INJECTION AUTOMATIQUE DES NOUVEAUX PARAMS
# ============================================================
# Ce bloc enveloppe ChatEngine.send_message pour injecter automatiquement
# user_id, conversation_id et use_tools=True depuis la session Flask.
#
# AVANT : routes.py appelle chat_engine.send_message(prompt, history, level)
# APRÈS : l'appel est transformé en chat_engine.send_message(prompt, history,
#         level, user_id, conversation_id, use_tools=True)
#
# → Permet le tool calling + contexte déploiement SANS toucher routes.py
# ============================================================

def _install_chat_engine_patch():
    """Installe le patch sur ChatEngine.send_message."""
    try:
        from chat_engine import ChatEngine
        from flask import session as flask_session, has_request_context

        # Garde une référence à la méthode originale
        _original_send_message = ChatEngine.send_message

        def patched_send_message(
            self,
            prompt,
            conversation_history=None,
            files=None,
            generation_level='fast',
            user_id=None,
            conversation_id=None,
            use_tools=True,
        ):
            """
            Wrapper qui injecte user_id et conversation_id depuis la session
            si non fournis explicitement. Force use_tools=True.
            """
            # Si user_id non fourni, le lire depuis la session Flask
            if user_id is None and has_request_context():
                try:
                    session_user_id = flask_session.get('user_id')
                    if session_user_id:
                        user_id = int(session_user_id)
                except (ValueError, TypeError, RuntimeError):
                    user_id = None

            # Si conversation_id non fourni, en générer un
            if conversation_id is None:
                import uuid
                conversation_id = str(uuid.uuid4())

            return _original_send_message(
                self,
                prompt=prompt,
                conversation_history=conversation_history,
                files=files,
                generation_level=generation_level,
                user_id=user_id,
                conversation_id=conversation_id,
                use_tools=use_tools,
            )

        ChatEngine.send_message = patched_send_message
        force_log("✅ [PATCH] ChatEngine.send_message patché (injection user_id + tools)")

    except Exception as e:
        force_log(f"❌ [PATCH] Erreur installation patch: {e}")
        import traceback
        traceback.print_exc()


# Installer le patch AVANT init_routes (qui instancie le chat_engine)
force_log("🚀 [BOOT] Installation du monkey-patch ChatEngine")
_install_chat_engine_patch()


# Création des tables au démarrage avec migration automatique
with app.app_context():
    try:
        force_log("🔄 Connexion à PostgreSQL...")
        with db.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            force_log("✅ Connexion à PostgreSQL réussie !")

        force_log("🔄 Création/vérification des tables PostgreSQL...")
        db.create_all()
        force_log("✅ Tables PostgreSQL créées/vérifiées avec succès")

        try:
            from ai_model_settings import init_ai_model_settings
            init_ai_model_settings(app)
            force_log("🤖 Sélection des modèles IA (admin) initialisée")
        except Exception as _ai_err:
            force_log(f"⚠️ ai_model_settings non initialisé : {_ai_err}")

        force_log("=" * 60)
        force_log("🔄 APPEL DE LA FONCTION run_migrations() DEPUIS migrations.py")
        force_log("=" * 60)
        run_migrations(db)
        force_log("=" * 60)
        force_log("✅ run_migrations() TERMINÉE")
        force_log("=" * 60)

        # Chiffre les jetons encore en clair (sans effet une fois fait). Seuls des compteurs sont journalisés.
        try:
            encrypted_now = encrypt_existing_tokens(db)
            force_log(f"🔐 Jetons chiffrés à ce démarrage : {encrypted_now or 'aucun'}")
        except Exception as _enc_err:
            force_log(f"⚠️ Chiffrement des jetons non effectué : {type(_enc_err).__name__}")

        # Supabase : active la sécurité RLS sur les nouvelles tables (ferme l'API REST publique de Supabase).
        if _use_supabase:
            try:
                neon_to_supabase.harden_rls(app.config['SQLALCHEMY_DATABASE_URI'], log=force_log)
            except Exception as _rls_err:
                force_log(f"⚠️ RLS Supabase non vérifiée : {_rls_err}")

        # Vérification preferred_generation_level
        try:
            inspector = inspect(db.engine)
            columns = inspector.get_columns('users')
            column_names = [col['name'] for col in columns]
            has_gen_level = 'preferred_generation_level' in column_names
            force_log(f"🎯 Generation Level: {'✅' if has_gen_level else '❌'}")
        except Exception as e:
            force_log(f"🎯 Generation Level: ❌ (non vérifié)")
            force_log(f"⚠️ Erreur vérification colonne generation_level: {e}")

        # Vérification assigned_email VIP
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            if 'vip_codes' in tables:
                columns = inspector.get_columns('vip_codes')
                column_names = [col['name'] for col in columns]
                has_assigned_email = 'assigned_email' in column_names
                force_log(f"📧 Assigned Email VIP: {'✅' if has_assigned_email else '❌'}")
            else:
                force_log("📧 Assigned Email VIP: ❌ (table vip_codes non trouvée)")
        except Exception as e:
            force_log(f"📧 Assigned Email VIP: ❌ (non vérifié)")
            force_log(f"⚠️ Erreur vérification colonne assigned_email: {e}")

        # Vérification tables importantes
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()

            has_generation_tasks = 'generation_tasks' in tables
            force_log(f"⏸️ Generation Tasks Table: {'✅' if has_generation_tasks else '❌'}")
            if has_generation_tasks:
                count = db.session.execute(text("SELECT COUNT(*) FROM generation_tasks")).scalar()
                force_log(f"   📊 {count} tâches de génération existantes")

            has_direct_conversations = 'direct_conversations' in tables
            has_direct_messages = 'direct_messages' in tables
            force_log(f"💬 Direct Conversations: {'✅' if has_direct_conversations else '❌'}")
            force_log(f"💬 Direct Messages: {'✅' if has_direct_messages else '❌'}")

            has_call_sessions = 'call_sessions' in tables
            force_log(f"📞 Call Sessions: {'✅' if has_call_sessions else '❌'}")

            has_user_profiles = 'user_profiles' in tables
            has_user_skills = 'user_skills' in tables
            has_user_experiences = 'user_experiences' in tables
            has_user_educations = 'user_educations' in tables
            has_user_recommendations = 'user_recommendations' in tables
            has_user_connections = 'user_connections' in tables

            force_log(f"👤 User Profiles: {'✅' if has_user_profiles else '❌'}")
            force_log(f"📋 User Skills: {'✅' if has_user_skills else '❌'}")
            force_log(f"💼 User Experiences: {'✅' if has_user_experiences else '❌'}")
            force_log(f"🎓 User Educations: {'✅' if has_user_educations else '❌'}")
            force_log(f"⭐ User Recommendations: {'✅' if has_user_recommendations else '❌'}")
            force_log(f"🔗 User Connections: {'✅' if has_user_connections else '❌'}")

            has_licenses = 'licenses' in tables
            force_log(f"🎟️ Licenses Table: {'✅' if has_licenses else '❌'}")

            has_job_offers = 'job_offers' in tables
            has_job_applications = 'job_applications' in tables
            force_log(f"💼 Job Offers: {'✅' if has_job_offers else '❌'}")
            force_log(f"📝 Job Applications: {'✅' if has_job_applications else '❌'}")

            if has_job_offers:
                count = db.session.execute(text("SELECT COUNT(*) FROM job_offers")).scalar()
                force_log(f"   📊 {count} offres d'emploi existantes")
            if has_job_applications:
                count = db.session.execute(text("SELECT COUNT(*) FROM job_applications")).scalar()
                force_log(f"   📊 {count} candidatures existantes")

            has_translation_cache = 'translation_cache' in tables
            force_log(f"🌐 Translation Cache Table: {'✅' if has_translation_cache else '❌'}")
            if has_translation_cache:
                count = db.session.execute(text("SELECT COUNT(*) FROM translation_cache")).scalar()
                force_log(f"   📊 {count} traductions en cache")

            # 🆕 VÉRIFICATION DES TABLES PLUGINS
            has_plugin_catalog = 'plugin_catalog' in tables
            has_user_plugin_connections = 'user_plugin_connections' in tables
            force_log(f"🧩 Plugin Catalog Table: {'✅' if has_plugin_catalog else '❌'}")
            force_log(f"🧩 User Plugin Connections: {'✅' if has_user_plugin_connections else '❌'}")
            if has_plugin_catalog:
                count = db.session.execute(text("SELECT COUNT(*) FROM plugin_catalog")).scalar()
                force_log(f"   📊 {count} plugins dans le catalogue")
            if has_user_plugin_connections:
                count = db.session.execute(text("SELECT COUNT(*) FROM user_plugin_connections")).scalar()
                force_log(f"   📊 {count} connexions utilisateur")

        except Exception as e:
            force_log(f"⚠️ Erreur vérification tables: {e}")

        # ============================================================
        # 🆕🆕🆕 VÉRIFICATION DU CATALOGUE DE MODÈLES IA
        # ============================================================
        force_log("=" * 60)
        force_log("📚 VÉRIFICATION DU CATALOGUE DE MODÈLES IA")
        force_log("=" * 60)
        try:
            from model_catalog import (
                get_available_models,
                get_free_models,
                get_all_models,
                log_catalog_status,
            )
            available_models = get_available_models()
            free_models = get_free_models()
            total_models = get_all_models()
            force_log(
                f"📚 Model Catalog: {len(available_models)}/{len(total_models)} "
                f"modèle(s) disponible(s), {len(free_models)} gratuit(s)"
            )
            log_catalog_status()
        except Exception as e:
            force_log(f"⚠️ Erreur vérification model_catalog: {e}")
            import traceback
            traceback.print_exc()
        force_log("=" * 60)

        # Vérification tables AI Site + CV Analysis
        force_log("=" * 60)
        force_log("🆕 VÉRIFICATION DES TABLES AI SITE GENERATOR + CV ANALYSIS")
        force_log("=" * 60)

        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()

            has_credit_packs = 'credit_packs' in tables
            force_log(f"💳 Credit Packs Table: {'✅' if has_credit_packs else '❌'}")
            if has_credit_packs:
                count = db.session.execute(text("SELECT COUNT(*) FROM credit_packs")).scalar()
                force_log(f"   📊 {count} packs de crédits existants")

            has_site_templates = 'job_site_templates' in tables
            force_log(f"🎨 Job Site Templates: {'✅' if has_site_templates else '❌'}")
            if has_site_templates:
                count = db.session.execute(text("SELECT COUNT(*) FROM job_site_templates")).scalar()
                force_log(f"   📊 {count} templates AI générés")

            has_site_presets = 'job_site_presets' in tables
            force_log(f"📦 Job Site Presets: {'✅' if has_site_presets else '❌'}")
            if has_site_presets:
                count = db.session.execute(text("SELECT COUNT(*) FROM job_site_presets")).scalar()
                free_count = db.session.execute(text("SELECT COUNT(*) FROM job_site_presets WHERE is_free = TRUE")).scalar()
                force_log(f"   📊 {count} presets ({free_count} gratuits)")

            has_app_files = 'job_application_files' in tables
            force_log(f"📄 Job Application Files: {'✅' if has_app_files else '❌'}")
            if has_app_files:
                count = db.session.execute(text("SELECT COUNT(*) FROM job_application_files")).scalar()
                force_log(f"   📊 {count} fichiers de candidature uploadés")

            force_log("-" * 60)
            force_log("🔍 VÉRIFICATION DES QUOTAS AI SUR SUBSCRIPTIONS")
            force_log("-" * 60)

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
                    force_log(f"   ✅ AI Site Quotas (5/5 champs): OK")
                else:
                    force_log(f"   ❌ AI Site Quotas - Manquants: {missing_ai_site}")

                cv_fields = [
                    'cv_analysis_monthly',
                    'cv_analysis_used',
                    'cv_analysis_reset_at',
                    'cv_analysis_lifetime',
                    'cv_analysis_bonus'
                ]
                missing_cv = [f for f in cv_fields if f not in columns]
                if not missing_cv:
                    force_log(f"   ✅ CV Analysis Quotas (5/5 champs): OK")
                else:
                    force_log(f"   ❌ CV Analysis Quotas - Manquants: {missing_cv}")

                feature_fields = [
                    'remove_watermark',
                    'custom_domain_allowed',
                    'premium_templates_access'
                ]
                missing_features = [f for f in feature_fields if f not in columns]
                if not missing_features:
                    force_log(f"   ✅ Feature Flags (3/3 champs): OK")
                else:
                    force_log(f"   ❌ Feature Flags - Manquants: {missing_features}")

            force_log("-" * 60)
            force_log("🔍 VÉRIFICATION DES CHAMPS AI SUR JOB_OFFERS")
            force_log("-" * 60)

            if 'job_offers' in tables:
                columns = [col['name'] for col in inspector.get_columns('job_offers')]

                job_ai_site = ['ai_site_template_id', 'ai_site_enabled', 'ai_site_preset']
                missing_job_ai = [f for f in job_ai_site if f not in columns]
                if not missing_job_ai:
                    force_log(f"   ✅ AI Site Fields (3/3): OK")
                else:
                    force_log(f"   ❌ AI Site Fields - Manquants: {missing_job_ai}")

                job_form = [
                    'require_cv', 'require_cover_letter', 'require_portfolio',
                    'require_linkedin', 'require_github',
                    'custom_questions', 'accepted_file_types', 'max_file_size_mb'
                ]
                missing_job_form = [f for f in job_form if f not in columns]
                if not missing_job_form:
                    force_log(f"   ✅ Application Form Fields (8/8): OK")
                else:
                    force_log(f"   ❌ Application Form Fields - Manquants: {missing_job_form}")

            force_log("-" * 60)
            force_log("🔍 VÉRIFICATION DES COLONNES STREAMING SUR JOB_SITE_TEMPLATES")
            force_log("-" * 60)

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
                    force_log(f"   ✅ Streaming Fields (4/4): OK")
                    force_log(f"      - stream_buffer       : buffer HTML/CSS partiel")
                    force_log(f"      - stream_progress     : progression 0-100")
                    force_log(f"      - chunk_count         : nombre de chunks reçus")
                    force_log(f"      - stream_started_at   : timestamp de début")
                else:
                    force_log(f"   ❌ Streaming Fields - Manquants: {missing_streaming}")
                    force_log(f"      ⚠️ Les routes SSE ne fonctionneront pas correctement.")
                    force_log(f"      ⚠️ Exécutez run_migrations() pour les ajouter.")

                try:
                    generating_count = db.session.execute(
                        text("SELECT COUNT(*) FROM job_site_templates WHERE generation_status = 'generating'")
                    ).scalar()
                    if generating_count > 0:
                        force_log(f"   📊 {generating_count} génération(s) en cours au démarrage")
                    else:
                        force_log(f"   📊 0 génération en cours")
                except Exception as count_err:
                    force_log(f"   ⚠️ Impossible de compter les générations en cours: {count_err}")
            else:
                force_log("   ⚠️ Table job_site_templates non trouvée")

            force_log("=" * 60)
            force_log("✅ VÉRIFICATION AI SITE + CV ANALYSIS TERMINÉE")
            force_log("=" * 60)

        except Exception as e:
            force_log(f"⚠️ Erreur vérification tables AI Site: {e}")
            import traceback
            traceback.print_exc()

        # Nettoyage générations stale au démarrage
        if app.config['AI_SITE_STREAM_ENABLED']:
            force_log("=" * 60)
            force_log("🧹 NETTOYAGE DES GÉNÉRATIONS STALE AU DÉMARRAGE")
            force_log("=" * 60)

            try:
                from job_handlers import cleanup_stale_generations

                timeout_s = app.config['AI_SITE_STALE_TIMEOUT_SECONDS']

                cleaned = cleanup_stale_generations(timeout_seconds=0)

                if cleaned > 0:
                    force_log(f"🧹 {cleaned} génération(s) stale nettoyée(s) au démarrage")
                    force_log(f"   Ces templates ont été marqués comme 'failed'")
                else:
                    force_log("✅ Aucune génération stale à nettoyer")

            except Exception as cleanup_err:
                force_log(f"⚠️ Erreur nettoyage générations stale: {cleanup_err}")
                import traceback
                traceback.print_exc()

            force_log("=" * 60)

        # Chargement automatique des dépôts Explore Hub
        try:
            from models import SharedRepository
            total_official = SharedRepository.query.filter_by(is_official=True).count()
            force_log(f"📊 Explore Hub: {total_official} dépôts officiels avant chargement")

            if total_official == 0:
                force_log("🚀 PREMIER DÉMARRAGE - Chargement automatique des dépôts officiels...")
                github_token = app.config.get('GITHUB_PAT_TOKEN')

                if github_token:
                    force_log("🔑 Token GitHub PAT trouvé - Lancement de la synchronisation...")

                    from explore_handlers import sync_popular_repos_to_hub

                    result = sync_popular_repos_to_hub(
                        github_token=github_token,
                        limit=500,
                        clear_existing=False
                    )

                    if result.get('success'):
                        force_log(f"✅ Chargement automatique réussi!")
                        force_log(f"   Nouveaux dépôts: {result.get('inserted', 0)}")
                        force_log(f"   Mis à jour: {result.get('updated', 0)}")
                        force_log(f"   Total officiels après: {result.get('total_official', 0)}")
                    else:
                        force_log(f"❌ Échec du chargement automatique: {result.get('error')}")
                else:
                    force_log("⚠️ GITHUB_PAT_TOKEN non configuré - Chargement automatique impossible")
                    force_log("💡 Pour charger les dépôts manuellement, faites un POST sur /explore/api/admin/sync-popular")
            else:
                force_log(f"✅ Explore Hub déjà alimenté: {total_official} dépôts officiels")

                force_sync = os.environ.get('FORCE_EXPLORE_SYNC', 'false').lower() == 'true'
                if force_sync:
                    force_log("🔄 FORCE_EXPLORE_SYNC activé - Mise à jour des dépôts officiels...")
                    github_token = app.config.get('GITHUB_PAT_TOKEN')
                    if github_token:
                        from explore_handlers import sync_popular_repos_to_hub
                        result = sync_popular_repos_to_hub(
                            github_token=github_token,
                            limit=500,
                            clear_existing=False
                        )
                        force_log(f"   Mise à jour: {result}")

        except Exception as e:
            force_log(f"⚠️ Erreur lors du chargement automatique des dépôts: {e}")
            import traceback
            traceback.print_exc()

        try:
            from models import SharedRepository
            total_repos = SharedRepository.query.count()
            official_repos = SharedRepository.query.filter_by(is_official=True).count()
            user_repos = total_repos - official_repos
            force_log(f"📊 RÉSUMÉ EXPLORE HUB:")
            force_log(f"   Total dépôts: {total_repos}")
            force_log(f"   Dépôts officiels: {official_repos}")
            force_log(f"   Dépôts utilisateurs: {user_repos}")
        except Exception as e:
            force_log(f"⚠️ Impossible de compter les dépôts Explore Hub: {e}")

    except Exception as e:
        force_log(f"❌ Erreur lors de la création des tables: {e}")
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
                        force_log(f"🧹 {cleaned} appels expirés nettoyés")
            except Exception as e:
                force_log(f"❌ Erreur nettoyage appels: {e}")
            time.sleep(60)

    thread = threading.Thread(target=cleanup_worker, daemon=True)
    thread.start()
    force_log("🧹 Thread de nettoyage des appels démarré")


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
        force_log(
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
                        force_log(
                            f"🧹 [AI_SITE_CLEANUP] {cleaned} génération(s) stale nettoyée(s) "
                            f"(timeout: {timeout_seconds}s)"
                        )
                    else:
                        logger.debug(
                            f"🧹 [AI_SITE_CLEANUP] Aucune génération stale "
                            f"(timeout: {timeout_seconds}s)"
                        )
            except Exception as e:
                force_log(f"❌ [AI_SITE_CLEANUP] Erreur: {e}")
                import traceback
                traceback.print_exc()

            time.sleep(interval_minutes * 60)

    thread = threading.Thread(target=ai_site_cleanup_worker, daemon=True)
    thread.start()
    force_log(
        f"🧹 Thread de nettoyage AI Site démarré "
        f"(interval: {interval_minutes}min)"
    )


# ============================================================
# ENREGISTREMENT DES BLUEPRINTS
# ============================================================
def register_blueprints():
    """Enregistre les blueprints après initialisation"""
    force_log("=" * 60)
    force_log("📦 ENREGISTREMENT DES BLUEPRINTS")
    force_log("=" * 60)

    from forge_routes import forge_bp
    app.register_blueprint(forge_bp)
    force_log("🔧 Blueprint Forge enregistré (préfixe /forge)")

    try:
        from tranzak_payments import tranzak_bp
        app.register_blueprint(tranzak_bp)
        force_log("💳 Blueprint Tranzak enregistré")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint Tranzak: {e}")

    try:
        from payments_routes import payments_bp
        app.register_blueprint(payments_bp)
        force_log("💳 Blueprint Payments enregistré")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint Payments: {e}")

    try:
        from explore_routes import explore_bp
        app.register_blueprint(explore_bp)
        force_log("🌍 Blueprint Explore Hub enregistré (préfixe /explore)")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint Explore: {e}")

    try:
        from vip_routes import vip_bp
        app.register_blueprint(vip_bp)
        force_log("👑 Blueprint VIP enregistré (préfixe /api/vip)")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint VIP: {e}")

    try:
        from pwa_routes import pwa_bp
        app.register_blueprint(pwa_bp)
        force_log("📲 Blueprint PWA enregistré (/download, /manifest.webmanifest, /sw.js)")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint PWA: {e}")

    try:
        from studio_contact_routes import studio_contact_bp
        app.register_blueprint(studio_contact_bp)
        force_log("✉️ Blueprint formulaires de contact enregistré (/api/forms/<site>/contact — Studio INDPNS)")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint formulaires de contact: {e}")

    try:
        from admin_routes import admin_bp
        app.register_blueprint(admin_bp)
        force_log("👑 Blueprint Admin enregistré (préfixe /admin)")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint Admin: {e}")

    try:
        from admin_api_routes import admin_api_bp
        app.register_blueprint(admin_api_bp)
        force_log("🔑 Blueprint Admin API enregistré (préfixe /admin/api)")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint Admin API: {e}")

    try:
        from notification_routes import notification_bp
        app.register_blueprint(notification_bp)
        force_log("🔔 Blueprint Notifications enregistré (préfixe /api/notifications)")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint Notifications: {e}")

    try:
        from direct_messages_routes import dm_bp
        app.register_blueprint(dm_bp)
        force_log("💬 Blueprint Direct Messages enregistré (préfixe /api/messages)")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint Direct Messages: {e}")

    try:
        from call_routes import call_bp
        app.register_blueprint(call_bp)
        force_log("📞 Blueprint Calls enregistré (préfixe /api/calls)")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint Calls: {e}")

    try:
        from profile_routes import profile_bp
        app.register_blueprint(profile_bp)
        force_log("👤 Blueprint Profile enregistré (préfixe /api/profile)")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint Profile: {e}")

    try:
        from dashboard_routes import dashboard_api_bp
        app.register_blueprint(dashboard_api_bp)
        force_log("📊 Blueprint Dashboard enregistré (préfixe /api/dashboard)")
    except Exception as e:
        force_log(f"⚠️ Erreur blueprint Dashboard: {e}")

    try:
        from jobs_routes import jobs_bp
        app.register_blueprint(jobs_bp)
        force_log("=" * 40)
        force_log("💼✅ Blueprint Jobs ENREGISTRÉ AVEC SUCCÈS")
        force_log("📍 Préfixe: /api/jobs")
        force_log("📡 Streaming SSE: /api/jobs/ai-site/stream/<id>")
        force_log("=" * 40)
    except Exception as e:
        force_log("=" * 40)
        force_log(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint Jobs")
        force_log(f"❌ Erreur: {e}")
        force_log("=" * 40)
        import traceback
        traceback.print_exc()

    # 🔐 2FA (Google Authenticator / TOTP) : routes + garde de connexion
    try:
        from twofa_routes import twofa_bp, init_twofa_guard
        app.register_blueprint(twofa_bp)
        init_twofa_guard(app)
        force_log("🔐✅ 2FA (TOTP) : blueprint + garde de connexion ENREGISTRÉS")
    except Exception as e:
        force_log(f"❌ Erreur enregistrement 2FA: {e}")
        import traceback
        traceback.print_exc()

    # ✉️ Inscription / connexion par e-mail + mot de passe
    try:
        from email_auth import email_auth_bp
        app.register_blueprint(email_auth_bp)
        force_log("✉️✅ Inscription par e-mail : blueprint ENREGISTRÉ")
    except Exception as e:
        force_log(f"❌ Erreur enregistrement inscription e-mail: {e}")
        import traceback
        traceback.print_exc()

    # 🧭 Complétion du profil après l'inscription (page /onboarding, avant le dashboard)
    try:
        from onboarding import onboarding_bp, init_onboarding
        app.register_blueprint(onboarding_bp)
        init_onboarding(app)
        force_log("🧭✅ Onboarding du profil : blueprint + garde du dashboard ENREGISTRÉS")
    except Exception as e:
        force_log(f"❌ Erreur enregistrement onboarding: {e}")
        import traceback
        traceback.print_exc()

    # 🛡️ Suspension de comptes (motif + levée automatique) et e-mails envoyés par l'admin
    try:
        from account_moderation import moderation_public_bp, moderation_admin_bp, init_moderation
        app.register_blueprint(moderation_public_bp)
        app.register_blueprint(moderation_admin_bp)
        init_moderation(app)
        force_log("🛡️✅ Modération (suspensions + e-mails admin) : blueprints + garde ENREGISTRÉS")
    except Exception as e:
        force_log(f"❌ Erreur enregistrement modération: {e}")
        import traceback
        traceback.print_exc()

    # 🔗 Connexion d'une plateforme Git (GitHub / GitLab / Bitbucket), une à la fois
    try:
        from git_integration_routes import git_integration_bp
        app.register_blueprint(git_integration_bp)
        force_log("🔗✅ Intégration Git : blueprint ENREGISTRÉ")
    except Exception as e:
        force_log(f"❌ Erreur enregistrement intégration Git: {e}")
        import traceback
        traceback.print_exc()

    # 🤖 GitHub Agent : déclare ses routes /api/v1/github-agent/* AVANT l'enregistrement du blueprint public
    try:
        from github_agent import init_github_agent
        init_github_agent(app)
        force_log("🤖✅ GitHub Agent : page /github-agent et routes API déclarées")
    except Exception as e:
        force_log(f"❌ Erreur GitHub Agent: {e}")
        import traceback
        traceback.print_exc()

    # 🔌 INDPNS Universal MCP Hub : /mcp (marketplace + serveur MCP), /my-integrations, /admin/mcp
    try:
        from mcp_hub_routes import init_mcp_hub
        init_mcp_hub(app, db)
        # Supabase : les tables du Hub sont créées après le passage RLS du démarrage, on le refait pour elles.
        if _use_supabase:
            neon_to_supabase.harden_rls(app.config['SQLALCHEMY_DATABASE_URI'], log=force_log)
        force_log("🔌✅ MCP Hub : /mcp, /my-integrations et /admin/mcp enregistrés")
    except Exception as e:
        force_log(f"❌ Erreur MCP Hub: {e}")
        import traceback
        traceback.print_exc()

    try:
        from api_public_routes import api_public_bp
        app.register_blueprint(api_public_bp)
        force_log("=" * 40)
        force_log("🌐✅ Blueprint API Public v1 ENREGISTRÉ AVEC SUCCÈS")
        force_log("📍 Préfixe: /api/v1")
        force_log("🔗 Endpoints: /ping, /me, /credits, /keys")
        force_log("=" * 40)
    except Exception as e:
        force_log("=" * 40)
        force_log(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint API Public v1")
        force_log(f"❌ Erreur: {e}")
        force_log("=" * 40)
        import traceback
        traceback.print_exc()

    try:
        from api_keys_routes import init_api_keys_routes
        init_api_keys_routes(app)
        force_log("=" * 40)
        force_log("🔑✅ Routes API Keys (gestion + test) INITIALISÉES")
        force_log("📍 Endpoints ajoutés:")
        force_log("   - GET  /api/user/api-keys/testable-endpoints")
        force_log("   - GET  /api/user/api-keys/<id>/details")
        force_log("   - POST /api/user/api-keys/test-key")
        force_log("=" * 40)
    except Exception as e:
        force_log("=" * 40)
        force_log(f"❌ ERREUR CRITIQUE: Échec init api_keys_routes")
        force_log(f"❌ Erreur: {e}")
        force_log("=" * 40)
        import traceback
        traceback.print_exc()

    try:
        from sso_routes import sso_bp
        app.register_blueprint(sso_bp)
        force_log("=" * 40)
        force_log("🔐✅ Blueprint SSO ENREGISTRÉ AVEC SUCCÈS")
        force_log("📍 Préfixe: /api/sso")
        force_log("=" * 40)
    except Exception as e:
        force_log("=" * 40)
        force_log(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint SSO")
        force_log(f"❌ Erreur: {e}")
        force_log("=" * 40)
        import traceback
        traceback.print_exc()

    try:
        from routes_translation import translation_bp
        app.register_blueprint(translation_bp)
        force_log("=" * 40)
        force_log("🌐✅ Blueprint Translation ENREGISTRÉ AVEC SUCCÈS")
        force_log("📍 Préfixe: /api/translate")
        force_log("🔗 Endpoints: /set-language, /stats, /clear-cache")
        force_log("=" * 40)
    except Exception as e:
        force_log("=" * 40)
        force_log(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint Translation")
        force_log(f"❌ Erreur: {e}")
        force_log("=" * 40)
        import traceback
        traceback.print_exc()

    # ============================================================
    # 🆕🆕🆕 BLUEPRINT PLUGINS (Vercel, Render, GitHub, etc.)
    # ============================================================
    try:
        from plugins_routes import plugins_bp
        app.register_blueprint(plugins_bp)
        from plugin_connect_routes import plugin_connect_bp          # page « Install » + OAuth (comme ChatGPT)
        app.register_blueprint(plugin_connect_bp)
        force_log("=" * 40)
        force_log("🧩✅ Blueprint Plugins ENREGISTRÉ AVEC SUCCÈS")
        force_log("📍 Préfixe: /api/plugins")
        force_log("🔗 Endpoints:")
        force_log("   - GET  /api/plugins/list")
        force_log("   - GET  /api/plugins/connected")
        force_log("   - POST /api/plugins/<slug>/connect")
        force_log("   - POST /api/plugins/<slug>/disconnect")
        force_log("   - GET  /api/plugins/<slug>/status")
        force_log("   - POST /api/plugins/deploy")
        force_log("   - POST /api/plugins/deploy-from-chat")
        force_log("=" * 40)
    except Exception as e:
        force_log("=" * 40)
        force_log(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint Plugins")
        force_log(f"❌ Erreur: {e}")
        force_log("=" * 40)
        import traceback
        traceback.print_exc()

    # ============================================================
    # 🌐 BLUEPRINT HOSTING (sites Forge : nom réservé + Render, versions, rollback)
    # ============================================================
    try:
        from models_hosting import ensure_hosting_tables
        from hosting_routes import hosting_bp
        with app.app_context():
            ensure_hosting_tables()
        app.register_blueprint(hosting_bp)
        force_log("🌐✅ Blueprint Hosting ENREGISTRÉ (/api/hosting/*, /s/<name>)")
        from hosting_monitor import start_monitor
        start_monitor(app)
        # Reprise automatique des générations / mises à jour interrompues par un redémarrage du serveur
        from forge_supervisor import start_supervisor
        start_supervisor(app)
    except Exception as e:
        force_log(f"❌ ERREUR: Échec enregistrement blueprint Hosting: {e}")
        import traceback
        traceback.print_exc()

    # ============================================================
    # 🧠 INDPNSAI (modèle par défaut, hébergé sur Hugging Face)
    # Garde le Space éveillé + modèle chargé, et suit son état (INDPNSAI_BASE_URL requis)
    # ============================================================
    try:
        from indpns_keepalive import start_keepalive as start_indpnsai_keepalive
        if start_indpnsai_keepalive():
            force_log("🧠✅ IndpnsAI keep-alive démarré")
        else:
            force_log("🧠⚠️ IndpnsAI keep-alive inactif (INDPNSAI_BASE_URL absent ou INDPNSAI_KEEPALIVE=0)")
    except Exception as e:
        force_log(f"⚠️ IndpnsAI keep-alive non démarré: {e}")

    # ============================================================
    # 🤖 BLUEPRINT AGENT CHAT (réflexion en direct + fichiers joints)
    # ============================================================
    try:
        from chat_stream_routes import agent_chat_bp
        app.register_blueprint(agent_chat_bp)
        force_log("🤖✅ Blueprint Agent Chat ENREGISTRÉ (POST /api/gemini/chat/agent/stream, /api/gemini/chat/message_with_files)")
    except Exception as e:
        force_log(f"❌ ERREUR: Échec enregistrement blueprint Agent Chat: {e}")
        import traceback
        traceback.print_exc()

    # ============================================================
    # 👁️ BLUEPRINT APERÇU INTÉGRÉ (le site généré s'affiche dans la plateforme, avant la mise en ligne)
    # ============================================================
    try:
        from site_preview import preview_bp
        app.register_blueprint(preview_bp)
        force_log("👁️✅ Blueprint Aperçu ENREGISTRÉ (/preview/<jeton>/, /api/chat/site-job/<id>/preview)")
    except Exception as e:
        force_log(f"❌ ERREUR: Échec enregistrement blueprint Aperçu: {e}")
        import traceback
        traceback.print_exc()

    # ============================================================
    # 🆕🆕🆕 BLUEPRINT MODELS (Catalogue de modèles IA)
    # ============================================================
    try:
        from model_routes import models_bp
        app.register_blueprint(models_bp)
        force_log("=" * 40)
        force_log("📚✅ Blueprint Models ENREGISTRÉ AVEC SUCCÈS")
        force_log("📍 Préfixe: /api/models")
        force_log("🔗 Endpoints:")
        force_log("   - GET  /api/models")
        force_log("   - GET  /api/models/available")
        force_log("   - GET  /api/models/<model_id>")
        force_log("=" * 40)
    except Exception as e:
        force_log("=" * 40)
        force_log(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint Models")
        force_log(f"❌ Erreur: {e}")
        force_log("=" * 40)
        import traceback
        traceback.print_exc()

    force_log("=" * 60)
    force_log("✅ TOUS LES BLUEPRINTS ENREGISTRÉS")
    force_log("=" * 60)


# ============================================================
# 🆕🆕🆕 SEED DU CATALOGUE PLUGINS — ULTRA ROBUSTE
# ============================================================
def seed_plugins_catalog():
    """
    Seed le catalogue des plugins au démarrage.
    ULTRA ROBUSTE :
    - force_log() pour être sûr que les logs sortent (logger + print + flush)
    - Tentative 1 : via plugins_handlers.seed_plugin_catalog()
    - Tentative 2 : fallback SQL brut en dur (indépendant de plugins_config)
    - Vérification post-seed avec comptage
    - Rollback en cas d'erreur pour éviter les transactions bloquées
    """
    force_log("=" * 60)
    force_log("🧩 [SEED_ROBUST] Démarrage du seed catalogue plugins")
    force_log("=" * 60)

    # ============================================================
    # TENTATIVE 1 : via plugins_handlers
    # ============================================================
    try:
        force_log("🧩 [SEED_ROBUST] Tentative 1 : import plugins_handlers...")
        from plugins_handlers import seed_plugin_catalog
        force_log("🧩 [SEED_ROBUST] Import OK. Appel de seed_plugin_catalog()...")

        with app.app_context():
            count = seed_plugin_catalog()
            force_log(f"🧩 [SEED_ROBUST] seed_plugin_catalog() a retourné : {count}")

            result = db.session.execute(
                text("SELECT COUNT(*) FROM plugin_catalog WHERE is_active = TRUE")
            ).scalar()
            force_log(f"🧩 [SEED_ROBUST] Total plugins actifs en DB : {result}")

            if result and result > 0:
                force_log(f"✅ [SEED_ROBUST] SUCCÈS tentative 1 : {result} plugins actifs")
                force_log("=" * 60)
                return
            else:
                force_log("⚠️ [SEED_ROBUST] Tentative 1 n'a inséré aucun plugin. Passage au fallback SQL brut.")
                try:
                    db.session.rollback()
                except Exception:
                    pass

    except Exception as e:
        force_log(f"⚠️ [SEED_ROBUST] Tentative 1 a échoué : {e}")
        import traceback
        traceback.print_exc()
        try:
            db.session.rollback()
        except Exception:
            pass

    # ============================================================
    # TENTATIVE 2 : INSERT SQL brut en dur
    # (indépendant de plugins_config.py, donc robuste)
    # ============================================================
    force_log("=" * 60)
    force_log("🧩 [SEED_ROBUST] Tentative 2 : INSERT SQL brut en dur")
    force_log("=" * 60)

    PLUGINS_HARDCODED = [
        ('github', 'GitHub', 'Create repo and push generated code', 'code', '#ffffff', '#0d1117', 'github', True, 'pat', 'https://github.com/settings/tokens'),
        ('render', 'Render', 'Deploy web sites, APIs and databases', 'host', '#0f766e', '#ffffff', 'render', True, 'api_key', 'https://dashboard.render.com/u/settings#api-keys'),
        ('vercel', 'Vercel', 'Deploy front-end sites and apps', 'host', '#111113', '#ffffff', 'vercel', True, 'api_key', 'https://vercel.com/account/tokens'),
        ('netlify', 'Netlify', 'Host static sites in one click', 'host', '#0e9aa7', '#ffffff', 'netlify', True, 'oauth', 'https://docs.netlify.com/api/get-started/'),
        ('cloudflare', 'Cloudflare Pages', 'Fast sites on the Cloudflare network', 'host', '#f38020', '#ffffff', 'cloudflare', True, 'api_key', 'https://dash.cloudflare.com/profile/api-tokens'),
        ('railway', 'Railway', 'Deploy APIs and databases in seconds', 'host', '#6d28d9', '#ffffff', 'railway', True, 'api_key', 'https://railway.app/account/tokens'),
        ('docker', 'Docker Hub', 'Push and pull container images', 'deploy', '#2496ed', '#ffffff', 'docker', True, 'api_key', 'https://hub.docker.com/settings/security'),
        ('mongodb', 'MongoDB Atlas', 'Managed MongoDB database', 'db', '#13aa52', '#ffffff', 'mongodb', True, 'api_key', 'https://www.mongodb.com/docs/atlas/configure-api-access/'),
        ('gitlab', 'GitLab', 'Git repo, CI/CD and more', 'code', '#fc6d26', '#ffffff', 'gitlab', False, 'pat', 'https://gitlab.com/-/profile/personal_access_tokens'),
        ('bitbucket', 'Bitbucket', 'Git repository by Atlassian', 'code', '#0052cc', '#ffffff', 'bitbucket', False, 'api_key', 'https://bitbucket.org/account/settings/app-passwords/'),
        ('flyio', 'Fly.io', 'Run apps close to your users', 'host', '#7c3aed', '#ffffff', 'flyio', False, 'api_key', 'https://fly.io/user/personal_access_tokens'),
        ('firebase', 'Firebase Hosting', 'Google hosting for sites and apps', 'host', '#ffa000', '#1a1a1a', 'firebase', False, 'oauth', 'https://firebase.google.com/docs/hosting/api-deploy'),
        ('digitalocean', 'DigitalOcean', 'Servers and App Platform', 'host', '#0069ff', '#ffffff', 'digitalocean', False, 'oauth', 'https://docs.digitalocean.com/reference/api/'),
        ('heroku', 'Heroku', 'Deploy Python, Node and more', 'host', '#430098', '#ffffff', 'heroku', False, 'oauth', 'https://devcenter.heroku.com/articles/platform-api-reference'),
        ('supabase', 'Supabase', 'Open-source Firebase alternative', 'db', '#3ecf8e', '#1a1a1a', 'supabase', False, 'api_key', 'https://supabase.com/dashboard/account/tokens'),
        ('openai', 'OpenAI', 'GPT models and API', 'ci', '#10a37f', '#ffffff', 'openai', False, 'api_key', 'https://platform.openai.com/api-keys'),
        ('anthropic', 'Anthropic', 'Claude models', 'ci', '#d97706', '#ffffff', 'anthropic', False, 'api_key', 'https://console.anthropic.com/account/keys'),
        ('slack', 'Slack', 'Send notifications to Slack', 'ci', '#4a154b', '#ffffff', 'slack', False, 'oauth', 'https://api.slack.com/apps'),
        ('discord', 'Discord', 'Send notifications to Discord', 'ci', '#5865f2', '#ffffff', 'discord', False, 'oauth', 'https://discord.com/developers/applications'),
        ('notion', 'Notion', 'Sync docs to Notion', 'ci', '#000000', '#ffffff', 'notion', False, 'oauth', 'https://developers.notion.com/docs/authorization'),
        ('linear', 'Linear', 'Create issues in Linear', 'ci', '#5e6ad2', '#ffffff', 'linear', False, 'oauth', 'https://developers.linear.app/docs'),
        ('stripe', 'Stripe', 'Accept payments', 'ci', '#635bff', '#ffffff', 'stripe', False, 'api_key', 'https://dashboard.stripe.com/apikeys'),
        ('aws', 'AWS', 'Amazon Web Services', 'deploy', '#232f3e', '#ff9900', 'aws', False, 'api_key', None),
        ('azure', 'Azure', 'Microsoft Azure cloud', 'deploy', '#0078d4', '#ffffff', 'azure', False, 'oauth', None),
        ('gcp', 'Google Cloud', 'Google Cloud Platform', 'deploy', '#4285f4', '#ffffff', 'gcp', False, 'oauth', None),
        ('kubernetes', 'Kubernetes', 'Orchestrate containers at scale', 'deploy', '#326ce5', '#ffffff', 'kubernetes', False, 'api_key', None),
        ('postgres', 'PostgreSQL', 'Relational database', 'db', '#336791', '#ffffff', 'postgres', False, 'api_key', None),
        ('ghpages', 'GitHub Pages', 'Free static site from a repository', 'host', '#24292f', '#ffffff', 'ghpages', False, 'pat', None),
        ('amplify', 'AWS Amplify', 'Hosting and continuous deployment on AWS', 'host', '#232f3e', '#ff9900', 'amplify', False, 'oauth', None),
        ('surge', 'Surge', 'Publish a static site from CLI', 'host', '#1f2937', '#ffffff', 'surge', False, 'api_key', None),
        ('git', 'Git', 'Local git operations', 'code', '#f14e32', '#ffffff', 'git', False, 'api_key', None),
        ('npm', 'npm', 'Publish packages to npm registry', 'code', '#cb3837', '#ffffff', 'npm', False, 'api_key', 'https://www.npmjs.com/settings/tokens'),
        ('pypi', 'PyPI', 'Publish Python packages', 'code', '#3775a9', '#ffffff', 'pypi', False, 'api_key', 'https://pypi.org/manage/account/token/'),
        ('nuget', 'NuGet', 'Publish .NET packages', 'code', '#004880', '#ffffff', 'nuget', False, 'api_key', 'https://www.nuget.org/account/apikeys'),
    ]

    try:
        with app.app_context():
            # Vérifier d'abord que la table existe
            inspector = inspect(db.engine)
            if 'plugin_catalog' not in inspector.get_table_names():
                force_log("❌ [SEED_ROBUST] Table 'plugin_catalog' INTROUVABLE ! Impossible d'insérer.")
                force_log("   → migrations.py n'a pas créé la table. Vérifie les logs de run_migrations.")
                return

            force_log(f"🧩 [SEED_ROBUST] Insertion de {len(PLUGINS_HARDCODED)} plugins en SQL brut...")
            inserted = 0
            failed = 0

            for plugin in PLUGINS_HARDCODED:
                slug, name, desc, cat, bg, fg, logo, popular, auth, docs = plugin
                try:
                    result = db.session.execute(text("""
                        INSERT INTO plugin_catalog 
                            (slug, name, description, category, icon_bg, icon_fg, logo_key, is_popular, is_active, auth_type, docs_url, created_at, updated_at)
                        VALUES 
                            (:slug, :name, :desc, :cat, :bg, :fg, :logo, :popular, TRUE, :auth, :docs, NOW(), NOW())
                        ON CONFLICT (slug) DO UPDATE SET
                            name = EXCLUDED.name,
                            description = EXCLUDED.description,
                            category = EXCLUDED.category,
                            icon_bg = EXCLUDED.icon_bg,
                            icon_fg = EXCLUDED.icon_fg,
                            logo_key = EXCLUDED.logo_key,
                            is_popular = EXCLUDED.is_popular,
                            is_active = TRUE,
                            auth_type = EXCLUDED.auth_type,
                            docs_url = EXCLUDED.docs_url,
                            updated_at = NOW()
                    """), {
                        'slug': slug, 'name': name, 'desc': desc, 'cat': cat,
                        'bg': bg, 'fg': fg, 'logo': logo, 'popular': popular,
                        'auth': auth, 'docs': docs
                    })
                    if result.rowcount > 0:
                        inserted += 1
                except Exception as ins_err:
                    failed += 1
                    force_log(f"⚠️ [SEED_ROBUST] Échec insertion {slug}: {ins_err}")
                    try:
                        db.session.rollback()
                    except Exception:
                        pass

            db.session.commit()
            force_log(f"🧩 [SEED_ROBUST] Résultat : {inserted} insérés/mis à jour, {failed} échecs")

            # Vérification finale
            final_count = db.session.execute(
                text("SELECT COUNT(*) FROM plugin_catalog WHERE is_active = TRUE")
            ).scalar()
            force_log(f"✅ [SEED_ROBUST] TOTAL FINAL en DB : {final_count} plugins actifs")
            force_log("=" * 60)

    except Exception as e:
        force_log(f"❌ [SEED_ROBUST] Erreur fatale tentative 2 : {e}")
        import traceback
        traceback.print_exc()
        try:
            db.session.rollback()
        except Exception:
            pass


# ============================================================
# 🆕🆕🆕 ROUTE PLUGINS (page HTML)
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
                force_log(f"⚠️ [plugins_page] Impossible de charger l'email: {e}")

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

            force_log(f"🧩 Accès page Plugins par user {user_id}")

            return render_template('plugins.html', user=user_info)

        except Exception as e:
            force_log(f"❌ Erreur dans plugins_page: {str(e)}")
            import traceback
            traceback.print_exc()
            return redirect(url_for('dashboard'))

    force_log("🧩✅ Route /plugins enregistrée")


# ============================================================
# 🆕🆕🆕 ROUTE DE DEBUG : FORCER LE SEED MANUELLEMENT
# ============================================================
def register_force_seed_route():
    """
    Route de debug pour forcer le seed du catalogue plugins.
    Accessible sans login (à supprimer après résolution).
    """
    from flask import jsonify

    @app.route('/api/plugins/force-seed', methods=['GET', 'POST'])
    def force_seed_plugins():
        """Force le seed du catalogue plugins."""
        force_log("🧩 [FORCE_SEED] Requête reçue sur /api/plugins/force-seed")

        try:
            force_log("🧩 [FORCE_SEED] Tentative via plugins_handlers.seed_plugin_catalog...")
            from plugins_handlers import seed_plugin_catalog
            count = seed_plugin_catalog()
            force_log(f"🧩 [FORCE_SEED] seed_plugin_catalog() a retourné : {count}")

            with app.app_context():
                result = db.session.execute(
                    text("SELECT COUNT(*) FROM plugin_catalog WHERE is_active = TRUE")
                ).scalar()
                force_log(f"🧩 [FORCE_SEED] Total plugins actifs : {result}")

                if result == 0:
                    # Fallback : forcer le seed SQL brut
                    force_log("🧩 [FORCE_SEED] 0 plugins, tentative SQL brut...")
                    seed_plugins_catalog()
                    result = db.session.execute(
                        text("SELECT COUNT(*) FROM plugin_catalog WHERE is_active = TRUE")
                    ).scalar()
                    force_log(f"🧩 [FORCE_SEED] Après fallback SQL : {result}")

                return jsonify({
                    'success': result > 0,
                    'count_returned': count,
                    'count_in_db': result,
                    'message': f'{result} plugins actifs en DB' if result > 0 else 'Échec : 0 plugins en DB',
                })

        except Exception as e:
            import traceback
            tb = traceback.format_exc()
            force_log(f"❌ [FORCE_SEED] Erreur : {e}")
            force_log(tb)
            return jsonify({
                'success': False,
                'error': str(e),
                'traceback': tb,
            }), 500

    force_log("🧩✅ Route /api/plugins/force-seed enregistrée (DEBUG)")


# ============================================================
# INITIALISATION ET DÉMARRAGE
# ============================================================

force_log("🚀 [BOOT] Démarrage séquence d'initialisation...")

# Étape 1 : Routes
force_log("🚀 [BOOT] Étape 1/7 : init_routes(app)")
init_routes(app)

# Mode invité : /demo et /api/demo/chat (limites côté serveur, voir guest_demo.py)
try:
    from guest_demo import register_guest_demo
    register_guest_demo(app, db)
except Exception as _demo_err:
    force_log(f"⚠️ Démo invité non chargée : {type(_demo_err).__name__}: {_demo_err}")

# SEO public endpoints: sitemap.xml and robots.txt
try:
    from seo_routes import register_seo_routes
    register_seo_routes(app)
    force_log("🔎 Routes SEO enregistrées (/sitemap.xml, /robots.txt)")
except Exception as seo_error:
    force_log(f"⚠️ Erreur lors de l'enregistrement des routes SEO : {seo_error}")
    raise

# Étape 2 : Blueprints
force_log("🚀 [BOOT] Étape 2/7 : register_blueprints()")
register_blueprints()

# Étape 3 : Seed plugins (ultra robuste)
force_log("🚀 [BOOT] Étape 3/7 : seed_plugins_catalog()")
seed_plugins_catalog()

# Étape 4 : Route /plugins
force_log("🚀 [BOOT] Étape 4/7 : register_plugins_route()")
register_plugins_route()

# Étape 4 bis : Route /deploy-website (page Deploy a website)
try:
    from deploy_site_routes import register_deploy_site_route
    register_deploy_site_route(app)
    force_log("🌐✅ Route /deploy-website enregistrée")
except Exception as _deploy_site_err:
    force_log(f"⚠️ Route /deploy-website non enregistrée : {_deploy_site_err}")

# Étape 5 : Route debug force-seed
force_log("🚀 [BOOT] Étape 5/7 : register_force_seed_route()")
register_force_seed_route()

# Étape 6 : Cleanup appels
force_log("🚀 [BOOT] Étape 6/7 : start_call_cleanup()")
start_call_cleanup()

# Étape 7 : Cleanup AI Site
if app.config['AI_SITE_STREAM_ENABLED']:
    force_log("🚀 [BOOT] Étape 7/7 : start_ai_site_cleanup()")
    start_ai_site_cleanup()
else:
    force_log("ℹ️ Nettoyage AI Site désactivé (streaming désactivé)")

force_log("🚀 [BOOT] ✅ Séquence d'initialisation terminée")

# Système de nommage (optionnel)
try:
    from file_namer import ContentAnalyzer, FileNameGenerator
    force_log("✅ Système de nommage intelligent chargé")
except ImportError:
    logger.debug("ℹ️ Système de nommage non disponible")

# ============================================================
# AFFICHAGE DE LA CONFIGURATION FINALE
# ============================================================
force_log("=" * 80)
force_log("🚀 MINDUS FORGE - DÉMARRAGE COMPLET")
force_log("=" * 80)
force_log(f"🐘 PostgreSQL: {'✅' if app.config.get('SQLALCHEMY_DATABASE_URI') else '❌'}")
force_log(f"🔐 OAuth GitHub: {'✅' if app.config['GITHUB_CLIENT_ID'] else '❌'}")
if app.config['GITHUB_CLIENT_ID']:
    force_log("   Scopes GitHub demandés: repo workflow user:email read:user")
force_log(f"🔐 OAuth GitLab: {'✅' if app.config['GITLAB_CLIENT_ID'] else '❌'}")
force_log(f"🔐 OAuth Bitbucket: {'✅' if app.config['BITBUCKET_CLIENT_ID'] else '❌'}")
force_log(f"🔐 OAuth Indpns: {'✅' if app.config['INDPNS_CLIENT_ID'] else '❌'}")
force_log(f"🔐 OAuth Google: {'✅' if google_auth.is_configured(app) else '❌'}")

if app.config['INDPNS_CLIENT_ID']:
    force_log(f"   ├─ Redirect URI : {app.config['INDPNS_REDIRECT_URI']}")
    force_log(f"   ├─ Authorize    : {app.config['INDPNS_AUTHORIZE_URL']}")
    force_log(f"   └─ Scope        : {app.config['INDPNS_SCOPE']}")

# 🆕 Providers IA
force_log("=" * 60)
force_log("🤖 PROVIDERS IA (multi-provider fallback)")
force_log("=" * 60)
force_log(f"   OpenAI    : {'✅ configurée' if app.config.get('OPENAI_API_KEY') else '❌ non configurée'}")
force_log(f"   Anthropic : {'✅ configurée' if app.config.get('ANTHROPIC_API_KEY') else '❌ non configurée'}")
force_log(f"   OpenRouter: {'✅ configurée' if app.config.get('DEEPSEEK_API_KEY') else '❌ non configurée'}")
force_log(f"   DeepSeek  : {'✅ configurée' if app.config.get('DEEPSEEK_DIRECT_API_KEY') else '❌ non configurée'}")
force_log("=" * 60)

# 🆕 Model Catalog
force_log("=" * 60)
force_log("📚 MODEL CATALOG (source de vérité IA)")
force_log("=" * 60)
try:
    from model_catalog import (
        get_available_models,
        get_free_models,
        get_all_models,
        DEFAULT_MODEL_ID,
        FALLBACK_MODEL_ID,
    )
    _available = get_available_models()
    _free = get_free_models()
    _all = get_all_models()
    force_log(f"   Total modèles     : {len(_all)}")
    force_log(f"   Modèles gratuits  : {len(_free)}")
    force_log(f"   Modèles dispo     : {len(_available)}/{len(_all)}")
    force_log(f"   Modèle par défaut : {DEFAULT_MODEL_ID}")
    force_log(f"   Fallback final    : {FALLBACK_MODEL_ID}")
    force_log(f"   Endpoint API      : GET /api/models")
except Exception as e:
    force_log(f"   ❌ Impossible de charger model_catalog: {e}")
force_log("=" * 60)

force_log(f"📦 GitHub PAT: {'✅ (admin only)' if app.config['GITHUB_PAT_TOKEN'] else '❌ (non utilisé)'}")
force_log(f"💳 Stripe: {'✅' if app.config['STRIPE_SECRET_KEY'] else '❌'}")
force_log(f"🌍 Explore Hub: {'✅' if 'shared_repositories' in db.metadata.tables else '❌'}")
force_log(f"🌐 Translation Cache: {'✅' if 'translation_cache' in db.metadata.tables else '❌'}")
force_log(f"🔑 Tokens personnels: {'✅' if 'user_personal_tokens' in db.metadata.tables else '❌'}")
force_log(f"👑 Codes VIP: {'✅' if 'vip_codes' in db.metadata.tables else '❌'}")
force_log(f"👑 Admin Dashboard: {'✅ (colonne is_admin ajoutée)'}")
force_log(f"🔐 VIP Access Code: {'✅ configuré' if app.config.get('VIP_ACCESS_CODE') else '❌ non configuré'}")
force_log(f"🔐 Admin Access Code: {'✅ configuré' if app.config.get('ADMIN_ACCESS_CODE') else '❌ non configuré'}")
force_log(f"🤖 API Providers: {'✅' if 'api_providers' in db.metadata.tables else '❌'}")
force_log(f"🔑 API Keys Management: {'✅' if 'api_provider_keys' in db.metadata.tables else '❌'}")
force_log(f"🔔 Notifications: {'✅' if 'notifications' in db.metadata.tables else '❌'}")
force_log(f"📧 Assigned Email VIP: {'✅' if 'assigned_email' in db.metadata.tables.get('vip_codes', {}).columns else '❌'}")
force_log(f"⏸️ Generation Tasks (Continue): {'✅' if 'generation_tasks' in db.metadata.tables else '❌'}")
force_log(f"💬 Direct Messages: {'✅' if 'direct_conversations' in db.metadata.tables else '❌'}")
force_log(f"📞 Call Sessions: {'✅' if 'call_sessions' in db.metadata.tables else '❌'}")
force_log(f"👤 Profile System: {'✅' if 'user_profiles' in db.metadata.tables else '❌'}")
force_log(f"📋 User Skills: {'✅' if 'user_skills' in db.metadata.tables else '❌'}")
force_log(f"💼 User Experiences: {'✅' if 'user_experiences' in db.metadata.tables else '❌'}")
force_log(f"🎓 User Educations: {'✅' if 'user_educations' in db.metadata.tables else '❌'}")
force_log(f"⭐ User Recommendations: {'✅' if 'user_recommendations' in db.metadata.tables else '❌'}")
force_log(f"🔗 User Connections: {'✅' if 'user_connections' in db.metadata.tables else '❌'}")
force_log(f"🖼️ Avatar Storage (BYTEA): {'✅' if 'avatar_data' in db.metadata.tables.get('users', {}).columns else '❌'}")
force_log(f"🖼️ Cover Storage (BYTEA): {'✅' if 'cover_data' in db.metadata.tables.get('user_profiles', {}).columns else '❌'}")
force_log(f"🎟️ Licenses (AppSumo/Trial): {'✅' if 'licenses' in db.metadata.tables else '❌'}")
force_log(f"💼 Job Offers: {'✅' if 'job_offers' in db.metadata.tables else '❌'}")
force_log(f"📝 Job Applications: {'✅' if 'job_applications' in db.metadata.tables else '❌'}")
force_log(f"🧩 Plugins Page: ✅ (route /plugins enregistrée)")
force_log(f"🧩 Plugin Catalog: {'✅' if 'plugin_catalog' in db.metadata.tables else '❌'}")
force_log(f"🧩 User Plugin Connections: {'✅' if 'user_plugin_connections' in db.metadata.tables else '❌'}")
force_log(f"🧩 Force Seed Route: ✅ /api/plugins/force-seed")
force_log(f"🧩 Monkey-Patch ChatEngine: ✅ (user_id + tools injectés)")
force_log(f"📚 Models Endpoint: ✅ /api/models")

# ============================================================
# VÉRIFICATIONS SSO ÉCOSYSTÈME INDPNS
# ============================================================
force_log("=" * 80)
force_log("🔐 SSO ÉCOSYSTÈME INDPNS")
force_log("=" * 80)
if app.config.get('JWT_SECRET_KEY'):
    force_log(f"🔐 JWT Secret Key: ✅ configurée")
    force_log(f"🌐 Issue Token Endpoint: {app.config.get('BASE_URL', 'https://forge.indpns.com')}/api/sso/issue-token")
    force_log(f"🌐 Whoami Endpoint: {app.config.get('BASE_URL', 'https://forge.indpns.com')}/api/sso/whoami")
    force_log(f"🌐 SSO Info Endpoint: {app.config.get('BASE_URL', 'https://forge.indpns.com')}/api/sso/info")
else:
    force_log("🔐 JWT Secret Key: ❌ NON configurée")

if app.config.get('INTERNAL_API_TOKEN'):
    force_log(f"🔐 Internal API Token: ✅ configuré")
else:
    force_log(f"🔐 Internal API Token: ⚠️ non configuré")

# ============================================================
# NOUVELLES VÉRIFICATIONS AI SITE + CV ANALYSIS
# ============================================================
force_log("=" * 80)
force_log("🆕 MINDUS FORGE — AI JOB SITE GENERATOR (Phase 1)")
force_log("=" * 80)
force_log(f"💳 Credit Packs Table: {'✅' if 'credit_packs' in db.metadata.tables else '❌'}")
force_log(f"🎨 Job Site Templates: {'✅' if 'job_site_templates' in db.metadata.tables else '❌'}")
force_log(f"📦 Job Site Presets: {'✅' if 'job_site_presets' in db.metadata.tables else '❌'}")
force_log(f"📄 Job Application Files: {'✅' if 'job_application_files' in db.metadata.tables else '❌'}")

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
        force_log(f"📊 AI Site Quotas (Subscription): {'✅ 5/5 champs' if ai_site_ready else '❌ incomplet'}")
        force_log(f"📊 CV Analysis Quotas (Subscription): {'✅ 5/5 champs' if cv_analysis_ready else '❌ incomplet'}")
        force_log(f"📊 Feature Flags (Subscription): {'✅ 3/3 champs' if features_ready else '❌ incomplet'}")
    else:
        force_log("⚠️ Table subscriptions non trouvée dans metadata")
except Exception as e:
    force_log(f"⚠️ Erreur vérification quotas subscription: {e}")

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
        force_log(f"📊 AI Site Fields (JobOffer): {'✅ 3/3 champs' if job_ai_site_ready else '❌ incomplet'}")
        force_log(f"📊 Application Form Fields (JobOffer): {'✅ 8/8 champs' if job_form_ready else '❌ incomplet'}")
    else:
        force_log("⚠️ Table job_offers non trouvée dans metadata")
except Exception as e:
    force_log(f"⚠️ Erreur vérification champs job_offers: {e}")

try:
    if 'job_site_templates' in db.metadata.tables:
        tpl_columns = db.metadata.tables['job_site_templates'].columns
        streaming_ready = all(f in tpl_columns for f in [
            'stream_buffer', 'stream_progress', 'chunk_count', 'stream_started_at'
        ])
        force_log(f"📊 Streaming Fields (JobSiteTemplate): {'✅ 4/4 champs' if streaming_ready else '❌ incomplet'}")
    else:
        force_log("⚠️ Table job_site_templates non trouvée dans metadata")
except Exception as e:
    force_log(f"⚠️ Erreur vérification streaming fields: {e}")

force_log("=" * 80)

# ============================================================
# 🆕🆕🆕 VÉRIFICATION DES TABLES PLUGINS
# ============================================================
force_log("=" * 80)
force_log("🧩 PLUGINS SYSTEM — VÉRIFICATION FINALE")
force_log("=" * 80)
try:
    if 'plugin_catalog' in db.metadata.tables:
        force_log(f"🧩 Plugin Catalog Table: ✅")
        pc_columns = db.metadata.tables['plugin_catalog'].columns
        required_pc = ['slug', 'name', 'description', 'category', 'icon_bg', 'icon_fg', 'logo_key', 'auth_type']
        missing_pc = [f for f in required_pc if f not in pc_columns]
        if not missing_pc:
            force_log(f"   ✅ Colonnes essentielles ({len(required_pc)}/{len(required_pc)}) présentes")
        else:
            force_log(f"   ❌ Colonnes manquantes: {missing_pc}")
    else:
        force_log("🧩 Plugin Catalog Table: ❌ NON TROUVÉE")

    if 'user_plugin_connections' in db.metadata.tables:
        force_log(f"🧩 User Plugin Connections: ✅")
        upc_columns = db.metadata.tables['user_plugin_connections'].columns
        required_upc = ['user_id', 'plugin_slug', 'api_key', 'access_token', 'is_active', 'connected_at']
        missing_upc = [f for f in required_upc if f not in upc_columns]
        if not missing_upc:
            force_log(f"   ✅ Colonnes essentielles ({len(required_upc)}/{len(required_upc)}) présentes")
        else:
            force_log(f"   ❌ Colonnes manquantes: {missing_upc}")
    else:
        force_log("🧩 User Plugin Connections: ❌ NON TROUVÉE")
except Exception as e:
    force_log(f"⚠️ Erreur vérification plugins: {e}")

force_log("=" * 80)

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
            force_log(f"📦 Presets officiels en DB: {preset_count}")

        if 'job_site_templates' in tables:
            generating_count = db.session.execute(
                text("SELECT COUNT(*) FROM job_site_templates WHERE generation_status = 'generating'")
            ).scalar()
            force_log(f"🎨 Générations AI en cours: {generating_count}")

        # 🆕 Vérification finale des plugins
        if 'plugin_catalog' in tables:
            plugin_count = db.session.execute(
                text("SELECT COUNT(*) FROM plugin_catalog WHERE is_active = TRUE")
            ).scalar()
            force_log(f"🧩 Plugins actifs en DB: {plugin_count}")

        if 'user_plugin_connections' in tables:
            active_connections = db.session.execute(
                text("SELECT COUNT(*) FROM user_plugin_connections WHERE is_active = TRUE")
            ).scalar()
            force_log(f"🧩 Connexions utilisateur actives: {active_connections}")

    except Exception as e:
        force_log(f"⚠️ Erreur vérification finale: {e}")

# ============================================================
# MESSAGE FINAL
# ============================================================
force_log("=" * 80)
force_log("💡 INFORMATIONS IMPORTANTES")
force_log("=" * 80)
force_log("💼 Job Board: Système d'offres d'emploi complet")
force_log("🆕 AI JOB SITE GENERATOR (Phase 4 - Streaming temps réel)")
force_log("🆕🌐 API PUBLIC v1 + TEST DE CLÉS")
force_log("🆕🔐 SSO ÉCOSYSTÈME INDPNS")
force_log("🆕🔐 OAUTH INDPNS (ÉCOSYSTÈME)")
force_log("🆕🧩 PLUGINS SYSTEM (Vercel, Render, GitHub, etc.)")
force_log("🆕🧩 PLUGINS PAGE (route /plugins)")
force_log("🆕🧩 FORCE SEED ROUTE (/api/plugins/force-seed)")
force_log("🆕🤖 MONKEY-PATCH ChatEngine (injection user_id + tools)")
force_log("🆕🎯 MULTI-PROVIDER IA (OpenAI → Claude → OpenRouter → DeepSeek)")
force_log("🆕📚 MODEL CATALOG (source de vérité IA + /api/models)")
force_log("🌐 TRADUCTION AUTOMATIQUE (DeepL + Cache DB)")
force_log("📡 STREAMING SSE (temps réel)")
force_log("=" * 80)
force_log("🔍 LOGGING ACTIF EN MODE DEBUG")
force_log("=" * 80)

# ============================================================
# 🌐 PRÉCHAUFFAGE DU CACHE DE TRADUCTION (arrière-plan, après le démarrage)
# Traduit à l'avance les textes _() en français/espagnol pour que la première
# visite de chaque page soit rapide. Ne bloque pas le démarrage et ne peut pas
# faire planter le site. Désactivable : variable Render PREWARM_LANGS=off
# ============================================================
try:
    from prewarm_translations import start_background_prewarm
    start_background_prewarm(app)
except Exception as _prewarm_err:
    force_log(f"⚠️ Préchauffage des traductions indisponible: {_prewarm_err}")

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)

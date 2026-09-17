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

# Niveau de logging: DEBUG pour voir absolument tout
LOG_LEVEL = os.environ.get('LOG_LEVEL', 'DEBUG').upper()

# Configuration du logging avec format détaillé
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.DEBUG),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.StreamHandler(sys.stderr)
    ]
)

# Logger principal
logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)

# Logger pour SQLAlchemy (afficher les requêtes SQL)
logging.getLogger('sqlalchemy.engine').setLevel(logging.INFO)
logging.getLogger('sqlalchemy.engine.Engine').setLevel(logging.INFO)

# Logger pour les routes jobs
jobs_logger = logging.getLogger('jobs_routes')
jobs_logger.setLevel(logging.DEBUG)

# Logger pour les handlers jobs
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

# Configuration OAuth
app.config['GITHUB_CLIENT_ID'] = os.environ.get('GITHUB_CLIENT_ID')
app.config['GITHUB_CLIENT_SECRET'] = os.environ.get('GITHUB_CLIENT_SECRET')
app.config['GITLAB_CLIENT_ID'] = os.environ.get('GITLAB_CLIENT_ID')
app.config['GITLAB_CLIENT_SECRET'] = os.environ.get('GITLAB_CLIENT_SECRET')
app.config['BITBUCKET_CLIENT_ID'] = os.environ.get('BITBUCKET_CLIENT_ID')
app.config['BITBUCKET_CLIENT_SECRET'] = os.environ.get('BITBUCKET_CLIENT_SECRET')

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
# CONFIGURATION CHIFFREMENT API KEYS
# ============================================================
API_KEY_ENCRYPTION_KEY = os.environ.get('API_KEY_ENCRYPTION_KEY')
if not API_KEY_ENCRYPTION_KEY:
    logger.warning("⚠️ API_KEY_ENCRYPTION_KEY non configurée - Les clés API ne seront pas chiffrées")
else:
    logger.info("✅ Clé de chiffrement API configurée")

# Vérification de la configuration Stripe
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

# Configuration DeepSeek (legacy, remplacé par la config dynamique)
app.config['DEEPSEEK_API_KEY'] = os.environ.get('DEEPSEEK_API_KEY')

# Configuration GitHub PAT (Optionnel - Non utilisé pour les utilisateurs normaux)
app.config['GITHUB_PAT_TOKEN'] = os.environ.get('GITHUB_PAT_TOKEN')

# URLs de redirection
app.config['OAUTH_REDIRECT_BASE'] = os.environ.get('OAUTH_REDIRECT_BASE', 'https://mindushub.onrender.com')
app.config['DASHBOARD_URL'] = os.environ.get('DASHBOARD_URL', 'https://mindushub.onrender.com/dashboard')
app.config['BASE_URL'] = os.environ.get('BASE_URL', 'https://mindushub.onrender.com')

# ============================================================
# VÉRIFICATION DE LA CONFIGURATION OAuth
# ============================================================
required_vars = ['SECRET_KEY', 'GITHUB_CLIENT_ID', 'GITHUB_CLIENT_SECRET', 
                 'GITLAB_CLIENT_ID', 'GITLAB_CLIENT_SECRET',
                 'BITBUCKET_CLIENT_ID', 'BITBUCKET_CLIENT_SECRET']

missing_vars = [var for var in required_vars if not os.environ.get(var)]
if missing_vars:
    logger.warning(f"⚠️ Variables d'environnement manquantes: {missing_vars}")

# Vérification du token GitHub PAT (optionnel)
if not app.config.get('GITHUB_PAT_TOKEN'):
    logger.info("ℹ️ GITHUB_PAT_TOKEN non configuré - Les utilisateurs utiliseront leur propre token OAuth")
else:
    masked_token = app.config['GITHUB_PAT_TOKEN'][:10] + "..." if len(app.config['GITHUB_PAT_TOKEN']) > 10 else "***"
    logger.info(f"📦 Token GitHub PAT trouvé: {masked_token} (utilisé pour Explore Hub et admin)")

# Vérification de la configuration PostgreSQL
if not app.config['SQLALCHEMY_DATABASE_URI']:
    logger.error("❌ DATABASE_URL manquante - L'application ne peut pas fonctionner")

# Vérification de la clé DeepSeek (legacy)
if not os.environ.get('DEEPSEEK_API_KEY'):
    logger.warning("⚠️ DEEPSEEK_API_KEY manquante - Utilisation de la configuration dynamique")
else:
    logger.info("🤖 Clé API DeepSeek trouvée (legacy)")

# Vérification du code VIP
vip_code = app.config.get('VIP_ACCESS_CODE')
if vip_code:
    logger.info(f"👑 Code VIP configuré: {vip_code[:10]}...")
else:
    logger.warning("⚠️ VIP_ACCESS_CODE non configuré - La page VIP sera désactivée")

# ============================================================
# VÉRIFICATION ADMIN ACCESS CODE
# ============================================================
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

# Création des tables au démarrage avec migration automatique
with app.app_context():
    try:
        logger.info("🔄 Connexion à PostgreSQL...")
        with db.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            logger.info("✅ Connexion à PostgreSQL réussie !")
        
        # Créer toutes les tables si elles n'existent pas
        logger.info("🔄 Création/vérification des tables PostgreSQL...")
        db.create_all()
        logger.info("✅ Tables PostgreSQL créées/vérifiées avec succès")
        
        # ============================================================
        # ⭐⭐⭐ NOUVEAU : APPEL À LA FONCTION run_migrations(db)
        # ⭐⭐⭐ Cette fonction ajoute automatiquement les colonnes manquantes
        # ⭐⭐⭐ (admin_status, validation_notes, validated_at, validated_by, etc.)
        # ============================================================
        logger.info("=" * 60)
        logger.info("🔄 APPEL DE LA FONCTION run_migrations() DEPUIS migrations.py")
        logger.info("=" * 60)
        run_migrations(db)
        logger.info("=" * 60)
        logger.info("✅ run_migrations() TERMINÉE")
        logger.info("=" * 60)
        
        # ============================================================
        # ⭐🆕🆕🆕🆕 NOUVELLE MIGRATION: Ajouter les colonnes BYTEA pour les images
        # ============================================================
        try:
            inspector = inspect(db.engine)
            
            # Migration pour la table users (avatar)
            if 'users' in inspector.get_table_names():
                columns = inspector.get_columns('users')
                column_names = [col['name'] for col in columns]
                
                if 'avatar_data' not in column_names:
                    logger.info("🔄 Migration: Ajout de la colonne 'avatar_data' (BYTEA) à la table users...")
                    db.session.execute(text("ALTER TABLE users ADD COLUMN avatar_data BYTEA;"))
                    db.session.commit()
                    logger.info("✅ Colonne 'avatar_data' ajoutée avec succès")
                else:
                    logger.info("✅ Colonne 'avatar_data' déjà présente")
                
                if 'avatar_mime_type' not in column_names:
                    logger.info("🔄 Migration: Ajout de la colonne 'avatar_mime_type' à la table users...")
                    db.session.execute(text("ALTER TABLE users ADD COLUMN avatar_mime_type VARCHAR(50);"))
                    db.session.commit()
                    logger.info("✅ Colonne 'avatar_mime_type' ajoutée avec succès")
                else:
                    logger.info("✅ Colonne 'avatar_mime_type' déjà présente")
            
            # Migration pour la table user_profiles (cover)
            if 'user_profiles' in inspector.get_table_names():
                columns = inspector.get_columns('user_profiles')
                column_names = [col['name'] for col in columns]
                
                if 'cover_data' not in column_names:
                    logger.info("🔄 Migration: Ajout de la colonne 'cover_data' (BYTEA) à la table user_profiles...")
                    db.session.execute(text("ALTER TABLE user_profiles ADD COLUMN cover_data BYTEA;"))
                    db.session.commit()
                    logger.info("✅ Colonne 'cover_data' ajoutée avec succès")
                else:
                    logger.info("✅ Colonne 'cover_data' déjà présente")
                
                if 'cover_mime_type' not in column_names:
                    logger.info("🔄 Migration: Ajout de la colonne 'cover_mime_type' à la table user_profiles...")
                    db.session.execute(text("ALTER TABLE user_profiles ADD COLUMN cover_mime_type VARCHAR(50);"))
                    db.session.commit()
                    logger.info("✅ Colonne 'cover_mime_type' ajoutée avec succès")
                else:
                    logger.info("✅ Colonne 'cover_mime_type' déjà présente")
                
        except Exception as migrate_error:
            logger.warning(f"⚠️ Migration BYTEA non nécessaire ou erreur: {migrate_error}")
            import traceback
            traceback.print_exc()
        
        # ============================================================
        # ⭐⭐⭐ NOUVELLE MIGRATION CRITIQUE : Ajouter les colonnes admin
        # ⭐⭐⭐ à la table job_offers (au cas où run_migrations ne l'aurait pas fait)
        # ============================================================
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'job_offers' in tables:
                logger.info("🔄 Vérification des colonnes admin dans 'job_offers'...")
                columns = [col['name'] for col in inspector.get_columns('job_offers')]
                
                if 'admin_status' not in columns:
                    logger.info("   ➕ Ajout de la colonne 'admin_status' à job_offers...")
                    db.session.execute(text("ALTER TABLE job_offers ADD COLUMN admin_status VARCHAR(20) DEFAULT 'pending';"))
                    db.session.commit()
                    logger.info("   ✅ Colonne 'admin_status' ajoutée")
                    
                    # Marquer les offres existantes comme 'validated' pour ne pas les casser
                    db.session.execute(text("UPDATE job_offers SET admin_status = 'validated' WHERE admin_status IS NULL;"))
                    db.session.commit()
                    logger.info("   ✅ Offres existantes marquées comme 'validated'")
                else:
                    logger.info("   ✅ Colonne 'admin_status' déjà présente")
                
                if 'validation_notes' not in columns:
                    logger.info("   ➕ Ajout de la colonne 'validation_notes' à job_offers...")
                    db.session.execute(text("ALTER TABLE job_offers ADD COLUMN validation_notes TEXT;"))
                    db.session.commit()
                    logger.info("   ✅ Colonne 'validation_notes' ajoutée")
                else:
                    logger.info("   ✅ Colonne 'validation_notes' déjà présente")
                
                if 'validated_at' not in columns:
                    logger.info("   ➕ Ajout de la colonne 'validated_at' à job_offers...")
                    db.session.execute(text("ALTER TABLE job_offers ADD COLUMN validated_at TIMESTAMP;"))
                    db.session.commit()
                    logger.info("   ✅ Colonne 'validated_at' ajoutée")
                else:
                    logger.info("   ✅ Colonne 'validated_at' déjà présente")
                
                if 'validated_by' not in columns:
                    logger.info("   ➕ Ajout de la colonne 'validated_by' à job_offers...")
                    db.session.execute(text("ALTER TABLE job_offers ADD COLUMN validated_by INTEGER REFERENCES users(id) ON DELETE SET NULL;"))
                    db.session.commit()
                    logger.info("   ✅ Colonne 'validated_by' ajoutée")
                else:
                    logger.info("   ✅ Colonne 'validated_by' déjà présente")
                
                # Créer l'index
                db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_job_admin_status ON job_offers(admin_status);"))
                db.session.commit()
                logger.info("   ✅ Index 'idx_job_admin_status' vérifié")
            else:
                logger.warning("⚠️ Table 'job_offers' non trouvée - Migration impossible")
                
        except Exception as migrate_error:
            logger.warning(f"⚠️ Migration admin_status non nécessaire ou erreur: {migrate_error}")
            import traceback
            traceback.print_exc()
        
        # ============================================================
        # NOUVELLE MIGRATION: Ajouter la colonne preferred_generation_level
        # ============================================================
        try:
            inspector = inspect(db.engine)
            columns = inspector.get_columns('users')
            existing_columns = [col['name'] for col in columns]
            
            if 'preferred_generation_level' not in existing_columns:
                logger.info("🔄 Migration: Ajout de la colonne 'preferred_generation_level' à la table users...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN preferred_generation_level VARCHAR(20) DEFAULT 'fast';"))
                db.session.commit()
                logger.info("✅ Colonne 'preferred_generation_level' ajoutée avec succès")
            else:
                logger.info("✅ Colonne 'preferred_generation_level' déjà présente")
                
        except Exception as migrate_error:
            logger.info(f"ℹ️ Migration preferred_generation_level non nécessaire: {migrate_error}")
        
        # ============================================================
        # MIGRATION: Ajouter les colonnes admin à la table users
        # ============================================================
        try:
            inspector = inspect(db.engine)
            columns = inspector.get_columns('users')
            existing_columns = [col['name'] for col in columns]
            
            if 'is_admin' not in existing_columns:
                logger.info("🔄 Migration: Ajout de la colonne 'is_admin'...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN is_admin BOOLEAN DEFAULT FALSE;"))
                db.session.commit()
                logger.info("✅ Colonne 'is_admin' ajoutée")
            
            if 'admin_password_hash' not in existing_columns:
                logger.info("🔄 Migration: Ajout de la colonne 'admin_password_hash'...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN admin_password_hash VARCHAR(255);"))
                db.session.commit()
                logger.info("✅ Colonne 'admin_password_hash' ajoutée")
            
            if 'admin_has_set_password' not in existing_columns:
                logger.info("🔄 Migration: Ajout de la colonne 'admin_has_set_password'...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN admin_has_set_password BOOLEAN DEFAULT FALSE;"))
                db.session.commit()
                logger.info("✅ Colonne 'admin_has_set_password' ajoutée")
            
            if 'admin_session_created_at' not in existing_columns:
                logger.info("🔄 Migration: Ajout de la colonne 'admin_session_created_at'...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN admin_session_created_at TIMESTAMP;"))
                db.session.commit()
                logger.info("✅ Colonne 'admin_session_created_at' ajoutée")
                
        except Exception as migrate_error:
            logger.info(f"ℹ️ Migration admin columns non nécessaire: {migrate_error}")
        
        # ============================================================
        # MIGRATION: Ajouter la colonne is_restricted à la table users
        # ============================================================
        try:
            inspector = inspect(db.engine)
            columns = inspector.get_columns('users')
            existing_columns = [col['name'] for col in columns]
            
            if 'is_restricted' not in existing_columns:
                logger.info("🔄 Migration: Ajout de la colonne 'is_restricted' à la table users...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN is_restricted BOOLEAN DEFAULT FALSE;"))
                db.session.commit()
                logger.info("✅ Colonne 'is_restricted' ajoutée avec succès")
            else:
                logger.info("✅ Colonne 'is_restricted' déjà présente")
                
        except Exception as migrate_error:
            logger.info(f"ℹ️ Migration is_restricted non nécessaire: {migrate_error}")
        
        # ============================================================
        # MIGRATION: Ajouter la colonne is_official à shared_repositories
        # ============================================================
        try:
            inspector = inspect(db.engine)
            if 'shared_repositories' in inspector.get_table_names():
                columns = inspector.get_columns('shared_repositories')
                column_names = [col['name'] for col in columns]
                
                if 'is_official' not in column_names:
                    logger.info("🔄 Migration: Ajout de la colonne 'is_official' à shared_repositories...")
                    db.session.execute(text("ALTER TABLE shared_repositories ADD COLUMN is_official BOOLEAN DEFAULT FALSE;"))
                    db.session.commit()
                    logger.info("✅ Colonne 'is_official' ajoutée")
                
                for col in columns:
                    if col['name'] == 'user_id' and not col.get('nullable', True):
                        logger.info("🔄 Migration: Modification de user_id pour accepter NULL...")
                        db.session.execute(text("ALTER TABLE shared_repositories ALTER COLUMN user_id DROP NOT NULL;"))
                        db.session.commit()
                        logger.info("✅ user_id modifié pour accepter NULL")
                        
        except Exception as migrate_error:
            logger.info(f"ℹ️ Migration shared_repositories non nécessaire: {migrate_error}")
        
        # ============================================================
        # MIGRATION: Convertir scopes de VARCHAR à TEXT
        # ============================================================
        try:
            inspector = inspect(db.engine)
            if 'user_personal_tokens' in inspector.get_table_names():
                columns = inspector.get_columns('user_personal_tokens')
                for col in columns:
                    if col['name'] == 'scopes' and 'VARCHAR' in str(col['type']).upper():
                        logger.info("🔄 Migration: Conversion de la colonne 'scopes' de VARCHAR à TEXT...")
                        db.session.execute(text("ALTER TABLE user_personal_tokens ALTER COLUMN scopes TYPE TEXT;"))
                        db.session.commit()
                        logger.info("✅ Colonne 'scopes' migrée avec succès")
                        break
                
        except Exception as migrate_error:
            logger.info(f"ℹ️ Migration scopes non nécessaire: {migrate_error}")
        
        # ============================================================
        # MIGRATION VIP: Ajouter la colonne vip_activated_at à subscriptions
        # ============================================================
        try:
            inspector = inspect(db.engine)
            if 'subscriptions' in inspector.get_table_names():
                columns = inspector.get_columns('subscriptions')
                has_vip_column = any(col['name'] == 'vip_activated_at' for col in columns)
                
                if not has_vip_column:
                    logger.info("🔄 Migration: Ajout de la colonne 'vip_activated_at' à la table subscriptions...")
                    db.session.execute(text("ALTER TABLE subscriptions ADD COLUMN vip_activated_at TIMESTAMP;"))
                    db.session.commit()
                    logger.info("✅ Colonne 'vip_activated_at' ajoutée avec succès")
                
        except Exception as migrate_error:
            logger.info(f"ℹ️ Migration vip_activated_at non nécessaire: {migrate_error}")
        
        # ============================================================
        # MIGRATION VIP: Créer la table vip_codes si elle n'existe pas
        # ============================================================
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'vip_codes' not in tables:
                logger.info("🔄 Migration: Création de la table 'vip_codes'...")
                db.session.execute(text("""
                    CREATE TABLE IF NOT EXISTS vip_codes (
                        id SERIAL PRIMARY KEY,
                        code VARCHAR(50) UNIQUE NOT NULL,
                        plan_type VARCHAR(50) NOT NULL,
                        max_uses INTEGER DEFAULT 1,
                        used_count INTEGER DEFAULT 0,
                        expires_at TIMESTAMP,
                        last_used_at TIMESTAMP,
                        last_used_by INTEGER REFERENCES users(id),
                        created_at TIMESTAMP DEFAULT NOW()
                    )
                """))
                db.session.commit()
                logger.info("✅ Table 'vip_codes' créée avec succès")
            else:
                logger.info("✅ Table 'vip_codes' déjà présente")
                
        except Exception as migrate_error:
            logger.info(f"ℹ️ Création table vip_codes non nécessaire: {migrate_error}")
        
        # ============================================================
        # ⭐ NOUVELLE MIGRATION: Ajouter la colonne assigned_email à vip_codes
        # ============================================================
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'vip_codes' in tables:
                columns = inspector.get_columns('vip_codes')
                column_names = [col['name'] for col in columns]
                
                if 'assigned_email' not in column_names:
                    logger.info("🔄 Migration: Ajout de la colonne 'assigned_email' à la table vip_codes...")
                    db.session.execute(text("ALTER TABLE vip_codes ADD COLUMN assigned_email VARCHAR(255);"))
                    db.session.commit()
                    logger.info("✅ Colonne 'assigned_email' ajoutée avec succès")
                    
                    # Créer l'index pour assigned_email
                    db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_vip_assigned_email ON vip_codes(assigned_email);"))
                    db.session.commit()
                    logger.info("✅ Index 'idx_vip_assigned_email' créé")
                else:
                    logger.info("✅ Colonne 'assigned_email' déjà présente dans vip_codes")
                    
        except Exception as migrate_error:
            logger.warning(f"⚠️ Migration assigned_email non nécessaire: {migrate_error}")
        
        # ============================================================
        # MIGRATION: Créer la table authorized_admins si elle n'existe pas
        # ============================================================
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'authorized_admins' not in tables:
                logger.info("🔄 Migration: Création de la table 'authorized_admins'...")
                db.session.execute(text("""
                    CREATE TABLE IF NOT EXISTS authorized_admins (
                        id SERIAL PRIMARY KEY,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        email VARCHAR(255) NOT NULL,
                        added_by INTEGER REFERENCES users(id),
                        added_at TIMESTAMP DEFAULT NOW(),
                        is_active BOOLEAN DEFAULT TRUE,
                        UNIQUE(user_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_auth_admin_email ON authorized_admins(email);
                    CREATE INDEX IF NOT EXISTS idx_auth_admin_user ON authorized_admins(user_id);
                    CREATE INDEX IF NOT EXISTS idx_auth_admin_active ON authorized_admins(is_active);
                """))
                db.session.commit()
                logger.info("✅ Table 'authorized_admins' créée avec succès")
            else:
                logger.info("✅ Table 'authorized_admins' déjà présente")
                
        except Exception as migrate_error:
            logger.info(f"ℹ️ Création table authorized_admins non nécessaire: {migrate_error}")
        
        # ============================================================
        # NOUVELLES MIGRATIONS: Tables pour API Providers
        # ============================================================
        tables = inspector.get_table_names() if 'inspector' in locals() else []
        
        # Migration: Créer la table api_providers
        if 'api_providers' not in tables:
            logger.info("🔄 Migration: Création de la table 'api_providers'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS api_providers (
                    id SERIAL PRIMARY KEY,
                    name VARCHAR(50) UNIQUE NOT NULL,
                    display_name VARCHAR(100) NOT NULL,
                    base_url VARCHAR(255) NOT NULL,
                    default_model VARCHAR(100) NOT NULL,
                    is_active BOOLEAN DEFAULT TRUE,
                    priority INTEGER DEFAULT 10,
                    description TEXT,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                )
            """))
            db.session.commit()
            logger.info("✅ Table 'api_providers' créée")
        
        # Migration: Créer la table api_provider_keys
        if 'api_provider_keys' not in tables:
            logger.info("🔄 Migration: Création de la table 'api_provider_keys'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS api_provider_keys (
                    id SERIAL PRIMARY KEY,
                    provider_id INTEGER NOT NULL REFERENCES api_providers(id) ON DELETE CASCADE,
                    key_encrypted TEXT NOT NULL,
                    key_iv VARCHAR(64) NOT NULL,
                    is_active BOOLEAN DEFAULT TRUE,
                    expires_at TIMESTAMP,
                    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    created_at TIMESTAMP DEFAULT NOW(),
                    last_used TIMESTAMP,
                    usage_count INTEGER DEFAULT 0
                )
            """))
            db.session.commit()
            logger.info("✅ Table 'api_provider_keys' créée")
        
        # Migration: Créer la table model_fallback_chain
        if 'model_fallback_chain' not in tables:
            logger.info("🔄 Migration: Création de la table 'model_fallback_chain'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS model_fallback_chain (
                    id SERIAL PRIMARY KEY,
                    provider_id INTEGER NOT NULL REFERENCES api_providers(id) ON DELETE CASCADE,
                    position INTEGER NOT NULL UNIQUE,
                    is_enabled BOOLEAN DEFAULT TRUE,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                )
            """))
            db.session.commit()
            logger.info("✅ Table 'model_fallback_chain' créée")
        
        # Migration: Créer la table api_usage_logs
        if 'api_usage_logs' not in tables:
            logger.info("🔄 Migration: Création de la table 'api_usage_logs'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS api_usage_logs (
                    id SERIAL PRIMARY KEY,
                    provider_id INTEGER REFERENCES api_providers(id) ON DELETE SET NULL,
                    provider_name VARCHAR(50) NOT NULL,
                    model_used VARCHAR(100) NOT NULL,
                    success BOOLEAN DEFAULT TRUE,
                    response_time_ms INTEGER,
                    error_message TEXT,
                    tokens_used INTEGER,
                    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    feature VARCHAR(50),
                    created_at TIMESTAMP DEFAULT NOW()
                )
            """))
            db.session.commit()
            logger.info("✅ Table 'api_usage_logs' créée")
        
        # Migration: Insérer les providers par défaut
        logger.info("🔄 Migration: Insertion des providers API par défaut...")
        db.session.execute(text("""
            INSERT INTO api_providers (name, display_name, base_url, default_model, is_active, priority)
            VALUES 
                ('openrouter', 'OpenRouter', 'https://openrouter.ai/api/v1', 'openrouter/free', true, 1),
                ('openai', 'OpenAI', 'https://api.openai.com/v1', 'gpt-3.5-turbo', true, 2),
                ('anthropic', 'Anthropic Claude', 'https://api.anthropic.com/v1', 'claude-3-haiku-20240307', true, 3),
                ('deepseek', 'DeepSeek', 'https://api.deepseek.com/v1', 'deepseek-chat', true, 4),
                ('groq', 'Groq', 'https://api.groq.com/openai/v1', 'llama3-70b-8192', true, 5)
            ON CONFLICT (name) DO NOTHING
        """))
        db.session.commit()
        logger.info("✅ Providers par défaut insérés")
        
        # Migration: Configurer la fallback chain par défaut
        logger.info("🔄 Migration: Configuration de la fallback chain...")
        db.session.execute(text("""
            INSERT INTO model_fallback_chain (provider_id, position, is_enabled)
            SELECT id, 1, true FROM api_providers WHERE name = 'openrouter'
            UNION ALL
            SELECT id, 2, true FROM api_providers WHERE name = 'openai'
            UNION ALL
            SELECT id, 3, true FROM api_providers WHERE name = 'anthropic'
            UNION ALL
            SELECT id, 4, true FROM api_providers WHERE name = 'deepseek'
            UNION ALL
            SELECT id, 5, true FROM api_providers WHERE name = 'groq'
            ON CONFLICT (position) DO NOTHING
        """))
        db.session.commit()
        logger.info("✅ Fallback chain configurée")
        
        # Migration: Créer les index
        db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_api_logs_provider ON api_usage_logs(provider_id);"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_api_logs_created ON api_usage_logs(created_at);"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_api_logs_success ON api_usage_logs(success);"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_fallback_position ON model_fallback_chain(position);"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_fallback_provider ON model_fallback_chain(provider_id);"))
        db.session.commit()
        logger.info("✅ Index API providers créés")
        
        # ============================================================
        # Migration: Vérifier si la clé OpenRouter existe déjà
        # ============================================================
        existing_keys = db.session.execute(text("SELECT COUNT(*) FROM api_provider_keys")).scalar()
        if existing_keys == 0:
            deepseek_key = os.environ.get('DEEPSEEK_API_KEY')
            if deepseek_key:
                logger.info("🔄 Migration: Import de la clé DeepSeek existante...")
                try:
                    from api_providers_handlers import add_api_key
                    from models import ApiProvider
                    
                    openrouter_provider = ApiProvider.query.filter_by(name='openrouter').first()
                    if openrouter_provider:
                        add_api_key(openrouter_provider.id, deepseek_key, None, expires_days=365)
                        logger.info("✅ Clé OpenRouter importée depuis DEEPSEEK_API_KEY")
                except Exception as key_error:
                    logger.warning(f"⚠️ Impossible d'importer la clé DeepSeek: {key_error}")
        
        # ============================================================
        # MIGRATION: Créer l'utilisateur système pour Explore Hub
        # ============================================================
        try:
            from models import User
            system_user = User.query.filter_by(username="explore_hub_system", platform="system").first()
            
            if not system_user:
                logger.info("🔄 Migration: Création de l'utilisateur système pour Explore Hub...")
                system_user = User(
                    username="explore_hub_system",
                    name="Explore Hub System",
                    email="system@explore.mindusforge.com",
                    platform="system",
                    platform_id="system_0",
                    is_active=True,
                    created_at=datetime.utcnow(),
                    last_login=datetime.utcnow()
                )
                db.session.add(system_user)
                db.session.commit()
                logger.info(f"✅ Utilisateur système Explore Hub créé (ID: {system_user.id})")
            else:
                logger.info(f"✅ Utilisateur système Explore Hub déjà existant (ID: {system_user.id})")
                
        except Exception as e:
            logger.warning(f"⚠️ Erreur création utilisateur système: {e}")
        
        # ============================================================
        # CONFIGURATION ADMIN INITIAL: Définir un premier admin via variable d'environnement
        # ============================================================
        try:
            admin_email = os.environ.get('ADMIN_EMAIL')
            if admin_email:
                from models import User
                admin_user = User.query.filter_by(email=admin_email).first()
                if admin_user and not admin_user.is_admin:
                    admin_user.is_admin = True
                    db.session.commit()
                    logger.info(f"👑 Utilisateur {admin_email} promu admin")
                elif admin_user:
                    logger.info(f"👑 Utilisateur {admin_email} est déjà admin")
                else:
                    logger.warning(f"⚠️ ADMIN_EMAIL '{admin_email}' ne correspond à aucun utilisateur existant")
            else:
                logger.info("ℹ️ ADMIN_EMAIL non défini - Aucun utilisateur promu admin automatiquement")
        except Exception as admin_setup_error:
            logger.warning(f"⚠️ Erreur configuration admin initiale: {admin_setup_error}")
        
        # Afficher les tables existantes
        inspector = inspect(db.engine)
        tables = inspector.get_table_names()
        logger.info(f"📋 Tables existantes: {tables}")
        
        # Vérifications des tables importantes
        important_tables = [
            'subscriptions', 'shared_repositories', 'forge_tasks', 
            'chat_sessions', 'chat_messages', 'user_personal_tokens', 
            'vip_codes', 'authorized_admins', 'api_providers', 
            'api_provider_keys', 'model_fallback_chain', 'api_usage_logs',
            'generation_tasks',
            'direct_conversations', 'direct_messages',
            'call_sessions',
            'user_profiles', 'user_skills', 'user_experiences',
            'user_educations', 'user_recommendations', 'user_connections',
            'licenses',
            'job_offers',
            'job_applications'
        ]
        
        for table in important_tables:
            if table in tables:
                logger.info(f"✅ Table '{table}' créée")
            else:
                logger.warning(f"⚠️ Table '{table}' non trouvée")
        
        # ============================================================
        # MIGRATION: Créer la table notifications
        # ============================================================
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'notifications' not in tables:
                logger.info("🔄 Migration: Création de la table 'notifications'...")
                db.session.execute(text("""
                    CREATE TABLE IF NOT EXISTS notifications (
                        id SERIAL PRIMARY KEY,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        type VARCHAR(50) NOT NULL,
                        title VARCHAR(255) NOT NULL,
                        message TEXT NOT NULL,
                        link VARCHAR(500),
                        extra_data JSONB DEFAULT '{}',
                        is_read BOOLEAN DEFAULT FALSE,
                        created_at TIMESTAMP DEFAULT NOW(),
                        read_at TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id);
                    CREATE INDEX IF NOT EXISTS idx_notif_user_read ON notifications(user_id, is_read);
                    CREATE INDEX IF NOT EXISTS idx_notif_created ON notifications(created_at);
                    CREATE INDEX IF NOT EXISTS idx_notif_type ON notifications(type);
                """))
                db.session.commit()
                logger.info("✅ Table 'notifications' créée avec succès")
            else:
                logger.info("✅ Table 'notifications' déjà présente")
                
        except Exception as migrate_error:
            logger.info(f"ℹ️ Migration notifications non nécessaire: {migrate_error}")
        
        # ============================================================
        # ⭐🆕🆕🆕🆕🆕 NOUVELLE MIGRATION: Créer la table licenses (AppSumo / Trial)
        # ============================================================
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'licenses' not in tables:
                logger.info("🔄 Migration: Création de la table 'licenses'...")
                db.session.execute(text("""
                    CREATE TABLE IF NOT EXISTS licenses (
                        id SERIAL PRIMARY KEY,
                        code VARCHAR(50) UNIQUE NOT NULL,
                        user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                        status VARCHAR(20) DEFAULT 'unused',
                        assigned_plan VARCHAR(50),
                        created_at TIMESTAMP DEFAULT NOW(),
                        used_at TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_license_code ON licenses(code);
                    CREATE INDEX IF NOT EXISTS idx_license_user ON licenses(user_id);
                    CREATE INDEX IF NOT EXISTS idx_license_status ON licenses(status);
                    CREATE INDEX IF NOT EXISTS idx_license_created ON licenses(created_at);
                """))
                db.session.commit()
                logger.info("✅ Table 'licenses' créée avec succès")
            else:
                logger.info("✅ Table 'licenses' déjà présente")
                
        except Exception as migrate_error:
            logger.warning(f"⚠️ Migration licenses non nécessaire: {migrate_error}")
            import traceback
            traceback.print_exc()
        
        # ============================================================
        # ⭐🆕 NOUVELLE MIGRATION: Créer la table generation_tasks
        # ============================================================
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'generation_tasks' not in tables:
                logger.info("🔄 Migration: Création de la table 'generation_tasks'...")
                db.session.execute(text("""
                    CREATE TABLE IF NOT EXISTS generation_tasks (
                        id SERIAL PRIMARY KEY,
                        task_uuid VARCHAR(36) UNIQUE NOT NULL,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        conversation_id VARCHAR(255) NOT NULL,
                        prompt TEXT NOT NULL,
                        generated_text TEXT,
                        chunk_index INTEGER NOT NULL DEFAULT 0,
                        total_chunks INTEGER,
                        chunk_size_tokens INTEGER NOT NULL DEFAULT 1000,
                        model_used VARCHAR(100),
                        generation_level VARCHAR(20) DEFAULT 'fast',
                        temperature FLOAT DEFAULT 0.7,
                        max_tokens_total INTEGER,
                        status VARCHAR(50) NOT NULL DEFAULT 'pending',
                        error_message TEXT,
                        created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
                        started_at TIMESTAMP,
                        paused_at TIMESTAMP,
                        completed_at TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_generation_user ON generation_tasks(user_id);
                    CREATE INDEX IF NOT EXISTS idx_generation_conversation ON generation_tasks(conversation_id);
                    CREATE INDEX IF NOT EXISTS idx_generation_status ON generation_tasks(status);
                """))
                db.session.commit()
                logger.info("✅ Table 'generation_tasks' créée avec succès")
            else:
                logger.info("✅ Table 'generation_tasks' déjà présente")
                
        except Exception as migrate_error:
            logger.warning(f"⚠️ Migration generation_tasks non nécessaire: {migrate_error}")
        
        # ============================================================
        # ⭐🆕 NOUVELLE MIGRATION: Créer les tables de messagerie directe
        # ============================================================
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'direct_conversations' not in tables:
                logger.info("🔄 Migration: Création de la table 'direct_conversations'...")
                db.session.execute(text("""
                    CREATE TABLE IF NOT EXISTS direct_conversations (
                        id SERIAL PRIMARY KEY,
                        conversation_uuid VARCHAR(36) UNIQUE NOT NULL,
                        participant1_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        participant2_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        last_message_preview VARCHAR(255),
                        last_message_at TIMESTAMP,
                        created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
                        participant1_last_read_at TIMESTAMP,
                        participant2_last_read_at TIMESTAMP,
                        participant1_deleted BOOLEAN DEFAULT FALSE,
                        participant2_deleted BOOLEAN DEFAULT FALSE
                    );
                    CREATE UNIQUE INDEX IF NOT EXISTS idx_dm_conversation_participants ON direct_conversations(participant1_id, participant2_id);
                    CREATE INDEX IF NOT EXISTS idx_dm_conversation_updated ON direct_conversations(updated_at);
                """))
                db.session.commit()
                logger.info("✅ Table 'direct_conversations' créée avec succès")
            else:
                logger.info("✅ Table 'direct_conversations' déjà présente")
                
        except Exception as migrate_error:
            logger.warning(f"⚠️ Migration direct_conversations non nécessaire: {migrate_error}")
        
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'direct_messages' not in tables:
                logger.info("🔄 Migration: Création de la table 'direct_messages'...")
                db.session.execute(text("""
                    CREATE TABLE IF NOT EXISTS direct_messages (
                        id SERIAL PRIMARY KEY,
                        conversation_id INTEGER NOT NULL REFERENCES direct_conversations(id) ON DELETE CASCADE,
                        sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        content TEXT NOT NULL,
                        created_at TIMESTAMP NOT NULL DEFAULT NOW()
                    );
                    CREATE INDEX IF NOT EXISTS idx_dm_conversation ON direct_messages(conversation_id);
                    CREATE INDEX IF NOT EXISTS idx_dm_sender ON direct_messages(sender_id);
                    CREATE INDEX IF NOT EXISTS idx_dm_created ON direct_messages(created_at);
                """))
                db.session.commit()
                logger.info("✅ Table 'direct_messages' créée avec succès")
            else:
                logger.info("✅ Table 'direct_messages' déjà présente")
                
        except Exception as migrate_error:
            logger.warning(f"⚠️ Migration direct_messages non nécessaire: {migrate_error}")
        
        # ============================================================
        # 🆕🆕🆕 NOUVELLE MIGRATION: Créer la table call_sessions
        # ============================================================
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'call_sessions' not in tables:
                logger.info("🔄 Migration: Création de la table 'call_sessions'...")
                db.session.execute(text("""
                    CREATE TABLE IF NOT EXISTS call_sessions (
                        id SERIAL PRIMARY KEY,
                        session_uuid VARCHAR(36) UNIQUE NOT NULL,
                        caller_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        callee_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        status VARCHAR(20) DEFAULT 'ringing',
                        call_type VARCHAR(20) DEFAULT 'video',
                        room_name VARCHAR(255),
                        started_at TIMESTAMP,
                        ended_at TIMESTAMP,
                        duration_seconds INTEGER DEFAULT 0,
                        created_at TIMESTAMP DEFAULT NOW(),
                        updated_at TIMESTAMP DEFAULT NOW()
                    );
                    CREATE INDEX IF NOT EXISTS idx_call_session_uuid ON call_sessions(session_uuid);
                    CREATE INDEX IF NOT EXISTS idx_call_caller ON call_sessions(caller_id);
                    CREATE INDEX IF NOT EXISTS idx_call_callee ON call_sessions(callee_id);
                    CREATE INDEX IF NOT EXISTS idx_call_status ON call_sessions(status);
                    CREATE INDEX IF NOT EXISTS idx_call_created ON call_sessions(created_at);
                """))
                db.session.commit()
                logger.info("✅ Table 'call_sessions' créée avec succès")
            else:
                logger.info("✅ Table 'call_sessions' déjà présente")
                
        except Exception as migrate_error:
            logger.warning(f"⚠️ Migration call_sessions non nécessaire: {migrate_error}")
        
        # ============================================================
        # 🆕🆕🆕🆕 NOUVELLE MIGRATION: Ajouter les colonnes manquantes à user_profiles
        # ============================================================
        try:
            inspector = inspect(db.engine)
            if 'user_profiles' in inspector.get_table_names():
                columns = inspector.get_columns('user_profiles')
                column_names = [col['name'] for col in columns]
                
                # Liste des colonnes à ajouter
                new_columns = {
                    'show_email': 'BOOLEAN DEFAULT FALSE',
                    'show_phone': 'BOOLEAN DEFAULT FALSE',
                    'show_status': 'BOOLEAN DEFAULT TRUE',
                    'notify_profile_views': 'BOOLEAN DEFAULT FALSE',
                    'notify_connections': 'BOOLEAN DEFAULT TRUE',
                    'notify_messages': 'BOOLEAN DEFAULT TRUE',
                    'notify_recommendations': 'BOOLEAN DEFAULT FALSE',
                    'connection_privacy': "VARCHAR(50) DEFAULT 'everyone'",
                    'allow_suggestions': 'BOOLEAN DEFAULT TRUE'
                }
                
                for col_name, col_type in new_columns.items():
                    if col_name not in column_names:
                        logger.info(f"🔄 Migration: Ajout de la colonne '{col_name}' à user_profiles...")
                        db.session.execute(text(f"ALTER TABLE user_profiles ADD COLUMN {col_name} {col_type};"))
                        db.session.commit()
                        logger.info(f"✅ Colonne '{col_name}' ajoutée avec succès")
                    else:
                        logger.info(f"✅ Colonne '{col_name}' déjà présente")
                        
        except Exception as migrate_error:
            logger.info(f"ℹ️ Migration colonnes user_profiles non nécessaire: {migrate_error}")
        
        # ============================================================
        # ⭐ NOUVELLE MIGRATION: Mettre à jour les crédits des utilisateurs existants
        # ============================================================
        try:
            inspector = inspect(db.engine)
            if 'subscriptions' in inspector.get_table_names():
                result = db.session.execute(text("""
                    UPDATE subscriptions 
                    SET forge_credits = 10, updated_at = NOW() 
                    WHERE plan_type = 'free_tier' AND forge_credits = 1
                """))
                db.session.commit()
                
                if result.rowcount > 0:
                    logger.info(f"✅ {result.rowcount} utilisateurs existants mis à jour avec 10 crédits")
                else:
                    logger.info("ℹ️ Aucun utilisateur à mettre à jour (déjà à 10 crédits ou plus)")
            else:
                logger.info("ℹ️ Table subscriptions non trouvée - Migration crédits ignorée")
                
        except Exception as e:
            logger.warning(f"⚠️ Erreur lors de la migration des crédits: {e}")
            db.session.rollback()
        
        # ============================================================
        # 🆕🆕🆕🆕🆕🆕 NOUVELLES MIGRATIONS: Tables pour les offres d'emploi
        # ============================================================
        logger.info("=" * 60)
        logger.info("💼 MIGRATION DES TABLES D'OFFRES D'EMPLOI")
        logger.info("=" * 60)
        
        # Migration: Créer la table job_offers (avec colonnes admin)
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'job_offers' not in tables:
                logger.info("🔄 Migration: Création de la table 'job_offers'...")
                db.session.execute(text("""
                    CREATE TABLE IF NOT EXISTS job_offers (
                        id SERIAL PRIMARY KEY,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        title VARCHAR(255) NOT NULL,
                        company_name VARCHAR(255) NOT NULL,
                        company_logo_url TEXT,
                        location VARCHAR(255) NOT NULL,
                        work_model VARCHAR(50) NOT NULL DEFAULT 'On-site',
                        job_type VARCHAR(50) NOT NULL DEFAULT 'Full-time',
                        description TEXT NOT NULL,
                        responsibilities JSONB,
                        requirements JSONB,
                        benefits JSONB,
                        salary_min NUMERIC(10,2),
                        salary_max NUMERIC(10,2),
                        salary_currency VARCHAR(10) DEFAULT 'USD',
                        salary_visible BOOLEAN DEFAULT TRUE,
                        is_active BOOLEAN DEFAULT TRUE,
                        is_premium BOOLEAN DEFAULT FALSE,
                        views_count INTEGER DEFAULT 0,
                        applications_count INTEGER DEFAULT 0,
                        admin_status VARCHAR(20) DEFAULT 'pending',
                        validation_notes TEXT,
                        validated_at TIMESTAMP,
                        validated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                        created_at TIMESTAMP DEFAULT NOW(),
                        updated_at TIMESTAMP DEFAULT NOW(),
                        expiry_date TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_job_title ON job_offers(title);
                    CREATE INDEX IF NOT EXISTS idx_job_location ON job_offers(location);
                    CREATE INDEX IF NOT EXISTS idx_job_company ON job_offers(company_name);
                    CREATE INDEX IF NOT EXISTS idx_job_is_active ON job_offers(is_active);
                    CREATE INDEX IF NOT EXISTS idx_job_created_at ON job_offers(created_at);
                    CREATE INDEX IF NOT EXISTS idx_job_user ON job_offers(user_id);
                    CREATE INDEX IF NOT EXISTS idx_job_admin_status ON job_offers(admin_status);
                """))
                db.session.commit()
                logger.info("✅ Table 'job_offers' créée avec succès (avec colonnes admin)")
            else:
                logger.info("✅ Table 'job_offers' déjà présente")
                
        except Exception as migrate_error:
            logger.error(f"❌ Erreur migration job_offers: {migrate_error}")
            import traceback
            traceback.print_exc()
        
        # Migration: Créer la table job_applications
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if 'job_applications' not in tables:
                logger.info("🔄 Migration: Création de la table 'job_applications'...")
                db.session.execute(text("""
                    CREATE TABLE IF NOT EXISTS job_applications (
                        id SERIAL PRIMARY KEY,
                        job_offer_id INTEGER NOT NULL REFERENCES job_offers(id) ON DELETE CASCADE,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        cover_letter TEXT,
                        status VARCHAR(50) DEFAULT 'pending',
                        recruiter_notes TEXT,
                        applied_at TIMESTAMP DEFAULT NOW(),
                        updated_at TIMESTAMP DEFAULT NOW(),
                        UNIQUE(user_id, job_offer_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_application_job ON job_applications(job_offer_id);
                    CREATE INDEX IF NOT EXISTS idx_application_user ON job_applications(user_id);
                    CREATE INDEX IF NOT EXISTS idx_application_status ON job_applications(status);
                    CREATE INDEX IF NOT EXISTS idx_application_applied_at ON job_applications(applied_at);
                """))
                db.session.commit()
                logger.info("✅ Table 'job_applications' créée avec succès")
            else:
                logger.info("✅ Table 'job_applications' déjà présente")
                
        except Exception as migrate_error:
            logger.error(f"❌ Erreur migration job_applications: {migrate_error}")
            import traceback
            traceback.print_exc()
        
        logger.info("=" * 60)
        logger.info("✅ MIGRATIONS DES OFFRES D'EMPLOI TERMINÉES")
        logger.info("=" * 60)
        
        # ============================================================
        # CHARGEMENT AUTOMATIQUE DES DÉPÔTS OFFICIELS AU DÉMARRAGE
        # ============================================================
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
        
        # Afficher le nombre final de dépôts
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
    
    # ============================================================
    # 💼🆕 BLUEPRINT JOBS - AVEC LOG DE CONFIRMATION
    # ============================================================
    try:
        from jobs_routes import jobs_bp
        app.register_blueprint(jobs_bp)
        logger.info("=" * 40)
        logger.info("💼✅ Blueprint Jobs ENREGISTRÉ AVEC SUCCÈS")
        logger.info("📍 Préfixe: /api/jobs")
        logger.info("=" * 40)
    except Exception as e:
        logger.error("=" * 40)
        logger.error(f"❌ ERREUR CRITIQUE: Échec enregistrement blueprint Jobs")
        logger.error(f"❌ Erreur: {e}")
        logger.error("=" * 40)
        import traceback
        traceback.print_exc()

    logger.info("=" * 60)
    logger.info("✅ TOUS LES BLUEPRINTS ENREGISTRÉS")
    logger.info("=" * 60)


# ============================================================
# INITIALISATION ET DÉMARRAGE
# ============================================================

# Initialiser les routes
init_routes(app)

# Enregistrer les blueprints
register_blueprints()

# Démarrer le nettoyage des appels expirés
start_call_cleanup()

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
logger.info(f"🤖 DeepSeek: {'✅ (legacy)' if app.config['DEEPSEEK_API_KEY'] else '❌ (utilisation config dynamique)'}")
logger.info(f"📦 GitHub PAT: {'✅ (admin only)' if app.config['GITHUB_PAT_TOKEN'] else '❌ (non utilisé)'}")
logger.info(f"💳 Stripe: {'✅' if app.config['STRIPE_SECRET_KEY'] else '❌'}")
logger.info(f"🌍 Explore Hub: {'✅' if 'shared_repositories' in db.metadata.tables else '❌'}")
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

# ============================================================
# VÉRIFICATION DE LA COLONNE preferred_generation_level
# ============================================================
with app.app_context():
    try:
        inspector = inspect(db.engine)
        columns = inspector.get_columns('users')
        column_names = [col['name'] for col in columns]
        has_gen_level = 'preferred_generation_level' in column_names
        logger.info(f"🎯 Generation Level: {'✅' if has_gen_level else '❌'}")
    except Exception as e:
        logger.info(f"🎯 Generation Level: ❌ (non vérifié)")
        logger.warning(f"⚠️ Erreur vérification colonne generation_level: {e}")

# ============================================================
# VÉRIFICATION DE LA COLONNE assigned_email DANS vip_codes
# ============================================================
with app.app_context():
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

# ============================================================
# VÉRIFICATION DES TABLES
# ============================================================
with app.app_context():
    try:
        inspector = inspect(db.engine)
        tables = inspector.get_table_names()
        
        # Generation Tasks
        has_generation_tasks = 'generation_tasks' in tables
        logger.info(f"⏸️ Generation Tasks Table: {'✅' if has_generation_tasks else '❌'}")
        if has_generation_tasks:
            count = db.session.execute(text("SELECT COUNT(*) FROM generation_tasks")).scalar()
            logger.info(f"   📊 {count} tâches de génération existantes")
        
        # Direct Messages
        has_direct_conversations = 'direct_conversations' in tables
        has_direct_messages = 'direct_messages' in tables
        logger.info(f"💬 Direct Conversations: {'✅' if has_direct_conversations else '❌'}")
        logger.info(f"💬 Direct Messages: {'✅' if has_direct_messages else '❌'}")
        
        # Calls
        has_call_sessions = 'call_sessions' in tables
        logger.info(f"📞 Call Sessions: {'✅' if has_call_sessions else '❌'}")
        
        # Profile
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
        
        # Licenses
        has_licenses = 'licenses' in tables
        logger.info(f"🎟️ Licenses Table: {'✅' if has_licenses else '❌'}")
        
        # Jobs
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
            
    except Exception as e:
        logger.warning(f"⚠️ Erreur vérification tables: {e}")

# ============================================================
# MESSAGE FINAL
# ============================================================
logger.info("=" * 80)
logger.info("💡 INFORMATIONS IMPORTANTES")
logger.info("=" * 80)
logger.info("💼 Job Board: Système d'offres d'emploi complet")
logger.info("   - Création et gestion d'offres d'emploi")
logger.info("   - Recherche avancée avec filtres")
logger.info("   - Candidature aux offres")
logger.info("   - Gestion des statuts de candidature")
logger.info("   - Notifications pour recruteurs et candidats")
logger.info("   - Dashboard recruteur avec statistiques")
logger.info("   - Dashboard candidat avec suivi des candidatures")
logger.info("   - Offres premium (admin)")
logger.info("   - Analytics global (admin)")
logger.info("=" * 80)
logger.info("🔍 LOGGING ACTIF EN MODE DEBUG")
logger.info("   - Toutes les requêtes SQL sont affichées")
logger.info("   - Tous les appels API sont loggés")
logger.info("   - Les erreurs sont affichées avec traceback complet")
logger.info("=" * 80)
logger.info(f"🖼️ Job Media (mini-site): {'✅' if 'job_media' in db.metadata.tables else '❌'}")
logger.info(f"🎨 Job Branding columns: {'✅' if 'brand_color' in db.metadata.tables.get('job_offers', {}).columns else '❌'}")

# ============================================================
# 🆕🆕🆕 NOUVELLE MIGRATION: Créer la table job_media
# ============================================================
try:
    inspector = inspect(db.engine)
    tables = inspector.get_table_names()
    
    if 'job_media' not in tables:
        logger.info("🔄 Migration: Création de la table 'job_media'...")
        db.session.execute(text("""
            CREATE TABLE IF NOT EXISTS job_media (
                id SERIAL PRIMARY KEY,
                job_offer_id INTEGER NOT NULL REFERENCES job_offers(id) ON DELETE CASCADE,
                media_type VARCHAR(50) NOT NULL,
                image_data BYTEA,
                image_mime_type VARCHAR(50),
                external_url TEXT,
                caption VARCHAR(255),
                alt_text VARCHAR(255),
                display_order INTEGER DEFAULT 0,
                video_url TEXT,
                video_thumbnail_url TEXT,
                file_size INTEGER,
                created_at TIMESTAMP DEFAULT NOW()
            );
            CREATE INDEX IF NOT EXISTS idx_job_media_job ON job_media(job_offer_id);
            CREATE INDEX IF NOT EXISTS idx_job_media_type ON job_media(media_type);
            CREATE INDEX IF NOT EXISTS idx_job_media_order ON job_media(display_order);
        """))
        db.session.commit()
        logger.info("✅ Table 'job_media' créée avec succès")
    else:
        logger.info("✅ Table 'job_media' déjà présente")
        
except Exception as migrate_error:
    logger.error(f"❌ Erreur migration job_media: {migrate_error}")
    import traceback
    traceback.print_exc()

# ============================================================
# 🆕🆕🆕 NOUVELLE MIGRATION: Ajouter les colonnes branding à job_offers
# ============================================================
try:
    inspector = inspect(db.engine)
    if 'job_offers' in inspector.get_table_names():
        columns = [col['name'] for col in inspector.get_columns('job_offers')]
        
        branding_columns = {
            'brand_color': "VARCHAR(20) DEFAULT '#0a66c2'",
            'brand_secondary_color': "VARCHAR(20) DEFAULT '#f3f4f6'",
            'company_tagline': "VARCHAR(255)",
            'company_website': "VARCHAR(255)",
            'company_size': "VARCHAR(50)",
            'company_founded': "INTEGER",
            'company_industry': "VARCHAR(100)",
            'about_company': "TEXT",
            'team_members': "JSONB",
            'culture_values': "JSONB",
            'faq': "JSONB",
            'video_url': "TEXT",
            'show_company_info': "BOOLEAN DEFAULT TRUE",
            'show_team': "BOOLEAN DEFAULT FALSE",
            'show_gallery': "BOOLEAN DEFAULT FALSE",
            'show_video': "BOOLEAN DEFAULT FALSE",
            'show_faq': "BOOLEAN DEFAULT FALSE",
            'custom_css': "TEXT"
        }
        
        for col_name, col_type in branding_columns.items():
            if col_name not in columns:
                logger.info(f"🔄 Migration: Ajout de la colonne '{col_name}' à job_offers...")
                db.session.execute(text(f"ALTER TABLE job_offers ADD COLUMN {col_name} {col_type};"))
                db.session.commit()
                logger.info(f"✅ Colonne '{col_name}' ajoutée")
                
except Exception as migrate_error:
    logger.error(f"❌ Erreur migration branding job_offers: {migrate_error}")
    import traceback
    traceback.print_exc()
    
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
